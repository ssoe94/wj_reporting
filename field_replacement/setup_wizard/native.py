"""Same-session maintenance view when the desktop browser cannot be de-elevated."""

from queue import Empty, SimpleQueue
import re
from threading import Thread
import tkinter as tk
from tkinter import messagebox, ttk


COPY = {
    "title": ("WJ 현장 설정", "WJ 现场设置"),
    "station": ("스테이션", "工位"),
    "activation": ("활성화", "启用"),
    "completed": ("완료됨", "已完成"),
    "inactive": ("미완료", "未完成"),
    "restored": ("원래 앱으로 돌아감", "已恢复原程序"),
    "connection": ("WJ 연결", "WJ 连接"),
    "saved": ("저장된 연결 인식 · 재입력 불필요", "已识别保存的连接 · 无需重新输入"),
    "unconfirmed": ("저장된 연결 확인 필요", "需要检查保存的连接"),
    "primary": ("기본", "主工位"),
    "companion": ("비전 동반", "视觉伴随"),
    "legacy": ("기존 연결", "原有连接"),
    "encrypted": ("연결 정보는 이 작업자 계정에만 저장됨", "连接信息仅保存在本操作员账户"),
    "missing": ("저장된 연결 없음", "无保存的连接"),
    "unreadable": ("읽을 수 없음", "无法读取"),
    "mismatch": ("스테이션 또는 서버 불일치", "工位或服务器不一致"),
    "check": ("상태 확인", "检查状态"),
    "state": ("상태", "状态"),
    "rollback": ("되돌리기", "恢复旧程序"),
    "close": ("닫기", "关闭"),
    "ask": ("현재 작업을 마쳤고 원래 앱으로 되돌리는 데 동의합니까?",
            "是否已结束当前工作，并确认恢复旧程序？"),
    "working": ("처리 중입니다. 잠시 기다려 주세요.", "正在处理，请稍候。"),
    "error": ("상태를 확인할 수 없습니다. 현장 담당자에게 알려 주세요.",
              "无法确认状态，请联系现场负责人。"),
    "manual": ("원래 프로그램({app})을 열어 주세요.", "请打开原程序（{app}）。"),
    "unknown_app": ("담당자에게 원래 앱의 이름을 확인해 주세요.", "请向负责人确认原程序名称。"),
    "checked": ("상태 확인을 마쳤습니다.", "状态检查完成。"),
    "audit_pending": ("현장 기록을 저장했습니다. WJ 전송은 대기 중입니다.",
                       "已保存现场记录，正在等待发往 WJ。"),
    "blocked": ("중단되었습니다. 진행 중인 작업과 현장 기록을 확인해 주세요.",
                "操作已停止，请检查当前工作与现场记录。"),
    "recovery": ("연결 복구 안내", "连接恢复说明"),
    "efs": ("프로필 재생성·암호 강제 재설정·다른 계정 사용 후 연결을 읽지 못하면 원래 작업자 계정에서 "
            "다시 확인하세요. 복구할 수 없을 때만 담당자가 해당 스테이션의 연결을 재발급하고 다시 입력하세요.",
            "重建用户配置文件、强制重置密码或更换账户后，如无法读取连接，请先用原操作员账户核对。"
            "仅在无法恢复时，请负责人为该工位重新签发并录入连接。"),
    "green": ("정상", "正常"),
    "amber": ("주의", "注意"),
    "red": ("중단", "停止"),
    "not_checked": ("상태 확인 전", "尚未检查状态"),
    "check_failed": ("상태 확인 실패", "状态检查失败"),
    "native_payload": ("설치 확인", "安装检查"),
    "shell_payload": ("스테이션 프로그램 설치 확인", "工位程序安装检查"),
    "legacy_stopped": ("원래 프로그램 실행 상태", "原程序运行状态"),
    "replacement_stopped": ("새 프로그램 실행 상태", "新程序运行状态"),
    "device_scanner": ("바코드 리더", "条码扫描器"),
    "device_camera": ("카메라", "相机"),
    "device_scale": ("저울", "称重仪"),
    "device_printer": ("프린터", "打印机"),
    "device_signal": ("신호등", "信号灯"),
    "current_plan": ("WJ 현재 생산계획", "WJ 当前生产计划"),
    "issuer_source": ("기존 라벨·발급 원장", "原标签和发放台账"),
    "issuer_policy": ("WJ 발급 배정", "WJ 发放授权"),
    "issuer_import": ("발급 정책과 시작 번호", "发放规则和起始编号"),
    "issuer_transfer": ("마지막 발급 번호 인계", "最后发放编号交接"),
    "handoff_snapshot": ("스캔 원본과 기록 사본", "扫描源记录和副本"),
    "rollback_review": ("되돌리기 전 기록 확인", "回退前需核对记录"),
    "jig_trial_pending": ("지그 실물 시험 대기", "等待治具实物测试"),
    "other": ("현장 확인", "现场检查"),
}
STATION_ID = re.compile(r"[A-Za-z0-9_-]{1,64}", re.ASCII)
VERSION_TEXT = re.compile(r"v?[0-9]+(?:\.[0-9]+){1,3}[a-z]?", re.ASCII)


