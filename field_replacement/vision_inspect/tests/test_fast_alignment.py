import unittest

import cv2
import numpy as np

from field_replacement.vision_inspect.bracket_alignment import BracketAligner, _correlation
from field_replacement.vision_inspect.fast_alignment import FastBracketAligner, _MaskedSearch
from field_replacement.vision_inspect.tests.test_bracket_alignment import fixture


class FastAlignmentTests(unittest.TestCase):
    def test_cached_masked_response_matches_spatial_reference(self):
        random = np.random.default_rng(28)
        image = random.integers(0, 256, size=(79, 91), dtype=np.uint8)
        template = image[26:44, 30:53].copy()
        weights = np.full(template.shape, 255, dtype=np.uint8)
        weights[2:15, 7:18] = 0
        reference = _correlation(image, template, weights)
        response, = _MaskedSearch(image.shape, [(template, weights)]).responses(image)
        np.testing.assert_allclose(response, reference, atol=2e-5)
        self.assertEqual(cv2.minMaxLoc(response)[3], (30, 26))

    def test_retains_structure_pose_and_crop_through_translation_rotation(self):
        reference, settings = fixture()
        pose = cv2.getRotationMatrix2D((320, 256), 10, 1)
        pose[:, 2] += (28, -8)
        adjusted = cv2.warpAffine(reference, pose, (640, 512), borderValue=146)
        original = BracketAligner(reference, settings)
        fast = FastBracketAligner(reference, settings)
        pose_ref, diag_ref = original.align(adjusted)
        pose_fast, diag_fast = fast.align(adjusted)
        self.assertEqual(diag_fast["region_valid"], diag_ref["region_valid"])
        np.testing.assert_allclose(pose_fast, pose_ref)
        self.assertTrue(fast.fully_visible(pose_fast, (311, 175, 24, 50)))
        for x, y in ((324, 69), (325, 199), (362, 423)):
            self.assertEqual(fast.aligned[y, x], original.aligned[y, x])
        self.assertIsNotNone(diag_fast["coarse_flange_xy"])
        self.assertGreater(diag_fast["coarse_ms"], 0)
        self.assertGreater(diag_fast["refine_ms"], 0)
        self.assertGreater(diag_fast["warp_ms"], 0)

    def test_partial_neighbor_and_rejected_frame_clear_visibility(self):
        reference, settings = fixture()
        fast = FastBracketAligner(reference, settings)
        overlap = reference.copy()
        overlap[0:52, 298:351] = 37
        pose, details = fast.align(overlap)
        self.assertEqual(details["region_valid"], {"upper": False, "center": True, "lower": True})
        self.assertEqual(details["region_reasons"]["upper"], "upper_socket_adjacent_structure")
        result, details = fast.align(np.zeros_like(reference))
        self.assertIsNone(result)
        self.assertIsNone(details["coarse_flange_xy"])
        self.assertFalse(fast.fully_visible(pose, (311, 175, 24, 50)))
