"""Resilient serial-scanner worker and COM-device matching helpers."""

import threading
import serial
from field_agent.protocol import timestamp


_GENERIC_SERIAL_NUMBERS = {"", "0", "000000", "NONE", "UNKNOWN", "N/A"}
SUPPORTED_SCANNER_USB_IDS = {(0x26F1, 0xD001)}


def _usable_serial_number(value):
    text = str(value or "").strip()
    return text if text.upper() not in _GENERIC_SERIAL_NUMBERS else ""


def port_identity(port_info):
    """Return stable USB/serial attributes that can survive a COM-number change."""
    if port_info is None:
        return {}
    identity = {}
    for key in ("device", "serial_number", "vid", "pid", "location", "manufacturer", "product"):
        value = getattr(port_info, key, None)
        if key == "device" and value:
            value = str(value).upper()
        if key == "serial_number":
            value = _usable_serial_number(value)
        if value not in (None, ""):
            identity[key] = value
    return identity


def _identity_matches(port_info, identity):
    identity = identity or {}
    serial_number = _usable_serial_number(identity.get("serial_number"))
    if serial_number:
        return _usable_serial_number(getattr(port_info, "serial_number", None)) == serial_number

    # USB location plus VID/PID is sufficiently specific for scanners without
    # a real serial number.  VID/PID alone is not unique when two identical
    # scanners are attached.
    location = identity.get("location")
    if (
        identity.get("device")
        and location not in (None, "")
        and identity.get("vid") is not None
        and identity.get("pid") is not None
    ):
        return (
            getattr(port_info, "location", None) == location
            and getattr(port_info, "vid", None) == identity.get("vid")
            and getattr(port_info, "pid", None) == identity.get("pid")
        )
    return False


def find_matching_port(configured_port, identity, available_ports):
    """Resolve a saved scanner without redirecting two generic devices together."""
    configured = str(configured_port or "").strip().upper()
    ports = list(available_ports or [])
    configured_item = next(
        (item for item in ports if str(getattr(item, "device", "")).upper() == configured),
        None,
    )
    matches = [item for item in ports if _identity_matches(item, identity)]
    if configured_item is not None and (not matches or _identity_matches(configured_item, identity)):
        return configured
    if len(matches) == 1:
        return str(matches[0].device).upper()
    if configured_item is not None:
        return configured
    return configured


def _port_sort_key(port_info):
    device = str(getattr(port_info, "device", "")).upper()
    if device.startswith("COM") and device[3:].isdigit():
        return (0, int(device[3:]))
    return (1, device)


def detect_scanner_ports(available_ports, known_usb_ids=None):
    """Return COM devices matching the scanner model currently used on site."""
    supported = set(SUPPORTED_SCANNER_USB_IDS)
    for item in known_usb_ids or ():
        try:
            supported.add((int(item[0]), int(item[1])))
        except (TypeError, ValueError, IndexError):
            continue
    candidates = [
        item for item in (available_ports or [])
        if (getattr(item, "vid", None), getattr(item, "pid", None)) in supported
    ]
    return sorted(candidates, key=_port_sort_key)


def auto_assign_scanner_ports(configured_ports, identities, candidates):
    """Return only observed assignments. Never sort indistinguishable A/B candidates into roles."""
    by_device = {str(item.device).upper(): item for item in (candidates or ()) if getattr(item, "device", None)}
    configured_ports = configured_ports or {}
    identities = identities or {}
    lanes = ("A", "B")
    saved = {lane: identities.get(lane) or {} for lane in lanes}
    serials = {lane: _usable_serial_number(saved[lane].get("serial_number")) for lane in lanes}
    assigned = {}

    def compatible(lane, item):
        model = (saved[lane].get("vid"), saved[lane].get("pid"))
        if None not in model and model != (getattr(item, "vid", None), getattr(item, "pid", None)):
            return False
        serial_number = _usable_serial_number(getattr(item, "serial_number", None))
        return not serial_number or all(other == lane or value != serial_number for other, value in serials.items())

    def unique_claims(match):
        proposed = {}
        for lane in lanes:
            if lane in assigned:
                continue
            ports = [
                port for port, item in by_device.items()
                if port not in assigned.values() and compatible(lane, item) and match(lane, port, item)
            ]
            if len(ports) == 1:
                proposed[lane] = ports[0]
        if len(proposed) == len(set(proposed.values())):
            assigned.update(proposed)

    unique_claims(lambda lane, _port, item: serials[lane] and _identity_matches(item, saved[lane]))
    unique_claims(lambda lane, _port, item: not serials[lane] and _identity_matches(item, saved[lane]))
    unique_claims(lambda lane, port, _item: not serials[lane]
                  and port == str(configured_ports.get(lane) or "").strip().upper())
    if len(assigned) == 1:
        unique_claims(lambda lane, _port, _item: not serials[lane])
    return assigned


def conflicting_configured_lanes(configured, identities, candidates, assigned):
    """Keep a saved COM from opening a reader already identified as another device."""
    visible = {str(item.device).upper(): item for item in candidates}
    owners = {port: lane for lane, port in assigned.items()}
    conflicts = set()
    for lane, port in configured.items():
        if port not in visible:
            continue
        identity = identities.get(lane) or {}
        serial_number = _usable_serial_number(identity.get("serial_number"))
        seen_serial = _usable_serial_number(getattr(visible[port], "serial_number", None))
        if owners.get(port, lane) != lane or (serial_number and seen_serial != serial_number):
            conflicts.add(lane)
    return conflicts


