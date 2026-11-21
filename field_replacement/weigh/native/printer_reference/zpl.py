import re

from .custom_models import get_custom_model_template


DOTS_PER_MM_300 = 300 / 25.4
OLED_55_C7_97 = "OLED 55 - C7/97"
SIZE_MM = {
    "55": (50, 105),
    "65": (50, 105),
    "75": (60, 30),
    OLED_55_C7_97: (60, 30),
}
SIZE_DOTS = {
    "55": (591, 1240),
    "65": (591, 1240),
    "75": (709, 354),
    OLED_55_C7_97: (709, 354),
}


def clean_zpl_field(value):
    text = str(value)
    return text.replace("^", " ").replace("~", " ")


def apply_offsets(zpl_text, left_offset=0, upper_offset=0):
    try:
        dx = int(left_offset)
        dy = int(upper_offset)
    except (TypeError, ValueError):
        dx = 0
        dy = 0
    if dx == 0 and dy == 0:
        return zpl_text

    def replace_field_origin(match):
        x_value = int(match.group(1)) + dx
        y_value = int(match.group(2)) + dy
        return "^FO{0},{1}".format(x_value, y_value)

    return re.sub(r"\^FO(-?\d+),(-?\d+)", replace_field_origin, zpl_text)


def mm_to_dots(mm_value):
    return int(round(float(mm_value) * DOTS_PER_MM_300))


def get_label_dots(part):
    return SIZE_DOTS.get(str(part.size), SIZE_DOTS["55"])


def is_two_column_part(part):
    return str(part.size) in ("55", "65")


def generate_zpl(part, barcode, config, quantity=1, second_barcode=None):
    custom_template = get_custom_model_template(str(part.size))
    if custom_template:
        return generate_custom_zpl(part, barcode, config, custom_template, quantity=quantity, second_barcode=second_barcode)
    if str(part.size) == OLED_55_C7_97:
        return generate_oled_55_zpl(part, barcode, config, quantity=quantity)
    if str(part.size) == "75":
        return generate_75_zpl(part, barcode, config, quantity=quantity)
    return generate_vertical_zpl(part, barcode, config, quantity=quantity, second_barcode=second_barcode)


class SafeTemplateValues(dict):
    def __missing__(self, key):
        return "{" + str(key) + "}"


def generate_custom_zpl(part, barcode, config, zpl_template, quantity=1, second_barcode=None):
    values = SafeTemplateValues(
        {
            "MODEL": clean_zpl_field(part.size),
            "SIZE": clean_zpl_field(part.size),
            "SIDE": clean_zpl_field(part.side),
            "PART_NO": clean_zpl_field(part.part_no),
            "LABEL_PART_NO": clean_zpl_field(part.label_text()),
            "COLOR": clean_zpl_field(part.color_zpl or part.color_ko or part.color_zh),
            "COLOR_KO": clean_zpl_field(part.color_ko),
            "COLOR_ZH": clean_zpl_field(part.color_zh),
            "COLOR_ZPL": clean_zpl_field(part.color_zpl),
            "REVISION": clean_zpl_field(part.revision or "00"),
            "BARCODE": clean_zpl_field(barcode),
            "SECOND_BARCODE": clean_zpl_field(second_barcode or ""),
            "QTY": clean_zpl_field(quantity),
            "QUANTITY": clean_zpl_field(quantity),
        }
    )
    try:
        rendered = str(zpl_template).format_map(values)
    except (KeyError, IndexError, ValueError) as exc:
        raise ValueError("invalid custom ZPL template: {0}".format(exc))
    if not rendered.endswith("\n"):
        rendered += "\n"
    return apply_offsets(
        rendered,
        left_offset=config.get("left_offset", 0),
        upper_offset=config.get("upper_offset", 0),
    )


