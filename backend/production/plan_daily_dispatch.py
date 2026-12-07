"""Single daily-order dispatch, with a durable no-replay fence and task readback.

The dispatch ACK's business id is never treated as a task id. We read the exact
task code supplied by dispatch_info. No start/finish/report/inbound operations.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.utils import timezone

from .mes_execution_contract import mes_id, encode_exact_json
from .models import PlanMesRequest, PlanMesRequestEvent, PlanWorkOrder
from .permissions import user_can_edit_plan
from .plan_daily_orders import machine_allowed
from .plan_request_recovery import latest_request
from .plan_workflow import WorkflowConflict, digest, lock_type, revision_matches_plan, decimal_text, text
from .plan_workflow_read_context import PlanWorkflowReadContext
from .plan_workflow_transport import PlanTransportError

INFO_PATH = '/med/open/v2/work_order/dispatch_info/_get'
TASK_PATH = '/mfg/open/v2/produce_task/_detail'
DISPATCH_READBACK_STATES = frozenset({'checking', 'sending', 'uncertain'})


def _matches_plan(req, context):
    intent = req.intent
    if intent.get('daily_order') is not True or len(intent.get('members', [])) != 1:
        return False
    plans = {str(plan.work_uid): plan for plan in context.rows}
    if len(intent.get('versions', {})) != 1 or len(intent.get('approval_ids', [])) != 1:
        return False
    uid, version = next(iter(intent['versions'].items()))
    plan = plans.get(uid)
    approval = context.approval(plan) if plan else None
    work = context.works.get(plan.work_uid) if plan else None
    return bool(plan and work and work.active and approval
        and plan.work_version == version and plan.machine_name == intent.get('machine_name')
        and intent['members'] == [uid] and approval.pk == intent['approval_ids'][0]
        and revision_matches_plan(approval.revision, plan)
        and intent.get('setup', {}).get('resource_code') == plan.machine_name
        and digest(req.work_order.approved_snapshot) == digest(intent))


def can_dispatch(req, context=None):
    valid = (req.operation == 'create' and req.state in ('created', 'already_exists')
        and bool(req.work_order.mes_id) and req.intent.get('daily_order') is True
        and req.work_order.dispatch_attempt == 0
        and req.work_order.dispatch_state in ('not_sent', 'blocked')
        and machine_allowed(req.intent.get('machine_name')))
    return bool(valid and (context is None or _matches_plan(req, context)))


def _context(req):
    selected = date.fromisoformat(req.intent['planned_start'][:10])
    return PlanWorkflowReadContext(selected, selected, req.work_order.plan_type)


def _reserve(uid, actor_id, *, evidence=None):
    from .plan_service_transport import writes_enabled
    if connection.in_atomic_block:
        raise WorkflowConflict('Dispatch reservation must commit before MES IO.')
    with transaction.atomic():
        req = PlanMesRequest.objects.select_related('work_order').get(uid=uid)
        lock_type(req.work_order.plan_type)
        order = PlanWorkOrder.objects.select_for_update().get(pk=req.work_order_id)
        req.work_order = order
        actor = get_user_model().objects.filter(pk=actor_id, is_active=True).first()
        checking = (evidence is not None and order.dispatch_state == 'checking' and order.dispatch_attempt == 0
            and evidence.get('reservation_id') == order.dispatch_evidence.get('reservation_id'))
        eligible = can_dispatch(req) if evidence is None else checking
        if (not eligible or not writes_enabled() or not machine_allowed(req.intent.get('machine_name'))
                or actor is None or not user_can_edit_plan(actor, order.plan_type)
                or latest_request(order).pk != req.pk or not _matches_plan(req, _context(req))):
            raise WorkflowConflict('Current daily pilot approval required for dispatch.')
        order.dispatch_state = 'sending' if evidence is not None else 'checking'
        order.dispatch_attempt = 1 if evidence is not None else 0
        order.dispatch_evidence = {**(evidence or {'reservation_id': str(uuid4())}), 'actor_id': actor_id,
                                   'request_uid': str(req.uid), 'blockers': []}
        order.save(update_fields=['dispatch_state', 'dispatch_attempt', 'dispatch_evidence'])
        PlanMesRequestEvent.objects.create(request=req, state='dispatch_' + order.dispatch_state,
            evidence=order.dispatch_evidence)
        return req


def _number(value):
    if type(value) not in (int, str, Decimal):
        raise ValueError()
    result = Decimal(value)
    if not result.is_finite() or result < 0:
        raise ValueError()
    return result


def _enum(value):
    code = value.get('code') if isinstance(value, dict) else None
    if type(code) is not int or code < 0:
        raise ValueError()
    return code


def dispatch_payload(req, info, base):
    """Copy observed resource IDs/enums; no guessed units, machine aliases or IDs."""
    try:
        intent, setup = req.intent, req.intent['setup']
        payload = req.contract['payload']
        if (not isinstance(info, list) or len(info) != 1 or _enum(base.get('status')) != 1
                or base.get('plannedStartTime') != payload['planStartTime']
                or base.get('plannedFinishTime') != payload['planFinishTime']):
            raise ValueError()
        item = info[0]
        process = item['processInfo']
        quantity = Decimal(decimal_text(intent['quantity']))
        if (str(mes_id(item['workOrderId'])) != req.work_order.mes_id
                or item['workOrderCode'] != req.work_order.code
                or process['processNum'] != setup['process_num']
                or process['processCode'] != setup['process_code']
                or _number(item['plannedAmount']) != quantity
                or str(mes_id(item['unit']['id'])) != setup['output_unit_id']
                or item['unit'].get('name') not in (None, setup['output_unit_name'])):
            raise ValueError()
        for key in ('plannedAmount', 'dispatchedAmount', 'dispatchedRemainAmount'):
            amount = process[key]
            if (str(mes_id(amount['unitId'])) != setup['output_unit_id']
                    or amount['unitName'] != setup['output_unit_name']
                    or _number(amount['amount']) != (Decimal(0) if key == 'dispatchedAmount' else quantity)):
                raise ValueError()
        matches = []
        for group in process['resourceGroupList']:
            for resource in group['groupInfoList']:
                # resourceCode must exactly match the plan's MES machine name.
                if resource.get('bizCode') == intent['machine_name']:
                    matches.append((group, resource))
        if len(matches) != 1:
            raise ValueError()
        group, resource = matches[0]
        resource_id, resource_code = mes_id(resource['bizId']), text(resource['bizCode'])
        line_no = group['lineNo']
        if type(line_no) is not int or line_no < 0:
            raise ValueError()
        task_code = text(item['defaultTaskCode'])
        selected = {'bizType': _enum(group['bizType']), 'groupType': _enum(group['groupType']),
            'lineNo': line_no, 'name': text(group['name']),
            **({'id': mes_id(group['id'])} if group.get('id') is not None else {}),
            'bizOpenCOList': [{'bizId': resource_id, 'bizCode': resource_code,
                              'bizType': _enum(resource['bizType'])}]}
        result = {'dispatchRequests': [{'workOrderId': mes_id(req.work_order.mes_id),
            'workOrderCode': req.work_order.code, 'processNum': setup['process_num'],
            'produceTaskCode': task_code, 'taskIdentifier': req.work_order.code + ':' + setup['process_num'],
            'plannedAmount': quantity, 'plannedStartTime': payload['planStartTime'],
            'plannedFinishTime': payload['planFinishTime'], 'resourceGroupList': [selected],
            'remark': 'WJ 일일 계획 / 每日计划'}]}
        encode_exact_json(result)
        evidence = {'task_code': task_code, 'resource_id': str(resource_id), 'resource_code': resource_code,
            'work_order_id': req.work_order.mes_id, 'work_order_code': req.work_order.code,
            'part_no': intent['part_no'], 'process_code': setup['process_code'],
            'process_num': setup['process_num'], 'planned_start': payload['planStartTime'],
            'planned_end': payload['planFinishTime'],
            'payload_digest': digest(encode_exact_json(result).decode()), 'quantity': str(quantity)}
        return result, evidence
    except (KeyError, TypeError, ValueError, InvalidOperation):
        raise PlanTransportError('dispatch_binding_unverified') from None


def _record(req, state, *, blockers=(), task_id=None):
    from .plan_service_transport import public_result
    with transaction.atomic():
        lock_type(req.work_order.plan_type)
        order = PlanWorkOrder.objects.select_for_update().get(pk=req.work_order_id)
        # A late uncertainty cannot erase a confirmed task identity.
        same_reservation = (order.dispatch_evidence.get('reservation_id')
            == req.work_order.dispatch_evidence.get('reservation_id'))
        late_check = req.work_order.dispatch_attempt == 0 and order.dispatch_attempt == 1
        if order.dispatch_state != 'confirmed' and same_reservation and not late_check:
            order.dispatch_state = state
            order.dispatch_evidence = {**order.dispatch_evidence, 'blockers': list(blockers),
                'checked_at': timezone.now().isoformat(), **({'task_id': task_id} if task_id else {})}
            order.save(update_fields=['dispatch_state', 'dispatch_evidence'])
            PlanMesRequestEvent.objects.create(request=req, state='dispatch_' + state,
                evidence=order.dispatch_evidence)
        req.work_order = order
        return public_result(req)


def _readback(req, transport):
    expected = req.work_order.dispatch_evidence
    if not expected.get('task_code'):
        return _record(req, 'blocked', blockers=['dispatch_not_attempted'])
    try:
        task = transport._post(TASK_PATH, {'taskCode': expected['task_code']}, write=False).get('data')
        if (not isinstance(task, dict) or task.get('taskCode') != expected['task_code']
                or str(mes_id(task['relatedWorkOrderId'])) != expected['work_order_id']
                or task.get('relatedWorkOrderCode') != expected['work_order_code']
                or task.get('relatedProcessCode') != expected['process_code']
                or task.get('relatedProcessNum') != expected['process_num']
                or task.get('planStartTime') not in (None, expected['planned_start'])
                or task.get('planEndTime') not in (None, expected['planned_end'])
                or task['workOrderMainOutputMaterial'].get('code') != expected['part_no']
                or _enum(task.get('taskStatus')) not in (1, 2, 3, 4)):
            raise ValueError()
        equipments = task.get('equipments')
        if (not isinstance(equipments, list) or len(equipments) != 1
                or str(mes_id(equipments[0]['id'])) != expected['resource_id']
                or equipments[0].get('code') not in (None, expected['resource_code'])):
            raise ValueError()
        task_id = str(mes_id(task['taskId']))
        base = transport.read_base(req.work_order.code, req.work_order.mes_id)
        if _enum(base.get('status')) not in (2, 3, 4):
            raise ValueError()
        return _record(req, 'confirmed', task_id=task_id)
    except PlanTransportError as error:
        return _record(req, 'uncertain', blockers=[
            'permission_required' if error.code == 'permission_required' else 'dispatch_readback_required'])
    except (KeyError, TypeError, ValueError):
        return _record(req, 'uncertain', blockers=['dispatch_readback_required'])


def dispatch_daily_order(request_uid, transport):
    from .plan_service_transport import PlanMesServiceTransport
    if type(transport) is not PlanMesServiceTransport:
        raise WorkflowConflict('Service APP transport required.')
    req = _reserve(request_uid, transport.actor_id)
    try:
        base = transport.read_base(req.work_order.code, req.work_order.mes_id)
        info = transport._post(INFO_PATH, {'workOrderCodeList': [req.work_order.code]}, write=False).get('data')
        payload, evidence = dispatch_payload(req, info, base)
        evidence['reservation_id'] = req.work_order.dispatch_evidence['reservation_id']
        # A re-read rejects state changes during dispatch-info collection.
        if transport.read_base(req.work_order.code, req.work_order.mes_id) != base:
            raise PlanTransportError('dispatch_binding_changed')
        req = _reserve(request_uid, transport.actor_id, evidence=evidence)
    except (PlanTransportError, WorkflowConflict) as error:
        return _record(req, 'blocked', blockers=[
            'permission_required' if getattr(error, 'code', '') == 'permission_required' else 'dispatch_binding_unverified'])
    try:
        transport.send_dispatch(payload, req.intent['machine_name'])
    except (PlanTransportError, WorkflowConflict) as error:
        # An explicit provider rejection is retained separately. Every attempted
        # request is permanently fenced, including auth/permission failures.
        if getattr(error, 'code', '') in ('provider_result_rejected', 'permission_required', 'app_authentication_rejected'):
            return _record(req, 'rejected', blockers=[error.code])
        _record(req, 'uncertain', blockers=['dispatch_readback_required'])
    return _readback(req, transport)


def recheck_daily_dispatch(request_uid, transport):
    req = PlanMesRequest.objects.select_related('work_order').get(uid=request_uid)
    if latest_request(req.work_order).pk != req.pk or req.work_order.dispatch_state not in DISPATCH_READBACK_STATES:
        raise WorkflowConflict('Only the latest unresolved dispatch can be rechecked.')
    # No reserve/write here, and no dependence on a currently enabled pilot.
    return _readback(req, transport)
