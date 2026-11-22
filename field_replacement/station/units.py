"""Read native ledgers and link independently recorded inspection stages."""

from collections import defaultdict
from contextlib import closing
from datetime import timedelta
from hashlib import sha256
import json
import sqlite3

from field_agent.protocol import event_time, timestamp


MODULE_LEDGER = {
    "barcode": "field-events.sqlite3", "weigh": "field-events.sqlite3",
    "vision": "station-vision-events.sqlite3", "companion": "vision-events.sqlite3",
}
STAGES = {
    "scan.recorded", "weigh.result", "label.reserved", "label.dispatched", "label.reread", "vision.cycle",
}
WINDOW = timedelta(seconds=12)
SETTLE = timedelta(seconds=18)


def _reader(path):
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.15)


def _identity(*values):
    return sha256("\0".join(str(value) for value in values).encode("utf-8")).hexdigest()


def _stage(event):
    return {"module": event["module"], "stage": event["type"], "status": event["result"],
            "reason": event["reason"], "at": event["occurred_at"]}


def _row(event):
    return {"key": _identity(event["database_id"], event["seq"]), "part_no": event.get("part_no"),
            "serial": event.get("serial"), "lane": event.get("device"), "status": event["result"],
            "stages": [_stage(event)]}


def _ref(event):
    return event.get("ref", {})


def _detail(event):
    return event.get("detail", {})


def link_units(events, mapping, now):
    """Use native job/cycle IDs and a mutual, settled scan/capture match."""
    anchors, vision, jobs, cycles = [], [], {}, {}
    for event in events:
        kind = event["type"]
        db = event["database_id"]
        refs = _ref(event)
        if kind == "scan.recorded":
            anchors.append((_row(event), event, event.get("device")))
        elif kind == "weigh.result" and refs.get("cycle_id"):
            cycles[(db, refs["cycle_id"])] = event
        elif kind == "label.reserved" and refs.get("job_id"):
            key = (db, refs["job_id"])
            item = _row(event)
            item.update(key=_identity(*key), lane="W")
            cycle = cycles.get((db, refs.get("cycle_id")))
            if cycle:
                item["stages"].insert(0, _stage(cycle))
            jobs[key] = item, event, "W"
            anchors.append(jobs[key])
        elif kind in ("label.reread", "label.dispatched"):
            ids = [refs["job_id"]] if refs.get("job_id") else _detail(event).get("job_ids", [])
            found = [jobs[(db, key)][0] for key in ids if (db, key) in jobs]
            for item in found:
                item["stages"].append(_stage(event))
                if event["result"] in ("ng", "error") or item["status"] == "info":
                    item["status"] = event["result"]
            if not found and kind == "label.reread":
                row = _row(event)
                row["status"] = "held"
                anchors.append((row, event, None))
        elif kind == "vision.cycle" and event["module"] == "vision":
            vision.append(event)
    candidates = defaultdict(list)
    reverse = defaultdict(list)
    for vi, capture in enumerate(vision):
        slot = _detail(capture).get("slot")
        part = (capture.get("part_no") or "").upper()
        reference = _ref(capture).get("unit_key")
        for index, (item, anchor, lane) in enumerate(anchors):
            if (not slot or mapping.get(lane) != slot or not part
                    or part != (item["part_no"] or "").upper()
                    or anchor.get("mode") not in ("production", "test")
                    or capture.get("mode") != anchor.get("mode")
                    or anchor.get("result") in ("ng", "error")):
                continue
            exact = reference == item["key"] if reference else False
            moment = event_time(capture["occurred_at"])
            timed = (not reference and _detail(capture).get("capture_source") == "live"
                     and timedelta(0) <= moment - event_time(anchor["occurred_at"]) <= WINDOW
                     and moment <= now - SETTLE)
            if exact or timed:
                candidates[vi].append(index)
                reverse[index].append(vi)
    links = []
    for vi, capture in enumerate(vision):
        matches = candidates[vi]
        if len(matches) == 1 and len(reverse[matches[0]]) == 1:
            row, anchor, lane = anchors[matches[0]]
            row["stages"].append(_stage(capture))
            if capture["result"] in ("ng", "error") and row["status"] not in ("ng", "error"):
                row["status"] = capture["result"]
            links.append((row["key"], anchor, capture))
        else:
            row = _row(capture)
            row["status"] = "held"
            row["stages"][0]["reason"] = "ambiguous_link" if matches else "no_confirmed_link"
            anchors.append((row, capture, None))
    covered_cycles = {(db, _ref(event).get("cycle_id")) for (db, _), (_, event, _) in jobs.items()}
    for key, event in cycles.items():
        if key not in covered_cycles:
            anchors.append((_row(event), event, "W"))
    rows = [item for item, _, _ in anchors]
    return sorted(rows, key=lambda row: row["stages"][-1]["at"], reverse=True), links


