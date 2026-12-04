"""Read-only injection overview and deterministic business-day calculations.

Live output uses the existing counter/plan allocator. Closed output is read only
from the dedicated mart; neither a dashboard GET nor a history read persists data.
"""
from collections import defaultdict
from datetime import timedelta
from statistics import mean
from threading import Lock

from django.core.cache import cache
from django.db.models import Max, Q, Sum
from django.utils import timezone

from production.ai_metrics import (DELAY_THRESHOLD_PERCENTAGE_POINT, business_range,
                                   reference_time_for_business_day, safe_int)
from production.ai_retrievers import MACHINE_TONNAGE, get_injection_summary, parse_machine_number
from production.cavity import normalize_part_no
from production.models import InjectionDowntimeConfirmation, ProductionPlan
from .models import (CycleTimeSetup, InjectionMonitoringRecord, InjectionMonitoringRollup,
                     InjectionProductionMachineDay)

VERSION = 'injection-overview-v1'
CT_SLOW_RATIO = 1.05
HISTORY_WINDOW_DAYS = 120
HISTORY_CACHE_SECONDS = 6 * 60 * 60
LIVE_CACHE_SECONDS = 60
HISTORY_SCOPE = 'recent_10_production_days_within_120_days_before_selected_date'
_history_cache_lock = Lock()


def rate(numerator, denominator, digits=1):
    return round(numerator / denominator * 100, digits) if numerator is not None and denominator and denominator > 0 else None


def row_status(actual, planned, expected, closed):
    if actual is None:
        return 'unavailable'
    if planned > 0 and actual >= planned:
        return 'complete'
    if closed:
        return 'shortfall' if planned > actual else 'waiting'
    if expected <= 0:
        return 'waiting'
    if planned > 0 and (actual - expected) / planned * 100 < -DELAY_THRESHOLD_PERCENTAGE_POINT:
        return 'delayed'
    return 'running' if actual > 0 else 'waiting'


def pace_status(planned, gap):
    if planned <= 0 or gap is None:
        return 'no_plan'
    if gap < -DELAY_THRESHOLD_PERCENTAGE_POINT:
        return 'behind'
    if gap > DELAY_THRESHOLD_PERCENTAGE_POINT:
        return 'ahead'
    return 'on_track'


def select_standard(setups, machine_no, part_no):
    matching = [s for s in setups if s.part_no == part_no]
    exact = [s for s in matching if s.machine_no == machine_no]
    candidates = exact or matching
    if not candidates:
        return {'standard_ct': None, 'standard_setup_id': None, 'standard_source': None}
    chosen = max(candidates, key=lambda s: (s.approved_at, s.pk))
    return {'standard_ct': float(chosen.final_cycle_time), 'standard_setup_id': chosen.pk,
            'standard_source': 'machine_part' if exact else 'part_fallback'}


def utilization_from_buckets(buckets, start, reference, cutoff):
    """Integrate the union; duplicate devices cannot inflate observed/active time.

    For a partially elapsed bucket the stored active duration is apportioned by
    duration, because rollups don't retain positions of individual active spans.
    5m and 60m evidence cover disjoint intervals at the retention boundary.
    """
    spans = []
    for b in buckets:
        minutes = b['bucket_minutes']
        if b['sample_count'] <= 0 or minutes not in (5, 60):
            continue
        lo, hi = max(start, b['bucket_start']), min(reference, b['bucket_start'] + timedelta(minutes=minutes))
        if minutes == 5:
            lo = max(lo, cutoff)
        else:
            hi = min(hi, cutoff)
        if hi > lo:
            spans.append((lo, hi, min(1, max(0, b['active_minutes']) / minutes)))
    boundaries = sorted({point for a, b, _ in spans for point in (a, b)})
    observed = active = 0.0
    for a, b in zip(boundaries, boundaries[1:]):
        weights = [w for lo, hi, w in spans if lo < b and hi > a]
        if weights:
            duration = (b - a).total_seconds() / 60
            observed += duration
            active += duration * max(weights)
    elapsed = max(0, (reference - start).total_seconds() / 60)
    return dict(observed_minutes=round(observed, 6), active_minutes=round(active, 6),
                missing_minutes=round(max(0, elapsed - observed), 6),
                idle_minutes=round(max(0, observed - active), 6) if observed else None,
                utilization=rate(active, observed))


