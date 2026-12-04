"""Dedicated scale-only recording for an owner-approved part."""

from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from threading import Event, RLock, Thread
from time import monotonic
from uuid import uuid4

from field_agent.config import LanguagePreferences, _atomic_file, _limited_read, load_connection, station_lock
from field_agent.ledger import Ledger
from field_agent.production_context import WJClient, normalize_part
from field_agent.protocol import STATION_ID, business_day, encode, event_time, now, timestamp
from field_agent.resources import Resources
from field_agent.transport import Transport
from field_agent.uploader import Uploader
from field_agent.weigh.devices import SerialScale
from field_agent.weigh.scale_protocol import FrameDecoder
from field_agent.weigh.scale_stability import RangeStability
from field_agent.weigh.serial_authority import local_admin_actor
from field_pilot.diagnostics import Diagnostics, LoggedTransport

from .. import VERSION
from ..common import check_legacy_stopped
from .protected_file import require_protected_file


REASON = "weight_count_recorded"
APPROVAL_FILE = "weight-count-approval.json"
TRIAL_DB = "trial-events.sqlite3"
PRODUCTION_DB = "ledger.sqlite3"
PROFILE_FIELDS = {
    "station_id", "part_no", "machine_number", "scale_port", "scale_baudrate", "net_mode",
    "zero_max_g", "stability_g", "language", "label_data_root", "connection_root",
}
MAX_QUANTITY = 9999
MAX_INPUT_GAP = 0.5
MAX_PLAN_AGE = 10.0


class CountError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class CountProfile:
    station_id: str
    part_no: str
    machine_number: int
    scale_port: str
    scale_baudrate: int
    net_mode: str
    zero_max_g: Decimal
    stability_g: Decimal
    language: str
    label_data_root: Path
    connection_root: Path
    digest: str
    approval_path: Path


def _local_path(value, *, file=False):
    path = Path(value)
    if not path.is_absolute() or str(path).startswith(("//", "\\\\")):
        raise CountError("local_path_required")
    for node in (path, *path.parents):
        info = node.lstat()
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise CountError("local_path_required")
    if (file and not path.is_file()) or (not file and not path.is_dir()):
        raise CountError("local_path_required")
    path = path.resolve(strict=True)
    if os.name == "nt":
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) != 3:
            raise CountError("local_path_required")
    return path


def _settings_grams(value, maximum):
    if not isinstance(value, str) or not re.fullmatch(r"\d{1,3}(?:\.\d{1,3})?", value, re.ASCII):
        raise CountError("invalid_profile")
    decimal = Decimal(value)
    if not 0 < decimal <= maximum:
        raise CountError("invalid_profile")
    return decimal


def _one_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise CountError("invalid_profile")
    return result


def load_profile(data, profile_path):
    data = _local_path(data)
    source = _local_path(profile_path, file=True)
    if source.parent != data.parent:
        raise CountError("isolated_data_required")
    require_protected_file(source)
    doc = json.loads(_limited_read(source, 8192).decode("utf-8"), object_pairs_hook=_one_object)
    if not isinstance(doc, dict) or set(doc) != PROFILE_FIELDS:
        raise CountError("invalid_profile")
    part = normalize_part(doc["part_no"])
    if (part is None or not isinstance(doc["station_id"], str) or not STATION_ID.fullmatch(doc["station_id"])
            or type(doc["machine_number"]) is not int or not 1 <= doc["machine_number"] <= 17
            or not isinstance(doc["scale_port"], str) or not re.fullmatch(r"COM[1-9]\d{0,3}", doc["scale_port"], re.ASCII)
            or type(doc["scale_baudrate"]) is not int
            or doc["scale_baudrate"] not in (1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200)
            or not isinstance(doc["net_mode"], str) or not re.fullmatch(r"[A-Z]{2}", doc["net_mode"])
            or doc["language"] not in ("ko", "zh")):
        raise CountError("invalid_profile")
    native = _local_path(doc["label_data_root"])
    connection = _local_path(doc["connection_root"])
    for existing in (native, connection):
        if data.is_relative_to(existing) or existing.is_relative_to(data) or source.is_relative_to(existing):
            raise CountError("isolated_data_required")
    return CountProfile(
        doc["station_id"], part.upper(), doc["machine_number"], doc["scale_port"], doc["scale_baudrate"],
        doc["net_mode"], _settings_grams(doc["zero_max_g"], 100), _settings_grams(doc["stability_g"], 100),
        doc["language"], native, connection, sha256(encode(doc)).hexdigest(), source.with_name(APPROVAL_FILE),
    )


