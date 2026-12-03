"""Read-only, bounded assembly performance projections from saved reports."""
from collections import Counter


def ratio(numerator, denominator, scale=1, digits=1):
    if denominator <= 0 or numerator < 0:
        return None
    return round(numerator / denominator * scale, digits)


def performance_payload(reports, *, part_no, include_similar, limit):
    records = []
    for report in reports:
        defect = report.total_defect_qty
        records.append({
            'id': report.id, 'date': report.date, 'line_no': report.line_no,
            'part_no': report.part_no, 'model': report.model,
            'plan_qty': report.plan_qty, 'actual_qty': report.actual_qty,
            'total_defect_qty': defect, 'operation_time': report.operation_time,
            'workers': report.workers, 'note': report.note,
            'uph': ratio(report.actual_qty, report.operation_time, 60),
            'achievement_rate': ratio(report.actual_qty, report.plan_qty, 100),
            'defect_rate': ratio(defect, report.actual_qty + defect, 100, 2),
        })
    timed = [r for r in records if r['uph'] is not None]
    planned = [r for r in records if r['achievement_rate'] is not None]
    produced = [r for r in records if r['defect_rate'] is not None]
    staffed = [r for r in records if r['workers'] > 0]
    total = lambda rows, field: sum(r[field] for r in rows)
    counts = Counter(r['part_no'] for r in records)
    return {
        'part_no': part_no, 'include_similar': include_similar, 'limit': limit,
        'count': len(records),
        'parts': [{'part_no': part, 'count': count} for part, count in sorted(counts.items())],
        'summary': {
            'count': len(records),
            'uph': ratio(total(timed, 'actual_qty'), total(timed, 'operation_time'), 60),
            'workers': ratio(total(staffed, 'workers'), len(staffed)),
            'achievement': ratio(total(planned, 'actual_qty'), total(planned, 'plan_qty'), 100),
            'defect': ratio(total(produced, 'total_defect_qty'),
                            total(produced, 'actual_qty') + total(produced, 'total_defect_qty'), 100, 2),
        },
        'results': records,
    }
