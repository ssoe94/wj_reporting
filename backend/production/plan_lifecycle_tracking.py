"""Bounded stored work-order tracking; GET projection never calls MES or writes."""
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from time import monotonic

from django.db import DatabaseError, transaction
from django.db.models import Case, F, IntegerField, OuterRef, Q, Subquery, Value, When
from django.utils import timezone

from .ai_metrics import SHANGHAI_TZ
from .mes_execution_contract import mes_id
from .models import PlanMaterialApproval, PlanMesRequest, PlanWorkOrder, ProductionMesReportRecord, ProductionPlan
from .plan_workflow import digest


MAX_TRACKING_ROWS = 500
MAX_REPORT_IDS = 25
MAX_REPORT_SCAN = 500
COUNTER_GAP_MINIMUM = Decimal('10')
COUNTER_GAP_FRACTION = Decimal('0.20')
ACTIVE_STALE_AFTER = timedelta(minutes=10)


def _chunks(values, size=400):
    values = list(values)
    for start in range(0, len(values), size):
        yield values[start:start + size]


def _date_time(value):
    try:
        result = datetime.fromisoformat(value) if isinstance(value, str) else value
        return result if isinstance(result, datetime) and result.utcoffset() is not None else None
    except (TypeError, ValueError):
        return None


def _number(value):
    if type(value) not in (str, int, Decimal):
        return None
    try:
        result = Decimal(value)
        return result if result.is_finite() and result >= 0 else None
    except InvalidOperation:
        return None


def _amount(value):
    result = _number(value)
    return format(result, 'f') if result is not None else None


def _get(value, name, default=None):
    return value.get(name, default) if isinstance(value, dict) else getattr(value, name, default)


def _business_date(now):
    return (now.astimezone(SHANGHAI_TZ) - timedelta(hours=8)).date()


