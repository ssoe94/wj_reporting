"""Operator-facing automatic iF4 stock policy and connection diagnostics."""

TEXT = {
    'zpl_required': ('프린터를 ZPL 모드로 설정한 뒤 연결 테스트를 다시 실행하세요. 인쇄 명령은 보내지 않았습니다.',
                     '请将打印机设为 ZPL 模式后重新测试连接。未发送打印指令。'),
    "automatic_policy": ("모델에 따라 자동 · 1열 박리 / 2·3열 일반 배출",
                         "按型号自动设置 · 单列剥离 / 双列、三列普通出纸"),
    "automatic_policy_detail": (
        "모든 모델을 300 DPI ZPL로 인쇄합니다. OLED·TEST 1열은 자동박리, 55·65 2열과 75·85 3열은 일반 배출로 자동 설정합니다.\n"
        "1열은 라벨 감지 센서가 이전 라벨 제거를 확인한 뒤 다음 라벨을 전송합니다. 2·3열은 행이 채워지면 전송합니다.",
        "所有型号均采用 300 DPI ZPL 打印。OLED、TEST 单列自动剥离；55、65 双列及 75、85 三列自动采用普通出纸。\n"
        "单列由取标传感器确认上一张已取走后再发送下一张；双列、三列凑满一行后发送。"),
    "tspl_required": (
        "프린터의 TSPL 통신을 확인하지 못했습니다. 연결 준비가 완료되지 않았습니다. 프린터의 현재 명령 모드를 확인한 뒤 연결 테스트를 다시 실행하세요.",
        "未能确认打印机的 TSPL 通信，连接尚未就绪。请确认打印机当前指令模式后重新运行连接测试。"),
}


def text(language, key):
    return TEXT[key][1 if language == "zh-CN" else 0]
