"""Read the field ledger without changing source records or station state."""

from collections import Counter, defaultdict
import csv
from dataclasses import dataclass, field
from datetime import date, timedelta
import hashlib
from itertools import groupby
import json
from operator import itemgetter
import re
from uuid import UUID

from django.core import signing
from django.db.models import Case, Count, Exists, F, OuterRef, Q, TextField, When
from django.db.models.fields.json import KT
from django.db.models.functions import Cast
from django.http import HttpResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.response import Response

from config.authentication import ScopedJWTAuthentication
from injection.cycle_time_history import business_date_at

from .base import FieldAPIView
from .event_payload import event_references
from .issuer_detection import issuance_exceptions, successful_label_scans
from .issuer_views import reported_policy_matches, station_policies
from .models import FieldArchiveEvent, FieldEvent, FieldStation, FieldStationHeartbeat
from .permissions import CanViewFieldMonitoring

CSV_LIMIT = 10_000
RESULTS = ('ok', 'ng', 'error', 'info')
SCANNER_LANES = ('A', 'B', 'W')
FORMULA_PREFIXES = ('=', '+', '-', '@', '＝', '＋', '－', '＠')
RESULT_EXCEPTION_TYPES = {
    'weigh.result': ('weight_outside_limit', 'weight_at_or_below_zero'),
    'label.dispatched': ('print_uncertain', 'print_rejected_unsent'),
    'vision.cycle': ('operation_not_confirmed', 'vision_incomplete'),
    'device.state': ('vision_device_fault', 'vision_runtime_fault'),
    'capture.pair': ('capture_pair_incomplete',),
    'vision.batch': ('uv_batch_fail',),
}
WORK_EVENT_TYPES = (
    'scan.recorded', 'weigh.result', 'label.reserved', 'label.dispatched',
    'label.reread', 'vision.cycle', 'capture.pair', 'capture.single', 'vision.batch',
)
SEARCH_FIELDS = {
    'station': ('station__station_id', 64),
    'app': ('app', 64),
    'type': ('event_type', 64),
    'result': ('result', 64),
    'reason': ('reason', 64),
    'mode': ('mode', 64),
    'lane': ('payload__device', 1),
    'barcode': ('barcode', 256),
    'serial': ('serial', 128),
    'part_no': ('part_no', 128),
    'issuer_namespace': ('issuer_namespace', 3),
    'label_print_date': ('label_print_date', 10),
    'issuance_scan': ('event_type', 4),
    'job_id': ('job_id', 128),
    'cycle_id': ('payload__ref__cycle_id', 128),
    'database_id': ('database_id', 36),
    'stand_unresolved': ('reason', 4),
    'seen_before_reset': ('payload__detail__seen_before_reset', 4),
}
JOB_DETAIL_SLOTS = tuple(f'payload__detail__job_ids__{idx}' for idx in range(3))
VISION_APPS = ('vision_backcover', 'vision_capture', 'vision_uv', 'vision_stand')
VISION_REVIEW_MODES = ('production', 'unknown', 'manual')
VISION_CYCLE_REF = 'payload__ref__cycle_id'
VISION_VERDICT = Q(result='ok', reason='occlusion_confirmed') | Q(result='ng', reason='operation_not_confirmed')
VISION_INCOMPLETE = Q(result='error', reason='vision_incomplete')
STAND_LATE_ACTION = Q(app='vision_stand', event_type='operator.action', reason='stand_late_ng')
CURSOR_SALT = 'field-monitoring-event-page-v1'


class QueryError(ValueError):
    pass


def _date(value, name):
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
        raise QueryError(f'{name} must use YYYY-MM-DD.')
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise QueryError(f'{name} must be a valid date.') from exc


def _filter_value(params, name):
    value = params.get(name, '')
    length = len(value.encode('utf-8')) if name == 'barcode' else len(value)
    if '\x00' in value or length > SEARCH_FIELDS[name][1]:
        raise QueryError(f'{name} exceeds the supported filter format.')
    return value


def _stations(params, now):
    raw_day = params.get('business_date')
    day = _date(raw_day, 'business_date') if raw_day is not None else business_date_at(now)
    stations = FieldStation.objects.order_by('station_id')
    station = _filter_value(params, 'station')
    if station:
        stations = stations.filter(station_id=station)
    stations = list(stations)
    heartbeats = {
        entry.station_id: entry
        for entry in FieldStationHeartbeat.objects.filter(station_id__in=[s.pk for s in stations])
    }
    return day, stations, heartbeats


