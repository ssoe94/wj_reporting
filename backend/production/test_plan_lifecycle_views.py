"""Lifecycle API authorization, stored reads, bounded queries and stale commands."""
from copy import deepcopy
from datetime import date, datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext

from .models import PlanOrderAction, PlanOrderObservation, PlanWorkOrder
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
