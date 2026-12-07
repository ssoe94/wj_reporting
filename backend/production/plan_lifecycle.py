"""Explicit daily shift/change commands with durable pre-write reservations."""
from copy import deepcopy
from datetime import date, datetime, timedelta
from decimal import Decimal
from time import monotonic
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.db.models import Exists, F, OuterRef, Q
from django.utils import timezone

from .models import (PlanMaterialApproval, PlanMesRequest, PlanOrderAction, PlanOrderActionEvent,
                     PlanOrderObservation, PlanWorkOrder, PlanWorkRevision, ProductionPlan)
from .permissions import user_can_edit_plan
from .plan_daily_orders import machine_allowed, pilot_machines
from .plan_lifecycle_transport import PlanLifecycleTransport
from .plan_service_transport import writes_enabled
from .plan_workflow import (SHANGHAI, WorkflowConflict, _intent, digest, lock_type, prepare,
                            preview, revision_matches_plan, setup_snapshot, snapshot)
from .plan_workflow_transport import PlanTransportError
from .mes_task_actions import ActionItem, _task_body

TASK_FINALIZATION = {'cancel': (1, 5), 'resume': (3, 2), 'finish': (2, 4), 'force_finish': (2, 4)}
MATERIAL_REVIEW = 'material_input_review_required'
CONFIRMATION_REVIEW = 'mes_confirmation_required'
PENDING = frozenset({'checking', 'sending', 'uncertain'})
MAX_SCOPE = 200
SHIFT_TIME_BUDGET_SECONDS = 60
SHIFT_STEP_LIMIT = 12


def business_date(now=None):
    return ((now or timezone.now()).astimezone(SHANGHAI) - timedelta(hours=8)).date()


def orders_for(day, plan_type, machine_name=None):
    query = PlanWorkOrder.objects.filter(plan_type=plan_type, approved_snapshot__daily_order=True,
        approved_snapshot__planned_start__startswith=day.isoformat() + 'T')
    if machine_name is not None:
        query = query.filter(approved_snapshot__machine_name=machine_name)
    rows = list(query.order_by('created_at', 'uid')[:MAX_SCOPE + 1])
    if len(rows) > MAX_SCOPE:
        raise WorkflowConflict('lifecycle_scope_truncated')
    return rows


def prior_order_query(day, plan_type=None, machine_name=None):
    confirmed_close = PlanOrderAction.objects.filter(order_id=OuterRef('pk'), kind='close', state='confirmed')
    attempted_create = PlanMesRequest.objects.filter(work_order_id=OuterRef('pk'), operation='create', attempt__gt=0)
    query = PlanWorkOrder.objects.filter(approved_snapshot__daily_order=True,
        approved_snapshot__planned_start__lt=day.isoformat(), code__startswith='WJ-').alias(
        _confirmed_close=Exists(confirmed_close), _attempted_create=Exists(attempted_create))
    query = query.filter(Q(_attempted_create=True) | ~Q(mes_id='')).exclude(_confirmed_close=True)
    query = query.exclude(tracking_snapshot__order_version=F('version'), tracking_snapshot__payload__order_status=5)
    if plan_type is not None:
        query = query.filter(plan_type=plan_type)
    if machine_name is not None:
        query = query.filter(approved_snapshot__machine_name=machine_name)
    return query.order_by('approved_snapshot__planned_start', 'approved_snapshot__sequence', 'created_at', 'uid')


def prior_orders(day, plan_type, machine_name=None):
    return list(prior_order_query(day, plan_type, machine_name)[:MAX_SCOPE])


def auto_start_enabled():
    return getattr(settings, 'MES_SHIFT_AUTO_START', True) is True


def next_day_changes_enabled():
    return getattr(settings, 'MES_NEXT_DAY_CHANGES_ENABLED', False) is True


def change_day_allowed(day):
    current = business_date()
    return day == current or next_day_changes_enabled() and day == current + timedelta(days=1)


def verify_next_day_pending(transport, order, core):
    targets = transport.read_finalize_tasks(order)
    if (not core.get('all_outputs_zero_report') or not targets
            or any(row['task_status'] != 1 or _report_quantity(row) != 0
                   for row in (transport.read_finalize_task(order, target) for target in targets))):
        raise WorkflowConflict('next_day_task_not_pending')


def _day(order):
    return date.fromisoformat(order.approved_snapshot['planned_start'][:10])


def _public(action, *, more=False):
    return {'state': action.state, 'code': action.evidence.get('code', action.state),
            'action_uid': str(action.pk), 'more': bool(more and action.state == 'confirmed'),
            **({'warnings': action.evidence['warnings']} if action.evidence.get('warnings') else {})}


def _response(state, code, *, more=False):
    return {'state': state, 'code': code, 'action_uid': None, 'more': more}


