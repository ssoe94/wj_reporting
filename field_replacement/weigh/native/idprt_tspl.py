"""Low-level 100 x 80 mm test-stock renderer for the iDPRT iF4 printer.

The iF4 is a 300 dpi thermal-transfer printer. This enlarged test layout is
not the original production geometry. Station printing must select a format
through ``label_output``: only the explicit TEST 100x80 alias uses this
legacy diagnostic renderer; production layouts use native TSPL templates in
``tspl_templates`` with their actual stock dimensions. The
legacy 65/75/OLED inputs remain accepted here for renderer compatibility;
their presence is not permission to use test geometry for production.

Every generated command block represents one unique serial number and ends
with exactly one ``PRINT 1,1`` command.  Callers must create a separate block
for every serial; using the printer copy count would duplicate a serial.
"""

from __future__ import annotations

import math
import re
import unicodedata
from typing import Iterable


DPI = 300
MEDIA_WIDTH_MM = 100
MEDIA_HEIGHT_MM = 80
OLED_55_C7_97 = "OLED 55 - C7/97"
SUPPORTED_MODELS = frozenset(("65", "75", OLED_55_C7_97))

_BARCODE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/+:-]{0,79}\Z")
_SPACE_RE = re.compile(r"\s+")


class TsplLabelError(ValueError):
    """Raised when data cannot be represented safely on an iF4 label."""


class TsplLayoutUnsupportedError(TsplLabelError):
    """Raised when a product uses a layout that does not fit this media."""


def is_supported_tspl_part(part) -> bool:
    """Return whether *part* uses one of the approved iF4 layouts."""

    return str(getattr(part, "size", "")).strip() in SUPPORTED_MODELS


def sanitize_tspl_text(value, *, field="text", max_length=96, required=True) -> str:
    """Return a safe printable-ASCII TSPL string-literal value.

    TSPL delimits text with double quotes and terminates commands at CR/LF.
    Quotes, backslashes, control characters, and characters unavailable in the
    iF4 built-in fonts are replaced with spaces.  Refusing overlong values
    avoids silently printing misleading, truncated production data.
    """

    if value is None:
        text = ""
    else:
        text = unicodedata.normalize("NFKC", str(value))

    safe_chars = []
    for char in text:
        codepoint = ord(char)
        if 32 <= codepoint <= 126 and char not in ('"', "\\"):
            safe_chars.append(char)
        else:
            safe_chars.append(" ")
    safe = _SPACE_RE.sub(" ", "".join(safe_chars)).strip()

    if required and not safe:
        raise TsplLabelError("{0} is empty after TSPL sanitization".format(field))
    if len(safe) > max_length:
        raise TsplLabelError("{0} exceeds {1} printable characters".format(field, max_length))
    return safe


def sanitize_tspl_barcode(value) -> str:
    """Validate a Code 128 value without changing its encoded identity."""

    if value is None:
        raise TsplLabelError("barcode is required")
    barcode = str(value).strip()
    if not _BARCODE_RE.fullmatch(barcode):
        raise TsplLabelError(
            "barcode must contain 1-80 ASCII letters, digits, or . _ / + : -"
        )
    return barcode


def _fixed_number(value, *, name, minimum, maximum) -> str:
    if isinstance(value, bool):
        raise TsplLabelError("{0} must be numeric".format(name))
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise TsplLabelError("{0} must be numeric".format(name))
    if not math.isfinite(number) or not minimum <= number <= maximum:
        raise TsplLabelError("{0} must be between {1} and {2}".format(name, minimum, maximum))
    if number.is_integer():
        return str(int(number))
    return ("{0:.2f}".format(number)).rstrip("0").rstrip(".")


def _validate_media(width, height) -> None:
    try:
        width_number = float(width)
        height_number = float(height)
    except (TypeError, ValueError):
        raise TsplLabelError("media size must be numeric")
    if isinstance(width, bool) or isinstance(height, bool):
        raise TsplLabelError("media size must be numeric")
    if not math.isfinite(width_number) or not math.isfinite(height_number):
        raise TsplLabelError("media size must be finite")
    if width_number != MEDIA_WIDTH_MM or height_number != MEDIA_HEIGHT_MM:
        raise TsplLabelError(
            "iF4 layout requires {0} x {1} mm media".format(MEDIA_WIDTH_MM, MEDIA_HEIGHT_MM)
        )


