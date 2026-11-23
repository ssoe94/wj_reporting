"""Read a bounded companion summary for the operator status strip."""

from datetime import datetime, timezone
import json
import math
from pathlib import Path

from field_agent.protocol import SHANGHAI


def read_vision_status(data, now=None):
    now = now or datetime.now(timezone.utc)
    try:
        with (Path(data) / "vision-summary.json").open("rb") as stream:
            raw = stream.read(4097)
        if len(raw) > 4096:
            return None
        value = json.loads(raw)
        if not isinstance(value, dict) or value.get("schema") != 1:
            return None
        age = (now - datetime.fromisoformat(value["written_at"])).total_seconds()
        if (not 0 <= age <= 30 or value["day"] != now.astimezone(SHANGHAI).date().isoformat()
                or value["state"] not in ("running", "stalled", "hung", "stopped", "unknown")
                or value["coverage"] not in ("ready", "syncing", "unavailable")):
            return None
        output = {key: value[key] for key in ("state", "coverage")}
        for key in ("triggers", "ng_signals", "processing_samples", "index_500_errors"):
            number = value[key]
            if type(number) is not int or not 0 <= number < 10**9:
                return None
            output[key] = number
        for key in ("p50_ms", "p95_ms", "max_ms"):
            number = value[key]
            if number is not None and (type(number) is not int or not 0 <= number < 10**8):
                return None
            output[key] = number
        rate = value["ng_rate_percent"]
        if rate is not None and (type(rate) not in (int, float) or not 0 <= rate < 10**9 or not math.isfinite(rate)):
            return None
        return {**output, "ng_rate_percent": rate}
    except (OSError, KeyError, TypeError, ValueError, RecursionError):
        return None