def _authority(actor_id, order, kind):
    actor = get_user_model().objects.filter(pk=actor_id, is_active=True).first()
    if actor is None or not user_can_edit_plan(actor, order.plan_type):
        raise WorkflowConflict('lifecycle_permission_required')
    if not writes_enabled() or not machine_allowed(order.approved_snapshot.get('machine_name')):
        raise WorkflowConflict('pilot_disabled')
    if kind != 'update_quantity' and getattr(settings, 'MES_TASK_ACTIONS_ENABLED', False) is not True:
        raise WorkflowConflict('task_actions_disabled')
    if order.approved_snapshot.get('daily_order') is not True or not order.mes_id:
        raise WorkflowConflict('daily_work_order_required')
    return actor


def current_plan(order):
    if len(order.members) != 1:
        return None
    return ProductionPlan.objects.filter(work_uid=order.members[0], plan_type=order.plan_type).first()


def same_target(plan, intent):
    values = snapshot(plan)
    return all((values[key] or '') == (intent.get(key) or '') if key == 'lot_no'
               else values[key] == intent.get(key)
               for key in ('part_no', 'machine_name', 'lot_no', 'sequence'))


def desired_intent(order):
    plan = current_plan(order)
    if plan is None or not change_day_allowed(plan.plan_date):
        raise WorkflowConflict('current_business_date_required')
    previous = order.approved_snapshot
    if not same_target(plan, previous):
        raise WorkflowConflict('work_target_changed_review')
    approved = PlanMaterialApproval.objects.filter(revision__work_id=plan.work_uid,
        revision__version=plan.work_version).select_related('revision').order_by('-id').first()
    if approved is None or not revision_matches_plan(approved.revision, plan):
        raise WorkflowConflict('material_confirmation')
    if digest(setup_snapshot(approved)) != order.setup_fingerprint:
        raise WorkflowConflict('material_confirmation')
    wanted = deepcopy(previous)
    wanted.update(quantity=snapshot(plan)['planned_quantity'], versions={str(plan.work_uid): plan.work_version},
                  approval_ids=[approved.pk], setup=setup_snapshot(approved))
    if Decimal(wanted['quantity']) <= 0:
        raise WorkflowConflict('positive_plan_quantity_required')
    return wanted


def _plan_matches(intent):
    for uid, version in intent.get('versions', {}).items():
        plan = ProductionPlan.objects.filter(work_uid=uid, work_version=version).first()
        revision = PlanWorkRevision.objects.filter(work_id=uid, version=version, work__active=True).first()
        if plan is None or not revision_matches_plan(revision, plan):
            return False
    return bool(intent.get('versions'))


def _validate_context(order, kind, context, wanted):
    selected = date.fromisoformat(context['date'])
    mode = context.get('mode')
    next_day_action = ((mode == 'quantity' and kind == 'update_quantity')
                       or (mode == 'removed' and kind in ('cancel', 'close')))
    if selected != business_date() and not (next_day_action and change_day_allowed(selected)):
        raise WorkflowConflict('current_business_date_required')
    if context.get('plan_scope') is not None and context['plan_scope'] != plan_scope(
            selected, order.plan_type, context.get('machine_name', order.approved_snapshot['machine_name'])):
        raise WorkflowConflict('plan_changed')
    if kind in ('start', 'update_quantity'):
        if _day(order) != selected or not _plan_matches(wanted):
            raise WorkflowConflict('plan_changed')
    elif context.get('mode') == 'shift':
        if _day(order) >= selected:
            raise WorkflowConflict('previous_order_unverified')
    elif context.get('mode') == 'removed':
        plan = current_plan(order)
        unchanged = plan is not None and same_target(plan, order.approved_snapshot)
        if _day(order) != selected or unchanged:
            raise WorkflowConflict('plan_changed')
    else:
        raise WorkflowConflict('invalid_lifecycle_scope')


def _reserve(order, kind, actor_id, reason, context, wanted, *, target=None, source_uid=None):
    if connection.in_atomic_block:
        raise WorkflowConflict('Lifecycle reservation must commit before MES IO.')
    with transaction.atomic():
        lock_type(order.plan_type)
        order = PlanWorkOrder.objects.select_for_update().get(pk=order.pk)
        actor = _authority(actor_id, order, kind)
        _validate_context(order, kind, context, wanted)
        if source_uid is not None:
            _validate_task_approval(order, target, source_uid, context)
        target_key = wanted if kind == 'update_quantity' else target['task_id'] if target else 'once'
        key = digest({'order': str(order.pk), 'kind': kind, 'target': target_key})
        existing = PlanOrderAction.objects.filter(dedupe_key=key).first()
        if existing and existing.state == 'confirmed':
            return existing, False
        if existing and (existing.attempt or existing.state in PENDING):
            raise WorkflowConflict('lifecycle_readback_required')
        if PlanOrderAction.objects.filter(order=order, state__in=PENDING).exclude(pk=existing.pk if existing else None).exists():
            raise WorkflowConflict('lifecycle_readback_required')
        token = str(uuid4())
        action = existing or PlanOrderAction(order=order, kind=kind, dedupe_key=key,
            business_date=date.fromisoformat(context['date']))
        action.state, action.actor, action.reason = 'checking', actor, reason
        action.intent = {'order_version': order.version, 'order_digest': digest(order.approved_snapshot),
                         'wanted': wanted, 'context': context,
                         **({'task': target} if target is not None else {}),
                         **({'source_uid': str(source_uid)} if source_uid is not None else {})}
        action.evidence = {'reservation': token, 'code': 'checking'}
        action.save()
        PlanOrderActionEvent.objects.create(action=action, state='checking', evidence={'reservation': token})
        return action, True


