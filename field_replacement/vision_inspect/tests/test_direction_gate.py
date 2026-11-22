from types import SimpleNamespace
import unittest

import numpy as np

from field_replacement.vision_inspect.capture_validity import (
    CaptureCheck,
    Component,
    complete_bracket_in_station,
)
from field_replacement.vision_inspect.direction_gate import DirectionGate
from field_replacement.vision_inspect.type_replay import inspection_result


class TestDirectionGate(unittest.TestCase):
    def setUp(self):
        self.matrix = np.float32([[1, 0, 0], [0, 1, 0]])
        self.aligner = SimpleNamespace(fully_visible=lambda matrix, box: True,
                                       map_points=lambda matrix, points: points.copy(),
                                       aligned=np.zeros((1024, 1224), dtype=np.uint8))
        boxes = {"damper_1": [200, 100, 40, 40], "label": [200, 280, 40, 120],
                 "damper_2": [205, 740, 40, 46]}
        self.items = {key: SimpleNamespace(box=box, status="present") for key, box in boxes.items()}
        self.model = SimpleNamespace(inspect=lambda *args: SimpleNamespace(
            status="OK", reason="front_features_match", features={"cue": 0.8}))
        presence = SimpleNamespace(aligner=self.aligner, items=self.items)
        self.gate = DirectionGate("Cam1", presence, [180, 480, 150, 80], self.model)

    def test_item_and_type_ok_cannot_clear_unconfirmed_direction(self):
        self.model.inspect = lambda *args: SimpleNamespace(status="undetermined", reason="weak_plate", features={})
        capture, result = self.gate.assess(CaptureCheck("normal", ""), self.matrix, {})
        self.assertEqual(result.orientation_status, "NG")
        self.assertEqual(result.orientation_evidence, "undetermined")
        self.assertEqual(inspection_result(capture.state, self.items, "OK", result.orientation_status), "NG")
        self.assertEqual(inspection_result("normal", self.items, "OK", "not_inspected"), "NG")

    def test_full_bracket_with_failed_pose_is_direction_ng(self):
        capture, decision = self.gate.assess(CaptureCheck("out_of_position", "", body_complete=True), None, {})
        self.assertEqual(capture.state, "framed")
        self.assertEqual(decision.orientation_status, "NG")
        self.assertEqual(inspection_result(capture.state, self.items, "not_inspected",
                                           decision.orientation_status), "NG")

    def test_capture_invalid_retakes_even_if_a_wrong_direction_was_supplied(self):
        for invalid in ("no_product", "occluded", "overlap", "abnormal", "out_of_position"):
            capture, direction = self.gate.assess(CaptureCheck(invalid, ""), None, {})
            self.assertEqual(capture.state, invalid)
            self.assertEqual(direction.orientation_status, "not_inspected")
            self.assertEqual(inspection_result(invalid, self.items, "NG", "NG"), "retake")

    def test_geometry_refuses_reverse_rotation_or_inconsistent_order(self):
        rotated = np.float32([[-1, 0, 1223], [0, -1, 1023]])
        capture = CaptureCheck("normal", "")
        _, direction = self.gate.assess(capture, rotated, {})
        self.assertEqual(direction.orientation_reason, "invalid_direction_rotation")
        self.aligner.map_points = lambda matrix, points: points[[0, 2, 1, 3]]
        _, direction = self.gate.assess(capture, self.matrix, {})
        self.assertEqual(direction.orientation_reason, "inconsistent_direction_landmark_order")
        self.assertEqual(direction.orientation_status, "NG")

    def test_mirrored_alignment_only_is_not_face_evidence(self):
        capture = CaptureCheck("normal", "")
        _, decision = self.gate.assess(capture, self.matrix, {"source_is_mirrored": True})
        self.assertEqual(decision.orientation_status, "NG")
        self.assertEqual(decision.orientation_reason, "native_face_unconfirmed_after_mirrored_pose")
        _, normal = self.gate.assess(capture, self.matrix, {})
        self.assertEqual(normal.orientation_status, "OK")

    def test_full_foreground_footprint_requires_one_centered_untruncated_body(self):
        body = Component(38, 28, 50, 174, 3250)
        self.assertTrue(complete_bracket_in_station([body], 210))
        above = Component(40, 30, 45, 90, 1860)
        below = Component(48, 145, 25, 61, 890)
        self.assertTrue(complete_bracket_in_station([above, below], 210))
        self.assertFalse(complete_bracket_in_station([above, Component(93, 145, 25, 61, 890)], 210))
        self.assertFalse(complete_bracket_in_station([body, Component(111, 32, 40, 163, 2595)], 210))
        self.assertFalse(complete_bracket_in_station([Component(27, 0, 49, 176, 3070)], 210))
        self.assertFalse(complete_bracket_in_station([Component(27, 135, 39, 77, 1640)], 210))
        self.assertFalse(complete_bracket_in_station([Component(28, 76, 48, 172, 2890)], 210))


if __name__ == "__main__":
    unittest.main()
