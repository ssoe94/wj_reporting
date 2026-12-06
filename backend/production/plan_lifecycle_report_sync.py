"""Inbound report proof for the daily-order close gate. No MES report writes."""

from datetime import datetime, timedelta
from decimal import Decimal
from time import monotonic

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import F, Q
from django.db.models.fields.json import KeyTextTransform, KeyTransform
from django.utils import timezone

from .ai_metrics import SHANGHAI_TZ
from .mes_delivery_read_contract import READ_ROUTES
from .mes_execution_contract import mes_id
from .mes_progress import (
    extract_equipment_name, extract_mes_material_name, extract_qty, get_business_date,
    is_machining_progress_report, normalize_equipment_key, normalize_mes_part_no,
    normalize_plan_type, parse_report_time,
)
from .models import PlanOrderAction, PlanOrderObservation, PlanWorkOrder, ProductionMesReportRecord
from .plan_daily_orders import pilot_machines
from .plan_service_transport import PlanMesServiceTransport, writes_enabled
from .plan_workflow import digest
from .plan_workflow_transport import PlanTransportError


REPORT_LIST_PATH = READ_ROUTES['report_records']
REPORT_PAGE_SIZE = 25
MAX_REPORT_PAGES = 20
REPORT_SYNC_ORDER_LIMIT = 6
REPORT_SYNC_TIME_BUDGET = 45
PROOF_KEY = 'report_sync'


def _aware_datetime(value):
    try:
        result = datetime.fromisoformat(value) if isinstance(value, str) else value
        if isinstance(result, datetime) and result.utcoffset() is not None:
            return result
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def _window(order):
    intent = order.approved_snapshot
    start = _aware_datetime(intent.get('planned_start'))
    end = _aware_datetime(intent.get('planned_end'))
    if start is None or end is None:
        return None
    local_start = start.astimezone(SHANGHAI_TZ)
    if (local_start.hour, local_start.minute, local_start.second, local_start.microsecond) != (8, 0, 0, 0):
        return None
    if end - start != timedelta(days=1):
        return None
    return start, end


def _binding(order):
    window = _window(order)
    if (window is None or order.approved_snapshot.get('daily_order') is not True
            or not order.code.startswith('WJ-') or not order.mes_id):
        return None
    return {'order_version': order.version, 'order_digest': digest(order.approved_snapshot),
            'work_order_id': str(order.mes_id), 'window_start': window[0].isoformat(),
            'window_end': window[1].isoformat()}


def _proof_ready(order, proof):
    binding = _binding(order)
    if binding is None or not isinstance(proof, dict):
        return False
    completed = _aware_datetime(proof.get('completed_at'))
    end = _aware_datetime(binding['window_end'])
    return (completed is not None and completed >= end
            and all(proof.get(key) == value for key, value in binding.items()))


def report_sync_blocker(order):
    """Prove exact prior-day import, including a verified empty report list."""
    payload = PlanOrderObservation.objects.filter(order=order, order_version=order.version).values_list(
        'payload', flat=True).first() or {}
    proof = payload.get(PROOF_KEY)
    if _proof_ready(order, proof):
        return None
    if isinstance(proof, dict) and proof.get('reason') == 'permission_required':
        return 'permission_required'
    return 'report_sync_pending'


def report_sync_ready(order):
    return report_sync_blocker(order) is None


def report_sync_ready_order_ids(orders):
    """Bulk projection of the same version-fenced proof used by the write gate."""
    by_id = {order.pk: order for order in orders if order.mes_id}
    if not by_id:
        return set()
    observations = PlanOrderObservation.objects.filter(order_id__in=by_id).values_list(
        'order_id', 'order_version', 'payload')
    return {uid for uid, version, payload in observations if by_id[uid].version == version
            and _proof_ready(by_id[uid], payload.get(PROOF_KEY))}


