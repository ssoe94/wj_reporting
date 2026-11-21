"""Station base designs. Original reference templates remain available for audit."""
from .printer_reference.zpl import (apply_offsets, clean_zpl_field, generate_small_horizontal_zpl,
                                   generate_vertical_zpl, mm_to_dots)
from .label_designs import model_text


def vertical_row(part, barcodes, config):
    text = generate_vertical_zpl(part, barcodes[0], config,
                                 second_barcode=barcodes[1] if len(barcodes) > 1 else None)
    old_heading = {"55": "50/55", "65": "60/65"}[str(part.size)]
    heading = clean_zpl_field(model_text(part))
    if getattr(part, "label_model_text", ""):
        from .label_output import LabelOutputError
        width = min(59, 230 // max(1, sum(1 if ord(c) < 128 else 2 for c in heading)))
        if width < 14:
            raise LabelOutputError("LABEL_CONTENT_OVERFLOW", "Model text does not fit the vertical header")
        return text.replace("^A0N,53,59^FD" + old_heading + "^FS", f"^A0N,53,{width}^FD" + heading + "^FS")
    return text


def small_single(part, barcode, config, design):
    text = generate_small_horizontal_zpl(part, barcode, config, model_text(part),
                                         color_source="zpl" if design == "small_oled" else "ko")
    if getattr(part, "label_model_text", ""):
        from .label_output import LabelOutputError
        width = min(50, 480 // max(1, sum(1 if ord(c) < 128 else 2 for c in model_text(part))))
        if width < 14:
            raise LabelOutputError("LABEL_CONTENT_OVERFLOW", "Model text does not fit the small header")
        text = text.replace("^A0N,50,50", f"^A0N,50,{width}")
    revision = config.get('small_label_revision_by_model', {}).get(str(part.size))
    if revision in ('scan-v1', 'scan-v2'):
        # Edit in the readable 60 x 30 coordinate system, BEFORE stock rotation.
        # Keep the original reference untouched and identify this trial in each job.
        text = text.replace('^FO0,50', '^FO24,50')
        text = text.replace('^FO530,50', '^FO554,50').replace('^FO530,70', '^FO554,70')
        text = text.replace('^FO100,120', '^FO100,108').replace('^BCN,120,', '^BCN,144,')
        text = text.replace('^FO20,250', '^FO20,260').replace('^A0N,30,30', '^A0N,24,18')
        # Compact the footer to clear the taller bars and the current left offset.
        text = text.replace('^FO30,290', '^FO30,288').replace('^A0N,44,44', '^A0N,28,28')
        original_color = clean_zpl_field(part.color_zpl if design == 'small_oled' else part.color_ko)
        text = text.replace('^FD' + original_color + '^FS', '^FD' + clean_zpl_field(part.color_zpl) + '^FS')
        if revision == 'scan-v2':
            text = text.replace('^FO24,50', '^FO0,50')
            # Keep the barcode's top fixed: extend ONLY its lower edge by 24 dots.
            text = text.replace('^BCN,144,', '^BCN,168,')
            text = text.replace('^FO20,260', '^FO20,290').replace('^A0N,24,18', '^A0N,28,22')
            text = text.replace('^FO30,288', '^FO30,318').replace('^A0N,28,28', '^A0N,36,36')
    return text


def small_three_row(part, barcodes, config, design, gap_mm=3.0):
    """Rotate each 60 x 30 design clockwise on 30 x 60 stock, three across.

    Origins use independently rounded millimetre positions to avoid cumulative
    dot rounding. Each occupied cell contains exactly one unique Code 128.
    The unoccupied cells at the end of a batch have no printable fields.
    """
    from .label_output import LabelOutputError
    cell_width, cell_height = mm_to_dots(30), mm_to_dots(60)
    width = mm_to_dots(90 + 2 * gap_mm)
    lines = ["^XA", "^CI28", f"^PW{width}", f"^LL{cell_height}", "^LH0,0", "^LS0"]
    color = part.color_zpl if design == "small_oled" else part.color_ko

    for column, barcode in enumerate(barcodes):
        offset = mm_to_dots(column * (30 + gap_mm))

        def rotated_text(x, y, box_width, height, font_width, value, align="C"):
            # ^FO is the upper-left bounding area, independent of orientation.
            value = clean_zpl_field(value)
            # ^FB with max-lines=1 overwrites the last line on overflow. Use a
            # conservative maximum glyph advance and fit within a readable
            # minimum instead of relying on wrapping or clipping.
            cells = sum(1 if ord(char) < 128 else 2 for char in value)
            minimum_width = 10 if font_width <= 20 else 14
            fitted_width = min(font_width, box_width // max(cells, 1))
            if fitted_width < minimum_width:
                raise LabelOutputError("LABEL_CONTENT_OVERFLOW", "Label text exceeds the available field width")
            lines.extend([f"^FO{offset + cell_width - y - height},{x}",
                          f"^A0R,{height},{fitted_width}", f"^FB{box_width},1,0,{align}",
                          "^FD" + value + "^FS"])

        rotated_text(20, 30, 480, 55, 50, model_text(part))
        rotated_text(505, 40, 184, 22, 20, part.label_text(), "R")
        rotated_text(505, 64, 184, 22, 20, "(REV" + (part.revision or "00") + ")", "R")
        # Fixed subset B gives a deterministic fit and preserves the complete
        # identity. Don't shrink modules or crop an overlong custom PART barcode.
        barcode_width = (11 * (len(barcode) + 2) + 13) * 2
        if barcode_width > cell_height - 40:
            raise LabelOutputError("LABEL_CONTENT_OVERFLOW", "Barcode does not fit the 60 mm label at the selected module width")
        barcode_x = (cell_height - barcode_width) // 2
        lines.extend([f"^FO{offset + cell_width - 116 - 120},{barcode_x}",
                      "^BY2,2,120", "^BCR,120,N,N,N", "^FD>:" + barcode + "^FS"])
        rotated_text(20, 250, cell_height - 40, 30, 28, barcode)
        rotated_text(20, 295, cell_height - 40, 44, 40, color)
    lines.extend(["^PQ1,0,1,N", "^XZ"])
    return apply_offsets("\n".join(lines) + "\n", config.get("left_offset", 0), config.get("upper_offset", 0))
