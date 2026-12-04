"""Bounded archive reads and cache freshness, using disposable local evidence."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from production.ai_metrics import business_range
from production.models import ProductionPlan
from . import test_production_overview_ct as fixtures
from .models import InjectionMonitoringRecord
from .production_overview import (
    HISTORY_WINDOW_DAYS, VERSION, get_production_overview, part_histories,
)
from .production_overview_ct import read_ct_archive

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
        for machine in range(1, 18):
            for stamp, count in ((START, 0), (START+timedelta(hours=2), 150)):
                InjectionMonitoringRecord.objects.create(machine_name=f'{machine}호기',
                    device_code=f'DEV-{machine}', timestamp=stamp, capacity=count)
        # Include a new Part with no history: its empty result must share the same entry.
        self.bucket([self.part(name) for name in sorted(names)[:-1]], day=DAY-timedelta(days=1), packed=True)
        return names

    def test_real_forty_part_overview_uses_one_history_and_one_response_entry(self):
        names = self.forty_part_fixture()
        history_key = f'injection:ct-history:{VERSION}:{DAY.isoformat()}'
        response_key = f'injection:overview:{VERSION}:{DAY.isoformat()}:all'
        with patch('django.utils.timezone.now', return_value=START+timedelta(hours=2)):
            with CaptureQueriesContext(connection) as queries:
                first = get_production_overview(DAY)
            self.assertLessEqual(len(queries), 25)
            self.assertEqual(sum(len(machine['rows']) for machine in first['machines']), 40)
            self.assertEqual(set(first['part_histories']), names)
            self.assertEqual(first['part_histories']['PART-39'], [])
            self.assertEqual(set(cache._cache), {cache.make_key(history_key), cache.make_key(response_key)})
            self.assertEqual(set(cache.get(history_key)), names)
            with patch('injection.production_overview_ct.read_ct_archive', wraps=read_ct_archive) as read:
                with self.assertNumQueries(0):
                    self.assertEqual(get_production_overview(DAY), first)
                read.assert_not_called()
            # Response expiry still reuses the one cached history dictionary.
            cache.delete(response_key)
            with patch('injection.production_overview_ct.read_ct_archive', wraps=read_ct_archive) as read:
                get_production_overview(DAY)
            self.assertEqual(read.call_count, 1)
            self.assertEqual(read.call_args.args, (DAY, DAY))
            self.assertEqual(len(cache._cache), 2)

    def test_forty_parts_do_not_cull_existing_cache_tokens_locks_or_throttles(self):
        self.forty_part_fixture()
        existing = {f'other:{kind}:{index}': f'synthetic-{index}'
                    for index in range(270)
                    for kind in (('token', 'lock', 'throttle')[index % 3],)}
        cache.set_many(existing, timeout=3600)
        self.assertEqual(len(cache._cache), 270)
        with patch('django.utils.timezone.now', return_value=START+timedelta(hours=2)):
            get_production_overview(DAY)
        self.assertEqual(len(cache._cache), 272)
        self.assertEqual(cache.get_many(existing), existing)

    def test_history_sql_has_inclusive_lower_bound_and_excludes_selected_day(self):
        oldest = DAY - timedelta(days=HISTORY_WINDOW_DAYS)
        for day in (oldest - timedelta(days=1), oldest, DAY - timedelta(days=1), DAY):
            self.bucket([self.part()], day=day, packed=True)
        with self.assertNumQueries(1) as queries:
            result = part_histories(DAY, {'PART-A', 'NEW-PART'})
        sql = queries.captured_queries[0]['sql']
        self.assertIn(f'"business_date" >= \'{oldest.isoformat()}\'', sql)
        self.assertEqual([point['date'] for point in result['PART-A']],
                         [oldest.isoformat(), (DAY-timedelta(days=1)).isoformat()])
        self.assertEqual(result['NEW-PART'], [])

    def test_cached_history_including_empty_part_uses_zero_archive_queries(self):
        self.bucket([self.part()], day=DAY-timedelta(days=1), packed=True)
        with self.assertNumQueries(1):
            first = part_histories(DAY, {'PART-A', 'NEW-PART'})
        with self.assertNumQueries(0):
            self.assertEqual(part_histories(DAY, {'NEW-PART', 'PART-A'}), first)

    def test_only_missing_parts_are_batched_in_one_read_and_machine_evidence_is_shared(self):
        self.bucket([self.part(), self.part('PART-B')], day=DAY-timedelta(days=1))
        self.bucket([self.part(seconds=300)], day=DAY-timedelta(days=1), machine=2)
        self.assertEqual(part_histories(DAY, {'PART-A'})['PART-A'][0]['ct'], 45)
        self.assertEqual(len(cache._cache), 1)
        with patch('injection.production_overview_ct.read_ct_archive', wraps=read_ct_archive) as read:
            with self.assertNumQueries(1):
                result = part_histories(DAY, {'PART-A', 'PART-B', 'NEW-PART'})
        self.assertEqual(read.call_args.kwargs['part_nos'], {'PART-B', 'NEW-PART'})
        self.assertEqual(read.call_args.kwargs['history_limit'], 10)
        self.assertEqual(result['PART-A'][0]['ct'], 45)
        self.assertEqual(result['NEW-PART'], [])
        self.assertEqual(len(cache._cache), 1)
        with self.assertNumQueries(0):
            self.assertEqual(part_histories(DAY, {'PART-A', 'PART-B', 'NEW-PART'}), result)

    def test_concurrent_missing_parts_merge_without_losing_prior_or_other_request_entries(self):
        self.bucket([self.part()], day=DAY-timedelta(days=1))
        first = part_histories(DAY, {'PART-A'})
        ready = Barrier(2)

        def read_missing(*args, **kwargs):
            ready.wait(timeout=5)
            return {'day_part_totals': {
                (DAY-timedelta(days=1), name): {'shot_count': 10, 'cycle_time_seconds': 30}
                for name in kwargs['part_nos'] if name != 'NEW-PART'}}

        with patch('injection.production_overview_ct.read_ct_archive', side_effect=read_missing):
            with ThreadPoolExecutor(max_workers=2) as workers:
                requests = [workers.submit(part_histories, DAY, names)
                            for names in ({'PART-A', 'PART-B'}, {'PART-A', 'PART-C', 'NEW-PART'})]
                results = [request.result(timeout=5) for request in requests]
        self.assertEqual(results[0]['PART-A'], first['PART-A'])
        self.assertEqual(results[1]['PART-A'], first['PART-A'])
        self.assertEqual(len(cache._cache), 1)
        with self.assertNumQueries(0):
            combined = part_histories(DAY, {'PART-A', 'PART-B', 'PART-C', 'NEW-PART'})
        self.assertEqual(combined['PART-A'], first['PART-A'])
        self.assertEqual(combined['PART-B'][0]['ct'], 30)
        self.assertEqual(combined['PART-C'][0]['ct'], 30)
        self.assertEqual(combined['NEW-PART'], [])

    def test_history_cache_expires_after_six_hours(self):
        self.bucket([self.part()], day=DAY-timedelta(days=1))
        with patch('time.time', return_value=100_000):
            part_histories(DAY, {'PART-A'})
        with patch('time.time', return_value=100_000 + 6*3600 - 1), self.assertNumQueries(0):
            part_histories(DAY, {'PART-A'})
        with patch('time.time', return_value=100_000 + 6*3600 + 1), self.assertNumQueries(1):
            part_histories(DAY, {'PART-A'})

    def test_history_key_separates_date_version_and_exact_part(self):
        self.bucket([self.part(), self.part('PART-AB', seconds=300)], day=DAY-timedelta(days=1))
        self.assertEqual(part_histories(DAY, {'PART-A'})['PART-A'][0]['ct'], 60)
        with self.assertNumQueries(1):
            self.assertEqual(part_histories(DAY, {'PART-AB'})['PART-AB'][0]['ct'], 30)
        with self.assertNumQueries(1):
            part_histories(DAY+timedelta(days=1), {'PART-A'})
        with patch('injection.production_overview.VERSION', 'new-calculation'), self.assertNumQueries(1):
            part_histories(DAY, {'PART-A'})

    def test_history_failure_is_not_cached(self):
        with patch('injection.production_overview_ct.read_ct_archive', side_effect=ValueError('broken fixture')):
            with self.assertRaises(ValueError):
                part_histories(DAY, {'NEW-PART'})
        with self.assertNumQueries(1):
            self.assertEqual(part_histories(DAY, {'NEW-PART'}), {'NEW-PART': []})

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
