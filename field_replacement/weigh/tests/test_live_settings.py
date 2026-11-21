"""Exercise immediate local edits and frozen queued jobs without hardware."""

from copy import deepcopy
import json
import sqlite3
import unittest
from unittest.mock import patch

from field_agent.weigh import issuer_policy
from field_agent.weigh.rules import CalibrationSession
from field_agent.weigh.settings import hash_json
from field_replacement.weigh.live_settings import LiveSettings, load_active
from field_replacement.weigh.render import ApprovedSettings
from field_replacement.weigh.store import CompactWeighStore
from field_replacement.weigh.tests import test_compact


class LiveSettingsTests(unittest.TestCase):
    def setUp(self):
        fixture = test_compact.CompactRuntimeTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.base = fixture.settings
        self.manager = LiveSettings(fixture.app)

    def reopen(self):
        self.fixture.settings = load_active(self.fixture.ledger, self.base)
        self.fixture._app()
        self.manager = LiveSettings(self.fixture.app)

    def test_calibration_applies_at_once_without_losing_existing_serials(self):
        fixture = self.fixture
        fixture.feed(0)
        fixture.feed(20)
        self.assertEqual(fixture.app.dispatch_once(), "submitted")
        session = CalibrationSession("OLED 55 - C7/97", test_compact.PART, 0)
        for quantity in range(1, 6):
            session.record(quantity, quantity * 40)
        profile = session.finish()

        def change(raw):
            raw["products"][0].update(unit_weight_g="40",
                                      calibration_g=[str(weight) for weight in profile.calibration_g],
                                      calibrated_at=profile.calibrated_at)

        self.manager.apply(change, reason="calibration")
        fixture.feed(0)
        fixture.feed(40)
        self.assertEqual([job["serial"] for job in fixture.js()], [1, 2])
        self.assertEqual(fixture.app.last_result["quantity"], 1)
        self.assertEqual(fixture.app.store.product.profile, profile)
        self.reopen()
        self.assertEqual(fixture.app.store.product.profile, profile)

    def test_tuning_keeps_waiting_job_and_applied_recipes_reproducible(self):
        fixture = self.fixture
        fixture.feed(0)
        fixture.feed(20)
        first, = fixture.js()
        saved = fixture.app.store.payload_proof(first["job_id"])
        before = self.manager.raw()

        def change(raw):
            raw["render"]["config"]["zpl_darkness"] = 9

        preview = self.manager.preview(change, reason="tuning")
        self.assertEqual(preview.render_recipes[test_compact.PART]["config"]["zpl_darkness"], 9)
        self.assertEqual(self.manager.raw(), before)
        self.manager.apply(change, reason="tuning")
        after = self.manager.raw()
        original_recipe = self.base.data / "approved-render-inputs" / (first["recipe_id"] + ".json")
        original_recipe.unlink()
        self.assertEqual(fixture.app.dispatch_once(), "submitted")
        self.assertEqual(fixture.app.store.payload_proof(first["job_id"]), saved)
        fixture.feed(0)
        fixture.feed(20)
        second = fixture.js()[-1]
        self.assertNotEqual(first["recipe_id"], second["recipe_id"])
        self.assertNotEqual(first["config_version"], second["config_version"])
        self.assertEqual(second["serial"], first["serial"] + 1)
        expected = fixture.app.store.payload_proof(second["job_id"])
        with fixture.ledger.read() as conn:
            revision, = conn.execute("SELECT * FROM compact_settings_revisions").fetchall()
            backups = {row["digest"]: json.loads(row["content"])
                       for row in conn.execute("SELECT * FROM compact_settings_snapshots")}
            event = json.loads(conn.execute(
                "SELECT payload FROM events WHERE seq=?", (revision["event_seq"],)
            ).fetchone()[0])
        self.assertEqual(backups[revision["before_digest"]], before)
        self.assertEqual(backups[revision["after_digest"]], after)
        self.assertEqual(event["detail"]["settings_sha256"], hash_json(after))
        self.assertNotIn("render", event["detail"])
        self.reopen()
        self.assertEqual(self.manager.raw(), after)
        self.assertEqual(fixture.app.store.payload_proof(second["job_id"]), expected)

    def test_device_changes_are_blocked_while_waiting_and_audit_is_atomic(self):
        fixture = self.fixture
        fixture.feed(0)
        fixture.feed(20)
        raw = self.manager.raw()

        def device(config):
            config["devices"] = {"printer": {"printer_mode": "windows_raw", "windows_printer": "SYNTH"}}

        with self.assertRaisesRegex(ValueError, "pending print"):
            self.manager.apply(device, reason="device", hardware=True)
        with self.assertRaisesRegex(ValueError, "device editor"):
            self.manager.apply(device, reason="tuning")
        self.assertEqual(fixture.app.dispatch_once(), "submitted")
        with patch.object(fixture.app.store, "_emit", side_effect=sqlite3.OperationalError("simulated crash")):
            with self.assertRaises(RuntimeError):
                self.manager.apply(device, reason="device", hardware=True)
        with fixture.ledger.read() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM compact_settings_snapshots").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT count(*) FROM compact_settings_recipes").fetchone()[0], 0)
        self.reopen()
        self.assertEqual(self.manager.raw(), raw)

    def test_new_tuning_automatically_drains_previous_frozen_partial_row(self):
        raw = test_compact.config(model="75")
        fixture = test_compact.CompactRuntimeTests()
        with patch.object(test_compact, "config", return_value=raw):
            fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        manager = LiveSettings(fixture.app)
        fixture.feed(0)
        fixture.feed(20)
        old_job, = fixture.js()
        proof = fixture.app.store.payload_proof(old_job["job_id"])
        self.assertEqual(fixture.app.state["partial"], 1)
        manager.apply(lambda raw: raw["render"]["config"].update(zpl_darkness=9), reason="tuning")
        self.assertEqual(fixture.app.state["partial"], 1)
        self.assertIsNone(fixture.app.dispatch_once())
        fixture.feed(0)
        fixture.feed(20)
        self.assertEqual(fixture.app.state["partial"], 0)
        self.assertEqual(fixture.app.dispatch_once(), "submitted")
        self.assertEqual(fixture.app.store.payload_proof(old_job["job_id"]), proof)
        self.assertEqual([job["state"] for job in fixture.js()], ["submitted", "waiting"])
        self.assertEqual(fixture.app.state["partial"], 1)
        self.assertIsNone(fixture.app.dispatch_once())
        with fixture.ledger.read() as conn:
            event, = conn.execute("SELECT payload FROM events WHERE kind='queue.partial_flush'").fetchall()
        self.assertEqual(json.loads(event["payload"])["reason"], "print_tuning_boundary")

    def test_catalog_only_part_and_issuer_namespace_are_separate(self):
        name = "TST10000002"

        def add(raw):
            item = deepcopy(raw["products"][0])
            for field in ("unit_weight_g", "calibration_g", "calibrated_at"):
                del item[field]
            item.update(part_no=name, name=name)
            raw["products"].append(item)

        effective = self.manager.apply(add, reason="catalog")
        self.assertIn(name, effective.catalog)
        self.assertFalse(effective.catalog[name]["calibrated"])
        self.assertNotIn(name, effective.products)
        self.assertIsNotNone(effective.render_recipes[name])
        with self.assertRaisesRegex(ValueError, "issuer namespace"):
            self.manager.apply(lambda raw: raw.update(vendor_code="ZZ"), reason="catalog")
        self.reopen()
        self.assertIn(name, self.fixture.app.settings.catalog)

    def test_production_calibration_saves_before_issuer_grant(self):
        fixture = self.fixture
        self.base = ApprovedSettings(test_compact.config(), fixture.root)
        self.reopen()
        part = "TST10000002"

        def add(raw):
            item = deepcopy(raw["products"][0])
            for field in ("unit_weight_g", "calibration_g", "calibrated_at"):
                del item[field]
            item.update(part_no=part, name="Unassigned synthetic")
            raw["products"].append(item)

        def calibrate(raw):
            raw["products"][1].update(unit_weight_g="47", calibration_g=["47", "94", "141", "188", "235"],
                                      calibrated_at=test_compact.NOW)

        self.manager.apply(add, reason="catalog")
        applied = self.manager.apply(calibrate, reason="calibration")
        self.assertTrue(applied.catalog[part]["calibrated"])
        self.assertNotIn(part, applied.products)
        self.assertEqual(self.manager.raw()["products"][1]["unit_weight_g"], "47")
        self.reopen()
        self.assertNotIn(part, fixture.app.settings.products)

        newer = test_compact.policy(revision=2)
        competing = {"namespace": "ZZZ", "part_no": part, "assignment_id": 2, "transfer": None}
        newer["grants"].append(competing)
        issuer_policy.apply(fixture.ledger, newer, weigh_schema=CompactWeighStore.schema)
        self.reopen()
        self.assertNotIn(part, fixture.app.settings.products)

        approved = test_compact.policy(revision=3)
        approved["grants"].append(dict(competing, namespace="SYN"))
        issuer_policy.apply(fixture.ledger, approved, weigh_schema=CompactWeighStore.schema)
        self.reopen()
        self.assertEqual(fixture.app.settings.products[part].profile.unit_weight_g, 47)
