"""Deterministic, selected-date assembly KPIs from a bounded read projection.

Each comparison metric is the equal mean of valid daily metrics on the preceding
seven distinct recorded dates. Missing denominators remain None; presentation
rounding must not affect the calculation.
"""
from datetime import date
from math import isfinite

from django.db.models import Count, F, Q, Subquery, Sum
from django.db.models.functions import Trim, Upper


CATEGORY_FIELDS = (
    ('processing', 'processing_defect'),
    ('injection', 'injection_defect'),
    ('outsourcing', 'outsourcing_defect'),
)
KPI_FIELDS = (
    'id', 'date', 'part_no', 'line_no', 'plan_qty', 'actual_qty',
    'operation_time', 'workers', 'processing_defect', 'injection_defect',
    'outsourcing_defect',
)


def parse_kpi_date(value):
    if not isinstance(value, str):
        raise ValueError('Use date=YYYY-MM-DD.')
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError('Use date=YYYY-MM-DD.')
    return parsed


def _nonnegative(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value) and value >= 0


def _positive(value):
    return _nonnegative(value) and value > 0


def _ratio(numerator, denominator, scale=1):
    return numerator / denominator * scale if denominator > 0 else None


def _mean(values):
    usable = [value for value in values if value is not None]
    return (sum(usable) / len(usable) if usable else None), len(usable)


def _daily_metrics(rows):
    plan = sum(row['plan_qty'] for row in rows if _nonnegative(row.get('plan_qty')))
    actual = sum(row['actual_qty'] for row in rows if _nonnegative(row.get('actual_qty')))
    quantity_valid = all(_nonnegative(row.get('plan_qty')) and _nonnegative(row.get('actual_qty')) for row in rows)
    productive = [row for row in rows if _nonnegative(row.get('actual_qty'))
                  and _positive(row.get('operation_time')) and _positive(row.get('workers'))]
    worker_hours = sum(row['operation_time'] * row['workers'] / 60 for row in productive)
    return {
        'plan': plan, 'actual': actual,
        'achievement': _ratio(actual, plan, 100) if quantity_valid else None,
        'upph': _ratio(sum(row['actual_qty'] for row in productive), worker_hours),
        'productivityRecordCount': len(productive),
        'workerHours': worker_hours if worker_hours > 0 else None,
    }


def _shortfall_parts(rows):
    grouped = {}
    for row in rows:
        part_no = (row.get('part_no') or '').strip().upper()
        if not part_no:
            continue
        part = grouped.setdefault(part_no, {
            'partNo': part_no, 'plan': 0, 'actual': 0, 'recordIds': [], 'valid': True,
        })
        part['valid'] = part['valid'] and _nonnegative(row.get('plan_qty')) and _nonnegative(row.get('actual_qty'))
        part['plan'] += row['plan_qty'] if _nonnegative(row.get('plan_qty')) else 0
        part['actual'] += row['actual_qty'] if _nonnegative(row.get('actual_qty')) else 0
        part['recordIds'].append(row['id'])
    parts = [
        {'partNo': part['partNo'], 'plan': part['plan'], 'actual': part['actual'],
         'shortfall': part['plan'] - part['actual'], 'recordIds': sorted(part['recordIds'])}
        for _, part in sorted(grouped.items()) if part['valid'] and part['plan'] > part['actual']
    ]
    return {
        'count': len(parts), 'partNos': [part['partNo'] for part in parts],
        'recordIds': sorted(record_id for part in parts for record_id in part['recordIds']),
        'quantity': sum(part['shortfall'] for part in parts), 'parts': parts,
    }


def _defect_metrics(rows):
    quantity = sum(row['total_defect_qty'] for row in rows if _nonnegative(row.get('total_defect_qty')))
    actual = sum(row['actual_qty'] for row in rows if _nonnegative(row.get('actual_qty')))
    defect_totals_valid = all(_nonnegative(row.get('total_defect_qty')) for row in rows)
    totals_valid = defect_totals_valid and all(_nonnegative(row.get('actual_qty')) for row in rows)
    amounts = {key: 0 for key, _ in CATEGORY_FIELDS}
    complete = {key: True for key, _ in CATEGORY_FIELDS}
    unclassified = 0
    for row in rows:
        total = row.get('total_defect_qty')
        if not _nonnegative(total):
            complete = {key: False for key, _ in CATEGORY_FIELDS}
            continue
        values = [row.get(field) if _nonnegative(row.get(field)) else None for _, field in CATEGORY_FIELDS]
        known = sum(value for value in values if value is not None)
        # Never normalize inconsistent category sums into plausible shares.
        if known > total or (all(value is not None for value in values) and known != total):
            complete = {key: False for key, _ in CATEGORY_FIELDS}
            unclassified += total
            continue
        for (key, _), value in zip(CATEGORY_FIELDS, values):
            if value is not None:
                amounts[key] += value
            elif total > 0:
                complete[key] = False
        unclassified += total - known
    categories = [
        {'key': key, 'quantity': amounts[key] if complete[key] else None,
         'share': _ratio(amounts[key], quantity, 100) if complete[key] and defect_totals_valid else None}
        for key, _ in CATEGORY_FIELDS
    ]
    incoming = amounts['injection'] + amounts['outsourcing'] if complete['injection'] and complete['outsourcing'] else None
    major = max((category for category in categories if category['share'] is not None and category['share'] > 0),
                key=lambda category: category['share'], default=None)
    return {
        'rate': _ratio(quantity, actual + quantity, 100) if totals_valid else None,
        'quantity': quantity, 'population': actual + quantity,
        'categories': categories, 'major': major,
        'unclassified': {'quantity': unclassified, 'share': _ratio(unclassified, quantity, 100) if defect_totals_valid else None},
        'incoming': {'quantity': incoming, 'share': _ratio(incoming, quantity, 100) if incoming is not None and defect_totals_valid else None},
    }


