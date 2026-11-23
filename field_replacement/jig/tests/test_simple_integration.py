import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from field_replacement.jig.app_simple import create_app
from field_replacement.jig.simple.live import Live, set_camera_fps
from field_replacement.jig.simple.outputs import Outputs, Recording, signal_for
from field_replacement.jig.simple.vision import Observation
from field_replacement.jig.tools.replay_simple import frames


def test_shadow_observation_never_reaches_cycle_signal_history_or_boxes(tmp_path, monkeypatch):
    observed = threading.Event()
    def observe(image, t):
        observed.set()
        return Observation(t, 'yes', 'covered', pose=(30, 60), recess_box=(100, 70, 40, 40))
    monkeypatch.setattr('field_replacement.jig.simple.live.Vision', lambda station: SimpleNamespace(observe=observe))
    live = Live(Outputs(tmp_path), shadow_station=object())
    live.cycle.update = Mock(side_effect=AssertionError('Shadow must not update cycle'))
    live.outputs.submit = Mock(side_effect=AssertionError('Shadow must not save results'))
    worker = threading.Thread(target=live.judge, daemon=True)
    worker.start()
    try:
        live.publish(np.zeros((300, 480), np.uint8), time.perf_counter())
        assert observed.wait(3)
        deadline = time.perf_counter()+3
        while live.processed == 0 and time.perf_counter()<deadline:
            time.sleep(.01)
        state = live.snapshot()
        assert state['processed'] == 1 and state['shadow'] and state['state'] == 'SETUP'
        assert state['fps'] == 0 and state['processing_ms']['p95'] is not None
        assert live.cycle.events == [] and live.cycle.cycle_id == 0 and not live.cycle.worked
        assert state['counts'] == dict(OK=0, NG=0, INCOMPLETE=0)
        assert live.signal_state() == 'off' and live.outputs.jobs.empty()
        assert live.boxes == [] and live.obs is None and live.preview_packet is None
        live.cycle.update.assert_not_called()
        live.outputs.submit.assert_not_called()
        assert not (tmp_path/'history').exists()
    finally:
        live.stop.set()
        worker.join(3)


def test_saving_real_station_discards_inflight_shadow_and_starts_normal(tmp_path, monkeypatch):
    from field_replacement.jig.simple.setup import Setup
    started, release, normal_seen = threading.Event(), threading.Event(), threading.Event()
    def shadow_observe(image, t):
        started.set()
        assert release.wait(3)
        return Observation(t, 'yes', 'covered')
    shadow = SimpleNamespace(observe=shadow_observe)
    normal = SimpleNamespace(observe=lambda image,t: Observation(t, 'no', 'unknown'), last=None)
    monkeypatch.setattr('field_replacement.jig.simple.live.Vision', lambda station: shadow)
    monkeypatch.setattr('field_replacement.jig.simple.setup.Vision', lambda station: normal)
    live = Live(Outputs(tmp_path), shadow_station=object())
    worker = threading.Thread(target=live.judge, daemon=True)
    worker.start()
    try:
        live.publish(np.zeros((300, 480), np.uint8), time.perf_counter())
        assert started.wait(3)
        Setup(live, tmp_path/'stations/live').finish(SimpleNamespace(exposure=None))
        live.cycle.update = Mock(side_effect=lambda obs: normal_seen.set())
        release.set()
        live.publish(np.zeros((300, 480), np.uint8), time.perf_counter())
        assert normal_seen.wait(3)
        state = live.snapshot()
        assert not state['shadow'] and state['state'] == 'EMPTY'
        assert live.processed == 1
        live.cycle.update.assert_called_once()
        assert live.cycle.update.call_args.args[0].present == 'no'
    finally:
        release.set()
        live.stop.set()
        worker.join(3)


def test_camera_fps_readback_fallback_and_restore(tmp_path, monkeypatch):
    for streaming_write_allowed in (True, False):
        camera = SimpleNamespace(running=True, value=20., undo=[])
        transitions = []
        def stream_off():
            transitions.append('off')
            camera.running = False
        def stream_on():
            transitions.append('on')
            camera.running = True
        camera.stream_off, camera.stream_on = stream_off, stream_on
        class Rate:
            def get(self):
                return camera.value
            def set(self, value):
                if camera.running and not streaming_write_allowed:
                    raise ValueError('Acquisition is running')
                camera.value = value
        monkeypatch.setattr('field_replacement.jig.checker.aravis_camera.Node', lambda *args: Rate())
        assert set_camera_fps(camera) == 10.
        assert transitions == ([] if streaming_write_allowed else ['off', 'on'])
        node, original = camera.undo.pop()
        camera.stream_off()
        node.set(original)
        assert camera.value == 20.
    live = Live(Outputs(tmp_path))
    live.camera_fps = 10.
    assert create_app(live, tmp_path/'stations/live').test_client().get('/api/state').json['camera_fps'] == 10.


