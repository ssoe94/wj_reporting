"""Wizard state machine and WJ audit delivery, separate from production ledgers."""

from datetime import datetime, timezone
import hmac
import json
from pathlib import Path, PureWindowsPath
import re
from secrets import token_urlsafe
import sqlite3
from threading import RLock
from time import monotonic
from uuid import uuid4

from field_agent.config import Connection, LanguagePreferences, TOKEN
from field_agent.ledger import Ledger
from field_agent.production_context import WJClient
from field_agent.protocol import CONTRACT, STATION_ID, encode, timestamp
from field_agent.transport import DeliveryError, Transport, normalize_server_url
from field_agent.uploader import _heartbeat_offset, acknowledge, stage_batch

from . import VERSION
from .credentials import CredentialUnavailable, assert_idle, encryption_capability, inspect_saved, store_connection
from .transitions import LEGACY_NAMES, TransitionBlocked, inspect_active, inspect_transition, run_transition


APP = {"imm10": "barcode", "imm11": "weigh_label", "55": "barcode", "jig": "vision_backcover"}
ACTIONS = {
    "check": set(), "language": {"language"}, "connect": {"token"}, "connect_saved": set(),
    "prepare_activate": set(),
    "activate": {"confirm"}, "rollback": set(), "launch": set(),
}


def read_profile(path):
    with Path(path).open("rb") as stream:
        profile = json.loads(stream.read(16385).decode("utf-8-sig"))
    if (not isinstance(profile, dict) or profile.get("profile") not in APP
            or not isinstance(profile.get("station_id"), str) or not STATION_ID.fullmatch(profile["station_id"])
            or not isinstance(profile.get("transition"), dict)
            or profile.get("language", "ko") not in ("ko", "zh")
            or not isinstance(profile.get("credential_roots"), list)
            or not 1 <= len(profile["credential_roots"]) <= 3
            or not all(isinstance(root, str) and root for root in profile["credential_roots"])):
        raise ValueError("invalid_profile")
    if type(profile.get("maintenance_only", False)) is not bool:
        raise ValueError("invalid_profile")
    companions = profile.get("companion_connections", [])
    if (not isinstance(companions, list) or len(companions) > 2
            or not all(isinstance(entry, dict) and set(entry) == {"station_id", "root"}
                       and isinstance(entry["station_id"], str) and STATION_ID.fullmatch(entry["station_id"])
                       and entry["station_id"] != profile["station_id"]
                       and isinstance(entry["root"], str) and entry["root"]
                       for entry in companions)):
        raise ValueError("invalid_profile")
    profile["server"] = normalize_server_url(profile.get("server"))
    profile.pop("current_parts", None)
    return profile


