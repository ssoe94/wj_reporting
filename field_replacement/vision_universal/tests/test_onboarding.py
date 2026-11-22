from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

import cv2

from field_replacement.vision_universal.examples.demo_frames import panel_frame
from field_replacement.vision_universal.onboarding import Registry
from field_replacement.vision_universal.recipe import RecipeError
from field_replacement.vision_universal.web import Identity


EXAMPLE = Path(__file__).parents[1] / "examples/synthetic-two-label-panel.json"


def photo(index, condition):
    return cv2.imencode(".png", panel_frame(index, condition))[1].tobytes()


class OnboardingTests(unittest.TestCase):
    def setUp(self):
        cv2.setNumThreads(1)
        workspace = self.enterContext(tempfile.TemporaryDirectory())
        self.store = Registry(workspace)
        self.draft = json.loads(EXAMPLE.read_text())
        self.engineer = Identity("engineering", "engineer")
        self.quality = Identity("quality", "quality")
        self.operator = Identity("production", "operator")
        self.key = self.store.register(self.draft, self.engineer)
        self.store.generate_plan(self.key, self.engineer)

    def sample(self, index, condition, physical=None, *, pixels=None):
        case = condition + "-defect" if condition.startswith("label") else condition
        self.store.add_sample(
            self.key, {"sample_id": f"sample-{index}", "physical_id": physical or f"part-{index}",
                       "slot": "Top", "case_id": case, "reason": "Synthetic position"},
            photo(index, condition) if pixels is None else pixels, self.engineer,
        )

    def test_repeated_physical_part_stays_in_one_split_and_duplicate_pixels_fail(self):
        for index in range(4):
            self.sample(index, "good")
        self.sample(4, "label_left", "PART-3")
        rows = self.store.get_revision(*self.key)["samples"]
        self.assertEqual([row["split"] for row in rows], ["calibration"] * 3 + ["evaluation"] * 2)
        self.assertTrue(self.store.sample_image(self.key, "sample-0", self.engineer).startswith(b"\x89PNG"))
        with self.assertRaises(PermissionError):
            self.store.sample_image(self.key, "sample-4", self.engineer)
        with self.assertRaises(PermissionError):
            self.store.sample_image(self.key, "sample-0", self.operator)
        with self.assertRaisesRegex(RecipeError, "already recorded"):
            self.sample(5, "label_left", pixels=photo(4, "label_left"))
        with self.assertRaisesRegex(RecipeError, "select a good calibration sample"):
            self.store.save_regions(self.key, self.draft, self.engineer, references={"Top": "sample-3"})
        self.store.save_regions(self.key, self.draft, self.engineer, references={"Top": "sample-1"})
        self.assertEqual(self.store.get_revision(*self.key)["references"], {"Top": "sample-1"})

        self.key = self.store.clone(self.key, "New trial", self.engineer)
        self.store.generate_plan(self.key, self.engineer)
        for index in range(100, 103):
            self.sample(index, "good")
        with self.assertRaisesRegex(RecipeError, "unused in earlier versions"):
            self.sample(103, "good", "PART-3")

    def test_model_subparts_share_names_but_have_separate_version_lanes(self):
        sibling = deepcopy(self.draft)
        sibling["part_id"] = "second-component"
        sibling["part_labels"]["ko"] = "두 번째 부품"
        self.assertEqual(self.store.register(sibling, self.engineer)[2], 1)
        self.assertEqual(len(self.store.list_catalog()), 2)
        self.assertEqual(self.store.list_catalog(applied=True), [])
        sibling["part_id"] = "another-component"
        sibling["labels"]["ko"] = "충돌하는 모델명"
        with self.assertRaisesRegex(RecipeError, "existing display names"):
            self.store.register(sibling, self.engineer)
        with self.assertRaises(PermissionError):
            self.store.register(sibling, self.operator)

    def test_two_label_panel_blind_approval_and_runtime_guards(self):
        for group, condition in enumerate(("good", "label_left", "label_right", "invalid")):
            for index in range(8):
                self.sample(group * 10 + index, condition)
        with self.assertRaisesRegex(RecipeError, "passed blind validation"):
            self.store.approve(self.key, "Before blind", self.quality)
        with self.assertRaisesRegex(RecipeError, "approved recipes"):
            self.store.apply(self.key, "Before approval", self.quality)
        self.store.save_regions(self.key, self.draft, self.engineer)
        self.assertTrue(self.store.teach(self.key, self.engineer)["separated"])
        self.assertTrue(self.store.validate(self.key, self.engineer)["passed"])
        self.assertEqual(len(self.store.get_revision(*self.key)["report"]["results"]), 20)
        with self.assertRaisesRegex(RecipeError, "revealed"):
            self.store.save_regions(self.key, self.draft, self.engineer)
        with self.assertRaises(PermissionError):
            self.store.approve(self.key, "Wrong role", self.engineer)
        self.store.approve(self.key, "Synthetic evidence checked", self.quality)
        self.store.apply(self.key, "Synthetic smoke test", self.quality)
        newer = self.store.clone(self.key, "Next geometry", self.engineer)
        self.assertEqual(newer[2], 2)
        self.assertEqual(self.store.list_catalog(applied=True)[0]["version"], 1)
        with self.assertRaisesRegex(RecipeError, "Applied recipe changed"):
            self.store.inspect(self.key[:2], "Top", photo(50, "good"), "", self.operator, expected_version=2)
        result = self.store.inspect(self.key[:2], "Top", photo(50, "label_right"), "", self.operator, expected_version=1)
        self.assertEqual(result["result"]["items"]["label_right"]["status"], "NG")
        self.assertEqual(result["result"]["items"]["label_left"]["status"], "OK")
        self.store.feedback(result["record_id"], "Review accuracy", self.operator)
        self.assertEqual(self.store.history(*self.key[:2])[0]["action"], "feedback")
