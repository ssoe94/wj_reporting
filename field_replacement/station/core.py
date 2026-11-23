"""Coordinate station settings, independent programs and local records."""

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sqlite3
from threading import Event, RLock, Thread

from field_agent.config import LanguagePreferences
from field_agent.ledger import Ledger
from field_agent.production_context import PLAN_STATUS_SOURCES
from field_agent.protocol import event_time
from field_agent.transport import Transport
from field_agent.uploader import Uploader
from field_replacement.browser import browser_info

from .central import CentralPoller
from .processes import Supervisor, atomic_json
from .setup import MODULES, PRESETS, SetupError, SetupStore, normalize_devices
from .units import UnitJournal
from .vision_status import read_vision_status


class Station:
    def __init__(self, root, module_map, *, supervisor=None, central=None):
        self.root = Path(root)
        self.browser = browser_info()
        self.map = module_map
        self.setup = SetupStore(self.root, MODULES)
        self.preferences = LanguagePreferences(self.root)
        self.supervisor = supervisor or Supervisor(self.root, module_map)
        self.central = central or CentralPoller(self.root)
        self.lock = RLock()
        self.stop = Event()
        self.ledger = None
        self.journal = None
        self.uploader = None
        self.sender = None
        self.sender_stop = None
        self.transport_identity = None
        self.parts = []
        self.latest = {}
        self.states = []
        self.thread = None

    def _configuration(self):
        local = self.setup.read()
        station, owner, plan = self.central.snapshot()
        central = bool(owner.get("preset"))
        effective = {**local}
        if central:
            effective.update({name: owner[name] for name in ("preset", "modules", "language")})
            effective["station_id"] = station
        binding = {key: owner[key] if key in owner else plan.get(key)
                   for key in ("production_process", "machine_number", "assembly_line")}
        effective.update(central=central, display_name=owner.get("display_name") or effective["station_id"], **binding)
        effective["default_language"] = effective["language"]
        if self.preferences.persisted:
            effective["language"] = self.preferences.get()
        return effective, plan

    def _stop_sender(self):
        if self.sender:
            self.sender_stop.set()
            self.uploader.wake()
            self.sender.join(3)
        self.sender = None
        self.uploader = None

    def _records(self, config):
        station = config["station_id"]
        credential = self.central.identity
        if credential and credential.station_id != station:
            credential = None
        if not station:
            return
        if self.ledger is None or self.ledger.station_id != station:
            self._stop_sender()
            if self.ledger is not None:
                self.ledger.close()
            self.ledger = Ledger(self.root / f"station-records-{station}.sqlite3", station)
            self.journal = UnitJournal(self.ledger)
        if self.uploader is None or self.transport_identity != credential:
            self._stop_sender()
            self.transport_identity = credential
            transport = Transport(credential.server, credential.token, timeout=1.5) if credential else None
            self.uploader = Uploader(self.ledger, transport, lambda: {"coverage": "partial"},
                                     heartbeat_enabled=False, idle_interval=2)
            self.sender_stop = Event()
            self.sender = Thread(target=self.uploader.run, args=(self.sender_stop,), name="station-outbox", daemon=True)
            self.sender.start()

    def _managed_vision(self, config):
        barcode = self.map.get("barcode") if "barcode" in config["modules"] else None
        companion = self.map.get("companion")
        atomic_json(self.root / "wj-managed-vision.json", {
            "station_id": config["station_id"], "language": config["language"],
            "barcode_data": str(barcode["data"]) if barcode else None,
            "companion_data": str(companion["data"]) if companion else None,
        })

    def _tick(self):
        with self.lock:
            config, _ = self._configuration()
            self.states = self.supervisor.tick(config["modules"])
            self._records(config)
            if self.journal is not None:
                selected = {name: entry for name, entry in self.map.items() if name in config["modules"]}
                try:
                    self.parts, self.latest = self.journal.update(selected, config["mapping"], datetime.now(timezone.utc))
                except (OSError, ValueError, sqlite3.Error):
                    pass

    def _run(self):
        while not self.stop.is_set():
            try:
                self._tick()
            except (OSError, ValueError, sqlite3.Error):
                pass
            self.stop.wait(2)

    def start(self):
        self.central.start()
        self.thread = Thread(target=self._run, name="station-monitor", daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(4)
        self.central.close()
        with self.lock:
            self._stop_sender()
            if self.ledger is not None:
                self.ledger.close()

    def state(self):
        with self.lock:
            config, plan = self._configuration()
            states = {row["id"]: {**row, "latest": self.latest.get(row["id"])} for row in self.states}
            for name in config["modules"]:
                states.setdefault(name, {"id": name, "state": "stopped" if name in self.map else "not_installed"})
            comparison = plan_comparison(plan, self.latest, datetime.now(timezone.utc))
            if comparison:
                plan = {**plan, "comparison": comparison}
            companion = self.map.get("companion")
            vision_status = (read_vision_status(companion["data"])
                             if companion and states.get("companion", {}).get("state") == "running" else None)
            return {
                "config": config, "wj_plan": plan, "modules": list(states.values()), "parts": self.parts,
                "browser": self.browser, "vision_status": vision_status,
                "available_modules": list(self.map), "presets": {name: list(items) for name, items in PRESETS.items()},
                "outbox": self.uploader.status() if self.uploader is not None else {},
                "token_configured": self.central.token_configured(), "setup_required": not config["revision"],
            }

    def _save_config(self, config, values):
        local = self.setup.read()
        if config["central"]:
            if set(values) - {"devices", "mapping", "expected_revision", "reason"}:
                raise PermissionError("Central station assignment")
            identity = local if local["revision"] else config
            combined = {**identity, "devices": values["devices"], "mapping": values["mapping"]}
        else:
            combined = values
        self._backup_setup(values["expected_revision"], local)
        self.setup.put(combined, values["expected_revision"], values["reason"])
        return {"saved": True}

    def _backup_setup(self, expected, local=None):
        local = self.setup.read() if local is None else local
        if type(expected) is not int or local["revision"] != expected:
            raise SetupError("stale_setup")
        if expected:
            destination = self.root / "setup-backups"
            destination.mkdir(exist_ok=True)
            target = destination / f"setup-before-{expected + 1}.sqlite3"
            if not target.exists():
                self.setup.backup(target)

    def _start_module(self, name, config):
        if name not in config["modules"] or name not in self.map or not config["station_id"]:
            raise SetupError("modules_unavailable")
        if self.supervisor.alive(name):
            return
        if name == "vision":
            self._managed_vision(config)
        if name == "barcode":
            devices = config["devices"]
            if devices["scanner_a"] and devices["scanner_b"]:
                pending = self.map[name]["data"] / "barcode-install-ports.json"
                atomic_json(pending, {"A": devices["scanner_a"], "B": devices["scanner_b"]})
        self.supervisor.start(name)

    def action(self, action, values):
        if action == "preflight":
            return preflight(values)
        with self.lock:
            config, _ = self._configuration()
            if action == "save_config":
                return self._save_config(config, values)
            if action == "language":
                self.preferences.set(values["language"])
                return {"language": self.preferences.get()}
            if action == "history":
                return {"history": self.setup.history()}
            if action == "restore_config":
                self._backup_setup(values["expected_revision"])
                self.setup.restore(values["revision"], values["expected_revision"], values["reason"])
                return {"saved": True}
            if action == "start":
                self._start_module(values["module"], config)
                return {"module": values["module"]}
            if action == "stop":
                self.supervisor.stop(values["module"])
                return {"module": values["module"]}
        raise SetupError("invalid_action")


def plan_comparison(plan, latest, now):
    """A current WJ group is advisory for a recent accepted barcode."""
    if plan["status"] not in PLAN_STATUS_SOURCES or not plan.get("parts"):
        return None
    parts = {part.casefold() for part in plan["parts"]}
    readings = dict(latest.get("barcode", {}).get("lanes", {}))
    weigh = latest.get("weigh", {})
    if weigh.get("type") == "label.reread":
        readings["W"] = weigh
    results = []
    for lane, event in readings.items():
        part = event.get("part_no")
        if event["result"] != "ok" or event["mode"] != "production" or not part:
            continue
        at = event_time(event["occurred_at"])
        if timedelta(0) <= now - at <= timedelta(minutes=2):
            results.append((part.casefold() not in parts, at, lane, part))
    if not results:
        return None
    differs, _, lane, part = max(results)
    return {"status": "mismatch" if differs else "match", "lane": lane, "part_no": part}


def preflight(values):
    devices = normalize_devices(values.get("devices", {}))
    ports = []
    if os.name == "nt":
        from serial.tools.list_ports import comports
        ports = [{"id": port.device.upper(), "label": port.description} for port in comports()]
    available = {port["id"] for port in ports}
    checks = []
    for key in ("scanner_a", "scanner_b", "reader", "scale"):
        device = devices[key]
        if device:
            present = device in available
            checks.append({"id": key, "status": "detected" if present else "unknown",
                           "reason": "device_detected" if present else "device_not_detected"})
    for slot in devices["slots"]:
        checks.append({"id": slot["id"], "status": "unknown", "reason": "camera_verify_in_vision_module"})
    if devices["printer"]:
        checks.append({"id": "printer", "status": "unknown", "reason": "printer_verify_in_weigh_module"})
    return {"devices": {"ports": ports, "cameras": [], "printers": []}, "checks": checks}
