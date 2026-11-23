"""Bounded daily aggregates kept away from camera acquisition and judgment."""

from collections import deque
import csv
import io
import json
import logging
import math
from pathlib import Path
from threading import Lock

from .outputs import wall_time, write_json

LOG = logging.getLogger(__name__)
MAX_HISTORY_BYTES = 1024 * 1024
MAX_CYCLE_SAMPLES = 4096
SAVE_INTERVAL_SECONDS = 5
COUNTER_FIELDS = ('exposure_adjustments', 'observed_judgments', 'camera_faults')


def _durations(path, day):
    """Load recent same-day cycle seconds from the existing append-only CSV."""
    try:
        with path.open('rb') as stream:
            header = next(csv.reader([stream.readline(4096).decode('utf-8-sig')]))
            if not {'wall_time', 't_enter', 't_exit'} <= set(header):
                return []
            file_header_end = stream.tell()
            start = max(file_header_end, stream.seek(0, io.SEEK_END) - MAX_HISTORY_BYTES)
            stream.seek(start)
            if start > file_header_end:
                stream.readline(MAX_HISTORY_BYTES)
            lines = stream.read(MAX_HISTORY_BYTES).decode('utf-8', errors='replace')
    except (OSError, UnicodeError, csv.Error, StopIteration):
        return []
    recent = deque(maxlen=MAX_CYCLE_SAMPLES)
    try:
        for row in csv.DictReader(io.StringIO(lines), fieldnames=header):
            if not (row.get('wall_time') or '').startswith(day + 'T'):
                continue
            try:
                duration = float(row['t_exit']) - float(row['t_enter'])
            except (TypeError, ValueError):
                continue
            if math.isfinite(duration) and 0 <= duration <= 86400:
                recent.append(duration)
    except csv.Error:
        LOG.warning('Legacy jig history tail is partially unreadable')
    return recent


def _percentile(ordered, p):
    rank = (len(ordered) - 1) * p
    index = math.floor(rank)
    return round(ordered[index] + (rank - index) * (ordered[math.ceil(rank)] - ordered[index]), 2)


class Telemetry:
    def __init__(self, root, day, *, persistent=True):
        self.lock = Lock()
        self.path = Path(root) / 'jig-monitor-progress.json'
        self.persistent = persistent
        self.day = day
        self.counts = dict.fromkeys(COUNTER_FIELDS, 0)
        self.cycles = deque(_durations(Path(root) / 'history.csv', day) if persistent else (),
                            maxlen=MAX_CYCLE_SAMPLES)
        self.cached_cycles = None
        self.last_saved = None
        if persistent:
            self._restore_counts()

    def _restore_counts(self):
        try:
            with self.path.open('rb') as stream:
                data = json.loads(stream.read(4096))
            if data.get('schema') != 1 or data.get('day') != self.day:
                return
            if all(type(data.get(key)) is int and 0 <= data[key] <= 10**9 for key in COUNTER_FIELDS):
                self.counts.update({key: data[key] for key in COUNTER_FIELDS})
                self.last_saved = data
        except (OSError, ValueError, AttributeError, RecursionError):
            pass  # Diagnostics start fresh if the separate cache is missing or damaged.

    def _roll(self, day):
        if day > self.day:
            self.day = day
            self.counts = dict.fromkeys(COUNTER_FIELDS, 0)
            self.cycles.clear()
            self.cached_cycles = None

    def add(self, counter, day, duration=None):
        with self.lock:
            self._roll(day)
            if day != self.day:
                return
            self.counts[counter] += 1
            if duration is not None and math.isfinite(duration) and 0 <= duration <= 86400:
                self.cycles.append(duration)
                self.cached_cycles = None

    def snapshot(self, day):
        with self.lock:
            self._roll(day)
            if self.cached_cycles is None:
                ordered = sorted(self.cycles)
                self.cached_cycles = {
                    'cycle_samples': len(ordered),
                    'cycle_p50_s': _percentile(ordered, .5) if ordered else None,
                    'cycle_p90_s': _percentile(ordered, .9) if ordered else None,
                }
            results = self.counts['observed_judgments']
            adjustments = self.counts['exposure_adjustments']
            return {'day': self.day, **self.counts, **self.cached_cycles,
                    'adjustments_per_judgment': round(adjustments / results, 3) if results else None}

    def save(self):
        if not self.persistent:
            return
        with self.lock:
            self._roll(wall_time()[:10])
            data = {'schema': 1, 'day': self.day, **self.counts}
        if data == self.last_saved:
            return
        try:
            write_json(self.path, data)
        except OSError:
            LOG.warning('Jig monitor counts could not be saved')
        else:
            self.last_saved = data

    def persist(self, stop):
        while not stop.wait(SAVE_INTERVAL_SECONDS):
            self.save()
        self.save()
