"""Synthetic-only persisted source cache and bounded, read-only MES contracts."""
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.db import transaction
from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .models import PlanMaterialSourceSnapshot
from .plan_bom import BOM_DETAIL, BOM_LIST, ROUTE_DETAIL
from .plan_material_sources import (INPUT_DETAIL, WO_LIST, MaterialSourceReader,
                                    cached_source_payload, refresh_part_source)
from .test_plan_bom import FixtureReader, PART


def order(identity=2, *, created_at=1796515200000, code=None, part_no=PART):
    return {'workOrderId': identity, 'workOrderCode': code or f'SYNTHETIC-GD-{identity}',
            'createdAt': created_at, 'materialInfo': {'baseInfo': {'code': part_no}},
            'resourceCode': '850T-1'}


class SourceFixtureReader(FixtureReader):
    def __init__(self):
        super().__init__()
        self.orders = {'page': 1, 'total': 2,
                       'list': [order(), order(1, created_at=1796428800000)]}
        self.inputs = [{'seq': row['seq'], 'material': deepcopy(row['material']),
                        'unitId': row['unitId'], 'unitName': row['unitName'],
                        'inputAmountNumerator': row['inputAmountNumerator'],
                        'inputAmountDenominator': row['inputAmountDenominator'],
                        'inputAmount': '123.456'} for row in self.bom['bomInputMaterials']]
        self.failure_path = None
        self.envelope = {}

    def post(self, path, payload):
        if path == self.failure_path:
            raise RuntimeError('provider raw secret should never persist')
        if path not in (WO_LIST, INPUT_DETAIL):
            return super().post(path, payload)
        self.calls.append((path, deepcopy(payload)))
        data = self.orders if path == WO_LIST else self.inputs
        return {'code': 200, 'data': deepcopy(data), 'needCheck': None,
                'fieldPermission': None, **self.envelope}


class MaterialSourceReaderTests(SimpleTestCase):
    def test_only_explicit_read_paths_are_allowed_and_always_write_false(self):
        transport = MagicMock()
        with patch('production.plan_service_transport.PlanMesServiceTransport', return_value=transport):
            reader = MaterialSourceReader(3)
        for path in (WO_LIST, INPUT_DETAIL, BOM_LIST, BOM_DETAIL, ROUTE_DETAIL):
            reader.post(path, {'synthetic': True})
            transport._post.assert_called_with(path, {'synthetic': True}, write=False)
        count = transport._post.call_count
        for path in ('/med/open/v2/work_order/_dispatch', '/med/open/v2/work_order/batch_close',
                     '/mfg/open/v2/produce_task/_start', '/unknown'):
            with self.subTest(path=path), self.assertRaisesMessage(ValidationError, 'material_source_route_not_supported'):
                reader.post(path, {})
        self.assertEqual(transport._post.call_count, count)


