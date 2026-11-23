"""Resolve a shadow recipe from local scans and WJ context with explicit side links."""

from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from threading import Event, Lock, Thread
from time import monotonic

from field_agent.protocol import SHANGHAI, business_day, timestamp
from field_agent.production_context import normalize_part
from field_replacement.vision.settings import local_info

from .plan_bindings import describe, part_sides
from .recipe import RecipeError


MAX_SCAN_AGE = timedelta(minutes=30)
SCHEMA = """
CREATE TABLE IF NOT EXISTS vision_context_alert (
  id INTEGER PRIMARY KEY, signature TEXT NOT NULL, barcode_part TEXT NOT NULL, wj_part TEXT NOT NULL,
  opened_at TEXT NOT NULL, acknowledged_at TEXT, acknowledged_by TEXT
)
"""
LATCH = "CREATE TABLE IF NOT EXISTS vision_context_latch (id INTEGER PRIMARY KEY CHECK(id=1), signature TEXT NOT NULL)"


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
        from field_replacement.barcode.part_registry import PartRegistry, rules_for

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
                    or not rule.get("enabled", True) or not normalize_part(rule.get("part_no"))):
                return None
            return {"part": rule["part_no"], "model": str(rule["size"]), "lane": lane}
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
            return None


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
        detail = {"alert_id": str(row["id"]), "barcode_part_no": row["barcode_part"],
                  "wj_part_no": row["wj_part"][:256]}
        if name:
            detail["operator_name"] = name
        self.ledger.append(db, {
            "app": "vision_backcover", "type": "operator.action", "mode": "preview", "result": "info",
            "reason": reason, "occurred_at": timestamp(now), "part_no": row["barcode_part"], "detail": detail,
        })

    def observe(self, barcode_part, wj_parts, now):
        if not barcode_part or not wj_parts:
            return
        wj_part = ", ".join(wj_parts)
        mismatch = barcode_part.casefold() not in {part.casefold() for part in wj_parts}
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
    """Poll WJ off the inspection path, and resolve only locally confirmed recipe bindings."""

    def __init__(self, source, store, journal, client=None, *, now=None, poll_seconds=15, manual_selection=False):
        self.source, self.store, self.journal, self.client = source, store, journal, client
        self.now = now or (lambda: datetime.now(SHANGHAI))
        self.poll_seconds = poll_seconds
        self.manual_selection = manual_selection and source is None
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

    def _active_recipes(self):
        recipes = {}
        for entry in self.store.list_catalog(applied=True):
            key = entry["model_id"], entry["part_id"], entry["active_version"]
            recipes[key] = self.store.get_revision(*key)["recipe"]
        return recipes

    @staticmethod
    def _select(local, recipes):
        if not local:
            return None
        matches = [(*key, side) for key, recipe in recipes.items()
                   if key[0].casefold() == local["model"].casefold()
                   for side in part_sides(recipe, local["part"])]
        return matches[0] if len(matches) == 1 else None

    @staticmethod
    def _plan_details(plan, parts):
        if not plan or plan.get("source") not in {"injection_plan_mes_shots", "assembly_line_plan"}:
            return []
        details = {row["part_no"].casefold(): row for row in plan.get("part_details", ())}
        return [dict(part_no=part, model_name=details.get(part.casefold(), {}).get("model_name")
                     or plan.get("model_name")) for part in parts]

    @staticmethod
    def _link_suggestions(rows, local):
        out = []
        for row in rows:
            if "confirmed" not in row or row["confirmed"]:
                continue
            if row["status"] not in {"ready", "pending"} or not row["side_options"]:
                continue
            # A scanner rule can cross-check its own SKU's model only. Its lane is not the camera side.
            if (local and local["part"].casefold() == row["part_no"].casefold()
                    and local["model"].casefold() != row["model_id"].casefold()):
                continue
            if normalize_part(row["part_no"]) != row["part_no"]:
                continue
            out.append(row)
        return out

    def _managed_selection(self, rows, local, recipes, source, configured):
        original = self._select(local, recipes)
        if local:
            row = next((item for item in rows if item["part_no"].casefold() == local["part"].casefold()), None)
            if row is None:
                return original, {}, None, "ready" if original else "unregistered"
            if row["status"] in {"ready", "pending"}:
                if row["model_id"].casefold() != local["model"].casefold():
                    return None, {}, None, "unregistered"
                selected = (row["model_id"], row["part_id"], row["version"], row["side"]) if row["status"] == "ready" else None
                return selected, {}, row["model_name"], row["status"]
            # Earlier servers may omit model metadata even for a part explicitly sealed in a recipe.
            if not row["model_name"] and original:
                return original, {}, None, "ready"
            return None, {}, None, row["status"]

        if not rows:
            return None, {}, None, "plan_unavailable" if configured else "manual" if self.manual_selection else "waiting"
        statuses = {row["status"] for row in rows}
        if not self.manual_selection or source == "assembly_line_plan":
            # A line schedule describes candidates, not the unit at the camera.
            if "ready" in statuses:
                return None, {}, None, "waiting"
        elif statuses <= {"ready", "pending"} and "pending" in statuses:
            return None, {}, None, "pending"
        if statuses != {"ready"}:
            status = "ambiguous" if len(statuses) > 1 else next(iter(statuses))
            return None, {}, None, status
        keys = {(row["model_id"], row["part_id"], row["version"]) for row in rows}
        names = {row["model_name"].casefold() for row in rows}
        sides = {row["side"]: row["part_no"] for row in rows}
        if len(keys) != 1 or len(names) != 1 or len(sides) != len(rows):
            return None, {}, None, "ambiguous"
        key = next(iter(keys))
        slots = {slot: sides[config["side"]] for slot, config in recipes[key]["slots"].items() if config["side"] in sides}
        return (*key, None), slots, rows[0]["model_name"], "ready"

    def state(self):
        now = self.now()
        local = self.source.current(now) if self.source else None
        barcode_part = None if local is None else local["part"]
        plan, day, read_at = self._wj
        if day != business_day(now) or monotonic() - read_at > self.poll_seconds * 2:
            plan = None
        wj_parts = plan["parts"] if plan else ()
        source = plan.get("source") if plan else None
        details = self._plan_details(plan, wj_parts)
        recipes = self._active_recipes()
        names = {row["model_name"] for row in details if row["model_name"]}
        lookup_plan_bindings = getattr(self.store, "plan_bindings", None)
        bindings = lookup_plan_bindings(names) if names and lookup_plan_bindings else ()
        rows = describe(details, recipes, bindings)
        binding_source = getattr(self.client, "binding", None)
        station_binding = binding_source() if binding_source and not (plan or {}).get("production_process") else (plan or {})
        selected, slot_parts, selected_wj_model, inspection_status = self._managed_selection(
            rows, local, recipes, source, station_binding.get("production_process"))
        model_id, part_id, recipe_version, side = selected or (None, None, None, None)
        alert = None
        error = None
        try:
            self.journal.observe(barcode_part, wj_parts, now)
            alert = self.journal.active()
        except (OSError, sqlite3.Error):
            error = "context_log_unavailable"
        status = ("unavailable" if not wj_parts else "unselected" if not barcode_part
                  else "match" if barcode_part.casefold() in {part.casefold() for part in wj_parts} else "mismatch")
        return {"status": status, "barcode_part": barcode_part, "wj_parts": list(wj_parts),
                "wj_part": ", ".join(wj_parts) or None, "model_id": model_id,
                "manual_selection": inspection_status == "manual", "inspection_status": inspection_status,
                "production_process": station_binding.get("production_process"),
                "machine_number": station_binding.get("machine_number"),
                "assembly_line": station_binding.get("assembly_line"), "source": source,
                "wj_model_name": plan.get("model_name") if plan else None, "wj_components": rows,
                "slot_parts": slot_parts, "selected_wj_model": selected_wj_model,
                "binding_suggestions": self._link_suggestions(rows, local),
                "part_id": part_id, "recipe_version": recipe_version, "side": side, "alert": alert,
                "alert_id": alert["id"] if alert else None, "acknowledged": status == "mismatch" and not alert and not error,
                "error": error}

    def confirm_binding(self, values, actor):
        state = self.state()
        match = next((row for row in state["binding_suggestions"] if
                      all(values.get(field) == row[field] for field in
                          ("model_name", "part_no", "model_id", "part_id", "version"))), None)
        side = values.get("side")
        if type(values.get("version")) is not int or match is None or side not in {option["side"] for option in match["side_options"]}:
            raise RecipeError("The current WJ plan changed or the side was not selected")
        key = match["model_id"], match["part_id"], match["version"]
        self.store.confirm_plan_binding(key, match["model_name"], match["part_no"], side, actor)
        return self.state()

    def acknowledge(self, alert_id, actor):
        name = actor if isinstance(actor, str) else getattr(actor, "name", None) or getattr(actor, "actor", None)
        self.journal.acknowledge(alert_id, name, self.now())
        return self.state()

    def record_preview(self, decision, part_number):
        result = decision["result"]
        verdict = result["overall"]
        items = {key: {field: value[field] for field in ("status", "reason") if field in value}
                 for key, value in list(result.get("items", {}).items())[:12]}
        with self.journal.ledger.transaction() as db:
            self.journal.ledger.append(db, {
                "app": "vision_backcover", "type": "vision.cycle", "mode": "preview",
                "result": {"OK": "ok", "NG": "ng"}.get(verdict, "info"),
                "reason": "vision_preview_completed", "occurred_at": timestamp(self.now()),
                "part_no": part_number or None, "ref": {"source_key": f"preview:{decision['record_id']}"},
                "detail": {"slot": result["slot"], "capture_source": "imported", "items": items},
            })