def build_page_kpis(records, selected_date):
    """Pure metric projection, also accepting incomplete inputs for contract tests."""
    selected_date = selected_date.isoformat() if isinstance(selected_date, date) else selected_date
    parse_kpi_date(selected_date)
    by_date = {}
    for row in records:
        record_date = row['date'].isoformat() if isinstance(row['date'], date) else row['date']
        by_date.setdefault(record_date, []).append(row)
    selected = by_date.get(selected_date, [])
    comparison_dates = sorted((value for value in by_date if value < selected_date), reverse=True)[:7]
    previous = [_daily_metrics(by_date[value]) for value in comparison_dates]
    current = _daily_metrics(selected)
    achievement_mean, achievement_days = _mean([day['achievement'] for day in previous])
    upph_mean, upph_days = _mean([day['upph'] for day in previous])
    staffed = [row for row in selected if _positive(row.get('workers'))]
    lines = sorted({row['line_no'].strip() for row in selected if (row.get('line_no') or '').strip()})
    return {
        'date': selected_date, 'recordCount': len(selected), 'comparisonDates': comparison_dates,
        'achievement': {
            'value': current['achievement'], 'previousMean': achievement_mean,
            'deltaPp': current['achievement'] - achievement_mean if current['achievement'] is not None and achievement_mean is not None else None,
            'comparisonDays': achievement_days, 'plan': current['plan'], 'actual': current['actual'],
        },
        'shortfall': _shortfall_parts(selected), 'defects': _defect_metrics(selected),
        'upph': {
            'value': current['upph'], 'previousMean': upph_mean,
            'deltaPercent': (current['upph'] / upph_mean - 1) * 100 if current['upph'] is not None and upph_mean is not None and upph_mean > 0 else None,
            'comparisonDays': upph_days, 'recordCount': current['productivityRecordCount'], 'workerHours': current['workerHours'],
        },
        'lines': {'count': len(lines), 'values': lines},
        'staffing': {'averagePerRecord': sum(row['workers'] for row in staffed) / len(staffed) if staffed else None,
                     'recordCount': len(staffed)},
    }


def page_kpis(queryset, selected_date):
    """Two queries; load selected date plus seven recorded dates, without JSON."""
    previous_dates = list(queryset.filter(date__lt=selected_date).order_by('-date')
                          .values_list('date', flat=True).distinct()[:7])
    rows = queryset.filter(date__in=[selected_date, *previous_dates]).order_by('date', 'id').values(*KPI_FIELDS).annotate(
        total_defect_qty=F('processing_defect') + F('injection_defect') + F('outsourcing_defect'))
    return build_page_kpis(rows, selected_date)


def filter_shortfall_parts(queryset, selected_date):
    """Determine full-part daily shortfall before search or other row filters.

    Keep this normalization identical to the KPI's grouping and respect the
    caller's visibility scope. QuerySet subqueries keep pagination/export bound
    to the same selection without passing an unbounded record-ID list.
    """
    selected = queryset.filter(date=selected_date).order_by().annotate(_kpi_part=Upper(Trim('part_no')))
    parts = selected.values('_kpi_part').annotate(
        _kpi_plan=Sum('plan_qty'), _kpi_actual=Sum('actual_qty'),
        _kpi_invalid=Count('id', filter=Q(plan_qty__lt=0) | Q(actual_qty__lt=0) | Q(plan_qty__isnull=True) | Q(actual_qty__isnull=True)),
    ).filter(_kpi_part__gt='', _kpi_plan__gt=F('_kpi_actual'), _kpi_invalid=0).values('_kpi_part')
    return selected.filter(_kpi_part__in=Subquery(parts))
