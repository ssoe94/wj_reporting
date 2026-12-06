"""Explicit daily shift/change commands with durable pre-write reservations."""
from copy import deepcopy
from datetime import date, datetime, timedelta
from decimal import Decimal
from time import monotonic
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.utils import timezone

from .models import (PlanMaterialApproval, PlanMesRequest, PlanOrderAction, PlanOrderActionEvent,
                     PlanOrderObservation, PlanWorkOrder, PlanWorkRevision, ProductionPlan)
from .permissions import user_can_edit_plan
from .plan_daily_orders import machine_allowed, pilot_machines
from .plan_lifecycle_transport import PlanLifecycleTransport
from .plan_service_transport import writes_enabled
from .plan_workflow import (SHANGHAI, WorkflowConflict, _intent, digest, lock_type, prepare,
                            preview, setup_snapshot, snapshot)
from .plan_workflow_transport import PlanTransportError
from .mes_task_actions import ActionItem, _task_body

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


def _day(order):
    return date.fromisoformat(order.approved_snapshot['planned_start'][:10])


def _public(action, *, more=False):
    return {'state': action.state, 'code': action.evidence.get('code', action.state),
            'action_uid': str(action.pk), 'more': bool(more and action.state == 'confirmed')}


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
    if plan is None or plan.plan_date != business_date():
        raise WorkflowConflict('current_business_date_required')
    previous = order.approved_snapshot
    if not same_target(plan, previous):
        raise WorkflowConflict('work_target_changed_review')
    approved = PlanMaterialApproval.objects.filter(revision__work_id=plan.work_uid,
        revision__version=plan.work_version).select_related('revision').order_by('-id').first()
    if approved is None or approved.revision.snapshot != snapshot(plan):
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
        if plan is None or not PlanWorkRevision.objects.filter(work_id=uid, version=version,
                fingerprint=digest(snapshot(plan)), work__active=True).exists():
            return False
    return bool(intent.get('versions'))


def _validate_context(order, kind, context, wanted):
    selected = date.fromisoformat(context['date'])
    if selected != business_date():
        raise WorkflowConflict('current_business_date_required')
    if context.get('plan_scope') is not None and context['plan_scope'] != plan_scope(
            selected, order.plan_type, context.get('machine_name', order.approved_snapshot['machine_name'])):
        raise WorkflowConflict('plan_changed')
    if kind in ('start', 'update_quantity'):
        if _day(order) != selected or not _plan_matches(wanted):
            raise WorkflowConflict('plan_changed')
    elif context.get('mode') == 'shift':
        if _day(order) != selected - timedelta(days=1):
            raise WorkflowConflict('previous_order_unverified')
    elif context.get('mode') == 'removed':
        plan = current_plan(order)
        unchanged = plan is not None and same_target(plan, order.approved_snapshot)
        if _day(order) != selected or unchanged:
            raise WorkflowConflict('plan_changed')
    else:
        raise WorkflowConflict('invalid_lifecycle_scope')


def _reserve(order, kind, actor_id, reason, context, wanted):
    if connection.in_atomic_block:
        raise WorkflowConflict('Lifecycle reservation must commit before MES IO.')
    with transaction.atomic():
        lock_type(order.plan_type)
        order = PlanWorkOrder.objects.select_for_update().get(pk=order.pk)
        actor = _authority(actor_id, order, kind)
        _validate_context(order, kind, context, wanted)
        key = digest({'order': str(order.pk), 'kind': kind,
            'target': wanted if kind == 'update_quantity' else 'once'})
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
                         'wanted': wanted, 'context': context}
        action.evidence = {'reservation': token, 'code': 'checking'}
        action.save()
        PlanOrderActionEvent.objects.create(action=action, state='checking', evidence={'reservation': token})
        return action, True


