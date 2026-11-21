"""Large, focused operator screen; device and workflow logic stay in the app."""

import tkinter as tk
from tkinter import font as tkfont, ttk

from .i18n import FONTS, LANGUAGES


BG = "#eef3f8"
INK = "#172b45"
MUTED = "#596d85"
WHITE = "#ffffff"


def build_operator_ui(app, demo, port):
    """Build the two-page station UI without opening or writing to any device.

    The controller owns visibility and text. Production uses grid so a hidden
    selection, calibration or review panel cannot leave an empty spacer. The
    details page scrolls independently of the production buttons.
    """
    w = app.window
    family = FONTS[app.language]
    app.operator_static_widgets = []

    def translated(widget, key):
        widget.configure(text=app.trans(key))
        app.operator_static_widgets.append((widget, key))
        return widget

    def label(parent, text="", size=14, weight="normal", bg=BG, fg=INK, **kw):
        return tk.Label(parent, text=text, font=(family, size, weight),
                        bg=bg, fg=fg, **kw)

    def button(parent, text="", command=None, primary=False, size=16, **kw):
        return tk.Button(parent, text=text, command=command,
                         font=(family, size, "bold"),
                         bg="#1761ad" if primary else WHITE,
                         fg=WHITE if primary else INK,
                         activebackground="#124d89" if primary else "#dae7f4",
                         activeforeground=WHITE if primary else INK,
                         disabledforeground="#9ba8b6", relief="flat", bd=0,
                         padx=18, pady=10, cursor="hand2", takefocus=True, **kw)

    w.title(app.trans("app_title"))
    width = min(1000, max(760, w.winfo_screenwidth() // 2))
    height = min(1100, max(700, w.winfo_screenheight() - 80))
    w.geometry(f"{width}x{height}+0+0")
    w.minsize(760, 700)
    w.configure(bg=BG)
    style = ttk.Style(w)
    style.theme_use("clam")
    style.configure("TLabel", font=(family, 12), background=BG, foreground=INK)
    style.configure("TButton", font=(family, 12), padding=(12, 8))
    style.configure("TCheckbutton", font=(family, 12), background=BG)
    style.configure("TCombobox", font=(family, 14), padding=5)
    style.configure("Operator.TNotebook", background=BG, borderwidth=0)
    style.configure("Operator.TNotebook.Tab", font=(family, 15, "bold"), padding=(26, 9))
    style.map("Operator.TNotebook.Tab", background=[("selected", WHITE)],
              foreground=[("selected", "#1761ad")],
              font=[("selected", (family, 16, "bold"))],
              padding=[("selected", (28, 11))])
    style.configure("Treeview", font=(family, 11), rowheight=32)
    style.configure("Treeview.Heading", font=(family, 11, "bold"))
    w.option_add("*TCombobox*Listbox.font", (family, 15))

    header = tk.Frame(w, bg=BG, padx=18, pady=8)
    header.pack(fill="x")
    app.station_title = label(header, app.scan_trans("title"), 22, "bold")
    app.station_title.grid(row=0, column=0, sticky="w")
    header.columnconfigure(0, weight=1)
    app.auto_connect_button = translated(button(header, primary=True, size=13,
        command=lambda: app.auto_connect_all_devices()), "device_auto_connect")
    app.auto_connect_button.configure(padx=14, pady=7)
    app.auto_connect_button.grid(row=0, column=1, padx=(12, 14), sticky="e")
    language_frame = tk.Frame(header, bg=BG)
    language_frame.grid(row=0, column=2, sticky="e")
    language_caption = label(language_frame, "언어", 12, fg=MUTED)
    language_caption.pack(side="left", padx=(0, 8))
    app.language_var = tk.StringVar(value=LANGUAGES[app.language])
    app.language_box = ttk.Combobox(language_frame, textvariable=app.language_var,
                                    values=list(LANGUAGES.values()), state="readonly",
                                    width=10, font=(family, 15))
    app.language_box.pack(side="left")
    app.language_box.bind("<<ComboboxSelected>>", lambda _: app.change_language())
    app.output_banner = label(header, "  시뮬레이션  ·  실제 프린터 전송 없음  ",
                              11, "bold", bg="#dceaf9", fg="#205a91", pady=4,
                              anchor="w", justify="left")
    app.output_banner.grid(row=1, column=0, sticky="ew", pady=(6, 0))
    app.auto_connect_status = label(header, "", size=11, fg=MUTED,
                                    anchor="w", width=1, height=1)
    app.auto_connect_status.grid(row=1, column=1, columnspan=2, sticky="ew",
                                 padx=(12, 0), pady=(6, 0))

    app.operator_notebook = ttk.Notebook(w, style="Operator.TNotebook")
    app.operator_notebook.pack(fill="both", expand=True, padx=12, pady=(0, 12))
    app.production_page = tk.Frame(app.operator_notebook, bg=BG, padx=10, pady=10)
    app.management_page = tk.Frame(app.operator_notebook, bg=BG)
    app.operator_notebook.add(app.production_page, text=app.trans("operator_production_tab"))
    app.operator_notebook.add(app.management_page, text=app.trans("operator_manage_tab"))
    production = app.production_page
    production.columnconfigure(0, weight=1)
    production.rowconfigure(3, weight=1)

    app.selection_frame = tk.LabelFrame(production, text="  1. 생산 모델 / PART  ",
                                         font=(family, 14, "bold"), bg=BG, fg=INK,
                                         padx=10, pady=8)
    app.selection_frame.grid(row=0, column=0, sticky="ew", pady=(0, 8))
    app.selection_frame.columnconfigure(1, weight=1)
    app.model_var, app.part_var = tk.StringVar(), tk.StringVar()
    model_order = ("TEST 100x80", "75", "85", "OLED 55 - C7/97", "55", "65")
    models = list(dict.fromkeys(part.size for part in app.parts))
    models.sort(key=lambda model: (model_order.index(model) if model in model_order
                                   else len(model_order), model))
    app.model_box = ttk.Combobox(app.selection_frame, textvariable=app.model_var,
                                 values=models, width=17, state="readonly", font=(family, 15))
    app.model_box.grid(row=0, column=0, sticky="ew")
    app.model_box.bind("<<ComboboxSelected>>", lambda _: (app.model_changed(), app.part_selected()))
    app.part_box = ttk.Combobox(app.selection_frame, textvariable=app.part_var,
                                width=27, state="readonly", font=(family, 15), postcommand=app.remember_part_selection)
    app.part_box.grid(row=0, column=1, sticky="ew", padx=10)
    app.part_box.bind("<<ComboboxSelected>>", lambda _: app.part_selected())
    app.start_button = button(app.selection_frame, "작업 시작", app.start_work, primary=True, size=18)
    app.start_button.grid(row=0, column=2, sticky="ew")

    app.summary_frame = tk.Frame(production, bg=WHITE, padx=12, pady=5)
    app.summary_frame.grid(row=0, column=0, sticky="ew", pady=(0, 8))
    app.summary_frame.columnconfigure(0, weight=1)
    app.selected_product_label = label(app.summary_frame, "", 16, "bold", bg=WHITE,
                                       anchor="w", justify="left", wraplength=760)
    app.selected_product_label.grid(row=0, column=0, sticky="ew")
    app.model_change_button = translated(button(app.summary_frame,
                                                command=lambda: app.show_model_selection(), size=13),
                                         "operator_model_change")
    app.model_change_button.grid(row=0, column=1, padx=(10, 0))
    app.summary_frame.grid_remove()

    app.production_alert_label = label(production, "", 12, "bold", bg="#fff0d6",
                                       fg="#9b4219", anchor="w", justify="left",
                                       padx=10, pady=5, wraplength=940)
    app.production_alert_label.grid(row=1, column=0, sticky="ew", pady=(0, 6))
    app.production_alert_label.grid_remove()

    app.batch_frame = tk.Frame(production, bg="#fff0d6", padx=12, pady=7)
    app.batch_frame.grid(row=2, column=0, sticky="ew", pady=(0, 8))
    app.batch_frame.columnconfigure(0, weight=1)
    app.batch_status = label(app.batch_frame, "", 13, bg="#fff0d6", justify="left", anchor="w", wraplength=640)
    app.batch_status.grid(row=0, column=0, sticky="ew")
    app.batch_review_button = button(app.batch_frame, command=app.open_batch_review, size=13)
    app.batch_review_button.grid(row=0, column=1, padx=(10, 0))
    app.batch_frame.grid_remove()

    app.production_center = tk.Frame(production, bg=BG)
    app.production_center.grid(row=3, column=0, sticky="nsew")
    app.production_center.columnconfigure(0, weight=35, minsize=275, uniform="operator-columns")
    app.production_center.columnconfigure(1, weight=65, uniform="operator-columns")
    app.production_center.rowconfigure(0, weight=46, uniform="operator-left")
    app.production_center.rowconfigure(1, weight=54, uniform="operator-left")
    app.production_center.grid_propagate(False)
    app.measurement_frame = tk.Frame(app.production_center, bg=WHITE, padx=10, pady=8)
    app.measurement_frame.grid(row=0, column=0, sticky="nsew", pady=(0, 8))
    app.measurement_frame.pack_propagate(False)
    left = app.measurement_frame
    weight_caption = label(left, "현재 저울 중량", 14, bg=WHITE, fg=MUTED)
    weight_caption.pack(anchor="w")
    app.weight_label = label(left, "— g", 72, "bold", bg=WHITE, anchor="w")
    app.weight_label.pack(anchor="w", fill="x")
    app.stability_label = label(left, "", 16, "bold", bg=WHITE, fg=MUTED, anchor="w")
    app.stability_label.pack(anchor="w", fill="x")
    app.instruction = label(left, app.message, 26, "bold", bg=WHITE,
                            justify="left", anchor="w", wraplength=540)
    app.instruction.pack(anchor="w", fill="x", pady=(8, 0))
    app.operator_hint_label = label(left, "", 14, bg=WHITE, fg=MUTED,
                                    justify="left", anchor="w", wraplength=540)
    app.operator_hint_label.pack(anchor="w", fill="x", pady=(5, 0))
    app.progress = tk.Frame(left, bg=WHITE)
    app.steps = []
    for quantity in range(1, 6):
        item = label(app.progress, f"{quantity}개\n—", 12, bg="#edf2f7", fg=MUTED,
                      padx=4, pady=5, width=1)
        item.pack(side="left", fill="x", expand=True, padx=(0, 4))
        app.steps.append(item)

    app.counts_frame = tk.Frame(app.production_center, bg=INK, padx=10, pady=8)
    app.counts_frame.grid(row=1, column=0, sticky="nsew")
    app.counts_frame.pack_propagate(False)
    right = app.counts_frame
    current_count_row = tk.Frame(right, bg=INK)
    current_count_row.pack(fill="x")
    app.count_caption = label(current_count_row, "이번 판정 인쇄", 14, "bold", bg=INK, fg="#bdcee0")
    app.count_caption.pack(side="left")
    app.count_label = label(current_count_row, "", 42, "bold", bg=INK, fg="#6ae1c4")
    app.count_label.pack(side="right")
    totals_row = tk.Frame(right, bg=INK)
    totals_row.pack(fill="x")
    app.session_count_label = label(totals_row, "", 22, "bold", bg=INK, fg=WHITE)
    app.session_count_label.pack(pady=(0, 3))
    app.total_count_label = label(totals_row, "", 18, bg=INK, fg="#bdcee0")
    app.total_count_label.pack()
    app.queue_count_label = label(right, app.trans("queue_count", count=0, limit=100),
                                  20, "bold", bg=INK, fg="#ffd37b")
    app.queue_count_label.pack(pady=(5, 0))
    app.queue_state_label = label(right, app.trans("queue_state_waiting"),
                                  12, bg=INK, fg="#bdcee0")
    app.queue_state_label.pack()
    signal_separator = ttk.Separator(right, orient="horizontal")
    signal_separator.pack(fill="x", pady=(8, 8))
    signal_caption = translated(label(right, size=12, bg=INK, fg="#bdcee0"), "operator_signal")
    signal_caption.pack()
    signals = tk.Frame(right, bg=INK)
    signals.pack(pady=2)
    app.tower = tk.Canvas(signals, width=128, height=38, bg=INK, highlightthickness=0)
    app.tower.pack(side="left", padx=(0, 10))
    app.bulbs = {}
    for index, color in enumerate(("red", "yellow", "green")):
        x = 3 + index * 43
        app.bulbs[color] = app.tower.create_oval(x, 4, x + 29, 33,
                                                fill="#31445c", outline="#667d96", width=2)
    app.lamp_label = label(signals, "대기", 22, "bold", bg=INK, fg=WHITE)
    app.lamp_label.pack(side="left")

    app.action_frame = tk.Frame(production, bg=BG)
    app.action_frame.grid(row=4, column=0, sticky="ew", pady=(8, 0))
    app.action_frame.columnconfigure(0, weight=0)
    app.action_frame.columnconfigure(1, weight=0)
    app.action_frame.columnconfigure(2, weight=1)
    app.calibration_button = translated(button(app.action_frame,
                                               command=lambda: app.begin_operator_calibration(), size=16),
                                        "operator_register_weight")
    app.calibration_button.grid(row=0, column=0, sticky="w", padx=(0, 10))
    app.tuning_button = button(app.action_frame, command=app.open_print_tuning, size=13)
    app.tuning_button.grid(row=0, column=1, sticky='w', padx=(0,10))
    app.capture_button = button(app.action_frame, "빈 저울 확인", app.capture, primary=True, size=18)
    app.capture_button.grid(row=0, column=2, sticky="ew", padx=(0, 10))
    app.queue_finish_button = button(app.action_frame, command=lambda: app.finish_queued_labels(), primary=True, size=14)
    app.queue_finish_button.grid(row=0,column=2,sticky="ew",padx=(0,10))
    app.queue_finish_button.grid_remove()
    app.pause_button = translated(button(app.action_frame,
                                         command=lambda: app.toggle_operator_pause(), size=18, width=10),
                                  "operator_pause")
    app.pause_button.grid(row=0, column=3, sticky="e")

    app.demo_host = tk.Frame(production, bg=BG)
    app.demo_host.grid(row=5, column=0, sticky="ew")
    app.demo_frame = tk.Frame(app.demo_host, bg=BG)
    if demo:
        app.demo_frame.pack(fill="x", pady=(6, 0))
    label(app.demo_frame, "가상 중량(g)", 12).pack(side="left")
    app.demo_var = tk.StringVar(value="0")
    demo_entry = ttk.Entry(app.demo_frame, textvariable=app.demo_var, width=10, font=(family, 14))
    demo_entry.pack(side="left", padx=8)
    demo_entry.bind("<Return>", lambda _: app.apply_demo())
    ttk.Button(app.demo_frame, text="중량 적용", command=app.apply_demo).pack(side="left")
    ttk.Button(app.demo_frame, text="비우기 (0 g)", command=lambda: app.apply_demo("0")).pack(side="left", padx=6)

    # Management detail stays reachable without taking production-screen space.
    scrollbar = ttk.Scrollbar(app.management_page, orient="vertical")
    scrollbar.pack(side="right", fill="y")
    app.page_canvas = tk.Canvas(app.management_page, bg=BG, highlightthickness=0,
                                yscrollcommand=scrollbar.set)
    app.page_canvas.pack(side="left", fill="both", expand=True)
    scrollbar.configure(command=app.page_canvas.yview)
    manage = tk.Frame(app.page_canvas, bg=BG, padx=14, pady=12)
    page = app.page_canvas.create_window((0, 0), window=manage, anchor="nw")

    def resize_details(_event=None):
        app.page_canvas.itemconfigure(page, width=app.page_canvas.winfo_width())
        app.page_canvas.configure(scrollregion=app.page_canvas.bbox("all"))

    manage.bind("<Configure>", resize_details)
    app.page_canvas.bind("<Configure>", resize_details)

    def scroll_details(event):
        if app.operator_notebook.select() == str(app.management_page):
            app.page_canvas.yview_scroll(-int(event.delta / 120), "units")

    w.bind("<MouseWheel>", scroll_details)
    queue_frame = tk.LabelFrame(manage, font=(family, 15, "bold"), bg=BG,
                                fg=INK, padx=12, pady=10)
    translated(queue_frame, "queue_section").pack(fill="x", pady=(0, 12))
    queue_actions = tk.Frame(queue_frame, bg=BG)
    queue_actions.pack(fill="x")
    app.queue_detail_label = label(queue_actions, "", 13, "bold", anchor="w",
                                   justify="left", wraplength=900)
    app.queue_detail_label.pack(fill="x")
    queue_buttons = tk.Frame(queue_actions, bg=BG)
    queue_buttons.pack(fill="x", pady=(6, 0))
    app.queue_cancel_button = translated(button(queue_buttons,
        command=lambda: app.cancel_waiting_queue(), size=13), "queue_cancel_waiting")
    app.queue_cancel_button.pack(side="right")
    app.queue_clear_gate_button = translated(button(queue_buttons,
        command=lambda: app.confirm_queue_printer_clear(), size=13), "queue_clear_gate")
    app.queue_clear_gate_button.pack(side="right", padx=(0, 12))
    app.queue_control_button = button(queue_buttons, app.trans("queue_pause"),
                                      command=lambda: app.toggle_queue_dispatch(), size=13)
    app.queue_control_button.pack(side="right", padx=(0, 12))
    translated(label(queue_frame, size=11, fg=MUTED, anchor="w", justify="left",
                     wraplength=900), "queue_scope_hint").pack(fill="x", pady=(6, 8))
    queue_table = tk.Frame(queue_frame, bg=BG)
    queue_table.pack(fill="x")
    queue_table.columnconfigure(0, weight=1)
    app.queue_heading_keys = {
        "created": "queue_column_created", "part": "queue_column_part",
        "quantity": "queue_column_quantity", "state": "queue_column_state",
        "serials": "queue_column_serials",
    }
    app.queue_tree = ttk.Treeview(queue_table, columns=tuple(app.queue_heading_keys),
                                  show="headings", height=5)
    for column, width in zip(app.queue_heading_keys, (165, 240, 65, 140, 220)):
        app.queue_tree.heading(column, text=app.trans(app.queue_heading_keys[column]))
        app.queue_tree.column(column, width=width, minwidth=60,
                               stretch=column in ("part", "serials"))
    app.queue_tree.grid(row=0, column=0, sticky="nsew")
    queue_y = ttk.Scrollbar(queue_table, orient="vertical", command=app.queue_tree.yview)
    queue_y.grid(row=0, column=1, sticky="ns")
    queue_x = ttk.Scrollbar(queue_table, orient="horizontal", command=app.queue_tree.xview)
    queue_x.grid(row=1, column=0, sticky="ew")
    app.queue_tree.configure(yscrollcommand=queue_y.set, xscrollcommand=queue_x.set)

    device = tk.LabelFrame(manage, font=(family, 15, "bold"), bg=BG, fg=INK, padx=12, pady=10)
    translated(device, "operator_device_section").pack(fill="x")
    setup = tk.Frame(device, bg=BG)
    setup.pack(fill="x")
    app.source_var = tk.StringVar(value="가상 중량 입력" if demo else "USB 저울")
    app.source_display_var = tk.StringVar()
    app.source_box = ttk.Combobox(setup, textvariable=app.source_display_var,
                                  state="readonly", width=16, font=(family, 13))
    app.source_box.pack(side="left")
    app.source_box.bind("<<ComboboxSelected>>", lambda _: app._source_selected())
    app.port_var = tk.StringVar(value=port)
    ports = [port]
    app.port_box = ttk.Combobox(setup, textvariable=app.port_var, values=ports, width=8, font=(family, 13))
    app.port_box.pack(side="left", padx=8)
    ttk.Button(setup, text="다시 연결", command=app.change_source).pack(side="left")
    app.hardware_settings_button = ttk.Button(setup, text="장비 설정", command=lambda: app.open_hardware_settings())
    app.device_settings_button = app.hardware_settings_button
    app.hardware_settings_button.pack(side="right")
    app.connection = label(device, "연결 중", 13, fg=MUTED, anchor="w")
    app.connection.pack(fill="x", pady=(8, 0))
    app.device_status = label(device, "", 12, fg=MUTED, justify="left", anchor="w", wraplength=900)
    app.device_status.pack(fill="x", pady=(4, 8))
    # The controller inserts this immediately after device_status only while a
    # connection test has details to show, so an unused result adds no spacer.
    app.auto_connect_detail_label = label(device, "", 12, fg=MUTED,
                                           justify="left", anchor="w", wraplength=900)
    sound = tk.Frame(device, bg=BG)
    sound.pack(fill="x")
    app.sound_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(sound, text="PC 부저", variable=app.sound_var, command=app.toggle_sound).pack(side="left")
    ttk.Button(sound, text="소리 테스트", command=lambda: app.sound("ng")).pack(side="left", padx=12)
    app.audio_label = label(sound, "부저 대기", 12, fg=MUTED)
    app.audio_label.pack(side="left")

    details = tk.LabelFrame(manage, font=(family, 15, "bold"), bg=BG, fg=INK, padx=12, pady=8)
    translated(details, "operator_detail_section").pack(fill="x", pady=12)
    app.message_detail_label = label(details, "", 13, "bold", justify="left", anchor="w", wraplength=900)
    app.message_detail_label.pack(fill="x")
    app.hint = label(details, "", 12, fg=MUTED, justify="left", anchor="w", wraplength=900)
    app.hint.pack(fill="x", pady=(4, 8))
    ttk.Separator(details, orient="horizontal").pack(fill="x", pady=(0, 8))
    app.profile_label = label(details, "중량 데이터 등록 전", 13, fg=MUTED,
                              justify="left", anchor="w", wraplength=900)
    app.profile_label.pack(fill="x")
    app.stability_detail_label = label(details, app.trans("stability_rule"), 13, fg=MUTED,
                                       justify="left", anchor="w", wraplength=900)
    app.stability_detail_label.pack(fill="x", pady=6)
    part_actions = tk.Frame(details, bg=BG)
    part_actions.pack(fill="x")
    app.recalibrate_button = ttk.Button(part_actions, text="중량 재등록", command=app.recalibrate)
    app.recalibrate_button.pack(side="left")
    app.part_manager_button = translated(ttk.Button(part_actions, command=lambda: app.open_part_manager()),
                                         "operator_part_manager")
    app.part_manager_button.pack(side="left", padx=(10, 0))
    app.confirmed_count_label = label(details, "", 12, fg=MUTED, justify="left", anchor="w", wraplength=900)
    app.confirmed_count_label.pack(fill="x", pady=(8, 0))
    app.count_detail = label(details, "", 12, fg=MUTED, justify="left", anchor="w")
    app.count_detail.pack(fill="x", pady=(4, 0))

    app.history_frame = tk.LabelFrame(manage, text="  검사 / 가상 인쇄 기록  ",
                                       font=(family, 15, "bold"), bg=BG, fg=INK, padx=8, pady=8)
    app.history_frame.pack(fill="both", expand=True)
    app.history_frame.columnconfigure(0, weight=1)
    app.history_frame.rowconfigure(0, weight=1)
    columns = ("time", "result", "part", "weight", "quantity", "details")
    app.history = ttk.Treeview(app.history_frame, columns=columns, show="headings", height=8)
    for column, title, col_width in zip(columns, ("시간", "결과", "PART", "순중량(g)", "수량", "상세"),
                                         (90, 120, 180, 110, 65, 500)):
        app.history.heading(column, text=title)
        app.history.column(column, width=col_width, minwidth=50, stretch=column == "details")
    app.history.grid(row=0, column=0, sticky="nsew")
    history_y = ttk.Scrollbar(app.history_frame, orient="vertical", command=app.history.yview)
    history_y.grid(row=0, column=1, sticky="ns")
    history_x = ttk.Scrollbar(app.history_frame, orient="horizontal", command=app.history.xview)
    history_x.grid(row=1, column=0, sticky="ew")
    app.history.configure(yscrollcommand=history_y.set, xscrollcommand=history_x.set)

    def resize_production(event):
        # Tk labels otherwise retain desktop-sized wrapping at a smaller screen.
        available = max(180, event.width - 24)
        app.instruction.configure(wraplength=available)
        app.operator_hint_label.configure(wraplength=available)
        fit_operator_screen()

    app.measurement_frame.bind("<Configure>", resize_production)

    def resize_product_summary(event):
        available = max(250, event.width - app.model_change_button.winfo_reqwidth() - 46)
        app.selected_product_label.configure(wraplength=available)

    app.summary_frame.bind("<Configure>", resize_product_summary)

    fitted_signature = None
    fitted_layout = None
    # Measuring unchanged captions recreated seven Tk fonts on every 0.001 g
    # reading. Cache bounded fit results and reuse measuring fonts per window.
    from functools import lru_cache
    measuring_fonts = {}

    @lru_cache(maxsize=512)
    def fitted_size(family, text, preferred, minimum, available, bold, scaling):
        key = (family, bold)
        measuring = measuring_fonts.get(key)
        if measuring is None:
            measuring = measuring_fonts[key] = tkfont.Font(
                w, family=family, weight="bold" if bold else "normal")
        size = preferred
        measuring.configure(size=size)
        while size > minimum and measuring.measure(text) + 6 > available:
            size -= 1
            measuring.configure(size=size)
        return size

    def fit_operator_screen(event=None):
        nonlocal fitted_signature, fitted_layout
        if event is not None and event.widget is not w:
            return
        signature = (w.winfo_width(), w.winfo_height(), app.language,
                     app.measurement_frame.winfo_width(), app.measurement_frame.winfo_height(),
                     app.counts_frame.winfo_width(), app.counts_frame.winfo_height(),
                     bool(app.progress.winfo_manager()),
                     tuple(str(widget.cget("text")) for widget in (
                         app.weight_label, app.instruction, app.operator_hint_label,
                         app.count_caption, app.count_label, app.session_count_label,
                         app.total_count_label, app.queue_count_label, app.queue_state_label, app.lamp_label)))
        if signature == fitted_signature:
            return
        fitted_signature = signature
        # Left measurement and print cards share a column; fit each to its own
        # allocation, independent of the much taller scanner/history card.
        narrow = w.winfo_width() < 1000
        compact = w.winfo_height() <= 760 or narrow
        active_family = FONTS[app.language]
        weight_height = app.measurement_frame.winfo_height()
        count_height = app.counts_frame.winfo_height()
        weight_width = max(220, app.measurement_frame.winfo_width() - 24)
        count_width = max(220, app.counts_frame.winfo_width() - 24)
        short_weight = 1 < weight_height < 220
        tiny_weight = 1 < weight_height < 185
        short_counts = 1 < count_height < 245
        dense_counts = 1 < count_height < 210

        def fit_line(widget, preferred, minimum, available, bold=False):
            text = str(widget.cget("text"))
            size = fitted_size(active_family, text, preferred, minimum, available, bold,
                               float(w.tk.call("tk", "scaling")))
            widget.configure(font=(active_family, size, "bold" if bold else "normal"))
            return size

        layout_signature = signature[:8]
        if layout_signature != fitted_layout:
            fitted_layout = layout_signature
            app.station_title.configure(font=(active_family, 17 if compact else 22, "bold"))
            header.configure(pady=5 if compact else 8)
            production.configure(pady=6 if compact else 10)
            style.configure("Operator.TNotebook.Tab", font=(active_family, 12 if compact else 15, "bold"),
                            padding=(18, 5) if compact else (26, 9))
            style.map("Operator.TNotebook.Tab", font=[("selected", (active_family, 13 if compact else 16, "bold"))],
                      padding=[("selected", (20, 6) if compact else (28, 11))])
            app.auto_connect_button.configure(font=(active_family, 11 if narrow else 12, "bold"), padx=9 if narrow else 14)
            app.auto_connect_status.configure(font=(active_family, 10 if narrow else 11))
            app.language_box.configure(width=7 if narrow else 9, font=(active_family, 12 if narrow else 14))
            language_caption.configure(text="语言" if app.language == "zh-CN" else "언어")
            if narrow:
                language_caption.pack_forget()
            elif not language_caption.winfo_manager():
                language_caption.pack(side="left", before=app.language_box, padx=(0, 8))
            app.output_banner.configure(font=(active_family, 10 if narrow else 11, "bold"))
            app.model_box.configure(width=13 if narrow else 17, font=(active_family, 12 if compact else 14))
            app.part_box.configure(width=16 if narrow else 24, font=(active_family, 12 if compact else 14))
            app.start_button.configure(font=(active_family, 14 if compact else 17, "bold"), padx=12, pady=6 if compact else 9)
            app.calibration_button.configure(font=(active_family, 13 if compact else 16, "bold"), padx=12, pady=6 if compact else 9)
            app.tuning_button.configure(font=(active_family, 12 if compact else 13, "bold"), padx=10, pady=6 if compact else 9)
            app.capture_button.configure(font=(active_family, 14 if compact else 18, "bold"), padx=12, pady=6 if compact else 9)
            app.pause_button.configure(font=(active_family, 14 if compact else 18, "bold"), width=8 if narrow else 10,
                                       padx=12, pady=6 if compact else 9)
            app.selection_frame.configure(font=(active_family, 12 if compact else 14, "bold"), pady=5 if compact else 8)
            app.production_alert_label.configure(wraplength=max(500, w.winfo_width() - 76),
                                                 font=(active_family, 10 if compact else 12, "bold"), pady=2 if compact else 5)
            app.batch_frame.configure(pady=3 if compact else 7)
            app.batch_review_button.configure(font=(active_family, 11 if compact else 13, "bold"),
                                               pady=3 if compact else 10)
            app.batch_status.configure(wraplength=max(350, w.winfo_width() - app.batch_review_button.winfo_reqwidth() - 95),
                                       font=(active_family, 11 if compact else 13))

        weight_size = fit_line(app.weight_label, 32 if tiny_weight else 40 if short_weight else 52, 32, weight_width, True)
        # A large reading can contain more digits than the usual working range.
        # Keep normal readings at least 32 pt, but preserve every digit of an
        # unusually long number instead of clipping it at the card boundary.
        if weight_size == 32:
            fit_line(app.weight_label, 32, 28, weight_width, True)
        app.instruction.configure(font=(active_family, 12 if tiny_weight else 16 if short_weight else 20, "bold"),
                                   wraplength=weight_width)
        app.instruction.pack_configure(pady=(2 if short_weight else 6, 0))
        app.operator_hint_label.configure(font=(active_family, 9 if tiny_weight else 10 if short_weight else 12), wraplength=weight_width)
        if 1 < weight_height < 140 or (app.progress.winfo_manager() and 1 < weight_height < 240):
            app.operator_hint_label.pack_forget()
        elif not app.operator_hint_label.winfo_manager():
            app.operator_hint_label.pack(anchor="w", fill="x", after=app.instruction, pady=(2, 0))
        else:
            app.operator_hint_label.pack_configure(pady=(2, 0))
        app.stability_label.configure(font=(active_family, 9 if tiny_weight else 11 if short_weight else 14, "bold"))
        weight_caption.configure(font=(active_family, 11 if short_weight else 13))
        if tiny_weight:
            weight_caption.pack_forget()
        elif not weight_caption.winfo_manager():
            weight_caption.pack(anchor="w", before=app.weight_label)
        app.measurement_frame.configure(pady=3 if short_weight else 8)
        for step in app.steps:
            step.configure(font=(active_family, 9 if short_weight else 11), padx=1, pady=2)

        # Current quantity and its caption use one row. Keep distinct total,
        # pending and signal lines visible even beside the vision program.
        current_text = str(app.count_label.cget("text"))
        duplicate_caption = any(char.isalpha() for char in current_text.replace("개", "").replace("件", ""))
        if duplicate_caption:
            app.count_caption.pack_forget()
        elif not app.count_caption.winfo_manager():
            app.count_caption.pack(side="left", before=app.count_label)
        app.count_caption.configure(font=(active_family, 11 if short_counts else 13, "bold"))
        caption_width = app.count_caption.winfo_reqwidth() + 10 if not duplicate_caption else 0
        fit_line(app.count_label, 20 if short_counts else 40, 18, count_width - caption_width, True)
        app.session_count_label.pack_configure(side="left" if dense_counts else "top")
        app.total_count_label.pack_configure(side="right" if dense_counts else "top")
        total_width = count_width / 2 - 4 if dense_counts else count_width
        fit_line(app.session_count_label, 11 if short_counts else 17, 9, total_width, True)
        fit_line(app.total_count_label, 11 if short_counts else 15, 9, total_width)
        fit_line(app.queue_count_label, 10 if dense_counts else 11 if short_counts else 15, 9, count_width, True)
        fit_line(app.queue_state_label, 9 if short_counts else 12, 9, count_width)
        app.session_count_label.pack_configure(pady=0)
        app.queue_count_label.pack_configure(pady=(2, 0))
        signal_separator.pack_configure(pady=(2, 2) if short_counts else (6, 6))
        signal_caption.configure(font=(active_family, 11))
        if 1 < count_height < 310:
            signal_caption.pack_forget()
        elif not signal_caption.winfo_manager():
            signal_caption.pack(before=signals)
        tower_width, tower_height = (80, 24) if short_counts else (104, 34)
        app.tower.configure(width=tower_width, height=tower_height)
        diameter, gap = (18, 27) if short_counts else (25, 35)
        for index, color in enumerate(("red", "yellow", "green")):
            x = 2 + index * gap
            app.tower.coords(app.bulbs[color], x, 3, x + diameter, 3 + diameter)
        fit_line(app.lamp_label, 11 if dense_counts else 12 if short_counts else 18, 10, count_width - tower_width - 10, True)
        app.counts_frame.configure(pady=2 if dense_counts else 4 if short_counts else 8)

    app.fit_operator_screen = fit_operator_screen
    w.bind("<Configure>", fit_operator_screen, add="+")
    app.production_center.bind("<Configure>", lambda _event: fit_operator_screen())
    app.counts_frame.bind("<Configure>", lambda _event: fit_operator_screen())
    from .scan_ui import build_scan_ui
    build_scan_ui(app)
    w.protocol("WM_DELETE_WINDOW", app.close)
