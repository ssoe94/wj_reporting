"""Compact operator view for the existing two-lane barcode workflow."""

from dataclasses import dataclass
from datetime import datetime
import sqlite3
import tkinter as tk
from tkinter import ttk

from field_agent.protocol import SHANGHAI

from .part_registry_ui import TOOL_TEXT
from .work_history import search_history


TEXT = {
    "ko": {
        "recent": "최근 리딩", "history": "기록 검색", "alerts": "오류 목록",
        "lane": "레인", "model": "모델", "reason": "사유", "all": "전체",
        "search": "검색", "previous": "이전", "next": "다음",
        "searching": "검색 중…", "empty": "일치하는 기록이 없습니다.",
        "failed": "검색을 마치지 못했습니다. 기간이나 바코드 범위를 좁혀 다시 검색하세요.",
        "bad_filter": "기간은 YYYY-MM-DD 순서로 입력하고 바코드는 256자 이내로 입력하세요.",
        "page": "{page}페이지 · {rows}건",
        "work_view": "새 작업 화면", "legacy_view": "기존 작업 화면",
        "save_failed": "작업 화면 설정을 저장하지 못했습니다.",
        "wait": "대기", "ok": "정상 (OK)", "warning": "주의", "error": "오류 (NG)",
        "no_scan": "새 바코드 수신 대기", "connection": "스캐너 연결 확인",
        "unregistered": "미등록 품번",
    },
    "zh": {
        "recent": "最近扫码", "history": "记录查询", "alerts": "异常列表",
        "lane": "通道", "model": "机型", "reason": "原因", "all": "全部",
        "search": "查询", "previous": "上一页", "next": "下一页",
        "searching": "正在查询…", "empty": "无匹配记录。",
        "failed": "查询未完成。请缩小日期或条码范围后重试。",
        "bad_filter": "日期请按 YYYY-MM-DD 填写，条码最多填写 256 个字符。",
        "page": "第 {page} 页 · {rows} 条",
        "work_view": "新版操作界面", "legacy_view": "旧版操作界面",
        "save_failed": "无法保存操作界面设置。",
        "wait": "待机", "ok": "正常 (OK)", "warning": "注意", "error": "错误 (NG)",
        "no_scan": "等待接收新条码", "connection": "请检查扫码枪连接",
        "unregistered": "未登记料号",
    },
}

# Text and border remain legible as the complete panel changes colour.
PALETTE = {
    "neutral": ("#FFFFFF", "#142339", "#CBD3DE"),
    "warning": ("#FFD369", "#402A03", "#A85E00"),
    "error": ("#F45462", "#28050A", "#911725"),
}
SURFACE = "#F3F6FA"
INK = "#162337"
MUTED = "#42536B"
FONT = "Malgun Gothic"

ALERT_LEVELS = {"wait": 0, "ok": 0, "warning": 1, "error": 2}


def result_state(code):
    return {"ok": "ok", "duplicate": "warning", "connection": "warning"}.get(code, "error")


def live_reason(status, barcode, rules):
    """Explain a live no-match using that scan's rules, without altering its status."""
    if status != "invalid":
        return status
    code = rules.normalize_barcode(barcode)
    if (len(code) == rules.length and code.isascii() and code.isalnum()
            and (not rules.prefixes or code.startswith(rules.prefixes))
            and rules.has_valid_serial(code)
            and rules.get_part_rule(code) is None
            and (not rules.site_vendor_codes or any(
                rules.has_valid_site_vendor(code, {"part_no": code[:len(rule["part_no"])]})
                for rule in rules.part_rules
            ))):
        return "unregistered"
    return status


@dataclass
class LaneReading:
    label: str = "wait"
    reason: str = "no_scan"
    barcode: str = ""

    def scan(self, code, barcode):
        new_state = result_state(code)
        if new_state == "ok" or ALERT_LEVELS[new_state] >= ALERT_LEVELS[self.label]:
            self.label, self.reason, self.barcode = new_state, code, barcode

    def connection(self):
        if self.label != "error":
            self.label, self.reason = "warning", "connection"


