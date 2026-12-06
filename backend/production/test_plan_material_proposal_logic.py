"""Pure stored-evidence proposal tests. No database, credentials or MES IO."""
from copy import deepcopy
from decimal import Decimal
import unittest

from .plan_material_proposal_logic import build_proposal


def material(code='RESIN-A', identity='101', *, sequence=1, source_id='11', raw=True,
             numerator='0.25', denominator='1'):
    return {
        'source_row_id': source_id, 'seq': sequence, 'material_id': identity,
        'material_code': code, 'material_name': code, 'material_version': '',
        'unit_id': '1', 'unit_name': 'KG', 'numerator': numerator, 'denominator': denominator,
        'replaceable': raw, 'category_code': 'CAT-011' if raw else 'OTHER',
        'feeding_control': {'lineSeq': str(sequence), 'inputAmountNumerator': numerator,
                            'inputQcState': '[1,2]', 'feedFlag': 0, 'backFlush': 0, 'limit': 1},
    }


def fixtures():
    plan = {'uid': 'synthetic-uid', 'version': 3, 'plan_type': 'injection', 'plan_date': '2026-12-07',
            'machine_name': '850T-1', 'part_no': 'PART-1', 'sequence': 1, 'planned_quantity': '100'}
    rows = [material(), material('FIXED', '201', sequence=2, source_id='12', raw=False, numerator='0.1')]
    bom = {'id': '1', 'part_no': 'PART-1', 'version': 'V1', 'hash': 'bom-hash',
           'setup': {'process_code': 'ZS'}, 'inputs': rows}
    catalog = {'dataset_id': 7, 'materials': [{**row, 'selectable': True} for row in rows] + [
        {**material('RESIN-B', '102'), 'selectable': True},
        {**material('RESIN-C', '103'), 'selectable': True},
    ]}
    return {'plan': plan, 'bom_source': bom, 'catalog': catalog, 'previous': None,
            'mes_history': None, 'refreshed_at': '2026-12-06T10:00:00+08:00'}


def history(kind='wj', code='RESIN-A', identity='101', ratio='0.25'):
    rows = fixtures()['bom_source']['inputs']
    rows[0].update(material_code=code, material_id=identity, numerator=ratio)
    if kind == 'wj':
        return {'inputs': rows, 'date': '2026-12-03', 'actor_name': '검수자', 'machine_name': '850T-1'}
    return {'inputs': rows, 'date': '2026-12-02', 'work_order_code': 'GD-1', 'resource_code': '850T-2'}


