"""Synthetic setup from a local browser API through the WJ wire contract."""

from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
from threading import Thread
from unittest import TestCase
from unittest.mock import patch
from tempfile import TemporaryDirectory

from field_agent.config import Connection, configure, load_connection
from field_agent.protocol import encode, timestamp
from field_agent.transport import DeliveryError
from field_replacement.setup_wizard import credentials
from field_replacement.setup_wizard.__main__ import LocalServer
from field_replacement.setup_wizard.service import Wizard, read_profile
from field_replacement.setup_wizard.transitions import TransitionBlocked


TOKEN = "b" * 32 + "." + "x" * 43
HOST = "https://example.invalid"


class Wire:
    def __init__(self):
        self.requests = []
        self.reject = None
        self.bad_ack = False

    def __call__(self, server, token):
        assert (server, token) == (HOST, TOKEN)
        return self

    def post(self, route, body):
        request = json.loads(body)
        self.requests.append((route, request))
        if self.reject == route:
            raise DeliveryError("network_error", True)
        identity = {key: request[key] for key in ("contract", "station_id", "database_id")}
        if self.bad_ack:
            identity["station_id"] = "another"
        if route == "heartbeat":
            return {**identity, "heartbeat_id": request["heartbeat_id"], "received_at": timestamp(), "current": True}
        return {**identity, "batch_id": request["batch_id"], "max_seq": request["events"][-1]["seq"],
                "accepted": len(request["events"]), "duplicates": 0}


