"""Disposable workflow QA. No project .env, production DB or MES network.

--make-migrations: additive production schema generation.
--migration-check: detects missing migration operations.
--preview: local synthetic API fixture at 127.0.0.1:8029.
--preview-port=8030: optional local preview port; the default remains 8029.
--daily-fixture: use the 2026-12-07 daily-order/material-source fixture (with --preview).
--lifecycle-fixture: add stored lifecycle states to the daily fixture; no live actions.
--flow-board-fixture: synthetic 12/08 flow-board rows and 12/07 lifecycle stages.
--fixture-check: seed and validate --flow-board-fixture without starting the server.
"""
from pathlib import Path
import sys
import types
import tempfile
from unittest.mock import patch
from inspection_test_database import inspection_test_database

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
# Reuse an installed bundled library, preserving the repository venv precedence.
bundled_packages = Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/python/lib/python3.12/site-packages'
if bundled_packages.is_dir():
    sys.path.append(str(bundled_packages))
import decouple
decouple.config = decouple.Config(decouple.RepositoryEmpty())
from django.conf import settings
preview = '--preview' in sys.argv
flow_board_fixture = '--flow-board-fixture' in sys.argv
if flow_board_fixture and (not preview or any(flag in sys.argv for flag in ('--daily-fixture', '--lifecycle-fixture', '--review-fixture'))):
    raise SystemExit('--flow-board-fixture requires --preview and cannot be combined with another fixture.')
lifecycle_fixture = '--lifecycle-fixture' in sys.argv
daily_fixture = '--daily-fixture' in sys.argv or lifecycle_fixture
if daily_fixture and (not preview or '--review-fixture' in sys.argv):
    raise SystemExit('--daily-fixture requires --preview and cannot be combined with --review-fixture.')
preview_port = 8029
if preview:
    ports = [argument.split('=', 1)[1] for argument in sys.argv[1:] if argument.startswith('--preview-port=')]
    if ports:
        if len(ports) != 1 or not ports[0].isascii() or not ports[0].isdigit() or not 1 <= int(ports[0]) <= 65535:
            raise SystemExit('Use one --preview-port=<1-65535> option.')
        preview_port = int(ports[0])
fixture_dir = tempfile.TemporaryDirectory(prefix='wj-plan-workflow-')
settings.configure(
    SECRET_KEY='isolated-plan-workflow-only', DEBUG=preview,
    INSTALLED_APPS=['django.contrib.auth', 'django.contrib.contenttypes', 'django.contrib.sessions',
        'rest_framework', 'django_filters', 'injection', 'assembly', 'sales', 'overview',
        'inventory', 'quality', 'production', 'ai_core', 'analytics', 'mes_oauth'],
    DATABASES={'default': inspection_test_database(sys.argv[1:], ROOT, sqlite_name=str(Path(fixture_dir.name) / 'fixture.sqlite3'))},
    DEFAULT_AUTO_FIELD='django.db.models.BigAutoField', USE_TZ=True, TIME_ZONE='Asia/Shanghai',
    ROOT_URLCONF='isolated_plan_urls', ALLOWED_HOSTS=['testserver', 'localhost', '127.0.0.1'],
    PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'],
    REST_FRAMEWORK={'DEFAULT_AUTHENTICATION_CLASSES': [], 'UNAUTHENTICATED_USER': None}, MIDDLEWARE=[],
    CLOUDINARY_STORAGE={'CLOUD_NAME': 'synthetic', 'API_KEY': 'synthetic', 'API_SECRET': 'synthetic'},
    MEDIA_ROOT=fixture_dir.name,
    MES_PLAN_WRITES_ENABLED=False, MES_TASK_ACTIONS_ENABLED=False, MES_DAILY_ORDER_MACHINES=(),
    MES_SHIFT_AUTOMATION_ENABLED=False,
)
import django
django.setup()
from django.urls import path, include
from injection.views import ProductionPlanUploadView, InjectionMonitoringDatesView
urls = types.ModuleType('isolated_plan_urls')
urls.urlpatterns = [path('api/injection/monitoring-dates/', InjectionMonitoringDatesView.as_view()), path('api/production/', include('production.urls')),
    path('api/injection/production-plan/upload/', ProductionPlanUploadView.as_view(), name='production-plan-upload-root')]
