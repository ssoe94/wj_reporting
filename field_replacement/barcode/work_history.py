"""Read-only pages of the shared barcode database."""

from contextlib import closing
from datetime import date
from pathlib import Path
import sqlite3
from time import monotonic

from field_pilot.diagnostics import bounded_json, write_json


PAGE_SIZE = 100
OK_CODES = ("ok", "정상")
DUPLICATE_CODES = ("duplicate", "중복")


def read_layout(data):
    try:
        saved = bounded_json(Path(data) / "barcode-view.json", maximum=512)
    except (OSError, ValueError):
        return "work"
    return "legacy" if saved.get("layout") == "legacy" else "work"


def save_layout(data, layout):
    if layout not in ("work", "legacy"):
        raise ValueError("Unknown barcode layout")
    write_json(Path(data) / "barcode-view.json", {"layout": layout})


def _checked_date(value):
    if value and date.fromisoformat(value).isoformat() != value:
        raise ValueError("Invalid history date")
    return value


def search_history(path, *, barcode="", start="", end="", outcome="", lane="", errors_only=False, before=None):
    """Return at most PAGE_SIZE rows and the key for the next page, if present."""
    start, end = _checked_date(start.strip()), _checked_date(end.strip())
    if start and end and start > end:
        raise ValueError("Inverted history date range")
    barcode = barcode.strip().upper()
    if len(barcode) > 256:
        raise ValueError("History barcode is too long")
    conditions = []
    values = []

    def add(sql, *parameters):
        conditions.append(sql)
        values.extend(parameters)

    if barcode:
        add("instr(UPPER(barcode), ?) > 0", barcode)
    if start:
        add("date(time) >= ?", start)
    if end:
        add("date(time) <= ?", end)
    if lane in ("A", "B"):
        add("scanner = ?", lane)
    if errors_only:
        add("status NOT IN (?, ?)", *OK_CODES)
    if outcome == "ok":
        add("trim(status) IN (?, ?)", *OK_CODES)
    elif outcome == "duplicate":
        add("trim(status) IN (?, ?)", *DUPLICATE_CODES)
    elif outcome == "error":
        add("COALESCE(trim(status), '') NOT IN (?, ?, ?, ?)", *OK_CODES, *DUPLICATE_CODES)
    if before is not None:
        add("id < ?", before)

    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as conn:
        deadline = monotonic() + 3
        conn.set_progress_handler(lambda: monotonic() > deadline, 1_000)
        rows = conn.execute(
            "SELECT id, time, scanner, substr(barcode, 1, 128), status, product_size FROM barcodes"
            + where + " ORDER BY id DESC LIMIT ?", (*values, PAGE_SIZE + 1)
        ).fetchall()
    page = rows[:PAGE_SIZE]
    return page, page[-1][0] if len(rows) > PAGE_SIZE else None
