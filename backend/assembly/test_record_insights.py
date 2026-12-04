from datetime import date, timedelta
from types import SimpleNamespace

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIRequestFactory, force_authenticate

from .models import AssemblyReport
from .record_insights import uph_sparklines
from .views import AssemblyReportViewSet


class AssemblyRecordInsightsTests(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.user = SimpleNamespace(is_authenticated=True, is_staff=False,
                                    profile=SimpleNamespace(can_view_assembly=True))

    def report(self, **changes):
        data = dict(date=date(2026, 12, 2), part_no='ABJ30117206', line_no='B', model='27GR75Q',
                    plan_qty=100, actual_qty=90, operation_time=60, workers=3,
                    injection_defect=1, outsourcing_defect=2, processing_defect=2)
        data.update(changes)
        return AssemblyReport.objects.create(**data)

    def request(self, action, params, user='default'):
        request = self.factory.get('/api/assembly/reports/', params)
        if user is not None:
            force_authenticate(request, user=self.user if user == 'default' else user)
        return AssemblyReportViewSet.as_view({'get': action})(request)

    def test_batch_exact_history_is_anchored_and_oldest_first(self):
        rows = [self.report(date=date(2026, 11, 1) + timedelta(days=i)) for i in range(15)]
        same_day = self.report(date=rows[-1].date)
        self.report(part_no='ABJ30117207', date=rows[-1].date)
        self.report(date=date(2026, 12, 3))
        old_date_new_id = self.report(date=date(2020, 1, 1))
        with self.assertNumQueries(2):
            response = self.request('uph_sparklines', {'record_ids': f'{rows[-1].id},{rows[5].id}'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['limit'], 10)
        newest, earlier = response.data['results']
        self.assertEqual([p['id'] for p in newest['points']], [r.id for r in rows[-10:]])
        self.assertEqual([p['id'] for p in earlier['points']], [old_date_new_id.id, *[r.id for r in rows[:6]]])
        self.assertNotIn(same_day.id, [p['id'] for p in newest['points']])
        self.assertEqual((newest['count'], newest['valid_count'], newest['part_no']), (10, 10, 'ABJ30117206'))

    def test_missing_time_is_null_and_zero_output_is_a_valid_point(self):
        missing = self.report(operation_time=0)
        zero = self.report(actual_qty=0, operation_time=60)
        negative = self.report(operation_time=-1)
        response = self.request('uph_sparklines', {'record_ids': str(negative.id)})
        result = response.data['results'][0]
        self.assertEqual((result['count'], result['valid_count']), (3, 1))
        self.assertEqual([(p['id'], p['uph']) for p in result['points']],
                         [(missing.id, None), (zero.id, 0.0), (negative.id, None)])

    def test_maximum_batch_is_two_queries_and_does_not_load_json(self):
        AssemblyReport.objects.bulk_create([
            AssemblyReport(date=date(2026, 12, 2), part_no='行李箱', model='Fixture',
                           plan_qty=100, actual_qty=100, operation_time=60, workers=2)
            for _ in range(120)
        ])
        ids = list(AssemblyReport.objects.order_by('-id').values_list('id', flat=True)[:100])
        with CaptureQueriesContext(connection) as queries:
            data = self.request('uph_sparklines', {'record_ids': ','.join(map(str, ids))}).data
        self.assertEqual(len(queries), 2)
        self.assertEqual(len(data['results']), 100)
        self.assertEqual(sum(len(row['points']) for row in data['results']), 1000)
        self.assertFalse(any('incoming_defects_detail' in q['sql'] for q in queries))
        self.assertEqual([row['record_id'] for row in data['results']], ids)

    def test_duplicate_anchors_are_normalized_and_absent_anchors_fail_closed(self):
        row = self.report()
        data = self.request('uph_sparklines', {'record_ids': f'{row.id},{row.id}'}).data
        self.assertEqual(len(data['results']), 1)
        with self.assertNumQueries(1):
            self.assertEqual(self.request('uph_sparklines', {'record_ids': f'{row.id},999999'}).status_code, 404)

    def test_visibility_scope_applies_to_history_and_anchor(self):
        self.report(line_no='hidden')
        row = self.report(line_no='visible')
        with self.assertNumQueries(2):
            payload = uph_sparklines(AssemblyReport.objects.filter(line_no='visible'), [row.id])
        self.assertEqual([p['id'] for p in payload['results'][0]['points']], [row.id])
        with self.assertRaises(LookupError):
            uph_sparklines(AssemblyReport.objects.filter(line_no='hidden'), [row.id])

    def test_batch_invalid_input_fails_before_querying(self):
        cases = [{}, {'record_ids': ''}, {'record_ids': '1,'}, {'record_ids': '0'},
                 {'record_ids': '-1'}, {'record_ids': '1 OR 1=1'}, {'record_ids': '１'},
                 {'record_ids': '9223372036854775808'}, {'record_ids': '1' * 2001},
                 {'record_ids': ','.join(['1'] * 101)}, {'record_ids': ['1', '2']},
                 {'record_ids': '1', 'limit': '100'}]
        for params in cases:
            with self.subTest(params=str(params)[:100]), self.assertNumQueries(0):
                self.assertEqual(self.request('uph_sparklines', params).status_code, 400)

    def test_daily_window_and_weighted_summary_preserve_missing_runtime(self):
        end = date(2026, 12, 2)
        self.report(date=end - timedelta(days=14), actual_qty=9999)  # Outside 14-day window.
        self.report(date=end + timedelta(days=1), actual_qty=8888)  # Future record.
        self.report(date=end - timedelta(days=13), plan_qty=100, actual_qty=50, operation_time=30)
        self.report(date=end, plan_qty=900, actual_qty=900, operation_time=300)
        self.report(date=end, plan_qty=100, actual_qty=80, operation_time=0)
        with self.assertNumQueries(1):
            response = self.request('daily_performance', {'end_date': end.isoformat(), 'days': '14'})
        data = response.data
        self.assertEqual(data['start_date'], end - timedelta(days=13))
        self.assertEqual([r['date'] for r in data['results']], [end - timedelta(days=13), end])
        self.assertEqual(data['summary'], dict(count=3, plan_qty=1100, actual_qty=1030,
                                             total_defect_qty=15, shortfall=70,
                                             achievement_rate=93.6, defect_rate=1.44, uph=172.7))
        self.assertEqual(data['results'][1]['uph'], 180.0)

    def test_daily_zero_denominators_empty_and_shortfall_not_offset(self):
        empty = self.request('daily_performance', {'end_date': '2026-12-02'}).data
        self.assertEqual(empty['results'], [])
        self.assertIsNone(empty['summary']['uph'])
        self.assertIsNone(empty['summary']['achievement_rate'])
        self.report(plan_qty=100, actual_qty=200, operation_time=0)
        self.report(plan_qty=100, actual_qty=50, operation_time=0)
        data = self.request('daily_performance', {'end_date': '2026-12-02'}).data
        self.assertEqual(data['summary']['shortfall'], 50)
        self.assertEqual(data['summary']['achievement_rate'], 125.0)
        self.assertIsNone(data['summary']['uph'])

    def test_daily_invalid_bounds_fail_before_queries(self):
        cases = [{}, {'end_date': 'bad'}, {'end_date': '20261202'},
                 {'end_date': '2026-02-30'}, {'end_date': '0001-01-01'},
                 {'end_date': ['2026-12-01', '2026-12-02']},
                 {'end_date': '2026-12-02', 'days': '1000'},
                 {'end_date': '2026-12-02', 'days': ['14', '30']},
                 {'end_date': '2026-12-02', 'unknown': '1'}]
        for params in cases:
            with self.subTest(params=params), self.assertNumQueries(0):
                self.assertEqual(self.request('daily_performance', params).status_code, 400)

    def test_new_reads_require_existing_assembly_permission(self):
        denied = SimpleNamespace(is_authenticated=True, is_staff=False,
                                 profile=SimpleNamespace(can_view_assembly=False))
        for action, params in [('daily_performance', {'end_date': '2026-12-02'}),
                               ('uph_sparklines', {'record_ids': '1'})]:
            for user in (None, denied):
                with self.subTest(action=action, user=user), self.assertNumQueries(0):
                    self.assertIn(self.request(action, params, user=user).status_code, (401, 403))

    def test_detailed_analysis_uses_the_same_anchor_across_similar_parts(self):
        older = self.report(date=date(2026, 12, 1), part_no='ABJ30117207')
        anchor = self.report()
        self.report()  # Later ID on same date is outside the historical row.
        self.report(date=date(2026, 12, 3), part_no='ABJ30117207')
        params = {'part_no': anchor.part_no, 'include_similar': 'true', 'anchor_id': str(anchor.id)}
        with self.assertNumQueries(2):
            response = self.request('historical_performance', params)
        self.assertEqual(response.data['anchor_id'], anchor.id)
        self.assertEqual([r['id'] for r in response.data['results']], [anchor.id, older.id])
        self.assertEqual(self.request('historical_performance', {**params, 'part_no': 'other'}).status_code, 404)
        for invalid in ('0', '-1', 'bad', ['1', '2']):
            with self.subTest(invalid=invalid), self.assertNumQueries(0):
                self.assertEqual(self.request('historical_performance', {**params, 'anchor_id': invalid}).status_code, 400)
        self.assertEqual(self.request('historical_performance', {'part_prefix': anchor.part_no, 'anchor_id': str(anchor.id)}).status_code, 400)
