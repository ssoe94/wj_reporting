import json
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from field_replacement.jig.checker.signal_light import SignalLightController
from field_replacement.jig.simple import signal_port


def usb_port(device, location, vid=0x1A86, pid=0x7523):
    return dict(device=device, hwid=f'USB VID:PID={vid:04X}:{pid:04X} LOCATION={location}',
                vid=vid, pid=pid, serial_number='', location=location)


@pytest.fixture
def moved_signal(tmp_path, monkeypatch):
    path = tmp_path / 'signal_light.json'
    old = usb_port('COM81', 'fixture-port-B')
    identity = {name: value for name, value in old.items() if name != 'device'}
    path.write_text(json.dumps(dict(enabled=True, port='COM81', station=1, identity=identity)),
                    encoding='utf-8')
    rows = []
    scan = Mock(side_effect=lambda **options: list(rows))
    monkeypatch.setattr(signal_port, 'ports', scan)
    device = Mock()

    def echo(request):
        device.read.return_value = request
        return len(request)

    device.write.side_effect = echo
    open_serial = Mock(return_value=device)
    signal = SignalLightController(path, serial_factory=open_serial, ports_provider=lambda: list(rows))
    try:
        deadline = time.monotonic() + 1
        while signal.snapshot()['error'] != 'port_missing' and time.monotonic() < deadline:
            time.sleep(.01)
        assert signal.snapshot()['error'] == 'port_missing'
        yield path, rows, scan, signal, open_serial
    finally:
        signal.close()


def test_one_ch340_rebinds_and_saves_new_identity(moved_signal, caplog):
    path, rows, scan, signal, open_serial = moved_signal
    new = usb_port('COM78', 'fixture-port-C')
    rows.extend((new, usb_port('COM61', 'fixture-port-A', 0x10C4, 0xEA60)))
    recovery = signal_port.SignalPortRecovery()
    recovery.check(signal)
    recovery.check(signal)
    scan.assert_called_once_with(refresh=True)
    saved = json.loads(path.read_text(encoding='utf-8'))
    assert saved['port'] == 'COM78'
    assert saved['identity']['location'] == new['location']
    assert 'COM81 -> COM78' in caplog.text
    deadline = time.monotonic() + 1
    while not signal.snapshot()['connected'] and time.monotonic() < deadline:
        time.sleep(.01)
    assert open_serial.call_args.kwargs['port'] == 'COM78'
    assert recovery.decorate(signal.snapshot())['auto_reconnected_port'] == 'COM78'


def test_two_ch340_devices_preserve_missing_port_and_configuration(moved_signal):
    path, rows, _, signal, open_serial = moved_signal
    previous = path.read_bytes()
    rows.extend((usb_port('COM78', 'fixture-port-C'), usb_port('COM94', 'fixture-port-D')))
    recovery = signal_port.SignalPortRecovery()
    recovery.check(signal)
    assert path.read_bytes() == previous
    assert recovery.decorate(signal.snapshot())['error'] == 'port_missing'
    open_serial.assert_not_called()


def test_cp210x_alone_preserves_missing_port_and_configuration(moved_signal):
    path, rows, _, signal, open_serial = moved_signal
    previous = path.read_bytes()
    rows.append(usb_port('COM61', 'fixture-port-A', 0x10C4, 0xEA60))
    recovery = signal_port.SignalPortRecovery()
    recovery.check(signal)
    assert path.read_bytes() == previous
    assert recovery.decorate(signal.snapshot())['error'] == 'port_missing'
    open_serial.assert_not_called()


@pytest.fixture
def unresponsive_signal(tmp_path, monkeypatch):
    now = SimpleNamespace(value=0.)
    rows = [usb_port('COM78', 'fixture-port-C')]
    monkeypatch.setattr(signal_port, 'time', SimpleNamespace(monotonic=lambda: now.value))
    monkeypatch.setattr(signal_port, 'ports', lambda **_: rows)

    def controller(path):
        signal = Mock(path=path)
        state = dict(port='COM78', enabled=True, connected=False, error='no_reply',
                     desired='yellow_blink', confirmed=None)
        signal.snapshot.side_effect = state.copy
        signal.close.return_value = {'status': 'closed'}
        return signal, state

    old, state = controller(tmp_path / 'signal_light.json')
    replacements = []

    def open_controller(path):
        fresh, status = controller(path)
        replacements.append((now.value, fresh, status))
        return fresh

    factory = Mock(side_effect=open_controller)
    monkeypatch.setattr(signal_port, 'SignalLightController', factory)
    return now, rows, old, state, factory, replacements


def test_unresponsive_signal_reopens_after_ten_seconds_and_restores_color(unresponsive_signal):
    now, _, old, _, factory, replacements = unresponsive_signal
    recovery = signal_port.SignalPortRecovery()
    for now.value in (0, 5, 10):
        assert recovery.check(old, 'yellow_blink') is None
    factory.assert_not_called()
    now.value = 10.5
    fresh = recovery.check(old, 'yellow_blink')
    old.close.assert_called_once_with()
    factory.assert_called_once_with(old.path)
    fresh.set_state.assert_called_once_with('yellow_blink')
    assert 'reopened' not in recovery.decorate(fresh.snapshot())
    replacements[0][2].update(connected=True, confirmed='yellow_blink', error=None)
    now.value = 60
    assert recovery.check(fresh, 'yellow_blink') is None
    assert recovery.decorate(fresh.snapshot())['reopened'] is True
    factory.assert_called_once()


def test_unresponsive_signal_limits_failed_reopens(unresponsive_signal):
    now, _, current, _, factory, replacements = unresponsive_signal
    recovery = signal_port.SignalPortRecovery()
    for now.value in (0, 10.5, 39.5, 40.5, 69.5, 70.5, 99.5, 100.5, 129.5, 130.5, 131, 161, 750):
        replacement = recovery.check(current, 'yellow_blink')
        if replacement is not None:
            current = replacement
    assert [tick for tick, _, _ in replacements] == [10.5, 40.5, 70.5, 100.5, 130.5]
    assert factory.call_count == 5
    assert recovery.decorate(current.snapshot())['error'] == 'no_reply'


def test_port_missing_still_uses_port_change_recovery(unresponsive_signal):
    now, rows, old, state, factory, _ = unresponsive_signal
    recovery = signal_port.SignalPortRecovery()
    state['error'] = 'port_missing'
    for now.value in (0, 11, 40):
        assert recovery.check(old, 'yellow_blink') is None
    old.configure.assert_not_called()
    rows[:] = [usb_port('COM81', 'fixture-port-B')]
    now.value = 45
    assert recovery.check(old, 'yellow_blink') is None
    old.configure.assert_called_once_with({'port': 'COM81'})
    old.close.assert_not_called()
    factory.assert_not_called()
