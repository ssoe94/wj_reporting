"""Daily dispatch reservations and exact task readback with synthetic transport."""
from copy import deepcopy
from unittest.mock import patch

from django.db import connection
from django.test import TransactionTestCase, override_settings
from requests.exceptions import Timeout

from .mes_execution_contract import parse_json_exact
from .models import PlanMesRequest, PlanWorkOrder
from .plan_daily_dispatch import (
    INFO_PATH, TASK_PATH, dispatch_daily_order, recheck_daily_dispatch,
)
from .plan_service_transport import (
    BASE_PATH, DISPATCH_PATH, dispatch_service_batch,
)
from .plan_workflow import WorkflowConflict
from .plan_workflow_contract import CREATE_PATH
from .test_plan_service_transport import (
    APP_TOKEN, ORIGIN, ROUTE_BASE, WORK_ID, PlanServiceFixture, synthetic_response,
)


TASK_CODE = 'SYNTHETIC-DAILY-TASK-20261008-1'
TASK_ID = '17000000000000008'
DISPATCH_ACK_ID = '17000000000000099'
RESOURCE_ID = '17000000000000004'


@override_settings(MES_PLAN_WRITES_ENABLED=True, MES_DAILY_ORDER_MACHINES=['imm01'],
                   MES_PLAN_REVIEWED_CONTRACT=None)
