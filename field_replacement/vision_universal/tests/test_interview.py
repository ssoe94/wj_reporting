import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from field_replacement.vision_universal.interview import cached_wj_parts
from field_replacement.vision_universal.interview_flow import build_recipe, steps
from field_replacement.vision_universal.interview_location import propose_box
from field_replacement.vision_universal.onboarding import plan_cases
from field_replacement.vision_universal.recipe import RecipeError
from field_replacement.vision_universal.web import Identity
from field_replacement.vision_universal.web_app_adapter import Workbench


QUESTIONS = {
    "model": "other", "new-model": "demo-flat", "part": "Three fittings", "split": False, "sku:single": "",
    "flip": False, "rotate": False, "count": 3,
    "attachment:1": "damper", "attachment-check:1": "presence",
    "attachment:2": "label", "attachment-check:2": "presence",
    "attachment:3": "sticker", "attachment-check:3": "presence", "extra": False,
}

BOXES = {
    "attachment-1": (58, 82, 23, 19),
    "attachment-2": (145, 96, 31, 18),
    "attachment-3": (232, 133, 23, 22),
}


def frame(case, number):
    rng = np.random.default_rng(number)
    gray = np.full((240, 320), 24, dtype=np.float32)
    for x, y in ((27, 27), (279, 36), (28, 203), (281, 212)):
        cv2.circle(gray, (x, y), 6, 145, -1)
        cv2.line(gray, (x-11, y), (x+8, y), 93, 2)
    if case != "invalid":
        cv2.rectangle(gray, (34, 58), (289, 188), 96, -1)
        cv2.rectangle(gray, (34, 58), (289, 188), 155, 2)
        cv2.line(gray, (34, 177), (285, 177), 60, 2)
        for i, (name, (x, y, w, h)) in enumerate(BOXES.items()):
            if case != f"{name}-defect":
                cv2.rectangle(gray, (x, y), (x+w-1, y+h-1), 211 + 8 * i, -1)
                cv2.line(gray, (x+4, y+2), (x+w-4, y+h-4), 129, 2)
    noise = rng.integers(-3, 4, gray.shape, dtype=np.int16)
    return np.clip(gray + noise, 0, 255).astype(np.uint8)


def encoded(case, seed):
    return cv2.imencode(".png", frame(case, seed))[1].tobytes()


