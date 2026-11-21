"""Operator-facing names for stable label design identifiers."""
TEXT = {
    "field": ("기본 라벨 형상", "基础标签版式"),
    "model_text": ("라벨 모델 표기", "标签型号文字"),
    "model_text_hint": ("모델 표기를 비워 두면 모델별 기본 문구를 사용합니다. 85 모델의 기본 표기는 85입니다.",
                        "型号文字留空时使用该型号的默认文字。85 型号默认显示为 85。"),
    "auto": ("모델 기본값", "使用型号默认版式"),
    "vertical_ab": ("55 / 65 A·B 세로형", "55 / 65 A·B 竖版"),
    "small_standard": ("일반 소형 라벨", "标准小标签"),
    "small_oled": ("OLED 소형 라벨", "OLED 小标签"),
    "auto_summary": ("모델에 맞는 기본 형상을 사용합니다.", "按型号自动选择默认版式。"),
    "vertical_ab_summary": ("55 / 65 모델의 A·B 방향을 구분하는 형상입니다. A 또는 B를 선택해 주세요.",
                            "适用于 55 / 65 型号，区分 A·B 方向。请选择 A 或 B。"),
    "small_standard_summary": ("75 / 85 / OLED 모델용 일반 소형 형상입니다. A/B 구분 없이 인쇄합니다.",
                               "适用于 75 / 85 / OLED 的标准小标签，不区分 A/B。"),
    "small_oled_summary": ("75 / 85 / OLED 모델용 OLED 소형 형상입니다. A/B 구분 없이 인쇄합니다.",
                           "适用于 75 / 85 / OLED 的 OLED 小标签，不区分 A/B。"),
    "side_required": ("55 / 65 모델은 A 또는 B를 선택해 주세요.", "55 / 65 型号必须选择 A 或 B。"),
    "side_not_applicable": ("75 / 85 / OLED 모델은 A/B 구분을 사용하지 않습니다.",
                            "75 / 85 / OLED 型号不使用 A/B 方向。"),
    "invalid_design": ("선택한 모델에 사용할 수 있는 라벨 형상을 선택해 주세요.",
                       "请选择适用于当前型号的标签版式。"),
    "invalid_model": ("55 / 65 / 75 / 85 / OLED 모델 중 하나를 선택하세요.",
                      "请选择 55 / 65 / 75 / 85 / OLED 型号。"),
}


def design_text(language, key):
    pair = TEXT.get(key)
    return pair[1 if str(language).lower().startswith("zh") else 0] if pair else key
