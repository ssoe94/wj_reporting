"""Bilingual device setup dialog; changes are applied by the main application."""
from datetime import datetime
import tkinter as tk
from tkinter import ttk, messagebox

from .device_controls import validate_legacy_devices
from .tspl_mode_i18n import TEXT as TSPL_COPY
from .ui_forms import scrollable_body
from .dialog_language import DialogLanguage

COPY = {
    "fixed_protocol": ("iF4 · ZPL · 300 DPI (고정)", "iF4 · ZPL · 300 DPI (固定)"),
    "title": ("장비 설정", "设备设置"),
    "printer": ("라벨 프린터 (300 dpi)", "标签打印机（300 dpi）"),
    "mode": ("출력 방식", "输出方式"),
    "sim": ("시뮬레이션 · 실제 전송 없음", "模拟 · 不发送到打印机"),
    "tcp": ("LAN · TCP 9100", "网络 · TCP 9100"),
    "usb": ("USB · Windows RAW", "USB · Windows RAW"),
    "idprt_usb": ("USB · iDPRT iF4 (300 dpi)", "USB · iDPRT iF4（300 dpi）"),
    "protocol": ('인쇄 형상 / 언어', '打印版式 / 指令'),
    "zpl_original": ('원본 ZPL · 300 dpi', '原版 ZPL · 300 dpi'),
    "tspl_legacy": ('TSPL 변환 · 이전 방식', 'TSPL 转换 · 旧版'),
    "darkness": ('인쇄 농도 · 작을수록 연함', '打印浓度 · 数值越小越浅'),
    "protocol_note": ('iF4 · 300 DPI ZPL 고정입니다. 농도 0~30, 모델별 박리·열 수는 자동입니다.',
                      'iF4 固定使用 300 DPI ZPL。浓度 0~30，剥离模式和列数按型号自动设置。'),
    "host": ("프린터 IP / 호스트", "打印机 IP / 主机名"),
    "port": ("TCP 포트", "TCP 端口"),
    "queue": ("Windows 프린터 이름", "Windows 打印机名称"),
    "idprt_device": ("iDPRT USB 장치", "iDPRT USB 设备"),
    "idprt_scan": ("새로고침으로 연결 상태 확인", "刷新以检查连接状态"),
    "idprt_none": ("연결된 호환 장치 없음", "未连接兼容设备"),
    "idprt_many": ("호환 장치 {count}대 감지 · 1대만 연결해 주세요", "检测到 {count} 台兼容设备 · 请仅连接一台"),
    "idprt_scan_failed": ("장치 조회 실패: {error}", "设备检测失败：{error}"),
    "idprt_format_help": TSPL_COPY["automatic_policy_detail"],
    "idprt_automatic_policy": TSPL_COPY["automatic_policy"],
    "refresh": ("장치 목록 새로고침", "刷新设备列表"),
    "light": ("USB 신호등 / 부저", "USB 信号灯 / 蜂鸣器"),
    "virtual": ("가상 신호등 + PC 부저", "虚拟信号灯 + 电脑蜂鸣音"),
    "patlite": ("PATLITE LR6-USB", "PATLITE LR6-USB"),
    "k50l": ("USB · K50L 3색 신호등 + 부저", "USB · K50L 三色信号灯 + 蜂鸣器"),
    "device": ("PATLITE USB 장치", "PATLITE USB 设备"),
    "light_serial_port": ("K50L COM 포트", "K50L COM 端口"),
    "k50l_protocol": ("K50L 통신: 9600 baud · 8비트 · 짝수 패리티 · 정지 1비트 (8E1)",
                      "K50L 通信：9600 波特率 · 8 数据位 · 偶校验 · 1 停止位（8E1）"),
    "auto": ("자동 선택 (장치가 1대일 때)", "自动选择（仅连接一台时）"),
    "seed": ("시리얼 기준 조정 (선택)", "调整流水号基准（可选）"),
    "last": ("오늘 마지막 사용 시리얼 (10진수)", "今日最后使用流水号（十进制）"),
    "seed_help": ("선택한 PART / 오늘 기록이 없으면 자동으로 00부터 시작하며 첫 라벨은 0001입니다.\n기존 기록은 이어서 사용합니다. 오늘 다른 곳에서 발행한 번호가 있을 때만 마지막 번호를 조정하세요.",
                  "当前 PART 今日没有记录时，自动以 00 为基准，首张标签为 0001。\n已有记录会接续使用。仅在今日已由其他程序或电脑发放过号码时调整最后使用的号码。"),
    "seed_button": ("조정값 저장", "保存调整值"),
    "seed_done": ("시리얼 기준을 저장했습니다.", "流水号基准已保存。"),
    "save": ("설정 적용", "应用设置"),
    "cancel": ("닫기", "关闭"),
    "failed": ("설정을 확인해 주세요.", "请检查设置。"),
    "mode_help": ("실제 출력은 USB 저울 입력에서만 사용합니다.\n전송 완료는 용지 출력 완료 확인과 구분해 표시합니다.",
                  "实际输出仅可与 USB 秤输入一起使用。\n发送完成与纸张实际打印完成分开显示。"),
    "printer_host_required": ("프린터 IP 또는 호스트를 입력해 주세요.", "请输入打印机 IP 或主机名。"),
    "windows_printer_required": ("Windows 프린터 이름을 선택해 주세요.", "请选择 Windows 打印机名称。"),
    "invalid_port": ("포트는 1~65535 사이 정수여야 합니다.", "端口必须为 1~65535 的整数。"),
    "invalid_light_serial_port": ("K50L 포트는 COM10과 같은 COM 번호를 선택해 주세요.", "K50L 端口请选择 COM10 等 COM 编号。"),
    "invalid_settings": ("설정값 형식을 확인해 주세요.", "请检查设置值格式。"),
    "invalid_completion_mode": ("작업 완료 방식을 수동 또는 자동으로 선택해 주세요.", "请选择手动或自动完成方式。"),
    "part_required": ("먼저 모델과 PART를 선택하고 작업을 시작해 주세요.", "请先选择型号和 PART 并开始作业。"),
    "peel_test": ("시뮬레이션에서도 박리 대기 / 작업 완료 확인 시험", "模拟模式也测试剥离等待 / 作业完成确认"),
    "label_mode": ("라벨 배출 방식", "标签输出模式"),
    "label_device": ("프린터에 설정된 방식 유지", "使用打印机当前模式"),
    "idprt_label_device": ("일반 배출 · 자동박리 대기 끔", "普通出纸 · 关闭剥离等待"),
    "label_peel": ("자동박리 · 한 장씩 가져갈 때까지 대기", "自动剥离 · 逐张等待取走"),
    "idprt_peel_help": ("iDPRT 일반 배출은 라벨 제거를 기다리지 않습니다. 자동박리 대기에는 장착된 라벨 감지 센서가 필요합니다.\n모듈을 설치하거나 이동한 뒤에는 한 장을 떼기 전 다음 장이 기다리는지 확인하세요.",
                        "iDPRT 普通出纸不等待取走标签。自动剥离等待需要安装标签检测传感器。\n安装或移动模块后，请确认取走一张前，下一张会保持等待。"),
    "completion_automatic": ("자동 저장·다음 계량 (iDPRT USB: PC 대기 목록 사용)", "自动保存并继续称重（iDPRT USB：使用 PC 待发送列表）"),
    "completion_help": ("iDPRT USB는 계량 결과를 PC에 먼저 저장하고 준비 신호에 따라 순서대로 전송합니다. PC 대기 한도는 100장입니다.\n다른 출력 방식은 정상 전송 후 다음 계량으로 넘어갑니다. 전송 완료는 실제 인쇄·라벨 수거 확인과 다릅니다.",
                        "iDPRT USB 先将称重结果保存在 PC，再按就绪信号依次发送。PC 待发送上限为 100 张。\n其他输出方式在发送成功后进入下一次称重。已发送不代表已确认打印或取标。"),
}