class WizardTest(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.events = []
        self.tick = 0
        self.is_active = False
        self.block = True
        self.transport = Wire()
        self.profile = {"profile": "imm10", "station_id": "SYNTH-47", "server": HOST,
                        "credential_roots": [], "transition": {"legacy_executable": "synthetic"}}
        self.wizard = Wizard(
            self.profile, self.root, transport_factory=self.transport, inspect=self.inspect,
            active=lambda _profile: self.is_active, transition=self.transition, credentials=self.store,
            idle=lambda _roots: None, clock=lambda: self.tick,
            launch=self.events.append, plan_client=lambda _conn: self,
        )
        self.addCleanup(self.wizard.close)
        self.plan = None

    def inspect(self, profile):
        result = [{"code": "native_payload", "level": "red" if self.block else "green", "detail": "0.3.4"}]
        if "current_parts" in profile:
            result.append({"code": "current_plan", "level": "green" if profile["current_parts"] else "red"})
        return result

    def current(self, _now):
        return self.plan

    def store(self, paths, connection):
        self.assertEqual(connection, Connection(HOST, "SYNTH-47", TOKEN))
        self.events.append("securely_configured")

    def transition(self, _profile, action):
        self.events.append(action)
        self.is_active = action == "activate"

    def action(self, action, **values):
        return self.wizard.action({"action": action, **values})

    def connect(self):
        self.block = False
        self.action("check")
        return self.action("connect", token=TOKEN)

    def prepare(self):
        return self.action("prepare_activate")["state"]["challenge"]

    def test_full_workflow_and_audit(self):
        self.assertFalse(self.action("connect", token=TOKEN)["ok"])
        self.assertTrue(self.connect()["ok"])
        self.assertEqual([route for route, _body in self.transport.requests], ["heartbeat"])
        self.assertFalse(self.action("activate", confirm="missing")["ok"])
        ready = self.prepare()
        self.assertEqual(self.events, [])
        response = self.action("activate", confirm=ready)
        self.assertTrue(response["state"]["active"])
        self.assertEqual(response["state"]["can_start"], "new")
        self.assertFalse(self.action("activate", confirm=ready)["ok"])
        self.action("launch")
        self.assertFalse(self.action("rollback")["state"]["active"])
        self.assertEqual(self.events, ["securely_configured", "activate", "new", "rollback", "legacy"])
        audit = [event["reason"] for route, body in self.transport.requests if route == "ingest"
                 for event in body["events"]]
        self.assertEqual(audit, ["setup_activate_requested", "setup_activate_completed",
                                 "setup_rollback_requested", "setup_rollback_completed"])
        self.assertNotIn(TOKEN, json.dumps(self.wizard.state()))
        for path in self.root.glob("setup-audit.sqlite3*"):
            self.assertNotIn(TOKEN.encode("ascii"), path.read_bytes())

    def test_red_rechecked_before_transition_and_nonce_expires(self):
        self.connect()
        proof = self.prepare()
        self.tick = 121
        self.assertEqual(self.action("activate", confirm=proof)["state"]["last_result"], "confirmation_expired")
        proof = self.prepare()
        self.block = True
        self.assertEqual(self.action("activate", confirm=proof)["state"]["last_result"], "check_blocked")
        self.assertFalse(self.events)

    def test_bad_ack_and_wrong_station_block_activation(self):
        self.transport.bad_ack = True
        self.assertFalse(self.connect()["ok"])
        self.assertIsNone(self.prepare())
        self.assertEqual(self.events, [])

    def test_plan_change_invalidates_owner_review(self):
        self.profile["profile"] = "imm11"
        self.plan = {"status": "current", "production_process": "injection", "machine_number": 11,
                     "parts": ("TEST-A",)}
        self.connect()
        proof = self.prepare()
        self.plan["parts"] = ("TEST-B",)
        self.assertEqual(self.action("activate", confirm=proof)["state"]["last_result"], "transition_state_mismatch")
        self.plan["machine_number"] = 10
        self.assertIsNone(self.prepare())

    def test_rollback_without_network_retains_outbox(self):
        self.connect()
        proof = self.prepare()
        self.action("activate", confirm=proof)
        self.wizard.connection = None
        response = self.action("rollback")
        self.assertTrue(response["ok"])
        self.assertEqual(response["state"]["last_result"], "audit_pending")
        self.assertEqual(response["state"]["can_start"], "legacy")
        self.connect()
        self.assertEqual(self.transport.requests[-1][1]["events"][-1]["reason"], "setup_rollback_completed")

    def test_rollback_guard_fails_after_stop_stays_retryable(self):
        def stop_then_block(_profile, _operation):
            self.is_active = False
            raise TransitionBlocked("rollback_review")

        self.is_active = True
        self.wizard.transition = stop_then_block
        state = self.action("rollback")["state"]
        self.assertFalse(state["active"])
        self.assertFalse(state["legacy_ready"])
        self.assertTrue(state["can_rollback"])
        self.assertIsNone(state["can_start"])
        self.connect()
        self.assertEqual(self.action("prepare_activate")["state"]["last_result"], "rollback_review")
        self.wizard.transition = self.transition
        self.assertTrue(self.action("rollback")["ok"])

    def installed_wizard(self, *, capability="unsupported", active=False, mismatch=False):
        self.wizard.close()
        self.is_active = active
        shells = [self.root / name for name in ("shell", "native")]
        for index, root in enumerate(shells):
            body = self.root / (root.name + ".json")
            alternate = TOKEN[:-1] + "z" if mismatch and index == 1 else TOKEN
            body.write_bytes(encode({"server": HOST, "station_id": self.profile["station_id"], "token": alternate}))
            configure(root, body)
        self.profile["credential_roots"] = list(map(str, shells))
        saved = {
            path.relative_to(self.root): path.read_bytes()
            for root in shells
            for path in [root / "connection.json", *root.glob("token-*.txt")]
        }
        self.wizard = Wizard(
            self.profile, self.root / "new-state", transport_factory=self.transport, inspect=self.inspect,
            active=lambda _profile: self.is_active, transition=self.transition, credentials=self.store,
            idle=lambda _roots: None, clock=lambda: self.tick, capability=lambda _: capability,
            launch=self.events.append,
        )
        self.addCleanup(self.wizard.close)
        self.block = False
        return saved

    def test_legacy_saved_reuses_on_home_unchanged(self):
        files = self.installed_wizard()
        before = self.wizard.state()["state"]
        self.assertEqual(before["connection"], "saved")
        self.assertIs(before["can_reuse_connection"], True)
        self.assertEqual([row["state"] for row in before["connection_storage"]], ["legacy", "legacy"])
        self.assertNotIn(TOKEN, json.dumps(before))
        self.action("check")
        self.assertEqual(self.action("connect_saved")["state"]["connection"], "connected")
        self.assertTrue(self.action("activate", confirm=self.prepare())["state"]["active"])
        self.assertEqual(self.events, ["activate"])
        self.assertEqual([route for route, _body in self.transport.requests], ["heartbeat", "ingest"])
        self.assertEqual({path: (self.root / path).read_bytes() for path in files}, files)

    def test_contradictory_tokens_fail_closed_and_do_not_request_wj(self):
        self.installed_wizard(mismatch=True)
        self.action("check")
        response = self.action("connect_saved")
        self.assertEqual(response["state"]["last_result"], "saved_connection_differ")
        self.assertFalse(self.transport.requests)

    def test_home_blocks_new_credential_without_request(self):
        self.installed_wizard()
        self.action("check")
        response = self.action("connect", token=TOKEN[:-1] + "z")
        self.assertEqual(response["state"]["last_result"], "new_encryption_required")
        self.assertFalse(self.transport.requests)

    def test_reuse_is_rechecked_at_confirmation(self):
        self.installed_wizard()
        self.action("check")
        self.action("connect_saved")
        proof = self.prepare()
        original = self.root / "native.json"
        original.write_bytes(encode({"server": HOST, "station_id": self.profile["station_id"],
                                     "token": TOKEN[:-1] + "z"}))
        configure(self.root / "native", original)
        response = self.action("activate", confirm=proof)
        self.assertEqual(response["state"]["last_result"], "saved_connection_differ")
        self.assertFalse(self.events)

    def test_active_imm10_only_checks_and_rolls_back(self):
        self.profile["transition"]["legacy_executable"] = r"C:\fixture\original\BarcodeManager.exe"
        self.installed_wizard(active=True)
        self.assertTrue(self.wizard.state()["state"]["maintenance_only"])
        self.action("check")
        self.assertFalse(self.action("connect_saved")["ok"])
        self.assertFalse(self.action("prepare_activate")["ok"])
        self.assertFalse(self.action("launch")["ok"])
        state = self.action("rollback")["state"]
        self.assertFalse(state["active"])
        self.assertTrue(state["legacy_ready"])
        self.assertEqual(state["legacy_app_name"], "BarcodeManager.exe")
        self.assertTrue(self.action("check")["state"]["legacy_ready"])
        self.assertIsNone(state["can_start"])
        self.assertTrue(state["maintenance_only"])
        self.assertEqual(self.events, ["rollback"])
        self.assertEqual([route for route, _body in self.transport.requests], ["ingest"])

    def test_original_program_display_exposes_only_a_recognized_station_basename(self):
        for profile, filename, expected in [
            ("imm11", r"C:\fixture\original\Weight Label Station.exe", "Weight Label Station.exe"),
            ("imm11", r"C:\fixture\unrelated.exe", None),
            ("55", None, "BarcodeManager.exe"),
            ("jig", None, None),
        ]:
            with self.subTest(profile=profile, filename=filename):
                self.profile.update(profile=profile, transition={"legacy_executable": filename})
                wizard = Wizard(self.profile, self.root / profile, active=lambda _: False)
                try:
                    self.assertEqual(wizard.state()["state"]["legacy_app_name"], expected)
                finally:
                    wizard.close()

    def test_loopback_requires_capability_and_post_origin(self):
        with LocalServer(self.wizard) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                def call(method, path, **headers):
                    body = b'{"action":"language","language":"zh"}' if method == "POST" else None
                    with closing(HTTPConnection(server.host, timeout=2)) as conn:
                        conn.request(method, path, body, headers)
                        result = conn.getresponse()
                        return result.status, result.read(), result.getheader("Cache-Control")

                self.assertEqual(call("GET", "/")[0], 404)
                self.assertEqual(call("GET", "/api/state")[0], 404)
                status, html, caching = call("GET", server.entry)
                self.assertEqual((status, caching), (200, "no-store"))
                self.assertIn(server.nonce.encode(), html)
                headers = {"X-WJ-Wizard": server.nonce, "Content-Type": "application/json"}
                self.assertEqual(call("POST", "/api/action", **headers, Origin="https://other.invalid")[0], 403)
                self.assertEqual(call("POST", "/api/action", **headers, Origin=server.origin)[0], 200)
                self.assertEqual(self.wizard.state()["state"]["language"], "zh")
                self.assertEqual(call("GET", "/api/state", **headers, Host="other.invalid")[0], 403)
            finally:
                server.shutdown()
                thread.join()


class CredentialTest(TestCase):
    def test_os_encryption_failure_writes_no_token(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            connection = Connection(HOST, "SYNTH-47", TOKEN)
            with patch.object(credentials, "encrypt_empty", side_effect=credentials.CredentialUnavailable(
                    "encryption_unavailable")):
                with self.assertRaises(credentials.CredentialUnavailable):
                    credentials.store_connection([root], connection)
            self.assertFalse(list(root.glob("token-*")))
            self.assertFalse((root / "connection.json").exists())

    def test_unencrypted_handle_never_receives_credential(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            connection = Connection(HOST, "SYNTH-47", TOKEN)
            with patch.object(credentials, "encrypt_empty"), patch.object(credentials, "encrypted_handle",
                                                                          return_value=False) as handle:
                with self.assertRaises(credentials.CredentialUnavailable):
                    credentials.store_connection([root], connection)
            self.assertTrue(handle.called)
            self.assertFalse(list(root.glob("token-*")))

    def test_legacy_reader_and_multi_root_restore(self):
        with TemporaryDirectory() as directory:
            base = Path(directory).resolve()
            one, two = base / "shell", base / "native"
            one.mkdir()
            two.mkdir()
            connection = Connection(HOST, "SYNTH-47", TOKEN)
            replacement = Connection(HOST, "SYNTH-47", TOKEN[:-1] + "z")
            with patch.object(credentials, "encrypt_empty"), patch.object(credentials, "encrypted_handle",
                                                                          return_value=True):
                credentials.store_connection([one, two], connection)
                self.assertEqual(load_connection(one), connection)
                original = credentials._atomic_file

                def fail(path, body):
                    if path.parent == one and not (path.parent / json.loads(body)["token_file"]).read_bytes().endswith(b"x"):
                        raise OSError("synthetic write failure")
                    original(path, body)

                with patch.object(credentials, "_atomic_file", side_effect=fail):
                    with self.assertRaises(OSError):
                        credentials.store_connection([one, two], replacement)
                self.assertEqual([load_connection(root) for root in (one, two)], [connection, connection])

    def test_companion_token_is_classified_but_never_reused_for_primary(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            native, companion = root / "native", root / "companion"
            body = root / "source.json"
            body.write_bytes(encode({"server": HOST, "station_id": "TEST-VISION", "token": TOKEN}))
            configure(companion, body)
            profile = {"station_id": "TEST-WEIGH", "server": HOST, "credential_roots": [str(native)],
                       "companion_connections": [{"station_id": "TEST-VISION", "root": str(companion)}]}
            saved = credentials.inspect_saved(profile)
            self.assertIsNone(saved.reusable)
            self.assertIsNone(saved.audit)
            self.assertEqual([row["state"] for row in saved.storage], ["missing", "legacy"])
            self.assertNotIn(TOKEN, repr(saved))

    def test_provision_profile_cannot_supply_live_plan(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "profile.json"
            path.write_bytes(encode({"profile": "imm11", "station_id": "SYNTH-47", "server": HOST,
                                     "transition": {}, "credential_roots": [directory], "current_parts": ["SYNTH-A"]}))
            self.assertNotIn("current_parts", read_profile(path))