class LanePanel:
    def __init__(self, parent, lane, col):
        self.frame = tk.Frame(parent, highlightthickness=1)
        self.frame.grid(row=0, column=col, sticky="nsew", padx=(0, 4) if col == 0 else (4, 0))
        self.frame.columnconfigure(0, weight=1)
        self.labels = [
            tk.Label(self.frame, text=lane, font=(FONT, 31, "bold"), anchor="w"),
            tk.Label(self.frame, font=(FONT, 22, "bold"), anchor="e"),
            tk.Label(self.frame, font=("Consolas", 17, "bold"), anchor="w"),
            tk.Label(self.frame, font=(FONT, 15, "bold"), justify="left", anchor="w", wraplength=330),
            tk.Label(self.frame, font=(FONT, 11), justify="left", anchor="w", wraplength=330),
        ]
        self.labels[0].grid(row=0, column=0, sticky="w", padx=12, pady=(6, 2))
        self.labels[1].grid(row=0, column=1, sticky="e", padx=12)
        for row, label in enumerate(self.labels[2:], 1):
            label.grid(row=row, column=0, columnspan=2, sticky="ew", padx=12, pady=(2, 8) if row == 3 else 2)

    def draw(self, reading, texts, reason):
        bg, fg, border = PALETTE.get(reading.label, PALETTE["neutral"])
        self.frame.configure(background=bg, highlightbackground=border, highlightcolor=border)
        for label in self.labels:
            label.configure(background=bg, foreground=fg)
        self.labels[1].configure(text=texts[reading.label])
        code = reading.barcode
        self.labels[2].configure(text=code if len(code) <= 26 else code[:25] + "…")
        self.labels[3].configure(text=reason)