class DailyDispatchTests(PlanServiceFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.approve(resource_code=self.plan.machine_name)
        self.prepare()
        self.dispatched = False
        self.task_visible = True
        self.dispatch_timeout = False
        self.mutate_info = None
        self.after_info = None
        self.response_overrides = {}

    def info(self):
        setup = self.req.intent['setup']
        amount = {'amount': '1000', 'unitId': int(setup['output_unit_id']),
                  'unitName': setup['output_unit_name']}
        result = [{
            'workOrderId': int(WORK_ID), 'workOrderCode': self.req.work_order.code,
            'plannedAmount': '1000', 'unit': {'id': int(setup['output_unit_id']), 'name': setup['output_unit_name']},
            'defaultTaskCode': TASK_CODE,
            'processInfo': {
                'processCode': setup['process_code'], 'processNum': setup['process_num'],
                'plannedAmount': deepcopy(amount), 'dispatchedRemainAmount': deepcopy(amount),
                'dispatchedAmount': {**amount, 'amount': '0'},
                'resourceGroupList': [{
                    'id': 17000000000000011, 'bizType': {'code': 1}, 'groupType': {'code': 2},
                    'lineNo': 1, 'name': 'SYNTHETIC equipment group',
                    'groupInfoList': [{'bizId': int(RESOURCE_ID), 'bizCode': self.plan.machine_name,
                                       'bizType': {'code': 1}}],
                }],
            },
        }]
        if self.mutate_info:
            self.mutate_info(result)
        return result

    def task(self):
        return {
            'taskId': int(TASK_ID), 'taskCode': TASK_CODE,
            'relatedWorkOrderId': int(WORK_ID), 'relatedWorkOrderCode': self.req.work_order.code,
            'relatedProcessCode': self.req.intent['setup']['process_code'],
            'relatedProcessNum': self.req.intent['setup']['process_num'], 'taskStatus': {'code': 1},
            'workOrderMainOutputMaterial': {'code': self.req.intent['part_no']},
            'equipments': [{'id': int(RESOURCE_ID), 'code': self.plan.machine_name}],
        }

    def detail(self, req=None):
        response = super().detail(req)
        if self.dispatched:
            response['data']['status'] = {'code': 2}
        return response

    def sender(self, url, **kwargs):
        path = url.removeprefix(ORIGIN + ROUTE_BASE)
        if path not in (INFO_PATH, DISPATCH_PATH, TASK_PATH):
            return super().sender(url, **kwargs)
        self.assertFalse(connection.in_atomic_block)
        self.assertFalse(kwargs['allow_redirects'])
        self.assertEqual(kwargs['headers']['Content-Type'], 'application/json')
        self.assertEqual(kwargs['params']['access_token'], APP_TOKEN)
        payload = parse_json_exact(kwargs['data'])
        self.calls.append({'path': path, 'payload': payload, 'token': APP_TOKEN})
        if path in self.response_overrides:
            return self.response_overrides[path]
        if path == INFO_PATH:
            self.assertEqual(payload, {'workOrderCodeList': [self.req.work_order.code]})
            data = self.info()
            if self.after_info:
                self.after_info()
            return synthetic_response({'code': 200, 'data': data})
        if path == TASK_PATH:
            self.assertEqual(payload, {'taskCode': TASK_CODE})
            return synthetic_response({'code': 200, 'data': self.task() if self.task_visible else None})
        order = PlanWorkOrder.objects.get(pk=self.req.work_order_id)
        self.assertEqual((order.dispatch_state, order.dispatch_attempt), ('sending', 1))
        self.dispatched = True
        if self.dispatch_timeout:
            raise Timeout('synthetic response lost after accepting dispatch')
        return synthetic_response({'code': 200, 'data': {'id': int(DISPATCH_ACK_ID)}})

    def mark_created(self):
        self.req.state, self.req.attempt = 'created', 1
        self.req.save(update_fields=['state', 'attempt'])
        PlanWorkOrder.objects.filter(pk=self.req.work_order_id).update(mes_id=WORK_ID)
        self.req.refresh_from_db()
        self.created_codes.add(self.req.work_order.code)

    def send_batch(self):
        return dispatch_service_batch([str(self.req.uid)], lambda uid: self.service())[0]

    def assert_dispatch_not_written(self):
        self.assertNotIn(DISPATCH_PATH, self.paths())
        order = PlanWorkOrder.objects.get(pk=self.req.work_order_id)
        self.assertEqual(order.dispatch_attempt, 0)

    def test_empty_pilot_blocks_creation_and_dispatch_without_any_network(self):
        with override_settings(MES_DAILY_ORDER_MACHINES=[]):
            result = self.send_batch()
            self.assertEqual(result['state'], 'blocked')
            self.mark_created()
            with self.assertRaises(WorkflowConflict):
                dispatch_daily_order(self.req.uid, self.service())
        self.assert_no_transport()
        self.assert_dispatch_not_written()

    def test_machine_outside_pilot_blocks_creation_and_dispatch_without_any_network(self):
        with override_settings(MES_DAILY_ORDER_MACHINES=['850T-17']):
            self.assertEqual(self.send_batch()['state'], 'blocked')
            self.mark_created()
            with self.assertRaises(WorkflowConflict):
                dispatch_daily_order(self.req.uid, self.service())
        self.assert_no_transport()
        self.assert_dispatch_not_written()

    def test_allowed_plan_cannot_send_a_different_resource_code(self):
        contract = deepcopy(self.req.contract)
        contract['payload']['resourceCode'] = '850T-17'
        with self.assertRaises(WorkflowConflict):
            self.service().send_create(contract)
        self.assert_no_transport()

    def test_created_order_dispatches_once_and_confirms_exact_task(self):
        result = self.send_batch()
        self.assertEqual((result['state'], result['dispatch_state'], result['dispatch_attempt']),
                         ('created', 'confirmed', 1))
        self.assertEqual(self.paths().count(CREATE_PATH), 1)
        self.assertEqual(self.paths().count(DISPATCH_PATH), 1)
        order = PlanWorkOrder.objects.get(pk=self.req.work_order_id)
        self.assertEqual(order.dispatch_evidence['task_id'], TASK_ID)
        self.assertEqual(order.dispatch_evidence['task_code'], TASK_CODE)
        self.assertEqual(list(PlanMesRequest.objects.get(pk=self.req.pk).events.filter(
            state__startswith='dispatch_').order_by('id').values_list('state', flat=True)),
            ['dispatch_checking', 'dispatch_sending', 'dispatch_confirmed'])
        payload = next(call['payload'] for call in self.calls if call['path'] == DISPATCH_PATH)['dispatchRequests'][0]
        self.assertEqual(payload['produceTaskCode'], TASK_CODE)
        self.assertEqual(payload['plannedAmount'], 1000)
        self.assertEqual(payload['resourceGroupList'][0]['bizOpenCOList'], [{
            'bizId': int(RESOURCE_ID), 'bizCode': self.plan.machine_name, 'bizType': 1,
        }])
        self.assertEqual(payload['plannedStartTime'], self.req.contract['payload']['planStartTime'])
        self.assertEqual(payload['plannedFinishTime'], self.req.contract['payload']['planFinishTime'])
        before = len(self.calls)
        with self.assertRaises(WorkflowConflict):
            dispatch_daily_order(self.req.uid, self.service())
        self.assertEqual(len(self.calls), before)

    def test_integer_upload_quantity_survives_create_and_dispatch_without_rewriting_revision(self):
        from .models import PlanWorkRevision
        from .plan_workflow import snapshot
        from .test_plan_workflow import new_plan
        self.plan = new_plan(quantity=1000, sequence=0, actor=self.user)
        revision = PlanWorkRevision.objects.get(work_id=self.plan.work_uid, version=self.plan.work_version)
        original = (deepcopy(revision.snapshot), revision.fingerprint)
        self.assertEqual(revision.snapshot['planned_quantity'], '1000')
        self.plan.refresh_from_db()
        self.assertEqual(snapshot(self.plan)['planned_quantity'], '1000.0')
        self.approve(resource_code=self.plan.machine_name)
        self.prepare()

        result = self.send_batch()

        self.assertEqual(result['state'], 'created')
        self.assertEqual(result['dispatch_state'], 'confirmed')
        self.assertEqual(self.paths().count(CREATE_PATH), 1)
        self.assertEqual(self.paths().count(DISPATCH_PATH), 1)
        revision.refresh_from_db()
        self.assertEqual((revision.snapshot, revision.fingerprint), original)
        self.assertEqual(PlanWorkRevision.objects.filter(work_id=self.plan.work_uid).count(), 1)

    def test_dispatch_ack_id_is_never_used_as_task_identity(self):
        self.mark_created()
        self.assertEqual(dispatch_daily_order(self.req.uid, self.service())['dispatch_state'], 'confirmed')
        task_reads = [call['payload'] for call in self.calls if call['path'] == TASK_PATH]
        self.assertEqual(task_reads, [{'taskCode': TASK_CODE}])
        order = PlanWorkOrder.objects.get(pk=self.req.work_order_id)
        self.assertEqual(order.dispatch_evidence['task_id'], TASK_ID)
        self.assertNotEqual(order.dispatch_evidence['task_id'], DISPATCH_ACK_ID)

    def test_timeout_is_fenced_against_post_retry_and_readonly_recheck_can_confirm(self):
        self.dispatch_timeout, self.task_visible = True, False
        result = self.send_batch()
        self.assertEqual((result['state'], result['dispatch_state'], result['dispatch_attempt']),
                         ('created', 'uncertain', 1))
        self.assertEqual(result['dispatch_blockers'], ['dispatch_readback_required'])
        before = len(self.calls)
        with patch('production.plan_workflow_views.PlanMesServiceTransport', return_value=self.service()):
            response = self.action('send', request_uids=[str(self.req.uid)])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['results'][0]['dispatch_state'], 'uncertain')
        self.assertEqual(response.data['results'][0]['dispatch_blockers'], ['current_daily_pilot_required'])
        self.assertEqual(len(self.calls), before)
        self.task_visible = True
        with override_settings(MES_PLAN_WRITES_ENABLED=False, MES_DAILY_ORDER_MACHINES=[]), \
                patch('production.plan_workflow_views.PlanMesServiceTransport', return_value=self.service()):
            response = self.action('recheck', request_uid=str(self.req.uid))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['dispatch_state'], 'confirmed')
        self.assertEqual(self.paths()[before:], [TASK_PATH, BASE_PATH])
        self.assertEqual(self.paths().count(CREATE_PATH), 1)
        self.assertEqual(self.paths().count(DISPATCH_PATH), 1)

    def test_created_attempt_one_resumes_dispatch_without_recreating_order(self):
        self.mark_created()
        result = self.send_batch()
        self.assertEqual((result['state'], result['attempt'], result['dispatch_state']), ('created', 1, 'confirmed'))
        self.assertNotIn(CREATE_PATH, self.paths())
        self.assertEqual(self.paths().count(DISPATCH_PATH), 1)

    def test_dispatch_info_resource_mismatch_is_blocked_before_write(self):
        self.mark_created()
        self.mutate_info = lambda rows: rows[0]['processInfo']['resourceGroupList'][0]['groupInfoList'][0].update(
            bizCode='DIFFERENT-MACHINE')
        result = dispatch_daily_order(self.req.uid, self.service())
        self.assertEqual(result['dispatch_state'], 'blocked')
        self.assert_dispatch_not_written()

    def test_dispatch_preflight_permission_denial_is_preserved_without_write(self):
        self.mark_created()
        self.response_overrides[INFO_PATH] = synthetic_response({'code': 3500060, 'message': 'private-provider-text'})
        result = dispatch_daily_order(self.req.uid, self.service())
        self.assertEqual((result['dispatch_state'], result['dispatch_blockers']), ('blocked', ['permission_required']))
        self.assertEqual(self.paths().count(INFO_PATH), 1)
        self.assert_dispatch_not_written()
        self.assertNotIn('private-provider-text', str(result))

    def test_dispatch_write_permission_denial_is_rejected_without_readback_or_replay(self):
        self.mark_created()
        self.response_overrides[DISPATCH_PATH] = synthetic_response({'code': 3500060, 'message': 'private-provider-text'})
        result = dispatch_daily_order(self.req.uid, self.service())
        self.assertEqual((result['dispatch_state'], result['dispatch_blockers']), ('rejected', ['permission_required']))
        self.assertEqual(self.paths().count(DISPATCH_PATH), 1)
        self.assertNotIn(TASK_PATH, self.paths())
        before = list(self.calls)
        with self.assertRaises(WorkflowConflict):
            dispatch_daily_order(self.req.uid, self.service())
        self.assertEqual(self.calls, before)
        self.assertNotIn('private-provider-text', str(result))

    def test_dispatch_readback_permission_denial_stays_visible_on_readonly_recheck(self):
        self.mark_created()
        self.response_overrides[TASK_PATH] = synthetic_response({'code': 3500060, 'message': 'private-provider-text'})
        result = dispatch_daily_order(self.req.uid, self.service())
        self.assertEqual((result['dispatch_state'], result['dispatch_blockers']), ('uncertain', ['permission_required']))
        self.assertEqual(self.paths().count(TASK_PATH), 1)
        self.assertEqual(self.paths().count(DISPATCH_PATH), 1)
        before = len(self.calls)
        with override_settings(MES_PLAN_WRITES_ENABLED=False, MES_DAILY_ORDER_MACHINES=[]):
            result = recheck_daily_dispatch(self.req.uid, self.service())
        self.assertEqual((result['dispatch_state'], result['dispatch_blockers']), ('uncertain', ['permission_required']))
        self.assertEqual(self.paths()[before:], [TASK_PATH])
        self.assertNotIn('private-provider-text', str(result))

    def test_dispatch_info_quantity_mismatch_is_blocked_before_write(self):
        self.mark_created()
        self.mutate_info = lambda rows: rows[0]['processInfo']['dispatchedRemainAmount'].update(amount='999')
        result = dispatch_daily_order(self.req.uid, self.service())
        self.assertEqual(result['dispatch_state'], 'blocked')
        self.assert_dispatch_not_written()

    def test_dispatch_info_unit_mismatch_is_blocked_before_write(self):
        self.mark_created()
        self.mutate_info = lambda rows: rows[0]['unit'].update(id=17000000000000999)
        result = dispatch_daily_order(self.req.uid, self.service())
        self.assertEqual(result['dispatch_state'], 'blocked')
        self.assert_dispatch_not_written()

    def test_plan_version_changed_during_reads_blocks_dispatch_reservation(self):
        self.mark_created()
        self.after_info = lambda: self.change_plan_quantity(1200)
        result = dispatch_daily_order(self.req.uid, self.service())
        self.assertEqual(result['dispatch_state'], 'blocked')
        self.assertEqual(result['dispatch_blockers'], ['dispatch_binding_unverified'])
        self.assert_dispatch_not_written()

    def test_legacy_campaign_is_never_dispatched(self):
        self.mark_created()
        self.req.intent.pop('daily_order')
        self.req.save(update_fields=['intent'])
        PlanWorkOrder.objects.filter(pk=self.req.work_order_id).update(approved_snapshot=self.req.intent)
        with self.assertRaises(WorkflowConflict):
            dispatch_daily_order(self.req.uid, self.service())
        self.assert_no_transport()
        self.assert_dispatch_not_written()

    def test_readback_of_mismatching_task_equipment_stays_uncertain_without_retry(self):
        self.mark_created()
        original = self.task
        with patch.object(self, 'task', side_effect=lambda: {**original(), 'equipments': [
            {'id': int(RESOURCE_ID), 'code': 'DIFFERENT-MACHINE'}]}):
            result = dispatch_daily_order(self.req.uid, self.service())
            self.assertEqual(result['dispatch_state'], 'uncertain')
            result = recheck_daily_dispatch(self.req.uid, self.service())
        self.assertEqual(result['dispatch_state'], 'uncertain')
        self.assertEqual(self.paths().count(DISPATCH_PATH), 1)