def test_state_reports_latest_light_settling_and_saturation(tmp_path):
    live = Live(Outputs(tmp_path))
    client = create_app(live, tmp_path / 'stations/live').test_client()
    for obs, expected in (
        (None, (False, None)),
        (Observation(1., 'unsure', 'unknown', saturated=.85, settling=True), (True, .85)),
        (Observation(2., 'yes', 'open', saturated=.02), (False, .02)),
    ):
        live.obs = obs
        response = client.get('/api/state')
        assert response.status_code == 200
        assert (response.json['settling'], response.json['saturated']) == expected


def test_judgment_skips_frames_published_during_slow_observation(tmp_path):
    service = Live(Outputs(tmp_path))
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()
    seen = []

    def observe(image, t):
        seen.append(int(image[0, 0]))
        if len(seen) == 1:
            entered.set()
            assert release.wait(3)
        else:
            finished.set()
        return Observation(t, 'no', 'unknown')

    service.vision = SimpleNamespace(observe=observe)
    worker = threading.Thread(target=service.judge, daemon=True)
    worker.start()
    try:
        service.publish(np.full((2, 2), 1, np.uint8), time.perf_counter())
        assert entered.wait(3)
        for value in range(2, 9):
            service.publish(np.full((2, 2), value, np.uint8), time.perf_counter())
        release.set()
        assert finished.wait(3)
        assert seen == [1, 8]
    finally:
        release.set()
        service.stop.set()
        worker.join(3)


@pytest.mark.parametrize('state,reopen,command', [
    ('EMPTY', False, 'yellow_blink'), ('WAIT_WORK', False, 'yellow'),
    ('WAIT_WORK', True, 'yellow_blink'), ('OK', False, 'green'),
    ('ALARM', False, 'red'), ('CAMERA_LOST', False, 'red_blink'),
])
def test_light_mapping(state, reopen, command):
    assert signal_for(state, reopen) == command


def test_all_v60_states_use_silent_signal_commands():
    states = ('EMPTY', 'WAIT_WORK', 'OK', 'ALARM', 'CAMERA_LOST', 'SETUP')
    assert {signal_for(state, reopen) for state in states for reopen in (False, True)} == {
        'off', 'yellow', 'yellow_blink', 'green', 'red', 'red_blink',
    }


def test_setup_rejects_home_and_jig_margins_then_saves_valid_references(tmp_path):
    live = Live(Outputs(tmp_path))
    directory = tmp_path / 'stations/live'
    client = create_app(live, directory).test_client()
    gray = np.random.default_rng(5).integers(25, 135, (300, 480), dtype=np.uint8)
    live.publish(gray, time.perf_counter())
    setup = lambda action, **body: client.post('/api/setup/' + action, json=body)
    assert setup('begin').json['step'] == 1
    capture = setup('capture').json
    assert capture['step'] == 2
    assert client.get('/api/frame?mode=frozen').status_code == 200
    recess = [120, 70, 60, 60]
    for invalid in ([100, 80, 32, 32], [181, 80, 32, 32], [122, 25, 32, 32]):
        rejected = setup('boxes', anchor=invalid, recess=recess, frame_sequence=capture['frame_sequence'])
        assert rejected.status_code == 400 and '겹칩니다' in rejected.json['error']
    assert setup('boxes', anchor=[30, 60, 60, 60], recess=recess,
                 frame_sequence=capture['frame_sequence']-1).status_code == 400
    assert setup('boxes', anchor=[30, 60, 60, 60], recess=recess,
                 frame_sequence=capture['frame_sequence']).json['step'] == 3
    assert setup('next').json['step'] == 4
    assert setup('save').status_code == 400
    covered = gray.copy()
    covered[70:130, 120:180] = 70
    live.publish(covered, time.perf_counter())
    assert setup('cover').json['cover_count'] == 1
    assert setup('save').json['step'] == 0
    assert (directory / 'cover_0.png').is_file() and live.vision is not None


def test_setup_rejects_out_of_range_anchor_brightness_and_accepts_retake(tmp_path):
    live = Live(Outputs(tmp_path))
    client = create_app(live, tmp_path/'stations/live').test_client()
    assert client.post('/api/setup/begin').json['step'] == 1
    texture = np.random.default_rng(6).integers(0, 20, (300, 480), dtype=np.uint8)
    boxes = dict(anchor=[30, 60, 60, 60], recess=[120, 70, 60, 60])
    for offset in (0, 145, 60):
        live.publish(texture + offset, time.perf_counter())
        capture = client.post('/api/setup/capture').json
        assert capture['step'] == 2
        result = client.post('/api/setup/boxes', json={**boxes, 'frame_sequence': capture['frame_sequence']})
        if offset == 60:
            assert result.status_code == 200 and result.json['step'] == 3
        else:
            assert result.status_code == 400
            assert '기준점이 너무 어둡거나 밝습니다' in result.json['error']