def reason_minutes(confirmations, start, reference):
    spans = [(max(start, c.detected_start), min(reference, c.detected_end), c)
             for c in confirmations if c.resolution == 'confirmed' and c.reason_code != 'not_stop']
    spans = [(a, b, c) for a, b, c in spans if b > a]
    boundaries = sorted({p for a, b, _ in spans for p in (a, b)})
    result = defaultdict(float)
    for a, b in zip(boundaries, boundaries[1:]):
        matches = [c for lo, hi, c in spans if lo < b and hi > a]
        if matches:
            # A later confirmation supersedes an overlapping older reason.
            winner = max(matches, key=lambda c: (c.confirmed_at, c.pk or 0))
            result[winner.reason_code] += (b - a).total_seconds() / 60
    return {code: round(minutes, 2) for code, minutes in result.items()}


def row_metrics(row):
    row['achievement'] = rate(row['observed_qty'], row['planned_qty'])
    seconds, shots = row['positive_interval_seconds'], row['accepted_shots']
    row['actual_ct'] = round(seconds / shots, 2) if seconds is not None and shots and shots > 0 else None
    row['ct_delta_pct'] = rate(row['actual_ct'] - row['standard_ct'], row['standard_ct']) if row['actual_ct'] is not None and row['standard_ct'] else None
    return row


def finish_machine(machine):
    machine['achievement'] = rate(machine['observed_qty'], machine['planned_qty'])
    machine['utilization'] = rate(machine['active_minutes'], machine['observed_minutes'])
    machine['idle_minutes'] = max(0, machine['observed_minutes'] - machine['active_minutes']) if machine['observed_minutes'] else None
    machine['top_reasons'] = [dict(code=code, minutes=minutes) for code, minutes in
                              sorted(machine['reason_minutes'].items(), key=lambda item: (-item[1], item[0]))[:2]]
    return machine


