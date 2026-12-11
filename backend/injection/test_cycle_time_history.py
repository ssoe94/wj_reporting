"""Acceptance tests for evidence, durable retention, attribution and read-only access."""
from datetime import date, datetime, timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from production.models import ProductionExecution, ProductionPartCavity, ProductionPlan
from .cycle_time_history import (TZ, CycleWindow, archive_cycle_time_range, business_start,
                                read_cycle_time_history, refresh_recent_cycle_archive)
from .cycle_time_codec import pack, unpack, serialized
from .models import InjectionCycleTimeBucket, InjectionCycleTimeRevision, InjectionMonitoringRecord

DAY = date(2026, 9, 14)
START = business_start(DAY)
END = START + timedelta(days=1)


class CycleTimeEvidenceTests(TestCase):
    def sample(self, minute, counter, *, machine=12, device=None):
        return InjectionMonitoringRecord.objects.create(
            machine_name=f'{machine}호기', device_code=device or f'DEV-{machine}',
            timestamp=START + timedelta(minutes=minute), capacity=counter)

    def archive(self, **kwargs):
        kwargs.setdefault("compact", False)  # Exercise legacy compatibility throughout the evidence suite.
        return archive_cycle_time_range(DAY, DAY, now=END + timedelta(minutes=10), **kwargs)

    def history(self, **kwargs):
        return read_cycle_time_history(DAY, DAY, **kwargs)

    def plan(self, part='PART-A', qty=4, seq=0, **kwargs):
        return ProductionPlan.objects.create(plan_date=DAY, plan_type='injection', machine_name='550T-12',
                                             part_no=part, planned_quantity=qty, sequence=seq, **kwargs)

    def execution(self, part='PART-A', start=0, end=60, **kwargs):
        return ProductionExecution.objects.create(plan_date=DAY, plan_type='injection', machine_name='12호기',
            part_no=part, start_datetime=START+timedelta(minutes=start), end_datetime=START+timedelta(minutes=end), **kwargs)

    def test_collector_defaults_to_compressed_hourly_rows(self):
        self.sample(0, 0)
        self.sample(4, 4)
        archive_cycle_time_range(DAY, DAY, now=END + timedelta(minutes=10))
        bucket = InjectionCycleTimeBucket.objects.get(bucket_start=START)
        self.assertEqual(bucket.payload.get('_codec'), 'ct-zlib-json-v1')
        self.assertEqual(self.history()['summary']['cycle_time_seconds'], 60)

    @override_settings(DEBUG=True)
    def test_compaction_does_not_accumulate_bulk_sql_in_memory(self):
        from django.db import connection
        self.sample(0, 0)
        self.sample(4, 4)
        self.archive()
        call_command('compact_cycle_time_history', apply=True, batch_size=1, stdout=StringIO())
        self.assertLess(len(connection.queries), 20)
        self.assertEqual(self.history()['summary']['cycle_time_seconds'], 60)

    def test_compression_is_lossless_and_detects_corruption(self):
        source = {'part_no': '75NAN080', 'machine': '12호기', 'nullable': None,
                  'samples': [[index, index * 1.25] for index in range(100)]}
        encoded = pack(source)
        self.assertLess(len(serialized(encoded)), len(serialized(source)))
        self.assertEqual(unpack(encoded), source)
        self.assertEqual(pack(encoded), encoded)
        damaged = {**encoded, 'sha256': '0' * 64}
        with self.assertRaises(ValueError):
            unpack(damaged)

    def test_existing_history_compacts_without_changing_results_or_revisions(self):
        self.plan()
        for minute in range(0, 61, 2):
            self.sample(minute, minute)
        self.archive()
        before = self.history(part_no='PART-A')
        saved = list(InjectionCycleTimeBucket.objects.values_list('pk', 'source_hash', 'revision', 'archived_at'))
        revisions = list(InjectionCycleTimeRevision.objects.values_list('pk', 'source_hash', 'revision', 'created_at'))
        plain = list(InjectionCycleTimeBucket.objects.values_list('payload', flat=True))
        call_command('compact_cycle_time_history', stdout=StringIO())
        self.assertEqual(list(InjectionCycleTimeBucket.objects.values_list('payload', flat=True)), plain)
        call_command('compact_cycle_time_history', apply=True, batch_size=7, stdout=StringIO())
        self.assertEqual(self.history(part_no='PART-A'), before)
        self.assertEqual(list(InjectionCycleTimeBucket.objects.values_list('pk', 'source_hash', 'revision', 'archived_at')), saved)
        self.assertEqual(list(InjectionCycleTimeRevision.objects.values_list('pk', 'source_hash', 'revision', 'created_at')), revisions)
        output = StringIO()
        call_command('compact_cycle_time_history', apply=True, stdout=output)
        self.assertIn("'changed': 0", output.getvalue())
        self.assertIn("'scanned': 0", output.getvalue())
        self.assertEqual(self.archive(compact=True)['unchanged'], 24)
        ProductionPlan.objects.all().delete()
        InjectionMonitoringRecord.objects.exclude(timestamp=START).delete()
        self.archive(compact=True)
        after = self.history(part_no='PART-A')
        self.assertEqual(after['summary']['cycle_time_seconds'], before['summary']['cycle_time_seconds'])
        self.assertEqual(after['parts'][0]['part_no'], 'PART-A')

    def test_new_compressed_rows_support_corrections_and_mixed_format_reads(self):
        self.plan()
        self.sample(0, 0)
        record = self.sample(2, 2)
        self.archive(compact=True)
        before = self.history(machine=12)
        self.assertIsNone(before['summary']['cycle_time_seconds'])
        self.assertIn('insufficient_cycle_samples', before['warnings'])
        record.capacity = 4
        record.save()
        self.archive(compact=True)
        bucket = InjectionCycleTimeBucket.objects.get(bucket_start=START)
        self.assertEqual(unpack(bucket.revisions.get(revision=1).payload)['shot_count'], 2)
        self.assertEqual(unpack(bucket.revisions.get(revision=2).payload)['shot_count'], 4)
        self.assertEqual(self.history(machine=12)['summary']['cycle_time_seconds'], 30)
        bucket.summary = unpack(bucket.summary)
        bucket.save(update_fields=['summary'])
        self.assertEqual(self.history(machine=12)['summary']['cycle_time_seconds'], 30)

    def test_bounded_observed_time_includes_short_flat_intervals_and_is_weighted(self):
        for minute, count in [(0,100), (2,104), (4,104), (6,106), (8,114)]:
            self.sample(minute, count)
        self.archive()
        summary = self.history()['summary']
        self.assertEqual(summary['shot_count'], 14)
        self.assertEqual(summary['positive_interval_seconds'], 480)
        self.assertEqual(summary['observed_seconds'], 480)
        self.assertEqual(summary['cycle_time_seconds'], 34.29)
        self.assertEqual(summary['quality'], 'limited')

    def test_quantized_counter_does_not_turn_120_second_cycles_into_100(self):
        for machine in (1, 8, 17):
            for minute, count in [(0,100),(2,101),(4,102),(6,103),(8,104),(10,104),(12,106)]:
                self.sample(minute, count, machine=machine)
        self.archive()
        for machine in (1, 8, 17):
            result = self.history(machine=machine)['summary']
            self.assertEqual(result['shot_count'], 6)
            self.assertEqual(result['positive_interval_seconds'], 720)
            self.assertEqual(result['cycle_time_seconds'], 120)

    def test_counter_clock_and_resume_protect_ct_without_reassigning_plan_shots(self):
        self.plan('PART-A', qty=5)
        self.plan('PART-B', qty=100, seq=1)
        for minute, count in [(0,100),(2,102),(4,102),(6,102),(8,102),(10,108),(12,110)]:
            self.sample(minute, count)
        self.archive()
        summary = self.history()
        self.assertEqual(summary['summary']['cycle_time_seconds'], 60)
        self.assertEqual(summary['summary']['excluded_shot_count'], 6)
        self.assertEqual({p['part_no']: p['shot_count'] for p in summary['parts']}, {'PART-A': 2, 'PART-B': 2})

    def test_source_clock_drives_ct_and_survives_archive(self):
        for minute, count, offset in [(0,100,-30),(2,102,30),(4,104,30)]:
            row = self.sample(minute, count)
            row.capacity_source_timestamp = row.timestamp + timedelta(seconds=offset)
            row.capacity_source_value = count
            row.capacity_collected_at = row.timestamp + timedelta(seconds=40)
            row.save()
        self.archive(compact=True)
        result = self.history(machine=12)
        self.assertEqual(result['summary']['shot_count'], 4)
        self.assertEqual(result['summary']['positive_interval_seconds'], 300)
        self.assertEqual(result['summary']['cycle_time_seconds'], 75)
        bucket = InjectionCycleTimeBucket.objects.get(bucket_start=START)
        self.assertEqual(len(unpack(bucket.payload)['source_clock_evidence']), 3)

    def test_mixed_and_duplicate_source_timing_do_not_add_false_intervals(self):
        from .cycle_time_history import recent_cycle_estimate

        records = []
        # A legacy endpoint, a clock transition, then a repeated MES reading
        # and two valid increases from the same measurement clock.
        for minute, count, source_minute in [(0,100,None),(2,101,2),(4,101,2),(6,103,6),(8,104,8)]:
            record = self.sample(minute, count)
            if source_minute is not None:
                record.capacity_source_timestamp = START + timedelta(minutes=source_minute)
                record.capacity_source_value = count
            records.append(record)
        result = recent_cycle_estimate(records, START, START + timedelta(minutes=8))
        self.assertEqual(result['cycle_time_seconds'], 120)
        self.assertEqual(result['accepted_shots'], 3)
        self.assertEqual(result['excluded_shots'], 1)
        self.assertEqual(result['timestamp_basis'], ['mes_measurement'])
        self.assertIn('mixed_counter_clock', result['warnings'])

    def test_business_boundary_keeps_leading_flat_context(self):
        for minute, count in [(-7,100),(-5,102),(-3,102),(-1,102),(1,108),(3,110)]:
            self.sample(minute,count)
        self.archive()
        summary = self.history(machine=12)['summary']
        self.assertEqual(summary['excluded_shot_count'], 3)
        self.assertEqual(summary['shot_count'], 2)
        self.assertIsNone(summary['cycle_time_seconds'])

    def test_rearchive_revises_old_formula_without_losing_original_or_duplicate_revisions(self):
        self.plan(qty=100)
        for minute, count in [(0,100),(2,101),(4,102),(6,103),(8,104),(10,104),(12,106)]:
            self.sample(minute, count)
        def legacy_windows(records):
            for previous, current in zip(records, records[1:]):
                delta = current.capacity - previous.capacity
                if delta > 0:
                    yield CycleWindow(previous.timestamp, current.timestamp, delta, (current.timestamp - previous.timestamp).total_seconds(), None, None, None)
        legacy = 'observed-positive-intervals-v1'
        with patch('injection.cycle_time_history.VERSION', legacy), patch('injection.cycle_time_history._cycle_windows', legacy_windows):
            self.archive(compact=True)
        old = self.history()
        self.assertEqual(old['summary']['cycle_time_seconds'], 100)
        self.assertEqual(old['calculation']['version'], legacy)
        self.assertIn('legacy_cycle_time_calculation', old['warnings'])
        revised = refresh_recent_cycle_archive(now=END + timedelta(minutes=10))
        self.assertEqual(revised['date'], str(DAY))
        self.assertGreater(revised['revised'], 0)
        self.assertIsNone(refresh_recent_cycle_archive(now=END + timedelta(minutes=10)))
        bucket = InjectionCycleTimeBucket.objects.get(bucket_start=START)
        self.assertEqual(unpack(bucket.revisions.get(revision=1).payload)['cycle_time_seconds'], 100)
        self.assertEqual(unpack(bucket.revisions.get(revision=2).payload)['cycle_time_seconds'], 120)
        self.assertEqual(self.history()['summary']['cycle_time_seconds'], 120)
        self.assertNotIn('legacy_cycle_time_calculation', self.history()['warnings'])
        self.assertEqual(self.archive(compact=True)['revised'], 0)

    def test_leading_trailing_flats_and_long_stops_are_not_active_time(self):
        for minute, count in [(0,100),(2,100),(4,101),(6,101),(8,101),(10,101),(12,102),(14,102)]:
            self.sample(minute, count)
        self.archive()
        result = self.history()['summary']
        self.assertEqual(result['shot_count'], 1)
        self.assertEqual(result['positive_interval_seconds'], 120)
        self.assertIsNone(result['cycle_time_seconds'])
        self.assertEqual(result['excluded_shot_count'], 1)
        self.assertIn('uncertain_counter_resume', result['warnings'])

    def test_null_correction_reset_or_sampling_gap_breaks_flat_window(self):
        from .cycle_time_history import _cycle_windows
        for middle in (None, 99, 0):
            with self.subTest(middle=middle):
                records = [InjectionMonitoringRecord(timestamp=START+timedelta(minutes=minute), capacity=count)
                           for minute, count in [(0,100),(1,101),(2,middle),(3,101),(4,102)]]
                active = [(w.start, w.end) for w in _cycle_windows(records) if w.reason is None]
                self.assertIn((START+timedelta(minutes=3), START+timedelta(minutes=4)), active)
        records = [InjectionMonitoringRecord(timestamp=START+timedelta(minutes=minute), capacity=count)
                   for minute, count in [(0,100),(2,101),(8,101),(10,102)]]
        self.assertEqual(sum(w.seconds for w in _cycle_windows(records) if w.reason is None),240)

    def test_flat_window_splits_across_hours_without_losing_time_or_shots(self):
        for minute, count in [(56,100),(58,101),(60,101),(62,103)]:
            self.sample(minute, count)
        self.archive()
        result = self.history(machine=12)
        self.assertEqual(result['summary']['shot_count'], 3)
        self.assertEqual(result['summary']['positive_interval_seconds'], 360)
        self.assertEqual(result['summary']['cycle_time_seconds'], 120)
        self.assertEqual([row['cycle_time_seconds'] for row in result['hourly'][:2]], [None, None])

    def test_flat_window_keeps_parallel_part_metrics_and_day_boundaries_consistent(self):
        self.plan(qty=100)
        for minute, count in [(1436,100),(1438,101),(1440,101),(1442,103)]:
            self.sample(minute, count)
        self.archive()
        archive_cycle_time_range(DAY+timedelta(days=1), DAY+timedelta(days=1), now=END+timedelta(hours=1,minutes=5))
        previous = self.history(part_no='PART-A')['summary']
        following = read_cycle_time_history(DAY+timedelta(days=1), DAY+timedelta(days=1),machine=12)['summary']
        self.assertIsNone(previous['cycle_time_seconds'])
        self.assertIsNone(following['cycle_time_seconds'])
        self.assertEqual(previous['positive_interval_seconds'] + following['positive_interval_seconds'], 360)
        self.assertEqual(previous['shot_count']+following['shot_count'],3)

    def test_gap_reset_correction_null_are_not_cycle_time(self):
        for minute, count in [(0,100), (2,5), (4,9), (6,8), (8,10), (10,None), (12,16), (42,30)]:
            self.sample(minute, count)
        self.archive()
        row = self.history(machine=12)['hourly'][0]
        self.assertEqual(row['shot_count'], 6)
        self.assertEqual(row['cycle_time_seconds'], 40)
        self.assertEqual(row['observed_seconds'], 240)
        self.assertEqual(row['reset_count'], 1)
        self.assertEqual(row['correction_count'], 1)
        self.assertEqual(row['gap_count'], 1)
        self.assertEqual(row['invalid_sample_count'], 1)
        self.assertEqual(row['excluded_shot_count'], 19)

    def test_sparse_preexisting_hourly_data_does_not_fabricate_ct(self):
        self.sample(0,100)
        self.sample(60,150)
        self.archive()
        summary = self.history()['summary']
        self.assertIsNone(summary['cycle_time_seconds'])
        self.assertEqual(summary['quality'], 'unavailable')
        self.assertIn('observation_gap', summary['warnings'])

    def test_business_day_and_hour_boundaries_prorate_without_double_counting(self):
        for minute, count in [(-1,100), (1,102), (59,102), (61,104), (1439,200), (1441,202)]:
            self.sample(minute,count)
        self.archive()
        archive_cycle_time_range(DAY+timedelta(days=1), DAY+timedelta(days=1), now=END+timedelta(hours=1,minutes=5))
        hours = self.history(machine=12)['hourly']
        self.assertEqual(hours[0]['shot_count'], 2)
        self.assertEqual(hours[1]['shot_count'], 1)
        self.assertEqual(hours[-1]['shot_count'], 1)
        self.assertEqual(sum(row['shot_count'] for row in hours), 4)
        next_day = read_cycle_time_history(DAY+timedelta(days=1), DAY+timedelta(days=1), machine=12)
        self.assertEqual(next_day['summary']['shot_count'], 1)

    def test_device_baselines_are_never_crossed_and_machine_three_not_adjusted_twice(self):
        self.sample(0,100, machine=3, device='old')
        self.sample(2,900, machine=3, device='new')
        self.sample(4,902.5, machine=3, device='new')
        self.archive(machine=3)
        result = self.history(machine=3)
        self.assertEqual(result['summary']['shot_count'], 2.5)
        self.assertEqual(result['summary']['positive_interval_seconds'], 120)
        self.assertIsNone(result['summary']['cycle_time_seconds'])

    def test_device_remap_updates_indexed_machine_and_preserves_previous_revision(self):
        self.sample(0,100,device='SAME-DEVICE')
        self.sample(2,102,device='SAME-DEVICE')
        self.archive()
        InjectionMonitoringRecord.objects.filter(device_code='SAME-DEVICE').update(machine_name='13호기')
        self.archive(machine=13)
        bucket=InjectionCycleTimeBucket.objects.get(device_code='SAME-DEVICE',bucket_start=START)
        self.assertEqual(bucket.machine_number,13)
        self.assertEqual(bucket.machine_name,'13호기')
        self.assertEqual(bucket.summary['machine_number'],13)
        self.assertEqual(self.history(machine=12)['daily'],[])
        self.assertEqual(self.history(machine=13)['summary']['shot_count'],2)
        self.assertEqual(bucket.revisions.get(revision=1).payload['machine_number'],12)
        self.assertEqual(bucket.revisions.get(revision=2).payload['machine_number'],13)

    def test_overlapping_devices_are_visible_and_excluded_from_trusted_ct(self):
        for device, end_count in [('OLD',102),('NEW',104)]:
            self.sample(0,100,device=device)
            self.sample(2,end_count,device=device)
        self.archive()
        result=self.history(machine=12)
        self.assertIsNone(result['summary']['cycle_time_seconds'])
        self.assertEqual(result['summary']['shot_count'],0)
        self.assertIn('ambiguous_device_mapping',result['warnings'])
        first_hours=[row for row in result['hourly'] if row['bucket_start']==START.isoformat()]
        self.assertEqual({row['device_code'] for row in first_hours},{'OLD','NEW'})
        self.assertEqual(sum(row['source_shot_count'] for row in first_hours),6)
        self.assertEqual(sum(row['expected_seconds'] for row in first_hours),3600)
        self.assertTrue(all(row['cycle_time_seconds'] is None for row in first_hours))

    def test_plan_sequence_cavity_allocation_not_duplicate_machine_ct(self):
        self.plan('PART-A', qty=4, seq=0)
        self.plan('PART-B', qty=10, seq=1)
        ProductionPartCavity.objects.create(part_no='PART-A', cavity=2, cavity_pattern='1x2')
        for minute, count in [(0,100),(2,102),(4,103)]:
            self.sample(minute,count)
        self.archive()
        first = self.history(part_no='part-a')['summary']
        second = self.history(part_no='PART-B')['summary']
        self.assertIsNone(first['cycle_time_seconds'])
        self.assertIsNone(second['cycle_time_seconds'])
        self.assertEqual((first['positive_interval_seconds'], second['positive_interval_seconds']), (120,120))
        self.assertEqual(first['shot_count'], 2)
        self.assertEqual(second['shot_count'], 1)
        self.assertEqual(self.history(part_no='PART-A')['parts'][0]['attribution'], 'plan_estimated')

    def test_parallel_cavity_parts_share_same_shots_without_doubling_machine(self):
        for part, seq in [('A',0),('B',1)]:
            self.plan(part,qty=4,seq=seq)
            ProductionPartCavity.objects.create(part_no=part,cavity=2,cavity_pattern='2x2',parts_per_shot=2,cavity_group='A+B')
        self.sample(0,0)
        self.sample(2,2)
        self.archive()
        self.assertEqual(self.history()['summary']['shot_count'], 2)
        self.assertEqual(self.history(part_no='A')['summary']['shot_count'], 2)
        self.assertEqual(self.history(part_no='B')['summary']['shot_count'], 2)

    def test_actual_execution_overrides_plan_and_overlaps_are_unattributed(self):
        self.plan('PLANNED')
        self.execution('ACTUAL',start=0,end=10)
        for minute, count in [(0,0),(2,2)]:
            self.sample(minute,count)
        self.archive()
        self.assertEqual(self.history(part_no='ACTUAL')['parts'][0]['attribution'], 'execution_interval')
        self.assertEqual(self.history(part_no='PLANNED')['daily'], [])
        self.execution('OTHER',start=1,end=8,sequence=1)
        self.archive()
        self.assertEqual(self.history(part_no='ACTUAL')['daily'], [])
        self.assertEqual(self.history(machine=12)['hourly'][0]['parts'][0]['attribution'], 'unattributed')

    def test_execution_edge_and_invalid_end_do_not_claim_exact_part(self):
        self.execution('BOUNDARY',start=1,end=4)
        self.execution('INVALID',start=20,end=10,sequence=1)
        self.sample(0,0)
        self.sample(2,2)
        self.archive()
        self.assertEqual(self.history(part_no='BOUNDARY')['daily'], [])
        self.assertEqual(self.history(part_no='INVALID')['daily'], [])

    def test_full_part_number_filter_is_case_normalized_and_cross_machine(self):
        self.plan('75NAN080')
        ProductionPlan.objects.create(plan_date=DAY,plan_type='injection',machine_name='13호기',part_no='75NAN080',planned_quantity=10)
        for machine in (12,13):
            self.sample(0,0,machine=machine)
            self.sample(2,2,machine=machine)
        self.archive()
        self.assertEqual({row['machine_number'] for row in self.history(part_no='75nan080')['daily']},{12,13})
        self.assertEqual(self.history(part_no='75NAN08')['daily'], [])

    def test_idempotent_archive_and_semantic_noop_plan_reupload(self):
        plan=self.plan()
        self.sample(0,0)
        self.sample(2,2)
        first=self.archive()
        self.assertEqual(first['created'],24)
        second=self.archive()
        self.assertEqual(second['unchanged'],24)
        plan.delete()
        self.plan()
        third=self.archive()
        self.assertEqual(third['unchanged'],24)
        self.assertEqual(InjectionCycleTimeRevision.objects.count(),24)

    def test_revision_preserves_changed_counter_and_plan_evidence(self):
        self.plan()
        self.sample(0,0)
        record=self.sample(2,2)
        self.archive()
        record.capacity=4
        record.save()
        self.archive()
        bucket=InjectionCycleTimeBucket.objects.get(bucket_start=START)
        self.assertEqual(bucket.revision,2)
        self.assertEqual(bucket.revisions.get(revision=1).payload['shot_count'],2)
        self.assertEqual(bucket.revisions.get(revision=2).payload['shot_count'],4)
        self.assertEqual(bucket.payload['parts'][0]['source_identity'],bucket.revisions.get(revision=1).payload['parts'][0]['source_identity'])

    def test_archive_survives_raw_compaction_and_plan_deletion(self):
        self.plan()
        for minute in range(0,61,2):
            self.sample(minute,minute)
        self.archive()
        old=self.history(part_no='PART-A')
        ProductionPlan.objects.all().delete()
        InjectionMonitoringRecord.objects.exclude(timestamp__in=[START,START+timedelta(hours=1)]).delete()
        result=self.archive()
        self.assertGreater(result['preserved'],0)
        self.assertEqual(self.history(part_no='PART-A')['summary']['cycle_time_seconds'],old['summary']['cycle_time_seconds'])
        self.assertEqual(InjectionCycleTimeBucket.objects.get(bucket_start=START).revision,1)
        self.assertIn('archived_source_retained',self.history()['warnings'])

    def test_new_samples_do_not_create_revisions_for_unchanged_closed_hours(self):
        for minute in range(0,121,2):
            self.sample(minute,minute)
        self.archive()
        self.sample(122,122)
        self.archive()
        self.assertEqual(InjectionCycleTimeBucket.objects.get(bucket_start=START).revision,1)

    def test_open_hours_wait_until_boundary_grace_and_do_not_create_revisions(self):
        self.sample(0,0)
        self.sample(2,2)
        before = archive_cycle_time_range(DAY,DAY,now=START+timedelta(minutes=64))
        self.assertEqual(before['created'],0)
        ready = archive_cycle_time_range(DAY,DAY,now=START+timedelta(minutes=65))
        self.assertEqual(ready['created'],1)
        again = archive_cycle_time_range(DAY,DAY,now=START+timedelta(minutes=67))
        self.assertEqual(again['unchanged'],1)

    def test_partial_plan_deletion_keeps_historical_part_identity(self):
        self.plan('A',qty=1,seq=0)
        second=self.plan('B',qty=1,seq=1)
        self.sample(0,0)
        self.sample(2,1)
        self.sample(4,2)
        self.archive()
        second.delete()
        self.archive()
        result=self.history(part_no='B')
        self.assertEqual(result['summary']['shot_count'],1)
        self.assertIn('source_identity_retained',result['warnings'])

    def test_plan_boundary_across_hour_uses_piece_ordinal(self):
        self.plan('A',qty=1,seq=0)
        self.plan('B',qty=1,seq=1)
        self.sample(59,100)
        self.sample(61,102)
        self.archive()
        self.assertEqual(self.history(part_no='A',machine=12)['hourly'][0]['bucket_start'], START.isoformat())
        self.assertEqual(self.history(part_no='B',machine=12)['hourly'][0]['bucket_start'], (START+timedelta(hours=1)).isoformat())
        self.assertEqual(self.history(part_no='A')['summary']['shot_count'],1)
        self.assertEqual(self.history(part_no='B')['summary']['shot_count'],1)

    def test_part_coverage_unknown_and_machine_gaps_remain_visible(self):
        self.plan('A')
        self.sample(0,0)
        self.sample(2,2)
        self.sample(180,4)
        self.archive()
        result=self.history(part_no='A')
        self.assertIsNone(result['summary']['coverage_percent'])
        self.assertIsNone(result['daily'][0]['coverage_percent'])
        self.assertIn('observation_gap',result['warnings'])

    def test_compaction_does_not_delete_concurrently_inserted_unarchived_row(self):
        from .mes_service import MESResourceService
        from .cycle_time_history import archive_cycle_time_window
        self.sample(2,2)
        self.sample(4,4)
        def archive_then_insert(*args):
            result=archive_cycle_time_window(*args)
            self.sample(3,3)
            return result
        with patch('injection.mes_service.datetime') as dt, patch('injection.cycle_time_history.archive_cycle_time_window',side_effect=archive_then_insert):
            dt.now.return_value=START+timedelta(days=7,hours=2)
            MESResourceService().compact_monitoring_records(retention_hours=168,hours_to_compact=2)
        self.assertTrue(InjectionMonitoringRecord.objects.filter(timestamp=START+timedelta(minutes=3)).exists())

    def test_command_is_idempotent_and_uses_only_existing_records(self):
        self.sample(0,0)
        self.sample(2,2)
        with patch('injection.cycle_time_history.timezone.now',return_value=END+timedelta(minutes=10)):
            call_command('archive_cycle_time_history',start_date=str(DAY),end_date=str(DAY),stdout=StringIO())
            count=InjectionCycleTimeRevision.objects.count()
            call_command('archive_cycle_time_history',start_date=str(DAY),end_date=str(DAY),stdout=StringIO())
        self.assertEqual(InjectionCycleTimeRevision.objects.count(),count)

    def test_compaction_fails_closed_before_deleting_raw(self):
        from .mes_service import MESResourceService
        service=MESResourceService()
        self.sample(2,2)
        self.sample(4,4)
        fixed_now=START+timedelta(days=7,hours=2)
        with patch('injection.mes_service.datetime') as dt, patch('injection.cycle_time_history.archive_cycle_time_window',side_effect=RuntimeError('archive failed')):
            dt.now.return_value=fixed_now
            with self.assertRaisesRegex(RuntimeError,'archive failed'):
                service.compact_monitoring_records(retention_hours=168,hours_to_compact=2)
        self.assertEqual(InjectionMonitoringRecord.objects.count(),2)

    def test_compaction_archives_before_deleting_and_retains_ct_after(self):
        from .mes_service import MESResourceService
        service=MESResourceService()
        for minute in (0,2,4,6):
            self.sample(minute,minute)
        fixed_now=START+timedelta(days=7,hours=2)
        with patch('injection.mes_service.datetime') as dt:
            dt.now.return_value=fixed_now
            service.compact_monitoring_records(retention_hours=168,hours_to_compact=2)
        self.assertEqual(InjectionMonitoringRecord.objects.count(),1)
        self.assertEqual(self.history()['summary']['cycle_time_seconds'],60)


