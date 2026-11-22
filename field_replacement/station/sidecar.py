"""Optional native status window for a weigh-only production station."""

import argparse
import json
import os
from queue import Empty, Full, Queue
from threading import Event, Thread
from urllib.request import ProxyHandler, Request, build_opener

from field_agent.transport import _NoRedirect


BILINGUAL = {
    "title": ("계량 스테이션 · 称重工作站", "称重工作站 · 계량 스테이션"),
    "status": ("계량 작업창", "称重窗口"),
    "process": ("생산 공정", "生产工序"),
    "injection": ("사출", "注塑"),
    "assembly": ("조립", "组装"),
    "unmapped": ("호기 미연결", "未关联机台"),
    "no_line": ("라인 미연결", "未关联产线"),
    "no_process": ("공정 미연결", "未关联工序"),
    "plan": ("WJ 생산계획", "WJ 生产计划"),
    "cached": ("마지막 수신 계획", "上次收到的计划"),
    "empty": ("현재 계획 없음", "当前无计划"),
    "no_assembly_plan": ("당일 조립 계획 없음", "当天无组装计划"),
    "assembly_plan": ("조립 계획·가동 미확인", "组装计划·未确认开工"),
    "injection_source": ("MES 가동 기준", "基于 MES 运行数据"),
    "skipped": ("조회하지 않음", "未查询"),
    "unavailable": ("확인 불가", "无法确认"),
    "no_verified_current_run": ("현재 확인된 작업 없음", "当前无已确认作业"),
    "ambiguous_current_part": ("현재 품번 확인 필요", "当前料号待确认"),
    "mismatch": ("호기 확인 필요", "请核对机台"),
    "line_mismatch": ("조립 라인 확인 필요", "请核对组装产线"),
    "process_mismatch": ("공정 연결 확인 필요", "请核对工序关联"),
    "part_mismatch": ("계획과 다른 스캔 품번", "扫码料号与计划不符"),
    "running": ("실행 중", "运行中"),
    "waiting": ("대기", "等待"),
    "starting": ("시작 중", "正在启动"),
    "stopped": ("중지됨", "已停止"),
    "fault": ("장치 이상", "设备异常"),
    "exited": ("종료됨", "已退出"),
    "hung": ("응답 지연", "响应延迟"),
    "failed": ("실행 오류", "运行错误"),
}
WINDOW_WIDTH = 432
WINDOW_HEIGHT = 105
GAP = 8


def beside(rect, work, width, height):
    """Find an unobstructed position near an existing window on its monitor."""
    left, top, right, bottom = rect
    work_left, work_top, work_right, work_bottom = work
    aligned_x = max(work_left, min(left, work_right - width))
    aligned_y = max(work_top, min(top, work_bottom - height))
    for x, y in ((aligned_x, bottom + GAP), (right + GAP, aligned_y),
                 (left - GAP - width, aligned_y), (aligned_x, top - GAP - height)):
        if work_left <= x <= work_right - width and work_top <= y <= work_bottom - height:
            return x, y
    return None


def native_placement(pid):
    """Inspect Win32 window geometry without moving or manipulating the module."""
    if os.name != "nt" or type(pid) is not int or pid <= 0:
        return None
    import ctypes
    from ctypes import wintypes

    class MonitorInfo(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT),
                    ("work", wintypes.RECT), ("flags", wintypes.DWORD)]

    user32 = ctypes.windll.user32
    user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user32.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    user32.IsWindowVisible.argtypes = (wintypes.HWND,)
    user32.IsIconic.argtypes = (wintypes.HWND,)
    user32.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
    user32.MonitorFromWindow.restype = wintypes.HANDLE
    user32.GetMonitorInfoW.argtypes = (wintypes.HANDLE, ctypes.POINTER(MonitorInfo))
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = (callback_type, wintypes.LPARAM)
    windows = []

    @callback_type
    def collect(hwnd, _param):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        rect = wintypes.RECT()
        if (owner.value == pid and user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd)
                and user32.GetWindowRect(hwnd, ctypes.byref(rect))):
            width = rect.right - rect.left
            height = rect.bottom - rect.top
            if width > 0 and height > 0:
                windows.append((width * height, hwnd, (rect.left, rect.top, rect.right, rect.bottom)))
        return True

    user32.EnumWindows(collect, 0)
    if not windows:
        return None
    _, hwnd, rect = max(windows, key=lambda entry: entry[0])
    monitor = user32.MonitorFromWindow(hwnd, 2)
    info = MonitorInfo()
    info.size = ctypes.sizeof(MonitorInfo)
    if not monitor or not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return None
    work = info.work
    return beside(rect, (work.left, work.top, work.right, work.bottom), WINDOW_WIDTH + 16, WINDOW_HEIGHT + 48)


