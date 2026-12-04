"""Locally reviewed label bodies for approved stock and immutable print jobs."""

from contextlib import closing, contextmanager
from dataclasses import dataclass
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
from string import Formatter

from field_agent.protocol import encode, timestamp
from field_agent.weigh.serial_authority import local_admin_actor
from field_agent.weigh.serials import BASE34_DIGITS
from field_agent.weigh.settings import PART, hash_json

from .native.barcode_graphic import symbol_bits
from .native.printer_reference.zpl import mm_to_dots
from .native.zpl_native import render_zpl_row_parts
from .protected_file import require_protected_file


SCHEMA = "wj.label-revision.v1"
MAX_BYTES = 8 * 1024
MAX_REV = 9007199254740991
GROUPS = {"70": "70/75", "75": "70/75", "85": "85"}
REQUIRED = {"part_no", "date_code", "serial"}
VARIABLES = REQUIRED | {"barcode", "label_part_no", "model", "color", "revision"}
DATE_CODE = r"[0-9][1-9OND][1-9ABCDEFGHJKLMNPQRSTUVWX]"
PRODUCTION_BARCODE = re.compile(rf"(?P<head>[A-Z0-9_.-]+)(?P<date>{DATE_CODE})(?P<serial>[{BASE34_DIGITS}]{{4}})", re.ASCII)
SAMPLE = {"part_no": "TEST-NO-PROD", "date_code": "TST", "serial": "TEST", "label_part_no": "TEST",
          "barcode": "TEST:DO-NOT-USE", "model": "TEST", "color": "TEST", "revision": "TEST"}
_TEXT = re.compile(r"[ -~]{1,128}", re.ASCII)
_RAW_FIELD = re.compile(
    r"\^FO(\d{1,4}),(\d{1,4})[ \t\r\n]*"
    r"(?:\^A0N,(\d{1,3}),(\d{1,3})|\^BY([1-4]),[23](?:\.0+)?,(\d{1,3})[ \t\r\n]*"
    r"\^BCN,(\d{1,3}),N,N,N)[ \t\r\n]*\^FD([^\^~\r\n]*)\^FS",
    re.ASCII,
)


@dataclass(frozen=True)
class Field:
    kind: str
    x: int
    y: int
    height: int
    width: int
    text: str


