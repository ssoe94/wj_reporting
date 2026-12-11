"""Read-only, batched C/T evidence for the production overview.

Archive ``shot_count`` means accepted shots. Keep the original numerators until
presentation; neither hourly means nor means across machines can be averaged.
"""
from collections import defaultdict
from itertools import groupby
import math

from production.cavity import build_cavity_plan_groups, normalize_part_no as normalize_plan_part_no
from .production_overview_identity import normalize_ct_part_no as normalize_part_no

from .cycle_time_codec import unpack
from .cycle_time_history import supported_cycle_time
from .models import InjectionCycleTimeBucket


def _positive(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) and number > 0 else 0.0


def _identity(part):
    return (normalize_part_no(part.get('part_no')), str(part.get('lot_no') or ''),
            part.get('sequence', -1))


def _metrics():
    return {'positive_interval_seconds': 0.0, 'shot_count': 0.0}


def _add(target, seconds, shots):
    target['positive_interval_seconds'] += seconds
    target['shot_count'] += shots


def _finish(target):
    shots = target['shot_count']
    target['cycle_time_seconds'] = supported_cycle_time(target['positive_interval_seconds'], shots)
    if 'machine_numbers' in target:
        target['machine_numbers'] = sorted(target['machine_numbers'])


def _occurrence_map(payload):
    """Rebuild the archived grouping, including repeated A/B LOT occurrences."""
    plans = payload.get('source_plan_snapshots') or []
    cavity_map = {normalize_plan_part_no(plan.get('part_no')): plan['cavity']
                  for plan in plans if isinstance(plan.get('cavity'), dict)}
    identities, source_ids = {}, {}
    for index, group in enumerate(build_cavity_plan_groups(plans, cavity_map)):
        for member in group['members']:
            plan = member['plan']
            identities[_identity(plan)] = index
            if plan.get('source_identity'):
                source_ids[plan['source_identity']] = index
    return identities, source_ids


def _physical_key(part, occurrence_maps):
    attribution = part.get('attribution') or 'unattributed'
    if attribution == 'plan_estimated':
        identities, source_ids = occurrence_maps
        occurrence = source_ids.get(part.get('source_identity'))
        if occurrence is None:
            occurrence = identities.get(_identity(part))
        if occurrence is not None:
            return ('plan_group', occurrence)
        cavity = part.get('cavity') or {}
        if isinstance(cavity, dict) and _positive(cavity.get('parts_per_shot')) > 1:
            # Unknown shared physical identity must not inflate efficiency.
            return None
    return (attribution, *_identity(part))


