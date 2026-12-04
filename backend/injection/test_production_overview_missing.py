"""Missing MES counters must not hide the machines with observed output."""
from datetime import date, timedelta
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase
from django.core.cache import cache

from production.ai_metrics import business_range
from production.models import ProductionPlan
from .models import InjectionMonitoringRecord, InjectionProductionDay, InjectionProductionMachineDay
from .production_overview import VERSION, get_production_overview, kpis_for_day, read_mart_days, totals
from .test_production_overview import machine, day

DAY = date(2026, 12, 4)
START, END = business_range(DAY)


class MissingCounterTotalsTests(SimpleTestCase):
    def test_plan_and_actual_exclude_missing_but_keep_verified_zero(self):
        result = totals([machine(200, 100), machine(300, 0, number=2), machine(900, None, number=3)])
        self.assertEqual(result['planned_qty'], 500)
        self.assertEqual(result['observed_qty'], 100)
        self.assertEqual(result['achievement'], 20)
        self.assertEqual(result['mes_missing_machines'], 1)
        self.assertEqual(result['planned_machines'], 3)
        # Runtime evidence is independent of the output counter population.
        self.assertEqual(result['utilization'], 50)
        self.assertEqual(result['running_machines'], 3)

    def test_all_missing_is_unavailable_but_observed_zero_is_zero(self):
        missing = totals([machine(100, None), machine(200, None, number=2)])
        self.assertEqual(missing['planned_qty'], 0)
        self.assertIsNone(missing['observed_qty'])
        self.assertIsNone(missing['achievement'])
        self.assertEqual(missing['mes_missing_machines'], 2)
        zero = totals([machine(100, 0), machine(200, None, number=2)])
        self.assertEqual(zero['planned_qty'], 100)
        self.assertEqual(zero['observed_qty'], 0)
        self.assertEqual(zero['achievement'], 0)
        self.assertEqual(totals([])['mes_missing_machines'], 0)

    def test_ongoing_expectation_uses_only_observed_machine_plans(self):
        selected = day(DAY, [machine(1000, 500), machine(9000, None, number=2)], closed=False, progress=40)
        result, _ = kpis_for_day(selected, [])
        self.assertEqual(result['planned_qty'], 1000)
        self.assertEqual(result['expected_qty_by_time'], 400)
        self.assertEqual(result['gap_to_time_qty'], 100)
        self.assertEqual(result['gap_to_time_rate_pp'], 10)
        self.assertEqual(result['pace_status'], 'ahead')
        self.assertEqual(result['mes_missing_machines'], 1)
        missing, _ = kpis_for_day(day(DAY, [machine(1000, None)], closed=False, progress=40), [])
        self.assertIsNone(missing['expected_qty_by_time'])
        self.assertIsNone(missing['observed_qty']['comparison'])

    def test_closed_daily_mean_includes_partial_mes_days_without_missing_plan(self):
        selected = day(DAY, [machine(200, 100), machine(9000, None, number=2)])
        prior = [day(DAY-timedelta(days=2), [machine(100, 80), machine(9000, None, number=2)]),
                 day(DAY-timedelta(days=1), [machine(400, 200), machine(9000, None, number=2)])]
        result, dates = kpis_for_day(selected, prior)
        self.assertEqual(len(dates), 2)
        self.assertEqual(result['achievement'], dict(value=50, comparison=65, delta=-15, unit='%p', valid_day_count=2))
        self.assertEqual(result['observed_qty']['comparison'], 140)
        self.assertEqual(result['observed_qty']['valid_day_count'], 2)


class MissingCounterReadTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def mart(self, value, quantities):
        _, end = business_range(value)
        marker = InjectionProductionDay.objects.create(business_date=value, reference_time=end, calc_version=VERSION, refreshed_at=end)
        for number, (planned, actual) in enumerate(quantities, 1):
            InjectionProductionMachineDay.objects.create(day=marker, machine_no=number, machine_name=f'850T-{number}',
                planned_qty=planned, observed_qty=actual, observed_minutes=0, active_minutes=0, missing_minutes=1440, calc_version=VERSION)

    def test_prior_seven_partial_days_are_loaded_beyond_recent_fourteen_dates(self):
        # Fourteen recent zero-output days push active comparison dates outside
        # the trend window. This exercises the SQL candidate selection as well
        # as the in-memory daily averaging.
        for offset in range(1, 15):
            self.mart(DAY-timedelta(days=offset), [(100, 0), (9000, None)])
        for offset in range(15, 23):
            self.mart(DAY-timedelta(days=offset), [(100, 80), (9000, None)])
        with self.assertNumQueries(2):
            loaded = read_mart_days(DAY)
        expected = [(DAY-timedelta(days=offset)).isoformat() for offset in range(21, 14, -1)]
        result, comparison_dates = kpis_for_day(day(DAY, [machine(100, 90)]), sorted(loaded.values(), key=lambda d: d['date']))
        self.assertEqual(comparison_dates, expected)
        self.assertEqual(result['achievement']['comparison'], 80)
        self.assertEqual(result['achievement']['valid_day_count'], 7)
        self.assertEqual(result['observed_qty']['comparison'], 80)
        self.assertNotIn((DAY-timedelta(days=22)).isoformat(), loaded)
        missing_only = read_mart_days(DAY, machine_no=2)
        _, filtered_dates = kpis_for_day(day(DAY, [machine(9000, None, number=2)]), list(missing_only.values()))
        self.assertEqual(filtered_dates, [])
        self.assertEqual(len(missing_only), 14)

    def test_live_api_keeps_known_output_and_missing_machine_group(self):
        for number, quantity in [(1, 100), (2, 900)]:
            ProductionPlan.objects.create(plan_date=DAY, plan_type='injection', machine_name=f'850T-{number}',
                part_no=f'P-{number}', sequence=0, planned_quantity=quantity)
        for stamp, count in [(START, 0), (START+timedelta(hours=12), 50)]:
            InjectionMonitoringRecord.objects.create(machine_name='1호기', device_code='D-1', timestamp=stamp, capacity=count)
        with patch('django.utils.timezone.now', return_value=START+timedelta(hours=12)):
            result = get_production_overview(DAY)
            missing_only = get_production_overview(DAY, machine_no=2)
        self.assertEqual(result['page_kpis']['observed_qty']['value'], 50)
        self.assertEqual(result['page_kpis']['achievement']['value'], 50)
        self.assertEqual(result['page_kpis']['planned_qty'], 100)
        self.assertEqual(result['page_kpis']['mes_missing_machines'], 1)
        self.assertEqual(result['trend'][-1]['planned_qty'], 100)
        self.assertEqual(result['trend'][-1]['observed_qty'], 50)
        self.assertEqual(result['machines'][1]['planned_qty'], 900)
        self.assertIsNone(result['machines'][1]['observed_qty'])
        self.assertEqual(result['machines'][1]['rows'][0]['status'], 'unavailable')
        self.assertIsNone(missing_only['page_kpis']['observed_qty']['value'])
        self.assertEqual(missing_only['page_kpis']['mes_missing_machines'], 1)

    def test_closed_api_uses_same_missing_population_as_ongoing(self):
        self.mart(DAY, [(200, 100), (800, None)])
        self.mart(DAY-timedelta(days=1), [(100, 80), (900, None)])
        with patch('django.utils.timezone.now', return_value=END+timedelta(minutes=1)):
            result = get_production_overview(DAY)
        self.assertEqual(result['page_kpis']['achievement']['value'], 50)
        self.assertEqual(result['page_kpis']['achievement']['comparison'], 80)
        self.assertEqual(result['page_kpis']['observed_qty']['value'], 100)
        self.assertEqual(result['page_kpis']['mes_missing_machines'], 1)
        self.assertEqual(result['scope']['comparison_dates'], [(DAY-timedelta(days=1)).isoformat()])
