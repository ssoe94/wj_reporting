"""Small bilingual status window for the vision companion."""

from tkinter import font, ttk

from field_agent.config import LanguagePreferences


_TEXT = {
    "ko": {
        "title": "WJ 비전 동반 모니터", "process": "SLV 창 상태", "responsive": "응답 정상",
        "unresponsive": "응답 재확인 중", "hung": "응답 없음", "absent": "SLV 실행 중 아님",
        "unknown": "확인 불가", "ambiguous": "장비 소유 프로그램 확인 필요",
        "camera": "카메라 계산 결과", "last": "마지막 판정", "cpu": "CPU", "rss": "작업 메모리", "handles": "핸들",
        "private": "전용 메모리", "threads": "스레드", "reported": "신호 송신 기록", "recent_send": "마지막",
        "diagnostic": "NG 유형 · 구경 / 편차 / 미기록", "upload": "중앙 전송", "offline": "연결 미등록",
        "waiting": "연결 및 전송 대기", "acknowledged": "연결 확인", "fault": "전송 확인 필요",
        "pending": "대기", "retention": "원본 보관 검토", "files": "로그 / OK 이미지 / NG 이미지",
        "limited": "일부 검사", "pressure": "로컬 저장 공간 확인 필요",
        "restart": "SLV 재실행", "disabled": "꺼짐", "armed_after_hang": "문제 후 완전 종료 감시",
        "waiting_for_process_exit": "프로세스가 완전히 끝날 때까지 대기",
        "waiting_for_confirmed_absence": "장비 소유 프로세스 부재 확인 중", "launched": "승인된 SLV 재실행 요청",
        "blocked": "안전 조건 미충족", "identity_unconfirmed": "종료한 앱 신원 미확인", "attempt_used": "세션 한도 도달",
        "source_unavailable": "RecordData 읽기 확인 필요", "stalled": "촬영 후 응답 없음",
        "todays_ng": "오늘 NG 송신율", "processing": "처리 시간 p50 / p95 / 최대",
        "index_errors": "목록 500 오류", "last_processed": "마지막 처리",
    },
    "zh": {
        "title": "WJ 视觉伴随监控", "process": "SLV 窗口状态", "responsive": "响应正常",
        "unresponsive": "正在复查响应", "hung": "无响应", "absent": "SLV 未运行",
        "unknown": "无法确认", "ambiguous": "请确认设备占用程序",
        "camera": "相机运算记录", "last": "最近判定", "cpu": "CPU", "rss": "工作内存", "handles": "句柄",
        "private": "专用内存", "threads": "线程", "reported": "信号发送日志", "recent_send": "最近",
        "diagnostic": "NG 类型 · 孔径 / 孔偏 / 未记录", "upload": "上报状态", "offline": "未登记连接",
        "waiting": "等待连接上报", "acknowledged": "连接已确认", "fault": "请检查上报",
        "pending": "待传", "retention": "原始文件保留检查", "files": "日志 / OK 图片 / NG 图片",
        "limited": "部分扫描", "pressure": "请检查本地存储空间",
        "restart": "重新启动 SLV", "disabled": "关闭", "armed_after_hang": "监视异常退出",
        "waiting_for_process_exit": "等待进程完全退出",
        "waiting_for_confirmed_absence": "正在确认没有设备占用进程", "launched": "已请求启动获准的 SLV",
        "blocked": "安全条件未满足", "identity_unconfirmed": "无法确认已退出进程身份", "attempt_used": "已达本次运行次数上限",
        "source_unavailable": "请检查 RecordData 读取", "stalled": "拍照后无响应",
        "todays_ng": "今日 NG 信号率", "processing": "处理耗时 p50 / p95 / 最大",
        "index_errors": "列表 500 错误", "last_processed": "最近处理",
    },
}


def _value(value, *, mib=False, percent=False):
    if value is None:
        return "—"
    if mib:
        return f"{value / 1024**2:.1f} MiB"
    if percent:
        return f"{value:.2f}%"
    return f"{value:,}" if isinstance(value, int) else str(value)


