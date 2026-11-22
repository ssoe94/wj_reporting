import unittest

import cv2
import numpy as np

from field_replacement.vision_inspect.presence import PresenceItem, bright_parts


class PresenceTests(unittest.TestCase):
    def setUp(self):
        self.empty = np.full((72, 88), 64, dtype=np.uint8)
        cv2.rectangle(self.empty, (24, 16), (60, 54), 26, -1)
        cv2.line(self.empty, (30, 24), (54, 47), 105, 3)
        cv2.line(self.empty, (54, 24), (30, 47), 105, 3)
        self.present = self.empty.copy()
        cv2.rectangle(self.present, (30, 25), (54, 45), 225, -1)
        expected, = bright_parts(self.present, 152, 54)
        self.item = PresenceItem(
            [0, 0, 88, 72], expected, [23, 18, 39, 35], self.empty[22:49, 27:58],
            152, 54, 0.56, 6, 10, 90,
        )

    def test_present_and_verified_empty(self):
        self.assertEqual(self.item.assess(self.present).status, "present")
        self.assertEqual(self.item.assess(self.empty).status, "missing")

    def test_visible_offset_and_rotation(self):
        shifted = self.empty.copy()
        cv2.rectangle(shifted, (39, 25), (63, 45), 225, -1)
        rotated = self.empty.copy()
        contour = cv2.boxPoints(((42, 35), (24, 20), 24)).round().astype(np.int32)
        cv2.fillConvexPoly(rotated, contour, 225)
        for patch in (shifted, rotated):
            self.assertEqual(self.item.assess(patch).status, "misplaced")

    def test_low_contrast_and_partial_bright_surface_are_uncertain(self):
        self.assertEqual(self.item.assess(np.full_like(self.empty, 50)).status, "undetermined")
        partial = self.empty.copy()
        cv2.rectangle(partial, (30, 22), (37, 49), 225, -1)
        self.assertEqual(self.item.assess(partial).status, "undetermined")

    def test_thin_highlight_does_not_connect_object_to_boundary(self):
        patch = np.full((183, 74), 52, dtype=np.uint8)
        cv2.line(patch, (36, 0), (36, 25), 237, 2)
        cv2.rectangle(patch, (22, 24), (50, 151), 230, -1)
        part, = bright_parts(patch, 152, 54)
        self.assertAlmostEqual(part.long_side, 127.0, delta=1.0)
        self.assertAlmostEqual(part.short_side, 28.0, delta=1.0)


if __name__ == "__main__":
    unittest.main()
