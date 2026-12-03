import csv
import io
from datetime import date, timedelta
from types import SimpleNamespace

from django.test import TestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from .models import AssemblyReport
from .views import AssemblyReportViewSet


class AssemblyPerformanceTests(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.user = SimpleNamespace(is_authenticated=True, is_staff=False,
                                    profile=SimpleNamespace(can_view_assembly=True))

    def report(self, **overrides):
        values = dict(date=date(2026, 12, 2), part_no='EAJ65748201', model='65QNED',
                      line_no='LINE A', plan_qty=100, actual_qty=90,
                      operation_time=60, workers=3, injection_defect=4,
                      outsourcing_defect=1, processing_defect=5)
        values.update(overrides)
        return AssemblyReport.objects.create(**values)

    def request(self, params=None, action='historical_performance', user='default'):
        request = self.factory.get('/api/assembly/reports/', params or {})
        if user is not None:
            force_authenticate(request, user=self.user if user == 'default' else user)
        return AssemblyReportViewSet.as_view({'get': action})(request)

    def test_exact_default_selects_latest_100_with_stable_same_day_id_order(self):
        reports = [self.report() for _ in range(105)]
        self.report(part_no='EAJ65748202')
        self.report(date=date(2026, 1, 1))  # A new ID must not beat a newer production date.
        response = self.request({'part_no': ' eaj65748201 '})
        self.assertEqual(response.status_code, 200)
        data = response.data
        self.assertEqual((data['part_no'], data['count'], data['limit'], data['include_similar']),
                         ('EAJ65748201', 100, 100, False))
        self.assertEqual([r['id'] for r in data['results']], [r.id for r in reports[-100:]][::-1])
        self.assertEqual(data['parts'], [{'part_no': 'EAJ65748201', 'count': 100}])

    def test_similar_limits_are_combined_across_parts_and_exclude_unrelated_prefixes(self):
        for i in range(110):
            self.report(part_no='EAJ65748201' if i % 2 == 0 else 'EAJ65748202',
                        date=date(2026, 12, 2) - timedelta(days=i // 6))
        self.report(part_no='EAJ65748301')
        for limit in (20, 50, 100):
            with self.subTest(limit=limit):
                data = self.request({'part_no': 'EAJ65748201', 'include_similar': 'true', 'limit': limit}).data
                self.assertEqual(data['count'], limit)
                self.assertEqual(sum(p['count'] for p in data['parts']), limit)
                self.assertEqual({r['part_no'] for r in data['results']}, {'EAJ65748201', 'EAJ65748202'})
                self.assertEqual([(r['date'], r['id']) for r in data['results']],
                                 sorted([(r['date'], r['id']) for r in data['results']], reverse=True))

    def test_summary_weights_quantities_and_time_and_counts_defects_once(self):
        self.report(plan_qty=100, actual_qty=50, operation_time=30, workers=2,
                    injection_defect=1, outsourcing_defect=2, processing_defect=2)
        self.report(plan_qty=900, actual_qty=900, operation_time=300, workers=6,
                    injection_defect=3, outsourcing_defect=2, processing_defect=0)
        data = self.request({'part_no': 'EAJ65748201'}).data
        self.assertEqual(data['summary'], dict(count=2, uph=172.7, workers=4.0, achievement=95.0, defect=1.04))
        self.assertEqual(data['results'][0]['uph'], 180.0)
        self.assertEqual(data['results'][1]['total_defect_qty'], 5)
        self.assertEqual(data['results'][1]['defect_rate'], 9.09)

    def test_missing_denominators_do_not_become_zero_or_pollute_other_valid_metrics(self):
        empty = self.report(plan_qty=0, actual_qty=0, operation_time=0,
                            injection_defect=0, outsourcing_defect=0, processing_defect=0)
        data = self.request({'part_no': 'EAJ65748201'}).data
        for field in ('uph', 'achievement_rate', 'defect_rate'):
            self.assertIsNone(data['results'][0][field])
        self.assertIsNone(data['summary']['uph'])
        self.assertIsNone(data['summary']['achievement'])
        self.assertIsNone(data['summary']['defect'])
        empty.actual_qty = 500
        empty.save()
        self.report()
        data = self.request({'part_no': 'EAJ65748201'}).data
        self.assertEqual(data['summary']['uph'], 90)
        self.assertEqual(data['summary']['achievement'], 90)
        self.assertEqual(data['summary']['defect'], 1.67)

    def test_empty_and_short_non_numeric_part_numbers_remain_supported(self):
        data = self.request({'part_no': 'UNKNOWN'}).data
        self.assertEqual(data['results'], [])
        self.assertEqual(data['parts'], [])
        self.assertEqual(data['summary'], dict(count=0, uph=None, workers=None, achievement=None, defect=None))
        self.report(part_no='行李箱')
        self.assertEqual(self.request({'part_no': '行李箱'}).data['count'], 1)

    def test_legacy_prefix_keeps_array_fields_and_twenty_record_limit(self):
        for _ in range(25):
            self.report(part_no='EAJ65748202')
        response = self.request({'part_prefix': 'EAJ65748201'})
        self.assertIsInstance(response.data, list)
        self.assertEqual(len(response.data), 20)
        self.assertEqual(set(response.data[0]), {'id','date','part_no','line_no','actual_qty','uph','upph'})
        self.assertEqual(response.data[0]['part_no'], 'EAJ65748202')

    def test_invalid_modes_are_rejected_before_querying(self):
        for params in ({}, {'part_no': ''}, {'part_no': ' '}, {'part_no': 'X' * 101},
                       {'part_no': 'X', 'part_prefix': 'X'}, {'part_prefix': 'X', 'limit': '100'},
                       {'part_no': 'X', 'limit': '1000'}, {'part_no': 'X', 'limit': '-1'},
                       {'part_no': 'X', 'limit': '20.0'}, {'part_no': 'X', 'include_similar': '1'},
                       {'part_no': ['X', 'Y']}, {'part_no': 'X', 'limit': ['20','100']}):
            with self.subTest(params=params), self.assertNumQueries(0):
                self.assertEqual(self.request(params).status_code, 400)

    def test_existing_view_permissions_apply_to_both_modes(self):
        denied = SimpleNamespace(is_authenticated=True, is_staff=False,
                                 profile=SimpleNamespace(can_view_assembly=False))
        for params in ({'part_no': 'X'}, {'part_prefix': 'X'}):
            for user in (None, denied):
                with self.subTest(params=params, user=user), self.assertNumQueries(0):
                    self.assertIn(self.request(params, user=user).status_code, (401,403))

    def test_get_is_read_only_and_bounded_to_one_database_query(self):
        self.report()
        before = list(AssemblyReport.objects.values())
        with self.assertNumQueries(1):
            self.assertEqual(self.request({'part_no':'EAJ65748201'}).status_code, 200)
        self.assertEqual(list(AssemblyReport.objects.values()), before)

    def test_global_search_date_filter_pagination_and_csv_agree(self):
        today = self.report(note='초도 확인 / 首件确认')
        yesterday = self.report(date=date(2026,12,1), note='초도 확인 / 首件确认')
        self.report(part_no='OTHER', model='OTHER', line_no='LINE B')
        for query in ('EAJ65748201', '65QNED', 'LINE A', '초도', '首件'):
            response = self.request({'search':query}, action='list')
            self.assertEqual(response.data['count'], 2)
        params = {'search':'首件', 'date':'2026-12-02'}
        self.assertEqual([r['id'] for r in self.request(params, action='list').data['results']], [today.id])
        exported = self.request(params, action='export').content.decode('utf-8-sig')
        csv_rows = list(csv.reader(io.StringIO(exported)))
        self.assertEqual(len(csv_rows), 2)
        self.assertEqual(int(csv_rows[1][0]), today.id)
        for _ in range(100):
            self.report(note='초도 확인 / 首件确认')
        first = self.request({'search':'首件'}, action='list').data
        second = self.request({'search':'首件', 'page':2}, action='list').data
        self.assertEqual(first['count'], 102)
        self.assertEqual(len(first['results']), 100)
        self.assertEqual([r['id'] for r in second['results']], [today.id, yesterday.id])
        self.assertFalse({r['id'] for r in first['results']} & {r['id'] for r in second['results']})
