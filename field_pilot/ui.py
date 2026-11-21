"""A compact loopback status screen with a PC-scoped language choice."""

import html
from http.server import BaseHTTPRequestHandler, HTTPServer
from secrets import compare_digest, token_urlsafe
from threading import Thread
from urllib.parse import parse_qs

from .diagnostics import bounded_json

COPY = {
    "ko": {
        "title": "사출 현장 진단", "station": "현장 PC", "collectors": "원장 관찰", "weight": "저울·라벨",
        "processes": "실행 중인 프로그램", "ports": "감지된 COM 포트", "vision": "비전 기록",
        "event_count": "최근 Windows 이벤트 표본", "heartbeat": "서버 응답", "pending": "미전송",
        "free": "디스크 여유", "as_of": "갱신 시각", "source": "소스 상태", "last": "마지막 관측 작업",
        "storage": "저장량 한도에 도달했습니다. 새 원장 수집을 보류합니다.",
        "monitor": "기존 앱이 생산 장치를 제어합니다. 이 화면은 진단용입니다.",
        "local_only": "오프라인 자체 확인", "connection_not_configured": "중앙 연결 미설정",
        "connection_invalid": "연결 설정 확인 필요", "waiting": "응답 대기", "accepted": "응답 확인",
        "failed": "연결 오류", "unknown": "확인 전", "running": "읽기 가능", "fault": "읽기 점검 필요",
        "present": "파일 확인", "unavailable": "파일 확인 불가", "scale": "저울 연결 / 데이터 최신",
        "waiting_labels": "출력 대기", "uncertain_labels": "출력 불확실", "dispatching_labels": "전송 진행",
        "yes": "예", "no": "아니요", "age": "파일 갱신 경과(초)", "barcode": "A/B 바코드",
        "weigh_label": "중량·라벨 재리딩", "production_db": "기존 인쇄 원장 크기",
        "vision_sample": "이번 읽기의 카메라별 OK / NG 결과 줄", "last_log": "마지막 기록 시각",
    },
    "zh": {
        "title": "注塑现场诊断", "station": "现场电脑", "collectors": "台账采集", "weight": "称重与标签",
        "processes": "运行中的程序", "ports": "已检测到的 COM 端口", "vision": "视觉记录",
        "event_count": "近期 Windows 事件样本", "heartbeat": "服务器响应", "pending": "待发送",
        "free": "磁盘可用空间", "as_of": "更新时间", "source": "来源状态", "last": "最近观察到的作业",
        "storage": "已达到存储限额，暂停写入新的采集记录。",
        "monitor": "原程序继续控制生产设备，本页用于诊断。",
        "local_only": "离线自检", "connection_not_configured": "未配置中央连接",
        "connection_invalid": "请检查连接配置", "waiting": "等待响应", "accepted": "已确认响应",
        "failed": "连接错误", "unknown": "待确认", "running": "可读取", "fault": "请检查读取状态",
        "present": "已读取文件", "unavailable": "无法读取文件", "scale": "秤已连接 / 数据有效",
        "waiting_labels": "等待打印", "uncertain_labels": "打印结果未确认", "dispatching_labels": "发送中",
        "yes": "是", "no": "否", "age": "文件更新间隔（秒）", "barcode": "A/B 条码",
        "weigh_label": "称重标签复读", "production_db": "原打印台账大小",
        "vision_sample": "本次读取的各相机 OK / NG 记录行", "last_log": "最近记录时间",
    },
}


