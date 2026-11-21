"""Opt-in Code 128 layout for three-column scan-v2 ZPL."""

from dataclasses import dataclass
import re

from .label_output import LabelOutputError
from .printer_reference.zpl import mm_to_dots


@dataclass(frozen=True)
class ScanLayout:
    quiet_zone_10x: bool
    narrow_bar_3dot: bool
    label_feed_length_mm: int


def scan_layout(config):
    quiet = config.get("quiet_zone_10x", False)
    narrow = config.get("narrow_bar_3dot", False)
    if type(quiet) is not bool or type(narrow) is not bool:
        raise LabelOutputError("LABEL_LAYOUT_INVALID", "Barcode trial switches must be true or false")
    length = config.get("label_feed_length_mm", 60)
    if (type(length) is not int or not 60 <= length <= 100
            or ("label_feed_length_mm" in config and not narrow)):
        raise LabelOutputError("LABEL_LAYOUT_INVALID", "60–100 mm feed length requires the 3-dot option")
    return ScanLayout(quiet, narrow, length) if quiet or narrow else None


def render_scan_layout(cells, barcode, percent, options, offsets, shift_x, shift_y, feed_dots):
    """Center the barcode on the die after global registration is applied.

    Rotated neighboring text occupies different cross-feed bands. Check those
    bands conservatively so its ink cannot occupy either 10X quiet zone.
    """
    from .barcode_graphic import graphic_field, scaled_bits, symbol_bits

    if options.narrow_bar_3dot:
        bits = "".join(bit * 3 for bit in symbol_bits(barcode))
        quiet = 30
    else:
        bits = scaled_bits(barcode, percent)
        quiet = (20 * percent + 99) // 100
    width = len(bits)
    leading = (feed_dots - width) // 2
    trailing = feed_dots - width - leading
    if min(leading, trailing) < quiet:
        raise LabelOutputError(
            "LABEL_CONTENT_OVERFLOW",
            f"Barcode and 10X quiet zones require {width + 2 * quiet} feed dots",
        )
    command_y = leading - shift_y
    if command_y < 0 or command_y + width > feed_dots:
        raise LabelOutputError("LABEL_CONTENT_OVERFLOW", "Y registration would clip the staged barcode")

    output, barcode_bands, text_bands = [], [], []
    for offset, body in zip(offsets, cells, strict=True):
        fields = []
        seen_barcode = False
        for field in re.findall(r"\^FO.*?\^FS", body, re.S):
            origin = re.match(r"\^FO(-?\d+),(-?\d+)", field)
            x = int(origin[1])
            bc = re.search(r"\^BCR,(\d+)", field)
            font = re.search(r"\^A0R,(\d+),", field)
            if bc and not seen_barcode:
                bars = int(bc[1])
                physical_left = x + shift_x
                if (x < offset or x + bars > offset + mm_to_dots(30)
                        or physical_left < offset or physical_left + bars > offset + mm_to_dots(30)):
                    raise LabelOutputError("LABEL_CONTENT_OVERFLOW", "X registration exceeds the barcode die")
                barcode_bands.append((physical_left, physical_left + bars))
                fields.append(graphic_field(x, command_y, "R", bars, bits))
                seen_barcode = True
            elif font and not bc:
                text_bands.append((x + shift_x, x + shift_x + int(font[1])))
                fields.append(field)
            else:
                raise LabelOutputError("LABEL_LAYOUT_INVALID", "Unsupported field in the barcode trial layout")
        if not seen_barcode:
            raise LabelOutputError("LABEL_LAYOUT_INVALID", "Barcode field missing from scan-v2")
        output.append("\n".join(fields) + "\n")
    if any(b0 < t1 and t0 < b1 for b0, b1 in barcode_bands for t0, t1 in text_bands):
        raise LabelOutputError("LABEL_CONTENT_OVERFLOW", "Text could encroach on the barcode scan band")
    return output
