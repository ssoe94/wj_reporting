"""Cron materializes weighted, exact-Part baselines without web archive reads."""
from datetime import timedelta
from unittest.mock import patch

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from production.ai_metrics import business_range
from production.models import ProductionPlan
from . import test_production_overview_ct as fixtures
from .models import InjectionProductionPartHistory
from .production_overview_constants import (BASELINE_DAYS, BASELINE_MIN_DAYS,
                                            HISTORY_VERSION, HISTORY_WINDOW_DAYS)
from .production_overview_history import HISTORY_PARTS_PER_RUN, refresh_part_histories

DAY = fixtures.DAY
_, END = business_range(DAY)


class ProductionOverviewBaselineTests(TestCase):
    part = fixtures.ProductionOverviewArchiveTests.part
    bucket = fixtures.ProductionOverviewArchiveTests.bucket

    def setUp(self):
        clock = patch('django.utils.timezone.now', return_value=END+timedelta(minutes=11))
        clock.start()
        self.addCleanup(clock.stop)

    def plan(self, part='PART-A', *, day=DAY, sequence=1):
        return ProductionPlan.objects.create(plan_date=day, plan_type='injection',
            machine_name='850T-1', part_no=part, sequence=sequence, planned_quantity=100)

    def test_latest_twenty_days_are_weighted_and_exclude_selected_date(self):
        self.plan()
        for offset in range(1, BASELINE_DAYS+3):
            seconds, shots = (300, 3) if offset == 1 else (600, 10)
            if offset > BASELINE_DAYS:
                seconds, shots = 99999, 1
            self.bucket([self.part(seconds=seconds, shots=shots)], day=DAY-timedelta(days=offset), packed=True)
        self.bucket([self.part(seconds=99999, shots=1)], day=DAY)
        with CaptureQueriesContext(connection) as queries:
            result = refresh_part_histories()
        self.assertEqual(result, [dict(date=DAY.isoformat(), parts=1, calc_version=HISTORY_VERSION)])
        history = InjectionProductionPartHistory.objects.get()
        self.assertEqual(history.baseline_sample_count, BASELINE_DAYS)
        self.assertAlmostEqual(history.baseline_ct, (300+19*600)/(3+19*10))
        self.assertNotEqual(history.baseline_ct, (100+19*60)/20)
        self.assertEqual([point['date'] for point in history.points],
                         [(DAY-timedelta(days=offset)).isoformat() for offset in range(20, 0, -1)])
        self.assertEqual(history.points[-1], dict(date=(DAY-timedelta(days=1)).isoformat(), ct=100,
                                                positive_interval_seconds=300, accepted_shots=3))
        archive_sql = [query['sql'] for query in queries if 'injectioncycletimebucket' in query['sql'].lower()]
        self.assertEqual(len(archive_sql), 1)

    def test_same_day_machines_and_lots_count_once_and_normalized_part_is_exact(self):
        self.plan('PART-A(1#)')
        for offset in range(1, 6):
            self.bucket([self.part(seconds=600, shots=10)], day=DAY-timedelta(days=offset))
        self.bucket([self.part('PART-A(2#)', lot='OTHER', seconds=300, shots=20)],
                    day=DAY-timedelta(days=1), machine=2)
        self.bucket([self.part('PART-AB', seconds=99000, shots=1)],
                    day=DAY-timedelta(days=1), machine=3)
        refresh_part_histories()
        history = InjectionProductionPartHistory.objects.get()
        self.assertEqual(history.part_no, 'PART-A')
        self.assertEqual(history.baseline_sample_count, 5)
        self.assertAlmostEqual(history.baseline_ct, 3300/70)
        self.assertEqual(history.points[-1], dict(date=(DAY-timedelta(days=1)).isoformat(), ct=30,
                                                positive_interval_seconds=900, accepted_shots=30))

    def test_less_than_five_days_remains_complete_with_null_baseline(self):
        for name, days in [('FOUR', 4), ('FIVE', 5), ('NEW', 0)]:
            self.plan(name, sequence=days)
            for offset in range(1, days+1):
                self.bucket([self.part(name, seconds=600, shots=10)],
                            day=DAY-timedelta(days=offset), machine=days)
        refresh_part_histories()
        rows = {row.part_no: row for row in InjectionProductionPartHistory.objects.all()}
        self.assertEqual(BASELINE_MIN_DAYS, 5)
        self.assertEqual((rows['FOUR'].baseline_ct, rows['FOUR'].baseline_sample_count), (None, 4))
        self.assertEqual((rows['FIVE'].baseline_ct, rows['FIVE'].baseline_sample_count), (60, 5))
        self.assertEqual((rows['NEW'].baseline_ct, rows['NEW'].baseline_sample_count, rows['NEW'].points), (None, 0, []))
        with patch('injection.production_overview_history.read_ct_archive', side_effect=AssertionError('Complete short history is not pending')):
            self.assertEqual(refresh_part_histories(), [])

    def test_120_day_lower_bound_is_inclusive_and_older_evidence_excluded(self):
        self.plan()
        oldest = DAY-timedelta(days=HISTORY_WINDOW_DAYS)
        for date in [oldest] + [DAY-timedelta(days=offset) for offset in range(1, 5)]:
            self.bucket([self.part(seconds=600, shots=10)], day=date)
        self.bucket([self.part(seconds=99999, shots=1)], day=oldest-timedelta(days=1))
        with CaptureQueriesContext(connection) as queries:
            refresh_part_histories()
        history = InjectionProductionPartHistory.objects.get()
        self.assertEqual((history.baseline_ct, history.baseline_sample_count), (60, 5))
        self.assertEqual(history.points[0]['date'], oldest.isoformat())
        archive_sql = [query['sql'] for query in queries if 'injectioncycletimebucket' in query['sql'].lower()]
        self.assertEqual(len(archive_sql), 1)
        self.assertIn(f'"business_date" >= \'{oldest.isoformat()}\'', archive_sql[0])

    def test_old_history_is_replaced_once_and_next_run_has_zero_archive_queries(self):
        self.plan()
        old = InjectionProductionPartHistory.objects.create(business_date=DAY, part_no='PART-A',
            calc_version='injection-overview-v2', points=[{'date': 'stale', 'ct': 99}])
        for offset in range(1, 6):
            self.bucket([self.part(seconds=600, shots=10)], day=DAY-timedelta(days=offset))
        self.assertNotEqual(HISTORY_VERSION, old.calc_version)
        refresh_part_histories()
        old.refresh_from_db()
        self.assertEqual((old.baseline_ct, old.baseline_sample_count, old.calc_version), (60, 5, HISTORY_VERSION))
        self.assertEqual(InjectionProductionPartHistory.objects.count(), 1)
        with patch('injection.production_overview_history.read_ct_archive', side_effect=AssertionError('No repeat archive scan')), patch(
            'injection.production_overview_ct.unpack', side_effect=AssertionError('No repeat archive decode')):
            with CaptureQueriesContext(connection) as queries:
                self.assertEqual(refresh_part_histories(), [])
        self.assertFalse(any('injectioncycletimebucket' in query['sql'].lower() for query in queries))
        self.assertFalse(any(query['sql'].lstrip().split()[0].upper() in ('INSERT', 'UPDATE', 'DELETE') for query in queries))

    def test_upgrade_keeps_one_date_and_forty_part_bound(self):
        for index in range(HISTORY_PARTS_PER_RUN+2):
            name = f'PART-{index:02d}'
            self.plan(name, sequence=index)
            InjectionProductionPartHistory.objects.create(business_date=DAY, part_no=name,
                calc_version='injection-overview-v2', points=[])
        self.plan('PRIOR', day=DAY-timedelta(days=1))
        self.assertEqual(refresh_part_histories(), [dict(date=DAY.isoformat(), parts=40, calc_version=HISTORY_VERSION)])
        self.assertEqual(InjectionProductionPartHistory.objects.filter(calc_version=HISTORY_VERSION).count(), 40)
        self.assertEqual(refresh_part_histories()[0]['parts'], 2)
        self.assertEqual(refresh_part_histories()[0]['date'], (DAY-timedelta(days=1)).isoformat())

    def test_placeholder_plans_never_schedule_archive_reads(self):
        for index, name in enumerate(('-', '', ' ', '…', '---', '(1#)')):
            self.plan(name, sequence=index)
        with patch('injection.production_overview_history.read_ct_archive', side_effect=AssertionError('No placeholder scan')):
            self.assertEqual(refresh_part_histories(), [])
        self.assertFalse(InjectionProductionPartHistory.objects.exists())
