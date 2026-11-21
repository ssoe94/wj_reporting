"""No-Read discrimination and first-success timing use existing scanner outcomes."""

from datetime import timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest

from field_agent.protocol import timestamp
from field_agent.weigh.no_read import NoReadMatch
from field_agent.weigh.scanner_io import FrameDecoder, ScannerService
from field_pilot.diagnostics import Diagnostics

from field_replacement.weigh.attempts import ScannerAttempts, apply_scanner_attempt_settings
from field_replacement.weigh.tests import test_compact


class NoReadTests(unittest.TestCase):
    def test_no_read_requires_a_configured_literal_or_separator_prefix(self):
        self.assertFalse(NoReadMatch().matches("NOREAD"))
        match = NoReadMatch(["#NOREAD", "NO_READ:*"])
        self.assertTrue(match.matches("noread"))
        self.assertTrue(match.matches("NO_READ:TIMEOUT"))
        self.assertFalse(match.matches("NOREADX"))
        self.assertFalse(match.matches("TST10000001SYN6120001"))
        for invalid in (["*"], ["TST*"], ["NOREAD*ABC"], ["TST10000001SYN6120001"], ["x\n"], ["a" * 65]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                NoReadMatch(invalid)

    def test_local_file_can_set_or_clear_patterns_without_changing_scanner_binding(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = {"ports": {"A": "COM7"}, "no_read_patterns": ["NOREAD"]}
            self.assertEqual(apply_scanner_attempt_settings(root, source), source)
            path = root / "scanner-attempts.json"
            path.write_text('{"no_read_patterns":[]}')
            settings = apply_scanner_attempt_settings(root, source)
            self.assertEqual(settings, {"ports": {"A": "COM7"}, "no_read_patterns": []})
            self.assertEqual(source["no_read_patterns"], ["NOREAD"])
            path.write_text('{"ports":{"A":"COM8"}}')
            with self.assertRaises(ValueError):
                apply_scanner_attempt_settings(root, source)

    def test_diagnostic_cap_is_visible_and_does_not_raise(self):
        with TemporaryDirectory() as directory:
            log = Diagnostics(Path(directory))
            log.MAX_BYTES = 1
            audit = ScannerAttempts(log)
            audit.record({"type": "no_read", "lane": "B", "received_at": test_compact.NOW}, "attempt-1")
            self.assertEqual(audit.not_logged, 1)

    def test_decoder_no_read_frame_is_counted_without_a_verified_scan(self):
        service = ScannerService()
        decoder = FrameDecoder()
        pattern = NoReadMatch(["NO_READ:*"])
        self.assertEqual(service.drain_events(), [])
        frames = decoder.feed(b"NO_READ:1\r", now=1)
        service._observe_frames("A", "COM7", frames, pattern)
        frame, = service.drain_events()
        self.assertEqual(frame["type"], "no_read")
        self.assertNotIn("raw_hex", frame)
        self.assertNotIn("barcode", frame)
        current = service.snapshots()["A"]
        self.assertEqual((current["frames_received"], current["scan_count"], current["error_count"]), (1, 0, 0))
        self.assertFalse(current["verified_scan"])


class ScannerAttemptTests(unittest.TestCase):
    def setUp(self):
        fixture = test_compact.CompactRuntimeTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fx = fixture
        fixture.feed(0)
        fixture.feed(20)
        self.barcode = fixture.js()[0]["barcode"]
        self.assertEqual(fixture.app.dispatch_once(), "submitted")

    def _rows(self, *frames):
        stop = Event()
        queue = list(frames)

        class BufferedScanner:
            def start(self):
                pass

            def stop(self, timeout=2):
                return True

            def snapshots(self):
                return {}

            def drain_events(self, limit):
                if queue:
                    return [queue.pop(0)]
                stop.set()
                return []

        log = Diagnostics(self.fx.root / "logs")
        self.fx.app.scanner = BufferedScanner()
        self.fx.app.scanner_attempt = ScannerAttempts(log).record
        self.fx.app.run_scanner(stop)
        return [json.loads(line) for path in log.root.glob("*.jsonl") for line in path.read_text().splitlines()]

    def _frame(self, kind, *, received=None, lane="W", **evidence):
        return {"type": kind, "lane": lane, "port": "COM11", "received_at": received or timestamp(self.fx.now),
                "framing": "delimiter", "frame_byte_count": 21, **evidence}

    def test_received_frames_and_results_are_redacted_and_no_read_is_not_a_judgment(self):
        accepted_at = timestamp(self.fx.now + timedelta(milliseconds=1234))
        rows = self._rows(
            self._frame("no_read", barcode="NOREAD", raw_hex="PRIVATE_HEX"),
            self._frame("frame_error", lane="A", reason="non_ascii", raw_hex="PRIVATE_HEX"),
            self._frame("scan", lane="B", barcode="SYNTH_UNKNOWN", raw_hex="PRIVATE_HEX"),
            self._frame("scan", barcode=self.barcode, received=accepted_at),
            self._frame("scan", lane="A", barcode=self.barcode, received=accepted_at),
        )
        self.assertEqual([row["frame_kind"] for row in rows], ["no_read", "frame_error", "scan", "scan", "scan"])
        self.assertEqual([row.get("judgment") for row in rows], [None, "invalid", "unknown_barcode", "ok", "duplicate"])
        self.assertEqual(rows[1]["parse_reason"], "non_ascii")
        self.assertEqual(rows[3]["print_to_first_ok_ms"], 1234)
        self.assertEqual(rows[3]["latency_basis"], "transport_submitted")
        self.assertNotIn("print_to_first_ok_ms", rows[4])
        self.assertEqual(len({row["attempt_id"] for row in rows}), 5)
        serialized = json.dumps(rows)
        for value in (self.barcode, "NOREAD", "PRIVATE_HEX", "SYNTH_UNKNOWN"):
            self.assertNotIn(value, serialized)
        with self.fx.ledger.read() as ledger:
            self.assertEqual(ledger.execute("SELECT count(*) FROM weigh_scans").fetchone()[0], 4)
            self.assertEqual(ledger.execute("SELECT count(*) FROM weigh_confirmations").fetchone()[0], 1)

    def test_clock_reversal_preserves_first_success_without_invented_delay(self):
        received_at = timestamp(self.fx.now - timedelta(milliseconds=10))
        row, = self._rows(self._frame("scan", barcode=self.barcode, received=received_at))
        self.assertEqual(row["judgment"], "ok")
        self.assertNotIn("print_to_first_ok_ms", row)
