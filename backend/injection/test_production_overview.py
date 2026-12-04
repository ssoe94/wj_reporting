"""Synthetic, database-free contracts for the production overview calculations."""
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from .production_overview import (
    business_range,
    kpis_for_day,
    pace_status,
    reason_minutes,
    reference_time_for_business_day,
    row_metrics,
    row_status,
    select_standard,
    totals,
    utilization_from_buckets,
)


DAY = date(2026, 12, 4)
START, END = business_range(DAY)


def machine(planned=100, actual=80, *, number=1, observed=60, active=30,
            weighted_seconds=0, measured_seconds=0, missing=0, rows=None):
    return dict(machine_no=number, planned_qty=planned, observed_qty=actual,
                observed_minutes=observed, active_minutes=active,
                missing_minutes=missing, standard_weighted_seconds=weighted_seconds,
                efficiency_observed_seconds=measured_seconds, rows=rows or [])


def day(value, machines, *, closed=True, progress=100):
    return dict(date=value.isoformat(), machines=machines,
                is_closed=closed, time_progress_rate=progress)


def bucket(offset, *, duration=5, samples=1, active=5):
    return dict(bucket_start=START + timedelta(minutes=offset), bucket_minutes=duration,
                sample_count=samples, active_minutes=active)


def confirmation(pk, begin, end, reason, *, resolution='confirmed', approved=0):
    return SimpleNamespace(pk=pk, detected_start=START + timedelta(minutes=begin),
                           detected_end=START + timedelta(minutes=end), reason_code=reason,
                           resolution=resolution, confirmed_at=START + timedelta(minutes=approved))


class ProductionOverviewStatusTests(SimpleTestCase):
    def test_delay_is_strictly_more_than_five_percentage_points(self):
        self.assertEqual(row_status(45, 100, 50, False), 'running')
        self.assertEqual(row_status(44.99, 100, 50, False), 'delayed')
        self.assertEqual(row_status(55, 100, 50, False), 'running')
        self.assertEqual(row_status(100, 100, 50, False), 'complete')
        self.assertEqual(row_status(120, 100, 50, False), 'complete')

    def test_zero_expected_later_plan_waits_instead_of_being_delayed(self):
        self.assertEqual(row_status(0, 500, 0, False), 'waiting')
        self.assertEqual(row_status(0, 500, 200, False), 'delayed')
        self.assertEqual(row_status(0, 0, 0, False), 'waiting')

    def test_closed_shortfall_and_unavailable_output_remain_distinct(self):
        self.assertEqual(row_status(99, 100, 0, True), 'shortfall')
        self.assertEqual(row_status(0, 100, 0, True), 'shortfall')
        self.assertEqual(row_status(100, 100, 100, True), 'complete')
        self.assertEqual(row_status(0, 0, 0, True), 'waiting')
        for closed in (False, True):
            self.assertEqual(row_status(None, 100, 100, closed), 'unavailable')

    def test_time_pace_uses_the_same_strict_five_point_threshold(self):
        for gap, expected in [(-5.01, 'behind'), (-5, 'on_track'), (0, 'on_track'),
                              (5, 'on_track'), (5.01, 'ahead')]:
            with self.subTest(gap=gap):
                self.assertEqual(pace_status(100, gap), expected)
        self.assertEqual(pace_status(0, -20), 'no_plan')
        self.assertEqual(pace_status(100, None), 'no_plan')


