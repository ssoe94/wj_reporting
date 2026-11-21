"""Production editor adapters keep immediate settings and queued recipes separate."""

from hashlib import sha256
import json
import unittest

from field_replacement.weigh.live_settings import LiveSettings, load_active
from field_replacement.weigh.native.label_elements import SETTING
from field_replacement.weigh.render import render
from field_replacement.weigh.station.label_editor import save_layout
from field_replacement.weigh.station.part_catalog import CatalogError, PartCatalog
from field_replacement.weigh.tests import test_compact


class StationEditorsTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_compact.CompactRuntimeTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.manager = LiveSettings(self.fixture.app)
        self.catalog = PartCatalog(self.manager)
        self.model = "OLED 55 - C7/97"

    def test_catalog_add_update_and_disable_use_immediate_durable_settings(self):
        new_code = "SYNTH-NEW-01"
        part = self.catalog.add({
            "size": self.model, "part_no": new_code, "side": "",
            "label_part_no": "", "color_ko": "", "color_zh": "", "color_zpl": "",
            "revision": "01",
        })
        self.assertEqual(part.label_part_no, test_compact.SOURCE_PART["label_part_no"])
        self.assertIn(new_code, self.fixture.app.settings.catalog)
        self.assertNotIn(new_code, self.fixture.app.settings.products)
        self.catalog.update((self.model, new_code), {"revision": "02"})
        self.assertEqual(self.fixture.app.settings.catalog[new_code]["part"].revision, "02")
        self.catalog.delete((self.model, new_code))
        self.assertNotIn(new_code, {part.part_no for part in self.catalog.list_parts()})
        with self.assertRaises(CatalogError):
            self.catalog.add({
                "size": self.model, "part_no": new_code, "side": "",
                "label_part_no": "", "color_ko": "", "color_zh": "", "color_zpl": "",
                "revision": "01",
            })
        restored = load_active(self.fixture.ledger, self.fixture.settings)
        self.assertFalse(restored.catalog[new_code]["enabled"])
        self.assertEqual(restored.catalog[new_code]["part"].revision, "02")
        with self.fixture.ledger.read() as conn:
            rows = conn.execute(
                """SELECT r.reason,b.content FROM compact_settings_revisions r
                   JOIN compact_settings_snapshots b ON b.digest=r.before_digest ORDER BY r.id"""
            ).fetchall()
        self.assertEqual([row["reason"] for row in rows], ["catalog"] * 3)
        self.assertEqual(len(json.loads(rows[0]["content"])["products"]), 1)

    def test_edit_changes_next_recipe_and_old_queued_recipe_remains_reproducible(self):
        self.fixture.feed(0)
        self.fixture.feed(20)
        job, = self.fixture.js()
        def label_bytes(recipe):
            frame, cells = render(recipe, job["barcode"])
            return frame[0] + b"".join(cells) + frame[1]

        old = label_bytes(self.fixture.app.settings.render_recipes[test_compact.PART])
        layout = {
            self.model + "|small_oled": {
                "heading": {"dx_01mm": 1, "text_by_part": {test_compact.PART + "|": "QA"}},
            },
        }
        settings = save_layout(self.manager, layout)
        live = settings.render_recipes[test_compact.PART]
        self.assertEqual(live["config"][SETTING], layout)
        self.assertNotEqual(sha256(label_bytes(live)).digest(), sha256(old).digest())
        with self.fixture.ledger.read() as conn:
            former = conn.execute("SELECT content FROM compact_settings_recipes WHERE digest=?",
                                  (job["recipe_id"],)).fetchone()
        self.assertEqual(label_bytes(json.loads(former["content"])), old)
        self.assertEqual(self.fixture.js(), [job])

    def test_barcode_string_cannot_be_overridden_as_label_text(self):
        before = self.manager.raw()
        with self.assertRaises(ValueError):
            save_layout(self.manager, {
                self.model + "|small_oled": {
                    "barcode": {"text_by_part": {test_compact.PART + "|": "QA"}},
                },
            })
        self.assertEqual(self.manager.raw(), before)
