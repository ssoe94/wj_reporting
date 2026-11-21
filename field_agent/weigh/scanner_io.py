"""Read-only A/B (+ optional wireless W) scanner capture with observable status.

Workers own their serial handles and never write/reset scanner settings.  The Tk
thread calls ``drain_events`` and persists each ``scan`` event before updating its
UI.  Port-open means only that the OS handle opened; ``verified_scan`` becomes
true only after an actual complete frame is received on that connection.

Lane W is an optional wireless receiver for emergency or packing sweeps. It is
never auto-assigned to A/B, and an absent receiver only reports ``waiting``.
"""

from collections import deque
from datetime import datetime, timezone
import copy
from hashlib import sha256
import json
import threading
import time
from uuid import uuid4

from ..protocol import encode, timestamp
from .no_read import NoReadMatch


SCANNER_USB_IDS = {(0x26F1, 0xD001)}
# Wireless receiver (USB virtual COM + HID keyboard composite), seen 2026-09-18.
WIRELESS_USB_IDS = {(0x0483, 0x0115)}
EXCLUDED_USB_IDS = {(0x1A86, 0x7523)}  # K50L signal tower, not a scanner.
EXCLUDED_USB_VIDS = {0x067B}  # Prolific scale adapter.
_GENERIC_SERIALS = {"", "0", "000000", "NONE", "UNKNOWN", "N/A"}
PRIMARY_LANES = ("A", "B")
WIRELESS_LANE = "W"
LANES = PRIMARY_LANES + (WIRELESS_LANE,)


def _utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _device(value):
    return str(value or "").strip().upper()


def _serial(value):
    value = str(value or "").strip()
    return "" if value.upper() in _GENERIC_SERIALS else value


def port_identity(port):
    result = {}
    for key in ("device", "serial_number", "vid", "pid", "location", "manufacturer", "product"):
        value = getattr(port, key, None)
        if key == "device":
            value = _device(value)
        elif key == "serial_number":
            value = _serial(value)
        if value is not None and value != "":
            result[key] = value
    return result


def _matches(port, identity):
    serial_number = _serial(identity.get("serial_number"))
    if serial_number:
        return (
            _serial(getattr(port, "serial_number", None)) == serial_number
            and all(identity.get(key) is None or identity[key] == getattr(port, key, None)
                    for key in ("vid", "pid"))
        )
    if identity.get("location") and all(identity.get(key) is not None for key in ("vid", "pid")):
        return all(identity[key] == getattr(port, key, None) for key in ("location", "vid", "pid"))
    return False


def _has_identity(identity):
    return bool(_serial(identity.get("serial_number")) or (
        identity.get("location") and all(identity.get(key) is not None for key in ("vid", "pid"))))


def _family(port):
    return getattr(port, "vid", None), getattr(port, "pid", None)


def _lane_compatible(port, lane):
    excluded = SCANNER_USB_IDS if lane == WIRELESS_LANE else WIRELESS_USB_IDS
    return _family(port) not in excluded


def _blocked(port, reserved_ports=()):
    return (
        _device(getattr(port, "device", "")) in {_device(value) for value in reserved_ports}
        or getattr(port, "vid", None) in EXCLUDED_USB_VIDS
        or (getattr(port, "vid", None), getattr(port, "pid", None)) in EXCLUDED_USB_IDS
    )


def _sort_port(port):
    device = _device(getattr(port, "device", ""))
    return (0, int(device[3:])) if device.startswith("COM") and device[3:].isdigit() else (1, device)


def detect_scanner_ports(available_ports, reserved_ports=(), usb_ids=SCANNER_USB_IDS):
    """Identify only the scanner USB model documented in the field handoff."""
    return sorted([
        port for port in available_ports
        if (getattr(port, "vid", None), getattr(port, "pid", None)) in usb_ids
        and not _blocked(port, reserved_ports)
    ], key=_sort_port)


def detect_wireless_ports(available_ports, reserved_ports=()):
    return detect_scanner_ports(available_ports, reserved_ports, WIRELESS_USB_IDS)


def wireless_enabled(config):
    return config.get("wireless_enabled", True) is not False