def _health(station, heartbeat, now, policy):
    warnings = []
    if station.enabled and not reported_policy_matches(policy, heartbeat):
        warnings.append('issuer_policy_mismatch')
    if heartbeat is None:
        return 'never', warnings

    age = now - heartbeat.received_at
    if age <= timedelta(minutes=3):
        connection = 'online'
    elif age <= timedelta(minutes=15):
        connection = 'stale'
    else:
        connection = 'offline'

    if station.enabled:
        if connection != 'online':
            warnings.append(f'connection_{connection}')
        if heartbeat.clock_offset_seconds is not None and abs(heartbeat.clock_offset_seconds) > 300:
            warnings.append('clock_offset')
        if heartbeat.duplicate_sender_until and heartbeat.duplicate_sender_until > now:
            warnings.append('duplicate_sender')
        outbox = heartbeat.payload.get('outbox') or {}
        oldest_raw = outbox.get('oldest_occurred_at')
        oldest = parse_datetime(oldest_raw) if isinstance(oldest_raw, str) else None
        if outbox.get('state') in ('blocked', 'storage_pressure') or (
            (outbox.get('pending_count') or 0) > 0
            and oldest is not None
            and oldest.tzinfo is not None
            and now - oldest > timedelta(minutes=30)
        ):
            warnings.append('upload_backlog')
    return connection, warnings


def _day_events(stations, day):
    return FieldEvent.objects.filter(
        station_id__in=[station.pk for station in stations], business_date=day, clock_suspect=False,
    ).exclude(STAND_LATE_ACTION).order_by()


def _json_text(path):
    # A cast makes comparison use Django's text lookup on SQLite as well.
    return Cast(KT(path), TextField())


def _vision_cycles(query):
    return (
        query.filter(
            VISION_VERDICT | VISION_INCOMPLETE,
            app='vision_backcover', event_type='vision.cycle',
            mode__in=VISION_REVIEW_MODES, clock_suspect=False,
        )
        .annotate(cycle_key=_json_text(VISION_CYCLE_REF))
        .filter(cycle_key__isnull=False)
        .exclude(cycle_key='')
    )


def _cycle_groups(targets, history, identity, *fields):
    # Only the anchors are date-limited. Keep IN inside CASE so PostgreSQL
    # can hash the keys instead of choosing a nested-loop semi-join when
    # today's rows are missing from the latest planner statistics.
    rows = (
        history.filter(Case(When(cycle_key__in=targets.values('cycle_key'), then=True), default=False))
        .annotate(in_scope=Q(pk__in=targets.values('pk')))
        .values(*identity, 'pk', 'business_date', 'in_scope', *fields)
        .order_by(*identity).iterator(chunk_size=1_000)
    )
    return groupby(rows, key=itemgetter(*identity))


@dataclass
class VisionConflicts:
    ids: set[int] = field(default_factory=set)
    cycles: list[tuple[int, str, date, date, bool]] = field(default_factory=list)


def _conflicted_vision_cycles(events, *, history=None):
    # Backcover cycle IDs incorporate the session. Conflicting evidence can
    # arrive after a restart, across a business day or a ledger generation.
    if history is None:
        history = FieldEvent.objects.all()
    conflicts = VisionConflicts()
    for key, group in _cycle_groups(
        _vision_cycles(events), _vision_cycles(history),
        ('station_id', 'cycle_key'), 'result', 'mode',
    ):
        rows = list(group)
        # _vision_cycles admits only verdicts and incomplete (error) rows.
        results = {row['result'] for row in rows}
        if 'error' not in results or len(results) == 1:
            continue
        ids = [row['pk'] for row in rows if row['in_scope']]
        if ids:
            days = [row['business_date'] for row in rows]
            conflicts.ids.update(ids)
            conflicts.cycles.append((*key, min(days), max(days), any(row['mode'] != 'production' for row in rows)))
    return conflicts


