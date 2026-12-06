"""Synthetic daily lifecycle actions with real committed WJ reservations."""
from copy import deepcopy
from datetime import date, datetime, timedelta
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.test import SimpleTestCase, TransactionTestCase, override_settings

from .models import PlanMesRequest, PlanOrderAction, PlanWorkOrder, PlanWorkflowLock, ProductionPlan
from .plan_lifecycle import (business_date, desired_intent, execute_order_action, recheck_action,
                             run_automatic_shift, shift_key, shift_step)
from .plan_workflow import (WorkflowConflict, approve_materials, lock_type, prepare, preview,
                            replace_uploaded_plans, retire, snapshot)
from .plan_workflow_transport import PlanTransportError
from .test_plan_workflow import approval_data, new_plan, seed_catalog


DAY = date(2026, 10, 8)
NOW = datetime(2026, 10, 8, 8, 1, tzinfo=ZoneInfo('Asia/Shanghai'))
MACHINE = '850T-17'


class LifecycleBusinessDateTests(SimpleTestCase):
    def test_shanghai_business_day_changes_exactly_at_eight(self):
        for timestamp, expected in (
            ('2026-10-07T23:59:59+00:00', date(2026, 10, 7)),
            ('2026-10-08T00:00:00+00:00', date(2026, 10, 8)),
            ('2026-10-09T07:59:59+08:00', date(2026, 10, 8)),
            ('2026-10-09T08:00:00+08:00', date(2026, 10, 9)),
        ):
            with self.subTest(timestamp=timestamp):
                self.assertEqual(business_date(datetime.fromisoformat(timestamp)), expected)


@override_settings(MES_PLAN_WRITES_ENABLED=True, MES_TASK_ACTIONS_ENABLED=True,
                   MES_DAILY_ORDER_MACHINES=[MACHINE], MES_SHIFT_AUTOMATION_ENABLED=False)
