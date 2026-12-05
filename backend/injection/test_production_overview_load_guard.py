"""Web GET must never decode historical C/T archives, including cold requests."""
from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from production.ai_metrics import business_range
from production.models import ProductionPlan
from . import test_production_overview_ct as fixtures
from .models import InjectionMonitoringRecord, InjectionProductionPartHistory
from .production_overview import get_production_overview, part_histories
from .production_overview_constants import CHART_HISTORY_DAYS, HISTORY_VERSION, VERSION
from .production_overview_ct import read_ct_archive
from .production_overview_snapshot import refresh_day

DAY = fixtures.DAY
START, END = business_range(DAY)


class ProductionOverviewLoadGuardTests(TestCase):
    part = fixtures.ProductionOverviewArchiveTests.part
    bucket = fixtures.ProductionOverviewArchiveTests.bucket

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def forty_part_fixture(self):
        names = {f'PART-{index:02d}' for index in range(40)}
        for index, name in enumerate(sorted(names)):
            machine = index % 17 + 1
            ProductionPlan.objects.create(plan_date=DAY, plan_type='injection',
                machine_name=f'850T-{machine}', part_no=name, model_name='MODEL',
                sequence=index // 17, planned_quantity=100, lot_no=f'LOT-{index}')
            if index < 39:
                InjectionProductionPartHistory.objects.create(business_date=DAY, part_no=name,
                    calc_version=HISTORY_VERSION, baseline_sample_count=1,
                    points=[{'date': (DAY-timedelta(days=1)).isoformat(), 'ct': 30,
                             'positive_interval_seconds': 300, 'accepted_shots': 10}])
        for machine in range(1, 18):
            for stamp, count in ((START, 0), (START+timedelta(minutes=2), 10)):
                InjectionMonitoringRecord.objects.create(machine_name=f'{machine}호기',
                    device_code=f'DEV-{machine}', timestamp=stamp, capacity=count)
        return names

    def test_forty_part_live_get_only_caches_response_and_never_decodes_history(self):
        names = self.forty_part_fixture()
        key = f'injection:overview:{VERSION}:{DAY.isoformat()}:all'
        with patch('django.utils.timezone.now', return_value=START+timedelta(minutes=2)), patch(
            'injection.production_overview_ct.read_ct_archive', wraps=read_ct_archive) as read:
            with CaptureQueriesContext(connection) as queries:
                first = get_production_overview(DAY)
            self.assertLessEqual(len(queries), 25)
            self.assertEqual(set(first['part_histories']), names)
            self.assertEqual(first['history_pending'], ['PART-39'])
            self.assertEqual(read.call_args.args, (DAY, DAY))  # Live selected day only.
            self.assertEqual(read.call_count, 1)
            self.assertEqual(set(cache._cache), {cache.make_key(key)})
            read.reset_mock()
            with self.assertNumQueries(0):
                self.assertEqual(get_production_overview(DAY), first)
            read.assert_not_called()
            cache.delete(key)
            get_production_overview(DAY)
            self.assertEqual(read.call_count, 1)
            self.assertEqual(read.call_args.args, (DAY, DAY))

    def test_cold_closed_get_is_read_only_and_decodes_zero_archives(self):
        self.forty_part_fixture()
        InjectionProductionPartHistory.objects.create(business_date=DAY, part_no='PART-39',
            calc_version=HISTORY_VERSION, points=[])
        with patch('django.utils.timezone.now', return_value=END+timedelta(minutes=11)):
            refresh_day(DAY)
            cache.clear()
            with patch('injection.production_overview_ct.unpack', side_effect=AssertionError('Web decoding forbidden')), patch(
                'injection.production_overview_ct.read_ct_archive', side_effect=AssertionError('Web archive forbidden')):
                for _ in range(2):
                    with CaptureQueriesContext(connection) as queries:
                        result = get_production_overview(DAY)
                    self.assertLessEqual(len(queries), 25)
                    self.assertEqual(sum(len(m['rows']) for m in result['machines']), 40)
                    self.assertFalse(any(q['sql'].lstrip().split()[0].upper() in ('INSERT', 'UPDATE', 'DELETE') for q in queries))
                    self.assertFalse(any('injectioncycletimebucket' in q['sql'].lower() for q in queries))
            self.assertEqual(len(cache._cache), 0)

    def test_no_history_cache_entries_can_evict_shared_tokens_and_locks(self):
        self.forty_part_fixture()
        existing = {f'other:{index}': index for index in range(270)}
        cache.set_many(existing, timeout=3600)
        with patch('django.utils.timezone.now', return_value=START+timedelta(minutes=2)):
            get_production_overview(DAY)
        self.assertEqual(len(cache._cache), 271)
        self.assertEqual(cache.get_many(existing), existing)

    def test_history_empty_and_pending_are_distinct_and_normalize_tail_only(self):
        InjectionProductionPartHistory.objects.create(business_date=DAY, part_no='PART-A', points=[], calc_version=HISTORY_VERSION)
        InjectionProductionPartHistory.objects.create(business_date=DAY, part_no='PART-B', points=[], calc_version='old')
        with self.assertNumQueries(1):
            values, pending = part_histories(DAY, {'PART-A(1#)', 'PART-B', 'PART-AB'})
        self.assertEqual(values, {'PART-A(1#)': [], 'PART-B': [], 'PART-AB': []})
        self.assertEqual(pending, ['PART-AB', 'PART-B'])
        with self.assertNumQueries(0):
            self.assertEqual(part_histories(DAY, set()), ({}, []))

    def test_web_history_projects_latest_ten_from_twenty_saved_days_without_decoding(self):
        points = [dict(date=(DAY-timedelta(days=index)).isoformat(), ct=index,
                       positive_interval_seconds=index*10, accepted_shots=10)
                  for index in range(20, 0, -1)]
        InjectionProductionPartHistory.objects.create(business_date=DAY, part_no='PART-A',
            calc_version=HISTORY_VERSION, points=points, baseline_ct=10.5, baseline_sample_count=20)
        with patch('injection.production_overview_ct.read_ct_archive', side_effect=AssertionError('Web archive forbidden')), patch(
            'injection.production_overview_ct.unpack', side_effect=AssertionError('Web decoding forbidden')):
            with self.assertNumQueries(1):
                values, pending = part_histories(DAY, {'PART-A'})
        self.assertEqual(len(values['PART-A']), CHART_HISTORY_DAYS)
        self.assertEqual([point['date'] for point in values['PART-A']],
                         [point['date'] for point in points[-CHART_HISTORY_DAYS:]])
        self.assertEqual(pending, [])

    def test_placeholder_parts_are_not_returned_or_marked_pending(self):
        placeholders = {'-', '', '   ', '…', '---', '(1#)'}
        with self.assertNumQueries(0):
            self.assertEqual(part_histories(DAY, placeholders), ({}, []))
        with self.assertNumQueries(1):
            values, pending = part_histories(DAY, placeholders | {'PART-A'})
        self.assertEqual(values, {'PART-A': []})
        self.assertEqual(pending, ['PART-A'])

    def test_live_response_cache_avoids_recalculation_until_sixty_seconds(self):
        result = {'scope': {'is_closed': False}, 'revision': 1}
        with patch('django.utils.timezone.now', return_value=START+timedelta(hours=2)), patch(
            'injection.production_overview._build_production_overview', return_value=result) as build:
            with patch('time.time', return_value=100_000):
                first = get_production_overview(DAY)
            with patch('time.time', return_value=100_059), self.assertNumQueries(0):
                self.assertEqual(get_production_overview(DAY), first)
            self.assertEqual(build.call_count, 1)
            with patch('time.time', return_value=100_061):
                get_production_overview(DAY)
            self.assertEqual(build.call_count, 2)

    def test_live_response_key_separates_date_machine_and_version(self):
        with patch('django.utils.timezone.now', return_value=START+timedelta(hours=2)), patch(
            'injection.production_overview._build_production_overview',
            return_value={'scope': {'is_closed': False}}) as build:
            for machine in (None, 1, 2):
                get_production_overview(DAY, machine)
            self.assertEqual(build.call_count, 3)
            get_production_overview(DAY, 1)
            self.assertEqual(build.call_count, 3)
            get_production_overview(DAY+timedelta(days=1), 1)
            with patch('injection.production_overview.VERSION', 'new-calculation'):
                get_production_overview(DAY, 1)
            self.assertEqual(build.call_count, 5)

    def test_closing_boundary_bypasses_live_cache_and_closed_reads_are_uncached(self):
        with patch('injection.production_overview._build_production_overview') as build:
            build.return_value = {'scope': {'is_closed': False}}
            with patch('django.utils.timezone.now', return_value=END-timedelta(seconds=1)):
                self.assertFalse(get_production_overview(DAY)['scope']['is_closed'])
            build.return_value = {'scope': {'is_closed': True}}
            with patch('django.utils.timezone.now', return_value=END):
                self.assertTrue(get_production_overview(DAY)['scope']['is_closed'])
                get_production_overview(DAY)
            self.assertEqual(build.call_count, 3)

    def test_live_failure_is_not_cached(self):
        with patch('django.utils.timezone.now', return_value=START+timedelta(hours=2)), patch(
            'injection.production_overview._build_production_overview',
            side_effect=[ValueError('source failed'), {'scope': {'is_closed': False}}]) as build:
            with self.assertRaises(ValueError):
                get_production_overview(DAY)
            self.assertFalse(get_production_overview(DAY)['scope']['is_closed'])
            self.assertEqual(build.call_count, 2)
