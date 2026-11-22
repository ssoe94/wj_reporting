from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

import cv2

from field_replacement.vision_universal.examples.demo_frames import panel_frame
from field_replacement.vision_universal.plugins import calibration_crop
from field_replacement.vision_universal.recipe import RecipeError
from field_replacement.vision_universal.web import Identity
from field_replacement.vision_universal.web_app_adapter import Workbench


EXAMPLE = Path(__file__).parents[1] / "examples/synthetic-two-label-panel.json"


def frame(index, condition):
    return cv2.imencode(".png", panel_frame(index, condition))[1].tobytes()


def shape_recipe():
    recipe = json.loads(EXAMPLE.read_text())
    shape = recipe["slots"]["Top"]["items"][1]
    shape.update(type="shape", params={"expected_class": "panel-a"})
    return recipe


class FixedStation:
    def __init__(self, recipe):
        self.details = {
            "status": "mismatch", "barcode_part": "SIM-2LABEL", "wj_part": "WJ-OTHER",
            "model_id": recipe["model_id"], "part_id": recipe["part_id"], "recipe_version": 1, "side": "front",
            "alert": {"id": "1", "barcode_part": "SIM-2LABEL", "wj_part": "WJ-OTHER"},
        }
        self.ack = []

    def state(self):
        return deepcopy(self.details)

    def acknowledge(self, alert_id, actor):
        self.ack.append((alert_id, actor))
        self.details["alert"] = None
        return self.state()


class PicPathFixture:
    def __init__(self):
        self.requested = []

    def list_images(self):
        return [{"id": "original-1", "label": "Top / synthetic", "modified_at": "2026-11-22T15:00:00"}]

    def read_image(self, image_id, *, slot):
        self.requested.append((image_id, slot))
        conditions = {"original-1": "good", "shape-other": "label_left", "invalid": "invalid"}
        return frame(81, conditions[image_id])


