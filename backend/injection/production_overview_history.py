"""Bounded cron-only materialization of recent Part C/T histories."""
from collections import defaultdict
from datetime import timedelta

from django.utils import timezone
from production.ai_metrics import SHANGHAI_TZ
from production.models import ProductionPlan
from .models import InjectionProductionPartHistory
from .production_overview import HISTORY_WINDOW_DAYS, VERSION
from .production_overview_ct import latest_part_histories, read_ct_archive
from .production_overview_identity import normalize_ct_part_no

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
    required = defaultdict(set)
    for day, part in ProductionPlan.objects.filter(
        plan_type='injection', plan_date__range=(oldest, today),
    ).values_list('plan_date', 'part_no'):
        name = normalize_ct_part_no(part)
        if name:
            required[day].add(name)
    saved = defaultdict(set)
    for day, part in InjectionProductionPartHistory.objects.filter(
        business_date__range=(oldest, today), calc_version=VERSION,
    ).values_list('business_date', 'part_no'):
        saved[day].add(part)
    for day in sorted(required, reverse=True):
        missing = sorted(required[day] - saved[day])[:HISTORY_PARTS_PER_RUN]
        if not missing:
            continue
        archive = read_ct_archive(day - timedelta(days=HISTORY_WINDOW_DAYS), day - timedelta(days=1),
            part_nos=set(missing), include_physical_groups=False, history_limit=10)
        histories = latest_part_histories(archive['day_part_totals'], missing, before=day, limit=10)
        InjectionProductionPartHistory.objects.bulk_create([
            InjectionProductionPartHistory(business_date=day, part_no=part, calc_version=VERSION,
                points=[{'date': point['business_date'], 'ct': point['cycle_time_seconds']}
                        for point in histories[part]]) for part in missing
        ], update_conflicts=True, unique_fields=['business_date', 'part_no'], update_fields=['points', 'calc_version'])
        return [dict(date=day.isoformat(), parts=len(missing), calc_version=VERSION)]
    return []
