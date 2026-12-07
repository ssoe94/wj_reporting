"""Read-only timeline evidence for the existing plan flow board."""
from collections import defaultdict

from .models import PlanMesRequestEvent, PlanOrderActionEvent


def timeline_events(orders):
    """Project confirmed receipts; timestamps mean confirmation, not guessed work time."""
    result = defaultdict(list)
    ids = [order.pk for order in orders]
    for event in PlanMesRequestEvent.objects.filter(request__work_order_id__in=ids,
            state__in=('confirmed', 'dispatch_confirmed')).select_related('request__actor').order_by('created_at', 'id'):
        actor = event.request.actor
        result[event.request.work_order_id].append({
            'stage': 'created' if event.state == 'confirmed' else 'dispatched',
            'actor_name': (actor.get_full_name() or actor.username) if actor else None,
            'confirmed_at': event.created_at.isoformat(),
        })
    for event in PlanOrderActionEvent.objects.filter(action__order_id__in=ids,
            state='confirmed', action__kind__in=('start', 'finish', 'close')).select_related('action__actor').order_by('created_at', 'id'):
        actor = event.action.actor
        result[event.action.order_id].append({
            'stage': {'start': 'started', 'finish': 'finished', 'close': 'closed'}[event.action.kind],
            'actor_name': (actor.get_full_name() or actor.username) if actor else None,
            'confirmed_at': event.created_at.isoformat(),
        })
    return result
