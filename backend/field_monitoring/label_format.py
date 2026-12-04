"""Restricted 049 label grammar. Only synthetic values are used in web previews."""
from dataclasses import dataclass
import hashlib
import json
import math
import re
from string import Formatter

PART = re.compile(r"[A-Z0-9][A-Z0-9_.-]{0,31}", re.ASCII)


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


SCHEMA = "wj.label-revision.v1"
MAX_BYTES = 8 * 1024
GROUPS = {"70": "70/75", "75": "70/75", "85": "85"}
REQUIRED = {"part_no", "date_code", "serial"}
VARIABLES = REQUIRED | {"barcode", "label_part_no", "model", "color", "revision"}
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
            or not pieces or len(set(pieces)) != len(pieces)):
        raise ValueError("label_parts")
    _fields(document)
    normalized = {**document, "parts": sorted(pieces)}
    if document["kind"] == "zpl":
        normalized["body"] = document["body"].replace("\r\n", "\n").strip()
    payload = canonical(normalized)
    if len(payload) > MAX_BYTES:
        raise ValueError("label_document_size")
    return json.loads(payload)


# Native 049 Code 128B symbol with checksum for the fixed synthetic preview.
SAMPLE_BARS = '11010010000110111000101000110100011011101000110111000101110010011010110001000100011101101001101110010111000110100011101101101110001010011011100110111011101101110100010001101000101110111101100011101011'


def preview(document):
    elements, occupied = [], []
    for row in _fields(document):
        value = row.text.format_map(SAMPLE)
        if not _TEXT.fullmatch(value):
            raise ValueError("label_field_text")
        graphic = row.kind == "barcode"
        bits = "".join(bit * row.width for bit in SAMPLE_BARS) if graphic else ""
        width = len(bits) if graphic else math.ceil(len(value) * row.width * .7)
        quiet = 10 * row.width if graphic else 0
        x1, y1 = row.x - quiet, row.y
        x2, y2 = row.x + width + quiet, row.y + row.height
        if (x1 < 0 or x2 > 709 or y2 > 354 or
                any(x1 < r and l < x2 and y1 < b and t < y2 for l, t, r, b in occupied)):
            raise ValueError("label_geometry")
        occupied.append((x1, y1, x2, y2))
        item = dict(kind=row.kind, x=row.x, y=row.y, width=width, height=row.height, text=value)
        if graphic:
            item["bits"] = bits
        elements.append(item)
    return {"width": 709, "height": 354, "elements": elements}
