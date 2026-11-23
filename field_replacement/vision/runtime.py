"""Local vision status, redacted summaries and durable v1 upload."""

from collections import Counter
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
import sqlite3
from threading import Event, Lock, Thread
from time import monotonic

from field_agent.config import CONFIG, load_connection
from field_agent.ledger import Ledger
from field_agent.protocol import encode, timestamp
from field_agent.resources import Resources
from field_agent.transport import Transport
from field_agent.uploader import Uploader
from field_pilot.diagnostics import Diagnostics, LoggedTransport, write_json

from . import VERSION
from .daily import SUMMARY_FILE
from .process import RestartGate
from .records import APP, Records
from .retention import review


POLL_SECONDS = 2
SUMMARY_SECONDS = 60
REVIEW_SECONDS = 300
MAX_LEDGER_BYTES = 64 * 1024**2
FREE_FLOOR = 1024**3
_STATE = {"responsive": "running", "absent": "stopped", "hung": "fault"}
_DEVICE = {"responsive": "connected", "absent": "disconnected", "hung": "fault"}
_EMPTY_RESOURCES = {"cpu_pct": None, "rss_bytes": None, "disk_free_bytes": None, "ledger_bytes": None}


class _LocalDiagnostics(Diagnostics):
    def record(self, *args, **kwargs):
        try:
            return super().record(*args, **kwargs)
        except OSError:
            # Loss of optional diagnostics should not halt observation.
            return False


def connection_for(data, settings):
    if not (data / CONFIG).exists():
        return None
    connection = load_connection(data)
    if connection.station_id != settings.station_id:
        raise ValueError("A separate matching vision registration is required")
    return connection


