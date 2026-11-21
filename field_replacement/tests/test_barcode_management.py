"""Exercise managed parts and the crash-safe catalogue/reader transitions."""

import sqlite3
import unittest
from unittest.mock import Mock, patch

from field_agent.protocol import timestamp
from field_replacement.barcode import app
from field_replacement.barcode.bridge import pending_count
from field_replacement.barcode.part_registry import RegistryError, catalog_rows
from field_replacement.tests import test_barcode as baseline


class PartRegistryAndSwapTests(unittest.TestCase):
    def setUp(self):
        self.fixture = baseline.BarcodeReplacementTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.config = app.CONFIG["barcode"]
        self.registry = app.PART_REGISTRY

    def test_add_edit_disable_history_and_restore_preserve_untouched_lane(self):
        part = "TST10000013"
        barcode = part + "SYNXYZ00DE"
        value = dict(part_no=part, model="55", scanner="B", enabled=True)
        self.assertFalse(self.registry.path.exists())
        self.assertEqual("invalid", app.BARCODE_RULES.evaluate("B", barcode).status)
        first = self.registry.apply(self.config, 0, "Configure test part", kind="add", values=value)
        app.apply_part_revision(*first)
        self.assertEqual("ok", app.BARCODE_RULES.evaluate("B", barcode).status)
        self.assertEqual("wrong_scanner_B", app.BARCODE_RULES.evaluate("A", barcode).status)
        self.assertEqual("ok", app.BARCODE_RULES.evaluate("A", baseline.LANE_A).status)
        next_value = dict(value, scanner="A", enabled=False)
        second = self.registry.apply(self.config, first[0], "Retire test part", kind="edit", values=next_value)
        app.apply_part_revision(*second)
        self.assertEqual("invalid", app.BARCODE_RULES.evaluate("A", barcode).status)
        saved_base, before, after = self.registry.snapshots(second[0])
        self.assertEqual(saved_base, self.config)
        self.assertTrue(before[part]["enabled"])
        self.assertFalse(after[part]["enabled"])
        self.assertEqual(("edit", part, "Retire test part"), self.registry.history()[0][2:])
        restored = self.registry.apply(self.config, second[0], "Restore reviewed settings", kind="restore",
                                       restore_revision=second[0])
        app.apply_part_revision(*restored)
        self.assertEqual("ok", app.BARCODE_RULES.evaluate("B", barcode).status)
        self.assertEqual(restored, self.registry.read())

    def test_catalogue_rejects_conflicts_bad_input_and_stale_revision(self):
        sample = dict(part_no="TST10000011", model="55", scanner="B", enabled=True)
        invalid = (
            ("part_duplicate", "add", "Add", sample),
            ("part_format", "edit", "Edit", dict(sample, part_no="TST-INVALID")),
            ("part_format", "edit", "Edit", dict(sample, part_no="BAD10000011")),
            ("part_reason", "edit", "", sample),
            ("part_reason", "edit", "Line 1\nLine 2", sample),
            ("part_model", "edit", "Edit", dict(sample, model="65")),
            ("part_lane", "edit", "Edit", dict(sample, scanner="W")),
        )
        for error, kind, reason, values in invalid:
            with self.subTest(error=error), self.assertRaisesRegex(RegistryError, error):
                self.registry.apply(self.config, 0, reason, kind=kind, values=values)
        first = self.registry.apply(self.config, 0, "Edit", kind="edit", values=sample)
        self.assertEqual(first, self.registry.read())
        with self.assertRaisesRegex(RegistryError, "part_stale"):
            self.registry.apply(self.config, 0, "Race", kind="edit", values=sample)

    def test_new_parts_do_not_rejudge_existing_history_after_restart(self):
        conn = self.fixture.manager.conn
        with conn:
            conn.execute("UPDATE barcodes SET status='wrong_product_group' WHERE id=1")
        value = dict(part_no="TST10000011", model="75", scanner="A", enabled=False)
        self.registry.apply(self.config, 0, "Retire old variant", kind="edit", values=value)
        app.initialize(self.fixture.runtime)
        manager = app.BarcodeManager("50/55")
        self.addCleanup(manager.conn.close)
        manager.load_stats_and_recent()
        self.assertEqual(("wrong_product_group", "55", "50/55"),
                         manager.conn.execute("SELECT status,product_size,product_group FROM barcodes").fetchone())
        self.assertEqual(("wrong_product_group", "55"), manager.scanner_records["A"][0][2:])
        result = app.BARCODE_RULES.evaluate("A", baseline.LANE_A)
        self.assertEqual("invalid", result.status)
        rows = catalog_rows(self.config, app.PART_OVERRIDES)
        self.assertTrue(any(row["scanner"] == "ANY" for row in rows))

    def test_confirmed_swap_releases_both_before_save_and_reopens_after_audit(self):
        mock = Mock()
        mock.closing = False
        mock.lang = "ko"
        mock.scanner_states = {"A": ("connected", "COM8"), "B": ("connected", "COM13")}
        mock.release_scanner_ports.return_value = True
        mock.manager = self.fixture.manager
        mock.scanner_binding_blocked = set()
        def assert_reopen_after_audit(lane, port):
            self.assertEqual({"A": "COM13", "B": "COM8"}[lane], port)
            self.assertEqual(pending_count(self.fixture.db), 1)
            self.assertTrue(mock.release_scanner_ports.called)
        mock.reconnect_scanner.side_effect = assert_reopen_after_audit
        with patch.object(app, "get_available_port_objects", return_value=[]), patch.object(app, "messagebox") as box:
            box.askyesno.return_value = True
            app.BarcodeApp.swap_scanners(mock)
        self.assertEqual(mock.reconnect_scanner.call_count, 2)
        app.initialize(self.fixture.runtime)
        reopened = app.BarcodeManager("50/55")
        self.addCleanup(reopened.conn.close)
        self.assertEqual(app.SCANNER_PORTS, {"A": "COM13", "B": "COM8"})
        self.assertEqual(pending_count(self.fixture.db), 1)
        self.assertTrue(baseline.BarcodeOutbox(reopened, self.fixture.runtime).transfer())
        event, = self.fixture.ledger_rows()
        self.assertEqual((event["type"], event["reason"]), ("operator.action", "barcode_lane_swapped"))
        self.assertEqual(event["detail"]["before"], {"A": "COM8", "B": "COM13"})
        self.assertEqual(event["detail"]["after"], {"A": "COM13", "B": "COM8"})

    def test_pending_swap_replays_once_after_audit_commit_failure(self):
        before = {"A": "COM8", "B": "COM13"}
        after = {"A": "COM13", "B": "COM8"}
        event = {"id": "f" * 32, "at": timestamp(), "before": before, "after": after}
        self.assertTrue(app.save_ports(after, lane_swap=event))
        with patch.object(app, "enqueue_event", side_effect=sqlite3.OperationalError("test")):
            with self.assertRaises(sqlite3.OperationalError):
                self.fixture.manager.flush_lane_swap()
        self.assertEqual(pending_count(self.fixture.db), 0)
        app.initialize(self.fixture.runtime)
        manager = app.BarcodeManager("50/55")
        self.addCleanup(manager.conn.close)
        self.assertEqual(pending_count(self.fixture.db), 1)
        self.assertFalse(manager.flush_lane_swap())