sys.modules[urls.__name__] = urls
from django.core.management import call_command
if '--make-migrations' in sys.argv:
    call_command('makemigrations', 'production', name='mes_create_diagnostic' if '--diagnostic' in sys.argv else 'plan_material_workflow')
elif '--sql-migration' in sys.argv:
    call_command('sqlmigrate', 'production', '0017' if '--diagnostic' in sys.argv else '0016')
elif '--migration-check' in sys.argv:
    call_command('makemigrations', 'production', check=True, dry_run=True)
elif preview:
    call_command('migrate', verbosity=0)
    from django.contrib.auth import get_user_model
    from rest_framework.authentication import BaseAuthentication
    user = get_user_model().objects.create_user(username='SYNTHETIC-plan-qa', is_staff=True, is_superuser='--field-user' not in sys.argv)
    class SyntheticAuthentication(BaseAuthentication):
        def authenticate(self, request): return user, None
    from production.plan_workflow_views import PlanWorkflowView
    from production.views import ProductionPlanListView
    PlanWorkflowView.authentication_classes = [SyntheticAuthentication]
    if lifecycle_fixture:
        from production.plan_lifecycle_views import PlanLifecycleView
        PlanLifecycleView.authentication_classes = [SyntheticAuthentication]
    ProductionPlanListView.authentication_classes = [SyntheticAuthentication]
    if flow_board_fixture:
        from plan_flow_board_fixture import serve_flow_preview
        serve_flow_preview(ROOT, user, preview_port, check_only='--fixture-check' in sys.argv)
        raise SystemExit(0)
    from production.test_plan_workflow import seed_catalog, new_plan, approval_data
    from production.test_plan_bom import FixtureReader
    from production.plan_bom import BOM_LIST, BOM_DETAIL, ROUTE_DETAIL, MATERIAL_LIST
    from production.models import ProductionPlan
    from production.plan_workflow import approve_materials
    catalog = seed_catalog()
    catalog.payload.append({'material': {'id': '17000000000000011', 'code': 'SYNTHETIC-RM-B',
        'name': 'SYNTHETIC Substitute', 'version': 'V2'}, 'amount': {'amount': '20',
        'unit': {'id': '17000000000000002', 'name': '千克'}}})
    # Match the full BOM fixture's raw-material unit and replacement identity.
    catalog.payload.append({'material': {'id': '14', 'code': 'RESIN', 'name': 'RESIN', 'version': ''},
        'amount': {'amount': '20', 'unit': {'id': '2', 'name': 'KG'}}})
    catalog.save(update_fields=['payload'])
    if daily_fixture:
        from datetime import date
        from django.db import transaction
        from production.plan_workflow import _record, lock_type
        user.first_name = '현장 담당'
        user.save(update_fields=['first_name'])
        daily_rows = [
            ('850T-1', 1, 'ABJ76773801', '27GR75Q', 1650, 'wj_confirmation'),
            ('850T-1', 2, 'ACQ3055203', '40WT95', 1260, 'mes_work_order'),
            ('850T-2', 1, 'ABJ3017206', '27GR75Q', 2240, 'approved'),
            ('1300T-3', 1, 'AAN30049855', '75UQ90', 840, 'bom'),
            ('1400T-4', 1, 'ACQ30760206', '27GR75', 1440, 'source_conflict'),
            ('2500T-6', 1, 'AAN0843724', '55UQ80', 1280, 'quality_unverified'),
            ('850T-9', 1, 'ABJ76755301', '27V70Q', 930, 'bom_missing'),
            ('1200T-17', 1, '', '65UA95', 360, 'missing_part'),
        ]
        if lifecycle_fixture:
            daily_rows[-1] = ('1200T-17', 1, 'ACQ30601402', '65UA95', 360, 'bom')
        daily_plans, daily_cases = [], {}
        with transaction.atomic():
            lock_type('injection')
            for machine, sequence, part, model, quantity, case in daily_rows:
                plan = ProductionPlan.objects.create(plan_type='injection', plan_date=date(2026, 12, 7),
                    machine_name=machine, sequence=sequence, part_no=part, model_name=model,
                    planned_quantity=quantity, part_spec='SYNTHETIC / 合成数据', lot_no=f'SYNTHETIC-{sequence}')
                _record(plan, user, 'added')
                daily_plans.append(plan)
                daily_cases[part] = case
            previous_plan = ProductionPlan.objects.create(plan_type='injection', plan_date=date(2026, 12, 3),
                machine_name='850T-1', sequence=1, part_no='ABJ76773801', model_name='27GR75Q',
                planned_quantity=1800, part_spec='SYNTHETIC / 合成数据', lot_no='SYNTHETIC-PREVIOUS')
            _record(previous_plan, user, 'added')
        for row in FixtureReader().bom['bomInputMaterials']:
            base = row['material']['baseInfo']
            catalog.payload.append({'material': {'id': str(base['id']), 'code': base['code'],
                'name': base['name'], 'version': ''}, 'amount': {'amount': '500',
                'unit': {'id': str(row['unitId']), 'name': row['unitName']}}})
        catalog.save(update_fields=['payload'])
    else:
        for day, quantity in [(8, 1000), (9, 1000), (10, 300)]:
            plan = new_plan(day=day, quantity=quantity, actor=user, part_spec='SYNTHETIC SPEC')
            approve_materials(plan, {**approval_data(plan), 'resource_code': plan.machine_name}, user)
        new_plan(day=8, part='SYNTHETIC-UNCONFIRMED', machine='imm02', actor=user, part_spec='SYNTHETIC SPEC')
        # Several orders on a small monitor; all isolated fixtures, no MES masters.
        for index in range(3, 7):
            plan = new_plan(day=8, part=f'SYNTHETIC-P{index:02}', machine=f'imm{index:02}', actor=user,
                part_spec='SYNTHETIC SPEC')
            approved = approval_data(plan)
            approved['resource_code'] = plan.machine_name
            approve_materials(plan, approved, user)
    # Optional local UI review data; keep the original six-row fixture intact.
    review_fixture = '--review-fixture' in sys.argv
    if review_fixture:
        from django.db import transaction
        from production.models import PlanWorkIdentity, PlanWorkRevision
        from production.plan_workflow import snapshot, digest, lock_type
        identity_plan = new_plan(day=14, quantity=400, part='ABJ76773801', machine='1200T-17',
            lot_no='6K1M05SF', model_name='SYNTHETIC CURRENT MODEL',
            part_spec='SYNTHETIC CURRENT SPEC', actor=user)
        historical = {**snapshot(identity_plan), 'plan_date': '2026-04-10',
            'planned_quantity': '1736', 'lot_no': 'SYNTHETIC-APRIL-LOT',
            'model_name': 'SYNTHETIC APRIL MODEL', 'part_spec': 'SYNTHETIC APRIL SPEC'}
        with transaction.atomic():
            lock_type('injection')
            candidate = PlanWorkIdentity.objects.create(plan_type='injection', active=False)
            PlanWorkRevision.objects.create(work=candidate, version=1, snapshot=historical,
                fingerprint=digest(historical), change='removed', actor=user,
                reason='SYNTHETIC inactive historical identity for local UI review')
            PlanWorkIdentity.objects.filter(uid=identity_plan.work_uid).update(
                resolution='confirmation', candidates=[str(candidate.uid)])
        approved_plan = new_plan(day=14, quantity=1692, part='SYNTHETIC-APPROVED-3INPUT',
            machine='850T-9', lot_no='SYNTHETIC-BOM-LOT', model_name='SYNTHETIC APPROVED MODEL',
            part_spec='SYNTHETIC APPROVED SPEC', actor=user)
    synthetic_parts = frozenset(part for part in ProductionPlan.objects.values_list('part_no', flat=True) if part)
    synthetic_material_ids = {part: 17000000000010000 + index for index, part in enumerate(sorted(synthetic_parts))}

    class SyntheticBomReader(FixtureReader):
        """Only the seeded local plans and the one synthetic resin replacement exist."""
        def __init__(self, actor_id):
            if actor_id != user.pk:
                raise AssertionError('Unexpected actor in synthetic BOM preview')
            super().__init__()
            self.selected_part = None

        def post(self, path, payload):
            if path == BOM_LIST:
                part = payload.get('materialCode')
                if part not in synthetic_parts or payload != {'materialCode': part, 'page': 1, 'size': 100}:
                    raise AssertionError('Unseeded part in synthetic BOM preview')
                self.selected_part = part
                if daily_fixture and daily_cases[part] == 'bom_missing':
                    self.calls.append((path, payload))
                    return {'code': 200, 'data': {'page': 1, 'total': 0, 'list': []},
                        'needCheck': None, 'fieldPermission': None}
                if daily_fixture:
                    states = [1] if daily_cases[part] == 'quality_unverified' else [1, 2]
                    self.bom['bomInputMaterials'][-1]['bomFeedingControls'][0]['inputQcState'] = [{'code': state} for state in states]
                for material in (self.bom['material'], self.page['list'][0]['material']):
                    material['baseInfo'].update(code=part, name=part)
            elif path in (BOM_DETAIL, ROUTE_DETAIL):
                expected_id = self.bom['id'] if path == BOM_DETAIL else self.route['id']
                if self.selected_part is None or payload != {'id': expected_id}:
                    raise AssertionError('Unexpected synthetic BOM detail request')
            elif path == MATERIAL_LIST:
                if payload != {'codes': ['RESIN'], 'queryFieldList': [1, 4]}:
                    codes = payload.get('codes')
                    if (not isinstance(codes, list) or not 1 <= len(codes) <= 100
                            or not all(isinstance(code, str) and code in synthetic_parts for code in codes)
                            or len(set(codes)) != len(codes)
                            or payload != {'codes': codes, 'queryFieldList': [1, 4]}):
                        raise AssertionError('Unexpected synthetic material master read')
                    data = [{'baseInfo': {'id': synthetic_material_ids[code], 'code': code,
                        'specification': 'SYNTHETIC EXISTING SPEC' if code == 'SYNTHETIC-PART' else None},
                        'category': {'code': 'SYNTHETIC-EXISTING', 'name': '既有分类'} if code == 'SYNTHETIC-PART' else None,
                        'categoryAllLevel': None} for code in codes]
                    self.calls.append((path, payload))
                    return {'code': 200, 'data': data, 'needCheck': None, 'fieldPermission': None}
            else:
                raise AssertionError('Only synthetic BOM reads are available')
            return super().post(path, payload)

    from production.plan_material_sources import WO_LIST, INPUT_DETAIL
    from production.plan_service_transport import PlanMesServiceTransport
    from copy import deepcopy

    class SyntheticMaterialSourceReader(SyntheticBomReader):
        """The explicit-refresh endpoints read only these fixed local fixtures."""
        def post(self, path, payload):
            if path == WO_LIST:
                part = payload.get('mainOutputMaterialCode')
                if part not in synthetic_parts or payload != {'mainOutputMaterialCode': part, 'page': 1, 'size': 100}:
                    raise AssertionError('Unexpected synthetic work-order list request')
                self.history_part = part
                case = daily_cases.get(part) if daily_fixture else None
                rows = []
                if case in ('mes_work_order', 'source_conflict'):
                    identity = synthetic_material_ids[part]
                    rows = [{'workOrderId': identity, 'workOrderCode': f'SYNTHETIC-GD-{identity}',
                        'createdAt': 1796342400000, 'resourceCode': '850T-1',
                        'materialInfo': {'baseInfo': {'code': part}}}]
                self.calls.append((path, payload))
                return {'code': 200, 'data': {'page': 1, 'total': len(rows), 'list': rows},
                    'needCheck': None, 'fieldPermission': None}
            if path == INPUT_DETAIL:
                part = getattr(self, 'history_part', None)
                identity = synthetic_material_ids.get(part)
                if (identity is None or payload != {'workOrderCode': f'SYNTHETIC-GD-{identity}',
                        'workOrderId': identity, 'warehouseFlag': False}):
                    raise AssertionError('Unexpected synthetic work-order inputs request')
                rows = deepcopy(FixtureReader().bom['bomInputMaterials'])
                for row in rows:
                    row['inputAmount'] = '120.5'
                if daily_cases[part] == 'source_conflict':
                    rows[-1]['material']['baseInfo'].update(id=14, code='RESIN', name='RESIN')
                    rows[-1]['inputAmountNumerator'] = '0.431'
                self.calls.append((path, payload))
                return {'code': 200, 'data': rows, 'needCheck': None, 'fieldPermission': None}
            return super().post(path, payload)

    class SyntheticQualityTransport:
        # Reuse the product validator with a strict local master response;
        # never create a real transport or acquire an APP token in preview.
        verify_input_quality_defaults = PlanMesServiceTransport.verify_input_quality_defaults

        def __init__(self, *, actor_id):
            if actor_id != user.pk:
                raise AssertionError('Unexpected actor in synthetic quality verification')

        def _post(self, path, payload, *, write=False):
            known = {row['material']['code']: row['material']['id'] for row in catalog.payload}
            codes = payload.get('codes')
            if (write is not False or path != MATERIAL_LIST or not isinstance(codes, list)
                    or not 1 <= len(codes) <= 20 or len(set(codes)) != len(codes)
                    or any(code not in known for code in codes)
                    or payload != {'codes': codes, 'queryFieldList': [1, 10]}):
                raise AssertionError('Only synthetic quality-default master reads are available')
            return {'code': 200, 'data': [{'baseInfo': {'id': int(known[code]), 'code': code,
                'enableFlag': {'code': 1}}, 'feedInfo': {'materialId': int(known[code]),
                'qcStatus': [{'code': 1}, {'code': 2}]}} for code in codes]}

    with patch('requests.sessions.Session.request', side_effect=AssertionError('MES network forbidden in synthetic preview')), \
            patch('socket.socket.connect', side_effect=AssertionError('Outbound socket forbidden in synthetic preview')), \
            patch('socket.socket.connect_ex', side_effect=AssertionError('Outbound socket forbidden in synthetic preview')), \
            patch('production.plan_bom.BomReader', SyntheticBomReader), \
            patch('production.plan_master_gaps.BomReader', SyntheticBomReader), \
            patch('production.plan_material_sources.MaterialSourceReader', SyntheticMaterialSourceReader), \
            patch('production.plan_material_batch.BatchBomReader', SyntheticBomReader), \
            patch('production.plan_material_batch.PlanMesServiceTransport', SyntheticQualityTransport):
        if daily_fixture:
            import json
            from datetime import datetime
            from zoneinfo import ZoneInfo
            from production.plan_bom import read_bom
            from production.plan_material_sources import refresh_part_source
            from production.plan_material_batch import approved_setup
            from production.plan_workflow import save_material_approval, snapshot
            from production.models import PlanMaterialApproval
            for plan in daily_plans:
                if plan.part_no:
                    refresh_part_source(plan, user.pk)
            with transaction.atomic():
                lock_type('injection')
                for plan in (previous_plan, daily_plans[2]):
                    source = read_bom(plan.part_no, user.pk)
                    approval = save_material_approval(plan, approved_setup(plan, source, source['inputs']), user,
                        'SYNTHETIC local material confirmation; no MES writes')
                    if plan == previous_plan:
                        PlanMaterialApproval.objects.filter(pk=approval.pk).update(created_at=
                            datetime(2026, 12, 3, 10, 0, tzinfo=ZoneInfo('Asia/Shanghai')))
            output = ROOT / 'output' / 'plan-mes-daily-20261206'
            output.mkdir(parents=True, exist_ok=True)
            (output / 'daily-preview-seed.json').write_text(json.dumps({
                'synthetic': True, 'date': '2026-12-07', 'pilot_machines': [], 'mes_writes': 0,
                'rows': [{'id': plan.pk, 'uid': str(plan.work_uid), 'version': plan.work_version,
                    'case': daily_cases[plan.part_no], 'snapshot': snapshot(plan)} for plan in daily_plans],
                'previous_confirmation': {'date': '2026-12-03', 'part_no': previous_plan.part_no},
            }, ensure_ascii=False, indent=2, default=str) + '\n')
            print('Daily fixture ready: 2026-12-07 / 8 rows / empty pilot allowlist / MES writes 0', flush=True)
            if lifecycle_fixture:
                from datetime import timedelta
                from production.models import PlanWorkOrder, PlanOrderObservation, PlanOrderAction
                from production.plan_daily_orders import daily_code
                from production.plan_workflow import digest
                stages = ['draft', 'material', 'created', 'dispatched', 'started', 'finished', 'closed', 'complete']
                lifecycle_orders = []
                for index, (plan, stage) in enumerate(zip(daily_plans, stages)):
                    setup = {} if stage == 'draft' else {'resource_code': plan.machine_name}
                    intent = {'daily_order': True, 'plan_type': plan.plan_type,
                        'machine_name': plan.machine_name, 'part_no': plan.part_no, 'sequence': plan.sequence, 'lot_no': plan.lot_no or '',
                        'quantity': str(plan.planned_quantity), 'members': [str(plan.work_uid)],
                        'versions': {str(plan.work_uid): plan.work_version}, 'approval_ids': [], 'setup': setup, 'setup_fingerprint': digest(setup),
                        'planned_start': f'{plan.plan_date}T08:00:00+08:00',
                        'planned_end': f'{plan.plan_date + timedelta(days=1)}T08:00:00+08:00'}
                    order = PlanWorkOrder.objects.create(code=daily_code(plan.plan_type, plan.machine_name, plan.plan_date, plan.sequence),
                        plan_type=plan.plan_type, members=intent['members'], setup_fingerprint=digest(setup),
                        approved_snapshot=intent, mes_id=str(17000000000200000 + index) if index >= 2 else '',
                        dispatch_state='confirmed' if index >= 3 else 'not_sent', dispatch_attempt=1 if index >= 3 else 0)
                    lifecycle_orders.append({'uid': str(order.uid), 'stage': stage, 'part_no': plan.part_no})
                    if index == 2:
                        order.dispatch_state = 'blocked'
                        order.dispatch_evidence = {'blockers': ['permission_required']}
                        order.save(update_fields=['dispatch_state', 'dispatch_evidence'])
                    if index >= 2:
                        quantities = {2: (None, None), 3: ('0', '0'), 4: ('560', '400'), 5: ('1280', '1080'), 6: ('0', '0'), 7: ('360', '360')}
                        reported, inbound = quantities[index]
                        PlanOrderObservation.objects.create(order=order, order_version=order.version, payload={
                            'order_status': 5 if index >= 6 else 4 if index == 5 else 3 if index == 4 else 2 if index == 3 else 1,
                            'task_status': 4 if index >= 5 else 2 if index == 4 else 1,
                            'task_id': str(17000000000300000 + index), 'task_code': f'SYNTHETIC-TASK-{index}',
                            'planned_quantity': str(plan.planned_quantity), 'task_planned_quantity': str(plan.planned_quantity),
                            'reported_quantity': reported, 'inbound_quantity': inbound,
                            'inbound_record_verified': stage == 'complete',
                            'first_qc': None if index == 2 else {'state': 'pending' if index == 3 else 'passed',
                                'result': None if index == 3 else 'passed', 'done': 0 if index == 3 else 1, 'total': 1},
                            'patrol': None if index == 2 else {'done': max(0, index - 3), 'total': 4},
                            'warnings': ['qc_incomplete'] if index == 3 else ['waiting_tasks_block_close'] if index == 5
                                else ['zero_report_at_close'] if index == 6 else []})
                    if index == 3:
                        PlanOrderAction.objects.create(order=order, business_date=plan.plan_date,
                            kind='start', dedupe_key=digest({'synthetic': str(order.uid), 'kind': 'start'}),
                            state='uncertain', attempt=1, intent={'task_id': str(17000000000300000 + index)},
                            evidence={'code': 'lifecycle_readback_required'}, actor=user,
                            reason='SYNTHETIC lost start response; local preview only')
                    if index == 4:
                        PlanOrderAction.objects.create(order=order, business_date=plan.plan_date,
                            kind='finish', dedupe_key=digest({'synthetic': str(order.uid), 'kind': 'finish'}),
                            state='rejected', attempt=1, intent={}, evidence={'code': 'permission_required'},
                            actor=user, reason='SYNTHETIC permission denial; local preview only')
                (output / 'lifecycle-preview-seed.json').write_text(json.dumps({
                    'synthetic': True, 'date': '2026-12-07', 'pilot_machines': [],
                    'automation_enabled': False, 'mes_writes': 0, 'orders': lifecycle_orders,
                }, ensure_ascii=False, indent=2) + '\n')
                print('Lifecycle fixture ready: 8 stages / unknown values / uncertain action / MES writes 0', flush=True)

        if review_fixture:
            import json
            from rest_framework.test import APIClient
            from production.plan_bom import read_bom
            source = read_bom(approved_plan.part_no, user.pk)
            from production.plan_material_selection import search_materials
            external = search_materials(approved_plan, source, 'RESIN', user.pk, reader=SyntheticBomReader(user.pk))[0]
            api = APIClient()
            api.force_authenticate(user)
            result = api.post('/api/production/plan-workflow/', {
                'start': '2026-10-14', 'end': '2026-10-14', 'plan_type': 'injection',
                'action': 'approve', 'confirmed': True, 'plan_id': approved_plan.pk,
                'uid': str(approved_plan.work_uid), 'version': approved_plan.work_version,
                'bom_hash': source['hash'], 'bom_version': source['version'],
                'inputs': [{'source_row_id': row['source_row_id'],
                    'material_code': 'RESIN' if row['replaceable'] else row['material_code'],
                    **({'external_reason': 'SYNTHETIC reviewed exception', 'search_token': external['search_token']}
                       if row['replaceable'] else {})}
                    for row in source['inputs']],
                'resource_code': approved_plan.machine_name, 'mold_code': '',
                'reason': 'SYNTHETIC complete three-input approval for local UI review'}, format='json')
            if result.status_code != 201:
                raise RuntimeError(f'Synthetic BOM approval failed: {result.status_code} {result.data}')
            output = ROOT / 'output' / 'plan-review-fixture'
            output.mkdir(parents=True, exist_ok=True)
            (output / 'seed.json').write_text(json.dumps({'synthetic': True, 'date': '2026-10-14',
                'identity_plan': {'id': identity_plan.pk, 'uid': str(identity_plan.work_uid),
                    'snapshot': snapshot(identity_plan)},
                'inactive_candidate': {'uid': str(candidate.uid), 'active': False, 'snapshot': historical},
                'approved_plan': {'id': approved_plan.pk, 'uid': str(approved_plan.work_uid),
                    'snapshot': snapshot(approved_plan), 'approval': result.data}}, ensure_ascii=False,
                indent=2, default=str) + '\n')
        call_command('runserver', f'127.0.0.1:{preview_port}', use_reloader=False)
