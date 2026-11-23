"""Run the jig app and its independent WJ heartbeat using existing field contracts."""

import argparse
from datetime import date
from http.client import HTTPException
import json
import math
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
from threading import Event, Thread
from time import monotonic
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from field_agent.config import CONFIG, configure, load_connection, station_lock
from field_agent.ledger import Ledger
from field_agent.resources import Resources
from field_agent.transport import Transport, _NoRedirect
from field_agent.uploader import Uploader
from field_replacement.browser import open_local_screen

from .app_simple import PORT
from .simple import REVISION


APP = "vision_backcover"
ROOT = Path(__file__).resolve().parents[2]
CONTROL = ".wj-monitor"
STATUS_FIELDS = ("cycle_samples", "exposure_adjustments", "observed_judgments", "camera_faults")
RESULTS = ("OK", "NG", "INCOMPLETE")
DEVICE = {"ready": "connected", "connected": "connected", "fault": "fault",
          "disabled": "disconnected"}


def _count(value):
    if type(value) is not int or not 0 <= value <= 10_000_000:
        raise ValueError("Invalid jig counter")
    return value


def _scale(value, multiplier):
    if value is None:
        return None
    if type(value) not in (int, float) or not 0 <= value <= 10_000_000 or not math.isfinite(value):
        raise ValueError("Invalid jig metric")
    return round(value * multiplier)


def sanitized_metrics(payload):
    day = payload["day"]
    if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
        raise ValueError("Invalid jig metric date")
    fault = payload.get("camera_fault")
    if fault not in (None, "timeout", "open", "acquisition", "no_frames"):
        fault = None
    return {
        "date": day, "counts": {key: _count(payload["counts"][key]) for key in RESULTS},
        **{key: _count(payload[key]) for key in STATUS_FIELDS},
        "cycle_p50_ms": _scale(payload["cycle_p50_s"], 1000),
        "cycle_p90_ms": _scale(payload["cycle_p90_s"], 1000),
        "adjustments_per_judgment_milli": _scale(payload["adjustments_per_judgment"], 1000),
        "camera_fault": fault,
    }


def heartbeat_snapshot(payload, resources, *, production=False, child_alive=True):
    app = {"app": APP, "version": REVISION, "mode": "production" if production else "test",
           "state": "unknown" if child_alive else "stopped", "last_work_at": None}
    devices = [{"app": APP, "device": key, "state": "unknown", "last_input_at": None}
               for key in ("camera", "signal_light")]
    if payload and child_alive:
        app["state"] = "fault" if payload["camera"] == "fault" else "running"
        app["jig_metrics"] = sanitized_metrics(payload)
        devices[0]["state"] = DEVICE.get(payload["camera"], "unknown")
        devices[1]["state"] = DEVICE.get(payload["signal"], "unknown")
    return {"agent_version": REVISION, "apps": [app], "devices": devices,
            "resources": resources, "coverage": "partial"}


def read_owned_snapshot(opener, identity):
    request = Request(f"http://127.0.0.1:{PORT}/api/jig-monitor",
                      headers={"Accept": "application/json", "Cache-Control": "no-cache"})
    try:
        with opener.open(request, timeout=1) as response:
            if response.headers.get("X-WJ-Jig-Instance") != identity:
                return None
            data = response.read(4097)
        if len(data) > 4096:
            return None
        payload = json.loads(data)
        if (not isinstance(payload, dict) or payload.get("schema") != 1
                or payload.get("running") is not True or payload.get("mode") != "live"
                or payload["camera"] not in ("ready", "waiting", "fault", "simulated")
                or payload["signal"] not in ("connected", "waiting", "fault", "disabled", "simulated")):
            return None
        sanitized_metrics(payload)
        return payload
    except (OSError, HTTPException, ValueError, TypeError, KeyError, RecursionError):
        return None


def _app_command(*args):
    return [sys.executable, "-B", "-E", "-s", "-m", "field_replacement.jig.app_simple", *args]


def _app_environment():
    # Python's -E applies to one interpreter and does not clear inherited variables.
    return {key: value for key, value in os.environ.items() if key.upper() not in {"PYTHONPATH", "PYTHONHOME"}}


def _new_child(data, aravis, name):
    env = _app_environment()
    env.update(WJ_JIG_ARAVIS_BIN=str(aravis), WJ_JIG_INSTANCE=name)
    return subprocess.Popen(_app_command("--data-dir", str(data), "--managed"),
                            cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)


