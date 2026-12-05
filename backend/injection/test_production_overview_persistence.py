"""Synthetic SQLite acceptance checks for the read/write boundary."""
from datetime import date, timedelta
from io import StringIO
import json
from time import perf_counter
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from production.ai_metrics import business_range
from production.models import InjectionDowntimeConfirmation, ProductionPlan
from .models import (CycleTimeSetup, InjectionCycleTimeBucket, InjectionMonitoringRecord, InjectionMonitoringRollup,
                     InjectionProductionDay, InjectionProductionMachineDay, InjectionProductionPartDay)
from .production_overview import VERSION, calculate_day, get_production_overview
from .production_overview_snapshot import refresh_day, refresh_due_days, run_after_collection

DAY = date(2026, 12, 3)
START, END = business_range(DAY)


class ProductionOverviewPersistenceTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = User.objects.create_user('fixture', password='local-only', is_staff=True)
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.now_patch = patch('django.utils.timezone.now', return_value=END + timedelta(minutes=11))
        self.now_patch.start()
        self.addCleanup(self.now_patch.stop)

    def plan(self, part='P-A', machine=1, sequence=0, qty=100):
        return ProductionPlan.objects.create(plan_date=DAY, plan_type='injection', machine_name=f'850T-{machine}',
            part_no=part, sequence=sequence, planned_quantity=qty, model_name='MODEL', lot_no='LOT')

    def setup_ct(self, machine=1, part='P-A', seconds=30, stamp=None):
        setup = CycleTimeSetup.objects.create(machine_no=machine, part_no=part, target_cycle_time=seconds,
            status='APPROVED', approved_at=stamp or START, setup_by=self.user)
        CycleTimeSetup.objects.filter(pk=setup.pk).update(setup_date=START)
        setup.refresh_from_db()
        return setup

    def sample(self, machine=1, count=80):
        InjectionMonitoringRecord.objects.create(machine_name=f'{machine}호기', device_code=f'D-{machine}', timestamp=START, capacity=0)
        InjectionMonitoringRecord.objects.create(machine_name=f'{machine}호기', device_code=f'D-{machine}', timestamp=START + timedelta(hours=2), capacity=count)
        InjectionMonitoringRollup.objects.create(machine_name=f'{machine}호기', device_code=f'D-{machine}',
            bucket_start=START, bucket_minutes=5, sample_count=2, active_minutes=4)

    def test_asof_exact_fallback_and_null(self):
        self.plan(); self.plan('P-B', sequence=1); self.plan('P-C', sequence=2)
        chosen = self.setup_ct(seconds=30)
        self.setup_ct(seconds=40, stamp=END)  # Strictly before business end only.
        self.setup_ct(machine=2, seconds=35, stamp=START + timedelta(hours=1))
        fallback = self.setup_ct(machine=2, part='P-B', seconds=60)
        rows = calculate_day(DAY)['machines'][0]['rows']
        self.assertEqual((rows[0]['standard_ct'], rows[0]['standard_setup_id'], rows[0]['standard_source']), (30, chosen.pk, 'machine_part_approved'))
        self.assertEqual((rows[1]['standard_setup_id'], rows[1]['standard_source']), (fallback.pk, 'part_fallback_approved'))
        self.assertIsNone(rows[2]['standard_ct'])

    def test_snapshot_idempotent_and_standard_frozen_across_recalculation(self):
        self.plan(); self.sample(); chosen = self.setup_ct()
        self.assertEqual(refresh_day(DAY)['status'], 'refreshed')
        self.assertEqual(refresh_day(DAY)['status'], 'unchanged')
        self.setup_ct(seconds=70, stamp=START + timedelta(hours=1))
        refresh_day(DAY, force=True)
        self.assertEqual(InjectionProductionDay.objects.count(), 1)
        self.assertEqual(InjectionProductionMachineDay.objects.count(), 1)
        row = InjectionProductionPartDay.objects.get()
        self.assertEqual((row.standard_ct, row.standard_setup_id), (30, chosen.pk))
        self.assertEqual(row.status, 'shortfall')
        self.assertEqual(row.observed_qty, 80)

    def test_late_reason_recalculated_next_day_once(self):
        self.plan(); self.sample(); refresh_day(DAY)
        InjectionDowntimeConfirmation.objects.create(business_date=DAY, event_key='fixture', machine_key='1호기',
            machine_label='1호기', detected_type='production_stop', detected_start=START, detected_end=START + timedelta(minutes=5),
            reason_code='material_wait', resolution='confirmed')
        tomorrow = END + timedelta(days=1, minutes=11)
        with patch('django.utils.timezone.now', return_value=tomorrow):
            results = refresh_due_days(now=tomorrow)
            self.assertIn(DAY.isoformat(), [r['date'] for r in results])
            self.assertEqual(refresh_due_days(now=tomorrow), [])
        self.assertEqual(InjectionProductionMachineDay.objects.get(day__business_date=DAY).reason_minutes, {'material_wait': 5})

    def test_schedule_0810_gate_and_version_refresh(self):
        self.assertEqual(refresh_due_days(now=END + timedelta(minutes=9)), [])
        refresh_day(DAY)
        InjectionProductionDay.objects.filter(business_date=DAY).update(calc_version='old')
        result = refresh_due_days(now=END + timedelta(minutes=10))
        self.assertIn(DAY.isoformat(), [r['date'] for r in result])
        self.assertEqual(InjectionProductionDay.objects.get(business_date=DAY).calc_version, VERSION)

    def test_due_days_latest_first_continue_after_failure_and_retry_only_failed_day(self):
        now = END + timedelta(minutes=11)
        old_refresh = now - timedelta(days=1)
        marker = InjectionProductionDay.objects.create(business_date=DAY, reference_time=END,
            calc_version=VERSION, refreshed_at=old_refresh)
        attempted = []

        def fail_latest(day, **kwargs):
            attempted.append(day)
            if day == DAY:
                raise RuntimeError('synthetic latest-day failure')
            return refresh_day(day, **kwargs)

        with patch('injection.production_overview_snapshot.refresh_day', side_effect=fail_latest):
            with self.assertLogs('injection.production_overview_snapshot', level='ERROR') as logs:
                result = refresh_due_days(now=now)
        self.assertEqual(attempted, [DAY, DAY - timedelta(days=1), DAY - timedelta(days=2)])
        self.assertEqual([row['date'] for row in result], [(DAY - timedelta(days=1)).isoformat(), (DAY - timedelta(days=2)).isoformat()])
        self.assertIn(DAY.isoformat(), logs.output[0])
        marker.refresh_from_db()
        self.assertEqual(marker.refreshed_at, old_refresh)
        with patch('injection.production_overview_snapshot.refresh_day', wraps=refresh_day) as retry:
            result = refresh_due_days(now=now + timedelta(minutes=2))
        retry.assert_called_once_with(DAY, now=now + timedelta(minutes=2))
        self.assertEqual([row['date'] for row in result], [DAY.isoformat()])
        self.assertEqual(refresh_due_days(now=now + timedelta(minutes=4)), [])

    def test_future_or_ongoing_cannot_be_snapshotted(self):
        with self.assertRaises(ValueError):
            refresh_day(DAY, now=END - timedelta(seconds=1))
        self.assertEqual(InjectionProductionDay.objects.count(), 0)

    def test_closed_get_uses_only_saved_actual_and_standard(self):
        self.plan(); self.sample(); self.setup_ct(); refresh_day(DAY)
        InjectionMonitoringRecord.objects.all().delete()
        ProductionPlan.objects.all().delete()
        with patch('injection.production_overview.get_injection_summary', side_effect=AssertionError('Closed reads must use mart')):
            result = get_production_overview(DAY)
        self.assertEqual(result['page_kpis']['observed_qty']['value'], 80)
        self.assertEqual(result['machines'][0]['rows'][0]['standard_ct'], 30)
        self.assertEqual(InjectionProductionDay.objects.count(), 1)

    def test_missing_mart_get_has_null_values_and_no_writes(self):
        self.plan(); self.sample()
        with CaptureQueriesContext(connection) as queries:
            result = get_production_overview(DAY)
        self.assertIsNone(result['page_kpis']['achievement']['value'])
        self.assertIsNone(result['page_kpis']['observed_qty']['value'])
        self.assertEqual(result['machines'], [])
        self.assertFalse(any(q['sql'].lstrip().split()[0].upper() in ('INSERT', 'UPDATE', 'DELETE') for q in queries))
        self.assertEqual(InjectionProductionDay.objects.count(), 0)

    def test_missing_counter_is_null_not_verified_zero(self):
        self.plan()
        result = calculate_day(DAY)
        self.assertIsNone(result['machines'][0]['observed_qty'])
        self.assertEqual(result['machines'][0]['rows'][0]['status'], 'unavailable')

    def test_live_expected_quantity_follows_order_and_later_rows_wait(self):
        for seq in range(3):
            self.plan(f'P-{seq}', sequence=seq)
        self.sample(count=20)
        with patch('django.utils.timezone.now', return_value=START + timedelta(hours=8)):
            InjectionMonitoringRecord.objects.create(machine_name='1호기', device_code='D-1',
                timestamp=START + timedelta(hours=8), capacity=20)
            rows = calculate_day(DAY)['machines'][0]['rows']
        self.assertEqual([r['expected_qty_by_time'] for r in rows], [100, 0, 0])
        self.assertEqual([r['status'] for r in rows], ['delayed', 'waiting', 'waiting'])

    def test_common_mould_efficiency_counts_physical_seconds_and_shots_once(self):
        a = self.plan('P-A', sequence=0); b = self.plan('P-B', sequence=1)
        self.sample(); self.setup_ct(part='P-A', seconds=30); self.setup_ct(part='P-B', seconds=40)
        archive = {'row_totals': {(DAY, 1, p.part_no, 'LOT', p.sequence):
            {'positive_interval_seconds': 500, 'shot_count': 10} for p in (a, b)},
            'physical_groups': [{'business_date': DAY, 'machine_number': 1, 'positive_interval_seconds': 500,
                'shot_count': 10, 'members': [{'part_no': p.part_no, 'lot_no': 'LOT', 'sequence': p.sequence} for p in (a, b)]}]}
        machine = calculate_day(DAY, archive=archive)['machines'][0]
        self.assertEqual(machine['positive_interval_seconds'], 500)
        self.assertEqual(machine['accepted_shots'], 10)
        self.assertEqual(machine['standard_weighted_seconds'], 400)
        self.assertEqual(machine['efficiency_observed_seconds'], 500)

    def test_backfill_dry_run_reads_sources_reports_counts_and_never_writes(self):
        self.plan(); self.sample(); self.setup_ct()
        self.plan('P-B', machine=2)
        output = StringIO()
        with patch('injection.management.commands.backfill_injection_production_overview.refresh_day') as save:
            with CaptureQueriesContext(connection) as queries:
                call_command('backfill_injection_production_overview', start=DAY.isoformat(), end=DAY.isoformat(), stdout=output)
        save.assert_not_called()
        self.assertGreater(len(queries), 0)
        self.assertTrue(all(query['sql'].lstrip().split()[0].upper() == 'SELECT' for query in queries))
        lines = output.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        result = json.loads(lines[0])
        self.assertEqual({key: result[key] for key in ('date', 'status', 'machine_count', 'plan_row_count',
            'observed_null_machine_count', 'missing_standard_ct_row_count')},
            {'date': DAY.isoformat(), 'status': 'dry-run', 'machine_count': 2, 'plan_row_count': 2,
             'observed_null_machine_count': 1, 'missing_standard_ct_row_count': 1})
        self.assertIsInstance(result['elapsed_ms'], (int, float))
        self.assertGreaterEqual(result['elapsed_ms'], 0)
        self.assertEqual(InjectionProductionDay.objects.count(), 0)
        self.assertEqual(InjectionProductionMachineDay.objects.count(), 0)
        self.assertEqual(InjectionProductionPartDay.objects.count(), 0)

    def test_backfill_dry_run_calculates_each_requested_day(self):
        output = StringIO()
        with patch('injection.management.commands.backfill_injection_production_overview.calculate_day',
                   return_value={'machines': []}) as calculate, patch(
                   'injection.management.commands.backfill_injection_production_overview.refresh_day') as save:
            call_command('backfill_injection_production_overview', start='2026-12-01', end='2026-12-03', stdout=output)
        self.assertEqual([args.args[0] for args in calculate.call_args_list], [date(2026, 12, day) for day in (1, 2, 3)])
        self.assertEqual([json.loads(line)['date'] for line in output.getvalue().splitlines()], ['2026-12-01', '2026-12-02', '2026-12-03'])
        save.assert_not_called()

    def test_backfill_apply_is_the_only_write_path(self):
        self.plan(); self.sample(); self.setup_ct()
        output = StringIO()
        call_command('backfill_injection_production_overview', start=DAY.isoformat(), end=DAY.isoformat(), apply=True, stdout=output)
        self.assertEqual(json.loads(output.getvalue())['status'], 'refreshed')
        self.assertEqual(InjectionProductionDay.objects.count(), 1)
        self.assertEqual(InjectionProductionMachineDay.objects.count(), 1)
        self.assertEqual(InjectionProductionPartDay.objects.count(), 1)

    def test_snapshot_failure_is_swallowed_after_successful_collection(self):
        with patch('injection.production_overview_snapshot.refresh_due_days', side_effect=RuntimeError('synthetic failure')):
            with self.assertLogs('injection.production_overview_snapshot', level='ERROR'):
                self.assertIsNone(run_after_collection())

    def test_collector_failure_never_runs_mart_and_mart_failure_does_not_fail_collector(self):
        import importlib.util
        from pathlib import Path
        import sys
        from types import SimpleNamespace
        from unittest.mock import Mock
        service = Mock()
        spec = importlib.util.spec_from_file_location('isolated_snapshot_job', Path(__file__).resolve().parents[1] / 'run_hourly_snapshot.py')
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'injection.mes_service': SimpleNamespace(mes_service=service)}):
            spec.loader.exec_module(module)
        service.update_hourly_snapshot_from_mes.side_effect = RuntimeError('synthetic collector failure')
        with patch('injection.production_overview_snapshot.run_after_collection') as snapshot:
            with self.assertRaises(SystemExit), self.assertLogs('isolated_snapshot_job', level='ERROR'):
                module.run_snapshot()
            snapshot.assert_not_called()
        service.update_hourly_snapshot_from_mes.side_effect = None
        for returned_result in ({'status': 'failed'}, {'status': 'skipped'}, {}, None):
            service.update_hourly_snapshot_from_mes.return_value = returned_result
            with self.subTest(returned_result=returned_result), patch(
                'injection.rollup_retention.compact_five_minute_rollups', return_value={}) as retention, patch(
                'injection.production_overview_snapshot.run_after_collection') as snapshot:
                # Preserve the original normal return and retention for every
                # returned result; only exceptions change the exit status.
                module.run_snapshot()
                retention.assert_called_once()
                snapshot.assert_not_called()
        service.update_hourly_snapshot_from_mes.side_effect = None
        service.update_hourly_snapshot_from_mes.return_value = {'status': 'completed', 'records_saved': 1}
        with patch('injection.rollup_retention.compact_five_minute_rollups', return_value={}) as retention, patch(
            'injection.production_overview_snapshot.run_after_collection') as snapshot:
            module.run_snapshot()
            retention.assert_called_once()
            snapshot.assert_called_once_with()
        with patch('injection.rollup_retention.compact_five_minute_rollups', return_value={}), patch(
            'injection.production_overview_snapshot.refresh_due_days', side_effect=RuntimeError('synthetic mart failure')):
            with self.assertLogs('injection.production_overview_snapshot', level='ERROR'):
                module.run_snapshot()  # No SystemExit; the collector remains successful.

    def test_required_date_auth_filter_validation_and_read_only_method(self):
        url = '/api/injection/production-overview/'
        self.assertEqual(self.client.get(url).status_code, 400)
        self.assertEqual(self.client.get(url, {'date': '2026-02-30'}).status_code, 400)
        self.assertEqual(self.client.get(url, {'date': '2026-12-03', 'machine_no': '18'}).status_code, 400)
        self.assertEqual(self.client.get(url, {'date': '2026-12-05'}).status_code, 400)
        self.assertEqual(self.client.post(url, {}).status_code, 405)
        self.assertIn(APIClient().get(url, {'date': '2026-12-03'}).status_code, (401, 403))

    def test_live_query_count_constant_with_17_machines_and_51_rows(self):
        # No archive history is required to enforce the SQL count budget.
        for machine in range(1, 18):
            for seq in range(3):
                self.plan(f'P-{machine}-{seq}', machine=machine, sequence=seq)
            self.sample(machine=machine)
        now = START + timedelta(hours=2)
        with patch('django.utils.timezone.now', return_value=now):
            started = perf_counter()
            with CaptureQueriesContext(connection) as queries:
                result = get_production_overview(DAY)
            count = len(queries)
            self.assertLessEqual(count, 25)
            cache.clear()  # Compare cold query budgets for both scopes.
            with self.assertNumQueries(count):
                get_production_overview(DAY, machine_no=1)
        self.assertEqual(len(result['machines']), 17)
        self.assertEqual(len([r for m in result['machines'] for r in m['rows']]), 51)
        self.assertFalse(result['scope']['is_closed'])
        print(f'OVERVIEW_QUERY_BUDGET live_17_machines_51_rows={count} elapsed_ms={(perf_counter()-started)*1000:.1f}')

    def test_closed_query_budget_is_fixed_and_json_safe(self):
        self.plan(); self.sample(); refresh_day(DAY)
        with CaptureQueriesContext(connection) as queries:
            result = get_production_overview(DAY)
        self.assertLessEqual(len(queries), 25)
        json.dumps(result, allow_nan=False)
        print(f'OVERVIEW_QUERY_BUDGET closed={len(queries)}')
