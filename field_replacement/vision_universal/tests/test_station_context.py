from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, time
from types import SimpleNamespace
from unittest import TestCase

from field_agent.ledger import Ledger
from field_agent.protocol import CONTRACT, SHANGHAI, business_day
from field_agent.uploader import acknowledge, stage_batch
from field_replacement.vision_universal.picpath import PicPath
from field_replacement.vision_universal.recipe import RecipeError
from field_agent.production_context import WJClient
from field_replacement.vision_universal.station_context import BarcodeSource, ComparisonJournal, StationContext


class Store:
    entry = {"model_id": "65", "part_id": "stand", "active_version": 2}

    def list_catalog(self, *, applied):
        assert applied
        return [self.entry]

    def get_revision(self, model, part, version):
        assert (model, part, version) == ("65", "stand", 2)
        return {"recipe": {"parts": [{"number": "TOY-ABC", "side": "A"}]}}


class ContextTest(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.ledger = Ledger(self.folder / "vision-events.sqlite3", "demo-vision")
        self.addCleanup(self.ledger.close)
        self.now = datetime(2026, 11, 22, 8, 20, tzinfo=SHANGHAI)
        self.journal = ComparisonJournal(self.ledger)
        local = SimpleNamespace(current=lambda now: {"part": "TOY-ABC", "model": "65", "lane": "A"})
        self.context = StationContext(local, Store(), self.journal, now=lambda: self.now)

    def source_value(self, *parts):
        self.context._wj = {"parts": parts}, business_day(self.now), monotonic()

    def test_match_mismatch_acknowledgement_survives_unavailable_and_no_repeated_event(self):
        self.source_value("toy-abc")
        good = self.context.state()
        self.assertEqual((good["status"], good["recipe_version"], good["side"]), ("match", 2, "A"))
        self.source_value("OTHER-XYZ")
        first = self.context.state()
        self.assertEqual((first["status"], first["model_id"], first["part_id"]), ("mismatch", "65", "stand"))
        self.assertEqual(first["alert"], self.context.state()["alert"])
        self.source_value()
        offline = self.context.state()
        self.assertEqual((offline["status"], offline["alert"], offline["recipe_version"]),
                         ("unavailable", first["alert"], 2))
        self.context.acknowledge(first["alert_id"], "현장 테스트")
        self.assertIsNone(ComparisonJournal(self.ledger).active())
        self.source_value("OTHER-XYZ")
        self.assertTrue(self.context.state()["acknowledged"])
        self.context.acknowledge(first["alert_id"], "Same retry")
        batch = stage_batch(self.ledger)
        events = json.loads(batch.body)["events"]
        self.assertEqual([(event["seq"], event["reason"]) for event in events],
                         [(1, "wj_part_mismatch"), (2, "wj_part_acknowledged")])
        self.assertEqual(events[-1]["detail"]["operator_name"], "현장 테스트")
        self.assertNotIn("image", json.dumps(events))
        response = {"contract": CONTRACT, "station_id": self.ledger.station_id,
                    "database_id": self.ledger.database_id, "batch_id": batch.batch_id,
                    "accepted": 2, "duplicates": 0, "max_seq": 2}
        acknowledge(self.ledger, batch, response, self.now)
        self.assertIsNone(stage_batch(self.ledger))

    def test_both_simultaneous_parts_match_and_other_part_requires_confirmation(self):
        self.source_value("PAIR-B", "TOY-ABC")
        first = self.context.state()
        self.assertEqual((first["status"], first["recipe_version"], first["wj_parts"]),
                         ("match", 2, ["PAIR-B", "TOY-ABC"]))
        self.context.source.current = lambda now: {"part": "pair-b", "model": "65", "lane": "B"}
        self.assertEqual(self.context.state()["status"], "match")
        self.assertIsNone(stage_batch(self.ledger))
        self.context.source.current = lambda now: {"part": "OTHER", "model": "65", "lane": "B"}
        mismatch = self.context.state()
        self.assertEqual(mismatch["status"], "mismatch")
        self.assertIsNone(mismatch["recipe_version"])
        self.assertEqual(mismatch["alert"]["wj_part"], "PAIR-B, TOY-ABC")

    def test_late_wj_value_and_unregistered_barcode_cannot_choose_wj_recipe(self):
        self.context.source.current = lambda now: {"part": "UNKNOWN", "model": "65"}
        self.source_value("TOY-ABC")
        value = self.context.state()
        self.assertEqual(value["status"], "mismatch")
        self.assertIsNone(value["recipe_version"])
        self.now += timedelta(days=1)
        self.assertEqual(self.context.state()["status"], "unavailable")

    def test_wj_response_is_bound_to_the_authenticated_station_and_business_day(self):
        records = []
        payload = {"contract": CONTRACT, "station_id": "demo-vision", "status": "current",
                   "part_no": "ABC", "source": "injection_plan_mes_shots", "business_date": business_day(self.now)}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                records.append((self.command, self.path, self.headers.get("Authorization")))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode())

            def log_message(self, *args):
                pass

        server = self.enterContext(HTTPServer(("127.0.0.1", 0), Handler))
        sender = Thread(target=server.serve_forever)
        sender.start()

        def stop():
            server.shutdown()
            sender.join()

        self.addCleanup(stop)
        client = WJClient(SimpleNamespace(server=f"http://127.0.0.1:{server.server_port}",
                                          station_id="demo-vision", token="synthetic-test"))
        self.assertEqual(client.current(self.now)["parts"], ("ABC",))
        payload.update(parts=["ABC", "DEF"], part_no=None, injection_machine_number=4, model_name="Model X")
        plan = client.current(self.now)
        self.assertEqual((plan["parts"], plan["machine_number"], plan["model_name"]),
                         (("ABC", "DEF"), 4, "Model X"))
        payload["parts"] = ["ABC", None]
        self.assertIsNone(client.current(self.now))
        payload["parts"] = ["ABC", "DEF"]
        payload["station_id"] = "another-station"
        self.assertIsNone(client.current(self.now))
        payload["station_id"] = "demo-vision"
        self.assertIsNone(client.current(self.now + timedelta(days=1)))
        self.assertEqual(set(records), {("GET", "/api/field/v1/production-context/", "WJField synthetic-test")})


class StoredSourcesTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()

    def test_barcode_source_reads_the_same_catalog_and_filters_rejected_or_old_scans_read_only(self):
        data = self.root / "data"
        data.mkdir()
        archive = data / "barcodes.db"
        with closing(sqlite3.connect(archive)) as conn, conn:
            conn.execute("CREATE TABLE barcodes(id INTEGER PRIMARY KEY, time, scanner, barcode, status, product_size)")
            conn.executemany("INSERT INTO barcodes VALUES(?,?,?,?,?,?)", [
                (1, "2026-11-22 07:59:59", "A", "PARTAolder", "ok", "65"),
                (2, "2026-11-22 08:06:00", "A", "PARTAfresh", "ok", "65"),
                (3, "2026-11-22 08:06:02", "B", "PARTBbad", "duplicate", "75"),
                (4, "2026-11-22 08:06:08", "B", "PARTBfresh", "정상", "75"),
            ])
        config = self.root / "config.json"
        spec = {"part_rules": [{"part_no":"PARTA","size":"65","group":"G","scanner":"A"},
                                {"part_no":"PARTB","size":"75","group":"G","scanner":"B"}]}
        config.write_text(json.dumps({"barcode": spec}))
        before = {p: sha256(p.read_bytes()).hexdigest() for p in (config, archive)}
        self.assertIsNone(BarcodeSource(self.root, data).current(datetime(2026,11,22,8,0,tzinfo=SHANGHAI)))
        now = datetime(2026,11,22,8,10,tzinfo=SHANGHAI)
        self.assertEqual(BarcodeSource(self.root, data).current(now), {"part":"PARTB","model":"75","lane":"B"})
        self.assertEqual(BarcodeSource(self.root, data, "A").current(now), {"part":"PARTA","model":"65","lane":"A"})
        self.assertIsNone(BarcodeSource(self.root, data).current(now + timedelta(minutes=35)))
        self.assertEqual(before, {p: sha256(p.read_bytes()).hexdigest() for p in before})
        self.assertFalse((data / "barcode-part-registry.sqlite3").exists())

    def test_picpath_only_exposes_stable_originals_and_rejects_changed_or_wrong_camera(self):
        pic = self.root / "Pic"
        path = pic / "Cam1" / "原图" / "OK" / "20261122154500_22.bmp"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"BMsynthetic")
        now = time()
        os.utime(path, (now-60, now-60))
        recent = path.with_name("20261122154501_23.bmp")
        recent.write_bytes(b"BMnew")
        captured = pic / "2026-11-22" / "Cam2" / "截图" / "NG" / "20261122154500_22.bmp"
        captured.parent.mkdir(parents=True)
        captured.write_bytes(b"BMscreen")
        (path.parent / "20261122154502_24.bmp").symlink_to(path)
        config = self.root / "config.ini"
        config.write_text("[SYSTEM]\nPicPath=Pic\n[DB]\nsecret=unread-output\n")
        source = PicPath(config, self.root / "workspace")
        records = source.list_images()
        self.assertEqual(len(records), 1)
        ref = records[0]["id"]
        self.assertEqual(source.read_image(ref, slot="Cam1"), b"BMsynthetic")
        with self.assertRaises(RecipeError):
            source.read_image(ref, slot="Cam2")
        with self.assertRaises(RecipeError):
            source.read_image(str(path))
        self.assertNotIn(str(self.root), repr(records))
        path.write_bytes(b"BMchanged")
        with self.assertRaises(RecipeError):
            source.read_image(ref)
