"""Bounded, read-only observation of legacy Cognex RecordData text logs.

Result counts describe camera log records. Signal writes, trigger activity and
cleanup are distinct observations. This module does not infer a product result
or create WJField production events.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import BinaryIO

_FILE = re.compile(r"[0-9]{8}_(RecordLog|ERR)\.txt", re.IGNORECASE)
_TIMED = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})\s+(\d{1,3})---(.*)$")
_RESULT = re.compile(r"^相机([一二12])运算结果为[：:](OK|NG)$")
_SIGNAL = re.compile(r"^相机([一二12])发送(OK|NG)信号(?:[,，]|$)")
_TRIGGER = re.compile(r"^相机([一二12])接收到拍照信号[！!]?$")
_COMPLETE = re.compile(r"^相机([一二12])(?:VPP)?运行完成$")
_INDEX_ERROR = re.compile(r'^InvalidArgument=“[-0-9]+”的值对于“index”无效。$')
_LOCAL_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}")
_CAMERAS = {"一": "1", "二": "2", "1": "1", "2": "2"}
_MAX_SCAN_ENTRIES = 4096
_MAX_FILES = 8
_MAX_READ = 16 * 1024
_INITIAL_TAIL = _MAX_READ
_MAX_LINE = 4096
_ANCHOR = 64


def _is_reparse(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _files(root: Path) -> tuple[list[Path], bool]:
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or _is_reparse(info):
        raise NotADirectoryError
    paths = []
    limit_hit = False
    with os.scandir(root) as entries:
        for index, entry in enumerate(entries):
            if index >= _MAX_SCAN_ENTRIES:
                limit_hit = True
                break
            if _FILE.fullmatch(entry.name):
                paths.append(Path(entry.path))
    paths.sort(key=lambda path: path.name, reverse=True)
    return paths[:_MAX_FILES], limit_hit


def _open_read(path: Path) -> BinaryIO:
    """Share normal append and file rotation with the writer on Windows."""
    if os.name != "nt":
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path, flags)
    else:
        import ctypes
        import msvcrt
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateFileW
        create.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        create.restype = wintypes.HANDLE
        handle = create(str(path), 0x80000000, 0x00000007, None, 3, 0x00200000, None)
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except BaseException:
            close = kernel.CloseHandle
            close.argtypes = [wintypes.HANDLE]
            close.restype = wintypes.BOOL
            close(handle)
            raise
    try:
        return os.fdopen(fd, "rb", buffering=0)
    except BaseException:
        os.close(fd)
        raise


def _hit(summary: dict, key: str, timestamp: str | None) -> None:
    if timestamp and (summary.get(key) is None or timestamp > summary[key]):
        summary[key] = timestamp


def _observe_line(line: bytes, counts: Counter, cameras: dict, summary: dict) -> None:
    try:
        text = line.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = line.decode("gb18030")
        except UnicodeDecodeError:
            counts["undecodable_rows"] += 1
            return
    text = text.rstrip("\r")
    if not text:
        return
    counts["text_rows"] += 1
    timed = _TIMED.fullmatch(text)
    timestamp = None
    if timed:
        date, time, milliseconds, text = timed.groups()
        timestamp = f"{date}T{time}.{milliseconds.zfill(3)}"
        try:
            datetime.fromisoformat(timestamp)
        except ValueError:
            counts["record_timestamp_invalid"] += 1
            timestamp = None
        _hit(summary, "last_log_at_local", timestamp)
    category, separator, message = text.partition("|")
    if not separator:
        message = text
    if timestamp and _INDEX_ERROR.fullmatch(message):
        counts["invalid_argument_index_rows"] += 1
        _hit(summary, "last_index_error_at_local", timestamp)
    elif message == "线路状态获取失败":
        counts["line_status_fetch_failed"] += 1
        _hit(summary, "last_line_status_failure_at_local", timestamp)
    elif "删除图片成功" in message and category == "图像":
        counts["image_cleanup_rows"] += 1
    elif category in {"异常", "错误", "失败"}:
        counts["classified_error_rows"] += 1
    if not timestamp or category != "执行":
        return
    if message in {"VPP加载成功！", "VPP加载成功!"}:
        counts["vpp_loaded_rows"] += 1
        _hit(summary, "last_vpp_load_at_local", timestamp)

    def camera(which: str) -> dict:
        return cameras.setdefault(_CAMERAS[which], {
            "result_rows": {"OK": 0, "NG": 0}, "signal_rows": {"OK": 0, "NG": 0},
            "trigger_rows": 0, "completion_rows": 0, "last_result_at_local": None,
        })

    if found := _RESULT.fullmatch(message.strip()):
        item = camera(found[1])
        item["result_rows"][found[2]] += 1
        _hit(item, "last_result_at_local", timestamp)
        _hit(summary, "last_result_at_local", timestamp)
    elif found := _SIGNAL.match(message):
        camera(found[1])["signal_rows"][found[2]] += 1
    elif found := _TRIGGER.fullmatch(message):
        camera(found[1])["trigger_rows"] += 1
    elif found := _COMPLETE.fullmatch(message):
        camera(found[1])["completion_rows"] += 1


def _anchor(handle: BinaryIO, offset: int) -> str:
    handle.seek(max(0, offset - _ANCHOR))
    return hashlib.sha256(handle.read(min(offset, _ANCHOR))).hexdigest()


def _initial_offset(handle: BinaryIO, size: int) -> tuple[int, bool]:
    offset = max(0, size - _INITIAL_TAIL)
    if not offset:
        return 0, False
    handle.seek(offset - 1)
    return offset, handle.read(1) != b"\n"


def _read_file(path: Path, previous: dict, counts: Counter, cameras: dict, summary: dict):
    link_info = path.lstat()
    if not stat.S_ISREG(link_info.st_mode) or _is_reparse(link_info):
        raise OSError("not a regular local log")
    with _open_read(path) as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or _is_reparse(info):
            raise OSError("not a regular local log")
        identity = [info.st_dev, info.st_ino]
        old_offset = previous.get("offset")
        if not previous:
            reason = "initial_sample"
        elif previous.get("identity") != identity:
            reason = "file_replaced"
        elif type(old_offset) is not int or not 0 <= old_offset <= info.st_size:
            reason = "cursor_invalid_or_file_truncated"
        elif _anchor(handle, old_offset) != previous.get("anchor"):
            reason = "content_changed_at_cursor"
        else:
            reason = None
        if reason:
            offset, dropping = _initial_offset(handle, info.st_size)
        else:
            offset = old_offset
            dropping = previous.get("dropping") is True
        start = offset
        handle.seek(offset)
        data = handle.read(min(_MAX_READ, info.st_size - offset))
        pieces = data.split(b"\n")
        for line in pieces[:-1]:
            offset += len(line) + 1
            if dropping:
                dropping = False
            elif len(line) > _MAX_LINE:
                counts["oversized_rows"] += 1
            else:
                _observe_line(line, counts, cameras, summary)
        pending = pieces[-1]
        if pending and (dropping or len(pending) >= _MAX_LINE):
            if not dropping:
                counts["oversized_rows"] += 1
            offset += len(pending)
            dropping = True
        return (
            {"identity": identity, "offset": offset, "anchor": _anchor(handle, offset), "dropping": dropping},
            {"file": path.name, "read_bytes": len(data), "consumed_bytes": offset - start,
             "backlog_bytes": max(0, info.st_size - (start + len(data))),
             "pending_bytes": start + len(data) - offset, "reset_reason": reason},
        )


def observe(root: Path | str, state: dict | None = None) -> tuple[dict, dict]:
    """Return sanitized local observations and a serializable cursor snapshot.

    The caller persists the cursor only after safely recording the observation.
    Initial samples and reset reasons are explicit. The combined read limit for
    log data is 128 KiB per call, plus small cursor anchors.
    """
    root = Path(root)
    source_key = hashlib.sha256(os.fsencode(os.path.normcase(os.path.abspath(root)))).hexdigest()
    prior = state if (
        isinstance(state, dict) and state.get("version") == 1 and state.get("source_key") == source_key
    ) else {}
    previous = prior.get("files", {})
    if not isinstance(previous, dict):
        previous = {}
    next_state = {"version": 1, "source_key": source_key, "files": {}}
    timestamp_keys = (
        "last_result_at_local", "last_log_at_local", "last_line_status_failure_at_local",
        "last_index_error_at_local", "last_vpp_load_at_local",
    )
    summary = {
        "status": "ok", "scope": "local_camera_observation",
        "camera": {}, "counts": {},
        "files": [], "listing_limited": False, "backlog_bytes": 0,
    }
    for name in timestamp_keys:
        value = prior.get(name)
        summary[name] = value if isinstance(value, str) and _LOCAL_TIMESTAMP.fullmatch(value) else None
    if os.name == "nt" and (not root.is_absolute() or root.drive.startswith("\\\\")):
        summary["status"] = "source_not_local"
        return summary, next_state
    try:
        paths, summary["listing_limited"] = _files(root)
    except FileNotFoundError:
        summary["status"] = "source_missing"
        return summary, prior or next_state
    except OSError:
        summary["status"] = "source_unavailable"
        return summary, prior or next_state
    if not paths:
        summary["status"] = "no_record_files"
        return summary, prior or next_state
    counts: Counter = Counter()
    cameras: dict = summary["camera"]
    for path in reversed(paths):
        before = previous.get(path.name, {})
        if not isinstance(before, dict):
            before = {}
        try:
            cursor, sample = _read_file(path, before, counts, cameras, summary)
        except OSError:
            summary["status"] = "partial_read"
            sample = {"file": path.name, "status": "read_unavailable"}
            if before:
                next_state["files"][path.name] = before
        else:
            next_state["files"][path.name] = cursor
            summary["backlog_bytes"] += sample["backlog_bytes"]
        summary["files"].append(sample)
    summary["counts"] = dict(counts)
    for name in timestamp_keys:
        next_state[name] = summary[name]
    return summary, next_state
