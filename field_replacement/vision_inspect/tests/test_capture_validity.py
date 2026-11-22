import unittest
from types import SimpleNamespace

import numpy as np

from field_replacement.vision_inspect.capture_validity import CaptureCheck, CaptureGate
from field_replacement.vision_inspect.compare_vendor import comparison
from field_replacement.vision_inspect.replay_capture import run_gate


class CaptureTests(unittest.TestCase):
    def setUp(self):
        rows, cols = np.indices((256, 306))
        self.belt = (94 + rows // 5 + cols // 17).astype(np.uint8)
        self.gate = CaptureGate.__new__(CaptureGate)
        self.gate.belt = slice(55, 252)
        self.gate.base_belt = self.belt[:, self.gate.belt].astype(np.int16)
        self.gate.dark_delta = 25
        self.gate.hot_area = 720
        self.gate.hot_delta = 40

    def test_no_product_and_abnormal(self):
        self.assertEqual(self.gate.precheck(self.belt).state, "no_product")
        self.assertEqual(self.gate.precheck(np.zeros_like(self.belt)).state, "abnormal")

    def test_occlusion_priority_over_visible_body(self):
        scene = self.belt.copy()
        scene[37:230, 137:153] = 35
        scene[88:125, 121:199] = 244
        self.assertEqual(self.gate.precheck(scene).state, "occluded")

    def test_overlap_distinguished_from_piece_following_at_bottom(self):
        scene = self.belt.copy()
        scene[25:205, 137:157] = 35
        scene[214:, 137:150] = 38
        self.assertEqual(self.gate.precheck(scene).state, "pending")
        scene[:26, 136:159] = 36
        self.assertEqual(self.gate.precheck(scene).state, "overlap")

    def test_requires_all_three_supported_and_in_view(self):
        initial = CaptureCheck("pending", "object")
        good = {"reason": "position_aligned", "region_valid": {"upper": True, "center": True, "lower": True}}
        self.assertEqual(self.gate.confirm(initial, good, True).state, "normal")
        self.assertEqual(self.gate.confirm(initial, good, False).state, "out_of_position")
        flags = {**good, "region_reasons": {"upper": "upper_socket_adjacent_structure"}}
        self.assertEqual(self.gate.confirm(initial, flags, False).state, "overlap")

    def test_invalid_capture_never_calls_item_assessor(self):
        def unexpected(*args):
            self.fail("Invalid capture called the registration or item assessor")

        profile = SimpleNamespace(aligner=SimpleNamespace(align=unexpected), assess_aligned=unexpected)
        capture, _, _, items, _ = run_gate(profile, self.gate, self.belt)
        self.assertEqual(capture.state, "no_product")
        self.assertEqual({value.status for value in items.values()}, {"undetermined"})


class VendorScopeTests(unittest.TestCase):
    def test_only_confirmed_scope_is_definitive(self):
        self.assertEqual(comparison("normal", "NG", "label_confirmed", "present"), "vendor_only_ng")
        self.assertEqual(comparison("normal", "OK", "label_confirmed", "missing"), "our_only_ng")
        self.assertEqual(comparison("normal", "NG", "pad_scope_unverified", "present"), "vendor_only_ng_provisional")
        self.assertEqual(comparison("normal", "NG", "type_detection_unverified", "present"), "scope_unverified")
        self.assertEqual(comparison("occluded", "NG", "label_confirmed", "present"), "capture_invalid")
        self.assertEqual(comparison("normal", "", "label_confirmed", "missing"), "vendor_unreadable")


if __name__ == "__main__":
    unittest.main()
