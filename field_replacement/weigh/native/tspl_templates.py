"""Native TSPL production layouts and immutable per-label row fragments.

Resident fixed-pitch fonts retain the established field positions and content;
their glyph shapes differ from the archived Zebra font 0. TSPL/TSPL2 command
semantics: https://fs.tscprinters.com/en/dl/1/2541 (TEXT, BARCODE, SET PEEL).
Every fragment is printable ASCII. No hardware calls or printer-side serials.
"""
from dataclasses import asdict
import hashlib
import json
import math
import unicodedata

from .idprt_tspl import sanitize_tspl_barcode
from .label_designs import model_text
from .printer_reference.zpl import mm_to_dots


RENDERER_VERSION = "if4-tspl-layout-v1"
FONT_DOTS = {"1": (8, 12), "2": (12, 20), "3": (16, 24), "4": (24, 32), "5": (32, 48)}


class TsplTemplateError(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def printable(value, field):
    """Reject unrepresentable labels instead of silently losing visible data."""
    value = unicodedata.normalize("NFKC", str(value or "")).strip()
    if not value or len(value) > 96 or any(not 32 <= ord(c) <= 126 or c in ('"', "\\") for c in value):
        raise TsplTemplateError("LABEL_CONTENT_INVALID", field + " must be printable ASCII without quotes or backslashes")
    return value


def _number(config, key, default, minimum, maximum, *, integer=False):
    value = config.get(key, default)
    if isinstance(value, bool):
        raise TsplTemplateError("LABEL_LAYOUT_INVALID", key + " must be numeric")
    try:
        result = float(value)
    except (ValueError, TypeError):
        raise TsplTemplateError("LABEL_LAYOUT_INVALID", key + " must be numeric") from None
    if not math.isfinite(result) or not minimum <= result <= maximum or (integer and result != int(result)):
        raise TsplTemplateError("LABEL_LAYOUT_INVALID", key + " is outside the allowed range")
    return int(result) if integer else result


def _decimal(value):
    return format(float(value), ".6f").rstrip("0").rstrip(".")


def fixed_code128_width(barcode, module=2):
    """Subset B: start + one symbol/character + check + 13-module stop."""
    return (11 * (len(barcode) + 2) + 13) * module


class Cell:
    def __init__(self, width, height, offset, rotation, dx, dy, media_width, media_height):
        self.width, self.height = width, height
        self.offset, self.rotation, self.dx, self.dy = offset, rotation, dx, dy
        self.media_width, self.media_height = media_width, media_height
        self.lines = []

    def _origin(self, x, y, width, height):
        if min(x, y) < 0 or x + width > self.width or y + height > self.height:
            raise TsplTemplateError("LABEL_CONTENT_OVERFLOW", "A label field exceeds its physical cell")
        if self.rotation == 90:
            # TSPL rotates around the TEXT/BARCODE anchor, unlike ZPL ^FO's
            # bounding-box origin: rotated content extends left and downward.
            tx, ty = self.height - y, x
            bx, by, bw, bh = tx - height, ty, height, width
        else:
            tx, ty = bx, by = x, y
            bw, bh = width, height
        tx, ty = tx + self.offset + self.dx, ty + self.dy
        bx, by = bx + self.offset + self.dx, by + self.dy
        if min(bx, by) < 0 or bx + bw > self.media_width or by + bh > self.media_height:
            raise TsplTemplateError("LABEL_CONTENT_OVERFLOW", "The configured offset would crop a printed field")
        return tx, ty

    def text(self, x, y, box_width, box_height, value, *, preferred_height, align="L", minimum_height=20):
        value = printable(value, "Label text")
        choices = []
        for font, (fw, fh) in FONT_DOTS.items():
            for scale in range(1, 5):
                w, h = fw * scale, fh * scale
                if minimum_height <= h <= min(box_height, preferred_height) and len(value) * w <= box_width:
                    choices.append((h, w, -scale, font, scale))
        if not choices:
            raise TsplTemplateError("LABEL_CONTENT_OVERFLOW", "Label text does not fit at the minimum readable font size")
        h, w, _, font, scale = max(choices)
        used = len(value) * w
        x += (box_width - used) // 2 if align == "C" else box_width - used if align == "R" else 0
        tx, ty = self._origin(x, y, used, h)
        self.lines.append(f'TEXT {tx},{ty},"{font}",{self.rotation},{scale},{scale},"{value}"')

    def barcode(self, x, y, box_width, height, barcode):
        width = fixed_code128_width(barcode)
        if width + 40 > box_width:
            raise TsplTemplateError("LABEL_CONTENT_OVERFLOW", "Barcode does not fit with 10-module quiet zones")
        x += (box_width - width) // 2
        tx, ty = self._origin(x, y, width, height)
        # 128M + !104 fixes subset B. The accepted barcode alphabet excludes
        # ! and quotes, so data cannot inject subset/FNC or TSPL commands.
        self.lines.append(f'BARCODE {tx},{ty},"128M",{height},0,{self.rotation},2,2,"!104{barcode}"')

    def body(self):
        return "\r\n".join(self.lines) + "\r\n"


def _fields(part, spec):
    # UI colour names may be Korean/Chinese. The catalog has a separate
    # printable label abbreviation; use it when the long colour name needs
    # glyphs unavailable in the printer's resident fonts.
    color=part.color_zpl if spec.is_test or spec.label_design in ("vertical_ab","small_oled") else part.color_ko
    if any(ord(char)>126 for char in str(color)):
        color=part.color_zpl
    result = {
        "model": printable("60/65" if spec.is_test else model_text(part), "Model text"),
        "part": printable(part.label_text(), "Label PART"),
        "revision": printable(part.revision or "00", "Revision"),
        "color": printable(color,"Color"),
        "side": str(part.side) if spec.is_test or spec.columns == 2 else "",
    }
    if (spec.is_test or spec.columns == 2) and result["side"] not in ("A", "B"):
        raise TsplTemplateError("LABEL_SIDE_REQUIRED", "The selected design requires A or B")
    return result


def _small(cell, fields, barcode):
    cell.text(20, 30, 480, 55, fields["model"], preferred_height=55, align="C")
    cell.text(505, 40, 184, 22, fields["part"], preferred_height=22, align="R")
    cell.text(505, 64, 184, 22, "(REV" + fields["revision"] + ")", preferred_height=22, align="R")
    cell.barcode(0, 116, cell.width, 120, barcode)
    cell.text(20, 250, cell.width - 40, 30, barcode, preferred_height=30, align="C")
    cell.text(20, 295, cell.width - 40, 44, fields["color"], preferred_height=44, align="C")


def _vertical(cell, fields, barcode):
    for y in (35, 1110):
        cell.text(20, y, 215, 55, fields["model"], preferred_height=55)
        cell.text(250, y, 235, 55, fields["color"], preferred_height=55)
        cell.text(500, y, 70, 55, fields["side"], preferred_height=55)
    cell.barcode(0, 90, cell.width, 940, barcode)
    cell.text(20, 1050, cell.width - 40, 47, barcode, preferred_height=47, align="C")
    cell.text(20, 1170, cell.width - 40, 35,
              fields["part"] + "(REV" + fields["revision"] + ")", preferred_height=35, align="R")


def _test(cell, fields, barcode):
    cell.lines.append("BOX 20,20,1160,925,3")
    cell.text(45, 45, 680, 80, fields["model"], preferred_height=64)
    cell.text(760, 50, 376, 32, fields["part"], preferred_height=24)
    cell.text(860, 85, 276, 32, "(REV" + fields["revision"] + ")", preferred_height=24)
    cell.barcode(45, 190, 1091, 280, barcode)
    cell.text(45, 515, 1091, 48, barcode, preferred_height=24)
    cell.text(45, 610, 1091, 80, fields["color"], preferred_height=64)
    cell.text(45, 700, 1091, 80, "SIDE " + fields["side"], preferred_height=64)
    cell.text(45, 850, 1091, 40, "65 TEST / 100x80", preferred_height=20)


def build_row_fragments(part, barcode, spec, config, label_mode):
    barcode = sanitize_tspl_barcode(barcode)
    fields = _fields(part, spec)
    speed = _number(config, "tspl_speed", 2, 1, 5)
    density = _number(config, "tspl_density", 8, 0, 15, integer=True)
    dx = _number(config, "left_offset", 0, -200, 200, integer=True)
    dy = _number(config, "upper_offset", 0, -200, 200, integer=True)
    lines = [f"SIZE {_decimal(spec.media_width_mm)} mm,{_decimal(spec.media_height_mm)} mm",
             f"SPEED {_decimal(speed)}", f"DENSITY {density}", "DIRECTION 1", "REFERENCE 0,0",
             "CODEPAGE 1252", "SET RIBBON ON", "SET CUTTER OFF"]
    feed_gap = None
    if "media_gap_mm" in config:
        feed_gap = _number(config, "media_gap_mm", 0, 0, 20)
        lines.append(f"GAP {_decimal(feed_gap)} mm,0 mm")
    lines.extend(("SET TEAR OFF", "SET PEEL ON") if label_mode == "peel" else ("SET PEEL OFF", "SET TEAR ON"))
    lines.append("CLS")
    cells = []
    for index in range(spec.columns):
        source_w, source_h = ((1181, 945) if spec.is_test else
                              (mm_to_dots(50), mm_to_dots(105)) if spec.columns == 2 else
                              (mm_to_dots(60), mm_to_dots(30)))
        column_width_mm = 30 if spec.rotation_degrees == 90 else spec.label_width_mm
        offset = mm_to_dots(index * (column_width_mm + spec.column_gap_mm))
        cell = Cell(source_w, source_h, offset, spec.rotation_degrees, dx, dy, spec.width_dots, spec.height_dots)
        (_test if spec.is_test else _vertical if spec.columns == 2 else _small)(cell, fields, barcode)
        cells.append(cell.body())
    layout = {**asdict(spec), "renderer": RENDERER_VERSION, "fields": fields,
              "model": str(part.size), "part_no": str(part.part_no), "label_mode": label_mode,
              "speed": speed, "density": density, "left_offset": dx, "upper_offset": dy,
              "media_gap_mm": feed_gap}
    identity = json.dumps(layout, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return {"preamble": "\r\n".join(lines) + "\r\n", "cells": cells,
            "epilogue": "PRINT 1,1\r\n", "layout": layout,
            "layout_key": hashlib.sha256(identity.encode("ascii")).hexdigest(),
            "columns": spec.columns, "label_mode": label_mode}
