"""Local administrator window for staged, tested and versioned label designs."""

from contextlib import ExitStack, closing, contextmanager
import ctypes
from datetime import date
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from field_agent.config import LanguagePreferences, station_lock
from field_agent.weigh.hardware_io import make_printer_transport
from field_agent.weigh.serial_authority import local_admin_actor
from field_agent.weigh.serials import make_barcode
from field_agent.weigh.settings import hash_json
from field_pilot.diagnostics import bounded_json

from ...common import check_legacy_stopped
from ..label_revisions import LabelRevisions, preview_revision, render_revision, test_payload
from ..live_settings import load_active
from ..render import load


TEXT = {
    "title": ("라벨 관리 · 관리자", "标签管理 · 管理员"),
    "group": ("모델 그룹", "型号组"),
    "parts": ("적용 품번 (쉼표 구분, 비우면 모델 그룹)", "适用料号（逗号分隔，留空则适用型号组）"),
    "fields": ("필드 편집", "字段编辑"),
    "zpl": ("원시 ZPL", "原始 ZPL"),
    "label_text": ("문구 / 바코드 값", "文字 / 条码值"),
    "add": ("문구 추가", "添加文字"),
    "remove": ("삭제", "删除"),
    "reason": ("변경·승인 사유", "变更或批准原因"),
    "preview": ("미리보기", "预览"),
    "new": ("새 초안", "新草稿"),
    "stage": ("대기 개정으로 저장", "保存为待审核版本"),
    "import": ("DWS 반입 파일 열기", "打开 DWS 导入文件"),
    "history": ("개정 이력", "版本记录"),
    "load": ("개정 열기", "打开版本"),
    "test": ("시험 인쇄 1장", "试印一张"),
    "approve": ("승인", "批准"),
    "restore": ("이전 개정으로 복구", "恢复旧版"),
    "pending": ("대기", "待审核"),
    "active": ("사용 중", "使用中"),
    "retired": ("이전", "旧版"),
    "baseline": ("기본 라벨로", "恢复默认标签"),
    "sent": ("시험 라벨을 전송했습니다. 실제 출력·내용·리딩을 확인하세요.", "已发送测试标签。请核对实物、内容及扫码。"),
    "approved_next": ("승인했습니다. 다음 작업창 시작부터 적용합니다.", "已批准，从下次启动作业窗口起生效。"),
    "test_first": ("이 개정의 실물 시험을 먼저 확인하세요.", "请先确认此版本的实物试印。"),
    "test_confirm": ("시험 라벨 한 장을 출력할까요? 출력물은 생산에 사용하지 마세요.", "是否试印一张测试标签？请勿用于生产。"),
    "confirm": ("이 개정의 시험 출력, 문구 및 스캔 결과를 확인했습니까?", "是否已确认此版本的测试打印、文字和扫码结果？"),
    "invalid": ("작업을 완료하지 못했습니다. 입력값, 작업창 종료 상태, 대기 큐를 확인하세요.",
                "操作未完成。请检查输入、作业窗口退出状态及待处理队列。"),
    "raw_help": ("한 칸의 ZPL 필드만 입력하세요. {part_no}, {date_code}, {serial}, {barcode}는 필수입니다.",
                 "仅输入单格的 ZPL 字段。必须包含 {part_no}、{date_code}、{serial}、{barcode}。"),
    "render_sample": ("합성 시험용 미리보기", "模拟测试预览"),
    "preview_only": ("실제 계량 품번이 준비되지 않아 기본 용지로 시험했습니다. 생산 승인은 보류합니다.",
                     "实际称重料号尚未准备好，已按默认纸张试印。生产批准暂缓。"),
}
GROUPS = ("70/75", "85")


def recipe_for(group):
    return {
        "renderer": "weighing_laptop_current-v1", "language": "zpl", "label_mode": "device",
        "config": {},
        "part": {
            "size": "75" if group == "70/75" else "85", "side": "", "part_no": "TEST049",
            "label_part_no": "TEST049", "color_ko": "", "color_zh": "", "color_zpl": "", "revision": "00",
        },
    }