class Maintenance:
    def __init__(self, window, wizard):
        self.window, self.wizard = window, wizard
        self.state = wizard.state()["state"]
        self.result = SimpleQueue()
        self.busy = False
        self.show_error = False
        self.window.geometry("790x520")
        self.window.minsize(680, 460)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        body = ttk.Frame(window, padding=16)
        body.pack(fill="both", expand=True)
        header = ttk.Frame(body)
        header.pack(fill="x")
        self.title = ttk.Label(header, font=("", 16, "bold"))
        self.title.pack(side="left", pady=(1, 8))
        for locale, label in (("zh", "简体中文"), ("ko", "한국어")):
            ttk.Button(header, text=label, command=lambda value=locale: self.invoke("language", language=value)
                       ).pack(side="right", padx=3)
        self.status = ttk.Label(body, padding=(0, 0, 0, 10))
        self.status.pack(fill="x")
        listing = ttk.Frame(body)
        listing.pack(fill="both", expand=True)
        self.entries = ttk.Treeview(listing, columns=("check", "state"), show="headings", height=7)
        self.entries.column("check", width=430, stretch=True)
        self.entries.column("state", width=120, stretch=False)
        scroll = ttk.Scrollbar(listing, orient="vertical", command=self.entries.yview)
        self.entries.configure(yscrollcommand=scroll.set)
        self.entries.pack(fill="both", expand=True, side="left")
        scroll.pack(fill="y", side="right")
        for key, color in (("green", "#12644f"), ("amber", "#895514"), ("red", "#a62127")):
            self.entries.tag_configure(key, foreground=color)
        self.notice = ttk.Label(body, wraplength=630, padding=(0, 7))
        self.notice.pack(fill="x")
        actions = ttk.Frame(body)
        actions.pack(fill="x")
        self.check = ttk.Button(actions, command=lambda: self.invoke("check"))
        self.check.pack(side="left")
        self.rollback = ttk.Button(actions, command=self.confirm_rollback)
        self.rollback.pack(side="left", padx=8)
        self.recovery = ttk.Button(actions, command=lambda: messagebox.showinfo(
            self.t("recovery"), self.t("efs"), parent=self.window))
        self.shutdown = ttk.Button(actions, command=self.close)
        self.shutdown.pack(side="right")
        self.render()

    def t(self, key):
        return COPY[key][self.state.get("language") == "zh"]

    def close(self):
        if not self.busy:
            self.window.destroy()

    def confirm_rollback(self):
        if not self.busy and self.can_rollback() and messagebox.askyesno(
                self.t("rollback"), self.t("ask"), parent=self.window, default=messagebox.NO):
            self.invoke("rollback")

    def can_rollback(self):
        return self.state.get("profile") != "jig" and self.state.get("can_rollback", False)

    def invoke(self, action, **values):
        if self.busy or action not in {"check", "language", "rollback"}:
            return
        if action == "rollback" and not self.can_rollback():
            return
        self.busy, self.show_error = True, False
        self.render()

        def work():
            try:
                update = self.wizard.action({"action": action, **values})
            except Exception:
                update = None  # Raw errors can contain file paths or connection inputs.
            self.result.put(update)

        Thread(target=work).start()
        self.window.after(40, self.poll)

    def poll(self):
        try:
            update = self.result.get_nowait()
        except Empty:
            self.window.after(40, self.poll)
            return
        self.busy = False
        if update and update.get("state"):
            self.state = update["state"]
            self.show_error = not update["ok"]
        else:
            self.show_error = True
        self.render()

    def render(self):
        state = self.state
        self.window.title(self.t("title"))
        self.title.configure(text=self.t("title"))
        activation = (self.t("restored") if state.get("legacy_ready") else
                      f'{self.t("activation")} {self.t("completed" if state.get("active") else "inactive")}')
        connection = self.t("saved" if state.get("connection") in {"saved", "connected"} else "unconfirmed")
        storage = state.get("connection_storage") or []
        saved = []
        for row in storage:
            role = row.get("role")
            station = row.get("station_id")
            kind = row.get("state")
            if (role in {"primary", "companion"} and isinstance(station, str) and STATION_ID.fullmatch(station)
                    and kind in {"legacy", "encrypted", "missing", "unreadable", "mismatch"}):
                line = f"{self.t(role)} {station} · {self.t(kind)}"
                if line not in saved:
                    saved.append(line)
        connection_detail = "".join(f"\n{line}" for line in saved)
        self.status.configure(text=f'{self.t("station")} {state["station_id"]} · '
                                   f'{activation}\n'
                                   f'{self.t("connection")} · {connection}{connection_detail}')
        self.entries.heading("check", text=self.t("check"))
        self.entries.heading("state", text=self.t("state"))
        self.entries.delete(*self.entries.get_children())
        for entry in state.get("checks", []):
            code, level = entry.get("code"), entry.get("level")
            name = self.t(code if code in COPY else "other")
            detail = entry.get("detail")
            if isinstance(detail, str) and VERSION_TEXT.fullmatch(detail):
                name += f" · {detail}"
            level = level if level in {"green", "amber", "red"} else "red"
            self.entries.insert("", "end", values=(name, self.t(level)), tags=(level,))
        notice = self.t("working") if self.busy else ""
        if not self.busy:
            latest = state.get("last_result")
            if self.show_error:
                notice = self.t(latest if latest in COPY else "blocked")
            elif latest in {"checked", "audit_pending"}:
                notice = self.t(latest)
            if state.get("legacy_ready"):
                app = state.get("legacy_app_name")
                hint = self.t("manual").format(app=app) if app else self.t("unknown_app")
                notice = f'{notice} {hint}'.strip()
        self.notice.configure(text=notice)
        efs = any(row.get("state") in {"encrypted", "unreadable"} for row in storage)
        self.recovery.configure(text=self.t("recovery"))
        if efs:
            self.recovery.pack(side="left")
        else:
            self.recovery.pack_forget()
        self.check.configure(text=self.t("check"), state="disabled" if self.busy else "normal")
        self.rollback.configure(text=self.t("rollback"),
                                state="normal" if self.can_rollback() and not self.busy else "disabled")
        self.shutdown.configure(text=self.t("close"), state="disabled" if self.busy else "normal")