def _json_storage(value):
    # The scoped service parser decodes decimal amounts exactly. Keep their
    # decimal spelling in JSON storage rather than rounding through a float.
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {key: _json_storage(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_storage(item) for item in value]
    return value


def prepare_report_row(row):
    """Existing inbound report normalization shared with the general import."""
    report_time = parse_report_time(row.get('reportTime'))
    plan_type = normalize_plan_type(row.get('processCode'))
    equipment_name = extract_equipment_name(row)
    equipment_key = normalize_equipment_key(plan_type, equipment_name) if plan_type else ''
    part_no = normalize_mes_part_no(row)
    detail_id = row.get('reportRecordDetailId') or row.get('id')
    if not detail_id or report_time is None or not plan_type or not equipment_key or not part_no:
        return None
    if plan_type == 'machining' and not is_machining_progress_report(row):
        return None
    return {
        'report_record_detail_id': int(detail_id),
        'report_record_id': row.get('reportRecordId'),
        'report_record_code': row.get('reportRecordCode') or '',
        'business_date': get_business_date(report_time),
        'plan_type': plan_type,
        'process_code': row['processCode'].strip().upper(),
        'report_time': report_time,
        'equipment_name': equipment_name,
        'equipment_key': equipment_key,
        'part_no': part_no,
        'material_name': extract_mes_material_name(row),
        'report_qty': extract_qty(row),
        'raw_payload': _json_storage(row),
    }


class DailyReportReadTransport(PlanMesServiceTransport):
    READ_PATHS = frozenset({REPORT_LIST_PATH})
    WRITE_PATHS = frozenset()

    def read_order_reports(self, order, *, deadline):
        window = _window(order)
        if window is None:
            raise PlanTransportError('report_sync_window_unverified')
        start, end_exclusive = (int(bound.timestamp() * 1000) for bound in window)
        order_id = mes_id(order.mes_id)
        records = {}
        expected_total = None
        for page in range(1, MAX_REPORT_PAGES + 1):
            if monotonic() >= deadline:
                raise PlanTransportError('report_sync_budget_exhausted')
            data = self._post(REPORT_LIST_PATH, {
                'workOrderIdList': [order_id], 'reportTimeFrom': start,
                'reportTimeTo': end_exclusive - 1, 'page': page, 'size': REPORT_PAGE_SIZE,
            }).get('data')
            if not isinstance(data, dict):
                raise PlanTransportError('report_sync_population_unverified')
            total, rows = data.get('total'), data.get('list')
            if (type(total) is not int or not 0 <= total <= REPORT_PAGE_SIZE * MAX_REPORT_PAGES
                    or expected_total not in (None, total)
                    or type(data.get('page')) is not int or data['page'] != page
                    or not isinstance(rows, list)
                    or len(rows) != min(REPORT_PAGE_SIZE, max(0, total - len(records)))):
                raise PlanTransportError('report_sync_population_unverified')
            expected_total = total
            for row in rows:
                try:
                    if (not isinstance(row, dict) or mes_id(row.get('workOrderId')) != order_id
                            or row.get('workOrderCode') != order.code or type(row.get('reportTime')) is not int
                            or not start <= row['reportTime'] < end_exclusive):
                        raise ValueError
                    detail_id = mes_id(row.get('reportRecordDetailId') or row.get('id'))
                    report_id = mes_id(row.get('reportRecordId'))
                    if detail_id in records:
                        raise ValueError
                    record = prepare_report_row(row)
                    if record is None or record['plan_type'] != order.plan_type:
                        raise ValueError
                    record['report_record_detail_id'], record['report_record_id'] = detail_id, report_id
                    records[detail_id] = record
                except (AttributeError, KeyError, OverflowError, TypeError, ValueError):
                    raise PlanTransportError('report_sync_row_unverified') from None
            if len(records) == expected_total:
                return list(records.values())
        raise PlanTransportError('report_sync_population_unverified')


def _save_sync(order, binding, attempted_at, records, *, failure_reason=None):
    """Commit all exact rows with their version-fenced watermark."""
    with transaction.atomic():
        current = PlanWorkOrder.objects.select_for_update().get(pk=order.pk)
        if _binding(current) != binding:
            return 'stale'
        existing = PlanOrderObservation.objects.filter(order=current).first()
        base = existing.payload if existing is not None and existing.order_version == current.version else {}
        if _proof_ready(current, base.get(PROOF_KEY)):
            return 'already_synced'
        proof = {**binding, 'attempted_at': attempted_at.isoformat()}
        if records is not None:
            for record in records:
                ProductionMesReportRecord.objects.update_or_create(
                    report_record_detail_id=record['report_record_detail_id'], defaults=record)
            proof['completed_at'] = max(attempted_at, timezone.now()).isoformat()
        elif failure_reason == 'permission_required':
            proof['reason'] = failure_reason
        payload = {**base, PROOF_KEY: proof}
        if existing is None:
            PlanOrderObservation.objects.create(order=current, order_version=current.version, payload=payload)
        else:
            # The report watermark does not make core observation data fresher.
            PlanOrderObservation.objects.filter(pk=existing.pk).update(order_version=current.version, payload=payload)
        return 'saved' if records is not None else 'failed'


def sync_due_order_reports(*, now=None, transport_factory=DailyReportReadTransport):
    """Backfill the whole exact prior-order window, including after a skipped cron tick."""
    machines = pilot_machines()
    if not machines or not writes_enabled() or getattr(settings, 'MES_TASK_ACTIONS_ENABLED', False) is not True:
        return {'state': 'disabled'}
    now = now or timezone.now()
    day = (now.astimezone(SHANGHAI_TZ) - timedelta(hours=8)).date()
    orders = list(PlanWorkOrder.objects.filter(code__startswith='WJ-', approved_snapshot__daily_order=True,
        approved_snapshot__machine_name__in=machines, approved_snapshot__planned_start__lt=day.isoformat(),
    ).exclude(mes_id='').filter(
        Q(tracking_snapshot__isnull=True)
        | ~Q(tracking_snapshot__order_version=F('version'))
        | (Q(tracking_snapshot__payload__report_sync__completed_at__isnull=True)
           & (Q(tracking_snapshot__payload__order_status__isnull=True)
              | ~Q(tracking_snapshot__payload__order_status=5)))
    ).annotate(
        _last_sync_attempt=KeyTextTransform('attempted_at', KeyTransform('report_sync', 'tracking_snapshot__payload'))
    ).order_by(F('_last_sync_attempt').asc(nulls_first=True), 'approved_snapshot__planned_start', 'created_at', 'uid')[
        :REPORT_SYNC_ORDER_LIMIT])
    recorded_actors = [order.dispatch_evidence.get('actor_id') for order in orders
                       if isinstance(order.dispatch_evidence, dict)]
    actor_ids = {value for value in recorded_actors if type(value) is int and value > 0}
    configured_actor = getattr(settings, 'MES_SHIFT_AUTOMATION_ACTOR_ID', 0)
    actor_ids.add(configured_actor)
    active = set(get_user_model().objects.filter(
        pk__in=[actor for actor in actor_ids if type(actor) is int and actor > 0], is_active=True,
    ).values_list('pk', flat=True))
    result = {'state': 'processed', 'selected': len(orders), 'saved': 0, 'failed': 0, 'stale': 0,
              'already_synced': 0}
    deadline = monotonic() + REPORT_SYNC_TIME_BUDGET
    for order in orders:
        if monotonic() >= deadline:
            result['state'] = 'budget_exhausted'
            break
        binding = _binding(order)
        if binding is None or _aware_datetime(binding['window_end']) > now:
            result['failed'] += 1
            continue
        actor = order.dispatch_evidence.get('actor_id') if isinstance(order.dispatch_evidence, dict) else None
        if type(actor) is not int or actor not in active:
            actor = configured_actor if configured_actor in active else None
        failure_reason = None
        try:
            records = transport_factory(actor_id=actor).read_order_reports(
                order, deadline=deadline) if actor is not None else None
        except PlanTransportError as error:
            records = None
            failure_reason = error.code
        state = _save_sync(order, binding, now, records, failure_reason=failure_reason)
        result[state] += 1
    return result


def late_report_order_ids(orders):
    """Exact task/order evidence only; comparison is against confirmed finalization."""
    orders = {order.pk: order for order in orders if order.mes_id}
    if not orders:
        return set()
    confirmed = {}
    for uid, kind, evidence in PlanOrderAction.objects.filter(order_id__in=orders, state='confirmed',
            kind__in=('finish', 'force_finish', 'cancel', 'close')).values_list('order_id', 'kind', 'evidence'):
        at = _aware_datetime(evidence.get('confirmed_at'))
        if at is None:
            continue
        if kind == 'close':
            task_id = None
        else:
            after = evidence.get('after') or {}
            task_id = str(after.get('task_id') or '')
            if not task_id:
                continue
        times = confirmed.setdefault(uid, {})
        times[task_id] = min(times.get(task_id, at), at)
    if not confirmed:
        return set()
    codes = {orders[uid].code: uid for uid in confirmed}
    earliest = min(at for times in confirmed.values() for at in times.values())
    records = ProductionMesReportRecord.objects.filter(raw_payload__workOrderCode__in=codes).filter(
        Q(created_at__gt=earliest) | Q(report_time__gt=earliest))
    result = set()
    for created, reported, raw in records.values_list('created_at', 'report_time', 'raw_payload').iterator():
        uid = codes[raw['workOrderCode']]
        if str(raw.get('workOrderId')) != orders[uid].mes_id:
            continue
        times = confirmed[uid]
        threshold = times.get(str(raw.get('taskId')), times.get(None))
        if threshold is not None and max(created, reported) > threshold:
            result.add(uid)
            if len(result) == len(confirmed):
                break
    return result
