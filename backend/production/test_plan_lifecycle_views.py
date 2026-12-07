"""Lifecycle API authorization, stored reads, bounded queries and stale commands."""
from copy import deepcopy
from datetime import date, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.test import TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIRequestFactory, force_authenticate

from .models import MesTaskActionLog, PlanMesRequest, PlanOrderAction, PlanOrderObservation, PlanWorkOrder, ProductionPlan
from .plan_workflow import digest, lock_type, prepare, preview, replace_uploaded_plans, retire, snapshot
from .test_plan_service_transport import PlanServiceFixture, WORK_ID
from .test_plan_workflow import new_plan


URL = '/api/production/plan-lifecycle/'
DAY = date(2026, 10, 8)
NOW = datetime(2026, 10, 8, 12, tzinfo=ZoneInfo('Asia/Shanghai'))
SCOPE = {'date': DAY.isoformat(), 'plan_type': 'injection'}


@override_settings(MES_PLAN_WRITES_ENABLED=True, MES_TASK_ACTIONS_ENABLED=True,
                   MES_DAILY_ORDER_MACHINES=['imm01'], MES_SHIFT_AUTOMATION_ENABLED=False)
class PlanLifecycleViewTests(PlanServiceFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.approve(resource_code=self.plan.machine_name)
        self.prepare()
        self.order = self.req.work_order
        self.order.mes_id, self.order.dispatch_state = WORK_ID, 'confirmed'
        self.order.save(update_fields=['mes_id', 'dispatch_state'])
        clock = patch('production.plan_lifecycle.timezone.now', return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)
        self.provider_guards = []
        for target in (
            'production.plan_lifecycle_transport.PlanLifecycleTransport.read_core',
            'production.plan_lifecycle_transport.PlanLifecycleTransport.read_close_state',
            'production.plan_lifecycle_transport.PlanLifecycleTransport.write_action',
            'production.plan_service_transport.PlanMesServiceTransport._post',
            'inventory.mes.get_app_access_token',
        ):
            guard = patch(target, side_effect=AssertionError('This API test forbids provider access.'))
            mock = guard.start()
            self.provider_guards.append(mock)
            self.addCleanup(guard.stop)
            self.addCleanup(mock.assert_not_called)

    def get_rows(self, **scope):
        return self.api.get(URL, {**SCOPE, **scope})

    def post(self, action, **body):
        return self.api.post(URL, {**SCOPE, 'action': action,
            'reason': 'SYNTHETIC explicit operator command', **body}, format='json')

    def row(self, response, order=None):
        self.assertEqual(response.status_code, 200, response.data)
        return next(row for row in response.data['rows'] if row['order_uid'] == str((order or self.order).pk))

    def observation(self, order=None, **changes):
        order = order or self.order
        payload = {'order_status': 2, 'task_status': 1, 'planned_quantity': '1000',
            'task_planned_quantity': '1000', 'reported_quantity': '100', 'inbound_quantity': '100',
            'inbound_record_verified': False, 'first_qc': None, 'patrol': None, 'warnings': [], **changes}
        return PlanOrderObservation.objects.update_or_create(order=order,
            defaults={'order_version': order.version, 'payload': payload})[0]

    def action_record(self, **changes):
        values = {'order': self.order, 'business_date': DAY, 'kind': 'start',
            'dedupe_key': 'SYNTHETIC-lifecycle-view-action', 'state': 'uncertain', 'attempt': 1,
            'intent': {}, 'evidence': {'reservation': 'SYNTHETIC-reservation'},
            'actor': self.user, 'reason': 'SYNTHETIC lost response', **changes}
        return PlanOrderAction.objects.create(**values)

    def uncreated_plan(self):
        plan = new_plan(machine='imm01', sequence=2, quantity=1000.0,
                        part='SYNTHETIC-SECOND-PART', actor=self.user)
        self.approve(plan, resource_code=plan.machine_name)
        return plan

    def change_selected_quantity(self, selected, quantity):
        rows = []
        for plan in ProductionPlan.objects.filter(plan_date=DAY, plan_type='injection'):
            values = {name: getattr(plan, name) for name in snapshot(plan)}
            if plan.work_uid == selected.work_uid:
                # ProductionPlan uses a FloatField, as does the upload serializer.
                values['planned_quantity'] = float(quantity)
            rows.append(ProductionPlan(**values))
        with transaction.atomic():
            replace_uploaded_plans(rows, [DAY], 'injection', self.user)
        return ProductionPlan.objects.get(work_uid=selected.work_uid)

    def change_for_plan(self, plan, response=None):
        response = response or self.get_rows()
        self.assertEqual(response.status_code, 200, response.data)
        return next(item for item in response.data['changes'] if item['plan_uid'] == str(plan.work_uid)
                    and item['kind'] != 'removed')

    def test_flow_timeline_uses_only_confirmed_receipts_and_preserves_exact_actor_time(self):
        from .models import PlanMesRequestEvent, PlanOrderActionEvent
        creation = PlanMesRequestEvent.objects.create(request=self.req, state='confirmed')
        dispatched = PlanMesRequestEvent.objects.create(request=self.req, state='dispatch_confirmed')
        action = self.action_record(state='confirmed')
        started = PlanOrderActionEvent.objects.create(action=action, state='confirmed')
        PlanOrderActionEvent.objects.create(action=action, state='uncertain')
        row = self.row(self.get_rows())
        for event in (creation, dispatched, started):
            event.refresh_from_db()
        self.assertEqual(row['stage_events'], [
            {'stage': stage, 'actor_name': self.user.get_full_name() or self.user.username,
             'confirmed_at': event.created_at.isoformat()}
            for stage, event in [('created', creation), ('dispatched', dispatched), ('started', started)]])
        self.assertEqual(row['mes_id'], WORK_ID)
        # Confirmed command time is not manufactured actual production time.
        self.assertIsNone(row['actual_started_at'])
        self.assertEqual(PlanOrderActionEvent.objects.filter(action=action).count(), 2)

    def test_anonymous_get_and_post_are_denied(self):
        self.api.force_authenticate(None)
        self.assertIn(self.get_rows().status_code, (401, 403))
        self.assertIn(self.post('shift', machine_name='imm01', key='unknown').status_code, (401, 403))

    def test_active_plan_viewer_can_read_but_cannot_issue_any_command(self):
        viewer = get_user_model().objects.create_user(username='SYNTHETIC-lifecycle-viewer')
        self.api.force_authenticate(viewer)
        response = self.get_rows()
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(response.data['can_operate'])
        self.assertFalse(self.row(response)['can_start'])
        self.assertTrue({'private', 'no-store'}.issubset(
            {value.strip() for value in response['Cache-Control'].split(',')}))
        action = self.action_record()
        for kind, fields in (
            ('start', {'order_uid': str(self.order.pk), 'key': 'unknown'}),
            ('shift', {'machine_name': 'imm01', 'key': 'unknown'}),
            ('apply_change', {'key': 'unknown'}),
            ('recheck', {'action_uid': str(action.pk)}),
        ):
            with self.subTest(kind=kind):
                self.assertEqual(self.post(kind, **fields).status_code, 403)

    def test_inactive_editor_cannot_read_or_operate(self):
        self.user.is_active = False
        self.user.save(update_fields=['is_active'])
        self.api.force_authenticate(self.user)
        self.assertEqual(self.get_rows().status_code, 403)
        self.assertEqual(self.post('shift', machine_name='imm01', key='unknown').status_code, 403)

    def test_editor_permission_is_specific_to_selected_plan_type(self):
        from injection.models import UserProfile
        viewer = get_user_model().objects.create_user(username='SYNTHETIC-machining-only')
        profile, _ = UserProfile.objects.get_or_create(user=viewer)
        profile.can_edit_injection, profile.can_edit_assembly = False, True
        profile.save(update_fields=['can_edit_injection', 'can_edit_assembly'])
        viewer.refresh_from_db()
        self.api.force_authenticate(viewer)
        self.assertFalse(self.get_rows().data['can_operate'])
        self.assertTrue(self.get_rows(plan_type='machining').data['can_operate'])
        self.assertEqual(self.post('shift', machine_name='imm01', key='unknown').status_code, 403)

    def test_invalid_scope_is_rejected_before_provider_access(self):
        for scope in ({'date': 'invalid'}, {'date': '2101-01-01'}, {'plan_type': 'all'}):
            with self.subTest(scope=scope):
                self.assertEqual(self.get_rows(**scope).status_code, 400)

    def test_empty_pilot_blocks_current_date_start_shift_and_change(self):
        self.change_plan_quantity(1200)
        with override_settings(MES_DAILY_ORDER_MACHINES=[]):
            response = self.get_rows()
            self.assertEqual(response.status_code, 200, response.data)
            self.assertFalse(response.data['write_enabled'])
            row = self.row(response)
            shift = response.data['shift']['machines'][0]
            change = next(item for item in response.data['changes'] if item['order_uid'] == str(self.order.pk))
            commands = [('start', {'order_uid': str(self.order.pk), 'key': row['start_key']}),
                        ('shift', {'machine_name': shift['machine_name'], 'key': shift['key']}),
                        ('apply_change', {'key': change['key']})]
            for action, fields in commands:
                with self.subTest(action=action):
                    self.assertEqual(self.post(action, **fields).status_code, 409)
        self.assertFalse(PlanOrderAction.objects.exists())

    def test_future_date_mutations_are_rejected_without_provider_or_reservations(self):
        for action, fields in (
            ('start', {'order_uid': str(self.order.pk), 'key': 'future'}),
            ('shift', {'machine_name': 'imm01', 'key': 'future'}),
            ('apply_change', {'key': 'future'}),
        ):
            with self.subTest(action=action):
                response = self.post(action, date=(DAY + timedelta(days=1)).isoformat(), **fields)
                self.assertEqual(response.status_code, 409)
        self.assertFalse(PlanOrderAction.objects.exists())

    def test_only_closed_order_with_stored_verified_receipt_is_complete(self):
        self.observation(order_status=5, task_status=4, inbound_record_verified=False)
        self.assertEqual(self.row(self.get_rows())['stage'], 'closed')
        self.observation(order_status=5, task_status=4, inbound_record_verified=True)
        row = self.row(self.get_rows())
        self.assertEqual(row['stage'], 'complete')
        self.assertTrue(row['inbound_record_verified'])
        self.assertFalse(row['can_start'])

    def test_stored_all_task_close_warning_is_visible_without_provider_reads(self):
        for warning in ('waiting_tasks_block_close', 'unfinished_tasks_block_close'):
            with self.subTest(warning=warning):
                self.observation(order_status=3, task_status=4, warnings=[warning])
                row = self.row(self.get_rows())
                self.assertIn(warning, row['warnings'])
                self.assertNotIn(row['stage'], ('closed', 'complete'))

    def test_removed_plan_api_still_rechecks_all_tasks_before_close(self):
        with transaction.atomic():
            lock_type('injection')
            retire(self.plan, self.user)
            self.plan.delete()
        rows = self.get_rows()
        self.assertEqual(rows.status_code, 200, rows.data)
        change = next(row for row in rows.data['changes'] if row['kind'] == 'removed')
        self.assertTrue(change['can_execute'])
        core = {'order_status': 3, 'task_status': 4, 'all_outputs_zero_report': True,
            'reported_quantity': '0', 'inbound_quantity': '0', 'schedule_matches': True}
        closure = {'all_tasks_final': False, 'task_count': 2, 'pending_task_count': 1,
            'unfinished_task_count': 0, 'warnings': ['waiting_tasks_block_close']}
        with patch('production.plan_lifecycle_transport.PlanLifecycleTransport.read_core',
                   return_value=core) as read_core, \
                patch('production.plan_lifecycle_transport.PlanLifecycleTransport.read_finalize_tasks',
                      return_value=[{'task_status': 4}]), \
                patch('production.plan_lifecycle_transport.PlanLifecycleTransport.read_close_state',
                      return_value=closure) as read_close:
            response = self.post('apply_change', key=change['key'])
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data['state'], response.data['code']), ('blocked', 'waiting_tasks_block_close'))
        self.assertEqual(read_core.call_count, 2)
        read_close.assert_called_once()
        self.assertEqual(read_close.call_args.args[0].pk, self.order.pk)
        self.assertEqual(PlanOrderAction.objects.get(pk=response.data['action_uid']).attempt, 0)

    def test_next_day_preparation_uses_first_sequence_and_configured_warning_clock(self):
        first = new_plan(day=9, machine='imm01', sequence=0, actor=self.user)
        new_plan(day=9, machine='imm01', sequence=1, actor=self.user)
        local = ZoneInfo('Asia/Shanghai')
        for minute, warning in ((29, False), (30, True)):
            with self.subTest(warning=warning), patch(
                    'production.plan_lifecycle_views.timezone.now',
                    return_value=datetime(2026, 10, 9, 7, minute, tzinfo=local)):
                response = self.get_rows()
                self.assertEqual(response.status_code, 200, response.data)
                block = response.data['next_day_preparation']
                self.assertEqual(block['business_date'], '2026-10-09')
                self.assertEqual(block['warning_after'], '07:30')
                row = block['rows'][0]
                self.assertEqual((row['sequence'], row['part_no']), (0, first.part_no))
                self.assertEqual(row['warning'], warning)
                self.assertFalse(row['material_confirmed'])
        with override_settings(MES_NEXT_DAY_PREPARATION_WARN_AT='07:45'), patch(
                'production.plan_lifecycle_views.timezone.now',
                return_value=datetime(2026, 10, 9, 7, 40, tzinfo=local)):
            self.assertFalse(self.get_rows().data['next_day_preparation']['rows'][0]['warning'])

    def test_shift_row_exposes_recovery_for_stale_first_order(self):
        self.order.approved_snapshot['versions'][str(self.plan.work_uid)] = self.plan.work_version + 1
        self.order.save(update_fields=['approved_snapshot'])
        response = self.get_rows()
        self.assertEqual(response.data['shift']['machines'][0]['start_recovery_code'], 'plan_changed')

    def test_stale_start_key_rejects_after_order_version_changed(self):
        row = self.row(self.get_rows())
        self.assertTrue(row['can_start'])
        self.order.version += 1
        self.order.save(update_fields=['version'])
        response = self.post('start', order_uid=str(self.order.pk), key=row['start_key'])
        self.assertEqual(response.status_code, 409)
        self.assertFalse(PlanOrderAction.objects.exists())

    def test_stale_shift_key_rejects_after_plan_revision_changed(self):
        response = self.get_rows()
        self.assertEqual(response.status_code, 200, response.data)
        shift = response.data['shift']['machines'][0]
        self.change_plan_quantity(1200)
        result = self.post('shift', machine_name=shift['machine_name'], key=shift['key'])
        self.assertEqual(result.status_code, 409)
        self.assertFalse(PlanOrderAction.objects.exists())

    def test_stale_change_key_rejects_second_quantity_upload(self):
        self.change_plan_quantity(1200)
        response = self.get_rows()
        self.assertEqual(response.status_code, 200, response.data)
        change = next(item for item in response.data['changes'] if item['order_uid'] == str(self.order.pk))
        self.assertEqual(change['kind'], 'quantity')
        self.assertTrue(change['can_execute'])
        self.change_plan_quantity(1300)
        result = self.post('apply_change', key=change['key'])
        self.assertEqual(result.status_code, 409)
        self.assertFalse(PlanOrderAction.objects.exists())

    def test_recheck_is_scoped_to_the_selected_date_and_plan_type(self):
        action = self.action_record()
        for fields in ({'date': (DAY + timedelta(days=7)).isoformat()}, {'plan_type': 'machining'},
                       {'action_uid': 'not-a-uuid'}):
            with self.subTest(fields=fields):
                response = self.post('recheck', **{'action_uid': str(action.pk), **fields})
                self.assertEqual(response.status_code, 409)
        action.refresh_from_db()
        self.assertEqual((action.state, action.attempt), ('uncertain', 1))

    def test_confirmed_recheck_is_readonly_and_stays_available_with_pilot_off(self):
        action = self.action_record(state='confirmed')
        with override_settings(MES_PLAN_WRITES_ENABLED=False, MES_TASK_ACTIONS_ENABLED=False,
                               MES_DAILY_ORDER_MACHINES=[]):
            response = self.post('recheck', action_uid=str(action.pk))
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['state'], 'confirmed')

    def test_quantity_change_passes_exact_admitted_versions_to_the_coordinator(self):
        current = self.change_plan_quantity(1200.0)
        item = self.change_for_plan(current)
        self.assertEqual(item['expected_versions'], {str(current.work_uid): current.work_version})
        with patch('production.plan_lifecycle_views.execute_order_action', return_value={
                'state': 'confirmed', 'code': 'confirmed', 'action_uid': None, 'more': False}) as execute:
            response = self.post('apply_change', key=item['key'])
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(execute.call_count, 1)
        self.assertEqual(execute.call_args.args[0].pk, self.order.pk)
        self.assertEqual(execute.call_args.args[1], 'update_quantity')
        self.assertEqual(execute.call_args.kwargs['wanted']['versions'], item['expected_versions'])
        self.assertEqual(execute.call_args.kwargs['wanted']['quantity'], '1200.0')

    def test_quantity_upload_after_admission_before_desired_intent_is_conflict(self):
        from .plan_lifecycle import desired_intent
        current = self.change_plan_quantity(1200.0)
        item = self.change_for_plan(current)

        def raced_intent(order):
            self.change_plan_quantity(1300.0)
            return desired_intent(order)

        with patch('production.plan_lifecycle_views.desired_intent', side_effect=raced_intent), \
                patch('production.plan_lifecycle_views.execute_order_action') as execute:
            response = self.post('apply_change', key=item['key'])
        self.assertEqual(response.status_code, 409)
        execute.assert_not_called()
        self.assertFalse(PlanOrderAction.objects.exists())

    def test_create_and_replace_keep_selected_group_key_and_accept_factory_uid(self):
        created_plan = self.uncreated_plan()
        for kind, plan in [('create', created_plan), ('replace', self.plan)]:
            with self.subTest(kind=kind):
                if kind == 'replace':
                    self.order.approved_snapshot = {**self.order.approved_snapshot, 'part_no': 'SYNTHETIC-OLD-PART'}
                    self.order.save(update_fields=['approved_snapshot'])
                item = self.change_for_plan(plan)
                self.assertEqual(item['kind'], kind)
                self.assertTrue(item['can_execute'], item)
                group = next(row for row in preview(DAY, DAY, 'injection')
                             if row['members'] == [str(plan.work_uid)])
                sent = []
                sentinel = object()

                def dispatch(uids, factory):
                    self.assertEqual(len(uids), 1)
                    req = PlanMesRequest.objects.get(uid=uids[0])
                    self.assertEqual(req.intent['members'], [str(plan.work_uid)])
                    self.assertIs(factory(uids[0]), sentinel)
                    sent.extend(uids)
                    return [{'state': 'created', 'dispatch_state': 'confirmed'}]

                with patch('production.plan_lifecycle_views.prepare', wraps=prepare) as prepare_call, \
                        patch('production.plan_lifecycle_views.PlanMesServiceTransport', return_value=sentinel) as factory, \
                        patch('production.plan_lifecycle_views.dispatch_service_batch', side_effect=dispatch):
                    response = self.post('apply_change', key=item['key'])
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response.data['state'], 'confirmed')
                self.assertEqual(prepare_call.call_args.args[3], [group['key']])
                factory.assert_called_once_with(actor_id=self.user.pk)
                self.assertEqual(len(sent), 1)

    def test_create_upload_between_admission_and_group_selection_is_conflict(self):
        plan = self.uncreated_plan()
        item = self.change_for_plan(plan)

        def raced_preview(*args, **kwargs):
            if len(args) == 3:
                self.change_selected_quantity(plan, 1300)
            return preview(*args, **kwargs)

        with patch('production.plan_lifecycle_views.preview', side_effect=raced_preview), \
                patch('production.plan_lifecycle_views.prepare') as prepare_call, \
                patch('production.plan_lifecycle_views.dispatch_service_batch') as dispatch:
            response = self.post('apply_change', key=item['key'])
        self.assertEqual(response.status_code, 409, response.data)
        prepare_call.assert_not_called()
        dispatch.assert_not_called()

    def test_create_upload_between_group_selection_and_prepare_is_conflict(self):
        plan = self.uncreated_plan()
        item = self.change_for_plan(plan)

        def raced_prepare(*args, **kwargs):
            self.change_selected_quantity(plan, 1300)
            return prepare(*args, **kwargs)

        with patch('production.plan_lifecycle_views.prepare', side_effect=raced_prepare), \
                patch('production.plan_lifecycle_views.dispatch_service_batch') as dispatch:
            response = self.post('apply_change', key=item['key'])
        self.assertEqual(response.status_code, 409, response.data)
        dispatch.assert_not_called()

    def test_backlog_lists_oldest_unclosed_order_and_persisted_close_reason(self):
        pending_orders = []
        for offset in (1, 3, 2):
            stamp = (DAY - timedelta(days=offset)).isoformat()
            intent = deepcopy(self.order.approved_snapshot)
            intent['planned_start'] = stamp + 'T08:00:00+08:00'
            pending_orders.append(PlanWorkOrder.objects.create(code=f'WJ-SYNTHETIC-OLD-{offset}',
                plan_type='injection', approved_snapshot=intent, members=self.order.members,
                setup_fingerprint=self.order.setup_fingerprint, mes_id=str(30 + offset)))
        self.observation(pending_orders[2], order_status=5)
        self.action_record(order=pending_orders[1], kind='close', state='rejected',
            evidence={'code': 'close_rejected', 'failed_reason': 'synthetic reason'})
        response = self.get_rows()
        self.assertEqual(response.status_code, 200, response.data)
        backlog = response.data['backlog']
        self.assertEqual(backlog['count'], 2)
        self.assertEqual(backlog['oldest_date'], (DAY - timedelta(days=3)).isoformat())
        self.assertEqual([row['order_uid'] for row in backlog['rows']],
                         [str(pending_orders[1].pk), str(pending_orders[0].pk)])
        self.assertEqual(backlog['rows'][0]['failed_reason'], 'synthetic reason')

    def test_approval_requires_matching_prior_action_version_and_key(self):
        intent = deepcopy(self.order.approved_snapshot)
        intent['planned_start'] = (DAY - timedelta(days=1)).isoformat() + 'T08:00:00+08:00'
        prior = PlanWorkOrder.objects.create(code='WJ-SYNTHETIC-REVIEW', plan_type='injection',
            approved_snapshot=intent, members=self.order.members, setup_fingerprint=self.order.setup_fingerprint,
            mes_id='63')
        record = self.action_record(order=prior, kind='finish', state='rejected',
            intent={'task': {'task_id': '23', 'task_code': 'SYNTHETIC-REVIEW-TASK'}, 'order_version': prior.version,
                    'order_digest': digest(intent)},
            evidence={'before': {'reported_quantity': '4.5'}, 'code': 'material_input_review_required', 'mes_code': 1500159})
        review = self.get_rows().data['backlog']['rows'][0]['review']
        self.assertEqual((review['action_uid'], review['reported_quantity']), (str(record.pk), '4.5'))
        for key, uid in (('BAD', prior.pk), (review['key'], self.order.pk)):
            self.assertEqual(self.post('approve_finish', order_uid=str(uid), action_uid=str(record.pk),
                                       key=key).status_code, 409)
        PlanWorkOrder.objects.filter(pk=prior.pk).update(version=prior.version + 1)
        self.assertIsNone(self.get_rows().data['backlog']['rows'][0]['review'])
        self.assertEqual(self.post('approve_finish', order_uid=str(prior.pk), action_uid=str(record.pk),
                                   key=review['key']).status_code, 409)

    def test_lost_prior_day_shift_is_visible_today_and_recheck_is_scoped_readonly(self):
        member = str(uuid4())
        intent = {**deepcopy(self.order.approved_snapshot), 'members': [member], 'versions': {member: 1},
            'planned_start': f'{DAY - timedelta(days=1)}T08:00:00+08:00',
            'planned_end': f'{DAY}T08:00:00+08:00'}
        prior = PlanWorkOrder.objects.create(code='WJ-SYNTHETIC-PRIOR', plan_type='injection',
            members=[member], setup_fingerprint=self.order.setup_fingerprint, approved_snapshot=intent,
            mes_id=str(int(WORK_ID) + 99), dispatch_state='confirmed')
        action = self.action_record(order=prior, kind='finish', intent={
            'order_version': prior.version, 'order_digest': digest(intent), 'wanted': intent,
            'context': {'date': DAY.isoformat(), 'mode': 'shift'}})
        response = self.get_rows()
        row = self.row(response, prior)
        self.assertEqual(row['business_date'], (DAY - timedelta(days=1)).isoformat())
        self.assertEqual(row['action_uid'], str(action.pk))
        self.assertTrue(row['can_recheck'])
        self.assertFalse(row['can_start'])
        self.assertFalse(any(item['order_uid'] == str(prior.pk) for item in response.data['changes']))
        for scope in ({'date': (DAY + timedelta(days=7)).isoformat()}, {'plan_type': 'machining'}):
            with self.subTest(scope=scope):
                self.assertEqual(self.post('recheck', action_uid=str(action.pk), **scope).status_code, 409)
        with override_settings(MES_PLAN_WRITES_ENABLED=False, MES_DAILY_ORDER_MACHINES=[]), \
                patch('production.plan_lifecycle_transport.PlanLifecycleTransport.read_core', return_value={
                    'order_status': 3, 'task_status': 4, 'warnings': []}) as read_core:
            response = self.post('recheck', action_uid=str(action.pk))
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['state'], 'confirmed')
        self.assertEqual(read_core.call_count, 1)
        self.assertEqual(read_core.call_args.args[0].pk, prior.pk)
        action.refresh_from_db()
        self.assertEqual(action.attempt, 1)

    def test_create_dispatch_permission_failure_is_a_visible_blocked_result(self):
        plan = self.uncreated_plan()
        item = self.change_for_plan(plan)
        with patch('production.plan_lifecycle_views.dispatch_service_batch', return_value=[{
                'state': 'created', 'dispatch_state': 'blocked', 'dispatch_blockers': ['permission_required']}]) as dispatch:
            response = self.post('apply_change', key=item['key'])
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data['state'], response.data['code']), ('blocked', 'permission_required'))
        dispatch.assert_called_once()

    def test_board_daily_start_forwards_exact_actor_order_and_date_and_keeps_permission_reason(self):
        from .mes_task_actions_views import MesTaskActionView
        task_id, task_code = '17000000000000008', 'SYNTHETIC-BOARD-DAILY-TASK'
        self.order.dispatch_evidence = {'task_id': task_id, 'task_code': task_code}
        self.order.save(update_fields=['dispatch_evidence'])
        reason = 'SYNTHETIC next mould setup'
        request = APIRequestFactory().post('/api/production/mes-task-actions/', {
            'reason': reason, 'actor': 'SPOOFED-ACTOR-IGNORED', 'items': [{
                'action': 'start', 'task_id': task_id, 'task_code': task_code,
                'machine_number': 1, 'expected_status': 1,
                'work_order_code': self.order.code, 'part_no': self.plan.part_no,
            }]}, format='json')
        force_authenticate(request, user=self.user)
        with patch('production.plan_lifecycle.execute_order_action', return_value={
                'state': 'blocked', 'code': 'permission_required', 'action_uid': None, 'more': False}) as execute, \
                patch.object(MesTaskActionView, 'sender', side_effect=AssertionError('Legacy MES writer forbidden')) as legacy:
            response = MesTaskActionView.as_view()(request)
        self.assertEqual(response.status_code, 200, response.data)
        execute.assert_called_once()
        self.assertEqual(execute.call_args.args[0].pk, self.order.pk)
        self.assertEqual(execute.call_args.args[1:], ('start', self.user.pk, reason))
        self.assertEqual(execute.call_args.kwargs['context'], {
            'date': DAY.isoformat(), 'mode': 'shift', 'start_mode': 'next'})
        legacy.assert_not_called()
        result, = response.data['results']
        self.assertEqual((result['outcome'], result['reason']), ('blocked', 'permission_required'))
        self.assertIsNone(result['mes_code'])
        log = MesTaskActionLog.objects.get()
        self.assertEqual((log.actor_id, log.task_id, log.work_order_code),
                         (self.user.pk, task_id, self.order.code))
        self.assertEqual(log.outcome_reason, 'permission_required')

    @override_settings(MES_DAILY_ORDER_MACHINES=['imm01', 'imm02'])
    def test_board_daily_start_rejects_wrong_task_machine_or_part_before_coordinator(self):
        from .mes_task_actions_views import MesTaskActionView
        task_id, task_code = '17000000000000008', 'SYNTHETIC-BOARD-DAILY-TASK'
        self.order.dispatch_evidence = {'task_id': task_id, 'task_code': task_code}
        self.order.save(update_fields=['dispatch_evidence'])
        item = {'action': 'start', 'task_id': task_id, 'task_code': task_code,
                'machine_number': 1, 'expected_status': 1,
                'work_order_code': self.order.code, 'part_no': self.plan.part_no}
        for changed in ({'task_id': str(int(task_id) + 1)}, {'task_code': 'OTHER-TASK'},
                        {'machine_number': 2}, {'part_no': 'OTHER-PART'}):
            with self.subTest(changed=changed):
                request = APIRequestFactory().post('/api/production/mes-task-actions/', {
                    'reason': 'SYNTHETIC binding mismatch', 'items': [{**item, **changed}]}, format='json')
                force_authenticate(request, user=self.user)
                with patch('production.plan_lifecycle.execute_order_action') as execute, \
                        patch.object(MesTaskActionView, 'sender', side_effect=AssertionError('Legacy MES writer forbidden')) as legacy:
                    response = MesTaskActionView.as_view()(request)
                self.assertEqual(response.status_code, 200, response.data)
                result, = response.data['results']
                self.assertEqual((result['outcome'], result['reason']), ('blocked', 'daily_task_binding_required'))
                execute.assert_not_called()
                legacy.assert_not_called()
        self.assertEqual(MesTaskActionLog.objects.filter(outcome='blocked',
            outcome_reason='daily_task_binding_required').count(), 4)

    def test_forty_orders_seventeen_machines_get_is_db_only_and_query_bounded(self):
        self.observation()
        for index in range(1, 40):
            machine = f'imm{index % 17 + 1:02d}'
            plan = new_plan(machine=machine, sequence=index // 17 + 1,
                            part=f'SYNTHETIC-PART-{index}', actor=self.user)
            uid = str(plan.work_uid)
            intent = deepcopy(self.order.approved_snapshot)
            intent.update(machine_name=machine, part_no=plan.part_no, sequence=plan.sequence,
                          members=[uid], versions={uid: plan.work_version}, approval_ids=[])
            intent['setup']['resource_code'] = machine
            order = PlanWorkOrder.objects.create(code=f'WJ-ZS-SYNTHETIC-{index}',
                plan_type='injection', members=[uid], setup_fingerprint=self.order.setup_fingerprint,
                approved_snapshot=intent, mes_id=str(int(WORK_ID) + index), dispatch_state='confirmed')
            self.observation(order)
        with CaptureQueriesContext(connection) as queries:
            response = self.get_rows()
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(len(response.data['rows']), 40)
        self.assertEqual(len(response.data['shift']['machines']), 17)
        writes = [item['sql'] for item in queries.captured_queries if item['sql'].lstrip().upper().startswith(
            ('INSERT ', 'UPDATE ', 'DELETE ', 'CREATE ', 'ALTER ', 'DROP '))]
        self.assertEqual(writes, [])
        self.assertLessEqual(len(queries), 35,
            f'40 stored orders / 17 machines used {len(queries)} queries; keys must be batched per request.')