class Vision:
    def __init__(self, data, settings, probe, *, clock=monotonic, transport_factory=Transport):
        self.data, self.settings, self.clock = Path(data), settings, clock
        self.stop = Event()
        self.lock = Lock()
        self.source = {}
        self.retention = {}
        self.process = {"state": "unknown", "restart": "disabled"}
        self.health = dict(_EMPTY_RESOURCES)
        self.quality = Counter()
        self.activity = Counter()
        self.unreadable = False
        self.last_state = "unknown"
        self.next_summary = self.clock() + SUMMARY_SECONDS
        self.next_review = 0
        self.next_status = self.next_daily_status = 0
        self.last_daily_state = None
        self.single_camera = settings.log_format == "single_camera"
        self.log = _LocalDiagnostics(self.data / "logs")
        self.ledger = Ledger(self.data / "vision-events.sqlite3", settings.station_id)
        try:
            self.collector = Records(self.ledger, settings.record_dir, single_camera=self.single_camera)
            self.resources = Resources(self.ledger.path, every=30)
            self.gate = RestartGate(settings, probe, clock=clock)
            self.config_hash = sha256(encode({key: str(value) if isinstance(value, Path) else value
                                              for key, value in asdict(settings).items()})).hexdigest()
            connection = connection_for(self.data, settings)
            transport = None if connection is None else LoggedTransport(
                transport_factory(connection.server, connection.token), self.log,
            )
            self.uploader = Uploader(self.ledger, transport, self.heartbeat, idle_interval=5)
        except BaseException:
            self.ledger.close()
            raise
        self.monitor_thread = self.sender_thread = None

    def heartbeat(self):
        with self.lock:
            state = self.process["state"]
            last = self.source.get("last_processed_at" if self.single_camera else "last_result_at")
            stalled = self.source.get("log_stalled", False)
            return {
                "agent_version": VERSION,
                "apps": [{"app": APP, "version": None, "mode": "unknown",
                          "state": "fault" if stalled and state == "responsive" else _STATE.get(state, "unknown"),
                          "last_work_at": last}],
                "devices": [{"app": APP, "device": "slv_window", "state": _DEVICE.get(state, "unknown"),
                             "last_input_at": last}],
                "resources": dict(self.health), "storage_pressure": self._pressure(self.health),
                "coverage": "partial",
            }

    @staticmethod
    def _pressure(health):
        disk, ledger = health["disk_free_bytes"], health["ledger_bytes"]
        return (disk is not None and disk < FREE_FLOOR) or (ledger is not None and ledger >= MAX_LEDGER_BYTES)

    def report(self):
        outbox = self.uploader.status()
        with self.lock:
            return {
                "station_id": self.ledger.station_id, "version": VERSION, "written_at": timestamp(),
                "process": dict(self.process), "source": dict(self.source), "retention": dict(self.retention),
                "storage_pressure": self._pressure(self.health), "outbox": outbox,
                "network": "offline" if self.uploader.transport is None else
                "fault" if self.uploader.heartbeat_error or outbox["state"] in ("backoff", "blocked") else
                "waiting" if self.uploader.clock_offset_seconds is None else "acknowledged",
            }

    def public_status(self):
        with self.lock:
            source = self.source
            moment = timestamp()
            daily = source.get("daily", {})
            coverage = (daily.get("coverage", "unavailable") if daily.get("day") == moment[:10]
                        and not source.get("unavailable") else "unavailable")
            process = self.process["state"]
            state = {"responsive": "running", "hung": "hung", "absent": "stopped"}.get(process, "unknown")
            if coverage == "ready" and source.get("log_stalled") and state == "running":
                state = "stalled"
            return {
                "day": moment[:10], "triggers": 0, "ng_signals": 0, "ng_rate_percent": None,
                "processing_samples": 0, "p50_ms": None, "p95_ms": None, "max_ms": None, "index_500_errors": 0,
                **(daily if coverage != "unavailable" else {}), "schema": 1,
                "written_at": moment, "state": state, "coverage": coverage,
            }

    def _device_event(self, sample):
        if sample["state"] == "hung":
            reason, result = "vision_runtime_fault", "error"
        elif self.last_state == "hung" and sample["state"] == "responsive":
            reason, result = "slv_window_recovered", "ok"
        else:
            return False
        with self.ledger.transaction() as conn:
            self.ledger.append(conn, {
                "app": APP, "type": "device.state", "mode": "unknown", "device": "slv_window",
                "reason": reason, "result": result, "occurred_at": timestamp(), "agent_version": VERSION,
                "detail": {"working_set_bytes": sample.get("rss_bytes"), "handles": sample.get("handles"),
                           "private_bytes": sample.get("private_bytes"), "threads": sample.get("threads"),
                           "cpu_pct": None if sample.get("cpu_pct") is None else str(sample["cpu_pct"])},
            })
        return True

    def poll(self):
        health = self.resources.snapshot()
        try:
            sample = self.gate.poll()
        except OSError as exc:
            if self.last_state != "unknown":
                self.log.fault("device", "slv_probe_failed", exc)
            sample = {"state": "unknown", "restart": "blocked"}
        pressure = self._pressure(health)
        changed = self.last_state != sample["state"]
        activity = False
        if changed:
            self.log.record("device", "slv_state", **{k: v for k, v in sample.items() if k != "birth"})
            if not pressure:
                try:
                    activity = self._device_event(sample)
                except sqlite3.Error as exc:
                    self.log.fault("program", "slv_state_event_unavailable", exc)
        previous = self.process
        if sample["restart"] in {"blocked", "launched", "identity_unconfirmed"} and sample["restart"] != previous["restart"]:
            self.log.record("device", "slv_restart", outcome=sample["restart"])
        self.last_state = sample["state"]
        if not pressure:
            try:
                observed = self.collector.poll()
                activity = activity or bool(observed["accepted"])
                self.activity.update(observed.pop("activity"))
                self.quality.update(observed.pop("quality"))
                self.quality["unreadable_files"] += observed["unreadable_files"]
                self.unreadable = False
            except (OSError, ValueError, sqlite3.Error) as exc:
                if not self.unreadable:
                    self.log.fault("program", "slv_records_unavailable", exc)
                self.unreadable = True
                observed = {**self.source, "unavailable": True, "log_stalled": False}
        else:
            observed = {**self.source, "unavailable": True, "log_stalled": False} if self.single_camera else self.source
        at = self.clock()
        if at >= self.next_summary:
            if any(self.quality.values()) or self.activity:
                self.log.record("program", "slv_log_summary", period_seconds=SUMMARY_SECONDS,
                                counts=dict(+self.quality), activity=dict(self.activity),
                                record_timeline=observed.get("timeline", {}), last_result_at=observed.get("last_result_at"))
            if "pid" in sample:
                self.log.record("device", "slv_process_sample", **{k: v for k, v in sample.items() if k != "birth"})
            self.quality.clear()
            self.activity.clear()
            self.next_summary = at + SUMMARY_SECONDS
        retention = self.retention
        if at >= self.next_review:
            try:
                retention = review(self.settings)
            except (OSError, ValueError) as exc:
                self.log.fault("storage", "slv_retention_review_unavailable", exc)
                retention = {"unavailable": True}
            self.next_review = at + REVIEW_SECONDS
        with self.lock:
            self.health, self.source, self.process, self.retention = health, observed, sample, retention
        if activity or changed:
            self.uploader.wake(state_changed=changed)
        if self.single_camera:
            daily_status = self.public_status()
            daily_state = daily_status["state"], daily_status["coverage"]
            if daily_state != self.last_daily_state or at >= self.next_daily_status:
                try:
                    write_json(self.data / SUMMARY_FILE, daily_status)
                except OSError as exc:
                    self.log.fault("storage", "slv_daily_status_write_failed", exc)
                else:
                    self.last_daily_state = daily_state
                self.next_daily_status = at + 10
        if changed or at >= self.next_status:
            self.next_status = at + 30
            try:
                write_json(self.data / "status.json", self.report())
            except OSError as exc:
                self.log.fault("storage", "slv_status_write_failed", exc)

    def _monitor(self):
        while not self.stop.is_set():
            if (self.data / "stop.request").exists():
                self.stop.set()
                return
            try:
                self.poll()
            except Exception as exc:
                self.log.fault("program", "slv_poll_failed", exc)
                with self.lock:
                    self.process = {"state": "unknown", "restart": "blocked"}
                self.uploader.wake(state_changed=True)
            self.stop.wait(POLL_SECONDS)

    def start(self):
        self.log.record("program", "started", app=APP, version=VERSION, config_sha256=self.config_hash)
        self.sender_thread = Thread(target=self.uploader.run, args=(self.stop,), daemon=True, name="vision-upload")
        self.monitor_thread = Thread(target=self._monitor, daemon=True, name="vision-monitor")
        self.monitor_thread.start()
        self.sender_thread.start()

    def close(self):
        self.stop.set()
        self.uploader.wake()
        for thread in (self.monitor_thread, self.sender_thread):
            if thread is not None:
                thread.join(15)
        if all(thread is None or not thread.is_alive() for thread in (self.monitor_thread, self.sender_thread)):
            self.ledger.close()
        self.log.record("program", "stopped", app=APP)
