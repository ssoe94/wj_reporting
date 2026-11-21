import csv
import json
from pathlib import Path
import sqlite3
import tempfile
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from field_agent.ledger import Ledger
from field_replacement.barcode import app
from field_replacement.barcode.bridge import BarcodeOutbox, pending_count
from field_replacement.barcode.scanner_service import (
    ScannerWorker, auto_assign_scanner_ports, conflicting_configured_lanes, port_identity,
)


MOMENT = "2026-01-02 09:30:01"
LANE_A = "TST10000011SYNXYZ00DE"
LANE_B = "TST10000012SYNXYZ007U"
ANY = "TST30000032SYNXYZ00DE"
RULES = {
    "prefixes": ["TST"], "site_vendor_codes": ["SYN"],
    "size_groups": {"50/55": ["55"], "70/75/86": ["75"]}, "allowed_sizes": ["55", "75"],
    "part_rules": [
        {"part_no": "TST10000011", "size": "55", "group": "50/55", "scanner": "A"},
        {"part_no": "TST10000012", "size": "55", "group": "50/55", "scanner": "B"},
        {"part_no": "TST30000032", "size": "75", "group": "70/75/86", "scanner": "ANY"},
    ],
}


class BarcodeReplacementTests(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        legacy = root / "legacy"
        data = root / "replacement"
        data.mkdir()
        (legacy / "data").mkdir(parents=True)
        self.db = legacy / "data" / "barcodes.db"
        with sqlite3.connect(self.db) as conn:
            conn.execute("""CREATE TABLE barcodes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                time TEXT, scanner TEXT, barcode TEXT, status TEXT, product_size TEXT, product_group TEXT
            )""")
            conn.execute("INSERT INTO barcodes VALUES(1,?,?,?,?,?,?)",
                         (MOMENT, "A", LANE_A, "ok", "55", "50/55"))
        self.config = legacy / "config.json"
        self.config.write_text(json.dumps({
            "ports": {"A": "COM8", "B": "COM13"}, "barcode": RULES,
            "production": {"default_group": "50/55"}, "monitor": {"enabled": True},
        }), encoding="utf-8")
        ledger = Ledger(data / "field-events.sqlite3", "SYNTH-IMM10")
        self.addCleanup(ledger.close)
        self.runtime = SimpleNamespace(data=data, mode="production", stop=Event(), log=Mock(),
                                       settings={"legacy_root": str(legacy), "language": "ko"},
                                       set_device=Mock(), last_work=Mock(), ledger=ledger, uploader=Mock())
        app.initialize(self.runtime)
        self.manager = app.BarcodeManager("50/55")
        self.addCleanup(self.manager.conn.close)

    def record(self, lane, barcode):
        return self.manager.add_barcode(lane, barcode, MOMENT)[1]

    def ledger_rows(self):
        with self.runtime.ledger.read() as conn:
            return [json.loads(row[0]) for row in conn.execute("SELECT payload FROM events ORDER BY seq")]

    def test_same_archive_duplicate_group_before_and_after_reset(self):
        self.assertEqual("duplicate", self.record("A", LANE_A))
        self.assertEqual("wrong_scanner_A", self.record("B", LANE_A))
        self.assertEqual("wrong_product_group", self.record("A", ANY))
        self.assertEqual("over21", self.record("A", LANE_B + "X"))
        self.assertEqual("invalid", self.record("A", "TEST"))
        self.manager.set_production_group("70/75/86")
        self.assertEqual("ok", self.record("B", ANY))
        self.assertEqual("duplicate", self.record("A", ANY))
        prior_database_id = self.manager.database_id
        self.manager.reset()
        self.assertNotEqual(prior_database_id, self.manager.database_id)
        self.assertEqual("ok", self.record("B", ANY))
        self.assertEqual([(1, "ok")], self.manager.conn.execute("SELECT id,status FROM barcodes").fetchall())
        self.assertEqual(9, pending_count(self.db))

    def test_business_row_and_pending_event_commit_or_rollback_together(self):
        with patch.object(app, "enqueue_event", side_effect=sqlite3.OperationalError("failure")):
            with self.assertRaises(sqlite3.OperationalError):
                self.record("B", LANE_B)
        self.assertEqual([(1,)], self.manager.conn.execute("SELECT id FROM barcodes").fetchall())
        self.assertEqual(0, pending_count(self.db))
        self.runtime.last_work.assert_not_called()
        self.assertEqual("ok", self.record("B", LANE_B))

    def test_interrupted_relay_replays_without_duplicate_append(self):
        self.assertEqual("ok", self.record("B", LANE_B))
        self.record("A", LANE_A * 20)
        bridge = BarcodeOutbox(self.manager, self.runtime)
        self.manager.conn.execute("""CREATE TRIGGER pause_relay BEFORE DELETE ON
            wj_replacement_scan_outbox BEGIN SELECT RAISE(ABORT, 'blocked'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            bridge.transfer()
        rows = self.ledger_rows()
        self.assertEqual(2, len(rows))
        self.assertEqual("scan_match", rows[0]["reason"])
        self.assertEqual("2026-01-02T09:30:01.000+08:00", rows[0]["occurred_at"])
        self.assertEqual("production", rows[0]["mode"])
        self.assertTrue(rows[1]["detail"]["source_value_omitted"])
        self.assertIsNone(rows[1]["barcode"])
        self.manager.conn.execute("DROP TRIGGER pause_relay")
        self.assertTrue(bridge.transfer())
        self.assertEqual(0, pending_count(self.db))
        self.assertEqual(rows, self.ledger_rows())

    def test_shared_config_and_exports_keep_legacy_values(self):
        self.assertTrue(app.save_ports({"A": "COM13", "B": "COM8"}, {"A": {}, "B": {}}))
        saved = json.loads(self.config.read_text())
        self.assertEqual({"enabled": True}, saved["monitor"])
        self.assertEqual("COM13", saved["ports"]["A"])
        self.record("A", LANE_A)
        with open(self.manager.export_csv("zh"), newline="", encoding="utf-8") as stream:
            rows = list(csv.reader(stream))
        self.assertEqual(["Time", "Scanner", "Barcode", "Size", "ProductGroup", "Status", "StatusText"], rows[0])
        self.assertEqual(["duplicate", "重复扫描"], rows[2][-2:])
        app.PREFERENCES.set("zh")
        app.initialize(self.runtime)
        self.assertEqual("zh", app.PREFERENCES.get())
        self.assertEqual(app.LANG["ko"].keys(), app.LANG["zh"].keys())

    def test_scanner_worker_reports_failed_open_then_real_framing_on_reconnect(self):
        opened = []
        scanned = []
        states = []
        frames = []
        received = Event()

        class FakeConnection:
            def readline(self):
                return ("#" + LANE_B + "\r\n").encode("ascii")

            def close(self):
                opened.append("closed")

        def factory(port, baud, **options):
            opened.append((port, baud, options.get("timeout")))
            if len(opened) == 1:
                raise PermissionError("fixture")
            return FakeConnection()

        def scan(lane, value):
            scanned.append((lane, value))
            worker.stop()
            received.set()

        worker = ScannerWorker("B", "COM8", scan, lambda *fields: states.append(fields), retry_seconds=0.1,
                               serial_factory=factory, frame_callback=lambda *args: frames.append(args))
        worker.start()
        try:
            self.assertTrue(received.wait(2))
        finally:
            worker.stop()
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual([("B", LANE_B)], scanned)
        self.assertIn("connected", [state[1] for state in states])
        retry, = [state for state in states if state[1] == "retrying"]
        self.assertEqual("port_access_denied", app.scanner_failure_reason(retry[3]))
        self.assertEqual("closed", opened[-1])
        self.assertEqual(1, len(frames))
        self.assertEqual(("B", "COM8"), frames[0][:2])
        self.assertEqual((len(LANE_B) + 3, False), frames[0][3:])

    def test_usb_location_change_keeps_known_com_or_unique_remaining_reader(self):
        def port(device, location):
            return SimpleNamespace(device=device, location=location, serial_number="", vid=0x26F1, pid=0xD001)

        known = {"A": port_identity(port("COM7", "1-1")), "B": port_identity(port("COM8", "1-2"))}
        configured = {"A": "COM7", "B": "COM8"}
        self.assertEqual(configured, auto_assign_scanner_ports(
            configured, known, [port("COM7", "1-3"), port("COM8", "1-2")]))
        self.assertEqual({"A": "COM9", "B": "COM8"}, auto_assign_scanner_ports(
            configured, known, [port("COM9", "1-3"), port("COM8", "1-2")]))
        self.assertEqual({"B": "COM8"}, auto_assign_scanner_ports(
            configured, known, [port("COM9", "1-3"), port("COM10", "1-4"), port("COM8", "1-2")]))
        self.assertEqual({}, auto_assign_scanner_ports(
            configured, known, [port("COM9", "1-3"), port("COM10", "1-4")]))

    def test_missing_unique_serial_is_not_replaced_by_matching_location(self):
        def port(device, location, serial_number):
            return SimpleNamespace(device=device, location=location, serial_number=serial_number,
                                   vid=0x26F1, pid=0xD001)

        identity = {"A": port_identity(port("COM7", "1-1", "SYNTH01")),
                    "B": port_identity(port("COM8", "1-2", "SYNTH02"))}
        configured = {"A": "COM7", "B": "COM8"}
        self.assertEqual({"B": "COM8"}, auto_assign_scanner_ports(
            configured, identity, [port("COM7", "1-1", "OTHER"), port("COM8", "1-2", "SYNTH02")]))
        self.assertEqual({"A": "COM12", "B": "COM8"}, auto_assign_scanner_ports(
            configured, identity, [port("COM12", "1-3", "SYNTH01"), port("COM8", "1-2", "SYNTH02")]))
        visible = [port("COM7", "1-3", "OTHER"), port("COM8", "1-2", "SYNTH01")]
        assigned = auto_assign_scanner_ports(configured, identity, visible)
        self.assertEqual({"A": "COM8"}, assigned)
        self.assertEqual({"A", "B"}, conflicting_configured_lanes(configured, identity, visible, assigned))

    def test_startup_group_prompt_closes_when_activation_is_revoked(self):
        window = Mock()
        callbacks = {}
        window.after.side_effect = lambda delay, callback: callbacks.update({delay: callback})

        def request_stop_during_dialog():
            self.runtime.stop.set()
            callbacks[100]()

        window.mainloop.side_effect = request_stop_during_dialog
        with (patch.object(app.tk, "Tk", return_value=window),
              patch.object(app.tk, "Label"), patch.object(app.tk, "Frame"),
              patch.object(app.tk, "Button")):
            self.assertIsNone(app.select_product_group_startup("zh"))
        window.destroy.assert_called_once_with()
