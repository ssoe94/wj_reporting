"""Local bilingual part management, separate from the scanner work surface."""

import sqlite3
import tkinter as tk
from tkinter import messagebox, ttk

from .part_registry import RegistryError, catalog_rows, validate_change, validate_reason


TOOL_TEXT = {
    "ko": {
        "tools": "작업 도구", "part_title": "품번 관리", "part_no": "품번", "model": "모델", "group": "모델군",
        "lane": "레인", "enabled": "사용", "disabled": "중지", "reason": "변경 사유", "restore_reason": "복원 사유",
        "add": "신규", "edit": "수정", "restore": "복원", "save": "저장", "close": "닫기", "history": "변경 이력",
        "confirm": "품번 설정을 저장할까요? 이 변경은 이후 스캔에 적용됩니다.",
        "active_group": "현재 생산 모델군에 영향이 있습니다. 스캔이 멈춘 뒤 작업하세요.",
        "part_format": "기존 등록 형식과 같은 길이의 영문·숫자 품번을 입력하세요.",
        "part_duplicate": "이미 등록됐거나 기존 품번과 겹칩니다.",
        "part_missing": "해당 품번 또는 이력을 찾지 못했습니다.",
        "part_model": "현재 설정에서 하나의 생산 모델군에 속한 모델을 선택하세요.",
        "part_lane": "A 또는 B를 선택하세요. 기존 공용 품번은 공용을 유지할 수 있습니다.",
        "part_reason": "변경 사유를 한 줄로 입력하세요(1~240자).",
        "part_stale": "다른 변경이 먼저 저장됐습니다. 창을 다시 열어 확인하세요.",
        "part_no_change": "저장할 변경이 없습니다.",
        "part_store": "설정을 저장하거나 읽지 못했습니다. 디스크와 접근 권한을 확인하세요.",
        "at": "변경 시각", "kind": "작업", "restore_selected": "선택한 변경 직전으로 복원",
        "restore_confirm": "선택한 변경 이전의 품번 설정 전체를 복원할까요?",
        "before": "변경 전", "after": "변경 후", "unset": "등록 없음",
        "swap": "A/B 스캐너 전환",
        "swap_ports_missing": "현재 A/B에 지정된 서로 다른 두 COM을 확인할 수 없습니다. 스캐너 재연결에서 포트를 확인하세요.",
        "swap_confirm": "A {A}와 B {B}의 설정을 서로 바꿉니다. 스캔을 멈춘 상태에서 진행할까요?",
        "swap_check": "재연결 후 두 레인의 COM과 수신 표시를 확인하세요. 승인된 시험 시간에는 같은 A용 라벨을 A/B에서 각각 한 번 읽혀 의도한 레인에서만 정상인지 확인하세요. 이 시험도 작업 기록에 남습니다.",
    },
    "zh": {
        "tools": "作业工具", "part_title": "料号管理", "part_no": "料号", "model": "机型", "group": "机型组",
        "lane": "通道", "enabled": "启用", "disabled": "停用", "reason": "变更原因", "restore_reason": "恢复原因",
        "add": "新增", "edit": "修改", "restore": "恢复", "save": "保存", "close": "关闭", "history": "变更历史",
        "confirm": "保存料号设置吗？此变更适用于之后的扫码。",
        "active_group": "此变更会影响当前生产机型组。请暂停扫码后再操作。",
        "part_format": "请输入与现有料号格式等长的英文字母和数字。",
        "part_duplicate": "料号已登记或与现有料号重叠。",
        "part_missing": "未找到此料号或历史记录。",
        "part_model": "请选择当前设置中仅属于一个生产机型组的机型。",
        "part_lane": "请选择 A 或 B。已设置为通用的料号可保留通用。",
        "part_reason": "请在一行内输入变更原因（1～240字）。",
        "part_stale": "另一项变更已先保存。请重新打开窗口确认。",
        "part_no_change": "没有要保存的变更。",
        "part_store": "无法读写设置。请检查磁盘和权限。",
        "at": "变更时间", "kind": "操作", "restore_selected": "恢复到选中变更之前",
        "restore_confirm": "恢复选中变更之前的全部料号设置吗？",
        "before": "变更前", "after": "变更后", "unset": "未登记",
        "swap": "对调 A/B 扫码枪",
        "swap_ports_missing": "无法确认 A/B 已分配的两个不同 COM 端口。请在重新连接扫码枪页面检查端口。",
        "swap_confirm": "将对调 A {A} 与 B {B} 的设置。暂停扫码后继续吗？",
        "swap_check": "重连后确认两个通道的 COM 和接收状态。在获准的测试时段，将同一张 A 通道标签在 A/B 各扫一次，确认只在预期的通道判为正常。测试也会写入作业记录。",
    },
}


