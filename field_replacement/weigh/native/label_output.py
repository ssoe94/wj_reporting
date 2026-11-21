"""Resolve physical stock and native TSPL output for the station's iF4.

Archived reference ZPL remains separate. Every production model and the explicit
TEST uses TSPL; single-column rows peel, multiple-column rows normally dispense.
"""

from dataclasses import dataclass
import math

from .idprt_tspl import sanitize_tspl_barcode, TsplLabelError
from .printer_reference.zpl import get_label_dots, mm_to_dots
from .station_catalog import TEST_MODEL, TEST_PART_NO
from .label_designs import resolve_design, THREE_COLUMN_MODELS, LabelDesignError
from .tspl_templates import build_row_fragments, TsplTemplateError


class LabelOutputError(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class LabelOutputSpec:
    command_language: str
    media_width_mm: float
    media_height_mm: float
    width_dots: int
    height_dots: int
    columns: int
    is_test: bool = False
    label_design: str = ""
    label_width_mm: float = 0
    label_height_mm: float = 0
    column_gap_mm: float = 0
    rotation_degrees: int = 0


def is_test_part(part):
    return (str(part.size), str(part.part_no)) == (TEST_MODEL, TEST_PART_NO)


def get_label_output_spec(part, config=None):
    """Describe the actual format; never infer test mode from a real model."""
    config = config or {}
    if is_test_part(part):
        return LabelOutputSpec("tspl", 100, 80, 1181, 945, 1, True)
    model = str(part.size)
    try:
        design = resolve_design(part)
    except LabelDesignError as exc:
        raise LabelOutputError(exc.code, str(exc)) from exc
    if design == "vertical_ab" and part.side not in ("A", "B"):
        raise LabelOutputError("LABEL_SIDE_REQUIRED", "55/65 labels require an A or B side")
    columns = 2 if design == "vertical_ab" else 3 if model in THREE_COLUMN_MODELS else 1
    label_width, label_height = (50, 105) if columns == 2 else (60, 30)
    if columns == 3:
        try:
            gap_mm = float(config.get("small_column_gap_mm", 3.0))
        except (TypeError, ValueError):
            raise LabelOutputError("LABEL_LAYOUT_INVALID", "Column gap must be a finite nonnegative number")
        if not math.isfinite(gap_mm) or not 0 <= gap_mm <= 20:
            raise LabelOutputError("LABEL_LAYOUT_INVALID", "Column gap must be between 0 and 20 mm")
        width_mm, height_mm = 90 + gap_mm * 2, 60
        return LabelOutputSpec("tspl", width_mm, height_mm, mm_to_dots(width_mm), mm_to_dots(height_mm),
                               3, False, design, label_width, label_height, gap_mm, 90)
    width_mm, height_mm = label_width, label_height
    width_dots, height_dots = get_label_dots(part)
    gap_mm = 0
    if columns == 2:
        try:
            gap_mm = float(config.get("vertical_column_gap_mm", 2.5))
        except (TypeError, ValueError):
            raise LabelOutputError("LABEL_LAYOUT_INVALID", "Column gap must be a finite nonnegative number")
        if not math.isfinite(gap_mm) or gap_mm < 0:
            raise LabelOutputError("LABEL_LAYOUT_INVALID", "Column gap must be a finite nonnegative number")
        width_mm = width_mm * 2 + gap_mm
        width_dots = width_dots * 2 + mm_to_dots(gap_mm)
    return LabelOutputSpec("tspl", width_mm, height_mm, width_dots, height_dots, columns,
                           False, design, label_width, label_height, gap_mm)


def automatic_label_mode(part, config=None):
    """Return physical output mode for the selected stock, without I/O."""
    spec = part if isinstance(part, LabelOutputSpec) else get_label_output_spec(part, config)
    return "peel" if spec.columns == 1 else "device"


def render_tspl_row_parts(part, barcode, config=None, *, label_mode="auto"):
    """Freeze one barcode's body at every possible column for durable queues.

    Compatible rows concatenate one preamble, selected cell variants, and the
    single epilogue. The barcode-independent layout_key covers every fixed field
    and rendering setting, so saved rows never need a current catalog to render.
    """
    config = config or {}
    from .scan_layout import scan_layout
    if scan_layout(config):
        raise LabelOutputError("LABEL_LAYOUT_UNSUPPORTED", "Barcode trial settings require native ZPL scan-v2")
    spec = get_label_output_spec(part, config)
    try:
        max_width = float(config.get("max_print_width_mm", 106))
    except (ValueError, TypeError):
        raise LabelOutputError("LABEL_LAYOUT_INVALID", "Printer width must be finite and positive") from None
    if not math.isfinite(max_width) or max_width <= 0:
        raise LabelOutputError("LABEL_LAYOUT_INVALID", "Printer width must be finite and positive")
    if spec.media_width_mm > max_width:
        raise LabelOutputError("LABEL_WIDTH_UNSUPPORTED", "Media layout exceeds this printer's print width")
    if label_mode == "auto":
        label_mode = automatic_label_mode(spec)
    if label_mode not in ("device", "peel"):
        raise LabelOutputError("INVALID_LABEL_MODE", "Label mode must be auto, device or peel")
    if label_mode == "peel" and spec.columns > 1:
        raise LabelOutputError(
            "PEEL_LAYOUT_UNSUPPORTED",
            "Multiple columns require device mode; one peel sensor cannot confirm each label",
        )
    try:
        return build_row_fragments(part, barcode, spec, config, label_mode)
    except (TsplTemplateError, TsplLabelError) as exc:
        raise LabelOutputError(getattr(exc, "code", "LABEL_CONTENT_INVALID"), str(exc)) from exc


def render_label_commands(part, barcodes, config=None, *, label_mode="auto"):
    """Render complete rows for explicit batch export/diagnostics.

    Durable production queues use render_tspl_row_parts and hold incomplete
    multi-column rows across weighings. This bounded batch helper intentionally
    allows the final row's unused cells to remain blank.
    """
    try:
        values = [sanitize_tspl_barcode(value) for value in barcodes]
    except TsplLabelError as exc:
        raise LabelOutputError("LABEL_CONTENT_INVALID", str(exc)) from exc
    if not 1 <= len(values) <= 5:
        raise LabelOutputError("INVALID_QUANTITY", "A batch requires between one and five unique labels")
    if len(values) != len(set(values)):
        raise LabelOutputError("DUPLICATE_BARCODE", "Duplicate serials cannot appear in a batch")
    parts = [render_tspl_row_parts(part, value, config, label_mode=label_mode) for value in values]
    spec = get_label_output_spec(part, config)
    commands = []
    for index in range(0, len(values), spec.columns):
        row = parts[index:index + spec.columns]
        commands.append(row[0]["preamble"] + "".join(value["cells"][column] for column, value in enumerate(row))
                        + row[0]["epilogue"])
    return commands