def _approval(profile, *, verify_permissions=False):
    try:
        path = _local_path(profile.approval_path, file=True)
        if verify_permissions:
            require_protected_file(path)
        doc = json.loads(_limited_read(path, 4096).decode("utf-8"), object_pairs_hook=_one_object)
        if (set(doc) == {"profile_sha256", "approved_at", "approver", "reason", "trial_cycle_id"}
                and doc["profile_sha256"] == profile.digest and doc["approver"] and doc["reason"]):
            return doc
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def _native_lock_present(profile):
    try:
        return _local_path(profile.label_data_root / "agent.lock", file=True).stat().st_size > 0
    except (OSError, CountError):
        return False


def verify(data, profile_path):
    profile = load_profile(data, profile_path)
    return {
        "mode": "weight_count_only", "profile_verified": True, "window_open": False,
        "native_lock_present": _native_lock_present(profile),
        "production_approved": _approval(profile, verify_permissions=True) is not None,
    }


def _owner_reason(reason):
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 240 or not reason.strip().isprintable():
        raise CountError("approval_reason_required")
    return reason.strip()


def approve(data, profile_path, reason):
    profile = load_profile(data, profile_path)
    actor, reason = local_admin_actor(data), _owner_reason(reason)
    trial = _local_path(Path(data) / TRIAL_DB, file=True)
    with station_lock(data, existing_only=True), closing(sqlite3.connect(trial.as_uri() + "?mode=ro", uri=True)) as db:
        owner = db.execute("SELECT value FROM meta WHERE key='station_id'").fetchone()
        row = db.execute("""SELECT cycle_id FROM count_measurements WHERE part_no=? AND profile_sha256=?
                            ORDER BY event_seq DESC LIMIT 1""", (profile.part_no, profile.digest)).fetchone()
        if owner != (profile.station_id,) or row is None:
            raise CountError("successful_trial_required")
        _atomic_file(profile.approval_path, encode({
            "profile_sha256": profile.digest, "approved_at": timestamp(), "approver": actor,
            "reason": reason, "trial_cycle_id": row[0],
        }))
        require_protected_file(profile.approval_path, seal_approval=True)
    return {"mode": "weight_count_only", "production_approved": True}


def disable(data, profile_path, reason):
    profile = load_profile(data, profile_path)
    actor, reason = local_admin_actor(data), _owner_reason(reason)
    path = profile.approval_path
    with station_lock(data):
        try:
            _local_path(path, file=True)
        except FileNotFoundError:
            return {"mode": "weight_count_only", "production_approved": False, "archived": False}
        basename = f"weight-count-disabled-{uuid4().hex}"
        archive = path.with_name(basename + ".json")
        receipt = path.with_name(basename + "-reason.json")
        _atomic_file(receipt, encode({"requested_at": timestamp(), "actor": actor, "reason": reason,
                                    "profile_sha256": profile.digest, "approval_archive": archive.name}))
        require_protected_file(receipt, seal_approval=True)
        os.replace(path, archive)
    return {"mode": "weight_count_only", "production_approved": False, "archived": True}


COUNT_SCHEMA = """CREATE TABLE IF NOT EXISTS count_measurements (
    cycle_id TEXT PRIMARY KEY,
    business_date TEXT NOT NULL,
    measured_at TEXT NOT NULL,
    part_no TEXT NOT NULL,
    weight_g TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK(quantity BETWEEN 1 AND 9999),
    profile_sha256 TEXT NOT NULL,
    event_seq INTEGER NOT NULL UNIQUE REFERENCES events(seq)
)"""


