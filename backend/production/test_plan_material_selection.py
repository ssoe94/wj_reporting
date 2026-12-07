"""09i raw-slot authorization: fixed local masters, never a provider write."""
from copy import deepcopy
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from inventory.models import RawMaterialMESDataset
from .models import PlanMaterialApproval, PlanMaterialSourceSnapshot, PlanMesRequest
from .plan_bom import MATERIAL_LIST, read_bom, resolve_inputs
from .plan_material_selection import (search_materials, validate_selection,
                                      SEARCH_LIMIT)
from .test_plan_bom import FixtureReader, PART, input_row, material
from .test_plan_workflow import new_plan

URL = '/api/production/plan-workflow/'
SCOPE = {'start': '2026-10-08', 'end': '2026-10-08', 'plan_type': 'injection'}


class RawSlotSelectionTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='slot-fixture', is_staff=True, is_superuser=True)
        self.api = APIClient()
        self.api.force_authenticate(self.user)
        self.plan = new_plan(actor=self.user, part=PART, quantity=800, machine='850T-1', sequence=0)
        self.reader = FixtureReader()
        self.reader.bom['bomInputMaterials'] = [input_row(101 + index, 11 + index, f'RESIN-{index}',
            10 + index, '0.84', raw=True) for index in range(4)] + [input_row(190, 90, 'FIXED', 20, '1')]
        self.reader.bom['bomInputMaterials'][1]['bomFeedingControls'][0]['backFlush']['code'] = 0
        self.reader.materials = [material(99, 'EXTERNAL', category='CAT-011', unit_id=2, unit_name='KG')]
        self.source = read_bom(PART, self.user.pk, reader=self.reader)
        self.cache = PlanMaterialSourceSnapshot.objects.create(plan_type='injection', part_no=PART,
            payload={'bom_source': self.source, 'mes_history': None, 'warnings': []})

    def inputs(self, choices=(0,)):
        return [{'source_row_id': self.source['inputs'][index]['source_row_id'],
                 'material_code': self.source['inputs'][index]['material_code']} for index in (*choices, 4)]

    def approval(self, inputs):
        return {**SCOPE, 'action': 'approve', 'confirmed': True, 'plan_id': self.plan.pk, 'uid': str(self.plan.work_uid),
            'version': self.plan.work_version, 'bom_hash': self.source['hash'],
            'bom_version': self.source['version'], 'inputs': inputs, 'resource_code': self.plan.machine_name,
            'mold_code': '', 'reason': 'SYNTHETIC selected resin confirmation'}

    def post(self, inputs):
        with patch('production.plan_bom.BomReader', return_value=self.reader):
            return self.api.post(URL, self.approval(inputs), format='json')

    def external(self):
        option = search_materials(self.plan, self.source, 'EXTERNAL', self.user.pk, reader=self.reader)[0]
        return {'source_row_id': option['source_row_id'], 'material_code': option['material_code'],
            'search_token': option['search_token'], 'external_reason': 'BOM 외 원료: 현장 재고 확인'}

    def test_four_raw_choices_approve_one_and_payload_needs_quantity_times_point84(self):
        response = self.post(self.inputs((1,)))
        self.assertEqual(response.status_code, 201, response.data)
        saved = PlanMaterialApproval.objects.get().snapshot
        self.assertEqual(saved['bom_source'], self.source)
        self.assertEqual([row['material_code'] for row in saved['inputs']], ['RESIN-1', 'FIXED'])
        self.assertEqual([row['required_quantity'] for row in saved['inputs']], ['672', '800'])
        self.assertEqual(saved['inputs'][0]['feeding_control'], self.source['inputs'][1]['feeding_control'])
        group = self.api.get(URL, SCOPE).data['preview'][0]
        prepared = self.api.post(URL, {**SCOPE, 'action': 'prepare', 'keys': [group['key']]}, format='json')
        self.assertEqual(prepared.status_code, 200, prepared.data)
        payload = PlanMesRequest.objects.get().contract['payload']
        self.assertEqual(payload['useBomFlag'], 0)
        self.assertEqual([row['materialCode'] for row in payload['inputMaterialOpenV2COs']], ['RESIN-1', 'FIXED'])
        self.assertEqual(payload['inputMaterialOpenV2COs'][0]['subInputAmountNumerator'], '0.84')

    def test_two_raw_blend_preserves_fixed_row_and_individual_controls(self):
        inputs = self.inputs((0, 1))
        inputs[0]['numerator'], inputs[1]['numerator'] = '0.5', '0.34'
        response = self.post(inputs)
        self.assertEqual(response.status_code, 201, response.data)
        rows = PlanMaterialApproval.objects.get().snapshot['inputs']
        self.assertEqual([row['required_quantity'] for row in rows], ['400', '272', '800'])
        self.assertEqual([row['feeding_control']['backFlush'] for row in rows[:2]], [1, 0])
        for key, value in self.source['inputs'][4].items():
            self.assertEqual(rows[2][key], value)

    def test_one_to_three_raw_choices_only_and_fixed_rows_cannot_be_removed_or_changed(self):
        cases = [self.inputs(()), self.inputs((0, 1, 2, 3)), self.inputs((0, 0)), self.inputs()[:-1],
                 [{**self.inputs()[0], 'source_row_id': '102'}, self.inputs()[1]],
                 [self.inputs()[0], {**self.inputs()[1], 'material_code': 'RESIN-2'}],
                 [self.inputs()[0], {**self.inputs()[1], 'numerator': '1'}]]
        for inputs in cases:
            with self.subTest(inputs=inputs):
                response = self.post(inputs)
                self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(PlanMaterialApproval.objects.exists())
        self.assertEqual(self.post(self.inputs((0, 1, 2))).status_code, 201)

    def test_candidate_outside_union_requires_both_search_proof_and_reason(self):
        external = self.external()
        for missing in ('search_token', 'external_reason'):
            candidate = {key: value for key, value in external.items() if key != missing}
            response = self.post([candidate, self.inputs()[1]])
            self.assertEqual(response.status_code, 400, response.data)
        candidate = {**external, 'material_code': 'UNSEARCHED'}
        self.assertEqual(self.post([candidate, self.inputs()[1]]).status_code, 400)
        self.assertFalse(PlanMaterialApproval.objects.exists())

    def test_external_search_selection_saves_reason_and_first_raw_controls(self):
        response = self.post([self.external(), self.inputs()[1]])
        self.assertEqual(response.status_code, 201, response.data)
        rows = PlanMaterialApproval.objects.get().snapshot['inputs']
        self.assertEqual(rows[0]['material_code'], 'EXTERNAL')
        self.assertEqual(rows[0]['feeding_control'], self.source['inputs'][0]['feeding_control'])
        self.assertEqual(rows[0]['external_reason'], 'BOM 외 원료: 현장 재고 확인')
        self.assertNotIn('search_token', rows[0])

    def test_search_proof_bound_to_actor_plan_revision_and_fresh_bom(self):
        external = self.external()
        for actor, plan, source in (
            (self.user.pk + 1, self.plan, self.source),
            (self.user.pk, new_plan(actor=self.user, part=PART, machine='850T-2'), self.source),
            (self.user.pk, self.plan, {**self.source, 'hash': 'changed'}),
        ):
            with self.subTest(actor=actor, plan=plan.pk, hash=source['hash']), self.assertRaises(ValidationError):
                validate_selection(plan, source, [external], [], actor)
        self.plan.work_version += 1
        with self.assertRaises(ValidationError):
            validate_selection(self.plan, self.source, [external], [], self.user.pk)

    def test_expired_and_tampered_search_tokens_cannot_approve(self):
        with patch('django.core.signing.time.time', return_value=1):
            expired = self.external()
        self.assertEqual(self.post([expired, self.inputs()[1]]).status_code, 400)
        tampered = self.external()
        tampered['search_token'] += 'modified'
        self.assertEqual(self.post([tampered, self.inputs()[1]]).status_code, 400)
        self.assertFalse(PlanMaterialApproval.objects.exists())

    def test_external_blend_shares_first_raw_control_but_gets_unique_sequences(self):
        first = self.source['inputs'][0]
        other = material(98, 'EXTERNAL-2', category='CAT-011', unit_id=2, unit_name='KG')
        self.reader.materials.append(other)
        rows = resolve_inputs(self.source, [self.inputs()[0],
            {'source_row_id': first['source_row_id'], 'material_code': 'EXTERNAL'},
            {'source_row_id': first['source_row_id'], 'material_code': 'EXTERNAL-2'}, self.inputs()[1]],
            self.user.pk, reader=self.reader)
        raw = [row for row in rows if row['replaceable']]
        self.assertEqual(len({row['seq'] for row in rows}), len(rows))
        self.assertEqual(len(raw), 3)
        self.assertTrue(all(row['feeding_control'] == first['feeding_control'] for row in raw))

    def test_fresh_master_identity_must_equal_signed_search_identity(self):
        external = self.external()
        self.reader.materials[0]['baseInfo']['id'] = 999
        self.assertEqual(self.post([external, self.inputs()[1]]).status_code, 400)
        self.assertFalse(PlanMaterialApproval.objects.exists())

    def test_search_requires_two_code_characters_and_never_reads_for_short_or_no_raw(self):
        for code in ('', 'A', ' A ', None):
            self.reader.calls.clear()
            with self.assertRaises(ValidationError):
                search_materials(self.plan, self.source, code, self.user.pk, reader=self.reader)
            self.assertEqual(self.reader.calls, [])
        self.reader.calls.clear()
        fixed = {**self.source, 'inputs': [self.source['inputs'][4]]}
        self.assertEqual(search_materials(self.plan, fixed, 'EXTERNAL', self.user.pk, reader=self.reader), [])
        self.assertEqual(self.reader.calls, [])

    def test_search_max_twenty_exact_master_codes_and_excludes_nonraw_wrong_unit_disabled(self):
        RawMaterialMESDataset.objects.create(kind='inventory', payload=[
            {'material': {'code': f'EXT-{index:02}'}} for index in range(50)])
        calls = []
        class Reader:
            def post(_self, path, payload):
                calls.append((path, deepcopy(payload)))
                rows = [material(200 + index, code, category='CAT-011', unit_id=2, unit_name='KG')
                        for index, code in enumerate(payload['codes'])]
                rows[0]['category']['code'] = 'CAT-052'
                rows[1]['unitList'][0]['name'] = 'G'
                rows[2]['baseInfo']['enableFlag']['code'] = 0
                return {'code': 200, 'data': rows}
        results = search_materials(self.plan, self.source, 'EXT', self.user.pk, reader=Reader())
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], MATERIAL_LIST)
        self.assertEqual(len(calls[0][1]['codes']), SEARCH_LIMIT)
        self.assertIn('EXT', calls[0][1]['codes'])
        self.assertEqual(len(results), SEARCH_LIMIT - 3)
        self.assertTrue(all(row['source'] == {'kind': 'search'} for row in results))

    def test_search_view_is_read_only_scoped_and_returns_no_inventory_catalog(self):
        with patch('production.plan_material_selection.BomReader', return_value=self.reader):
            response = self.api.get(URL, {**SCOPE, 'action': 'material_search', 'plan_id': self.plan.pk, 'code': 'EXTERNAL'})
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(len(response.data['material_options']), 1)
            self.assertEqual(self.api.get(URL, {**SCOPE, 'action': 'material_search', 'plan_id': self.plan.pk + 999,
                'code': 'EXTERNAL'}).status_code, 400)
        self.assertFalse(PlanMaterialApproval.objects.exists())
        self.assertFalse(PlanMesRequest.objects.exists())
        self.assertNotIn('catalog', self.api.get(URL, SCOPE).data)

    def test_viewer_cannot_search_provider_materials(self):
        self.api.force_authenticate(get_user_model().objects.create_user(username='slot-viewer'))
        with patch('production.plan_material_selection.BomReader') as reader:
            response = self.api.get(URL, {**SCOPE, 'action': 'material_search', 'plan_id': self.plan.pk, 'code': 'EXTERNAL'})
            self.assertEqual(response.status_code, 403)
            reader.assert_not_called()
