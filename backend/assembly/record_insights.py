"""Bounded read projections for the assembly records screen."""
import re

from django.db import connections
from django.db.models import Case, F, IntegerField, Sum, Value, When, Count
from django.db.models.functions import Greatest

from .performance import ratio

HISTORY_LIMIT = 10
MAX_ANCHORS = 100
MAX_RECORD_ID = 2**63 - 1


def positive_record_id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[1-9][0-9]{0,18}', value):
        raise ValueError('Invalid record ID.')
    result = int(value)
    if result > MAX_RECORD_ID:
        raise ValueError('Invalid record ID.')
    return result


def parse_record_ids(value):
    if not isinstance(value, str) or len(value) > 2000:
        raise ValueError('Provide 1 to 100 record IDs.')
    tokens = value.split(',')
    if not 1 <= len(tokens) <= MAX_ANCHORS:
        raise ValueError('Provide 1 to 100 record IDs.')
    return list(dict.fromkeys(positive_record_id(token) for token in tokens))


def uph_sparklines(queryset, record_ids):
    """Two queries, at most 1000 returned points, no JSON or per-row round trips.

    The queryset is compiled as a parameterized CTE so any caller-level visibility
    scope applies to both anchors and historical observations. Ranking happens in
    the database before rows cross the connection. Ties use saved date then ID.
    """
    anchors = list(queryset.filter(id__in=record_ids).values('id', 'date', 'part_no'))
    if len(anchors) != len(record_ids):
        raise LookupError('One or more production records are unavailable.')
    scope = queryset.filter(
        part_no__in={row['part_no'] for row in anchors},
        date__lte=max(row['date'] for row in anchors),
    ).order_by().values('id', 'date', 'part_no', 'line_no', 'workers', 'actual_qty', 'operation_time')
    scope_sql, scope_params = scope.query.get_compiler(using=queryset.db).as_sql()
    placeholders = ', '.join(['%s'] * len(record_ids))
    sql = f'''
        WITH scoped_reports AS ({scope_sql}), ranked AS (
            SELECT anchor.id AS anchor_id, report.id, report.date,
                   report.line_no, report.workers, report.actual_qty, report.operation_time,
                   ROW_NUMBER() OVER (
                       PARTITION BY anchor.id ORDER BY report.date DESC, report.id DESC
                   ) AS position
            FROM scoped_reports AS anchor
            JOIN scoped_reports AS report ON report.part_no = anchor.part_no
              AND (report.date < anchor.date OR (report.date = anchor.date AND report.id <= anchor.id))
            WHERE anchor.id IN ({placeholders})
        )
        SELECT anchor_id, id, date, line_no, workers, actual_qty, operation_time
        FROM ranked WHERE position <= %s ORDER BY anchor_id, date, id
    '''
    by_id = {row['id']: {
        'record_id': row['id'], 'part_no': row['part_no'],
        'count': 0, 'valid_count': 0, 'points': [],
    } for row in anchors}
    with connections[queryset.db].cursor() as cursor:
        cursor.execute(sql, [*scope_params, *record_ids, HISTORY_LIMIT])
        for anchor_id, record_id, record_date, line_no, workers, actual, minutes in cursor.fetchall():
            uph = ratio(actual, minutes, 60)
            by_id[anchor_id]['points'].append({
                'id': record_id, 'date': record_date, 'line_no': line_no,
                'workers': workers, 'uph': uph,
            })
            by_id[anchor_id]['count'] += 1
            by_id[anchor_id]['valid_count'] += uph is not None
    return {'limit': HISTORY_LIMIT, 'results': [by_id[record_id] for record_id in record_ids]}


def daily_performance(queryset, start_date, end_date, days):
    """Aggregate only recorded dates. Missing runtime never dilutes weighted UPH."""
    grouped = queryset.filter(date__range=(start_date, end_date)).order_by('date').values('date').annotate(
        count=Count('id'), plan_total=Sum('plan_qty'), actual_total=Sum('actual_qty'),
        total_defect_qty=Sum(F('injection_defect') + F('outsourcing_defect') + F('processing_defect')),
        shortfall=Sum(Greatest(F('plan_qty') - F('actual_qty'), Value(0))),
        timed_actual=Sum(Case(When(operation_time__gt=0, actual_qty__gte=0, then=F('actual_qty')),
                             default=Value(0), output_field=IntegerField())),
        timed_minutes=Sum(Case(When(operation_time__gt=0, actual_qty__gte=0, then=F('operation_time')),
                              default=Value(0), output_field=IntegerField())),
    )
    rows = [{**row, 'plan_qty': row['plan_total'], 'actual_qty': row['actual_total']} for row in grouped]
    fields = ('count', 'plan_qty', 'actual_qty', 'total_defect_qty', 'shortfall', 'timed_actual', 'timed_minutes')
    totals = {field: sum(row[field] for row in rows) for field in fields}

    def project(row):
        return {**{field: row[field] for field in fields[:5]},
                'achievement_rate': ratio(row['actual_qty'], row['plan_qty'], 100),
                'defect_rate': ratio(row['total_defect_qty'], row['actual_qty'] + row['total_defect_qty'], 100, 2),
                'uph': ratio(row['timed_actual'], row['timed_minutes'], 60)}

    return {'start_date': start_date, 'end_date': end_date, 'days': days,
            'summary': project(totals),
            'results': [{'date': row['date'], **project(row)} for row in rows]}