class ProductionOverviewUtilizationTests(SimpleTestCase):
    def test_unsampled_buckets_are_missing_not_idle_and_never_add_active_minutes(self):
        result = utilization_from_buckets(
            [bucket(0, active=4), bucket(5, samples=0, active=5)],
            START, START + timedelta(minutes=15), START,
        )
        self.assertEqual(result, dict(observed_minutes=5, active_minutes=4,
                                    missing_minutes=10, idle_minutes=1, utilization=80))

    def test_no_observed_time_has_null_utilization_and_idle(self):
        result = utilization_from_buckets([bucket(0, samples=0)], START,
                                          START + timedelta(minutes=5), START)
        self.assertIsNone(result['utilization'])
        self.assertIsNone(result['idle_minutes'])
        self.assertEqual(result['active_minutes'], 0)
        self.assertEqual(result['missing_minutes'], 5)

    def test_retention_boundary_uses_hourly_before_and_five_minute_after_only(self):
        cutoff = START + timedelta(minutes=60)
        evidence = [bucket(0, duration=60, active=30),
                    bucket(0, active=5),  # Old 5m evidence must not supplement the hourly row.
                    bucket(60, duration=60, active=60),  # New hourly evidence must not double count.
                    bucket(60, active=5), bucket(65, active=0)]
        result = utilization_from_buckets(evidence, START, START + timedelta(minutes=70), cutoff)
        self.assertEqual(result['observed_minutes'], 70)
        self.assertEqual(result['active_minutes'], 35)
        self.assertEqual(result['idle_minutes'], 35)
        self.assertEqual(result['missing_minutes'], 0)
        self.assertEqual(result['utilization'], 50)

    def test_duplicate_devices_are_unioned_and_active_is_bounded_by_observed_time(self):
        evidence = [bucket(0, active=3), bucket(0, active=99),
                    bucket(5, active=-4), bucket(5, active=2)]
        result = utilization_from_buckets(evidence, START, START + timedelta(minutes=10), START)
        self.assertEqual(result['observed_minutes'], 10)
        self.assertEqual(result['active_minutes'], 7)
        self.assertEqual(result['utilization'], 70)
        self.assertLessEqual(result['active_minutes'], result['observed_minutes'])
        capped = utilization_from_buckets([bucket(0, active=99)], START,
                                          START + timedelta(minutes=5), START)
        self.assertEqual(capped['utilization'], 100)

    def test_partial_current_bucket_is_prorated_and_outside_intervals_are_excluded(self):
        evidence = [bucket(-5), bucket(0, active=4), bucket(5), bucket(0, duration=2)]
        result = utilization_from_buckets(evidence, START, START + timedelta(minutes=2.5), START)
        self.assertEqual(result['observed_minutes'], 2.5)
        self.assertEqual(result['active_minutes'], 2)
        self.assertEqual(result['idle_minutes'], .5)
        self.assertEqual(result['utilization'], 80)


class ProductionOverviewReasonTests(SimpleTestCase):
    def test_overlapping_confirmations_use_latest_reason_without_double_counting(self):
        evidence = [confirmation(1, -10, 40, 'mould_change', approved=1),
                    confirmation(2, 20, 50, 'breakdown', approved=2),
                    confirmation(3, 45, 80, 'material_wait', approved=3)]
        result = reason_minutes(evidence, START, START + timedelta(minutes=60))
        self.assertEqual(result, dict(mould_change=20, breakdown=25, material_wait=15))
        self.assertEqual(sum(result.values()), 60)

    def test_pending_rejected_not_stop_and_outside_intervals_are_excluded(self):
        evidence = [confirmation(1, 0, 20, 'breakdown', resolution='pending'),
                    confirmation(2, 0, 20, 'material_wait', resolution='rejected'),
                    confirmation(3, 0, 20, 'not_stop'),
                    confirmation(4, -20, 0, 'mould_change'),
                    confirmation(5, 30, 40, 'mould_change'),
                    confirmation(6, 10, 10, 'breakdown')]
        self.assertEqual(reason_minutes(evidence, START, START + timedelta(minutes=30)), {})

    def test_equal_confirmation_times_have_deterministic_primary_key_tie_break(self):
        evidence = [confirmation(4, 0, 10, 'breakdown', approved=5),
                    confirmation(8, 0, 10, 'material_wait', approved=5)]
        self.assertEqual(reason_minutes(evidence, START, START + timedelta(minutes=10)),
                         {'material_wait': 10})
        self.assertEqual(reason_minutes(list(reversed(evidence)), START,
                                        START + timedelta(minutes=10)), {'material_wait': 10})