def _settle(action, state, code, core=None, *, details=None, project=True):
    with transaction.atomic():
        lock_type(action.order.plan_type)
        current = PlanOrderAction.objects.select_for_update().select_related('order').get(pk=action.pk)
        if current.evidence.get('reservation') != action.evidence.get('reservation') or current.state == 'confirmed':
            return current
        current.state = state
        extra = dict(details or {})
        if state == 'confirmed':
            extra['confirmed_at'] = timezone.now().isoformat()
        current.evidence = {**current.evidence, 'code': code, **extra,
            **({'after': core} if core is not None else {})}
        current.save(update_fields=['state', 'evidence', 'updated_at'])
        if state == 'confirmed' and current.kind == 'update_quantity':
            order = current.order
            if order.version == current.intent['order_version'] and digest(order.approved_snapshot) == current.intent['order_digest']:
                order.approved_snapshot = current.intent['wanted']
                order.version += 1
                order.save(update_fields=['approved_snapshot', 'version'])
        if project and core is not None and current.order.version in (current.intent['order_version'], current.intent['order_version'] + (current.kind == 'update_quantity')):
            # Show the fresh stage immediately. Core reads do not establish QC
            # or a causal receipt, so those dimensions wait for the bounded cron.
            PlanWorkOrder.objects.select_for_update().get(pk=current.order_id)
            observation = PlanOrderObservation.objects.filter(order=current.order,
                order_version=current.order.version).first()
            sync = (observation.payload or {}).get('report_sync') if observation else None
            payload = {**core, 'first_qc': None, 'patrol': None, 'inbound_record_verified': False}
            if sync is not None:
                payload['report_sync'] = sync
            PlanOrderObservation.objects.update_or_create(order=current.order, defaults={
                'order_version': current.order.version, 'payload': payload})
        PlanOrderActionEvent.objects.create(action=current, state=state,
            evidence={'code': code, **extra, **({'after': core} if core else {})})
        return current


def _write_reserve(action, payload, before):
    with transaction.atomic():
        lock_type(action.order.plan_type)
        current = PlanOrderAction.objects.select_for_update().select_related('order').get(pk=action.pk)
        order = current.order
        _authority(current.actor_id, order, current.kind)
        _validate_context(order, current.kind, current.intent['context'], current.intent['wanted'])
        if (current.state != 'checking' or current.attempt or current.evidence.get('reservation') != action.evidence['reservation']
                or order.version != current.intent['order_version'] or digest(order.approved_snapshot) != current.intent['order_digest']):
            raise WorkflowConflict('plan_changed')
        context = current.intent['context']
        if current.intent.get('task') is not None and context.get('mode') == 'shift':
            from .plan_lifecycle_report_sync import report_sync_blocker
            blocker = report_sync_blocker(order)
            if blocker:
                raise WorkflowConflict(blocker)
        if current.intent.get('source_uid') is not None:
            _validate_task_approval(order, current.intent.get('task'), current.intent['source_uid'], context)
        if context.get('close_review_uid'):
            _validate_task_approval(order, None, context['close_review_uid'], context)
        current.attempt, current.state = 1, 'sending'
        current.evidence = {**current.evidence, 'code': 'sending', 'payload': payload, 'before': before}
        current.save(update_fields=['attempt', 'state', 'evidence', 'updated_at'])
        PlanOrderActionEvent.objects.create(action=current, state='sending', evidence={'payload': payload, 'before': before})
        return current


def _desired(action, core):
    if action.kind == 'update_quantity':
        return (core.get('schedule_matches') is True and core.get('planned_quantity') is not None
                and Decimal(core['planned_quantity']) == Decimal(action.intent['wanted']['quantity']))
    return {'start': core.get('task_status') == 2, 'finish': core.get('task_status') in (4, 5),
            'close': core.get('order_status') == 5}[action.kind]


def _read_action_confirmation(action, transport):
    if action.kind == 'update_quantity':
        return transport.read_core(action.order, quantity_readback=action.intent['wanted']['quantity'])
    return transport.read_core(action.order)


def _quantity_confirmation_warnings(core):
    return set(core.get('warnings', ())) & {'task_quantity_not_updated', 'task_quantity_unverified'}


