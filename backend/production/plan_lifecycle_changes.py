"""Order-bound removal for current WJ plans and opted-in next-day changes."""

from django.conf import settings

from .models import PlanOrderAction
from .plan_lifecycle import (
    PENDING, _authority, _day, _final_task_result, _report_quantity, _reserve, _response,
    _validate_context, business_date, execute_order_action, finalize_task, finish_approval_key,
)
from .plan_lifecycle_transport import PlanLifecycleTransport
from .plan_workflow import WorkflowConflict, digest
from .plan_workflow_transport import PlanTransportError

REMOVED_REVIEW = 'reported_removed_order'


def can_approve_removed(action, history):
    if (action.kind != 'removed_review' or action.state != 'review'
            or _day(action.order) != business_date()
            or action.intent.get('order_version') != action.order.version
            or action.intent.get('order_digest') != digest(action.order.approved_snapshot)
            or any(item.state in PENDING for item in history)):
        return False
    target = action.intent.get('task')
    if target is None:
        return not any(item.kind == 'close' and item.attempt for item in history)
    return not any(item.kind == 'force_finish' and item.attempt
                   and (item.intent.get('task') or {}).get('task_id') == target['task_id'] for item in history)


def removed_approval_key(action):
    resume = action.order.lifecycle_actions.filter(kind='resume', state='confirmed',
        intent__source_uid=str(action.pk)).values_list('pk', flat=True).first()
    return digest({'review': finish_approval_key(action), 'resume': str(resume) if resume else None})


def validate_removed_approval(order, target, source_uid, context):
    source = PlanOrderAction.objects.filter(pk=source_uid, order=order,
        kind='removed_review', state='review', attempt=0).first()
    if (source is None or _day(order) != business_date()
            or source.intent.get('order_version') != order.version
            or source.intent.get('order_digest') != digest(order.approved_snapshot)
            or context.get('review_key') != removed_approval_key(source)):
        raise WorkflowConflict('plan_changed')
    source_target = source.intent.get('task')
    if (source_target is None) != (target is None) or target is not None and (
            {k: v for k, v in source_target.items() if k != 'task_status'} !=
            {k: v for k, v in target.items() if k != 'task_status'}):
        raise WorkflowConflict('plan_changed')
    quantity = _report_quantity(source.evidence.get('after', {}))
    if quantity is None or quantity <= 0:
        raise WorkflowConflict('report_quantity_changed')
    return quantity


def verify_removed_task(order, kind, target, core, context, source_uid):
    quantity = _report_quantity(core)
    if _day(order) > business_date() and (kind != 'cancel' or quantity != 0):
        raise WorkflowConflict('next_day_task_not_pending')
    if source_uid is not None:
        expected = validate_removed_approval(order, target, source_uid, context)
        if kind not in ('resume', 'force_finish') or quantity != expected:
            raise WorkflowConflict('report_quantity_changed')
        return
    if quantity != 0:
        raise WorkflowConflict(REMOVED_REVIEW if quantity is not None else 'report_quantity_unverified')
    if kind in ('resume', 'force_finish') and getattr(settings, 'MES_ZERO_REPORT_FORCE_FINISH', True) is not True:
        raise WorkflowConflict('zero_report_force_disabled')


def verify_removed_close(order, core, context):
    if core.get('all_outputs_zero_report') is True:
        return
    if _day(order) > business_date():
        raise WorkflowConflict('next_day_task_not_pending')
    quantity = _report_quantity(core)
    if quantity is None or quantity <= 0:
        raise WorkflowConflict('report_quantity_unverified')
    if context.get('close_review_uid'):
        if quantity != validate_removed_approval(order, None, context['close_review_uid'], context):
            raise WorkflowConflict('report_quantity_changed')
        return
    if not order.lifecycle_actions.filter(kind='force_finish', state='confirmed',
            intent__context__mode='removed', intent__context__force_mode='removed_approved').exists():
        raise WorkflowConflict(REMOVED_REVIEW)


def _review(order, target, core, actor_id, reason, context):
    history = order.lifecycle_actions.filter(kind='removed_review', state='review')
    history = history.filter(intent__task__task_id=target['task_id']) if target else history.filter(intent__task__isnull=True)
    previous = history.order_by('-updated_at').first()
    if (previous is not None and previous.intent.get('order_version') == order.version
            and previous.intent.get('order_digest') == digest(order.approved_snapshot)
            and _report_quantity(previous.evidence.get('after', {})) == _report_quantity(core)):
        return {'state': 'review', 'code': REMOVED_REVIEW, 'action_uid': str(previous.pk), 'more': False}
    action, _ = _reserve(order, 'removed_review', actor_id, reason, context,
                         order.approved_snapshot, target=target)
    return _final_task_result(action, 'review', REMOVED_REVIEW, core)