class DailyLifecycleTests(TransactionTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='synthetic-lifecycle', is_staff=True, is_superuser=True)
        for kind in ('injection', 'machining'):
            PlanWorkflowLock.objects.get_or_create(plan_type=kind)
        seed_catalog()
        clock = patch('production.plan_lifecycle.timezone.now', return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)
        network = patch('requests.sessions.Session.request', side_effect=AssertionError('Synthetic lifecycle only'))
        self.network = network.start()
        self.addCleanup(network.stop)
        self.addCleanup(self.network.assert_not_called)
        self.cores, self.orders, self.plans = {}, {}, {}
        self.calls, self.factory_calls = [], []
        self.before_read = None
        self.write_error = False

    def make_order(self, *, day=8, sequence=1, quantity=1000, machine=MACHINE, part='SYNTHETIC-PART'):
        plan = new_plan(day=day, sequence=sequence, quantity=float(quantity), machine=machine, part=part, actor=self.user)
        with transaction.atomic():
            lock_type('injection')
            approve_materials(plan, {**approval_data(plan), 'resource_code': machine}, self.user)
        selected = date(2026, 10, day)
        group = next(row for row in preview(selected, selected, 'injection') if str(plan.work_uid) in row['members'])
        result = prepare(selected, selected, 'injection', [group['key']], self.user)[0]
        request = PlanMesRequest.objects.select_related('work_order').get(uid=result['uid'])
        request.state, request.attempt = 'created', 1
        request.save(update_fields=['state', 'attempt'])
        order = request.work_order
        order.mes_id = str(17000000000000007 + len(self.orders))
        order.dispatch_state = 'confirmed'
        order.save(update_fields=['mes_id', 'dispatch_state'])
        self.orders[order.pk], self.plans[order.pk] = order, plan
        self.cores[order.pk] = {'order_status': 2, 'task_status': 1,
            'task_id': str(17000000000001000 + len(self.orders)), 'task_code': 'SYNTHETIC-TASK-' + str(order.pk),
            'planned_quantity': str(quantity), 'task_planned_quantity': str(quantity),
            'reported_quantity': '0', 'inbound_quantity': '0',
            'all_outputs_zero_report': True, 'schedule_matches': True}
        return order

    def factory(self, *, actor_id):
        self.assertEqual(actor_id, self.user.pk)
        self.assertFalse(connection.in_atomic_block)
        self.factory_calls.append(actor_id)
        owner = self
        class Transport:
            def read_core(self, order):
                owner.assertFalse(connection.in_atomic_block)
                owner.calls.append(('read_core', order.pk))
                callback, owner.before_read = owner.before_read, None
                if callback:
                    callback(order)
                return deepcopy(owner.cores[order.pk])

            def read_base(self, code, mes_id):
                owner.assertFalse(connection.in_atomic_block)
                order = next(row for row in owner.orders.values() if row.code == code)
                owner.assertEqual(order.mes_id, mes_id)
                owner.calls.append(('read_base', order.pk))
                return {'status': {'code': owner.cores[order.pk]['order_status']}}

            def write_action(self, kind, body, machine):
                owner.assertFalse(connection.in_atomic_block)
                if kind in ('start', 'finish'):
                    uid = next(uid for uid, core in owner.cores.items() if core['task_id'] == str(body['taskId']))
                else:
                    code = body['workOrderCodeList'][0] if kind == 'close' else body['workOrderUpdatePlanTimeList'][0]['code']
                    uid = next(uid for uid, order in owner.orders.items() if order.code == code)
                owner.assertEqual(machine, owner.orders[uid].approved_snapshot['machine_name'])
                reserved = PlanOrderAction.objects.get(order_id=uid, kind=kind, state='sending')
                owner.assertEqual(reserved.attempt, 1)
                owner.calls.append(('write', kind, uid, deepcopy(body)))
                if owner.write_error:
                    raise PlanTransportError('result_unverified')
                if kind in ('start', 'finish'):
                    owner.cores[uid]['task_status'] = 2 if kind == 'start' else 4
                elif kind == 'close':
                    owner.cores[uid]['order_status'] = 5
                else:
                    amount = body['workOrderUpdatePlanTimeList'][0]['plannedAmount']
                    owner.cores[uid].update(planned_quantity=amount, task_planned_quantity=amount)
        return Transport()

    def execute(self, order, kind='start', *, context=None, wanted=None):
        return execute_order_action(order, kind, self.user.pk, 'SYNTHETIC explicit lifecycle',
            context=context or {'date': DAY.isoformat(), 'mode': 'next'}, wanted=wanted,
            transport_factory=self.factory)

    def change_quantity(self, order, quantity):
        old = ProductionPlan.objects.get(work_uid=order.members[0])
        replacement = ProductionPlan(**{**{key: getattr(old, key) for key in snapshot(old)}, 'planned_quantity': float(quantity)})
        with transaction.atomic():
            replace_uploaded_plans([replacement], [old.plan_date], old.plan_type, self.user)
        self.plans[order.pk] = ProductionPlan.objects.get(work_uid=old.work_uid)
        return self.plans[order.pk]

    def writes(self):
        return [call for call in self.calls if call[0] == 'write']

    def test_default_automation_disabled_before_any_database_or_provider_access(self):
        with self.assertNumQueries(0), patch('production.plan_lifecycle.shift_step') as shift:
            self.assertEqual(run_automatic_shift(now=NOW), {'state': 'disabled'})
        shift.assert_not_called()
        self.assertEqual(self.calls, [])

    def test_empty_or_outside_pilot_blocks_before_transport_construction(self):
        order = self.make_order()
        for machines in ([], ['850T-1']):
            with self.subTest(machines=machines), override_settings(MES_DAILY_ORDER_MACHINES=machines):
                with self.assertRaises(WorkflowConflict):
                    self.execute(order)
        self.assertEqual(self.factory_calls, [])
        self.assertFalse(PlanOrderAction.objects.exists())

    def test_shift_finishes_all_then_closes_all_then_starts_only_first_current_sequence(self):
        previous = [self.make_order(day=7, sequence=sequence) for sequence in (1, 2)]
        for order, state in zip(previous, (2, 3)):
            self.cores[order.pk]['task_status'] = state
        first, later = self.make_order(sequence=1), self.make_order(sequence=2)
        results = []
        for _ in range(6):
            results.append(shift_step(DAY, 'injection', MACHINE, shift_key(DAY, 'injection', MACHINE),
                self.user.pk, 'SYNTHETIC shift', transport_factory=self.factory))
        writes = self.writes()
        self.assertEqual([call[1] for call in writes], ['finish', 'finish', 'close', 'close', 'start'])
        self.assertEqual({call[2] for call in writes[:2]}, {order.pk for order in previous})
        self.assertEqual({call[2] for call in writes[2:4]}, {order.pk for order in previous})
        self.assertEqual(writes[4][2], first.pk)
        self.assertEqual(self.cores[later.pk]['task_status'], 1)
        self.assertEqual(results[-1]['state'], 'complete')
        self.assertEqual(PlanOrderAction.objects.filter(kind='start').count(), 1)

    def test_later_sequence_cannot_start_while_earlier_task_is_active(self):
        earlier, later = self.make_order(sequence=1), self.make_order(sequence=2)
        self.cores[earlier.pk]['task_status'] = 2
        result = self.execute(later)
        self.assertEqual((result['state'], result['code']), ('blocked', 'earlier_sequence_running'))
        self.assertEqual(self.writes(), [])

    def test_shift_first_mode_does_not_allow_later_sequence(self):
        self.make_order(sequence=1)
        later = self.make_order(sequence=2)
        result = self.execute(later, context={'date': DAY.isoformat(), 'mode': 'shift', 'start_mode': 'first'})
        self.assertEqual((result['state'], result['code']), ('blocked', 'first_sequence_required'))
        self.assertEqual(self.writes(), [])

    def test_uncertain_action_blocks_fresh_calls_and_recheck_only_reads(self):
        order = self.make_order()
        self.write_error = True
        result = self.execute(order)
        self.assertEqual(result['state'], 'uncertain')
        action = PlanOrderAction.objects.get(pk=result['action_uid'])
        self.assertEqual(action.attempt, 1)
        before = list(self.calls)
        with self.assertRaises(WorkflowConflict):
            self.execute(order)
        self.assertEqual(self.calls, before)
        self.cores[order.pk]['task_status'] = 2
        with override_settings(MES_PLAN_WRITES_ENABLED=False, MES_DAILY_ORDER_MACHINES=[]):
            confirmed = recheck_action(action, self.user.pk, transport_factory=self.factory)
        self.assertEqual(confirmed['state'], 'confirmed')
        self.assertEqual(self.calls[len(before):], [('read_core', order.pk)])
        self.assertEqual(len(self.writes()), 1)

    def test_confirmed_action_is_idempotent_without_more_provider_reads(self):
        order = self.make_order()
        self.assertEqual(self.execute(order)['state'], 'confirmed')
        before = list(self.calls)
        self.assertEqual(self.execute(order)['state'], 'confirmed')
        self.assertEqual(self.calls, before)
        self.assertEqual(len(self.writes()), 1)

    def test_quantity_update_preserves_blank_lot_and_advances_order_only_after_readback(self):
        order = self.make_order()
        self.assertIsNone(self.plans[order.pk].lot_no)
        current = self.change_quantity(order, 1500)
        wanted = desired_intent(order)
        self.assertEqual(wanted['versions'], {str(current.work_uid): current.work_version})
        result = self.execute(order, 'update_quantity', wanted=wanted)
        self.assertEqual(result['state'], 'confirmed')
        order.refresh_from_db()
        self.assertEqual(order.version, 2)
        self.assertEqual(order.approved_snapshot['quantity'], '1500.0')
        self.assertEqual([call[1] for call in self.writes()], ['update_quantity'])

    def test_plan_changes_during_quantity_preflight_block_before_write(self):
        order = self.make_order()
        self.change_quantity(order, 1500)
        wanted = desired_intent(order)
        self.before_read = lambda selected: self.change_quantity(selected, 1800)
        result = self.execute(order, 'update_quantity', wanted=wanted)
        self.assertEqual((result['state'], result['code']), ('blocked', 'plan_changed'))
        self.assertEqual(self.writes(), [])
        order.refresh_from_db()
        self.assertEqual(order.version, 1)

    def test_stale_wanted_plan_version_is_rejected_before_provider_reads(self):
        order = self.make_order()
        self.change_quantity(order, 1500)
        wanted = desired_intent(order)
        self.change_quantity(order, 1800)
        with self.assertRaises(WorkflowConflict):
            self.execute(order, 'update_quantity', wanted=wanted)
        self.assertEqual(self.calls, [])

    def test_quantity_cannot_be_lower_than_reported_or_inbound(self):
        order = self.make_order()
        self.change_quantity(order, 500)
        self.cores[order.pk].update(reported_quantity='600', inbound_quantity='550', all_outputs_zero_report=False)
        result = self.execute(order, 'update_quantity', wanted=desired_intent(order))
        self.assertEqual((result['state'], result['code']), ('blocked', 'below_produced_or_inbound'))
        self.assertEqual(self.writes(), [])

    def test_removed_order_with_reports_is_blocked_and_never_closed(self):
        order = self.make_order()
        with transaction.atomic():
            lock_type('injection')
            retire(self.plans[order.pk], self.user)
            self.plans[order.pk].delete()
        self.cores[order.pk].update(reported_quantity='10', all_outputs_zero_report=False)
        result = self.execute(order, 'close', context={'date': DAY.isoformat(), 'mode': 'removed'})
        self.assertEqual((result['state'], result['code']), ('blocked', 'reported_removed_order'))
        self.assertEqual(self.writes(), [])

    def test_unchanged_blank_lot_plan_is_not_a_removed_order(self):
        order = self.make_order()
        self.assertIsNone(self.plans[order.pk].lot_no)
        with self.assertRaises(WorkflowConflict):
            self.execute(order, 'close', context={'date': DAY.isoformat(), 'mode': 'removed'})
        self.assertEqual(self.calls, [])

    def test_future_business_date_cannot_trigger_actions_or_shift(self):
        future = self.make_order(day=9)
        with self.assertRaises(WorkflowConflict):
            self.execute(future)
        with self.assertRaises(WorkflowConflict):
            shift_step(DAY + timedelta(days=1), 'injection', MACHINE,
                shift_key(DAY + timedelta(days=1), 'injection', MACHINE), self.user.pk,
                'SYNTHETIC future', transport_factory=self.factory)
        self.assertEqual(self.calls, [])

    def test_enclosing_transaction_is_rejected_before_provider_access(self):
        order = self.make_order()
        with transaction.atomic(), self.assertRaises(WorkflowConflict):
            self.execute(order)
        self.assertEqual(self.factory_calls, [])

    def test_failed_preflight_with_no_attempt_recheck_does_not_call_provider(self):
        order = self.make_order()
        self.cores[order.pk]['schedule_matches'] = False
        result = self.execute(order)
        self.assertEqual(result['state'], 'blocked')
        action = PlanOrderAction.objects.get(pk=result['action_uid'])
        self.assertEqual(action.attempt, 0)
        factory = Mock(side_effect=AssertionError('No write was attempted'))
        result = recheck_action(action, self.user.pk, transport_factory=factory)
        self.assertEqual((result['state'], result['code']), ('blocked', 'no_write_attempted'))
        factory.assert_not_called()