def _start_prerequisites(order, transport, mode):
    day, intent = _day(order), order.approved_snapshot
    machine = intent['machine_name']
    today_orders = orders_for(day, order.plan_type, machine)
    plans = list(ProductionPlan.objects.filter(plan_date=day, plan_type=order.plan_type, machine_name=machine)
                 .order_by('sequence', 'id')[:MAX_SCOPE + 1])
    if not plans or len(plans) > MAX_SCOPE or len({row.sequence for row in plans}) != len(plans):
        raise WorkflowConflict('daily_order_duplicate_slot')
    if mode == 'first' and str(plans[0].work_uid) not in order.members:
        raise WorkflowConflict('first_sequence_required')
    if order.dispatch_state != 'confirmed':
        raise WorkflowConflict('current_order_not_dispatched')
    warnings = []
    previous = list(prior_order_query(day, order.plan_type, machine)[:MAX_SCOPE + 1])
    if len(previous) > MAX_SCOPE:
        raise WorkflowConflict('lifecycle_scope_truncated')
    for other in previous:
        if not other.mes_id:
            raise WorkflowConflict('previous_order_unverified')
        base = transport.read_base(other.code, other.mes_id)
        if (base.get('status') or {}).get('code') == 5:
            continue
        state = transport.read_close_state(other)
        if state.get('all_tasks_final') is True:
            warnings.append('previous_close_failed')
            continue
        tasks = transport.read_finalize_tasks(other)
        if not tasks:
            raise WorkflowConflict('previous_order_unverified')
        states = [task['task_status'] if task['task_status'] in (4, 5) else
                  transport.read_finalize_task(other, task, verify_report=False)['task_status'] for task in tasks]
        if any(state in (2, 3) for state in states):
            raise WorkflowConflict('previous_task_active')
        if all(state in (4, 5) for state in states):
            warnings.append('previous_close_failed')
    for other in today_orders:
        if other.pk == order.pk or not other.mes_id:
            continue
        base = transport.read_base(other.code, other.mes_id)
        if (base.get('status') or {}).get('code') == 5:
            continue
        state = transport.read_core(other).get('task_status')
        if state in (2, 3) or other.approved_snapshot.get('sequence', 0) < intent['sequence'] and state not in (4, 5):
            raise WorkflowConflict('earlier_sequence_running')

    return sorted(set(warnings))

def execute_order_action(order, kind, actor_id, reason, *, context, wanted=None, transport_factory=PlanLifecycleTransport):
    if kind == 'finish':
        _authority(actor_id, order, kind)
        _validate_context(order, kind, context, order.approved_snapshot)
        transport = transport_factory(actor_id=actor_id)
        candidates = transport.read_finalize_tasks(order)
        dispatch = order.dispatch_evidence
        target = next((row for row in candidates if row['task_id'] == dispatch.get('task_id')
                       and row['task_code'] == dispatch.get('task_code')), None)
        if target is None:
            return _response('blocked', 'daily_task_binding_required')
        if target['task_status'] in (4, 5):
            return _response('confirmed', 'already_observed')
        return finalize_task(order, kind, target, actor_id, reason, context=context,
                             transport_factory=transport_factory)
    wanted = wanted or deepcopy(order.approved_snapshot)
    context = deepcopy(context)
    if kind == 'start':
        context.setdefault('plan_scope', plan_scope(date.fromisoformat(context['date']),
            order.plan_type, order.approved_snapshot['machine_name']))
    action, admitted = _reserve(order, kind, actor_id, reason, context, wanted)
    if not admitted:
        return _public(action)
    transport = transport_factory(actor_id=actor_id)
    warnings = []
    try:
        core = transport.read_core(action.order)
        if not core.get('schedule_matches'):
            raise WorkflowConflict('schedule_unverified')
        if _desired(action, core):
            return _public(_settle(action, 'confirmed', 'already_observed', core))
        if kind == 'start':
            if core.get('task_status') != 1:
                raise WorkflowConflict('task_not_pending')
            warnings = _start_prerequisites(action.order, transport, context.get('start_mode', 'next'))
            payload = _task_body(ActionItem('start', core['task_id'], core['task_code'], 0, 1,
                order.code, wanted['part_no']), reason, '', None, int(timezone.now().timestamp() * 1000))
        elif kind == 'close':
            if context.get('mode') == 'removed':
                from .plan_lifecycle_changes import verify_removed_close
                verify_removed_close(action.order, core, context)
            # A finished primary task is insufficient: another process/sequence
            # can still be waiting. Fresh, complete WO-scoped readback is required.
            closure = transport.read_close_state(action.order)
            core.update({key: value for key, value in closure.items() if key != 'warnings'})
            core['warnings'] = sorted(set(core.get('warnings', [])) | set(closure.get('warnings', [])))
            if closure.get('all_tasks_final') is not True:
                code = ('waiting_tasks_block_close' if closure.get('pending_task_count', 0) else
                    'unfinished_tasks_block_close' if closure.get('unfinished_task_count', 0) else 'task_closure_unverified')
                return _public(_settle(action, 'blocked', code, core))
            payload = {'workOrderCodeList': [order.code], 'operateReason': reason[:200]}
        else:
            if date.fromisoformat(context['date']) > business_date():
                verify_next_day_pending(transport, action.order, core)
            if core.get('order_status') == 5 or any(core.get(field) is None for field in ('reported_quantity', 'inbound_quantity')):
                raise WorkflowConflict('quantity_update_requires_review')
            if Decimal(wanted['quantity']) < max(Decimal(core['reported_quantity']), Decimal(core['inbound_quantity'])):
                raise WorkflowConflict('below_produced_or_inbound')
            payload = {'workOrderUpdatePlanTimeList': [{'code': order.code, 'plannedAmount': wanted['quantity']}]}
        action = _write_reserve(action, payload, core)
    except (PlanTransportError, WorkflowConflict) as error:
        code = error.code if isinstance(error, PlanTransportError) else str(error.detail)
        return _public(_settle(action, 'blocked', code))
    try:
        transport.write_action(kind, payload, order.approved_snapshot['machine_name'])
    except (PlanTransportError, WorkflowConflict) as error:
        code = getattr(error, 'code', 'write_outcome_unknown')
        if code in ('permission_required', CONFIRMATION_REVIEW, 'close_rejected'):
            failed_reason = getattr(error, 'failed_reason', '')
            return _public(_settle(action, 'rejected', code, core,
                details={'failed_reason': failed_reason} if failed_reason else None))
        _settle(action, 'uncertain', code)
    try:
        after = _read_action_confirmation(action, transport)
        if _desired(action, after):
            combined = sorted(set(warnings) | _quantity_confirmation_warnings(after))
            return _public(_settle(action, 'confirmed', 'confirmed', after, details={'warnings': combined}))
        return _public(_settle(action, 'uncertain', 'lifecycle_readback_required', after))
    except (PlanTransportError, WorkflowConflict) as error:
        code = 'permission_required' if getattr(error, 'code', '') == 'permission_required' else 'lifecycle_readback_required'
        return _public(_settle(action, 'uncertain', code))