class Wizard:
    def __init__(self, profile, state_dir, *, transport_factory=Transport, plan_client=WJClient,
                 inspect=inspect_transition, active=inspect_active, transition=run_transition,
                 credentials=store_connection, idle=assert_idle, read_saved=inspect_saved,
                 capability=encryption_capability, clock=monotonic, launch=None,
                 manual_launch=False):
        self.profile = profile
        legacy_path = profile["transition"].get("legacy_executable")
        legacy_name = PureWindowsPath(legacy_path).name if isinstance(legacy_path, str) else ""
        if profile["profile"] == "55" and not legacy_path:
            legacy_name = "BarcodeManager.exe"
        self.legacy_name = legacy_name if legacy_name.casefold() in LEGACY_NAMES.get(profile["profile"], ()) else None
        self.station = profile["station_id"]
        self.server = profile["server"]
        self.roots = profile["credential_roots"]
        self.audit = Ledger(Path(state_dir) / "setup-audit.sqlite3", self.station)
        self.language = LanguagePreferences(state_dir)
        if not self.language.persisted:
            self.language.language = profile.get("language", "ko")
        self.transport_factory, self.plan_client = transport_factory, plan_client
        self.inspect, self.inspect_active, self.transition = inspect, active, transition
        self.credentials, self.idle, self.read_saved = credentials, idle, read_saved
        self.can_encrypt = capability(self.roots)
        self.clock = clock
        self.launch = launch or self._open_program
        self.lock = RLock()
        self.checks = [{"code": "not_checked", "level": "red"}]
        self.connection = None
        self.reusing = False
        self.saved = self.read_saved(self.profile)
        self.connection_state = "saved" if self.saved.reusable is not None else "untested"
        self.challenge = None
        self.heartbeat_session = str(uuid4())
        self.heartbeat_seq = 0
        self.started_at = timestamp()
        self.last_result = None
        self.active = self._read_active()
        self.maintenance_only = self.profile.get("maintenance_only", False) or (
            self.profile["profile"] == "imm10" and self.active)
        self.manual_launch = manual_launch or self.maintenance_only

    def close(self):
        self.connection = None
        self.audit.close()

    def _read_active(self):
        try:
            return bool(self.inspect_active(self.profile))
        except (OSError, ValueError, TransitionBlocked):
            # Err toward offering rollback after an ambiguous manual transition.
            return True

    def state(self, *, ok=True):
        with self.lock:
            return {"ok": ok, "state": {
                "station_id": self.station, "server": self.server, "language": self.language.get(),
                "profile": self.profile["profile"], "checks": self.checks,
                "maintenance_only": self.maintenance_only, "can_reuse_connection": self.saved.reusable is not None,
                "connection_storage": self.saved.storage, "new_connection_encryption": self.can_encrypt,
                "legacy_ready": not self.active and self._last_action() == "setup_rollback_completed",
                "legacy_app_name": self.legacy_name,
                "connection": self.connection_state, "active": self.active, "blocked": self.blocked,
                "can_rollback": self._can_rollback(), "can_start": self._can_start(),
                "challenge": self.challenge[0] if self.challenge else None, "last_result": self.last_result,
            }}

    def _last_action(self):
        with self.audit.read() as database:
            recent = database.execute("SELECT payload FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        return json.loads(recent[0])["reason"] if recent else None

    def _can_rollback(self):
        return self.active or self._last_action() in {"setup_rollback_requested", "setup_rollback_failed"}

    def _can_start(self):
        if self.manual_launch:
            return None
        if self.active and self._last_action() == "setup_activate_completed":
            return "new"
        if (not self.active and self._last_action() == "setup_rollback_completed"
                and self.profile["transition"].get("legacy_executable")):
            return "legacy"
        return None

    def _open_program(self, role):
        from .transitions import check_launch
        from .windows_launch import open_local_app

        open_local_app(check_launch(self.profile, role))

    def _launch(self, role):
        try:
            self.launch(role)
        except (OSError, ValueError, RuntimeError, TransitionBlocked):
            return False
        return True

    @property
    def blocked(self):
        return any(check["level"] == "red" for check in self.checks)

    def _current_profile(self):
        code = self.profile["profile"]
        if code not in {"imm11", "55"} or self.connection is None:
            return self.profile
        plan = self.plan_client(self.connection).current(datetime.now(timezone.utc))
        if code == "imm11":
            valid = (plan and plan["status"] == "current" and plan["production_process"] == "injection"
                     and plan["machine_number"] == 11)
        else:
            valid = (plan and plan["status"] == "planned" and plan["production_process"] == "assembly"
                     and plan["assembly_line"] == "B")
        return {**self.profile, "current_parts": list(plan["parts"]) if valid else []}

    def _inspect(self, profile):
        try:
            self.active = self._read_active()
            checks = self.inspect(profile)
            self.checks = [self._public_check(row) for row in checks] or [{"code": "check_failed", "level": "red"}]
        except (OSError, ValueError, TransitionBlocked):
            self.checks = [{"code": "check_failed", "level": "red"}]

    @staticmethod
    def _public_check(row):
        code, level = row["code"], row["level"]
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", code) or level not in {"red", "amber", "green"}:
            raise ValueError("invalid_check")
        # Adapters give a bounded public description, never subprocess stdout/stderr.
        detail = row.get("detail")
        return {"code": code, "level": level, **({"detail": detail} if isinstance(detail, str) and len(detail) <= 240
                                                   and detail.isprintable() and not TOKEN.search(detail) else {})}

    def _heartbeat(self, transport):
        self.heartbeat_seq += 1
        payload = {
            "contract": CONTRACT, "station_id": self.station, "database_id": self.audit.database_id,
            "heartbeat_id": str(uuid4()), "session_id": self.heartbeat_session, "heartbeat_seq": self.heartbeat_seq,
            "started_at": self.started_at, "client_at": timestamp(), "agent_version": VERSION,
            "apps": [], "devices": [], "resources": {},
            "outbox": {"state": "ready", "coverage": "unknown"},
        }
        _heartbeat_offset(transport.post("heartbeat", encode(payload)), payload)

    def _refresh_saved(self):
        self.saved = self.read_saved(self.profile)
        if self.reusing and self.saved.reusable != self.connection:
            self.connection = None
            self.reusing = False
        if self.connection is None:
            self.connection_state = "saved" if self.saved.reusable is not None else "untested"

    def _connect(self, raw=None, *, saved=False):
        self._refresh_saved()
        self.connection = None
        self.reusing = False
        self.connection_state = "failed"
        if self.saved.conflict:
            return self._result("saved_connection_differ", False)
        if saved:
            candidate = self.saved.reusable
            if candidate is None:
                return self._result("existing_connection_required", False)
        else:
            if not isinstance(raw, str) or not TOKEN.fullmatch(raw.strip()):
                return self._result("token_invalid", False)
            candidate = Connection(self.server, self.station, raw.strip())
            saved = candidate == self.saved.reusable
            if not saved and self.can_encrypt == "unsupported":
                return self._result("new_encryption_required", False)
        transport = self.transport_factory(self.server, candidate.token)
        try:
            # A one-off heartbeat must not replace a running program's snapshot.
            self.idle(self.roots)
            self._heartbeat(transport)
        except DeliveryError:
            return self._result("connection_failed", False)
        except (OSError, ValueError):
            return self._result("app_running", False)
        self.connection = candidate
        self.reusing = saved
        self.connection_state = "connected"
        self._inspect(self._current_profile())
        return self._result("connected" if self._flush_audit() else "audit_pending")

    def _flush_audit(self):
        try:
            batch = stage_batch(self.audit)
            connection = self.connection or self.saved.audit
            if batch and not connection:
                return False
            if batch:
                transport = self.transport_factory(self.server, connection.token)
                ack = transport.post("ingest", batch.body)
                acknowledge(self.audit, batch, ack, datetime.now(timezone.utc))
                with self.audit.read() as database:
                    staged, acked = database.execute("SELECT staged_seq, acked_seq FROM upload_state").fetchone()
                    tail = database.execute("SELECT coalesce(max(seq),0) FROM events").fetchone()[0]
                return staged == acked == tail
        except (DeliveryError, OSError, sqlite3.Error):
            return False
        return True

    def _record(self, operation, outcome, change_id, reason=None):
        detail = {"change_id": change_id, "profile": self.profile["profile"]}
        if reason is not None and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", reason):
            detail["reason_code"] = reason
        with self.audit.transaction() as connection:
            self.audit.append(connection, {
                "app": APP[self.profile["profile"]], "type": "operator.action", "mode": "unknown",
                "result": {"requested": "info", "completed": "ok", "failed": "error"}[outcome],
                "occurred_at": timestamp(), "agent_version": VERSION, "app_version": VERSION,
                "reason": f"setup_{operation}_{outcome}", "detail": detail,
            })

    def _run(self, operation, profile):
        change_id = str(uuid4())
        self._record(operation, "requested", change_id)
        try:
            if operation == "activate":
                if self.reusing:
                    current = self.read_saved(self.profile)
                    if current.reusable != self.connection:
                        raise CredentialUnavailable("saved_connection_differ")
                else:
                    self.credentials(self.roots, self.connection)
                    self._refresh_saved()
            self.transition(profile, operation)
        except (CredentialUnavailable, TransitionBlocked) as exc:
            reason = exc.code if hasattr(exc, "code") else str(exc)
            self._record(operation, "failed", change_id, reason)
            self.active = self._read_active()
            self._flush_audit()
            return self._result(reason, False)
        except (OSError, ValueError, sqlite3.Error):
            self._record(operation, "failed", change_id, "action_failed")
            self.active = self._read_active()
            self._flush_audit()
            return self._result("action_failed", False)
        self.active = self._read_active()
        if self.active != (operation == "activate"):
            self._record(operation, "failed", change_id, "transition_state_mismatch")
            self._flush_audit()
            return self._result("transition_state_mismatch", False)
        self._record(operation, "completed", change_id)
        sent = self._flush_audit()
        role = self._can_start()
        if role == "legacy" and not self._launch(role):
            return self._result("app_open_failed", False)
        return self._result(("activated" if operation == "activate" else "rolled_back") if sent else "audit_pending")

    def _result(self, code, ok=True):
        self.last_result = code
        return self.state(ok=ok)

    def action(self, request):
        action = request.get("action")
        if not isinstance(action, str) or action not in ACTIONS or set(request) != ACTIONS[action] | {"action"}:
            return {"ok": False, "state": None}
        with self.lock:
            if action == "language":
                self.language.set(request["language"])
                return self.state()
            challenge = self.challenge
            self.challenge = None
            if action == "check":
                self._refresh_saved()
                self._inspect(self._current_profile())
                return self._result("checked" if self._flush_audit() else "audit_pending")
            if self.maintenance_only and action != "rollback":
                return self._result("maintenance_only", False)
            if action in {"connect", "connect_saved"}:
                if self.blocked:
                    return self._result("check_blocked", False)
                return self._connect(request.get("token"), saved=action == "connect_saved")
            if action in {"launch", "rollback"}:
                self.active = self._read_active()
                if action == "launch":
                    role = self._can_start()
                    opened = role is not None and self._launch(role)
                    return self._result("app_opened" if opened else "app_open_failed", opened)
                # Rollback stays reachable when connection or preflight fails.
                if not self._can_rollback():
                    return self._result("inactive", False)
                return self._run("rollback", self.profile)
            if self.connection_state != "connected" or self.connection is None:
                return self._result("connection_required", False)
            if action == "activate":
                confirm = request["confirm"]
                if (not challenge or not isinstance(confirm, str) or not confirm.isascii()
                        or not hmac.compare_digest(confirm, challenge[0]) or self.clock() > challenge[1]):
                    return self._result("confirmation_expired", False)
            profile = self._current_profile()
            if action == "activate" and profile.get("current_parts") != challenge[2]:
                return self._result("transition_state_mismatch", False)
            self._inspect(profile)
            if self.blocked:
                return self._result("check_blocked", False)
            if self.active:
                return self._result("active", False)
            if self._can_rollback():
                return self._result("rollback_review", False)
            if action == "prepare_activate":
                self.challenge = (token_urlsafe(24), self.clock() + 120, profile.get("current_parts"))
                return self._result("activate_ready")
            return self._run("activate", profile)
