"""Read-only calendar-day telemetry from the single-camera vendor logs."""

from datetime import datetime, timedelta
import re


SUMMARY_FILE = "vision-summary.json"
STALL_WAIT = timedelta(seconds=10)
_BUCKET_MS = 10
_MAX_BUCKET = 1000  # 10 s quantiles. Overflow still contributes to the exact maximum.
_TRIGGER = re.compile(r"执行\|相机[一1]接收到拍照信号[！!]?")
_COMPLETED = re.compile(r"执行\|相机[一1]图像处理完成[，,]\s*时间[：:]\s*([0-9]{1,7})")
_NG_SEND = re.compile(r"执行\|相机[一1]发送NG信号[，,]\s*线号为[：:]\s*[0-9]{1,3}")
_INDEX_500 = re.compile(r'InvalidArgument=[“"]500[”"]的值对于[“"]index[”"]无效[。.]?')
_ABORT = re.compile(r"错误\|相机[一1]VPP运行异常|执行\|VPP加载成功[！!]?")


class DailyMetrics:
    """Advance at most one read chunk per log; only aggregates reach disk."""

    def __init__(self, day, previous):
        self.day = day.isoformat()
        self.state = {
            "day": self.day, "files": {}, "triggers": 0, "ng_signals": 0, "index_500_errors": 0,
            "histogram": {}, "max_ms": None, "pending_at": None, "last_log_at": None,
            "last_processed_at": None, "incomplete": False,
        }
        if previous and previous["day"] == self.day:
            self.state.update(previous, files=dict(previous["files"]), histogram=dict(previous["histogram"]))
        self.coverage = "unavailable"

    def _observe(self, at, body, is_error):
        state = self.state
        if not at.startswith(self.day):
            state["incomplete"] = True
            return
        if is_error:
            if _INDEX_500.fullmatch(body):
                state["index_500_errors"] += 1
            return
        state["last_log_at"] = max(state["last_log_at"] or at, at)
        if _TRIGGER.fullmatch(body):
            state["triggers"] += 1
            state["pending_at"] = max(state["pending_at"] or at, at)
        elif complete := _COMPLETED.fullmatch(body):
            duration = int(complete[1])
            bucket = str(min((duration + _BUCKET_MS - 1) // _BUCKET_MS, _MAX_BUCKET + 1))
            bins = state["histogram"]
            bins[bucket] = bins.get(bucket, 0) + 1
            state["max_ms"] = max(state["max_ms"] or 0, duration)
            state["last_processed_at"] = max(state["last_processed_at"] or at, at)
            self._clear_pending(at)
        elif _NG_SEND.fullmatch(body):
            state["ng_signals"] += 1
        elif _ABORT.fullmatch(body):
            self._clear_pending(at)

    def _clear_pending(self, at):
        if self.state["pending_at"] is not None and at >= self.state["pending_at"]:
            self.state["pending_at"] = None

    def poll(self, paths, scan, timed):
        prefix = self.day.replace("-", "") + "_"
        seen = set()
        readable, syncing, errors = set(), False, False
        for path in paths:
            name = path.name.casefold()
            if name not in (prefix + "recordlog.txt", prefix + "err.txt"):
                continue
            if name in seen:
                self.state["incomplete"] = True
                continue
            seen.add(name)
            try:
                current, lines, gap, remaining, discarded = scan(path, self.state["files"].get(name), True)
            except (OSError, ValueError):
                errors = True
                continue
            readable.add(name)
            self.state["files"][name] = current
            self.state["incomplete"] |= gap or bool(discarded)
            syncing |= bool(remaining)
            for _, line in lines:
                observed = timed(line)
                if isinstance(observed, tuple):
                    self._observe(*observed, is_error=name.endswith("_err.txt"))
                elif isinstance(observed, str):
                    self.state["incomplete"] = True
        if self.state["files"].keys() - seen:
            self.state["incomplete"] = True
        if not (errors or self.state["incomplete"]) and prefix + "recordlog.txt" in readable:
            self.coverage = "syncing" if syncing else "ready"

    def stalled(self, now):
        if self.coverage != "ready" or self.state["pending_at"] is None:
            return False
        latest = datetime.fromisoformat(max(self.state["pending_at"], self.state["last_log_at"]))
        return now - latest >= STALL_WAIT

    def public(self):
        state = self.state
        bins = sorted((int(key), count) for key, count in state["histogram"].items())
        samples = sum(count for _, count in bins)

        def percentile(percent):
            rank = (samples * percent + 99) // 100
            for bucket, count in bins:
                rank -= count
                if rank <= 0:
                    return bucket * _BUCKET_MS if bucket <= _MAX_BUCKET else None
            return None

        triggers, ng = state["triggers"], state["ng_signals"]
        return {
            "day": self.day, "coverage": self.coverage, "triggers": triggers, "ng_signals": ng,
            "ng_rate_percent": round(100 * ng / triggers, 2) if triggers and ng <= triggers else None,
            "processing_samples": samples, "p50_ms": percentile(50), "p95_ms": percentile(95),
            "max_ms": state["max_ms"], "index_500_errors": state["index_500_errors"],
        }
