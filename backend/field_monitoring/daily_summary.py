"""Read-only, product-aware daily summaries of the existing live field ledger.

No source event, station, heartbeat or historical archive is changed here.
Both date ranges use the existing business_date indexes; raw events never
leave the server. Heartbeat history is not stored, so silence is not downtime.
"""

from collections import Counter, defaultdict
from datetime import datetime, time, timedelta
from itertools import groupby
from zoneinfo import ZoneInfo

from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.response import Response

from injection.cycle_time_history import business_date_at

from .contract import APP_TYPES, STATION_ID_PATTERN, STEEL_FORMAT
from .models import FieldEvent, FieldStation, FieldStationHeartbeat
from .read_views import FieldReadView, QueryError, _conflicted_vision_cycles, _date, _stand_promotions


SHANGHAI = ZoneInfo('Asia/Shanghai')
HOUR = timedelta(hours=1)
TREND_DAYS = 7
PRIMARY_TYPES = {
    'barcode': {'scan.recorded'},
    'weigh_label': {'weigh.result'},
    'vision_backcover': {'vision.cycle'},
    'vision_stand': {'vision.cycle'},
    'vision_uv': {'vision.batch'},
    'vision_capture': {'capture.pair', 'capture.single'},
}


def day_start(day):
    return datetime.combine(day, time(8), tzinfo=SHANGHAI)


def _quantity(value):
    return value if type(value) is int and value > 0 else None


def _job_ids(event):
    payload = event['payload']
    refs = payload.get('ref') or {}
    detail = payload.get('detail') or {}
    return {value for value in [event['job_id'], refs.get('job_id'), *detail.get('job_ids', [])]
            if isinstance(value, str) and value}


def _throughput(counts, hours):
    denominator = counts['ok'] + counts['ng']
    active = sum(value > 0 for value in hours)
    return {
        'active_hours': active,
        'average_uph': round(counts['processed'] / active, 2) if active else None,
        'peak_uph': max(hours) if active else None,
        'defect_rate': round(counts['ng'] / denominator * 100, 4) if denominator else None,
    }


def _is_observation(event):
    """Only explicit scan/camera evidence from adapters without a confirmed work mode."""
    if event['mode'] != 'unknown':
        return False
    if event['app'] == 'barcode':
        return event['event_type'] == 'scan.recorded'
    return (event['app'] == 'vision_backcover' and event['event_type'] == 'vision.cycle'
            and event['reason'] == 'slv_camera_result'
            and (event['payload'].get('detail') or {}).get('scope') == 'camera_calculation')