class ProductionOverviewStandardTests(SimpleTestCase):
    def setUp(self):
        self.setups = [
            SimpleNamespace(pk=1, machine_no=1, part_no='PART-A', approved_at=START, final_cycle_time=40),
            SimpleNamespace(pk=2, machine_no=1, part_no='PART-A', approved_at=START + timedelta(hours=1), final_cycle_time=42),
            SimpleNamespace(pk=3, machine_no=2, part_no='PART-A', approved_at=START + timedelta(hours=2), final_cycle_time=50),
            SimpleNamespace(pk=4, machine_no=1, part_no='PART-A-SUFFIX', approved_at=START + timedelta(hours=3), final_cycle_time=10),
        ]

    def test_same_machine_part_latest_beats_newer_other_machine_standard(self):
        self.assertEqual(select_standard(self.setups, 1, 'PART-A'),
                         dict(standard_ct=42, standard_setup_id=2, standard_source='machine_part'))

    def test_other_machine_fallback_requires_the_exact_part_number(self):
        self.assertEqual(select_standard(self.setups, 9, 'PART-A'),
                         dict(standard_ct=50, standard_setup_id=3, standard_source='part_fallback'))
        self.assertEqual(select_standard(self.setups, 1, 'PART'),
                         dict(standard_ct=None, standard_setup_id=None, standard_source=None))
        self.assertEqual(select_standard([], 1, 'NEW-PART'),
                         dict(standard_ct=None, standard_setup_id=None, standard_source=None))

    def test_equal_approval_times_choose_latest_id_independently_of_input_order(self):
        newer_id = SimpleNamespace(pk=9, machine_no=1, part_no='PART-A',
                                   approved_at=START + timedelta(hours=1), final_cycle_time=44)
        self.assertEqual(select_standard([newer_id, *self.setups], 1, 'PART-A')['standard_setup_id'], 9)

    def test_row_measured_ct_uses_seconds_over_shots_and_missing_denominators_stay_null(self):
        result = row_metrics(dict(planned_qty=100, observed_qty=80, standard_ct=40,
                                  positive_interval_seconds=440, accepted_shots=10))
        self.assertEqual(result['actual_ct'], 44)
        self.assertEqual(result['ct_delta_pct'], 10)
        self.assertEqual(result['achievement'], 80)
        for seconds, shots in [(None, 10), (440, 0), (440, None)]:
            with self.subTest(seconds=seconds, shots=shots):
                result = row_metrics(dict(planned_qty=0, observed_qty=None, standard_ct=None,
                                          positive_interval_seconds=seconds, accepted_shots=shots))
                self.assertIsNone(result['actual_ct'])
                self.assertIsNone(result['ct_delta_pct'])
                self.assertIsNone(result['achievement'])


