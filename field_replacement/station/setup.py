"""Versioned PC setup. Module binaries, native settings and tokens are separate."""

from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3

from field_agent.protocol import STATION_ID


MODULES = ("barcode", "vision", "weigh", "companion")
PRESETS = {
    "barcode": ("barcode",), "vision": ("vision",), "vision_barcode": ("vision", "barcode"),
    "weigh": ("weigh",), "vision_weigh": ("vision", "weigh"), "custom": (),
}
DB_NAME = "station-setup.sqlite3"
DEFAULT_DEVICES = {"scanner_a": "", "scanner_b": "", "reader": "", "slots": [], "printer": "", "scale": ""}
PORT = re.compile(r"COM[1-9][0-9]{0,3}", re.ASCII | re.IGNORECASE)
SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", re.ASCII)
DEFAULT_SETUP = {"revision": 0, "station_id": "", "preset": "barcode", "modules": [],
                 "language": "zh", "devices": DEFAULT_DEVICES, "mapping": {}}


class SetupError(ValueError):
    pass


def text_field(value, maximum=120, *, required=False):
    if not isinstance(value, str):
        raise SetupError("invalid_text")
    value = value.strip()
    if len(value) > maximum or (required and not value) or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise SetupError("invalid_text")
    return value


def normalize_devices(values):
    if not isinstance(values, dict) or values.keys() - DEFAULT_DEVICES.keys():
        raise SetupError("invalid_devices")
    result = {}
    for name in ("scanner_a", "scanner_b", "reader", "scale", "printer"):
        value = text_field(values.get(name, ""))
        if value and name in ("scanner_a", "scanner_b") and not PORT.fullmatch(value):
            raise SetupError("invalid_com")
        result[name] = value.upper() if PORT.fullmatch(value) else value
    ports = [val.upper() for key, val in result.items() if key != "printer" and PORT.fullmatch(val)]
    if len(ports) != len(set(ports)):
        raise SetupError("duplicate_com")
    slots = values.get("slots", [])
    if not isinstance(slots, list) or len(slots) > 12:
        raise SetupError("invalid_slots")
    result["slots"] = []
    for row in slots:
        if not isinstance(row, dict) or set(row) != {"id", "side", "serial"}:
            raise SetupError("invalid_slots")
        name, side, serial = (text_field(row[key], 64) for key in ("id", "side", "serial"))
        if not SLUG.fullmatch(name) or (side and not SLUG.fullmatch(side)):
            raise SetupError("invalid_slots")
        result["slots"].append({"id": name, "side": side, "serial": serial})
    names = [r["id"].casefold() for r in result["slots"]]
    serials = [r["serial"].casefold() for r in result["slots"] if r["serial"]]
    if len(names) != len(set(names)) or len(serials) != len(set(serials)):
        raise SetupError("invalid_slots")
    return result


def setup_values(values, available):
    station = text_field(values.get("station_id", ""), 64, required=True)
    if not STATION_ID.fullmatch(station):
        raise SetupError("invalid_station")
    preset = values.get("preset")
    if preset not in tuple(PRESETS):
        raise SetupError("invalid_preset")
    language = values.get("language")
    if language not in ("ko", "zh"):
        raise SetupError("invalid_language")
    selected = values.get("modules", list(PRESETS[preset]))
    if not isinstance(selected, list) or any(not isinstance(name, str) or name not in MODULES for name in selected):
        raise SetupError("invalid_modules")
    modules = set(selected)
    required = set(PRESETS[preset])
    if (not modules or not modules <= available or not required <= modules
            or (preset != "custom" and modules - required - ({"companion"} if "vision" in required else set()))):
        raise SetupError("modules_unavailable")
    devices = normalize_devices(values.get("devices", {}))
    mapping = values.get("mapping", {})
    slots = {slot["id"] for slot in devices["slots"]}
    if (not isinstance(mapping, dict) or any(lane not in ("A", "B", "W") or slot not in slots
                                             for lane, slot in mapping.items() if isinstance(slot, str))
            or any(not isinstance(slot, str) for slot in mapping.values())):
        raise SetupError("invalid_mapping")
    return {"station_id": station, "preset": preset, "modules": [m for m in MODULES if m in modules],
            "language": language, "devices": devices, "mapping": mapping}


def iso_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class SetupStore:
    def __init__(self, directory, available):
        self.path = Path(directory) / DB_NAME
        self.available = set(available)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS setup_revision (
                id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, payload TEXT NOT NULL, reason TEXT NOT NULL,
                restored_from INTEGER
            )""")
            db.commit()

    @staticmethod
    def _current(db):
        row = db.execute("SELECT id,payload FROM setup_revision ORDER BY id DESC LIMIT 1").fetchone()
        return ({"revision": row[0], **json.loads(row[1])} if row else
                {**DEFAULT_SETUP, "devices": {**DEFAULT_DEVICES, "slots": []}, "mapping": {}})

    def read(self):
        with closing(sqlite3.connect(self.path)) as db:
            return self._current(db)

    def put(self, values, expected, reason, restored_from=None):
        reason = text_field(reason, 240, required=True)
        config = setup_values(values, self.available)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = self._current(db)
            if type(expected) is not int or current["revision"] != expected:
                raise SetupError("stale_setup")
            if current["station_id"] and current["station_id"] != config["station_id"]:
                raise SetupError("station_fixed")
            rev = db.execute("INSERT INTO setup_revision(created_at,payload,reason,restored_from) VALUES(?,?,?,?)",
                             (iso_now(), json.dumps(config, ensure_ascii=False, sort_keys=True), reason, restored_from)).lastrowid
        return {"revision": rev, **config}

    def restore(self, target, expected, reason):
        if type(target) is not int or target <= 0:
            raise SetupError("invalid_revision")
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT payload FROM setup_revision WHERE id=?", (target,)).fetchone()
        if row is None:
            raise SetupError("invalid_revision")
        return self.put(json.loads(row[0]), expected, reason, restored_from=target)

    def history(self):
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute("SELECT id,created_at,payload,reason,restored_from FROM setup_revision ORDER BY id DESC LIMIT 20")
            return [{"revision": rev, "at": at, "preset": json.loads(payload)["preset"], "reason": reason,
                     "restored_from": source} for rev, at, payload, reason, source in rows]

    def backup(self, target):
        target = Path(target)
        if target.exists():
            raise SetupError("backup_exists")
        with closing(sqlite3.connect(self.path)) as source, closing(sqlite3.connect(target)) as backup:
            source.backup(backup)
