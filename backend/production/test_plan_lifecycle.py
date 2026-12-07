"""Synthetic daily lifecycle actions with real committed WJ reservations."""
from copy import deepcopy
from datetime import date, datetime, timedelta
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.test import SimpleTestCase, TransactionTestCase, override_settings

from .models import PlanMesRequest, PlanOrderAction, PlanWorkOrder, PlanWorkflowLock, ProductionPlan
from .plan_lifecycle import (approve_finish, business_date, finish_approval_key, desired_intent, execute_order_action, recheck_action,
                             run_automatic_shift, shift_key, shift_step)
from .plan_lifecycle_changes import approve_removed, removed_approval_key, removed_step
from .plan_workflow import (WorkflowConflict, approve_materials, lock_type, prepare, preview,
                            replace_uploaded_plans, retire, snapshot, _record)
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
        self.read_error = None
        self.read_error_after_write = False
        self.extra_task_states = {}
        self.close_read_error = None
        self.fail_kinds = {}
        self.unverified_resume = False
        ready = patch('production.plan_lifecycle_report_sync.report_sync_blocker', return_value=None)
        self.report_ready = ready.start()
        self.addCleanup(ready.stop)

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
        order.dispatch_evidence = {key: self.cores[order.pk][key] for key in ('task_id', 'task_code')}
        order.save(update_fields=['dispatch_evidence'])
        return order

    def factory(self, *, actor_id):
        self.assertEqual(actor_id, self.user.pk)
        self.assertFalse(connection.in_atomic_block)
        self.factory_calls.append(actor_id)
        owner = self
        class Transport:
            def read_core(self, order, *, quantity_readback=None):
                owner.assertFalse(connection.in_atomic_block)
                owner.calls.append(('read_core', order.pk))
                if owner.read_error and (not owner.read_error_after_write or owner.writes()):
                    raise PlanTransportError(owner.read_error)
                callback, owner.before_read = owner.before_read, None
                if callback:
                    callback(order)
                return deepcopy(owner.cores[order.pk])

            def read_base(self, code, mes_id):
                owner.assertFalse(connection.in_atomic_block)
                order = next(row for row in owner.orders.values() if row.code == code)
                owner.assertEqual(order.mes_id, mes_id)
                owner.calls.append(('read_base', order.pk))
                return {'status': {'code': owner.cores[order.pk]['order_status']},
                    'plannedStartTime': int(datetime.fromisoformat(order.approved_snapshot['planned_start']).timestamp() * 1000),
                    'plannedFinishTime': int(datetime.fromisoformat(order.approved_snapshot['planned_end']).timestamp() * 1000)}

            def read_close_state(self, order):
                owner.assertFalse(connection.in_atomic_block)
                owner.calls.append(('read_close_state', order.pk))
                if owner.close_read_error:
                    raise PlanTransportError(owner.close_read_error)
                states = [owner.cores[order.pk]['task_status'], *owner.extra_task_states.get(order.pk, [])]
                pending = states.count(1)
                unfinished = sum(state in (2, 3) for state in states)
                return {'all_tasks_final': all(state in (4, 5) for state in states),
                    'task_count': len(states), 'pending_task_count': pending,
                    'unfinished_task_count': unfinished,
                    'warnings': (["waiting_tasks_block_close"] if pending else [])
                        + (["unfinished_tasks_block_close"] if unfinished else [])}

            def read_finalize_tasks(self, order):
                return [{'task_status': core['task_status'], 'task_id': core['task_id'],
                         'task_code': core['task_code'], 'part_no': order.approved_snapshot['part_no']}
                        for core in [owner.cores[order.pk]]] + [
                    {'task_status': value, 'task_id': f'{owner.cores[order.pk]["task_id"]}{index}',
                     'task_code': 'SYNTHETIC-SIBLING', 'part_no': order.approved_snapshot['part_no']}
                    for index, value in enumerate(owner.extra_task_states.get(order.pk, []), 1)]

            def read_finalize_task(self, order, target, *, verify_report=True):
                actual = next(row for row in self.read_finalize_tasks(order) if row['task_id'] == target['task_id'])
                return {**actual, 'reported_quantity': owner.cores[order.pk]['reported_quantity']}

            def write_action(self, kind, body, machine):
                owner.assertFalse(connection.in_atomic_block)
                if kind in ('start', 'finish', 'force_finish', 'resume', 'cancel'):
                    uid = next(uid for uid, core in owner.cores.items() if str(body['taskId']).startswith(core['task_id']))
                else:
                    code = body['workOrderCodeList'][0] if kind == 'close' else body['workOrderUpdatePlanTimeList'][0]['code']
                    uid = next(uid for uid, order in owner.orders.items() if order.code == code)
                owner.assertEqual(machine, owner.orders[uid].approved_snapshot['machine_name'])
                reserved = PlanOrderAction.objects.get(order_id=uid, kind=kind, state='sending')
                owner.assertEqual(reserved.attempt, 1)
                owner.calls.append(('write', kind, uid, deepcopy(body)))
                failure = owner.fail_kinds.get(kind)
                if failure:
                    raise failure
                if owner.write_error:
                    raise PlanTransportError(owner.write_error if isinstance(owner.write_error, str) else 'result_unverified')
                if kind in ('start', 'finish', 'force_finish', 'resume', 'cancel'):
                    state = {'start': 2, 'finish': 4, 'force_finish': 4, 'resume': 2, 'cancel': 5}[kind]
                    if kind == 'resume' and owner.unverified_resume:
                        return
                    primary = owner.cores[uid]['task_id']
                    if str(body['taskId']) == primary:
                        owner.cores[uid]['task_status'] = state
                    else:
                        owner.extra_task_states[uid][int(str(body['taskId'])[len(primary):]) - 1] = state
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

    def automatic_plans(self, count=3):
        machines = [f'850T-{number}' for number in range(1, count + 1)]
        for machine in machines:
            new_plan(machine=machine, actor=self.user)
        return machines

    def test_enabled_automation_runs_only_during_shanghai_eight_oclock_hour(self):
        with override_settings(MES_SHIFT_AUTOMATION_ENABLED=True, MES_SHIFT_AUTOMATION_ACTOR_ID=self.user.pk), \
                patch('production.plan_lifecycle.shift_step') as step, \
                patch('production.plan_lifecycle.shift_key') as key:
            for now in (NOW.replace(hour=7, minute=59), NOW.replace(hour=9, minute=0)):
                with self.subTest(now=now):
                    self.assertEqual(run_automatic_shift(now=now), {'state': 'not_due'})
        step.assert_not_called()
        key.assert_not_called()

    def test_next_five_minute_tick_rotates_past_blocked_first_three_machines(self):
        machines = self.automatic_plans(7)
        with override_settings(MES_SHIFT_AUTOMATION_ENABLED=True, MES_SHIFT_AUTOMATION_ACTOR_ID=self.user.pk,
                               MES_DAILY_ORDER_MACHINES=machines), \
                patch('production.plan_lifecycle.shift_step',
                      return_value={'state': 'blocked', 'code': 'permission_required', 'more': False}) as step, \
                patch('production.plan_lifecycle.shift_key', return_value='SYNTHETIC-key') as key:
            for minute, expected in ((0, machines[:3]), (5, machines[3:6]), (10, [machines[6], *machines[:2]])):
                with self.subTest(minute=minute):
                    step.reset_mock()
                    key.reset_mock()
                    result = run_automatic_shift(now=NOW.replace(minute=minute))
                    self.assertEqual([call.args[2] for call in step.call_args_list], expected)
                    self.assertEqual(key.call_count, 3)
                    self.assertEqual(len(result['results']), 3)

    def test_automatic_round_robin_refreshes_keys_after_confirmation_and_stops_at_twelve_steps(self):
        machines = self.automatic_plans()
        keys = [f'SYNTHETIC-key-{number}' for number in range(12)]
        with override_settings(MES_SHIFT_AUTOMATION_ENABLED=True, MES_SHIFT_AUTOMATION_ACTOR_ID=self.user.pk,
                               MES_DAILY_ORDER_MACHINES=machines), \
                patch('production.plan_lifecycle.shift_step', return_value={'state': 'confirmed', 'more': True}) as step, \
                patch('production.plan_lifecycle.shift_key', side_effect=keys) as key, \
                patch('production.plan_lifecycle.monotonic', return_value=0):
            result = run_automatic_shift(now=NOW.replace(minute=0))
        self.assertEqual([call.args[2] for call in step.call_args_list], machines * 4)
        self.assertEqual([call.args[3] for call in step.call_args_list], keys)
        self.assertTrue(all(call.args[0] == DAY and call.args[4] == self.user.pk for call in step.call_args_list))
        self.assertEqual((key.call_count, step.call_count, len(result['results'])), (12, 12, 12))

    def test_automatic_blocked_and_uncertain_machines_stop_while_confirmed_machine_continues(self):
        machines = self.automatic_plans()
        outcomes = [
            {'state': 'blocked', 'code': 'permission_required', 'more': True},
            {'state': 'uncertain', 'code': 'permission_required', 'more': True},
            {'state': 'confirmed', 'more': True},
            {'state': 'complete', 'more': False},
        ]
        with override_settings(MES_SHIFT_AUTOMATION_ENABLED=True, MES_SHIFT_AUTOMATION_ACTOR_ID=self.user.pk,
                               MES_DAILY_ORDER_MACHINES=machines), \
                patch('production.plan_lifecycle.shift_step', side_effect=outcomes) as step, \
                patch('production.plan_lifecycle.shift_key', side_effect=['key1', 'key2', 'key3', 'key4']) as key:
            result = run_automatic_shift(now=NOW.replace(minute=0))
        self.assertEqual([call.args[2] for call in step.call_args_list], [*machines, machines[2]])
        self.assertEqual(key.call_count, 4)
        self.assertEqual(result['results'], outcomes)

    def test_automatic_permission_exception_does_not_stop_other_machines_or_retry_itself(self):
        machines = self.automatic_plans()
        with override_settings(MES_SHIFT_AUTOMATION_ENABLED=True, MES_SHIFT_AUTOMATION_ACTOR_ID=self.user.pk,
                               MES_DAILY_ORDER_MACHINES=machines), \
                patch('production.plan_lifecycle.shift_step', side_effect=[PlanTransportError('permission_required'),
                      WorkflowConflict('plan_changed'), {'state': 'confirmed', 'more': False}]) as step, \
                patch('production.plan_lifecycle.shift_key', return_value='SYNTHETIC-key'):
            result = run_automatic_shift(now=NOW.replace(minute=0))
        self.assertEqual([call.args[2] for call in step.call_args_list], machines)
        self.assertEqual([(row['state'], row.get('code')) for row in result['results']],
                         [('blocked', 'permission_required'), ('blocked', 'automatic_shift_review_required'),
                          ('confirmed', None)])

    def test_automatic_stops_before_next_step_at_sixty_second_budget(self):
        machines = self.automatic_plans()
        with override_settings(MES_SHIFT_AUTOMATION_ENABLED=True, MES_SHIFT_AUTOMATION_ACTOR_ID=self.user.pk,
                               MES_DAILY_ORDER_MACHINES=machines), \
                patch('production.plan_lifecycle.shift_step', return_value={'state': 'confirmed', 'more': True}) as step, \
                patch('production.plan_lifecycle.shift_key', return_value='SYNTHETIC-key') as key, \
                patch('production.plan_lifecycle.monotonic', side_effect=[0, 0, 59.9, 60]):
            result = run_automatic_shift(now=NOW.replace(minute=0))
        self.assertEqual([call.args[2] for call in step.call_args_list], machines[:2])
        self.assertEqual((key.call_count, len(result['results'])), (2, 2))

    def test_empty_or_outside_pilot_blocks_before_transport_construction(self):
        order = self.make_order()
        for machines in ([], ['850T-1']):
            with self.subTest(machines=machines), override_settings(MES_DAILY_ORDER_MACHINES=machines):
                with self.assertRaises(WorkflowConflict):
                    self.execute(order)
        self.assertEqual(self.factory_calls, [])
        self.assertFalse(PlanOrderAction.objects.exists())

    def test_shift_completes_each_prior_order_then_starts_only_first_current_sequence(self):
        previous = [self.make_order(day=7, sequence=sequence) for sequence in (1, 2)]
        for order in previous:
            self.cores[order.pk]['task_status'] = 2
        first, later = self.make_order(sequence=1), self.make_order(sequence=2)
        results = []
        for _ in range(6):
            results.append(shift_step(DAY, 'injection', MACHINE, shift_key(DAY, 'injection', MACHINE),
                self.user.pk, 'SYNTHETIC shift', transport_factory=self.factory))
        writes = self.writes()
        self.assertEqual([call[1] for call in writes], ['finish', 'close', 'finish', 'close', 'start'])
        self.assertEqual([call[2] for call in writes[:4]], [previous[0].pk] * 2 + [previous[1].pk] * 2)
        self.assertEqual(writes[4][2], first.pk)
        self.assertEqual(self.cores[later.pk]['task_status'], 1)
        self.assertEqual(results[-1]['state'], 'complete')
        self.assertEqual(PlanOrderAction.objects.filter(kind='start').count(), 1)

    def shift(self):
        return shift_step(DAY, 'injection', MACHINE, shift_key(DAY, 'injection', MACHINE),
            self.user.pk, 'SYNTHETIC shift', transport_factory=self.factory)

    def test_backlog_finalizes_oldest_task_first_with_all_five_states(self):
        oldest = self.make_order(day=5)
        paused = self.make_order(day=6)
        finished = self.make_order(day=7, sequence=1)
        cancelled = self.make_order(day=7, sequence=2)
        self.cores[paused.pk]['task_status'] = 3
        self.cores[finished.pk]['task_status'] = 4
        self.cores[cancelled.pk]['task_status'] = 5
        today = self.make_order()
        for _ in range(8):
            self.assertEqual(self.shift()['state'], 'confirmed')
        self.assertEqual([(row[1], row[2]) for row in self.writes()], [
            ('cancel', oldest.pk), ('close', oldest.pk), ('resume', paused.pk), ('finish', paused.pk),
            ('close', paused.pk), ('close', finished.pk),
            ('close', cancelled.pk), ('start', today.pk)])

    def test_unconfirmed_resume_stops_machine_without_finish_or_replay(self):
        order = self.make_order(day=7)
        self.cores[order.pk]['task_status'] = 3
        self.unverified_resume = True
        self.make_order()
        self.assertEqual(self.shift()['state'], 'uncertain')
        self.assertEqual(self.shift()['state'], 'uncertain')
        self.assertEqual([row[1] for row in self.writes()], ['resume'])

    def test_report_sync_pending_blocks_task_write(self):
        self.make_order(day=7)
        self.report_ready.return_value = 'report_sync_pending'
        result = self.shift()
        self.assertEqual((result['state'], result['code']), ('blocked', 'report_sync_pending'))
        self.assertFalse(self.writes())

    def test_zero_report_only_force_finish_follows_exact_material_rejection(self):
        for day, enabled in ((6, True), (7, False)):
            with self.subTest(enabled=enabled), override_settings(MES_ZERO_REPORT_FORCE_FINISH=enabled):
                order = self.make_order(day=day)
                self.cores[order.pk]['task_status'] = 2
                self.fail_kinds['finish'] = PlanTransportError('material_input_required')
                start = len(self.writes())
                result = self.shift()
                new = self.writes()[start:]
                if enabled:
                    self.assertEqual((result['state'], result['code']), ('confirmed', 'zero_report_force_finished'))
                    self.assertEqual([row[1] for row in new], ['finish', 'force_finish'])
                    self.assertIs(new[1][3]['forceFinish'], True)
                    self.assertEqual(self.shift()['state'], 'confirmed')
                else:
                    self.assertEqual(result['state'], 'rejected')
                    self.assertEqual([row[1] for row in new], ['finish'])
                    self.assertEqual(self.shift()['state'], 'rejected')
                    self.assertEqual(len(self.writes()), start + 1)

    def test_positive_report_requires_approved_exact_source_and_cannot_replay_force(self):
        order = self.make_order(day=7)
        self.cores[order.pk].update(task_status=2, reported_quantity='25')
        self.fail_kinds['finish'] = PlanTransportError('material_input_required')
        result = self.shift()
        self.assertEqual(result['code'], 'material_input_review_required')
        self.assertEqual([row[1] for row in self.writes()], ['finish'])
        action = PlanOrderAction.objects.get(pk=result['action_uid'])
        def approve(key):
            return approve_finish(action, order.pk, DAY, key, self.user.pk, 'SYNTHETIC review',
                                  transport_factory=self.factory)
        with self.assertRaises(WorkflowConflict):
            approve('invalid')
        key = finish_approval_key(action)
        self.assertEqual(approve(key)['code'], 'approved_force_finished')
        self.assertEqual([row[1] for row in self.writes()], ['finish', 'force_finish'])
        with self.assertRaises(WorkflowConflict):
            approve(key)
        self.assertEqual(len(self.writes()), 2)

    def test_weak_confirmation_and_unknown_report_never_auto_force(self):
        for day, error in ((6, 'mes_confirmation_required'), (7, 'material_input_required')):
            with self.subTest(error=error):
                order = self.make_order(day=day)
                self.cores[order.pk].update(task_status=2, reported_quantity=None)
                self.fail_kinds['finish'] = PlanTransportError(error)
                self.assertEqual(self.shift()['code'], error)
                self.cores[order.pk]['task_status'] = 4
                self.assertEqual(self.shift()['state'], 'confirmed')
        self.assertEqual([row[1] for row in self.writes()], ['finish', 'close', 'finish', 'close'])

    def test_close_rejection_keeps_reason_but_does_not_block_today_start(self):
        order = self.make_order(day=7)
        self.cores[order.pk]['task_status'] = 4
        today = self.make_order()
        exception = PlanTransportError('close_rejected')
        exception.failed_reason = 'synthetic provider reason'
        self.fail_kinds['close'] = exception
        response = self.shift()
        self.assertEqual((response['state'], response['code'], response['more']), ('rejected', 'close_rejected', True))
        action = PlanOrderAction.objects.get(pk=response['action_uid'])
        self.assertEqual(action.evidence['failed_reason'], exception.failed_reason)
        response = self.shift()
        self.assertEqual(response['state'], 'confirmed')
        self.assertIn('previous_close_failed', response['warnings'])
        self.assertEqual([(row[1], row[2]) for row in self.writes()], [('close', order.pk), ('start', today.pk)])

    def test_previous_running_or_paused_task_blocks_manual_start(self):
        prior, today = self.make_order(day=7), self.make_order()
        for state in (2, 3):
            self.cores[prior.pk]['task_status'] = state
            self.assertEqual(self.execute(today)['code'], 'previous_task_active')
        self.assertFalse(self.writes())

    @override_settings(MES_SHIFT_AUTO_START=False)
    def test_auto_start_off_leaves_today_waiting_and_manual_start_available(self):
        today = self.make_order()
        self.assertEqual(self.shift()['code'], 'auto_start_disabled')
        self.assertFalse(self.writes())
        self.assertEqual(self.execute(today)['state'], 'confirmed')

    def test_later_sequence_cannot_start_while_earlier_task_is_active(self):
        earlier, later = self.make_order(sequence=1), self.make_order(sequence=2)
        self.cores[earlier.pk]['task_status'] = 2
        result = self.execute(later)
        self.assertEqual((result['state'], result['code']), ('blocked', 'earlier_sequence_running'))
        self.assertEqual(self.writes(), [])

    def test_shift_close_checks_all_tasks_even_when_main_task_is_finished(self):
        order = self.make_order(day=7)
        self.cores[order.pk]['task_status'] = 4
        self.make_order()
        context = {'date': DAY.isoformat(), 'mode': 'shift'}
        for state, code in ((1, 'waiting_tasks_block_close'),
                            (2, 'unfinished_tasks_block_close'), (3, 'unfinished_tasks_block_close')):
            with self.subTest(extra_task_status=state):
                self.extra_task_states[order.pk] = [state]
                result = self.execute(order, 'close', context=context)
                self.assertEqual((result['state'], result['code']), ('blocked', code))
                self.assertEqual(PlanOrderAction.objects.get(pk=result['action_uid']).attempt, 0)
                self.assertEqual(self.cores[order.pk]['order_status'], 2)
                self.assertEqual(self.writes(), [])
        self.assertEqual(self.calls.count(('read_close_state', order.pk)), 3)

    def test_all_finished_or_cancelled_tasks_allow_exactly_one_close(self):
        order = self.make_order(day=7)
        self.cores[order.pk]['task_status'] = 5
        self.extra_task_states[order.pk] = [4, 5, 4]
        context = {'date': DAY.isoformat(), 'mode': 'shift'}
        result = self.execute(order, 'close', context=context)
        self.assertEqual(result['state'], 'confirmed')
        self.assertEqual([call[1] for call in self.writes()], ['close'])
        self.assertLess(self.calls.index(('read_close_state', order.pk)),
                        self.calls.index(self.writes()[0]))
        before = list(self.calls)
        self.assertEqual(self.execute(order, 'close', context=context)['state'], 'confirmed')
        self.assertEqual(self.calls, before)

    def test_unavailable_all_task_proof_blocks_close_without_attempt(self):
        order = self.make_order(day=7)
        self.cores[order.pk]['task_status'] = 4
        self.close_read_error = 'task_closure_unverified'
        result = self.execute(order, 'close', context={'date': DAY.isoformat(), 'mode': 'shift'})
        self.assertEqual((result['state'], result['code']), ('blocked', 'task_closure_unverified'))
        self.assertEqual(PlanOrderAction.objects.get(pk=result['action_uid']).attempt, 0)
        self.assertEqual(self.writes(), [])

    def test_finished_or_cancelled_finish_is_already_observed_without_write(self):
        for state in (4, 5):
            with self.subTest(state=state):
                order = self.make_order(day=7, sequence=state)
                self.cores[order.pk]['task_status'] = state
                before = len(self.calls)
                result = self.execute(order, 'finish', context={'date': DAY.isoformat(), 'mode': 'shift'})
                self.assertEqual((result['state'], result['code']), ('confirmed', 'already_observed'))
                self.assertIsNone(result['action_uid'])
                self.assertEqual(self.calls[before:], [])
                self.assertEqual(self.writes(), [])

    def test_shift_cancels_waiting_sibling_before_closing_finished_primary(self):
        order = self.make_order(day=7)
        self.cores[order.pk]['task_status'] = 4
        self.extra_task_states[order.pk] = [1]
        today = self.make_order()
        self.assertEqual(self.shift()['code'], 'cancelled')
        self.assertEqual(self.cores[today.pk]['task_status'], 1)
        self.assertEqual(self.shift()['state'], 'confirmed')
        self.assertEqual([row[1] for row in self.writes()], ['cancel', 'close'])

    def test_shift_first_mode_does_not_allow_later_sequence(self):
        self.make_order(sequence=0)
        later = self.make_order(sequence=1)
        result = self.execute(later, context={'date': DAY.isoformat(), 'mode': 'shift', 'start_mode': 'first'})
        self.assertEqual((result['state'], result['code']), ('blocked', 'first_sequence_required'))
        self.assertEqual(self.writes(), [])

    def test_automatic_shift_starts_sequence_zero_before_one(self):
        later = self.make_order(sequence=1)
        first = self.make_order(sequence=0)
        def synthetic_step(*args, **kwargs):
            return shift_step(*args, **kwargs, transport_factory=self.factory)
        with override_settings(MES_SHIFT_AUTOMATION_ENABLED=True, MES_SHIFT_AUTOMATION_ACTOR_ID=self.user.pk), \
                patch('production.plan_lifecycle.shift_step', side_effect=synthetic_step):
            result = run_automatic_shift(now=NOW)
        self.assertEqual(result['state'], 'processed')
        self.assertEqual(result['results'][0]['state'], 'confirmed')
        self.assertEqual(self.cores[first.pk]['task_status'], 2)
        self.assertEqual(self.cores[later.pk]['task_status'], 1)
        self.assertEqual(list(PlanOrderAction.objects.filter(kind='start').values_list('order_id', flat=True)), [first.pk])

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

    def test_permission_denied_preflight_blocks_before_any_write(self):
        order = self.make_order()
        self.read_error = 'permission_required'
        result = self.execute(order)
        self.assertEqual((result['state'], result['code']), ('blocked', 'permission_required'))
        action = PlanOrderAction.objects.get(pk=result['action_uid'])
        self.assertEqual(action.attempt, 0)
        self.assertEqual(self.calls, [('read_core', order.pk)])
        self.assertEqual(self.writes(), [])

    def test_permission_denied_write_is_rejected_once_without_readback_or_replay(self):
        order = self.make_order()
        self.write_error = 'permission_required'
        result = self.execute(order)
        self.assertEqual((result['state'], result['code']), ('rejected', 'permission_required'))
        action = PlanOrderAction.objects.get(pk=result['action_uid'])
        self.assertEqual(action.attempt, 1)
        self.assertEqual(len(self.writes()), 1)
        self.assertEqual([call[0] for call in self.calls], ['read_core', 'write'])
        before = list(self.calls)
        with self.assertRaises(WorkflowConflict):
            self.execute(order)
        self.assertEqual(recheck_action(action, self.user.pk, transport_factory=self.factory)['code'], 'permission_required')
        self.assertEqual(self.calls, before)

    def test_readback_permission_denial_remains_uncertain_and_recheck_preserves_reason(self):
        order = self.make_order()
        self.read_error, self.read_error_after_write = 'permission_required', True
        result = self.execute(order)
        self.assertEqual((result['state'], result['code']), ('uncertain', 'permission_required'))
        action = PlanOrderAction.objects.get(pk=result['action_uid'])
        before = list(self.calls)
        with self.assertRaises(WorkflowConflict):
            self.execute(order)
        self.assertEqual(self.calls, before)
        with override_settings(MES_PLAN_WRITES_ENABLED=False, MES_DAILY_ORDER_MACHINES=[]):
            result = recheck_action(action, self.user.pk, transport_factory=self.factory)
        self.assertEqual((result['state'], result['code']), ('uncertain', 'permission_required'))
        self.assertEqual(self.calls[len(before):], [('read_core', order.pk)])
        action.refresh_from_db()
        self.assertEqual((action.attempt, action.evidence['code']), (1, 'permission_required'))
        self.assertEqual(len(self.writes()), 1)

    def test_manual_start_pins_all_current_plans_until_after_prerequisite_reads(self):
        earlier, selected = self.make_order(sequence=1), self.make_order(sequence=2)
        self.cores[earlier.pk]['order_status'] = 5
        original_factory = self.factory
        def factory(**kwargs):
            transport = original_factory(**kwargs)
            original_read = transport.read_base
            def read_base(code, mes_id):
                value = original_read(code, mes_id)
                if code == earlier.code:
                    plan = ProductionPlan.objects.get(work_uid=earlier.members[0])
                    with transaction.atomic():
                        lock_type('injection')
                        plan.planned_quantity = 1500.0
                        plan.save(update_fields=['planned_quantity'])
                        _record(plan, self.user, 'changed')
                return value
            transport.read_base = read_base
            return transport
        with patch.object(self, 'factory', side_effect=factory):
            result = self.execute(selected)
        self.assertEqual((result['state'], result['code']), ('blocked', 'plan_changed'))
        self.assertIn(('read_base', earlier.pk), self.calls)
        self.assertEqual(ProductionPlan.objects.get(work_uid=selected.members[0]).work_version, 1)
        self.assertEqual(PlanOrderAction.objects.get(pk=result['action_uid']).attempt, 0)
        self.assertEqual(self.writes(), [])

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

    def remove_plan(self, order):
        with transaction.atomic():
            lock_type('injection')
            retire(self.plans[order.pk], self.user)
            self.plans[order.pk].delete()

    def remove_step(self, order, day=DAY):
        return removed_step(order, day, self.user.pk, 'SYNTHETIC removal', transport_factory=self.factory)

    def approve_removal(self, order, result, *, key=None):
        source = PlanOrderAction.objects.get(pk=result['action_uid'])
        return approve_removed(source, order.pk, DAY, key or removed_approval_key(source),
            self.user.pk, 'SYNTHETIC positive report reviewed', transport_factory=self.factory)

    def test_removed_zero_report_follows_all_active_states_before_close(self):
        for sequence, (state, expected) in enumerate([
            (1, ['cancel', 'close']), (2, ['force_finish', 'close']), (3, ['resume', 'force_finish', 'close'])
        ], 1):
            order = self.make_order(sequence=sequence)
            self.remove_plan(order)
            self.cores[order.pk]['task_status'] = state
            self.report_ready.return_value = 'report_sync_pending'
            before = len(self.writes())
            for index, action in enumerate(expected):
                with self.subTest(task_status=state, action=action):
                    result = self.remove_step(order)
                    self.assertEqual(result['state'], 'confirmed')
                    self.assertEqual(result['more'], index < len(expected) - 1)
            sent = self.writes()[before:]
            self.assertEqual([item[1] for item in sent], expected)
            self.assertTrue(all(item[3]['forceFinish'] is True for item in sent if item[1] == 'force_finish'))

    def test_removed_paused_task_requires_successful_resume_before_finishing_or_closing(self):
        order = self.make_order()
        self.remove_plan(order)
        self.cores[order.pk]['task_status'] = 3
        self.unverified_resume = True
        self.assertEqual(self.remove_step(order)['state'], 'uncertain')
        self.assertEqual(self.remove_step(order)['state'], 'uncertain')
        self.assertEqual([row[1] for row in self.writes()], ['resume'])

    def test_removed_positive_report_requires_bound_approval_and_then_closes(self):
        order = self.make_order()
        self.remove_plan(order)
        self.cores[order.pk].update(task_status=3, reported_quantity='12.5', all_outputs_zero_report=False)
        reviewed = self.remove_step(order)
        self.assertEqual((reviewed['state'], reviewed['code']), ('review', 'reported_removed_order'))
        self.assertFalse(self.writes())
        old_key = removed_approval_key(PlanOrderAction.objects.get(pk=reviewed['action_uid']))
        self.assertEqual(self.approve_removal(order, reviewed, key=old_key)['code'], 'resumed')
        with self.assertRaises(WorkflowConflict):
            self.approve_removal(order, reviewed, key=old_key)
        self.assertEqual(self.approve_removal(order, reviewed)['code'], 'approved_force_finished')
        with self.assertRaises(WorkflowConflict):
            self.approve_removal(order, reviewed)
        self.assertEqual(self.remove_step(order)['state'], 'confirmed')
        self.assertEqual([row[1] for row in self.writes()], ['resume', 'force_finish', 'close'])

    def test_removed_review_rejects_changed_report_quantity_and_guards_finished_order(self):
        order = self.make_order()
        self.remove_plan(order)
        self.cores[order.pk].update(task_status=4, reported_quantity='12.5', all_outputs_zero_report=False)
        reviewed = self.remove_step(order)
        self.assertEqual(reviewed['state'], 'review')
        self.cores[order.pk]['reported_quantity'] = '13'
        self.assertEqual(self.approve_removal(order, reviewed)['code'], 'report_quantity_changed')
        self.assertFalse(self.writes())
        refreshed = self.remove_step(order)
        self.assertEqual(self.approve_removal(order, refreshed)['state'], 'confirmed')
        self.assertEqual([row[1] for row in self.writes()], ['close'])

    def test_next_day_removed_needs_opt_in_and_only_zero_waiting_tasks(self):
        tomorrow = DAY + timedelta(days=1)
        order = self.make_order(day=9)
        self.remove_plan(order)
        with self.assertRaises(WorkflowConflict):
            self.remove_step(order, tomorrow)
        self.assertFalse(self.calls)
        with override_settings(MES_NEXT_DAY_CHANGES_ENABLED=True):
            for state, quantity in ((2, '0'), (3, '0'), (1, '5')):
                self.cores[order.pk].update(task_status=state, reported_quantity=quantity)
                self.assertEqual(self.remove_step(order, tomorrow)['code'], 'next_day_task_not_pending')
            self.assertFalse(self.writes())
            self.cores[order.pk].update(task_status=1, reported_quantity='0')
            self.assertEqual(self.remove_step(order, tomorrow)['code'], 'cancelled')
            self.assertEqual(self.remove_step(order, tomorrow)['state'], 'confirmed')
        self.assertEqual([row[1] for row in self.writes()], ['cancel', 'close'])

    def test_next_day_quantity_needs_opt_in_and_no_started_sibling(self):
        order = self.make_order(day=9)
        self.change_quantity(order, 1500)
        with self.assertRaises(WorkflowConflict):
            desired_intent(order)
        context = {'date': (DAY + timedelta(days=1)).isoformat(), 'mode': 'quantity'}
        with override_settings(MES_NEXT_DAY_CHANGES_ENABLED=True):
            wanted = desired_intent(order)
            self.extra_task_states[order.pk] = [2]
            self.assertEqual(self.execute(order, 'update_quantity', context=context, wanted=wanted)['code'],
                             'next_day_task_not_pending')
            self.assertFalse(self.writes())
            self.extra_task_states.clear()
            self.assertEqual(self.execute(order, 'update_quantity', context=context, wanted=wanted)['state'], 'confirmed')
        self.assertEqual([row[1] for row in self.writes()], ['update_quantity'])

    def test_next_day_create_and_replacement_cannot_bypass_previous_order_guard(self):
        from .plan_lifecycle_views import _next_day_replace_guard
        order = self.make_order(day=9)
        tomorrow = DAY + timedelta(days=1)
        group = {'daily_code': order.code + '-R2', 'members': order.members}
        with self.assertRaises(WorkflowConflict):
            _next_day_replace_guard(tomorrow, 'injection', group, self.user.pk)
        self.assertFalse(self.calls)
        with override_settings(MES_NEXT_DAY_CHANGES_ENABLED=True), patch(
                'production.plan_lifecycle_views.PlanLifecycleTransport', side_effect=self.factory) as transport:
            _next_day_replace_guard(tomorrow, 'injection',
                {'daily_code': 'SYNTHETIC-NEW-SLOT', 'members': []}, self.user.pk)
            transport.assert_not_called()
            for state, task in ((3, 1), (3, 2), (5, 4)):
                self.cores[order.pk].update(order_status=state, task_status=task)
                with self.assertRaisesRegex(WorkflowConflict, 'next_day_task_not_pending'):
                    _next_day_replace_guard(tomorrow, 'injection', group, self.user.pk)
            self.cores[order.pk].update(order_status=5, task_status=5)
            _next_day_replace_guard(tomorrow, 'injection', group, self.user.pk)
        self.assertFalse(self.writes())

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

    def test_removed_zero_report_order_still_requires_all_tasks_final(self):
        order = self.make_order()
        with transaction.atomic():
            lock_type('injection')
            retire(self.plans[order.pk], self.user)
            self.plans[order.pk].delete()
        self.cores[order.pk]['task_status'] = 4
        context = {'date': DAY.isoformat(), 'mode': 'removed'}
        for state, code in ((1, 'waiting_tasks_block_close'), (2, 'unfinished_tasks_block_close'),
                            (3, 'unfinished_tasks_block_close')):
            with self.subTest(extra_task_status=state):
                self.extra_task_states[order.pk] = [state]
                result = self.execute(order, 'close', context=context)
                self.assertEqual((result['state'], result['code']), ('blocked', code))
                self.assertEqual(self.writes(), [])
        self.extra_task_states[order.pk] = [4, 5]
        self.assertEqual(self.execute(order, 'close', context=context)['state'], 'confirmed')
        self.assertEqual([call[1] for call in self.writes()], ['close'])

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