def project_order(order, observation, actions=(), *, now=None, estimated_quantity=None):
    """Pure display projection. A closed order without receipt evidence is not complete."""
    now = now or timezone.now()
    intent = order.approved_snapshot
    observed = (_get(observation, 'payload') or {}) if _get(observation, 'order_version') == order.version else {}
    checked = _date_time(_get(observation, 'checked_at')) if observed else None
    warnings = {item for item in observed.get('warnings', ()) if isinstance(item, str)}
    if ('permission_required' in (_get(order, 'dispatch_evidence') or {}).get('blockers', [])
            or any((_get(action, 'evidence') or {}).get('code') == 'permission_required' for action in actions)):
        warnings.add('permission_required')
    for action in actions:
        code = (_get(action, 'evidence') or {}).get('code')
        if code in ('waiting_tasks_block_close', 'unfinished_tasks_block_close', 'task_closure_unverified',
                    'mes_confirmation_required', 'material_input_review_required', 'zero_report_force_finished',
                    'close_rejected', 'report_sync_pending'):
            warnings.add(code)
    if observation is not None and _get(observation, 'order_version') != order.version:
        warnings.add('tracking_version_changed')
    status = observed.get('order_status')
    task_status = observed.get('task_status')
    stage = 'material' if intent.get('setup') else 'draft'
    if order.mes_id:
        stage = 'created'
    if order.dispatch_state == 'confirmed' or type(status) is int and status in (2, 3, 4):
        stage = 'dispatched'
    if type(task_status) is int and task_status in (2, 3):
        stage = 'started'
    if type(task_status) is int and task_status == 4:
        stage = 'finished'
    if type(status) is int and status == 5:
        stage = 'complete' if observed.get('inbound_record_verified') is True else 'closed'
    elif checked is not None and now - checked > ACTIVE_STALE_AFTER:
        warnings.add('tracking_stale')

    reported = _number(observed.get('reported_quantity'))
    inbound = _number(observed.get('inbound_quantity'))
    estimate = _number(estimated_quantity)
    planned = _number(observed.get('planned_quantity'))
    task_planned = _number(observed.get('task_planned_quantity'))
    end = _date_time(intent.get('planned_end'))
    if reported == 0 and end is not None and now >= end:
        warnings.add('zero_report_at_close')
    if reported is not None and estimate is not None and abs(reported - estimate) > max(
            COUNTER_GAP_MINIMUM, estimate * COUNTER_GAP_FRACTION):
        warnings.add('counter_report_gap')
    if reported is not None and inbound is not None and inbound < reported:
        warnings.add('inbound_below_report')
    update = next((action for action in actions if _get(action, 'kind') == 'update_quantity'
        and _get(action, 'state') == 'confirmed'
        and (_get(action, 'intent') or {}).get('order_version') == order.version - 1), None)
    if planned is not None and task_planned is not None and planned != task_planned:
        if update is None:
            warnings.add('task_quantity_mismatch')
        else:
            warnings.discard('task_quantity_mismatch')
            warnings.add('task_quantity_not_updated')
    elif update is not None and task_planned is None and 'task_quantity_unverified' in (
            (_get(update, 'evidence') or {}).get('warnings') or ()):
        warnings.add('task_quantity_unverified')
    first_qc = observed.get('first_qc') if isinstance(observed.get('first_qc'), dict) else None
    patrol = observed.get('patrol') if isinstance(observed.get('patrol'), dict) else None
    if first_qc and first_qc.get('state') == 'pending':
        warnings.add('first_qc_pending')
    starts = [action for action in actions if _get(action, 'kind') == 'start']
    if starts:
        latest = max(starts, key=lambda item: (str(_get(item, 'created_at', '')), str(_get(item, 'uid', ''))))
        if _get(latest, 'state') in ('failed', 'rejected', 'blocked'):
            warnings.add('start_failed')
    members = intent.get('members', [])
    start = _date_time(intent.get('planned_start'))
    return {
        'uid': str(order.uid), 'order_uid': str(order.uid), 'work_order_code': order.code,
        'version': order.version, 'plan_uid': members[0] if len(members) == 1 else None,
        'business_date': start.astimezone(SHANGHAI_TZ).date().isoformat() if start else None,
        'plan_type': order.plan_type, 'machine_name': intent.get('machine_name'),
        'part_no': intent.get('part_no'), 'sequence': intent.get('sequence'), 'stage': stage,
        'planned_quantity': _amount(intent.get('quantity')), 'task_planned_quantity': _amount(task_planned),
        'reported_quantity': _amount(reported), 'inbound_quantity': _amount(inbound),
        'estimated_quantity': _amount(estimate), 'first_qc': first_qc, 'patrol': patrol,
        'inbound_record_verified': observed.get('inbound_record_verified') is True,
        'observed_at': checked.isoformat() if checked else None, 'warnings': sorted(warnings),
    }


def _counter_estimates(orders, now):
    """Use current plan IDs/versions, never the allocator's display sequence."""
    from injection.models import InjectionProductionPartDay
    from .ai_retrievers import get_injection_summary, parse_machine_number

    targets = {}
    for order in orders:
        intent = order.approved_snapshot
        members = intent.get('members', [])
        if order.plan_type == 'injection' and len(members) == 1:
            targets.setdefault(members[0], []).append(order)
    plans = {}
    for batch in _chunks(targets):
        for plan in ProductionPlan.objects.filter(work_uid__in=batch):
            plans[str(plan.work_uid)] = plan
    selected, result = {}, {}
    for uid, related in targets.items():
        plan = plans.get(uid)
        if plan is None:
            continue
        for order in related:
            if order.approved_snapshot.get('versions', {}).get(uid) == plan.work_version:
                selected.setdefault(plan.pk, (plan, []))[1].append(order.uid)
    today = _business_date(now)
    current = [plan for plan, _ in selected.values() if plan.plan_date == today]
    if current:
        machines = {number for plan in current if (number := parse_machine_number(plan.machine_name)) is not None}
        summary = get_injection_summary(today, machine_numbers=sorted(machines), scope_capacity_to_machines=True)
        for machine in summary.get('machine_rows', []):
            if machine.get('latest_capacity_time') is None:
                continue
            for row in machine.get('parts', []):
                if row.get('plan_id') in selected:
                    for uid in selected[row['plan_id']][1]:
                        result[uid] = row.get('estimated_qty')
    archived = {pk: value for pk, value in selected.items() if value[0].plan_date < today}
    for batch in _chunks(archived):
        rows = InjectionProductionPartDay.objects.filter(plan_id_snapshot__in=batch).values_list(
            'plan_id_snapshot', 'machine_day__day__business_date', 'observed_qty')
        for plan_id, business_date, quantity in rows:
            plan, order_ids = archived[plan_id]
            if business_date == plan.plan_date:
                for uid in order_ids:
                    result[uid] = quantity
    return result


