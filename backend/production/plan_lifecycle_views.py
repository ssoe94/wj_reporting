"""DB-only tracking GET; explicit, bounded lifecycle commands on POST."""
from datetime import date, time, timedelta
from decimal import Decimal
from uuid import UUID

from django.conf import settings
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import PlanOrderAction, PlanWorkOrder, ProductionPlan
from .permissions import user_can_edit_plan, user_can_view_plan
from .plan_daily_orders import machine_allowed, pilot_machines
from .plan_lifecycle import (PENDING, MAX_SCOPE, approve_finish, auto_start_enabled, business_date,
    can_approve_finish, change_day_allowed, desired_intent, execute_order_action, finish_approval_key,
    next_day_changes_enabled, orders_for, prior_order_query, recheck_action, same_target, shift_key_data, shift_step)
from .plan_lifecycle_changes import approve_removed, can_approve_removed, removed_approval_key, removed_step
from .plan_lifecycle_transport import PlanLifecycleTransport
from .plan_lifecycle_report_sync import late_report_order_ids, report_sync_ready_order_ids
from .plan_lifecycle_tracking import read_tracking_rows
from .plan_service_transport import PlanMesServiceTransport, dispatch_service_batch, writes_enabled
from .plan_workflow import SHANGHAI, WorkflowConflict, digest, prepare, preview, snapshot, text
from .plan_workflow_read_context import PlanWorkflowReadContext
from .plan_workflow_transport import PlanTransportError


def _scope(data):
    try:
        day = date.fromisoformat(data.get('date', ''))
        if not 2000 <= day.year <= 2100 or data.get('plan_type') not in ('injection', 'machining'):
            raise ValueError()
        return day, data['plan_type']
    except (ValueError, TypeError, AttributeError):
        raise ValidationError('Select one business date and plan type.') from None


def _action_key(order, actions, plans):
    return digest({'order': str(order.pk), 'version': order.version,
        'plans': [(str(plan.work_uid), plan.work_version) for plan in plans if str(plan.work_uid) in order.members],
        'actions': [(str(action.pk), action.state, action.updated_at.isoformat()) for action in actions]})


def _start_recovery(plan, orders):
    if plan is None:
        return None
    matching = [order for order in orders if str(plan.work_uid) in order.members
                and order.approved_snapshot.get('sequence') == plan.sequence]
    slot = [order for order in orders if order.approved_snapshot.get('sequence') == plan.sequence]
    if any(order.mes_id and same_target(plan, order.approved_snapshot)
           and order.approved_snapshot.get('versions', {}).get(str(plan.work_uid)) == plan.work_version
           for order in matching):
        return None
    if any(order.mes_id for order in slot + matching):
        return 'plan_changed'
    return None


def _next_day_preparation(day, plan_type, selected_context, selected_orders, *, now=None):
    now = (now or timezone.now()).astimezone(SHANGHAI)
    current = business_date(now)
    tomorrow = current + timedelta(days=1)
    if day not in (current, tomorrow):
        return None
    cutoff = getattr(settings, 'MES_NEXT_DAY_PREPARATION_WARN_AT', '07:30')
    try:
        warn_at = time.fromisoformat(cutoff)
        if warn_at.tzinfo is not None or warn_at >= time(8):
            raise ValueError
    except (ValueError, TypeError):
        warn_at = time(7, 30)
    context = selected_context if day == tomorrow else PlanWorkflowReadContext(tomorrow, tomorrow, plan_type)
    orders = selected_orders if day == tomorrow else orders_for(tomorrow, plan_type)
    machines = {}
    by_machine = {}
    for order in orders:
        by_machine.setdefault(order.approved_snapshot['machine_name'], []).append(order)
    for plan in sorted(context.plans, key=lambda row: (row.machine_name, row.sequence, row.pk)):
        machines.setdefault(plan.machine_name, plan)
    rows = []
    for machine, plan in machines.items():
        related = by_machine.get(machine, [])
        candidates = [order for order in related if str(plan.work_uid) in order.members
                      and same_target(plan, order.approved_snapshot)]
        order = max(candidates, key=lambda item: (item.created_at, str(item.pk)), default=None)
        material = context.approval(plan) is not None
        created = bool(order and order.mes_id)
        dispatched = bool(created and order.dispatch_state == 'confirmed')
        recovery = _start_recovery(plan, related)
        rows.append({'machine_name': machine, 'sequence': plan.sequence, 'part_no': plan.part_no,
            'work_order_code': order.code if order else None, 'material_confirmed': material,
            'order_created': created, 'dispatch_confirmed': dispatched,
            'warning': now.date() == tomorrow and now.time() >= warn_at and (not dispatched or not material or bool(recovery)),
            'recovery_code': recovery})
    return {'business_date': tomorrow.isoformat(), 'warning_after': warn_at.strftime('%H:%M'), 'rows': rows}