def render(state, lang, csrf):
    t = COPY[lang]

    def safe(value):
        return html.escape("—" if value is None else str(value), quote=True)

    def row(label, value):
        return "<tr><th scope='row'>" + safe(t[label]) + "</th><td>" + safe(value) + "</td></tr>"

    def quantity(value):
        return f"{value / (1024 * 1024):,.0f} MiB" if type(value) is int else None

    def flag(value):
        return t["yes"] if value is True else t["no"] if value is False else "—"

    weight = state.get("weight") or {}
    windows = state.get("windows") or {}
    processes = ", ".join(f"{p['name']} ({p['pid']})" for p in windows.get("processes", []) if "name" in p and "pid" in p)
    ports = ", ".join(str(p["port"]) for p in windows.get("ports", []) if "port" in p)
    resources = state.get("resources") or {}
    heartbeat = state.get("heartbeat", "unknown")
    heartbeat = t.get(heartbeat, t["local_only"] if heartbeat == "offline_verification" else t["unknown"])
    if state.get("heartbeat_error"):
        heartbeat += " · " + state["heartbeat_error"]
    table = "".join((
        row("station", state.get("station_id")), row("heartbeat", heartbeat),
        row("pending", (state.get("outbox") or {}).get("pending_count")),
        row("free", quantity(resources.get("disk_free_bytes"))), row("as_of", state.get("written_at")),
        row("processes", processes or None), row("ports", ports or None),
        row("event_count", len(windows["events"]) if "events" in windows else None),
    ))
    apps = state.get("apps") or {}
    collectors = "".join(
        "<h3>" + safe(t.get(app, app)) + "</h3><table>" +
        row("source", t.get(item.get("state", "unknown"), t["unknown"])) +
        row("last", item.get("last_work_at")) + "</table>"
        for app, item in apps.items()
    )
    weight_rows = ""
    if weight:
        scale = weight.get("scale", {})
        weight_rows = "<h2>" + t["weight"] + "</h2><table>" + row("source", t.get(weight.get("source"), t["unknown"]))
        weight_rows += row("age", weight.get("age_seconds")) + row("scale", flag(scale.get("connected")) + " / " + flag(scale.get("fresh")))
        for label in ("waiting_labels", "dispatching_labels", "uncertain_labels"):
            weight_rows += row(label, weight.get("queue", {}).get(label))
        weight_rows += row("production_db", quantity(weight.get("production_db_bytes"))) + "</table>"
    vision_rows = ""
    sample = state.get("vision") or {}
    if sample:
        results = " · ".join(
            f"{key}: {item.get('result_rows', {}).get('OK', 0)} / {item.get('result_rows', {}).get('NG', 0)}"
            for key, item in sample.get("camera", {}).items()
        )
        vision_rows = ("<h2>" + t["vision"] + "</h2><table>" +
                       row("last_log", sample.get("last_log_at_local")) +
                       row("vision_sample", results or None) + "</table>")
    warning = "<p class='warning'>" + t["storage"] + "</p>" if state.get("storage_paused") else ""
    return f"""<!doctype html><html lang="{lang}"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta http-equiv="refresh" content="15">
<title>{t['title']}</title><style>
body{{font:15px system-ui,sans-serif;max-width:900px;margin:20px auto;padding:0 14px;color:#172538;background:#eff3f7}}
h1{{font-size:24px}}h2{{font-size:17px}}h3{{font-size:15px;margin:10px 0 4px}}form{{float:right}}
table{{width:100%;background:white;border-collapse:collapse}}th,td{{padding:6px 10px;text-align:left;border-bottom:1px solid #dbe2eb}}
th{{width:34%;font-weight:600}}button{{font:inherit;margin-right:5px}}.warning{{color:#9b250d;font-weight:bold}}
</style><form action="/language" method="post">
<input type="hidden" name="csrf" value="{csrf}"><button name="language" value="ko">한국어</button>
<button name="language" value="zh">中文</button></form>
<h1>{t['title']}</h1><p>{t['monitor']}</p>{warning}<table>{table}</table>{collectors}{weight_rows}{vision_rows}</html>""".encode("utf-8")


def start_ui(root, preferences, port):
    allowed_host = "127.0.0.1:" + str(port)
    csrf = token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def _reply(self, status, body=b"", location=None):
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            if location:
                self.send_header("Location", location)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.headers.get("Host") != allowed_host or self.path != "/":
                self._reply(404)
                return
            try:
                state = bounded_json(root / "status.json", 131072)
            except (OSError, ValueError):
                state = {}
            self._reply(200, render(state, preferences.get(), csrf))

        def do_POST(self):
            try:
                if (self.headers.get("Host") != allowed_host or self.path != "/language"
                        or self.headers.get("Origin") not in (None, "http://" + allowed_host)
                        or self.headers.get("Content-Type") != "application/x-www-form-urlencoded"):
                    raise ValueError
                size = int(self.headers.get("Content-Length", "0"))
                if not 1 <= size <= 256:
                    raise ValueError
                data = parse_qs(self.rfile.read(size).decode("ascii"), max_num_fields=2, strict_parsing=True)
                if not compare_digest(data["csrf"][0], csrf):
                    raise ValueError
                preferences.set(data["language"][0])
            except (KeyError, ValueError, OSError):
                self._reply(400)
            else:
                self._reply(303, location="/")

        def setup(self):
            self.request.settimeout(3)
            super().setup()

    server = HTTPServer(("127.0.0.1", port), Handler)
    thread = Thread(target=server.serve_forever, daemon=True, name="pilot-loopback")
    thread.start()
    return server
