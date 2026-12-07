"""Disposable 09i flow-board data. Only local synthetic reads and local DB writes.

The shape and Part labels follow the approved mockup, while IDs, observations,
quantities and approvals are explicitly synthetic. No provider is contacted.
"""
from copy import deepcopy
from datetime import date, datetime
import json
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.management import call_command
from django.db import transaction
from rest_framework.authentication import BaseAuthentication

from production.models import (ProductionPlan, ProductionPlanChangeLog, PlanMaterialApproval,
                               PlanWorkOrder, PlanOrderObservation)
from production.plan_bom import BOM_LIST, BOM_DETAIL, ROUTE_DETAIL, MATERIAL_LIST, read_bom
from production.plan_daily_orders import daily_code
from production.plan_lifecycle_views import PlanLifecycleView
from production.plan_material_batch import approved_setup
from production.plan_material_sources import WO_LIST, INPUT_DETAIL, refresh_part_source
from production.plan_service_transport import PlanMesServiceTransport
from production.plan_workflow import _record, lock_type, save_material_approval, digest, snapshot, setup_snapshot
from production.test_plan_bom import FixtureReader, input_row, material
from production.test_plan_workflow import seed_catalog

BUSINESS_DATE = date(2026, 12, 7)
PREPARATION_DATE = date(2026, 12, 8)
MULTI_PART = 'ACQ91625802'
RAW_CODES = ('ABS HA641 94362', 'ABS HA641 94362-H', 'ABS HA641 94362-L', 'ABS HF350U 92751-J')
# The mockup's 17-row distribution, deliberately not an operational data export.
TOMORROW_ROWS = (
    ('850T-1', 0, 'ACQ30776309', '6M1M06L2', '24U411B-BA.AWFRJVN', 444),
    ('850T-1', 1, 'ACQ30776309', '6M1M05SU', '24U411B-BA.AWMRJVN', 1476),
    ('1300T-3', 6, '50%甬兴50%基星', '6', '21700 9#', 600),
    ('2500T-6', 15, '', '未来', '汽车外部行李箱', 600),
    ('1800T-7', 18, 'ACQ30748205', '6M1M07DB', '45GX950B-BY.AUSLMUN', 800),
    ('850T-8', 21, 'AAN00883304', '6MPXXL0X', '55G7 BASE', 258),
    ('850T-8', 22, 'AAN00883302', '6LPXXL20', '55G7 BASE', 372),
    ('850T-8', 25, 'ACQ30776301', '6M1M07DV', '24G41WB-BY.AUSDMVN', 138),
    ('850T-9', 26, 'ACQ30510808', '6M1M07DT', '27BA45QB-BY.AUBDDSN', 714),
    ('550T-11', 35, 'AAN30049855', '6MPXXL02', '75NAN080 BASE', 2601),
    ('550T-11', 38, 'MAM66002511', '6MPSPL0C', '75NAN080 BASE', 1920),
    ('550T-12', 42, '', '6LPSPL03', '75NAN080 inner', 5000),
    ('450T-13', 45, '', '添可', '手柄前盖 4 紫色', 2500),
    ('1200T-17', 62, MULTI_PART, '6M1M05N5', '32UN880K-BO.AEUFJSN', 800),
    ('1200T-17', 63, 'ACQ91625839', '7APRSM0A', '32QN600', 200),
    ('1200T-17', 64, 'ACQ91625839', '6MPRSM11', '32QN600', 250),
    ('1200T-17', 65, 'ACQ91625839', '7APRSM09', '32QN600', 400),
)