def generate_vertical_zpl(part, barcode, config, quantity=1, second_barcode=None):
    label_width, length = get_label_dots(part)
    gap_dots = mm_to_dots(config.get("vertical_column_gap_mm", 2.5))
    default_gap_dots = mm_to_dots(2.5)
    width = (label_width * 2) + gap_dots
    left_offset = int(config.get("left_offset", 0))
    upper_offset = int(config.get("upper_offset", 0))
    size_labels = {
        "55": "50/55",
        "65": "60/65",
    }
    size_text = size_labels.get(str(part.size), clean_zpl_field(part.size))
    side_text = clean_zpl_field(part.side)
    barcode = clean_zpl_field(barcode)
    second_barcode = clean_zpl_field(second_barcode) if second_barcode else None
    color = clean_zpl_field(part.color_zpl)
    label_text = clean_zpl_field(part.label_text())
    revision = clean_zpl_field(part.revision or "00")

    def column_lines(x_offset, column_barcode):
        label_x = 290 if x_offset == 0 else 910 + (x_offset - (label_width + default_gap_dots))
        lines = [
            "^FO{0},35^A0N,53,59^FD{1}^FS".format(20 + x_offset, size_text),
            "^FO{0},35^A0N,53,59^FD{1}^FS".format(250 + x_offset, color),
        ]
        if side_text:
            lines.append("^FO{0},35^A0N,53,59^FD{1}^FS".format(500 + x_offset, side_text))
        lines.extend(
            [
                "^FO{0},90^BCN,940,N,N,N".format(20 + x_offset),
                "^FD{0}^FS".format(column_barcode),
                "^FO{0},1050^A0N,47,35^FD{1}^FS".format(110 + x_offset, column_barcode),
                "^FO{0},1110^A0N,53,59^FD{1}^FS".format(20 + x_offset, size_text),
                "^FO{0},1110^A0N,53,59^FD{1}^FS".format(250 + x_offset, color),
            ]
        )
        if side_text:
            lines.append("^FO{0},1110^A0N,53,59^FD{1}^FS".format(500 + x_offset, side_text))
        lines.append("^FO{0},1170^A0N,30,30^FD{1}(REV{2})^FS".format(label_x, label_text, revision))
        return lines

    second_x_offset = label_width + gap_dots
    lines = [
        "^XA",
        "^PW{0}".format(width),
        "^LL{0}".format(length),
        "^CI28",
        "^LH0,0",
    ]
    lines.extend(column_lines(0, barcode))
    if second_barcode:
        lines.extend(column_lines(second_x_offset, second_barcode))

    lines.append("^XZ")
    return apply_offsets("\n".join(lines) + "\n", left_offset=left_offset, upper_offset=upper_offset)


def generate_75_zpl(part, barcode, config, quantity=1):
    return generate_small_horizontal_zpl(part, barcode, config, "70/75/86", color_source="ko")


def generate_oled_55_zpl(part, barcode, config, quantity=1):
    return generate_small_horizontal_zpl(part, barcode, config, "55/65", color_source="zpl")


def generate_small_horizontal_zpl(part, barcode, config, model_text, color_source="ko"):
    width, length = get_label_dots(part)
    left_offset = int(config.get("left_offset", 0))
    upper_offset = int(config.get("upper_offset", 0))
    barcode = clean_zpl_field(barcode)
    color = clean_zpl_field(part.color_zpl if color_source == "zpl" else part.color_ko)
    label_text = clean_zpl_field(part.label_text())
    revision = clean_zpl_field(part.revision or "00")

    lines = [
        "^XA",
        "^CI28",
        "^PW{0}".format(width),
        "^LL{0}".format(length),
        "^LH0,0",
        "^LS0",
        "",
        "^FO0,50",
        "^A0N,50,50",
        "^FB770,1,0,C",
        "^FD{0}^FS".format(clean_zpl_field(model_text)),
        "",
        "^FO530,50",
        "^A0N,20,20",
        "^FB160,1,0,R",
        "^FD{0}^FS".format(label_text),
        "",
        "^FO530,70",
        "^A0N,20,20",
        "^FB160,1,0,R",
        "^FD(REV{0})^FS".format(revision),
        "",
        "^FO100,120",
        "^BY2,2,72",
        "^BCN,120,N,N,N",
        "^FD{0}^FS".format(barcode),
        "",
        "^FO20,250",
        "^A0N,30,30",
        "^FB709,1,0,C",
        "^FD{0}^FS".format(barcode),
        "",
        "^FO30,290",
        "^A0N,44,44",
        "^FB709,1,0,C",
        "^FD{0}^FS".format(color),
        "",
        "^XZ",
    ]
    return apply_offsets("\n".join(lines) + "\n", left_offset=left_offset, upper_offset=upper_offset)


def generate_test_zpl(part, config):
    return generate_zpl(part, "TEST-{0}".format(part.part_no), config, quantity=1)