class RecordsTable:
    def __init__(self, parent, texts, labels, normalize_status, reason):
        self.normalize_status = normalize_status
        self.reason = reason
        self.texts = texts
        columns = ("time", "lane", "barcode", "model", "status", "reason")
        shown = (
            (labels["time"], 168, 160), (texts["lane"], 50, 45),
            (labels["barcode"], 212, 165), (texts["model"], 58, 45),
            (labels["status"], 110, 84), (texts["reason"], 270, 210),
        )
        self.tree = ttk.Treeview(parent, columns=columns, show="headings", style="Barcode.Treeview")
        scrollbar = ttk.Scrollbar(parent, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        for key, (title, width, minimum) in zip(columns, shown):
            self.tree.heading(key, text=title)
            align = "center" if key in {"lane", "model", "status"} else "w"
            self.tree.column(key, width=width, minwidth=minimum, anchor=align, stretch=key in {"barcode", "reason"})
        self.tree.tag_configure("warning", background="#FFF0C2", foreground="#553300")
        self.tree.tag_configure("error", background="#FFE3E7", foreground="#781B2B")

    def add(self, row, key="end"):
        time, lane, barcode, status, size = row
        code = self.normalize_status(status)
        state = result_state(code)
        reason = "" if code == "ok" else self.reason(code)
        barcode = barcode or ""
        shown = barcode if len(barcode) < 31 else barcode[:30] + "…"
        return self.tree.insert("", key, values=(time or "—", lane or "—", shown, size or "—",
                                                   self.texts[state], reason), tags=(state,))

    def replace(self, rows):
        self.tree.delete(*self.tree.get_children())
        for row in rows:
            self.add(row)


class SearchPanel:
    def __init__(self, parent, app, texts, table_args, db, *, errors_only):
        self.parent, self.app, self.texts = parent, app, texts
        self.db = db
        self.errors_only = errors_only
        self.future = None
        self.filters = None
        self.cursors = [None]
        self.next_cursor = None
        self.page = 0
        row = ttk.Frame(parent, padding=(0, 4))
        row.pack(fill="x")
        self.barcode = self._entry(row, app.L["barcode"], "", 18)
        self.start = self._entry(row, app.L["start_date"], datetime.now(SHANGHAI).date().isoformat(), 11)
        self.end = self._entry(row, app.L["end_date"], self.start.get(), 11)
        self.lane = self._options(row, texts["lane"], (texts["all"], "A", "B"), 5)
        options = ((texts["all"], "all"), (texts["ok"], "ok"),
                   (app.L["duplicate"], "duplicate"), (texts["error"], "error"))
        if errors_only:
            options = tuple(option for option in options if option[1] != "ok")
        self.statuses = tuple(code for _, code in options)
        self.outcome = self._options(row, app.L["status"], tuple(label for label, _ in options), 10)
        self.go = ttk.Button(row, text=texts["search"], command=self.search, width=6)
        self.go.pack(side="left", padx=(3, 0))
        footer = ttk.Frame(parent)
        footer.pack(side="bottom", fill="x", pady=(4, 0))
        self.message = ttk.Label(footer)
        self.message.pack(side="left", padx=4)
        self.next = ttk.Button(footer, text=texts["next"], state="disabled", command=lambda: self.show(self.page + 1))
        self.next.pack(side="right", padx=(2, 0))
        self.previous = ttk.Button(footer, text=texts["previous"], state="disabled",
                                   command=lambda: self.show(self.page - 1))
        self.previous.pack(side="right", padx=(2, 0))
        self.table = RecordsTable(parent, *table_args)

    def _entry(self, parent, label, value, width):
        frame = self._field(parent, label)
        entry = ttk.Entry(frame, width=width)
        entry.insert(0, value)
        entry.pack(anchor="w")
        entry.bind("<Return>", lambda event: self.search())
        return entry

    def _options(self, parent, label, values, width):
        frame = self._field(parent, label)
        combo = ttk.Combobox(frame, values=values, state="readonly", width=width)
        combo.current(0)
        combo.pack(anchor="w")
        return combo

    @staticmethod
    def _field(parent, label):
        field = ttk.Frame(parent, padding=(0, 0, 8, 0))
        field.pack(side="left")
        ttk.Label(field, text=label).pack(anchor="w")
        return field

    def search(self):
        if self.future is not None:
            return
        self.filters = {"barcode": self.barcode.get(), "start": self.start.get(), "end": self.end.get(),
                        "lane": self.lane.get(), "outcome": self.statuses[self.outcome.current()],
                        "errors_only": self.errors_only}
        self.cursors = [None]
        self.next_cursor = None
        self.table.replace(())
        self.show(0)

    def clear(self):
        self.filters = None
        self.table.replace(())
        self.message.configure(text="")
        for control in (self.previous, self.next):
            control.configure(state="disabled")

    def show(self, page):
        if self.future is not None or page < 0:
            return
        if page == len(self.cursors):
            if self.next_cursor is None:
                return
            self.cursors.append(self.next_cursor)
        self.page = page
        self.message.configure(text=self.texts["searching"])
        for control in (self.go, self.previous, self.next):
            control.configure(state="disabled")
        self.future = self.app.history_reader.submit(search_history, self.db, **self.filters, before=self.cursors[page])
        self.parent.after(40, self._finish)

    def _finish(self):
        if not self.future.done():
            self.parent.after(40, self._finish)
            return
        if self.filters is None:
            self.future = None
            self.go.configure(state="normal")
            if self.app.work_view.tabs.select() == str(self.parent):
                self.search()
            return
        try:
            rows, self.next_cursor = self.future.result()
        except ValueError:
            rows, self.next_cursor, msg = [], None, self.texts["bad_filter"]
        except (OSError, sqlite3.Error):
            rows, self.next_cursor, msg = [], None, self.texts["failed"]
        else:
            msg = self.texts["page"].format(page=self.page + 1, rows=len(rows)) if rows else self.texts["empty"]
        self.future = None
        self.table.replace(row[1:] for row in rows)
        self.message.configure(text=msg)
        self.go.configure(state="normal")
        self.next.configure(state="normal" if self.next_cursor is not None else "disabled")
        self.previous.configure(state="normal" if self.page > 0 else "disabled")


class BarcodeWorkView:
    def __init__(self, app, db, recent_limit, normalize_status):
        texts = TEXT[app.lang]
        self.app, self.texts = app, texts
        self.limit = recent_limit
        self.recent_rows = []
        main = tk.Frame(app.root, background=SURFACE, padx=12, pady=8)
        app.main_frame = main
        main.pack(fill="both", expand=True)
        top = tk.Frame(main, background="#10233B")
        top.pack(fill="x")
        tk.Label(top, text=app.L["title"], background="#10233B", foreground="#FFFFFF",
                 font=(FONT, 19, "bold")).pack(side="left", padx=10, pady=5)
        for code, label in (("zh", "中文"), ("ko", "한국어")):
            ttk.Button(top, width=8, text=label, command=lambda language=code: app.change_language(language)).pack(
                side="right", padx=3, pady=5)
        app.loading_label = tk.Label(top, text=app.L["loading"], background="#10233B", foreground="#C9D7E4")
        app.loading_label.pack(side="right", padx=5)

        details = tk.Frame(main, background=SURFACE)
        details.pack(fill="x", pady=(6, 0))
        app.product_group_label = tk.Label(details, text=f"{app.L['product_group_label']}: {app.production_group}",
                                           background=SURFACE, foreground=INK, font=(FONT, 13, "bold"))
        app.product_group_label.pack(side="left")
        app.stats_labels = {}
        for key, label in (("A", "scanner_a_status"), ("B", "scanner_b_status"),
                           ("errors", "error"), ("duplicates", "duplicate")):
            widget = tk.Label(details, text=f"{app.L[label]}: 0", background=SURFACE, foreground=INK,
                              font=(FONT, 12, "bold"))
            widget.pack(side="left", padx=(14, 0))
            app.stats_labels[key] = widget
        app.field_parts_label = tk.Label(main, background=SURFACE, foreground=MUTED, anchor="w", wraplength=810)
        app.field_parts_label.pack(fill="x", pady=(0, 5))
        app.update_field_parts_label()

        lanes = tk.Frame(main, background=SURFACE)
        lanes.pack(fill="x")
        lanes.grid_columnconfigure((0, 1), weight=1, uniform="lanes")
        self.panels = {lane: LanePanel(lanes, lane, col) for col, lane in enumerate(("A", "B"))}
        app.connection_labels = {lane: panel.labels[4] for lane, panel in self.panels.items()}
        for lane in self.panels:
            self.draw(lane)

        actions = tk.Frame(main, background=SURFACE)
        actions.pack(fill="x", pady=(6, 4))
        for label, command in (
                ("change_product_group", app.change_product_group), ("field_parts", app.set_field_parts),
                ("reconnect_scanners", app.admin_mode), ("export_csv", app.export_csv)):
            ttk.Button(actions, text=app.L[label], command=command).pack(side="left", padx=(0, 4))

        tools_text = TOOL_TEXT[app.lang]
        tools = ttk.Menubutton(actions, text=tools_text["tools"])
        menu = tk.Menu(tools, tearoff=False)
        menu.add_command(label=tools_text["part_title"], command=app.manage_parts)
        menu.add_command(label=tools_text["swap"], command=app.swap_scanners)
        menu.add_command(label=app.L["error_report"], command=app.error_report)
        menu.add_separator()
        menu.add_command(label=texts["legacy_view"], command=lambda: app.change_layout("legacy"))
        menu.add_command(label=app.L["reset"], command=app.reset_data)
        menu.add_command(label=app.L["quit"], command=app.quit)
        tools.configure(menu=menu)
        tools.pack(side="right")

        ttk.Style(app.root).configure("Barcode.Treeview", rowheight=25, font=(FONT, 11))
        self.tabs = ttk.Notebook(main)
        self.tabs.pack(fill="both", expand=True)
        self.tabs.enable_traversal()
        table_args = (texts, app.L, normalize_status, self.reason)
        recent, history, errors = [ttk.Frame(self.tabs, padding=4) for _ in range(3)]
        for page, label in ((recent, "recent"), (history, "history"), (errors, "alerts")):
            self.tabs.add(page, text=texts[label])
        self.recent = RecordsTable(recent, *table_args)
        self.history = SearchPanel(history, app, texts, table_args, db, errors_only=False)
        self.errors = SearchPanel(errors, app, texts, table_args, db, errors_only=True)
        self.tabs.bind("<<NotebookTabChanged>>", self._open_tab)

    def _open_tab(self, _event):
        selected = self.tabs.select()
        for page in (self.history, self.errors):
            if selected == str(page.parent) and page.filters is None:
                page.search()

    def invalidate_history(self):
        for page in (self.history, self.errors):
            page.clear()
        self._open_tab(None)

    def reason(self, code):
        if code in {"no_scan", "connection", "unregistered"}:
            return self.texts[code]
        return self.app.status_msg(code)

    def draw(self, lane):
        reading = self.app.lane_readings[lane]
        self.panels[lane].draw(reading, self.texts, self.reason(reading.reason))

    def load_recent(self, rows):
        self.recent.replace(rows)
        self.recent_rows = list(self.recent.tree.get_children())

    def add_recent(self, row):
        self.recent_rows.insert(0, self.recent.add(row, 0))
        if len(self.recent_rows) > self.limit:
            self.recent.tree.delete(self.recent_rows.pop())