def _default(group, kind):
    body = [
        {"kind": "text", "x": 36, "y": 28, "height": 26, "width": 24, "text": group},
        {"kind": "barcode", "x": 30, "y": 85, "height": 64, "module": 2, "text": "{barcode}"},
        {"kind": "text", "x": 35, "y": 179, "height": 20, "width": 16, "text": "{part_no} {date_code} {serial}"},
    ]
    if kind == "zpl":
        body = (
            f"^FO36,28^A0N,26,24^FD{group}^FS\n"
            "^FO30,85^BY2,2,64^BCN,64,N,N,N^FD{barcode}^FS\n"
            "^FO35,179^A0N,20,16^FD{part_no} {date_code} {serial}^FS"
        )
    return {"schema": "wj.label-revision.v1", "group": group, "parts": [], "kind": kind, "body": body}


def _prior_data_roots(data):
    profile = data.parent / "weight-count.json"
    if not profile.exists():
        return ()
    root = Path(bounded_json(profile, 8192)["label_data_root"]).resolve(strict=True)
    if not root.is_absolute() or not root.is_dir() or not (root / "agent.lock").is_file():
        raise ValueError("Legacy replacement lock unavailable")
    return (root,)


def _idle_and_no_queue(data):
    roots = (data, *_prior_data_roots(data))
    locks = ExitStack()
    try:
        for root in dict.fromkeys(roots):
            locks.enter_context(station_lock(root, existing_only=root != data))
        check_legacy_stopped("weigh_label")
        for root in roots:
            ledger = root / "field-events.sqlite3"
            if not ledger.exists():
                continue
            with closing(sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True, timeout=2)) as conn:
                tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if ("weigh_jobs" in tables and conn.execute(
                        "SELECT 1 FROM weigh_jobs WHERE state IN ('waiting','dispatching','uncertain') LIMIT 1"
                ).fetchone()) or ("weigh_peel" in tables and conn.execute("SELECT 1 FROM weigh_peel LIMIT 1").fetchone()):
                    raise ValueError("Pending print work")
        return locks
    except BaseException:
        locks.close()
        raise


class _ReadOnlyLedger:
    def __init__(self, path):
        self.path = path
        with self.read() as conn:
            station = conn.execute("SELECT value FROM meta WHERE key='station_id'").fetchone()
        if not station:
            raise ValueError("Missing station identity")
        self.station_id = station["value"]

    @contextmanager
    def read(self):
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=2)) as conn:
            conn.row_factory = sqlite3.Row
            yield conn


def _production_context(data, document):
    if not (data / "weigh.json").is_file():
        return (), None, None
    settings = load(data)
    ledger = data / "field-events.sqlite3"
    if ledger.exists():
        settings = load_active(_ReadOnlyLedger(ledger), settings)
    raw = settings.raw_config
    models = ("70", "75") if document["group"] == "70/75" else ("85",)
    recipes = [
        {key: recipe[key] for key in ("renderer", "language", "label_mode", "part", "config")}
        for part_no, recipe in settings.render_recipes.items()
        if recipe["part"]["size"] in models and (not document["parts"] or part_no in document["parts"])
    ]
    codes = {name: raw[name] for name in ("site_code", "vendor_code")}
    printer = {name: settings.devices.get("printer", {}).get(name)
               for name in ("printer_mode", "idprt_device_path")}
    if any(recipe["language"] != "zpl" for recipe in recipes):
        raise ValueError("Approved editing requires ZPL")
    return recipes, codes, printer


def _proof(data, document):
    recipes, codes, printer = _production_context(data, document)
    if not recipes:
        return recipe_for(document["group"]), None, None
    for recipe in recipes:
        part_no = recipe["part"]["part_no"]
        barcode = make_barcode(part_no, 1, codes, date(2026, 1, 2))
        render_revision(recipe, barcode, document)
    return recipes[0], hash_json({"recipes": recipes, "codes": codes, "printer": printer}), printer


