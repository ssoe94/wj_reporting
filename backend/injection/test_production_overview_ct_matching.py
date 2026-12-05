"""Archive-to-plan matching without LOT/sequence or allocation coupling."""
from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase

from production.ai_metrics import business_range
from production.models import ProductionPlan
from .models import InjectionMonitoringRecord
from .production_overview import calculate_day, totals
from . import test_production_overview_ct as fixtures


DAY = fixtures.DAY
START, END = business_range(DAY)


class ProductionOverviewCtMatchingTests(TestCase):
    part = fixtures.ProductionOverviewArchiveTests.part
    bucket = fixtures.ProductionOverviewArchiveTests.bucket

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        clock = patch('django.utils.timezone.now', return_value=END + timedelta(minutes=11))
        clock.start()
        self.addCleanup(clock.stop)

    def plan(self, name='PART-A', *, machine=1, sequence=1, lot='CURRENT-LOT', qty=100):
        return ProductionPlan.objects.create(
            plan_date=DAY, plan_type='injection', machine_name=f'850T-{machine}',
            part_no=name, sequence=sequence, planned_quantity=qty,
            lot_no=lot, model_name='SYNTHETIC',
        )

    def sample(self, *, machine=1, count=80):
        for minutes, capacity in ((0, 0), (2, count)):
            InjectionMonitoringRecord.objects.create(
                machine_name=f'{machine}호기', device_code=f'DEV-{machine}',
                timestamp=START + timedelta(minutes=minutes), capacity=capacity,
            )

    def standards(self, *entries):
        return {plan.pk: dict(standard_ct=seconds, standard_sample_count=20, standard_setup_id=None,
                             standard_source='part_recent_20')
                for plan, seconds in entries}

    def test_different_lots_and_sequences_pool_seconds_and_shots_for_the_plan_part(self):
        plan = self.plan()
        self.sample(count=80)
        self.bucket([self.part(sequence=42, lot='ARCHIVE-LOT-A', seconds=1200, shots=10)], packed=True)
        self.bucket([self.part(sequence=68, lot='ARCHIVE-LOT-B', seconds=900, shots=30)], hour=1)
        machine = calculate_day(DAY, preserved_standards=self.standards((plan, 50)))['machines'][0]
        row = machine['rows'][0]

        self.assertEqual((row['lot_no'], row['sequence']), ('CURRENT-LOT', 1))
        self.assertEqual((row['positive_interval_seconds'], row['accepted_shots'], row['actual_ct']),
                         (2100, 40, 52.5))
        self.assertNotEqual(row['actual_ct'], (120 + 30) / 2)
        self.assertEqual((row['observed_qty'], row['status']), (80, 'shortfall'))
        self.assertEqual((machine['positive_interval_seconds'], machine['accepted_shots']), (2100, 40))
        self.assertEqual((machine['standard_weighted_seconds'], machine['efficiency_observed_seconds']),
                         (2000, 2100))
        self.assertEqual(totals([machine])['ct_efficiency'], 95.2)
        self.assertEqual(totals([machine])['ct_slow_parts'], 1)  # Exactly +5% is slow.

    def test_repeated_plan_rows_share_ct_but_do_not_duplicate_physical_totals_or_output(self):
        first = self.plan(sequence=1)
        second = self.plan(sequence=2, lot='NEXT-LOT')
        self.sample(count=150)
        self.bucket([self.part(sequence=42, lot='ARCHIVED', seconds=600, shots=10)])
        machine = calculate_day(DAY, preserved_standards=self.standards((first, 40), (second, 40)))['machines'][0]

        self.assertEqual([row['actual_ct'] for row in machine['rows']], [60, 60])
        self.assertEqual([row['accepted_shots'] for row in machine['rows']], [10, 10])
        self.assertEqual([row['positive_interval_seconds'] for row in machine['rows']], [600, 600])
        self.assertEqual([row['observed_qty'] for row in machine['rows']], [100, 50])
        self.assertEqual([row['status'] for row in machine['rows']], ['complete', 'shortfall'])
        self.assertEqual((machine['observed_qty'], machine['planned_qty']), (150, 200))
        self.assertEqual((machine['positive_interval_seconds'], machine['accepted_shots']), (600, 10))
        self.assertEqual((machine['standard_weighted_seconds'], machine['efficiency_observed_seconds']), (400, 600))
        self.assertEqual(totals([machine])['ct_efficiency'], 66.7)
        self.assertEqual(totals([machine])['ct_slow_parts'], 1)

    def test_longest_preserved_standard_for_same_part_is_used_consistently(self):
        first = self.plan(sequence=1)
        second = self.plan('PART-A(2#)', sequence=2, lot='NEXT-LOT')
        self.sample()
        self.bucket([self.part('PART-A(1#)', sequence=42, lot='ARCHIVED', seconds=520, shots=10)])
        machine = calculate_day(DAY, preserved_standards=self.standards((first, 30), (second, 60)))['machines'][0]

        self.assertEqual([row['actual_ct'] for row in machine['rows']], [52, 52])
        self.assertEqual([row['standard_ct'] for row in machine['rows']], [30, 60])
        self.assertEqual(machine['standard_weighted_seconds'], 600)
        self.assertEqual(machine['efficiency_observed_seconds'], 520)
        self.assertEqual(totals([machine])['ct_efficiency'], 115.4)
        self.assertEqual(totals([machine])['ct_slow_parts'], 0)

        slower = calculate_day(DAY, preserved_standards=self.standards((first, 30), (second, 40)))['machines'][0]
        self.assertEqual(totals([slower])['ct_slow_parts'], 1)  # Two suffix spellings remain one Part.

    def test_matching_never_crosses_machine_or_business_date(self):
        first = self.plan(machine=1)
        second = self.plan(machine=2)
        self.sample(machine=1)
        self.sample(machine=2)
        self.bucket([self.part(sequence=42, lot='OLD', seconds=600, shots=10)], machine=1)
        self.bucket([self.part(sequence=68, lot='OTHER', seconds=300, shots=10)], machine=2)
        self.bucket([self.part(seconds=9999, shots=1)], day=DAY - timedelta(days=1))
        self.bucket([self.part(seconds=8888, shots=1)], day=DAY + timedelta(days=1))
        machines = calculate_day(DAY, preserved_standards=self.standards((first, 50), (second, 50)))['machines']

        self.assertEqual({m['machine_no']: m['rows'][0]['actual_ct'] for m in machines}, {1: 60, 2: 30})
        self.assertEqual({m['machine_no']: m['accepted_shots'] for m in machines}, {1: 10, 2: 10})

    def test_archive_part_absent_from_plan_does_not_fill_unrelated_rows_or_efficiency(self):
        first = self.plan('ACQ30485410', machine=17, sequence=1)
        second = self.plan('ACQ30485409', machine=17, sequence=2)
        self.sample(machine=17)
        self.bucket([self.part('ACQ91625802', sequence=68, seconds=6000, shots=100)], machine=17)
        machine = calculate_day(DAY, preserved_standards=self.standards((first, 60), (second, 62)))['machines'][0]

        for row in machine['rows']:
            self.assertIsNone(row['actual_ct'])
            self.assertIsNone(row['accepted_shots'])
            self.assertIsNone(row['positive_interval_seconds'])
        self.assertEqual((machine['positive_interval_seconds'], machine['accepted_shots']), (6000, 100))
        self.assertEqual(machine['efficiency_observed_seconds'], 0)
        self.assertIsNone(totals([machine])['ct_efficiency'])
        self.assertEqual(totals([machine])['ct_slow_parts'], 0)

    def test_shared_mould_keeps_one_physical_interval_with_part_only_standard_matching(self):
        first = self.plan('PART-A', sequence=1)
        second = self.plan('PART-B', sequence=2)
        repeated = self.plan('PART-A', sequence=3, lot='NEXT-LOT')
        self.sample(count=150)
        self.bucket([
            self.part('PART-A', sequence=42, lot='ARCHIVED', seconds=600, shots=10, shared=True),
            self.part('PART-B', sequence=44, lot='ARCHIVED', seconds=600, shots=10, shared=True),
        ], packed=True)
        machine = calculate_day(DAY, preserved_standards=self.standards(
            (first, 30), (second, 50), (repeated, 30)))['machines'][0]

        self.assertEqual([row['actual_ct'] for row in machine['rows']], [60, 60, 60])
        self.assertEqual((machine['positive_interval_seconds'], machine['accepted_shots']), (600, 10))
        self.assertEqual((machine['standard_weighted_seconds'], machine['efficiency_observed_seconds']), (500, 600))
        self.assertEqual(totals([machine])['ct_efficiency'], 83.3)
        self.assertEqual(totals([machine])['ct_slow_parts'], 2)
