from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import cv2
import numpy as np

from field_replacement.vision_universal.interview_flow import build_recipe, steps
from field_replacement.vision_universal.onboarding import plan_cases
from field_replacement.vision_universal.recipe import BRACKET_DRIVER, DEFAULT_ACCEPTANCE, RecipeError, digest
from field_replacement.vision_universal.similar_recipe import template_answers
from field_replacement.vision_universal.tests.test_interview import BOXES, QUESTIONS, encoded, frame
from field_replacement.vision_universal.web import Identity
from field_replacement.vision_universal.web_app_adapter import Workbench


class SimilarInterviewTests(TestCase):
    def setUp(self):
        cv2.setNumThreads(1)
        root = Path(self.enterContext(TemporaryDirectory()))
        self.workbench = Workbench(root, field_mode=True)
        self.service = self.workbench.interview
        self.actor = Identity("tester", "field", pc_name="synthetic")
        self.state = {}

    def run_action(self, operation, pixels=b"", **arguments):
        self.state = self.service.action(self.actor, {
            "action": "interview_" + operation, "interview_id": self.state.get("interview_id"),
            "revision": self.state.get("revision"), **arguments,
        }, lambda slot: pixels)
        return self.state

    def questions(self, answers):
        while self.state["state"] == "question":
            step = self.state["step"]
            self.run_action("answer", step=step, value=answers[step])

    def samples(self, render):
        index = 0
        while self.state["state"] == "take":
            case = self.state["case"]["id"]
            self.run_action("sample", render(case, index), new_physical=True)
            index += 1
        return index

    def calibrate_and_apply(self):
        while self.state["state"] == "locate":
            self.run_action("position", box=self.state["box"])
        self.run_action("teach")
        self.run_action("validate")
        self.assertEqual(self.state["state"], "activate")
        self.run_action("activate", confirmed_name="Fixture operator", reason="Synthetic part validation")
        return tuple(self.state["selected"])

    def test_smaller_part_has_its_own_samples_regions_blind_result_and_approval(self):
        setup = {**QUESTIONS, "model": "65", "part": "2 POLE STAND", "sku:single": "DEMO-OLD"}
        self.run_action("new")
        self.questions(setup)
        self.run_action("prepare")
        self.assertEqual(self.samples(encoded), 40)
        old_key = self.calibrate_and_apply()
        original = self.workbench.store.get_revision(*old_key)

        choice, = self.run_action("similar")["templates"]
        self.assertEqual(choice["key"], ["active", *old_key])
        self.run_action("new_similar", template=choice["key"])
        self.assertEqual(self.state["step"], "model")
        self.assertNotIn("model", self.state["answers"])
        self.assertNotIn("sku:single", self.state["answers"])
        self.questions({"model": "55", "part": "2 POLE STAND", "sku:single": "DEMO-NEW", "similar-check": True})
        self.run_action("prepare")
        key = tuple(self.state["selected"])
        new = self.workbench.store.get_revision(*key)
        self.assertEqual(key, ("55", "2-pole-stand", 1))
        self.assertEqual(new["recipe"]["parts"], [{"number": "DEMO-NEW", "side": "single"}])
        self.assertEqual((new["samples"], new["report"], new["approval"]), ([], None, None))
        self.assertEqual(new["recipe"]["acceptance"], DEFAULT_ACCEPTANCE)
        self.assertEqual(new["plan"], original["plan"])
        with self.assertRaisesRegex(RecipeError, "Capture a new image"):
            self.run_action("sample", encoded("good", 0), new_physical=True)
        with self.assertRaisesRegex(RecipeError, "cannot be changed"):
            self.run_action("validate")

        def smaller(case, index):
            transform = np.array([[.72, 0, 33], [0, .72, 18]], dtype=np.float32)
            reduced = cv2.warpAffine(frame(case, 200 + index), transform, (360, 256), borderValue=24)
            return cv2.imencode(".png", reduced)[1].tobytes()

        self.assertEqual(self.samples(smaller), 40)
        confirmed = {}
        while self.state["state"] == "locate":
            self.assertTrue(self.state["similar"])
            self.assertAlmostEqual(self.state["scale"], .72, delta=.03)
            item = self.state["item"]
            proposal = self.state["box"]
            self.assertIsNotNone(proposal)
            x, y, width, height = BOXES[item]
            center = ((x + width / 2) * .72 + 33, (y + height / 2) * .72 + 18)
            self.assertAlmostEqual(proposal[0] + proposal[2] / 2, center[0], delta=6)
            self.assertAlmostEqual(proposal[1] + proposal[3] / 2, center[1], delta=6)
            self.run_action("position", box=proposal)
            confirmed[item] = proposal
        self.assertEqual(set(confirmed), set(BOXES))
        self.run_action("teach")
        self.assertEqual(self.state["state"], "verify")
        self.run_action("validate")
        self.assertEqual(self.state["state"], "activate")
        self.assertEqual(self.state["metrics"]["defect_recall"], 1.0)
        self.run_action("activate", confirmed_name="Fixture operator", reason="Synthetic reduced parts")
        approved = self.workbench.store.get_revision(*key)
        self.assertEqual(len(approved["report"]["results"]), 25)
        self.assertEqual(approved["approval"]["confirmed_name"], "Fixture operator")
        self.assertEqual(self.workbench.store.get_revision(*old_key), original)
        self.assertTrue(any(row.get("template_sha256") == digest(original["recipe"])
                            for row in self.workbench.store.history(*key[:2])))

    def test_retains_both_camera_assignments_and_orientation_cases(self):
        answers = {**QUESTIONS, "split": True, "side:Cam1": "A", "side:Cam2": "B",
                   "sku:A": "OLD-A", "sku:B": "OLD-B", "flip": True, "rotate": True,
                   "attachment-check:2": "position", "attachment-tolerance:2": "normal"}
        source = build_recipe(answers)
        inherited = template_answers(source)
        self.assertEqual({key for key in inherited if key.startswith("sku:")}, set())
        self.assertEqual({key: inherited[key] for key in ("side:Cam1", "side:Cam2", "flip", "rotate")},
                         {"side:Cam1": "A", "side:Cam2": "B", "flip": True, "rotate": True})
        target = build_recipe({**inherited, "model": "55", "sku:A": "NEW-A", "sku:B": "NEW-B"})
        self.assertEqual(plan_cases(source), plan_cases(target))
        self.assertIn("attachment-tolerance:2", steps(inherited))

    def test_archived_bracket_inherits_placement_cases_for_legacy_roles(self):
        recipe = build_recipe(QUESTIONS)
        recipe["driver"] = BRACKET_DRIVER
        for item, role in zip(recipe["slots"]["Cam1"]["items"][1:], ("damper_1", "label", "damper_2")):
            item["params"]["legacy_role"] = role
        layout = template_answers(recipe)
        for number in (1, 2, 3):
            self.assertEqual(layout[f"attachment-check:{number}"], "position")
        new_recipe = build_recipe({**layout, "model": "55"})
        self.assertEqual({row["id"] for row in plan_cases(new_recipe) if row["id"].endswith("-position")},
                         {f"attachment-{number}-position" for number in (1, 2, 3)})