def read_tracking_rows(orders, *, now=None):
    """Bounded DB-only helper for a preselected work-order list."""
    from .models import PlanOrderAction, PlanOrderObservation

    now = now or timezone.now()
    orders = list(orders[:MAX_TRACKING_ROWS + 1])
    if len(orders) > MAX_TRACKING_ROWS:
        raise ValueError('Select at most 500 work orders.')
    if not orders:
        return []
    observations, actions = {}, defaultdict(list)
    try:
        for batch in _chunks(order.uid for order in orders):
            observations.update({row.order_id: row for row in PlanOrderObservation.objects.filter(order_id__in=batch)})
            latest = PlanOrderAction.objects.filter(order_id=OuterRef('order_id'), kind=OuterRef('kind'))\
                .order_by('-created_at', '-uid').values('pk')[:1]
            for row in PlanOrderAction.objects.filter(order_id__in=batch,
                    kind__in=('start', 'finish', 'force_finish', 'resume', 'cancel', 'close', 'update_quantity'),
                    pk=Subquery(latest)):
                actions[row.order_id].append(row)
    except DatabaseError as error:
        if not _schema_missing(error):
            raise
        return [{**project_order(order, None, now=now), 'warnings': ['tracking_schema_unavailable']}
                for order in orders]
    estimates = _counter_estimates(orders, now)
    return [project_order(order, observations.get(order.uid), actions[order.uid], now=now,
                          estimated_quantity=estimates.get(order.uid)) for order in orders]


def _report_ids(order, now):
    """Local reports contribute causal IDs only, never approximate WO quantities."""
    start = _date_time(order.approved_snapshot.get('planned_start'))
    rows = ProductionMesReportRecord.objects.filter(
        raw_payload__workOrderCode=order.code, report_time__gte=start, report_time__lte=now,
    ).order_by('-report_time', '-id').values_list('report_record_id', 'raw_payload')[:MAX_REPORT_SCAN + 1]
    identifiers, truncated = set(), False
    for index, (stored_id, payload) in enumerate(rows):
        if index == MAX_REPORT_SCAN:
            truncated = True
            break
        try:
            if (payload.get('workOrderCode') != order.code
                    or str(mes_id(payload.get('workOrderId'))) != order.mes_id):
                continue
            identifier = mes_id(payload.get('reportRecordId'))
            if stored_id is not None and identifier != mes_id(stored_id):
                continue
        except (ValueError, TypeError):
            continue
        identifiers.add(identifier)
        if len(identifiers) > MAX_REPORT_IDS:
            truncated = True
            break
    return tuple(sorted(identifiers)[:MAX_REPORT_IDS]), ['report_ids_truncated'] if truncated else []


def _schema_missing(error):
    return (getattr(error.__cause__, 'sqlstate', None) == '42P01'
            or 'no such table' in str(error).lower() or 'does not exist' in str(error).lower())