class ScannerWorker(threading.Thread):
    """Keep a scanner connected, retry failures, and accept live port changes."""

    def __init__(
        self,
        scanner_name,
        port,
        scan_callback,
        state_callback=None,
        retry_seconds=2.0,
        port_resolver=None,
        serial_factory=None,
        enabled=True,
        frame_callback=None,
    ):
        super().__init__(daemon=True, name="Scanner-{}".format(scanner_name))
        self.scanner_name = scanner_name
        self.scan_callback = scan_callback
        self.state_callback = state_callback
        self.retry_seconds = max(float(retry_seconds), 0.1)
        self.port_resolver = port_resolver
        self.serial_factory = serial_factory or serial.Serial
        self.frame_callback = frame_callback

        self._configured_port = str(port or "").strip().upper()
        self._active_port = ""
        self._serial = None
        self._serial_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._enabled = bool(enabled)
        self._revision = 0
        self._last_state = None
        self._released_event = threading.Event()
        self._released_event.set()

    @property
    def port(self):
        with self._state_lock:
            return self._configured_port

    @property
    def serial(self):
        with self._serial_lock:
            return self._serial

    @property
    def active_port(self):
        with self._serial_lock:
            return self._active_port

    def _emit_state(self, state, port="", message=""):
        signature = (state, port, message)
        if signature == self._last_state:
            return
        self._last_state = signature
        if self.state_callback:
            self.state_callback(self.scanner_name, state, port, message)

    def _close_serial(self):
        """Close the handle from the worker thread that owns it."""
        with self._serial_lock:
            connection = self._serial
            self._serial = None
        if connection:
            try:
                connection.close()
            except Exception:
                pass

    def _wait(self, seconds=None):
        self._wake_event.wait(self.retry_seconds if seconds is None else seconds)
        self._wake_event.clear()

    def _connection_request(self):
        """Resolve the COM device once per connection attempt, not per read."""
        with self._state_lock:
            configured = self._configured_port
            enabled = self._enabled
            revision = self._revision
        if not enabled:
            return "", False, revision
        if self.port_resolver:
            try:
                resolved = str(self.port_resolver(self.scanner_name, configured) or configured).upper()
                return resolved, True, revision
            except Exception:
                return configured, True, revision
        return configured, True, revision

    def _connection_is_current(self, revision):
        with self._state_lock:
            return self._enabled and self._revision == revision

    def run(self):
        while not self._stop_event.is_set():
            port, enabled, revision = self._connection_request()
            if not enabled:
                self._emit_state("paused", self.port, "")
                self._wait(60.0)
                continue
            if not port:
                self._emit_state("waiting", "", "COM port is not configured")
                self._wait()
                continue

            try:
                self._emit_state("connecting", port, "")
                # A short blocking read is substantially safer for low-cost USB
                # CDC drivers than polling in_waiting/ClearCommError 50 times a
                # second. It also lets the owner thread close its own handle.
                self._released_event.clear()
                connection = self.serial_factory(port, 9600, timeout=0.25)
                if self._stop_event.is_set() or not self._connection_is_current(revision):
                    try:
                        connection.close()
                    except Exception:
                        pass
                    continue
                with self._serial_lock:
                    self._serial = connection
                    self._active_port = port
                self._emit_state("connected", port, "")

                while not self._stop_event.is_set() and self._connection_is_current(revision):
                    raw = connection.readline()
                    if not self._connection_is_current(revision):
                        break
                    if not raw:
                        continue
                    malformed = False
                    try:
                        text = raw.decode("utf-8")
                    except UnicodeDecodeError:
                        # Preserve the previous production input handling while recording malformed bytes.
                        malformed = True
                        text = raw.decode("utf-8", errors="ignore")
                    line = text.strip("\x00\r\n \t")
                    if line.startswith("#"):
                        line = line[1:]
                    if self.frame_callback:
                        self.frame_callback(self.scanner_name, port, timestamp(), len(raw),
                                            malformed or not line)
                    if line:
                        self.scan_callback(self.scanner_name, line)
            except Exception as exc:
                if not self._stop_event.is_set() and self._connection_is_current(revision):
                    self._emit_state(
                        "retrying", port,
                        "{}: {}".format(type(exc).__name__, exc),
                    )
            finally:
                self._close_serial()
                with self._serial_lock:
                    self._active_port = ""
                    self._released_event.set()

            if not self._stop_event.is_set():
                if self._connection_is_current(revision):
                    self._wait()

        self._emit_state("stopped", self.port, "")

    def update_port(self, port):
        with self._state_lock:
            self._configured_port = str(port or "").strip().upper()
            self._enabled = True
            self._revision += 1
        self._last_state = None
        self._wake_event.set()

    def pause(self):
        with self._state_lock:
            self._enabled = False
            self._revision += 1
        self._wake_event.set()

    def wait_until_released(self, timeout=2.0):
        return self._released_event.wait(timeout)

    def interrupt_read(self):
        """Cancel a stuck Windows read without closing another thread's handle."""
        with self._serial_lock:
            connection = self._serial
        cancel_read = getattr(connection, "cancel_read", None) if connection else None
        if not cancel_read:
            return False
        try:
            cancel_read()
            return True
        except Exception:
            return False

    def resume(self):
        with self._state_lock:
            self._enabled = True
            self._revision += 1
        self._last_state = None
        self._wake_event.set()

    def stop(self):
        self._stop_event.set()
        with self._state_lock:
            self._revision += 1
        self._wake_event.set()