def _print(data, document):
    if os.name != "nt":
        raise ValueError("Windows test printer required")
    with _idle_and_no_queue(data):
        recipe, digest, actual_printer = _proof(data, document)
        target = data.parent / "label-printer.json"
        if actual_printer:
            settings = actual_printer
        elif target.exists():
            settings = bounded_json(target, 8192)
            if (set(settings) != {"printer_mode", "idprt_device_path"}
                    or not isinstance(settings["idprt_device_path"], str) or not settings["idprt_device_path"]):
                raise ValueError("An approved USB printer path is required")
        else:
            # The hardware transport rejects anything other than a single,
            # compatible iDPRT in native ZPL mode during its preflight.
            settings = {"printer_mode": "idprt_usb"}
        if settings.get("printer_mode") != "idprt_usb":
            raise ValueError("Approved USB printer required")
        make_printer_transport(settings, preflight_timeout=2)(test_payload(recipe, document))
        return digest


def launch(data):
    data = Path(data).resolve(strict=True)
    if os.name != "nt":
        local_admin_actor(data)
        subprocess.Popen([sys.executable, "-I", "-B", "-m", "field_replacement.weigh",
                          "label-admin", "--data-dir", str(data)])
        return
    args = subprocess.list2cmdline(["-I", "-B", "-m", "field_replacement.weigh", "label-admin",
                                    "--data-dir", str(data)])
    shell = ctypes.windll.shell32.ShellExecuteW
    shell.restype = ctypes.c_void_p
    if (shell(None, "runas", sys.executable, args, None, 1) or 0) <= 32:
        raise ValueError("Administrator window did not open")


