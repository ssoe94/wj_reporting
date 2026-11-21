from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase

from field_agent.transport import DeliveryError
from field_replacement import archive


class Receiver:
    def __init__(self):
        self.preflights = 0
        self.batches = {}
        self.events = {}
        self.misreport = False

    def post(self, route, body):
        assert route == "archive-ingest"
        payload = json.loads(body)
        identity = {key: payload[key] for key in ("contract", "station_id", "database_id")}
        if payload.get("archive_capability"):
            self.preflights += 1
            return dict(identity, archive_capability=1)
        previous = self.batches.setdefault(payload["batch_id"], body)
        assert previous == body
        fresh = 0
        for event in payload["events"]:
            key = payload["database_id"], event["seq"]
            if key not in self.events:
                fresh += 1
            assert self.events.setdefault(key, event) == event
        return dict(identity, batch_id=payload["batch_id"], accepted=fresh, duplicates=len(payload["events"]) - fresh,
                    max_seq=0 if self.misreport else payload["events"][-1]["seq"])


class ArchiveTests(TestCase):
    def setUp(self):
        stage = TemporaryDirectory()
        self.addCleanup(stage.cleanup)
        self.root = Path(stage.name).resolve()

    def barcode_source(self):
        legacy = self.root / "source"
        (legacy / "data").mkdir(parents=True)
        (legacy / "logs").mkdir()
        path = legacy / "data/barcodes.db"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE barcodes(id INTEGER PRIMARY KEY,time TEXT,scanner TEXT,
                       barcode TEXT,status TEXT,product_size TEXT,product_group TEXT)""")
            db.executemany("INSERT INTO barcodes VALUES(?,?,?,?,?,?,?)",
                           [(key, "2025-09-14 07:54:42", "A", "SYNTH-LABEL", "ok", "55", "SYNTH-GROUP")
                            for key in (*range(1, 71), 500)])
        for name in ("app.log", "app.log.1"):
            (legacy / "logs" / name).write_text("2025-09-14 07:53:18,551 - INFO - 모든 데이터가 초기화되었습니다.\n")
        return legacy, path

    def test_snapshot_projection_resumes_after_untrusted_ack_and_deduplicates_reprepare(self):
        source, path = self.barcode_source()
        before = path.read_bytes()
        target = self.root / "prepared"
        manifest = archive.prepare("SYNTH-A", "barcode", source, target)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual((target / "snapshots/barcode_scan.sqlite3").read_bytes(), before)
        self.assertEqual(manifest["sources"]["barcode_scan"]["counts"], {"scan.recorded": 71})
        self.assertEqual(manifest["sources"]["barcode_reset"]["counts"], {"operator.action": 1})

        receiver = Receiver()
        receiver.misreport = True
        delays = []
        with self.assertRaisesRegex(DeliveryError, "ack_mismatch"):
            archive.upload(target, "SYNTH-A", receiver, pause=delays.append, clock=lambda: 0)
        self.assertEqual(archive.status(target)["progress"]["barcode_reset"]["pending"], 1)
        self.assertEqual(len(receiver.events), 1)
        receiver.misreport = False
        progress = []
        result = archive.upload(target, "SYNTH-A", receiver, pause=delays.append, clock=lambda: 0,
                                progress=progress.append)
        self.assertEqual(result["progress"]["barcode_scan"]["pending"], 0)
        self.assertEqual(len(receiver.events), 72)
        self.assertEqual(progress[-1]["percent"], 100.0)
        self.assertTrue(all(value > 0 for value in delays))
        reset = next(event for event in receiver.events.values() if event["type"] == "operator.action")
        self.assertEqual(reset["occurred_at"], "2025-09-14T07:53:18.551+08:00")
        regular = next(event for event in receiver.events.values() if event["type"] == "scan.recorded")
        self.assertEqual((regular["device"], regular["mode"], regular["detail"]["product_group"]),
                         ("A", "unknown", "SYNTH-GROUP"))

        expected = deepcopy(receiver.events)
        another = self.root / "prepared-again"
        archive.prepare("SYNTH-A", "barcode", source, another)
        archive.upload(another, "SYNTH-A", receiver, pause=lambda _: None, clock=lambda: 0)
        self.assertEqual(receiver.events, expected)

    def test_nonempty_wal_blocks_copy_and_old_server_cannot_receive_archives(self):
        source, path = self.barcode_source()
        sidecar = path.with_name(path.name + "-wal")
        sidecar.write_bytes(b"uncheckpointed")
        target = self.root / "prepared"
        with self.assertRaisesRegex(ValueError, "busy"):
            archive.prepare("SYNTH-A", "barcode", source, target)
        self.assertFalse(target.exists())
        sidecar.unlink()
        archive.prepare("SYNTH-A", "barcode", source, target)

        class OldServer:
            def post(self, route, payload):
                if route != "archive-ingest" or set(json.loads(payload)) != {
                    "contract", "station_id", "database_id", "archive_capability",
                }:
                    raise AssertionError("Archive data was sent without capability")
                raise DeliveryError("http_404")

        with self.assertRaisesRegex(DeliveryError, "http_404"):
            archive.upload(target, "SYNTH-A", OldServer(), pause=lambda _: None)
        self.assertEqual(archive.status(target)["progress"]["barcode_scan"]["acked"], 0)

    def test_weigh_projection_includes_timestamped_attempts_without_blob_or_fake_time(self):
        path = self.root / "source.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
            CREATE TABLE jobs(job_id TEXT UNIQUE, created_at TEXT, print_date TEXT, part_no TEXT,
                              quantity INTEGER, first_serial INTEGER, last_serial INTEGER, status TEXT, barcodes_json TEXT);
            CREATE TABLE print_queue(sequence INTEGER, job_id TEXT, group_id TEXT, payload_sha256 TEXT,
                                     inspection_json TEXT, payload BLOB);
            CREATE TABLE queue_attempts(attempt_id INTEGER PRIMARY KEY, job_id TEXT, started_at TEXT,
                                       finished_at TEXT, outcome TEXT, error_code TEXT);
            INSERT INTO jobs VALUES ('job-1','2025-08-01T08:00:00+08:00','2025-08-01','SYNTH-PART',
                                     1,1,1,'submitted','[]');
            INSERT INTO jobs VALUES ('job-2','2025-08-01T08:01:00+08:00','2025-08-01','SYNTH-PART',
                                     1,2,2,'submitted','[]');
            INSERT INTO print_queue VALUES (1,'job-1','cycle-1',NULL,
              '{"net_g":"100","expected_g":"100","limit_g":"5","quantity":1}','PRIVATE-PRINT-BLOB');
            INSERT INTO queue_attempts VALUES (1,'job-1','2025-08-01T08:00:01+08:00',
                                               '2025-08-01T08:00:02+08:00','submitted',NULL);
            """)
        with closing(archive.read_snapshot(path)) as db, closing(sqlite3.connect(":memory:")) as store:
            store.executescript(archive.SCHEMA)
            result = archive.stage_source(store, "SYNTH-A", "weigh_print", db)
            self.assertEqual(result["counts"], {"weigh.result": 1, "label.reserved": 2, "label.dispatched": 1,
                                                "no_original_timestamp": 1})
            events = [row[0] for row in store.execute("SELECT payload FROM events")]
            self.assertNotIn(b"PRIVATE-PRINT-BLOB", b"".join(events))
            submission = next(event for event in map(json.loads, events) if event["type"] == "label.dispatched")
            self.assertEqual(submission["occurred_at"], "2025-08-01T08:00:02.000+08:00")