def resolve_scanner_ports(config, available_ports):
    """Resolve A/B/W without stealing a saved identity or any scale/tower port.

    Explicitly configured non-scanner VID/PID devices are accepted except for the
    known scale/tower adapters. A unique matching serial takes precedence over
    USB location. Auto-detect may recover a moved, serial-less fixed reader only
    when its family has a unique remaining port and a unique waiting lane.
    """
    configured = config.get("ports", {})
    identities = config.get("identities", {})
    reserved = config.get("reserved_ports", ())
    lanes = tuple(lane for lane in (LANES if wireless_enabled(config) else PRIMARY_LANES)
                  if lane not in config.get("unassigned_lanes", ()))
    available = [port for port in available_ports if not _blocked(port, reserved)]
    by_device = {_device(port.device): port for port in available}
    selected, used = {}, set()
    ambiguous = set()

    def claim(lane, port):
        selected[lane] = port
        used.add(port)

    # Resolve serial-number claims before location-only claims. If two lanes
    # claim the same physical identity, neither can be inferred from ordering.
    for by_serial in (True, False):
        claims = {
            lane: [_device(port.device) for port in available
                   if _matches(port, identities[lane]) and _lane_compatible(port, lane)
                   and _device(port.device) not in used and _device(port.device) not in ambiguous]
            for lane in lanes if lane not in selected and identities.get(lane)
            and bool(_serial(identities[lane].get("serial_number"))) == by_serial
        }
        for lane, matches in claims.items():
            if len(matches) != 1:
                ambiguous.update(matches)
            elif any(matches[0] in other for key, other in claims.items() if key != lane):
                ambiguous.add(matches[0])
            else:
                claim(lane, matches[0])
    for lane in lanes:
        if lane in selected or _has_identity(identities.get(lane, {}) or {}):
            continue
        desired = _device(configured.get(lane))
        if desired in by_device and desired not in used and desired not in ambiguous and _lane_compatible(by_device[desired], lane):
            if lane in PRIMARY_LANES and desired == _device(configured.get(WIRELESS_LANE)) and WIRELESS_LANE in lanes:
                continue
            if lane in config.get("locked_lanes", ()) and _family(by_device[desired]) != (
                identities[lane].get("vid"), identities[lane].get("pid"),
            ):
                continue
            claim(lane, desired)
    if config.get("auto_detect", False):
        if (WIRELESS_LANE in lanes and WIRELESS_LANE not in selected
                and WIRELESS_LANE not in config.get("locked_lanes", ())):
            receivers = [port for port in detect_wireless_ports(available, reserved)
                         if _device(port.device) not in used and _device(port.device) not in ambiguous]
            # A present manually chosen W port has already won above.
            if len(receivers) == 1:
                claim(WIRELESS_LANE, _device(receivers[0].device))
        candidates = detect_scanner_ports(available, reserved)
        moved = {}
        for lane in PRIMARY_LANES:
            if lane not in lanes or lane in selected:
                continue
            identity = identities.get(lane, {}) or {}
            family = identity.get("vid"), identity.get("pid")
            if _serial(identity.get("serial_number")) or not identity.get("location") or family not in SCANNER_USB_IDS:
                continue
            moved[lane] = [_device(port.device) for port in candidates
                           if _family(port) == family and _device(port.device) not in used
                           and _device(port.device) not in ambiguous]
        for lane, matches in moved.items():
            if len(matches) == 1 and not any(matches[0] in ports for key, ports in moved.items() if key != lane):
                claim(lane, matches[0])
            else:
                ambiguous.update(matches)
        remaining = [_device(port.device) for port in candidates
                     if _device(port.device) not in used and _device(port.device) not in ambiguous]
        empty_lanes = [lane for lane in PRIMARY_LANES if lane in lanes and lane not in selected
                       and not _has_identity(identities.get(lane, {}) or {})
                       and not _device(configured.get(lane))]
        # Two identical new scanners do not reveal their physical A/B roles.
        # One uniquely remaining scanner may fill A (or the other open role).
        if len(remaining) == 1 and empty_lanes:
            claim(empty_lanes[0], remaining[0])
    return {lane: selected.get(lane, "") for lane in LANES}


