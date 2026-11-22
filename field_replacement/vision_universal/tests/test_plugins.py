import json
import unittest

import cv2
import numpy as np

from field_replacement.vision_universal.plugins import PLUGINS


def patch(value, *, bars=None, offset=0):
    image = np.full((36, 44), value, np.uint8)
    if bars == "left":
        image[5:29, 5 + offset:18 + offset] = 224
        image[24:30, 16:33] = 224
    elif bars == "right":
        image[5:29, 26 + offset:39 + offset] = 224
        image[24:30, 11:28] = 224
    elif bars == "center":
        image[8:28, 10 + offset:34 + offset] = 220
    return image


class InspectionPluginsTests(unittest.TestCase):
    def test_presence_distinguishes_empty_and_attached_using_camera_independent_crop(self):
        lesson = PLUGINS["presence"].teach([
            (patch(42, bars="center"), "ok"), (patch(45, bars="center", offset=1), "ok"),
            (patch(42), "ng"), (patch(46), "ng"),
        ])
        self.assertTrue(lesson["separated"])
        self.assertGreater(lesson["stats"]["gap"], 0)
        self.assertEqual(len(lesson["stats"]["samples"]), 4)
        params = json.loads(json.dumps(lesson["params"], allow_nan=False))
        grayscale = patch(43, bars="center", offset=1)
        color = cv2.cvtColor(grayscale, cv2.COLOR_GRAY2BGR)
        match = PLUGINS["presence"].evaluate(grayscale, params)
        self.assertEqual(match, PLUGINS["presence"].evaluate(color, params))
        self.assertEqual((match["status"], match["class"]), ("OK", "ok"))
        self.assertEqual(PLUGINS["presence"].evaluate(patch(44), params)["status"], "NG")

    def test_shape_expected_class_does_not_change_visual_evidence(self):
        plugin = PLUGINS["shape"]
        lesson = plugin.teach([
            (patch(44, bars="left"), "mold-left"),
            (patch(48, bars="left", offset=1), "mold-left"),
            (patch(44, bars="right"), "mold-right"),
            (patch(48, bars="right", offset=-1), "mold-right"),
        ])
        self.assertTrue(lesson["separated"])
        a = plugin.evaluate(patch(46, bars="right"), {**lesson["params"], "expected_class": "mold-left"})
        b = plugin.evaluate(patch(46, bars="right"), {**lesson["params"], "expected_class": "mold-right"})
        self.assertEqual((a["status"], b["status"]), ("NG", "OK"))
        self.assertEqual(a["class"], b["class"])
        self.assertEqual(a["score"], b["score"])
        self.assertEqual(plugin.evaluate(patch(46), lesson["params"])["reason"], "expected_class_missing")

    def test_direction_compares_distinct_mold_patterns(self):
        plugin = PLUGINS["direction"]
        front = patch(44, bars="left")
        front_next = patch(48, bars="left", offset=1)
        back = cv2.flip(front, 1)
        back_next = cv2.flip(front_next, 1)
        trained = plugin.teach([(front, "ok"), (front_next, "ok"), (back, "ng"), (back_next, "ng")])
        self.assertTrue(trained["separated"])
        self.assertEqual(plugin.evaluate(front, trained["params"])["status"], "OK")
        self.assertEqual(plugin.evaluate(back, trained["params"])["status"], "NG")

    def test_capture_distinguishes_retake_from_item_ng(self):
        plugin = PLUGINS["capture"]
        trained = plugin.teach([
            (patch(42, bars="left"), "valid"), (patch(44, bars="left", offset=1), "valid"),
            (patch(42), "invalid"), (patch(44), "invalid"),
        ])
        self.assertTrue(trained["separated"])
        self.assertEqual(plugin.evaluate(patch(43, bars="left"), trained["params"])["status"], "OK")
        blank = plugin.evaluate(patch(43), trained["params"])
        self.assertEqual((blank["status"], blank["class"]), ("retake", "invalid"))
        self.assertEqual(plugin.evaluate(None, trained["params"])["status"], "retake")

    def test_calibration_overlap_and_missing_classes_are_blocked(self):
        plugin = PLUGINS["presence"]
        square = patch(50, bars="center")
        overlap = plugin.teach([(square, "ok"), (square, "ok"), (square, "ng"), (square, "ng")])
        self.assertEqual(overlap["reason"], "overlapping_score_distributions")
        self.assertFalse(overlap["separated"])
        self.assertEqual(overlap["params"], {})
        incomplete = plugin.teach([(square, "ok"), (patch(43), "ng")])
        self.assertFalse(incomplete["separated"])
        self.assertEqual(incomplete["reason"], "insufficient_calibration_classes")

    def test_malformed_prototype_and_unknown_appearance_fail_closed(self):
        plugin = PLUGINS["presence"]
        trained = plugin.teach([(patch(28), "ng"), (patch(32), "ng"),
                                (patch(218), "ok"), (patch(222), "ok")])
        self.assertTrue(trained["separated"])
        self.assertEqual(plugin.evaluate(patch(125), trained["params"])["status"], "undetermined")
        malformed = {**trained["params"], "prototypes": {"ok": [1], "ng": [0]}}
        result = plugin.evaluate(patch(220), malformed)
        self.assertEqual((result["status"], result["reason"]),
                         ("undetermined", "invalid_reference_parameters"))


if __name__ == "__main__":
    unittest.main()
