"""Explicit, idempotent writes for closed injection business days."""
from datetime import timedelta
import logging

from django.db import connection, transaction
from django.utils import timezone

from production.ai_metrics import SHANGHAI_TZ, business_range
from production.models import ProductionPlan
from .models import (InjectionProductionDay, InjectionProductionMachineDay, InjectionProductionPartDay,
                     InjectionProductionPartHistory)
from .production_overview import VERSION, calculate_day
from .production_overview_constants import HISTORY_VERSION
from .cycle_time_history import RECENT_REPLAY_DAYS, refresh_recent_cycle_archive
from .production_overview_identity import normalize_history_part_no

logger = logging.getLogger(__name__)


def refresh_day(day, *, now=None, force=False):
    now = now or timezone.now()
    _, end = business_range(day)
    if now < end:
        raise ValueError('Only closed business days can be persisted.')
    with transaction.atomic():
        if connection.vendor == 'postgresql':
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_advisory_xact_lock(%s, %s)', [20261204, day.toordinal()])
        existing = InjectionProductionDay.objects.select_for_update().filter(business_date=day).first()
        if existing and not force and existing.calc_version == VERSION and existing.refreshed_at.astimezone(SHANGHAI_TZ).date() == now.astimezone(SHANGHAI_TZ).date():
            return {'date': day.isoformat(), 'status': 'unchanged', 'machines': existing.machines.count()}
        standards = {}
        if existing:
            for row in InjectionProductionPartDay.objects.filter(machine_day__day=existing):
                # Replace legacy registry values only during this transition.
                # Chosen recent-20 baselines (including insufficient/null) stay frozen.
                reset_legacy = (existing.calc_version in ('injection-overview-v1', 'injection-overview-v2')
                                and row.standard_source != 'part_recent_20')
                if not reset_legacy:
                    standards[row.plan_id_snapshot] = {name: getattr(row, name) for name in (
                        'standard_ct', 'standard_sample_count', 'standard_setup_id', 'standard_source')}
        required = {name for pk, part in ProductionPlan.objects.filter(plan_date=day, plan_type='injection')
                    .values_list('pk', 'part_no') if pk not in standards and (name := normalize_history_part_no(part))}
        ready = set(InjectionProductionPartHistory.objects.filter(business_date=day,
                    calc_version=HISTORY_VERSION, part_no__in=required).values_list('part_no', flat=True)) if required else set()
        if required - ready:
            # Wait for the bounded history batch without freezing a temporary null.
            return {'date': day.isoformat(), 'status': 'history_pending', 'parts': len(required - ready),
                    'calc_version': VERSION}
        result = calculate_day(day, preserved_standards=standards)
        if not result['is_closed']:
            raise ValueError('Source reference has not closed this business day.')
        marker, _ = InjectionProductionDay.objects.update_or_create(business_date=day, defaults={
            'reference_time': end, 'calc_version': VERSION, 'refreshed_at': now})
        # Recalculation is atomic; immutable standard snapshots survive this replacement.
        marker.machines.all().delete()
        for machine in result['machines']:
            values = {name: machine[name] for name in ('machine_no', 'machine_name', 'planned_qty', 'observed_qty',
                'observed_minutes', 'active_minutes', 'missing_minutes', 'reason_minutes', 'positive_interval_seconds',
                'accepted_shots', 'standard_weighted_seconds', 'efficiency_observed_seconds')}
            available = machine['observed_minutes'] is not None
            for key in ('observed_minutes', 'active_minutes', 'missing_minutes'):
                values[key] = values[key] if values[key] is not None else 0
            record = InjectionProductionMachineDay.objects.create(day=marker, calc_version=VERSION,
                source={'state': machine['state'], 'utilization_available': available}, **values)
            InjectionProductionPartDay.objects.bulk_create([
                InjectionProductionPartDay(machine_day=record, plan_id_snapshot=row['plan_id'], calc_version=VERSION,
                    **{name: row[name] for name in ('sequence', 'part_no', 'model_name', 'lot_no', 'cavity', 'planned_qty',
                        'observed_qty', 'status', 'standard_ct', 'standard_sample_count', 'standard_setup_id', 'standard_source',
                        'positive_interval_seconds', 'accepted_shots')}) for row in machine['rows']])
        return {'date': day.isoformat(), 'status': 'refreshed', 'machines': len(result['machines']), 'calc_version': VERSION}


def refresh_due_days(*, now=None):
    now = now or timezone.now()
    local = now.astimezone(SHANGHAI_TZ)
    if (local.hour, local.minute) < (8, 10):
        return []
    latest = local.date() - timedelta(days=1)
    # Three recent closed days: one successful refresh per Shanghai calendar day.
    saved = {d.business_date: d for d in InjectionProductionDay.objects.filter(
        business_date__range=(latest - timedelta(days=2), latest))}
    results = []
    # Older closed dates are due once when their stored formula changes.
    older = InjectionProductionDay.objects.filter(
        business_date__gte=latest - timedelta(days=RECENT_REPLAY_DAYS - 1),
        business_date__lt=latest - timedelta(days=2),
    ).exclude(calc_version=VERSION).order_by('business_date').first()
    days = [latest - timedelta(days=offset) for offset in range(3)]
    if older:
        days.append(older.business_date)
    for day in days:
        previous = saved.get(day)
        if previous and previous.calc_version == VERSION and previous.refreshed_at.astimezone(SHANGHAI_TZ).date() == local.date():
            continue
        try:
            results.append(refresh_day(day, now=now))
        except Exception:
            # A failed date retains its old refreshed_at and is retried by the
            # next collection run; other due dates must still be processed.
            logger.exception('Injection overview refresh deferred for business date %s.', day.isoformat())
    return results


def run_after_collection(*, now=None):
    """Snapshot failure is independent from the collector's success status."""
    try:
        replay = refresh_recent_cycle_archive(now=now)
        if replay and (replay['created'] or replay['revised']):
            logger.info('Recalculated injection C/T archive: %s', replay)
            # Build the dependent day/part snapshots after the bounded replay.
            return []
    except Exception:
        logger.exception('C/T replay deferred; live snapshot is saved.')
        return None
    try:
        from .production_overview_history import refresh_part_histories
        histories = refresh_part_histories(now=now)
        logger.info('Injection production part histories: %s', histories)
    except Exception:
        logger.exception('Injection history refresh deferred; live snapshot is saved.')
    result = None
    try:
        result = refresh_due_days(now=now)
        logger.info('Injection production day mart: %s', result)
    except Exception:
        logger.exception('Injection overview refresh deferred; live snapshot is saved.')
    return result