def calculate_day(day, *, machine_no=None, archive=None, preserved_standards=None):
    """All source queries are batched. No MES service, HTTP, or writes."""
    from .production_overview_ct import read_ct_archive
    source = get_injection_summary(day, machine_numbers=[machine_no] if machine_no else None,
                                   scope_capacity_to_machines=True)
    start, end = business_range(day)
    reference = source['reference_time']
    closed = reference >= end
    progress = source['time_progress_rate']
    archive = archive if archive is not None else read_ct_archive(day, day, machine_no=machine_no)
    original_plans = {p.pk: p for p in ProductionPlan.objects.filter(plan_date=day, plan_type='injection')}
    setups = list(CycleTimeSetup.objects.filter(status='APPROVED', approved_at__lt=end, approved_at__isnull=False))
    # Retention cuts on a whole UTC hour, matching rollup_retention.retention_cutoff.
    from .rollup_retention import retention_cutoff
    cutoff = retention_cutoff()
    bucket_map = defaultdict(list)
    for bucket in InjectionMonitoringRollup.objects.filter(
        Q(bucket_minutes=5, bucket_start__gte=max(start, cutoff)) |
        Q(bucket_minutes=60, bucket_start__lt=cutoff),
        bucket_start__gte=start, bucket_start__lt=reference,
    ).values('machine_name', 'bucket_start', 'bucket_minutes', 'sample_count', 'active_minutes'):
        bucket_map[parse_machine_number(bucket['machine_name'])].append(bucket)
    confirmation_map = defaultdict(list)
    for confirmation in InjectionDowntimeConfirmation.objects.filter(
        business_date=day, resolution='confirmed', detected_start__lt=reference, detected_end__gt=start,
    ):
        confirmation_map[parse_machine_number(confirmation.machine_key)].append(confirmation)
    machines = []
    preserved_standards = preserved_standards or {}
    for m in source['machine_rows']:
        number = m['machine_number']
        # Stale samples still establish observed output; absent samples don't establish zero.
        available = m['latest_capacity_time'] is not None
        machine = dict(machine_no=number, machine_name=m['machine_name'], planned_qty=m['planned_qty'],
                       observed_qty=m['actual_qty'] if available else None,
                       state='running' if m['is_running'] else 'stopped', rows=[],
                       reason_minutes=reason_minutes(confirmation_map[number], start, reference),
                       positive_interval_seconds=0.0, accepted_shots=0.0,
                       standard_weighted_seconds=0.0, efficiency_observed_seconds=0.0,
                       **utilization_from_buckets(bucket_map[number], start, reference, cutoff))
        remaining = m['expected_qty_by_time']
        standards = {}
        for p in m['parts']:
            original = original_plans[p['plan_id']]
            expected = min(p['planned_qty'], max(0, remaining))
            remaining -= expected
            key = (day, number, p['part_no'], original.lot_no or '', original.sequence)
            ct = archive['row_totals'].get(key, {})
            standard = preserved_standards.get(p['plan_id']) or select_standard(setups, number, p['part_no'])
            standards[(p['part_no'], original.lot_no or '', original.sequence)] = standard['standard_ct']
            actual = p['estimated_qty'] if available else None
            row = dict(plan_id=p['plan_id'], sequence=p['sequence'], part_no=p['part_no'], model_name=p['model_name'],
                       lot_no=original.lot_no or '', cavity=p['cavity'], planned_qty=p['planned_qty'], observed_qty=actual,
                       expected_qty_by_time=expected, status=row_status(actual, p['planned_qty'], expected, closed),
                       positive_interval_seconds=ct.get('positive_interval_seconds'), accepted_shots=ct.get('shot_count'), **standard)
            machine['rows'].append(row_metrics(row))
        for group in archive['physical_groups']:
            if group['business_date'] != day or group['machine_number'] != number:
                continue
            seconds, shots = group['positive_interval_seconds'], group['shot_count']
            machine['positive_interval_seconds'] += seconds
            machine['accepted_shots'] += shots
            group_standards = [standards.get((p['part_no'], p.get('lot_no') or '', p['sequence'])) for p in group['members']]
            valid = [value for value in group_standards if value is not None and value > 0]
            if valid:
                # Simultaneous mould members share a cycle; its limiting standard is the longest.
                machine['standard_weighted_seconds'] += max(valid) * shots
                machine['efficiency_observed_seconds'] += seconds
        machines.append(finish_machine(machine))
    return dict(date=day.isoformat(), is_closed=closed, reference_time=reference.isoformat(),
                time_progress_rate=progress, machines=machines)


def read_mart_days(until, machine_no=None):
    """Two queries, including all rows, independent of machine/plan count."""
    base = InjectionProductionMachineDay.objects.filter(day__business_date__lte=until)
    if machine_no:
        base = base.filter(machine_no=machine_no)
    recent = base.order_by('-day__business_date').values('day_id').distinct()[:14]
    active = (base.filter(day__business_date__lt=until).values('day_id', 'day__business_date')
              .annotate(actual=Sum('observed_qty'))
              .filter(actual__gt=0).order_by('-day__business_date').values('day_id')[:7])
    query = base.filter(Q(day_id__in=recent) | Q(day_id__in=active)).select_related('day').prefetch_related('rows')
    days = {}
    for m in query.order_by('day__business_date', 'machine_no'):
        day = m.day.business_date.isoformat()
        result = days.setdefault(day, dict(date=day, is_closed=True, reference_time=m.day.reference_time.isoformat(), time_progress_rate=100.0, machines=[]))
        machine = {key: getattr(m, key) for key in ('machine_no', 'machine_name', 'planned_qty', 'observed_qty',
            'observed_minutes', 'active_minutes', 'missing_minutes', 'reason_minutes', 'positive_interval_seconds',
            'accepted_shots', 'standard_weighted_seconds', 'efficiency_observed_seconds')}
        machine['state'] = m.source.get('state', 'stopped')
        machine['rows'] = []
        for p in sorted(m.rows.all(), key=lambda p: (p.sequence, p.plan_id_snapshot)):
            row = {key: getattr(p, key) for key in ('sequence', 'part_no', 'model_name', 'lot_no', 'cavity',
                'planned_qty', 'observed_qty', 'status', 'standard_ct', 'standard_setup_id', 'standard_source',
                'positive_interval_seconds', 'accepted_shots')}
            row.update(plan_id=p.plan_id_snapshot, expected_qty_by_time=p.planned_qty)
            machine['rows'].append(row_metrics(row))
        result['machines'].append(finish_machine(machine))
    return days


