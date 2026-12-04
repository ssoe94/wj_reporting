from datetime import date
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase

from field_agent.protocol import encode
from field_agent.weigh.serials import get_date_code, make_barcode
from field_agent.weigh.settings import hash_json
from field_replacement.weigh.label_revisions import (
    MAX_BYTES, PRODUCTION_BARCODE, SAMPLE, SCHEMA, LabelRevisions, normalize,
    preview_revision, render_revision, test_payload as sample_payload,
)


PART = "SYNTH-MODEL"
CODES = {"site_code": "Z", "vendor_code": "R1"}
DAY = date(2026, 12, 31)


def recipe(size="75", part=PART, **config):
    return {"language": "zpl", "label_mode": "device", "label_namespace": "ZR1",
            "config": {"dpi": 300, **config}, "part": {
                "size": size, "part_no": part, "side": "", "label_part_no": "MEZ-SYNTH",
                "color_ko": "", "color_zh": "", "color_zpl": "BLACK", "revision": "00",
            }}


def document(group="70/75", heading="70/75", parts=()):
    return {"schema": SCHEMA, "group": group, "parts": list(parts), "kind": "fields", "body": [
        {"kind": "text", "x": 36, "y": 28, "height": 26, "width": 24, "text": heading},
        {"kind": "barcode", "x": 30, "y": 85, "height": 64, "module": 2, "text": "{barcode}"},
        {"kind": "text", "x": 35, "y": 179, "height": 20, "width": 16, "text": "{part_no} {date_code} {serial}"},
    ]}


RAW = """^XA
^FO36,28^A0N,26,24^FD70/75^FS
^FO30,85^BY2,2,64^BCN,64,N,N,N^FD{barcode}^FS
^FO35,179^A0N,20,16^FD{part_no} {date_code} {serial}^FS
^XZ
"""


class LabelTemplateTests(TestCase):
    def test_typed_and_raw_produce_identical_protected_cells(self):
        source = document()
        raw = {**source, "kind": "zpl", "body": RAW}
        barcode = make_barcode(PART, 42, CODES, DAY)
        frames, cells = render_revision(recipe(), barcode, source)
        self.assertEqual((frames, cells), render_revision(recipe(), barcode, raw))
        self.assertEqual(len(cells), 3)
        for cell in cells:
            self.assertIn(f"{PART} {get_date_code(DAY)} {barcode[-4:]}".encode(), cell)
            self.assertEqual(cell.count(b"^GFA,"), 1)
            self.assertNotIn(b"^PQ", cell)
        self.assertEqual(frames[1], b"^PQ1,0,1,N\n^XZ\n")

    def test_raw_rejects_every_unapproved_printer_command(self):
        for command in ("^PQ100", "~JR", "^DFR:REUSE.ZPL", "^LH0,0", "^FH_", "^FR", "^GFA,1,1,1,00"):
            with self.subTest(command=command), self.assertRaisesRegex(ValueError, "label_zpl_command"):
                normalize({**document(), "kind": "zpl", "body": RAW.replace("^XZ", command + "^XZ")})

    def test_only_exact_context_tokens_describe_identity(self):
        wrong = document()
        wrong["body"][1]["text"] = "DISGUISE{barcode}"
        with self.assertRaisesRegex(ValueError, "label_barcode_token"):
            normalize(wrong)
        wrong = {**document(), "kind": "zpl", "body": RAW.replace("{date_code}", "FIXED")}
        with self.assertRaisesRegex(ValueError, "label_required_tokens"):
            normalize(wrong)
        wrong = {**document(), "kind": "zpl", "body": RAW.replace("{date_code}", "{serial.__class__}")}
        with self.assertRaisesRegex(ValueError, "label_field_text"):
            normalize(wrong)
        mismatched = make_barcode(PART, 42, {**CODES, "vendor_code": "AB"}, DAY)
        with self.assertRaisesRegex(ValueError, "label_barcode_identity"):
            render_revision(recipe(), mismatched, document())

    def test_production_and_test_identities_never_mix(self):
        # A DWS draft may target a real PART but preview/printing uses an
        # independent synthetic recipe and never consumes its identities.
        draft = document(parts=("NO-SYNTHETIC-RECIPE-ID",))
        preview = preview_revision(recipe(), draft)
        self.assertEqual((preview["width"], preview["height"], preview["columns"]), (709, 354, 3))
        self.assertEqual(preview["elements"][1]["text"], SAMPLE["barcode"])
        self.assertIsNone(PRODUCTION_BARCODE.fullmatch(SAMPLE["barcode"]))
        test_row = sample_payload(recipe(), draft)
        self.assertEqual(test_row.count(b"^GFA,"), 1)
        self.assertEqual(test_row.count(b"^PQ1,0,1,N"), 1)
        self.assertIn(b"TEST-NO-PROD TST TEST", test_row)
        self.assertNotIn(PART.encode(), test_row)
        with self.assertRaisesRegex(ValueError, "label_barcode_identity"):
            render_revision(recipe(), SAMPLE["barcode"], document())

    def test_geometry_blocks_overlap_quiet_zone_and_physical_shift(self):
        bad = document()
        bad["body"][1]["x"] = 5
        with self.assertRaisesRegex(ValueError, "label_geometry"):
            preview_revision(recipe(), bad)
        bad = document()
        bad["body"][0]["y"] = 88
        with self.assertRaisesRegex(ValueError, "label_geometry"):
            preview_revision(recipe(), bad)
        with self.assertRaisesRegex(ValueError, "label_registration"):
            preview_revision(recipe(print_offset_y_mm="-10"), document())

    def test_wrong_model_and_part_are_rejected(self):
        barcode = make_barcode(PART, 42, CODES, DAY)
        with self.assertRaisesRegex(ValueError, "label_scope_or_language"):
            render_revision(recipe("85"), barcode, document())
        with self.assertRaisesRegex(ValueError, "label_scope_or_language"):
            render_revision(recipe(), barcode, document(parts=("NOT-THIS-PART",)))


class LabelRevisionStoreTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name).resolve()
        self.vault = LabelRevisions(self.directory)

    def accept(self, revision):
        self.vault.approve(revision, "admin", "verified trial", validate=lambda _doc: None)

    def test_staged_dws_json_is_pending_then_published(self):
        source = self.directory / "label.json"
        source.write_bytes(encode(document()))
        revision = self.vault.import_file(source, "operator", "DWS proposal")
        self.assertIsNone(self.vault.approved_for(PART, "75"))
        self.assertEqual(self.vault.history()[0]["state"], "pending")
        self.accept(revision)
        self.assertEqual(self.vault.approved_selection(PART, "75"), (revision, document()))
        self.assertEqual(self.vault.history()[0]["actions"][0]["actor"], "admin")

    def test_approval_rejects_validator_failure(self):
        revision = self.vault.stage(document(), "operator", "draft")

        def reject(_doc):
            raise ValueError("verify stock")

        with self.assertRaisesRegex(ValueError, "verify stock"):
            self.vault.approve(revision, "admin", "trial", validate=reject)
        self.assertIsNone(self.vault.approved_for(PART, "75"))
        self.assertIsNone(self.vault.approved_for(PART, "85"))
        self.assertEqual(self.vault.history()[0]["state"], "pending")

    def test_group_and_exact_part_precedence_and_restore(self):
        group = self.vault.stage(document(), "admin", "75 first")
        latest = self.vault.stage(document(heading="V2"), "admin", "75 second")
        specific = self.vault.stage(document(heading="SPECIAL", parts=(PART,)), "admin", "PART-specific")
        other = self.vault.stage(document("85", "85"), "admin", "85 independent")
        for revision in (group, latest, specific, other):
            self.accept(revision)
        self.assertEqual(self.vault.approved_for("OTHER", "75"), self.vault.get(latest))
        self.assertEqual(self.vault.approved_for(PART, "75"), self.vault.get(specific))
        self.assertEqual(self.vault.approved_for(PART, "85"), self.vault.get(other))
        self.vault.restore(group, "admin", "use first group layout", validate=lambda _doc: None)
        self.assertEqual(self.vault.approved_for("OTHER", "75"), self.vault.get(group))
        self.assertEqual(self.vault.approved_for(PART, "75"), self.vault.get(specific))
        self.vault.reset(specific, "admin", "return PART to group layout")
        self.assertEqual(self.vault.approved_for(PART, "75"), self.vault.get(group))
        self.assertEqual(self.vault.history()[0]["state"], "active")

    def test_pending_cannot_be_restored_and_duplicate_approval_is_rejected(self):
        revision = self.vault.stage(document(), "operator", "local draft")
        with self.assertRaisesRegex(ValueError, "label_approval_state"):
            self.vault.restore(revision, "admin", "no earlier approval", validate=lambda _doc: None)
        self.accept(revision)
        with self.assertRaisesRegex(ValueError, "label_approval_state"):
            self.accept(revision)
        with sqlite3.connect(self.vault.path) as conn, self.assertRaises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM label_revision WHERE id=?", (revision,))

    def test_import_rejects_oversize_duplicate_json_and_link(self):
        candidate = self.directory / "label.json"
        candidate.write_bytes(b" " * (MAX_BYTES + 1))
        with self.assertRaisesRegex(ValueError, "label_document_size"):
            self.vault.import_file(candidate, "admin", "oversize")
        candidate.write_bytes(b'{"schema":"one","schema":"two"}')
        with self.assertRaisesRegex(ValueError, "label_document"):
            self.vault.import_file(candidate, "admin", "duplicate member")
        alias = self.directory / "link.json"
        alias.symlink_to(candidate)
        with self.assertRaisesRegex(ValueError, "label_local_file"):
            self.vault.import_file(alias, "admin", "symbolic link")
        self.assertFalse(self.vault.path.exists())

    def test_stage_rejects_nominal_overlap_before_recording(self):
        draft = document()
        draft["body"][0]["y"] = 86
        with self.assertRaisesRegex(ValueError, "label_geometry"):
            self.vault.stage(draft, "admin", "would collide with barcode")
        self.assertFalse(self.vault.path.exists())

    def test_production_jobs_bind_approved_revision_and_replay_after_reset(self):
        from contextlib import closing
        from decimal import Decimal
        from hashlib import sha256
        from types import SimpleNamespace

        from field_agent.ledger import Ledger
        from field_agent.protocol import event_time
        from field_agent.weigh import issuer_policy
        from field_agent.weigh.rules import CycleEvent, evaluate_weight
        from field_pilot.diagnostics import write_json
        from field_replacement.weigh import handoff
        from field_replacement.weigh.__main__ import _open_approved
        from field_replacement.weigh.live_settings import load_active
        from field_replacement.weigh.render import render
        from field_replacement.weigh.store import CompactWeighStore
        from field_replacement.weigh.tests.test_compact import (
            CODE, NOW, PART as FIXTURE_PART, STATION, HandoffTests, config,
        )

        legacy = HandoffTests()
        self.addCleanup(legacy.doCleanups)
        legacy.setUp()
        data = legacy.data.resolve()
        write_json(data / "weigh.json", config("75"))
        self.assertTrue(legacy.import_floor()["cutover_ready"])
        source_receipt = (data / handoff.CUTOVER).read_bytes()
        legacy_bytes = (legacy.print.read_bytes(), legacy.scan.read_bytes())
        protected = data.parent / "label-revisions"
        protected.mkdir()
        registry = LabelRevisions(protected)
        note = {"station_id": STATION, "legacy_root": str(legacy.old)}

        def startup(ledger):
            runtime = SimpleNamespace(ledger=ledger, settings=note)
            settings = load_active(ledger, _open_approved(data, runtime))
            self.assertEqual(settings.mode, "production")
            if any("label_revision" in r for r in settings.render_recipes.values()):
                settings.record_recipes()
            return settings

        def order(store):
            profile = store.product.profile
            decision = evaluate_weight(60, profile)
            cycle = CycleEvent("accepted", Decimal(60), decision)
            result = store.record(cycle, scale_mode="GS", scale_status="ST", moment=NOW)
            self.assertEqual((result["result"], result["quantity"]), ("ok", 3))
            self.assertNotIn("reservation_blocked", result)
            row, attempt = store.begin_dispatch()
            store.finish(row, attempt, "submitted")
            with store.ledger.read() as conn:
                jobs = [dict(job) for job in conn.execute(
                    "SELECT * FROM weigh_jobs WHERE row_id=? ORDER BY sequence", (row["row_id"],),
                )]
            return row, jobs

        def expected_row(recipe, barcodes):
            fields = [render(recipe, barcode) for barcode in barcodes]
            frames = fields[0][0]
            return frames[0] + b"".join(cells[index] for index, (_, cells) in enumerate(fields)) + frames[1]

        ledger_path = data / "field-events.sqlite3"
        with closing(Ledger(ledger_path, STATION)) as ledger:
            original = startup(ledger)
            base_recipe = original.render_recipes[FIXTURE_PART]
            base_version = original.products[FIXTURE_PART].version
            base_digest = original.base_config_digest
            draft = registry.stage(document(parts=(FIXTURE_PART,)), "admin", "candidate")
            pending = startup(ledger)
            self.assertEqual(pending.render_recipes[FIXTURE_PART], base_recipe)
            self.assertEqual(pending.products[FIXTURE_PART].version, base_version)
            row, jobs = order(CompactWeighStore(ledger, pending, clock=lambda: NOW))
            self.assertEqual([job["serial"] for job in jobs], [9, 10, 11])
            default_barcodes = [make_barcode(FIXTURE_PART, index, CODE, event_time(NOW).date())
                                for index in range(9, 12)]
            self.assertEqual([job["barcode"] for job in jobs], default_barcodes)
            baseline = expected_row(base_recipe, default_barcodes)
            self.assertEqual(row["payload"], baseline)
            self.assertEqual(row["payload_sha"], sha256(baseline).hexdigest())
            self.assertTrue(all(job["recipe_id"] == hash_json(base_recipe) for job in jobs))

        registry.approve(draft, "admin", "verified test print", validate=lambda _doc: None)
        with closing(Ledger(ledger_path, STATION)) as ledger:
            approved = startup(ledger)
            self.assertEqual((approved.base_config_digest, approved.config_digest), (base_digest, base_digest))
            self.assertNotEqual(approved.products[FIXTURE_PART].version, base_version)
            revised = approved.render_recipes[FIXTURE_PART]
            self.assertEqual(revised["label_revision_id"], draft)
            self.assertEqual(revised["label_revision"], registry.get(draft))
            store = CompactWeighStore(ledger, approved, clock=lambda: NOW)
            row, jobs = order(store)
            self.assertEqual([job["serial"] for job in jobs], [12, 13, 14])
            actual_barcodes = [job["barcode"] for job in jobs]
            expected = expected_row(revised, actual_barcodes)
            self.assertEqual(row["payload"], expected)
            self.assertNotEqual(expected, expected_row(base_recipe, actual_barcodes))
            digest = hash_json(revised)
            self.assertTrue(all(job["recipe_id"] == digest for job in jobs))
            effective_version = issuer_policy.effective_version(
                approved.products[FIXTURE_PART].version, store.issuer_sha256,
            )
            self.assertTrue(all(job["config_version"] == effective_version for job in jobs))
            saved_id = jobs[0]["job_id"]
            proof = store.payload_proof(saved_id)
            self.assertEqual(proof["sha256"], sha256(expected).hexdigest())

        same_body = registry.stage(registry.get(draft), "admin", "separate review of same body")
        registry.approve(same_body, "admin", "verified again", validate=lambda _doc: None)
        with closing(Ledger(ledger_path, STATION)) as ledger:
            revised_again = startup(ledger).render_recipes[FIXTURE_PART]
            self.assertEqual(revised_again["label_revision_id"], same_body)
            self.assertNotEqual(hash_json(revised_again), digest)
            self.assertEqual(expected_row(revised_again, actual_barcodes), expected)

        registry.reset(same_body, "admin", "return default")
        with closing(Ledger(ledger_path, STATION)) as ledger:
            reset = startup(ledger)
            self.assertEqual((reset.base_config_digest, reset.config_digest), (base_digest, base_digest))
            self.assertEqual(reset.products[FIXTURE_PART].version, base_version)
            self.assertEqual(reset.render_recipes[FIXTURE_PART], base_recipe)
            restored = CompactWeighStore(ledger, reset, clock=lambda: NOW)
            self.assertEqual(restored.payload_proof(saved_id), proof)
        self.assertEqual((data / handoff.CUTOVER).read_bytes(), source_receipt)
        self.assertEqual((legacy.print.read_bytes(), legacy.scan.read_bytes()), legacy_bytes)

    def test_read_default_creates_no_database_or_directory(self):
        empty = LabelRevisions(self.directory / "absent")
        self.assertIsNone(empty.approved_for(PART, "75"))
        self.assertEqual(empty.history(), [])
        self.assertFalse(empty.directory.exists())