def read_ct_archive(start_day, end_day, machine_no=None, *, part_nos=None,
                    include_physical_groups=True, history_limit=None):
    """One archive SQL query, independent of requested Part/machine counts.

    ``start_day=None`` allows all retained history. For histories, pass exact
    ``part_nos``, ``include_physical_groups=False`` and ``history_limit=10``:
    only compact summaries are selected and iteration stops after a complete
    date once every requested Part has enough production dates. A new Part
    scans the entire requested window; overview histories cap it at 120 days.

    Returned keys:
    - row_totals[(date, machine_no, part_no, lot_no, original_sequence)]: metrics
    - day_part_totals[(date, part_no)]: metrics and machine_numbers
    - physical_groups: hour/device/plan-occurrence metrics and member identities

    Shared-mould metrics appear once per physical group, and once per actual
    Part in row/history metrics. An ambiguous simultaneous device mapping is
    excluded, matching the established archive reader's safety rule.
    """
    wanted = None if part_nos is None else {normalize_part_no(part) for part in part_nos if normalize_part_no(part)}
    result = {'row_totals': {}, 'day_part_totals': {}, 'physical_groups': []}
    if wanted == set():
        return result
    query = InjectionCycleTimeBucket.objects.filter(business_date__lte=end_day)
    if start_day is not None:
        query = query.filter(business_date__gte=start_day)
    if machine_no is not None:
        query = query.filter(machine_number=machine_no)
    fields = ['business_date', 'machine_number', 'device_code', 'bucket_start', 'summary']
    if include_physical_groups:
        fields.append('payload')
    query = query.only(*fields).order_by('-business_date', 'bucket_start', 'machine_number', 'device_code', 'id')
    production_days = defaultdict(int)

    for day, day_rows in groupby(query.iterator(chunk_size=256), key=lambda row: row.business_date):
        found = set()
        for _, hourly_rows in groupby(day_rows, key=lambda row: (row.bucket_start, row.machine_number)):
            decoded = [(row, unpack(row.summary)) for row in hourly_rows]
            observed_devices = sum(
                _positive(summary.get('observed_seconds')) > 0
                or _positive(summary.get('positive_interval_seconds')) > 0
                for _, summary in decoded
            )
            if observed_devices > 1:
                continue
            for row, summary in decoded:
                parts = [part for part in summary.get('parts', [])
                         if normalize_part_no(part.get('part_no'))
                         and (wanted is None or normalize_part_no(part.get('part_no')) in wanted)]
                occurrence_maps = _occurrence_map(unpack(row.payload)) if include_physical_groups and parts else ({}, {})
                physical = {}
                for part in parts:
                    seconds = _positive(part.get('positive_interval_seconds'))
                    shots = _positive(part.get('shot_count'))
                    if not seconds or not shots:
                        continue
                    name, lot, sequence = _identity(part)
                    found.add(name)
                    row_key = (day, row.machine_number, name, lot, sequence)
                    _add(result['row_totals'].setdefault(row_key, _metrics()), seconds, shots)
                    daily = result['day_part_totals'].setdefault((day, name), {**_metrics(), 'machine_numbers': set()})
                    _add(daily, seconds, shots)
                    daily['machine_numbers'].add(row.machine_number)
                    if not include_physical_groups:
                        continue
                    key = _physical_key(part, occurrence_maps)
                    if key is None:
                        continue
                    group = physical.setdefault(key, {
                        'business_date': day, 'machine_number': row.machine_number,
                        'device_code': row.device_code, 'bucket_start': row.bucket_start,
                        'group_key': key, **_metrics(), 'members': [],
                    })
                    # Each shared member carries the same interval evidence;
                    # use it once, never sum copies from parallel cavity Parts.
                    group['positive_interval_seconds'] = max(group['positive_interval_seconds'], seconds)
                    group['shot_count'] = max(group['shot_count'], shots)
                    group['members'].append({
                        'part_no': name, 'lot_no': lot, 'sequence': sequence,
                        'source_identity': part.get('source_identity'),
                        'attribution': part.get('attribution'),
                    })
                result['physical_groups'].extend(physical.values())
        for name in found:
            metrics = result['day_part_totals'][(day, name)]
            if supported_cycle_time(metrics['positive_interval_seconds'], metrics['shot_count']) is not None:
                production_days[name] += 1
        if history_limit and wanted and all(production_days[name] >= history_limit for name in wanted):
            break

    for values in (result['row_totals'].values(), result['day_part_totals'].values(), result['physical_groups']):
        for metrics in values:
            _finish(metrics)
    return result


def latest_part_histories(day_part_totals, part_nos, *, before, limit=10):
    """Return exact-Part production dates in chronological chart order."""
    result = {normalize_part_no(name): [] for name in part_nos if normalize_part_no(name)}
    for (day, name), metrics in sorted(day_part_totals.items(), reverse=True):
        if day >= before or name not in result or len(result[name]) >= limit:
            continue
        if metrics['shot_count'] <= 0 or metrics.get('cycle_time_seconds') is None:
            continue
        result[name].append({'business_date': day.isoformat(), **metrics})
    for values in result.values():
        values.reverse()
    return result


def machine_part_totals(row_totals):
    """Match daily actual C/T independently of archived plan LOT/sequence.

    Duplicate plan rows share this evidence. Machine totals still come only
    from physical_groups, where shared mould intervals are counted once.
    """
    result = {}
    for (day, machine, part, _lot, _sequence), metrics in row_totals.items():
        target = result.setdefault((day, machine, normalize_part_no(part)), _metrics())
        _add(target, metrics['positive_interval_seconds'], metrics['shot_count'])
    return result