def show_at(window, position):
    window.deiconify()
    if position is None or os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
    user32.GetAncestor.restype = wintypes.HWND
    user32.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, wintypes.UINT)
    top = user32.GetAncestor(window.winfo_id(), 2)
    user32.SetWindowPos(top, None, *position, 0, 0, 0x0001 | 0x0004 | 0x0010)


def request(opener, origin, language=None):
    path = "/api/state"
    args = {}
    if language is not None:
        path = "/api/action"
        args = {
            "data": json.dumps({"action": "language", "language": language}).encode(),
            "headers": {"Origin": origin, "Content-Type": "application/json", "X-WJ-Station": "1"},
            "method": "POST",
        }
    call = Request(origin + path, **args)
    with opener.open(call, timeout=1.2) as response:
        result = response.read(256 * 1024 + 1)
    if len(result) > 256 * 1024:
        raise ValueError("Unexpected station response size")
    state = json.loads(result)
    if not isinstance(state, dict):
        raise ValueError("Invalid station response")
    return state


def offer(queue, value):
    try:
        queue.put_nowait(value)
    except Full:
        pass


def poll(origin, states, languages, stop):
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    while not stop.is_set():
        try:
            language = languages.get_nowait()
        except Empty:
            language = None
        try:
            if language in ("ko", "zh"):
                request(opener, origin, language)
            snapshot = request(opener, origin)
        except (OSError, ValueError):
            snapshot = None
        try:
            states.get_nowait()
        except Empty:
            pass
        offer(states, snapshot)
        stop.wait(1.0)


def binding(details):
    number = details.get("machine_number", details.get("injection_machine_number"))
    number = number if type(number) is int and 1 <= number <= 17 else None
    process = details.get("production_process", "injection" if number is not None else None)
    if process == "assembly":
        line = details.get("assembly_line")
        return process, line if line in ("A", "B", "C", "D") else None
    return (process, number) if process == "injection" else (None, None)


def window_state(snapshot, language, lost=False):
    config = snapshot.get("config", {})
    plan = snapshot.get("wj_plan", {})
    weigh = next((row for row in snapshot.get("modules", []) if row.get("id") == "weigh"), {})
    lang = 1 if language == "zh" else 0

    def caption(key):
        return BILINGUAL[key][lang]

    process, target = binding(config)
    if process == "injection":
        target_label = caption("unmapped") if target is None else f"{target}{'号机' if lang else '호기'}"
    elif process == "assembly":
        target_label = caption("no_line") if target is None else f"{target} {'线' if lang else '라인'}"
    else:
        target_label = caption("no_process")
    binding_label = f"{caption(process)} · {target_label}" if process else target_label
    status = weigh.get("state", "waiting")
    tone = "#22344d"
    if lost:
        status_label, tone = caption("unavailable"), "#9a5a00"
    elif status in ("failed", "fault", "exited", "hung"):
        status_label, tone = caption(status), "#8b2030"
    else:
        status_label = caption(status) if status in BILINGUAL else caption("waiting")

    plan_status = plan.get("status")
    parts = [part for part in plan.get("parts", []) if isinstance(part, str) and part]
    reason = plan.get("reason")
    if lost:
        summary = caption("unavailable")
    elif (plan_status in ("skipped", "disabled") or reason in ("station_unmapped", "not_requested", "not_configured")
          or (not snapshot.get("token_configured") and plan_status == "unavailable" and reason == "wj_unavailable")):
        summary = caption("skipped")
    elif reason in ("no_production_plan", "no_assembly_plan"):
        summary = caption("empty" if reason == "no_production_plan" else reason)
    elif plan_status not in ("cached", "current", "planned", "empty", "no_plan"):
        key = reason if reason in ("no_verified_current_run", "ambiguous_current_part") else "unavailable"
        summary = caption(key)
    elif not parts:
        summary = caption("empty")
    else:
        model = plan.get("model_name")
        part_models = {
            row["part_no"]: row["model_name"]
            for row in (plan.get("part_details") or [])
            if isinstance(row, dict) and isinstance(row.get("part_no"), str)
            and isinstance(row.get("model_name"), str) and row["model_name"].strip()
        }
        summary = " · ".join(
            f"{part} ({part_models[part]})" if not model and part in part_models else part
            for part in parts[:2]
        )
        if len(parts) > 2:
            summary += f" +{len(parts) - 2}"
        if isinstance(model, str) and model:
            summary = f"{model} · {summary}"
    if not lost:
        if plan_status == "cached":
            summary = f"{caption('cached')} · {summary}"
        elif plan_status == "planned":
            summary = f"{caption('assembly_plan')} · {summary}"
        elif plan_status == "current" and plan.get("source") == "injection_plan_mes_shots":
            summary = f"{caption('injection_source')} · {summary}"
    plan_process, plan_target = binding(plan)
    mismatch = None
    if process and plan_process and process != plan_process:
        mismatch = "process_mismatch"
    elif target is not None and plan_target is not None and target != plan_target:
        mismatch = "line_mismatch" if process == "assembly" else "mismatch"
    if mismatch and not lost:
        summary = f"{caption(mismatch)} · {summary}"
        tone = "#9a5a00"
    comparison = plan.get("comparison") or {}
    scanned = comparison.get("part_no")
    if (not lost and plan_status in ("current", "planned") and parts and
            comparison.get("status") == "mismatch" and isinstance(scanned, str) and scanned):
        scanned = (scanned[:24] + "…") if len(scanned) > 24 else scanned
        summary = f"{caption('part_mismatch')} {scanned} · {summary}"
        tone = "#9a5a00"
    return (caption("title"), f"{caption('status')} · {status_label}",
            f"{caption('process')} · {binding_label}", f"{caption('plan')} · {summary}", tone)


