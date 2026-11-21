"""Observe legacy sources without claiming their scanners, scale, printer or camera."""

from contextlib import suppress
from pathlib import Path
import threading
from time import monotonic

from field_agent.barcode_legacy import LegacyBarcodeCollector
from field_agent.config import CONFIG, load_connection
from field_agent.ledger import Ledger
from field_agent.protocol import STATION_ID, timestamp
from field_agent.resources import Resources
from field_agent.transport import Transport
from field_agent.uploader import Uploader
from field_agent.weigh.legacy import WeighLegacyCollector

from . import VERSION
from .barcode_observer import BarcodeLogObserver
from .diagnostics import (
    Diagnostics, LoggedTransport, bounded_json, read_weight_status, regular_size,
    settings_hash, sqlite_read_gate, windows_snapshot, write_json,
)

PATH_KEYS = ("barcode_db", "barcode_log", "weigh_scans", "weigh_logs", "weigh_production", "vision_root")
STORAGE_CAP = 64 * 1024 * 1024
FREE_FLOOR = 1024 * 1024 * 1024


def load_settings(root):
    config = bounded_json(root / "pilot.json")
    if set(config) != {"station_id", "language", "port", *PATH_KEYS}:
        raise ValueError("Invalid pilot settings fields")
    station = config["station_id"]
    if not isinstance(station, str) or not STATION_ID.fullmatch(station):
        raise ValueError("Invalid station ID")
    if config["language"] not in {"ko", "zh"} or type(config["port"]) is not int or not 1024 <= config["port"] <= 65535:
        raise ValueError("Invalid local UI settings")
    source_paths = {}
    install = root.parent.resolve()
    for name in PATH_KEYS:
        value = config[name]
        if value is None:
            source_paths[name] = None
            continue
        if not isinstance(value, str) or not Path(value).is_absolute() or value.startswith(("//", "\\\\")):
            raise ValueError("Legacy sources must use absolute local paths")
        path = Path(value).resolve()
        if path.is_relative_to(install):
            raise ValueError("Legacy sources must be outside the pilot installation")
        source_paths[name] = path
    if source_paths["barcode_db"] is not None and source_paths["barcode_db"] == source_paths["weigh_scans"]:
        raise ValueError("Barcode and weigh scan sources must differ")
    return config, source_paths


