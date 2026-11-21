"""Versioned element offsets in the readable, unrotated 300 DPI label space.

No barcode content is editable. This module is shared by the editor and native
ZPL renderer; queued jobs keep their already frozen fields and layout digest.
"""
import copy
import re

SETTING = 'label_elements_by_model'
SMALL_IDS = ('heading', 'label_part', 'revision', 'barcode', 'part_text', 'color')
VERTICAL_IDS = ('heading', 'color', 'side', 'barcode', 'part_text',
                'heading_bottom', 'color_bottom', 'side_bottom', 'label_part_revision')
TEST_IDS = ('heading', 'label_part', 'revision', 'barcode', 'part_text', 'color', 'side', 'test_note')
IDS = set(SMALL_IDS + VERTICAL_IDS + TEST_IDS)
DOTS_MM = 300 / 25.4
PROTECTED_TEXT = frozenset(('barcode', 'part_text', 'side', 'side_bottom'))


def part_text_key(part):
    return str(part.part_no) + '|' + str(part.side)


def validate_label_text(value):
    # Keep the native printer font/field commands. Never interpret user text as
    # ZPL (^/~) or field-block control sequences (backslash).
    if (not isinstance(value, str) or len(value) > 96
            or any(not 32 <= ord(c) <= 126 or c in '^~\\' for c in value)):
        raise ValueError('invalid_label_text')
    return value


def validate_adjustments(value):
    if not isinstance(value, dict) or len(value) > 200:
        raise ValueError('invalid_label_elements')
    for scope, elements in value.items():
        if not isinstance(scope, str) or not 1 <= len(scope) <= 160 or not isinstance(elements, dict):
            raise ValueError('invalid_label_elements')
        for name, changes in elements.items():
            if name not in IDS or not isinstance(changes, dict):
                raise ValueError('invalid_label_elements')
            for key, number in changes.items():
                if key == 'text_by_part':
                    if name in PROTECTED_TEXT or not isinstance(number, dict) or len(number) > 2000:
                        raise ValueError('invalid_label_text')
                    for part_key, text in number.items():
                        if not isinstance(part_key, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}\|[AB]?', part_key):
                            raise ValueError('invalid_label_text')
                        validate_label_text(text)
                    continue
                limit = (-1500, 1500) if key in ('dx_01mm', 'dy_01mm') else (1, 1500)
                if key not in ('dx_01mm', 'dy_01mm', 'height', 'font_width') or type(number) is not int or not limit[0] <= number <= limit[1]:
                    raise ValueError('invalid_label_elements')
            if name == 'barcode' and 'font_width' in changes:
                raise ValueError('invalid_label_elements')
    return copy.deepcopy(value)


def scope_key(part, spec):
    return str(part.size) + '|' + ('test' if spec.is_test else spec.label_design)


def element_ids(spec):
    return TEST_IDS if spec.is_test else VERTICAL_IDS if spec.columns == 2 else SMALL_IDS


def canvas_dots(spec):
    if spec.is_test:
        return spec.width_dots, spec.height_dots
    return round(spec.label_width_mm * DOTS_MM), round(spec.label_height_mm * DOTS_MM)


def adjustments_for(part, spec, config):
    changes = validate_adjustments(config.get(SETTING, {})).get(scope_key(part, spec), {})
    resolved = {}
    for name, change in changes.items():
        texts = change.pop('text_by_part', {})
        if part_text_key(part) in texts:
            change['text'] = texts[part_text_key(part)]
        if change:
            resolved[name] = change
    return resolved