class FrameDecoder:
    """Bounded CR/LF framing; idle completion supports scanners without suffixes."""

    def __init__(self, max_frame_bytes=256, idle_seconds=0.4):
        self.max_frame_bytes = max(21, min(int(max_frame_bytes), 4096))
        self.idle_seconds = max(0.1, float(idle_seconds))
        self.buffer = bytearray()
        self.overflow = False
        self.last_byte_at = None
        self.frame_byte_count = 0

    def _finish(self, framing):
        raw = bytes(self.buffer)
        overflow = self.overflow
        evidence = {"raw_hex": raw.hex(), "frame_byte_count": self.frame_byte_count,
                    "raw_truncated": self.frame_byte_count > len(raw)}
        self.buffer.clear()
        self.overflow = False
        self.last_byte_at = None
        self.frame_byte_count = 0
        if overflow:
            return {"type": "frame_error", "reason": "frame_too_long", **evidence, "framing": framing}
        raw = raw.strip(b"\x00\r\n \t")
        if not raw:
            return None
        if raw.startswith(b"#"):
            raw = raw[1:]
        try:
            barcode = raw.decode("ascii")
        except UnicodeDecodeError:
            return {"type": "frame_error", "reason": "non_ascii", **evidence, "framing": framing}
        if not barcode or any(ord(char) < 32 or ord(char) > 126 for char in barcode):
            return {"type": "frame_error", "reason": "invalid_control", **evidence, "framing": framing}
        return {"type": "scan", "barcode": barcode, **evidence, "framing": framing}

    def feed(self, raw, now=None):
        now = time.monotonic() if now is None else now
        events = []
        # Expire an older fragment before joining a new, separate USB receive.
        events.extend(self.expire(now))
        for byte in raw:
            if byte in (10, 13):
                result = self._finish("delimiter")
                if result:
                    events.append(result)
            else:
                self.last_byte_at = now
                self.frame_byte_count += 1
                if len(self.buffer) < self.max_frame_bytes:
                    self.buffer.append(byte)
                else:
                    self.overflow = True
        return events

    def expire(self, now=None):
        now = time.monotonic() if now is None else now
        if self.last_byte_at is None or now - self.last_byte_at < self.idle_seconds:
            return []
        result = self._finish("idle_timeout")
        return [result] if result else []

    def disconnect(self):
        """Never concatenate an incomplete frame across two connections."""
        if self.last_byte_at is None:
            return []
        raw = bytes(self.buffer)
        byte_count = self.frame_byte_count
        self.buffer.clear()
        self.overflow = False
        self.last_byte_at = None
        self.frame_byte_count = 0
        return [{"type": "frame_error", "reason": "incomplete_disconnect", "raw_hex": raw.hex(),
                 "frame_byte_count": byte_count, "raw_truncated": byte_count > len(raw), "framing": "disconnect"}]


