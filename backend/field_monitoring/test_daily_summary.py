"""Daily read model: units, boundaries, access and bounded read-only queries."""

import csv
from datetime import date, datetime, timedelta, timezone
from io import StringIO
from unittest.mock import patch
from uuid import UUID

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import include, path
from rest_framework.test import APIClient

from injection.cycle_time_history import business_date_at

from .daily_summary import DailySummaryView
from .models import FieldEvent, FieldStation, FieldStationHeartbeat
from .read_views import EventsCsvView


urlpatterns = [
    path('daily/', DailySummaryView.as_view()),
    path('events.csv', EventsCsvView.as_view()),
    path('api/field/v1/', include('field_monitoring.urls')),
]
TREND = '/api/field/v1/daily-trend/'


@override_settings(ROOT_URLCONF=__name__)
class DailySummaryTests(TestCase):
    day = date(2026, 12, 8)
    start = datetime(2026, 12, 8, tzinfo=timezone.utc)  # Shanghai 08:00
    now = start + timedelta(hours=15)
    ledger = UUID('22222222-2222-4222-8222-222222222222')

    @classmethod
    def setUpTestData(cls):
        cls.viewer = get_user_model().objects.create_user(username='daily-viewer')
        cls.viewer.profile.can_view_injection = True
        cls.viewer.profile.save(update_fields=['can_view_injection'])
        cls.station = FieldStation.objects.create(
            station_id='imm11', display_name='11호기', apps=['weigh_label', 'barcode', 'vision_stand'],
            production_process='injection', injection_machine_number=11, created_by=cls.viewer,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.viewer)
        self.seq = 0
        patcher = patch('field_monitoring.daily_summary.timezone.now', return_value=self.now)
        patcher.start()
        self.addCleanup(patcher.stop)

    def event(self, *, app='barcode', kind='scan.recorded', result='ok', reason='scan_match',
              moment=None, mode='production', suspect=False, job='', part='', detail=None, ref=None,
              products=None, station=None, device=None, database_id=None):
        self.seq += 1
        moment = moment or self.start + timedelta(hours=1)
        payload = {'ref': ref or {}, 'detail': detail or {}}
        if products is not None:
            payload['products'] = products
        if device is not None:
            payload['device'] = device
        return FieldEvent.objects.create(
            station=station or self.station, database_id=database_id or self.ledger, seq=self.seq,
            app=app, event_type=kind, result=result, reason=reason, mode=mode, occurred_at=moment,
            received_at=self.now, business_date=business_date_at(moment), clock_suspect=suspect,
            job_id=job, part_no=part, payload=payload,
        )

    def read(self, **params):
        response = self.client.get('/daily/', {'day': self.day.isoformat(), **params})
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def row(self, app='barcode', **params):
        return next(row for row in self.read(**params)['rows'] if row['app'] == app)

    def test_half_open_business_day_hour_slots_and_previous_day(self):
        self.event(moment=self.start - timedelta(seconds=1))
        self.event(moment=self.start)
        self.event(moment=self.start + timedelta(days=1) - timedelta(seconds=1), result='ng')
        self.event(moment=self.start + timedelta(days=1))
        row = self.row()
        self.assertEqual((row['processed'], row['ok'], row['ng']), (2, 1, 1))
        self.assertEqual(len(row['hours']), 24)
        self.assertEqual((row['hours'][0]['label'], row['hours'][-1]['label']), ('08:00', '07:00'))
        self.assertEqual(row['hours'][0]['processed'], 1)
        self.assertEqual(row['hours'][-1]['processed'], 1)
        self.assertEqual(row['hours'][-1]['previous'], 1)
        self.assertIsNone(row['hours'][1]['processed'])
        self.assertIsNone(row['hours'][1]['previous'])
        self.assertEqual((row['active_hours'], row['average_uph'], row['peak_uph']), (2, 1, 1))
        self.assertEqual(row['defect_rate'], 50)

    def test_suspect_nonproduction_and_non_verdicts_do_not_pollute_defect_rate(self):
        for result in ('ok', 'ng', 'error', 'info'):
            self.event(result=result)
        self.event(result='ng', suspect=True)
        self.event(result='ng', mode='test')
        self.event(kind='device.state', result='error')
        row = self.row()
        self.assertEqual((row['record_count'], row['processed']), (7, 4))
        self.assertEqual((row['ok'], row['ng'], row['error_events'], row['info_events']), (1, 1, 2, 1))
        self.assertEqual(row['defect_rate'], 50)
        self.assertEqual((row['clock_suspect_count'], row['non_production_count']), (1, 1))
        self.assertEqual(row['average_uph'], 4)

    def test_unknown_scans_are_separate_from_production_in_both_days_and_trend(self):
        self.event(mode='unknown', moment=self.start - timedelta(days=1))
        self.event(mode='unknown', moment=self.start)
        self.event(mode='unknown', result='ng', reason='scan_duplicate', moment=self.start)
        self.event(mode='unknown', result='info', reason='source_status_unknown')
        self.event(mode='unknown', kind='device.state')
        self.event(mode='unknown', suspect=True)
        for mode in ('test', 'preview', 'manual', 'demo'):
            self.event(mode=mode)
        row = self.row()
        self.assertEqual((row['processed'], row['extras']['scan_count'], row['average_uph']), (0, 0, None))
        self.assertEqual((row['non_production_count'], row['clock_suspect_count']), (8, 1))
        self.assertEqual(row['observation'], {
            'processed': 3, 'ok': 1, 'ng': 1, 'error_events': 0, 'info_events': 1, 'duplicate_count': 1,
            'part_mismatch_count': 0, 'active_hours': 2, 'average_uph': 1.5, 'peak_uph': 2, 'defect_rate': 50,
        })
        self.assertEqual([hour['observed'] for hour in row['hours'][:3]], [2, 1, None])
        self.assertEqual(row['hours'][0]['previous_observed'], 1)
        self.assertIsNone(row['hours'][0]['previous'])
        self.event()
        mixed = self.row()
        self.assertEqual((mixed['processed'], mixed['ok'], mixed['extras']['duplicate_count']), (1, 1, 0))
        self.assertEqual(mixed['observation'], row['observation'])
        days = self.trend()['days']
        scans = [next(r for r in day['rows'] if r['app'] == 'barcode') for day in days]
        self.assertNotIn('observation', scans[-3])
        self.assertEqual(scans[-2]['observation']['processed'], 1)
        self.assertEqual(scans[-1]['observation'], mixed['observation'])
        self.assertEqual(scans[-1]['processed'], 1)

    def test_observed_camera_counts_require_sourced_uncontested_slv_cycles(self):
        camera = dict(app='vision_backcover', kind='vision.cycle', mode='unknown', reason='slv_camera_result',
                      detail={'scope': 'camera_calculation'})
        self.event(**camera, ref={'cycle_id': 'valid'})
        self.event(**{**camera, 'detail': {}}, ref={'cycle_id': 'other'})
        self.event(**camera, ref={'cycle_id': 'collision'})
        self.event(**camera, ref={'cycle_id': 'collision'}, result='ng')
        row = self.row('vision_backcover')
        self.assertEqual(row['observation']['processed'], 1)
        self.assertEqual(row['processed'], 0)

    def test_empty_registered_apps_and_disabled_stations_are_retained(self):
        FieldStation.objects.create(station_id='empty', display_name='Empty', apps=['vision_uv'],
                                    enabled=False, created_by=self.viewer)
        rows = self.read()['rows']
        self.assertEqual(len(rows), 4)
        empty = rows[0]
        self.assertEqual(empty['station_id'], 'empty')
        self.assertEqual(empty['record_count'], 0)
        self.assertFalse(empty['enabled'])
        self.assertIsNone(empty['defect_rate'])
        self.assertIsNone(empty['average_uph'])
        self.assertEqual(empty['connection'], 'never')
        self.assertFalse(any(hour['disconnected'] for hour in empty['hours']))

    def test_products_use_weigh_quantity_and_uv_product_verdicts(self):
        self.event(app='weigh_label', kind='weigh.result', detail={'quantity': 5}, part='P1')
        self.event(app='weigh_label', kind='weigh.result', result='ng', reason='weight_outside_limit', detail={'quantity': 2})
        self.event(app='weigh_label', kind='weigh.result', result='ng', reason='weight_at_or_below_zero')
        self.event(app='weigh_label', kind='label.reserved', job='job-1', detail={'quantity': 1})
        row = self.row('weigh_label')
        self.assertEqual((row['processed'], row['ok'], row['ng']), (7, 5, 2))
        self.assertEqual(row['unknown_quantity_count'], 1)
        self.assertEqual(row['extras']['weight_deviations'], 2)
        self.assertEqual(row['part_numbers'], ['P1'])
        self.assertAlmostEqual(row['defect_rate'], 28.5714)
        self.event(app='vision_uv', kind='vision.batch', result='ng',
                   products=[{'result': 'ok'}, {'result': 'ok'}, {'result': 'ng'}])
        uv = self.row('vision_uv')
        self.assertEqual((uv['processed'], uv['ok'], uv['ng']), (3, 2, 1))
        self.assertAlmostEqual(uv['defect_rate'], 33.3333)
        self.assertIsNone(uv['extras']['p95_ms'])

    def test_uv_trays_and_pending_products_have_distinct_units(self):
        def tray(counts, **kw):
            self.event(app='vision_uv', kind='vision.batch', result='ng',
                       detail={'count_format': 'steel_blue_marks_v1', 'product_counts': counts}, **kw)

        tray({'ok': 6, 'ng': 2, 'pending': 1})
        tray({'ok': 0, 'ng': 0, 'pending': 0})
        tray(None)
        tray(None, mode='test')
        tray(None, suspect=True)
        self.event(app='vision_uv', kind='device.state', result='info')
        self.event(app='vision_uv', kind='vision.batch', products=[{'result': 'ok'}, {'result': 'ng'}])
        row = self.row('vision_uv')
        self.assertEqual((row['processed'], row['ok'], row['ng'], row['defect_rate']), (11, 7, 3, 30))
        self.assertEqual((row['extras']['tray_count'], row['extras']['pending_products']), (4, 1))
        self.assertEqual((row['hours'][1]['processed'], row['unknown_quantity_count']), (11, 1))

    def test_per_label_jobs_do_not_inflate_weigh_work_count(self):
        for job in ['one', 'two', 'three']:
            self.event(app='weigh_label', kind='weigh.result', part='A', job=job, detail={'quantity': 1})
            self.event(app='weigh_label', kind='label.reserved', job=job, part='B')
        self.event(app='weigh_label', kind='label.dispatched', result='info', reason='print_submitted',
                   ref={'job_id': 'one'}, detail={'quantity': 3, 'job_ids': ['one', 'two', 'three']})
        self.event(app='weigh_label', kind='label.reread', job='two', reason='reread_match',
                   moment=self.start + timedelta(hours=2), detail={'label_origin': 'local'})
        row = self.row('weigh_label')
        self.assertEqual((row['job_count'], row['job_basis']), (1, 'part_segments'))
        self.assertEqual((row['processed'], row['extras']['labels_issued']), (3, 3))
        self.assertEqual((row['extras']['reread_confirmed'], row['extras']['reread_unconfirmed']), (1, 2))

    def test_part_segments_include_first_part_and_return_to_a_previous_part(self):
        # Arrival order differs from production order; sorting must follow occurred_at.
        for index, part in [(3, 'A'), (1, 'A'), (2, 'B'), (0, 'A')]:
            self.event(moment=self.start + timedelta(minutes=index), part=part)
        self.event(moment=self.start + timedelta(minutes=20), part='C', suspect=True)
        self.event(moment=self.start + timedelta(minutes=21), part='D', mode='test')
        self.event(kind='config.applied', moment=self.start + timedelta(minutes=1, seconds=30), part='E')
        row = self.row()
        self.assertEqual((row['job_count'], row['job_basis']), (3, 'part_segments'))
        self.assertEqual(row['part_numbers'], ['A', 'B'])

    def test_each_business_day_starts_its_own_first_part_segment(self):
        for moment in [self.start - timedelta(seconds=1), self.start,
                       self.start + timedelta(days=1)]:
            self.event(moment=moment, part='A')
        self.assertEqual(self.row()['job_count'], 1)

    def test_per_item_jobs_from_other_apps_also_use_part_segments(self):
        for app, kind in [('barcode', 'scan.recorded'), ('vision_backcover', 'vision.cycle'),
                          ('vision_stand', 'vision.cycle'), ('vision_uv', 'vision.batch'),
                          ('vision_capture', 'capture.pair')]:
            with self.subTest(app=app):
                for index, part in enumerate(['A', 'A', 'B']):
                    self.event(app=app, kind=kind, part=part, job=f'{app}-{index}',
                               moment=self.start + timedelta(minutes=index), products=[{'result': 'ok'}])
                self.assertEqual((self.row(app)['job_count'], self.row(app)['job_basis']), (2, 'part_segments'))

    def test_unknown_primary_part_does_not_fall_back_to_item_jobs_or_zero(self):
        self.event(app='weigh_label', kind='weigh.result', part='A', job='one', detail={'quantity': 1})
        self.event(app='weigh_label', kind='weigh.result', job='two', detail={'quantity': 1})
        self.assertIsNone(self.row('weigh_label')['job_count'])
        self.event(job='barcode-item')
        self.assertIsNone(self.row()['job_count'])
        self.assertEqual(self.row('vision_stand')['job_count'], 0)

    def test_label_dispatch_quantities_and_reread_pending_job_units(self):
        at = self.start + timedelta(hours=1)
        self.event(app='weigh_label', kind='label.dispatched', result='info', reason='print_submitted',
                   moment=at, detail={'quantity': 3, 'job_ids': ['one', 'two', 'three']})
        self.event(app='weigh_label', kind='label.dispatched', result='error', reason='print_uncertain',
                   moment=at, detail={'quantity': 2, 'job_ids': ['failed']})
        self.event(app='weigh_label', kind='label.reread', reason='reread_match', job='one',
                   moment=at + timedelta(minutes=5), detail={'label_origin': 'local'})
        self.event(app='weigh_label', kind='label.reread', reason='reread_match', job='two',
                   moment=at + timedelta(minutes=5), detail={'label_origin': 'external'})
        self.event(app='weigh_label', kind='label.reread', reason='reread_match', job='three', suspect=True,
                   moment=at + timedelta(minutes=5), detail={'label_origin': 'local'})
        self.event(app='weigh_label', kind='label.reread', result='ng', reason='reread_wrong_part')
        self.event(app='weigh_label', kind='label.dispatched', result='info', reason='print_submitted',
                   moment=self.now - timedelta(minutes=10), detail={'quantity': 1}, job='recent')
        extras = self.row('weigh_label')['extras']
        self.assertEqual(extras['labels_issued'], 4)
        self.assertEqual(extras['reread_confirmed'], 2)
        self.assertEqual(extras['reread_unconfirmed'], 3)
        self.assertEqual(extras['scan_missing_estimate'], 2)
        self.assertEqual(extras['reread_unmatched'], 1)

    def test_historical_label_confirmation_stops_at_next_0800(self):
        self.event(app='weigh_label', kind='label.dispatched', result='info', reason='print_submitted',
                   detail={'quantity': 1}, job='one')
        self.event(app='weigh_label', kind='label.reread', reason='reread_match', job='one',
                   moment=self.start + timedelta(days=1, minutes=1), detail={'label_origin': 'local'})
        self.assertEqual(self.row('weigh_label')['extras']['reread_unconfirmed'], 1)

    def test_first_production_duplicate_rereads_are_separate_from_mismatches(self):
        # Dec 9 07:37 Shanghai belongs to the Dec 8 business day.
        at = self.start + timedelta(hours=23, minutes=37)
        for seconds, quantity in [(40, 2), (48, 3)]:
            self.event(app='weigh_label', kind='weigh.result', reason='weight_within_limit',
                       moment=at + timedelta(seconds=seconds), part='PART-A', detail={'quantity': quantity})
        self.event(app='weigh_label', kind='label.dispatched', result='info', reason='print_submitted',
                   moment=at + timedelta(seconds=49),
                   detail={'quantity': 3, 'job_ids': ['one', 'two', 'three']})
        confirmations = []
        for seconds, job in [(112, 'three'), (118, 'one'), (122, 'two')]:
            confirmations.append(self.event(
                app='weigh_label', kind='label.reread', reason='reread_match', job=job,
                moment=at + timedelta(seconds=seconds), detail={'label_origin': 'local'}))
        for seconds in (114, 116):
            self.event(app='weigh_label', kind='label.reread', result='ng', reason='scan_duplicate',
                       job='three', moment=at + timedelta(seconds=seconds),
                       detail={'label_origin': 'local', 'duplicate_of': confirmations[0].seq})
        for excluded in ({'mode': 'test'}, {'suspect': True}):
            self.event(app='weigh_label', kind='label.reread', result='ng', reason='scan_duplicate',
                       moment=at + timedelta(minutes=3), detail={'duplicate_of': confirmations[0].seq},
                       **excluded)
        with patch('field_monitoring.daily_summary.timezone.now', return_value=self.start + timedelta(days=1, minutes=5)):
            row = self.row('weigh_label')
        self.assertEqual((row['processed'], row['ok'], row['ng'], row['job_count']), (5, 5, 0, 1))
        self.assertEqual(row['defect_rate'], 0)
        self.assertEqual(row['hours'][-1]['processed'], 5)
        self.assertEqual((row['extras']['labels_issued'], row['extras']['reread_confirmed']), (3, 3))
        self.assertEqual((row['extras']['reread_unmatched'], row['extras']['duplicate_count']), (0, 2))
        self.assertEqual((row['extras']['reread_unconfirmed'], row['extras']['scan_missing_estimate']), (0, 0))

    def test_duplicate_reread_does_not_confirm_a_redispatched_label_or_hide_a_real_mismatch(self):
        self.event(app='weigh_label', kind='label.dispatched', result='info', reason='print_submitted',
                   detail={'quantity': 1}, job='one')
        self.event(app='weigh_label', kind='label.reread', result='ng', reason='scan_duplicate',
                   moment=self.start + timedelta(hours=2), job='one', detail={'label_origin': 'local'})
        self.event(app='weigh_label', kind='label.reread', result='ng', reason='reread_wrong_part',
                   moment=self.start + timedelta(hours=3), job='one')
        extras = self.row('weigh_label')['extras']
        self.assertEqual((extras['reread_confirmed'], extras['reread_unconfirmed']), (0, 1))
        self.assertEqual((extras['reread_unmatched'], extras['duplicate_count']), (1, 1))

    def test_stand_late_ng_and_backcover_conflicts_follow_existing_read_contract(self):
        self.event(app='vision_stand', kind='vision.cycle', result='error', reason='vision_incomplete', ref={'cycle_id': 'stand'})
        self.event(app='vision_stand', kind='operator.action', result='ng', reason='stand_late_ng',
                   moment=self.start + timedelta(hours=2), mode='manual', ref={'cycle_id': 'stand'})
        row = self.row('vision_stand')
        self.assertEqual((row['processed'], row['ng'], row['error_events'], row['extras']['held_count']), (1, 1, 0, 0))
        for result, reason in [('ok', 'occlusion_confirmed'), ('error', 'vision_incomplete')]:
            self.event(app='vision_backcover', kind='vision.cycle', result=result, reason=reason, ref={'cycle_id': 'back'})
        row = self.row('vision_backcover')
        self.assertEqual(row['processed'], 0)
        self.assertEqual(row['conflicted_count'], 2)

    def test_explicit_disconnection_and_current_staleness_not_zero_activity(self):
        self.event(kind='device.state', moment=self.start + timedelta(minutes=30),
                   detail={'device_state': 'disconnected'}, device='A')
        self.event(kind='device.state', moment=self.start + timedelta(hours=2),
                   detail={'device_state': 'connected'}, device='A')
        row = self.row()
        self.assertTrue(row['hours'][0]['disconnected'])
        self.assertTrue(row['hours'][1]['disconnected'])
        self.assertFalse(row['hours'][2]['disconnected'])
        self.assertFalse(row['hours'][3]['disconnected'])
        FieldStationHeartbeat.objects.create(station=self.station, received_at=self.now - timedelta(hours=2),
                                             clock_offset_seconds=0, payload={'apps': [{'app': 'barcode', 'state': 'running'}]})
        row = self.row()
        self.assertEqual(row['connection'], 'offline')
        self.assertTrue(row['hours'][13]['disconnected'])
        self.assertTrue(row['hours'][14]['disconnected'])
        self.assertFalse(row['hours'][15]['disconnected'])

    def test_filters_and_input_validation(self):
        assy = FieldStation.objects.create(station_id='assembly55', display_name='55', apps=['barcode'],
                                          production_process='assembly', assembly_line='A', created_by=self.viewer)
        self.event(station=assy)
        self.assertEqual([r['station_id'] for r in self.read(process='assembly', line='A')['rows']], ['assembly55'])
        self.assertEqual(self.read(station='absent')['rows'], [])
        for params in ({'day': '2026-02-30'}, {'day': '0001-01-01'}, {'day': '9999-12-31'},
                       {'day': 'x'}, {'line': 'Z'}, {'process': 'unknown'}, {'station': 'a' * 65}):
            response = self.client.get('/daily/', params)
            self.assertEqual(response.status_code, 400, params)

    def test_business_day_default_before_0800(self):
        with patch('field_monitoring.daily_summary.timezone.now', return_value=self.start - timedelta(seconds=1)):
            result = self.client.get('/daily/')
        self.assertEqual(result.data['business_date'], self.day - timedelta(days=1))

    def test_existing_view_permission_and_get_only(self):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get('/daily/').status_code, 401)
        denied = get_user_model().objects.create_user(username='daily-denied')
        denied.profile.can_view_injection = False
        denied.profile.save(update_fields=['can_view_injection'])
        self.client.force_authenticate(denied)
        self.assertEqual(self.client.get('/daily/').status_code, 403)
        terminal = get_user_model().objects.create_user(username='imm11')
        terminal.profile.can_view_injection = True
        terminal.profile.save(update_fields=['can_view_injection'])
        self.client.force_authenticate(terminal)
        self.assertEqual(self.client.get('/daily/').status_code, 403)
        self.client.force_authenticate(self.viewer)
        self.assertEqual(self.client.post('/daily/', {}).status_code, 405)

    def test_queries_are_read_only_bounded_and_raw_payload_is_not_returned(self):
        for index in range(12):
            self.event(part=str(index), detail={'private_source_value': 'not part of summary'})
        with CaptureQueriesContext(connection) as queries:
            result = self.read()
        # Profile authorization may add one cached relation read.
        self.assertLessEqual(len(queries), 6)
        statements = [query['sql'].lstrip().upper() for query in queries]
        self.assertTrue(all(sql.startswith('SELECT') or (sql.startswith('DECLARE ') and ' FOR SELECT ' in sql)
                            for sql in statements))
        self.assertNotIn('private_source_value', str(result))
        self.assertNotIn('payload', str(result))
        sql = '\n'.join(query['sql'] for query in queries)
        self.assertIn('business_date', sql)
        self.assertIn('BETWEEN', sql)

    def test_csv_reconciliation_for_unit_based_barcode_events(self):
        for index, result in enumerate(['ok', 'ok', 'ng', 'error', 'info']):
            self.event(result=result, moment=self.start + timedelta(hours=index))
        self.event(result='ng', suspect=True)
        self.event(result='ng', mode='test')
        export = self.client.get('/events.csv', {'from': self.day.isoformat(), 'to': self.day.isoformat(), 'app': 'barcode'})
        self.assertEqual(export.status_code, 200)
        rows = list(csv.DictReader(StringIO(export.content.decode('utf-8-sig'))))
        eligible = [row for row in rows if row['mode'] == 'production' and row['clock_suspect'] == 'False']
        row = self.row()
        self.assertEqual(row['processed'], len(eligible))
        self.assertEqual(row['ok'], sum(item['result'] == 'ok' for item in eligible))
        self.assertEqual(row['ng'], sum(item['result'] == 'ng' for item in eligible))

    def trend(self):
        response = self.client.get(TREND, {'station': self.station.station_id, 'day': self.day.isoformat()})
        self.assertEqual(response.status_code, 200, response.data)
        return response.json()

    def test_trend_seven_days_scoped_to_station_with_empty_days_and_hour_boundaries(self):
        other = FieldStation.objects.create(station_id='other', display_name='Other', apps=['barcode'],
                                            created_by=self.viewer)
        self.event(station=other)
        FieldStationHeartbeat.objects.create(station=self.station, received_at=self.now, clock_offset_seconds=0,
                                             payload={'apps': [{'app': 'vision_uv'}]})
        first = self.start - timedelta(days=6)
        self.event(moment=first - timedelta(seconds=1))
        self.event(moment=first)
        self.event(moment=first + timedelta(hours=1))
        self.event(moment=first + timedelta(hours=1, minutes=15), result='ng', reason='scan_duplicate')
        self.event(moment=self.start - timedelta(seconds=1))
        self.event(moment=self.start)
        self.event(moment=self.start + timedelta(days=1))
        trend = self.trend()
        self.assertEqual((trend['station_id'], trend['business_date']), ('imm11', self.day.isoformat()))
        self.assertEqual([entry['day'] for entry in trend['days']],
                         [(self.day - timedelta(days=i)).isoformat() for i in range(6, -1, -1)])
        rows = [{row['app']: row for row in entry['rows']} for entry in trend['days']]
        self.assertTrue(all(set(day) == {*self.station.apps, 'vision_uv'} for day in rows))
        self.assertEqual([day['barcode']['processed'] for day in rows], [3, 0, 0, 0, 0, 1, 1])
        self.assertEqual(rows[1]['barcode']['record_count'], 0)
        self.assertIsNone(rows[1]['barcode']['average_uph'])
        barcode = rows[0]['barcode']
        self.assertEqual((barcode['average_uph'], barcode['active_hours']), (1.5, 2))
        self.assertEqual((barcode['extras']['scan_count'], barcode['extras']['duplicate_count']), (3, 1))

    def test_trend_matches_summary_including_units_unknowns_and_cross_window_corrections(self):
        self.event(app='weigh_label', kind='weigh.result', detail={'quantity': 6})
        self.event(app='weigh_label', kind='weigh.result', result='ng', detail={'quantity': 2})
        self.event(app='weigh_label', kind='weigh.result', result='error')
        self.event(app='weigh_label', kind='label.reread', reason='reread_match')
        self.event(app='weigh_label', kind='label.reread', reason='scan_duplicate', result='ng')
        self.event(app='vision_uv', kind='vision.batch', products=[{'result': 'ok'}, {'result': 'ng'}])
        self.event(mode='test')
        self.event(suspect=True)
        self.event(app='vision_stand', kind='vision.cycle', result='error', reason='vision_incomplete',
                   ref={'cycle_id': 'late'})
        self.event(app='vision_stand', kind='operator.action', result='ng', reason='stand_late_ng',
                   mode='manual', moment=self.start + timedelta(days=1), ref={'cycle_id': 'late'})
        self.event(app='vision_backcover', kind='vision.cycle', reason='occlusion_confirmed', ref={'cycle_id': 'bc'})
        self.event(app='vision_backcover', kind='vision.cycle', result='error', reason='vision_incomplete',
                   moment=self.start - timedelta(days=8), ref={'cycle_id': 'bc'})
        rows = {row['app']: row for row in self.trend()['days'][-1]['rows']}
        self.assertEqual(rows['vision_stand']['ng'], 1)
        self.assertEqual(rows['vision_backcover']['processed'], 0)
        self.assertEqual(rows['weigh_label']['processed'], 8)
        self.assertEqual(rows['weigh_label']['unknown_quantity_count'], 1)
        self.assertEqual(rows['vision_uv']['processed'], 2)
        for daily in self.read(station=self.station.station_id)['rows']:
            row = rows[daily['app']]
            for key in ('processed', 'ok', 'ng', 'average_uph', 'active_hours', 'record_count', 'unknown_quantity_count'):
                self.assertEqual(row[key], daily[key], (row['app'], key))
            for key in ('scan_count', 'duplicate_count', 'reread_confirmed'):
                self.assertEqual(row['extras'][key], daily['extras'][key], (row['app'], key))

    def test_trend_rejects_invalid_or_unbounded_filters(self):
        for params in ({}, {'station': ''}, {'station': 'a' * 65}, {'station': 'bad id'},
                       {'station': ['imm11', 'other']}, {'station': 'imm11', 'day': '2026-02-29'},
                       {'station': 'imm11', 'day': '0001-01-01'}, {'station': 'imm11', 'day': '9999-12-31'},
                       {'station': 'imm11', 'days': '30'}):
            self.assertEqual(self.client.get(TREND, params).status_code, 400, params)
        self.assertEqual(self.client.get(TREND, {'station': 'absent'}).status_code, 404)
        with patch('field_monitoring.daily_summary.timezone.now', return_value=self.start - timedelta(seconds=1)):
            response = self.client.get(TREND, {'station': 'imm11'})
        self.assertEqual(response.data['business_date'], self.day - timedelta(days=1))

    def test_trend_read_permission_and_get_only(self):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(TREND, {'station': 'imm11'}).status_code, 401)
        for username, allowed in [('trend-denied', False), ('imm11', True)]:
            user = get_user_model().objects.create_user(username=username)
            user.profile.can_view_injection = allowed
            user.profile.save(update_fields=['can_view_injection'])
            self.client.force_authenticate(user)
            self.assertEqual(self.client.get(TREND, {'station': 'imm11'}).status_code, 403)
        self.client.force_authenticate(self.viewer)
        self.assertEqual(self.client.post(TREND, {'station': 'imm11'}).status_code, 405)

    def test_trend_uses_one_bounded_stream_and_returns_only_aggregates(self):
        for index in range(7):
            self.event(moment=self.start - timedelta(days=index), part='private-part', job='private-job',
                       detail={'private': 'private-detail'})
        with CaptureQueriesContext(connection) as queries:
            result = self.trend()
        # Station with heartbeat, two reconciliation queries, one event stream, optional viewer profile.
        self.assertLessEqual(len(queries), 5)
        for query in queries:
            sql = query['sql'].lstrip().upper()
            self.assertTrue(sql.startswith('SELECT') or (sql.startswith('DECLARE ') and ' FOR SELECT ' in sql))
            if 'FIELD_MONITORING_FIELDEVENT' in sql:
                self.assertIn('BETWEEN', sql)
                self.assertIn('STATION_ID', sql)
        self.assertNotIn('private-', str(result))
        self.assertNotIn('payload', str(result))
