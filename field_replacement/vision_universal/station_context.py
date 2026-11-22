"""Select a shadow recipe with a read-only barcode source and advisory WJ context."""

from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
from http.client import HTTPException
import json
from pathlib import Path
import re
import sqlite3
from threading import Event, Lock, Thread
from time import monotonic
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

from field_agent.protocol import CONTRACT, SHANGHAI, business_day, timestamp
from field_agent.transport import DeliveryError, _NoRedirect, _json_response, normalize_server_url
from field_replacement.barcode.part_registry import PartRegistry, rules_for
from field_replacement.vision.settings import local_info

from .recipe import RecipeError


CONTEXT_PATH = "/api/field/v1/production-context/"
MAX_SCAN_AGE = timedelta(minutes=30)
PART_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", re.ASCII)
SCHEMA = """
CREATE TABLE IF NOT EXISTS vision_context_alert (
  id INTEGER PRIMARY KEY, signature TEXT NOT NULL, barcode_part TEXT NOT NULL, wj_part TEXT NOT NULL,
  opened_at TEXT NOT NULL, acknowledged_at TEXT, acknowledged_by TEXT
)
"""
LATCH = "CREATE TABLE IF NOT EXISTS vision_context_latch (id INTEGER PRIMARY KEY CHECK(id=1), signature TEXT NOT NULL)"