PRINTER_MODES = (
    ("simulation", "sim"),
    ("tcp", "tcp"),
    ("windows_raw", "usb"),
    ("idprt_usb", "idprt_usb"),
)

LIGHT_MODES = (("virtual", "virtual"), ("patlite_usb", "patlite"), ("k50l_serial", "k50l"))


def light_mode_options(language):
    language_index = 1 if language == "zh-CN" else 0
    return [(mode, COPY[label_key][language_index]) for mode, label_key in LIGHT_MODES]


def k50l_port_options(language, devices, selected=""):
    """Keep an explicitly selected port when it is temporarily disconnected."""
    language_index = 1 if language == "zh-CN" else 0
    options = [("", COPY["auto"][language_index])]
    seen = {""}
    for item in devices:
        port = item["port"]
        if port and port not in seen:
            options.append((port, item.get("label") or port))
            seen.add(port)
    if selected and selected not in seen:
        options.append((selected, selected))
    return options


def printer_mode_options(language):
    """Return stable persisted keys with their localized operator labels."""
    language_index = 1 if language == "zh-CN" else 0
    return [(mode, COPY[label_key][language_index]) for mode, label_key in PRINTER_MODES]


def label_mode_options(language, printer_mode):
    """iF4 has one automatic policy; other transports retain manual choices.

    The automatic key is presentation only. Persisted legacy label_mode remains
    device/peel, while iF4's runtime resolves its actual mode for each model.
    """
    language_index = 1 if language == "zh-CN" else 0
    if printer_mode == "idprt_usb":
        return [("auto", COPY["idprt_automatic_policy"][language_index])]
    return [("device", COPY["label_device"][language_index]),
            ("peel", COPY["label_peel"][language_index])]