class ScannerService:
    """One reader thread per lane; GUI notifications are drained by the GUI thread.

    Config: ports/identities dictionaries keyed A/B/W, enabled (default True),
    wireless_enabled (default True), auto_detect (default False),
    reserved_ports, retry_seconds, idle_seconds, max_frame_bytes, no_read_patterns.
    Explicit lane binding is enabled only with a supplied local ledger.
    """

    def __init__(self, config=None, serial_factory=None, port_provider=None):
        NoReadMatch((config or {}).get("no_read_patterns"))
        self._config = copy.deepcopy(config or {})
        self._serial_factory = serial_factory
        self._port_provider = port_provider
        self._lock = threading.RLock()
        self._events = deque()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._threads = []
        self._revision = 0
        self._claims = {}
        self._available = []
        self._inventory_at = 0.0
        self._bindings = {}
        self._binding_revision = uuid4().hex
        self._ledger = None
        self._mode = None
        self._snapshots = {lane: {
            "lane": lane, "state": "stopped", "port": "", "port_open": False,
            "verified_scan": False, "bytes_received": 0, "frames_received": 0,
            "scan_count": 0, "error_count": 0, "last_receive_at": None,
            "last_scan_at": None, "last_barcode": "", "message": "", "identity": {},
            "first_byte_received": False,
        } for lane in LANES}

    def _ports(self):
        if self._port_provider is not None:
            return list(self._port_provider())
        from serial.tools import list_ports
        return list(list_ports.comports())

    def detected_ports(self):
        """Known A/B scanner and wireless receiver ports, never scale/tower ports."""
        with self._lock:
            config = copy.deepcopy(self._config)
        ports = self._ports()
        reserved = config.get("reserved_ports", ())
        return ([dict(port_identity(port), kind="scanner") for port in detect_scanner_ports(ports, reserved)]
                + [dict(port_identity(port), kind="wireless") for port in detect_wireless_ports(ports, reserved)])

    def configure(self, config):
        NoReadMatch((config or {}).get("no_read_patterns"))
        with self._lock:
            self._config = copy.deepcopy(config)
            self._revision += 1
            self._binding_revision = uuid4().hex
        self._wake.set()

    def _effective_config(self, bindings=None):
        config = copy.deepcopy(self._config)
        config["ports"] = dict(config.get("ports", {}))
        config["identities"] = dict(config.get("identities", {}))
        config["unassigned_lanes"] = []
        config["locked_lanes"] = []
        for lane, binding in (self._bindings if bindings is None else bindings).items():
            if binding is None:
                config["unassigned_lanes"].append(lane)
            else:
                config["ports"][lane] = binding["device"]
                config["identities"][lane] = binding
                config["locked_lanes"].append(lane)
        return config

    def enable_reassignment(self, ledger, *, mode):
        """Load operator bindings without changing the captured station config."""
        with self._lock:
            if self._threads:
                raise RuntimeError("Enable scanner reassignment before starting readers")
            with ledger.transaction() as conn:
                conn.execute("""CREATE TABLE IF NOT EXISTS weigh_scanner_bindings (
                    lane TEXT PRIMARY KEY CHECK(lane IN ('A','B','W')),
                    binding TEXT NOT NULL
                )""")
                bindings = {row["lane"]: json.loads(row["binding"])
                            for row in conn.execute("SELECT lane,binding FROM weigh_scanner_bindings")}
            self._ledger, self._mode, self._bindings = ledger, mode, bindings

    @staticmethod
    def _choice(port):
        identity = port_identity(port)
        return sha256(encode(identity)).hexdigest()

    def _known_ports(self, lane, available):
        config = self._effective_config()
        usb_ids = WIRELESS_USB_IDS if lane == WIRELESS_LANE else SCANNER_USB_IDS
        return detect_scanner_ports(available, config.get("reserved_ports", ()), usb_ids)

    def lane_status(self):
        """Small local UI projection. USB identities and raw reads stay private."""
        with self._lock:
            lanes = {}
            config = self._effective_config()
            for lane in LANES:
                item = self._snapshots[lane]
                visible = {field: item[field] for field in (
                    "state", "port", "port_open", "last_receive_at", "first_byte_received", "verified_scan",
                )}
                visible["reason"] = item["message"] if item["state"] == "waiting" else ""
                visible["assignment"] = ("default" if lane not in self._bindings else
                                         "unassigned" if self._bindings[lane] is None else "manual")
                visible["configured_port"] = _device(config["ports"].get(lane))
                visible["enabled"] = bool(config.get("enabled", True)) and (
                    lane != WIRELESS_LANE or wireless_enabled(config))
                visible["choices"] = [
                    {"id": self._choice(port), "port": _device(port.device)}
                    for port in self._known_ports(lane, self._available)[:16]
                ] if self._ledger is not None else []
                lanes[lane] = visible
            return {"lanes": lanes, "revision": self._binding_revision, "reassignable": self._ledger is not None}

    def reassign(self, lane, choice, revision):
        """Save the selected hardware and audit row in one local transaction."""
        if lane not in LANES or not isinstance(choice, str) or not isinstance(revision, str):
            raise ValueError("Invalid scanner binding")
        try:
            available = self._ports()
        except OSError as exc:
            raise ValueError("Scanner inventory unavailable") from exc
        with self._lock:
            if self._ledger is None or revision != self._binding_revision:
                raise ValueError("Scanner binding changed")
            if lane == WIRELESS_LANE and not wireless_enabled(self._config):
                raise ValueError("Wireless scanner is disabled")
            before = resolve_scanner_ports(self._effective_config(), available)
            bindings = dict(self._bindings)
            if choice == "default":
                bindings.pop(lane, None)
            elif choice == "unassigned":
                bindings[lane] = None
            else:
                candidates = [port for port in self._known_ports(lane, available) if self._choice(port) == choice]
                if len(candidates) != 1:
                    raise ValueError("Scanner no longer available")
                identity = port_identity(candidates[0])
                if any(port == identity["device"] and owner != lane for owner, port in before.items()):
                    raise ValueError("Scanner assigned to another lane")
                bindings[lane] = identity

            changed = self._effective_config(bindings)
            after = resolve_scanner_ports(changed, available)
            if choice not in ("default", "unassigned") and after[lane] != bindings[lane]["device"]:
                raise ValueError("Scanner cannot be assigned uniquely")
            if any(owner != lane and port and after[owner] != port for owner, port in before.items()):
                raise ValueError("Binding would change another assigned lane")
            if bindings == self._bindings:
                return None
            with self._ledger.transaction() as conn:
                if lane in bindings:
                    conn.execute("""INSERT INTO weigh_scanner_bindings(lane,binding) VALUES (?,?)
                                 ON CONFLICT(lane) DO UPDATE SET binding=excluded.binding""",
                                 (lane, encode(bindings[lane]).decode("utf-8")))
                else:
                    conn.execute("DELETE FROM weigh_scanner_bindings WHERE lane = ?", (lane,))
                self._ledger.append(conn, {
                    "app": "weigh_label", "type": "operator.action", "mode": self._mode, "result": "info",
                    "reason": "weigh_scanner_lane_reassigned", "device": lane, "occurred_at": timestamp(),
                    "detail": {"action": "scanner_lane", "old_port": before[lane], "new_port": after[lane],
                               "selection": choice if choice in ("default", "unassigned") else "manual"},
                })
            self._bindings = bindings
            self._binding_revision = uuid4().hex
            self._available = available
            self._revision += 1
            self._snapshots[lane]["last_receive_at"] = None
            self._snapshots[lane]["first_byte_received"] = False
            self._wake.set()
        return None

    def start(self):
        with self._lock:
            if any(thread.is_alive() for thread in self._threads):
                return
            self._stop.clear()
            self._threads = [threading.Thread(target=self._run, args=(lane,), name="Scanner-" + lane, daemon=True) for lane in LANES]
            for thread in self._threads:
                thread.start()

    def stop(self, timeout=2.0):
        self._stop.set()
        self._wake.set()
        deadline = time.monotonic() + max(0.0, timeout)
        for thread in self._threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        return not any(thread.is_alive() for thread in self._threads)

    def snapshots(self):
        with self._lock:
            return copy.deepcopy(self._snapshots)

    def drain_events(self, limit=200):
        with self._lock:
            events = []
            for _ in range(max(0, int(limit))):
                if not self._events:
                    break
                events.append(self._events.popleft())
            return events

    def _state(self, lane, state, port="", message="", identity=None):
        with self._lock:
            snapshot = self._snapshots[lane]
            previous = (snapshot["state"], snapshot["port"], snapshot["message"])
            snapshot.update(state=state, port=port, message=message, port_open=(state == "open"))
            if state != "open" or snapshot["port"] != previous[1]:
                snapshot["verified_scan"] = False
                snapshot["first_byte_received"] = False
            if identity is not None:
                snapshot["identity"] = identity
            if previous != (state, port, message):
                self._events.append({"type": "state", **copy.deepcopy(snapshot)})

    def _receive(self, lane, port, events):
        for event in events:
            with self._lock:
                snapshot = self._snapshots[lane]
                snapshot["frames_received"] += 1
                received_at = _utc_now()
                if event["type"] == "scan":
                    snapshot["scan_count"] += 1
                    snapshot["verified_scan"] = True
                    snapshot["last_scan_at"] = received_at
                    snapshot["last_barcode"] = event["barcode"]
                elif event["type"] != "no_read":
                    snapshot["error_count"] += 1
                self._events.append({**event, "lane": lane, "port": port, "received_at": received_at,
                                     "bytes_received": snapshot["bytes_received"], "frames_received": snapshot["frames_received"]})

    def _current(self, revision):
        with self._lock:
            return not self._stop.is_set() and self._revision == revision

    def _wait(self, seconds):
        self._wake.wait(seconds)
        self._wake.clear()

    def _observed_ports(self):
        available = self._ports()
        with self._lock:
            self._available = available
            self._inventory_at = time.monotonic()
        return available

    def _refresh_inventory(self, lane):
        with self._lock:
            due = lane == "A" and self._ledger is not None and time.monotonic() - self._inventory_at >= 5
        if due:
            try:
                self._observed_ports()
            except OSError:
                pass

    def _observe_frames(self, lane, port, events, pattern):
        for event in events:
            if event["type"] == "scan" and pattern.matches(event["barcode"]):
                event["type"] = "no_read"
                del event["barcode"]
                del event["raw_hex"]
        self._receive(lane, port, events)

    def _run(self, lane):
        while not self._stop.is_set():
            with self._lock:
                config, revision = self._effective_config(), self._revision
            retry_seconds = max(0.1, float(config.get("retry_seconds", 2.0)))
            connection, port, decoder = None, "", None
            try:
                if (not config.get("enabled", True) or lane in config["unassigned_lanes"]
                        or (lane == WIRELESS_LANE and not wireless_enabled(config))):
                    self._state(lane, "paused")
                    self._refresh_inventory(lane)
                    self._wait(0.25)
                    continue
                available = self._observed_ports()
                resolved = resolve_scanner_ports(config, available)
                port = resolved[lane]
                if not port:
                    ambiguous = (lane in PRIMARY_LANES and config.get("auto_detect", False)
                                 and len(detect_scanner_ports(available, config.get("reserved_ports", ()))) > 1
                                 and not any(resolved[item] for item in PRIMARY_LANES))
                    self._state(lane, "waiting", message="lane_selection_required" if ambiguous else "scanner_not_found")
                    self._wait(retry_seconds)
                    continue
                with self._lock:
                    if port in self._claims and self._claims[port] != lane:
                        port = ""
                    elif self._revision == revision:
                        self._claims[port] = lane
                    else:
                        continue
                if not port:
                    self._state(lane, "waiting", message="port_in_use")
                    self._wait(retry_seconds)
                    continue
                self._state(lane, "connecting", port)
                factory = self._serial_factory
                if factory is None:
                    import serial
                    factory = serial.Serial
                # Short blocking read only. Do not use in_waiting, flush,
                # reset_input_buffer, USB reset, or configuration commands.
                connection = factory(port=port, baudrate=9600, bytesize=8, parity="N", stopbits=1, timeout=0.1)
                if not self._current(revision):
                    continue
                identity = port_identity(next(item for item in available if _device(item.device) == port))
                self._state(lane, "open", port, identity=identity)
                decoder = FrameDecoder(config.get("max_frame_bytes", 256), config.get("idle_seconds", 0.4))
                pattern = NoReadMatch(config.get("no_read_patterns"))
                while self._current(revision):
                    self._refresh_inventory(lane)
                    raw = connection.read(256)
                    if raw:
                        with self._lock:
                            snapshot = self._snapshots[lane]
                            snapshot["bytes_received"] += len(raw)
                            snapshot["last_receive_at"] = _utc_now()
                            snapshot["first_byte_received"] = True
                        self._observe_frames(lane, port, decoder.feed(raw), pattern)
                    else:
                        self._observe_frames(lane, port, decoder.expire(), pattern)
            except Exception as exc:
                if self._current(revision):
                    self._state(lane, "retrying", port, "{}: {}".format(type(exc).__name__, exc))
            finally:
                if decoder:
                    self._receive(lane, port, decoder.disconnect())
                if connection is not None:
                    try:
                        connection.close()
                    except Exception:
                        pass
                with self._lock:
                    if port and self._claims.get(port) == lane:
                        self._claims.pop(port, None)
                    self._snapshots[lane]["port_open"] = False
                    self._snapshots[lane]["verified_scan"] = False
                    self._snapshots[lane]["first_byte_received"] = False
            if self._current(revision):
                self._wait(retry_seconds)
        self._state(lane, "stopped")