def _reader_type(user, parts):
    masters = {code: material(900 + index, code, category='CAT-011', unit_id=2, unit_name='KG')
               for index, code in enumerate((*RAW_CODES, 'ABS 3070H 91136', 'SYNTHETIC-RM-EXTERNAL'))}
    masters['SYNTHETIC-FIXED'] = material(990, 'SYNTHETIC-FIXED')

    class FlowReader(FixtureReader):
        def __init__(self, actor_id):
            if actor_id != user.pk:
                raise AssertionError('Unexpected actor in the loopback fixture')
            super().__init__()
            self.selected_part = None

        def post(self, path, payload):
            self.calls.append((path, deepcopy(payload)))
            if path == BOM_LIST:
                part = payload.get('materialCode')
                if part not in parts or payload != {'materialCode': part, 'page': 1, 'size': 100}:
                    raise AssertionError('Unexpected local BOM query')
                self.selected_part = part
                self.bom['material']['baseInfo'].update(code=part, name=f'SYNTHETIC {part}')
                self.bom['version'] = '替代' if part == MULTI_PART else '1.0'
                selected_codes = RAW_CODES if part == MULTI_PART else ('ABS 3070H 91136',)
                self.bom['bomInputMaterials'] = [input_row(501 + index,
                    masters[code]['baseInfo']['id'], code, 10 + index, '0.84', raw=True)
                    for index, code in enumerate(selected_codes)]
                self.bom['bomInputMaterials'].append(input_row(590, 990, 'SYNTHETIC-FIXED', 20, '1'))
                page = {'page': 1, 'total': 1, 'list': [{key: deepcopy(self.bom[key]) for key in
                    ('id', 'materialId', 'material', 'version', 'status', 'defaultVersion')}]}
                return self.response(page)
            if path == BOM_DETAIL and payload == {'id': self.bom['id']} and self.selected_part:
                return self.response(self.bom)
            if path == ROUTE_DETAIL and payload == {'id': self.route['id']} and self.selected_part:
                return self.response(self.route)
            if path == MATERIAL_LIST:
                codes = payload.get('codes')
                if (not isinstance(codes, list) or len(codes) > 20 or len(set(codes)) != len(codes)
                        or payload.get('queryFieldList') not in ([1, 4], [1, 10])):
                    raise AssertionError('Unexpected local material query')
                values = []
                for code in codes:
                    if code not in masters:
                        continue
                    item = deepcopy(masters[code])
                    item['feedInfo'] = {'materialId': item['baseInfo']['id'], 'qcStatus': [{'code': 1}, {'code': 2}]}
                    values.append(item)
                return self.response(values)
            if path == WO_LIST and payload.get('mainOutputMaterialCode') in parts:
                return self.response({'page': 1, 'total': 0, 'list': []})
            if path == INPUT_DETAIL:
                raise AssertionError('The flow fixture has no MES order history')
            raise AssertionError(f'Provider route forbidden in fixture: {path}')

        @staticmethod
        def response(data):
            return {'code': 200, 'data': deepcopy(data), 'needCheck': None, 'fieldPermission': None}

    return FlowReader, masters


