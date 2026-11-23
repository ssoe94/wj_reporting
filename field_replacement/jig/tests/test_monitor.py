import csv
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from field_replacement.jig.app_simple import create_app
from field_replacement.jig.simple import telemetry
from field_replacement.jig.simple.live import Frame, Live
from field_replacement.jig.simple.outputs import Outputs, wall_time
from field_replacement.jig.simple.vision import Observation


def test_daily_metrics_recover_from_existing_csv_and_keep_new_counters(tmp_path, monkeypatch):
    monkeypatch.setattr(telemetry, 'wall_time', lambda: '2026-01-12T10:00:00+08:00')
    csv_path = tmp_path / 'history.csv'
    with csv_path.open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(('wall_time', 't_enter', 't_exit', 'note'))
        writer.writerow(('2026-01-11T10:00:00+08:00', 10, 50, 'f' * 500))
        writer.writerow(('2026-01-12T10:00:00+08:00', 10, 11, 'synthetic'))
        writer.writerow(('2026-01-12T10:00:02+08:00', 12, 15, 'synthetic'))
        writer.writerow(('2026-01-12T10:00:03+08:00', 'nan', 18, 'synthetic'))
    original = csv_path.read_bytes()
    day = '2026-01-12'
    monitor = telemetry.Telemetry(tmp_path, day)
    assert monitor.snapshot(day)['cycle_samples'] == 2
    assert monitor.snapshot(day)['cycle_p50_s'] == 2
    monitor.add('observed_judgments', day, duration=5)
    monitor.add('exposure_adjustments', day)
    monitor.add('camera_faults', day)
    monitor.save()
    assert monitor.snapshot(day)['cycle_p90_s'] == 4.6
    assert monitor.snapshot(day)['adjustments_per_judgment'] == 1
    restarted = telemetry.Telemetry(tmp_path, day)
    assert restarted.snapshot(day)['camera_faults'] == 1
    assert restarted.snapshot(day)['observed_judgments'] == 1
    assert restarted.snapshot('2026-01-13')['cycle_samples'] == 0
    restarted.add('observed_judgments', day, duration=7)
    assert restarted.snapshot('2026-01-13')['observed_judgments'] == 0
    assert csv_path.read_bytes() == original


def test_cycle_history_scan_is_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(telemetry, 'MAX_HISTORY_BYTES', 180)
    monkeypatch.setattr(telemetry, 'MAX_CYCLE_SAMPLES', 2)
    path = tmp_path/'history.csv'
    with path.open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(('wall_time', 't_enter', 't_exit', 'note'))
        for value in range(12):
            writer.writerow(('2026-01-12T10:00:00+08:00', 100, 100 + value, 'fixture'))
    monitor = telemetry.Telemetry(tmp_path, '2026-01-12')
    assert monitor.snapshot('2026-01-12')['cycle_samples'] == 2
    assert monitor.snapshot('2026-01-12')['cycle_p50_s'] == 10.5


def test_native_cycle_updates_compact_stats_without_changing_history(tmp_path):
    live = Live(Outputs(tmp_path))
    picture = np.zeros((30, 48), np.uint8)
    moment = time.perf_counter()
    live.origin = moment - 4
    stamp = wall_time()
    first = Frame(1, moment - 4, picture, stamp, 15000, 0)
    complete = Frame(2, moment, picture, stamp, 15000, 0)
    live.evidence[1] = {'enter': first, 'last': complete, 'work': first}
    event = {'type': 'result', 'cycle': 1, 't': moment, 'result': 'OK', 'reason': 'test'}
    live.cycle = SimpleNamespace(cycle_id=1, state='EMPTY', events=[event], update=lambda obs: None)
    live.accept(complete, Observation(moment, 'no', 'unknown'), moment)
    assert live.monitor_snapshot()['counts'] == {'OK': 1, 'NG': 0, 'INCOMPLETE': 0}
    assert live.monitor_snapshot()['observed_judgments'] == 1
    assert live.monitor_snapshot()['cycle_p50_s'] == 4
    record, _ = live.outputs.jobs.get_nowait()
    assert list(record) == ['cycle', 'result', 'reason', 't_enter', 't_work', 't_exit',
                            'wall_time', 'revision', 'exposure', 'gain']
    assert record['result'] == 'OK'


def test_endpoint_safe_fields_instance_camera_and_actual_signal(tmp_path, monkeypatch):
    monkeypatch.setenv('WJ_JIG_INSTANCE', 'launch-synthetic')
    output = Outputs(tmp_path, Mock())
    signal = {'enabled': True, 'connected': False, 'error': 'synthetic internal detail'}
    monkeypatch.setattr(output, 'snapshot', lambda: signal.copy())
    live = Live(output)
    client = create_app(live, tmp_path/'stations/live').test_client()
    response = client.get('/api/jig-monitor')
    assert response.headers['X-WJ-Jig-Instance'] == 'launch-synthetic'
    assert response.headers['Cache-Control'] == 'no-store'
    assert response.json['camera'] == 'waiting'
    assert response.json['signal'] == 'fault'
    assert 'synthetic internal detail' not in response.get_data(as_text=True)
    assert set(response.json) == {
        'schema', 'day', 'running', 'mode', 'counts', 'camera', 'camera_fault', 'camera_faults',
        'signal', 'cycle_samples', 'cycle_p50_s', 'cycle_p90_s', 'exposure_adjustments',
        'observed_judgments', 'adjustments_per_judgment',
    }
    signal.update(connected=True, error=None)
    live.publish(np.zeros((30, 48), np.uint8), time.perf_counter())
    state = client.get('/api/jig-monitor').json
    assert state['camera'] == 'ready' and state['signal'] == 'connected'
    live.camera_fault = 'timeout'
    live.source_error = 'synthetic hardware message'
    state = client.get('/api/jig-monitor')
    assert state.json['camera_fault'] == 'timeout'
    assert 'synthetic hardware message' not in state.get_data(as_text=True)


def test_replay_stats_and_language_persistence(tmp_path):
    live = Live(Outputs(tmp_path), recording_source=Path('synthetic'))
    client = create_app(live, tmp_path/'stations/live').test_client()
    assert client.get('/api/jig-monitor').json['mode'] == 'replay'
    assert client.get('/api/jig-monitor').json['camera'] == 'simulated'
    assert client.post('/api/language', json={'language': 'other'}).status_code == 400
    assert client.post('/api/language', json={'language': 'zh'}).json == {'language': 'zh'}
    restarted = create_app(live, tmp_path/'stations/live').test_client()
    assert restarted.get('/api/state').json['language'] == 'zh'
    assert restarted.get('/api/state').json['monitor']['signal'] == 'simulated'
    live.telemetry.save()
    assert not (tmp_path/'jig-monitor-progress.json').exists()
