"""Bounded local diagnostics and status reads for the field pilot."""

from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
from threading import Lock
from time import monotonic
import traceback

from field_agent.config import _atomic_file
from field_agent.protocol import SHANGHAI, encode, timestamp


def bounded_json(path, maximum=65536):
    with Path(path).open("rb") as stream:
        raw = stream.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError("Oversize diagnostic input")
    value = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("Expected a diagnostic object")
    return value


class Diagnostics:
    MAX_BYTES = 2_000_000
    KEEP = 7

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = Lock()
        self.day = None

    def record(self, category, event, **fields):
        today = datetime.now(SHANGHAI).date()
        with self.lock:
            if self.day != today:
                threshold = today - timedelta(days=self.KEEP - 1)
                files = sorted(self.root.glob("pilot-????-??-??.jsonl"), reverse=True)
                keep_existing = self.KEEP - int(not (self.root / f"pilot-{today}.jsonl").exists())
                for index, old in enumerate(files):
                    if index >= keep_existing or old.stem[6:] < threshold.isoformat():
                        old.unlink(missing_ok=True)
                self.day = today
            route = self.root / f"pilot-{today}.jsonl"
            row = encode({"at": timestamp(), "category": category, "event": event, **fields}) + b"\n"
            if len(row) > 16384:
                raise ValueError("Diagnostic record too large")
            if (route.stat().st_size if route.exists() else 0) + len(row) > self.MAX_BYTES:
                return False
            with route.open("ab") as stream:
                stream.write(row)
            return True

    def fault(self, category, event, exc):
        # Keep the traceback's call sites. Exception text and source lines may
        # contain paths, inputs or credentials and are omitted.
        frames = [
            {"file": Path(frame.filename).name, "function": frame.name, "line": frame.lineno}
            for frame in traceback.extract_tb(exc.__traceback__, limit=10)
        ]
        self.record(category, event, error=type(exc).__name__, traceback=frames)


def regular_size(path):
    try:
        info = path.stat()
        return info.st_size
    except OSError:
        return None


def sqlite_read_gate(path):
    """Skip a live WAL source if SQLite might need to create WAL files."""
    try:
        with path.open("rb") as source:
            head = source.read(20)
        if len(head) != 20 or not head.startswith(b"SQLite format 3\0"):
            return "source_not_sqlite"
        if 2 in head[18:20] and not all(Path(str(path) + suffix).is_file() for suffix in ("-wal", "-shm")):
            return "wal_sidecars_missing"
    except FileNotFoundError:
        return "source_missing"
    except OSError:
        return "source_unreadable"
    return None


def settings_hash(settings):
    return sha256(encode(settings)).hexdigest()


def read_weight_status(logs):
    """Small allowlisted fields from the existing app's published snapshot."""
    if logs is None:
        return None
    path = Path(logs) / "simulation_latest.json"
    try:
        value = bounded_json(path, maximum=262144)
        age = round(max(0, datetime.now().timestamp() - path.stat().st_mtime))
    except (OSError, ValueError, UnicodeError):
        return {"source": "unavailable"}
    queue = value.get("print_queue")
    scale = value.get("scale")
    queue = queue if isinstance(queue, dict) else {}
    scale = scale if isinstance(scale, dict) else {}
    return {
        "source": "present",
        "age_seconds": age,
        "print_busy": value.get("print_busy") if type(value.get("print_busy")) is bool else None,
        "simulation_flag": value.get("simulation") if type(value.get("simulation")) is bool else None,
        "queue": {k: queue[k] for k in ("waiting_labels", "dispatching_labels", "uncertain_labels") if type(queue.get(k)) is int},
        "scale": {k: scale[k] for k in ("connected", "fresh") if type(scale.get(k)) is bool},
        "scale_port": scale["port"] if isinstance(scale.get("port"), str) and re.fullmatch(r"COM[1-9]\d{0,3}", scale["port"], re.I) else None,
    }


def windows_snapshot():
    if os.name != "nt":
        return {"probe": "not_windows"}
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = Path(__file__).resolve().parent / "windows" / "probe.ps1"
    output = subprocess.run(
        [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        capture_output=True, check=True, timeout=12, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if len(output.stdout) > 65536:
        raise ValueError("Oversize Windows probe")
    value = json.loads(output.stdout.decode("utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("Invalid Windows probe")
    return value


def write_json(path, value):
    _atomic_file(Path(path), encode(value) + b"\n")


class LoggedTransport:
    def __init__(self, transport, diagnostics):
        self.transport = transport
        self.diagnostics = diagnostics

    def post(self, route, body):
        started = monotonic()
        try:
            response = self.transport.post(route, body)
        except Exception as exc:
            self._record(route, getattr(exc, "code", type(exc).__name__), started)
            raise
        self._record(route, "http_response", started)
        return response

    def _record(self, route, outcome, started):
        try:
            self.diagnostics.record("network", "request", route=route, outcome=outcome,
                                    duration_ms=round((monotonic() - started) * 1000))
        except OSError:
            # A received ACK still needs to be processed if diagnostics cannot write.
            pass
