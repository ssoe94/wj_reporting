import unittest

import cv2
import numpy as np

from field_replacement.vision_inspect.bracket_alignment import BracketAligner


WIDTH, HEIGHT = 640, 512


def box(left, top, right, bottom):
    return [left / WIDTH, top / HEIGHT, (right - left) / WIDTH, (bottom - top) / HEIGHT]


def anchor(zone, *extent):
    return {"zone": zone, "box": box(*extent)}


def fixture():
    frame = np.full((HEIGHT, WIDTH), 146, np.uint8)
    hull = np.array([(304, 55), (345, 55), (347, 246), (384, 423), (342, 437), (305, 257)])
    cv2.fillPoly(frame, [hull], 43)
    cv2.polylines(frame, [hull], True, 68, 5)
    cv2.rectangle(frame, (298, 52), (350, 88), 32, 4)
    cv2.rectangle(frame, (308, 59), (339, 80), 222, -1)
    cv2.line(frame, (324, 92), (324, 155), 112, 3)
    cv2.circle(frame, (325, 119), 7, 186, 2)
    cv2.line(frame, (312, 149), (340, 149), 72, 5)
    cv2.rectangle(frame, (313, 170), (339, 231), 220, -1)
    cv2.rectangle(frame, (257, 237), (388, 285), 51, -1)
    cv2.circle(frame, (278, 253), 13, 108, 4)
    cv2.line(frame, (280, 278), (304, 278), 127, 3)
    cv2.rectangle(frame, (355, 244), (379, 269), 117, 3)
    cv2.circle(frame, (365, 273), 6, 11, -1)
    cv2.line(frame, (322, 239), (342, 264), 131, 4)
    cv2.rectangle(frame, (344, 411), (384, 435), 75, 3)
    cv2.rectangle(frame, (351, 415), (376, 430), 225, -1)
    cv2.line(frame, (347, 343), (360, 404), 117, 4)
    cv2.circle(frame, (351, 361), 6, 93, 2)
    cv2.line(frame, (342, 385), (371, 388), 84, 4)
    settings = {
        "working_width": WIDTH,
        "alignment": {
            "inspection_bounds": box(245, 44, 395, 444),
            "mounting_flange": box(246, 231, 397, 303),
            "exclude": [box(306, 56, 341, 83), box(310, 167, 342, 232), box(350, 412, 378, 432)],
            "anchors": [anchor("upper", 292, 45, 355, 94), anchor("upper", 300, 93, 350, 163),
                        anchor("center", 248, 229, 308, 287), anchor("center", 348, 228, 394, 289),
                        anchor("center", 303, 230, 348, 289),
                        anchor("lower", 332, 340, 379, 408), anchor("lower", 333, 403, 392, 442)],
            "coarse_score": .41,
            "anchor_score": .43,
            "upper_rim_score": .48,
            "lower_rim_score": .34,
            "rail_score": .35,
            "rotation_deg": 25,
            "residual_px": 8,
            "margin_x_px": 26,
            "margin_y_px": 22,
            "ambiguity_score": .025,
        },
    }
    return frame, settings


class BracketRegistrationTests(unittest.TestCase):
    def test_translated_and_rotated_part_aligns_by_structure(self):
        reference, settings = fixture()
        pose = cv2.getRotationMatrix2D((320, 256), 10, 1)
        pose[:, 2] += (28, -8)
        frame = cv2.warpAffine(reference, pose, (WIDTH, HEIGHT), borderValue=146)
        aligner = BracketAligner(reference, settings)
        matrix, detail = aligner.align(frame)
        self.assertIsNotNone(matrix)
        self.assertEqual(detail["reason"], "position_aligned")
        self.assertEqual(detail["region_valid"], {"upper": True, "center": True, "lower": True})
        # Compare the actual registered terminal centers after the piecewise warp.
        self.assertGreater(aligner.aligned[68, 324], 200)
        self.assertGreater(aligner.aligned[422, 362], 200)
        self.assertTrue(aligner.fully_visible(matrix, [306, 56, 35, 27]))

    def test_covered_upper_rim_does_not_clear_that_region(self):
        reference, settings = fixture()
        covered = reference.copy()
        covered[44:93, 286:358] = 146
        aligner = BracketAligner(reference, settings)
        matrix, detail = aligner.align(covered)
        self.assertIsNotNone(matrix)
        self.assertEqual(detail["reason"], "position_partially_aligned")
        self.assertEqual(detail["region_valid"], {"upper": False, "center": True, "lower": True})

    def test_neighbor_above_upper_rim_demotes_only_that_item(self):
        reference, settings = fixture()
        overlap = reference.copy()
        overlap[0:52, 298:351] = 37
        aligner = BracketAligner(reference, settings)
        matrix, detail = aligner.align(overlap)
        self.assertIsNotNone(matrix)
        self.assertEqual(detail["reason"], "position_partially_aligned")
        self.assertEqual(detail["region_valid"], {"upper": False, "center": True, "lower": True})
        self.assertEqual(detail["region_reasons"], {"upper": "upper_socket_adjacent_structure"})

    def test_rejected_frame_cannot_reuse_previous_visibility(self):
        reference, settings = fixture()
        aligner = BracketAligner(reference, settings)
        old_pose, _ = aligner.align(reference)
        self.assertIsNotNone(old_pose)
        matrix, detail = aligner.align(np.full_like(reference, 146))
        self.assertIsNone(matrix)
        self.assertEqual(detail["reason"], "insufficient_scene_contrast")
        self.assertFalse(aligner.fully_visible(old_pose, [306, 56, 35, 27]))
