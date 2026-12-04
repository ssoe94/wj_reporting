"""Compact bilingual operator view for scale-only recording."""

import sqlite3
import tkinter as tk
from tkinter import ttk

from .count_only import CountError


COPY = {
    "ko": {
        "title": "반제품 · 중량·수량 기록",
        "trial": "시험 · 이 PC에만 기록",
        "production": "운영 · WJ 전송",
        "weight": "순중량 (g)",
        "total": "업무일 누계 (개)",
        "latest": "최근 기록",
        "quantity": "실물 확인 수량 (개)",
        "record": "수량 확인 후 저장",
        "saved": "저장했습니다.",
        "disabled": "라벨·비전 해당 없음",
        "scale_wait": "저울 연결과 승인된 계량 모드를 확인하세요.",
        "zero_wait": "저울을 비우고 영점을 확인하세요.",
        "load_wait": "제품을 올리고 중량이 안정될 때까지 기다리세요.",
        "empty_wait": "다음 제품을 올리기 전에 저울을 완전히 비우세요.",
        "plan_wait": "WJ 현재 계획의 호기와 품번을 확인해야 합니다.",
        "ready": "실물 수량을 확인하고 입력하세요.",
        "blocked": "다른 계량 앱 또는 운영 승인을 확인해야 합니다.",
        "invalid_quantity": "수량은 1~9999의 정수로 입력하세요.",
        "cycle_changed": "중량이 바뀌었습니다. 수량을 다시 확인하세요.",
        "io": "저장할 수 없습니다. 데이터 폴더를 확인하세요.",
        "production_approval_required": "운영 승인이 필요합니다.",
        "close": "닫기",
    },
    "zh": {
        "title": "半成品 · 记录重量与数量",
        "trial": "试运行 · 仅记录到本机",
        "production": "生产 · 上传到 WJ",
        "weight": "净重 (g)",
        "total": "生产日累计 (件)",
        "latest": "最近记录",
        "quantity": "实物确认数量 (件)",
        "record": "确认数量并保存",
        "saved": "已保存。",
        "disabled": "标签与视觉不适用",
        "scale_wait": "请检查秤的连接和已确认的称重模式。",
        "zero_wait": "请清空秤台并确认零点。",
        "load_wait": "请放上产品并等待重量稳定。",
        "empty_wait": "放入下一批前，请清空秤台。",
        "plan_wait": "请核对 WJ 当前计划中的机台与料号。",
        "ready": "请清点实物并输入数量。",
        "blocked": "请检查是否有其他称重程序运行，并核对生产批准。",
        "invalid_quantity": "请输入 1～9999 之间的整数。",
        "cycle_changed": "重量已变化，请重新确认数量。",
        "io": "无法保存，请检查数据目录。",
        "production_approval_required": "生产需要批准。",
        "close": "关闭",
    },
}