class PlanMaterialSourceTests(TransactionTestCase):
    def setUp(self):
        self.plan = SimpleNamespace(plan_type='injection', part_no=PART, machine_name='850T-1')
        self.reader = SourceFixtureReader()

    def refresh(self, **kwargs):
        return refresh_part_source(self.plan, 1, reader=self.reader, **kwargs)

    def test_complete_bounded_list_selects_latest_not_response_position(self):
        snapshot = self.refresh()
        payload = cached_source_payload(snapshot)
        self.assertEqual(payload['warnings'], [])
        self.assertEqual(payload['bom_source']['part_no'], PART)
        self.assertEqual(payload['mes_history']['work_order_code'], 'SYNTHETIC-GD-2')
        self.assertEqual(payload['mes_history']['date'], '2026-12-06')
        self.assertEqual(payload['mes_history']['resource_code'], '850T-1')
        self.assertEqual(self.reader.calls, [
            (BOM_LIST, {'materialCode': PART, 'page': 1, 'size': 100}),
            (BOM_DETAIL, {'id': 100}), (ROUTE_DETAIL, {'id': 200}),
            (WO_LIST, {'mainOutputMaterialCode': PART, 'page': 1, 'size': 100}),
            (INPUT_DETAIL, {'workOrderCode': 'SYNTHETIC-GD-2', 'workOrderId': 2, 'warehouseFlag': False}),
        ])
        snapshot.refresh_from_db()
        self.assertEqual(snapshot.payload['mes_history'], payload['mes_history'])

    def test_same_time_uses_exact_identifier_tie_breaker(self):
        self.reader.orders['list'] = [order(9007199254740993), order(9007199254740992)]
        snapshot = self.refresh()
        self.assertEqual(snapshot.payload['mes_history']['work_order_code'], 'SYNTHETIC-GD-9007199254740993')

    def test_cache_is_per_part_across_machine_rows_and_force_bypasses_ttl(self):
        first = self.refresh()
        self.reader.calls.clear()
        self.plan.machine_name = '1400T-4'
        again = self.refresh()
        self.assertEqual(first.pk, again.pk)
        self.assertEqual(self.reader.calls, [])
        self.refresh(force=True)
        self.assertEqual(len(self.reader.calls), 5)
        self.assertEqual(PlanMaterialSourceSnapshot.objects.count(), 1)

    def test_cache_separates_plan_types_and_enforces_matching_bom_process(self):
        self.refresh()
        self.plan.plan_type = 'machining'
        snapshot = self.refresh()
        self.assertIsNone(snapshot.payload['bom_source'])
        self.assertIn('material_source_process_mismatch', snapshot.payload['warnings'])
        self.assertEqual(PlanMaterialSourceSnapshot.objects.count(), 2)

    def test_ttl_exact_boundary_and_absent_cache_warn_without_any_io(self):
        snapshot = self.refresh()
        stamp = snapshot.refreshed_at
        with self.assertNumQueries(0):
            self.assertEqual(cached_source_payload(snapshot, stamp + timedelta(seconds=599))['warnings'], [])
            self.assertIn('material_source_refresh_required',
                          cached_source_payload(snapshot, stamp + timedelta(seconds=600))['warnings'])
            self.assertIn('material_source_refresh_required',
                          cached_source_payload(snapshot, stamp - timedelta(seconds=1))['warnings'])
            self.assertEqual(cached_source_payload(None), {
                'bom_source': None, 'mes_history': None,
                'warnings': ['material_source_refresh_required'], 'refreshed_at': None})
        result = cached_source_payload(snapshot)
        result['bom_source']['inputs'].clear()
        self.assertEqual(len(snapshot.payload['bom_source']['inputs']), 3)

    def test_expired_cache_explicitly_refreshes_once(self):
        snapshot = self.refresh()
        PlanMaterialSourceSnapshot.objects.filter(pk=snapshot.pk).update(
            refreshed_at=timezone.now() - timedelta(seconds=600))
        self.reader.calls.clear()
        refreshed = self.refresh()
        self.assertEqual(len(self.reader.calls), 5)
        self.assertEqual(cached_source_payload(refreshed)['warnings'], [])
        self.reader.calls.clear()
        self.refresh()
        self.assertEqual(self.reader.calls, [])

    def test_incomplete_or_non_exact_list_never_claims_latest_or_reads_detail(self):
        cases = [
            {'page': 1, 'total': 101, 'list': [order()]},
            {'page': 1, 'total': 2, 'list': [order()]},
            {'page': 2, 'total': 1, 'list': [order()]},
            {'page': 1, 'total': True, 'list': [order()]},
            {'page': 1, 'total': 1, 'list': [order(part_no='OTHER')]},
            {'page': 1, 'total': 1, 'list': [order(created_at='2026-12-06T08:00:00')]},
            {'page': 1, 'total': 1, 'list': [order(created_at=1796515200)]},
            {'page': 1, 'total': 2, 'list': [order(), order()]},
        ]
        for data in cases:
            with self.subTest(data=data):
                self.reader.orders = data
                self.reader.calls.clear()
                result = self.refresh(force=True).payload
                self.assertEqual(result['warnings'], ['mes_history_incomplete'])
                self.assertIsNone(result['mes_history'])
                self.assertNotIn(INPUT_DETAIL, [path for path, _ in self.reader.calls])

    def test_empty_complete_list_falls_back_to_bom_without_invented_history(self):
        self.reader.orders = {'page': 1, 'total': 0, 'list': []}
        result = self.refresh().payload
        self.assertEqual(result['warnings'], [])
        self.assertIsNone(result['mes_history'])
        self.assertIsNotNone(result['bom_source'])
        self.assertEqual(len(self.reader.calls), 4)

    def test_configured_ratio_is_independent_of_actual_fed_quantity(self):
        self.reader.inputs[-1].update(inputAmountNumerator='0.4290000001',
                                      inputAmountDenominator='2', inputAmount='999.876')
        result = self.refresh().payload
        row = result['mes_history']['inputs'][-1]
        self.assertEqual((row['numerator'], row['denominator']), ('0.4290000001', '2'))
        self.assertEqual(row['actual_used_quantity'], '999.876')
        self.assertTrue(row['usage_verified'])
        self.assertEqual(result['warnings'], [])

    def test_missing_or_zero_actual_feed_preserves_candidate_with_warning(self):
        for value in (None, '0', '-1', 'NaN', 0.429):
            with self.subTest(value=value):
                self.reader.inputs[-1]['inputAmount'] = value
                result = self.refresh(force=True).payload
                self.assertEqual(result['warnings'], ['mes_material_usage_unverified'])
                self.assertEqual(result['mes_history']['inputs'][-1]['numerator'], '0.429')
                self.assertFalse(result['mes_history']['usage_verified'])

    def test_invalid_or_unbounded_input_details_are_not_saved_as_candidates(self):
        base = deepcopy(self.reader.inputs)
        cases = [[], base * 7, [dict(base[0], seq=True)],
                 [dict(base[0], inputAmountNumerator='0')],
                 [dict(base[0], inputAmountNumerator=0.4)],
                 [dict(base[0], inputAmountDenominator='NaN')],
                 [dict(base[0], unitId=False)], base + [base[0]]]
        for inputs in cases:
            with self.subTest(inputs=inputs):
                self.reader.inputs = inputs
                result = self.refresh(force=True).payload
                self.assertIsNone(result['mes_history'])
                self.assertEqual(result['warnings'], ['mes_history_incomplete'])

    def test_transport_failure_keeps_fixed_warning_not_exception_or_stale_data(self):
        self.refresh()
        self.reader.failure_path = WO_LIST
        result = self.refresh(force=True).payload
        self.assertIsNone(result['mes_history'])
        self.assertIsNotNone(result['bom_source'])
        self.assertEqual(result['warnings'], ['material_source_refresh_failed'])
        self.assertNotIn('secret', repr(result))
        self.reader.failure_path = BOM_LIST
        result = self.refresh(force=True).payload
        self.assertIsNone(result['bom_source'])
        self.assertIn('material_source_refresh_failed', result['warnings'])
        self.assertNotIn('secret', repr(result))

    def test_permission_or_confirmation_envelope_does_not_create_history(self):
        for envelope in ({'needCheck': 1}, {'needCheck': True},
                         {'fieldPermission': {'noAccess': ['material']}}, {'code': 401}):
            with self.subTest(envelope=envelope):
                self.reader.envelope = envelope
                result = self.refresh(force=True).payload
                self.assertIsNone(result['mes_history'])
                self.assertEqual(result['warnings'], ['material_source_refresh_failed'])

    def test_network_refresh_rejects_outer_transaction_before_provider_call(self):
        with transaction.atomic(), self.assertRaisesMessage(ValidationError, 'material_source_refresh_requires_no_transaction'):
            self.refresh()
        self.assertEqual(self.reader.calls, [])
        self.assertFalse(PlanMaterialSourceSnapshot.objects.exists())

    def test_reader_initialization_failure_is_sanitized_and_persisted(self):
        with patch('production.plan_material_sources.MaterialSourceReader',
                   side_effect=RuntimeError('secret provider failure')):
            result = refresh_part_source(self.plan, 1).payload
        self.assertEqual(result, {'bom_source': None, 'mes_history': None,
                                  'warnings': ['material_source_refresh_failed']})

    def test_invalid_actor_or_plan_key_is_rejected_without_mes_reads(self):
        for actor in (0, True, None):
            with self.subTest(actor=actor), self.assertRaises(ValidationError):
                refresh_part_source(self.plan, actor, reader=self.reader)
        self.plan.part_no = ''
        with self.assertRaisesMessage(ValidationError, 'material_source_part_required'):
            self.refresh()
        self.assertEqual(self.reader.calls, [])
