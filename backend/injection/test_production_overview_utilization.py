"""Raw-counter utilization contracts; disposable evidence, no MES calls."""
from datetime import date, timedelta
from unittest.mock import patch

from django.db import connection
from django.test import SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext

from production.ai_metrics import business_range
from .models import InjectionMonitoringRecord
from .production_overview_utilization import read_utilization, utilization_from_samples


START, END = business_range(date(2026, 12, 4))


def sample(minute, capacity, *, device='D-1', machine=1):
    return device, f'{machine}호기', START + timedelta(minutes=minute), capacity


class ProductionOverviewRawUtilizationTests(SimpleTestCase):
    def test_two_minute_continuous_run_retains_two_hours_of_active_time(self):
        result = utilization_from_samples(
            [sample(minute, minute * 1.5) for minute in range(0, 121, 2)],
            START, START + timedelta(hours=2),
        )
        self.assertEqual(result[1], dict(observed_minutes=120, active_minutes=120, missing_minutes=0))

    def test_flat_counter_is_observed_idle_not_missing(self):
        result = utilization_from_samples(
            [sample(0, 0), sample(2, 3), sample(4, 3), sample(6, 6)],
            START, START + timedelta(minutes=6),
        )
        self.assertEqual(result[1], dict(observed_minutes=6, active_minutes=4, missing_minutes=0))
        self.assertEqual(result[1]['observed_minutes'] - result[1]['active_minutes'], 2)

    def test_ten_minute_gap_is_observed_but_larger_gap_is_missing(self):
        result = utilization_from_samples(
            [sample(0, 0), sample(10, 10), sample(21, 30), sample(23, 33)],
            START, START + timedelta(minutes=23),
        )
        self.assertEqual(result[1], dict(observed_minutes=12, active_minutes=12, missing_minutes=11))

    def test_reset_counts_as_activity_but_counter_correction_does_not(self):
        result = utilization_from_samples(
            [sample(0, 100), sample(2, 110), sample(4, 5), sample(6, 4), sample(8, 6)],
            START, START + timedelta(minutes=8),
        )
        self.assertEqual(result[1], dict(observed_minutes=8, active_minutes=6, missing_minutes=0))

    def test_device_changes_do_not_bridge_unobserved_time(self):
        result = utilization_from_samples(
            [sample(0, 0, device='A'), sample(2, 3, device='A'),
             sample(4, 100, device='B'), sample(6, 103, device='B')],
            START, START + timedelta(minutes=6),
        )
        self.assertEqual(result[1], dict(observed_minutes=4, active_minutes=4, missing_minutes=2))

    def test_machine_reassignment_of_one_device_does_not_bridge_counters(self):
        result = utilization_from_samples(
            [sample(0, 0), sample(2, 3), sample(4, 6, machine=2), sample(6, 9, machine=2)],
            START, START + timedelta(minutes=6),
        )
        self.assertEqual(result[1], dict(observed_minutes=2, active_minutes=2, missing_minutes=4))
        self.assertEqual(result[2], dict(observed_minutes=2, active_minutes=2, missing_minutes=4))

    def test_overlapping_devices_use_time_union_with_active_evidence_once(self):
        result = utilization_from_samples(
            [sample(0, 0, device='A'), sample(10, 0, device='A'),
             sample(2, 10, device='B'), sample(6, 16, device='B'),
             sample(3, 20, device='C'), sample(5, 23, device='C')],
            START, START + timedelta(minutes=12),
        )
        self.assertEqual(result[1], dict(observed_minutes=10, active_minutes=4, missing_minutes=2))

    def test_intervals_clip_to_business_start_and_reference(self):
        result = utilization_from_samples(
            [sample(-2, 0), sample(2, 6), sample(6, 12), sample(12, 20)],
            START, START + timedelta(minutes=3),
        )
        self.assertEqual(result[1], dict(observed_minutes=3, active_minutes=3, missing_minutes=0))

    def test_invalid_counter_breaks_evidence_without_bridging_over_it(self):
        for invalid in (None, float('nan'), float('inf'), -1):
            with self.subTest(capacity=invalid):
                result = utilization_from_samples(
                    [sample(0, 0), sample(2, invalid), sample(4, 6), sample(6, 9)],
                    START, START + timedelta(minutes=6),
                )
                self.assertEqual(result[1], dict(observed_minutes=2, active_minutes=2, missing_minutes=4))

    def test_no_pair_means_no_observation_not_a_zero_utilization(self):
        self.assertEqual(utilization_from_samples([], START, END), {})
        self.assertEqual(utilization_from_samples([sample(0, 100)], START, END), {})


class ProductionOverviewRawUtilizationQueryTests(TestCase):
    def store(self, minute, capacity, *, device='D-1', machine=1):
        code, name, stamp, count = sample(minute, capacity, device=device, machine=machine)
        return InjectionMonitoringRecord.objects.create(
            device_code=code, machine_name=name, timestamp=stamp, capacity=count,
        )

    def test_older_than_seven_days_is_null_without_any_raw_or_rollup_query(self):
        with patch('django.utils.timezone.now', return_value=START + timedelta(days=7, seconds=1)):
            with self.assertNumQueries(0):
                self.assertIsNone(read_utilization(START, END))

    def test_exact_retention_boundary_still_reads_retained_samples(self):
        self.store(0, 10)
        self.store(2, 13)
        with patch('django.utils.timezone.now', return_value=START + timedelta(days=7)):
            with self.assertNumQueries(1):
                result = read_utilization(START, START + timedelta(minutes=2))
        self.assertEqual(result[1], dict(observed_minutes=2, active_minutes=2, missing_minutes=0))

    def test_all_seventeen_machines_use_one_ordered_narrow_raw_query(self):
        # Insert in the opposite time/machine order to make SQL ordering necessary.
        for number in range(17, 0, -1):
            self.store(4, 16, device=f'D-{number:02d}', machine=number)
            self.store(2, 13, device=f'D-{number:02d}', machine=number)
            self.store(0, 10, device=f'D-{number:02d}', machine=number)
            self.store(-2, 7, device=f'D-{number:02d}', machine=number)
            self.store(6, 19, device=f'D-{number:02d}', machine=number)
        with patch('django.utils.timezone.now', return_value=START + timedelta(minutes=4)):
            with CaptureQueriesContext(connection) as queries:
                result = read_utilization(START, START + timedelta(minutes=4))
        self.assertEqual(len(queries), 1)
        self.assertEqual(set(result), set(range(1, 18)))
        self.assertTrue(all(value == dict(observed_minutes=4, active_minutes=4, missing_minutes=0)
                            for value in result.values()))
        sql = queries.captured_queries[0]['sql']
        self.assertIn('injection_injectionmonitoringrecord', sql)
        self.assertNotIn('injectionmonitoringrollup', sql)
        self.assertNotIn('oil_temperature', sql)
        self.assertNotIn('power_kwh', sql)
        self.assertIn('ORDER BY', sql)
