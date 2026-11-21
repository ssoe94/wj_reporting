"""Version part settings locally while keeping captured rules as fallback."""

import json
import re
import sqlite3
from contextlib import closing

from field_agent.barcode_logic import BarcodeRules
from field_agent.protocol import timestamp


class RegistryError(ValueError):
    pass


class ManagedBarcodeRules(BarcodeRules):
    """Apply explicit rules by longest configured part; disable without fallback."""

    def __init__(self, config, overrides):
        super().__init__(config)
        base = {rule["part_no"]: dict(rule) for rule in reversed(self.part_rules)}
        base.update(overrides)
        self.part_rules = sorted(base.values(), key=lambda row: len(row["part_no"]), reverse=True)
        self.any_scanner_parts.difference_update(overrides)

    def get_part_rule(self, barcode):
        code = self.normalize_barcode(barcode)
        for row in self.part_rules:
            if code.startswith(row["part_no"]):
                return row if row.get("enabled", True) else None
        return None

    def is_any_scanner_group(self, product_group):
        return any(row.get("enabled", True) and row.get("group") == product_group
                   and (row.get("scanner") == "ANY" or row["part_no"] in self.any_scanner_parts)
                   for row in self.part_rules)


def rules_for(config, overrides):
    return ManagedBarcodeRules(config, overrides) if overrides else BarcodeRules(config)


def catalog_rows(config, overrides):
    rows = {row["part_no"]: dict(row, enabled=True) for row in reversed(BarcodeRules(config).part_rules)}
    rows.update(overrides)
    return sorted(rows.values(), key=lambda row: (row["size"], row["part_no"]))


def validate_change(config, overrides, action, *, part_no, model, scanner, enabled):
    prior = {row["part_no"]: row for row in catalog_rows(config, overrides)}
    part = str(part_no).strip().upper()
    model = str(model).strip()
    scanner = str(scanner).strip().upper()
    allowed_lengths = {len(part_number) for part_number in prior}
    if (not re.fullmatch(r"[A-Z0-9]+", part, re.ASCII) or len(part) not in allowed_lengths
            or not any(part.startswith(value.strip().upper()) for value in config["prefixes"])):
        raise RegistryError("part_format")
    if action == "add":
        if part in prior:
            raise RegistryError("part_duplicate")
        if any(part.startswith(other) or other.startswith(part) for other in prior):
            raise RegistryError("part_duplicate")
    elif action != "edit" or part not in prior:
        raise RegistryError("part_missing")
    groups = [group for group, sizes in config["size_groups"].items() if model in sizes]
    if len(groups) != 1 or model not in config["allowed_sizes"]:
        raise RegistryError("part_model")
    if scanner not in ("A", "B") and not (part in prior and scanner == "ANY" and prior[part]["scanner"] == "ANY"):
        raise RegistryError("part_lane")
    if type(enabled) is not bool:
        raise RegistryError("part_format")
    return {"part_no": part, "size": model, "group": groups[0], "scanner": scanner, "enabled": enabled}


def validate_reason(value):
    reason = str(value or "").strip()
    if not 1 <= len(reason) <= 240 or any(ord(char) < 32 for char in reason):
        raise RegistryError("part_reason")
    return reason


class PartRegistry:
    """Local settings and backups share an atomic revision on a separate SQLite file."""

    def __init__(self, directory):
        self.path = directory / "barcode-part-registry.sqlite3"
        if self.path.is_symlink():
            raise RegistryError("part_store")
        if self.path.exists():
            self.read()

    def _open(self, read_only=False):
        if read_only:
            return sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=0.5)
        return sqlite3.connect(self.path, timeout=0.5)

    def read(self):
        if not self.path.exists():
            return 0, {}
        with closing(self._open(read_only=True)) as conn:
            schema = conn.execute("SELECT 1 FROM sqlite_master WHERE name='part_revisions'").fetchone()
            if not schema:
                return 0, {}
            row = conn.execute("SELECT id, after_config FROM part_revisions ORDER BY id DESC LIMIT 1").fetchone()
            return (row[0], json.loads(row[1])) if row else (0, {})

    def history(self):
        revision, _ = self.read()
        if not revision:
            return []
        with closing(self._open(read_only=True)) as conn:
            return conn.execute(
                "SELECT id, changed_at, kind, part_no, reason FROM part_revisions ORDER BY id DESC LIMIT 100"
            ).fetchall()

    def snapshots(self, revision):
        with closing(self._open(read_only=True)) as conn:
            row = conn.execute(
                "SELECT base_config, before_config, after_config FROM part_revisions WHERE id=?", (revision,),
            ).fetchone()
        if not row:
            raise RegistryError("part_missing")
        return tuple(json.loads(value) for value in row)

    def apply(self, config, expected_revision, reason, *, kind, values=None, restore_revision=None):
        reason = validate_reason(reason)
        with closing(self._open()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("""CREATE TABLE IF NOT EXISTS part_revisions (
                id INTEGER PRIMARY KEY, changed_at TEXT NOT NULL, kind TEXT NOT NULL, part_no TEXT NOT NULL,
                reason TEXT NOT NULL, base_config TEXT NOT NULL, before_config TEXT NOT NULL, after_config TEXT NOT NULL
            )""")
            current = conn.execute("SELECT id, after_config FROM part_revisions ORDER BY id DESC LIMIT 1").fetchone()
            revision, before = (current[0], json.loads(current[1])) if current else (0, {})
            if revision != expected_revision:
                raise RegistryError("part_stale")
            if kind == "restore":
                source = conn.execute("SELECT before_config FROM part_revisions WHERE id=?", (restore_revision,)).fetchone()
                if not source:
                    raise RegistryError("part_missing")
                after, part_no = json.loads(source[0]), ""
            else:
                row = validate_change(config, before, kind, **values)
                part_no = row["part_no"]
                old = next((item for item in catalog_rows(config, before) if item["part_no"] == part_no), None)
                if old == row:
                    raise RegistryError("part_no_change")
                after = {**before, part_no: row}
            if before == after:
                raise RegistryError("part_no_change")
            changes = [timestamp(), kind, part_no, reason, json.dumps(config, ensure_ascii=False, sort_keys=True),
                       json.dumps(before, ensure_ascii=False, sort_keys=True), json.dumps(after, ensure_ascii=False, sort_keys=True)]
            cursor = conn.execute("""INSERT INTO part_revisions
                (changed_at,kind,part_no,reason,base_config,before_config,after_config)
                VALUES (?,?,?,?,?,?,?)""", changes)
            return cursor.lastrowid, after
