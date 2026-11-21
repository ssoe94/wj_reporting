"""Synthetic, hardware-free checks against reference output and handoff invariants."""

from contextlib import closing
from datetime import timedelta
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from field_agent.ledger import Ledger
from field_agent.protocol import event_time, timestamp
from field_agent.weigh.app import WeighApp
from field_agent.weigh.devices import FakePrinter, FakeScale, FakeScanner
from field_agent.weigh import issuer_policy
from field_agent.weigh.serials import make_barcode
from field_pilot.diagnostics import write_json

from field_replacement.weigh import handoff
from field_replacement.weigh.__main__ import _offline
from field_replacement.weigh.live_settings import LiveSettings, load_active
from field_replacement.weigh.render import ApprovedSettings, render
from field_replacement.weigh.store import CompactWeighStore


DAY = "2026-01-02"
NOW = DAY + "T08:00:00.000+08:00"
PART = "TST10000001"
STATION = "SYNTH-STATION"
CODE = {"site_code": "S", "vendor_code": "YN"}
SOURCE_PART = {"label_part_no": "MEZ-SYNTHETIC", "color_ko": "합성", "color_zh": "合成",
               "color_zpl": "SYN", "revision": "01", "label_model_text": "TEST"}
TUNING = {"zpl_darkness": 7, "zpl_speed": 3, "print_offset_x_mm": "-1.2", "print_offset_y_mm": "1.5"}


def config(model="OLED 55 - C7/97", language="zpl", label_mode="device"):
    return {
        "mode": "production", **CODE, "render": {"language": language, "config": TUNING},
        "products": [{
            "part_no": PART, "model": model, "name": "Synthetic",
            "unit_weight_g": "20", "calibration_g": ["20", "40", "60", "80", "100"],
            "calibrated_at": NOW, "scanner": "ANY", "label_mode": label_mode,
            "render_part": {"side": "A" if model == "65" else "", **SOURCE_PART},
        }],
    }


def policy(revision=1):
    return {"station_id": STATION, "revision": revision,
            "grants": [{"namespace": "SYN", "part_no": PART, "assignment_id": 1, "transfer": None}]}


class NativeGoldenTests(unittest.TestCase):
    """Hashes generated from weighing_laptop_current.zip, not the replacement."""

    def test_reference_exact_rows_for_all_column_counts(self):
        expected = {
            ("zpl", 1): "ce2703a08f116b79e1ecdd3683b39bdd3d79b1786b373acc3a8f4ac9a5fc3533",
            ("zpl", 2): "7a519cf131bc815c779003dfcc83710b06c69df4093cc8994f4b1d8ae673fe74",
            ("zpl", 3): "779fa081e8ece1ba32c5d529dfadc1fb0759943a60f83c86d741a125a85df08e",
            ("tspl", 1): "084f16b1a1313900a1b0b8761c48170551e95545d868818508019f9813638cbf",
            ("tspl", 2): "5c08974b830cd7d86c5a282316164a40764d50fda611399257318510b7c5c518",
            ("tspl", 3): "9aad60b319f65deacf261e26c26507a0bd5c8419aea54a8d32e2a3c44d721dee",
        }
        for language in ("zpl", "tspl"):
            models = (("OLED 55 - C7/97", "", "peel"), ("65", "A", "device"), ("75", "", "device"))
            for columns, (model, side, mode) in enumerate(models, 1):
                with self.subTest(language=language, columns=columns):
                    recipe = {"part": {"size": model, "side": side, "part_no": PART, **SOURCE_PART},
                              "language": language, "config": TUNING, "label_mode": mode}
                    frame, cells = render(recipe, PART + "SYN6120001")
                    self.assertEqual(len(cells), columns)
                    self.assertEqual(sha256(frame[0] + b"".join(cells) + frame[1]).hexdigest(),
                                     expected[language, columns])


