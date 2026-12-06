"""Exact public MES shapes exercised through a wholly synthetic transport."""
from copy import deepcopy
from decimal import Decimal
from unittest.mock import patch

from django.test import TransactionTestCase, override_settings
from requests.exceptions import Timeout

from .mes_execution_contract import parse_json_exact
from .models import PlanOrderAction
from .plan_lifecycle import execute_order_action, recheck_action
from .plan_lifecycle_transport import PlanLifecycleTransport
from .plan_workflow import WorkflowConflict, digest
from .plan_workflow_transport import PlanTransportError
from .test_plan_service_transport import (
    APP_TOKEN, ORIGIN, ROUTE_BASE, WORK_ID, PlanServiceFixture, synthetic_response,
)


BASE = '/med/open/v2/work_order/base/_detail'
OUTPUT = '/med/open/v2/work_order/output/_detail'
TASK = '/mfg/open/v2/produce_task/_detail'
TASK_LIST = '/mfg/open/v1/produce_task/_list'
QC = '/quality/open/v1/task/_list'
RECEIPTS = '/mfg/open/v2/progress_report/_list_inbound_record'
START = '/mfg/open/v2/produce_task/_start'
FINISH = '/mfg/open/v2/produce_task/_finish'
CANCEL = '/mfg/open/v1/produce_task/_cancel'
RESUME = '/mfg/open/v2/produce_task/_resume'
CLOSE = '/med/open/v2/work_order/batch_close'
UPDATE = '/med/open/v2/work_order/_update_work_order_base_info'
TASK_ID = '17000000000000008'
TASK_CODE = 'SYNTHETIC-LIFECYCLE-TASK'
RESOURCE_ID = '17000000000000004'
REPORT_ID = 17000000000000031
RECEIPT_ID = 17000000000000041


@override_settings(MES_PLAN_WRITES_ENABLED=True, MES_DAILY_ORDER_MACHINES=['imm01'],
                   MES_PLAN_REVIEWED_CONTRACT=None, MES_TASK_ACTIONS_ENABLED=True)
