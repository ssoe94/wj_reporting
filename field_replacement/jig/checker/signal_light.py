"""USB serial light control from the supplied manual, with acknowledged commands.

Only one background worker owns the selected, identity-pinned port. No discovery
command is sent to other devices. An FC06 echo confirms command acceptance, not
physical light output. Inspection remains independent of serial I/O.
"""
from copy import deepcopy
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import threading
import time


REGISTER = 0x00C2
STATE_VALUES = {
    'off': 0x60, 'yellow': 0x12, 'yellow_blink': 0x22,
    'green': 0x13, 'red': 0x11, 'red_buzzer': 0x14, 'red_blink': 0x21,
}
_ports_lock = threading.Lock()
_ports_cache = []
_ports_cached_at = float('-inf')


class SignalProtocolError(RuntimeError):
    pass


def crc16(data):
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return crc


def command(station, value):
    if isinstance(station, bool) or not isinstance(station, int) or not (1 <= station <= 247 or station == 255):
        raise ValueError('invalid_station')
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0xFFFF:
        raise ValueError('invalid_register_value')
    body = bytes((station, 6, REGISTER >> 8, REGISTER & 255, value >> 8, value & 255))
    return body+crc16(body).to_bytes(2, 'little')


def validate_reply(request, response):
    if len(response) not in (5, 8):
        raise SignalProtocolError('partial_reply' if response else 'no_reply')
    if crc16(response[:-2]) != int.from_bytes(response[-2:], 'little'):
        raise SignalProtocolError('crc_mismatch')
    if response[0] != request[0]:
        raise SignalProtocolError('station_mismatch')
    if response[1] == 0x86 and len(response) == 5:
        raise SignalProtocolError(f'modbus_exception_{response[2]:02x}')
    if response != request:
        raise SignalProtocolError('echo_mismatch')
    return True


def transact(port, request, timeout=.4):
    """A bounded FC06 exchange. Partial reads/writes never imply success."""
    deadline = time.monotonic()+timeout
    port.reset_input_buffer()
    sent = 0
    while sent < len(request):
        if time.monotonic() >= deadline:
            raise SignalProtocolError('write_timeout')
        count = port.write(request[sent:])
        if not isinstance(count, int) or count <= 0 or count > len(request)-sent:
            raise SignalProtocolError('short_write')
        sent += count
    response = bytearray()
    expected = 8
    while len(response) < expected and time.monotonic() < deadline:
        chunk = port.read(expected-len(response))
        if chunk:
            response.extend(chunk)
            if len(response) >= 2 and response[1] == 0x86:
                expected = 5
        else:
            # A real serial read has its own short timeout. This also prevents
            # a disconnected or fake nonblocking reader from busy spinning.
            time.sleep(min(.005, max(0., deadline-time.monotonic())))
    return validate_reply(request, bytes(response))


def ports(refresh=False):
    """Enumerate metadata only; never open or write to a discovered port."""
    global _ports_cache, _ports_cached_at
    with _ports_lock:
        if not refresh and time.monotonic()-_ports_cached_at < 5.:
            return deepcopy(_ports_cache)
        try:
            from serial.tools import list_ports
            values = [dict(device=item.device, description=item.description or '',
                           hwid=item.hwid or '', vid=item.vid, pid=item.pid,
                           serial_number=item.serial_number or '', location=item.location or '')
                      for item in list_ports.comports()]
        except ImportError:
            values = []
        _ports_cache = sorted(values, key=lambda item: item['device'])
        _ports_cached_at = time.monotonic()
        return deepcopy(_ports_cache)


def _identity(item):
    value = {key: item.get(key) for key in ('hwid', 'vid', 'pid', 'serial_number', 'location')}
    for key in ('hwid', 'serial_number', 'location'):
        value[key] = str(value[key] or '')
    if (value['vid'] is None or value['pid'] is None or not value['hwid']
            or not (value['serial_number'] or value['location'])):
        raise ValueError('usb_identity_unavailable')
    return value


