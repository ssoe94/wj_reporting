"""Stored lifecycle projection and bounded cron reads; synthetic data only."""
from datetime import date, datetime, timedelta
from io import StringIO
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.db import OperationalError, connection, transaction
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext

from .models import PlanMesRequest, PlanOrderAction, PlanOrderObservation, PlanWorkOrder, PlanWorkflowLock, ProductionMesReportRecord
from .plan_lifecycle_tracking import project_order, read_tracking_rows, sync_daily_tracking
from .plan_workflow import approve_materials, lock_type
from .plan_workflow_transport import PlanTransportError
from .test_plan_workflow import approval_data, new_plan, seed_catalog


DAY = date(2026, 10, 8)
NOW = datetime(2026, 10, 8, 12, tzinfo=ZoneInfo('Asia/Shanghai'))
MES_ID = '17000000000000007'


def intent(*, day=DAY, plan=None, **changes):
    uid = str(plan.work_uid) if plan else str(uuid4())
    return {'daily_order': True, 'plan_type': 'injection', 'machine_name': '850T-17',
            'part_no': 'SYNTHETIC-PART', 'sequence': 1, 'quantity': '1000',
            'planned_start': f'{day}T08:00:00+08:00',
            'planned_end': f'{day + timedelta(days=1)}T08:00:00+08:00',
            'members': [uid], 'versions': {uid: plan.work_version if plan else 1},
            'approval_ids': [], 'setup': {'resource_code': '850T-17'}, **changes}


def payload(**changes):
    return {'order_status': 2, 'task_status': 1, 'planned_quantity': '1000',
            'task_planned_quantity': '1000', 'reported_quantity': None, 'inbound_quantity': None,
            'inbound_record_verified': False, 'first_qc': None, 'patrol': None,
            'warnings': [], 'task_id': '17000000000000008', 'task_code': 'SYNTHETIC-TASK', **changes}