def _task_action(order, kind, task_id):
    return PlanOrderAction.objects.filter(order=order, kind=kind,
        intent__task__task_id=task_id).order_by('-created_at', '-uid').first()


def _report_quantity(core):
    from .plan_lifecycle_transport import _number
    return _number(core.get('reported_quantity'))


def _validate_force_source(order, target, source_uid, context):
    source = PlanOrderAction.objects.filter(pk=source_uid, order=order, kind='finish',
        state='rejected', attempt=1).first()
    if (source is None or source.intent.get('order_version') != order.version
            or source.intent.get('order_digest') != digest(order.approved_snapshot)
            or source.intent.get('task') != target or source.evidence.get('mes_code') != 1500159):
        raise WorkflowConflict('plan_changed')
    quantity = _report_quantity(source.evidence.get('before', {}))
    if context.get('force_mode') == 'approved':
        if (quantity is None or quantity <= 0 or source.evidence.get('code') != MATERIAL_REVIEW
                or context.get('review_key') != finish_approval_key(source)):
            raise WorkflowConflict('plan_changed')
    elif (context.get('force_mode') != 'zero_report' or quantity != 0
          or getattr(settings, 'MES_ZERO_REPORT_FORCE_FINISH', True) is not True):
        raise WorkflowConflict('zero_report_force_disabled')
    return quantity


def finish_approval_key(action):
    return digest({'action': str(action.pk), 'order_version': action.order.version,
        'order_digest': digest(action.order.approved_snapshot), 'updated_at': action.updated_at.isoformat()})


def can_approve_finish(action):
    target = action.intent.get('task')
    quantity = _report_quantity(action.evidence.get('before', {}))
    return (action.kind == 'finish' and action.state == 'rejected' and action.attempt == 1
        and action.evidence.get('code') == MATERIAL_REVIEW and action.evidence.get('mes_code') == 1500159
        and action.intent.get('order_version') == action.order.version and isinstance(target, dict)
        and quantity is not None and quantity > 0
        and not PlanOrderAction.objects.filter(order=action.order, kind='force_finish',
            intent__task__task_id=target['task_id'], attempt__gt=0).exists())


def _validate_task_approval(order, target, source_uid, context):
    if context.get('mode') == 'removed':
        from .plan_lifecycle_changes import validate_removed_approval
        return validate_removed_approval(order, target, source_uid, context)
    return _validate_force_source(order, target, source_uid, context)


def _final_task_result(action, state, code, core=None, *, details=None):
    return _public(_settle(action, state, code, core, details=details, project=False))


