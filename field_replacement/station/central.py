"""Read the station's WJ defaults and expose an offline plan snapshot locally."""

from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
from threading import Event, Thread
from time import monotonic
from uuid import uuid4

from field_agent.config import load_connection
from field_agent.production_context import (
    CACHE_LIMIT, CONFIG_PATH, PLAN_INTERVAL, PLAN_METADATA, PLAN_STATUS_SOURCES,
    WJClient, normalize_part, read_cache, station_binding,
)
from field_agent.protocol import business_day

from .setup import MODULES, SetupError, setup_values, text_field


CACHE = "wj-station-context.json"
CONFIG_INTERVAL = 120


def _now():
    return datetime.now(timezone.utc)


def _metadata(value):
    return {key: text_field(value[key], 100) or None if isinstance(value.get(key), str) else None
            for key in PLAN_METADATA}


def empty_plan(reason="wj_unavailable"):
    return {"status": "unavailable", "production_process": None, "machine_number": None,
            "assembly_line": None, "parts": [], "business_date": None, "source": None,
            "reason": reason, **dict.fromkeys(PLAN_METADATA)}


def _profile(data, station_id, now):
    config = data["config"]
    name = text_field(config["display_name"], required=True)
    profile = {"display_name": name, **station_binding(config)}
    if config.get("preset") is not None:
        checked = setup_values({**config, "station_id": station_id}, set(MODULES))
        profile.update({key: checked[key] for key in ("preset", "modules", "language")})
    rows = data["catalog"]
    parts = rows["parts"]
    day = rows["business_date"]
    if day != business_day(now) or not isinstance(parts, list) or len(parts) > 200:
        raise SetupError("invalid_catalog")
    catalog = {"business_date": day, "parts": [
        {"part_no": normalize_part(row.get("part_no")), **_metadata(row)}
        for row in parts if isinstance(row, dict) and normalize_part(row.get("part_no"))
    ]}
    return profile, catalog


def registration_history(data, profile, catalog):
    """Keep a bounded record of received variant names for this injection station."""
    machine = profile.get("machine_number")
    if profile.get("preset") != "vision_weigh" or profile.get("production_process") != "injection" or machine is None:
        return []
    current_day = date.fromisoformat(catalog["business_date"])
    prior = data.get("config", {})
    previous = data.get("registration_history", [])
    if (not isinstance(prior, dict) or prior.get("machine_number") != machine
            or prior.get("production_process") != "injection" or not isinstance(previous, list)):
        previous = []
    oldest = (current_day - timedelta(days=48)).isoformat()
    latest = current_day.isoformat()
    rows = {row["part_no"].casefold(): {**row, "observed_on": latest}
            for row in catalog["parts"] if row.get("model_name")}
    for row in previous[:60]:
        if not isinstance(row, dict):
            continue
        part, day = normalize_part(row.get("part_no")), row.get("observed_on")
        if part and isinstance(day, str) and oldest <= day <= latest:
            rows.setdefault(part.casefold(), {"part_no": part, "observed_on": day, **_metadata(row)})
    return sorted(rows.values(), key=lambda row: row["observed_on"], reverse=True)[:60]


class CentralPoller:
    def __init__(self, root, *, now=_now, client_factory=WJClient):
        self.root = Path(root)
        self.path = self.root / CACHE
        self.now = now
        self.client_factory = client_factory
        self._stop = Event()
        self._thread = None
        self._last_config = None
        self.identity = self._identity()
        self._data = self._load()

    def _identity(self):
        try:
            return load_connection(self.root)
        except (OSError, TypeError, ValueError, KeyError):
            return None

    def _load(self):
        data = read_cache(self.path)
        if (self.identity is None or data.get("station_id") != self.identity.station_id
                or data.get("origin") != self.identity.server):
            return {}
        return data

    def _save(self, data):
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        if len(payload) > CACHE_LIMIT:
            return
        temporary = self.path.with_name(f".{self.path.name}.{uuid4().hex}.tmp")
        try:
            with temporary.open("xb") as stream:
                stream.write(payload)
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)

    def token_configured(self):
        return self.identity is not None

    def snapshot(self):
        data = self._data
        plan = data.get("wj_plan", empty_plan())
        if plan.get("status") in PLAN_STATUS_SOURCES:
            try:
                age = (self.now() - datetime.fromisoformat(data["plan_received_at"])).total_seconds()
            except (KeyError, ValueError, TypeError):
                age = PLAN_INTERVAL * 2 + 1
            if not 0 <= age <= PLAN_INTERVAL * 2 or plan.get("business_date") != business_day(self.now()):
                plan = {**plan, "status": "cached"}
        return data.get("station_id"), data.get("config", {}), plan

    def refresh(self, *, force_config=False):
        identity = self._identity()
        if identity != self.identity:
            self.identity = identity
            self._data = self._load()
            self._last_config = None
        if identity is None:
            self._data = {}
            return

        data = {**self._data, "station_id": identity.station_id, "origin": identity.server}
        client = self.client_factory(identity)
        now = self.now()
        mark = monotonic()
        if force_config or self._last_config is None or mark - self._last_config >= CONFIG_INTERVAL:
            response = client.get(CONFIG_PATH)
            self._last_config = mark
            if response is not None:
                try:
                    profile, catalog = _profile(response, identity.station_id, now)
                    data["registration_history"] = registration_history(data, profile, catalog)
                    data["config"], data["catalog"] = profile, catalog
                except (KeyError, AttributeError, TypeError, ValueError):
                    pass
        plan = client.current(now)
        if plan is not None:
            data["wj_plan"] = {**plan, "parts": list(plan["parts"])}
            data["plan_received_at"] = now.isoformat()
        elif data.get("wj_plan", {}).get("status") in (*PLAN_STATUS_SOURCES, "cached"):
            data["wj_plan"] = {**data["wj_plan"], "status": "cached"}
        try:
            self._save(data)
        except OSError:
            pass
        self._data = data

    def _run(self):
        while not self._stop.is_set():
            self.refresh()
            self._stop.wait(PLAN_INTERVAL)

    def start(self):
        self._thread = Thread(target=self._run, name="station-wj-sync", daemon=True)
        self._thread.start()

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(4)
