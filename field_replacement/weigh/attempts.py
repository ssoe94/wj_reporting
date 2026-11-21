"""Keep scanner telemetry separate from the existing production decisions."""

import re

from field_agent.protocol import event_time, timestamp
from field_agent.weigh.no_read import NoReadMatch
from field_agent.weigh.reread import SCAN_RESULTS
from field_pilot.diagnostics import bounded_json


_FRAMING = frozenset(("delimiter", "idle_timeout", "disconnect"))
_PARSE_REASON = frozenset(("frame_too_long", "non_ascii", "invalid_control", "incomplete_disconnect"))


def apply_scanner_attempt_settings(data, scanner_config):
    """Optional diagnostics settings do not change approved cutover evidence."""
    route = data / "scanner-attempts.json"
    try:
        saved = bounded_json(route, 8192)
    except FileNotFoundError:
        saved = {}
    if set(saved) - {"no_read_patterns"}:
        raise ValueError("Unknown scanner attempt setting")
    settings = dict(scanner_config) | saved
    NoReadMatch(settings.get("no_read_patterns"))
    return settings


class ScannerAttempts:
    def __init__(self, log):
        self.log = log
        self.not_logged = 0

    def record(self, frame, attempt_id, result=None):
        """One local row per actual frame; retain no captured scanner payload."""
        kind, lane = frame["type"], frame["lane"]
        if kind not in {"scan", "frame_error", "no_read"} or lane not in {"A", "B", "W"}:
            return
        port = frame.get("port")
        if not isinstance(port, str) or not re.fullmatch(r"COM[1-9]\d{0,3}", port, re.ASCII):
            port = None
        framing = frame.get("framing")
        fields = {
            "attempt_id": attempt_id,
            "lane": lane, "port": port, "frame_kind": kind,
            "received_at": timestamp(event_time(frame["received_at"])),
            "byte_count": frame.get("frame_byte_count") if type(frame.get("frame_byte_count")) is int else None,
            "framing": framing if framing in _FRAMING else None,
        }
        if kind == "frame_error":
            reason = frame.get("reason")
            fields["parse_reason"] = reason if reason in _PARSE_REASON else "frame_error"
        if result:
            status = result.get("status")
            fields["judgment"] = status if status in SCAN_RESULTS or status == "commit_unconfirmed" else "unknown"
            delay = result.get("print_to_first_ok_ms")
            if status == "ok" and type(delay) is int and delay >= 0:
                fields["print_to_first_ok_ms"] = delay
                fields["latency_basis"] = "transport_submitted"
        try:
            saved = self.log.record("device", "scanner_attempt", **fields)
        except (OSError, ValueError):
            saved = False
        if not saved:
            self.not_logged += 1
