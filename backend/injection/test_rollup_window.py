from datetime import datetime, timedelta
from unittest.mock import call, patch

import pytz
from django.test import TestCase

from .mes_service import MESResourceService
from .models import InjectionMonitoringRecord, InjectionMonitoringRollup


class MonitoringRollupWindowTests(TestCase):
    zone = pytz.timezone('Asia/Shanghai')
    start = zone.localize(datetime(2026, 12, 4, 8))

    def setUp(self):
        self.service = MESResourceService()

    def test_two_minute_rolling_collection_preserves_complete_bucket_totals(self):
        # Two hours of production followed by an hour without new samples.
        # Later overlapping windows must not replace earlier buckets with a
        # lone boundary sample (zero shots/active minutes).
        InjectionMonitoringRecord.objects.bulk_create([
            InjectionMonitoringRecord(
                machine_name='1호기', device_code='850T-1',
                timestamp=self.start + timedelta(minutes=minute), capacity=100 + minute,
            ) for minute in range(0, 121, 2)
        ])
        with patch('injection.mes_service.datetime', wraps=datetime) as clock, \
                patch.object(self.service, '_acquire_snapshot_update_lock', return_value='test'), \
                patch.object(self.service, '_release_snapshot_update_lock'), \
                patch.object(self.service, '_update_single_hour_snapshot'), \
                patch.object(self.service, 'compact_monitoring_records'), \
                patch('injection.cycle_time_history.archive_cycle_time_window'):
            for minute in range(0, 181, 2):
                clock.now.return_value = self.start + timedelta(minutes=minute)
                result = self.service.update_hourly_snapshot_from_mes()
                self.assertEqual(result['status'], 'completed')

        fields = ('bucket_start', 'shot_count', 'active_minutes', 'sample_count')
        for size in (5, 30, 60):
            with self.subTest(bucket_minutes=size):
                repeated = list(InjectionMonitoringRollup.objects.filter(bucket_minutes=size)
                                .order_by('bucket_start').values_list(*fields))
                self.service.upsert_monitoring_rollups(
                    self.start, self.start + timedelta(hours=3, minutes=1), bucket_minutes=size,
                )
                once = list(InjectionMonitoringRollup.objects.filter(bucket_minutes=size)
                            .order_by('bucket_start').values_list(*fields))
                self.assertEqual(repeated, once)
                self.assertAlmostEqual(sum(row[1] for row in repeated), 120)
                self.assertAlmostEqual(sum(row[2] for row in repeated), 120)

    def test_recent_collection_uses_hour_boundary_for_all_rollup_sizes(self):
        now = self.start + timedelta(hours=3, minutes=38, seconds=43)
        with patch('injection.mes_service.datetime', wraps=datetime) as clock, \
                patch.object(self.service, '_acquire_snapshot_update_lock', return_value='test'), \
                patch.object(self.service, '_release_snapshot_update_lock'), \
                patch.object(self.service, '_update_single_hour_snapshot'), \
                patch.object(self.service, 'compact_monitoring_records'), \
                patch.object(self.service, 'upsert_monitoring_rollups') as write_rollups, \
                patch('injection.cycle_time_history.archive_cycle_time_window') as archive:
            clock.now.return_value = now
            result = self.service.update_recent_hourly_snapshots(hours_to_update=2)

        self.assertEqual(result['status'], 'completed')
        rollup_start = self.start + timedelta(hours=1)
        range_end = self.start + timedelta(hours=3, minutes=40)
        self.assertEqual(write_rollups.call_args_list, [
            call(rollup_start, range_end, bucket_minutes=size) for size in (5, 30, 60)
        ])
        # The archive's independent source window is intentionally unchanged.
        archive.assert_called_once_with(
            self.start + timedelta(hours=1, minutes=33),
            self.start + timedelta(hours=3, minutes=45),
        )