def totals(machines):
    rows = [r for m in machines for r in m['rows']]
    # Compare plan and output over the same observed machine population. A
    # verified zero remains eligible; an absent counter is never a zero output.
    known = [m for m in machines if m['observed_qty'] is not None]
    planned = sum(m['planned_qty'] for m in known)
    actual = sum(m['observed_qty'] for m in known) if known else None
    observed = sum(m['observed_minutes'] for m in machines)
    active = sum(m['active_minutes'] for m in machines)
    return dict(planned_qty=planned, observed_qty=actual, achievement=rate(actual, planned),
        ct_slow_parts=len({r['part_no'] for r in rows if r['actual_ct'] is not None and r['standard_ct'] and r['actual_ct'] >= r['standard_ct'] * CT_SLOW_RATIO}),
        ct_efficiency=rate(sum(m['standard_weighted_seconds'] for m in machines), sum(m['efficiency_observed_seconds'] for m in machines)),
        utilization=rate(active, observed), attention_parts=len({r['part_no'] for r in rows if r['status'] in ('delayed', 'shortfall')}),
        running_machines=sum(m['active_minutes'] > 0 for m in machines), planned_machines=len(machines),
        mes_missing_machines=len(machines) - len(known),
        idle_minutes=max(0, observed - active) if observed else None, missing_minutes=sum(m['missing_minutes'] for m in machines))


def kpis_for_day(selected, prior_days):
    current = totals(selected['machines'])
    prior = [(d['date'], totals(d['machines'])) for d in prior_days if d['date'] < selected['date']]
    prior = [(d, t) for d, t in prior if t['observed_qty'] is not None and t['observed_qty'] > 0][-7:]
    result = {}
    for key, unit in [('achievement', '%p'), ('observed_qty', '%'), ('ct_slow_parts', 'parts'),
                      ('ct_efficiency', '%p'), ('utilization', '%p'), ('attention_parts', 'parts')]:
        values = [t[key] for _, t in prior if t[key] is not None]
        comparison = mean(values) if values else None
        value = current[key]
        delta = value - comparison if value is not None and comparison is not None else None
        if key == 'observed_qty':
            delta = rate(delta, comparison)
        result[key] = dict(value=value, comparison=round(comparison, 2) if comparison is not None else None,
                           delta=round(delta, 1) if delta is not None else None, unit=unit, valid_day_count=len(values))
    progress = selected['time_progress_rate']
    expected = safe_int(current['planned_qty'] * progress / 100) if current['observed_qty'] is not None else None
    gap_rate = round(current['achievement'] - progress, 1) if current['achievement'] is not None else None
    gap_qty = current['observed_qty'] - expected if current['observed_qty'] is not None else None
    if not selected['is_closed']:
        result['achievement'].update(comparison=progress, delta=gap_rate, unit='%p', valid_day_count=0)
        result['observed_qty'].update(comparison=expected, delta=gap_qty, unit='ea', valid_day_count=0)
    result.update({key: current[key] for key in ('planned_qty', 'running_machines', 'planned_machines', 'idle_minutes', 'missing_minutes', 'mes_missing_machines')})
    result.update(expected_qty_by_time=expected, gap_to_time_qty=gap_qty, gap_to_time_rate_pp=gap_rate,
                  pace_status=pace_status(current['planned_qty'], gap_rate))
    return result, [d for d, _ in prior]