class CountRecorder:
    """Record one stable net weight per unload/load cycle in its own ledger."""

    def __init__(self, ledger, profile, *, production=False, send=lambda: None, tick=monotonic, clock=now):
        self.ledger, self.profile, self.production = ledger, profile, production
        self.send, self.tick, self.clock = send, tick, clock
        self.lock = RLock()
        self.decoder = FrameDecoder()
        self.stability = RangeStability(hold_seconds=1.0, tolerance_grams=profile.stability_g)
        self.baseline = self.live_g = self.sample = self.last_input_at = self.input_tick = None
        self.next_cycle = self.plan = None
        self.plan_tick = None
        self.recorded = False
        self.scale_state = "unknown"
        self.stopped = False
        self.day = self.total = self.latest = self.last_work_at = None
        with self.ledger.transaction() as db:
            db.execute(COUNT_SCHEMA)
            db.execute("CREATE INDEX IF NOT EXISTS count_measurements_day ON count_measurements(business_date)")
        with self.ledger.read() as db:
            recent = db.execute("""SELECT weight_g, quantity, measured_at FROM count_measurements
                                   WHERE part_no=? ORDER BY event_seq DESC LIMIT 1""",
                                (self.profile.part_no,)).fetchone()
        if recent:
            self.latest, self.last_work_at = tuple(recent[:2]), recent[2]
        self._day_total()

    def _day_total(self):
        day = business_day(self.clock())
        if self.day != day:
            with self.ledger.read() as db:
                self.total = db.execute("""SELECT coalesce(sum(quantity),0) FROM count_measurements
                                          WHERE business_date=? AND part_no=?""",
                                       (day, self.profile.part_no)).fetchone()[0]
            self.day = day
        return self.total

    def _invalidate(self, state):
        self.stability.reset()
        self.baseline = self.live_g = self.sample = self.next_cycle = self.input_tick = None
        self.scale_state = state

    def scale_lost(self, state):
        with self.lock:
            self._invalidate(state)
            self.decoder = FrameDecoder()

    def set_plan(self, plan):
        with self.lock:
            was_allowed = self._plan_allowed()
            self.plan = plan
            self.plan_tick = self.tick()
            if self.production and was_allowed != self._plan_allowed():
                # A loaded product from an earlier or interrupted lot must
                # never become eligible just because a new plan was fetched.
                self._invalidate(self.scale_state)

    def _plan_allowed(self):
        if not self.production:
            return True
        plan = self.plan
        return (
            bool(plan) and 0 <= self.tick() - self.plan_tick <= MAX_PLAN_AGE
            and plan.get("status") == "current" and plan.get("production_process") == "injection"
            and plan.get("machine_number") == self.profile.machine_number
            and plan.get("business_date") == business_day(self.clock())
            and tuple(plan.get("parts") or ()) == (self.profile.part_no,)
        )

    def feed(self, chunk):
        with self.lock:
            for reading in self.decoder.feed(chunk):
                tick = self.tick()
                if (reading is None or reading.mode != self.profile.net_mode
                        or abs(Decimal(reading.grams)) > Decimal("1000000")):
                    self._invalidate("fault")
                    continue
                if self.input_tick is not None and tick - self.input_tick > MAX_INPUT_GAP:
                    self._invalidate("disconnected")
                self.last_input_at = timestamp(self.clock())
                self.input_tick = tick
                self.scale_state = "connected"
                grams = Decimal(reading.grams)
                self.live_g = grams
                self.sample = None
                stable = self.stability.update(grams, reading.mode, tick)["stable"]
                if not stable:
                    continue
                if abs(grams) <= self.profile.zero_max_g:
                    self.baseline = grams
                    self.next_cycle = None
                    self.recorded = False
                elif (self.baseline is not None and not self.recorded
                      and grams - self.baseline > self.profile.zero_max_g):
                    if self.next_cycle is None:
                        self.next_cycle = str(uuid4())
                    self.sample = (grams - self.baseline, self.last_input_at)

    def _status(self):
        if self.stopped:
            return "blocked"
        if not self._plan_allowed():
            return "plan_wait"
        if self.input_tick is None or self.tick() - self.input_tick > MAX_INPUT_GAP:
            self._invalidate(self.scale_state if self.input_tick is None else "disconnected")
            return "scale_wait"
        if self.recorded:
            return "empty_wait"
        if self.baseline is None:
            return "zero_wait"
        if self.sample is None:
            return "load_wait"
        return "ready"

    def record(self, quantity, cycle_id):
        if type(quantity) is not int or not 1 <= quantity <= MAX_QUANTITY:
            raise CountError("invalid_quantity")
        with self.lock:
            status = self._status()
            if status != "ready":
                raise CountError(status)
            if self.next_cycle != cycle_id:
                raise CountError("cycle_changed")
            grams, measured = self.sample
            day = business_day(event_time(measured))
            self._day_total()
            if day != self.day:
                raise CountError("cycle_changed")
            weight = format(grams.normalize(), "f")
            event = {
                "app": "weigh_label", "type": "weigh.result", "mode": "production" if self.production else "test",
                "app_version": VERSION, "agent_version": VERSION, "config_version": self.profile.digest,
                "occurred_at": measured, "result": "info", "reason": REASON, "part_no": self.profile.part_no,
                "device": "scale",
                "ref": {"cycle_id": self.next_cycle}, "measure": {"value": weight, "unit": "g"},
                "detail": {"work_mode": "weight_count_only", "quantity": quantity, "count_source": "operator"},
            }
            with self.ledger.transaction() as db:
                seq = self.ledger.append(db, event)
                db.execute("INSERT INTO count_measurements VALUES(?,?,?,?,?,?,?,?)", (
                    self.next_cycle, day, measured, self.profile.part_no,
                    weight, quantity, self.profile.digest, seq,
                ))
            self.recorded = True
            self.sample = None
            self.total += quantity
            self.latest = weight, quantity
            self.last_work_at = measured
        self.send()

    def snapshot(self):
        with self.lock:
            status = self._status()
            grams = self.live_g
            if grams is not None and self.baseline is not None:
                grams -= self.baseline
            weight = None if grams is None else format(grams, "f")
            return {"status": status, "weight": weight, "total": self._day_total(), "latest": self.latest,
                    "device": self.scale_state, "candidate": self.next_cycle if status == "ready" else None}



