"""Check view preferences, unchanged judgement codes, and read-only filters."""

from unittest import TestCase

from field_replacement.barcode import app
from field_replacement.barcode.work_history import PAGE_SIZE, read_layout, save_layout, search_history
from field_replacement.barcode.work_view import LaneReading, live_reason
from field_replacement.tests import test_barcode as baseline


class BarcodeWorkViewTests(TestCase):
    def setUp(self):
        self.fixture = baseline.BarcodeReplacementTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_lanes_alert_until_next_ok_and_do_not_overwrite_prior_error_with_caution(self):
        lane_a, lane_b = LaneReading(), LaneReading()
        lane_a.scan("duplicate", baseline.LANE_A)
        self.assertEqual(("warning", "duplicate"), (lane_a.label, lane_a.reason))
        lane_a.connection()
        self.assertEqual(("warning", "connection"), (lane_a.label, lane_a.reason))
        lane_a.scan("wrong_scanner_B", baseline.LANE_B)
        lane_b.connection()
        self.assertEqual(("error", "wrong_scanner_B", baseline.LANE_B),
                         (lane_a.label, lane_a.reason, lane_a.barcode))
        self.assertEqual(("warning", "connection"), (lane_b.label, lane_b.reason))
        lane_a.scan("duplicate", baseline.LANE_A)
        lane_a.connection()
        self.assertEqual("wrong_scanner_B", lane_a.reason)
        lane_a.scan("ok", baseline.LANE_A)
        self.assertEqual(("ok", "ok", baseline.LANE_A), (lane_a.label, lane_a.reason, lane_a.barcode))
        self.assertEqual("warning", lane_b.label)

    def test_unregistered_display_does_not_change_the_persisted_judgment(self):
        case = ((baseline.LANE_A, "ok"), ("TEST", "invalid"),
                ("TST10000013SYNXYZ00DE", "unregistered"), ("TST10000013ABCXYZ00DE", "invalid"))
        for barcode, expected in case:
            with self.subTest(barcode=barcode):
                status = app.BARCODE_RULES.evaluate("A", barcode, "50/55").status
                self.assertEqual(expected, live_reason(status, barcode, app.BARCODE_RULES))
        self.assertEqual("invalid", self.fixture.record("A", case[2][0]))
        row, = search_history(self.fixture.db, outcome="error")[0]
        self.assertEqual("invalid", row[4])

    def test_view_default_and_legacy_preference_survive_new_instance(self):
        data = self.fixture.runtime.data
        self.assertEqual("work", read_layout(data))
        save_layout(data, "legacy")
        self.assertEqual("legacy", read_layout(data))
        save_layout(data, "work")
        self.assertEqual("work", read_layout(data))
        (data / "barcode-view.json").write_text("[]", encoding="utf-8")
        self.assertEqual("work", read_layout(data))
        with self.assertRaises(ValueError):
            save_layout(data, "unknown")

    def test_combined_history_filters_and_page_key_use_saved_status(self):
        conn = self.fixture.manager.conn
        with conn:
            conn.executemany(
                "INSERT INTO barcodes(time,scanner,barcode,status,product_size,product_group) VALUES (?,?,?,?,?,?)",
                (("2026-01-03 23:59:59", "A", f"FIND%{n}", "중복", "55", "50/55") for n in range(PAGE_SIZE + 2)),
            )
            conn.executemany(
                "INSERT INTO barcodes(time,scanner,barcode,status) VALUES (?,?,?,?)",
                (("2026-01-04 00:00:00", "A", "FIND%", "duplicate"),
                 ("2026-01-03 01:02:03", "B", "FIND%", "duplicate"),
                 ("2026-01-03 01:02:03", "A", "FIND_", "duplicate"),
                 ("2026-01-03 01:02:03", "A", "FIND%", "정상"),
                 ("2026-01-03 01:02:03", "A", "FIND%", "스캐너 불일치 B")),
            )
        filters = {"barcode": "find%", "start": "2026-01-03", "end": "2026-01-03",
                   "outcome": "duplicate", "lane": "A"}
        first, cursor = search_history(self.fixture.db, **filters)
        self.assertEqual(PAGE_SIZE, len(first))
        second, tail = search_history(self.fixture.db, **filters, before=cursor)
        self.assertEqual(2, len(second))
        self.assertIsNone(tail)
        self.assertTrue(all(row[0] > second[0][0] and row[4] == "중복" for row in first))
        errors, cursor = search_history(self.fixture.db, start="2026-01-03", end="2026-01-03", outcome="error",
                                        errors_only=True)
        self.assertIsNone(cursor)
        self.assertEqual(["wrong_scanner_B"], [app.normalize_status_code(row[4]) for row in errors])
        self.assertEqual(PAGE_SIZE + 8, conn.execute("SELECT count(*) FROM barcodes").fetchone()[0])

    def test_rejects_invalid_or_inverted_dates(self):
        for filters in ({"start": "20260103"}, {"end": "2026-02-30"},
                        {"start": "2026-01-04", "end": "2026-01-03"}, {"barcode": "X" * 257}):
            with self.subTest(filters=filters), self.assertRaises(ValueError):
                search_history(self.fixture.db, **filters)

    def test_history_reads_committed_rows_during_pending_scanner_write(self):
        conn = self.fixture.manager.conn
        with conn:
            conn.execute("INSERT INTO barcodes(time, scanner, barcode, status) VALUES(?,?,?,?)",
                         (baseline.MOMENT, "B", baseline.LANE_B, "duplicate"))
            rows, _ = search_history(self.fixture.db)
            self.assertEqual([baseline.LANE_A], [row[3] for row in rows])
        rows, _ = search_history(self.fixture.db)
        self.assertEqual([baseline.LANE_B, baseline.LANE_A], [row[3] for row in rows])
