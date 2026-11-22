from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import cv2
import numpy as np

from field_replacement.vision_inspect.capture_validity import CaptureCheck
from field_replacement.vision_inspect.head_type import TypeDecision
from field_replacement.vision_inspect.type_recovery import TypePoseRecovery


class TypePoseRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.raw = np.arange(24, dtype=np.uint8).reshape(4, 6)
        self.matrix = np.eye(2, 3)
        self.registration = {"reason": "mounting_structure_not_confirmed", "coarse_flange_xy": (12, 23)}
        self.prior = CaptureCheck("out_of_position", self.registration["reason"], 1, 2)
        self.alternate = {"reason": "position_aligned"}
        self.decision = TypeDecision("A", "B", "NG", .15, .8, .65, "opposite_head_shape")
        self.align_calls = 0

        def align(frame):
            self.align_calls += 1
            np.testing.assert_array_equal(frame, cv2.flip(self.raw, 1))
            return self.matrix, self.alternate

        def classify(patch, expected):
            np.testing.assert_array_equal(patch, self.raw)
            self.assertEqual(expected, "A")
            return self.decision

        self.profile = SimpleNamespace(aligner=SimpleNamespace(align=align, size=(24, 24),
                                                             reference=np.zeros((24, 24), dtype=np.uint8)), items={
            "damper_1": SimpleNamespace(box=(0, 0, 6, 4))
        }, exclusion_reason=lambda *args: None)
        self.head = SimpleNamespace(inspect=lambda *args: (None, cv2.flip(self.raw, 1)), classify=classify,
                                    views={"Cam1": self.matrix}, size=(16, 16), search=2,
                                    mask=np.full((12, 12), 255, dtype=np.uint8))
        self.recovery = TypePoseRecovery("Cam1", self.profile, self.head)
        self.recovery._shortlist = Mock(return_value=True)

    def test_recovery_preserves_original_handedness_for_shape_scoring(self):
        recovered = self.recovery.recover(self.prior, self.registration, self.raw)
        self.assertEqual(self.align_calls, 1)
        self.assertEqual(recovered.capture.state, "normal")
        self.assertEqual(recovered.capture.support, 1)
        self.assertTrue(recovered.registration["source_is_mirrored"])
        self.assertEqual(recovered.decision.actual_type, "B")

    def test_only_mounting_shape_rejection_can_try_recovery(self):
        for state in ("normal", "occluded", "overlap", "abnormal", "no_product"):
            self.assertIsNone(self.recovery.recover(CaptureCheck(state, "test"), self.registration, self.raw))
        self.assertIsNone(self.recovery.recover(
            self.prior, {"reason": "inspection_area_truncated", "coarse_flange_xy": (1, 2)}, self.raw))
        self.assertEqual(self.align_calls, 0)
        self.recovery._shortlist.assert_not_called()
        self.recovery._shortlist.return_value = False
        self.assertIsNone(self.recovery.recover(self.prior, self.registration, self.raw))
        self.assertEqual(self.align_calls, 0)

    def test_full_visible_geometry_and_opposite_type_are_required(self):
        self.alternate = {"reason": "partial_alignment"}
        self.assertIsNone(self.recovery.recover(self.prior, self.registration, self.raw))
        self.alternate = {"reason": "position_aligned"}
        self.profile.exclusion_reason = lambda *args: "upper_socket_outside_image"
        self.assertIsNone(self.recovery.recover(self.prior, self.registration, self.raw))
        self.profile.exclusion_reason = lambda *args: None
        self.decision = TypeDecision("A", "A", "OK", .8, .15, .65, "expected_head_shape")
        self.assertIsNone(self.recovery.recover(self.prior, self.registration, self.raw))


if __name__ == "__main__":
    unittest.main()
