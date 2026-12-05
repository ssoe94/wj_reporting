"""Observed/active interval union from retained raw counter samples only."""
from collections import defaultdict
from datetime import timedelta
import math

from django.utils import timezone
from production.ai_retrievers import parse_machine_number
from production.counter_utils import calculate_counter_increment
from .models import InjectionMonitoringRecord

MAX_SAMPLE_GAP_MINUTES = 10
RAW_RETENTION_DAYS = 7


def _union_minutes(spans):
    total = 0.0
    end = None
    for lo, hi in sorted(spans):
        lo = max(lo, end) if end is not None else lo
        if hi > lo:
            total += (hi - lo).total_seconds() / 60
        end = max(hi, end) if end is not None else hi
    return total


def utilization_from_samples(samples, start, reference):
    """Rows are (device, machine, timestamp, capacity), ordered by device/time.

    Invalid counters break evidence, and device changes never bridge a gap.
    Overlapping devices contribute time once, with positive evidence active.
    """
    spans = defaultdict(lambda: {'observed': [], 'active': []})
    previous = None
    for device, name, stamp, capacity in samples:
        number = parse_machine_number(name)
        if previous is not None:
            old_device, old_number, old_stamp, old_capacity = previous
            gap = (stamp - old_stamp).total_seconds() / 60
            valid = all(value is not None and math.isfinite(value) and value >= 0
                        for value in (old_capacity, capacity))
            if device == old_device and number == old_number and valid and 0 < gap <= MAX_SAMPLE_GAP_MINUTES:
                lo, hi = max(start, old_stamp), min(reference, stamp)
                if hi > lo:
                    spans[number]['observed'].append((lo, hi))
                    if calculate_counter_increment(old_capacity, capacity) > 0:
                        spans[number]['active'].append((lo, hi))
        previous = (device, number, stamp, capacity)
    elapsed = max(0, (reference - start).total_seconds() / 60)
    result = {}
    for number, evidence in spans.items():
        observed = _union_minutes(evidence['observed'])
        active = _union_minutes(evidence['active'])
        result[number] = dict(observed_minutes=round(observed, 6), active_minutes=round(active, 6),
                              missing_minutes=round(max(0, elapsed - observed), 6))
    return result


def read_utilization(start, reference):
    """One streaming raw query for all machines, none beyond raw retention."""
    if start < timezone.now() - timedelta(days=RAW_RETENTION_DAYS):
        return None
    samples = (InjectionMonitoringRecord.objects.filter(timestamp__gte=start, timestamp__lte=reference)
               .order_by('device_code', 'timestamp')
               .values_list('device_code', 'machine_name', 'timestamp', 'capacity'))
    return utilization_from_samples(samples.iterator(chunk_size=2048), start, reference)