def _part_fields(part):
    model = str(getattr(part, "size", "")).strip()
    if model not in SUPPORTED_MODELS:
        raise TsplLayoutUnsupportedError(
            "iF4 100 x 80 mm layout supports only 65, 75, and {0}".format(OLED_55_C7_97)
        )

    if model == "75":
        model_text = "70/75/86"
    elif model == "65":
        model_text = "60/65"
    else:
        model_text = "55/65"
    try:
        label_value = part.label_text()
    except AttributeError:
        label_value = getattr(part, "label_part_no", "")
    label_part_no = sanitize_tspl_text(
        label_value, field="label part number", max_length=32
    )
    revision = sanitize_tspl_text(
        getattr(part, "revision", "") or "00", field="revision", max_length=12
    )
    # Match the established Zebra small-label rules: the 75-inch format uses
    # the catalog's Korean-site color field (currently English production
    # names), while the OLED C7/97 format uses the compact ZPL abbreviation.
    if model == "75":
        color_value = (
            getattr(part, "color_ko", "")
            or getattr(part, "color_zpl", "")
            or getattr(part, "color_zh", "")
        )
    else:
        color_value = (
            getattr(part, "color_zpl", "")
            or getattr(part, "color_ko", "")
            or getattr(part, "color_zh", "")
        )
    color = sanitize_tspl_text(color_value, field="color", max_length=32)

    side_text = ""
    test_marker = ""
    if model == "65":
        side = sanitize_tspl_text(
            getattr(part, "side", ""), field="65-inch side", max_length=1
        ).upper()
        if side not in ("A", "B"):
            raise TsplLabelError("65-inch side must be A or B")
        side_text = "SIDE {0}".format(side)
        test_marker = "65 TEST / 100x80"
    return model_text, label_part_no, revision, color, side_text, test_marker


def generate_tspl(
    part,
    barcode,
    *,
    quantity=1,
    media_width_mm=MEDIA_WIDTH_MM,
    media_height_mm=MEDIA_HEIGHT_MM,
    speed=2,
    density=8,
    label_mode="device",
) -> str:
    """Generate one safe iF4 TSPL command block for one unique label."""

    if type(quantity) is not int or quantity != 1:
        raise TsplLabelError("quantity must be exactly 1 for each unique serial")
    if label_mode not in ("device", "peel"):
        raise TsplLabelError("label_mode must be device or peel")
    _validate_media(media_width_mm, media_height_mm)
    speed_text = _fixed_number(speed, name="speed", minimum=1, maximum=6)
    density_text = _fixed_number(density, name="density", minimum=0, maximum=15)
    barcode_text = sanitize_tspl_barcode(barcode)
    model_text, label_part_no, revision, color, side_text, test_marker = _part_fields(part)

    # 300 dpi: 100 x 80 mm is approximately 1181 x 945 dots.  Coordinates
    # retain a 20-dot quiet margin and a generous Code 128 quiet zone.
    lines = [
        "SIZE 100 mm,80 mm",
        "SPEED {0}".format(speed_text),
        "DENSITY {0}".format(density_text),
        "DIRECTION 1",
        "REFERENCE 0,0",
        "SET RIBBON ON",
    ]
    # TSPL SET PEEL ON requests the installed peeler's label-taken wait.
    # Disable tear first so a later mode command cannot override peel. Actual
    # sensor behavior must still be tested on the connected iF43T module.
    lines.extend(
        ("SET TEAR OFF", "SET PEEL ON")
        if label_mode == "peel"
        else ("SET PEEL OFF", "SET TEAR ON")
    )
    lines.extend([
        "CLS",
        "BOX 20,20,1160,925,3",
        'TEXT 45,45,"4",0,2,2,"{0}"'.format(model_text),
        'TEXT 760,50,"3",0,1,1,"{0}"'.format(label_part_no),
        'TEXT 860,85,"3",0,1,1,"(REV{0})"'.format(revision),
        'BARCODE 100,190,"128",280,0,0,2,5,"{0}"'.format(barcode_text),
        'TEXT 45,515,"3",0,1,1,"{0}"'.format(barcode_text),
        'TEXT 45,610,"4",0,2,2,"{0}"'.format(color),
    ])
    if side_text:
        lines.append('TEXT 45,700,"4",0,2,2,"{0}"'.format(side_text))
    if test_marker:
        lines.append('TEXT 45,850,"2",0,1,1,"{0}"'.format(test_marker))
    lines.append("PRINT 1,1")
    return "\r\n".join(lines) + "\r\n"


def generate_idprt_tspl(part, barcode, **kwargs) -> str:
    """Explicit printer-named alias used by the production adapter."""

    return generate_tspl(part, barcode, **kwargs)


def generate_tspl_batch(part, barcodes: Iterable[str], **kwargs) -> str:
    """Generate one complete TSPL block per unique barcode.

    Duplicate serials are rejected because printing the same production serial
    more than once is never an acceptable batching optimization.
    """

    values = list(barcodes)
    if not values:
        raise TsplLabelError("at least one barcode is required")
    normalized = [sanitize_tspl_barcode(value) for value in values]
    if len(normalized) != len(set(normalized)):
        raise TsplLabelError("duplicate barcodes are not allowed")
    return "".join(generate_tspl(part, value, **kwargs) for value in normalized)