def _next_day_replace_guard(day, plan_type, group, actor_id):
    if day == business_date():
        return
    if not change_day_allowed(day):
        raise WorkflowConflict('current_business_date_required')
    base_code = group['daily_code']
    # A generated replacement suffix belongs to the same physical slot.
    prefix = base_code.rsplit('-R', 1)[0] if base_code.rsplit('-R', 1)[-1].isdigit() else base_code
    for old in orders_for(day, plan_type):
        same_slot = old.code == prefix or old.code.startswith(prefix + '-R')
        if not (same_slot or set(old.members) & set(group['members'])):
            continue
        if not old.mes_id and not old.requests.filter(attempt__gt=0).exists():
            continue
        if not old.mes_id:
            raise WorkflowConflict('lifecycle_readback_required')
        transport = PlanLifecycleTransport(actor_id=actor_id)
        core = transport.read_core(old)
        targets = transport.read_finalize_tasks(old)
        if (not core.get('schedule_matches') or core.get('order_status') != 5 or not core.get('all_outputs_zero_report')
                or any(row['task_status'] != 5 for row in targets)):
            raise WorkflowConflict('next_day_task_not_pending')


def tracking_payload(day, plan_type, user):
    context = PlanWorkflowReadContext(day, day, plan_type)
    if context.truncated or len(context.plans) > MAX_SCOPE:
        raise WorkflowConflict('lifecycle_scope_truncated')
    plans = context.plans
    groups = preview(day, day, plan_type, context)
    groups_by_uid = {group['members'][0]: group for group in groups}
    orders = orders_for(day, plan_type)
    backlog_query = prior_order_query(day, plan_type)
    backlog_count = backlog_query.count()
    previous = list(backlog_query.select_related('tracking_snapshot')[:MAX_SCOPE])
    actions = list(PlanOrderAction.objects.filter(order__in=orders + previous)
        .select_related('order').order_by('-created_at', '-uid'))
    previous_pending = {action.order_id for action in actions if action.business_date == day
        and action.state in (*PENDING, 'blocked')}
    shown_orders = orders + [order for order in previous if order.pk in previous_pending]
    rows = read_tracking_rows(shown_orders)
    from .plan_flow_evidence import timeline_events
    timelines = timeline_events(shown_orders)
    by_uid = {str(order.pk): order for order in shown_orders}
    per_order = {order.pk: [] for order in orders + previous}
    for action in actions:
        per_order[action.order_id].append(action)
    editable = bool(user.is_active and user_can_edit_plan(user, plan_type))
    write_enabled = writes_enabled() and bool(pilot_machines())
    task_enabled = getattr(settings, 'MES_TASK_ACTIONS_ENABLED', False) is True
    current = day == business_date()
    can_change_day = change_day_allowed(day)
    late = late_report_order_ids(orders + previous)
    synced = report_sync_ready_order_ids(previous)
    backlog = []
    for order in previous:
        history = per_order[order.pk]
        latest = history[0] if history else None
        close = next((item for item in history if item.kind == 'close' and item.state == 'rejected'), None)
        approval = next((item for item in history if can_approve_finish(item)), None)
        reason = (latest.evidence.get('code') if latest else None) or (
            'report_sync_pending' if order.mes_id and order.pk not in synced else 'previous_order_unverified')
        allowed = editable and write_enabled and task_enabled and current and machine_allowed(
            order.approved_snapshot['machine_name'])
        row = {'order_uid': str(order.pk), 'work_order_code': order.code,
            'business_date': order.approved_snapshot['planned_start'][:10],
            'machine_name': order.approved_snapshot['machine_name'], 'part_no': order.approved_snapshot['part_no'],
            'reason_code': reason, 'failed_reason': close.evidence.get('failed_reason') if close else None,
            'action_uid': str(latest.pk) if latest else None,
            'can_recheck': bool(editable and latest and (current or latest.business_date == day)
                and (latest.state in PENDING
                or latest.evidence.get('code') == 'mes_confirmation_required')),
            'late_progress_report': order.pk in late, 'review': None}
        if approval and allowed:
            row['review'] = {'key': finish_approval_key(approval), 'action_uid': str(approval.pk),
                'task_code': approval.intent['task']['task_code'], 'reason_code': approval.evidence['code'],
                'reported_quantity': approval.evidence.get('before', {}).get('reported_quantity')}
        backlog.append(row)
    changes = []
    for row in rows:
        order = by_uid[row['order_uid']]
        row['stage_events'] = timelines[order.pk]
        row['mes_id'] = str(order.mes_id) if order.mes_id else None
        row['actual_started_at'] = order.actual_started_at.isoformat() if order.actual_started_at else None
        if order.pk in late:
            row['warnings'] = sorted(set(row['warnings']) | {'late_progress_report'})
        history = per_order[order.pk]
        latest = history[0] if history else None
        pending = next((item for item in history if item.state in PENDING or item.attempt and item.state != 'confirmed'), None)
        matching = next((plan for plan in plans if str(plan.work_uid) in order.members and same_target(plan, order.approved_snapshot)), None)
        key = _action_key(order, history, plans)
        row.update(start_key=key, action_uid=str(pending.pk) if pending else str(latest.pk) if latest else None,
            can_recheck=bool(editable and (pending or latest and latest.state == 'blocked')),
            can_start=bool(editable and write_enabled and task_enabled and current and machine_allowed(row['machine_name'])
                and matching and order.dispatch_state == 'confirmed' and pending is None
                and not any(action.kind == 'start' and action.state == 'confirmed' for action in history)
                and row['stage'] == 'dispatched'
                and order.approved_snapshot.get('versions', {}).get(str(matching.work_uid)) == matching.work_version))
        if order not in orders:
            continue
        kind = None
        blockers = []
        if matching is None and order.mes_id:
            kind = 'removed'
            if not current and (row['stage'] in ('started', 'finished')
                                or row['reported_quantity'] is not None and Decimal(row['reported_quantity']) > 0):
                blockers.append('next_day_task_not_pending')
        elif matching is not None and order.mes_id and Decimal(snapshot(matching)['planned_quantity']) != Decimal(order.approved_snapshot['quantity']):
            kind = 'quantity'
            if context.approval(matching) is None:
                blockers.append('material_confirmation')
        if kind:
            if pending and (kind != 'removed' or pending.state in PENDING):
                blockers.append('lifecycle_readback_required')
            if kind == 'removed' and not task_enabled:
                blockers.append('task_actions_disabled')
            if not can_change_day:
                blockers.append('current_business_date_required')
            if not write_enabled or not machine_allowed(row['machine_name']):
                blockers.append('pilot_disabled')
            if kind == 'removed' and row['stage'] in ('closed', 'complete'):
                continue
            review = None
            if kind == 'removed' and current and editable and not blockers:
                approval = next((item for item in history if can_approve_removed(item, history)), None)
                if approval:
                    target = approval.intent.get('task') or {}
                    review = {'action_uid': str(approval.pk), 'key': removed_approval_key(approval),
                        'task_code': target.get('task_code') or order.code, 'reason_code': 'reported_removed_order',
                        'reported_quantity': approval.evidence.get('after', {}).get('reported_quantity')}
                    blockers.append('reported_removed_order')
            changes.append({'key': digest({'order': key, 'kind': kind}), 'kind': kind,
                'order_uid': str(order.pk), 'plan_uid': str(matching.work_uid) if matching else None,
                'expected_versions': {str(matching.work_uid): matching.work_version} if matching else {},
                'machine_name': row['machine_name'], 'part_no': row['part_no'],
                'can_execute': editable and not blockers, 'blockers': blockers, 'review': review,
                'action_uid': row['action_uid'], 'can_recheck': row['can_recheck']})
    for plan in plans:
        candidates = [order for order in orders if str(plan.work_uid) in order.members and same_target(plan, order.approved_snapshot)]
        if candidates:
            continue
        approved = context.approval(plan)
        group = groups_by_uid[str(plan.work_uid)]
        rows.append({'uid': 'plan:' + str(plan.work_uid), 'order_uid': None, 'plan_uid': str(plan.work_uid),
            'work_order_code': group.get('daily_code'), 'machine_name': plan.machine_name, 'sequence': plan.sequence,
            'part_no': plan.part_no, 'stage': 'material' if approved else 'draft',
            'reported_quantity': None, 'inbound_quantity': None, 'estimated_quantity': None,
            'first_qc': None, 'patrol': None, 'warnings': list(group['blockers']), 'observed_at': None,
            'can_start': False, 'start_key': '', 'can_recheck': False, 'action_uid': None})
        blockers = list(group['blockers'])
        if not can_change_day:
            blockers.append('current_business_date_required')
        if not write_enabled or not machine_allowed(plan.machine_name):
            blockers.append('pilot_disabled')
        changes.append({'key': digest({'plan': str(plan.work_uid), 'version': plan.work_version, 'preview': group['key']}),
            'kind': 'replace' if any(str(plan.work_uid) in order.members for order in orders) else 'create',
            'order_uid': None, 'plan_uid': str(plan.work_uid), 'machine_name': plan.machine_name, 'part_no': plan.part_no,
            'can_execute': editable and not blockers, 'blockers': sorted(set(blockers))})
    old_machines = set(backlog_query.order_by().values_list('approved_snapshot__machine_name', flat=True).distinct())
    machines = sorted({plan.machine_name for plan in plans} | old_machines)
    shift_machines = []
    for machine in machines:
        blockers = []
        if not current:
            blockers.append('current_business_date_required')
        if not write_enabled or not machine_allowed(machine):
            blockers.append('pilot_disabled')
        if not task_enabled:
            blockers.append('task_actions_disabled')
        machine_orders = [order for order in orders + previous if order.approved_snapshot['machine_name'] == machine]
        if backlog_count > MAX_SCOPE:
            machine_orders = [order for order in orders if order.approved_snapshot['machine_name'] == machine]
            machine_orders.extend(backlog_query.filter(approved_snapshot__machine_name=machine)[:MAX_SCOPE])
            machine_actions = list(PlanOrderAction.objects.filter(order__in=machine_orders))
        else:
            machine_ids = {order.pk for order in machine_orders}
            machine_actions = [action for action in actions if action.order_id in machine_ids]
        machine_plans = [plan for plan in plans if plan.machine_name == machine]
        first = min(machine_plans, key=lambda plan: (plan.sequence, plan.pk), default=None)
        shift_machines.append({'machine_name': machine, 'key': shift_key_data(machine_orders, machine_plans, machine_actions),
            'can_execute': editable and not blockers, 'blockers': blockers,
            'start_recovery_code': _start_recovery(first, [order for order in orders
                if order.approved_snapshot['machine_name'] == machine]) if current else None})
    return {'business_date': day.isoformat(), 'current_business_date': business_date().isoformat(),
        'can_operate': editable, 'write_enabled': write_enabled, 'task_actions_enabled': task_enabled,
        'automation_enabled': getattr(settings, 'MES_SHIFT_AUTOMATION_ENABLED', False) is True,
        'rows': sorted(rows, key=lambda row: (row['machine_name'], row['sequence'], row['uid'])),
        'auto_start_enabled': auto_start_enabled(),
        'next_day_changes_enabled': next_day_changes_enabled(),
        'next_day_preparation': _next_day_preparation(day, plan_type, context, orders),
        'shift': {'machines': shift_machines}, 'changes': changes,
        'backlog': {'count': backlog_count, 'oldest_date': backlog[0]['business_date'] if backlog else None,
                    'rows': backlog, 'truncated': backlog_count > len(backlog)}}


