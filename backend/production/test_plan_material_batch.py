from copy import deepcopy
from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TransactionTestCase
from rest_framework.test import APIClient

from inventory.models import RawMaterialMESDataset
from .models import PlanMaterialApproval, PlanMaterialSourceSnapshot, ProductionPlan, PlanWorkflowLock
from .plan_bom import read_bom
from .plan_workflow_read_context import PlanWorkflowReadContext
from .plan_workflow_transport import PlanTransportError
from .test_plan_bom import FixtureReader, PART
from .test_plan_workflow import new_plan

URL = '/api/production/plan-workflow/'
SCOPE = {'start': '2026-10-08', 'end': '2026-10-08', 'plan_type': 'injection'}


class DailyMaterialBatchTests(TransactionTestCase):
    def setUp(self):
        for kind in ('injection', 'machining'):
            PlanWorkflowLock.objects.get_or_create(plan_type=kind)
        self.user = get_user_model().objects.create_user(username='batch-fixture', is_superuser=True, is_staff=True)
        self.api = APIClient()
        self.api.force_authenticate(self.user)
        self.plan = new_plan(actor=self.user, part=PART, machine='850T-1')
        self.reader = FixtureReader()
        self.source = read_bom(PART, self.user.pk, reader=self.reader)
        self.cached = PlanMaterialSourceSnapshot.objects.create(plan_type='injection', part_no=PART,
            payload={'bom_source': self.source, 'mes_history': None, 'warnings': []})
        self.catalog = RawMaterialMESDataset.objects.create(kind='inventory', payload=[
            {'material': {'id': row['material_id'], 'code': row['material_code'],
                          'name': row['material_name'], 'version': row['material_version']},
             'amount': {'amount': '100', 'unit': {'id': row['unit_id'], 'name': row['unit_name']}}}
            for row in self.source['inputs']])
        network = patch('requests.sessions.Session.request', side_effect=AssertionError('MES forbidden'))
        self.network = network.start()
        self.addCleanup(network.stop)
        self.addCleanup(self.network.assert_not_called)

    def body(self, plans=None):
        context = PlanWorkflowReadContext(date(2026, 10, 8), date(2026, 10, 8), 'injection')
        return {**SCOPE, 'action': 'approve_batch', 'reason': 'Synthetic material review', 'rows': [
            {'plan_id': plan.pk, 'uid': str(plan.work_uid), 'version': plan.work_version,
             'proposal_hash': context.proposal(plan)['proposal_hash']} for plan in (plans or [self.plan])]}

    def post(self, body, *, fresh=None, quality=None):
        def current(*args, **kwargs):
            self.assertFalse(connection.in_atomic_block, 'MES reads must precede the plan lock')
            return deepcopy(self.source) if fresh is None else fresh(*args, **kwargs)
        with patch('production.plan_material_batch.read_bom', side_effect=current) as bom, \
                patch('production.plan_material_batch.PlanMesServiceTransport.verify_input_quality_defaults',
                      side_effect=quality) as qc:
            response = self.api.post(URL, body, format='json')
        return response, bom.call_count, qc.call_count

    def test_warning_free_rows_share_fresh_part_read_and_quality_check_and_approve_without_identity_step(self):
        other = new_plan(actor=self.user, part=PART, machine='850T-2')
        response, reads, quality = self.post(self.body([self.plan, other]))
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual([row['state'] for row in response.data['results']], ['approved', 'approved'])
        self.assertEqual((reads, quality), (1, 1))
        approvals = list(PlanMaterialApproval.objects.order_by('pk'))
        self.assertEqual(len(approvals), 2)
        self.assertEqual([row.snapshot['resource_code'] for row in approvals], ['850T-1', '850T-2'])
        self.assertEqual(approvals[0].snapshot['inputs'][2]['required_quantity'], '429')

    def test_warning_rows_are_skipped_without_provider_io(self):
        for warning in ('material_source_conflict', 'bom_missing', 'material_not_in_inventory',
                        'input_quality_default_unverified', 'mes_material_usage_unverified'):
            self.cached.payload['warnings'] = [warning]
            self.cached.save()
            response, reads, quality = self.post(self.body())
            self.assertEqual((response.status_code, reads, quality), (200, 0, 0))
            self.assertEqual(response.data['results'][0]['state'], 'skipped')
            self.assertIn(warning, response.data['results'][0]['blockers'])
        self.assertFalse(PlanMaterialApproval.objects.exists())

    def test_changed_review_hash_or_uid_has_no_provider_io(self):
        for field, value in (('proposal_hash', 'stale'), ('uid', 'wrong'), ('version', 999)):
            body = self.body()
            body['rows'][0][field] = value
            response, reads, quality = self.post(body)
            self.assertEqual(response.data['results'][0]['state'], 'conflict')
            self.assertEqual((reads, quality), (0, 0))

    def test_fresh_bom_mismatch_and_unverified_quality_never_approve(self):
        changed = {**self.source, 'hash': 'changed'}
        response, _, _ = self.post(self.body(), fresh=lambda *a, **kw: changed)
        self.assertEqual(response.data['results'][0]['state'], 'conflict')
        response, _, _ = self.post(self.body(), quality=PlanTransportError('input_quality_default_unverified'))
        self.assertEqual(response.data['results'][0]['state'], 'skipped')
        self.assertFalse(PlanMaterialApproval.objects.exists())

    def test_plan_version_changes_during_read_are_conflicts(self):
        def changed(*args, **kwargs):
            ProductionPlan.objects.filter(pk=self.plan.pk).update(work_version=99)
            return deepcopy(self.source)
        response, _, _ = self.post(self.body(), fresh=changed)
        self.assertEqual(response.data['results'][0]['state'], 'conflict')
        self.assertFalse(PlanMaterialApproval.objects.exists())

    def test_missing_inventory_and_unverified_quality_defaults_skip_in_get_proposal(self):
        self.catalog.payload = []
        self.catalog.save()
        response, reads, _ = self.post(self.body())
        self.assertEqual(reads, 0)
        self.assertIn('material_not_in_inventory', response.data['results'][0]['blockers'])

    def test_permission_date_and_duplicate_bounds_precede_reads(self):
        body = self.body()
        for changed in ({**body, 'end': '2026-10-09'}, {**body, 'rows': body['rows'] * 2}):
            response, reads, _ = self.post(changed)
            self.assertEqual((response.status_code, reads), (400, 0))
        self.api.force_authenticate(get_user_model().objects.create_user(username='batch-viewer'))
        response, reads, _ = self.post(body)
        self.assertEqual((response.status_code, reads), (403, 0))

    def test_all_get_actions_are_db_only(self):
        with patch('production.plan_workflow_views.read_bom') as read:
            for fields, status in (({}, 200), ({'action': 'bom', 'plan_id': self.plan.pk}, 200),
                                   ({'action': 'master_gaps'}, 405)):
                self.assertEqual(self.api.get(URL, {**SCOPE, **fields}).status_code, status)
            read.assert_not_called()