def open_window(profile, preferences, snapshot, save, production):
    root = tk.Tk()
    root.geometry("610x390")
    root.minsize(460, 385)
    root.columnconfigure(0, weight=1)
    root.rowconfigure(0, weight=1)
    body = ttk.Frame(root, padding=18)
    body.grid(sticky="nsew")
    body.columnconfigure(0, weight=1)
    body.columnconfigure(1, weight=1)

    title = ttk.Label(body, font=("", 17, "bold"))
    title.grid(row=0, column=0, columnspan=2, sticky="w")
    languages = ttk.Frame(body)
    languages.grid(row=1, column=1, sticky="e")
    identity = ttk.Label(body, text=f"{profile.station_id} · {profile.part_no}")
    identity.grid(row=1, column=0, sticky="w")
    mode = ttk.Label(body)
    mode.grid(row=2, column=0, sticky="w", pady=(3, 10))
    disabled = ttk.Label(body)
    disabled.grid(row=2, column=1, sticky="e", pady=(3, 10))

    weight_label, total_label = ttk.Label(body), ttk.Label(body)
    weight_label.grid(row=3, column=0, sticky="w")
    total_label.grid(row=3, column=1, sticky="w")
    weight_text, total_text = tk.StringVar(value="—"), tk.StringVar(value="—")
    ttk.Label(body, textvariable=weight_text, font=("", 25, "bold")).grid(row=4, column=0, sticky="w")
    ttk.Label(body, textvariable=total_text, font=("", 25, "bold")).grid(row=4, column=1, sticky="w")

    latest = ttk.Label(body)
    latest.grid(row=5, column=0, columnspan=2, sticky="w", pady=(0, 8))
    ttk.Separator(body).grid(row=6, column=0, columnspan=2, sticky="ew", pady=4)
    hint = ttk.Label(body)
    hint.grid(row=7, column=0, columnspan=2, sticky="w", pady=(6, 9))
    quantity_label = ttk.Label(body)
    quantity_label.grid(row=8, column=0, sticky="w")
    quantity = tk.StringVar()
    field = ttk.Entry(body, textvariable=quantity, width=14, font=("", 15))
    field.grid(row=9, column=0, sticky="w", pady=(0, 6))

    attempt, visible_cycle, last_error = None, None, None

    def set_language(language):
        preferences.set(language)
        redraw(snapshot())

    ttk.Button(languages, text="한국어", command=lambda: set_language("ko")).pack(side="left", padx=3)
    ttk.Button(languages, text="简体中文", command=lambda: set_language("zh")).pack(side="left")

    def submit(event=None):
        nonlocal attempt, last_error
        reading = visible_cycle
        if reading is None:
            return
        try:
            raw = quantity.get().strip()
            if not raw.isascii() or not raw.isdecimal() or not 1 <= len(raw) <= 4:
                raise CountError("invalid_quantity")
            save(int(raw), reading)
        except CountError as error:
            last_error = (reading, error.code)
        except (OSError, ValueError, sqlite3.Error):
            last_error = (reading, "io")
        else:
            last_error, attempt = None, reading
            quantity.set("")
        redraw(snapshot())

    confirm = ttk.Button(body, command=submit)
    confirm.grid(row=9, column=1, sticky="w", pady=(0, 6))
    close = ttk.Button(body, command=root.destroy)
    close.grid(row=10, column=1, sticky="e", pady=6)
    field.bind("<Return>", submit)

    def redraw(state):
        nonlocal visible_cycle
        copy = COPY[preferences.get()]
        candidate = state["candidate"]
        can_record = bool(candidate)
        if candidate != visible_cycle:
            quantity.set("")
        visible_cycle = candidate
        root.title(copy["title"])
        title.config(text=copy["title"])
        mode.config(text=copy["production"] if production else copy["trial"])
        disabled.config(text=copy["disabled"])
        weight_label.config(text=copy["weight"])
        total_label.config(text=copy["total"])
        weight_text.set(state["weight"] if state["weight"] is not None else "—")
        total_text.set(str(state["total"]))
        reading = state["latest"]
        latest.config(text=copy["latest"] + ("  " + str(reading[0]) + " g  ·  " + str(reading[1]) if reading else "  —"))
        quantity_label.config(text=copy["quantity"])
        confirm.config(text=copy["record"])
        close.config(text=copy["close"])
        state_code = state["status"]
        if last_error is not None and last_error[0] == candidate:
            code = last_error[1]
        elif attempt is not None and state_code == "empty_wait":
            code = "saved"
        else:
            code = state_code
        text = copy.get(code, copy["io"])
        if code == "saved":
            text = f'{text} {copy["empty_wait"]}'
        hint.config(text=text, foreground="#156249" if code in ("ready", "saved") else "#884524")
        field.state(["!disabled"] if can_record else ["disabled"])
        confirm.state(["!disabled"] if can_record else ["disabled"])

    def update():
        redraw(snapshot())
        root.after(250, update)

    update()
    root.mainloop()