class ProductionOverviewKpiTests(SimpleTestCase):
    def test_closed_comparison_is_last_seven_operating_daily_means_not_pooled_rates(self):
        prior = [day(date(2026, 11, 20), [machine(planned=100, actual=900)])]
        pairs = [(100, 50), (1000, 1000), (200, 100), (400, 400),
                 (500, 250), (1200, 1200), (0, 30)]
        for index, (planned, actual) in enumerate(pairs):
            prior.append(day(date(2026, 11, 21) + timedelta(days=index), [
                machine(planned, actual, observed=60 if planned else 0, active=30 if planned else 0),
            ]))
        prior.extend([day(date(2026, 11, 28), [machine(actual=0)]),
                      day(date(2026, 11, 29), [machine(actual=None)]),
                      day(DAY, [machine(actual=99999)]),
                      day(DAY + timedelta(days=1), [machine(actual=99999)])])
        result, dates = kpis_for_day(day(DAY, [machine(planned=1000, actual=600)]), prior)
        self.assertEqual(dates, [(date(2026, 11, 21) + timedelta(days=i)).isoformat() for i in range(7)])
        self.assertEqual(result['achievement'], dict(value=60, comparison=75, delta=-15, unit='%p', valid_day_count=6))
        self.assertEqual(result['observed_qty']['comparison'], 432.86)
        self.assertEqual(result['observed_qty']['delta'], 38.6)
        self.assertEqual(result['observed_qty']['valid_day_count'], 7)
        self.assertEqual(result['utilization']['valid_day_count'], 6)

    def test_current_day_uses_time_expectation_for_output_and_achievement(self):
        selected = day(DAY, [machine(planned=2000, actual=500)], closed=False, progress=40)
        prior = [day(DAY - timedelta(days=1), [machine(planned=2000, actual=1980)])]
        result, _ = kpis_for_day(selected, prior)
        self.assertEqual(result['achievement'], dict(value=25, comparison=40, delta=-15, unit='%p', valid_day_count=0))
        self.assertEqual(result['observed_qty'], dict(value=500, comparison=800, delta=-300, unit='ea', valid_day_count=0))
        self.assertEqual(result['expected_qty_by_time'], 800)
        self.assertEqual(result['gap_to_time_rate_pp'], -15)
        self.assertEqual(result['pace_status'], 'behind')

    def test_filtered_machine_input_does_not_expand_to_fleet_and_rates_use_weighted_time(self):
        selected = day(DAY, [machine(200, 100, number=2, observed=30, active=24, missing=10)])
        prior = [day(DAY - timedelta(days=1), [machine(100, 50, number=2, observed=60, active=30)])]
        result, _ = kpis_for_day(selected, prior)
        self.assertEqual(result['achievement']['value'], 50)
        self.assertEqual(result['achievement']['delta'], 0)
        self.assertEqual(result['planned_machines'], 1)
        self.assertEqual(result['running_machines'], 1)
        self.assertEqual(result['idle_minutes'], 6)
        self.assertEqual(result['missing_minutes'], 10)
        fleet = totals([machine(observed=30, active=30), machine(number=2, observed=90, active=0)])
        self.assertEqual(fleet['utilization'], 25)

    def test_missing_comparison_or_current_denominators_stay_null(self):
        result, dates = kpis_for_day(day(DAY, [machine(0, None, observed=0, active=0)]), [])
        self.assertEqual(dates, [])
        for key in ('achievement', 'observed_qty', 'ct_efficiency', 'utilization'):
            with self.subTest(key=key):
                self.assertIsNone(result[key]['value'])
                self.assertIsNone(result[key]['comparison'])
                self.assertIsNone(result[key]['delta'])
                self.assertEqual(result[key]['valid_day_count'], 0)

    def test_slow_and_attention_counts_are_distinct_parts_and_ct_threshold_is_inclusive(self):
        rows = [dict(part_no='A', actual_ct=42, standard_ct=40, status='delayed'),
                dict(part_no='A', actual_ct=43, standard_ct=40, status='shortfall'),
                dict(part_no='B', actual_ct=41.99, standard_ct=40, status='waiting'),
                dict(part_no='C', actual_ct=50, standard_ct=None, status='running')]
        result = totals([machine(rows=rows, weighted_seconds=800, measured_seconds=1000)])
        self.assertEqual(result['ct_slow_parts'], 1)
        self.assertEqual(result['attention_parts'], 1)
        self.assertEqual(result['ct_efficiency'], 80)


class ProductionOverviewBusinessDayTests(SimpleTestCase):
    def test_business_day_is_shanghai_eight_to_next_eight_not_calendar_midnight(self):
        self.assertEqual(START.isoformat(), '2026-12-04T08:00:00+08:00')
        self.assertEqual(END.isoformat(), '2026-12-05T08:00:00+08:00')
        self.assertEqual(END - START, timedelta(minutes=1440))

    def test_day_remains_ongoing_until_eight_and_closes_at_exact_boundary(self):
        with patch('production.ai_metrics.timezone.now', return_value=END - timedelta(seconds=1)):
            reference = reference_time_for_business_day(DAY, None)
            self.assertLess(reference, END)
        with patch('production.ai_metrics.timezone.now', return_value=END):
            self.assertEqual(reference_time_for_business_day(DAY, None), END)
            self.assertEqual(reference_time_for_business_day(DAY, START + timedelta(hours=2)), END)

    def test_current_latest_sample_precedes_wall_clock_and_missing_sample_uses_now(self):
        now = START + timedelta(hours=10)
        latest = START + timedelta(hours=8)
        with patch('production.ai_metrics.timezone.now', return_value=now):
            self.assertEqual(reference_time_for_business_day(DAY, latest), latest)
            self.assertEqual(reference_time_for_business_day(DAY, None), now)
            self.assertEqual(reference_time_for_business_day(DAY, START - timedelta(minutes=1)), START)
            self.assertEqual(reference_time_for_business_day(DAY + timedelta(days=1), None), END)