def apply_change(day, plan_type, key, actor, reason):
    current = tracking_payload(day, plan_type, actor)
    item = next((item for item in current['changes'] if item['key'] == key), None)
    if item is None or not item['can_execute']:
        raise WorkflowConflict('plan_changed')
    if item['order_uid']:
        order = PlanWorkOrder.objects.get(pk=item['order_uid'])
        if item['kind'] == 'quantity':
            wanted = desired_intent(order)
            if wanted['versions'] != item['expected_versions']:
                raise WorkflowConflict('plan_changed')
            return execute_order_action(order, 'update_quantity', actor.pk, reason,
                context={'date': day.isoformat(), 'mode': 'quantity'}, wanted=wanted)
        return removed_step(order, day, actor.pk, reason)
    groups = preview(day, day, plan_type)
    group = next((group for group in groups if group['members'] == [item['plan_uid']]), None)
    if group is None:
        raise WorkflowConflict('plan_changed')
    uid = item['plan_uid']
    if digest({'plan': uid, 'version': group['versions'][uid], 'preview': group['key']}) != key:
        raise WorkflowConflict('plan_changed')
    try:
        _next_day_replace_guard(day, plan_type, group, actor.pk)
    except (PlanTransportError, WorkflowConflict) as error:
        code = error.code if isinstance(error, PlanTransportError) else str(error.detail)
        return {'state': 'blocked', 'code': code, 'action_uid': None, 'more': False}
    rows = prepare(day, day, plan_type, [group['key']], actor)
    if len(rows) != 1 or not rows[0].get('uid') or rows[0].get('blockers'):
        return {'state': 'blocked', 'code': 'material_confirmation', 'action_uid': None, 'more': False}
    results = dispatch_service_batch([rows[0]['uid']], lambda _uid: PlanMesServiceTransport(actor_id=actor.pk))
    result = results[0]
    confirmed = result.get('state') in ('created', 'already_exists') and result.get('dispatch_state') == 'confirmed'
    permission_needed = 'permission_required' in [*result.get('blockers', []), *result.get('dispatch_blockers', [])]
    return {'state': 'confirmed' if confirmed else 'uncertain' if result.get('state') in ('uncertain', 'sending', 'review')
            or result.get('dispatch_state') in ('uncertain', 'sending') else 'blocked',
            'code': 'confirmed' if confirmed else 'permission_required' if permission_needed else 'creation_or_dispatch_requires_review',
            'action_uid': None, 'more': False}