def _settle(action, state, code, core=None):
    with transaction.atomic():
        lock_type(action.order.plan_type)
        current = PlanOrderAction.objects.select_for_update().select_related('order').get(pk=action.pk)
        if current.evidence.get('reservation') != action.evidence.get('reservation') or current.state == 'confirmed':
            return current
        current.state = state
        current.evidence = {**current.evidence, 'code': code,
            **({'after': core} if core is not None else {})}
        current.save(update_fields=['state', 'evidence', 'updated_at'])
        if state == 'confirmed' and current.kind == 'update_quantity':
            order = current.order
            if order.version == current.intent['order_version'] and digest(order.approved_snapshot) == current.intent['order_digest']:
                order.approved_snapshot = current.intent['wanted']
                order.version += 1
                order.save(update_fields=['approved_snapshot', 'version'])
        if core is not None and current.order.version in (current.intent['order_version'], current.intent['order_version'] + (current.kind == 'update_quantity')):
            # Show the fresh stage immediately. Core reads do not establish QC
            # or a causal receipt, so those dimensions wait for the bounded cron.
            PlanOrderObservation.objects.update_or_create(order=current.order, defaults={
                'order_version': current.order.version,
                'payload': {**core, 'first_qc': None, 'patrol': None, 'inbound_record_verified': False}})
        PlanOrderActionEvent.objects.create(action=current, state=state, evidence={'code': code, **({'after': core} if core else {})})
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
        current.attempt, current.state = 1, 'sending'
        current.evidence = {**current.evidence, 'code': 'sending', 'payload': payload, 'before': before}
        current.save(update_fields=['attempt', 'state', 'evidence', 'updated_at'])
        PlanOrderActionEvent.objects.create(action=current, state='sending', evidence={'payload': payload, 'before': before})
        return current


def _desired(action, core):
    if action.kind == 'update_quantity':
        return core.get('planned_quantity') is not None and Decimal(core['planned_quantity']) == Decimal(action.intent['wanted']['quantity'])
    return {'start': core.get('task_status') == 2, 'finish': core.get('task_status') in (4, 5),
            'close': core.get('order_status') == 5}[action.kind]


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
    previous = orders_for(day - timedelta(days=1), order.plan_type, machine)
    for other in previous:
        if not other.mes_id:
            if other.requests.filter(attempt__gt=0).exists():
                raise WorkflowConflict('previous_order_unverified')
            continue
        base = transport.read_base(other.code, other.mes_id)
        if not isinstance(base.get('status'), dict) or base['status'].get('code') != 5:
            raise WorkflowConflict('previous_order_unverified')
    for other in today_orders:
        if other.pk == order.pk or not other.mes_id:
            continue
        base = transport.read_base(other.code, other.mes_id)
        if (base.get('status') or {}).get('code') == 5:
            continue
        state = transport.read_core(other).get('task_status')
        if state in (2, 3) or other.approved_snapshot.get('sequence', 0) < intent['sequence'] and state not in (4, 5):
            raise WorkflowConflict('earlier_sequence_running')


def execute_order_action(order, kind, actor_id, reason, *, context, wanted=None, transport_factory=PlanLifecycleTransport):
    wanted = wanted or deepcopy(order.approved_snapshot)
    context = deepcopy(context)
    if kind == 'start':
        context.setdefault('plan_scope', plan_scope(date.fromisoformat(context['date']),
            order.plan_type, order.approved_snapshot['machine_name']))
    action, admitted = _reserve(order, kind, actor_id, reason, context, wanted)
    if not admitted:
        return _public(action)
    transport = transport_factory(actor_id=actor_id)
    try:
        core = transport.read_core(action.order)
        if not core.get('schedule_matches'):
            raise WorkflowConflict('schedule_unverified')
        if _desired(action, core):
            return _public(_settle(action, 'confirmed', 'already_observed', core))
        if kind == 'start':
            if core.get('task_status') != 1:
                raise WorkflowConflict('task_not_pending')
            _start_prerequisites(action.order, transport, context.get('start_mode', 'next'))
            payload = _task_body(ActionItem('start', core['task_id'], core['task_code'], 0, 1,
                order.code, wanted['part_no']), reason, '', None, int(timezone.now().timestamp() * 1000))
        elif kind == 'finish':
            if core.get('task_status') not in (1, 2, 3):
                raise WorkflowConflict('task_finish_requires_review')
            payload = _task_body(ActionItem('finish', core['task_id'], core['task_code'], 0, core['task_status'],
                order.code, wanted['part_no']), reason, '', None, int(timezone.now().timestamp() * 1000))
        elif kind == 'close':
            if context.get('mode') == 'removed' and not core.get('all_outputs_zero_report'):
                raise WorkflowConflict('reported_removed_order')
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
        if code == 'permission_required':
            return _public(_settle(action, 'rejected', code))
        _settle(action, 'uncertain', code)
    try:
        after = transport.read_core(action.order)
        if _desired(action, after):
            return _public(_settle(action, 'confirmed', 'confirmed', after))
        return _public(_settle(action, 'uncertain', 'lifecycle_readback_required', after))
    except (PlanTransportError, WorkflowConflict) as error:
        code = 'permission_required' if getattr(error, 'code', '') == 'permission_required' else 'lifecycle_readback_required'
        return _public(_settle(action, 'uncertain', code))


