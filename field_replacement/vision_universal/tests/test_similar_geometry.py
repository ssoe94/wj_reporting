import unittest

import cv2
import numpy as np

from field_replacement.vision_universal.similar_geometry import absolute_regions, scale_regions


def bracket():
    picture = np.full((200, 300), 215, np.uint8)
    # Asymmetric ends with a connected central rail and mounting flange.
    cv2.rectangle(picture, (55, 64), (94, 113), 50, -1)
    cv2.rectangle(picture, (90, 79), (238, 100), 50, -1)
    cv2.rectangle(picture, (197, 68), (240, 105), 50, -1)
    cv2.rectangle(picture, (123, 73), (171, 107), 40, -1)
    cv2.circle(picture, (68, 78), 8, 131, -1)
    cv2.rectangle(picture, (134, 83), (161, 97), 175, -1)
    cv2.circle(picture, (224, 90), 7, 174, -1)
    return picture


def place(source, target, bounds, origin, ratio):
    x, y, width, height = bounds
    px, py = origin
    patch = cv2.resize(source[y:y + height, x:x + width],
                       (round(width * ratio), round(height * ratio)), interpolation=cv2.INTER_AREA)
    target[py:py + patch.shape[0], px:px + patch.shape[1]] = patch


class SimilarGeometryTests(unittest.TestCase):
    def test_smaller_bracket_in_larger_frame_scales_location_and_box(self):
        source = bracket()
        target = np.full((276, 432), 215, np.uint8)
        bounds = (45, 54, 210, 73)
        place(source, target, bounds, (169, 127), .70)
        # Two source regions anchored to the bracket's actual fixture origin.
        regions = {"damper": [59, 70, 18, 18], "label": [132, 81, 31, 18]}
        proposed = scale_regions(source, target, source_size=(300, 200), target_size=(432, 276), regions=regions)
        self.assertIsNotNone(proposed)
        self.assertAlmostEqual(proposed["ratio"], .70, delta=.035)
        for item, expected in {"damper": [179, 138, 13, 13], "label": [230, 146, 22, 13]}.items():
            for actual, value in zip(proposed["boxes"][item], expected):
                self.assertAlmostEqual(actual, value, delta=3)

    def test_trusted_bounds_and_recorded_anchor_offsets_keep_each_region(self):
        source = bracket()
        cv2.rectangle(source, (15, 20), (43, 180), 35, -1)
        bounds = [45, 54, 210, 73]
        target = np.full((244, 404), 215, np.uint8)
        place(source, target, bounds, (73, 150), .84)
        slot = {
            "alignment": {"anchors": [{"id": "bracket", "box": bounds}]},
            "items": [
                {"id": "capture", "type": "capture", "roi": [0, 0, 300, 200], "anchor": "bracket"},
                {"id": "damper", "type": "presence", "roi": [14, 16, 18, 18], "anchor": "bracket"},
                {"id": "label", "type": "presence", "roi": [87, 27, 31, 18], "anchor": "bracket"},
            ],
        }
        proposed = scale_regions(source, target, source_size=(300, 200), target_size=(404, 244),
                                 source_bounds=bounds, regions=absolute_regions(slot))
        self.assertIsNotNone(proposed)
        self.assertAlmostEqual(proposed["ratio"], .84, delta=.025)
        for actual, expected in zip(proposed["boxes"]["damper"], (85, 163, 15, 15)):
            self.assertAlmostEqual(actual, expected, delta=2)
        self.assertNotIn("capture", proposed["boxes"])

    def test_repeated_or_absent_bracket_has_no_proposal(self):
        source = bracket()
        target = np.full((300, 380), 215, np.uint8)
        bounds = (45, 54, 210, 73)
        options = {"source_size": (300, 200), "target_size": (380, 300),
                   "source_bounds": bounds, "regions": {"label": [132, 81, 31, 18]}}
        self.assertIsNone(scale_regions(source, target, **options))
        place(source, target, bounds, (21, 28), .75)
        place(source, target, bounds, (195, 181), .75)
        self.assertIsNone(scale_regions(source, target, **options))


if __name__ == "__main__":
    unittest.main()
