"""Read-only, bounded diagnostics from legacy barcode reconnect logs."""

import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path


_SHANGHAI = timezone(timedelta(hours=8))
_PREFIX = re.compile(rb"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})(?:,\d{1,6})? - ([A-Z]+) - ")
_LANE = re.compile(r"\bScanner ([AB])\b")
_COM = re.compile(r"\bCOM[1-9][0-9]{0,3}\b", re.I)
_EVENTS = tuple(
    (re.compile(pattern, re.I), kind, category)
    for pattern, kind, category in (
        (r"^Scanner [AB] connected on ", "barcode.scanner_opened", "device"),
        (r"^Scanner [AB] reconnected on ", "barcode.scanner_reopened", "device"),
        (r"^Scanner [AB] switching to ", "barcode.scanner_switching", "device"),
        (r"^Scanner [AB] reconnect pending on ", "barcode.scanner_retrying", "device"),
        (r"^Scanner [AB] did not release its COM handle in time", "barcode.scanner_release_timeout", "device"),
        (r"^Blocked duplicate scanner port assignment", "barcode.assignment_rejected", "program"),
        (r"^Scanner device monitor failed", "barcode.scanner_monitor_failed", "program"),
        (r"^Network monitor started on ", "barcode.local_monitor_started", "program"),
        (r"^Network monitor failed to start", "barcode.local_monitor_failed", "program"),
        (r"^데이터베이스 연결 실패", "barcode.database_connect_failed", "program"),
        (r"^데이터베이스 파일 삭제됨|^모든 데이터가 초기화되었습니다", "barcode.legacy_reset_observed", "program"),
    )
)
_CAUSES = tuple(
    (re.compile(pattern, re.I), cause)
    for pattern, cause in (
        (r"PermissionError\(13,|Access is denied|拒绝访问|WinError 5\b", "access_denied"),
        (r"FileNotFoundError\(2,|cannot find the file|找不到指定", "port_not_found"),
        (r"device is not connected|设备未连接|WinError 1167\b", "device_not_connected"),
        (r"信号灯超时时间已到|semaphore timeout period has expired|WinError 121\b", "device_timeout"),
        (r"did not release", "handle_release_timeout"),
    )
)
_READ_BYTES = 24 * 1024
_ANCHOR_BYTES = 64
_MAX_LINE = 4096
_MAX_ROWS = 32


def _stamp(moment=None):
    return (moment or datetime.now(_SHANGHAI)).isoformat(timespec="seconds")


def _record(kind, category, *, observed_at=None, lane=None, port=None, cause=None):
    return {
        "kind": kind,
        "category": category,
        "observed_at": observed_at or _stamp(),
        "lane": lane,
        "port": port,
        "cause": cause,
        "count": 1,
    }


def parse_line(line):
    """Expose only known tags and COM syntax, omitting arbitrary text and values."""
    if len(line) > _MAX_LINE:
        return None
    prefix = _PREFIX.match(line.removeprefix(b"\xef\xbb\xbf"))
    if not prefix:
        return None
    line = prefix.string
    try:
        moment = datetime.fromisoformat(prefix[1].decode("ascii")).replace(tzinfo=_SHANGHAI)
        payload = line[prefix.end():].decode("utf-8")
    except (UnicodeError, ValueError):
        return None
    for pattern, event, category in _EVENTS:
        if not pattern.search(payload):
            continue
        lane = _LANE.search(payload)
        # Limit to the declared port before any OS error/secondary configuration.
        port = _COM.search(payload.split(": ", 1)[0])
        cause = next((value for test, value in _CAUSES if test.search(payload)), None)
        return _record(event, category, observed_at=_stamp(moment), lane=lane[1] if lane else None,
                       port=port[0].upper() if port else None, cause=cause)
    return None