def recheck_action(action, actor_id, *, transport_factory=PlanLifecycleTransport):
    # A lost response or process crash never authorizes sending again.
    if action.state == 'confirmed':
        return _public(action)
    if action.state == 'rejected' and action.evidence.get('code') == 'permission_required':
        return _public(action)
    if action.attempt == 0:
        return _public(_settle(action, 'blocked', 'no_write_attempted'))
    try:
        core = transport_factory(actor_id=actor_id).read_core(action.order)
        state = 'confirmed' if _desired(action, core) else 'uncertain'
        return _public(_settle(action, state, 'confirmed' if state == 'confirmed' else 'lifecycle_readback_required', core))
    except PlanTransportError as error:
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
    rows = orders_for(day - timedelta(days=1), plan_type, machine) + orders_for(day, plan_type, machine)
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
    previous = orders_for(day - timedelta(days=1), plan_type, machine)
    # Every previous order is finished before any previous order is closed.
    for kind in ('finish', 'close'):
        for order in previous:
            if not order.mes_id:
                if order.requests.filter(attempt__gt=0).exists():
                    return _response('blocked', 'previous_order_unverified')
                continue
            if PlanOrderAction.objects.filter(order=order, kind='close', state='confirmed').exists():
                continue
            if PlanOrderAction.objects.filter(order=order, kind=kind, state='confirmed').exists():
                continue
            if kind == 'finish':
                _authority(actor_id, order, kind)
                try:
                    base = transport_factory(actor_id=actor_id).read_base(order.code, order.mes_id)
                except PlanTransportError as error:
                    return _response('blocked', 'permission_required' if error.code == 'permission_required' else 'previous_order_unverified')
                if (base.get('status') or {}).get('code') == 5:
                    result = execute_order_action(order, 'close', actor_id, reason,
                        context=action_context, transport_factory=transport_factory)
                    result['more'] = result['state'] == 'confirmed'
                    return result
            result = execute_order_action(order, kind, actor_id, reason,
                context=action_context, transport_factory=transport_factory)
            result['more'] = result['state'] == 'confirmed'
            return result
    plans = list(ProductionPlan.objects.filter(plan_date=day, plan_type=plan_type, machine_name=machine)
                 .order_by('sequence', 'id')[:2])
    if not plans:
        return _response('blocked', 'current_order_not_dispatched')
    candidates = [order for order in orders_for(day, plan_type, machine) if str(plans[0].work_uid) in order.members]
    order = max(candidates, key=lambda row: row.created_at) if candidates else None
    if order is None or not order.mes_id:
        return _response('blocked', 'current_order_not_dispatched')
    if PlanOrderAction.objects.filter(order=order, kind='start', state='confirmed').exists():
        return _response('complete', 'shift_complete')
    result = execute_order_action(order, 'start', actor_id, reason,
        context={**action_context, 'start_mode': 'first'}, transport_factory=transport_factory)
    result['more'] = False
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
    if not machines:
        return {'state': 'processed', 'results': []}
    # Rotate the bounded cohort so an unavailable first machine cannot starve
    # the rest. Each next stage needs a new key and a confirmed prior result.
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
        if outcome['state'] == 'confirmed' and outcome['more']:
            active.append((plan_type, machine))
    return {'state': 'processed', 'results': result}
