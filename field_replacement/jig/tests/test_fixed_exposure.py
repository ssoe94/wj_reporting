"""Exposure policy checks using controlled images and no devices."""

from types import SimpleNamespace

import numpy as np

from field_replacement.jig.simple.exposure import BenchMeter, FixedExposure
from field_replacement.jig.simple.live import Frame, Live
from field_replacement.jig.simple.outputs import Outputs
from field_replacement.jig.simple.setup import Setup
from field_replacement.jig.simple.vision import Observation


def scene(bench, background=10):
    frame = np.full((300, 480), background, np.uint8)
    frame[70:100, 90:130] = bench
    return frame


def calibrated():
    return FixedExposure(19999, 3.0, (90, 70, 40, 30), 80)


def test_fixed_is_the_default_and_patch_is_independent_from_floor():
    none = BenchMeter(FixedExposure(19999, 3.0))
    calibrated_meter = BenchMeter(calibrated())
    for n in range(50):
        frame = scene(80, 255 if n % 2 else 3)
        assert none.update(n * .5, True, frame, 3.0) is None
        assert calibrated_meter.update(n * .5, True, frame, 3.0) is None
    assert not calibrated_meter.warning


def test_three_samples_deadband_rate_and_gain_only():
    meter = BenchMeter(calibrated())
    changes = []
    gain = 3.0
    for n in range(34):
        result = meter.update(n * .5, True, scene(62), gain)
        if result:
            assert result[0] == 19999
            assert result[1] <= 4.5
            assert 0 < result[1] - gain <= .61
            gain = result[1]
            changes.append(n * .5)
    assert len(changes) == 3
    assert all(b - a >= 5 for a, b in zip(changes, changes[1:]))
    assert meter.warning


def test_severe_light_warns_and_recovers_without_escalating_gain():
    meter = BenchMeter(calibrated())
    for n in range(12):
        assert meter.update(n * .5, True, scene(255), 3.0) is None
    assert meter.warning
    for n in range(12, 16):
        assert meter.update(n * .5, True, scene(80), 3.0) is None
    assert not meter.warning


def test_acquisition_rejects_running_cycles_pending_judgment_and_stale_input(tmp_path):
    live = Live(Outputs(tmp_path))
    live.update_exposure_profile(calibrated())
    for n in range(8):
        t = n * .5
        live.seq = n
        live.preview_packet = Frame(n, t, scene(62), '', gain=3.0, epoch=1)
        live.obs = Observation(t, 'no', 'unknown')
        live.cycle.state = 'WAIT_WORK'
        assert live.next_exposure(t, {'gain_db': 3.0}, 1) is None
    live.cycle.state = 'EMPTY'
    live.seq += 1
    assert live.next_exposure(3.5, {'gain_db': 3.0}, 1) is None
    assert live.next_exposure(4.5, {'gain_db': 3.0}, 1) is None
    assert live.bench_meter.empty_since is None


def test_cancel_queues_original_camera_values_before_resuming(tmp_path):
    live = Live(Outputs(tmp_path))
    setup = Setup(live, tmp_path / 'stations/live')
    packet = Frame(1, 0, scene(80), '', 19999, 3.0)
    setup.run('begin', {}, packet)
    setup.run('exposure', {'exposure_us': 10000, 'gain_db': 0}, packet)
    setup.run('cancel', {}, packet)
    assert live.resume_after_exposure and live.paused
    assert live.next_exposure(1, {'gain_db': 0}, 1) == (19999, 3.0)


def test_light_warning_does_not_change_product_signal(tmp_path):
    live = Live(Outputs(tmp_path))
    live.vision = SimpleNamespace()
    live.state = lambda *_: live.cycle.state
    live.light_warning = True
    assert live.signal_state() == 'red_blink'
    live.cycle.state = 'OK'
    assert live.signal_state() == 'green'
    live.cycle.state = 'ALARM'
    assert live.signal_state() == 'red'