def idprt_device_summary(language, devices):
    """Format USB discovery without persisting a volatile interface path."""
    language_index = 1 if language == "zh-CN" else 0
    tr = lambda key: COPY[key][language_index]
    if not devices:
        return tr("idprt_none")
    if len(devices) != 1:
        return tr("idprt_many").format(count=len(devices))
    item = devices[0]
    if not isinstance(item, dict):
        return str(item)
    label = item.get("label")
    if label:
        return str(label)
    model = item.get("model") or "iDPRT iF4"
    serial = item.get("serial") or item.get("serial_number")
    return str(model) + ((" · " + str(serial)) if serial else "")


def open_device_settings(parent, settings, language, on_apply, on_seed, part_label="", initial_serial=0, *, change_language=None):
    from field_agent.weigh.hardware_io import list_windows_printers, list_signal_devices
    dialog = tk.Toplevel(parent)
    locale = DialogLanguage(dialog, language, change_language,
                            lambda code: COPY["title"][code == "zh-CN"])

    def tr(key):
        pair = COPY.get(key)
        return pair[locale.language == "zh-CN"] if pair else key
    dialog.transient(parent)
    dialog.resizable(True, True)
    body = scrollable_body(dialog, width=780, height=730)
    printer = locale.widget(ttk.LabelFrame, body, lambda: tr("printer"), padding=12)
    printer.pack(fill="x")
    printer.columnconfigure(1, weight=1)
    mode_options = printer_mode_options(locale.language)
    mode_keys = [mode for mode, _label in mode_options]
    mode_labels = [label for _mode, label in mode_options]
    printer_mode = ttk.Combobox(printer, values=mode_labels, state="readonly", width=43)
    printer_mode.current(mode_keys.index(settings.get("printer_mode", "simulation")))
    locale.widget(ttk.Label, printer, lambda: tr("mode")).grid(row=0, column=0, sticky="w", padx=(0, 14))
    printer_mode.grid(row=0, column=1, sticky="ew")
    host = tk.StringVar(value=settings.get("printer_host", ""))
    port = tk.StringVar(value=str(settings.get("printer_port", 9100)))
    queue_name = tk.StringVar(value=settings.get("windows_printer", ""))
    for row, key, variable in ((1, "host", host), (2, "port", port)):
        locale.widget(ttk.Label, printer, lambda key=key: tr(key)).grid(row=row, column=0, sticky="w", pady=5)
        ttk.Entry(printer, textvariable=variable).grid(row=row, column=1, sticky="ew", pady=5)
    locale.widget(ttk.Label, printer, lambda: tr("queue")).grid(row=3, column=0, sticky="w")
    queue_box = ttk.Combobox(printer, textvariable=queue_name)
    queue_box.grid(row=3, column=1, sticky="ew")
    idprt_status = tk.StringVar(value=tr("idprt_scan"))
    locale.widget(ttk.Label, printer, lambda: tr("idprt_device")).grid(row=4, column=0, sticky="w", pady=(7, 0))
    ttk.Label(printer, textvariable=idprt_status).grid(row=4, column=1, sticky="w", pady=(7, 0))
    peel_test = tk.BooleanVar(value=settings.get("peel_test", False))
    locale.widget(ttk.Checkbutton, printer, lambda: tr("peel_test"), variable=peel_test).grid(row=5, column=0, columnspan=2, sticky="w", pady=(8, 0))
    locale.widget(ttk.Label, printer, lambda: tr("label_mode")).grid(row=6, column=0, sticky="w", pady=6)
    label_mode = ttk.Combobox(printer, state="readonly")
    label_mode.config(values=[label for _key, label in label_mode_options(locale.language, "simulation")])
    label_mode.current(1 if settings.get("label_mode") == "peel" else 0)
    label_mode.grid(row=6, column=1, sticky="ew", pady=6)
    automatic_policy = locale.widget(ttk.Label, printer, lambda: tr("idprt_automatic_policy"), wraplength=490, justify="left")
    automatic_policy.grid(row=6, column=1, sticky="ew", pady=6)
    automatic_policy.grid_remove()
    label_help = tk.StringVar(value="")
    ttk.Label(printer, textvariable=label_help, wraplength=700, justify="left").grid(
        row=7, column=0, columnspan=2, sticky="w", pady=(0, 4))
    completion_automatic = tk.BooleanVar(value=settings.get("completion_mode", "manual") == "automatic")
    locale.widget(ttk.Checkbutton, printer, lambda: tr("completion_automatic"), variable=completion_automatic).grid(
        row=8, column=0, columnspan=2, sticky="w", pady=(8, 0))
    locale.widget(ttk.Label, printer, lambda: tr("completion_help"), wraplength=700, justify="left").grid(
        row=9, column=0, columnspan=2, sticky="w", pady=(4, 0))
    locale.widget(ttk.Label, printer, lambda: tr('protocol')).grid(row=10,column=0,sticky='w',pady=6)
    locale.widget(ttk.Label, printer, lambda: tr('fixed_protocol')).grid(
        row=10,column=1,sticky='w',pady=6)
    darkness = tk.StringVar(value=str(settings.get('zpl_darkness',6)))
    locale.widget(ttk.Label, printer, lambda: tr('darkness')).grid(row=11,column=0,sticky='w')
    darkness_box = ttk.Spinbox(printer,textvariable=darkness,from_=0,to=30,width=8)
    darkness_box.grid(row=11,column=1,sticky='w')
    locale.widget(ttk.Label, printer, lambda: tr('protocol_note'),wraplength=700,justify='left').grid(row=12,column=0,columnspan=2,sticky='w',pady=6)

    def sync_printer_mode(_event=None):
        selected_printer = mode_keys[printer_mode.current()]
        if selected_printer == "idprt_usb":
            label_mode.grid_remove()
            automatic_policy.grid()
            label_help.set(tr("idprt_format_help") + "\n" + tr("idprt_peel_help"))
        else:
            automatic_policy.grid_remove()
            label_mode.grid()
            label_help.set("")

    printer_mode.bind("<<ComboboxSelected>>", sync_printer_mode)
    sync_printer_mode()

    lights = locale.widget(ttk.LabelFrame, body, lambda: tr("light"), padding=12)
    lights.pack(fill="x", pady=12)
    lights.columnconfigure(1, weight=1)
    light_options = light_mode_options(locale.language)
    light_mode_keys = [key for key, _label in light_options]
    light_mode = ttk.Combobox(lights, values=[label for _key, label in light_options], state="readonly")
    light_mode.current(light_mode_keys.index(settings.get("light_mode", "virtual")))
    locale.widget(ttk.Label, lights, lambda: tr("mode")).grid(row=0, column=0, sticky="w", padx=(0, 14))
    light_mode.grid(row=0, column=1, sticky="ew")
    device_ids = [settings.get("light_device_path", "")]
    device_box = ttk.Combobox(lights, values=[device_ids[0] or tr("auto")], state="readonly")
    device_box.current(0)
    locale.widget(ttk.Label, lights, lambda: tr("device")).grid(row=1, column=0, sticky="w", pady=8)
    device_box.grid(row=1, column=1, sticky="ew", pady=8)
    saved_light_port = settings.get("light_serial_port", "")
    serial_options = k50l_port_options(locale.language, [], saved_light_port)
    serial_ids = [key for key, _label in serial_options]
    light_port_box = ttk.Combobox(lights, values=[label for _key, label in serial_options], state="readonly")
    light_port_box.current(serial_ids.index(saved_light_port))
    locale.widget(ttk.Label, lights, lambda: tr("light_serial_port")).grid(row=2, column=0, sticky="w", pady=5)
    light_port_box.grid(row=2, column=1, sticky="ew", pady=5)
    locale.widget(ttk.Label, lights, lambda: tr("k50l_protocol")).grid(row=3, column=0, columnspan=2, sticky="w", pady=5)

    def sync_light_mode(_event=None):
        selected = light_mode_keys[light_mode.current()]
        device_box.config(state="readonly" if selected == "patlite_usb" else "disabled")
        light_port_box.config(state="readonly" if selected == "k50l_serial" else "disabled")

    light_mode.bind("<<ComboboxSelected>>", sync_light_mode)
    sync_light_mode()

    device_scan = {"idprt": None, "error": None}

    def render_idprt():
        if device_scan["error"]:
            value = tr("idprt_scan_failed").format(error=device_scan["error"])
        elif device_scan["idprt"] is None:
            value = tr("idprt_scan")
        else:
            value = idprt_device_summary(locale.language, device_scan["idprt"])
        idprt_status.set(value)

    def refresh_devices():
        try:
            names = list_windows_printers()
            queue_box.config(values=names)
        except Exception as exc:
            messagebox.showerror(tr("title"), tr("failed") + "\n" + str(exc), parent=dialog)
        try:
            # Direct USB discovery is optional until the iDPRT transport is in use.
            # Keep this import lazy so older packaged hardware modules still open
            # the settings dialog and can use the existing printer modes.
            from field_agent.weigh.hardware_io import list_idprt_usb_printers
            device_scan.update(idprt=list_idprt_usb_printers(), error=None)
            render_idprt()
        except Exception as exc:
            device_scan.update(idprt=None, error=str(exc))
            render_idprt()
        try:
            found = list_signal_devices()
            selected_path = device_ids[max(0, device_box.current())]
            device_ids[:] = [""] + [item.get("path", item.get("id", "")) for item in found]
            labels = [tr("auto")] + [item.get("label", str(item)) for item in found]
            if selected_path not in device_ids:
                device_ids.append(selected_path)
                labels.append(selected_path)
            device_box.config(values=labels)
            device_box.current(device_ids.index(selected_path))
        except Exception as exc:
            messagebox.showerror(tr("title"), tr("failed") + "\n" + str(exc), parent=dialog)
        try:
            from field_agent.weigh.k50l_signal import list_k50l_ports
            selected_port = serial_ids[max(0, light_port_box.current())]
            options = k50l_port_options(locale.language, list_k50l_ports(), selected_port)
            serial_ids[:] = [key for key, _label in options]
            light_port_box.config(values=[label for _key, label in options])
            light_port_box.current(serial_ids.index(selected_port))
        except Exception as exc:
            messagebox.showerror(tr("title"), tr("failed") + "\n" + str(exc), parent=dialog)

    locale.widget(ttk.Button, lights, lambda: tr("refresh"), command=refresh_devices).grid(row=4, column=1, sticky="e")
    serial = locale.widget(ttk.LabelFrame, body, lambda: tr("seed"), padding=12)
    serial.pack(fill="x")
    date_label = datetime.now().strftime("%Y-%m-%d")
    locale.widget(ttk.Label, serial, lambda: (part_label or tr("part_required")) + "   " + date_label).pack(anchor="w")
    locale.widget(ttk.Label, serial, lambda: tr("seed_help")).pack(anchor="w", pady=5)
    serial_row = ttk.Frame(serial)
    serial_row.pack(fill="x")
    locale.widget(ttk.Label, serial_row, lambda: tr("last")).pack(side="left")
    last_serial = tk.StringVar(value=f"{int(initial_serial or 0):02d}")
    ttk.Entry(serial_row, textvariable=last_serial, width=9).pack(side="left", padx=8)

    def save_seed():
        try:
            on_seed(int(last_serial.get().strip() or "0"))
            messagebox.showinfo(tr("title"), tr("seed_done"), parent=dialog)
        except Exception as exc:
            messagebox.showerror(tr("title"), tr("failed") + "\n" + tr(str(exc)), parent=dialog)
    locale.widget(ttk.Button, serial_row, lambda: tr("seed_button"), command=save_seed).pack(side="right")
    locale.widget(ttk.Label, body, lambda: tr("mode_help")).pack(anchor="w", pady=10)

    def apply():
        try:
            new = dict(settings)
            new['idprt_command_language'] = 'zpl'
            new['zpl_darkness'] = int(darkness.get())
            try:
                port_value = int(port.get())
            except ValueError:
                raise ValueError("invalid_port") from None
            new.update(printer_mode=mode_keys[printer_mode.current()], printer_host=host.get(), peel_test=peel_test.get(),
                       label_mode="peel" if label_mode.current() == 1 else "device",
                       completion_mode="automatic" if completion_automatic.get() else "manual",
                       printer_port=port_value, windows_printer=queue_name.get(),
                       light_mode=light_mode_keys[light_mode.current()],
                       light_device_path=device_ids[max(0, device_box.current())],
                       light_serial_port=serial_ids[max(0, light_port_box.current())])
            on_apply(validate_legacy_devices(new))
            dialog.destroy()
        except Exception as exc:
            messagebox.showerror(tr("title"), tr("failed") + "\n" + tr(str(exc)), parent=dialog)
    buttons = ttk.Frame(body)
    buttons.pack(fill="x", side="bottom")
    locale.widget(ttk.Button, buttons, lambda: tr("cancel"), command=dialog.destroy).pack(side="right")
    locale.widget(ttk.Button, buttons, lambda: tr("save"), command=apply).pack(side="right", padx=8)
    def relabel_choice(widget, labels):
        selected = widget.current()
        widget.configure(values=tuple(labels))
        if selected >= 0:
            widget.current(selected)

    def relabel_controls():
        relabel_choice(printer_mode, (label for _, label in printer_mode_options(locale.language)))
        relabel_choice(label_mode, (label for _, label in label_mode_options(locale.language, "simulation")))
        relabel_choice(light_mode, (label for _, label in light_mode_options(locale.language)))
        for widget, keys in ((light_port_box, serial_ids), (device_box, device_ids)):
            relabel_choice(widget, (label if key else tr("auto") for key, label in zip(keys, widget["values"])))
        render_idprt()
        sync_printer_mode()

    locale.add(relabel_controls)
    return dialog
