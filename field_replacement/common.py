"""Shared local activation, diagnostics and v1 background delivery."""

from contextlib import contextmanager, suppress
import ctypes
from ctypes import wintypes
import hashlib
import os
from pathlib import Path
import threading

from field_agent.config import CONFIG, configure, load_connection, station_lock
from field_agent.ledger import Ledger
from field_agent.protocol import STATION_ID, encode, timestamp
from field_agent.resources import Resources
from field_agent.transport import Transport
from field_agent.uploader import Uploader
from field_pilot.diagnostics import Diagnostics, LoggedTransport, bounded_json

from . import VERSION

LEGACY_NAMES = {
    "barcode": ("BarcodeManager.exe",),
    "weigh_label": ("Weight Label Station.exe", "WeightLabelStation.exe", "Weight_Label_Station.exe"),
}


def read_settings(data, app=None):
    data = Path(data).resolve()
    settings = bounded_json(data.parent / "replacement.json", 8192)
    if (set(settings) != {"app", "station_id", "language", "legacy_root"}
            or settings["app"] not in LEGACY_NAMES or (app is not None and app != settings["app"])
            or settings["language"] not in {"ko", "zh"}
            or not isinstance(settings["station_id"], str) or not STATION_ID.fullmatch(settings["station_id"])
            or not isinstance(settings["legacy_root"], str)):
        raise ValueError("Invalid replacement installation identity")
    legacy = Path(settings["legacy_root"])
    if (not legacy.is_absolute() or settings["legacy_root"].startswith(("\\\\", "//"))
            or legacy.resolve().is_relative_to(data.parent) or not legacy.is_dir()):
        raise ValueError("Use an existing separate local legacy installation")
    return settings


def check_legacy_stopped(app):
    if os.name != "nt":
        raise ValueError("Live device activation requires Windows")
    if windows_process_names().intersection(name.casefold() for name in LEGACY_NAMES[app]):
        raise ValueError("Legacy device owner is running")


def windows_process_names():
    """Toolhelp snapshot avoids launching PowerShell during periodic checks."""
    class ProcessEntry(ctypes.Structure):
        _fields_ = [
            ("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
            ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
            ("parent", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD),
            ("exe", wintypes.WCHAR * 260),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    first, later = kernel.Process32FirstW, kernel.Process32NextW
    for read in (first, later):
        read.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessEntry))
        read.restype = wintypes.BOOL
    handle = kernel.CreateToolhelp32Snapshot(2, 0)
    if handle == ctypes.c_void_p(-1).value or handle is None:
        raise ctypes.WinError(ctypes.get_last_error())
    names = set()
    entry = ProcessEntry()
    entry.size = ctypes.sizeof(entry)
    try:
        if not first(handle, ctypes.byref(entry)):
            raise ctypes.WinError(ctypes.get_last_error())
        while True:
            names.add(entry.exe.casefold())
            if not later(handle, ctypes.byref(entry)):
                if ctypes.get_last_error() != 18:  # ERROR_NO_MORE_FILES
                    raise ctypes.WinError(ctypes.get_last_error())
                return names
    finally:
        kernel.CloseHandle(handle)


def read_activation(data, settings):
    data = Path(data).resolve()
    active = bounded_json(data.parent / "activation.json", 8192)
    if (set(active) != {"app", "station_id", "legacy_root", "activation_id"}
            or any(active[key] != settings[key] for key in ("app", "station_id", "legacy_root"))
            or not isinstance(active["activation_id"], str)
            or len(active["activation_id"]) != 32
            or any(ch not in "0123456789abcdef" for ch in active["activation_id"])
            or (data / "stop.request").exists()):
        raise ValueError("Complete the local cutover before running this app")
    return active