class Window:
    def __init__(self, root, vision):
        self.root, self.vision = root, vision
        self.prefs = LanguagePreferences(vision.data)
        self.language = self.prefs.get() if self.prefs.persisted else vision.settings.language
        root.geometry("580x435")
        root.minsize(480, 390)
        root.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style(root)
        style.configure("Vision.Title.TLabel", font=("Microsoft YaHei UI", 16, "bold"))
        style.configure("Vision.Text.TLabel", font=("Microsoft YaHei UI", 10))
        padding = 18
        body = ttk.Frame(root, padding=padding)
        body.pack(fill="both", expand=True)
        top = ttk.Frame(body)
        top.pack(fill="x")
        self.top = top
        self.title_font = font.Font(root, family="Microsoft YaHei UI", size=16, weight="bold")
        self.title = ttk.Label(top, style="Vision.Title.TLabel")
        self.title.pack(side="left", fill="x", expand=True)
        self.language_buttons = []
        for code, name in (("ko", "한국어"), ("zh", "简体中文")):
            button = ttk.Button(top, text=name, width=8, command=lambda value=code: self.change(value))
            button.pack(side="right")
            self.language_buttons.append(button)
        top.bind("<Configure>", lambda event: self.update_title())
        self.rows = {}
        for field in ("process", "measure", "camera", "diagnostic", "last", "signals", "upload",
                      "retention", "restart", "pressure"):
            label = ttk.Label(body, style="Vision.Text.TLabel", padding=(0, 5), wraplength=500)
            label.pack(fill="x")
            self.rows[field] = label
        body.bind("<Configure>", lambda event: self.wrap_rows(event.width - 2 * padding - 4))
        self.render()

    def wrap_rows(self, width):
        length = max(32, width)
        for label in self.rows.values():
            if int(label.cget("wraplength")) != length:
                label.configure(wraplength=length)

    def change(self, language):
        self.prefs.set(language)
        self.language = language
        self.render(schedule=False)

    def update_title(self):
        primary = _TEXT[self.language]["title"]
        other = _TEXT["zh" if self.language == "ko" else "ko"]["title"].removeprefix("WJ ")
        combined = f"{primary} · {other}"
        available = self.top.winfo_width() - sum(button.winfo_reqwidth() for button in self.language_buttons)
        title = combined if self.title_font.measure(combined) + 12 <= available else primary
        self.root.title(title)
        self.title.configure(text=title)

    def render(self, *, schedule=True):
        if self.vision.stop.is_set():
            self.root.destroy()
            return
        lang, status = _TEXT[self.language], self.vision.report()
        proc, source, policy = (status[name] for name in ("process", "source", "retention"))
        counts = source.get("counts", {})
        signals, timeline = source.get("signals", {}), source.get("timeline", {})
        ok = sum(value for key, value in signals.items() if key.startswith("reported_ok_"))
        ng = sum(value for key, value in signals.items() if key.startswith("reported_ng_"))
        last_send = max((at for key, at in timeline.items() if key.startswith("reported_")), default=None)
        self.update_title()
        data = {
            "process": f"{lang['process']}   {lang[proc['state']]}",
            "measure": f"{lang['cpu']} {_value(proc.get('cpu_pct'), percent=True)} · "
                       f"{lang['rss']} {_value(proc.get('rss_bytes'), mib=True)} · "
                       f"{lang['private']} {_value(proc.get('private_bytes'), mib=True)} · "
                       f"{lang['handles']} {_value(proc.get('handles'))} · "
                       f"{lang['threads']} {_value(proc.get('threads'))}",
            "camera": f"{lang['camera']}   OK {_value(counts.get('ok', 0))}   NG {_value(counts.get('ng', 0))}",
            "diagnostic": f"{lang['diagnostic']}   " + " / ".join(
                _value(counts.get("ng_" + kind, 0)) for kind in ("diameter", "offset", "unreported")
            ),
            "last": f"{lang['last']}   {_value(source.get('last_result_at', None))}",
            "signals": f"{lang['reported']}   OK {_value(ok)}   NG {_value(ng)} · "
                       f"{lang['recent_send']} {_value(last_send)}",
            "upload": f"{lang['upload']}   {lang[status['network']]} · "
                      f"{lang['pending']} {_value(status['outbox'].get('pending_count'))}",
            "retention": f"{lang['retention']} ({lang['files']})   " + " / ".join(
                _value(policy.get(key)) for key in ("logs", "ok_images", "ng_images")
            ) + (" · " + lang["limited"] if policy.get("limited") else ""),
            "restart": f"{lang['restart']}   {lang[proc['restart']]}",
            "pressure": " · ".join(label for show, label in (
                (status["storage_pressure"] or policy.get("image_free_below_limit"), lang["pressure"]),
                (source.get("unavailable") or source.get("unreadable_files"), lang["source_unavailable"]),
            ) if show),
        }
        problem = proc["state"] == "hung"
        if self.vision.single_camera:
            summary = self.vision.public_status()
            daily = summary if summary["coverage"] == "ready" else {}
            stalled = summary["state"] == "stalled"
            if stalled:
                data["process"] = f"{lang['process']}   {lang['stalled']}"
            problem |= stalled
            data["camera"] = (f"{lang['todays_ng']}   {_value(daily.get('ng_rate_percent'), percent=True)}  "
                              f"({_value(daily.get('ng_signals'))} / {_value(daily.get('triggers'))})")
            data["diagnostic"] = f"{lang['processing']}   " + " / ".join(
                _value(daily.get(key)) for key in ("p50_ms", "p95_ms", "max_ms")
            ) + " ms"
            data["last"] = f"{lang['last_processed']}   {_value(source.get('last_processed_at'))}"
            data["signals"] = f"{lang['index_errors']}   {_value(daily.get('index_500_errors'))}"
        for name, value in data.items():
            self.rows[name].configure(text=value)
        self.rows["process"].configure(foreground="#a21525" if problem else "#202b36")
        self.rows["pressure"].configure(foreground="#a21525")
        if schedule:
            self.root.after(800, self.render)

    def close(self):
        self.vision.stop.set()
        self.root.destroy()