class FieldWorkbenchTests(unittest.TestCase):
    def setUp(self):
        cv2.setNumThreads(1)
        self.workspace = self.enterContext(tempfile.TemporaryDirectory())
        self.recipe = shape_recipe()
        self.station = FixedStation(self.recipe)
        self.picpath = PicPathFixture()
        self.ui = Workbench(self.workspace, field_mode=True, station_context=self.station, picpath=self.picpath)
        self.actor = Identity("local-pc", "field", pc_name="IMM-DEMO")
        self.confirmed = replace(self.actor, confirmed_name="测试 작업자")
        self.key = self.ui.store.register(self.recipe, self.actor)

    def prepare(self, *, fail=False):
        store = self.ui.store
        store.generate_plan(self.key, self.actor)
        for group, condition in enumerate(("good", "label_left", "label_right", "invalid")):
            for index in range(8):
                sequence = group * 10 + index
                pixels = frame(sequence, "good" if fail and sequence == 37 else condition)
                store.add_sample(
                    self.key, {"sample_id": f"sample-{sequence}", "physical_id": f"part-{sequence}",
                               "slot": "Top", "case_id": condition + "-defect" if condition.startswith("label") else condition,
                               "reason": "Synthetic position"},
                    pixels, self.actor,
                )
        store.save_regions(self.key, self.recipe, self.actor)
        self.assertTrue(store.teach(self.key, self.actor)["separated"])
        return store.validate(self.key, self.actor)["passed"]

    def payload(self, action, **extra):
        return {"model_id": self.key[0], "part_id": self.key[1], "version": self.key[2],
                "action": action, **extra}

    def test_field_confirmations_keep_validation_and_audit_requirements(self):
        store = self.ui.store
        with self.assertRaisesRegex(RecipeError, "passed blind validation"):
            store.approve(self.key, "Too early", self.confirmed)
        self.assertTrue(self.prepare())
        for name, reason, message in (("", "Clear", "operator name"), ("Adequate", " ", "reason")):
            with self.assertRaisesRegex(RecipeError, message):
                self.ui.action(self.actor, self.payload("approve", confirmed_name=name, reason=reason))
        self.ui.action(self.actor, self.payload("approve", confirmed_name=" 测试 작업자 ", reason="Blinded checks passed"))
        self.ui.action(self.actor, self.payload("apply", confirmed_name="李明", reason="Authorized local test", target_version=1))
        revision = store.get_revision(*self.key)
        self.assertEqual(revision["report"]["by"], revision["approval"]["actor"])
        self.assertEqual(revision["approval"]["confirmed_name"], "测试 작업자")
        action = store.history(*self.key[:2])[0]
        self.assertEqual((action["action"], action["confirmed_name"], action["pc_name"], action["reason"]),
                         ("apply", "李明", "IMM-DEMO", "Authorized local test"))
        self.assertFalse(action["authenticated"])
        self.assertTrue(action["at"].endswith("+00:00"))
        with self.assertRaisesRegex(RecipeError, "new version"):
            store.save_regions(self.key, self.recipe, self.actor)

    def test_field_fixed_criteria_and_failed_blind_run(self):
        modified = deepcopy(self.recipe)
        modified["acceptance"]["min_defect_recall"] = .75
        with self.assertRaisesRegex(RecipeError, "fixed acceptance"):
            self.ui.store.register(modified, self.actor)
        self.assertFalse(self.prepare(fail=True))
        with self.assertRaisesRegex(RecipeError, "passed blind validation"):
            self.ui.action(self.actor, self.payload("approve", confirmed_name="Any local user", reason="Attempt"))

    def test_barcode_wins_when_wj_differs_or_is_unavailable_and_shape_is_checked(self):
        self.assertTrue(self.prepare())
        self.ui.store.approve(self.key, "Synthetic check", self.confirmed)
        self.ui.store.apply(self.key, "Synthetic check", self.confirmed)
        state = self.ui.state(self.actor, {"view": "operator", "model_id": "forged", "part_id": "wrong"})
        self.assertEqual(state["selected"]["model_id"], self.key[0])
        station = state["station_context"]
        self.assertEqual(station["status"], "mismatch")
        self.assertEqual(self.ui.picpath_images()["images"][0]["id"], "original-1")
        payload = self.payload("inspect", slot="Top", picpath_id="original-1", part_number="SPOOF")
        result = self.ui.action(self.actor, payload)
        self.assertEqual(result["result"]["overall"], "OK")
        self.assertEqual(self.picpath.requested, [("original-1", "Top")])
        self.station.details.update(status="unavailable", wj_part=None)
        self.assertEqual(self.ui.state(self.actor, {"view": "operator"})["station_context"]["alert"]["id"], "1")
        self.assertIsNone(self.ui.action(self.actor, {"action": "acknowledge_wj", "alert_id": "1"})["alert"])
        self.assertEqual(self.station.ack, [("1", "IMM-DEMO")])
        for id_, expected in (("original-1", "OK"), ("shape-other", "model_mismatch"), ("invalid", "retake")):
            with self.subTest(id=id_, expected=expected):
                self.assertEqual(self.ui.action(self.actor, {**payload, "picpath_id": id_})["result"]["overall"], expected)
        with self.assertRaisesRegex(RecipeError, "selection changed"):
            self.ui.action(self.actor, {**payload, "model_id": "forged"})

    def test_active_version_keeps_inspecting_while_a_draft_is_calculated(self):
        store = self.ui.store
        self.assertTrue(self.prepare())
        store.approve(self.key, "Synthetic checks", self.confirmed)
        store.apply(self.key, "Start with v1", self.confirmed)
        draft = store.clone(self.key, "Test a new version", self.actor)
        store.generate_plan(draft, self.actor)
        for group, condition in enumerate(("good", "label_left", "label_right", "invalid")):
            case = condition + "-defect" if condition.startswith("label") else condition
            for index in range(3):
                sequence = 100 + group * 10 + index
                values = {"sample_id": f"sample-{sequence}", "physical_id": f"part-{sequence}",
                          "slot": "Top", "case_id": case, "reason": "Synthetic draft sample"}
                store.add_sample(draft, values, frame(sequence, condition), self.actor)
        recipe = store.get_revision(*draft)["recipe"]
        store.save_regions(draft, recipe, self.actor)
        computing, finish = Event(), Event()

        def pause(crop):
            computing.set()
            if not finish.wait(3):
                raise TimeoutError("Active inspection or draft save waited for calibration")
            return calibration_crop(crop)

        with patch("field_replacement.vision_universal.onboarding.calibration_crop", side_effect=pause):
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(store.teach, draft, self.actor)
                try:
                    self.assertTrue(computing.wait(3))
                    result = self.ui.action(self.actor, self.payload("inspect", slot="Top", picpath_id="original-1"))
                    self.assertEqual((result["result"]["overall"], result["result"]["version"]), ("OK", 1))
                    recipe["slots"]["Top"]["items"][-1]["roi"][0] += 1
                    store.save_regions(draft, recipe, self.actor)
                finally:
                    finish.set()
                with self.assertRaisesRegex(RecipeError, "Draft changed during computation"):
                    pending.result(timeout=3)
        self.assertIsNone(store.get_revision(*draft)["proposal"])
