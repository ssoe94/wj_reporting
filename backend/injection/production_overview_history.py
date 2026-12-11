"""Bounded cron-only materialization of recent Part C/T histories."""
from collections import defaultdict
from datetime import timedelta

from django.utils import timezone
from production.ai_metrics import SHANGHAI_TZ
from production.models import ProductionPlan
from .models import InjectionProductionPartHistory
from .cycle_time_history import RECENT_REPLAY_DAYS
from .production_overview_constants import (BASELINE_DAYS, BASELINE_MIN_DAYS, HISTORY_VERSION,
                                            HISTORY_WINDOW_DAYS)
from .production_overview_ct import latest_part_histories, read_ct_archive
from .production_overview_identity import normalize_history_part_no

# One date and at most 40 missing Parts per collector run: at most one archive
# scan, even when several dates/new Parts have no historical evidence.
HISTORY_PARTS_PER_RUN = 40


def refresh_part_histories(*, now=None):
    now = now or timezone.now()
    local = now.astimezone(SHANGHAI_TZ)
    if (local.hour, local.minute) < (8, 10):
        return []
    today = (local - timedelta(hours=8)).date()
    oldest = today - timedelta(days=3)
    previous_history_pairs = set(InjectionProductionPartHistory.objects.filter(
        business_date__gte=today - timedelta(days=RECENT_REPLAY_DAYS), business_date__lt=oldest,
    ).exclude(calc_version=HISTORY_VERSION).values_list('business_date', 'part_no'))
    required = defaultdict(set)
    for day, part in ProductionPlan.objects.filter(
        plan_type='injection', plan_date__range=(today - timedelta(days=RECENT_REPLAY_DAYS), today),
    ).values_list('plan_date', 'part_no'):
        name = normalize_history_part_no(part)
        if name and (day >= oldest or (day, name) in previous_history_pairs):
            required[day].add(name)
    saved = defaultdict(set)
    for day, part in InjectionProductionPartHistory.objects.filter(
        business_date__range=(today - timedelta(days=RECENT_REPLAY_DAYS), today), calc_version=HISTORY_VERSION,
    ).values_list('business_date', 'part_no'):
        saved[day].add(part)
    for day in sorted(required, reverse=True):
        missing = sorted(required[day] - saved[day])[:HISTORY_PARTS_PER_RUN]
        if not missing:
            continue
        archive = read_ct_archive(day - timedelta(days=HISTORY_WINDOW_DAYS), day - timedelta(days=1),
            part_nos=set(missing), include_physical_groups=False, history_limit=BASELINE_DAYS)
        histories = latest_part_histories(archive['day_part_totals'], missing, before=day, limit=BASELINE_DAYS)
        records = []
        for part in missing:
            points = [dict(date=point['business_date'], ct=point['cycle_time_seconds'],
                           positive_interval_seconds=point['positive_interval_seconds'],
                           accepted_shots=point['shot_count']) for point in histories[part]]
            seconds = sum(point['positive_interval_seconds'] for point in points)
            shots = sum(point['accepted_shots'] for point in points)
            baseline = seconds / shots if len(points) >= BASELINE_MIN_DAYS and shots > 0 else None
            records.append(InjectionProductionPartHistory(
                business_date=day, part_no=part, calc_version=HISTORY_VERSION, points=points,
                baseline_ct=baseline, baseline_sample_count=len(points)))
        InjectionProductionPartHistory.objects.bulk_create(records, update_conflicts=True,
            unique_fields=['business_date', 'part_no'],
            update_fields=['points', 'calc_version', 'baseline_ct', 'baseline_sample_count'])
        return [dict(date=day.isoformat(), parts=len(missing), calc_version=HISTORY_VERSION)]
    return []