def part_histories(day, part_nos):
    """One cache entry per date, including empty histories for new Parts."""
    from .production_overview_ct import read_ct_archive, latest_part_histories
    names = {normalize_part_no(part) for part in part_nos if normalize_part_no(part)}
    if not names:
        return {}
    key = f'injection:ct-history:{VERSION}:{day.isoformat()}'
    cached = cache.get(key, {})
    missing = names - cached.keys()
    if missing:
        archive = read_ct_archive(day - timedelta(days=HISTORY_WINDOW_DAYS), day - timedelta(days=1),
            part_nos=missing, include_physical_groups=False, history_limit=10)
        histories = latest_part_histories(archive['day_part_totals'], missing, before=day, limit=10)
        fresh = {part: [{'date': point['business_date'], 'ct': point['cycle_time_seconds']}
                        for point in points] for part, points in histories.items()}
        # The production cache is process-local. Merge concurrent filter reads
        # without allocating lock keys or holding a lock during archive queries.
        with _history_cache_lock:
            cached.update(cache.get(key, {}))
            cached.update(fresh)
            cache.set(key, cached, timeout=HISTORY_CACHE_SECONDS)
    return {part: cached[part] for part in names}


def get_production_overview(day, machine_no=None):
    _, end = business_range(day)
    # Never serve the previous live response after the 08:00 closing boundary.
    live = timezone.now() < end
    key = f'injection:overview:{VERSION}:{day.isoformat()}:{machine_no or "all"}'
    if live:
        cached = cache.get(key)
        if cached is not None:
            return cached
    result = _build_production_overview(day, machine_no)
    if live and not result['scope']['is_closed']:
        cache.set(key, result, timeout=LIVE_CACHE_SECONDS)
    return result


def _build_production_overview(day, machine_no=None):
    _, end = business_range(day)
    # Existing business-day helper closes historical dates even if the last MES sample predates 08:00.
    latest = InjectionMonitoringRecord.objects.filter(timestamp__lt=end, capacity__isnull=False).aggregate(latest=Max('timestamp'))['latest']
    reference = reference_time_for_business_day(day, latest)
    closed = reference >= end
    days = read_mart_days(day, machine_no)
    if closed:
        selected = days.get(day.isoformat(), dict(date=day.isoformat(), is_closed=True, reference_time=end.isoformat(), time_progress_rate=100.0, machines=[]))
        parts = {r['part_no'] for m in selected['machines'] for r in m['rows']}
    else:
        selected = calculate_day(day, machine_no=machine_no)
        parts = {r['part_no'] for m in selected['machines'] for r in m['rows']}
        days[day.isoformat()] = selected
    ordered = sorted(days.values(), key=lambda d: d['date'])
    kpis, comparison_dates = kpis_for_day(selected, ordered)
    trend = []
    for d in ordered[-14:]:
        t = totals(d['machines'])
        trend.append({key: d[key] for key in ('date', 'is_closed')} | {key: t[key] for key in ('planned_qty', 'observed_qty', 'achievement', 'utilization')})
    histories = part_histories(day, parts)
    return dict(schema_version=VERSION, generated_at=timezone.now().isoformat(),
        scope={key: selected[key] for key in ('date', 'is_closed', 'reference_time', 'time_progress_rate')} |
              dict(machine_no=machine_no, comparison_dates=comparison_dates, history_scope=HISTORY_SCOPE),
        machine_options=[dict(machine_no=n, machine_name=f'{tonnage}-{n}') for n, tonnage in MACHINE_TONNAGE.items()],
        page_kpis=kpis, trend=trend, machines=selected['machines'], part_histories=histories)