def finalize_task(order, kind, target, actor_id, reason, *, context, transport_factory=PlanLifecycleTransport,
                  source_uid=None):
    before_state, after_state = TASK_FINALIZATION[kind]
    action, admitted = _reserve(order, kind, actor_id, reason, context, order.approved_snapshot,
                               target=target, source_uid=source_uid)
    if not admitted:
        return _public(action)
    transport = transport_factory(actor_id=actor_id)
    try:
        base = transport.read_base(order.code, order.mes_id)
        if ((base.get('status') or {}).get('code') == 5
                or any(base.get(field) != int(datetime.fromisoformat(order.approved_snapshot[key]).timestamp() * 1000)
                       for field, key in (('plannedStartTime', 'planned_start'), ('plannedFinishTime', 'planned_end')))):
            raise WorkflowConflict('schedule_unverified')
        core = transport.read_finalize_task(action.order, target)
        if core['task_status'] == after_state and kind != 'resume':
            return _final_task_result(action, 'confirmed', 'already_observed', core)
        if core['task_status'] != before_state:
            raise WorkflowConflict('plan_changed')
        if context.get('mode') == 'removed':
            from .plan_lifecycle_changes import verify_removed_task
            verify_removed_task(action.order, kind, target, core, context, source_uid)
        elif kind == 'force_finish':
            expected = _validate_force_source(action.order, target, source_uid, context)
            if _report_quantity(core) != expected:
                raise WorkflowConflict('report_quantity_changed')
        task = ActionItem(kind, core['task_id'], core['task_code'], 0, before_state,
                          order.code, target['part_no'])
        payload = _task_body(task, reason, '', None, int(timezone.now().timestamp() * 1000))
        if kind == 'force_finish':
            payload.update(operateTime=int(timezone.now().timestamp() * 1000), forceFinish=True)
        action = _write_reserve(action, payload, core)
    except (PlanTransportError, WorkflowConflict) as error:
        code = error.code if isinstance(error, PlanTransportError) else str(error.detail)
        return _final_task_result(action, 'blocked', code)
    ack_error = None
    try:
        transport.write_action(kind, payload, order.approved_snapshot['machine_name'])
    except (PlanTransportError, WorkflowConflict) as error:
        ack_error = getattr(error, 'code', 'write_outcome_unknown')
    try:
        after = transport.read_finalize_task(action.order, target, verify_report=False)
    except (PlanTransportError, WorkflowConflict):
        after = None
    if ack_error in ('permission_required', CONFIRMATION_REVIEW):
        return _final_task_result(action, 'rejected', ack_error, after)
    if after is not None and after['task_status'] == after_state:
        code = {'cancel': 'cancelled', 'resume': 'resumed', 'finish': 'confirmed',
                'force_finish': 'zero_report_force_finished' if context.get('force_mode') in ('zero_report', 'removed_zero')
                else 'approved_force_finished'}[kind]
        return _final_task_result(action, 'confirmed', code, after)
    if ack_error == 'material_input_required' and kind == 'finish' and after and after['task_status'] == 2:
        quantity = _report_quantity(core)
        code = MATERIAL_REVIEW if quantity is not None and quantity > 0 else 'material_input_required'
        result = _final_task_result(action, 'rejected', code, after, details={'mes_code': 1500159})
        if (quantity == 0 and getattr(settings, 'MES_ZERO_REPORT_FORCE_FINISH', True) is True):
            return finalize_task(order, 'force_finish', target, actor_id, reason,
                context={**context, 'force_mode': 'zero_report'}, transport_factory=transport_factory,
                source_uid=result['action_uid'])
        return result
    return _final_task_result(action, 'uncertain', 'lifecycle_readback_required', after)


def approve_finish(action, order_uid, day, key, actor_id, reason, *, transport_factory=PlanLifecycleTransport):
    if (str(action.order_id) != str(order_uid) or day != business_date()
            or _day(action.order) >= day or not can_approve_finish(action)
            or key != finish_approval_key(action)):
        raise WorkflowConflict('plan_changed')
    return finalize_task(action.order, 'force_finish', action.intent['task'], actor_id, reason,
        context={'date': day.isoformat(), 'mode': 'shift', 'force_mode': 'approved', 'review_key': key},
        source_uid=action.pk, transport_factory=transport_factory)