class BarcodeLogObserver:
    """Incrementally inspect one app.log. State and outputs belong to the pilot."""

    def __init__(self, path, state_path):
        self.path = Path(path)
        self.state_path = Path(state_path)
        if self.state_path.resolve() == self.path.resolve():
            raise ValueError("Observer state must be separate from the source log")
        self._failure = None

    def _load(self):
        try:
            with self.state_path.open("rb") as stream:
                raw = stream.read(4097)
            if len(raw) > 4096:
                return None
            state = json.loads(raw)
        except (OSError, ValueError, UnicodeError):
            return None
        if (
            not isinstance(state, dict)
            or state.get("version") != 1
            or type(state.get("offset")) is not int
            or state["offset"] < 0
            or not isinstance(state.get("file_id"), str)
            or not isinstance(state.get("anchor"), str)
            or type(state.get("skip_partial")) is not bool
        ):
            return None
        return state

    def _save(self, state):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        # Atomic publication without a reusable temporary filename.
        import tempfile

        path = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", prefix=".barcode-state-",
                                             dir=self.state_path.parent, delete=False) as stream:
                path = Path(stream.name)
                json.dump(state, stream, separators=(",", ":"))
            os.replace(path, self.state_path)
        finally:
            if path is not None:
                path.unlink(missing_ok=True)

    @staticmethod
    def _anchor(stream, offset):
        start = max(0, offset - _ANCHOR_BYTES)
        stream.seek(start)
        return hashlib.sha256(stream.read(offset - start)).hexdigest()

    def _failed(self, issue):
        if issue == self._failure:
            return []
        self._failure = issue
        return [_record("barcode.log_unavailable", "program", cause=issue)]

    def poll(self):
        state = self._load()
        notices = []
        try:
            with self.path.open("rb") as stream:
                info = os.fstat(stream.fileno())
                identity = f"{info.st_dev}:{info.st_ino}"
                changed = bool(state) and (
                    state["file_id"] != identity or info.st_size < state["offset"] or
                    self._anchor(stream, state["offset"]) != state["anchor"]
                )
                if not state or changed:
                    # Do not replay unbounded history when first observing or on rotation.
                    offset = max(0, info.st_size - _READ_BYTES)
                    skip_partial = offset > 0
                    if changed:
                        notices.append(_record("barcode.log_source_changed", "program", cause="rotated_or_rewritten"))
                else:
                    offset = state["offset"]
                    skip_partial = state["skip_partial"]
                stream.seek(offset)
                data = stream.read(min(_READ_BYTES, max(0, info.st_size - offset)))
                end = data.rfind(b"\n") + 1
                if end:
                    lines = data[:end].splitlines()
                    if skip_partial:
                        lines = lines[1:]
                    skip_partial = False
                else:
                    lines = []
                    if len(data) >= _READ_BYTES:
                        # A line longer than the read bound is skipped across polls.
                        end = len(data)
                        skip_partial = True
                cursor = offset + end
                cursor_state = {
                    "version": 1, "file_id": identity, "offset": cursor,
                    "anchor": self._anchor(stream, cursor), "skip_partial": skip_partial,
                }
        except FileNotFoundError:
            return self._failed("source_missing")
        except OSError:
            return self._failed("source_read_failed")
        if cursor_state != state:
            try:
                self._save(cursor_state)
            except OSError:
                return self._failed("cursor_write_failed")

        if self._failure:
            notices.append(_record("barcode.log_readable", "program"))
        self._failure = None
        grouped = {}
        omitted = 0
        for line in lines:
            row = parse_line(line)
            if not row:
                continue
            key = tuple(row[name] for name in ("kind", "lane", "port", "cause"))
            if key in grouped:
                grouped[key]["count"] += 1
                grouped[key]["observed_at"] = row["observed_at"]
            elif len(grouped) < _MAX_ROWS:
                grouped[key] = row
            else:
                omitted += 1
        if omitted:
            row = _record("barcode.log_diagnostics_capped", "program")
            row["count"] = omitted
            notices.append(row)
        return notices + list(grouped.values())
