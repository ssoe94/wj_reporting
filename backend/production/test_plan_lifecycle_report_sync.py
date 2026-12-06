"""Synthetic tests for daily report import proof and exact late-report detection."""

from datetime import timedelta
from decimal import Decimal
from io import StringIO
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from .models import PlanOrderAction, PlanOrderObservation, PlanWorkOrder, ProductionMesReportRecord
from .plan_lifecycle_report_sync import (
    DailyReportReadTransport, REPORT_LIST_PATH, _window, late_report_order_ids, report_sync_blocker, report_sync_ready,
    report_sync_ready_order_ids, sync_due_order_reports,
)
from .plan_workflow_transport import PlanTransportError
from .test_plan_lifecycle_tracking import DAY, NOW, intent


@override_settings(MES_PLAN_WRITES_ENABLED=True, MES_TASK_ACTIONS_ENABLED=True,
                   MES_DAILY_ORDER_MACHINES=('850T-17',), MES_SHIFT_AUTOMATION_ACTOR_ID=0)
class DailyReportSyncTests(TestCase):
    def setUp(self):
        self.actor = get_user_model().objects.create_user(username='synthetic-sync-actor')
        self.order = self.make_order(1)

    def make_order(self, seq, *, day=DAY - timedelta(days=1), **changes):
        return PlanWorkOrder.objects.create(
            code=f'WJ-ZS-{day:%Y%m%d}-17-{seq}', plan_type='injection',
            members=[], setup_fingerprint='synthetic', mes_id=str(9000 + seq),
            approved_snapshot=intent(day=day, sequence=seq, **changes),
            dispatch_evidence={'actor_id': self.actor.pk})

    def report(self, *, detail_id=71, **changes):
        start, _ = _window(self.order)
        return {
            'workOrderId': int(self.order.mes_id), 'workOrderCode': self.order.code,
            'reportRecordId': 61, 'id': detail_id, 'taskId': 51, 'processCode': 'ZS',
            'equipments': [{'name': '850T-17'}], 'mainMaterialCode': 'SYNTHETIC-PART',
            'reportTime': int((start + timedelta(hours=1)).timestamp() * 1000),
            'reportBaseAmount': {'amount': Decimal('8.25')}, **changes,
        }

    def transport(self, *pages):
        transport = DailyReportReadTransport(actor_id=self.actor.pk)
        transport._post = Mock(side_effect=[{'data': {'page': index, 'list': rows, 'total': total}}
            for index, (rows, total) in enumerate(pages, 1)])
        return transport

    def sync(self, transport, *, now=NOW):
        return sync_due_order_reports(now=now, transport_factory=Mock(return_value=transport))

    def test_exact_empty_read_proves_zero_reports_without_replacing_observation(self):
        stored = PlanOrderObservation.objects.create(order=self.order, order_version=1, payload={'task_status': 2})
        reader = self.transport(([], 0))
        self.assertFalse(report_sync_ready(self.order))
        self.assertEqual(self.sync(reader)['saved'], 1)
        stored.refresh_from_db()
        self.assertEqual(stored.payload['task_status'], 2)
        self.assertTrue(report_sync_ready(self.order))
        self.assertEqual(report_sync_ready_order_ids([self.order]), {self.order.pk})
        self.assertFalse(ProductionMesReportRecord.objects.exists())
        start, end = _window(self.order)
        reader._post.assert_called_once_with(REPORT_LIST_PATH, {
            'workOrderIdList': [int(self.order.mes_id)], 'reportTimeFrom': int(start.timestamp() * 1000),
            'reportTimeTo': int(end.timestamp() * 1000) - 1, 'page': 1, 'size': 25,
        })
        self.assertEqual(self.sync(reader)['selected'], 0)
        self.order.version += 1
        self.order.save(update_fields=['version'])
        self.assertFalse(report_sync_ready(self.order))
        self.assertEqual(self.sync(self.transport(([], 0)))['saved'], 1)
        stored.refresh_from_db()
        self.assertNotIn('task_status', stored.payload)

    def test_scope_drift_and_partial_pages_do_not_mark_complete_or_import(self):
        foreign = self.report(workOrderId=99999)
        cases = [(([foreign], 1),), (([self.report()], 2),), (([self.report()] * 25, 26),),
                 (([self.report()] + [self.report(detail_id=n) for n in range(2, 26)], 26),
                  ([self.report()], 26))]
        for pages in cases:
            with self.subTest(pages=len(pages), total=pages[0][1]):
                self.assertEqual(self.sync(self.transport(*pages))['failed'], 1)
                self.assertFalse(report_sync_ready(self.order))
                self.assertFalse(ProductionMesReportRecord.objects.exists())

    def test_permission_denial_is_stored_without_raw_provider_data(self):
        reader = self.transport()
        reader._post.side_effect = PlanTransportError('permission_required')
        self.assertEqual(self.sync(reader)['failed'], 1)
        self.assertEqual(report_sync_blocker(self.order), 'permission_required')
        self.assertFalse(report_sync_ready(self.order))
        self.assertEqual(self.sync(self.transport(([], 0)))['saved'], 1)
        self.assertIsNone(report_sync_blocker(self.order))

    def test_exact_report_is_imported_before_proof(self):
        reader = self.transport(([self.report()], 1))
        self.assertEqual(self.sync(reader)['saved'], 1)
        row = ProductionMesReportRecord.objects.get()
        self.assertEqual((row.report_record_detail_id, row.report_record_id, row.report_qty), (71, 61, 8))
        self.assertEqual(row.raw_payload['reportBaseAmount']['amount'], '8.25')
        self.assertTrue(report_sync_ready(self.order))

    def test_order_approval_change_during_fetch_discards_rows_and_proof(self):
        reader = self.transport(([self.report()], 1))
        post = reader._post.side_effect
        def changed(*args):
            PlanWorkOrder.objects.filter(pk=self.order.pk).update(version=2)
            return next(post)
        reader._post.side_effect = changed
        self.assertEqual(self.sync(reader)['stale'], 1)
        self.assertFalse(report_sync_ready(self.order))
        self.assertFalse(ProductionMesReportRecord.objects.exists())

    def test_current_other_machine_or_already_closed_orders_are_not_read(self):
        self.make_order(2, day=DAY)
        self.make_order(3, machine_name='850T-16')
        closed = self.make_order(4)
        PlanOrderObservation.objects.create(order=closed, order_version=1, payload={'order_status': 5})
        reader = self.transport(([], 0))
        self.assertEqual(self.sync(reader)['selected'], 1)
        self.assertEqual(reader._post.call_count, 1)

    @override_settings(MES_TASK_ACTIONS_ENABLED=False)
    def test_disabled_write_boundary_prevents_extra_reads(self):
        fake = Mock()
        self.assertEqual(sync_due_order_reports(now=NOW, transport_factory=fake), {'state': 'disabled'})
        fake.assert_not_called()

    def test_read_budget_exhausted_before_first_request(self):
        reader = self.transport()
        with self.assertRaises(PlanTransportError) as raised:
            reader.read_order_reports(self.order, deadline=monotonic() - 1)
        self.assertEqual(raised.exception.code, 'report_sync_budget_exhausted')
        reader._post.assert_not_called()

    def test_cron_imports_then_records_proof_before_shift(self):
        from .management.commands.sync_mes_progress_reports import Command

        calls = []
        def prove(**_):
            self.assertTrue(ProductionMesReportRecord.objects.filter(report_record_detail_id=71).exists())
            calls.append('proof')
            return {'saved': 1}
        with patch('production.management.commands.sync_mes_progress_reports.fetch_all_progress_reports',
                   return_value=[self.report()]), \
                patch('production.plan_lifecycle_tracking.sync_daily_tracking'), \
                patch('production.plan_lifecycle_report_sync.sync_due_order_reports', side_effect=prove), \
                patch('production.plan_lifecycle.run_automatic_shift', side_effect=lambda: calls.append('shift')), \
                patch.dict('sys.modules', {'lgent.continuous': SimpleNamespace(run=lambda *a, **kw: {})}):
            command = Command(stdout=StringIO(), stderr=StringIO())
            command.handle(mode='auto', initial_hours=24, incremental_minutes=5, dry_run=False)
        self.assertEqual(calls, ['proof', 'shift'])

    def test_late_report_requires_exact_finalized_task_or_closed_order(self):
        self.sync(self.transport(([self.report()], 1)))
        row = ProductionMesReportRecord.objects.get()
        ProductionMesReportRecord.objects.filter(pk=row.pk).update(created_at=NOW - timedelta(minutes=1))
        action = PlanOrderAction.objects.create(order=self.order, business_date=DAY, kind='finish',
            state='confirmed', dedupe_key=uuid4().hex, reason='synthetic',
            evidence={'confirmed_at': NOW.isoformat(), 'after': {'task_id': '51', 'task_status': 4}})
        self.assertEqual(late_report_order_ids([self.order]), set())
        ProductionMesReportRecord.objects.filter(pk=row.pk).update(created_at=NOW + timedelta(minutes=1))
        self.assertEqual(late_report_order_ids([self.order]), {self.order.pk})
        action.evidence['after']['task_id'] = '52'
        action.save(update_fields=['evidence'])
        self.assertEqual(late_report_order_ids([self.order]), set())
        action.kind = 'close'
        action.save(update_fields=['kind'])
        self.assertEqual(late_report_order_ids([self.order]), {self.order.pk})
        ProductionMesReportRecord.objects.filter(pk=row.pk).update(raw_payload=self.report(workOrderId=99999,
            reportBaseAmount={'amount': 8}))
        self.assertEqual(late_report_order_ids([self.order]), set())