def _stand_promotions(events, *, history=None):
    targets = (
        events.filter(VISION_INCOMPLETE, app='vision_stand', event_type='vision.cycle')
        .annotate(cycle_key=_json_text(VISION_CYCLE_REF)).exclude(cycle_key='')
        .filter(cycle_key__isnull=False)
    )
    # Any second original makes this cycle ambiguous, even outside the
    # selected day or mode. Corrections use producer sequence, not upload time.
    if history is None:
        history = FieldEvent.objects.all()
    history = history.filter(
        Q(app='vision_stand', event_type='vision.cycle')
        | (STAND_LATE_ACTION & Q(result='ng', clock_suspect=False))
    ).annotate(cycle_key=_json_text(VISION_CYCLE_REF))
    for _, group in _cycle_groups(
        targets, history, ('station_id', 'database_id', 'cycle_key'), 'event_type', 'seq', 'mode',
    ):
        rows = list(group)
        originals = [row for row in rows if row['event_type'] == 'vision.cycle']
        if len(originals) != 1 or not originals[0]['in_scope']:
            continue
        original = originals[0]
        correction = min((row for row in rows if row['seq'] > original['seq']), key=itemgetter('seq'), default=None)
        if correction:
            yield {**original, 'corrected_day': correction['business_date']}


def _stand_promotion_rows(events):
    return list(_stand_promotions(events.filter(mode__in=VISION_REVIEW_MODES)))


def _production_counts(events, promotions, conflicts):
    counts = defaultdict(lambda: defaultdict(Counter))
    production = events.filter(mode='production').exclude(pk__in=conflicts.ids)
    rows = production.values('station_id', 'app', 'result').annotate(count=Count('pk'))
    for row in rows:
        counts[row['station_id']][row['app']][row['result']] = row['count']
    for row in promotions:
        if row['mode'] == 'production':
            results = counts[row['station_id']]['vision_stand']
            results['error'] -= 1
            results['ng'] += 1
    return counts


def _non_production_counts(events):
    counts = defaultdict(Counter)
    rows = events.exclude(mode='production').values('station_id', 'app').annotate(count=Count('pk'))
    for row in rows:
        counts[row['station_id']][row['app']] = row['count']
    return counts


def _app_counts(apps, app_status, production, non_production):
    app_names = dict.fromkeys([*apps, *(item['app'] for item in app_status), *sorted(set(production) | set(non_production))])
    totals = Counter()
    rows = []
    for app in app_names:
        results = {result: production.get(app, {}).get(result, 0) for result in RESULTS}
        totals.update(results)
        rows.append({'app': app, 'production_counts': results, 'non_production_count': non_production[app]})
    return rows, {result: totals[result] for result in RESULTS}


def _reread_overdue(events, now):
    submissions = events.filter(
        app='weigh_label', event_type='label.dispatched', reason='print_submitted',
        occurred_at__lt=now - timedelta(minutes=30),
    )
    rereads = FieldEvent.objects.filter(
        app='weigh_label', event_type='label.reread', mode='production', clock_suspect=False,
        result='ok', reason='reread_match', payload__detail__label_origin='local',
        station_id=OuterRef('station_id'), job_id=OuterRef('submission_job'),
        occurred_at__gt=OuterRef('occurred_at'), occurred_at__lte=now,
    )

    def overdue_for(job):
        return (
            submissions.annotate(submission_job=job)
            .filter(submission_job__isnull=False)
            .exclude(submission_job='')
            .filter(~Exists(rereads))
            .values_list('station_id', 'submission_job')
        )

    # Both ordinary jobs and up to three jobs sharing one physical row use the
    # same closure rule. UNION removes repeated submissions of the same job.
    return overdue_for(F('job_id')).union(
        *(overdue_for(_json_text(key)) for key in JOB_DETAIL_SLOTS)
    )