else:
    from django.test.runner import DiscoverRunner
    labels = ['production.test_plan_master_gaps', 'production.test_plan_master_gaps_views',
        'production.test_plan_daily_orders', 'production.test_plan_daily_dispatch',
        'production.test_plan_material_sources', 'production.test_plan_material_proposal_logic', 'production.test_plan_material_selection', 'production.test_plan_material_batch',
        'production.test_plan_bom', 'production.test_plan_bom_views', 'production.test_plan_service_transport', 'production.test_plan_service_recovery', 'production.test_mes_create_diagnostic', 'production.test_mes_create_diagnostic_views', 'production.test_plan_workflow_credentials', 'production.test_plan_workflow', 'production.test_plan_workflow_read_context', 'production.test_plan_workflow_performance', 'production.test_plan_workflow_transport', 'production.test_mes_execution_contract',
        'production.test_plan_workflow_concurrency', 'production.test_mes_delivery', 'production.test_mes_task_actions', 'injection.tests']
    if '--diagnostic' in sys.argv:
        labels = ['production.test_mes_create_diagnostic', 'production.test_mes_create_diagnostic_views', 'production.test_plan_workflow_credentials']
    requested_labels = [arg for arg in sys.argv[1:] if arg.startswith(('production.', 'injection.', 'analytics.'))]
    if requested_labels:
        labels = requested_labels
    with patch('requests.sessions.Session.request', side_effect=AssertionError('MES network forbidden in isolated tests')):
        raise SystemExit(DiscoverRunner(verbosity=2).run_tests(labels))