def removed_step(order, day, actor_id, reason, *, transport_factory=PlanLifecycleTransport):
    context = {'date': day.isoformat(), 'mode': 'removed'}
    _authority(actor_id, order, 'close')
    _validate_context(order, 'close', context, order.approved_snapshot)
    tomorrow = day > business_date()
    if order.lifecycle_actions.filter(state__in=PENDING).exists():
        return _response('uncertain', 'lifecycle_readback_required')
    transport = transport_factory(actor_id=actor_id)
    try:
        core = transport.read_core(order)
        if not core.get('schedule_matches'):
            return _response('blocked', 'schedule_unverified')
        if core.get('order_status') == 5:
            return execute_order_action(order, 'close', actor_id, reason, context=context,
                                        transport_factory=transport_factory)
        targets = transport.read_finalize_tasks(order)
        active = []
        # Verify the entire order before writing a task; an ineligible sibling
        # in tomorrow's order must block even a cancellation of a waiting sibling.
        for target in targets:
            if target['task_status'] in (4, 5):
                if tomorrow and (target['task_status'] != 5 or not order.lifecycle_actions.filter(
                    kind='cancel', state='confirmed', intent__task__task_id=target['task_id'],
                    intent__context__mode='removed').exists()):
                    return _response('blocked', 'next_day_task_not_pending')
                continue
            before = transport.read_finalize_task(order, target)
            state, quantity = before['task_status'], _report_quantity(before)
            if tomorrow and (state != 1 or quantity != 0 or not core.get('all_outputs_zero_report')):
                return _response('blocked', 'next_day_task_not_pending')
            if state in (4, 5):
                continue
            active.append(({**target, 'task_status': state}, before))
        if active:
            for target, before in active:
                quantity = _report_quantity(before)
                if quantity is None:
                    return _response('blocked', 'report_quantity_unverified')
                if quantity > 0:
                    if target['task_status'] == 1:
                        return _response('blocked', REMOVED_REVIEW)
                    return _review(order, target, before, actor_id, reason, context)
            target, before = active[0]
            kind = {1: 'cancel', 2: 'force_finish', 3: 'resume'}[before['task_status']]
            prior = order.lifecycle_actions.filter(kind=kind, intent__task__task_id=target['task_id'],
                attempt__gt=0).first()
            if prior:
                return _response('blocked', prior.evidence.get('code') if prior.state == 'rejected'
                                 else 'lifecycle_readback_required')
            result = finalize_task(order, kind, target, actor_id, reason,
                context={**context, 'force_mode': 'removed_zero'}, transport_factory=transport_factory)
            return {**result, 'more': result['state'] == 'confirmed'}
        if tomorrow and not targets:
            return _response('blocked', 'next_day_task_not_pending')
        try:
            verify_removed_close(order, core, context)
        except WorkflowConflict as error:
            if str(error.detail) == REMOVED_REVIEW:
                return _review(order, None, core, actor_id, reason, context)
            raise
        return execute_order_action(order, 'close', actor_id, reason, context=context,
                                    transport_factory=transport_factory)
    except (PlanTransportError, WorkflowConflict) as error:
        code = error.code if isinstance(error, PlanTransportError) else str(error.detail)
        return _response('blocked', code)


def approve_removed(action, order_uid, day, key, actor_id, reason, *, transport_factory=PlanLifecycleTransport):
    order = action.order
    target = action.intent.get('task')
    if (str(order.pk) != str(order_uid) or day != business_date()
            or not can_approve_removed(action, order.lifecycle_actions.all())
            or key != removed_approval_key(action)):
        raise WorkflowConflict('plan_changed')
    context = {'date': day.isoformat(), 'mode': 'removed', 'force_mode': 'removed_approved', 'review_key': key}
    _authority(actor_id, order, 'close')
    _validate_context(order, 'close', context, order.approved_snapshot)
    expected = validate_removed_approval(order, target, action.pk, context)
    if not target:
        return execute_order_action(order, 'close', actor_id, reason,
            context={**context, 'close_review_uid': str(action.pk)}, transport_factory=transport_factory)
    transport = transport_factory(actor_id=actor_id)
    try:
        before = transport.read_finalize_task(order, target)
    except PlanTransportError as error:
        return _response('blocked', error.code)
    if _report_quantity(before) != expected:
        raise WorkflowConflict('report_quantity_changed')
    state = before['task_status']
    if state not in (2, 3):
        raise WorkflowConflict('plan_changed')
    return finalize_task(order, 'resume' if state == 3 else 'force_finish',
        {**target, 'task_status': state}, actor_id, reason, context=context,
        source_uid=action.pk, transport_factory=transport_factory)