def _collect_exceptions(stations, heartbeats, events, day, now, policies, promotions, conflicts, add):
    promoted_counts = Counter((row['station_id'], row['mode']) for row in promotions)
    for row in promotions:
        first, last = sorted((row['business_date'], row['corrected_day']))
        add(row['station_id'], 'stand_late_ng', 1, app='vision_stand', database_id=str(row['database_id']),
            cycle_id=row['cycle_key'], **{'from': first.isoformat(), 'to': last.isoformat()})

    production = events.filter(mode='production')
    exception_types = (Q(app='barcode', event_type='scan.recorded', result='ng')
                       | Q(app='vision_stand', event_type='vision.cycle', result='ng')
                       | Q(app__in=VISION_APPS, event_type='operator.action', reason='vision_source_gap'))
    for event_type, reasons in RESULT_EXCEPTION_TYPES.items():
        exception_types |= Q(event_type=event_type, reason__in=reasons)
    reviewable = events.filter(Q(mode='production') | Q(app__in=VISION_APPS, mode__in=VISION_REVIEW_MODES))
    for item in reviewable.exclude(pk__in=conflicts.ids).filter(exception_types).values(
        'station_id', 'app', 'event_type', 'reason', 'result', 'mode',
    ).annotate(count=Count('pk')):
        count = item['count']
        filters = {}
        if (item['app'], item['event_type'], item['result'], item['reason']) == (
                'vision_stand', 'vision.cycle', 'error', 'vision_incomplete'):
            filters['stand_unresolved'] = 'true'
            count -= promoted_counts[(item['station_id'], item['mode'])]
            if count == 0:
                continue
        add(
            item['station_id'], item['reason'], count, app=item['app'], type=item['event_type'],
            reason=item['reason'], result=item['result'], mode=item['mode'], **filters,
        )

    rescans = production.filter(
        app='barcode', event_type='scan.recorded', result='ok', payload__detail__seen_before_reset=True,
    ).values('station_id').annotate(count=Count('pk'))
    for item in rescans:
        add(item['station_id'], 'barcode_seen_before_reset', item['count'], app='barcode',
            type='scan.recorded', result='ok', mode='production', seen_before_reset='true')

    for station_id, cycle_id, first_day, last_day, has_non_production in conflicts.cycles:
        scope = {} if has_non_production else {'mode': 'production'}
        add(station_id, 'vision_cycle_conflict', 1, app='vision_backcover', type='vision.cycle', cycle_id=cycle_id,
            **{'from': first_day.isoformat(), 'to': last_day.isoformat(), **scope})

    for station_id, job_id in _reread_overdue(production, now).iterator(chunk_size=1_000):
        add(station_id, 'print_reread_overdue', 1, app='weigh_label', job_id=job_id, mode='production')

    active_apps = production.filter(
        station_id=OuterRef('station_id'), app=OuterRef('app'), event_type__in=WORK_EVENT_TYPES,
    )
    for item in events.filter(
        mode__in=('test', 'demo', 'manual'),
    ).filter(Exists(active_apps)).values('station_id', 'app', 'mode').annotate(count=Count('pk')):
        add(item['station_id'], 'non_production_activity', item['count'], app=item['app'], mode=item['mode'])

    for station in stations:
        heartbeat = heartbeats.get(station.pk)
        _, warnings = _health(station, heartbeat, now, policies[station.pk])
        for warning in warnings:
            add(station.pk, warning, 1)
        if station.enabled and heartbeat is not None:
            fault_counts = Counter(
                (device['app'], device['state']) for device in heartbeat.payload.get('devices', [])
                if device['state'] in ('fault', 'disconnected')
            )
            for (app, state), count in fault_counts.items():
                add(station.pk, f'device_{state}', count, app=app, type='device.state')

    issuance_exceptions(stations, day, add)


def _exceptions(stations, heartbeats, events, day, now):
    by_id = {item.pk: item for item in stations}
    rows = []
    lookup_date = day.isoformat()
    policies = station_policies(stations)

    def add(station_id, code, count, **filters):
        station = by_id[station_id]
        rows.append({
            'station_id': station.station_id,
            'display_name': station.display_name,
            'reason': code,
            'count': count,
            'filters': {'from': lookup_date, 'to': lookup_date, 'station': station.station_id, **filters},
        })

    _collect_exceptions(stations, heartbeats, events, day, now, policies,
                        _stand_promotion_rows(events), _conflicted_vision_cycles(events), add)
    return sorted(rows, key=lambda row: (
        row['station_id'], row['reason'], row['filters'].get('app', ''),
        row['filters'].get('mode', ''), row['filters'].get('job_id', ''),
        row['filters'].get('cycle_id', ''),
    ))


def _exception_counts(stations, heartbeats, events, day, now, policies, promotions, conflicts):
    counts = Counter()

    def add(station_id, _code, count, **_filters):
        counts[station_id] += count

    if stations:
        _collect_exceptions(stations, heartbeats, events, day, now, policies, promotions, conflicts, add)
    return counts


