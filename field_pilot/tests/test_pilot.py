from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from field_agent.config import LanguagePreferences, configure, load_connection, station_lock
from field_agent.protocol import timestamp
from field_pilot.__main__ import main
from field_pilot.diagnostics import sqlite_read_gate, write_json
from field_pilot.runtime import PATH_KEYS, Pilot
from field_pilot.ui import render


class PilotTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        home = Path(scratch.name)
        self.root = home / "pilot" / "data"
        self.root.mkdir(parents=True)
        self.legacy = home / "source"
        self.legacy.mkdir()
        self.db = self.legacy / "field.db"
        self.writer = sqlite3.connect(self.db)
        self.addCleanup(self.writer.close)
        self.writer.executescript(
            "CREATE TABLE barcodes (id INTEGER PRIMARY KEY,time TEXT,scanner TEXT,barcode TEXT,status TEXT,"
            "product_size TEXT,product_group TEXT);"
        )
        self.settings = {key: None for key in PATH_KEYS}
        self.settings.update(station_id="SYNTH-PILOT", language="zh", port=18774, barcode_db=str(self.db))
        write_json(self.root / "pilot.json", self.settings)

    def append(self, status, scanner="B"):
        self.writer.execute("INSERT INTO barcodes VALUES(NULL,?,?,?,?,?,?)",
                            ("2026-01-02 08:00:01", scanner, "SYNTH-CODE", status, "50", "SYNTH-G"))
        self.writer.commit()

    def test_tokenless_retains_only_post_boundary_rows_without_mutating_source(self):
        self.append("ok")
        pilot = Pilot(self.root)
        try:
            self.assertEqual(pilot.poll_once()["outbox"]["pending_count"], 0)
            self.append("duplicate")
            original = self.db.read_bytes()
            state = pilot.poll_once()
            self.assertEqual(state["heartbeat"], "offline_verification")
            self.assertEqual(state["outbox"]["pending_count"], 1)
            self.assertEqual(self.db.read_bytes(), original)
            with pilot.ledger.read() as conn:
                event = json.loads(conn.execute("SELECT payload FROM events").fetchone()[0])
            self.assertEqual((event["type"], event["result"], event["reason"], event["mode"]),
                             ("scan.recorded", "ng", "scan_duplicate", "unknown"))
        finally:
            pilot.close()
        restarted = Pilot(self.root)
        try:
            self.assertEqual(restarted.poll_once()["outbox"]["pending_count"], 1)
        finally:
            restarted.close()

    def test_configured_transport_uses_matched_protocol_ack(self):
        connection = self.legacy / "synthetic-connection.json"
        write_json(connection, {"station_id": "SYNTH-PILOT", "server": "https://example.invalid",
                                "token": "0" * 32 + "." + "A" * 43})
        configure(self.root, connection)
        used = []

        class FakeTransport:
            def __init__(self, _server, _token):
                pass

            def post(self, route, body):
                row = json.loads(body)
                used.append((route, row))
                ack = {k: row[k] for k in ("contract", "station_id", "database_id")}
                if route == "heartbeat":
                    return dict(ack, heartbeat_id=row["heartbeat_id"], current=True, received_at=timestamp())
                return dict(ack, batch_id=row["batch_id"], accepted=len(row["events"]), duplicates=0,
                            max_seq=row["events"][-1]["seq"])

        pilot = Pilot(self.root, network=True, transport_factory=FakeTransport)
        try:
            pilot.poll_once()
            self.append("wrong_scanner_A")
            state = pilot.poll_once()
            self.assertEqual(state["heartbeat"], "accepted")
            self.assertEqual(state["outbox"]["pending_count"], 0)
            self.assertEqual([r for r, _ in used], ["heartbeat", "ingest"])
            self.assertEqual(used[-1][1]["events"][0]["reason"], "scan_wrong_device")
            self.assertEqual(used[0][1]["devices"], [])
            self.assertNotIn("SYNTH-CODE", (self.root / "status.json").read_text())
            self.assertNotIn("A" * 43, "\n".join(p.read_text() for p in (self.root / "logs").glob("*.jsonl")))
        finally:
            pilot.close()

    def test_owner_import_after_offline_observation_is_station_scoped(self):
        connection = self.legacy / "synthetic-owner.json"
        token = "0" * 32 + "." + "A" * 43
        body = {"station_id": "SYNTH-OTHER", "server": "https://example.invalid", "token": token}
        args = ["owner-import", "--data-dir", str(self.root), "--connection", str(connection)]
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(main(["observe-once", "--data-dir", str(self.root)]), 0)
            write_json(connection, body)
            self.assertEqual(main(args), 1)
            self.assertFalse((self.root / "connection.json").exists())
            body["station_id"] = self.settings["station_id"]
            write_json(connection, body)
            with station_lock(self.root):
                self.assertEqual(main(args), 1)
            self.assertEqual(main(args), 0)
        self.assertEqual(load_connection(self.root).station_id, self.settings["station_id"])

    def test_wal_without_companions_is_not_opened(self):
        self.writer.execute("PRAGMA journal_mode=WAL")
        self.append("ok")
        self.writer.close()
        self.assertEqual(sqlite_read_gate(self.db), "wal_sidecars_missing")
        pilot = Pilot(self.root)
        try:
            self.assertEqual(pilot.poll_once()["apps"]["barcode"]["reason"], "wal_sidecars_missing")
            self.assertFalse(Path(str(self.db) + "-shm").exists())
        finally:
            pilot.close()

    def test_storage_pressure_pauses_legacy_insert(self):
        pilot = Pilot(self.root)
        try:
            pilot.poll_once()
            self.append("ok")
            with patch.object(pilot.resources, "snapshot", return_value={
                "disk_free_bytes": 1, "ledger_bytes": 0, "cpu_pct": None, "rss_bytes": None,
            }):
                state = pilot.poll_once()
                self.assertTrue(state["storage_paused"])
                self.assertEqual(state["outbox"]["pending_count"], 0)
        finally:
            pilot.close()

    def test_languages_are_on_disk_and_html_escapes_status(self):
        prefs = LanguagePreferences(self.root)
        prefs.set("zh")
        self.assertEqual(LanguagePreferences(self.root).get(), "zh")
        self.assertIn("注塑现场诊断", render({"station_id": "<station>"}, "zh", "test").decode())
        korean = render({"station_id": "<station>"}, "ko", "test").decode()
        self.assertIn("사출 현장 진단", korean)
        self.assertIn("&lt;station&gt;", korean)
        self.assertNotIn("<station>", korean)


if __name__ == "__main__":
    unittest.main()
