"""Simulated scale, plan, and durable no-label handling."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from field_agent.config import station_lock
from field_agent.ledger import Ledger
from field_agent.protocol import business_day, encode
from field_agent.uploader import stage_batch
from field_agent.weigh.devices import FakeScale
from field_replacement.weigh import count_only as count


class CountOnlyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name).resolve()
        self.label, self.connection, self.count_root = [root / name for name in ("label", "wj", "count")]
        self.data = self.count_root / "data"
        for path in (self.label, self.connection, self.count_root, self.data):
            path.mkdir()
        self.profile_path = self.count_root / "profile.json"
        self.document = {
            "station_id": "SYNTH-COUNT", "part_no": "SYNTH-WORK", "machine_number": 5, "scale_port": "COM9",
            "scale_baudrate": 9600, "net_mode": "GS", "zero_max_g": "2", "stability_g": "0.2",
            "language": "zh", "label_data_root": str(self.label), "connection_root": str(self.connection),
        }
        self.profile_path.write_bytes(encode(self.document))
        self.profile = count.load_profile(self.data, self.profile_path)
        self.tick = 0.0
        self.real_clock = datetime(2026, 11, 13, 2, 59, tzinfo=timezone.utc)

    def setup_recorder(self, *, production=False):
        file = count.PRODUCTION_DB if production else count.TRIAL_DB
        self.ledger = Ledger(self.data / file, self.profile.station_id)
        self.addCleanup(self.ledger.close)
        self.wake = []
        self.recorder = count.CountRecorder(self.ledger, self.profile, production=production,
                                            send=lambda: self.wake.append(True),
                                            tick=lambda: self.tick, clock=lambda: self.real_clock)

    def stable(self, weight, *, mode="GS"):
        for _ in range(7):
            sign = "-" if str(weight).startswith("-") else "+"
            self.recorder.feed(f"ST,{mode},{sign}{str(weight).lstrip('-')} g\r\n".encode())
            self.tick += 0.2

    def accept(self, value, cycle_id=None):
        candidate = self.recorder.snapshot()["candidate"] if cycle_id is None else cycle_id
        self.recorder.record(value, candidate)

    def test_one_count_per_load_from_software_stable_zero_and_manual_quantity(self):
        self.setup_recorder()
        self.stable(349.1)
        self.assertEqual(self.recorder.snapshot()["status"], "zero_wait")
        self.stable(0.5)
        self.stable(349.1)
        self.accept(4)
        self.assertEqual(self.recorder.snapshot()["latest"], ("348.6", 4))
        self.stable(349.1)
        with self.assertRaisesRegex(count.CountError, "empty_wait"):
            self.accept(4)
        self.stable(0)
        self.stable(250)
        self.accept(2)
        self.assertEqual(self.recorder.snapshot()["total"], 6)
        self.assertEqual(len(self.wake), 2)
        batch = json.loads(stage_batch(self.ledger).body)
        self.assertEqual([row["type"] for row in batch["events"]], ["weigh.result"] * 2)
        for row in batch["events"]:
            self.assertEqual(row["mode"], "test")
            self.assertEqual(row["detail"]["work_mode"], "weight_count_only")
            self.assertTrue({"barcode", "serial"}.isdisjoint(row))
            self.assertEqual(list(row["ref"]), ["cycle_id"])
        with self.ledger.read() as db:
            self.assertFalse(db.execute("SELECT name FROM sqlite_master WHERE name LIKE 'weigh_%'").fetchall())

    def test_expired_frame_bad_mode_and_retained_previous_candidate_fail_closed(self):
        self.setup_recorder()
        self.stable(0)
        self.stable(200)
        previous = self.recorder.snapshot()["candidate"]
        self.tick += 1
        with self.assertRaisesRegex(count.CountError, "scale_wait"):
            self.accept(1, previous)
        self.stable(201, mode="NT")
        self.assertEqual(self.recorder.snapshot()["status"], "scale_wait")
        self.stable(0)
        self.stable(200)
        with self.assertRaisesRegex(count.CountError, "cycle_changed"):
            self.accept(1, previous)
        with self.assertRaisesRegex(count.CountError, "invalid_quantity"):
            self.accept(True)
        self.assertEqual(self.recorder.snapshot()["total"], 0)

    def test_plan_match_mixed_scope_and_stale_plan(self):
        self.setup_recorder(production=True)
        self.stable(0)
        self.stable(200)
        expectation = {"production_process": "injection", "status": "current", "machine_number": 5,
                       "business_date": business_day(self.real_clock), "parts": ("SYNTH-WORK",)}
        for change in ({}, {"machine_number": 6}, {"parts": ("SYNTH-WORK", "OTHER")}, {"status": "planned"}):
            self.recorder.set_plan({**expectation, **change} if change else None)
            with self.assertRaisesRegex(count.CountError, "plan_wait"):
                self.accept(7)
        self.recorder.set_plan(expectation)
        self.tick += count.MAX_PLAN_AGE + 1
        self.stable(0)
        self.stable(176)
        with self.assertRaisesRegex(count.CountError, "plan_wait"):
            self.accept(7)
        self.recorder.set_plan(expectation)
        self.stable(176)
        with self.assertRaisesRegex(count.CountError, "zero_wait"):
            self.accept(7)
        self.stable(0)
        self.stable(176)
        self.accept(7)
        event, = json.loads(stage_batch(self.ledger).body)["events"]
        self.assertEqual((event["mode"], event["result"], event["detail"]["quantity"]), ("production", "info", 7))

    def test_business_day_change_blocks_previous_sample_and_resets_total(self):
        self.setup_recorder()
        self.real_clock = self.real_clock.replace(hour=23, minute=59)  # 07:59 Shanghai time
        self.stable(0)
        self.stable(200)
        self.accept(3)
        self.stable(0)
        self.stable(200)
        self.real_clock += timedelta(minutes=1)
        with self.assertRaisesRegex(count.CountError, "cycle_changed"):
            self.accept(4)
        self.assertEqual(self.recorder.snapshot()["total"], 0)

    def test_cycle_and_event_commit_together(self):
        self.setup_recorder()
        self.stable(0)
        self.stable(200)
        previous = self.recorder.snapshot()["candidate"]
        with self.ledger.transaction() as db:
            db.execute("""CREATE TRIGGER test_fail BEFORE INSERT ON count_measurements
                       BEGIN SELECT RAISE(ABORT, 'fixture'); END""")
        with self.assertRaises(sqlite3.Error):
            self.accept(2, previous)
        with self.ledger.read() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM events").fetchone()[0], 0)
        with self.ledger.transaction() as db:
            db.execute("DROP TRIGGER test_fail")
        self.accept(2, previous)
        self.assertEqual(self.recorder.snapshot()["total"], 2)

    def test_verify_uses_no_ledger_and_approval_binds_trial_and_profile(self):
        self.assertEqual(count.verify(self.data, self.profile_path), {
            "mode": "weight_count_only", "profile_verified": True, "window_open": False,
            "native_lock_present": False, "production_approved": False,
        })
        self.assertEqual(list(self.data.iterdir()), [])
        self.setup_recorder()
        with self.assertRaisesRegex(count.CountError, "successful_trial_required"):
            count.approve(self.data, self.profile_path, "Reviewed synthetic trial")
        self.stable(0)
        self.stable(210)
        self.accept(2)
        count.approve(self.data, self.profile_path, "Reviewed synthetic trial")
        self.assertTrue(count.verify(self.data, self.profile_path)["production_approved"])
        self.document["net_mode"] = "NT"
        self.profile_path.write_bytes(encode(self.document))
        self.assertFalse(count.verify(self.data, self.profile_path)["production_approved"])

    def test_disable_archives_approval_after_count_lock_and_retains_trial(self):
        self.setup_recorder()
        self.stable(0)
        self.stable(210)
        self.accept(2)
        count.approve(self.data, self.profile_path, "Reviewed synthetic trial")
        before = self.profile.approval_path.read_bytes()
        with station_lock(self.data):
            with self.assertRaises(ValueError):
                count.disable(self.data, self.profile_path, "Approved rollback")
        self.assertEqual(self.profile.approval_path.read_bytes(), before)
        self.assertTrue(count.disable(self.data, self.profile_path, "Approved rollback")["archived"])
        self.assertFalse(self.profile.approval_path.exists())
        receipt, approv = sorted(self.count_root.glob("weight-count-disabled-*.json"))
        self.assertEqual(approv.read_bytes(), before)
        self.assertEqual(json.loads(receipt.read_bytes())["reason"], "Approved rollback")
        self.assertEqual(self.recorder.snapshot()["total"], 2)
        self.assertFalse(count.disable(self.data, self.profile_path, "Second call")["archived"])

    def test_trial_run_holds_native_lock_with_scale_only_and_never_loads_credentials(self):
        # The cooperative lock is the same file as the label replacement.
        (self.label / "agent.lock").write_bytes(b"0")
        checked = []
        def window(profile, preferences, snapshot, save, production):
            checked.append((profile.scale_port, preferences.get(), production))
            with self.assertRaises(ValueError), station_lock(self.label, existing_only=True):
                self.fail("Native station lock was not held")

        with (patch.object(count, "check_legacy_stopped"), patch.object(count, "SerialScale", side_effect=FakeScale),
              patch.object(count, "load_connection", side_effect=AssertionError("trial read credentials")),
              patch("field_replacement.weigh.count_window.open_window", side_effect=window)):
            def scale_factory(port, baudrate):
                self.assertEqual((port, baudrate), ("COM9", 9600))
                return FakeScale()
            count.SerialScale.side_effect = scale_factory
            count.run(self.data, self.profile_path)
        self.assertEqual(checked, [("COM9", "zh", False)])
        with closing(sqlite3.connect(self.data / count.TRIAL_DB)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM events").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