class LifecycleProjectionTests(SimpleTestCase):
    def order(self, **changes):
        return SimpleNamespace(uid=uuid4(), code='WJ-SYNTHETIC', version=1, plan_type='injection',
                               approved_snapshot=intent(), mes_id=MES_ID, dispatch_state='confirmed', **changes)

    def project(self, data=None, *, now=NOW, version=1, actions=(), estimate=None):
        observation = SimpleNamespace(order_version=version, checked_at=NOW, payload=data) if data is not None else None
        return project_order(self.order(), observation, actions, now=now, estimated_quantity=estimate)

    def test_missing_observation_and_missing_quantities_never_become_zero(self):
        for data in (None, payload()):
            with self.subTest(data=data):
                row = self.project(data)
                self.assertIsNone(row['reported_quantity'])
                self.assertIsNone(row['inbound_quantity'])
                self.assertIsNone(row['estimated_quantity'])
                self.assertIsNone(row['first_qc'])
                self.assertIsNone(row['patrol'])
                self.assertNotIn('zero_report_at_close', row['warnings'])

    def test_only_closed_with_verified_receipt_is_complete(self):
        for status, receipt, stage in ((5, False, 'closed'), (4, True, 'dispatched'),
                                       (5, True, 'complete'), (True, True, 'dispatched')):
            with self.subTest(status=status, receipt=receipt):
                self.assertEqual(self.project(payload(order_status=status, inbound_record_verified=receipt))['stage'], stage)

    def test_historical_completion_persists_but_stale_active_observation_is_marked(self):
        later = NOW + timedelta(days=30)
        closed = self.project(payload(order_status=5, inbound_record_verified=True), now=later)
        self.assertEqual(closed['stage'], 'complete')
        self.assertNotIn('tracking_stale', closed['warnings'])
        self.assertIn('tracking_stale', self.project(payload(), now=later)['warnings'])

    def test_old_version_cannot_project_completion_or_quantities(self):
        row = self.project(payload(order_status=5, inbound_record_verified=True, reported_quantity='1000'), version=0)
        self.assertNotEqual(row['stage'], 'complete')
        self.assertIsNone(row['reported_quantity'])
        self.assertIsNone(row['observed_at'])
        self.assertIn('tracking_version_changed', row['warnings'])

    def test_zero_report_warning_requires_exact_zero_and_closed_business_window(self):
        self.assertNotIn('zero_report_at_close', self.project(payload(reported_quantity='0'))['warnings'])
        later = NOW + timedelta(days=1)
        self.assertIn('zero_report_at_close', self.project(payload(reported_quantity='0'), now=later)['warnings'])
        for unknown in (None, False, 'NaN', '-1'):
            self.assertNotIn('zero_report_at_close', self.project(payload(reported_quantity=unknown), now=later)['warnings'])

    def test_counter_gap_threshold_and_inbound_warning_use_known_matching_numbers(self):
        self.assertNotIn('counter_report_gap', self.project(payload(reported_quantity='80'), estimate='100')['warnings'])
        self.assertIn('counter_report_gap', self.project(payload(reported_quantity='79'), estimate='100')['warnings'])
        self.assertNotIn('counter_report_gap', self.project(payload(reported_quantity='0'), estimate='10')['warnings'])
        self.assertIn('inbound_below_report', self.project(payload(reported_quantity='11', inbound_quantity='10'))['warnings'])
        self.assertNotIn('inbound_below_report', self.project(payload(reported_quantity='11', inbound_quantity=None))['warnings'])

    def test_quality_and_quantity_warnings_are_explicit_and_deduplicated(self):
        data = payload(first_qc={'state': 'pending', 'result': None, 'done': 0, 'total': 1},
                       patrol={'done': 1, 'total': 3}, task_planned_quantity='999',
                       warnings=['task_quantity_mismatch', 'task_quantity_mismatch'])
        row = self.project(data)
        self.assertEqual(row['warnings'], ['first_qc_pending', 'task_quantity_mismatch'])
        self.assertEqual(row['patrol'], {'done': 1, 'total': 3})
        self.assertIsNone(row['first_qc']['result'])

    def test_latest_confirmed_start_clears_prior_failure(self):
        failed = {'uid': 'a', 'kind': 'start', 'state': 'failed', 'created_at': NOW}
        succeeded = {'uid': 'b', 'kind': 'start', 'state': 'confirmed', 'created_at': NOW + timedelta(seconds=1)}
        self.assertIn('start_failed', self.project(payload(), actions=[failed])['warnings'])
        self.assertNotIn('start_failed', self.project(payload(), actions=[succeeded, failed])['warnings'])

    def test_close_denials_remain_visible_without_provider_read_or_zero_quantity_fallback(self):
        for code in ('waiting_tasks_block_close', 'unfinished_tasks_block_close', 'task_closure_unverified'):
            action = {'uid': 'close-blocked', 'kind': 'close', 'state': 'blocked', 'evidence': {'code': code}}
            row = self.project(payload(task_status=4), actions=[action])
            self.assertEqual(row['stage'], 'finished')
            self.assertIn(code, row['warnings'])
            self.assertIsNone(row['reported_quantity'])


