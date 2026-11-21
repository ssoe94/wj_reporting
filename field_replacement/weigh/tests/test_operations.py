"""Operational checks use only local temporary SQLite fixtures and mocked device I/O."""

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from field_agent.ledger import Ledger
from field_agent.protocol import timestamp

from field_replacement.weigh.operations import LocalStorage, LOW_DISK_BYTES


class LocalStorageTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.ledger = Ledger(Path(scratch.name) / "new-local-ledger.sqlite3", "SYNTH-STATION")
        self.addCleanup(self.ledger.close)
        self.time = 0.0
        self.log = MagicMock()
        self.ops = LocalStorage(self.ledger, self.log, tick=lambda: self.time)

    def test_passive_checkpoint_keeps_active_read_snapshot_and_events(self):
        self.ops.verify()
        self.assertEqual(self.ops.status()["quick_check_ms"], 0)
        with self.ledger.read() as reader:
            reader.execute("BEGIN")
            self.assertEqual(reader.execute("SELECT count(*) FROM events").fetchone()[0], 0)
            with self.ledger.transaction() as conn:
                self.ledger.append(conn, {"app": "weigh_label", "type": "app.started", "mode": "test",
                                          "result": "info", "reason": "weigh_app_started", "occurred_at": timestamp()})
            self.ops.maintain(idle=True)
            wal = self.ops.status()["wal"]
            self.assertEqual(wal["state"], "pending")
            self.assertLess(wal["checkpointed"], wal["pages"])
            self.assertEqual(reader.execute("SELECT count(*) FROM events").fetchone()[0], 0)
        self.time = 301
        self.ops.maintain(idle=True)
        self.assertEqual(self.ops.status()["wal"]["state"], "current")
        with self.ledger.read() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM events").fetchone()[0], 1)

    def test_low_disk_logged_only_on_state_change_and_sample_cadence(self):
        with patch("shutil.disk_usage", return_value=SimpleNamespace(free=LOW_DISK_BYTES - 1)) as usage:
            self.ops.maintain(idle=False)
            self.time = 5
            self.ops.maintain(idle=False)
            self.assertEqual(usage.call_count, 1)
            self.assertEqual(self.ops.status()["disk"], "low")
            self.assertIsNone(self.ops.status()["wal"])
            self.time = 30
            self.ops.maintain(idle=False)
            self.assertEqual(usage.call_count, 2)
            self.log.record.assert_called_once_with("program", "local_disk_status", state="low",
                                                    free_bytes=LOW_DISK_BYTES - 1)
            usage.return_value = SimpleNamespace(free=LOW_DISK_BYTES)
            self.time = 60
            self.ops.maintain(idle=False)
            self.assertEqual(self.ops.status()["disk"], "normal")
            self.assertEqual(self.log.record.call_count, 2)

    def test_quick_check_rejects_unreadable_or_expired_before_ready(self):
        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = ("damaged synthetic page",)
        ledger = MagicMock(read=lambda: closing(conn))
        ops = LocalStorage(ledger, self.log, tick=lambda: self.time)
        with self.assertRaises(RuntimeError):
            ops.verify()
        self.assertIsNone(ops.checked_ms)
        conn.execute.assert_called_once_with("PRAGMA quick_check(1)")
        callback = conn.set_progress_handler.call_args.args[0]
        self.time = 6
        self.assertEqual(callback(), 1)