def _dialog(parent, title, size):
    window = tk.Toplevel(parent)
    window.title(title)
    window.geometry(size)
    window.transient(parent)
    window.grab_set()
    return window


def _table(parent, headings, widths, height):
    frame = ttk.Frame(parent)
    frame.pack(fill=tk.BOTH, expand=True, pady=(8, 3))
    columns = tuple(str(i) for i in range(len(headings)))
    table = ttk.Treeview(frame, columns=columns, show="headings", height=height, selectmode="browse")
    scrollbar = ttk.Scrollbar(frame, orient="vertical", command=table.yview)
    table.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
    table.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    for column, heading, width in zip(columns, headings, widths, strict=True):
        table.heading(column, text=heading)
        table.column(column, width=width, minwidth=40)
    return table


def _affects_group(before, after, group):
    return any(
        (before.get(part) or {}).get("group") == group or (after.get(part) or {}).get("group") == group
        for part in before.keys() | after.keys() if before.get(part) != after.get(part)
    )


def open_registry(parent, lang, registry, config, current_group, on_saved):
    labels = TOOL_TEXT[lang]
    window = _dialog(parent, labels["part_title"], "690x565")
    outer = ttk.Frame(window, padding=12)
    outer.pack(fill=tk.BOTH, expand=True)
    table = _table(outer, [labels[x] for x in ("part_no", "model", "group", "lane", "enabled")],
                   (150, 70, 95, 70, 65), 9)
    part_no, model, lane, reason = (tk.StringVar(master=window) for _ in range(4))
    enabled = tk.BooleanVar(master=window, value=True)
    models = sorted({size for sizes in config["size_groups"].values() for size in sizes
                     if size in config["allowed_sizes"]})
    revision, overrides = 0, {}
    catalog = {}
    editing = False

    def report(error, owner=window):
        code = str(error) if isinstance(error, RegistryError) else "part_store"
        messagebox.showerror(labels["part_title"], labels.get(code, labels["part_store"]), parent=owner)

    form = ttk.Frame(outer, padding=(0, 9))
    form.pack(fill=tk.X)
    fields = []
    for column, (label, variable) in enumerate((("part_no", part_no), ("model", model), ("lane", lane))):
        ttk.Label(form, text=labels[label]).grid(row=0, column=column, padx=(0, 8), sticky="w")
        if label == "part_no":
            control = ttk.Entry(form, textvariable=variable, width=20)
        else:
            control = ttk.Combobox(form, textvariable=variable, state="readonly",
                                   values=models if label == "model" else ("A", "B"), width=8)
        control.grid(row=1, column=column, padx=(0, 8), sticky="w")
        fields.append(control)
    ttk.Checkbutton(form, text=labels["enabled"], variable=enabled).grid(row=1, column=3, sticky="w")
    ttk.Label(form, text=labels["reason"]).grid(row=2, column=0, pady=(10, 1), sticky="w")
    reason_field = ttk.Entry(form, textvariable=reason)
    reason_field.grid(row=3, column=0, columnspan=4, sticky="ew")

    buttons = ttk.Frame(outer)
    buttons.pack(fill=tk.X)

    def modal_confirm(message, owner):
        return messagebox.askyesno(labels["part_title"], message, parent=owner)

    def new():
        nonlocal editing
        editing = False
        fields[0].configure(state="normal")
        fields[2].configure(values=("A", "B"))
        part_no.set("")
        model.set("")
        lane.set("")
        reason.set("")
        enabled.set(True)
        table.selection_remove(table.selection())
        fields[0].focus_set()

    def load_selected(_event=None):
        nonlocal editing
        selection = table.selection()
        if not selection:
            return
        chosen = catalog[selection[0]]
        editing = True
        part_no.set(chosen["part_no"])
        fields[0].configure(state="readonly")
        model.set(chosen["size"])
        fields[2].configure(values=("A", "B", "ANY") if chosen["scanner"] == "ANY" else ("A", "B"))
        lane.set(chosen["scanner"])
        enabled.set(chosen["enabled"])
        reason.set("")

    def refresh():
        nonlocal revision, overrides, catalog
        revision, overrides = registry.read()
        catalog = {row["part_no"]: row for row in catalog_rows(config, overrides)}
        table.delete(*table.get_children())
        for row in catalog.values():
            state = labels["enabled" if row["enabled"] else "disabled"]
            part = row["part_no"]
            table.insert("", "end", iid=part, values=(part, row["size"], row["group"], row["scanner"], state))
        new()

    def save():
        kind = "edit" if editing else "add"
        values = {"part_no": part_no.get(), "model": model.get(), "scanner": lane.get(), "enabled": enabled.get()}
        try:
            change = validate_change(config, overrides, kind, **values)
            checked_reason = validate_reason(reason.get())
            warning = labels["confirm"]
            prior = catalog.get(change["part_no"])
            if change["group"] == current_group or prior and prior["group"] == current_group:
                warning += "\n\n" + labels["active_group"]
            if not modal_confirm(warning, window):
                return
            saved = registry.apply(config, revision, checked_reason, kind=kind, values=values)
            on_saved(*saved)
            refresh()
        except (RegistryError, OSError, sqlite3.Error) as error:
            report(error)

    def show_history():
        try:
            records = registry.history()
        except (RegistryError, OSError, sqlite3.Error) as error:
            report(error)
            return
        history = _dialog(window, labels["history"], "751x505")
        view = ttk.Frame(history, padding=12)
        view.pack(fill=tk.BOTH, expand=True)
        listed = _table(view, [labels[x] for x in ("at", "kind", "part_no", "reason")],
                        (194, 65, 140, 220), 8)
        for uid, changed_at, kind, part, why in records:
            listed.insert("", "end", iid=str(uid), values=(changed_at, labels[kind], part, why))
        summary = tk.Text(view, height=6, wrap="word", state="disabled")
        summary.pack(fill=tk.X, pady=(4, 8))
        restore_reason = tk.StringVar(master=history)
        ttk.Label(view, text=labels["restore_reason"]).pack(anchor="w")
        ttk.Entry(view, textvariable=restore_reason).pack(fill=tk.X)
        actions = ttk.Frame(view)
        actions.pack(fill=tk.X, pady=(8, 0))

        def selected():
            items = listed.selection()
            return int(items[0]) if items else None

        def review(_event=None):
            if selected() is None:
                return
            try:
                base, before, after = registry.snapshots(selected())
                old = {row["part_no"]: row for row in catalog_rows(base, before)}
                new_rows = {row["part_no"]: row for row in catalog_rows(base, after)}
                def describe(row):
                    if not row:
                        return labels["unset"]
                    state = labels["enabled" if row["enabled"] else "disabled"]
                    return f"{row['size']} · {row['group']} · {row['scanner']} · {state}"
                changes = [
                    f"{part}   {labels['before']}: {describe(old.get(part))}   →   {labels['after']}: {describe(new_rows.get(part))}"
                    for part in sorted(old.keys() | new_rows.keys()) if old.get(part) != new_rows.get(part)
                ]
                summary.configure(state="normal")
                summary.delete("1.0", tk.END)
                summary.insert("1.0", "\n".join(changes))
                summary.configure(state="disabled")
            except (RegistryError, OSError, sqlite3.Error) as error:
                report(error, history)

        def restore():
            if selected() is None:
                return
            try:
                checked_reason = validate_reason(restore_reason.get())
                _, before, _ = registry.snapshots(selected())
                warning = labels["restore_confirm"]
                old = {row["part_no"]: row for row in catalog_rows(config, overrides)}
                reverted = {row["part_no"]: row for row in catalog_rows(config, before)}
                if _affects_group(old, reverted, current_group):
                    warning += "\n\n" + labels["active_group"]
                if modal_confirm(warning, history):
                    saved = registry.apply(config, revision, checked_reason, kind="restore",
                                           restore_revision=selected())
                    on_saved(*saved)
                    history.destroy()
                    window.grab_set()
                    refresh()
            except (RegistryError, OSError, sqlite3.Error) as error:
                report(error, history)

        def close_history():
            history.destroy()
            window.grab_set()

        listed.bind("<<TreeviewSelect>>", review)
        history.protocol("WM_DELETE_WINDOW", close_history)
        ttk.Button(actions, text=labels["restore_selected"], command=restore).pack(side=tk.LEFT)
        ttk.Button(actions, text=labels["close"], command=close_history).pack(side=tk.RIGHT)

    table.bind("<<TreeviewSelect>>", load_selected)
    ttk.Button(buttons, text=labels["add"], command=new).pack(side=tk.LEFT)
    ttk.Button(buttons, text=labels["history"], command=show_history).pack(side=tk.LEFT, padx=6)
    ttk.Button(buttons, text=labels["close"], command=window.destroy).pack(side=tk.RIGHT)
    ttk.Button(buttons, text=labels["save"], command=save).pack(side=tk.RIGHT, padx=6)
    try:
        refresh()
    except (RegistryError, OSError, sqlite3.Error) as error:
        report(error)
        window.destroy()
