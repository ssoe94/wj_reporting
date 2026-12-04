"""Operate the replacement in an approved local session or perform offline handoff."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import sys
from threading import Thread
from time import monotonic

from field_agent.config import LanguagePreferences, station_lock
from field_agent.ledger import Ledger
from field_agent.local_ui import LocalUI
from field_agent.protocol import now
from field_agent.weigh.app import WeighApp, make_devices
from field_agent.weigh import issuer_policy
from field_agent.weigh.serial_authority import local_admin_actor
from field_pilot.diagnostics import write_json

from .. import VERSION
from ..common import check_legacy_stopped, read_settings, session
from . import handoff
from .attempts import ScannerAttempts, apply_scanner_attempt_settings
from .operations import prepare_storage
from .prepare import prepare_config
from .render import load
from .store import CompactWeighStore


def _cause(error):
    code = getattr(error, "code", "")
    return code.lower() if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", code) else type(error).__name__


class _Scale:
    def __init__(self, scale, runtime):
        self.scale, self.runtime = scale, runtime

    @property
    def connected(self):
        return self.scale.connected

    def read(self):
        before = self.connected
        try:
            result = self.scale.read()
        except OSError as exc:
            self.runtime.log.fault("device", "scale_read_or_open_failed", exc)
            raise
        if not before:
            self.runtime.log.record("device", "scale_connected", device="scale")
        return result

    def close(self):
        self.scale.close()


class _Printer:
    def __init__(self, transport, runtime):
        self.transport, self.runtime = transport, runtime

    def __getattr__(self, name):
        return getattr(self.transport, name)

    def __call__(self, data):
        began = monotonic()
        try:
            if self.runtime.stop.is_set():
                raise OSError("Stop requested before dispatch")
            check_legacy_stopped("weigh_label")
            result = self.transport(data)
        except Exception as exc:
            duration = int((monotonic() - began) * 1000)
            self.runtime.log.record("device", "printer_transport_failed", cause=_cause(exc),
                                    data_may_have_been_sent=getattr(exc, "print_data_sent", None) is not False,
                                    duration_ms=duration)
            self.runtime.log.fault("device", "printer_exception", exc)
            raise
        self.runtime.log.record("device", "printer_transport_submitted", duration_ms=int((monotonic() - began) * 1000))
        return result


def _open_approved(data, runtime):
    settings = load(data)
    record, settings.cutover_print_db, settings.cutover_scan_db = handoff.validated_sources(
        data, runtime.settings, settings, runtime.ledger,
    )
    settings.cutover = record
    handoff.setup_guard(runtime.ledger, allow_create=False)
    runtime.mode = settings.mode
    runtime.config_hash = settings.config_digest
    return settings


def _operate(data, runtime):
    import tkinter as tk
    from .live_settings import LiveSettings, load_active
    from .station.device_controls import DeviceOwners
    from .station.operator import OperatorWindow
    from .station.records import OperatorRecords

    preparing_since = monotonic()
    settings = load_active(runtime.ledger, _open_approved(data, runtime))
    if any("label_revision" in recipe for recipe in settings.render_recipes.values()):
        settings.record_recipes()

    def make_owners(setting):
        scanner_config = apply_scanner_attempt_settings(data, setting.devices.get("scanner", {}))
        scale, printer, scanner, signal = make_devices(setting, scanner_config=scanner_config,
                                                       printer_preflight_timeout=2.0)
        try:
            scanner.enable_reassignment(runtime.ledger, mode=setting.mode)
        except Exception:
            signal.close()
            raise
        return _Scale(scale, runtime), _Printer(printer, runtime), scanner, signal

    attempts = ScannerAttempts(runtime.log)
    devices = make_owners(settings)

    def changed(*, state_changed, activity):
        runtime.uploader.wake(state_changed=state_changed)

    app = WeighApp(runtime.ledger, settings, devices, changed, store_factory=CompactWeighStore,
                   scanner_attempt=attempts.record)
    app.set_operator_active(False)
    manager = LiveSettings(app)
    owners = DeviceOwners(app, runtime.stop, lambda exc: runtime.log.fault("program", "weigh_worker_failed", exc),
                          make_owners)
    records = OperatorRecords(app.store, lambda exc: runtime.log.fault("program", "operator_history_unavailable", exc))
    runtime.issuer_heartbeat = lambda: issuer_policy.heartbeat(runtime.ledger)
    prefs = LanguagePreferences(data)
    if not prefs.persisted:
        prefs.set(runtime.settings["language"])
    state = {}

    def snapshot():
        return state

    def action(name, information):
        if runtime.stop.is_set():
            raise ValueError("The station is shutting down")
        return app.action(name, information)

    threads = []

    def loop(target):
        try:
            target(runtime.stop)
        except Exception as exc:
            runtime.state = "fault"
            runtime.stop.set()
            runtime.log.fault("program", "weigh_worker_failed", exc)

    def refresh():
        nonlocal state
        apps, additions, _, failed = app.health()
        if apps[0]["last_work_at"]:
            runtime.last_work(apps[0]["last_work_at"])
        runtime.state = apps[0]["state"]
        for device in additions:
            runtime.set_device(device["device"], device["state"], device["last_input_at"])
        weigh = app.snapshot()
        state = {"station_id": runtime.ledger.station_id, "agent_version": VERSION,
                 "clock_offset_seconds": runtime.uploader.clock_offset_seconds,
                 "heartbeat_error": runtime.uploader.heartbeat_error, "apps": apps,
                 "devices": additions, "outbox": runtime.uploader.status(), "weigh": weigh,
                 "operator_records": records.snapshot(weigh, now())}
        return {
            "version": VERSION, "station_id": runtime.ledger.station_id,
            "state": runtime.state, "storage_fault": failed, "language": prefs.get(),
            "queue": weigh["queue"], "devices": additions,
            "scanner_attempts_not_logged": attempts.not_logged,
            "heartbeat": runtime.uploader.heartbeat_error or (
                "accepted" if runtime.uploader.clock_offset_seconds is not None else "waiting_or_unconfigured"
            ),
        }

    ui = LocalUI(lambda: {key: value for key, value in state.items()
                          if key not in {"weigh", "operator_records"}}, port=8785, language=prefs)
    old = {}
    due = 0.0

    def update_status():
        nonlocal due
        status = refresh()
        weigh = state["weigh"]
        for name in ("last_result", "last_reread"):
            recent = weigh[name]
            if recent and old.get(name) != recent["seq"]:
                old[name] = recent["seq"]
                runtime.log.record("program", name, event_seq=recent["seq"],
                                   result=recent.get("result") or recent.get("status"),
                                   reservation_blocked=recent.get("reservation_blocked"))
        queue = status["queue"]
        if queue != old.get("queue"):
            old["queue"] = queue
            runtime.log.record("program", "queue_state", **queue)
        if monotonic() >= due:
            runtime.storage.maintain(idle=not any(queue[item] for item in ("waiting", "dispatching", "peel_wait")))
            status["storage"] = runtime.storage.status()
            status["startup_runtime_ms"] = startup_runtime_ms
            write_json(data / "status.json", status)
            due = monotonic() + 5.0

    window = None
    try:
        window = tk.Tk()
        window.withdraw()

        def callback_failed(_kind, exc, _trace):
            runtime.log.fault("program", "operator_window_failed", exc)
            runtime.stop.set()
            window.quit()

        window.report_callback_exception = callback_failed
        operator = OperatorWindow(window, app, prefs, snapshot, action, runtime.stop, manager, owners)
        ui.start()

        def run_status(stop):
            update_status()
            while not stop.wait(0.25):
                update_status()

        startup_runtime_ms = round((monotonic() - preparing_since) * 1000)
        for target in (run_status,):
            thread = Thread(target=loop, args=(target,), name=target.__name__, daemon=True)
            thread.start()
            threads.append(thread)
        owners.start()
        window.deiconify()
        window.mainloop()
    finally:
        runtime.stop.set()
        app.print_wake.set()
        ui.stop()
        if window is not None and "operator" in locals():
            operator.finish_test()
        owners.stop()
        if window is not None:
            window.destroy()
        for thread in threads:
            thread.join(5)
        if any(thread.is_alive() for thread in threads):
            raise RuntimeError("A hardware worker did not stop; treat any pending dispatch as uncertain")
        app.stop()


def _offline(data, job=None, part=None, reason=None):
    from .live_settings import load_active

    with station_lock(data):
        station = read_settings(data, "weigh_label")
        settings = load(data)
        with closing(Ledger(data / "field-events.sqlite3", station["station_id"])) as ledger:
            record, settings.cutover_print_db, settings.cutover_scan_db = handoff.validated_sources(
                data, station, settings, ledger,
            )
            settings.cutover = record
            if job is not None:
                # Construct without starting the application or recovering pending state.
                store = object.__new__(CompactWeighStore)
                store.ledger, store.settings = ledger, settings
                store.cutover = record
                store.legacy_print_db, store.legacy_scan_db = settings.cutover_print_db, settings.cutover_scan_db
                return store.payload_proof(job)
            check_legacy_stopped("weigh_label")
            settings = load_active(ledger, settings)
            day = issuer_policy.confirm_transfer(ledger, settings, part, reason, local_admin_actor(data))
            return {"transfer_confirmed": True, "print_date": day}


def _selftest():
    from importlib.util import find_spec
    from tkinter import Tcl
    from .station.operator import OperatorWindow

    if sys.version_info[:2] != (3, 12):
        raise ValueError("Python 3.12 is required")
    if any(find_spec(name) is None for name in ("serial", "barcode")):
        raise ValueError("Approved runtime libraries are missing")
    with closing(sqlite3.connect(":memory:")) as memory:
        assert memory.execute("SELECT 1").fetchone() == (1,)
    if not Tcl().eval("info patchlevel") or not callable(OperatorWindow):
        raise ValueError("Tk operator runtime is incomplete")
    return {"selftest": "ok", "production_devices_opened": False}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "--data-dir":
        argv.insert(0, "run")
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("run", "import-floor", "carry-forward", "confirm-transfer", "render-check", "configure-part-pin"):
        item = commands.add_parser(name)
        item.add_argument("--data-dir", type=Path, required=True)
        if name in ("import-floor", "carry-forward"):
            item.add_argument("--legacy-print-db", type=Path)
        if name == "import-floor":
            item.add_argument("--legacy-root", type=Path, required=True)
            item.add_argument("--legacy-scan-db", type=Path)
            item.add_argument("--issuer-policy", type=Path, required=True)
        if name == "carry-forward":
            item.add_argument("--backup-dir", type=Path, required=True)
            operation = item.add_mutually_exclusive_group()
            operation.add_argument("--apply", action="store_true")
            operation.add_argument("--verify", action="store_true")
        if name == "confirm-transfer":
            item.add_argument("--part-no", required=True)
            item.add_argument("--reason", required=True)
        if name == "render-check":
            item.add_argument("--job-id", required=True)
    config = commands.add_parser("prepare-config")
    config.add_argument("--legacy-root", type=Path, required=True)
    config.add_argument("--issuer-policy", type=Path, required=True)
    config.add_argument("--output", type=Path, required=True)
    commands.add_parser("selftest")
    for name in ("count-verify", "count-approve", "count-run", "count-disable"):
        item = commands.add_parser(name)
        item.add_argument("--data-dir", type=Path, required=True)
        item.add_argument("--profile", type=Path, required=True)
        if name in ("count-approve", "count-disable"):
            item.add_argument("--reason", required=True)
        elif name == "count-run":
            item.add_argument("--production", action="store_true")
    admin = commands.add_parser("label-admin")
    admin.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "selftest":
            result = _selftest()
        elif args.command == "prepare-config":
            result = prepare_config(args.legacy_root, args.output, args.issuer_policy)
        elif args.command == "import-floor":
            result = handoff.import_floor(args.data_dir, args.legacy_root, args.legacy_print_db,
                                          args.legacy_scan_db, args.issuer_policy)
        elif args.command == "carry-forward":
            result = handoff.carry_forward(args.data_dir, args.legacy_print_db, args.backup_dir,
                                           apply=args.apply, verify=args.verify)
        elif args.command == "confirm-transfer":
            result = _offline(args.data_dir, part=args.part_no, reason=args.reason)
        elif args.command == "render-check":
            result = _offline(args.data_dir, job=args.job_id)
        elif args.command in ("count-verify", "count-approve", "count-run", "count-disable"):
            from . import count_only

            if args.command == "count-verify":
                result = count_only.verify(args.data_dir, args.profile)
            elif args.command == "count-approve":
                result = count_only.approve(args.data_dir, args.profile, args.reason)
            elif args.command == "count-disable":
                result = count_only.disable(args.data_dir, args.profile, args.reason)
            else:
                result = count_only.run(args.data_dir, args.profile, production=args.production)
        elif args.command == "label-admin":
            from .station.label_revision_admin import run

            run(args.data_dir)
            return 0
        elif args.command == "configure-part-pin":
            from .station.part_pin import configure_pin
            read_settings(args.data_dir, "weigh_label")
            result = configure_pin(args.data_dir)
        else:
            with session(args.data_dir, "weigh_label", initialize=prepare_storage) as runtime:
                _operate(args.data_dir, runtime)
            return 0
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error) as exc:
        print(f"중량·라벨 실행 보류 / 称重标签暂停: {_cause(exc)}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
