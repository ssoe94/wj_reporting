"""Token-scoped WJ production plan reads shared by station applications."""

from datetime import datetime
from http.client import HTTPException
import json
from pathlib import Path
import re
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

from .protocol import CONTRACT, business_day
from .transport import DeliveryError, _NoRedirect, _json_response, normalize_server_url


CONTEXT_PATH = "/api/field/v1/production-context/"
CONFIG_PATH = "/api/field/v1/station-config/"
CACHE_LIMIT = 256 * 1024
PLAN_INTERVAL = 30
PLAN_METADATA = ("model_name", "part_spec", "product_family_code", "product_family_name")
PART_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", re.ASCII)
PLAN_STATUS_SOURCES = {"current": "injection_plan_mes_shots", "planned": "assembly_line_plan"}


def normalize_part(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if PART_PATTERN.fullmatch(value) else None


def _metadata(value):
    return {key: value[key][:100] if isinstance(value.get(key), str) and value[key].isprintable() else None
            for key in PLAN_METADATA}


def station_binding(value):
    machine, line, process = (value.get(key) for key in ("injection_machine_number", "assembly_line", "production_process"))
    if "production_process" not in value and type(machine) is int:
        process = "injection"
    return {
        "production_process": process if process in ("injection", "assembly") else None,
        "machine_number": machine if process == "injection" and type(machine) is int and 1 <= machine <= 17 else None,
        "assembly_line": line if process == "assembly" and line in ("A", "B", "C", "D") else None,
    }


def read_cache(path):
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(CACHE_LIMIT + 1)
        value = json.loads(raw) if len(raw) <= CACHE_LIMIT else None
    except (OSError, ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


class LocalPlanSource:
    def __init__(self, path, station_id):
        self.path = Path(path)
        self.station_id = station_id

    def binding(self):
        """Display the last known assignment without granting plan authority."""
        data = read_cache(self.path)
        if data.get("station_id") != self.station_id:
            return {}
        config = data.get("config") or data.get("wj_plan")
        if not isinstance(config, dict):
            return {}
        return station_binding({**config, "injection_machine_number": config.get("machine_number")})

    def current(self, now):
        value = read_cache(self.path)
        plan = value.get("wj_plan")
        try:
            age = (now - datetime.fromisoformat(value["plan_received_at"])).total_seconds()
            if (value.get("station_id") == self.station_id and 0 <= age <= PLAN_INTERVAL * 2
                    and PLAN_STATUS_SOURCES.get(plan["status"]) == plan.get("source") and plan["status"] in PLAN_STATUS_SOURCES
                    and plan["business_date"] == business_day(now)
                    and isinstance(plan.get("parts"), list)
                    and all(normalize_part(part) for part in plan["parts"])):
                return plan
        except (TypeError, ValueError, KeyError):
            pass
        return None


class WJClient:
    def __init__(self, connection):
        self.origin = normalize_server_url(connection.server)
        self.station_id = connection.station_id
        self.authorization = "WJField " + connection.token
        self.opener = build_opener(ProxyHandler({}), _NoRedirect())

    def get(self, path):
        request = Request(self.origin + path, headers={
            "Accept": "application/json", "Authorization": self.authorization,
        }, method="GET")
        try:
            with self.opener.open(request, timeout=1.5) as response:
                data = _json_response(response)
        except (URLError, OSError, HTTPException, DeliveryError, ValueError):
            return None
        if data.get("station_id") != self.station_id or data.get("contract") != CONTRACT:
            return None
        return data

    def current(self, now):
        data = self.get(CONTEXT_PATH)
        if not data or data.get("business_date") != business_day(now):
            return None
        status = data.get("status")
        source = data.get("source")
        if status not in ("current", "planned", "unavailable"):
            return None
        parts = {}
        if status in PLAN_STATUS_SOURCES:
            raw = data.get("parts", [data.get("part_no")])
            if source != PLAN_STATUS_SOURCES[status] or not isinstance(raw, list) or not raw:
                return None
            for item in raw:
                metadata = item if isinstance(item, dict) else data
                code = normalize_part(item.get("part_no") if isinstance(item, dict) else item)
                if not code:
                    return None
                number = code.upper()
                row = {"part_no": number, **_metadata(metadata)}
                if number in parts and parts[number] != row:
                    return None
                parts[number] = row
        return {
            "status": status, "parts": tuple(sorted(parts)), "part_details": tuple(parts[code] for code in sorted(parts)),
            "source": source, "business_date": data["business_date"], **station_binding(data),
            "reason": data.get("reason") if isinstance(data.get("reason"), str) else None,
            **_metadata(data),
        }