def _open_serial(**kwargs):
    try:
        import serial
    except ImportError as exc:
        raise RuntimeError('pyserial_not_installed') from exc
    return serial.Serial(**kwargs)


class SignalLightController:
    def __init__(self, path, *, serial_factory=None, ports_provider=None,
                 transaction_timeout=.4, heartbeat_seconds=2., test_step_seconds=1.5):
        self.path = Path(path)
        self._serial_factory = serial_factory or _open_serial
        self._ports_provider = ports_provider or (lambda: ports(refresh=True))
        self._transaction_timeout = float(transaction_timeout)
        self._heartbeat_seconds = float(heartbeat_seconds)
        self._test_step_seconds = float(test_step_seconds)
        self._condition = threading.Condition(threading.RLock())
        self._configuration_lock = threading.Lock()
        self._config = dict(enabled=False, port=None, station=None, identity=None)
        self._revision = 0
        self._desired = 'off'
        self._target = None
        self._confirmed = None
        self._connected = False
        self._status = 'disabled'
        self._error = None
        self._last_ack_at = None
        self._last_ack_mono = float('-inf')
        self._test = None
        self._test_generation = 0
        self._off_token = 0
        self._off_done = 0
        self._closing = False
        if self.path.exists():
            try:
                saved = json.loads(self.path.read_text(encoding='utf-8'))
                self._config = self._validate_config(saved)
                if self._config['enabled'] and self._config['identity'] is None:
                    raise ValueError('usb_identity_unavailable')
            except Exception as exc:
                # Preserve the user's file for diagnosis; do not open a port.
                self._config = dict(enabled=False, port=None, station=None, identity=None)
                self._error = f'configuration_invalid: {exc}'
                self._status = 'error'
        self._thread = threading.Thread(target=self._run, name='signal-light', daemon=True)
        self._thread.start()

    @staticmethod
    def ports(refresh=False):
        return ports(refresh=refresh)

    @staticmethod
    def _validate_config(value):
        enabled = value.get('enabled', False)
        if not isinstance(enabled, bool):
            raise ValueError('enabled_must_be_boolean')
        port = value.get('port') or None
        if port is not None:
            if not isinstance(port, str) or not re.fullmatch(r'COM[1-9][0-9]*', port, re.IGNORECASE):
                raise ValueError('invalid_port')
            port = port.upper()
        station = value.get('station')
        if station is not None:
            command(station, 0x60)
        if enabled and (port is None or station is None):
            raise ValueError('port_and_station_required')
        identity = value.get('identity')
        if identity is not None:
            identity = _identity(identity)
        return dict(enabled=enabled, port=port, station=station, identity=identity)

    def _find_identity(self, port):
        item = next((row for row in self._ports_provider()
                     if str(row.get('device', '')).upper() == port), None)
        if item is None:
            raise ValueError('port_missing')
        return _identity(item)

    def _save(self, config):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name+'.tmp')
        with temporary.open('w', encoding='utf-8') as handle:
            json.dump(config, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self.path)

    def configure(self, values):
        if not isinstance(values, dict) or set(values)-{'enabled', 'port', 'station'}:
            raise ValueError('invalid_signal_settings')
        with self._configuration_lock:
            with self._condition:
                if self._closing:
                    raise RuntimeError('controller_closed')
                before = deepcopy(self._config)
            proposed = before | values
            if proposed.get('port') and str(proposed['port']).upper() != before['port']:
                proposed['identity'] = None
            config = self._validate_config(proposed)
            if config['enabled']:
                identity = self._find_identity(config['port'])
                if config['identity'] is not None and config['identity'] != identity:
                    raise ValueError('usb_identity_changed')
                config['identity'] = identity
            with self._condition:
                if self._closing:
                    raise RuntimeError('controller_closed')
            self._save(config)
            with self._condition:
                if self._closing:
                    raise RuntimeError('controller_closed')
                self._config = config
                self._revision += 1
                self._test = None
                self._test_generation += 1
                self._confirmed = None
                self._connected = False
                self._error = None
                self._status = 'connecting' if config['enabled'] else 'disabled'
                self._condition.notify_all()
        return self.snapshot()

    def reconnect(self):
        with self._condition:
            if not self._config['enabled']:
                raise ValueError('signal_not_enabled')
        return self.configure({})

    def set_state(self, name):
        if name not in STATE_VALUES:
            raise ValueError('invalid_signal_state')
        with self._condition:
            if self._closing:
                return
            if name != self._desired:
                self._desired = name
                self._condition.notify_all()

    def test(self, pattern=None):
        if pattern is None:
            pattern = ['green', 'yellow', 'red', 'off']
        elif isinstance(pattern, str):
            pattern = [pattern]
        if not isinstance(pattern, (list, tuple)) or not 1 <= len(pattern) <= 8:
            raise ValueError('invalid_signal_test')
        steps = []
        for step in pattern:
            if isinstance(step, str):
                name, duration = step, self._test_step_seconds
            elif isinstance(step, (list, tuple)) and len(step) == 2:
                name, duration = step
            else:
                raise ValueError('invalid_signal_test')
            if (not isinstance(name, str) or name not in STATE_VALUES
                    or isinstance(duration, bool) or not isinstance(duration, (int, float))
                    or not math.isfinite(duration) or not 0 < duration <= 10.):
                raise ValueError('invalid_signal_test')
            steps.append((name, float(duration)))
        if steps[-1][0] != 'off':
            steps.append(('off', self._test_step_seconds))
        if sum(duration for _, duration in steps) > 30.:
            raise ValueError('signal_test_too_long')
        with self._condition:
            if self._closing or not self._connected:
                raise ValueError('signal_not_connected')
            self._test_generation += 1
            self._test = dict(pattern=steps, index=0, until=None, generation=self._test_generation)
            self._condition.notify_all()
        return self.snapshot()

    def cancel_test(self):
        with self._condition:
            if self._test is not None:
                self._test = None
                self._test_generation += 1
                self._off_token += 1
                self._target = 'off'
                self._condition.notify_all()
        return self.snapshot()

    def snapshot(self):
        with self._condition:
            config = deepcopy(self._config)
            if self._off_token != self._off_done:
                target = 'off'
            elif self._test is not None:
                target = self._test['pattern'][self._test['index']][0]
            else:
                target = self._desired
            return dict(config=config, enabled=config['enabled'], port=config['port'], station=config['station'],
                status=self._status, connected=self._connected, desired=self._desired,
                target=target, confirmed=self._confirmed,
                pending=bool(config['enabled'] and (not self._connected or target != self._confirmed)),
                error=self._error, last_ack_at=self._last_ack_at,
                testing=self._test is not None, test_active=self._test is not None,
                test_step=self._test['pattern'][self._test['index']][0] if self._test is not None else None,
                test_index=self._test['index']+1 if self._test is not None else None,
                heartbeat_seconds=self._heartbeat_seconds, confirmation='command_echo')

    def _acknowledge(self, name):
        self._confirmed = name
        self._last_ack_at = datetime.now(timezone.utc).isoformat(timespec='milliseconds')
        self._last_ack_mono = time.monotonic()

    def _exchange(self, device, station, name):
        transact(device, command(station, STATE_VALUES[name]), timeout=self._transaction_timeout)

    def _close_device(self, device, station, *, acknowledge=False):
        if device is None:
            return
        error = None
        try:
            self._exchange(device, station, 'off')
        except Exception as exc:
            error = str(exc)
        finally:
            try:
                device.close()
            except Exception as exc:
                error = error or str(exc)
        with self._condition:
            if acknowledge:
                if error is None:
                    self._acknowledge('off')
                else:
                    self._confirmed = None
                    self._error = f'off_not_confirmed: {error}'
                    self._status = 'error'
            self._connected = False

    def _run(self):
        device = None
        local_revision = -1
        local_station = None
        try:
            while True:
                with self._condition:
                    if self._closing:
                        break
                    config = deepcopy(self._config)
                    revision = self._revision
                    reconfigure = revision != local_revision
                    if not reconfigure and device is None:
                        self._condition.wait()
                        continue
                if reconfigure:
                    self._close_device(device, local_station, acknowledge=not config['enabled'])
                    device = None
                    local_revision = revision
                    local_station = config['station']
                    with self._condition:
                        if self._closing or revision != self._revision:
                            continue
                        if not config['enabled']:
                            if not self._error:
                                self._status = 'disabled'
                            continue
                        self._status = 'connecting'
                    try:
                        if self._find_identity(config['port']) != config['identity']:
                            raise ValueError('usb_identity_changed')
                        device = self._serial_factory(port=config['port'], baudrate=4800, bytesize=8,
                            parity='N', stopbits=1, timeout=.05, write_timeout=.15)
                        self._exchange(device, local_station, 'off')
                    except Exception as exc:
                        if device is not None:
                            try:
                                device.close()
                            except Exception:
                                pass
                        device = None
                        with self._condition:
                            if revision == self._revision:
                                self._confirmed = None
                                self._connected = False
                                self._error = str(exc)
                                self._status = 'error'
                        continue
                    with self._condition:
                        if revision == self._revision and not self._closing:
                            self._connected = True
                            self._status = 'ready'
                            self._error = None
                            self._acknowledge('off')
                            self._off_done = self._off_token
                    continue
                with self._condition:
                    if self._closing or local_revision != self._revision:
                        continue
                    now = time.monotonic()
                    if self._test is not None and self._test['until'] is not None and now >= self._test['until']:
                        self._test['index'] += 1
                        self._test['until'] = None
                        if self._test['index'] >= len(self._test['pattern']):
                            self._test = None
                    forced_off = self._off_token != self._off_done
                    test_token = None
                    if forced_off:
                        target = 'off'
                    elif self._test is not None:
                        target = self._test['pattern'][self._test['index']][0]
                        test_token = (self._test['generation'], self._test['index'])
                    else:
                        target = self._desired
                    self._target = target
                    test_needs_ack = self._test is not None and self._test['until'] is None
                    heartbeat_due = now-self._last_ack_mono >= self._heartbeat_seconds
                    if not forced_off and not test_needs_ack and target == self._confirmed and not heartbeat_due:
                        wait = max(.001, self._heartbeat_seconds-(now-self._last_ack_mono))
                        if self._test is not None and self._test['until'] is not None:
                            wait = min(wait, max(.001, self._test['until']-now))
                        self._condition.wait(wait)
                        continue
                    off_token = self._off_token
                try:
                    self._exchange(device, local_station, target)
                except Exception as exc:
                    with self._condition:
                        if local_revision == self._revision:
                            self._confirmed = None
                            self._connected = False
                            self._error = str(exc)
                            self._status = 'error'
                            self._test = None
                    self._close_device(device, local_station, acknowledge=False)
                    device = None
                    continue
                with self._condition:
                    if local_revision == self._revision:
                        self._acknowledge(target)
                        if forced_off:
                            self._off_done = off_token
                        if (self._test is not None and self._test['until'] is None
                                and test_token == (self._test['generation'], self._test['index'])):
                            self._test['until'] = time.monotonic()+self._test['pattern'][self._test['index']][1]
        finally:
            self._close_device(device, local_station, acknowledge=True)
            with self._condition:
                self._connected = False
                self._test = None
                self._status = 'closed'

    def close(self, timeout=1.5):
        with self._condition:
            self._closing = True
            self._test = None
            self._condition.notify_all()
        self._thread.join(max(0., float(timeout)))
        if self._thread.is_alive():
            with self._condition:
                self._connected = False
                self._confirmed = None
                self._error = 'shutdown_not_confirmed'
                self._status = 'error'
        return self.snapshot()