def _cycle_runner(stop, recorder, scale, guard):
    next_guard = 0.0
    try:
        while not stop.is_set():
            tick = monotonic()
            if tick >= next_guard:
                guard()
                next_guard = tick + 1.0
            try:
                recorder.feed(scale.read())
            except OSError:
                recorder.scale_lost("fault")
                stop.wait(0.75)
    except (OSError, ValueError):
        with recorder.lock:
            recorder.stopped = True
        stop.set()
    finally:
        scale.close()


def _plan_runner(stop, recorder, client):
    while not stop.is_set():
        recorder.set_plan(client.current(now()))
        stop.wait(4)


def run(data, profile_path, *, production=False):
    from .count_window import open_window

    profile = load_profile(data, profile_path)
    check_legacy_stopped("weigh_label")
    # existing_only would silently skip a missing lock. A count session must
    # hold the exact lock used by the label replacement for its full lifetime.
    if not _native_lock_present(profile):
        raise CountError("native_lock_missing")
    approved = _approval(profile, verify_permissions=True) if production else None
    if production and not approved:
        raise CountError("production_approval_required")
    connection = load_connection(profile.connection_root) if production else None
    if connection is not None and connection.station_id != profile.station_id:
        raise CountError("station_credential_mismatch")

    stop = Event()
    with station_lock(profile.label_data_root, existing_only=True), station_lock(data):
        check_legacy_stopped("weigh_label")
        ledger_file = Path(data) / (PRODUCTION_DB if production else TRIAL_DB)
        if ledger_file.exists():
            _local_path(ledger_file, file=True)
        with closing(Ledger(ledger_file, profile.station_id)) as ledger:
            diagnostics = Diagnostics(Path(data) / "logs")
            resources = Resources(ledger.path, every=30)
            recorder = CountRecorder(ledger, profile, production=production)
            preferences = LanguagePreferences(data)
            if not preferences.persisted:
                preferences.set(profile.language)

            def guard():
                check_legacy_stopped("weigh_label")
                if production and _approval(profile) != approved:
                    raise CountError("production_approval_required")

            def save(quantity, cycle_id):
                if stop.is_set():
                    raise CountError("blocked")
                guard()
                recorder.record(quantity, cycle_id)

            def heartbeat():
                with recorder.lock:
                    return {
                        "agent_version": VERSION,
                        "apps": [{"app": "weigh_label", "version": VERSION, "mode": "production",
                                  "state": "fault" if recorder.stopped else "running",
                                  "last_work_at": recorder.last_work_at}],
                        "devices": [{"app": "weigh_label", "device": "scale", "state": recorder.scale_state,
                                     "last_input_at": recorder.last_input_at}],
                        "resources": resources.snapshot(),
                        "coverage": "partial",
                    }

            scale = SerialScale(profile.scale_port, profile.scale_baudrate)
            workers = [Thread(target=_cycle_runner, args=(stop, recorder, scale, guard), daemon=True)]
            if connection is not None:
                uploader = Uploader(ledger, LoggedTransport(
                    Transport(connection.server, connection.token, timeout=2), diagnostics,
                ), heartbeat)
                recorder.send = uploader.wake
                workers.extend([
                    Thread(target=_plan_runner, args=(stop, recorder, WJClient(connection)), daemon=True),
                    Thread(target=uploader.run, args=(stop,), daemon=True),
                ])
            for worker in workers:
                worker.start()
            try:
                open_window(profile, preferences, recorder.snapshot, save, production)
            finally:
                stop.set()
                if connection is not None:
                    uploader.wake()
                for worker in workers:
                    worker.join(8)
    return {"mode": "weight_count_only", "production": production, "closed": True}