def _part(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if PART_PATTERN.fullmatch(value) else None


def _bounded(path, cap):
    local_info(path)
    with path.open("rb") as source:
        data = source.read(cap + 1)
    if len(data) > cap:
        raise RecipeError("Local source metadata is too large")
    return data


class BarcodeSource:
    """Read the newest accepted scan against the same PC's current part rules."""

    def __init__(self, legacy_root, barcode_data, lane=None):
        self.root = Path(legacy_root)
        self.barcode_data = Path(barcode_data)
        if lane not in (None, "A", "B"):
            raise RecipeError("Select scanner A, B or both")
        self.lane = lane
        self._cached_catalog = None
        self._lock = Lock()

    def _rules(self):
        config = self.root / "config.json"
        raw = _bounded(config, 256 * 1024)
        registry_revision, overrides = PartRegistry(self.barcode_data).read()
        identity = sha256(raw).digest(), registry_revision
        with self._lock:
            if self._cached_catalog is None or self._cached_catalog[0] != identity:
                config = json.loads(raw.decode("utf-8-sig"))["barcode"]
                self._cached_catalog = identity, rules_for(config, overrides)
            return self._cached_catalog[1]

    def current(self, now):
        path = self.root / "data" / "barcodes.db"
        try:
            local_info(path.parent, directory=True)
            local_info(path)
            since = max(now - MAX_SCAN_AGE, datetime.fromisoformat(business_day(now) + "T08:00:00").replace(tzinfo=SHANGHAI))
            values = [since.astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M:%S"),
                      now.astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")]
            lane_filter = " AND scanner=?" if self.lane else ""
            if self.lane:
                values.append(self.lane)
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", timeout=.15, uri=True)) as conn:
                recent = conn.execute(
                    "SELECT barcode, product_size, scanner FROM barcodes WHERE id > "
                    "(SELECT COALESCE(MAX(id), 0)-1000 FROM barcodes) "
                    "AND time>=? AND time<=? AND status IN ('ok','정상') "
                    "AND scanner IN ('A','B')" + lane_filter + " ORDER BY id DESC LIMIT 1", values
                ).fetchone()
            if not recent:
                return None
            code, recorded_model, lane = recent
            rule = self._rules().get_part_rule(code)
            if (not rule or str(rule.get("size")) != str(recorded_model)
                    or not rule.get("enabled", True) or not _part(rule.get("part_no"))):
                return None
            return {"part": rule["part_no"], "model": str(rule["size"]), "lane": lane}
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
            return None


class WJClient:
    def __init__(self, connection):
        self.origin = normalize_server_url(connection.server)
        self.station_id = connection.station_id
        self.authorization = "WJField " + connection.token
        self.opener = build_opener(ProxyHandler({}), _NoRedirect())

    def current(self, now):
        request = Request(self.origin + CONTEXT_PATH, headers={
            "Accept": "application/json", "Authorization": self.authorization,
        }, method="GET")
        try:
            with self.opener.open(request, timeout=1.5) as response:
                data = _json_response(response)
        except (URLError, OSError, HTTPException, DeliveryError, ValueError):
            return None
        if (data.get("station_id") != self.station_id or data.get("contract") != CONTRACT
                or data.get("business_date") != business_day(now) or data.get("status") != "current"
                or data.get("source") != "injection_plan_mes_shots"):
            return None
        return _part(data.get("part_no"))


def _alert(row):
    return {"id": str(row["id"]), "barcode_part": row["barcode_part"], "wj_part": row["wj_part"],
            "acknowledged": bool(row["acknowledged_at"])}


class ComparisonJournal:
    """The companion's existing v1 ledger owns event sequence and delivery."""

    def __init__(self, ledger):
        self.ledger = ledger
        with ledger.transaction() as db:
            db.execute(SCHEMA)
            db.execute(LATCH)

    def _event(self, db, row, now, reason, name=None):
        detail = {"alert_id": str(row["id"]), "barcode_part_no": row["barcode_part"], "wj_part_no": row["wj_part"]}
        if name:
            detail["operator_name"] = name
        self.ledger.append(db, {
            "app": "vision_backcover", "type": "operator.action", "mode": "preview", "result": "info",
            "reason": reason, "occurred_at": timestamp(now), "part_no": row["barcode_part"], "detail": detail,
        })

    def observe(self, barcode_part, wj_part, now):
        if not barcode_part or not wj_part:
            return
        mismatch = barcode_part.casefold() != wj_part.casefold()
        signature = json.dumps([business_day(now), barcode_part.upper(), wj_part.upper()]) if mismatch else ""
        with self.ledger.read() as db:
            previous = db.execute("SELECT signature FROM vision_context_latch WHERE id=1").fetchone()
            if (previous[0] if previous else "") == signature:
                return
        with self.ledger.transaction() as db:
            previous = db.execute("SELECT signature FROM vision_context_latch WHERE id=1").fetchone()
            if (previous[0] if previous else "") == signature:
                return
            db.execute("INSERT OR REPLACE INTO vision_context_latch VALUES(1,?)", (signature,))
            if signature:
                oid = db.execute(
                    "INSERT INTO vision_context_alert(signature,barcode_part,wj_part,opened_at) VALUES(?,?,?,?)",
                    (signature, barcode_part, wj_part, timestamp(now)),
                ).lastrowid
                row = db.execute("SELECT * FROM vision_context_alert WHERE id=?", (oid,)).fetchone()
                self._event(db, row, now, "wj_part_mismatch")

    def active(self):
        with self.ledger.read() as db:
            row = db.execute("SELECT * FROM vision_context_alert WHERE acknowledged_at IS NULL ORDER BY id LIMIT 1").fetchone()
            return _alert(row) if row else None

    def acknowledge(self, alert_id, name, now):
        if (not isinstance(alert_id, (int, str)) or not str(alert_id).isdigit() or len(str(alert_id)) > 16
                or not isinstance(name, str) or not name.strip() or len(name) > 100 or not name.isprintable()):
            raise RecipeError("Record the displayed alert and your name")
        with self.ledger.transaction() as db:
            row = db.execute("SELECT * FROM vision_context_alert WHERE id=?", (int(alert_id),)).fetchone()
            if row is None:
                raise RecipeError("The displayed alert is unavailable")
            if not row["acknowledged_at"]:
                db.execute("UPDATE vision_context_alert SET acknowledged_at=?,acknowledged_by=? WHERE id=?",
                           (timestamp(now), name.strip(), int(alert_id)))
                self._event(db, row, now, "wj_part_acknowledged", name.strip())


class StationContext:
    """WJ polling stays off the inspection request path and never selects a recipe."""

    def __init__(self, source, store, journal, client=None, *, now=None, poll_seconds=15):
        self.source, self.store, self.journal, self.client = source, store, journal, client
        self.now = now or (lambda: datetime.now(SHANGHAI))
        self.poll_seconds = poll_seconds
        self._wj = None, None, 0.0
        self._stop = Event()
        self._thread = None

    def _poll(self):
        while not self._stop.is_set():
            moment = self.now()
            self._wj = self.client.current(moment), business_day(moment), monotonic()
            self._stop.wait(self.poll_seconds)

    def start(self):
        if self.client is not None:
            self._thread = Thread(target=self._poll, daemon=True, name="vision-wj-context")
            self._thread.start()

    def close(self):
        self._stop.set()
        if self._thread:
            self._thread.join(2)

    def _select(self, local):
        matches = []
        if local:
            for entry in self.store.list_catalog(applied=True):
                if entry["model_id"].casefold() != local["model"].casefold():
                    continue
                key = entry["model_id"], entry["part_id"], entry["active_version"]
                revision = self.store.get_revision(*key)
                for binding in revision["recipe"]["parts"]:
                    if binding["number"].casefold() == local["part"].casefold():
                        matches.append((*key, binding["side"]))
        return matches[0] if len(matches) == 1 else (None, None, None, None)

    def state(self):
        now = self.now()
        local = self.source.current(now) if self.source else None
        barcode_part = None if local is None else local["part"]
        wj_part, day, read_at = self._wj
        if day != business_day(now) or monotonic() - read_at > self.poll_seconds * 2:
            wj_part = None
        model_id, part_id, recipe_version, side = self._select(local)
        alert = None
        error = None
        try:
            self.journal.observe(barcode_part, wj_part, now)
            alert = self.journal.active()
        except (OSError, sqlite3.Error):
            error = "context_log_unavailable"
        status = ("unavailable" if not wj_part else "unselected" if not barcode_part
                  else "match" if wj_part.casefold() == barcode_part.casefold() else "mismatch")
        return {"status": status, "barcode_part": barcode_part, "wj_part": wj_part, "model_id": model_id,
                "part_id": part_id, "recipe_version": recipe_version, "side": side, "alert": alert,
                "alert_id": alert["id"] if alert else None, "acknowledged": status == "mismatch" and not alert and not error,
                "error": error}

    def acknowledge(self, alert_id, actor):
        name = actor if isinstance(actor, str) else getattr(actor, "name", None) or getattr(actor, "actor", None)
        self.journal.acknowledge(alert_id, name, self.now())
        return self.state()
