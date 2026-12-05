"""Hotfix source contracts and bounded, cron-only history persistence."""
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from production.ai_metrics import business_range
from production.models import ProductionPlan
from .models import (CycleTimeSetup, InjectionMonitoringRecord, InjectionMonitoringRollup,
                     InjectionProductionDay, InjectionProductionPartDay, InjectionProductionPartHistory)
from .production_overview import HISTORY_WINDOW_DAYS, VERSION, calculate_day, get_production_overview, select_standard
from .production_overview_ct import read_ct_archive
from .production_overview_history import HISTORY_PARTS_PER_RUN, refresh_part_histories
from .production_overview_identity import normalize_ct_part_no
from .production_overview_snapshot import refresh_day, run_after_collection
from . import test_production_overview_ct as fixtures

DAY = fixtures.DAY

START, END = business_range(DAY)


class ProductionOverviewHotfixTests(TestCase):
    part = fixtures.ProductionOverviewArchiveTests.part
    bucket = fixtures.ProductionOverviewArchiveTests.bucket

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.clock = patch('django.utils.timezone.now', return_value=END+timedelta(minutes=11))
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.user = User.objects.create_user('fixture-hotfix')

    def plan(self, part='PART-A', day=DAY, sequence=10):
        return ProductionPlan.objects.create(plan_date=day, plan_type='injection', machine_name='850T-1',
            part_no=part, sequence=sequence, planned_quantity=100, lot_no='LOT-1')

    def setup_ct(self, part='PART-A', *, status='SETUP', machine=1, seconds=30,
                 setup_at=START, approved_at=None):
        setup = CycleTimeSetup.objects.create(machine_no=machine, part_no=part, target_cycle_time=seconds,
            status=status, setup_by=self.user, approved_at=approved_at)
        CycleTimeSetup.objects.filter(pk=setup.pk).update(setup_date=setup_at)
        setup.refresh_from_db()
        return setup

    def test_registered_latest_exact_machine_excludes_rejected_future_and_uses_final_value(self):
        self.plan()
        self.setup_ct(seconds=10)
        chosen = self.setup_ct('PART-A(1#)', status='TESTING', seconds=20, setup_at=START+timedelta(hours=1))
        CycleTimeSetup.objects.filter(pk=chosen.pk).update(mean_cycle_time=33, standard_cycle_time=31)
        self.setup_ct(status='REJECTED', seconds=80, setup_at=START+timedelta(hours=2))
        self.setup_ct(seconds=90, setup_at=END)
        self.setup_ct(machine=2, seconds=99, setup_at=START+timedelta(hours=3))
        row = calculate_day(DAY)['machines'][0]['rows'][0]
        self.assertEqual((row['standard_ct'], row['standard_setup_id'], row['standard_source']),
                         (33, chosen.pk, 'machine_part_registered'))

    def test_approved_priority_asof_boundary_and_other_machine_fallback(self):
        registered = self.setup_ct(setup_at=START+timedelta(hours=3), seconds=90)
        approved = self.setup_ct(status='APPROVED', seconds=30, approved_at=START)
        future_approval = self.setup_ct(status='APPROVED', seconds=99, approved_at=END)
        self.assertEqual(select_standard([registered, approved, future_approval], 1, 'PART-A', END)['standard_setup_id'], approved.pk)
        fallback = select_standard([registered, approved], 2, 'PART-A', END)
        self.assertEqual(fallback['standard_source'], 'part_fallback_approved')
        self.assertIsNone(select_standard([registered], 2, 'PART-A', END)['standard_ct'])

    def test_tail_normalization_matches_plan_row_archive_and_standard_without_reallocation(self):
        self.plan('ACQ30776309')
        self.setup_ct('ACQ30776309(1#)', seconds=30)
        self.bucket([self.part('ACQ30776309(1#)', seconds=600, shots=20)])
        InjectionMonitoringRecord.objects.create(machine_name='1호기', device_code='DEV-1', timestamp=START, capacity=0)
        InjectionMonitoringRecord.objects.create(machine_name='1호기', device_code='DEV-1', timestamp=START+timedelta(minutes=2), capacity=10)
        row = calculate_day(DAY)['machines'][0]['rows'][0]
        self.assertEqual((row['part_no'], row['accepted_shots'], row['actual_ct'], row['standard_ct']),
                         ('ACQ30776309', 20, 30, 30))
        self.assertEqual(row['observed_qty'], 10)  # Existing counter/plan allocator untouched.
        self.assertEqual(normalize_ct_part_no(' acq30776309(12#) '), 'ACQ30776309')
        self.assertEqual(normalize_ct_part_no('ACQ30776309(A#)'), 'ACQ30776309(A#)')
        self.assertEqual(normalize_ct_part_no('ACQ30776309-1'), 'ACQ30776309-1')

    def test_suffix_normalization_preserves_shared_mould_occurrences(self):
        self.bucket([self.part('PART-A(1#)', sequence=10, shared=True),
                     self.part('PART-B(1#)', sequence=20, shared=True)])
        result = read_ct_archive(DAY, DAY)
        self.assertEqual(len(result['physical_groups']), 1)
        self.assertEqual(result['physical_groups'][0]['shot_count'], 10)
        self.assertEqual({m['part_no'] for m in result['physical_groups'][0]['members']}, {'PART-A', 'PART-B'})

    def test_snapshot_upgrade_initializes_only_previously_missing_standard_then_freezes(self):
        self.plan()
        refresh_day(DAY)
        InjectionProductionDay.objects.filter(business_date=DAY).update(calc_version='injection-overview-v1')
        chosen = self.setup_ct(seconds=30)
        refresh_day(DAY)
        row = InjectionProductionPartDay.objects.get()
        self.assertEqual((row.standard_ct, row.standard_setup_id), (30, chosen.pk))
        self.setup_ct(status='APPROVED', seconds=80, approved_at=START)
        refresh_day(DAY, force=True)
        row = InjectionProductionPartDay.objects.get()
        self.assertEqual((row.standard_ct, row.standard_setup_id, row.standard_source), (30, chosen.pk, 'machine_part_registered'))

    def test_raw_interval_utilization_ignores_corrupt_rollup_and_roundtrips_mart(self):
        self.plan()
        for minute in range(0, 61, 2):
            InjectionMonitoringRecord.objects.create(machine_name='1호기', device_code='DEV-1',
                timestamp=START+timedelta(minutes=minute), capacity=min(minute, 30))
        InjectionMonitoringRollup.objects.create(machine_name='1호기', device_code='DEV-1', bucket_start=START,
            bucket_minutes=60, active_minutes=0, sample_count=1, shot_count=0)
        with CaptureQueriesContext(connection) as queries:
            calculated = calculate_day(DAY)['machines'][0]
        self.assertEqual((calculated['observed_minutes'], calculated['active_minutes'], calculated['utilization']), (60, 30, 50))
        self.assertFalse(any('injectionmonitoringrollup' in q['sql'].lower() for q in queries))
        refresh_day(DAY)
        response = get_production_overview(DAY)
        self.assertEqual(response['machines'][0]['utilization'], 50)
        self.assertEqual(response['page_kpis']['utilization']['value'], 50)
        self.assertEqual(response['trend'][0]['utilization'], 50)

    def test_old_raw_day_stays_unknown_in_persisted_mart(self):
        self.plan()
        with patch('django.utils.timezone.now', return_value=END+timedelta(days=8)):
            refresh_day(DAY)
            response = get_production_overview(DAY)
        machine = response['machines'][0]
        self.assertIsNone(machine['observed_minutes'])
        self.assertIsNone(machine['active_minutes'])
        self.assertIsNone(machine['utilization'])
        self.assertIsNone(response['page_kpis']['utilization']['value'])

    def test_history_cron_has_120_day_lower_bound_latest_ten_and_empty_is_complete(self):
        self.plan(); self.plan('NEW-PART', sequence=11)
        oldest = DAY-timedelta(days=HISTORY_WINDOW_DAYS)
        for date in (oldest-timedelta(days=1), oldest, DAY-timedelta(days=1), DAY):
            self.bucket([self.part()], day=date, packed=True)
        with CaptureQueriesContext(connection) as queries:
            result = refresh_part_histories()
        self.assertEqual(result, [dict(date=DAY.isoformat(), parts=2, calc_version=VERSION)])
        archive_sql = [q['sql'] for q in queries if 'injectioncycletimebucket' in q['sql'].lower()]
        self.assertEqual(len(archive_sql), 1)
        self.assertIn(f'"business_date" >= \'{oldest.isoformat()}\'', archive_sql[0])
        self.assertEqual(InjectionProductionPartHistory.objects.get(part_no='PART-A').points,
            [{'date': oldest.isoformat(), 'ct': 60}, {'date': (DAY-timedelta(days=1)).isoformat(), 'ct': 60}])
        self.assertEqual(InjectionProductionPartHistory.objects.get(part_no='NEW-PART').points, [])
        with patch('injection.production_overview_history.read_ct_archive', side_effect=AssertionError('No repeat scan')):
            self.assertEqual(refresh_part_histories(), [])

    def test_cron_bound_one_date_and_forty_parts_and_retries_remaining_next_run(self):
        for index in range(HISTORY_PARTS_PER_RUN+2):
            self.plan(f'PART-{index:02d}', sequence=index)
        self.plan('PRIOR', day=DAY-timedelta(days=1))
        self.plan('OUTSIDE', day=DAY-timedelta(days=3))  # Today is DAY+1; outside latest 3 closed days.
        with patch('injection.production_overview_history.read_ct_archive', wraps=read_ct_archive) as read:
            self.assertEqual(refresh_part_histories()[0]['parts'], HISTORY_PARTS_PER_RUN)
            self.assertEqual(read.call_count, 1)
            self.assertEqual(refresh_part_histories()[0]['parts'], 2)
            self.assertEqual(refresh_part_histories()[0]['date'], (DAY-timedelta(days=1)).isoformat())
            self.assertEqual(refresh_part_histories(), [])
        self.assertFalse(InjectionProductionPartHistory.objects.filter(part_no='OUTSIDE').exists())

    def test_cron_includes_today_normalizes_parts_and_replaces_old_version_only_when_due(self):
        self.plan('PART-A(1#)', day=DAY+timedelta(days=1))
        self.plan('PART-A', day=DAY+timedelta(days=1), sequence=11)
        InjectionProductionPartHistory.objects.create(business_date=DAY+timedelta(days=1), part_no='PART-A',
            points=[{'date': 'old', 'ct': 99}], calc_version='old')
        self.assertEqual(refresh_part_histories(now=END+timedelta(minutes=9)), [])
        self.assertEqual(refresh_part_histories()[0]['parts'], 1)
        self.assertEqual(InjectionProductionPartHistory.objects.count(), 1)
        self.assertEqual(InjectionProductionPartHistory.objects.get().calc_version, VERSION)

    def test_failed_history_has_no_partial_write_and_does_not_change_collector_result(self):
        self.plan()
        with patch('injection.production_overview_history.read_ct_archive', side_effect=ValueError('synthetic corrupt archive')):
            with self.assertRaises(ValueError):
                refresh_part_histories()
            self.assertEqual(InjectionProductionPartHistory.objects.count(), 0)
            with patch('injection.production_overview_snapshot.refresh_due_days', return_value=[]) as days:
                with self.assertLogs('injection.production_overview_snapshot', level='ERROR'):
                    self.assertEqual(run_after_collection(), [])
                days.assert_called_once()