class PlanLifecycleTransportTests(PlanServiceFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.approve(resource_code=self.plan.machine_name)
        self.prepare()
        self.order = self.req.work_order
        self.order.mes_id = WORK_ID
        self.order.dispatch_state = 'confirmed'
        self.order.dispatch_attempt = 1
        self.setup = self.req.intent['setup']
        self.unit_id = int(self.setup['output_unit_id'])
        self.unit_name = self.setup['output_unit_name']
        self.material_id = 17000000000000005
        self.part = self.req.intent['part_no']
        self.order.dispatch_evidence = {
            'task_id': TASK_ID, 'task_code': TASK_CODE,
            'resource_id': RESOURCE_ID, 'resource_code': self.plan.machine_name,
            'work_order_id': WORK_ID, 'work_order_code': self.order.code,
            'part_no': self.part, 'process_code': self.setup['process_code'],
            'process_num': self.setup['process_num'],
            'planned_start': self.req.contract['payload']['planStartTime'],
            'planned_end': self.req.contract['payload']['planFinishTime'],
            'quantity': self.req.intent['quantity'],
        }
        self.order.save(update_fields=['mes_id', 'dispatch_state', 'dispatch_attempt', 'dispatch_evidence'])
        self.base = super().detail()['data']
        self.base['status'] = {'code': 3}
        self.base['resource'] = {'id': int(RESOURCE_ID), 'code': self.plan.machine_name}
        self.outputs = [self.output_row()]
        self.task_detail = {
            'taskId': int(TASK_ID), 'taskCode': TASK_CODE,
            'relatedWorkOrderId': int(WORK_ID), 'relatedWorkOrderCode': self.order.code,
            'relatedProcessCode': self.setup['process_code'],
            'relatedProcessNum': self.setup['process_num'], 'taskStatus': {'code': 2},
            'workOrderMainOutputMaterial': {'id': self.material_id, 'code': self.part},
            'equipments': [{'id': int(RESOURCE_ID), 'code': self.plan.machine_name}],
            'planStartTime': self.base['plannedStartTime'], 'planEndTime': self.base['plannedFinishTime'],
        }
        self.task_rows = [{
            'taskId': int(TASK_ID), 'taskCode': TASK_CODE,
            'workOrderId': int(WORK_ID), 'workOrderCode': self.order.code,
            'processCode': self.setup['process_code'], 'taskStatus': {'code': 2},
            'progressReportOpenVO': {
                'lineId': 17000000000000009,
                'materialInfo': {'baseInfo': {'id': self.material_id, 'code': self.part}},
                'plannedAmount': {'amount': Decimal('1000'), 'unit': self.unit()},
            },
        }]
        self.qc_rows = {3: [self.qc_row(3)], 5: [self.qc_row(5)]}
        self.qc_total = {}
        self.receipt_rows = []
        self.response_overrides = {}
        self.write_response = synthetic_response({'code': 200, 'needCheck': 0, 'data': {}})
        self.write_exception = None

    def unit(self):
        return {'id': self.unit_id, 'name': self.unit_name, 'code': 'SYNTHETIC-EA'}

    def amount(self, value):
        return {'amount': Decimal(str(value)), 'unitId': self.unit_id, 'unitName': self.unit_name}

    def output_row(self, *, main=1, material_id=None, part=None, reported='0'):
        return {
            'id': 17000000000000009 + (0 if main else 1), 'main': main,
            'materialId': material_id or self.material_id,
            'material': {'baseInfo': {'id': material_id or self.material_id, 'code': part or self.part}},
            'unitId': self.unit_id, 'unitName': self.unit_name,
            'plannedAmount': self.amount('1000'), 'totalHoldAmount': self.amount(reported),
            'qualifiedHoldAmount': self.amount(reported), 'disqualifiedHoldAmount': self.amount('0'),
            'warehousedAmount': self.amount('0'),
        }

    def qc_row(self, kind, *, status=2, result=1):
        return {
            'id': 17000000000000020 + kind, 'code': f'SYNTHETIC-QC-{kind}',
            'workOrderId': int(WORK_ID), 'workOrderCode': self.order.code,
            'produceTaskId': int(TASK_ID), 'produceTaskCode': TASK_CODE,
            'materialId': self.material_id, 'materialCode': self.part,
            'checkType': {'code': kind}, 'status': {'code': status},
            'inspectionResult': {'code': result},
        }

    def receipt_row(self, *, execute_type=3):
        return {
            'progressReportId': REPORT_ID,
            'inboundRecord': {
                'inboundOrderRecordId': RECEIPT_ID, 'inventoryElementId': 17000000000000051,
                'materialId': self.material_id, 'reportRecordIds': [REPORT_ID],
                'amount': {'amount': {'amount': '10.125', 'unit': self.unit()}},
                'executeType': {'code': execute_type}, 'qcStatus': {'code': 1},
                'operator': {'id': 17000000000000061}, 'operateTime': 1796601600000,
                'storageLocation': {'storage': {'id': 17000000000000071},
                                    'warehouse': {'id': 17000000000000072}},
            },
        }

    def service(self, *, actor=None, sender=None):
        return PlanLifecycleTransport(origin=ORIGIN, actor_id=(actor or self.user).pk,
            token_provider=self.token_provider, sender=sender or self.sender)

    def sender(self, url, **kwargs):
        path = url.removeprefix(ORIGIN + ROUTE_BASE)
        payload = parse_json_exact(kwargs['data'])
        self.assertFalse(kwargs['allow_redirects'])
        self.assertEqual(kwargs['headers']['Content-Type'], 'application/json')
        self.assertIn(kwargs['params']['access_token'], (APP_TOKEN, 'SYNTHETIC-SERVICE-APP-REFRESHED'))
        self.calls.append({'path': path, 'payload': payload})
        if path in self.response_overrides:
            return self.response_overrides[path]
        if path in (START, FINISH, CANCEL, RESUME, CLOSE, UPDATE):
            if self.write_exception:
                raise self.write_exception
            return self.write_response
        if path in (BASE, OUTPUT):
            self.assertEqual(payload, {'workOrderId': int(WORK_ID), 'workOrderCode': self.order.code,
                                       'warehouseFlag': False})
            data = self.base if path == BASE else self.outputs
        elif path == TASK:
            self.assertTrue(payload in ({'taskId': int(TASK_ID)}, {'taskCode': TASK_CODE}))
            data = self.task_detail
        elif path == TASK_LIST:
            self.assertEqual(payload['workOrderIdList'], [int(WORK_ID)])
            self.assertEqual(payload.get('taskIdList', [int(TASK_ID)]), [int(TASK_ID)])
            self.assertNotIn('taskIds', payload)
            page, size = payload['page'], payload['size']
            rows = self.task_rows
            if 'taskIdList' in payload:
                rows = [row for row in rows if row['taskId'] in payload['taskIdList']]
            data = {'page': page, 'total': len(rows), 'list': rows[(page - 1) * size:page * size]}
        elif path == QC:
            self.assertEqual(payload['workOrderIds'], [int(WORK_ID)])
            kind, page, size = payload['checkType'], payload['page'], payload['size']
            self.assertIn(kind, (3, 5))
            self.assertLessEqual(size, 25)
            self.assertLessEqual(page, 2)
            rows = self.qc_rows[kind]
            data = {'page': page, 'total': self.qc_total.get(kind, len(rows)),
                    'list': rows[(page - 1) * size:page * size]}
        elif path == RECEIPTS:
            self.assertEqual(payload, {'ids': [REPORT_ID]})
            data = self.receipt_rows
        else:
            self.fail(f'Unexpected synthetic lifecycle route: {path}')
        return synthetic_response({'code': 200, 'needCheck': 0, 'data': deepcopy(data)})

    def test_official_output_and_task_shapes_preserve_exact_decimal_quantities(self):
        self.outputs[0]['plannedAmount'] = self.amount('1000.125')
        self.outputs[0]['totalHoldAmount'] = self.amount('10.125')
        self.outputs[0]['warehousedAmount'] = self.amount('9.125')
        self.task_rows[0]['progressReportOpenVO']['plannedAmount']['amount'] = Decimal('1000.125')
        result = self.service().read_core(self.order)
        self.assertEqual((result['order_status'], result['task_status']), (3, 2))
        self.assertEqual((result['task_id'], result['task_code']), (TASK_ID, TASK_CODE))
        for key, expected in [('planned_quantity', '1000.125'), ('task_planned_quantity', '1000.125'),
                              ('reported_quantity', '10.125'), ('inbound_quantity', '9.125')]:
            self.assertEqual(Decimal(str(result[key])), Decimal(expected))
        self.assertFalse(result['all_outputs_zero_report'])

    def test_update_confirmation_checks_the_bound_task_amount_after_the_order_amount(self):
        self.outputs[0]['plannedAmount'] = self.amount('1200.125')
        for task_amount, verification, warnings in (
            ('1200.1250', 'matched', []),
            ('1000.125', 'mismatch', ['task_quantity_not_updated']),
        ):
            with self.subTest(verification=verification):
                self.task_rows[0]['progressReportOpenVO']['plannedAmount']['amount'] = Decimal(task_amount)
                self.calls.clear()
                result = self.service().read_core(self.order, quantity_readback='1200.125')
                self.assertEqual(result['planned_quantity'], '1200.125')
                self.assertEqual(Decimal(result['task_planned_quantity']), Decimal(task_amount))
                self.assertEqual(result['task_quantity_verification'], verification)
                self.assertEqual(result['task_quantity_source'], 'bound_task_list')
                self.assertEqual(result['warnings'], warnings)
                self.assertEqual(self.paths(), [BASE, OUTPUT, TASK, TASK_LIST])
                self.assertEqual(self.calls[-1]['payload'], {'page': 1, 'size': 25,
                    'workOrderIdList': [int(WORK_ID)], 'taskIdList': [int(TASK_ID)]})

    def test_update_confirmation_skips_task_read_when_order_quantity_is_not_observed(self):
        result = self.service().read_core(self.order, quantity_readback='1200.125')
        self.assertEqual(result['planned_quantity'], '1000')
        self.assertNotIn('task_quantity_verification', result)
        self.assertEqual(self.paths(), [BASE, OUTPUT])

    def test_update_confirmation_preserves_independent_order_read_when_task_is_unverified(self):
        self.outputs[0]['plannedAmount'] = self.amount('1200.125')
        initial_detail, initial_rows = deepcopy(self.task_detail), deepcopy(self.task_rows)
        for failure in ('detail_denied', 'foreign_material', 'missing_amount', 'wrong_unit'):
            with self.subTest(failure=failure):
                self.task_detail, self.task_rows = deepcopy(initial_detail), deepcopy(initial_rows)
                self.response_overrides.clear()
                progress = self.task_rows[0]['progressReportOpenVO']
                if failure == 'detail_denied':
                    self.response_overrides[TASK] = synthetic_response({'code': 3500060})
                elif failure == 'foreign_material':
                    progress['materialInfo']['baseInfo']['code'] = 'OTHER-PART'
                elif failure == 'missing_amount':
                    del progress['plannedAmount']
                else:
                    progress['plannedAmount']['unit']['id'] = self.unit_id + 1
                result = self.service().read_core(self.order, quantity_readback='1200.125')
                self.assertEqual(result['planned_quantity'], '1200.125')
                self.assertIsNone(result['task_planned_quantity'])
                self.assertEqual(result['task_quantity_verification'], 'unverified')
                self.assertEqual(result['warnings'], ['task_quantity_unverified'])
                self.assertNotIn('task_quantity_source', result)

    def test_read_only_quantity_recheck_records_mismatch_without_resending(self):
        self.outputs[0]['plannedAmount'] = self.amount('1200.125')
        record = PlanOrderAction.objects.create(
            order=self.order, kind='update_quantity', business_date=self.plan.plan_date,
            actor=self.user, state='uncertain', attempt=1, dedupe_key='synthetic-quantity-recheck',
            intent={'order_version': self.order.version, 'order_digest': digest(self.order.approved_snapshot),
                    'wanted': {**self.order.approved_snapshot, 'quantity': '1200.125'}},
            evidence={'reservation': 'synthetic', 'code': 'lifecycle_readback_required'},
        )
        result = recheck_action(record, self.user.pk, transport_factory=lambda **_: self.service())
        record.refresh_from_db()
        self.assertEqual(result['state'], 'confirmed')
        self.assertEqual(result['warnings'], ['task_quantity_not_updated'])
        self.assertEqual(record.evidence['after']['task_planned_quantity'], '1000')
        self.assertEqual(record.evidence['after']['task_quantity_verification'], 'mismatch')
        self.assertEqual(record.order.approved_snapshot['quantity'], '1200.125')
        self.assertEqual(self.paths(), [BASE, OUTPUT, TASK, TASK_LIST])

    def test_quantity_write_confirms_order_and_records_task_plan_without_redispatch(self):
        def sender(url, **kwargs):
            response = self.sender(url, **kwargs)
            if url.endswith(UPDATE):
                self.outputs[0]['plannedAmount'] = self.amount('1200.125')
            return response

        day = self.plan.plan_date
        with patch('production.plan_lifecycle.business_date', return_value=day):
            result = execute_order_action(self.order, 'update_quantity', self.user.pk, 'SYNTHETIC quantity change',
                context={'date': day.isoformat(), 'mode': 'quantity'},
                wanted={**self.order.approved_snapshot, 'quantity': '1200.125'},
                transport_factory=lambda **_: self.service(sender=sender))
        action = PlanOrderAction.objects.get(pk=result['action_uid'])
        self.assertEqual((result['state'], action.attempt), ('confirmed', 1))
        self.assertEqual(result['warnings'], ['task_quantity_not_updated'])
        self.assertEqual(action.evidence['after']['task_planned_quantity'], '1000')
        self.assertEqual(action.evidence['after']['task_quantity_verification'], 'mismatch')
        self.assertEqual(self.paths(), [BASE, OUTPUT, TASK, TASK_LIST, UPDATE, BASE, OUTPUT, TASK, TASK_LIST])

    def task_history(self, statuses):
        return [{**deepcopy(self.task_rows[0]), 'taskId': int(TASK_ID) + index,
                 'taskCode': TASK_CODE if index == 0 else f'SYNTHETIC-TASK-{index}',
                 'taskStatus': {'code': status}} for index, status in enumerate(statuses)]

    def test_close_reads_every_task_without_selected_task_filter_including_second_page(self):
        self.task_rows = self.task_history([4] * 25 + [1])
        result = self.service().read_close_state(self.order)
        self.assertFalse(result['all_tasks_final'])
        self.assertEqual((result['task_count'], result['pending_task_count']), (26, 1))
        self.assertEqual(result['warnings'], ['waiting_tasks_block_close'])
        self.assertEqual([row['payload']['page'] for row in self.calls], [1, 2])
        self.assertTrue(all(row['path'] == TASK_LIST and 'taskIdList' not in row['payload'] for row in self.calls))

    def test_close_accepts_only_complete_final_four_or_five_states(self):
        for statuses, final, warning in (([4, 5], True, None), ([5], True, None),
                ([4, 2], False, 'unfinished_tasks_block_close'), ([4, 3], False, 'unfinished_tasks_block_close')):
            with self.subTest(statuses=statuses):
                self.task_rows = self.task_history(statuses)
                result = self.service().read_close_state(self.order)
                self.assertIs(result['all_tasks_final'], final)
                self.assertEqual(result['warnings'], [warning] if warning else [])

    def test_close_rejects_empty_truncated_duplicate_foreign_unknown_and_missing_main_task(self):
        original = deepcopy(self.task_rows)
        cases = [[], self.task_history([4] * 51), original + deepcopy(original),
            [{**original[0], 'workOrderId': int(WORK_ID) + 1}],
            [{**original[0], 'workOrderCode': 'FOREIGN'}],
            [{**original[0], 'taskStatus': {'code': None}}],
            [{**original[0], 'taskStatus': {'code': 6}}],
            [{**original[0], 'taskStatus': {'code': True}}],
            [{**original[0], 'taskId': int(TASK_ID) + 1}]]
        for rows in cases:
            with self.subTest(rows=len(rows)):
                self.task_rows = rows
                with self.assertRaises(PlanTransportError) as raised:
                    self.service().read_close_state(self.order)
                self.assertEqual(raised.exception.code, 'task_closure_unverified')

    def test_close_rejects_page_total_change_or_short_page(self):
        self.task_rows = self.task_history([4] * 26)
        for changed in (25, 27):
            def changed_page(url, **kwargs):
                payload = parse_json_exact(kwargs['data'])
                if payload['page'] == 2:
                    return synthetic_response({'code': 200, 'data': {'page': 2, 'total': changed,
                        'list': self.task_rows[25:]}})
                return self.sender(url, **kwargs)
            with self.subTest(total=changed), self.assertRaises(PlanTransportError) as raised:
                self.service(sender=changed_page).read_close_state(self.order)
            self.assertEqual(raised.exception.code, 'task_closure_unverified')

    def test_tracking_warns_about_pending_secondary_task_even_when_selected_task_finished(self):
        self.task_rows = self.task_history([4, 1])
        result = self.service().read_snapshot(self.order)
        self.assertEqual(result['task_status'], 4)
        self.assertFalse(result['all_tasks_final'])
        self.assertIn('waiting_tasks_block_close', result['warnings'])
        self.assertNotIn(TASK, self.paths())

    def test_close_permission_failure_is_preserved_without_retry(self):
        self.response_overrides[TASK_LIST] = synthetic_response({'code': 3500060, 'subCode': 'URL_NO_PERMISSION'})
        with self.assertRaises(PlanTransportError) as raised:
            self.service().read_close_state(self.order)
        self.assertEqual(raised.exception.code, 'permission_required')
        self.assertEqual(self.paths(), [TASK_LIST])

    def test_every_output_explicit_zero_is_required_for_zero_report_proof(self):
        self.assertTrue(self.service().read_core(self.order)['all_outputs_zero_report'])
        self.outputs.append(self.output_row(main=0, material_id=self.material_id + 1,
                                            part='SYNTHETIC-SECONDARY', reported='0.125'))
        result = self.service().read_core(self.order)
        self.assertFalse(result['all_outputs_zero_report'])

    def test_missing_null_and_invalid_report_amount_are_unknown_not_zero(self):
        original = deepcopy(self.outputs[0])
        for value in [None, {}, {'amount': None}, {'amount': 'not-a-number'}, {'amount': True}]:
            with self.subTest(value=value):
                self.outputs[0] = deepcopy(original)
                self.outputs[0]['totalHoldAmount'] = value
                result = self.service().read_core(self.order)
                self.assertIsNone(result['reported_quantity'])
                self.assertFalse(result['all_outputs_zero_report'])
                self.assertIn('output_quantity_unverified', result['warnings'])
        self.outputs[0] = deepcopy(original)
        del self.outputs[0]['totalHoldAmount']
        self.assertFalse(self.service().read_core(self.order)['all_outputs_zero_report'])

    def test_zero_qualified_amount_does_not_hide_nonzero_total_report(self):
        self.outputs[0]['totalHoldAmount'] = self.amount('2')
        self.outputs[0]['qualifiedHoldAmount'] = self.amount('0')
        self.outputs[0]['disqualifiedHoldAmount'] = self.amount('2')
        self.assertFalse(self.service().read_core(self.order)['all_outputs_zero_report'])

    def test_invalid_optional_amount_unit_is_unknown_not_a_core_identity_failure(self):
        for unit in (None, 'not-an-id', True):
            with self.subTest(unit=unit):
                self.outputs[0]['totalHoldAmount'] = {**self.amount('0'), 'unitId': unit}
                result = self.service().read_core(self.order)
                self.assertIsNone(result['reported_quantity'])
                self.assertFalse(result['all_outputs_zero_report'])
                self.assertIn('output_quantity_unverified', result['warnings'])

    def test_empty_outputs_and_duplicate_main_output_reject_core(self):
        original = deepcopy(self.outputs)
        for rows in [[], original + deepcopy(original)]:
            with self.subTest(rows=rows):
                self.outputs = rows
                with self.assertRaises(PlanTransportError):
                    self.service().read_core(self.order)

    def test_core_rejects_mismatched_work_order_task_process_and_resource(self):
        original_base, original_task = deepcopy(self.base), deepcopy(self.task_detail)
        mutations = [
            lambda: self.base.update(code='OTHER-WO'),
            lambda: self.base.update(id=int(WORK_ID) + 1),
            lambda: self.task_detail.update(taskId=int(TASK_ID) + 1),
            lambda: self.task_detail.update(taskCode='OTHER-TASK'),
            lambda: self.task_detail.update(relatedWorkOrderId=int(WORK_ID) + 1),
            lambda: self.task_detail.update(relatedWorkOrderCode='OTHER-WO'),
            lambda: self.task_detail.update(relatedProcessCode='OTHER-PROCESS'),
            lambda: self.task_detail.update(relatedProcessNum='OTHER-NUM'),
            lambda: self.task_detail['workOrderMainOutputMaterial'].update(code='OTHER-PART'),
            lambda: self.task_detail.update(equipments=[{'id': int(RESOURCE_ID) + 1}]),
            lambda: self.task_detail.update(equipments=[{'id': int(RESOURCE_ID), 'code': 'OTHER-MACHINE'}]),
        ]
        for index, mutate in enumerate(mutations):
            with self.subTest(index=index):
                self.base, self.task_detail = deepcopy(original_base), deepcopy(original_task)
                mutate()
                with self.assertRaises(PlanTransportError):
                    self.service().read_core(self.order)

    def test_output_material_identity_must_match_the_approved_part(self):
        self.outputs[0]['material']['baseInfo']['code'] = 'OTHER-PART'
        with self.assertRaises(PlanTransportError):
            self.service().read_core(self.order)

    def test_task_list_cannot_supply_another_tasks_planned_quantity(self):
        self.task_rows[0]['taskId'] = int(TASK_ID) + 1
        with self.assertRaises(PlanTransportError):
            self.service().read_core(self.order)

    def test_complete_qc_snapshot_counts_finished_tasks_and_reports_first_result(self):
        self.qc_rows[5].append({**self.qc_row(5, status=1, result=3), 'id': 17000000000000099})
        result = self.service().read_snapshot(self.order)
        self.assertEqual(result['first_qc']['state'], 'passed')
        self.assertEqual((result['first_qc']['done'], result['first_qc']['total']), (1, 1))
        self.assertEqual(result['patrol'], {'done': 1, 'total': 2})
        self.assertNotIn(RECEIPTS, self.paths())

    def test_tracking_snapshot_uses_only_allowed_list_based_routes(self):
        self.response_overrides[TASK] = synthetic_response({'code': 3500060, 'message': 'private-provider-text'})
        self.receipt_rows = [self.receipt_row()]
        result = self.service().read_snapshot(self.order, report_ids=(REPORT_ID,))
        self.assertEqual((result['task_id'], result['task_code'], result['task_status']), (TASK_ID, TASK_CODE, 2))
        self.assertEqual(set(self.paths()), {BASE, OUTPUT, TASK_LIST, QC, RECEIPTS})
        self.assertNotIn(TASK, self.paths())
        self.assertTrue(result['inbound_record_verified'])
        self.assertNotIn('permission_required', result['warnings'])

    def test_write_preflight_core_still_requires_task_detail_permission_without_list_fallback(self):
        self.response_overrides[TASK] = synthetic_response({'code': 3500060, 'message': 'private-provider-text'})
        with self.assertRaises(PlanTransportError) as error:
            self.service().read_core(self.order)
        self.assertEqual(error.exception.code, 'permission_required')
        self.assertEqual(self.paths(), [BASE, OUTPUT, TASK])
        self.assertNotIn('private-provider-text', str(error.exception))

    def test_tracking_list_identity_mismatch_leaves_task_unknown_and_keeps_work_order_metrics(self):
        original = deepcopy(self.task_rows)
        mutations = [
            lambda row: row.update(taskId=int(TASK_ID) + 1),
            lambda row: row.update(taskCode='OTHER-TASK'),
            lambda row: row.update(workOrderId=int(WORK_ID) + 1),
            lambda row: row.update(workOrderCode='OTHER-WO'),
            lambda row: row.update(processCode='OTHER-PROCESS'),
            lambda row: row['progressReportOpenVO']['materialInfo']['baseInfo'].update(id=self.material_id + 1),
            lambda row: row['progressReportOpenVO']['materialInfo']['baseInfo'].update(code='OTHER-PART'),
        ]
        for index, mutate in enumerate(mutations):
            with self.subTest(index=index):
                self.task_rows = deepcopy(original)
                mutate(self.task_rows[0])
                self.calls.clear()
                result = self.service().read_snapshot(self.order)
                self.assertIsNone(result['task_status'])
                self.assertIsNone(result['task_id'])
                self.assertEqual(result['order_status'], 3)
                self.assertEqual(Decimal(result['planned_quantity']), Decimal('1000'))
                self.assertIn('task_state_unverified', result['warnings'])
                self.assertNotIn(TASK, self.paths())

    def test_tracking_task_amount_mismatch_or_unknown_is_not_zero_or_silently_equal(self):
        for amount, expected in (({'amount': Decimal('999'), 'unit': self.unit()}, '999'),
                                 ({'amount': None, 'unit': self.unit()}, None),
                                 ({'amount': Decimal('0'), 'unit': {'id': self.unit_id + 1}}, None)):
            with self.subTest(amount=amount):
                self.task_rows[0]['progressReportOpenVO']['plannedAmount'] = amount
                result = self.service().read_snapshot(self.order)
                self.assertEqual(result['task_status'], 2)
                self.assertEqual(result['task_planned_quantity'], expected)
                self.assertIn('task_quantity_mismatch', result['warnings'])

    def test_tracking_task_list_denial_is_distinct_without_task_detail_or_retries(self):
        self.response_overrides[TASK_LIST] = synthetic_response({'code': 3500060, 'message': 'private-provider-text'})
        result = self.service().read_snapshot(self.order)
        self.assertIsNone(result['task_status'])
        self.assertIsNone(result['task_planned_quantity'])
        self.assertEqual(result['order_status'], 3)
        self.assertTrue({'permission_required', 'task_state_unverified'} <= set(result['warnings']))
        self.assertEqual(self.paths().count(TASK_LIST), 1)
        self.assertNotIn(TASK, self.paths())
        self.assertNotIn('private-provider-text', str(result))

    def test_qc_permission_denial_stops_before_second_qc_request(self):
        self.response_overrides[QC] = synthetic_response({'code': 3500060, 'message': 'private-provider-text'})
        result = self.service().read_snapshot(self.order)
        self.assertIsNone(result['first_qc'])
        self.assertIsNone(result['patrol'])
        self.assertEqual(result['task_status'], 2)
        self.assertTrue({'permission_required', 'qc_incomplete'} <= set(result['warnings']))
        self.assertEqual([row['payload']['checkType'] for row in self.calls if row['path'] == QC], [3])
        self.assertNotIn('private-provider-text', str(result))

    def test_incomplete_qc_denominator_is_not_presented_as_complete(self):
        self.qc_total[5] = 51
        result = self.service().read_snapshot(self.order)
        self.assertIsNone(result['patrol'])
        self.assertIn('qc_incomplete', result['warnings'])
        self.assertLessEqual(sum(call['path'] == QC and call['payload']['checkType'] == 5
                                 for call in self.calls), 2)

    def test_qc_wrong_work_order_is_unknown_without_destroying_core_observation(self):
        self.qc_rows[3][0]['workOrderId'] = int(WORK_ID) + 1
        result = self.service().read_snapshot(self.order)
        self.assertIsNone(result['first_qc'])
        self.assertEqual(result['order_status'], 3)
        self.assertIn('qc_incomplete', result['warnings'])

    def test_exact_report_linked_receipt_verifies_inbound(self):
        self.receipt_rows = [self.receipt_row()]
        result = self.service().read_snapshot(self.order, report_ids=(REPORT_ID,))
        self.assertTrue(result['inbound_record_verified'])

    def test_duplicate_receipt_rows_cannot_confirm_completion(self):
        row = self.receipt_row()
        self.receipt_rows = [row, deepcopy(row)]
        result = self.service().read_snapshot(self.order, report_ids=(REPORT_ID,))
        self.assertFalse(result['inbound_record_verified'])
        self.assertTrue(result['warnings'])

    def test_reversal_receipt_cannot_confirm_production_inbound(self):
        row = self.receipt_row(execute_type=4)
        row['inboundRecord']['linkedOpId'] = RECEIPT_ID - 1
        self.receipt_rows = [row]
        result = self.service().read_snapshot(self.order, report_ids=(REPORT_ID,))
        self.assertFalse(result['inbound_record_verified'])

    def test_receipt_wrong_report_material_or_unit_is_unverified(self):
        for field in ('report', 'material', 'unit'):
            with self.subTest(field=field):
                row = self.receipt_row()
                if field == 'report':
                    row['inboundRecord']['reportRecordIds'] = [REPORT_ID + 1]
                elif field == 'material':
                    row['inboundRecord']['materialId'] = self.material_id + 1
                else:
                    row['inboundRecord']['amount']['amount']['unit']['id'] = self.unit_id + 1
                self.receipt_rows = [row]
                self.assertFalse(self.service().read_snapshot(self.order,
                    report_ids=(REPORT_ID,))['inbound_record_verified'])

    def test_empty_pilot_blocks_every_writer_before_token_or_network(self):
        requests = [
            ('start', {'taskId': int(TASK_ID)}),
            ('finish', {'taskId': int(TASK_ID), 'operateTime': 1796601600000}),
            ('close', {'workOrderCodeList': [self.order.code], 'operateReason': 'SYNTHETIC shift'}),
            ('update_quantity', {'workOrderUpdatePlanTimeList': [
                {'code': self.order.code, 'plannedAmount': '1200.125'}]}),
        ]
        with override_settings(MES_DAILY_ORDER_MACHINES=[]):
            for kind, payload in requests:
                with self.subTest(kind=kind), self.assertRaises((WorkflowConflict, PlanTransportError)):
                    self.service().write_action(kind, payload, self.plan.machine_name)
        self.assert_no_transport()

    def test_finish_sends_required_time_without_force_or_weak_rule_bypass(self):
        payload = {'taskId': int(TASK_ID), 'operateTime': 1796601600000}
        self.service().write_action('finish', payload, self.plan.machine_name)
        self.assertEqual(self.calls, [{'path': FINISH, 'payload': payload}])

    def test_finish_rejects_missing_time_force_and_weak_rule_keys(self):
        for payload in [
            {'taskId': int(TASK_ID)}, {'taskId': int(TASK_ID), 'operateTime': 0},
            {'taskId': int(TASK_ID), 'operateTime': 1796601600000, 'forceFinish': True},
            {'taskId': int(TASK_ID), 'operateTime': 1796601600000, 'skipWeakControlRule': ['SKIP_LOT_CONTROL']},
        ]:
            with self.subTest(payload=payload), self.assertRaises((WorkflowConflict, PlanTransportError)):
                self.service().write_action('finish', payload, self.plan.machine_name)
        self.assert_no_transport()

    def test_cancel_resume_and_explicit_force_each_send_once_with_exact_payload(self):
        task = {'taskId': int(TASK_ID)}
        timed = {**task, 'operateTime': 1796601600000}
        for kind, path, payload in (('cancel', CANCEL, task), ('resume', RESUME, timed),
                                    ('force_finish', FINISH, {**timed, 'forceFinish': True})):
            with self.subTest(kind=kind):
                service = self.service()
                service.write_action(kind, payload, self.plan.machine_name)
                self.assertEqual(self.calls[-1], {'path': path, 'payload': payload})
                sent_count = len(self.calls)
                with self.assertRaises(WorkflowConflict):
                    service.write_action(kind, payload, self.plan.machine_name)
                self.assertEqual(len(self.calls), sent_count)
        with self.assertRaises(PlanTransportError):
            self.service().write_action('force_finish', {**timed, 'forceFinish': 1}, self.plan.machine_name)

    def test_finish_semantic_errors_distinguish_material_review_from_weak_confirmation_and_permission(self):
        payload = {'taskId': int(TASK_ID), 'operateTime': 1796601600000}
        cases = (
            ({'code': 1500159, 'needCheck': 0}, 'material_input_required'),
            ({'code': 1500159, 'needCheck': 1}, 'mes_confirmation_required'),
            ({'code': 200, 'needCheck': 1}, 'mes_confirmation_required'),
            ({'code': 3500060, 'needCheck': 1}, 'permission_required'),
        )
        for body, code in cases:
            with self.subTest(code=code):
                self.write_response = synthetic_response({**body, 'message': 'synthetic unavailable details'})
                before = len(self.calls)
                with self.assertRaises(PlanTransportError) as raised:
                    self.service().write_action('finish', payload, self.plan.machine_name)
                self.assertEqual(raised.exception.code, code)
                self.assertNotIn('synthetic unavailable', str(raised.exception))
                self.assertEqual(self.paths()[before:], [FINISH])

    def test_exact_close_rejection_preserves_only_sanitized_failed_reason(self):
        for code in (self.order.code, 'WJ-SYNTHETIC-OTHER'):
            with self.subTest(code=code):
                self.write_response = synthetic_response({'code': 200, 'needCheck': 0, 'data': {'failAmount': 1,
                    'failResults': [{'workOrderCode': code,
                                     'failedReason': '任务未完工 access_token=synthetic-private\nhttps://invalid.test/x'}]}})
                with self.assertRaises(PlanTransportError) as raised:
                    self.service().write_action('close', {'workOrderCodeList': [self.order.code],
                                                          'operateReason': 'SYNTHETIC'}, self.plan.machine_name)
                if code == self.order.code:
                    self.assertEqual(raised.exception.code, 'close_rejected')
                    self.assertEqual(raised.exception.failed_reason, '任务未完工 [redacted] [redacted]')
                else:
                    self.assertEqual(raised.exception.code, 'close_readback_unverified')

    def test_finalize_uses_task_report_quantity_independently_of_order_output(self):
        self.outputs[0]['totalHoldAmount'] = self.amount('12')
        self.task_rows[0]['progressReportOpenVO']['alreadyReportedAmount'] = {'amount': Decimal('0'), 'unit': self.unit()}
        service = self.service()
        [target] = service.read_finalize_tasks(self.order)
        before = service.read_finalize_task(self.order, target)
        self.assertEqual((before['task_status'], before['reported_quantity']), (2, '0'))
        self.task_rows[0]['progressReportOpenVO']['alreadyReportedAmount']['unit']['id'] += 1
        self.assertIsNone(service.read_finalize_task(self.order, target)['reported_quantity'])
        self.task_detail['taskStatus']['code'] = 4
        calls = len(self.calls)
        self.assertEqual(service.read_finalize_task(self.order, before, verify_report=False)['task_status'], 4)
        self.assertEqual(self.paths()[calls:], [TASK])

    def test_finalize_sibling_uses_its_own_process_and_rejects_other_machine_or_moved_task(self):
        sibling_id, sibling_code = int(TASK_ID) + 1, 'SYNTHETIC-SIBLING'
        sibling = deepcopy(self.task_rows[0])
        sibling.update(taskId=sibling_id, taskCode=sibling_code, processCode='SIBLING', processNum='process-2')
        self.task_rows.append(sibling)
        sibling_detail = {**self.task_detail, 'taskId': sibling_id, 'taskCode': sibling_code,
                          'relatedProcessCode': 'SIBLING', 'relatedProcessNum': 'process-2'}
        self.response_overrides[TASK] = synthetic_response({'code': 200, 'data': sibling_detail})
        service = self.service()
        primary, target = service.read_finalize_tasks(self.order)
        self.assertEqual((primary['task_id'], target['task_id']), (TASK_ID, str(sibling_id)))
        self.assertEqual(service.read_finalize_task(self.order, target, verify_report=False)['process_code'], 'SIBLING')
        for update in ({'equipments': [{'id': int(RESOURCE_ID) + 1}]},
                       {'relatedProcessCode': 'MOVED'}, {'relatedWorkOrderCode': 'WJ-SYNTHETIC-OTHER'}):
            with self.subTest(update=update):
                self.response_overrides[TASK] = synthetic_response({'code': 200, 'data': {**sibling_detail, **update}})
                with self.assertRaises(PlanTransportError):
                    service.read_finalize_task(self.order, target, verify_report=False)

    def test_verified_undispatched_order_can_have_no_tasks(self):
        self.task_rows = []
        self.order.dispatch_evidence = {}
        self.order.dispatch_state = 'not_sent'
        self.assertEqual(self.service().read_finalize_tasks(self.order), [])
        self.assertTrue(self.service().read_close_state(self.order)['all_tasks_final'])
        self.order.dispatch_state = 'uncertain'
        with self.assertRaises(PlanTransportError):
            self.service().read_close_state(self.order)

    def test_quantity_update_preserves_decimal_string_and_rejects_time_change(self):
        row = {'code': self.order.code, 'plannedAmount': '1200.125'}
        self.service().write_action('update_quantity', {'workOrderUpdatePlanTimeList': [row]},
                                    self.plan.machine_name)
        self.assertEqual(self.calls[0]['payload']['workOrderUpdatePlanTimeList'][0]['plannedAmount'], '1200.125')
        before = len(self.calls)
        with self.assertRaises((WorkflowConflict, PlanTransportError)):
            self.service().write_action('update_quantity', {'workOrderUpdatePlanTimeList': [
                {**row, 'planStartTime': 1796601600000}]}, self.plan.machine_name)
        self.assertEqual(len(self.calls), before)

    def test_write_401_is_not_refreshed_or_retried(self):
        self.write_response = synthetic_response({'code': 401, 'message': 'synthetic expired'}, status=401)
        transport = self.service()
        with self.assertRaises(PlanTransportError):
            transport.write_action('start', {'taskId': int(TASK_ID)}, self.plan.machine_name)
        self.assertEqual(self.paths(), [START])
        self.assertEqual(self.token_requests, [False])
        with self.assertRaises((WorkflowConflict, PlanTransportError)):
            transport.write_action('start', {'taskId': int(TASK_ID)}, self.plan.machine_name)
        self.assertEqual(self.paths(), [START])

    def test_write_timeout_is_not_retried_and_attempt_remains_fenced(self):
        self.write_exception = Timeout('synthetic lost response')
        transport = self.service()
        with self.assertRaises(PlanTransportError):
            transport.write_action('start', {'taskId': int(TASK_ID)}, self.plan.machine_name)
        self.assertEqual(self.paths(), [START])
        with self.assertRaises((WorkflowConflict, PlanTransportError)):
            transport.write_action('start', {'taskId': int(TASK_ID)}, self.plan.machine_name)
        self.assertEqual(self.paths(), [START])