class UnitJournal:
    def __init__(self, ledger):
        self.ledger = ledger
        with ledger.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS station_source_event (
                module TEXT, database_id TEXT, seq INTEGER, at TEXT, payload TEXT,
                PRIMARY KEY(module,database_id,seq)
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS station_source_time ON station_source_event(at)")
            db.execute("CREATE TABLE IF NOT EXISTS station_link (key TEXT PRIMARY KEY)")
            db.execute("""CREATE TABLE IF NOT EXISTS station_source_cursor (
                module TEXT, database_id TEXT, seq INTEGER, PRIMARY KEY(module,database_id)
            )""")

    def _read_new(self, module, path):
        with closing(_reader(path)) as source:
            database = source.execute("SELECT value FROM meta WHERE key='database_id'").fetchone()[0]
            with self.ledger.read() as db:
                cursor = db.execute("SELECT seq FROM station_source_cursor WHERE module=? AND database_id=?",
                                    (module, database)).fetchone()
            if cursor is None:
                last = source.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0]
                after = max(0, last - 160)
            else:
                after = cursor[0]
            rows = source.execute("SELECT seq,occurred_at,payload FROM events WHERE seq>? ORDER BY seq LIMIT 200",
                                  (after,)).fetchall()
        if rows:
            with self.ledger.transaction() as db:
                db.executemany("INSERT OR IGNORE INTO station_source_event VALUES(?,?,?,?,?)",
                               [(module, database, seq, at, payload) for seq, at, payload in rows])
                db.execute("INSERT OR REPLACE INTO station_source_cursor VALUES(?,?,?)", (module, database, rows[-1][0]))

    def update(self, modules, mapping, now):
        for module, entry in modules.items():
            try:
                self._read_new(module, entry["data"] / MODULE_LEDGER[module])
            except (OSError, sqlite3.Error, ValueError, TypeError):
                continue
        with self.ledger.transaction() as db:
            db.execute("DELETE FROM station_source_event WHERE at<?", (timestamp(now - timedelta(days=2)),))
            source = db.execute("""SELECT module,database_id,seq,payload FROM (
                SELECT module,database_id,seq,payload,at FROM station_source_event
                WHERE at>=? ORDER BY at DESC,module,seq DESC LIMIT 1200
            ) ORDER BY at,module,seq""", (timestamp(now - timedelta(hours=4)),)).fetchall()
        events = [{**json.loads(value), "module": module, "database_id": database, "seq": seq}
                  for module, database, seq, value in source]
        rows, links = link_units([event for event in events if event["type"] in STAGES], mapping, now)
        for unit_key, anchor, capture in links:
            link_key = _identity(unit_key, capture["database_id"], capture["seq"])
            with self.ledger.transaction() as db:
                if db.execute("INSERT OR IGNORE INTO station_link VALUES(?)", (link_key,)).rowcount:
                    self.ledger.append(db, {
                        "type": "operator.action", "app": anchor["app"], "mode": anchor["mode"],
                        "result": "info", "reason": "station_unit_linked", "occurred_at": capture["occurred_at"],
                        "part_no": anchor.get("part_no"), "ref": {"unit_key": unit_key},
                        "detail": {"source_event": f"{anchor['database_id']}:{anchor['seq']}",
                                   "vision_event": f"{capture['database_id']}:{capture['seq']}"},
                    })
        latest = {}
        for event in events:
            module = event["module"]
            if event["type"] not in STAGES:
                continue
            fields = {key: event.get(key) for key in
                      ("result", "part_no", "serial", "reason", "device", "measure", "occurred_at", "mode", "type")}
            if module == "barcode":
                previous = latest.get(module, {}).get("lanes", {})
                if event.get("device") in ("A", "B"):
                    fields["lanes"] = {**previous, event["device"]: fields.copy()}
            elif module == "vision":
                fields["items"] = _detail(event).get("items", {})
            latest[module] = fields
        return rows[:40], latest
