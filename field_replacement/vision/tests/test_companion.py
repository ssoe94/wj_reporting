"""Synthetic companion checks. No vendor executables, camera, PLC or live server."""

import codecs
from contextlib import redirect_stderr
from io import StringIO
from collections import namedtuple
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from field_agent.config import configure
from field_agent.ledger import Ledger
from field_agent.protocol import SHANGHAI
from field_pilot.diagnostics import write_json

from field_replacement.vision.__main__ import main
from field_replacement.vision.daily import SUMMARY_FILE
from field_replacement.vision.process import HUNG_SAMPLES, RESTART_DELAY, RestartGate, _start_exact
from field_replacement.vision.records import Records
from field_replacement.vision.retention import review
from field_replacement.vision.runtime import Vision
from field_replacement.vision.settings import load


STATION = "SYNTH-vision"
DAY = date(2026, 1, 2)
MOMENT = datetime(2026, 1, 2, 9, tzinfo=SHANGHAI)
OK = "2026-01-02 09:00:00 141---执行|相机一运算结果为：OK"
NG = "2026-01-02 09:00:01 142---执行|相机二运算结果为：NG"
REPEAT = "2026-01-02 09:00:02 142---错误|线路状态获取失败"
SEND_NG = "2026-01-02 09:00:03 150---执行|相机二发送NG信号：50"
SEND_OK = "2026-01-02 09:00:04 145---执行|发送OK信号,时间为：12，线号为：1"
INDEX_ERROR = "2026-01-02 09:00:05 001---InvalidArgument=“500”的值对于“index”无效。"


class FakeProbe:
    def __init__(self):
        self.state = "responsive"
        self.samples = 0
        self.can_launch = True

    def sample(self):
        self.samples += 1
        return {"state": self.state, "pid": 7, "birth": 9, "rss_bytes": 8192, "private_bytes": 4096,
                "cpu_pct": 0.10, "handles": 12, "threads": 3}

    def vacant(self):
        return self.state == "absent" and self.can_launch


class CapturedTransport:
    def __init__(self, *_):
        self.requests = {}

    def post(self, route, body):
        data = json.loads(body)
        self.requests[route] = data
        common = {key: data[key] for key in ("contract", "station_id", "database_id")}
        if route == "heartbeat":
            return {**common, "heartbeat_id": data["heartbeat_id"], "received_at": data["client_at"], "current": True}
        return {**common, "batch_id": data["batch_id"], "accepted": len(data["events"]), "duplicates": 0,
                "max_seq": data["events"][-1]["seq"]}


class CompanionTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        tree = Path(scratch.name).resolve()
        self.data = tree / "companion" / "data"
        self.data.mkdir(parents=True)
        self.legacy = tree / "legacy"
        self.logs, self.images = self.legacy / "RecordData", self.legacy / "Pic"
        self.logs.mkdir(parents=True)
        self.images.mkdir()
        self.exe = self.legacy / "SLV_Standard.exe"
        self.exe.write_bytes(b"Synthetic, non-executable fixture")
        self.log = self.logs / "20260102_RecordLog.txt"
        self.log.touch()
        self.cfg = {
            "schema": 1, "station_id": STATION, "language": "zh", "legacy_exe": str(self.exe),
            "record_dir": str(self.logs), "image_dir": str(self.images), "restart_enabled": False,
            "log_policy": None, "image_policy": None,
        }
        self.settings = self.configure()
        self.probe = FakeProbe()

    def configure(self, **changes):
        write_json(self.data / "vision.json", {**self.cfg, **changes})
        return load(self.data)

    def append_log(self, lines):
        with self.log.open("ab") as out:
            out.write(lines)

    def read_events(self, ledger):
        with ledger.read() as conn:
            return [json.loads(row[0]) for row in conn.execute("SELECT payload FROM events ORDER BY seq")]

    def test_config_checks_independent_registration_and_policy(self):
        with self.assertRaisesRegex(ValueError, "separate companion"):
            self.configure(station_id="SYNTH")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.configure(restart_enabled=True)
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            self.configure(log_policy={"keep_days": 2})
        alternate = self.legacy / "alternative" / "RecordData"
        alternate.parent.mkdir()
        alternate.symlink_to(self.logs, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "regular local entry"):
            self.configure(record_dir=str(alternate))

    def test_optional_picture_directory_and_safe_configuration_diagnostic(self):
        self.assertIsNone(self.configure(image_dir=None).image_dir)
        self.assertEqual(main(["--data-dir", str(self.data), "--check-config"]), 0)
        write_json(self.data / "vision.json", {**self.cfg, "image_dir": {"private": str(self.images)}})
        printed = StringIO()
        with redirect_stderr(printed):
            self.assertEqual(main(["--data-dir", str(self.data), "--check-config"]), 1)
        self.assertEqual(printed.getvalue(), "VISION ERROR: ValueError image_dir_type\n")

    def test_complete_rows_transaction_restart_and_replacement(self):
        self.append_log((OK + "\n").encode("gb18030"))  # Before monitoring.
        db = self.data / "vision-events.sqlite3"
        with closing(Ledger(db, STATION)) as ledger:
            collector = Records(ledger, self.logs, clock=lambda: MOMENT)
            self.assertEqual(collector.poll()["accepted"], 0)
            partial = (NG + ",孔偏不良").encode("gb18030")
            self.append_log(partial[:42])
            self.assertEqual(collector.poll()["accepted"], 0)
            self.append_log(partial[42:] + b"\r\n" + bytes([0xff, 0xff, 10]))
            with patch.object(ledger, "append", side_effect=sqlite3.OperationalError("synthetic failure")):
                with self.assertRaises(sqlite3.OperationalError):
                    collector.poll()
            self.assertFalse(self.read_events(ledger))
            observed = collector.poll()
            self.assertEqual(observed["counts"], {"ng": 1, "ng_offset": 1})
            self.assertEqual(observed["quality"], {"undecodable": 1})
        with closing(Ledger(db, STATION)) as ledger:
            collector = Records(ledger, self.logs, clock=lambda: MOMENT)
            self.assertEqual(collector.poll()["accepted"], 0)
            first = self.read_events(ledger)[0]
            self.assertEqual(first["occurred_at"], "2026-01-02T09:00:01.142+08:00")
            self.assertEqual(first["detail"], {"scope": "camera_calculation", "camera": "2", "defect_type": "offset"})
            replacement = self.log.with_suffix(".copy")
            replacement.write_bytes((OK + "\n").encode("gb18030"))
            replacement.replace(self.log)
            self.assertEqual(collector.poll()["quality"], {"cursor_reset": 1})
            self.assertEqual(len(self.read_events(ledger)), 1)
            self.append_log((NG + "\n").encode("gb18030"))
            self.assertEqual(collector.poll()["accepted"], 1)
            self.assertEqual(self.read_events(ledger)[1]["detail"]["defect_type"], "unreported")

    def test_midnight_new_file_starts_at_beginning_and_skips_signals(self):
        with closing(Ledger(self.data / "vision-events.sqlite3", STATION)) as ledger:
            collector = Records(ledger, self.logs, clock=lambda: MOMENT + timedelta(days=1))
            self.assertEqual(collector.poll()["accepted"], 0)
            new = self.logs / "20260103_RecordLog.txt"
            signal = "2026-01-03 09:00:01 142---执行|相机二发送NG信号，"
            new.write_bytes(codecs.BOM_UTF8 + (OK.replace("01-02", "01-03") + "\n" + signal + "\n").encode())
            self.assertEqual(collector.poll()["accepted"], 1)
            self.assertEqual(self.read_events(ledger)[0]["result"], "ok")

    def test_native_send_and_index_evidence_use_existing_cursor_without_emitting_extra_cycles(self):
        db = self.data / "vision-events.sqlite3"
        with closing(Ledger(db, STATION)) as ledger:
            collector = Records(ledger, self.logs, clock=lambda: MOMENT)
            collector.poll()
            self.append_log((OK + "\n").encode("gb18030"))
            self.assertEqual(collector.poll()["accepted"], 1)
            # Persist the 0.3.3 state shape at the same byte boundary.
            old = {key: value for key, value in collector.state.items() if key not in {"signals", "timeline"}}
            with ledger.transaction() as conn:
                conn.execute("UPDATE companion_record_state SET data=? WHERE id=1", (json.dumps(old),))
        with closing(Ledger(db, STATION)) as ledger:
            observer = Records(ledger, self.logs, clock=lambda: MOMENT)
            self.assertEqual(observer.poll()["accepted"], 0)
            self.append_log((SEND_NG + "\n" + SEND_OK + "\n" + INDEX_ERROR + "\n").encode("gb18030"))
            observed = observer.poll()
            self.assertEqual(observed["accepted"], 0)
            self.assertEqual(observed["signals"], {"reported_ng_camera_2": 1, "reported_ok_without_camera": 1})
            self.assertEqual(observed["quality"], {"invalid_argument_index": 1})
            self.assertEqual(observed["timeline"]["reported_ng_camera_2"], "2026-01-02T09:00:03.150+08:00")
            self.assertEqual(observed["timeline"]["invalid_argument_index"], "2026-01-02T09:00:05.001+08:00")
            self.assertEqual(len(self.read_events(ledger)), 1)
            self.assertEqual(observer.poll()["activity"], {})

    def test_repeat_is_summarized_and_real_v1_has_only_normalized_records(self):
        start = datetime.now(SHANGHAI)
        day = start.date().isoformat()
        self.log = self.logs / (day.replace("-", "") + "_RecordLog.txt")
        self.log.touch()
        registration = self.data / "synthetic-registration.json"
        write_json(registration, {"server": "http://127.0.0.1", "station_id": STATION,
                                  "token": "1" * 32 + "." + "A" * 43})
        configure(self.data, registration, expected_station=STATION)
        elapsed = [0]
        vision = Vision(self.data, self.settings, self.probe, clock=lambda: elapsed[0],
                        transport_factory=CapturedTransport)
        self.addCleanup(vision.close)
        vision.poll()
        self.append_log(("\n".join([OK.replace(DAY.isoformat(), day),
                                    NG.replace(DAY.isoformat(), day),
                                    *((REPEAT.replace(DAY.isoformat(), day),) * 9)]) + "\n").encode("gb18030"))
        elapsed[0] = 60
        vision.poll()
        vision.uploader.step()
        batches = vision.uploader.transport.transport.requests
        wire = batches["ingest"]
        self.assertEqual(wire["contract"], "wj.field.v1")
        self.assertEqual(wire["station_id"], STATION)
        self.assertEqual(wire["database_id"], vision.ledger.database_id)
        self.assertEqual([row["result"] for row in wire["events"]], ["ok", "ng"])
        self.assertTrue(all(row["mode"] == "unknown" for row in wire["events"]))
        self.assertEqual(batches["heartbeat"]["apps"][0]["state"], "running")
        self.assertIsNotNone(batches["heartbeat"]["apps"][0]["last_work_at"])
        self.assertEqual(vision.uploader.status()["pending_count"], 0)
        rows = [json.loads(row) for file in (self.data / "logs").glob("*.jsonl") for row in file.read_text().splitlines()]
        self.assertEqual([row["counts"] for row in rows if row["event"] == "slv_log_summary"],
                         [{"line_status_fetch_failed": 9}])
        summary, = (row for row in rows if row["event"] == "slv_log_summary")
        self.assertEqual(summary["activity"], {"calculation_ok_camera_1": 1, "calculation_ng_camera_2": 1})
        sample, = (row for row in rows if row["event"] == "slv_process_sample")
        self.assertEqual((sample["threads"], sample["private_bytes"]), (3, 4096))
        self.assertEqual(wire["events"][0]["agent_version"], "0.3.3a")
        self.assertNotIn("线路状态获取失败", json.dumps(rows, ensure_ascii=False))
        write_json(self.data / "stop.request", {})
        before = self.probe.samples
        vision._monitor()
        self.assertTrue(vision.stop.is_set())
        self.assertEqual(self.probe.samples, before)

    @staticmethod
    def vendor_lines(*rows):
        return ("\n".join(f"{DAY.isoformat()} {moment}---{body}" for moment, body in rows) + "\n").encode("gb18030")

    def test_single_camera_counts_calendar_day_without_replaying_verdicts(self):
        previous = self.logs / "20260101_RecordLog.txt"
        previous.write_bytes(b"prior day fixture\n")
        self.append_log(self.vendor_lines(
            *(("08:01:01 020", "执行|synthetic unrelated row") for _ in range(430)),
            ("08:50:00 000", "执行|相机1接收到拍照信号！"),
            ("08:50:00 064", "执行|相机1VPP运行完成"),
            ("08:50:00 241", "执行|相机1图像处理完成，时间：241"),
            ("08:50:00 360", "执行|相机1发送NG信号,线号为：1"),
            ("08:50:01 403", "执行|相机1检测到产品挪开，停止发送NG信号"),
            ("08:51:00 000", "执行|相机1接收到拍照信号！"),
            ("08:51:00 260", "执行|相机1图像处理完成，时间：260"),
            ("08:52:00 053", "执行|相机1接收到拍照信号！"),
            ("08:52:00 452", "执行|相机1图像处理完成，时间：399"),
        ))
        (self.logs / "20260102_ERR.txt").write_bytes(self.vendor_lines(
            ("08:50:00 600", 'InvalidArgument=“500”的值对于“index”无效。'),
            ("08:50:01 000", '参数名: index'),
            ("08:50:02 000", 'InvalidArgument="500"的值对于"index"无效。'),
            ("08:50:03 000", 'InvalidArgument=“501”的值对于“index”无效。'),
        ))
        database = self.data / "vision-events.sqlite3"
        with closing(Ledger(database, STATION)) as ledger:
            metrics = Records(ledger, self.logs, clock=lambda: MOMENT, single_camera=True)
            self.assertEqual(metrics.poll()["daily"]["coverage"], "syncing")
            observed = metrics.poll()
            self.assertEqual(observed["daily"], {
                "day": "2026-01-02", "coverage": "ready", "triggers": 3, "ng_signals": 1,
                "ng_rate_percent": 33.33, "processing_samples": 3, "p50_ms": 260, "p95_ms": 400,
                "max_ms": 399, "index_500_errors": 2,
            })
            self.assertFalse(observed["log_stalled"])
            self.assertFalse(self.read_events(ledger))
        with closing(Ledger(database, STATION)) as ledger:
            self.assertEqual(Records(ledger, self.logs, clock=lambda: MOMENT, single_camera=True).poll()["daily"],
                             observed["daily"])

    def test_pending_trigger_requires_log_silence_and_clears_on_completion(self):
        at = [MOMENT]
        with closing(Ledger(self.data / "vision-events.sqlite3", STATION)) as ledger:
            metrics = Records(ledger, self.logs, clock=lambda: at[0], single_camera=True)
            self.assertFalse(metrics.poll()["log_stalled"])
            self.append_log(self.vendor_lines(
                ("09:00:00 000", "执行|相机1接收到拍照信号！"),
                ("09:00:01 000", "执行|相机1VPP运行完成"),
                ("09:00:05 000", "错误|线路状态获取失败"),
            ))
            at[0] = MOMENT + timedelta(seconds=14)
            self.assertFalse(metrics.poll()["log_stalled"])
            at[0] = MOMENT + timedelta(seconds=15)
            self.assertTrue(metrics.poll()["log_stalled"])
            self.append_log(self.vendor_lines(("09:00:16 000", "执行|相机1图像处理完成，时间：16000")))
            at[0] = MOMENT + timedelta(minutes=30)
            observed = metrics.poll()
            self.assertFalse(observed["log_stalled"])
            self.assertEqual(observed["daily"]["max_ms"], 16000)
            self.assertIsNone(observed["daily"]["p95_ms"])
            self.assertFalse(self.read_events(ledger))

    def test_daily_summary_marks_replaced_history_incomplete_and_rolls_day(self):
        at = [MOMENT]
        self.append_log(self.vendor_lines(("08:00:00 000", "执行|相机1接收到拍照信号！")))
        with closing(Ledger(self.data / "vision-events.sqlite3", STATION)) as ledger:
            metrics = Records(ledger, self.logs, clock=lambda: at[0], single_camera=True)
            self.assertEqual(metrics.poll()["daily"]["coverage"], "ready")
            self.log.write_bytes(b"")
            observed = metrics.poll()
            self.assertEqual(observed["daily"]["coverage"], "unavailable")
            self.assertFalse(observed["log_stalled"])
            at[0] += timedelta(days=1)
            (self.logs / "20260103_RecordLog.txt").touch()
            observed = metrics.poll()
            self.assertEqual(observed["daily"]["coverage"], "ready")
            self.assertEqual(observed["daily"]["triggers"], 0)

    def test_single_camera_read_only_settings_and_redacted_shared_summary(self):
        with self.assertRaisesRegex(ValueError, "read-only"):
            self.configure(log_format="single_camera", log_policy={"keep_days": 7, "max_bytes": 100})
        settings = self.configure(log_format="single_camera")
        self.append_log(self.vendor_lines(("08:59:30 000", "执行|相机1接收到拍照信号！")))
        with closing(Vision(self.data, settings, self.probe)) as vision:
            vision.collector.clock = lambda: MOMENT
            with patch("field_replacement.vision.runtime.timestamp", return_value="2026-01-02T09:00:00.000+08:00"):
                vision.poll()
                path = self.data / SUMMARY_FILE
                result = json.loads(path.read_bytes())
                self.assertEqual(result["schema"], 1)
                self.assertEqual((result["state"], result["coverage"]), ("stalled", "ready"))
                self.assertEqual((result["triggers"], result["ng_signals"]), (1, 0))
                self.assertEqual(result["ng_rate_percent"], 0)
                self.assertEqual(vision.heartbeat()["apps"][0]["state"], "fault")
                self.assertNotIn(STATION, path.read_text())
                self.assertNotIn(str(self.legacy), path.read_text())
                self.assertFalse(self.read_events(vision.ledger))

    def test_hung_restart_requires_verified_absence_and_is_opt_in(self):
        now, launches = [0], []

        def launch(exe, digest, vacant):
            self.assertTrue(vacant())
            launches.append((exe, digest))

        def gate(settings):
            return RestartGate(settings, self.probe, clock=lambda: now[0], launch=launch)

        observer = gate(self.settings)
        self.probe.state = "unresponsive"
        for _ in range(HUNG_SAMPLES):
            disabled = observer.poll()
        self.assertEqual((disabled["state"], disabled["restart"]), ("hung", "disabled"))
        self.probe.state = "absent"
        self.assertEqual(observer.poll()["restart"], "disabled")
        digest = sha256(self.exe.read_bytes()).hexdigest()
        approved = gate(self.configure(restart_enabled=True, restart_exe_sha256=digest))
        self.assertEqual(approved.poll()["state"], "absent")
        self.probe.state = "unresponsive"
        for _ in range(HUNG_SAMPLES):
            hung = approved.poll()
        self.assertEqual(hung["restart"], "waiting_for_process_exit")
        self.assertEqual(launches, [])
        self.probe.state = "absent"
        self.assertEqual(approved.poll()["restart"], "waiting_for_confirmed_absence")
        now[0] += RESTART_DELAY
        self.assertEqual(approved.poll()["restart"], "launched")
        self.assertEqual(launches, [(self.exe, digest)])
        now[0] += RESTART_DELAY
        self.assertNotEqual(approved.poll()["restart"], "launched")
        with patch("field_replacement.vision.process.subprocess.Popen") as spawn:
            with self.assertRaisesRegex(ValueError, "approval"):
                _start_exact(self.exe, "0" * 64, self.probe.vacant)
            self.probe.can_launch = False
            with self.assertRaisesRegex(ValueError, "own the equipment"):
                _start_exact(self.exe, digest, self.probe.vacant)
            spawn.assert_not_called()

    def test_retention_defaults_to_reporting_and_preserves_recent_and_ng(self):
        earlier = DAY - timedelta(days=4)
        aged_out = DAY - timedelta(days=30)
        old_log = self.logs / "20251203_ERR.txt"
        old_log.write_bytes(b"legacy log")

        def image(kind, day, index):
            folder = self.images / f"{day.year}.{day.month}.{day.day}" / "Cam2" / "原图" / kind
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"{day:%Y%m%d}090001_{index}.bmp"
            path.write_bytes(b"synthetic pixels")
            return path

        old_ng = image("NG", aged_out, 1)
        keep_ng = image("NG", earlier, 2)
        keep_ok = image("OK", DAY, 3)
        expired_ok = image("OK", aged_out, 4)
        stamp = datetime.combine(aged_out, datetime.min.time(), timezone.utc).timestamp()
        for item in (old_ng, keep_ng, keep_ok, expired_ok, old_log):
            os.utime(item, (stamp, stamp))
        unrelated = old_log.with_name("private-data.txt")
        unrelated.write_bytes(b"not a vendor record log")
        self.assertEqual(review(self.settings, today=DAY)["deleted"], 0)
        entries = (old_ng, keep_ng, keep_ok, expired_ok, old_log, unrelated)
        self.assertTrue(all(item.exists() for item in entries))
        with self.assertRaisesRegex(ValueError, "No native"):
            review(self.settings, today=DAY, apply=True, vacant=lambda: True)
        settings = self.configure(log_policy={"keep_days": 7, "max_bytes": 1024},
                                  image_policy={"keep_days": 7, "ok_sample_every": 8, "min_free_bytes": 100})
        usage = namedtuple("Usage", "free")
        self.assertTrue(review(settings, today=DAY, usage=lambda _: usage(50))["image_free_below_limit"])
        with self.assertRaisesRegex(ValueError, "Close all"):
            review(settings, today=DAY, apply=True, vacant=lambda: False)
        result = review(settings, today=DAY, apply=True, vacant=lambda: True, usage=lambda _: usage(50))
        self.assertEqual(result["deleted"], 3)
        self.assertFalse(any(item.exists() for item in (old_ng, expired_ok, old_log)))
        self.assertTrue(all(item.exists() for item in (keep_ng, keep_ok, unrelated)))


if __name__ == "__main__":
    unittest.main()
