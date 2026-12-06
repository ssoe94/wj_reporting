"""Bounded APP reads and one-shot daily-pilot lifecycle writes.

Public contracts: MED 1686645473258376/8365, MFG 1686645473258380/8384,
1681109889053785, 1693449266246504, QUALITY 1681109889047072.
No reporting, inventory writer, force-finish or weak-control bypass exists here.
"""
from datetime import datetime
from decimal import Decimal, InvalidOperation
from time import monotonic

from django.conf import settings

from .mes_execution_contract import mes_id
from .plan_daily_orders import machine_allowed
from .plan_service_transport import BASE_PATH, PlanMesServiceTransport, writes_enabled
from .plan_workflow import WorkflowConflict, decimal_text
from .plan_workflow_transport import PlanTransportError

OUTPUT_PATH = '/med/open/v2/work_order/output/_detail'
TASK_PATH = '/mfg/open/v2/produce_task/_detail'
TASK_LIST_PATH = '/mfg/open/v1/produce_task/_list'
QC_PATH = '/quality/open/v1/task/_list'
RECEIPTS_PATH = '/mfg/open/v2/progress_report/_list_inbound_record'
TRACKING_READ_PATHS = frozenset({BASE_PATH, OUTPUT_PATH, TASK_LIST_PATH, QC_PATH, RECEIPTS_PATH})
LIFECYCLE_READ_BUDGET_SECONDS = 50
ACTION_PATHS = {
    'start': '/mfg/open/v2/produce_task/_start',
    'finish': '/mfg/open/v2/produce_task/_finish',
    'close': '/med/open/v2/work_order/batch_close',
    'update_quantity': '/med/open/v2/work_order/_update_work_order_base_info',
}


def _fail():
    raise PlanTransportError('lifecycle_binding_unverified')


def _id(value):
    try:
        return str(mes_id(value))
    except (ValueError, TypeError):
        _fail()


def _status(value):
    value = value.get('code') if isinstance(value, dict) else None
    return value if type(value) is int else None


def _number(value):
    if type(value) not in (str, int, Decimal):
        return None
    try:
        value = Decimal(value)
        return value if value.is_finite() and 0 <= value <= Decimal('1e25') else None
    except (ValueError, InvalidOperation):
        return None


def _amount(node, unit_id, *, nested_unit=False):
    if not isinstance(node, dict):
        return None
    actual_unit = (node.get('unit') or {}).get('id') if nested_unit and isinstance(node.get('unit'), dict) else node.get('unitId')
    try:
        if actual_unit is None or _id(actual_unit) != str(unit_id):
            return None
    except PlanTransportError:
        return None
    value = _number(node.get('amount'))
    return format(value, 'f') if value is not None else None


def _page(body, page, size=25):
    node = body.get('data')
    if (not isinstance(node, dict) or type(node.get('page')) is not int or node['page'] != page
            or type(node.get('total')) is not int or node['total'] < 0
            or not isinstance(node.get('list'), list)
            or len(node['list']) != min(size, max(0, node['total'] - (page - 1) * size))):
        _fail()
    return node['list'], node['total']


