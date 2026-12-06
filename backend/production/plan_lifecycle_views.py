"""DB-only tracking GET; explicit, bounded lifecycle commands on POST."""
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

from django.conf import settings
from django.db.models import Prefetch
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import PlanOrderAction, PlanWorkOrder, ProductionPlan
from .permissions import user_can_edit_plan, user_can_view_plan
from .plan_daily_orders import machine_allowed, pilot_machines
from .plan_lifecycle import (PENDING, MAX_SCOPE, business_date, current_plan, desired_intent,
    execute_order_action, orders_for, recheck_action, same_target, shift_key_data, shift_step)
from .plan_lifecycle_tracking import read_tracking_rows
from .plan_service_transport import PlanMesServiceTransport, dispatch_service_batch, writes_enabled
from .plan_workflow import WorkflowConflict, digest, prepare, preview, snapshot, text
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


def tracking_payload(day, plan_type, user):
    context = PlanWorkflowReadContext(day, day, plan_type)
    if context.truncated or len(context.plans) > MAX_SCOPE:
        raise WorkflowConflict('lifecycle_scope_truncated')
    plans = context.plans
    groups = preview(day, day, plan_type, context)
    groups_by_uid = {group['members'][0]: group for group in groups}
    orders = orders_for(day, plan_type)
    previous = orders_for(day - timedelta(days=1), plan_type)
    actions = list(PlanOrderAction.objects.filter(order__in=orders + previous).order_by('-created_at', '-uid'))
    previous_pending = {action.order_id for action in actions if action.business_date == day
        and action.state in (*PENDING, 'blocked')}
    shown_orders = orders + [order for order in previous if order.pk in previous_pending]
    rows = read_tracking_rows(shown_orders)
    by_uid = {str(order.pk): order for order in shown_orders}
    per_order = {order.pk: [] for order in orders + previous}
    for action in actions:
        per_order[action.order_id].append(action)
    editable = bool(user.is_active and user_can_edit_plan(user, plan_type))
    write_enabled = writes_enabled() and bool(pilot_machines())
    task_enabled = getattr(settings, 'MES_TASK_ACTIONS_ENABLED', False) is True
    current = day == business_date()
    changes = []
    for row in rows:
        order = by_uid[row['order_uid']]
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
            if row['reported_quantity'] is not None and Decimal(row['reported_quantity']) > 0:
                blockers.append('reported_removed_order')
        elif matching is not None and order.mes_id and Decimal(snapshot(matching)['planned_quantity']) != Decimal(order.approved_snapshot['quantity']):
            kind = 'quantity'
            if context.approval(matching) is None:
                blockers.append('material_confirmation')
        if kind:
            if pending:
                blockers.append('lifecycle_readback_required')
            if kind == 'removed' and not task_enabled:
                blockers.append('task_actions_disabled')
            if not current:
                blockers.append('current_business_date_required')
            if not write_enabled or not machine_allowed(row['machine_name']):
                blockers.append('pilot_disabled')
            if kind == 'removed' and row['stage'] in ('closed', 'complete'):
                continue
            changes.append({'key': digest({'order': key, 'kind': kind}), 'kind': kind,
                'order_uid': str(order.pk), 'plan_uid': str(matching.work_uid) if matching else None,
                'expected_versions': {str(matching.work_uid): matching.work_version} if matching else {},
                'machine_name': row['machine_name'], 'part_no': row['part_no'],
                'can_execute': editable and not blockers, 'blockers': blockers})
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
        if not current:
            blockers.append('current_business_date_required')
        if not write_enabled or not machine_allowed(plan.machine_name):
            blockers.append('pilot_disabled')
        changes.append({'key': digest({'plan': str(plan.work_uid), 'version': plan.work_version, 'preview': group['key']}),
            'kind': 'replace' if any(str(plan.work_uid) in order.members for order in orders) else 'create',
            'order_uid': None, 'plan_uid': str(plan.work_uid), 'machine_name': plan.machine_name, 'part_no': plan.part_no,
            'can_execute': editable and not blockers, 'blockers': sorted(set(blockers))})
    machines = sorted({plan.machine_name for plan in plans} | {order.approved_snapshot['machine_name'] for order in previous})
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
        machine_ids = {order.pk for order in machine_orders}
        shift_machines.append({'machine_name': machine, 'key': shift_key_data(machine_orders,
            [plan for plan in plans if plan.machine_name == machine],
            [action for action in actions if action.order_id in machine_ids]),
            'can_execute': editable and not blockers, 'blockers': blockers})
    return {'business_date': day.isoformat(), 'current_business_date': business_date().isoformat(),
        'can_operate': editable, 'write_enabled': write_enabled, 'task_actions_enabled': task_enabled,
        'automation_enabled': getattr(settings, 'MES_SHIFT_AUTOMATION_ENABLED', False) is True,
        'rows': sorted(rows, key=lambda row: (row['machine_name'], row['sequence'], row['uid'])),
        'shift': {'machines': shift_machines}, 'changes': changes}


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
        return execute_order_action(order, 'close', actor.pk, reason,
            context={'date': day.isoformat(), 'mode': 'removed'})
    groups = preview(day, day, plan_type)
    group = next((group for group in groups if group['members'] == [item['plan_uid']]), None)
    if group is None:
        raise WorkflowConflict('plan_changed')
    uid = item['plan_uid']
    if digest({'plan': uid, 'version': group['versions'][uid], 'preview': group['key']}) != key:
        raise WorkflowConflict('plan_changed')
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
                if record.business_date != day and date.fromisoformat(record.order.approved_snapshot['planned_start'][:10]) != day:
                    raise ValueError()
            except (ValueError, TypeError, PlanOrderAction.DoesNotExist):
                raise WorkflowConflict('Action is outside the selected date.') from None
            return Response(recheck_action(record, request.user.pk))
        reason = text(request.data.get('reason'), 500)
        if day != business_date():
            raise WorkflowConflict('current_business_date_required')
        if action == 'shift':
            return Response(shift_step(day, plan_type, text(request.data.get('machine_name')),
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
