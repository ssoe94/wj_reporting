"""300 dpi reference ZPL fields, with immutable per-column variants.

No font substitution or text fitting. Three-column stock changes only field
orientation/origin; the original font, field block and barcode commands remain.
"""
from dataclasses import asdict, replace
import hashlib
import json
import re

from .label_output import get_label_output_spec, automatic_label_mode, LabelOutputError
from .label_templates import small_single, vertical_row
from .printer_reference.zpl import mm_to_dots, apply_offsets, clean_zpl_field
from .print_offsets import OFFSET_KEYS, normalize_offset, offset_dots
from .label_elements import apply_elements, adjustments_for
from .scan_layout import scan_layout, render_scan_layout

VERSION = 'reference-zpl-300-v1'


def _number(config, key, default, low, high):
    value = config.get(key, default)
    if type(value) is not int or not low <= value <= high:
        raise LabelOutputError('LABEL_LAYOUT_INVALID', key + ' is out of range')
    return value


def reference_fields(part, barcode, config, spec):
    """Return reference ^FO...^FS fields; no printer setup or output command."""
    clean_config = dict(config, left_offset=0, upper_offset=0)
    if spec.is_test:
        # Keep TEST on its explicit 100 x 80 stock and outside production designs.
        fields = [f'^FO45,45^A0N,64,64^FD60/65^FS',
            f'^FO760,50^A0N,24,24^FD{clean_zpl_field(part.label_text())}^FS',
            f'^FO860,85^A0N,24,24^FD(REV{clean_zpl_field(part.revision or "00")})^FS',
            f'^FO100,190^BY2,2,280^BCN,280,N,N,N^FD{barcode}^FS',
            f'^FO45,515^A0N,32,32^FD{barcode}^FS',
            f'^FO45,610^A0N,64,64^FD{clean_zpl_field(part.color_zpl)}^FS',
            f'^FO45,700^A0N,64,64^FDSIDE {clean_zpl_field(part.side)}^FS',
            '^FO45,850^A0N,24,24^FD65 TEST / 100x80^FS']
        return fields
    if spec.columns == 2:
        text = vertical_row(part, [barcode], clean_config)
    else:
        # 85 uses exactly the same 60 x 30 source canvas as 75. Only the
        # requested heading is model-specific, never the barcode/PART identity.
        text = small_single(part, barcode, clean_config, spec.label_design)
    return re.findall(r'\^FO.*?\^FS', text, re.S)


def rotate_field(field, offset, source_height):
    """Clockwise rotation of original text/barcode bounding-box origins."""
    origin = re.match(r'\^FO(-?\d+),(-?\d+)', field)
    font = re.search(r'\^A0N,(\d+),(\d+)', field)
    barcode = re.search(r'\^BCN,(\d+)', field)
    if not origin or not (font or barcode):
        raise LabelOutputError('LABEL_LAYOUT_INVALID', 'Unsupported reference field rotation')
    height = int((font or barcode)[1])
    x, y = map(int, origin.groups())
    if source_height - y - height < 0:
        raise LabelOutputError('LABEL_CONTENT_OVERFLOW', 'Reference field exceeds the 30 mm canvas')
    result = f'^FO{offset + source_height - y - height},{x}' + field[origin.end():]
    return result.replace('^A0N,', '^A0R,').replace('^BCN,', '^BCR,')


