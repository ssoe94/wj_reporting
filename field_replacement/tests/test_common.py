import hashlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from field_agent.config import load_connection, station_lock
from field_agent.protocol import timestamp
from field_pilot.diagnostics import write_json

from field_replacement.common import Runtime, owner_import, read_activation, read_settings, session
from field_replacement.maintenance import backup_barcode


class ReplacementTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.data = self.root / "new" / "data"
        self.data.mkdir(parents=True)
        self.legacy = self.root / "legacy"
        self.db = self.legacy / "data" / "barcodes.db"
        self.db.parent.mkdir(parents=True)
        with sqlite3.connect(self.db) as db:
            db.execute("CREATE TABLE barcodes (id INTEGER PRIMARY KEY)")
            db.execute("INSERT INTO barcodes VALUES (1)")
        self.config = self.legacy / "config.json"
        write_json(self.config, {"fixture": True})
        self.settings = dict(app="barcode", station_id="SIM-STATION", language="zh", legacy_root=str(self.legacy))
        write_json(self.data.parent / "replacement.json", self.settings)
        self.activation = dict(activation_id="a" * 32, **{k: v for k, v in self.settings.items() if k != "language"})

    def _activate(self):
        write_json(self.data.parent / "activation.json", self.activation)

    def test_backup_copies_and_validates_without_changing_legacy(self):
        before = [path.read_bytes() for path in (self.db, self.config)]
        backup = self.root / "backup"
        checks = []
        backup_barcode(self.data, backup, process_check=checks.append)
        self.assertEqual(checks, ["barcode", "barcode"])
        self.assertEqual([path.read_bytes() for path in (self.db, self.config)], before)
        self.assertEqual([path.read_bytes() for path in (backup / self.db.name, backup / self.config.name)], before)
        self.assertEqual(json.loads((backup / "sha256.json").read_text()),
                         {name: hashlib.sha256(raw).hexdigest()
                          for name, raw in zip((self.db.name, self.config.name), before)})

    def test_nonempty_legacy_wal_blocks_backup_before_writes(self):
        self.db.with_name(self.db.name + "-wal").write_bytes(b"test")
        backup = self.root / "backup"
        with self.assertRaises(ValueError):
            backup_barcode(self.data, backup, process_check=lambda _: None)
        self.assertFalse(backup.exists())

    def test_session_requires_authorized_activation_and_stopped_legacy(self):
        with self.assertRaises(FileNotFoundError):
            read_activation(self.data, read_settings(self.data))
        self._activate()
        with patch("field_replacement.common.check_legacy_stopped", side_effect=ValueError("legacy running")):
            with self.assertRaises(ValueError), session(self.data, "barcode"):
                self.fail("Session opened without exclusive legacy handoff")
        self.assertFalse((self.data / "field-events.sqlite3").exists())
        (self.data / "stop.request").touch()
        with self.assertRaises(ValueError):
            read_activation(self.data, read_settings(self.data))

    def test_station_match_and_lock_are_required_for_connection_import(self):
        source = self.root / "synthetic-owner.json"
        connection = {"station_id": "SIM-OTHER", "server": "https://example.invalid",
                      "token": "0" * 32 + "." + "A" * 43}
        write_json(source, connection)
        with self.assertRaises(ValueError):
            owner_import(self.data, source)
        connection["station_id"] = self.settings["station_id"]
        write_json(source, connection)
        with station_lock(self.data), self.assertRaises(ValueError):
            owner_import(self.data, source)
        owner_import(self.data, source)
        self.assertEqual(load_connection(self.data).station_id, self.settings["station_id"])

    def test_local_start_preparation_failure_prevents_background_workers(self):
        self._activate()
        with (patch("field_replacement.common.check_legacy_stopped"),
              patch.object(Runtime, "start") as start):
            def refuse(_runtime):
                raise RuntimeError("simulated local check failure")

            with self.assertRaises(RuntimeError), session(self.data, "barcode", initialize=refuse):
                self.fail("Session opened before local checks passed")
            start.assert_not_called()

    def test_runtime_emits_v1_events_and_only_observed_device_state(self):
        pilot = Runtime(self.data, self.settings, self.activation)
        try:
            self.assertEqual(pilot.heartbeat()["devices"], [])
            seen = timestamp()
            pilot.set_device("A", "connected", seen)
            pilot.set_device("A", "fault")
            self.assertEqual(pilot.heartbeat()["devices"],
                             [{"app": "barcode", "device": "A", "state": "fault", "last_input_at": seen}])
            self.assertEqual(pilot.emit({"type": "app.started", "result": "info", "reason": "app_started"}), 1)
            with pilot.ledger.read() as conn:
                payload = json.loads(conn.execute("SELECT payload FROM events").fetchone()[0])
            self.assertEqual((payload["app"], payload["mode"]), ("barcode", "unknown"))
            self.assertTrue(payload["agent_version"])
        finally:
            pilot.close()

    def test_network_wait_does_not_hold_business_event_append(self):
        source = self.root / "synthetic-owner.json"
        write_json(source, {"station_id": self.settings["station_id"], "server": "https://example.invalid",
                            "token": "0" * 32 + "." + "A" * 43})
        owner_import(self.data, source)
        entered = Event()
        release = Event()
        sent = Event()

        class Transport:
            def __init__(self, _url, _token):
                pass

            def post(self, route, data):
                item = json.loads(data)
                identity = {key: item[key] for key in ("contract", "station_id", "database_id")}
                if route == "heartbeat":
                    entered.set()
                    if not release.wait(5):
                        raise RuntimeError("Timed out synthetic heartbeat")
                    return dict(identity, heartbeat_id=item["heartbeat_id"], current=True, received_at=timestamp())
                sent.set()
                return dict(identity, batch_id=item["batch_id"], accepted=len(item["events"]), duplicates=0,
                            max_seq=item["events"][-1]["seq"])

        pilot = Runtime(self.data, self.settings, self.activation, transport_factory=Transport)
        try:
            pilot.start()
            self.assertTrue(entered.wait(2))
            self.assertEqual(pilot.emit({"type": "app.started", "result": "info", "reason": "app_started"}), 1)
            self.assertFalse(sent.is_set())
            release.set()
            self.assertTrue(sent.wait(2))
        finally:
            release.set()
            pilot.close()