def test_display_rotation_rotates_jpeg_in_all_modes_for_same_packet(tmp_path):
    live = Live(Outputs(tmp_path))
    frame = np.full((400, 640), 60, np.uint8)
    frame[:128, :192] = 220
    frame[-64:, -128:] = 15
    live.publish(frame, time.perf_counter())
    client = create_app(live, tmp_path/'stations/live').test_client()
    assert client.get('/api/state').json['display_rotate_180'] is False

    def images():
        assert client.post('/api/setup/begin').status_code == 200
        assert client.post('/api/setup/capture').status_code == 200
        result = {}
        for mode in ('operator', 'setup', 'frozen'):
            response = client.get('/api/frame?mode='+mode)
            assert response.headers['X-Frame-Sequence'] == '1'
            result[mode] = cv2.imdecode(np.frombuffer(response.data, np.uint8), cv2.IMREAD_COLOR)
        assert client.post('/api/setup/cancel').status_code == 200
        return result

    normal = images()
    assert client.post('/api/display', json={'rotate_180': True}).status_code == 200
    rotated = images()
    for mode in normal:
        assert not np.array_equal(normal[mode], rotated[mode])
        np.testing.assert_allclose(rotated[mode], cv2.rotate(normal[mode], cv2.ROTATE_180), atol=2)
    np.testing.assert_array_equal(live.slot.latest().frame, frame)


def test_rotated_display_boxes_save_in_original_coordinates_and_setting_survives_restart(tmp_path):
    live = Live(Outputs(tmp_path))
    directory = tmp_path/'stations/live'
    client = create_app(live, directory).test_client()
    gray = np.random.default_rng(8).integers(25, 135, (300, 480), dtype=np.uint8)
    live.publish(gray, time.perf_counter())
    assert client.post('/api/setup/begin').json['step'] == 1
    assert client.post('/api/display', json={'rotate_180': True}).status_code == 200
    capture = client.post('/api/setup/capture').json
    assert client.post('/api/display', json={'rotate_180': False}).status_code == 409
    response = client.post('/api/setup/boxes', json={
        'anchor': [390, 180, 60, 60], 'recess': [300, 170, 60, 60], 'frame_sequence': capture['frame_sequence']})
    assert response.json['step'] == 3
    assert client.post('/api/setup/next').json['step'] == 4
    covered = gray.copy()
    covered[70:130, 120:180] = 70
    live.publish(covered, time.perf_counter())
    assert client.post('/api/setup/cover').json['cover_count'] == 1
    assert client.post('/api/setup/save').json['step'] == 0
    station = json.loads((directory/'station.json').read_text(encoding='utf-8'))
    assert station['anchors'][0]['box'] == [30, 60, 60, 60]
    assert station['recess_box'] == [120, 70, 60, 60]
    restarted = create_app(Live(Outputs(tmp_path)), directory).test_client()
    assert restarted.get('/api/state').json['display_rotate_180'] is True


def test_recorded_mono_can_be_replayed_with_original_time(tmp_path):
    live = Live(Outputs(tmp_path))
    record = Recording(tmp_path)
    try:
        origin = time.perf_counter()
        for elapsed in (0, .05, .12, .24):
            live.publish(np.full((300, 480), 96, np.uint8), origin+elapsed)
            record.append(live.slot.latest())
    finally:
        record.close()
    replay = list(frames(record.directory))
    assert [round(t, 2) for t, _ in replay] == [0., .12, .24]
    assert all(image.shape == (600, 960, 3) for _, image in replay)


def test_audio_settings_and_rotation_survive_independent_updates(tmp_path):
    directory = tmp_path / 'stations/live'
    client = create_app(Live(Outputs(tmp_path)), directory).test_client()
    initial = client.get('/api/state').json
    assert initial['sound_enabled'] is True and initial['sound_volume'] == 70
    assert client.post('/api/sound', json={'enabled': False, 'volume': 33}).status_code == 200
    assert client.post('/api/display', json={'rotate_180': True}).status_code == 200
    assert client.post('/api/sound', json={'enabled': True, 'volume': 101}).status_code == 400
    restarted = create_app(Live(Outputs(tmp_path)), directory).test_client()
    saved = restarted.get('/api/state').json
    assert saved['display_rotate_180'] is True
    assert saved['sound_enabled'] is False and saved['sound_volume'] == 33