def _port_available():
    with socket.socket() as candidate:
        try:
            candidate.bind(("127.0.0.1", PORT))
            return True
        except OSError:
            return False


def _staff_paths(root):
    control = root / CONTROL
    if control.is_symlink():
        raise ValueError("Invalid jig monitor directory")
    control.mkdir(exist_ok=True, mode=0o700)
    return control, control / "stop.request"


def run(data, aravis, *, production=False, no_browser=False):
    control, marker = _staff_paths(data)
    with station_lock(control):
        if not _port_available():
            raise RuntimeError("Close the existing jig app before launching the managed copy")
        if marker.is_file():
            marker.unlink()
        label = uuid4().hex
        opener = build_opener(ProxyHandler({}), _NoRedirect())
        child = _new_child(data, aravis, label)
        stop = Event()
        worker = None
        ledger = None
        uploader = None
        current = None
        limit = monotonic() + 15
        try:
            while child.poll() is None and not marker.exists():
                current = read_owned_snapshot(opener, label)
                if current is not None:
                    break
                if monotonic() > limit:
                    raise RuntimeError("Jig self-monitor did not become ready")
                stop.wait(.2)
            if current is None:
                return 0 if marker.exists() else 2
            if not no_browser:
                Thread(target=open_local_screen, args=(PORT, data / "edge_profile"),
                       daemon=True, name="jig-screen").start()

            # Local work remains available when the connection or ledger is unavailable.
            try:
                if (control / CONFIG).is_file():
                    connection = load_connection(control)
                    ledger = Ledger(control / "ledger.sqlite3", connection.station_id)
                    resource = Resources(ledger.path, every=30)
                    uploader = Uploader(
                        ledger, Transport(connection.server, connection.token, timeout=4),
                        lambda: heartbeat_snapshot(current, resource.snapshot(),
                                                   production=production, child_alive=child.poll() is None),
                        idle_interval=5,
                    )
                    worker = Thread(target=uploader.run, args=(stop,), daemon=True, name="jig-heartbeat")
                    worker.start()
            except (OSError, ValueError, RuntimeError, sqlite3.Error):
                print("JIG WJ CONNECTION UNAVAILABLE", flush=True)
            previous = None
            while child.poll() is None and not marker.exists():
                facts = (current["camera"], current["signal"]) if current else None
                if uploader and facts != previous:
                    uploader.wake(state_changed=True)
                previous = facts
                stop.wait(2)
                current = read_owned_snapshot(opener, label)
            return 0 if marker.exists() else child.returncode
        except KeyboardInterrupt:
            return 0
        finally:
            stop.set()
            if uploader:
                uploader.wake()
            if child.stdin:
                child.stdin.close()
            try:
                child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                print("JIG STOP STILL PENDING", flush=True)
            if worker:
                worker.join(8)
            if ledger and (worker is None or not worker.is_alive()):
                ledger.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--aravis-bin", type=Path)
    parser.add_argument("--production", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--expected-station")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--request-stop", action="store_true")
    actions.add_argument("--import-connection", type=Path)
    actions.add_argument("--selftest", action="store_true")
    args = parser.parse_args(argv)
    if args.selftest:
        return subprocess.run(_app_command("--selftest"), cwd=ROOT,
                              env=_app_environment(), check=False).returncode
    if not args.data_dir or not args.data_dir.is_absolute() or not args.data_dir.is_dir():
        parser.error("Choose an existing absolute local jig data directory")
    data = args.data_dir.resolve(strict=True)
    try:
        if args.request_stop:
            _, marker = _staff_paths(data)
            if marker.is_symlink():
                raise ValueError("Invalid jig stop entry")
            marker.touch(exist_ok=True)
            return 0
        if args.import_connection:
            if not args.expected_station:
                parser.error("--expected-station is required for an owner connection import")
            control, _ = _staff_paths(data)
            configure(control, args.import_connection, expected_station=args.expected_station)
            print("JIG CONNECTION IMPORTED")
            return 0
        if not args.aravis_bin or not args.aravis_bin.is_absolute() or not args.aravis_bin.is_dir():
            parser.error("Choose the existing Aravis DLL directory")
        aravis = args.aravis_bin.resolve(strict=True)
        return run(data, aravis, production=args.production, no_browser=args.no_browser)
    except (OSError, ValueError, RuntimeError):
        print("JIG LAUNCH OR CONFIGURATION FAILED", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