class CompactRuntimeTests(unittest.TestCase):
    def setUp(self):
        stage = TemporaryDirectory()
        self.addCleanup(stage.cleanup)
        self.root = Path(stage.name)
        self.settings = ApprovedSettings(config(), self.root, fake=True)
        self.ledger = Ledger(self.root / "field-events.sqlite3", STATION)
        self.addCleanup(self.ledger.close)
        issuer_policy.apply(self.ledger, policy(), weigh_schema=CompactWeighStore.schema)
        self.settings.record_recipes()
        handoff.setup_guard(self.ledger, allow_create=True)
        self.ticks, self.now = 0.0, event_time(NOW)
        self.printer = FakePrinter()
        self._app()

    def _app(self):
        self.app = WeighApp(self.ledger, self.settings, (FakeScale(), self.printer, FakeScanner(), None),
                            lambda **_: None, clock=lambda: timestamp(self.now), tick=lambda: self.ticks,
                            store_factory=CompactWeighStore)

    def feed(self, grams):
        for _ in range(14):
            self.ticks += 0.1
            self.now += timedelta(milliseconds=100)
            self.app.scale.add_weight(grams, "US", "GS")
            self.app.feed_scale(self.app.scale.read())

    def js(self):
        with self.ledger.read() as conn:
            return [dict(row) for row in conn.execute("SELECT * FROM weigh_jobs ORDER BY sequence")]

    def test_weight_cutoff_serial_print_and_duplicate(self):
        self.feed(0)
        self.feed(21)
        self.assertEqual(self.app.last_result["result"], "ng")  # Exact 5% boundary.
        self.assertEqual(self.js(), [])
        self.feed(0)
        self.feed(20)
        reserved, = self.js()
        self.assertEqual(reserved["serial"], 1)
        self.assertEqual(self.app.dispatch_once(), "submitted")
        frames, cells = render(self.settings.render_recipes[PART], reserved["barcode"])
        self.assertEqual(self.printer.sent, [frames[0] + cells[0] + frames[1]])
        self.assertEqual(self.app.reread(reserved["barcode"], "W")["status"], "ok")
        self._app()
        self.assertEqual(self.app.reread(reserved["barcode"], "A")["status"], "duplicate")
        expected = sha256(self.printer.sent[0]).hexdigest()
        self.assertEqual(self.app.store.payload_proof(reserved["job_id"])["sha256"], expected)
        with self.ledger.read() as conn:
            jobs = {row["name"] for row in conn.execute("PRAGMA table_info(weigh_jobs)")}
            rows = {row["name"] for row in conn.execute("PRAGMA table_info(weigh_rows)")}
            self.assertTrue({"recipe_id", "label_sha"} <= jobs)
            self.assertNotIn("payload", rows)
            self.assertNotIn("fragments", jobs)
        self.assertEqual(list(self.root.rglob("*.zpl")), [])
        self.assertNotIn(b"^XA", self.ledger.path.read_bytes())

    def test_interrupted_attempt_recovers_without_duplicate_print(self):
        self.feed(0)
        self.feed(20)
        row, _attempt = self.app.store.begin_dispatch()
        self.assertTrue(row["payload"])
        self._app()
        self.assertEqual(self.app.state["uncertain"], 1)
        self.assertIsNone(self.app.dispatch_once())
        self.assertEqual(self.printer.sent, [])
        self.assertEqual(self.app.reread(self.js()[0]["barcode"], "W")["status"], "uncertain")

    def test_known_unsent_retries_from_exact_recipe_but_mismatch_blocks(self):
        self.feed(0)
        self.feed(20)
        before = self.js()[0]
        self.printer.inject("rejected_unsent")
        # Test the documented device-transport safe exception explicitly.
        self.assertEqual(self.app.dispatch_once(), "not_sent")
        self.assertEqual(self.js()[0]["state"], "waiting")
        self.ticks += 3.0
        self.assertEqual(self.app.dispatch_once(), "submitted")
        self.assertEqual(self.js()[0]["serial"], before["serial"])
        recipe = self.root / "approved-render-inputs" / (before["recipe_id"] + ".json")
        source = json.loads(recipe.read_text())
        source["config"]["zpl_darkness"] = 9
        recipe.write_text(json.dumps(source))
        with self.assertRaises(ValueError):
            self.app.store.payload_proof(before["job_id"])

    def test_independent_serial_guard_survives_missing_commit(self):
        # Model power loss after the safety ceiling but before the business commit.
        handoff.reserve_guard(self.ledger, DAY, PART, 4, 1)
        self.feed(0)
        self.feed(20)
        self.assertEqual(self.js()[0]["serial"], 5)
        self.assertEqual(handoff.guard_ceiling(self.ledger, PART, "612"), 5)


class HandoffTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        self.old = root / "synthetic-legacy"
        (self.old / "production").mkdir(parents=True)
        self.backup = root / "backup"
        self.backup.mkdir()
        self.data = root / "replacement" / "data"
        self.data.mkdir(parents=True)
        write_json(self.data.parent / "replacement.json", {
            "app": "weigh_label", "station_id": STATION, "language": "zh", "legacy_root": str(self.old),
        })
        self.policy = self.data / "test-policy.json"
        write_json(self.policy, policy())
        write_json(self.data / "weigh.json", config())
        self.print = self.old / "production" / "production.sqlite3"
        self.scan = self.old / "production" / "scans.sqlite3"
        self._legacy_tables()
        self.mock = patch.object(handoff, "check_legacy_stopped")
        self.mock.start()
        self.addCleanup(self.mock.stop)

    def _legacy_tables(self):
        old_code = make_barcode(PART, 8, CODE, event_time(NOW).date())
        with closing(sqlite3.connect(self.print)) as db, db:
            db.executescript("""
                CREATE TABLE serials(print_date TEXT,part_no TEXT,last_serial INTEGER, PRIMARY KEY(print_date,part_no));
                CREATE TABLE jobs(job_id TEXT PRIMARY KEY,print_date TEXT,part_no TEXT,model TEXT,
                   quantity INTEGER,first_serial INTEGER,last_serial INTEGER,status TEXT,barcodes_json TEXT);
                CREATE TABLE print_queue(job_id TEXT,state TEXT);
                CREATE TABLE reconciliations(job_id TEXT,confirmed_quantity INTEGER);
                CREATE TABLE automatic_releases(job_id TEXT);
                CREATE TABLE transport_rejections(job_id TEXT);
                CREATE TABLE queue_delivery_gate(job_id TEXT);
                CREATE TABLE physical_row_attempts(outcome TEXT);
            """)
            db.execute("INSERT INTO serials VALUES(?,?,?)", (DAY, PART, 4))
            db.execute("INSERT INTO jobs VALUES('legacy-job',?,?,'OLED 55 - C7/97',1,8,8,'submitted',?)",
                       (DAY, PART, json.dumps([old_code])))
        with closing(sqlite3.connect(self.scan)) as db, db:
            db.executescript("""CREATE TABLE label_confirmations(barcode TEXT PRIMARY KEY,scan_id INTEGER);
                CREATE TABLE external_confirmations(barcode TEXT PRIMARY KEY,scan_id INTEGER);""")
            db.execute("INSERT INTO label_confirmations VALUES(?,1)", (old_code,))

    def import_floor(self):
        return handoff.import_floor(self.data, self.old, None, None, self.policy)

    def test_cutover_uses_reserved_job_floor_and_duplicate_history_without_legacy_write(self):
        before = (self.print.read_bytes(), self.scan.read_bytes())
        self.assertTrue(self.import_floor()["cutover_ready"])
        self.assertEqual(before, (self.print.read_bytes(), self.scan.read_bytes()))
        with closing(Ledger(self.data / "field-events.sqlite3", STATION)) as ledger:
            settings = ApprovedSettings(config(), self.data)
            settings.cutover, settings.cutover_print_db, settings.cutover_scan_db = handoff.validated_sources(
                self.data, {"station_id": STATION, "legacy_root": str(self.old)}, settings, ledger,
            )
            store = CompactWeighStore(ledger, settings, clock=lambda: NOW)
            with ledger.read() as db:
                self.assertEqual(store._reservation(db, PART, NOW, 1), (9, None))
            prior_code = make_barcode(PART, 8, CODE, event_time(NOW).date())
            self.assertEqual(store.reread(prior_code, "W")["status"], "duplicate")
        self.assertEqual(before, (self.print.read_bytes(), self.scan.read_bytes()))

    def test_sidecar_or_open_job_refuses_import(self):
        Path(str(self.print) + "-wal").write_bytes(b"write not checkpointed")
        with self.assertRaisesRegex(ValueError, "journal contains"):
            self.import_floor()
        Path(str(self.print) + "-wal").unlink()
        with closing(sqlite3.connect(self.print)) as db, db:
            db.execute("INSERT INTO print_queue VALUES('legacy-job','dispatching')")
        with self.assertRaisesRegex(ValueError, "Resolve old"):
            self.import_floor()

    def test_new_catalog_grant_checks_historical_namespace_at_cutover(self):
        part = "TST10000002"
        requested = policy(revision=2)
        requested["grants"].append({"namespace": "SYN", "part_no": part, "assignment_id": 2, "transfer": None})
        write_json(self.policy, requested)
        mismatched = make_barcode(part, 4, {"site_code": "S", "vendor_code": "ZZ"}, event_time(NOW).date())
        with closing(sqlite3.connect(self.print)) as db, db:
            db.execute("INSERT INTO jobs VALUES('new-grant',?,?,'75',1,4,4,'submitted',?)",
                       (DAY, part, json.dumps([mismatched])))
        with self.assertRaisesRegex(ValueError, "original barcode namespace"):
            self.import_floor()

    def test_offline_transfer_confirms_granted_calibration_from_local_revision(self):
        part = "TST10000002"
        station = {"station_id": STATION, "legacy_root": str(self.old)}

        def sealed(ledger):
            settings = ApprovedSettings(config(), self.data)
            settings.cutover, settings.cutover_print_db, settings.cutover_scan_db = handoff.validated_sources(
                self.data, station, settings, ledger,
            )
            return settings

        self.import_floor()
        with closing(Ledger(self.data / "field-events.sqlite3", STATION)) as ledger:
            app = WeighApp(ledger, sealed(ledger), (FakeScale(), FakePrinter(), FakeScanner(), None),
                           lambda **_: None, clock=lambda: NOW, store_factory=CompactWeighStore)
            settings = LiveSettings(app).apply(
                lambda raw: raw["products"].append(dict(raw["products"][0], part_no=part)), reason="catalog",
            )
            self.assertNotIn(part, settings.products)

        approved = policy(revision=2)
        approved["grants"].append({
            "namespace": "SYN", "part_no": part, "assignment_id": 2,
            "transfer": {"previous_id": 3, "ceilings": [{"print_date": DAY, "serial_floor": 23}]},
        })
        write_json(self.policy, approved)
        self.import_floor()
        with closing(Ledger(self.data / "field-events.sqlite3", STATION)) as ledger:
            settings = load_active(ledger, sealed(ledger))
            self.assertIn(part, settings.products)
            store = CompactWeighStore(ledger, settings, clock=lambda: NOW)
            with ledger.read() as db:
                self.assertEqual(store._reservation(db, part, NOW, 1), (None, issuer_policy.TRANSFER_REQUIRED))

            confirm = issuer_policy.confirm_transfer
            with (
                patch("field_replacement.weigh.__main__.check_legacy_stopped"),
                patch.object(issuer_policy, "confirm_transfer", side_effect=lambda *args: confirm(*args, clock=lambda: NOW)),
            ):
                result = _offline(self.data, part=part, reason="Synthetic transfer verification")
            self.assertEqual(result, {"transfer_confirmed": True, "print_date": DAY})
            with ledger.read() as db:
                self.assertEqual(store._reservation(db, part, NOW, 1), (24, None))

    def test_carry_resumes_after_original_commit_and_proves_backup(self):
        self.import_floor()
        with closing(Ledger(self.data / "field-events.sqlite3", STATION)) as ledger:
            handoff.reserve_guard(ledger, DAY, PART, 14, 9)
        before = sha256(self.print.read_bytes()).hexdigest()
        self.assertTrue(handoff.carry_forward(self.data, None, self.backup)["original_unchanged"])
        apply_ceiling = handoff._apply_legacy_ceiling

        def interrupted(*args):
            apply_ceiling(*args)
            raise OSError("Synthetic crash after original commit")

        with patch.object(handoff, "_apply_legacy_ceiling", side_effect=interrupted):
            with self.assertRaises(OSError):
                handoff.carry_forward(self.data, None, self.backup, apply=True)
        self.assertNotEqual(sha256(self.print.read_bytes()).hexdigest(), before)
        receipt = handoff.carry_forward(self.data, None, self.backup, apply=True)
        self.assertTrue(receipt["legacy_may_resume"])
        self.assertEqual(receipt["backup_sha256"], before)
        self.assertEqual(len(list(self.backup.iterdir())), 1)
        check = handoff.carry_forward(self.data, None, self.backup, verify=True)
        self.assertTrue(check["verified"])
        with closing(sqlite3.connect(self.print)) as old:
            self.assertEqual(old.execute("SELECT last_serial FROM serials").fetchone()[0], 14)


if __name__ == "__main__":
    unittest.main()