def render_zpl_row_parts(part, barcode, config=None, *, label_mode='auto'):
    config = config or {}
    if config.get('dpi', 300) != 300:
        raise LabelOutputError('LABEL_LAYOUT_INVALID', 'Reference ZPL requires a 300 dpi print head')
    if not re.fullmatch(r'[A-Za-z0-9_.-]+', barcode or ''):
        raise LabelOutputError('LABEL_CONTENT_INVALID', 'Invalid barcode characters')
    spec = replace(get_label_output_spec(part, config), command_language='zpl')
    if spec.media_width_mm > config.get('max_print_width_mm', 106):
        raise LabelOutputError('LABEL_WIDTH_UNSUPPORTED', 'Stock exceeds print head width')
    mode = automatic_label_mode(spec) if label_mode == 'auto' else label_mode
    if mode not in ('device', 'peel') or (mode == 'peel' and spec.columns != 1):
        raise LabelOutputError('PEEL_LAYOUT_UNSUPPORTED', 'Peel requires single-column stock')
    darkness = _number(config, 'zpl_darkness', 6, 0, 30)
    speed = _number(config, 'zpl_speed', 2, 1, 5)
    dx = _number(config, 'left_offset', 0, -200, 200)
    dy = _number(config, 'upper_offset', 0, -200, 200)
    try:
        registration = {key: normalize_offset(config.get(key, '0')) for key in OFFSET_KEYS}
        shift_x, shift_y = [offset_dots(registration[key]) for key in OFFSET_KEYS]
    except ValueError as exc:
        raise LabelOutputError('LABEL_LAYOUT_INVALID', 'Invalid print offset') from exc
    percent = config.get('barcode_width_by_model', {}).get(str(part.size), 100)
    if type(percent) is not int or percent not in (100, 120):
        raise LabelOutputError('LABEL_LAYOUT_INVALID', 'Invalid barcode width trial')
    fields = apply_elements(reference_fields(part, barcode, config, spec), part, spec, config)
    revision = config.get('small_label_revision_by_model', {}).get(str(part.size), 'reference')
    options = scan_layout(config)
    if options and (spec.columns != 3 or revision != 'scan-v2'):
        raise LabelOutputError('LABEL_LAYOUT_UNSUPPORTED', 'Barcode trial settings require three-column scan-v2')
    # v2's footer reaches the readable bottom edge. Move this design's origin
    # 40 dots across the stock so the commissioned X=-3 mm does not crop it.
    # This is a fixed, versioned design origin, not a silent clamp of UI offsets.
    design_origin_x = 40 if revision == 'scan-v2' and spec.columns == 3 else 0
    cells, offsets = [], []
    for column in range(spec.columns):
        offset = mm_to_dots(column * (30 + spec.column_gap_mm)) if spec.columns == 3 else column * (591 + mm_to_dots(spec.column_gap_mm))
        offsets.append(offset)
        if spec.columns == 3:
            body = '\n'.join(rotate_field(f, offset, mm_to_dots(30)) for f in fields)
        elif spec.columns == 2 and column == 1:
            # Retain the reference's one-dot correction of the second PART line.
            full = vertical_row(part, [barcode, barcode], dict(config, left_offset=0, upper_offset=0))
            both = re.findall(r'\^FO.*?\^FS', full, re.S)
            body = '\n'.join(apply_elements(both[len(fields):], part, spec, config, column_offset=offset))
        else:
            body = '\n'.join(fields)
        if percent != 100 and not options:
            from .barcode_graphic import widen_field
            axis_start = offset if spec.columns == 2 else 0
            axis_length = 591 if spec.columns == 2 else spec.height_dots if spec.columns == 3 else spec.width_dots
            body = '\n'.join(widen_field(field, barcode, percent, axis_start, axis_length)
                             for field in re.findall(r'\^FO.*?\^FS', body, re.S))
        cells.append(apply_offsets(body, dx + design_origin_x, dy) + '\n')
    if options:
        spec = replace(spec, height_dots=mm_to_dots(options.label_feed_length_mm),
                       media_height_mm=options.label_feed_length_mm,
                       label_width_mm=options.label_feed_length_mm)
        cells = render_scan_layout(cells, barcode, percent, options, offsets, shift_x, shift_y, spec.height_dots)
    preamble = '\n'.join(['^XA', f'~SD{darkness}', '^MD0', f'^PR{speed}', '^MTT',
        '^MMP' if mode == 'peel' else '^MMT', '^PON', '^FWN', '^CI28',
        f'^PW{spec.width_dots}', f'^LL{spec.height_dots}', '^LH0,0',
        f'^LS{-shift_x}', f'^LT{shift_y}', '^BY2,2,72']) + '\n'
    layout = {**asdict(spec), 'renderer':VERSION, 'dpi':300, 'label_mode':mode,
              'darkness':darkness, 'speed':speed, 'left_offset':dx, 'upper_offset':dy,
              'part':asdict(part)}
    if percent != 100:
        layout['barcode_width_percent'] = percent
    if revision != 'reference':
        layout['small_label_revision'] = revision
    if design_origin_x:
        layout['design_origin_x_dots'] = design_origin_x
    if options:
        layout['scan_layout'] = asdict(options)
    elements = adjustments_for(part, spec, config)
    if elements:
        layout['label_elements'] = elements
    layout.update({key: value for key, value in registration.items() if offset_dots(value)})
    key = hashlib.sha256(json.dumps(layout,sort_keys=True,ensure_ascii=True).encode('ascii')).hexdigest()
    return {'preamble':preamble,'cells':cells,'epilogue':'^PQ1,0,1,N\n^XZ\n',
            'columns':spec.columns,'label_mode':mode,'layout':layout,'layout_key':key}