class PlanLifecycleTransport(PlanMesServiceTransport):
    READ_PATHS = PlanMesServiceTransport.READ_PATHS | {OUTPUT_PATH, TASK_LIST_PATH, QC_PATH, RECEIPTS_PATH}
    WRITE_PATHS = frozenset(ACTION_PATHS.values())

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.lifecycle_attempted = False
        self.read_count = 0
        self.read_started = monotonic()
        self.tracking_only = False

    def _post(self, path, payload, *, write=False):
        if self.tracking_only and (write or path not in TRACKING_READ_PATHS):
            raise PlanTransportError('route_not_supported')
        if not write:
            self.read_count += 1
            if self.read_count > 24 or monotonic() - self.read_started >= LIFECYCLE_READ_BUDGET_SECONDS:
                raise PlanTransportError('lifecycle_read_limit')
        return super()._post(path, payload, write=write)

    def write_action(self, kind, payload, machine_name):
        if (kind not in ACTION_PATHS or self.lifecycle_attempted or not writes_enabled()
                or not machine_allowed(machine_name)
                or kind != 'update_quantity' and getattr(settings, 'MES_TASK_ACTIONS_ENABLED', False) is not True):
            raise WorkflowConflict('Daily lifecycle writer is disabled or already attempted.')
        if not isinstance(payload, dict):
            _fail()
        try:
            if kind in ('start', 'finish'):
                if set(payload) != ({'taskId'} if kind == 'start' else {'taskId', 'operateTime'}):
                    _fail()
                _id(payload['taskId'])
                if kind == 'finish' and (type(payload['operateTime']) is not int or payload['operateTime'] <= 0):
                    _fail()
            elif kind == 'close':
                if (set(payload) != {'workOrderCodeList', 'operateReason'}
                        or not isinstance(payload['workOrderCodeList'], list) or len(payload['workOrderCodeList']) != 1
                        or not isinstance(payload['workOrderCodeList'][0], str) or not payload['workOrderCodeList'][0].startswith('WJ-')
                        or not isinstance(payload['operateReason'], str) or not 1 <= len(payload['operateReason'].strip()) <= 200):
                    _fail()
            else:
                rows = payload.get('workOrderUpdatePlanTimeList')
                if set(payload) != {'workOrderUpdatePlanTimeList'} or not isinstance(rows, list) or len(rows) != 1:
                    _fail()
                row = rows[0]
                if (not isinstance(row, dict) or set(row) != {'code', 'plannedAmount'}
                        or not isinstance(row['code'], str) or not row['code'].startswith('WJ-')
                        or not isinstance(row['plannedAmount'], str) or Decimal(decimal_text(row['plannedAmount'])) <= 0):
                    _fail()
        except (KeyError, ValueError, TypeError, InvalidOperation):
            _fail()
        self.lifecycle_attempted = True
        self._write_machine = machine_name
        return self._post(ACTION_PATHS[kind], payload, write=True)

    def read_core(self, order, *, tracking=False):
        intent, expected = order.approved_snapshot, order.dispatch_evidence
        if intent.get('daily_order') is not True or not order.mes_id:
            _fail()
        try:
            setup = intent['setup']
            base = self.read_base(order.code, order.mes_id)
            status = _status(base.get('status'))
            if status not in (1, 2, 3, 4, 5):
                _fail()
            start = int(datetime.fromisoformat(intent['planned_start']).timestamp() * 1000)
            end = int(datetime.fromisoformat(intent['planned_end']).timestamp() * 1000)
            schedule_matches = base.get('plannedStartTime') == start and base.get('plannedFinishTime') == end
            outputs = self._post(OUTPUT_PATH, {'workOrderId': mes_id(order.mes_id),
                'workOrderCode': order.code, 'warehouseFlag': False}).get('data')
            if not isinstance(outputs, list) or not 1 <= len(outputs) <= 20 or any(not isinstance(row, dict) for row in outputs):
                _fail()
            primary = [row for row in outputs if type(row.get('main')) is int and row['main'] == 1]
            if len(primary) != 1:
                _fail()
            primary = primary[0]
            material = primary['material']['baseInfo']
            material_id, unit_id = _id(primary['materialId']), _id(primary['unitId'])
            if (_id(material['id']) != material_id or material.get('code') != intent['part_no']
                    or unit_id != setup['output_unit_id'] or primary.get('unitName') != setup['output_unit_name']):
                _fail()
            quantities = {target: _amount(primary.get(source), unit_id) for source, target in (
                ('plannedAmount', 'planned_quantity'), ('totalHoldAmount', 'reported_quantity'),
                ('warehousedAmount', 'inbound_quantity'))}
            all_reports = [_amount(row.get('totalHoldAmount'), _id(row.get('unitId'))) for row in outputs]
            result = {'order_status': status, 'task_status': None, 'task_id': None, 'task_code': None,
                'task_planned_quantity': None, 'material_id': material_id, 'unit_id': unit_id,
                'schedule_matches': schedule_matches,
                'all_outputs_zero_report': all(value is not None and Decimal(value) == 0 for value in all_reports),
                'warnings': [], **quantities}
            if any(value is None for value in [*quantities.values(), *all_reports]):
                result['warnings'].append('output_quantity_unverified')
            if not schedule_matches:
                result['warnings'].append('schedule_unverified')
            if tracking:
                try:
                    rows = self._order_task_rows(order)
                    state = self._close_state(rows)
                    result.update({key: value for key, value in state.items() if key != 'warnings'})
                    if status != 5:
                        result['warnings'].extend(state['warnings'])
                    if expected.get('task_code'):
                        self._tracking_task(order, result, rows)
                except (PlanTransportError, KeyError, TypeError, ValueError, IndexError) as error:
                    result['warnings'].append('task_state_unverified')
                    result['warnings'].append('task_closure_unverified')
                    if getattr(error, 'code', '') == 'permission_required':
                        result['warnings'].append('permission_required')
                return result
            if not expected.get('task_code'):
                return result
            task = self._post(TASK_PATH, {'taskCode': expected['task_code']}).get('data')
            if (not isinstance(task, dict) or task.get('taskCode') != expected['task_code']
                    or _id(task['relatedWorkOrderId']) != order.mes_id
                    or task.get('relatedWorkOrderCode') != order.code
                    or task.get('relatedProcessCode') != setup['process_code']
                    or task.get('relatedProcessNum') != setup['process_num']
                    or task['workOrderMainOutputMaterial'].get('code') != intent['part_no']
                    or _id(task['workOrderMainOutputMaterial']['id']) != material_id
                    or _status(task.get('taskStatus')) not in (1, 2, 3, 4, 5)):
                _fail()
            equipments = task.get('equipments')
            if (not isinstance(equipments, list) or len(equipments) != 1
                    or _id(equipments[0]['id']) != expected['resource_id']
                    or equipments[0].get('code') not in (None, expected['resource_code'])
                    or expected['resource_code'] != intent['machine_name']):
                _fail()
            task_id = _id(task['taskId'])
            if expected.get('task_id') not in (None, task_id):
                _fail()
            task_rows, total = _page(self._post(TASK_LIST_PATH, {'workOrderIdList': [mes_id(order.mes_id)],
                'taskIdList': [mes_id(task_id)], 'page': 1, 'size': 25}), 1)
            if (total != 1 or _id(task_rows[0]['taskId']) != task_id
                    or task_rows[0].get('taskCode') != expected['task_code']
                    or _id(task_rows[0]['workOrderId']) != order.mes_id
                    or task_rows[0].get('workOrderCode') != order.code):
                _fail()
            task_quantity = _amount((task_rows[0].get('progressReportOpenVO') or {}).get('plannedAmount'), unit_id, nested_unit=True)
            result.update(task_status=_status(task['taskStatus']), task_id=task_id,
                task_code=task['taskCode'], task_planned_quantity=task_quantity)
            if task_quantity is None or quantities['planned_quantity'] is None or Decimal(task_quantity) != Decimal(quantities['planned_quantity']):
                result['warnings'].append('task_quantity_mismatch')
            return result
        except (KeyError, ValueError, TypeError, IndexError, InvalidOperation):
            _fail()

    def _order_task_rows(self, order):
        # Never filter by the selected task: close requires every task in this
        # exact work order, including later sequences and other processes.
        rows, expected_total = [], None
        for page in (1, 2):
            current, total = _page(self._post(TASK_LIST_PATH, {
                'workOrderIdList': [mes_id(order.mes_id)], 'page': page, 'size': 25}), page)
            if not 1 <= total <= 50 or expected_total not in (None, total):
                _fail()
            expected_total = total
            rows.extend(current)
            if len(rows) == total:
                break
        if (any(not isinstance(row, dict) or _id(row.get('workOrderId')) != order.mes_id
                or row.get('workOrderCode') != order.code
                or type(_status(row.get('taskStatus'))) is not int
                or _status(row.get('taskStatus')) not in (1, 2, 3, 4, 5) for row in rows)
                or len(rows) != expected_total
                or len({_id(row.get('taskId')) for row in rows}) != len(rows)):
            _fail()
        expected = order.dispatch_evidence
        if expected.get('task_id') and not any(_id(row['taskId']) == expected['task_id']
                and row.get('taskCode') == expected.get('task_code') for row in rows):
            _fail()
        return rows

    @staticmethod
    def _close_state(rows):
        pending = sum(_status(row['taskStatus']) == 1 for row in rows)
        unfinished = sum(_status(row['taskStatus']) in (2, 3) for row in rows)
        return {'all_tasks_final': not pending and not unfinished, 'task_count': len(rows),
            'pending_task_count': pending, 'unfinished_task_count': unfinished,
            'warnings': (['waiting_tasks_block_close'] if pending else [])
                + (['unfinished_tasks_block_close'] if unfinished else [])}

    def read_close_state(self, order):
        try:
            return self._close_state(self._order_task_rows(order))
        except (PlanTransportError, KeyError, TypeError, ValueError, IndexError) as error:
            code = 'permission_required' if getattr(error, 'code', '') == 'permission_required' else 'task_closure_unverified'
            raise PlanTransportError(code) from None

    def _tracking_task(self, order, result, rows):
        expected, intent = order.dispatch_evidence, order.approved_snapshot
        selected = [row for row in rows if row.get('taskCode') == expected['task_code']]
        if len(selected) != 1:
            _fail()
        task = selected[0]
        progress = task.get('progressReportOpenVO') or {}
        material = progress['materialInfo']['baseInfo']
        task_id, status = _id(task['taskId']), _status(task.get('taskStatus'))
        if (expected.get('task_id') not in (None, task_id) or status not in (1, 2, 3, 4, 5)
                or task.get('processCode') != intent['setup']['process_code']
                or _id(material['id']) != result['material_id'] or material.get('code') != intent['part_no']):
            _fail()
        quantity = _amount(progress.get('plannedAmount'), result['unit_id'], nested_unit=True)
        result.update(task_status=status, task_id=task_id, task_code=task['taskCode'], task_planned_quantity=quantity)
        if (quantity is None or result['planned_quantity'] is None
                or Decimal(quantity) != Decimal(result['planned_quantity'])):
            result['warnings'].append('task_quantity_mismatch')

    def _qc(self, order, material_id, check_type):
        rows, expected_total = [], None
        for page in (1, 2):
            current, total = _page(self._post(QC_PATH, {'workOrderIds': [mes_id(order.mes_id)],
                'checkType': check_type, 'page': page, 'size': 25}), page)
            if total > 50 or expected_total not in (None, total):
                _fail()
            expected_total = total
            rows.extend(current)
            if len(rows) == total:
                break
        seen, done, results = set(), 0, []
        for row in rows:
            identity = _id(row['id'])
            if (identity in seen or _id(row['workOrderId']) != order.mes_id
                    or row.get('workOrderCode') != order.code or _id(row['materialId']) != material_id
                    or row.get('materialCode') != order.approved_snapshot['part_no']
                    or _status(row.get('checkType')) != check_type
                    or _status(row.get('status')) not in range(6)):
                _fail()
            seen.add(identity)
            if _status(row['status']) == 2:
                done += 1
                results.append(_status(row.get('inspectionResult')))
        if check_type == 5:
            return {'done': done, 'total': len(rows)}
        state = ('pending' if not rows or done < len(rows) else 'failed' if 4 in results else
            'conditional' if 2 in results and all(value in (1, 2) for value in results) else
            'passed' if all(value == 1 for value in results) else 'unknown')
        return {'state': state, 'result': state if state in ('passed', 'conditional', 'failed') else None,
                'done': done, 'total': len(rows)}

    def _receipts(self, order, core, report_ids):
        ids = tuple(_id(value) for value in report_ids)
        if not ids or len(ids) > 25 or len(set(ids)) != len(ids):
            return False
        rows = self._post(RECEIPTS_PATH, {'ids': [mes_id(value) for value in ids]}).get('data')
        if not isinstance(rows, list) or len(rows) > 50:
            _fail()
        seen, receipts = set(), {}
        for row in rows:
            report_id = _id(row['progressReportId'])
            if report_id not in ids:
                _fail()
            receipt = row.get('inboundRecord')
            if receipt is None:
                continue
            identity = _id(receipt['inboundOrderRecordId'])
            key = (report_id, identity)
            if key in seen:
                _fail()
            seen.add(key)
            linked = {_id(value) for value in receipt['reportRecordIds']}
            quantity = _amount((receipt.get('amount') or {}).get('amount'), core['unit_id'], nested_unit=True)
            if (report_id not in linked or not linked.issubset(set(ids))
                    or _id(receipt['materialId']) != core['material_id']
                    or _status(receipt.get('executeType')) != 3 or quantity is None or Decimal(quantity) <= 0):
                _fail()
            # A receipt may be returned once per linked report; count identity once.
            fingerprint = (quantity, tuple(sorted(linked)))
            if identity in receipts and receipts[identity] != fingerprint:
                _fail()
            receipts[identity] = fingerprint
        return bool(receipts)

    def read_snapshot(self, order, report_ids=()):
        self.tracking_only = True
        result = self.read_core(order, tracking=True)
        result.update(first_qc=None, patrol=None, inbound_record_verified=False)
        for check_type, target in ((3, 'first_qc'), (5, 'patrol')):
            try:
                result[target] = self._qc(order, result['material_id'], check_type)
            except (PlanTransportError, KeyError, TypeError, ValueError) as error:
                result['warnings'].append('qc_incomplete')
                if getattr(error, 'code', '') == 'permission_required':
                    result['warnings'].append('permission_required')
                    break
        if report_ids:
            try:
                result['inbound_record_verified'] = self._receipts(order, result, report_ids)
            except (PlanTransportError, KeyError, TypeError, ValueError) as error:
                result['warnings'].append('inbound_record_unverified')
                if getattr(error, 'code', '') == 'permission_required':
                    result['warnings'].append('permission_required')
        result['warnings'] = sorted(set(result['warnings']))
        return result