def run(port):
    import tkinter as tk

    root = tk.Tk()
    root.withdraw()
    root.configure(bg="white")
    root.resizable(False, False)
    root.geometry(f"{WINDOW_WIDTH}x{WINDOW_HEIGHT}")
    root.title(BILINGUAL["title"][0])
    header = tk.Frame(root, bg="white")
    header.pack(fill="x", padx=9, pady=(7, 4))
    status = tk.Label(header, bg="white", fg="#22344d", font=("Segoe UI", 10, "bold"), anchor="w")
    status.pack(side="left", fill="x", expand=True)
    machine = tk.Label(root, bg="white", fg="#22344d", font=("Segoe UI", 10), anchor="w")
    machine.pack(fill="x", padx=9)
    plan = tk.Label(root, bg="white", fg="#22344d", font=("Segoe UI", 9), anchor="w",
                    wraplength=WINDOW_WIDTH-18, justify="left")
    plan.pack(fill="x", padx=9, pady=(4, 0))
    languages = Queue(maxsize=2)
    states = Queue(maxsize=1)
    for key, name in reversed((("ko", "한국어"), ("zh", "中文"))):
        tk.Button(header, text=name, command=lambda value=key: offer(languages, value),
                  bg="#eff5fc", fg="#193b60", relief="flat", padx=5).pack(side="right", padx=(3, 0))

    stop = Event()
    thread = Thread(target=poll, args=(f"http://127.0.0.1:{port}", states, languages, stop), daemon=True)
    shown = False
    last = {}
    language = "ko"
    missed = 0

    def render():
        nonlocal last, shown, language, missed
        try:
            updated = states.get_nowait()
        except Empty:
            root.after(100, render)
            return
        if updated is not None:
            last, missed = updated, 0
        else:
            missed += 1
        config = last.get("config", {})
        selected = config.get("modules", [])
        if selected != ["weigh"]:
            if shown or selected:
                root.destroy()
                return
            root.after(100, render)
            return
        language = last.get("ui_language") or config.get("language", language)
        title, status_line, machine_line, plan_line, tone = window_state(last, language, missed > 0)
        root.title(title)
        status.configure(text=status_line, fg=tone)
        machine.configure(text=machine_line)
        plan.configure(text=plan_line)
        if not shown:
            weigh = next((row for row in last.get("modules", []) if row.get("id") == "weigh"), {})
            position = native_placement(weigh.get("pid"))
            show_at(root, position)
            if os.name == "nt" and position is None:
                root.iconify()
            shown = True
        root.after(100, render)

    thread.start()
    root.after(100, render)
    try:
        root.mainloop()
    finally:
        stop.set()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8767)
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("invalid loopback port")
    run(args.port)


if __name__ == "__main__":
    main()