class AppDay:
    def __init__(self, start):
        self.start = start
        self.counts = Counter()
        self.hours = [0] * 24
        self.observed = Counter()
        self.observed_hours = [0] * 24
        self.camera_results = {}
        self.parts = []
        self.previous_part = None
        self.part_segments = 0
        self.has_unknown_part = False
        self.submissions = {}
        self.rereads = {}
        self.last_received = None
        self.extras = Counter()

    def _observe(self, event):
        hour = (event['occurred_at'] - self.start) // HOUR
        result = event['result']
        if event['app'] == 'vision_backcover':
            # SLV reports per camera. Within the day, count a source once and
            # withdraw its previous contribution if its verdict is disputed.
            cycle = (event['payload'].get('ref') or {}).get('cycle_id')
            if not cycle or result not in ('ok', 'ng'):
                return
            if cycle in self.camera_results:
                prior = self.camera_results[cycle]
                if prior and prior[0] != result:
                    self.observed['processed'] -= 1
                    self.observed[prior[0]] -= 1
                    self.observed_hours[prior[1]] -= 1
                    self.camera_results[cycle] = None
                return
            self.camera_results[cycle] = (result, hour)
        else:
            self.observed['duplicate_count'] += event['reason'] == 'scan_duplicate'
            self.observed['part_mismatch_count'] += event['reason'] == 'scan_wrong_product_group'
        self.observed['processed'] += 1
        self.observed[result] += 1
        self.observed_hours[hour] += 1

    def add(self, event, *, conflicted=False, promoted=False):
        self.counts['record_count'] += 1
        received = event['received_at']
        self.last_received = max(self.last_received, received) if self.last_received else received
        if event['clock_suspect']:
            self.counts['clock_suspect_count'] += 1
            return
        if event['mode'] != 'production':
            self.counts['non_production_count'] += 1
            if not conflicted and _is_observation(event):
                self._observe(event)
            return
        if conflicted:
            self.counts['conflicted_count'] += 1
            return
        kind, app = event['event_type'], event['app']
        result = 'ng' if promoted else event['result']
        reason = event['reason']
        detail = event['payload'].get('detail') or {}
        moment = event['occurred_at']
        if result in ('error', 'info'):
            self.counts[result + '_events'] += 1
        if event['part_no'] and kind in APP_TYPES.get(app, set()):
            part = event['part_no']
            if part not in self.parts:
                self.parts.append(part)

        if kind in PRIMARY_TYPES.get(app, set()):
            # Current producers do not define a production-work job ID.
            # Weigh jobs identify individual labels; per-item IDs from other
            # apps must not turn a product count into a production-work count.
            part = event['part_no']
            if not part:
                self.has_unknown_part = True
            else:
                if self.previous_part != part:
                    self.part_segments += 1
                self.previous_part = part
            if app == 'weigh_label':
                quantity = _quantity(detail.get('quantity'))
                results = Counter({result: quantity}) if quantity is not None else Counter()
                if quantity is None:
                    self.counts['unknown_quantity_count'] += 1
            elif app == 'vision_uv':
                self.extras['tray_count'] += 1
                if detail.get('count_format') == STEEL_FORMAT and 'products' not in event['payload']:
                    counts = detail.get('product_counts')
                    results = Counter(counts or {})
                    self.extras['pending_products'] += results['pending']
                    if counts is None:
                        self.counts['unknown_quantity_count'] += 1
                else:
                    products = event['payload'].get('products') or []
                    results = Counter(product.get('result') for product in products
                                      if product.get('result') in ('ok', 'ng'))
                    if not products:
                        self.counts['unknown_quantity_count'] += 1
            else:
                results = Counter({result: 1})
            quantity = sum(results.values())
            self.counts['processed'] += quantity
            self.counts['ok'] += results['ok']
            self.counts['ng'] += results['ng']
            self.hours[int((moment - self.start).total_seconds() // 3600)] += quantity

        if app == 'weigh_label':
            jobs = _job_ids(event)
            if kind == 'label.dispatched' and result == 'info' and reason == 'print_submitted':
                quantity = _quantity(detail.get('quantity'))
                if quantity is None:
                    self.counts['unknown_quantity_count'] += 1
                else:
                    self.extras['labels_issued'] += quantity
                for job in jobs:
                    # A repeated dispatch after a reread needs a fresh confirmation.
                    self.submissions[job] = max(self.submissions.get(job, moment), moment)
                if not jobs:
                    self.extras['untracked_dispatches'] += 1
            elif kind == 'label.reread':
                if reason == 'scan_duplicate':
                    # A repeated scan is neither a new confirmation nor a
                    # label mismatch; duplicate_of only identifies its source.
                    self.extras['duplicate_count'] += 1
                elif result == 'ok' and reason == 'reread_match':
                    self.extras['reread_confirmed'] += 1
                    if detail.get('label_origin') == 'local':
                        for job in jobs:
                            self.rereads[job] = max(self.rereads.get(job, moment), moment)
                else:
                    self.extras['reread_unmatched'] += 1
            if kind == 'weigh.result' and reason in ('weight_outside_limit', 'weight_at_or_below_zero'):
                self.extras['weight_deviations'] += 1
        elif app.startswith('vision_'):
            if kind in PRIMARY_TYPES.get(app, set()) and result == 'error':
                self.extras['held_count'] += 1
        elif app == 'barcode' and kind == 'scan.recorded':
            self.extras['scan_count'] += 1
            self.extras['duplicate_count'] += reason == 'scan_duplicate'
            self.extras['part_mismatch_count'] += reason == 'scan_wrong_product_group'

    def metrics(self, cutoff):
        result = {key: self.counts[key] for key in (
            'record_count', 'processed', 'ok', 'ng', 'error_events', 'info_events',
            'clock_suspect_count', 'non_production_count', 'unknown_quantity_count', 'conflicted_count',
        )}
        if self.observed['processed']:
            result['observation'] = {
                **{key: self.observed[key] for key in (
                    'processed', 'ok', 'ng', 'duplicate_count', 'part_mismatch_count',
                )},
                'error_events': self.observed['error'], 'info_events': self.observed['info'],
                **_throughput(self.observed, self.observed_hours),
            }
        missing = [moment for job, moment in self.submissions.items()
                   if self.rereads.get(job, moment) <= moment]
        extras = {key: self.extras[key] for key in (
            'labels_issued', 'reread_confirmed', 'reread_unmatched', 'weight_deviations',
            'tray_count', 'pending_products', 'held_count', 'scan_count', 'duplicate_count', 'part_mismatch_count', 'untracked_dispatches',
        )}
        extras.update(reread_unconfirmed=len(missing),
                      scan_missing_estimate=sum(moment < cutoff - timedelta(minutes=30) for moment in missing),
                      p95_ms=None)
        result.update(
            part_numbers=self.parts, job_count=None if self.has_unknown_part else self.part_segments,
            job_basis='part_segments', extras=extras, **_throughput(result, self.hours),
        )
        return result


class Disconnects:
    """Only explicit stop/disconnect intervals, never inferred from zero output."""

    def __init__(self):
        self.open = {}
        self.intervals = []

    def add(self, event):
        if event['clock_suspect']:
            return
        kind, moment = event['event_type'], event['occurred_at']
        detail = event['payload'].get('detail') or {}
        key = event['payload'].get('device') or 'device'
        if kind in ('app.started', 'app.stopped'):
            key = 'app'
            down = kind == 'app.stopped'
        elif kind == 'device.state' and detail.get('device_state') in ('connected', 'disconnected', 'fault'):
            down = detail['device_state'] != 'connected'
        elif kind == 'device.state' and event['reason'] in ('vision_device_fault', 'vision_runtime_fault'):
            # These producers do not emit a recovery event. Mark only the
            # observed fault instant instead of inventing a long outage.
            self.intervals.append((moment, moment + timedelta(microseconds=1)))
            return
        else:
            return
        if down:
            self.open.setdefault(key, moment)
        elif key in self.open:
            self.intervals.append((self.open.pop(key), moment))

    def hours(self, start, cutoff, current_gap=None):
        intervals = [*self.intervals, *((moment, cutoff) for moment in self.open.values())]
        if current_gap is not None:
            intervals.append((current_gap, cutoff))
        return [any(begin < min(start + (index + 1) * HOUR, cutoff)
                    and end > start + index * HOUR for begin, end in intervals)
                for index in range(24)]


def summarize(day, stations, heartbeats, events, *, now, conflicts=(), promotions=()):
    """Pure aggregation also used to reconcile an authorized exported ledger."""
    start = day_start(day)
    end = start + timedelta(days=1)
    previous_start = start - timedelta(days=1)
    cutoff = min(now, end)
    days, gaps = {}, {}

    def ensure(key):
        if key not in days:
            days[key] = (AppDay(previous_start), AppDay(start))
            gaps[key] = Disconnects()
        return days[key]

    for station in stations:
        heartbeat = heartbeats.get(station.pk)
        names = [*station.apps, *(item['app'] for item in heartbeat.payload.get('apps', []))] if heartbeat else station.apps
        for app in names:
            ensure((station.pk, app))
    # Query is ordered by occurred_at then primary key, preserving part changes
    # and recovery order even when an outbox is uploaded late/out of order.
    for event in events:
        moment = event['occurred_at']
        if not previous_start <= moment < end:
            continue
        key = (event['station_id'], event['app'])
        buckets = ensure(key)
        buckets[int(moment >= start)].add(
            event, conflicted=event['id'] in conflicts, promoted=event['id'] in promotions,
        )
        gaps[key].add(event)

    by_station = {station.pk: station for station in stations}
    rows = []
    for (station_id, app), (previous, current) in sorted(days.items(), key=lambda item: (
        by_station[item[0][0]].station_id, item[0][1],
    )):
        station = by_station[station_id]
        heartbeat = heartbeats.get(station_id)
        status = next((item for item in heartbeat.payload.get('apps', []) if item['app'] == app), None) if heartbeat else None
        received = heartbeat.received_at if status else current.last_received
        age = now - received if received else None
        connection = ('never' if age is None else 'online' if age <= timedelta(minutes=3)
                      else 'stale' if age <= timedelta(minutes=15) else 'offline')
        # Current heartbeat staleness is only projected when viewing today.
        current_gap = (received + timedelta(minutes=3)
                       if day == business_date_at(now) and status and connection in ('stale', 'offline') else None)
        disconnected = gaps[(station_id, app)].hours(start, cutoff, current_gap)
        rows.append({
            'station_id': station.station_id, 'display_name': station.display_name,
            'location': station.location, 'line_note': station.line_note, 'enabled': station.enabled,
            'production_process': station.production_process,
            'injection_machine_number': station.injection_machine_number, 'assembly_line': station.assembly_line,
            'app': app, 'connection': connection, 'last_received_at': received,
            'app_state': status.get('state') if status else None,
            **current.metrics(cutoff),
            'hours': [{
                'hour': (8 + index) % 24, 'label': f'{(8 + index) % 24:02}:00',
                'processed': current.hours[index] or None, 'previous': previous.hours[index] or None,
                **({'observed': current.observed_hours[index] or None,
                    'previous_observed': previous.observed_hours[index] or None}
                   if current.observed or previous.observed else {}),
                'disconnected': disconnected[index], 'elapsed': start + index * HOUR < now,
            } for index in range(24)],
        })
    return {
        'business_date': day, 'comparison_date': day - timedelta(days=1), 'timezone': 'Asia/Shanghai',
        'starts_at': start, 'ends_at': end, 'generated_at': now, 'rows': rows,
    }


def _summary_day(params, now):
    day = _date(params['day'], 'day') if 'day' in params else business_date_at(now)
    if not 2 <= day.year <= 9998:
        raise QueryError('day must be between 0002-01-01 and 9998-12-31.')
    return day


def _summary_events(station_ids, first_day, last_day):
    # Only matching cycles on the selected stations may need evidence
    # outside the date window. Keep the event stream itself half-open.
    history = FieldEvent.objects.filter(station_id__in=station_ids)
    events = history.filter(
        business_date__range=(first_day, last_day),
        occurred_at__gte=day_start(first_day), occurred_at__lt=day_start(last_day) + timedelta(days=1),
    )
    conflicts = _conflicted_vision_cycles(events, history=history).ids
    originals = events.filter(mode='production', clock_suspect=False)
    promotions = {row['pk'] for row in _stand_promotions(originals, history=history)}
    values = events.order_by('occurred_at', 'pk').values(
        'id', 'station_id', 'app', 'event_type', 'mode', 'result', 'reason', 'part_no', 'job_id',
        'occurred_at', 'received_at', 'clock_suspect', 'payload',
    ).iterator(chunk_size=1000)
    return values, conflicts, promotions


class DailySummaryView(FieldReadView):
    def read(self, params):
        now = timezone.now()
        day = _summary_day(params, now)
        process, line, station_id = (params.get(key, '') for key in ('process', 'line', 'station'))
        if process not in ('', 'injection', 'assembly') or line not in ('', 'A', 'B', 'C', 'D'):
            raise QueryError('Unsupported process or assembly line.')
        if len(station_id) > 64 or '\x00' in station_id:
            raise QueryError('Unsupported station.')
        stations = FieldStation.objects.order_by('station_id')
        if station_id:
            stations = stations.filter(station_id=station_id)
        if process:
            stations = stations.filter(production_process=process)
        if line:
            stations = stations.filter(production_process='assembly', assembly_line=line)
        stations = list(stations)
        station_ids = [station.pk for station in stations]
        heartbeats = {entry.station_id: entry for entry in FieldStationHeartbeat.objects.filter(station_id__in=station_ids)}
        values, conflicts, promotions = _summary_events(station_ids, day - timedelta(days=1), day)
        return Response(summarize(day, stations, heartbeats, values, now=now, conflicts=conflicts, promotions=promotions))


def _trend_row(app, bucket, cutoff):
    metrics = bucket.metrics(cutoff)
    return {
        'app': app,
        **({'observation': metrics['observation']} if 'observation' in metrics else {}),
        **{key: metrics[key] for key in (
            'processed', 'ok', 'ng', 'average_uph', 'active_hours', 'record_count', 'unknown_quantity_count',
            'non_production_count', 'conflicted_count', 'clock_suspect_count',
        )},
        'extras': {key: metrics['extras'][key] for key in ('scan_count', 'duplicate_count', 'reread_confirmed')},
    }


class DailyTrendView(FieldReadView):
    """Seven consecutive business days, read once for the selected station."""

    def read(self, params):
        if any(key not in ('day', 'station') or len(values) != 1 for key, values in params.lists()):
            raise QueryError('Specify one station and at most one day.')
        station_id = params.get('station', '')
        if not STATION_ID_PATTERN.fullmatch(station_id):
            raise QueryError('A valid station is required.')
        now = timezone.now()
        day = _summary_day(params, now)
        first = day - timedelta(days=TREND_DAYS - 1)
        station = get_object_or_404(FieldStation.objects.select_related('heartbeat'), station_id=station_id)
        apps = set(station.apps)
        heartbeat = getattr(station, 'heartbeat', None)
        if heartbeat:
            apps.update(item['app'] for item in heartbeat.payload.get('apps', []))

        events, conflicts, promotions = _summary_events([station.pk], first, day)
        days = {first + timedelta(days=index): {} for index in range(TREND_DAYS)}
        # Discard each day's label job state before aggregating the next day.
        for date, group in groupby(events, key=lambda event: business_date_at(event['occurred_at'])):
            start = day_start(date)
            buckets = defaultdict(lambda: AppDay(start))
            for event in group:
                buckets[event['app']].add(
                    event, conflicted=event['id'] in conflicts, promoted=event['id'] in promotions,
                )
            apps.update(buckets)
            cutoff = min(now, start + timedelta(days=1))
            days[date] = {app: _trend_row(app, bucket, cutoff) for app, bucket in buckets.items()}

        # Keep apps aligned across all seven dates, including silent days.
        empty = {app: _trend_row(app, AppDay(day_start(day)), now) for app in sorted(apps)}
        return Response({
            'business_date': day, 'station_id': station_id,
            'days': [{'day': date, 'rows': [rows.get(app, empty[app]) for app in empty]}
                     for date, rows in days.items()],
        })