class MaterialProposalTests(unittest.TestCase):
    def test_bom_fallback_is_eligible_when_inventory_and_quality_are_verified(self):
        result = build_proposal(**fixtures())
        self.assertEqual(result['source'], {'kind': 'bom'})
        self.assertEqual(result['warnings'], [])
        self.assertTrue(result['can_batch_approve'])
        self.assertEqual([row['required_quantity'] for row in result['inputs']], ['25', '10'])
        self.assertEqual(result['resource_code'], '850T-1')

    def test_wj_then_mes_then_bom_priority_and_provenance(self):
        inputs = fixtures()
        inputs['previous'] = history(code='RESIN-B', identity='102')
        inputs['mes_history'] = history('mes', code='RESIN-C', identity='103')
        result = build_proposal(**inputs)
        self.assertEqual(result['inputs'][0]['material_code'], 'RESIN-B')
        self.assertEqual(result['source']['kind'], 'wj_confirmation')
        self.assertTrue(result['source']['same_machine'])
        self.assertEqual(result['source']['actor_name'], '검수자')
        self.assertEqual(result['inputs'][0]['source'], result['source'])
        self.assertEqual(result['inputs'][1]['source'], {'kind': 'bom'})
        inputs['previous'] = None
        result = build_proposal(**inputs)
        self.assertEqual(result['inputs'][0]['material_code'], 'RESIN-C')
        self.assertEqual(result['source']['kind'], 'mes_work_order')
        self.assertEqual(result['source']['work_order_code'], 'GD-1')
        self.assertFalse(result['source']['same_machine'])

    def test_identical_sources_do_not_generate_conflict_for_equivalent_ratios(self):
        inputs = fixtures()
        inputs['previous'] = history(ratio='1')
        inputs['previous']['inputs'][0]['denominator'] = '4'
        inputs['mes_history'] = history('mes', ratio='0.2500000')
        result = build_proposal(**inputs)
        self.assertEqual(result['warnings'], [])
        self.assertTrue(result['can_batch_approve'])
        self.assertEqual(result['inputs'][0]['numerator'], '0.25')
        self.assertEqual(result['inputs'][0]['denominator'], '1')

    def test_code_or_ratio_disagreement_requires_individual_confirmation(self):
        for updates in ({'material_code': 'RESIN-B', 'material_id': '102'}, {'numerator': '0.26'}):
            inputs = fixtures()
            inputs['previous'] = history()
            inputs['previous']['inputs'][0].update(updates)
            result = build_proposal(**inputs)
            with self.subTest(updates=updates):
                self.assertIn('material_source_conflict', result['warnings'])
                self.assertFalse(result['can_batch_approve'])

    def test_fixed_inputs_and_current_feeding_controls_are_not_overwritten(self):
        inputs = fixtures()
        inputs['previous'] = history(ratio='0.3')
        inputs['previous']['inputs'][0]['feeding_control']['inputQcState'] = '[3]'
        inputs['previous']['inputs'][0]['feeding_control']['feedFlag'] = 1
        inputs['previous']['inputs'][1].update(material_code='OTHER-FIXED', numerator='9')
        result = build_proposal(**inputs)
        self.assertEqual(result['inputs'][1]['material_code'], 'FIXED')
        self.assertEqual(result['inputs'][1]['numerator'], '0.1')
        self.assertEqual(result['inputs'][0]['feeding_control']['inputQcState'], '[1,2]')
        self.assertEqual(result['inputs'][0]['feeding_control']['feedFlag'], 0)
        self.assertEqual(result['inputs'][0]['feeding_control']['inputAmountNumerator'], '0.3')

    def test_mapping_prefers_source_id_then_unique_sequence_never_list_position(self):
        inputs = fixtures()
        inputs['previous'] = history(code='RESIN-B', identity='102')
        inputs['previous']['inputs'].reverse()
        # Keep the known row ID while sequence ordering has changed.
        inputs['previous']['inputs'][1]['seq'] = 99
        result = build_proposal(**inputs)
        self.assertEqual(result['inputs'][0]['material_code'], 'RESIN-B')
        inputs['previous']['inputs'][1]['source_row_id'] = 'old-id'
        inputs['previous']['inputs'][1]['seq'] = '1'
        result = build_proposal(**inputs)
        self.assertEqual(result['inputs'][0]['material_code'], 'RESIN-B')
        del inputs['previous']['inputs'][1]['seq']
        result = build_proposal(**inputs)
        self.assertEqual(result['inputs'][0]['material_code'], 'RESIN-A')
        self.assertIn('material_default_unmapped', result['warnings'])

    def test_ambiguous_or_incomplete_high_priority_source_falls_back_to_current_bom(self):
        for defect in ('duplicate', 'missing', 'unit', 'extra'):
            inputs = fixtures()
            inputs['previous'] = history(code='RESIN-B', identity='102')
            inputs['mes_history'] = history('mes', code='RESIN-C', identity='103')
            rows = inputs['previous']['inputs']
            if defect == 'duplicate':
                rows[1]['source_row_id'] = rows[0]['source_row_id']
            elif defect == 'missing':
                rows.pop()
            elif defect == 'extra':
                rows.append(material(source_id='99', sequence=3))
            else:
                rows[0]['unit_name'] = 'EA'
            result = build_proposal(**inputs)
            with self.subTest(defect=defect):
                self.assertEqual(result['source'], {'kind': 'bom'})
                self.assertEqual(result['inputs'][0]['material_code'], 'RESIN-A')
                self.assertIn('material_default_unmapped', result['warnings'])
                self.assertFalse(result['can_batch_approve'])

    def test_nonrepresentable_or_unsupported_ratio_is_not_rounded(self):
        for numerator, denominator in (('1', '3'), ('0', '1'), ('1.00000000001', '1'), ('1', '0')):
            inputs = fixtures()
            inputs['previous'] = history(ratio=numerator)
            inputs['previous']['inputs'][0]['denominator'] = denominator
            result = build_proposal(**inputs)
            with self.subTest(numerator=numerator, denominator=denominator):
                self.assertIn('material_default_unmapped', result['warnings'])
                self.assertEqual(result['inputs'][0]['numerator'], '0.25')
        inputs = fixtures()
        inputs['bom_source']['inputs'][0]['denominator'] = '2'
        inputs['previous'] = history()
        result = build_proposal(**inputs)
        self.assertIn('material_default_unmapped', result['warnings'])
        self.assertEqual(result['inputs'][0]['denominator'], '2')

    def test_current_inventory_identity_is_used_for_a_changed_raw_material(self):
        inputs = fixtures()
        inputs['previous'] = history(code='RESIN-B', identity='old-id')
        result = build_proposal(**inputs)
        self.assertEqual(result['inputs'][0]['material_id'], '102')
        self.assertNotIn('material_not_in_inventory', result['warnings'])

    def test_missing_unselectable_wrong_unit_or_wrong_identity_inventory_blocks_batch(self):
        for defect in ('missing', 'unselectable', 'unit', 'identity'):
            inputs = fixtures()
            row = inputs['catalog']['materials'][0]
            if defect == 'missing':
                inputs['catalog']['materials'].pop(0)
            elif defect == 'unselectable':
                row['selectable'] = False
            elif defect == 'unit':
                row['unit_id'] = '2'
            else:
                row['material_id'] = '999'
            result = build_proposal(**inputs)
            with self.subTest(defect=defect):
                self.assertIn('material_not_in_inventory', result['warnings'])
                self.assertFalse(result['can_batch_approve'])

    def test_unverified_input_quality_blocks_batch(self):
        for value in (None, '[1]', '[1,2,3]', '[true,2]', '[1,1]', 'bad'):
            inputs = fixtures()
            inputs['bom_source']['inputs'][0]['feeding_control']['inputQcState'] = value
            result = build_proposal(**inputs)
            with self.subTest(value=value):
                self.assertIn('input_quality_default_unverified', result['warnings'])
                self.assertFalse(result['can_batch_approve'])

    def test_missing_mismatched_or_empty_bom_never_approves_historical_inputs_alone(self):
        for source in (None, {}, {'part_no': 'PART-1', 'hash': 'h', 'inputs': []}):
            inputs = fixtures()
            inputs['bom_source'] = source
            inputs['previous'] = history()
            result = build_proposal(**inputs)
            with self.subTest(source=source):
                self.assertEqual(result['inputs'], [])
                self.assertIsNone(result['bom_source'])
                self.assertIn('bom_missing', result['warnings'])
                self.assertFalse(result['can_batch_approve'])
        inputs = fixtures()
        inputs['bom_source']['part_no'] = 'OTHER'
        self.assertIn('bom_missing', build_proposal(**inputs)['warnings'])

    def test_no_part_and_invalid_or_inexact_plan_quantity_block_batch(self):
        inputs = fixtures()
        inputs['plan']['part_no'] = ''
        self.assertIn('missing_part', build_proposal(**inputs)['warnings'])
        for value in (None, True, 0.1, '-1', 'NaN', '1.00000000001', '1000000000000001'):
            inputs = fixtures()
            inputs['plan']['planned_quantity'] = value
            result = build_proposal(**inputs)
            with self.subTest(value=value):
                self.assertIn('plan_quantity_review', result['warnings'])
                self.assertIsNone(result['inputs'][0]['required_quantity'])
                self.assertFalse(result['can_batch_approve'])

    def test_exact_required_quantity_and_zero_are_preserved(self):
        inputs = fixtures()
        inputs['plan']['planned_quantity'] = Decimal('12.5')
        self.assertEqual(build_proposal(**inputs)['inputs'][0]['required_quantity'], '3.125')
        inputs['plan']['planned_quantity'] = '0'
        self.assertEqual(build_proposal(**inputs)['inputs'][0]['required_quantity'], '0')
        # Multiply before dividing: an exactly cancelling ratio is never rounded.
        inputs['plan']['planned_quantity'] = '3'
        inputs['bom_source']['inputs'][0].update(numerator='1', denominator='3')
        self.assertEqual(build_proposal(**inputs)['inputs'][0]['required_quantity'], '1')

    def test_incomplete_bom_identity_does_not_become_batch_eligible(self):
        for key in ('material_id', 'unit_id', 'unit_name', 'material_code'):
            inputs = fixtures()
            inputs['bom_source']['inputs'][0][key] = None
            result = build_proposal(**inputs)
            with self.subTest(key=key):
                self.assertIn('bom_missing', result['warnings'])
                self.assertFalse(result['can_batch_approve'])

    def test_hash_ignores_display_names_and_refresh_time_but_binds_reviewable_inputs(self):
        inputs = fixtures()
        inputs['previous'] = history()
        first = build_proposal(**inputs)
        inputs['previous']['actor_name'] = '다른 표시명'
        inputs['refreshed_at'] = '2026-12-06T11:00:00+08:00'
        self.assertEqual(build_proposal(**inputs)['proposal_hash'], first['proposal_hash'])
        for mutate in (
            lambda value: value['plan'].update(version=4),
            lambda value: value['plan'].update(planned_quantity='101'),
            lambda value: value['plan'].update(machine_name='850T-2'),
            lambda value: value['bom_source'].update(hash='changed'),
            lambda value: value['previous']['inputs'][0].update(numerator='0.3'),
            lambda value: value['catalog'].update(dataset_id=8),
        ):
            changed = deepcopy(inputs)
            mutate(changed)
            self.assertNotEqual(build_proposal(**changed)['proposal_hash'], first['proposal_hash'])

    def test_upstream_warning_is_preserved_and_inputs_are_not_mutated(self):
        inputs = fixtures()
        inputs['previous'] = history(ratio='0.3')
        before = deepcopy(inputs)
        result = build_proposal(**inputs, source_warnings=['mes_history_unavailable', 'mes_history_unavailable'])
        self.assertEqual(result['warnings'].count('mes_history_unavailable'), 1)
        self.assertFalse(result['can_batch_approve'])
        self.assertEqual(inputs, before)


if __name__ == '__main__':
    unittest.main()