def run_maintenance(wizard):
    """Show the local approvals interface without opening a browser or app."""
    window = tk.Tk()
    Maintenance(window, wizard)
    window.mainloop()


def smoke(auto_close_ms=None):
    """Display the native view with an in-memory fixture and no real operations."""
    class Fixture:
        def __init__(self):
            self.values = {
                "profile": "imm10", "station_id": "SYNTHETIC-ONLY", "language": "ko",
                "active": True, "connection": "saved", "can_rollback": True, "legacy_app_name": "BarcodeManager.exe",
                "connection_storage": [{"role": "primary", "station_id": "SYNTHETIC-ONLY", "state": "encrypted"}],
                "checks": [{"code": "native_payload", "level": "green", "detail": "0.3.4"},
                           {"code": "device_scanner", "level": "green"}],
            }

        def state(self):
            return {"ok": True, "state": dict(self.values)}

        def action(self, request):
            if request["action"] == "language":
                self.values["language"] = request["language"]
            elif request["action"] == "rollback":
                self.values.update(active=False, can_rollback=False, legacy_ready=True, last_result="rolled_back")
            else:
                self.values["last_result"] = "checked"
            return self.state()

    window = tk.Tk()
    view = Maintenance(window, Fixture())
    if auto_close_ms is not None:
        window.after(auto_close_ms, view.close)
    window.mainloop()