def sync_daily_tracking(*, now=None, transport_factory=None, max_orders=10, max_seconds=60):
    """Provider reads outside transactions, followed by version-fenced local saves."""
    from .models import PlanOrderObservation

    if type(max_orders) is not int or not 1 <= max_orders <= 50:
        raise ValueError('Track 1–50 orders per batch.')
    if type(max_seconds) not in (int, float) or not 0 < max_seconds <= 60:
        raise ValueError('Tracking budget must be within 60 seconds.')
    now = now or timezone.now()
    today = _business_date(now)
    started = monotonic()
    result = {'status': 'completed', 'selected': 0, 'saved': 0, 'stale': 0, 'failed': 0, 'skipped': 0}
    try:
        latest_actor = PlanMesRequest.objects.filter(work_order_id=OuterRef('pk'), operation='create')\
            .order_by('-created_at', '-uid').values('actor_id')[:1]
        orders = list(PlanWorkOrder.objects.filter(approved_snapshot__daily_order=True,
            approved_snapshot__planned_start__gte=(today - timedelta(days=29)).isoformat(),
            approved_snapshot__planned_start__lt=(today + timedelta(days=1)).isoformat(),
        ).exclude(mes_id='').annotate(_tracking_actor=Subquery(latest_actor),
            _priority=Case(
                When(approved_snapshot__planned_start__gte=(today - timedelta(days=1)).isoformat(), then=Value(0)),
                When(tracking_snapshot__payload__order_status=5,
                     tracking_snapshot__payload__inbound_record_verified=True, then=Value(2)),
                default=Value(1), output_field=IntegerField()))
            .filter(Q(tracking_snapshot__isnull=True)
                | ~Q(tracking_snapshot__order_version=F('version'))
                | Q(tracking_snapshot__payload__report_sync__isnull=False,
                    tracking_snapshot__payload__order_status__isnull=True)
                | Q(_priority=0, tracking_snapshot__checked_at__lte=now - timedelta(minutes=5))
                | Q(_priority=1, tracking_snapshot__checked_at__lte=now - timedelta(hours=1))
                | Q(_priority=2, tracking_snapshot__checked_at__lte=now - timedelta(days=1)))
            .order_by('_priority', F('tracking_snapshot__checked_at').asc(nulls_first=True), 'created_at', 'uid')[:max_orders])
        result['selected'] = len(orders)
        if not orders:
            return result
        approval_ids = {pk for order in orders for pk in order.approved_snapshot.get('approval_ids', [])
                        if type(pk) is int and pk > 0}
        actors = dict(PlanMaterialApproval.objects.filter(pk__in=approval_ids).values_list('pk', 'actor_id'))
        for order in orders:
            if monotonic() - started >= max_seconds:
                result['status'] = 'budget_exhausted'
                break
            actor_id = order._tracking_actor or next((actors[pk] for pk in order.approved_snapshot.get('approval_ids', [])
                                                     if actors.get(pk)), None)
            if actor_id is None or _date_time(order.approved_snapshot.get('planned_start')) is None:
                result['skipped'] += 1
                continue
            version, fingerprint = order.version, digest(order.approved_snapshot)
            ids, warnings = _report_ids(order, now)
            try:
                if transport_factory is None:
                    from .plan_lifecycle_transport import PlanLifecycleTransport
                    factory = PlanLifecycleTransport
                else:
                    factory = transport_factory
                read_started_at = timezone.now()
                payload = factory(actor_id=actor_id).read_snapshot(order, report_ids=ids)
                if not isinstance(payload, dict):
                    raise ValueError('Expected a tracking payload.')
                payload = {**payload, 'warnings': sorted(set(payload.get('warnings', [])) | set(warnings))}
            except Exception as error:
                result['failed'] += 1
                if getattr(error, 'code', '') != 'permission_required':
                    continue
                # Persist the fixed reason for the DB-only UI, with unknown
                # quantities rather than promoting a stale observation.
                payload = {'warnings': ['permission_required']}
            with transaction.atomic():
                current = PlanWorkOrder.objects.select_for_update().get(pk=order.pk)
                if current.version != version or digest(current.approved_snapshot) != fingerprint:
                    result['stale'] += 1
                    continue
                if PlanOrderObservation.objects.filter(order=current, checked_at__gt=read_started_at).exists():
                    # Actions may advance a task without changing the order version.
                    result['stale'] += 1
                    continue
                observation = PlanOrderObservation.objects.filter(order=current, order_version=version).first()
                evidence = observation.payload.get('report_sync') if observation else None
                if evidence is not None:
                    payload['report_sync'] = evidence
                PlanOrderObservation.objects.update_or_create(order=current,
                    defaults={'order_version': version, 'payload': payload})
                result['saved'] += 1
    except DatabaseError as error:
        result['status'] = 'schema_unavailable' if _schema_missing(error) else 'database_unavailable'
    return result