def _event_search(params):
    first = params.get('from')
    last = params.get('to')
    today = business_date_at(timezone.now()).isoformat()
    start = _date(first if first is not None else last if last is not None else today, 'from')
    end = _date(last if last is not None else start.isoformat(), 'to')
    if start > end:
        raise QueryError('from must not follow to.')

    archive = params.get('archive', '')
    if archive not in ('', 'true'):
        raise QueryError('archive must be true.')
    model = FieldArchiveEvent if archive else FieldEvent
    query = model.objects.filter(business_date__range=(start, end))
    scope = {'from': start.isoformat(), 'to': end.isoformat()}
    if archive:
        scope['archive'] = archive
    for name, (field, _) in SEARCH_FIELDS.items():
        value = _filter_value(params, name)
        if not value:
            continue
        if archive and name in ('issuer_namespace', 'label_print_date', 'issuance_scan', 'seen_before_reset', 'stand_unresolved'):
            raise QueryError(f'{name} is available only in the live ledger.')
        if name == 'lane' and value not in SCANNER_LANES:
            raise QueryError('lane must be A, B, or W.')
        scope[name] = value
        if name == 'issuance_scan':
            if value != 'true':
                raise QueryError('issuance_scan must be true.')
            query = successful_label_scans(query)
            continue
        if name == 'stand_unresolved':
            if value != 'true':
                raise QueryError('stand_unresolved must be true.')
            query = query.filter(VISION_INCOMPLETE, app='vision_stand', event_type='vision.cycle', clock_suspect=False)
            query = query.exclude(pk__in=[row['pk'] for row in _stand_promotions(query)])
            continue
        if name == 'database_id':
            try:
                value = UUID(value)
            except ValueError as exc:
                raise QueryError('database_id must be a UUID.') from exc
        if name == 'label_print_date':
            value = _date(value, name)
        if name == 'seen_before_reset':
            if value != 'true':
                raise QueryError('seen_before_reset must be true.')
            query = query.filter(app='barcode', event_type='scan.recorded', result='ok', clock_suspect=False, **{field: True})
            continue
        lookup = Q(**{field: value})
        if name == 'job_id':
            for slot in JOB_DETAIL_SLOTS:
                lookup |= Q(**{slot: value})
        query = query.filter(lookup)
    return query.select_related('station').order_by('-occurred_at', '-pk'), scope


def _scope_digest(scope):
    return hashlib.sha256(json.dumps(scope, sort_keys=True).encode('utf-8')).hexdigest()


def _event_page(params):
    query, scope = _event_search(params)
    raw_size = params.get('page_size', '100')
    if not re.fullmatch(r'[1-9][0-9]{0,2}', raw_size) or int(raw_size) > 500:
        raise QueryError('page_size must be between 1 and 500.')
    size = int(raw_size)
    scope_hash = _scope_digest(scope)
    cursor = params.get('cursor')
    if cursor:
        try:
            if len(cursor) > 1024:
                raise ValueError()
            marker = signing.loads(cursor, salt=CURSOR_SALT)
            timestamp = parse_datetime(marker['occurred_at'])
            pk = marker['pk']
            if marker['scope'] != scope_hash or timestamp is None or timestamp.tzinfo is None or type(pk) is not int:
                raise ValueError()
        except (AttributeError, KeyError, TypeError, ValueError, signing.BadSignature) as exc:
            raise QueryError('cursor does not match this search.') from exc
        query = query.filter(Q(occurred_at__lt=timestamp) | Q(occurred_at=timestamp, pk__lt=pk))

    items = list(query[: size + 1])
    next_cursor = None
    if len(items) > size:
        items.pop()
        last = items[-1]
        next_cursor = signing.dumps(
            {'scope': scope_hash, 'occurred_at': last.occurred_at.isoformat(), 'pk': last.pk}, salt=CURSOR_SALT,
        )
    return {'results': [_row(item) for item in items], 'next_cursor': next_cursor}


