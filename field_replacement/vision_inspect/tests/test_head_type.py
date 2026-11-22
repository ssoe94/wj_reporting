import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

from field_replacement.vision_inspect.head_type import HeadTypeProfile, validate_view
from field_replacement.vision_inspect.type_replay import comparison, inspection_result


class HeadShapeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        self.a = np.full((80, 146), 58, np.uint8)
        cv2.rectangle(self.a, (12, 15), (56, 63), 90, -1)
        cv2.circle(self.a, (36, 38), 14, 168, 3)
        cv2.circle(self.a, (36, 38), 9, 24, -1)
        cv2.rectangle(self.a, (89, 15), (133, 63), 90, -1)
        cv2.rectangle(self.a, (99, 42), (123, 54), 24, -1)
        cv2.line(self.a, (98, 30), (125, 30), 164, 3)
        self.b = cv2.flip(self.a, 1)
        mask = np.full_like(self.a, 255)
        mask[:, 60:86] = 0
        for name, image in (("a.png", self.a), ("b.png", self.b), ("mask.png", mask)):
            self.assertTrue(cv2.imwrite(str(folder / name), image))
        identity = [[1, 0, 0], [0, 1, 0]]
        cfg = {"schema": 1, "size": [146, 80], "views": {"Cam1": identity, "Cam2": identity},
               "search_px": 5, "min_similarity": .30, "min_margin": .12, "mask": "mask.png",
               "templates": {"A": "a.png", "B": "b.png"}}
        self.head = HeadTypeProfile(cfg, folder)

    def test_wrong_shape_is_ng_on_either_station_without_a_score_prior(self):
        for visual, shape, opposite in ((self.a, "A", "B"), (self.b, "B", "A")):
            result = self.head.classify(visual, shape)
            wrongly_loaded = self.head.classify(visual, opposite)
            self.assertEqual(result.type_result, "OK")
            self.assertEqual(wrongly_loaded.type_result, "NG")
            self.assertEqual(wrongly_loaded.actual_type, shape)
            self.assertEqual((result.score_a, result.score_b), (wrongly_loaded.score_a, wrongly_loaded.score_b))

    def test_non_structural_center_and_capture_rejection_do_not_vote(self):
        replaced = self.a.copy()
        replaced[7:73, 67:79] = 252
        self.assertEqual(self.head.classify(replaced, "A").actual_type, "A")
        decision, patch = self.head.inspect("Cam1", "occluded", None, None)
        self.assertIsNone(patch)
        self.assertEqual(decision.type_result, "not_inspected")
        self.assertIsNone(decision.score_a)

    def test_flat_and_ambiguous_crops_are_undetermined(self):
        flat = np.zeros_like(self.a)
        symmetric = cv2.addWeighted(self.a, .5, self.b, .5, 0)
        self.assertEqual(self.head.classify(flat, "A").type_result, "undetermined")
        self.assertEqual(self.head.classify(symmetric, "B").type_result, "undetermined")

    def test_camera_coordinates_cannot_reflect_handedness(self):
        with self.assertRaisesRegex(ValueError, "preserve handedness"):
            validate_view([[-1, 0, 145], [0, 1, 0]])

    def test_fourth_check_affects_whole_image_status_only_for_normal_capture(self):
        items = {name: SimpleNamespace(status="present") for name in ("label", "damper_1", "damper_2")}
        self.assertEqual(inspection_result("normal", items, "OK"), "OK")
        self.assertEqual(inspection_result("normal", items, "NG"), "NG")
        self.assertEqual(inspection_result("normal", items, "undetermined"), "undetermined")
        self.assertEqual(inspection_result("occluded", items, "NG"), "retake")
        items["damper_2"] = SimpleNamespace(status="missing")
        self.assertEqual(inspection_result("normal", items, "undetermined"), "NG")

    def test_vendor_comparison_keeps_capture_and_unknown_separate(self):
        self.assertEqual(comparison("occluded", "not_inspected", "NG"), "capture_invalid")
        self.assertEqual(comparison("normal", "undetermined", "NG"), "our_unresolved")
        self.assertEqual(comparison("normal", "NG", "OK"), "our_only_ng")
        self.assertEqual(comparison("normal", "OK", "NG"), "vendor_only_ng")


if __name__ == "__main__":
    unittest.main()
