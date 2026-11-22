import json
from pathlib import Path
import unittest

import cv2

from field_replacement.vision_universal.engine import Engine, teach_anchors
from field_replacement.vision_universal.examples.demo_frames import panel_frame
from field_replacement.vision_universal.plugins import PLUGINS
from field_replacement.vision_universal.recipe import RecipeError, validate_recipe, validate_station
from field_replacement.vision_universal.records import preview_event


EXAMPLES = Path(__file__).parents[1] / "examples"
CONDITIONS = ("good", "label_left", "label_right", "invalid")


def trained_panel():
    recipe = json.loads((EXAMPLES / "synthetic-two-label-panel.json").read_text())
    slot = recipe["slots"]["Top"] = teach_anchors(recipe["slots"]["Top"], panel_frame(0, "good"))
    draft = Engine(recipe, draft=True)
    data = {item["id"]: [] for item in slot["items"]}
    for index, condition in enumerate(CONDITIONS):
        for placement in range(3):
            frame = panel_frame(index * 20 + placement, condition)
            for name, patch in draft.regions("Top", frame, allow_unaligned=True).items():
                if name == "capture":
                    label = "invalid" if condition == "invalid" else "valid"
                elif condition == "invalid":
                    continue
                else:
                    label = "ng" if name == condition else "ok"
                data[name].append((patch, label))
    for item in slot["items"]:
        proposal = PLUGINS[item["type"]].teach(data[item["id"]])
        if not proposal["separated"]:
            raise AssertionError(proposal["reason"])
        item["params"] = proposal["params"]
    return recipe


class RuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cv2.setNumThreads(1)
        cls.recipe = trained_panel()

    def test_same_runtime_reads_two_generic_relative_labels(self):
        engine = Engine(self.recipe)
        for index, condition in enumerate(CONDITIONS):
            expectation = {"good": "OK", "label_left": "NG", "label_right": "NG", "invalid": "retake"}[condition]
            for placement in range(5):
                result = engine.evaluate("Top", panel_frame(500 + index * 20 + placement, condition))
                self.assertEqual(result["overall"], expectation, condition)
                self.assertEqual(set(result["items"]), {"capture", "label_left", "label_right"})
                if condition.startswith("label"):
                    self.assertEqual(result["items"][condition]["status"], "NG")
                if condition == "invalid":
                    self.assertEqual(result["items"]["label_left"]["status"], "not_inspected")

    def test_a_noncritical_check_is_recorded_without_blocking_the_frame(self):
        recipe = json.loads(json.dumps(self.recipe))
        recipe["slots"]["Top"]["items"][1]["critical"] = False
        result = Engine(recipe).evaluate("Top", panel_frame(501, "label_left"))
        self.assertEqual(result["items"]["label_left"]["status"], "NG")
        self.assertEqual(result["overall"], "OK")

    def test_validation_rejects_bad_references_and_required_capture(self):
        recipe = json.loads(json.dumps(self.recipe))
        recipe["slots"]["Top"]["items"][1]["anchor"] = "missing"
        with self.assertRaises(RecipeError):
            validate_recipe(recipe)
        recipe = json.loads(json.dumps(self.recipe))
        recipe["slots"]["Top"]["items"].pop(0)
        with self.assertRaises(RecipeError):
            validate_recipe(recipe)

    def test_event_keeps_only_bounded_metadata_and_decimal_scores(self):
        result = Engine(self.recipe).evaluate("Top", panel_frame(501, "good"))
        envelope = preview_event(result, "synthetic-501")
        self.assertEqual(envelope["contract"], "wj.field.v1")
        event = envelope["event"]
        self.assertEqual(event["detail"]["part"], "two-label-panel")
        self.assertEqual(event["config_version"], "1")
        self.assertIsInstance(event["detail"]["items"]["label_left"]["score"], str)
        self.assertNotIn("trace", event)
        self.assertNotIn("image", event["detail"])

    def test_station_identity_is_separate_and_serials_are_unique(self):
        station = json.loads((EXAMPLES / "station.sample.json").read_text())
        validate_station(station)
        station["slots"]["Other"] = dict(station["slots"]["Top"])
        with self.assertRaises(RecipeError):
            validate_station(station)


if __name__ == "__main__":
    unittest.main()