class InterviewTests(unittest.TestCase):
    def setUp(self):
        cv2.setNumThreads(1)
        self.workspace = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.workbench = Workbench(self.workspace, field_mode=True)
        self.actor = Identity("operator", "field", pc_name="station-demo")
        self.service = self.workbench.interview
        self.state = None

    def action(self, action, content=b"", **values):
        common = {} if self.state is None else {
            "interview_id": self.state.get("interview_id"), "revision": self.state.get("revision"),
        }
        self.state = self.service.action(self.actor, {"action": f"interview_{action}", **common, **values},
                                         lambda _slot: content)
        return self.state

    def answer_all(self):
        while self.state["state"] == "question":
            step = self.state["step"]
            self.action("answer", step=step, value=QUESTIONS[step])

    def test_saved_resume_and_no_ab_no_flip_three_attachments_through_apply(self):
        self.action("new")
        self.action("answer", step="model", value=QUESTIONS["model"])
        id_ = self.state["interview_id"]
        previous = self.state["revision"]
        resumed = Workbench(self.workspace, field_mode=True).interview
        self.assertEqual(resumed.action(self.actor, {"action": "interview_state", "interview_id": id_}, None)["step"],
                         "new-model")
        with self.assertRaisesRegex(RecipeError, "most recent saved"):
            self.action("answer", step="new-model", value="demo-flat", revision=previous-1)
        self.answer_all()
        self.action("prepare")
        sequence = []
        while self.state["state"] == "take":
            case = self.state["case"]["id"]
            sequence.append(case)
            self.action("sample", encoded(case, len(sequence)), new_physical=True, case_id="spoofed-value")
        self.assertEqual(sequence, ["good"] * 8
                         + [f"attachment-{i}-defect" for i in range(1, 4) for _ in range(8)] + ["invalid"] * 8)
        chosen = {}
        while self.state["state"] == "locate":
            name, proposed = self.state["item"], self.state["box"]
            chosen[name] = proposed
            self.assertIsNotNone(proposed)
            x, y, w, h = BOXES[name]
            self.assertLessEqual(proposed[0], x)
            self.assertLessEqual(proposed[1], y)
            self.assertGreaterEqual(proposed[0]+proposed[2], x+w)
            self.assertGreaterEqual(proposed[1]+proposed[3], y+h)
            self.action("position", box=proposed)
        self.assertEqual(set(chosen), set(BOXES))
        self.action("teach")
        self.assertEqual(self.state["state"], "verify")
        self.action("validate")
        self.assertEqual(self.state["state"], "activate")
        self.assertEqual(self.state["metrics"]["defect_recall"], 1.0)
        self.action("activate", confirmed_name="검사자", reason="합성 40장 시험")
        key = self.state["selected"]
        self.assertEqual((self.state["state"], self.state["active"]), ("done", 1))
        revision = self.workbench.store.get_revision(*key)
        self.assertEqual(revision["approval"]["confirmed_name"], "검사자")
        self.assertEqual(len(revision["report"]["results"]), 25)
        self.action("edit", edit="regions")
        self.assertEqual(self.state["step"], "attachment-check:1")
        self.answer_all()
        self.action("prepare")
        self.assertEqual(self.state["selected"][2], 2)
        self.assertEqual(self.workbench.store.list_versions(*key[:2])[1]["active"], True)
        seed = 200
        while self.state["state"] == "take":
            self.action("sample", encoded(self.state["case"]["id"], seed), new_physical=True)
            seed += 1
        while self.state["state"] == "locate":
            self.action("position", box=self.state["box"])
        self.action("teach")
        self.action("validate")
        self.action("activate", confirmed_name="검사자", reason="두 번째 합성판 시험")
        self.assertEqual((self.state["active"], self.state["rollback"]), (2, [1]))
        self.action("rollback", target_version=1, confirmed_name="검사자", reason="원래 합성판 복구")
        self.assertEqual(self.state["active"], 1)
        self.action("edit", edit="attachments")
        self.assertEqual(self.state["step"], "count")
        self.action("answer", step="count", value=4)
        self.assertEqual(self.state["state"], "question")
        self.assertEqual(self.workbench.store.list_versions(*key[:2])[1]["active"], True)

    def test_conditional_plan_and_mismatch_from_wj_cache(self):
        values = {**QUESTIONS, "flip": True, "attachment-check:1": "position", "attachment-tolerance:1": "normal"}
        self.assertIn("attachment-tolerance:1", steps(values))
        recipe = build_recipe(values)
        ids = {row["id"] for row in plan_cases(recipe)}
        self.assertIn("attachment-1-position", ids)
        self.assertIn("direction-back-side", ids)
        self.assertNotIn("direction-upside-down", ids)
        self.assertNotIn("shape-defect", ids)
        cache = self.workspace / "station-cache.json"
        cache.write_text(json.dumps({"catalog": {"parts": [
            {"part_no": "PLAN01", "model_name": "65인치", "part_spec": "2 POLE STAND"}
        ]}}))
        with patch.dict(os.environ, WJ_STATION_CONFIG_CACHE=str(cache)):
            self.service.parts = cached_wj_parts
            self.service.barcode = lambda: [{"part_no": "PLAN01", "size": "75"}]
            self.action("alias_save", wj_model="65인치", model_code="65")
            self.action("new")
            self.assertEqual(self.state["step"], "catalog")
            self.assertEqual(self.state["wj"][0]["barcode_model"], "75")
            self.assertTrue(self.state["wj"][0]["mismatch"])
            self.action("answer", step="catalog", value="PLAN01")
            self.assertEqual(self.state["plan"]["model_hint"], "65")
            self.assertIsNone(self.state["current"])
            self.assertNotIn("model", self.state["answers"])
            self.action("answer", step="model", value="65")
            self.assertEqual(self.state["answers"]["model"], "65")

    def test_wj_model_aliases_do_not_infer_55_or_confirm_a_model(self):
        self.service.parts = lambda: [
            {"part_no": "G-DEMO", "model_name": " 55g7 "},
            {"part_no": "C-DEMO", "model_name": "５５Ｃ７"},
            {"part_no": "STAND-DEMO", "model_name": "55"},
            {"part_no": "UNKNOWN-DEMO", "model_name": "55G7-REV", "product_family_code": "55G7"},
        ]
        rows = self.action("new")["wj"]
        self.assertEqual({row["part_no"]: row["model_hint"] for row in rows},
                         {"G-DEMO": "G7C7", "C-DEMO": "G7C7", "STAND-DEMO": None, "UNKNOWN-DEMO": None})
        self.action("answer", step="catalog", value="G-DEMO")
        self.assertEqual(self.state["step"], "model")
        self.assertNotIn("model", self.state["answers"])
        self.assertEqual(self.state["plan"]["model_hint"], "G7C7")
        self.action("answer", step="model", value="G7C7")
        self.assertEqual(self.state["answers"]["model"], "G7C7")
        self.action("new")
        self.action("answer", step="catalog", value="STAND-DEMO")
        self.assertIsNone(self.state["plan"]["model_hint"])
        self.action("answer", step="model", value="55")
        self.assertEqual(self.state["answers"]["model"], "55")

    def test_model_alias_table_edits_persist_and_require_latest_value(self):
        self.action("alias_save", wj_model="DEMO 55", model_code="55")
        self.action("alias_save", wj_model="55C7", model_code="G7C7-CUSTOM", previous_model_code="G7C7")
        self.action("alias_save", wj_model="55g7", model_code=None, previous_model_code="G7C7")
        with self.assertRaisesRegex(RecipeError, "alias changed"):
            self.action("alias_save", wj_model="55c7", model_code="55", previous_model_code="G7C7")
        with self.assertRaisesRegex(RecipeError, "Invalid model code"):
            self.action("alias_save", wj_model="BAD DEMO", model_code="bad code")
        self.service = Workbench(self.workspace, field_mode=True).interview
        self.assertEqual({row["wj_model"]: row["model_code"] for row in self.action("aliases")["aliases"]},
                         {"55C7": "G7C7-CUSTOM", "DEMO 55": "55"})

    def test_old_pending_model_is_not_preselected_and_resumed_hint_refreshes(self):
        self.service.parts = lambda: [{"part_no": "G-DEMO", "model_name": "55G7", "part_spec": "Demo Stand"}]
        self.service.barcode = lambda: [{"part_no": "G-DEMO", "size": "55"}]
        self.action("new")
        self.action("answer", step="catalog", value="G-DEMO")
        draft_id = self.state["interview_id"]
        old = self.service._load(draft_id)
        old.pop("model_confirmed")
        old["answers"]["model"] = "55"
        old["plan"].update(model_hint="55", mismatch=False)
        self.service._save(old)
        self.action("state", interview_id=draft_id)
        self.assertIsNone(self.state["current"])
        self.assertNotIn("model", self.state["answers"])
        self.assertEqual(self.state["plan"]["model_hint"], "G7C7")
        self.assertTrue(self.state["plan"]["mismatch"])

        self.action("alias_save", wj_model="55g7", model_code="DEMO-CODE", previous_model_code="G7C7")
        self.service = Workbench(self.workspace, field_mode=True).interview
        self.action("state", interview_id=draft_id)
        self.assertIsNone(self.state["current"])
        self.assertEqual(self.state["plan"]["model_hint"], "DEMO-CODE")
        self.action("answer", step="model", value="G7C7")
        self.action("back")
        self.assertEqual(self.state["current"], "G7C7")
        self.assertEqual(self.state["plan"]["model_hint"], "DEMO-CODE")

    def test_legacy_model_already_traversed_is_retained_when_going_back(self):
        self.service.parts = lambda: [{"part_no": "DEMO", "model_name": "55C7"}]
        self.action("new")
        self.action("answer", step="catalog", value="DEMO")
        self.action("answer", step="model", value="55")
        draft_id = self.state["interview_id"]
        old = self.service._load(draft_id)
        old.pop("model_confirmed")
        old["plan"]["model_hint"] = "55"
        self.service._save(old)
        self.action("state", interview_id=draft_id)
        self.action("back")
        self.assertEqual(self.state["current"], "55")
        self.assertEqual(self.state["plan"]["model_hint"], "G7C7")

    def test_ambiguous_suggested_location_is_withheld(self):
        baseline = [frame("good", seed) for seed in range(3)]
        self.assertIsNone(propose_box(baseline, [frame("good", seed) for seed in range(5, 8)], [320, 240]))