class CycleTimeAccessTests(TestCase):
    endpoint='/api/injection/cycle-time-history/'

    def setUp(self):
        self.client=APIClient()
        self.user=User.objects.create_user(username='ct-user',password='test-only')

    def test_anonymous_denied_and_authenticated_get_never_writes(self):
        self.assertIn(self.client.get(self.endpoint).status_code,[401,403])
        self.client.force_authenticate(self.user)
        response=self.client.get(self.endpoint,{'start_date':str(DAY),'end_date':str(DAY),'machine_number':12})
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.data['daily'],[])
        self.assertIn('no_archived_data',response.data['warnings'])
        self.assertEqual(InjectionCycleTimeBucket.objects.count(),0)
        self.assertEqual(InjectionCycleTimeRevision.objects.count(),0)
        self.assertEqual(self.client.post(self.endpoint,{}).status_code,403)
        self.user.profile.can_edit_injection=True
        self.user.profile.save()
        self.assertEqual(self.client.post(self.endpoint,{}).status_code,405)

    def test_injection_view_permission_is_enforced(self):
        self.client.force_authenticate(self.user)
        profile=self.user.profile
        profile.can_view_injection=False
        profile.save()
        self.assertEqual(self.client.get(self.endpoint).status_code,403)
        profile.can_view_injection=True
        profile.save()
        self.assertEqual(self.client.get(self.endpoint).status_code,200)

    def test_parameters_bounded_and_inactive_denied(self):
        self.client.force_authenticate(self.user)
        for params in ({'machine_number':'bad'},{'machine_number':18},{'start_date':'2026-99-01'},{'start_date':'20260914'},
                       {'start_date':'2025-01-01','end_date':'2026-01-02'},
                       {'start_date':'2026-09-15','end_date':'2026-09-14'},{'part_no':' '},{'part_no':'x'*101}):
            self.assertEqual(self.client.get(self.endpoint,params).status_code,400)
        self.user.is_active=False
        self.user.save()
        self.assertEqual(self.client.get(self.endpoint).status_code,403)


