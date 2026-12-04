"""Bounded archive reads and cache freshness, using disposable local evidence."""
from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase

from production.ai_metrics import business_range
from . import test_production_overview_ct as fixtures
from .production_overview import (
    HISTORY_WINDOW_DAYS, get_production_overview, part_histories,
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
        with patch('injection.production_overview_ct.read_ct_archive', wraps=read_ct_archive) as read:
            with self.assertNumQueries(1):
                result = part_histories(DAY, {'PART-A', 'PART-B', 'NEW-PART'})
        self.assertEqual(read.call_args.kwargs['part_nos'], {'PART-B', 'NEW-PART'})
        self.assertEqual(read.call_args.kwargs['history_limit'], 10)
        self.assertEqual(result['PART-A'][0]['ct'], 45)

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