class LabelAdmin:
    def __init__(self, window, data, actor):
        self.window, self.data, self.actor = window, data, actor
        self.repository = LabelRevisions(data.parent / "label-revisions")
        self.prefs = LanguagePreferences(data)
        self.language = tk.StringVar(value=self.prefs.get())
        self.group = tk.StringVar(value=GROUPS[0])
        self.parts = tk.StringVar()
        self.reason = tk.StringVar()
        self.selection = tk.StringVar()
        self.fields = []
        self.tested = None
        self.localized = []
        window.title("WJ 라벨 관리 / 标签管理")
        window.geometry("940x760")
        top = ttk.Frame(window, padding=10)
        top.pack(fill="x")
        self._label(top, "group", side="left")
        ttk.Combobox(top, state="readonly", textvariable=self.group, values=GROUPS, width=6).pack(side="left", padx=5)
        self._button(top, "new", self.new)
        ttk.Combobox(top, state="readonly", textvariable=self.language, values=("ko", "zh"), width=5).pack(side="right")
        self.language.trace_add("write", self.change_language)
        identity = ttk.Frame(window, padding=(10, 0))
        identity.pack(fill="x")
        self._label(identity, "parts", side="left")
        ttk.Entry(identity, textvariable=self.parts).pack(side="left", fill="x", expand=True, padx=6)
        self.tabs = ttk.Notebook(window)
        self.tabs.pack(fill="both", expand=True, padx=10, pady=8)
        self.field_tab, raw = ttk.Frame(self.tabs, padding=8), ttk.Frame(self.tabs, padding=8)
        self.tabs.add(self.field_tab)
        self.tabs.add(raw)
        action = ttk.Frame(self.field_tab)
        action.pack(fill="x")
        self._button(action, "add", self.add_text)
        self.field_table = ttk.Frame(self.field_tab)
        self.field_table.pack(fill="both", expand=True)
        self._label(raw, "raw_help", anchor="w")
        self.raw = tk.Text(raw, height=8, wrap="none", undo=True)
        self.raw.pack(fill="both", expand=True)
        commands = ttk.Frame(window, padding=(10, 0))
        commands.pack(fill="x")
        for key, fn in (("preview", self.preview), ("stage", self.stage), ("import", self.import_file)):
            self._button(commands, key, fn)
        self.canvas = tk.Canvas(window, height=175, bg="white", highlightthickness=1)
        self.canvas.pack(fill="x", padx=10, pady=6)
        log = ttk.Frame(window, padding=(10, 0))
        log.pack(fill="x")
        self._label(log, "history", side="left")
        self.revisions = ttk.Combobox(log, state="readonly", textvariable=self.selection, width=30)
        self.revisions.pack(side="left", padx=5)
        self._button(log, "load", self.open_revision)
        review = ttk.Frame(window, padding=(10, 5, 10, 0))
        review.pack(fill="x")
        for key, fn in (("test", self.test), ("approve", self.approve),
                        ("restore", lambda: self.approve(restore=True)), ("baseline", self.baseline)):
            self._button(review, key, fn)
        reason = ttk.Frame(window, padding=10)
        reason.pack(fill="x")
        self._label(reason, "reason", side="left")
        ttk.Entry(reason, textvariable=self.reason).pack(side="left", fill="x", expand=True, padx=6)
        self.status = tk.StringVar()
        ttk.Label(window, textvariable=self.status, wraplength=900).pack(fill="x", padx=10, pady=(0, 8))
        self.new()
        self.refresh()

    def t(self, key):
        return TEXT[key][self.language.get() == "zh"]

    def _label(self, parent, key, **place):
        widget = ttk.Label(parent, text=self.t(key))
        widget.pack(**place)
        self.localized.append((widget, key))

    def _button(self, parent, key, command):
        widget = ttk.Button(parent, text=self.t(key), command=lambda: self.perform(command))
        widget.pack(side="left", padx=3)
        self.localized.append((widget, key))

    def change_language(self, *_):
        self.prefs.set(self.language.get())
        for widget, key in self.localized:
            if widget.winfo_exists():
                widget.configure(text=self.t(key))
        self.tabs.tab(0, text=self.t("fields"))
        self.tabs.tab(1, text=self.t("zpl"))
        self.render_fields()
        self.refresh()

    def perform(self, command):
        try:
            command()
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, sqlite3.Error):
            self.status.set(self.t("invalid"))

    def new(self):
        group = self.group.get()
        document = _default(group, "fields")
        self.apply(document)
        self.raw.insert("1.0", _default(group, "zpl")["body"])
        self.change_language()

    def apply(self, document):
        self.group.set(document["group"])
        self.parts.set(", ".join(document["parts"]))
        self.fields = []
        self.raw.delete("1.0", "end")
        self.tabs.select(1 if document["kind"] == "zpl" else 0)
        if document["kind"] == "zpl":
            self.raw.insert("1.0", document["body"])
        else:
            for row in document["body"]:
                self.fields.append({key: tk.StringVar(value=str(value)) for key, value in row.items()})
        self.render_fields()

    def render_fields(self):
        for child in self.field_table.winfo_children():
            child.destroy()
        for column, label in enumerate((self.t("label_text"), "X", "Y", "H", "W / B")):
            ttk.Label(self.field_table, text=label).grid(row=0, column=column, sticky="w", padx=3)
        self.field_table.columnconfigure(0, weight=1)
        for index, row in enumerate(self.fields, 1):
            last = "width" if row["kind"].get() == "text" else "module"
            for column, key in enumerate(("text", "x", "y", "height", last)):
                ttk.Entry(self.field_table, textvariable=row[key], width=(34 if column == 0 else 6)).grid(
                    row=index, column=column, sticky="ew", padx=3, pady=1)
            ttk.Button(self.field_table, text=self.t("remove"), width=7,
                       command=lambda index=index: self.remove(index - 1)).grid(row=index, column=5)

    def add_text(self):
        if len(self.fields) >= 8:
            raise ValueError("Field limit")
        self.fields.append({key: tk.StringVar(value=str(value)) for key, value in {
            "kind": "text", "x": 20, "y": 230, "height": 24, "width": 18, "text": ""}.items()})
        self.render_fields()

    def remove(self, index):
        self.fields.pop(index)
        self.render_fields()

    def document(self):
        kind = "zpl" if self.tabs.index("current") == 1 else "fields"
        fields = self.raw.get("1.0", "end-1c") if kind == "zpl" else [
            {key: value.get() if key in ("kind", "text") else int(value.get()) for key, value in row.items()}
            for row in self.fields]
        return {"schema": "wj.label-revision.v1", "group": self.group.get(),
                "parts": [part.strip() for part in self.parts.get().split(",") if part.strip()],
                "kind": kind, "body": fields}

    def preview(self):
        document = self.document()
        recipe, _digest, _printer = _proof(self.data, document)
        image = preview_revision(recipe, document)
        self.canvas.delete("all")
        factor = 0.44
        self.canvas.create_rectangle(10, 8, 10 + image["width"] * factor, 8 + image["height"] * factor,
                                     outline="#888888")
        for item in image["elements"]:
            x, y = 10 + item["x"] * factor, 8 + item["y"] * factor
            height, width = item["height"] * factor, item["width"] * factor
            if item.get("bits"):
                scale = width / len(item["bits"])
                for index, bit in enumerate(item["bits"]):
                    if bit in (1, "1", True):
                        self.canvas.create_rectangle(x + index * scale, y, x + (index + 1) * scale, y + height,
                                                     fill="black", width=0)
            else:
                self.canvas.create_text(x, y, text=item["text"], anchor="nw", font=("Arial", max(6, int(height))))
        self.status.set(self.t("render_sample"))

    def refresh(self, preferred=None):
        entries = self.repository.history()
        selected = self._selected(required=False) if preferred is None else preferred
        values = [f'#{row["revision"]} · {row["group"]} · {self.t(row["state"])}'
                  for row in entries]
        self.revisions.configure(values=values)
        self.selection.set(next((value for value in values if value.startswith(f"#{selected} ")), values[0] if values else ""))

    def _selected(self, required=True):
        match = re.match(r"#(\d+) ", self.selection.get())
        if not match and required:
            raise ValueError("Select a revision")
        return int(match[1]) if match else None

    def stage(self):
        rev = self.repository.stage(self.document(), self.actor, self.reason.get())
        self.refresh(rev)

    def import_file(self):
        path = filedialog.askopenfilename(parent=self.window, filetypes=[("JSON", "*.json")])
        if path:
            rev = self.repository.import_file(Path(path), self.actor, self.reason.get())
            self.refresh(rev)
            self.open_revision()

    def open_revision(self):
        revision = self._selected()
        self.apply(self.repository.get(revision))
        self.preview()
        info = next(row for row in self.repository.history() if row["revision"] == revision)
        latest = info["actions"][0] if info["actions"] else info
        self.status.set(f'{latest["recorded_at"]} · {latest["actor"]} · {latest["reason"]}')

    def test(self):
        revision = self._selected()
        document = self.repository.get(revision)
        if not messagebox.askyesno(self.t("test"), self.t("test_confirm"), parent=self.window):
            return
        digest = _print(self.data, document)
        self.tested = (revision, digest) if digest else None
        self.status.set(self.t("sent" if digest else "preview_only"))

    def approve(self, *, restore=False):
        revision = self._selected()
        if not self.tested or revision != self.tested[0]:
            self.status.set(self.t("test_first"))
            return
        if not messagebox.askyesno(self.t("title"), self.t("confirm"), parent=self.window):
            return
        with _idle_and_no_queue(self.data):
            function = self.repository.restore if restore else self.repository.approve
            def verify_printed_configuration(document):
                _recipe, digest, _printer = _proof(self.data, document)
                if digest != self.tested[1]:
                    raise ValueError("Configured labels or printer changed after test print")

            function(revision, self.actor, self.reason.get(), validate=verify_printed_configuration)
        self.refresh(revision)
        self.status.set(self.t("approved_next"))

    def baseline(self):
        revision = self._selected()
        if not messagebox.askyesno(self.t("title"), self.t("baseline"), parent=self.window):
            return
        with _idle_and_no_queue(self.data):
            self.repository.reset(revision, self.actor, self.reason.get())
        self.refresh(revision)
        self.status.set(self.t("approved_next"))


def run(data):
    data = Path(data).resolve(strict=True)
    actor = local_admin_actor(data)
    window = tk.Tk()
    LabelAdmin(window, data, actor)
    window.mainloop()