class PublicBoardPartSummaryTests(TestCase):
    endpoint = '/api/injection/board-part-cycle-time/'

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.client = APIClient()

    def test_anonymous_fixed_range_and_summary_only_with_weighted_missing_days(self):
        sample = {'summary': {'cycle_time_seconds': 75}, 'daily': [
            {'business_date': str(DAY), 'machine_number': 11, 'cycle_time_seconds': 60, 'shot_count': 3, 'positive_interval_seconds': 180, 'parts': [{'part_no': 'PART-A', 'cycle_time_seconds': 60, 'shot_count': 3, 'positive_interval_seconds': 180, 'lot_no': 'PRIVATE-LOT'}]},
            {'business_date': str(DAY), 'machine_number': 12, 'cycle_time_seconds': 120, 'shot_count': 1, 'positive_interval_seconds': 120, 'parts': [{'part_no': 'PART-A', 'cycle_time_seconds': 120, 'shot_count': 1, 'positive_interval_seconds': 120}]},
        ], 'hourly': [{'device_code': 'PRIVATE-DEVICE', 'revision': 9}]}
        with patch('injection.cycle_time_history_views.business_date_at', return_value=DAY), patch('injection.board_cycle_summary.read_cycle_time_history', return_value=sample) as reader:
            response = self.client.get(self.endpoint, {'part_no': 'PART-A'}, HTTP_AUTHORIZATION='Bearer expired')
            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(set(body), {'part_no', 'start_date', 'end_date', 'cycle_time_seconds', 'daily'})
            self.assertEqual(len(body['daily']), 30)
            self.assertEqual(body['daily'][-1]['cycle_time_seconds'], 75)
            self.assertEqual(body['daily'][-1]['machine_numbers'], [11,12])
            self.assertIsNone(body['daily'][0]['cycle_time_seconds'])
            self.assertNotIn('PRIVATE', response.content.decode())
            reader.assert_called_once_with(DAY-timedelta(days=29), DAY, hourly_details=False)
            self.client.get(self.endpoint, {'part_no': 'PART-A'})
            self.assertEqual(reader.call_count, 1)
            self.client.get(self.endpoint, {'part_no': 'PART-B'})
            self.assertEqual(reader.call_count, 1)

    def test_public_slice_cannot_query_all_parts_or_expand_dates_or_write(self):
        for params in ({}, {'part_no': ' '}, {'part_no': 'A'*101}, {'part_no': 'A', 'start_date': '2020-01-01'}, {'part_no': 'A', 'machine_number': 12}):
            self.assertEqual(self.client.get(self.endpoint, params).status_code, 400)
        self.assertEqual(self.client.post(self.endpoint, {'part_no':'A'}).status_code, 405)
        self.assertIn(self.client.get('/api/injection/cycle-time-history/').status_code, (401,403))

    def test_anonymous_reads_real_archive_without_disclosing_detailed_rows(self):
        ProductionPlan.objects.create(plan_date=DAY, plan_type='injection', machine_name='12호기', part_no='BOARD-PART', planned_quantity=100, sequence=1)
        for minute, capacity in [(0,0),(2,2),(4,4)]:
            InjectionMonitoringRecord.objects.create(machine_name='12호기', device_code='BOARD-DEVICE', timestamp=START+timedelta(minutes=minute), capacity=capacity)
        archive_cycle_time_range(DAY, DAY, now=END+timedelta(minutes=10))
        with patch('injection.cycle_time_history_views.business_date_at', return_value=DAY):
            response = self.client.get(self.endpoint, {'part_no':'BOARD-PART'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['daily'][-1]['cycle_time_seconds'], 60)
        self.assertEqual(response.json()['daily'][-1]['machine_numbers'], [12])
        self.assertNotIn('BOARD-DEVICE', response.content.decode())

    def test_shared_summary_matches_part_reader_across_machines_and_lots(self):
        from .board_cycle_summary import read_board_part_summary
        for machine, capacity, lot in [(11, 2, 'LOT-A'), (12, 4, 'LOT-B')]:
            ProductionPlan.objects.create(plan_date=DAY, plan_type='injection', machine_name=f'{machine}호기',
                part_no='SAME-PART', lot_no=lot, planned_quantity=100, sequence=1)
            for minute, count in [(0, 0), (2, capacity), (4, capacity*2)]:
                InjectionMonitoringRecord.objects.create(machine_name=f'{machine}호기', device_code=f'DEV-{machine}',
                    timestamp=START+timedelta(minutes=minute), capacity=count)
        archive_cycle_time_range(DAY, DAY, now=END+timedelta(minutes=10))
        before = read_cycle_time_history(DAY-timedelta(days=29), DAY, part_no='SAME-PART', hourly_details=False)
        after = read_board_part_summary('same-part', DAY)
        self.assertEqual(after['cycle_time_seconds'], before['summary']['cycle_time_seconds'])
        self.assertEqual(after['daily'][-1]['cycle_time_seconds'], 40)
        self.assertEqual(after['daily'][-1]['machine_numbers'], [11, 12])
        self.assertIsNone(after['daily'][0]['cycle_time_seconds'])
        self.assertNotIn('LOT-', str(after))