def apply_elements(fields, part, spec, config, *, column_offset=0):
    changes = adjustments_for(part, spec, config)
    if not changes:
        return list(fields)
    from .label_output import LabelOutputError
    names = element_ids(spec)
    if len(fields) != len(names) or set(changes) - set(names):
        raise LabelOutputError('LABEL_LAYOUT_INVALID', 'Label element schema mismatch')
    result = []
    width, height = canvas_dots(spec)
    for name, field in zip(names, fields):
        change = changes.get(name, {})
        if not change:
            result.append(field)
            continue
        original_box = describe_field(name, field, config, part) if 'text' in change else None
        origin = re.match(r'\^FO(-?\d+),(-?\d+)', field)
        x, y = map(int, origin.groups())
        x += round(change.get('dx_01mm', 0) * DOTS_MM / 10)
        y += round(change.get('dy_01mm', 0) * DOTS_MM / 10)
        field = f'^FO{x},{y}' + field[origin.end():]
        if name == 'barcode':
            if 'height' in change:
                field = re.sub(r'\^BCN,\d+', '^BCN,' + str(change['height']), field)
        else:
            font = re.search(r'\^A0N,(\d+),(\d+)', field)
            h, w = int(font[1]), int(font[2])
            field = field[:font.start()] + f"^A0N,{change.get('height', h)},{change.get('font_width', w)}" + field[font.end():]
        if 'text' in change:
            field = re.sub(r'\^FD.*?\^FS', lambda _: '^FD' + change['text'] + '^FS', field, flags=re.S)
        box = describe_field(name, field, config, part)
        # Existing centered FB boxes can extend beyond the stock. Validate the
        # visible glyph estimate, not the FB allocation width. Barcode width is
        # exact; its mandatory quiet zones are never allowed to be cropped.
        local_x = box['x'] - column_offset
        quiet = box.get('quiet', 0)
        if original_box is not None:
            block = re.search(r'\^FB(\d+),', field)
            # The stock reference has a few FB origins extending just beyond
            # its canvas; don't widen that existing allowance with edited text.
            allowed_right = max(width, original_box['x'] - column_offset + original_box['width'])
            if (box['width'] > (int(block[1]) if block else width)
                    or local_x < 0 or local_x + box['width'] > allowed_right + .01):
                raise LabelOutputError('LABEL_CONTENT_OVERFLOW', name)
        if (y < 0 or y + box['height'] > height or local_x + box['width'] <= 0
                or local_x >= width or (name == 'barcode' and
                    (local_x - quiet < 0 or local_x + box['width'] + quiet > width))):
            raise LabelOutputError('LABEL_CONTENT_OVERFLOW', name)
        result.append(field)
    return result


def describe_field(name, field, config, part):
    origin = re.match(r'\^FO(-?\d+),(-?\d+)', field)
    x, y = map(int, origin.groups())
    text = re.search(r'\^FD(.*?)\^FS', field, re.S)[1]
    barcode = re.search(r'\^BCN,(\d+)', field)
    if barcode:
        from .barcode_graphic import scaled_bits, symbol_bits
        percent = config.get('barcode_width_by_model', {}).get(str(part.size), 100)
        bits = scaled_bits(text, percent)
        original_width = len(symbol_bits(text)) * 2
        x -= (len(bits) - original_width) // 2
        return dict(id=name, x=x, y=y, origin_x=int(origin[1]), width=len(bits),
                    height=int(barcode[1]), text=text, bits=bits, quiet=(20 * percent + 99) // 100)
    font = re.search(r'\^A0N,(\d+),(\d+)', field)
    h, w = map(int, font.groups())
    # ZPL font 0 is proportional. The preview intentionally shows an estimate;
    # actual ZPL font commands remain native and are never rasterized/substituted.
    width = max(w * .35, sum(.55 if ord(c) < 128 else 1 for c in text) * w)
    block = re.search(r'\^FB(\d+),\d+,-?\d+,([LCR])', field)
    if block:
        x += (int(block[1]) - width) * {'L': 0, 'C': .5, 'R': 1}[block[2]]
    return dict(id=name, x=x, y=y, origin_x=int(origin[1]), width=width, height=h,
                font_width=w, text=text)


def preview_elements(part, barcode, config):
    from .label_output import get_label_output_spec
    from .zpl_native import reference_fields
    spec = get_label_output_spec(part, config)
    fields = apply_elements(reference_fields(part, barcode, config, spec), part, spec, config)
    return spec, [describe_field(name, field, config, part)
                  for name, field in zip(element_ids(spec), fields)]
