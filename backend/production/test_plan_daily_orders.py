"""Local daily work-order identity and material-confirmation regressions."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from .models import (
    PlanMaterialApproval, PlanMaterialSourceSnapshot, PlanMesRequest, PlanMesRequestEvent,
    PlanWorkIdentity, PlanWorkOrder, ProductionPlan,
)
from .plan_daily_orders import daily_code, machine_allowed, pilot_machines
from .plan_workflow import (
    approve_materials, lock_type, material_catalog, prepare, preview, replace_uploaded_plans,
    serialize_row, setup_snapshot, snapshot,
)
from .test_plan_workflow import approval_data, new_plan, seed_catalog
from .plan_workflow_read_context import PlanWorkflowReadContext


START = date(2026, 10, 8)
END = date(2026, 10, 10)


class DailyPlanOrderTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='daily-material-reviewer', first_name='Synthetic Reviewer',
            is_staff=True, is_superuser=True,
        )
        self.uploader = get_user_model().objects.create_user(username='daily-plan-uploader')
        seed_catalog()

    def approve(self, plan):
        with transaction.atomic():
            lock_type(plan.plan_type)
            return approve_materials(plan, approval_data(plan), self.user)

    def groups(self):
        return preview(START, END, 'injection')

    def prepare_all(self):
        return prepare(START, END, 'injection', [group['key'] for group in self.groups()], self.user)

    def upload(self, plan, **changes):
        replacement = ProductionPlan(**{
            **{key: getattr(plan, key) for key in snapshot(plan)}, **changes,
        })
        with transaction.atomic():
            replace_uploaded_plans([replacement], [plan.plan_date], plan.plan_type, self.uploader)
        return ProductionPlan.objects.get(pk=replacement.pk)

    def test_adjacent_dates_and_sequences_stay_separate_daily_orders(self):
        plans = [
            new_plan(day=8, machine='850T-17', sequence=1, actor=self.user),
            new_plan(day=8, machine='850T-17', sequence=2, actor=self.user),
            new_plan(day=9, machine='850T-17', sequence=1, actor=self.user),
        ]
        for plan in plans:
            self.approve(plan)
        groups = self.groups()
        self.assertEqual(len(groups), 3)
        self.assertCountEqual([group['members'] for group in groups], [[str(plan.work_uid)] for plan in plans])
        self.assertEqual({group['daily_code'] for group in groups}, {
            'WJ-ZS-20261008-17-1', 'WJ-ZS-20261008-17-2', 'WJ-ZS-20261009-17-1',
        })
        for group in groups:
            self.assertTrue(group['daily_order'])
            self.assertEqual(group['first_date'], group['last_date'])
            self.assertEqual(Decimal(group['quantity']), Decimal('1000'))
        self.prepare_all()
        self.assertEqual(PlanWorkOrder.objects.count(), 3)
        self.assertEqual(PlanMesRequest.objects.count(), 3)

    def test_business_day_is_shanghai_eight_to_next_eight(self):
        plan = new_plan(machine='850T-17', actor=self.user)
        self.approve(plan)
        group = self.groups()[0]
        start, end = map(datetime.fromisoformat, (group['planned_start'], group['planned_end']))
        self.assertEqual(start.isoformat(), '2026-10-08T08:00:00+08:00')
        self.assertEqual(end.isoformat(), '2026-10-09T08:00:00+08:00')
        self.assertEqual(end - start, timedelta(days=1))

    def test_zero_and_one_sequences_have_distinct_daily_codes_and_prepare(self):
        selected = date(2026, 12, 8)
        for sequence, quantity in ((0, 444), (1, 1476)):
            plan = new_plan(machine='850T-1', sequence=sequence, quantity=quantity, actor=self.user)
            plan = self.upload(plan, plan_date=selected)
            self.approve(plan)
        groups = preview(selected, selected, 'injection')
        self.assertEqual({group['daily_code'] for group in groups}, {
            'WJ-ZS-20261208-1-0', 'WJ-ZS-20261208-1-1',
        })
        self.assertEqual({group['sequence'] for group in groups}, {0, 1})
        for group in groups:
            self.assertNotIn('daily_order_identity_invalid', group['blockers'])
            self.assertNotIn('daily_order_duplicate_slot', group['blockers'])
        prepare(selected, selected, 'injection', [group['key'] for group in groups], self.user)
        self.assertEqual(set(PlanWorkOrder.objects.values_list('code', flat=True)), {
            'WJ-ZS-20261208-1-0', 'WJ-ZS-20261208-1-1',
        })

    def test_repeated_prepare_keeps_same_code_order_and_request(self):
        plan = new_plan(machine='850T-17', actor=self.user)
        self.approve(plan)
        first = self.prepare_all()[0]
        order = PlanWorkOrder.objects.get()
        request = PlanMesRequest.objects.get()
        second = self.prepare_all()[0]
        self.assertEqual(first['work_order_code'], 'WJ-ZS-20261008-17-1')
        self.assertEqual(second['work_order_code'], first['work_order_code'])
        self.assertEqual(second['state'], 'unchanged')
        self.assertEqual(PlanWorkOrder.objects.get().uid, order.uid)
        self.assertEqual(PlanMesRequest.objects.get().uid, request.uid)
        self.assertEqual(PlanMesRequestEvent.objects.count(), 1)

    def test_duplicate_machine_date_sequence_blocks_both_without_renumbering(self):
        for part in ('SYNTHETIC-PART-A', 'SYNTHETIC-PART-B'):
            self.approve(new_plan(part=part, machine='850T-17', actor=self.user))
        results = self.prepare_all()
        self.assertEqual(len(results), 2)
        for result in results:
            self.assertEqual(result['state'], 'blocked')
            self.assertIn('daily_order_duplicate_slot', result['blockers'])
        self.assertFalse(PlanWorkOrder.objects.exists())
        self.assertFalse(PlanMesRequest.objects.exists())

    def test_replaced_uid_gets_one_new_generation_and_preserves_closed_order_evidence(self):
        plan = new_plan(machine='850T-17', actor=self.user)
        self.approve(plan)
        self.prepare_all()
        order = PlanWorkOrder.objects.get()
        order.mes_id = '17000000000000007'
        order.observed_at = timezone.now()
        order.observation_complete = True
        order.save(update_fields=['mes_id', 'observed_at', 'observation_complete'])
        request = PlanMesRequest.objects.get()
        request.state = 'confirmed'
        request.save(update_fields=['state'])
        PlanMesRequestEvent.objects.create(request=request, state='confirmed', evidence={
            'complete': True, 'work_order_code': order.code, 'status': 5,
        })
        original_order = PlanWorkOrder.objects.filter(pk=order.pk).values().get()
        original_request = PlanMesRequest.objects.filter(pk=request.pk).values().get()
        original_history = list(request.events.order_by('id').values())
        replacement = self.upload(plan, part_no='SYNTHETIC-REPLACEMENT')
        self.assertNotEqual(replacement.work_uid, plan.work_uid)
        self.approve(replacement)
        result = self.prepare_all()[0]
        self.assertEqual(result['work_order_code'], 'WJ-ZS-20261008-17-1-R2')
        self.assertEqual(result['state'], 'disabled')
        generated = PlanWorkOrder.objects.exclude(pk=order.pk).get()
        self.assertEqual(generated.members, [str(replacement.work_uid)])
        self.assertEqual(generated.approved_snapshot['part_no'], 'SYNTHETIC-REPLACEMENT')
        repeated = self.prepare_all()[0]
        self.assertEqual((repeated['state'], repeated['work_order_code']), ('unchanged', generated.code))
        self.assertEqual(PlanWorkOrder.objects.filter(pk=order.pk).values().get(), original_order)
        self.assertEqual(PlanMesRequest.objects.filter(pk=request.pk).values().get(), original_request)
        self.assertEqual(list(request.events.order_by('id').values()), original_history)
        self.assertEqual(PlanWorkOrder.objects.count(), 2)
        self.assertEqual(PlanMesRequest.objects.count(), 2)

    def test_unresolved_attempted_request_blocks_replacement_generation(self):
        plan = new_plan(machine='850T-17', actor=self.user)
        self.approve(plan)
        self.prepare_all()
        order = PlanWorkOrder.objects.get()
        original_order = PlanWorkOrder.objects.filter(pk=order.pk).values().get()
        request = PlanMesRequest.objects.get()
        request.state, request.attempt = 'uncertain', 1
        request.save(update_fields=['state', 'attempt'])
        PlanMesRequestEvent.objects.create(request=request, state='uncertain', evidence={'code': 'result_unverified'})
        original_history = list(request.events.order_by('id').values())
        replacement = self.upload(plan, part_no='SYNTHETIC-REPLACEMENT')
        self.approve(replacement)
        for _ in range(2):
            result = self.prepare_all()[0]
            self.assertEqual(result['state'], 'blocked')
            self.assertIn('readback_required', result['blockers'])
        self.assertEqual(PlanWorkOrder.objects.filter(pk=order.pk).values().get(), original_order)
        self.assertEqual(list(request.events.order_by('id').values()), original_history)
        self.assertEqual(PlanWorkOrder.objects.count(), 1)
        self.assertEqual(PlanMesRequest.objects.count(), 1)

    def test_missing_part_is_skipped_while_valid_unresolved_identity_can_prepare(self):
        missing = new_plan(part='', machine='850T-17', sequence=1, actor=self.user)
        valid = new_plan(machine='850T-17', sequence=2, actor=self.user)
        PlanWorkIdentity.objects.filter(uid=valid.work_uid).update(resolution='confirmation')
        self.approve(valid)
        groups = self.groups()
        for group in groups:
            self.assertNotIn('identity_confirmation', group['blockers'])
        missing_group = next(group for group in groups if group['members'] == [str(missing.work_uid)])
        self.assertIn('missing_part', missing_group['blockers'])
        results = self.prepare_all()
        self.assertEqual([result['state'] for result in results].count('blocked'), 1)
        self.assertEqual(PlanWorkOrder.objects.get().members, [str(valid.work_uid)])
        self.assertEqual(PlanWorkOrder.objects.get().code, 'WJ-ZS-20261008-17-2')

    def test_quantity_reuploads_keep_confirmation_origin_and_recalculate_requirements(self):
        original = new_plan(machine='850T-17', actor=self.user)
        approval = self.approve(original)
        original_snapshot = approval.snapshot.copy()
        original_at = approval.created_at.isoformat()
        current = original
        for quantity, required in ((1500, Decimal('30')), (2000, Decimal('40'))):
            with self.subTest(quantity=quantity):
                current = self.upload(current, planned_quantity=quantity)
                self.assertEqual(current.work_uid, original.work_uid)
                row = serialize_row(current)
                carried = PlanMaterialApproval.objects.get(revision__work_id=current.work_uid,
                    revision__version=current.work_version)
                self.assertEqual(carried.actor_id, self.user.pk)
                self.assertEqual(row['approval']['actor_id'], self.user.pk)
                self.assertEqual(row['approval']['approved_at'], original_at)
                self.assertEqual(carried.snapshot['confirmation_origin']['approval_id'], approval.pk)
                self.assertEqual(Decimal(carried.snapshot['quantity']), Decimal(quantity))
                self.assertEqual(Decimal(carried.snapshot['inputs'][0]['required_quantity']), required)
                self.assertEqual(setup_snapshot(carried), setup_snapshot(approval))
                self.assertNotIn('material_confirmation', self.groups()[0]['blockers'])
        approval.refresh_from_db()
        self.assertEqual(approval.snapshot, original_snapshot)
        self.assertEqual(current.work_version, original.work_version + 2)

    def test_part_change_invalidates_material_confirmation(self):
        plan = new_plan(machine='850T-17', actor=self.user)
        self.approve(plan)
        replacement = self.upload(plan, part_no='SYNTHETIC-OTHER-PART')
        self.assertNotEqual(replacement.work_uid, plan.work_uid)
        self.assertIsNone(serialize_row(replacement)['approval'])
        self.assertIn('material_confirmation', self.groups()[0]['blockers'])
        self.assertEqual(PlanMaterialApproval.objects.count(), 1)

    def test_machine_change_invalidates_material_confirmation(self):
        plan = new_plan(machine='850T-17', actor=self.user)
        self.approve(plan)
        replacement = self.upload(plan, machine_name='850T-16')
        self.assertNotEqual(replacement.work_uid, plan.work_uid)
        self.assertIsNone(serialize_row(replacement)['approval'])
        self.assertIn('material_confirmation', self.groups()[0]['blockers'])
        self.assertEqual(PlanMaterialApproval.objects.count(), 1)


class DailyOrderIdentityTests(TestCase):
    def test_zero_based_sequence_boundaries(self):
        for sequence in (0, 1, 9999):
            with self.subTest(sequence=sequence):
                self.assertEqual(daily_code('injection', '850T-1', date(2026, 12, 8), sequence),
                                 f'WJ-ZS-20261208-1-{sequence}')

    def test_readable_code_uses_machine_number_and_process(self):
        self.assertEqual(daily_code('injection', '850T-17', date(2026, 12, 7), 1), 'WJ-ZS-20261207-17-1')
        self.assertEqual(daily_code('injection', '1400T-4', date(2026, 12, 7), 2), 'WJ-ZS-20261207-4-2')
        self.assertEqual(daily_code('machining', 'Line A', date(2026, 12, 7), 1), 'WJ-JG-20261207-LINE-A-1')

    def test_invalid_identity_never_generates_fallback_or_random_code(self):
        for plan_type, machine, sequence in (
            ('injection', '850T-18', 1), ('injection', '', 1), ('unknown', '850T-17', 1),
            ('injection', '850T-17', -1), ('injection', '850T-17', True),
            ('injection', '850T-17', False), ('injection', '850T-17', None),
            ('injection', '850T-17', '1'), ('injection', '850T-17', 10000),
        ):
            with self.subTest(plan_type=plan_type, machine=machine, sequence=sequence):
                self.assertIsNone(daily_code(plan_type, machine, START, sequence))

    @override_settings(MES_DAILY_ORDER_MACHINES=[])
    def test_default_empty_pilot_list_blocks_all_machines(self):
        self.assertEqual(pilot_machines(), [])
        for machine in ('850T-17', '1400T-4', 'Line A'):
            self.assertFalse(machine_allowed(machine))

    @override_settings(MES_DAILY_ORDER_MACHINES='850T-17, 1400T-4,850T-17')
    def test_pilot_requires_exact_configured_machine_not_just_number(self):
        self.assertEqual(pilot_machines(), ['1400T-4', '850T-17'])
        self.assertTrue(machine_allowed('850T-17'))
        self.assertTrue(machine_allowed('1400T-4'))
        for machine in ('850T-4', '850T-1', '17', ' 850T-17', None):
            self.assertFalse(machine_allowed(machine))

    def test_malformed_pilot_setting_fails_closed(self):
        for malformed in (None, True, {'850T-17': True}, ['850T-17', 17]):
            with self.subTest(setting=malformed), override_settings(MES_DAILY_ORDER_MACHINES=malformed):
                self.assertEqual(pilot_machines(), [])
                self.assertFalse(machine_allowed('850T-17'))


class MaterialProposalReadTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='proposal-reader', first_name='Synthetic', last_name='Reviewer',
            is_staff=True, is_superuser=True,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        seed_catalog()

    def confirm(self, *, day, machine, part='SYNTHETIC-PART', plan_type='injection', actor=None):
        plan = new_plan(day=day, machine=machine, part=part, plan_type=plan_type, actor=actor or self.user)
        with transaction.atomic():
            lock_type(plan_type)
            approved = approve_materials(plan, approval_data(plan), actor or self.user)
        # Earlier BOM-based confirmations retain their source-row mapping.
        approved.snapshot['inputs'][0].update(source_row_id='101', seq=1)
        approved.save(update_fields=['snapshot'])
        return plan, approved

    def source(self, part='SYNTHETIC-PART'):
        material = material_catalog()['materials'][0]
        bom = {'id': '501', 'part_no': part, 'hash': f'synthetic-bom-{part}', 'version': 'V1',
               'setup': {'process_code': 'ZS'}, 'inputs': [{**material,
                   'source_row_id': '101', 'seq': 1, 'numerator': '0.02', 'denominator': '1',
                   'replaceable': True, 'category_code': 'CAT-011',
                   'feeding_control': {'lineSeq': '1', 'inputAmountNumerator': '0.02',
                                       'inputQcState': '[1,2]', 'feedFlag': 0, 'backFlush': 0, 'limit': 1}}]}
        return PlanMaterialSourceSnapshot.objects.create(plan_type='injection', part_no=part,
            payload={'bom_source': bom, 'mes_history': None, 'warnings': []})

    def context(self, day=10):
        selected = date(2026, 10, day)
        return PlanWorkflowReadContext(selected, selected, 'injection')

    def test_flow_header_defaults_to_undispatched_tomorrow_and_uses_upload_audit_time(self):
        from .models import ProductionPlanChangeLog
        from .plan_workflow_views import flow_header_context
        plan = new_plan(day=10, machine='850T-17', actor=self.user)
        upload = ProductionPlanChangeLog.objects.create(plan_date=plan.plan_date, plan_type='injection',
            action='upload', changed_by=self.user)
        ProductionPlanChangeLog.objects.create(plan_date=plan.plan_date, plan_type='injection', action='update')
        with patch('production.plan_lifecycle.business_date', return_value=date(2026, 10, 9)):
            header = flow_header_context(plan.plan_date, plan.plan_date, 'injection')
            self.assertTrue(header['tomorrow_pending'])
            self.assertEqual(header['latest_upload_at'], upload.created_at.isoformat())
            self.assertEqual(header['current_business_date'], '2026-10-09')
            PlanWorkOrder.objects.create(plan_type='injection', code='SYNTHETIC-header',
                members=[str(plan.work_uid)], setup_fingerprint='synthetic', dispatch_state='confirmed',
                approved_snapshot={'planned_start': '2026-10-10T08:00:00+08:00'})
            self.assertFalse(flow_header_context(plan.plan_date, plan.plan_date, 'injection')['tomorrow_pending'])

    def test_previous_confirmation_prefers_same_machine_across_other_plan_uids(self):
        _, preferred = self.confirm(day=8, machine='850T-17')
        _, newer_other_machine = self.confirm(day=9, machine='1400T-4')
        selected = new_plan(day=10, machine='850T-17', actor=self.user)
        self.source()
        context = self.context()
        proposal = context.proposal(selected)
        self.assertGreater(newer_other_machine.pk, preferred.pk)
        self.assertEqual(context.previous_confirmations[selected.pk].pk, preferred.pk)
        self.assertEqual(proposal['source'], {
            'kind': 'wj_confirmation',
            'date': preferred.created_at.astimezone(ZoneInfo('Asia/Shanghai')).date().isoformat(),
            'actor_name': 'Synthetic Reviewer', 'same_machine': True,
        })
        self.assertEqual(proposal['inputs'][0]['source'], proposal['source'])
        self.assertEqual(proposal['inputs'][0]['required_quantity'], '20')
        self.assertEqual(proposal['warnings'], [])

    def test_fallback_uses_newest_same_part_with_date_and_process_isolation(self):
        self.confirm(day=8, machine='1400T-4')
        _, preferred = self.confirm(day=9, machine='850T-2')
        self.confirm(day=9, machine='Line A', plan_type='machining')
        self.confirm(day=9, machine='850T-17', part='SYNTHETIC-OTHER-PART')
        selected = new_plan(day=10, machine='850T-17', actor=self.user)
        self.source()
        context = self.context()
        proposal = context.proposal(selected)
        self.assertEqual(context.previous_confirmations[selected.pk].pk, preferred.pk)
        self.assertEqual(proposal['source']['kind'], 'bom')
        history = next(item for item in proposal['material_options'][0]['sources'] if item['kind'] == 'wj_confirmation')
        self.assertFalse(history['same_machine'])
        self.assertEqual(history['date'], preferred.created_at.astimezone(ZoneInfo('Asia/Shanghai')).date().isoformat())

    def test_latest_confirmation_tie_breaks_by_id_and_keeps_carried_origin(self):
        _, first = self.confirm(day=8, machine='850T-17')
        _, second = self.confirm(day=9, machine='850T-17')
        confirmed_at = timezone.now() - timedelta(days=3)
        PlanMaterialApproval.objects.filter(pk__in=[first.pk, second.pk]).update(created_at=confirmed_at)
        second.snapshot['confirmation_origin'] = {'approval_id': first.pk,
                                                  'approved_at': '2026-09-30T17:00:00+00:00'}
        second.save(update_fields=['snapshot'])
        selected = new_plan(day=10, machine='850T-17', actor=self.user)
        self.source()
        context = self.context()
        proposal = context.proposal(selected)
        self.assertEqual(context.previous_confirmations[selected.pk].pk, second.pk)
        self.assertEqual(proposal['source']['date'], '2026-10-01')

    def test_display_proposals_are_request_local_without_inventory_catalog(self):
        selected = new_plan(day=10, machine='850T-17', actor=self.user)
        self.source()
        with patch('production.plan_workflow.material_catalog', wraps=material_catalog) as catalog:
            context = self.context()
            first = context.proposal(selected)
            with self.assertNumQueries(0):
                context.load_display()
                self.assertIs(context.proposal(selected), first)
            catalog.assert_not_called()
        self.assertEqual(first['source'], {'kind': 'bom'})
        self.assertTrue(first['can_batch_approve'])

    def test_daily_get_is_db_only_and_bounded_for_forty_material_proposals(self):
        for index in range(40):
            part = f'SYNTHETIC-PART-{index}'
            machine = f'850T-{index % 17 + 1}'
            self.confirm(day=8, machine=machine, part=part)
            new_plan(day=10, machine=machine, part=part, sequence=index // 17 + 1, actor=self.user)
            self.source(part)
        parameter_counts = []

        def count_parameters(execute, sql, params, many, context):
            parameter_counts.append(len(params or []))
            return execute(sql, params, many, context)

        with patch('requests.sessions.Session.request', side_effect=AssertionError('GET must not access MES')) as network, \
                patch('production.plan_workflow_views.bom_for_plan', side_effect=AssertionError('GET must use stored BOM')) as bom, \
                connection.execute_wrapper(count_parameters), CaptureQueriesContext(connection) as queries:
            response = self.client.get('/api/production/plan-workflow/', {
                'start': '2026-10-10', 'end': '2026-10-10', 'plan_type': 'injection',
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data['rows']), 40)
        self.assertTrue(all(row['material_proposal']['source']['kind'] == 'wj_confirmation'
                            for row in response.data['rows']))
        self.assertLessEqual(len(queries), 40)
        self.assertLessEqual(max(parameter_counts), 900)
        network.assert_not_called()
        bom.assert_not_called()