class PlanLifecycleView(APIView):
    permission_classes = [IsAuthenticated]
    http_method_names = ['get', 'post', 'options']

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response['Cache-Control'] = 'private, no-store'
        return response

    def get(self, request):
        day, plan_type = _scope(request.query_params)
        if not request.user.is_active or not user_can_view_plan(request.user, plan_type):
            raise PermissionDenied()
        return Response(tracking_payload(day, plan_type, request.user))

    def post(self, request):
        day, plan_type = _scope(request.data)
        if not request.user.is_active or not user_can_edit_plan(request.user, plan_type):
            raise PermissionDenied()
        action = request.data.get('action')
        if action == 'recheck':
            try:
                record = PlanOrderAction.objects.select_related('order').get(pk=UUID(request.data.get('action_uid', '')),
                    order__plan_type=plan_type)
                order_day = date.fromisoformat(record.order.approved_snapshot['planned_start'][:10])
                if record.business_date != day and order_day != day and not (
                        day == business_date() and order_day < day and record.order.approved_snapshot.get('daily_order') is True):
                    raise ValueError()
            except (ValueError, TypeError, PlanOrderAction.DoesNotExist):
                raise WorkflowConflict('Action is outside the selected date.') from None
            return Response(recheck_action(record, request.user.pk))
        reason = text(request.data.get('reason'), 500)
        if day != business_date() and not (action == 'apply_change' and change_day_allowed(day)):
            raise WorkflowConflict('current_business_date_required')
        if action == 'shift':
            return Response(shift_step(day, plan_type, text(request.data.get('machine_name')),
                request.data.get('key'), request.user.pk, reason))
        if action in ('approve_finish', 'approve_removed'):
            try:
                record = PlanOrderAction.objects.select_related('order').get(
                    pk=UUID(request.data.get('action_uid', '')), order__plan_type=plan_type)
            except (ValueError, TypeError, AttributeError, PlanOrderAction.DoesNotExist):
                raise WorkflowConflict('plan_changed') from None
            approve = approve_removed if action == 'approve_removed' else approve_finish
            return Response(approve(record, request.data.get('order_uid'), day,
                                    request.data.get('key'), request.user.pk, reason))
        if action == 'apply_change':
            return Response(apply_change(day, plan_type, request.data.get('key'), request.user, reason))
        if action == 'start':
            payload = tracking_payload(day, plan_type, request.user)
            row = next((row for row in payload['rows'] if row['order_uid'] == request.data.get('order_uid')), None)
            if row is None or not row['can_start'] or row['start_key'] != request.data.get('key'):
                raise WorkflowConflict('plan_changed')
            order = PlanWorkOrder.objects.get(pk=row['order_uid'])
            return Response(execute_order_action(order, 'start', request.user.pk, reason,
                context={'date': day.isoformat(), 'mode': 'shift', 'start_mode': 'next'}))
        raise ValidationError('Invalid lifecycle action.')
