"""Build a local, image-free preview of the existing WJ v1 envelope."""

from decimal import Decimal
import math

from field_agent.protocol import CONTRACT, event_bytes, timestamp


def _decimal(value):
    if isinstance(value, (int, float)) and math.isfinite(value):
        return f"{Decimal(str(value)):.6f}"
    return None


def preview_event(result, source_key, *, mode="test", station_id=None):
    """A local contract sample. An authorized station ledger owns upload/sequences."""
    overall = result["overall"]
    outcomes = {"OK": ("ok", "vision_pass"), "NG": ("ng", "vision_defect"),
                "retake": ("info", "vision_retake"), "undetermined": ("error", "vision_uncertain")}
    status, reason = outcomes[overall]
    detail = {"model": result["model_id"], "part": result["part_id"], "slot": result["slot"],
              "decision": overall, "capture": result["capture"]["status"],
              "items": {key: {"decision": item["status"], "score": _decimal(item.get("score"))}
                        for key, item in result["items"].items()}}
    event = {"app": "vision_backcover", "type": "vision.cycle", "mode": mode,
             "result": status, "reason": reason, "occurred_at": timestamp(),
             "config_version": str(result["version"]), "ref": {"source_key": source_key}, "detail": detail}
    if station_id is not None:
        event["station_code"] = station_id
    event_bytes(event)
    return {"contract": CONTRACT, "event": event}