class Runtime:
    def __init__(self, data, settings, activation, *, transport_factory=Transport):
        self.data = Path(data)
        self.settings = settings
        self.activation = activation
        self.mode = "unknown"
        self.state = "unknown"
        self.devices = {}
        self._device_lock = threading.Lock()
        self.issuer_heartbeat = None
        self.last_work_at = None
        self.stop = threading.Event()
        self.log = Diagnostics(self.data / "logs")
        self.ledger = Ledger(self.data / "field-events.sqlite3", settings["station_id"])
        self.resources = Resources(self.ledger.path, every=30)
        self.config_hash = hashlib.sha256(encode(settings)).hexdigest()
        transport = None
        try:
            if (self.data / CONFIG).is_file():
                connection = load_connection(self.data)
                if connection.station_id != settings["station_id"]:
                    raise ValueError("Station association differs")
                transport = LoggedTransport(transport_factory(connection.server, connection.token), self.log)
        except (ValueError, OSError, KeyError) as exc:
            self.log.fault("network", "connection_invalid", exc)
        self.uploader = Uploader(self.ledger, transport, self.heartbeat,
                                 idle_interval=5 if settings["app"] == "weigh_label" else 1)
        self.sender = None
        self.guard = None

    def heartbeat(self):
        with self._device_lock:
            devices = list(self.devices.values())
        resources = self.resources.snapshot()
        report = {
            "agent_version": VERSION,
            "apps": [{"app": self.settings["app"], "version": VERSION, "mode": self.mode,
                      "state": self.state, "last_work_at": self.last_work_at}],
            "devices": devices, "resources": resources,
            "storage_pressure": (resources["disk_free_bytes"] is not None
                                 and resources["disk_free_bytes"] < 1024**3),
            "coverage": "partial",
        }
        if self.issuer_heartbeat is not None:
            policy = self.issuer_heartbeat()
            if policy is not None:
                report["issuer_policy"] = policy
        return report

    def set_device(self, name, state, last_input_at=None):
        if not 1 <= len(name) <= 64 or state not in {"connected", "disconnected", "fault", "unknown"}:
            raise ValueError("Invalid heartbeat device state")
        with self._device_lock:
            old = self.devices.get(name)
            if last_input_at is None and old:
                last_input_at = old["last_input_at"]
            self.devices[name] = {"app": self.settings["app"], "device": name, "state": state,
                                  "last_input_at": last_input_at}
        if old is None or old["state"] != state:
            self.uploader.wake(state_changed=True)

    def last_work(self, at):
        self.last_work_at = at
        self.state = "running"

    def emit(self, event):
        app = self.settings["app"]
        payload = {"app": app, "mode": self.mode, "app_version": VERSION, "agent_version": VERSION,
                   "config_version": self.config_hash, "occurred_at": timestamp(), **event}
        if payload["app"] != app:
            raise ValueError("Event belongs to a different app")
        try:
            with self.ledger.transaction() as connection:
                seq = self.ledger.append(connection, payload)
        except Exception as exc:
            # Business data committed before this optional emission stays committed.
            self.log.fault("program", "event_append_failed", exc)
            return None
        self.uploader.wake()
        return seq

    def _watch(self):
        while not self.stop.wait(4):
            try:
                if read_activation(self.data, self.settings) != self.activation:
                    raise ValueError("Activation changed")
                check_legacy_stopped(self.settings["app"])
            except (OSError, ValueError) as exc:
                self.stop.set()
                self.log.fault("device", "activation_or_owner_changed", exc)

    def start(self):
        self.log.record("program", "started", app=self.settings["app"], version=VERSION,
                        config_sha256=self.config_hash)
        self.sender = threading.Thread(target=self.uploader.run, args=(self.stop,), name="field-uploader", daemon=True)
        self.guard = threading.Thread(target=self._watch, name="field-device-guard", daemon=True)
        self.sender.start()
        self.guard.start()

    def close(self):
        self.stop.set()
        self.uploader.wake()
        if self.sender:
            self.sender.join(12)
            if self.sender.is_alive():
                # Do not close the underlying ledger while a last request finishes.
                return
        self.ledger.close()
        with suppress(OSError):
            self.log.record("program", "stopped", app=self.settings["app"])


@contextmanager
def session(data, app, *, initialize=None):
    data = Path(data).resolve()
    settings = read_settings(data, app)
    with station_lock(data):
        activation = read_activation(data, settings)
        check_legacy_stopped(app)
        runtime = Runtime(data, settings, activation)
        try:
            if initialize is not None:
                initialize(runtime)
            runtime.start()
            yield runtime
        except Exception as exc:
            runtime.log.fault("program", "runtime_failed", exc)
            raise
        finally:
            runtime.close()


def owner_import(data, connection):
    settings = read_settings(data)
    configure(data, connection, expected_station=settings["station_id"])