def _row(event):
    device = event.payload.get('device')
    return {
        'id': event.pk,
        'station_id': event.station.station_id,
        'business_date': event.business_date,
        'app': event.app,
        'type': event.event_type,
        'result': event.result,
        'reason': event.reason,
        'mode': event.mode,
        'lane': device if device in SCANNER_LANES else None,
        'occurred_at': event.occurred_at,
        'received_at': event.received_at,
        'barcode': event.barcode,
        'serial': event.serial,
        'part_no': event.part_no,
        'status_raw': event.payload.get('status_raw'),
        'ref': event_references(event),
        'detail': event.payload.get('detail', {}),
        'clock_suspect': event.clock_suspect,
        'clock_offset_seconds': event.clock_offset_seconds,
    }


def _csv_cell(value):
    if isinstance(value, str) and (
        value.startswith(('\t', '\r', '\n'))
        or value.lstrip(' \t\r\n\v\f\u00a0\u200b\ufeff').startswith(FORMULA_PREFIXES)
    ):
        return "'" + value
    return value


class FieldReadView(FieldAPIView):
    authentication_classes = [ScopedJWTAuthentication]
    permission_classes = [CanViewFieldMonitoring]

    def get(self, request):
        try:
            return self.read(request.query_params)
        except QueryError as exc:
            return Response({'code': 'invalid_filter', 'detail': str(exc)}, status=400)


class OverviewView(FieldReadView):
    def read(self, params):
        now = timezone.now()
        day, stations, heartbeats = _stations(params, now)
        events = _day_events(stations, day)
        promotions = _stand_promotion_rows(events)
        conflicts = _conflicted_vision_cycles(events)
        production_counts = _production_counts(events, promotions, conflicts)
        non_production_counts = _non_production_counts(events)
        policies = station_policies(stations)
        exception_counts = _exception_counts(stations, heartbeats, events, day, now, policies, promotions, conflicts)
        online_count = 0
        output = []
        for station in stations:
            heartbeat = heartbeats.get(station.pk)
            payload = heartbeat.payload if heartbeat is not None else {}
            connection, warnings = _health(station, heartbeat, now, policies[station.pk])
            online_count += connection == 'online'
            app_status = payload.get('apps', [])
            app_counts, station_totals = _app_counts(
                station.apps, app_status, production_counts[station.pk], non_production_counts[station.pk],
            )
            output.append({
                'station_id': station.station_id,
                'display_name': station.display_name,
                'apps': station.apps,
                'location': station.location,
                'line_note': station.line_note,
                'enabled': station.enabled,
                'connection': connection,
                'last_heartbeat_at': heartbeat.received_at if heartbeat is not None else None,
                'app_status': app_status,
                'devices': payload.get('devices', []),
                'outbox': payload.get('outbox'),
                'production_counts': station_totals,
                'non_production_count': sum(non_production_counts[station.pk].values()),
                'app_counts': app_counts,
                'exception_count': exception_counts[station.pk],
                'clock_offset_seconds': heartbeat.clock_offset_seconds if heartbeat is not None else None,
                'warnings': warnings,
            })
        return Response({
            'business_date': day,
            'stations': output,
            'summary': {
                'registered_pc_count': len(output),
                'online_pc_count': online_count,
                'disconnected_pc_count': len(output) - online_count,
                'exception_count': sum(exception_counts.values()),
            },
        })


class ExceptionsView(FieldReadView):
    def read(self, params):
        now = timezone.now()
        day, stations, heartbeats = _stations(params, now)
        events = _day_events(stations, day)
        rows = _exceptions(stations, heartbeats, events, day, now)
        return Response({'business_date': day, 'exceptions': rows})


class EventsView(FieldReadView):
    def read(self, params):
        return Response(_event_page(params))


class EventsCsvView(FieldReadView):
    def read(self, params):
        query, _ = _event_search(params)
        response = HttpResponse(content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="field-monitoring-events.csv"'
        response.write('\ufeff')
        fields = (
            'id', 'business_date', 'station_id', 'app', 'type', 'result', 'reason', 'mode', 'occurred_at',
            'received_at', 'barcode', 'serial', 'part_no', 'status_raw', 'clock_suspect', 'clock_offset_seconds',
            'lane',
        )
        writer = csv.writer(response)
        writer.writerow(fields)
        for index, event in enumerate(query[: CSV_LIMIT + 1].iterator(chunk_size=1_000)):
            if index == CSV_LIMIT:
                return Response({'code': 'csv_limit_exceeded', 'limit': CSV_LIMIT}, status=400)
            row = _row(event)
            writer.writerow([_csv_cell(row[field]) for field in fields])
        return response
