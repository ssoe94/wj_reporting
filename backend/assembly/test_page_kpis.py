from datetime import date, timedelta
from types import SimpleNamespace

from django.db import connection
from django.test import SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIRequestFactory, force_authenticate

from .models import AssemblyReport
from .page_kpis import build_page_kpis, page_kpis
from .views import AssemblyReportViewSet


class AssemblyKpiCalculationTests(SimpleTestCase):
    def row(self, **changes):
        row = dict(id=1, date='2026-12-02', part_no='ABJ30117206', line_no='B',
                   plan_qty=100, actual_qty=90, operation_time=60, workers=3,
                   total_defect_qty=10, processing_defect=5, injection_defect=3, outsourcing_defect=2)
        row.update(changes)
        return row

    def test_comparison_is_daily_equal_mean_not_pooled_or_row_average(self):
        records = [self.row(date='2026-11-30', plan_qty=10, actual_qty=10, operation_time=60, workers=1),
                   self.row(date='2026-12-01', plan_qty=900, actual_qty=400, operation_time=120, workers=2),
                   self.row(id=2, date='2026-12-01', plan_qty=100, actual_qty=100, operation_time=60, workers=1),
                   self.row(actual_qty=80, operation_time=60, workers=2)]
        result = build_page_kpis(records, '2026-12-02')
        self.assertEqual(result['achievement']['value'], 80)
        self.assertEqual(result['achievement']['previousMean'], 75)
        self.assertEqual(result['achievement']['deltaPp'], 5)
        self.assertEqual(result['upph']['value'], 40)
        self.assertEqual(result['upph']['previousMean'], 55)  # mean(10/1, 500/5)
        self.assertAlmostEqual(result['upph']['deltaPercent'], (40 / 55 - 1) * 100)

    def test_exact_seven_distinct_recorded_dates_exclude_selected_and_future(self):
        selected = date(2026, 12, 2)
        dates = [selected - timedelta(days=2 * index) for index in range(1, 10)]
        rows = [self.row(date=value.isoformat(), actual_qty=index) for index, value in enumerate(dates, 1)]
        rows += [self.row(date=dates[0].isoformat(), id=2), self.row(),
                 self.row(date='2026-12-03', actual_qty=9999)]
        result = build_page_kpis(rows, selected)
        self.assertEqual(result['comparisonDates'], [value.isoformat() for value in dates[:7]])
        self.assertEqual(result['achievement']['comparisonDays'], 7)
        self.assertEqual(result['recordCount'], 1)
        self.assertEqual(result['achievement']['value'], 90)

    def test_missing_denominators_stay_null_and_days_are_metric_specific(self):
        rows = [self.row(date='2026-11-30', plan_qty=0, actual_qty=0, workers=1),
                self.row(date='2026-12-01', actual_qty=20, operation_time=0),
                self.row(plan_qty=0, actual_qty=0, operation_time=0, workers=0,
                         total_defect_qty=0, processing_defect=0, injection_defect=0, outsourcing_defect=0)]
        result = build_page_kpis(rows, '2026-12-02')
        self.assertIsNone(result['achievement']['value'])
        self.assertIsNone(result['achievement']['deltaPp'])
        self.assertEqual(result['achievement']['previousMean'], 20)
        self.assertEqual(result['achievement']['comparisonDays'], 1)
        self.assertIsNone(result['upph']['value'])
        self.assertEqual(result['upph']['previousMean'], 0)
        self.assertEqual(result['upph']['comparisonDays'], 1)
        self.assertIsNone(result['upph']['deltaPercent'])
        self.assertIsNone(result['upph']['workerHours'])
        self.assertIsNone(result['defects']['rate'])
        self.assertIsNone(result['defects']['major'])
        self.assertIsNone(result['staffing']['averagePerRecord'])

    def test_productivity_population_excludes_missing_time_workers_and_actual(self):
        result = build_page_kpis([
            self.row(actual_qty=60, workers=2, operation_time=30),
            self.row(id=2, actual_qty=9999, operation_time=0),
            self.row(id=3, actual_qty=9999, workers=0),
            self.row(id=4, actual_qty=None),
            self.row(id=5, actual_qty=0, workers=1, operation_time=60),
        ], '2026-12-02')
        self.assertEqual(result['upph']['value'], 30)  # (60+0)/(1+1)
        self.assertEqual(result['upph']['recordCount'], 2)
        self.assertIsNone(result['achievement']['value'])
        self.assertIsNone(result['defects']['rate'])

    def test_shortfall_groups_complete_parts_and_cannot_offset_other_parts(self):
        result = build_page_kpis([
            self.row(id=3, part_no=' abj30117206 ', plan_qty=100, actual_qty=50),
            self.row(id=1, part_no='ABJ30117206', plan_qty=100, actual_qty=130),
            self.row(id=2, part_no='ABJ30117207', plan_qty=100, actual_qty=200),
            self.row(id=4, part_no='ZERO', plan_qty=0, actual_qty=0),
            self.row(id=5, part_no='', actual_qty=0),
        ], '2026-12-02')
        self.assertEqual(result['shortfall'], {
            'count': 1, 'partNos': ['ABJ30117206'], 'recordIds': [1, 3], 'quantity': 20,
            'parts': [{'partNo': 'ABJ30117206', 'plan': 200, 'actual': 180, 'shortfall': 20, 'recordIds': [1, 3]}],
        })

    def test_defects_have_three_independent_categories_and_incoming_subtotal(self):
        result = build_page_kpis([self.row()], '2026-12-02')['defects']
        self.assertEqual(result['rate'], 10)
        self.assertEqual(result['quantity'], 10)
        self.assertEqual(result['population'], 100)
        self.assertEqual(result['categories'], [
            {'key': 'processing', 'quantity': 5, 'share': 50},
            {'key': 'injection', 'quantity': 3, 'share': 30},
            {'key': 'outsourcing', 'quantity': 2, 'share': 20},
        ])
        self.assertEqual(result['incoming'], {'quantity': 5, 'share': 50})
        self.assertEqual(result['major'], result['categories'][0])

    def test_missing_category_preserves_known_shares_without_normalizing(self):
        defects = build_page_kpis([self.row(processing_defect=None)], '2026-12-02')['defects']
        self.assertIsNone(defects['categories'][0]['quantity'])
        self.assertIsNone(defects['categories'][0]['share'])
        self.assertEqual(defects['categories'][1]['share'], 30)
        self.assertEqual(defects['incoming'], {'quantity': 5, 'share': 50})
        self.assertEqual(defects['unclassified'], {'quantity': 5, 'share': 50})

    def test_category_mismatches_above_and_below_total_never_get_normalized(self):
        for changes in ({'processing_defect': 6}, {'processing_defect': 4},
                        {'processing_defect': None, 'injection_defect': 11}):
            with self.subTest(changes=changes):
                defects = build_page_kpis([self.row(**changes)], '2026-12-02')['defects']
                self.assertEqual(defects['rate'], 10)  # The supplied total remains the rate numerator.
                self.assertTrue(all(category['share'] is None and category['quantity'] is None for category in defects['categories']))
                self.assertIsNone(defects['incoming']['quantity'])
                self.assertIsNone(defects['major'])
                self.assertEqual(defects['unclassified'], {'quantity': 10, 'share': 100})

    def test_missing_totals_zero_population_and_absent_date_have_no_fabricated_rates(self):
        missing = build_page_kpis([self.row(total_defect_qty=None)], '2026-12-02')['defects']
        self.assertIsNone(missing['rate'])
        self.assertTrue(all(category['share'] is None for category in missing['categories']))
        empty = build_page_kpis([self.row(date='2026-12-01')], '2026-12-02')
        self.assertEqual(empty['recordCount'], 0)
        self.assertEqual(empty['shortfall']['count'], 0)
        self.assertEqual(empty['lines']['count'], 0)
        self.assertIsNone(empty['achievement']['value'])
        self.assertIsNone(empty['defects']['rate'])
        self.assertIsNone(empty['upph']['value'])
        self.assertIsNone(empty['staffing']['averagePerRecord'])