def recheck_action(action, actor_id, *, transport_factory=PlanLifecycleTransport):
    # A lost response or process crash never authorizes sending again.
    if action.state == 'confirmed':
        return _public(action)
    if action.state == 'rejected' and action.evidence.get('code') in ('permission_required', 'close_rejected',
                                                                      MATERIAL_REVIEW, 'material_input_required'):
        return _public(action)
    if action.attempt == 0:
        return _public(_settle(action, 'blocked', 'no_write_attempted'))
    try:
        transport = transport_factory(actor_id=actor_id)
        target = action.intent.get('task')
        if target:
            core = transport.read_finalize_task(action.order, target, verify_report=False)
            if core.get('task_status') == TASK_FINALIZATION[action.kind][1]:
                return _final_task_result(action, 'confirmed', 'confirmed', core)
            if action.state == 'rejected':
                return _public(action)
            return _final_task_result(action, 'uncertain', 'lifecycle_readback_required', core)
        core = _read_action_confirmation(action, transport)
        state = 'confirmed' if _desired(action, core) else 'uncertain'
        warnings = sorted(_quantity_confirmation_warnings(core))
        return _public(_settle(action, state, 'confirmed' if state == 'confirmed' else 'lifecycle_readback_required',
            core, details={'warnings': warnings} if state == 'confirmed' and warnings else None))
    except PlanTransportError as error:
        if action.state == 'rejected':
            return _public(action)
        return _public(_settle(action, 'uncertain',
            'permission_required' if error.code == 'permission_required' else 'lifecycle_readback_required'))


def shift_key_data(rows, plans, actions):
    return digest({'orders': sorted((str(row.pk), row.version, row.mes_id, row.dispatch_state) for row in rows),
        'plans': sorted((str(plan.work_uid), plan.work_version, plan.sequence) for plan in plans),
        'actions': sorted((str(action.pk), action.state, action.updated_at.isoformat()) for action in actions)})


def plan_scope(day, plan_type, machine):
    plans = list(ProductionPlan.objects.filter(plan_date=day, plan_type=plan_type, machine_name=machine).order_by('id'))
    return digest([(str(plan.work_uid), plan.work_version, snapshot(plan)) for plan in plans])


def shift_key(day, plan_type, machine):
    rows = prior_orders(day, plan_type, machine) + orders_for(day, plan_type, machine)
    actions = list(PlanOrderAction.objects.filter(order__in=rows))
    plans = list(ProductionPlan.objects.filter(plan_date=day, plan_type=plan_type, machine_name=machine))
    return shift_key_data(rows, plans, actions)


def shift_step(day, plan_type, machine, key, actor_id, reason, *, transport_factory=PlanLifecycleTransport):
    if day != business_date() or key != shift_key(day, plan_type, machine):
        raise WorkflowConflict('plan_changed')
    if not machine_allowed(machine):
        raise WorkflowConflict('pilot_disabled')
    selected_scope = plan_scope(day, plan_type, machine)
    if key != shift_key(day, plan_type, machine):
        raise WorkflowConflict('plan_changed')
    action_context = {'date': day.isoformat(), 'mode': 'shift', 'machine_name': machine, 'plan_scope': selected_scope}
    previous = prior_orders(day, plan_type, machine)
    warnings = set()
    started = monotonic()
    for order in previous:
        if monotonic() - started >= SHIFT_TIME_BUDGET_SECONDS:
            return _response('blocked', 'shift_time_budget')
        if not order.mes_id:
            return _response('blocked', 'previous_order_unverified')
        _authority(actor_id, order, 'finish')
        pending = order.lifecycle_actions.filter(state__in=PENDING).order_by('-updated_at').first()
        if pending:
            return _response('uncertain', 'lifecycle_readback_required')
        transport = transport_factory(actor_id=actor_id)
        try:
            base = transport.read_base(order.code, order.mes_id)
            if (base.get('status') or {}).get('code') == 5:
                result = execute_order_action(order, 'close', actor_id, reason,
                    context=action_context, transport_factory=transport_factory)
                result['more'] = result['state'] == 'confirmed'
                return result
            tasks = transport.read_finalize_tasks(order)
            for target in tasks:
                if target['task_status'] in (4, 5):
                    continue
                state = transport.read_finalize_task(order, target, verify_report=False)['task_status']
                if state in (4, 5):
                    continue
                kind = {1: 'cancel', 2: 'finish', 3: 'resume'}[state]
                previous_attempt = _task_action(order, kind, target['task_id'])
                if previous_attempt and previous_attempt.attempt:
                    if (kind == 'finish' and previous_attempt.state == 'rejected'
                            and previous_attempt.evidence.get('mes_code') == 1500159):
                        force = _task_action(order, 'force_finish', target['task_id'])
                        if force and force.attempt:
                            return _public(force)
                        if (_report_quantity(previous_attempt.evidence.get('before', {})) == 0
                                and getattr(settings, 'MES_ZERO_REPORT_FORCE_FINISH', True) is True):
                            result = finalize_task(order, 'force_finish', previous_attempt.intent['task'],
                                actor_id, reason, context={**action_context, 'force_mode': 'zero_report'},
                                transport_factory=transport_factory, source_uid=previous_attempt.pk)
                            result['more'] = result['state'] == 'confirmed'
                            return result
                    if previous_attempt.state == 'confirmed':
                        return _response('uncertain', 'lifecycle_readback_required')
                    return _public(previous_attempt)
                from .plan_lifecycle_report_sync import report_sync_blocker
                blocker = report_sync_blocker(order)
                if blocker:
                    return _response('blocked', blocker)
                target = {**target, 'task_status': state}
                result = finalize_task(order, kind, target, actor_id, reason, context=action_context,
                                       transport_factory=transport_factory)
                result['more'] = result['state'] == 'confirmed'
                return result
        except PlanTransportError as error:
            return _response('blocked', error.code if error.code == 'permission_required'
                             else 'previous_order_unverified')
        rejected = order.lifecycle_actions.filter(kind='close', state='rejected', attempt=1).first()
        if rejected:
            warnings.add('previous_close_failed')
            continue
        if monotonic() - started >= SHIFT_TIME_BUDGET_SECONDS:
            return _response('blocked', 'shift_time_budget')
        result = execute_order_action(order, 'close', actor_id, reason,
            context=action_context, transport_factory=transport_factory)
        if result['state'] == 'rejected' and result['code'] == 'close_rejected':
            warnings.add('previous_close_failed')
        result['more'] = result['state'] == 'confirmed' or result['code'] == 'close_rejected'
        if warnings:
            result['warnings'] = sorted(warnings)
        return result
    if not auto_start_enabled():
        return {**_response('complete', 'auto_start_disabled'), 'warnings': sorted(warnings)}
    plans = list(ProductionPlan.objects.filter(plan_date=day, plan_type=plan_type, machine_name=machine)
                 .order_by('sequence', 'id')[:2])
    if not plans:
        return {**_response('complete', 'shift_complete'), 'warnings': sorted(warnings)}
    candidates = [order for order in orders_for(day, plan_type, machine) if str(plans[0].work_uid) in order.members]
    order = max(candidates, key=lambda row: row.created_at) if candidates else None
    if order is None or not order.mes_id:
        stale = any(row.mes_id and row.approved_snapshot.get('sequence') == plans[0].sequence
                    for row in orders_for(day, plan_type, machine))
        return _response('blocked', 'plan_changed' if stale else 'current_order_not_dispatched')
    if (not same_target(plans[0], order.approved_snapshot)
            or order.approved_snapshot.get('versions', {}).get(str(plans[0].work_uid)) != plans[0].work_version):
        return _response('blocked', 'plan_changed')
    if PlanOrderAction.objects.filter(order=order, kind='start', state='confirmed').exists():
        return _response('complete', 'shift_complete')
    result = execute_order_action(order, 'start', actor_id, reason,
        context={**action_context, 'start_mode': 'first'}, transport_factory=transport_factory)
    result['more'] = False
    if warnings:
        result['warnings'] = sorted(warnings | set(result.get('warnings', ())))
    return result