class LifecycleTrackingTests(TransactionTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='tracking-fixture', is_staff=True, is_superuser=True)
        for kind in ('injection', 'machining'):
            PlanWorkflowLock.objects.get_or_create(plan_type=kind)
        guard = patch('requests.sessions.Session.request', side_effect=AssertionError('Tracking tests forbid network'))
        self.network = guard.start()
        self.addCleanup(guard.stop)
        self.addCleanup(self.network.assert_not_called)
        self.calls = []

    def order(self, *, actor=True, day=DAY, plan=None, **changes):
        data = intent(day=day, plan=plan, **changes)
        order = PlanWorkOrder.objects.create(code='WJ-SYNTHETIC-' + str(uuid4()), plan_type=data['plan_type'],
            members=data['members'], approved_snapshot=data, setup_fingerprint='a' * 64, mes_id=MES_ID)
        if actor:
            PlanMesRequest.objects.create(work_order=order, dedupe_key=str(uuid4()), operation='create',
                                          state='created', intent=data, actor=self.user)
        return order

    def factory(self, *, actor_id):
        self.assertEqual(actor_id, self.user.pk)
        self.assertFalse(connection.in_atomic_block)
        def read(order, *, report_ids):
            self.assertFalse(connection.in_atomic_block)
            self.calls.append((order.code, report_ids))
            return payload()
        return SimpleNamespace(read_snapshot=read)

    def report(self, order, identifier, **raw_changes):
        return ProductionMesReportRecord.objects.create(report_record_detail_id=identifier + 1000,
            report_record_id=identifier, business_date=DAY, plan_type='injection', process_code='ZS',
            report_time=NOW - timedelta(minutes=1), equipment_name='850T-17', equipment_key='17',
            part_no='SYNTHETIC-PART', report_qty=999999,
            raw_payload={'workOrderId': int(order.mes_id), 'workOrderCode': order.code,
                         'reportRecordId': identifier, **raw_changes})

    def observed(self, order, *, checked_at, version=None, **changes):
        observation = PlanOrderObservation.objects.create(order=order,
            order_version=order.version if version is None else version, payload=payload(**changes))
        PlanOrderObservation.objects.filter(pk=observation.pk).update(checked_at=checked_at)
        return observation

    def test_empty_runner_never_constructs_transport(self):
        factory = Mock(side_effect=AssertionError('No orders must mean no authentication'))
        self.assertEqual(sync_daily_tracking(now=NOW, transport_factory=factory)['selected'], 0)
        factory.assert_not_called()

    def test_selects_only_daily_mes_orders_in_last_30_business_dates_oldest_first(self):
        stale = self.order()
        observation = PlanOrderObservation.objects.create(order=stale, order_version=1, payload=payload())
        PlanOrderObservation.objects.filter(pk=observation.pk).update(checked_at=NOW - timedelta(hours=2))
        missing = self.order()
        self.order(day=DAY - timedelta(days=30))
        self.order(day=DAY + timedelta(days=1))
        self.order(daily_order=False)
        draft = self.order()
        draft.mes_id = ''
        draft.save(update_fields=['mes_id'])
        result = sync_daily_tracking(now=NOW, transport_factory=self.factory, max_orders=1)
        self.assertEqual((result['selected'], result['saved']), (1, 1))
        self.assertEqual([code for code, _ in self.calls], [missing.code])

    def test_current_and_previous_day_orders_precede_older_unobserved_and_completed_backlog(self):
        # Representatives cover a large historical backlog without creating 600 copies.
        missing_old = self.order(day=DAY - timedelta(days=20))
        old_open = self.order(day=DAY - timedelta(days=15))
        self.observed(old_open, checked_at=NOW - timedelta(days=3))
        old_complete = self.order(day=DAY - timedelta(days=10))
        self.observed(old_complete, checked_at=NOW - timedelta(days=2),
                      order_status=5, inbound_record_verified=True)
        current = self.order()
        self.observed(current, checked_at=NOW - timedelta(minutes=6))
        previous = self.order(day=DAY - timedelta(days=1))
        self.observed(previous, checked_at=NOW - timedelta(minutes=7))
        result = sync_daily_tracking(now=NOW, transport_factory=self.factory, max_orders=2)
        self.assertEqual((result['selected'], result['saved']), (2, 2))
        self.assertEqual([code for code, _ in self.calls], [previous.code, current.code])
        self.assertFalse(PlanOrderObservation.objects.filter(order=missing_old).exists())
        self.assertEqual(PlanOrderObservation.objects.get(order=old_open).checked_at, NOW - timedelta(days=3))
        self.assertEqual(PlanOrderObservation.objects.get(order=old_complete).checked_at, NOW - timedelta(days=2))

    def test_refresh_intervals_are_five_minutes_one_hour_and_one_day_by_priority(self):
        active_fresh, active_due = self.order(), self.order()
        self.observed(active_fresh, checked_at=NOW - timedelta(minutes=4, seconds=59))
        self.observed(active_due, checked_at=NOW - timedelta(minutes=5))
        older_fresh = self.order(day=DAY - timedelta(days=2))
        older_due = self.order(day=DAY - timedelta(days=2))
        self.observed(older_fresh, checked_at=NOW - timedelta(minutes=59, seconds=59))
        self.observed(older_due, checked_at=NOW - timedelta(hours=1))
        completed_fresh = self.order(day=DAY - timedelta(days=3))
        completed_due = self.order(day=DAY - timedelta(days=3))
        self.observed(completed_fresh, checked_at=NOW - timedelta(hours=23, minutes=59, seconds=59),
                      order_status=5, inbound_record_verified=True)
        self.observed(completed_due, checked_at=NOW - timedelta(days=1),
                      order_status=5, inbound_record_verified=True)
        result = sync_daily_tracking(now=NOW, transport_factory=self.factory, max_orders=10)
        self.assertEqual((result['selected'], result['saved']), (3, 3))
        self.assertEqual([code for code, _ in self.calls], [active_due.code, older_due.code, completed_due.code])

    def test_recent_verified_historical_completion_does_not_construct_transport(self):
        order = self.order(day=DAY - timedelta(days=3))
        self.observed(order, checked_at=NOW - timedelta(hours=1), order_status=5,
                      task_status=4, inbound_record_verified=True)
        factory = Mock(side_effect=AssertionError('A recent completion is not due for another poll.'))
        result = sync_daily_tracking(now=NOW, transport_factory=factory)
        self.assertEqual((result['selected'], result['saved']), (0, 0))
        factory.assert_not_called()

    def test_missing_or_version_changed_observation_is_due_even_inside_refresh_interval(self):
        missing = self.order(day=DAY - timedelta(days=4))
        mismatched = self.order(day=DAY - timedelta(days=4))
        self.observed(mismatched, checked_at=NOW - timedelta(seconds=1), version=0,
                      order_status=5, inbound_record_verified=True)
        fresh = self.order(day=DAY - timedelta(days=4))
        self.observed(fresh, checked_at=NOW - timedelta(seconds=1), order_status=5,
                      inbound_record_verified=True)
        result = sync_daily_tracking(now=NOW, transport_factory=self.factory)
        self.assertEqual((result['selected'], result['saved']), (2, 2))
        self.assertEqual({code for code, _ in self.calls}, {missing.code, mismatched.code})
        self.assertEqual(PlanOrderObservation.objects.get(order=mismatched).order_version, mismatched.version)

    def test_mandatory_read_permission_failure_persists_unknown_values_for_db_only_ui(self):
        order = self.order(day=DAY - timedelta(days=2))
        self.observed(order, checked_at=NOW - timedelta(hours=2),
                      reported_quantity='100', inbound_quantity='90')
        read = Mock(side_effect=PlanTransportError('permission_required'))
        factory = Mock(return_value=SimpleNamespace(read_snapshot=read))
        result = sync_daily_tracking(now=NOW, transport_factory=factory)
        self.assertEqual((result['selected'], result['failed'], result['saved']), (1, 1, 1))
        factory.assert_called_once_with(actor_id=self.user.pk)
        read.assert_called_once()
        stored = PlanOrderObservation.objects.get(order=order)
        self.assertEqual(stored.payload, {'warnings': ['permission_required']})
        with patch('production.plan_lifecycle_transport.PlanLifecycleTransport.read_snapshot',
                   side_effect=AssertionError('GET projection must not read MES')) as provider, \
                CaptureQueriesContext(connection) as queries:
            row, = read_tracking_rows([order], now=NOW)
        provider.assert_not_called()
        self.assertIn('permission_required', row['warnings'])
        self.assertIsNone(row['reported_quantity'])
        self.assertIsNone(row['inbound_quantity'])
        self.assertNotIn('zero_report_at_close', row['warnings'])
        self.assertNotEqual(row['stage'], 'complete')
        self.assertFalse(any(query['sql'].lstrip().upper().startswith(('INSERT', 'UPDATE', 'DELETE')) for query in queries))

    def test_dispatch_permission_is_visible_without_a_provider_observation(self):
        order = self.order()
        order.dispatch_evidence = {'blockers': ['permission_required']}
        order.save(update_fields=['dispatch_evidence'])
        row, = read_tracking_rows([order], now=NOW)
        self.assertIn('permission_required', row['warnings'])
        self.assertIsNone(row['reported_quantity'])
        self.assertIsNone(row['inbound_quantity'])

    def test_all_lifecycle_action_permission_failures_reach_db_only_tracking_rows(self):
        orders = []
        for kind in ('start', 'finish', 'close', 'update_quantity'):
            order = self.order(plan_type='machining')
            PlanOrderAction.objects.create(order=order, business_date=DAY, kind=kind,
                dedupe_key=str(uuid4()), state='blocked', attempt=0, actor=self.user,
                reason='SYNTHETIC permission denial', evidence={'code': 'permission_required'})
            orders.append(order)
        with CaptureQueriesContext(connection) as queries:
            rows = read_tracking_rows(orders, now=NOW)
        self.assertEqual(len(rows), 4)
        self.assertLessEqual(len(queries), 5)
        self.assertFalse(any(query['sql'].lstrip().upper().startswith(('INSERT', 'UPDATE', 'DELETE')) for query in queries))
        for kind, row in zip(('start', 'finish', 'close', 'update_quantity'), rows):
            with self.subTest(kind=kind):
                self.assertIn('permission_required', row['warnings'])
                self.assertIsNone(row['reported_quantity'])
                self.assertIsNone(row['inbound_quantity'])

    def test_exact_work_order_report_ids_only_and_local_quantity_is_not_authority(self):
        order = self.order()
        self.report(order, 1)
        self.report(order, 2, workOrderId=17000000000000999)
        self.report(order, 3, workOrderCode='OTHER-WORK-ORDER')
        self.report(order, 4, reportRecordId=True)
        self.assertEqual(sync_daily_tracking(now=NOW, transport_factory=self.factory)['saved'], 1)
        self.assertEqual(self.calls, [(order.code, (1,))])
        self.assertIsNone(PlanOrderObservation.objects.get(order=order).payload['reported_quantity'])

    def test_report_ids_are_bounded_and_truncation_is_visible(self):
        order = self.order()
        for identifier in range(1, 28):
            self.report(order, identifier)
        sync_daily_tracking(now=NOW, transport_factory=self.factory)
        self.assertEqual(len(self.calls[0][1]), 25)
        self.assertIn('report_ids_truncated', PlanOrderObservation.objects.get(order=order).payload['warnings'])

    def test_order_version_changed_during_provider_read_discards_snapshot(self):
        order = self.order()
        def factory(**kwargs):
            def read(target, **ignored):
                PlanWorkOrder.objects.filter(pk=target.pk).update(version=2)
                return payload()
            return SimpleNamespace(read_snapshot=read)
        result = sync_daily_tracking(now=NOW, transport_factory=factory)
        self.assertEqual((result['saved'], result['stale']), (0, 1))
        self.assertFalse(PlanOrderObservation.objects.filter(order=order).exists())

    def test_same_version_changed_intent_during_read_discards_snapshot(self):
        order = self.order()
        def factory(**kwargs):
            def read(target, **ignored):
                PlanWorkOrder.objects.filter(pk=target.pk).update(approved_snapshot={**target.approved_snapshot, 'quantity': '2000'})
                return payload()
            return SimpleNamespace(read_snapshot=read)
        result = sync_daily_tracking(now=NOW, transport_factory=factory)
        self.assertEqual((result['saved'], result['stale']), (0, 1))
        self.assertFalse(PlanOrderObservation.objects.filter(order=order).exists())

    def test_newer_action_snapshot_at_same_order_version_survives_slow_cron_read(self):
        order = self.order()
        newer_payload = payload(task_status=2)
        def factory(**kwargs):
            def read(target, **ignored):
                with patch('production.plan_lifecycle_tracking.timezone.now', return_value=NOW + timedelta(seconds=2)):
                    PlanOrderObservation.objects.create(order=target, order_version=target.version,
                                                        payload=newer_payload)
                return payload(task_status=1)
            return SimpleNamespace(read_snapshot=read)
        with patch('production.plan_lifecycle_tracking.timezone.now', return_value=NOW):
            result = sync_daily_tracking(now=NOW, transport_factory=factory)
        self.assertEqual((result['saved'], result['stale']), (0, 1))
        observation = PlanOrderObservation.objects.get(order=order)
        self.assertEqual(observation.payload, newer_payload)
        self.assertEqual(observation.checked_at, NOW + timedelta(seconds=2))

    def test_absent_actor_does_not_fabricate_account_one_or_open_transport(self):
        self.order(actor=False)
        factory = Mock(side_effect=AssertionError('Actor missing'))
        self.assertEqual(sync_daily_tracking(now=NOW, transport_factory=factory)['skipped'], 1)
        factory.assert_not_called()

    def test_approval_actor_is_fallback_when_creation_actor_absent(self):
        seed_catalog()
        plan = new_plan(actor=self.user)
        with transaction.atomic():
            lock_type('injection')
            approval = approve_materials(plan, approval_data(plan), self.user)
        order = self.order(actor=False, plan=plan, approval_ids=[approval.pk])
        self.assertEqual(sync_daily_tracking(now=NOW, transport_factory=self.factory)['saved'], 1)
        self.assertEqual(self.calls[0][0], order.code)

    def test_time_budget_stops_before_next_provider_read(self):
        self.order()
        self.order()
        with patch('production.plan_lifecycle_tracking.monotonic', side_effect=[0, 0, 61]):
            result = sync_daily_tracking(now=NOW, transport_factory=self.factory)
        self.assertEqual((result['status'], result['saved']), ('budget_exhausted', 1))
        self.assertEqual(len(self.calls), 1)

    def test_missing_snapshot_table_defers_without_secret_exception_output(self):
        self.order()
        with patch.object(PlanOrderObservation.objects, 'update_or_create',
                          side_effect=OperationalError('no such table: synthetic-secret-not-for-output')):
            result = sync_daily_tracking(now=NOW, transport_factory=self.factory)
        self.assertEqual(result['status'], 'schema_unavailable')
        self.assertNotIn('secret', str(result))

    def test_db_only_tracking_rows_are_bounded_and_do_not_write(self):
        orders = [self.order(plan_type='machining') for _ in range(40)]
        for order in orders:
            PlanOrderObservation.objects.create(order=order, order_version=1, payload=payload())
        with CaptureQueriesContext(connection) as queries:
            rows = read_tracking_rows(orders, now=NOW)
        self.assertEqual(len(rows), 40)
        self.assertLessEqual(len(queries), 4)
        self.assertTrue(all(row['estimated_quantity'] is None for row in rows))
        self.assertFalse(any(query['sql'].lstrip().upper().startswith(('INSERT', 'UPDATE', 'DELETE')) for query in queries))

    def test_counter_joins_plan_id_and_current_uid_version_not_display_sequence(self):
        plan = new_plan(machine='850T-17', sequence=3, actor=self.user)
        order = self.order(plan=plan, sequence=3)
        stale = self.order(plan=plan, sequence=4, versions={str(plan.work_uid): plan.work_version + 1})
        summary = {'machine_rows': [{'latest_capacity_time': NOW, 'parts': [
            {'plan_id': plan.pk, 'sequence': 999, 'estimated_qty': 321},
            {'plan_id': plan.pk + 999, 'sequence': 3, 'estimated_qty': 999999}]}]}
        with patch('production.ai_retrievers.get_injection_summary', return_value=summary) as source:
            rows = read_tracking_rows([order, stale], now=NOW)
        self.assertEqual([row['estimated_quantity'] for row in rows], ['321', None])
        source.assert_called_once_with(DAY, machine_numbers=[17], scope_capacity_to_machines=True)

    def test_missing_counter_samples_are_unknown_not_zero(self):
        plan = new_plan(machine='850T-17', actor=self.user)
        order = self.order(plan=plan)
        summary = {'machine_rows': [{'latest_capacity_time': None, 'parts': [
            {'plan_id': plan.pk, 'estimated_qty': 0}]}]}
        with patch('production.ai_retrievers.get_injection_summary', return_value=summary):
            self.assertIsNone(read_tracking_rows([order], now=NOW)[0]['estimated_quantity'])

    def test_cron_dry_run_skips_tracking_shift_and_lgent(self):
        from .management.commands.sync_mes_progress_reports import Command
        shift = Mock()
        lgent = Mock()
        with patch('production.management.commands.sync_mes_progress_reports.fetch_all_progress_reports', return_value=[]), \
                patch('production.plan_lifecycle_tracking.sync_daily_tracking') as tracking, \
                patch.dict('sys.modules', {'production.plan_lifecycle': SimpleNamespace(run_automatic_shift=shift)}), \
                patch.dict(sys.modules, {'lgent.continuous': SimpleNamespace(run=lgent)}):
            Command(stdout=StringIO(), stderr=StringIO()).handle(mode='auto', initial_hours=24,
                incremental_minutes=5, dry_run=True)
        tracking.assert_not_called()
        shift.assert_not_called()
        lgent.assert_not_called()

    @override_settings(MES_SHIFT_AUTOMATION_ENABLED=False)
    def test_cron_runs_bounded_tracking_then_disabled_shift_before_lgent(self):
        from .management.commands.sync_mes_progress_reports import Command
        events = []
        shift = Mock(side_effect=lambda: events.append('shift') or {'status': 'disabled'})
        with patch('production.management.commands.sync_mes_progress_reports.fetch_all_progress_reports', return_value=[]), \
                patch('production.plan_lifecycle_tracking.sync_daily_tracking',
                      side_effect=lambda: events.append('tracking') or {'selected': 0}), \
                patch.dict('sys.modules', {'production.plan_lifecycle': SimpleNamespace(run_automatic_shift=shift)}), \
                patch.dict(sys.modules, {'lgent.continuous': SimpleNamespace(
                    run=lambda *a, **kw: events.append('lgent'))}):
            Command(stdout=StringIO(), stderr=StringIO()).handle(mode='auto', initial_hours=24,
                incremental_minutes=5, dry_run=False)
        self.assertEqual(events, ['tracking', 'shift', 'lgent'])