class AssemblyKpiApiTests(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.user = SimpleNamespace(is_authenticated=True, is_staff=False,
                                    profile=SimpleNamespace(can_view_assembly=True))

    def report(self, **changes):
        data = dict(date=date(2026, 12, 2), part_no='PART-A', line_no='B', model='Fixture',
                    plan_qty=100, actual_qty=90, operation_time=60, workers=3,
                    injection_defect=3, outsourcing_defect=2, processing_defect=5)
        data.update(changes)
        return AssemblyReport.objects.create(**data)

    def request(self, action, params, user='default'):
        request = self.factory.get('/api/assembly/reports/', params)
        if user is not None:
            force_authenticate(request, user=self.user if user == 'default' else user)
        return AssemblyReportViewSet.as_view({'get': action})(request)

    def test_summary_is_two_queries_bounded_to_eight_dates_without_json(self):
        selected = date(2026, 12, 2)
        for index in range(40):
            self.report(date=selected - timedelta(days=index * 2), actual_qty=index)
        self.report(date=selected + timedelta(days=1), actual_qty=999999)
        with CaptureQueriesContext(connection) as queries:
            response = self.request('summary', {'date': selected.isoformat()})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(queries), 2)
        self.assertIn('LIMIT 7', queries[0]['sql'])
        self.assertIn(' IN ', queries[1]['sql'])
        self.assertNotIn('incoming_defects_detail', queries[1]['sql'])
        self.assertNotIn('processing_defects_dynamic', queries[1]['sql'])
        self.assertEqual(response.data['recordCount'], 1)
        self.assertEqual(response.data['achievement']['value'], 0)
        self.assertEqual(response.data['comparisonDates'], [(selected - timedelta(days=index * 2)).isoformat() for index in range(1, 8)])

    def test_projection_respects_caller_visibility(self):
        self.report(line_no='hidden', actual_qty=9999)
        self.report(line_no='hidden', date=date(2026, 12, 1), actual_qty=8888)
        self.report(line_no='visible', date=date(2026, 11, 30), actual_qty=50)
        self.report(line_no='visible', actual_qty=80)
        with self.assertNumQueries(2):
            data = page_kpis(AssemblyReport.objects.filter(line_no='visible'), date(2026, 12, 2))
        self.assertEqual(data['achievement']['value'], 80)
        self.assertEqual(data['comparisonDates'], ['2026-11-30'])
        self.assertEqual(data['lines']['values'], ['visible'])

    def test_summary_requires_exact_valid_date_before_queries(self):
        cases = [{}, {'date': ''}, {'date': '20261202'}, {'date': '2026-02-30'},
                 {'date': '2026-12-02T00:00:00'}, {'date': ['2026-12-01', '2026-12-02']},
                 {'date': '2026-12-02', 'search': 'PART'}]
        for params in cases:
            with self.subTest(params=params), self.assertNumQueries(0):
                self.assertEqual(self.request('summary', params).status_code, 400)

    def test_summary_and_shortfall_keep_existing_permissions(self):
        denied = SimpleNamespace(is_authenticated=True, is_staff=False,
                                 profile=SimpleNamespace(can_view_assembly=False))
        for action, params in [('summary', {'date': '2026-12-02'}),
                               ('list', {'date': '2026-12-02', 'shortfall_only': 'true'})]:
            with self.subTest(action=action), self.assertNumQueries(0):
                self.assertIn(self.request(action, params, user=None).status_code, [401, 403])
                self.assertEqual(self.request(action, params, user=denied).status_code, 403)

    def test_shortfall_filter_uses_full_day_groups_before_search_and_line_filter(self):
        miss = self.report(part_no='PART-A', actual_qty=50, note='needle', line_no='B')
        balance = self.report(part_no='PART-A', actual_qty=150, line_no='C')
        low = self.report(part_no='PART-B', actual_qty=50, note='needle', line_no='B')
        over = self.report(part_no='PART-B', actual_qty=130, line_no='C')
        self.report(part_no='PART-C', actual_qty=500)
        self.report(part_no='PART-B', date=date(2026, 12, 1), actual_qty=5000)
        response = self.request('list', {'date': '2026-12-02', 'shortfall_only': 'true', 'search': 'needle', 'line_no': 'B'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row['id'] for row in response.data['results']], [low.id])
        self.assertNotIn(miss.id, [row['id'] for row in response.data['results']])
        full = self.request('list', {'date': '2026-12-02', 'shortfall_only': 'true'})
        self.assertEqual({row['id'] for row in full.data['results']}, {low.id, over.id})
        self.assertNotIn(balance.id, {row['id'] for row in full.data['results']})
        summary = self.request('summary', {'date': '2026-12-02'}).data
        self.assertEqual(summary['shortfall']['recordIds'], sorted([low.id, over.id]))
        self.assertEqual(summary['shortfall']['quantity'], 20)

    def test_shortfall_filter_normalization_and_csv_match_kpi_parts(self):
        low = self.report(part_no=' PART-A ', actual_qty=50)
        high = self.report(part_no='part-a', actual_qty=130)
        self.report(part_no='PART-B', actual_qty=200)
        params = {'date': '2026-12-02', 'shortfall_only': 'true'}
        data = self.request('list', params).data
        self.assertEqual({row['id'] for row in data['results']}, {low.id, high.id})
        exported = self.request('export', params)
        self.assertEqual(exported.status_code, 200)
        csv = exported.content.decode('utf-8-sig')
        self.assertIn(' PART-A ', csv)
        self.assertNotIn('PART-B', csv)

    def test_shortfall_rejects_invalid_scope_and_false_keeps_normal_query(self):
        cases = [{'shortfall_only': 'true'}, {'shortfall_only': 'true', 'date': 'invalid'},
                 {'shortfall_only': '1', 'date': '2026-12-02'},
                 {'shortfall_only': ['true', 'false'], 'date': '2026-12-02'},
                 {'shortfall_only': 'true', 'date': ['2026-12-01', '2026-12-02']}]
        for params in cases:
            with self.subTest(params=params), self.assertNumQueries(0):
                self.assertEqual(self.request('list', params).status_code, 400)
        row = self.report(actual_qty=200)
        self.assertEqual(self.request('list', {'shortfall_only': 'false'}).data['results'][0]['id'], row.id)

    def test_shortfall_filter_preserves_pagination(self):
        AssemblyReport.objects.bulk_create([
            AssemblyReport(date=date(2026, 12, 2), part_no='PART-A', model='Fixture',
                           plan_qty=100, actual_qty=90, operation_time=60, workers=2)
            for _ in range(105)
        ])
        params = {'date': '2026-12-02', 'shortfall_only': 'true'}
        first = self.request('list', params).data
        second = self.request('list', {**params, 'page': 2}).data
        self.assertEqual((first['count'], len(first['results']), len(second['results'])), (105, 100, 5))
        self.assertFalse({row['id'] for row in first['results']} & {row['id'] for row in second['results']})