def serve_flow_preview(root, user, port, *, check_only=False):
    """Seed disposable models and run the real API against fixed local masters."""
    settings.MES_DAILY_ORDER_MACHINES = ('850T-1',)
    # Pilot membership is visual fixture data, never permission to execute.
    settings.MES_PLAN_WRITES_ENABLED = False
    settings.MES_TASK_ACTIONS_ENABLED = False
    settings.MES_SHIFT_AUTOMATION_ENABLED = False
    settings.MES_NEXT_DAY_CHANGES_ENABLED = False

    class FixtureAuthentication(BaseAuthentication):
        def authenticate(self, request):
            return user, None
    PlanLifecycleView.authentication_classes = [FixtureAuthentication]
    user.first_name = 'SYNTHETIC 韦凯'
    user.save(update_fields=['first_name'])
    plans, today_plans = [], []
    with transaction.atomic():
        lock_type('injection')
        for machine, sequence, part, lot, model, quantity in TOMORROW_ROWS:
            plan = ProductionPlan.objects.create(plan_type='injection', plan_date=PREPARATION_DATE,
                machine_name=machine, sequence=sequence, part_no=part, lot_no=lot, model_name=model,
                planned_quantity=quantity, part_spec='SYNTHETIC / 合成数据')
            _record(plan, user, 'added')
            plans.append(plan)
        for index in range(6):
            plan = ProductionPlan.objects.create(plan_type='injection', plan_date=BUSINESS_DATE,
                machine_name='850T-1', sequence=index, part_no=f'SYNTHETIC-FLOW-{index}',
                lot_no=f'SYNTHETIC-{index}', model_name=f'SYNTHETIC Stage {index + 1}',
                planned_quantity=600, part_spec='SYNTHETIC / 合成数据')
            _record(plan, user, 'added')
            today_plans.append(plan)
        previous = ProductionPlan.objects.create(plan_type='injection', plan_date=date(2026, 12, 6),
            machine_name='850T-1', sequence=0, part_no='ACQ30776309', lot_no='SYNTHETIC-PREVIOUS',
            model_name='SYNTHETIC prior confirmation', planned_quantity=1000)
        _record(previous, user, 'added')
        for day in (BUSINESS_DATE, PREPARATION_DATE):
            log = ProductionPlanChangeLog.objects.create(plan_date=day, plan_type='injection',
                action='upload', summary='SYNTHETIC flow-board local fixture', changed_by=user)
            ProductionPlanChangeLog.objects.filter(pk=log.pk).update(created_at=
                datetime(2026, 12, 7, 10, 12, tzinfo=ZoneInfo('Asia/Shanghai')))
    parts = frozenset(plan.part_no for plan in [*plans, *today_plans, previous] if plan.part_no)
    reader_type, masters = _reader_type(user, parts)
    catalog = seed_catalog()
    catalog.payload = [{'material': {'id': str(item['baseInfo']['id']), 'code': code,
        'name': code, 'version': ''}, 'amount': {'amount': '500', 'unit': {
            'id': str(item['unitList'][0]['id']), 'name': item['unitList'][0]['name']}}}
        for code, item in masters.items()]
    catalog.save(update_fields=['payload'])

    class QualityReader:
        verify_input_quality_defaults = PlanMesServiceTransport.verify_input_quality_defaults
        def __init__(self, *, actor_id):
            self.reader = reader_type(actor_id)
        def _post(self, path, payload, *, write=False):
            if write:
                raise AssertionError('MES writes forbidden in loopback fixture')
            return self.reader.post(path, payload)

    with patch('requests.sessions.Session.request', side_effect=AssertionError('MES network forbidden in flow fixture')), \
            patch('socket.socket.connect', side_effect=AssertionError('Outbound socket forbidden in flow fixture')), \
            patch('socket.socket.connect_ex', side_effect=AssertionError('Outbound socket forbidden in flow fixture')), \
            patch('production.plan_bom.BomReader', reader_type), \
            patch('production.plan_material_sources.MaterialSourceReader', reader_type), \
            patch('production.plan_material_batch.BatchBomReader', reader_type), \
            patch('production.plan_material_batch.PlanMesServiceTransport', QualityReader):
        # Deliberately leave the other tomorrow rows unqueried for the third UI state.
        for plan in [plans[0], plans[13], *today_plans]:
            refresh_part_source(plan, user.pk)
        with transaction.atomic():
            lock_type('injection')
            source = read_bom(previous.part_no, user.pk)
            approval = save_material_approval(previous, approved_setup(previous, source, source['inputs']),
                user, 'SYNTHETIC prior same-machine confirmation')
            PlanMaterialApproval.objects.filter(pk=approval.pk).update(created_at=
                datetime(2026, 12, 6, 10, 0, tzinfo=ZoneInfo('Asia/Shanghai')))
            stages = ('created', 'dispatched', 'started', 'finished', 'closed', 'complete')
            for index, (plan, stage) in enumerate(zip(today_plans, stages)):
                source = read_bom(plan.part_no, user.pk)
                approval = save_material_approval(plan, approved_setup(plan, source, source['inputs']),
                    user, 'SYNTHETIC approved row for stage visualization')
                setup = setup_snapshot(approval)
                intent = {'daily_order': True, 'plan_type': plan.plan_type, 'machine_name': plan.machine_name,
                    'part_no': plan.part_no, 'sequence': plan.sequence, 'lot_no': plan.lot_no,
                    'quantity': '600', 'members': [str(plan.work_uid)],
                    'versions': {str(plan.work_uid): plan.work_version}, 'approval_ids': [approval.pk],
                    'setup': setup, 'setup_fingerprint': digest(setup),
                    'planned_start': '2026-12-07T08:00:00+08:00', 'planned_end': '2026-12-08T08:00:00+08:00'}
                order = PlanWorkOrder.objects.create(code=daily_code(plan.plan_type, plan.machine_name, plan.plan_date, plan.sequence),
                    plan_type=plan.plan_type, members=intent['members'], approved_snapshot=intent,
                    setup_fingerprint=digest(setup), mes_id=str(17000000000800000 + index),
                    dispatch_state='confirmed' if index >= 1 else 'not_sent', dispatch_attempt=1 if index >= 1 else 0)
                PlanOrderObservation.objects.create(order=order, order_version=order.version, payload={
                    'order_status': 5 if index >= 4 else 4 if index == 3 else 3 if index == 2 else 2 if index == 1 else 1,
                    'task_status': 4 if index >= 3 else 2 if index == 2 else 1,
                    'task_id': str(17000000000900000 + index), 'task_code': f'SYNTHETIC-TASK-{index}',
                    'planned_quantity': '600', 'task_planned_quantity': '600',
                    'reported_quantity': '600' if index >= 3 else '240' if index == 2 else '0',
                    'inbound_quantity': '600' if index == 5 else '300' if index == 4 else '0',
                    'inbound_record_verified': stage == 'complete',
                    'first_qc': {'state': 'passed', 'result': 'passed', 'done': 1, 'total': 1},
                    'patrol': {'done': 2 if index >= 2 else 0, 'total': 3}, 'warnings': []})
        output = root / 'output' / 'plan-mes-daily-20261206' / 'i-preview'
        output.mkdir(parents=True, exist_ok=True)
        manifest = {'synthetic': True, 'mes_calls': 0, 'mes_writes': 0,
            'date': str(PREPARATION_DATE), 'today': str(BUSINESS_DATE), 'pilot_machines': ['850T-1'],
            'write_enabled': False, 'task_actions_enabled': False, 'shift_automation_enabled': False,
            'material_states': {'single': 'ACQ30776309', 'four_raw': MULTI_PART, 'not_loaded': 'ACQ30748205'},
            'tomorrow': [snapshot(plan) for plan in plans], 'today_stages': list(stages)}
        (output / 'fixture-seed.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
        print('Flow fixture ready: 12/08 17 rows / 12/07 6 stages / writes disabled / MES calls 0', flush=True)
        if check_only:
            from rest_framework.test import APIClient
            api = APIClient()
            api.force_authenticate(user)
            tomorrow = api.get('/api/production/plan-workflow/', {
                'start': str(PREPARATION_DATE), 'end': str(PREPARATION_DATE), 'plan_type': 'injection'})
            today = api.get('/api/production/plan-lifecycle/', {'date': str(BUSINESS_DATE), 'plan_type': 'injection'})
            assert tomorrow.status_code == 200, tomorrow.data
            assert len(tomorrow.data['rows']) == 17, tomorrow.data
            assert tomorrow.data['write_enabled'] is False
            assert today.status_code == 200, today.data
            print(json.dumps({'workflow_rows': 17, 'lifecycle_status': today.status_code,
                'write_enabled': tomorrow.data['write_enabled'], 'mes_calls': 0}), flush=True)
            return
        call_command('runserver', f'127.0.0.1:{port}', use_reloader=False)
