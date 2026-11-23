"""Tail complete native log lines without exporting raw vendor text or images."""

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
import os
import re
import stat

from field_agent.protocol import SHANGHAI, timestamp
from field_pilot.vision_observer import _anchor, _files, _open_read

from .daily import DailyMetrics
from .settings import local_info
from . import VERSION


APP = "vision_backcover"
READ_BYTES = 16 * 1024
LINE_BYTES = 4096
_TIMED = re.compile(r"(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})\s+(\d{1,3})---(.*)")
_CAMERA = {"一": "1", "二": "2", "1": "1", "2": "2"}
_RESULT = re.compile(r"(?:执行\|)相机([一二12])运算结果为[：:](OK|NG)(?:[，,；; ](孔径不良|孔偏不良))?")
_CAMERA_SEND = re.compile(r"执行\|相机([一二12])发送(OK|NG)信号(?:[：:]\d{1,12}(?:\.\d{1,6})?)?")
_SEND_WITHOUT_CAMERA = re.compile(r"执行\|发送OK信号[,，]时间为[：:]\d{1,12}([.]\d{1,6})?[,，]线号为[：:]\d{1,3}")
_TRIGGER = re.compile(r"执行\|相机([一二12])接收到拍照信号[！!]?$")
_COMPLETE = re.compile(r"执行\|相机([一二12])(?:VPP)?运行完成")
_INDEX = re.compile(r'InvalidArgument=“[-0-9]+”的值对于“index”无效。')
_DEFECT = {"孔径不良": "diameter", "孔偏不良": "offset", None: "unreported"}
_LOG_ERRORS = {"line_status_fetch_failed", "invalid_argument_index"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS companion_record_state (
    id INTEGER PRIMARY KEY CHECK (id=1), data TEXT NOT NULL
)
"""


@dataclass(frozen=True)
class Observation:
    name: str
    at: str


def _decode(line):
    try:
        return line.decode("utf-8-sig").rstrip("\r")
    except UnicodeError:
        return line.decode("gb18030").rstrip("\r")


def _timed(line):
    try:
        timed = _TIMED.fullmatch(_decode(line))
    except UnicodeError:
        return "undecodable"
    if timed is None:
        return None
    day, time, millis, text = timed.groups()
    try:
        at = timestamp(datetime.fromisoformat(f"{day}T{time}.{millis.zfill(3)}").replace(tzinfo=SHANGHAI))
    except ValueError:
        return "invalid_time"
    return at, text


def parse(line):
    timed = _timed(line)
    if not isinstance(timed, tuple):
        return timed
    at, text = timed
    if text.partition("|")[-1] == "线路状态获取失败" or text == "线路状态获取失败":
        return Observation("line_status_fetch_failed", at)
    if _INDEX.fullmatch(text):
        return Observation("invalid_argument_index", at)
    if signal := _CAMERA_SEND.fullmatch(text):
        return Observation(f"reported_{signal[2].lower()}_camera_{_CAMERA[signal[1]]}", at)
    if _SEND_WITHOUT_CAMERA.fullmatch(text):
        return Observation("reported_ok_without_camera", at)
    if trigger := _TRIGGER.fullmatch(text):
        return Observation(f"trigger_camera_{_CAMERA[trigger[1]]}", at)
    if complete := _COMPLETE.fullmatch(text):
        return Observation(f"completed_camera_{_CAMERA[complete[1]]}", at)
    found = _RESULT.fullmatch(text)
    if not found:
        return None
    camera, result, defect = found.groups()
    if result == "OK" and defect is not None:
        return "contradictory_result"
    return at, _CAMERA[camera], result.lower(), _DEFECT[defect] if result == "NG" else None


def _end(handle, size):
    if not size:
        return 0, False
    handle.seek(size - 1)
    return size, handle.read(1) != b"\n"


def _scan(path, previous, from_start):
    link = local_info(path)
    if (previous is not None and previous["identity"] == [link.st_dev, link.st_ino]
            and previous["offset"] == link.st_size and previous.get("mtime_ns") == link.st_mtime_ns):
        return previous, [], False, 0, 0
    with _open_read(path) as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or (info.st_dev, info.st_ino) != (link.st_dev, link.st_ino):
            raise ValueError("A vision log changed during opening")
        identity = [info.st_dev, info.st_ino]
        size = info.st_size
        gap = False
        if previous is None:
            offset, dropping = (0, False) if from_start else _end(handle, size)
        elif (previous["identity"] == identity and previous["offset"] <= size
              and previous["anchor"] == _anchor(handle, previous["offset"])):
            offset, dropping = previous["offset"], previous["dropping"]
        else:
            offset, dropping = _end(handle, size)
            gap = True  # No replay from a replaced or rewritten file.
        handle.seek(offset)
        chunk = handle.read(min(READ_BYTES, size - offset))
        pieces = chunk.split(b"\n")
        rows = []
        discarded = 0
        for line in pieces[:-1]:
            begin, offset = offset, offset + len(line) + 1
            if dropping:
                dropping = False
            elif len(line) > LINE_BYTES:
                discarded += 1
            else:
                rows.append((begin, line))
        unfinished = len(pieces[-1])
        if unfinished and (dropping or unfinished >= LINE_BYTES):
            discarded += not dropping
            offset += unfinished
            dropping = True
        cursor = {"identity": identity, "offset": offset, "anchor": _anchor(handle, offset), "dropping": dropping,
                  "mtime_ns": info.st_mtime_ns}
        return cursor, rows, gap, max(0, size - offset), discarded


class Records:
    """One SQLite commit for parsed rows, aggregate counts and cursor advancement."""

    def __init__(self, ledger, root, *, clock=None, single_camera=False):
        self.ledger, self.root = ledger, root
        self.single_camera = single_camera
        self.source_key = sha256(os.fsencode(os.path.normcase(root))).hexdigest()
        self.clock = clock or (lambda: datetime.now(SHANGHAI))
        with ledger.transaction() as conn:
            conn.execute(SCHEMA)
            row = conn.execute("SELECT data FROM companion_record_state WHERE id=1").fetchone()
        self.state = json.loads(row[0]) if row else {"files": {}, "last_result_at": None, "counts": {}}

    def poll(self):
        paths, capped = _files(self.root)
        if capped:
            raise ValueError("Vision log directory exceeded the scan limit")
        initial = self.state.get("source_key") != self.source_key
        files = {} if initial else dict(self.state["files"])
        counts, quality = Counter(self.state["counts"]), Counter()
        timeline, signals = dict(self.state.get("timeline", {})), Counter(self.state.get("signals", {}))
        activity = Counter()
        observed, last = [], self.state["last_result_at"]
        backlog = unreadable = 0
        now = self.clock().astimezone(SHANGHAI)
        earliest = now.date() - timedelta(days=1)
        for path in paths:
            try:
                day = date.fromisoformat(f"{path.name[:4]}-{path.name[4:6]}-{path.name[6:8]}")
                current, lines, gap, remainder, discarded = _scan(
                    path, files.get(path.name), not initial and earliest <= day <= earliest + timedelta(days=1)
                )
            except (OSError, ValueError):
                unreadable += 1
                continue
            files[path.name] = current
            backlog += remainder
            if gap:
                quality["cursor_reset"] += 1
            if discarded:
                quality["oversized"] += discarded
            for offset, line in lines:
                parsed = parse(line)
                if isinstance(parsed, str):
                    quality[parsed] += 1
                elif isinstance(parsed, Observation):
                    name = parsed.name
                    timeline[name] = max(timeline.get(name, parsed.at), parsed.at)
                    if name in _LOG_ERRORS:
                        quality[name] += 1
                    else:
                        activity[name] += 1
                        if name.startswith("reported_"):
                            signals[name] += 1
                elif isinstance(parsed, tuple):
                    at, camera, result, defect = parsed
                    # Log path and bytes are only used as opaque digest input.
                    key = sha256(f"{self.source_key}:{path.name}:{current['identity']}:{offset}:".encode() + line)
                    detail = {"scope": "camera_calculation", "camera": camera}
                    if defect is not None:
                        detail["defect_type"] = defect
                        counts[f"ng_{defect}"] += 1
                    observed.append({
                        "app": APP, "type": "vision.cycle", "mode": "unknown", "result": result,
                        "reason": "slv_camera_result", "occurred_at": at, "agent_version": VERSION,
                        "ref": {"cycle_id": "SLV-" + key.hexdigest()}, "detail": detail,
                    })
                    counts[result] += 1
                    activity[f"calculation_{result}_camera_{camera}"] += 1
                    last = max(last or at, at)
        next_state = {"source_key": self.source_key, "files": dict(sorted(files.items(), reverse=True)[:32]),
                      "counts": dict(counts), "last_result_at": last, "timeline": timeline, "signals": dict(signals)}
        daily = {}
        if self.single_camera:
            totals = DailyMetrics(now.date(), self.state.get("daily"))
            totals.poll(paths, _scan, _timed)
            next_state["daily"] = totals.state
            daily = {"daily": totals.public(), "log_stalled": totals.stalled(now),
                     "last_processed_at": totals.state["last_processed_at"]}
        if next_state != self.state:
            with self.ledger.transaction() as conn:
                for event in observed:
                    self.ledger.append(conn, event)
                conn.execute("""INSERT INTO companion_record_state VALUES(1,?)
                              ON CONFLICT(id) DO UPDATE SET data=excluded.data""",
                             (json.dumps(next_state, separators=(",", ":")),))
            self.state = next_state
        return {"accepted": len(observed), "quality": dict(quality), "activity": dict(activity),
                "unreadable_files": unreadable, "backlog_bytes": backlog, "counts": self.state["counts"],
                "last_result_at": last, "timeline": timeline, "signals": dict(signals), **daily}
