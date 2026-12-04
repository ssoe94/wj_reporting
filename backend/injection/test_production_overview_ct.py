"""Persisted SQLite archive fixtures for the production-overview C/T reader."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.test import TestCase

from .cycle_time_codec import pack
from .models import InjectionCycleTimeBucket
from .production_overview_ct import latest_part_histories, read_ct_archive


DAY = date(2026, 12, 3)
TZ = ZoneInfo('Asia/Shanghai')


class ProductionOverviewArchiveTests(TestCase):
    def part(self, name='PART-A', *, sequence=10, lot='LOT-1', seconds=600,
             shots=10, shared=False, attribution='plan_estimated'):
        return {
            'part_no': name, 'lot_no': lot, 'sequence': sequence,
            'model_name': 'MODEL-1', 'machine_name': '850T-1',
            'source_identity': f'{name}:{lot}:{sequence}',
            'attribution': attribution, 'planned_quantity': 100,
            'cavity': {'cavity': 1, 'parts_per_shot': 2 if shared else 1,
                       'cavity_group': 'PART-A+PART-B' if shared else name},
            'positive_interval_seconds': seconds, 'shot_count': shots,
            'observed_seconds': seconds, 'expected_seconds': seconds,
            'sample_count': 30, 'gap_count': 0, 'reset_count': 0,
            'correction_count': 0, 'invalid_sample_count': 0,
            'excluded_shot_count': 0, 'warnings': ['plan_estimated'],
        }

    def bucket(self, parts, *, day=DAY, machine=1, hour=0, device=None,
               packed=False, snapshots=None):
        start = datetime.combine(day, time(8), tzinfo=TZ) + timedelta(hours=hour)
        summary = {
            'business_date': day.isoformat(), 'machine_number': machine,
            'machine_name': f'{machine}호기', 'device_code': device or f'DEV-{machine}',
            'bucket_start': start.isoformat(), 'bucket_end': (start + timedelta(hours=1)).isoformat(),
            'parts': parts, 'observed_seconds': 3600, 'expected_seconds': 3600,
            'positive_interval_seconds': max((part['positive_interval_seconds'] for part in parts), default=0),
            'shot_count': max((part['shot_count'] for part in parts), default=0),
            'sample_count': 30, 'gap_count': 0, 'reset_count': 0,
            'correction_count': 0, 'invalid_sample_count': 0,
            'excluded_shot_count': 0, 'warnings': ['plan_estimated'],
        }
        payload = {**summary, 'source_plan_snapshots': parts if snapshots is None else snapshots,
                   'source_execution_snapshots': []}
        return InjectionCycleTimeBucket.objects.create(
            business_date=day, machine_number=machine, machine_name=f'{machine}호기',
            device_code=device or f'DEV-{machine}', bucket_start=start,
            calculation_version='observed-positive-intervals-v1', source_hash='fixture',
            summary=pack(summary) if packed else summary,
            payload=pack(payload) if packed else payload,
            source_day_sample_count=30,
        )

    def test_packed_and_plain_hours_pool_numerators_in_one_query(self):
        encoded = self.bucket([self.part(seconds=600, shots=10)], packed=True)
        self.assertEqual(encoded.summary.get('_codec'), 'ct-zlib-json-v1')
        self.assertEqual(encoded.payload.get('_codec'), 'ct-zlib-json-v1')
        self.bucket([self.part(seconds=300, shots=30)], hour=1)
        with self.assertNumQueries(1):
            result = read_ct_archive(DAY, DAY)
        metrics = result['row_totals'][(DAY, 1, 'PART-A', 'LOT-1', 10)]
        self.assertEqual(metrics['positive_interval_seconds'], 900)
        self.assertEqual(metrics['shot_count'], 40)
        self.assertEqual(metrics['cycle_time_seconds'], 22.5)
        self.assertNotEqual(metrics['cycle_time_seconds'], (60 + 10) / 2)

    def test_two_machines_and_lots_form_one_exact_part_production_date(self):
        self.bucket([self.part(seconds=600, shots=10)])
        self.bucket([self.part(lot='LOT-2', seconds=300, shots=20)], machine=2)
        self.bucket([self.part('PART-AB', seconds=1200, shots=2)], machine=3)
        with self.assertNumQueries(1):
            result = read_ct_archive(DAY, DAY, part_nos={'PART-A'}, include_physical_groups=False)
        histories = latest_part_histories(result['day_part_totals'], ['PART-A'], before=DAY + timedelta(days=1))
        self.assertEqual(len(histories['PART-A']), 1)
        self.assertEqual(histories['PART-A'][0]['cycle_time_seconds'], 30)
        self.assertEqual(histories['PART-A'][0]['machine_numbers'], [1, 2])
        self.assertEqual(len(result['row_totals']), 2)

    def test_latest_ten_distinct_production_dates_can_span_more_than_thirty_days(self):
        dates = [DAY - timedelta(days=4 * index) for index in range(1, 14)]
        for index, day in enumerate(dates):
            self.bucket([self.part(seconds=600 + index * 10)], day=day, packed=index % 2 == 0)
            self.bucket([self.part(lot='LOT-2', seconds=300)], day=day, machine=2)
        self.bucket([self.part(seconds=9999)], day=DAY)
        with self.assertNumQueries(1):
            result = read_ct_archive(None, DAY - timedelta(days=1), part_nos={'PART-A'},
                                     include_physical_groups=False, history_limit=10)
        histories = latest_part_histories(result['day_part_totals'], ['PART-A'], before=DAY)
        self.assertEqual(len(histories['PART-A']), 10)
        self.assertEqual([entry['business_date'] for entry in histories['PART-A']],
                         [day.isoformat() for day in reversed(dates[:10])])
        self.assertEqual(len(result['day_part_totals']), 10)
        self.assertTrue(all(entry['shot_count'] == 20 for entry in histories['PART-A']))
        self.assertLess(date.fromisoformat(histories['PART-A'][0]['business_date']), DAY - timedelta(days=30))

    def test_short_history_and_new_part_return_actual_counts_without_zero_padding(self):
        for index in (1, 5, 12):
            self.bucket([self.part()], day=DAY - timedelta(days=index))
        with self.assertNumQueries(1):
            result = read_ct_archive(None, DAY - timedelta(days=1), part_nos={'PART-A', 'NEW-PART'},
                                     include_physical_groups=False, history_limit=10)
        histories = latest_part_histories(result['day_part_totals'], ['PART-A', 'NEW-PART'], before=DAY)
        self.assertEqual(len(histories['PART-A']), 3)
        self.assertEqual(histories['NEW-PART'], [])

    def test_same_cavity_pair_in_two_lots_remains_two_physical_occurrences(self):
        parts = [
            self.part('PART-A', sequence=10, shared=True),
            self.part('PART-B', sequence=20, shared=True),
            self.part('PART-A', sequence=30, lot='LOT-2', seconds=1200, shared=True),
            self.part('PART-B', sequence=40, lot='LOT-2', seconds=1200, shared=True),
        ]
        self.bucket(parts, packed=True)
        with self.assertNumQueries(1):
            result = read_ct_archive(DAY, DAY)
        groups = result['physical_groups']
        self.assertEqual(len(groups), 2)
        self.assertEqual({group['group_key'] for group in groups}, {('plan_group', 0), ('plan_group', 1)})
        self.assertEqual(sum(group['positive_interval_seconds'] for group in groups), 1800)
        self.assertEqual(sum(group['shot_count'] for group in groups), 20)
        self.assertEqual(sum(row['positive_interval_seconds'] for row in result['row_totals'].values()), 3600)
        self.assertEqual({(member['lot_no'], member['sequence']) for group in groups for member in group['members']},
                         {('LOT-1', 10), ('LOT-1', 20), ('LOT-2', 30), ('LOT-2', 40)})
        self.assertEqual(result['row_totals'][(DAY, 1, 'PART-A', 'LOT-2', 30)]['cycle_time_seconds'], 120)
        self.assertNotIn((DAY, 1, 'PART-A', 'LOT-2', 3), result['row_totals'])

    def test_original_identity_without_source_hash_still_matches_saved_group(self):
        parts = [self.part('PART-A', sequence=17, shared=True), self.part('PART-B', sequence=31, shared=True)]
        snapshots = [dict(part) for part in parts]
        for part in parts:
            part.pop('source_identity')
        self.bucket(parts, snapshots=snapshots)
        with self.assertNumQueries(1):
            result = read_ct_archive(DAY, DAY)
        self.assertEqual(len(result['physical_groups']), 1)
        self.assertEqual(len(result['physical_groups'][0]['members']), 2)
        self.assertIn((DAY, 1, 'PART-B', 'LOT-1', 31), result['row_totals'])

    def test_missing_shared_identity_keeps_part_history_without_inventing_efficiency(self):
        self.bucket([self.part(shared=True)], snapshots=[])
        with self.assertNumQueries(1):
            result = read_ct_archive(DAY, DAY)
        self.assertEqual(result['physical_groups'], [])
        self.assertEqual(result['day_part_totals'][(DAY, 'PART-A')]['cycle_time_seconds'], 60)

    def test_ambiguous_simultaneous_device_mapping_excludes_both_sources(self):
        self.bucket([self.part()], device='ORIGINAL')
        self.bucket([self.part(seconds=300)], device='REPLACEMENT')
        self.bucket([self.part(seconds=200)], machine=2)
        with self.assertNumQueries(1):
            result = read_ct_archive(DAY, DAY)
        self.assertEqual({key[1] for key in result['row_totals']}, {2})
        self.assertEqual(result['day_part_totals'][(DAY, 'PART-A')]['cycle_time_seconds'], 20)
        self.assertEqual(len(result['physical_groups']), 1)

    def test_history_reader_never_loads_full_payload_or_mutates_archives(self):
        bucket = self.bucket([self.part()], packed=True)
        # A full-payload decode would fail. Histories only need compact summary.
        bucket.payload = {'_codec': 'ct-zlib-json-v1', 'data': 'invalid', 'sha256': 'invalid'}
        bucket.save(update_fields=['payload'])
        before = list(InjectionCycleTimeBucket.objects.values())
        with self.assertNumQueries(1) as queries:
            result = read_ct_archive(None, DAY, part_nos={'PART-A'}, include_physical_groups=False)
        self.assertNotIn('"payload"', queries.captured_queries[0]['sql'])
        self.assertEqual(result['day_part_totals'][(DAY, 'PART-A')]['cycle_time_seconds'], 60)
        self.assertEqual(list(InjectionCycleTimeBucket.objects.values()), before)

    def test_machine_and_date_scope_use_one_query_and_empty_parts_use_none(self):
        for machine in (1, 2):
            for offset in (-1, 0, 1):
                self.bucket([self.part()], day=DAY + timedelta(days=offset), machine=machine)
        with self.assertNumQueries(1):
            result = read_ct_archive(DAY, DAY, machine_no=2)
        self.assertEqual(list(result['row_totals']), [(DAY, 2, 'PART-A', 'LOT-1', 10)])
        with self.assertNumQueries(0):
            empty = read_ct_archive(None, DAY, part_nos=[])
        self.assertEqual(empty, {'row_totals': {}, 'day_part_totals': {}, 'physical_groups': []})

    def test_query_count_stays_one_across_iterator_chunks_and_seventeen_machines(self):
        for machine in range(1, 18):
            for hour in range(16):
                self.bucket([self.part(), self.part('PART-B', sequence=20), self.part('PART-C', sequence=30)],
                            machine=machine, hour=hour, packed=hour % 2 == 0)
        with self.assertNumQueries(1):
            result = read_ct_archive(DAY, DAY)
        self.assertEqual(len(result['row_totals']), 51)
        self.assertEqual(len(result['physical_groups']), 17 * 16 * 3)
        self.assertEqual(result['day_part_totals'][(DAY, 'PART-A')]['shot_count'], 17 * 16 * 10)
