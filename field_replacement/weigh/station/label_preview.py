"""Offline layout schematic for the PART editor; never reserves or prints labels."""
from types import SimpleNamespace
from dataclasses import asdict, is_dataclass
from ..native.label_output import get_label_output_spec
from ..native.label_designs import model_text
from .i18n import FONTS


def draw_label_preview(canvas, part, language):
    chinese = str(language).lower().startswith("zh")
    family = FONTS["zh-CN" if chinese else "ko"]
    fields = asdict(part) if is_dataclass(part) else dict(part)
    fields = {"size": "", "side": "", "label_design": "auto", "label_model_text": "",
              "part_no": "", "color_ko": "", "color_zpl": "", **fields}
    draft = SimpleNamespace(**fields)
    canvas.delete("all")
    width, height = max(canvas.winfo_width(), 500), max(canvas.winfo_height(), 180)
    title = "排版示意 · 不打印、不分配流水号" if chinese else "배치 예시 · 실제 인쇄·시리얼 발행 없음"
    canvas.create_text(width / 2, 13, text=title, fill="#596d85", font=(family, 10), tags="caption")
    if draft.size in ("55", "65") and draft.side not in ("A", "B"):
        # Blank new form still shows the stock arrangement; A/B remains required
        # by catalog validation before the operator can save this PART.
        draft.side = "A"
    try:
        spec = get_label_output_spec(draft)
    except ValueError:
        canvas.create_text(width / 2, height / 2, text="请选择型号和版式" if chinese else "모델과 기본 디자인을 선택하세요",
                           font=(family, 12), fill="#596d85", tags="empty")
        return
    scale = min((width - 50) / spec.media_width_mm, (height - 60) / spec.media_height_mm)
    row_width, row_height = spec.media_width_mm * scale, spec.media_height_mm * scale
    left, top = (width - row_width) / 2, 30
    cell_width = (spec.media_width_mm - (spec.columns - 1) * spec.column_gap_mm) / spec.columns * scale
    for column in range(spec.columns):
        x = left + column * (cell_width + spec.column_gap_mm * scale)
        canvas.create_rectangle(x, top, x + cell_width, top + row_height, fill="white", outline="#1761ad",
                                width=2, tags=("label-cell", f"column-{column}"))
        heading = model_text(draft) + (" " + draft.side if spec.label_design == "vertical_ab" else "")
        if spec.rotation_degrees == 90:
            canvas.create_text(x + cell_width * .78, top + row_height / 2, text=heading, angle=270,
                               font=(family, 8, "bold"), fill="#172b45", tags="heading")
            canvas.create_text(x + cell_width * .23, top + row_height / 2, text=draft.part_no or "PART",
                               angle=270, font=(family, 7), fill="#172b45", tags="part")
            for n in range(14):
                by = top + row_height * (.18 + n * .043)
                canvas.create_line(x + cell_width * .42, by, x + cell_width * .62, by,
                                   width=1 + n % 2, fill="#172b45", tags="sample-bars")
        else:
            canvas.create_text(x + cell_width / 2, top + row_height * .14, text=heading,
                               font=(family, 8, "bold"), fill="#172b45", tags="heading")
            for n in range(14):
                bx = x + cell_width * (.14 + n * .05)
                canvas.create_line(bx, top + row_height * .27, bx, top + row_height * .69,
                                   width=1 + n % 2, fill="#172b45", tags="sample-bars")
            canvas.create_text(x + cell_width / 2, top + row_height * .84, text=draft.part_no or "PART",
                               font=(family, 6), fill="#172b45", tags="part")
    dimensions = (f"{spec.label_width_mm:g}×{spec.label_height_mm:g} mm · {spec.columns}列 · 间距 {spec.column_gap_mm:g} mm · 横向 {spec.media_width_mm:g} mm"
                  if chinese else f"{spec.label_width_mm:g}×{spec.label_height_mm:g} mm · {spec.columns}열 · 간격 {spec.column_gap_mm:g} mm · 전체 폭 {spec.media_width_mm:g} mm")
    canvas.create_text(width / 2, height - 12, text=dimensions, font=(family, 10), fill="#1761ad", tags="dimensions")