def _number(value, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("label_geometry")
    return value


def _template_fields(text):
    if not isinstance(text, str) or not _TEXT.fullmatch(text) or any(char in text for char in "^~\\"):
        raise ValueError("label_field_text")
    try:
        fragments = list(Formatter().parse(text))
    except ValueError:
        raise ValueError("label_field_text") from None
    names = []
    for literal, name, spec, conversion in fragments:
        if "{" in literal or "}" in literal or (name is not None and (
                name not in VARIABLES or spec or conversion)):
            raise ValueError("label_field_text")
        if name is not None:
            names.append(name)
    return names


def _typed(fields):
    if not isinstance(fields, list) or not 1 <= len(fields) <= 24:
        raise ValueError("label_fields")
    checked = []
    for row in fields:
        if not isinstance(row, dict) or row.get("kind") not in ("text", "barcode"):
            raise ValueError("label_fields")
        key = "width" if row["kind"] == "text" else "module"
        if set(row) != {"kind", "x", "y", "height", key, "text"}:
            raise ValueError("label_fields")
        checked.append(Field(row["kind"], row["x"], row["y"], row["height"], row[key], row["text"]))
    return checked


def _raw(body):
    if not isinstance(body, str) or not 1 <= len(body) <= 6600:
        raise ValueError("label_zpl_body")
    body = body.strip(" \t\r\n")
    if body.startswith("^XA") and body.endswith("^XZ"):
        body = body[3:-3].strip(" \t\r\n")
    fields = []
    while body:
        match = _RAW_FIELD.match(body)
        if match is None or len(fields) == 24:
            raise ValueError("label_zpl_command")
        x, y, font_h, font_w, module, by_h, bar_h, value = match.groups()
        if module is not None and by_h != bar_h:
            raise ValueError("label_geometry")
        fields.append(Field("text" if font_h else "barcode", int(x), int(y), int(font_h or bar_h),
                            int(font_w or module), value))
        body = body[match.end():].lstrip(" \t\r\n")
    return fields


def _fields(document):
    rows = _typed(document["body"]) if document["kind"] == "fields" else _raw(document["body"])
    barcode_count, required = 0, set()
    for row in rows:
        _number(row.x, 0, 1500)
        _number(row.y, 0, 1500)
        names = _template_fields(row.text)
        if row.kind == "barcode":
            _number(row.height, 24, 300)
            _number(row.width, 1, 4)
            if row.text != "{barcode}":
                raise ValueError("label_barcode_token")
            barcode_count += 1
        else:
            protected = REQUIRED.intersection(names)
            _number(row.height, 18 if protected else 8, 150)
            _number(row.width, 10 if protected else 5, 100)
            if "barcode" in names:
                raise ValueError("label_barcode_token")
            required.update(protected)
    if barcode_count != 1 or required != REQUIRED:
        raise ValueError("label_required_tokens")
    return rows


def normalize(document):
    if (not isinstance(document, dict) or set(document) != {"schema", "group", "parts", "kind", "body"}
            or document["schema"] != SCHEMA or document["group"] not in ("70/75", "85")
            or document["kind"] not in ("fields", "zpl")):
        raise ValueError("label_document")
    pieces = document["parts"]
    if (not isinstance(pieces, list) or len(pieces) > 100
            or any(not isinstance(part, str) or not PART.fullmatch(part) for part in pieces)
            or len(set(pieces)) != len(pieces)):
        raise ValueError("label_parts")
    _fields(document)
    normalized = {**document, "parts": sorted(pieces)}
    if document["kind"] == "zpl":
        normalized["body"] = document["body"].replace("\r\n", "\n").strip()
    payload = encode(normalized)
    if len(payload) > MAX_BYTES:
        raise ValueError("label_document_size")
    return json.loads(payload)


def applies(document, part_no, size):
    return (GROUPS.get(str(size)) == document["group"]
            and (not document["parts"] or part_no in document["parts"]))


@lru_cache(maxsize=12)
def _stock(base):
    # Cache only framing and dimensions, since the legacy renderer can return
    # large bitmap cells that are not needed for an approved replacement body.
    from .render import _part

    recipe = json.loads(base)
    part = _part(recipe["part"])
    result = render_zpl_row_parts(part, "WJ_TEST_FRAME", recipe["config"], label_mode=recipe["label_mode"])
    baseline = {key: result[key] for key in ("columns", "layout", "preamble", "epilogue")}
    layout = baseline["layout"]
    width = mm_to_dots(layout["label_width_mm"])
    height = mm_to_dots(layout["label_height_mm"])
    if layout["columns"] != 3 or (width, height) != (709, 354):
        raise ValueError("label_stock")
    return part, baseline, width, height


def _ingredients(recipe, document, *, sample=False):
    part_no = recipe["part"]["part_no"]
    size = recipe["part"]["size"]
    eligible = GROUPS.get(str(size)) == document["group"] if sample else applies(document, part_no, size)
    if recipe["language"] != "zpl" or not eligible:
        raise ValueError("label_scope_or_language")
    return _stock(encode({key: recipe[key] for key in ("part", "config", "label_mode")}))


def _substitutions(part, barcode, namespace):
    match = PRODUCTION_BARCODE.fullmatch(barcode)
    if (match is None or not match["head"].startswith(part.part_no)
            or not re.fullmatch(r"[A-Z0-9]{3}", match["head"][len(part.part_no):])
            or (namespace is not None and match["head"] != part.part_no + namespace)):
        raise ValueError("label_barcode_identity")
    return {"part_no": part.part_no, "date_code": match["date"], "serial": match["serial"],
            "barcode": barcode, "label_part_no": part.label_part_no, "model": part.size,
            "color": part.color_zpl, "revision": part.revision}


def _elements(rows, values, width, height):
    elements = []
    for row in rows:
        value = row.text.format_map(values)
        if not _TEXT.fullmatch(value) or any(char in value for char in "^~\\{}"):
            raise ValueError("label_field_text")
        graphic = row.kind == "barcode"
        bits = "".join(bit * row.width for bit in symbol_bits(value)) if graphic else None
        quiet = row.width * 10 if graphic else 0
        # Font 0 is proportional. Conservative width leaves room for wide
        # glyphs while the preview uses the actual configured font dimensions.
        ink = len(bits) if graphic else math.ceil(len(value) * row.width * .7)
        bounds = (row.x - quiet, row.y, row.x + ink + quiet, row.y + row.height)
        if (bounds[0] < 0 or bounds[2] > width or bounds[3] > height
                or any(bounds[0] < other["bounds"][2] and other["bounds"][0] < bounds[2]
                       and bounds[1] < other["bounds"][3] and other["bounds"][1] < bounds[3]
                       for other in elements)):
            raise ValueError("label_geometry")
        elements.append({"x": row.x, "y": row.y, "width": ink, "height": row.height,
                         "font_width": row.width, "text": value, "bounds": bounds,
                         **({"bits": bits} if graphic else {})})
    return elements


def _render_cells(baseline, elements, height, *, count):
    from .native.barcode_graphic import graphic_field
    from .native.print_offsets import offset_dots

    layout = baseline["layout"]
    dx, dy = layout["left_offset"], layout["upper_offset"]
    shift_x = offset_dots(layout.get("print_offset_x_mm", "0"))
    shift_y = offset_dots(layout.get("print_offset_y_mm", "0"))
    cells = []
    for column in range(count):
        offset = mm_to_dots(column * (layout["label_height_mm"] + layout["column_gap_mm"]))
        fields = []
        for item in elements:
            start, top, end, bottom = item["bounds"]
            x = offset + height - item["y"] - item["height"] + dx
            y = item["x"] + dy
            if (min(x, y) < 0 or x + shift_x < offset or offset + height - top + dx + shift_x > offset + height
                    or start + dy + shift_y < 0 or end + dy + shift_y > layout["height_dots"]):
                raise ValueError("label_registration")
            if "bits" in item:
                fields.append(graphic_field(x, y, "R", item["height"], item["bits"]))
            else:
                fields.append(f'^FO{x},{y}^A0R,{item["height"]},{item["font_width"]}^FD{item["text"]}^FS')
        cells.append(("\n".join(fields) + "\n").encode("ascii"))
    return tuple(cells)


def render_revision(recipe, barcode, revision):
    document = normalize(revision)
    part, baseline, width, height = _ingredients(recipe, document)
    elements = _elements(_fields(document), _substitutions(part, barcode, recipe.get("label_namespace")), width, height)
    cells = _render_cells(baseline, elements, height, count=baseline["columns"])
    return (baseline["preamble"].encode("ascii"), baseline["epilogue"].encode("ascii")), cells


def preview_revision(recipe, revision):
    document = normalize(revision)
    _part, baseline, width, height = _ingredients(recipe, document, sample=True)
    elements = _elements(_fields(document), SAMPLE, width, height)
    _render_cells(baseline, elements, height, count=1)
    return {"width": width, "height": height, "columns": baseline["columns"], "elements": elements}


def test_payload(recipe, revision):
    """One physical row, one visibly marked cell, with an impossible barcode."""
    document = normalize(revision)
    _part, baseline, width, height = _ingredients(recipe, document, sample=True)
    elements = _elements(_fields(document), SAMPLE, width, height)
    cell, = _render_cells(baseline, elements, height, count=1)
    return baseline["preamble"].encode("ascii") + cell + baseline["epilogue"].encode("ascii")


_DDL = (
    """CREATE TABLE IF NOT EXISTS label_revision (
       id INTEGER PRIMARY KEY, body TEXT NOT NULL, digest TEXT NOT NULL,
       actor TEXT NOT NULL, reason TEXT NOT NULL, recorded_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS label_action (
       id INTEGER PRIMARY KEY, revision INTEGER NOT NULL REFERENCES label_revision(id),
       operation TEXT NOT NULL CHECK(operation IN ('approve','restore','reset')),
       actor TEXT NOT NULL, reason TEXT NOT NULL, recorded_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS label_active (
       group_name TEXT NOT NULL, part_no TEXT NOT NULL,
       revision INTEGER NOT NULL REFERENCES label_revision(id), PRIMARY KEY(group_name,part_no))""",
    *(f"""CREATE TRIGGER IF NOT EXISTS {table}_no_{operation.lower()} BEFORE {operation} ON {table}
         BEGIN SELECT RAISE(ABORT,'Label history is append-only'); END"""
      for table in ("label_revision", "label_action") for operation in ("UPDATE", "DELETE")),
)


def _ordinary_file(path):
    if any(item.is_symlink() or getattr(item.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
           for item in (path, *path.parents)):
        raise ValueError("label_local_file")
    if not path.is_file() or str(path).startswith(("//", "\\\\")):
        raise ValueError("label_local_file")
    return path


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("label_document")
    return result


def _audit(actor, reason):
    checked = []
    for value, limit in ((actor, 128), (reason, 240)):
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit or not value.strip().isprintable():
            raise ValueError("label_audit_identity")
        checked.append(value.strip())
    return tuple(checked)


class LabelRevisions:
    """Read-only at app start; changes require the protected administrator path."""

    def __init__(self, directory):
        self.directory = Path(directory).absolute()
        self.path = self.directory / "revisions.sqlite3"
        self._verified = False

    @contextmanager
    def _db(self, *, write=False):
        if write:
            # The installer owns/admin-protects this directory; never create it
            # on demand with inherited workstation data permissions.
            if not self.directory.is_dir() or any(item.is_symlink() or
                    getattr(item.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    for item in (self.directory, *self.directory.parents)):
                raise ValueError("label_revision_directory")
            existing = self.path.exists() or self.path.is_symlink()
            if os.name == "nt":
                local_admin_actor(self.directory)
            if existing:
                require_protected_file(_ordinary_file(self.path))
            connection = sqlite3.connect(self.path, timeout=3, isolation_level=None)
            if not existing:
                try:
                    require_protected_file(_ordinary_file(self.path), seal_approval=True)
                except BaseException:
                    connection.close()
                    raise
            self._verified = True
        elif not self.path.exists():
            yield None
            return
        else:
            path = _ordinary_file(self.path)
            if not self._verified:
                require_protected_file(path)
                self._verified = True
            connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=3, isolation_level=None)
        with closing(connection):
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            if write:
                connection.execute("BEGIN IMMEDIATE")
                try:
                    for statement in _DDL:
                        connection.execute(statement)
                    yield connection
                    connection.commit()
                except BaseException:
                    connection.rollback()
                    raise
            else:
                yield connection

    @staticmethod
    def _get(conn, revision):
        _number(revision, 1, MAX_REV)
        row = None if conn is None else conn.execute(
            "SELECT body,digest FROM label_revision WHERE id=?", (revision,),
        ).fetchone()
        if row is None:
            raise ValueError("label_revision_missing")
        normalized = normalize(json.loads(row["body"]))
        if hash_json(normalized) != row["digest"]:
            raise ValueError("label_revision_digest")
        return normalized

    def get(self, revision):
        with self._db() as conn:
            return self._get(conn, revision)

    def stage(self, document, actor, reason):
        document = normalize(document)
        _elements(_fields(document), SAMPLE, 709, 354)
        actor, reason = _audit(actor, reason)
        with self._db(write=True) as conn:
            return conn.execute(
                "INSERT INTO label_revision(body,digest,actor,reason,recorded_at) VALUES(?,?,?,?,?)",
                (encode(document).decode(), hash_json(document), actor, reason, timestamp()),
            ).lastrowid

    def import_file(self, path, actor, reason):
        with _ordinary_file(Path(path).absolute()).open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("label_document_size")
        return self.stage(json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique), actor, reason)

    def history(self):
        with self._db() as conn:
            if conn is None:
                return []
            result = []
            for row in conn.execute(
                "SELECT id AS revision,actor,reason,recorded_at,digest FROM label_revision ORDER BY id DESC LIMIT 100",
            ):
                revision = row["revision"]
                document = self._get(conn, revision)
                active = [item["part_no"] for item in conn.execute(
                    "SELECT part_no FROM label_active WHERE revision=? ORDER BY part_no", (revision,)
                )]
                actions = [dict(item) for item in conn.execute(
                    "SELECT operation,actor,reason,recorded_at FROM label_action WHERE revision=? ORDER BY id DESC LIMIT 100",
                    (revision,),
                )]
                result.append({**dict(row), "group": document["group"], "parts": document["parts"],
                               "kind": document["kind"], "active_parts": active, "actions": actions,
                               "state": "active" if active else "retired" if actions else "pending"})
            return result

    def _publish(self, revision, actor, reason, operation, validate):
        actor, reason = _audit(actor, reason)
        with self._db(write=True) as conn:
            document = self._get(conn, revision)
            prior = conn.execute(
                "SELECT 1 FROM label_action WHERE revision=? AND operation='approve'", (revision,),
            ).fetchone()
            if (prior is not None) != (operation == "restore"):
                raise ValueError("label_approval_state")
            validate(document)
            conn.executemany(
                """INSERT INTO label_active VALUES(?,?,?)
                   ON CONFLICT(group_name,part_no) DO UPDATE SET revision=excluded.revision""",
                ((document["group"], part, revision) for part in document["parts"] or ("",)),
            )
            conn.execute("INSERT INTO label_action VALUES(NULL,?,?,?,?,?)",
                         (revision, operation, actor, reason, timestamp()))

    def approve(self, revision, actor, reason, *, validate):
        self._publish(revision, actor, reason, "approve", validate)

    def restore(self, revision, actor, reason, *, validate):
        self._publish(revision, actor, reason, "restore", validate)

    def reset(self, revision, actor, reason):
        actor, reason = _audit(actor, reason)
        with self._db(write=True) as conn:
            self._get(conn, revision)
            if not conn.execute("DELETE FROM label_active WHERE revision=?", (revision,)).rowcount:
                raise ValueError("label_approval_state")
            conn.execute("INSERT INTO label_action VALUES(NULL,?,?,?,?,?)",
                         (revision, "reset", actor, reason, timestamp()))

    def approved_selection(self, part_no, size):
        group = GROUPS.get(str(size))
        if group is None or not isinstance(part_no, str) or not PART.fullmatch(part_no):
            return None
        with self._db() as conn:
            if conn is None:
                return None
            selected = conn.execute(
                """SELECT a.revision FROM label_active a WHERE a.group_name=? AND a.part_no IN (?, '')
                   AND EXISTS (SELECT 1 FROM label_action h
                               WHERE h.revision=a.revision AND h.operation='approve')
                   ORDER BY a.part_no <> '' DESC LIMIT 1""",
                (group, part_no),
            ).fetchone()
            if selected is None:
                return None
            revision = selected["revision"]
            return revision, self._get(conn, revision)

    def approved_for(self, part_no, size):
        selected = self.approved_selection(part_no, size)
        return selected[1] if selected else None