def run_automatic_shift(*, now=None):
    if getattr(settings, 'MES_SHIFT_AUTOMATION_ENABLED', False) is not True:
        return {'state': 'disabled'}
    if not writes_enabled() or not pilot_machines() or getattr(settings, 'MES_TASK_ACTIONS_ENABLED', False) is not True:
        return {'state': 'disabled'}
    actor_id = getattr(settings, 'MES_SHIFT_AUTOMATION_ACTOR_ID', 0)
    actor = get_user_model().objects.filter(pk=actor_id, is_active=True, is_superuser=True).first()
    local = (now or timezone.now()).astimezone(SHANGHAI)
    if actor is None or local.hour != 8:
        return {'state': 'not_due'}
    day = business_date(now)
    result = []
    machines = list(ProductionPlan.objects.filter(plan_date=day, machine_name__in=pilot_machines())\
        .order_by('plan_type', 'machine_name').values_list('plan_type', 'machine_name').distinct()[:MAX_SCOPE])
    prior = prior_order_query(day).filter(approved_snapshot__machine_name__in=pilot_machines())
    prior_machines = prior.order_by().values_list('plan_type', 'approved_snapshot__machine_name').distinct()[:MAX_SCOPE]
    machines = sorted(set(machines) | set(prior_machines))
    if not machines:
        return {'state': 'processed', 'results': []}
    # Rotate the bounded cohort so an unavailable first machine cannot starve
    # the rest. Refresh the key after each completed step or explicit close rejection.
    offset = (local.minute // 5 * 3) % len(machines)
    active = (machines[offset:] + machines[:offset])[:3]
    started = monotonic()
    while active and len(result) < SHIFT_STEP_LIMIT and monotonic() - started < SHIFT_TIME_BUDGET_SECONDS:
        plan_type, machine = active.pop(0)
        try:
            outcome = shift_step(day, plan_type, machine, shift_key(day, plan_type, machine), actor.pk,
                '승인된 자동 교대 / 已批准的自动交班')
        except (WorkflowConflict, PlanTransportError) as error:
            outcome = _response('blocked', 'permission_required' if getattr(error, 'code', '') == 'permission_required'
                else 'automatic_shift_review_required')
        result.append(outcome)
        if outcome.get('more') and (outcome['state'] == 'confirmed' or outcome.get('code') == 'close_rejected'):
            active.append((plan_type, machine))
    return {'state': 'processed', 'results': result}