class Pilot:
    def __init__(self, root, *, network=False, transport_factory=Transport):
        self.root = Path(root).resolve()
        self.settings, self.paths = load_settings(self.root)
        self.log = Diagnostics(self.root / "logs")
        self.ledger = Ledger(self.root / "observations.sqlite3", self.settings["station_id"])
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.apps = {}
        self.windows = {}
        self.old_weight = None
        self.next_windows = 0.0
        self.vision_state_path = self.root / "vision-cursor.json"
        self.vision_state = bounded_json(self.vision_state_path) if self.vision_state_path.exists() else {}
        self.vision_sample = None
        self.last_event_keys = set()
        self.last_health = None
        self.transport_state = "offline_verification" if not network else "connection_not_configured"
        transport = None
        try:
            if network and (self.root / CONFIG).is_file():
                connection = load_connection(self.root)
                if connection.station_id != self.ledger.station_id:
                    raise ValueError("Owner registration differs from this station")
                transport = LoggedTransport(transport_factory(connection.server, connection.token), self.log)
                self.transport_state = "waiting"
        except (ValueError, OSError, KeyError) as exc:
            self.transport_state = "connection_invalid"
            self.log.fault("network", "configuration_invalid", exc)
        self.collectors = {}
        if self.paths["barcode_db"] is not None:
            self.collectors["barcode"] = LegacyBarcodeCollector(self.ledger, self.paths["barcode_db"], start_at_end=True)
        if self.paths["weigh_scans"] is not None:
            self.collectors["weigh_label"] = WeighLegacyCollector(self.ledger, self.paths["weigh_scans"], None, start_at_end=True)
        self.barcode_log = None
        if self.paths["barcode_log"] is not None:
            self.barcode_log = BarcodeLogObserver(self.paths["barcode_log"], self.root / "barcode-log-cursor.json")
        self.resources = Resources(self.ledger.path, every=30)
        self.uploader = Uploader(self.ledger, transport, self.heartbeat)
        self.send_thread = None
        self.heartbeat_changed = None
        self.log.record("program", "started", version=VERSION, config_sha256=settings_hash(self.settings),
                        monitored_apps=list(self.collectors), hardware_control=False, transport=self.transport_state)

    def storage_pressure(self, resources):
        return ((resources["disk_free_bytes"] is not None and resources["disk_free_bytes"] < FREE_FLOOR)
                or (resources["ledger_bytes"] is not None and resources["ledger_bytes"] >= STORAGE_CAP))

    def heartbeat(self):
        with self.lock:
            data = {name: dict(item) for name, item in self.apps.items()}
            resources = dict(self.last_health) if self.last_health else {
                "cpu_pct": None, "rss_bytes": None, "disk_free_bytes": None, "ledger_bytes": None,
            }
        # Legacy rows are verified local records. The observer cannot attest
        # production mode or infer device state from the lack of activity.
        apps = [
            {"app": name, "version": None, "mode": "unknown", "state": "unknown",
             "last_work_at": data.get(name, {}).get("last_work_at")}
            for name in sorted(self.collectors)
        ]
        return {"agent_version": VERSION, "apps": apps, "devices": [], "resources": resources,
                "storage_pressure": self.storage_pressure(resources),
                "coverage": "partial" if any(item.get("coverage") == "partial" for item in data.values()) else "unknown"}

    def poll_once(self, *, refresh_windows=False):
        resources = self.resources.snapshot()
        pressure = self.storage_pressure(resources)
        with self.lock:
            self.last_health = resources
        for name, collector in self.collectors.items():
            began = monotonic()
            try:
                key = "barcode_db" if name == "barcode" else "weigh_scans"
                gate = sqlite_read_gate(self.paths[key])
                count = 0 if pressure or gate else collector.poll()
                status = ({"state": "fault", "coverage": "unknown", "last_work_at": None, "reason": gate}
                          if gate else collector.status())
                status["storage_paused"] = pressure
                prior = self.apps.get(name)
                with self.lock:
                    self.apps[name] = status
                if count or prior != status:
                    self.log.record("program", "legacy_observation", app=name, accepted=count,
                                    duration_ms=round((monotonic() - began) * 1000), **status)
                    self.uploader.wake(state_changed=prior != status)
            except Exception as exc:
                self.log.fault("program", "legacy_read_failed", exc)
        if self.barcode_log:
            try:
                for row in self.barcode_log.poll():
                    fields = dict(row)
                    category = fields.pop("category", "device")
                    self.log.record(category, "barcode_log", **fields)
            except Exception as exc:
                self.log.fault("program", "barcode_log_read_failed", exc)
        if self.paths["vision_root"] is not None:
            try:
                from .vision_observer import observe

                observations, next_state = observe(self.paths["vision_root"], self.vision_state)
                if observations != self.vision_sample:
                    self.log.record("program", "vision_log", observations=observations)
                self.vision_sample = observations
                if next_state != self.vision_state:
                    write_json(self.vision_state_path, next_state)
                    self.vision_state = next_state
            except Exception as exc:
                self.log.fault("program", "vision_read_failed", exc)
        if refresh_windows or monotonic() >= self.next_windows:
            self.next_windows = monotonic() + 120
            try:
                self.windows = windows_snapshot()
                # The system probe is a rolling snapshot, with record IDs.
                self.log.record("pc", "system_snapshot", disk_free_bytes=resources["disk_free_bytes"],
                                ports=self.windows.get("ports", []), processes=self.windows.get("processes", []),
                                event_count=len(self.windows.get("events", [])), skipped=self.windows.get("skipped", []))
                event_keys = set()
                for event in self.windows.get("events", [])[:200]:
                    key = (event.get("source"), event.get("record"), event.get("timeUtc"))
                    event_keys.add(key)
                    if key not in self.last_event_keys:
                        self.log.record("pc", "windows_event_sample", **event)
                self.last_event_keys = event_keys
            except Exception as exc:
                self.windows = {"probe": "failed"}
                self.log.fault("pc", "system_probe_failed", exc)
        weight = read_weight_status(self.paths["weigh_logs"])
        if weight:
            path = self.paths["weigh_production"]
            weight["production_db_bytes"] = regular_size(path) if path else None
        weight_state = {k: v for k, v in weight.items() if k != "age_seconds"} if weight else None
        if weight_state != self.old_weight:
            self.log.record("device", "legacy_weigh_status", status=weight)
            self.old_weight = weight_state
        if self.send_thread is None:
            # Refresh local outbox UI on a one-shot. There is no transport.
            self.uploader.step()
        state = self.status(weight)
        info = (state["heartbeat"], state["heartbeat_error"], state["clock_offset_seconds"])
        if self.heartbeat_changed != info:
            self.log.record("network", "heartbeat_state", status=info[0], reason=info[1], offset_seconds=info[2])
            self.heartbeat_changed = info
        write_json(self.root / "status.json", state)
        return state

    def status(self, weight):
        clock_offset = self.uploader.clock_offset_seconds
        error = self.uploader.heartbeat_error
        state = self.transport_state
        if state == "waiting":
            state = ("failed" if error else "accepted" if clock_offset is not None else "waiting")
        return {
            "written_at": timestamp(), "station_id": self.ledger.station_id, "version": VERSION,
            "heartbeat": state, "heartbeat_error": error, "clock_offset_seconds": clock_offset,
            "apps": self.apps, "weight": weight, "windows": self.windows, "vision": self.vision_sample,
            "outbox": self.uploader.status(), "resources": self.last_health,
            "storage_paused": self.storage_pressure(self.last_health),
        }

    def start_sender(self):
        self.send_thread = threading.Thread(target=self.uploader.run, args=(self.stop,), daemon=True, name="pilot-upload")
        self.send_thread.start()

    def close(self):
        self.stop.set()
        self.uploader.wake()
        if self.send_thread:
            self.send_thread.join(12)
            if self.send_thread.is_alive():
                # The daemon still owns its DB calls. Do not close under it.
                return
        for collector in self.collectors.values():
            with suppress(Exception):
                collector.close()
        self.ledger.close()
