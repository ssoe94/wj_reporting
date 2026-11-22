import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import cv2
import numpy as np

from field_replacement.vision_inspect.inspector import Inspector, read_image
from field_replacement.vision_inspect.prepare import prepare
from field_replacement.vision_inspect.tests.fixtures import config, frame


class InspectionTest(unittest.TestCase):
    def setUp(self):
        cv2.setNumThreads(1)
        self.path = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        self.inspector = Inspector(config(), frame(), self.path)

    def assert_item(self, result, name, status):
        self.assertEqual(result["items"][name]["status"], status, result)

    def test_registration_with_translation_rotation_brightness_and_noise(self):
        result = self.inspector.inspect(frame(rotation=4, shift=(18, -15), gain=.7, bias=32, noise=6, full=True))
        self.assertEqual(result["decision"], "OK", result)
        self.assertAlmostEqual(result["alignment"]["rotation_deg"], -4, delta=.65)
        self.assertGreater(result["alignment"]["center_shift_px"], 18)

    def test_each_missing_item_makes_camera_ng(self):
        for name in ("damper_1", "damper_2", "label"):
            with self.subTest(name=name):
                result = self.inspector.inspect(frame(missing=(name,)))
                self.assertEqual(result["decision"], "NG")
                self.assert_item(result, name, "missing")
                for other in result["items"].keys() - {name}:
                    self.assert_item(result, other, "present")

    def test_visible_item_beyond_position_tolerance(self):
        result = self.inspector.inspect(frame(offset={"damper_1": (12, -4)}))
        self.assertEqual(result["decision"], "NG")
        self.assert_item(result, "damper_1", "misplaced")
        self.assertEqual(result["items"]["damper_1"]["offset_px"], [12, -4])

    def test_invalid_flat_and_unregistered_frames_fail_closed(self):
        for bad in (None, np.full((803, 960), 120, np.uint8), frame(shift=(120, 0))):
            with self.subTest(shape=getattr(bad, "shape", None)):
                result = self.inspector.inspect(bad)
                self.assertEqual(result["decision"], "NG")
                self.assertTrue(all(item["status"] == "undetermined" for item in result["items"].values()))
                self.assertEqual(self.inspector.review_crops(), {})

    def test_prepared_per_item_reference_and_crops_are_independent(self):
        reference = self.path / "position.bmp"
        alternate = self.path / "양품.bmp"
        cv2.imwrite(str(reference), frame(missing=("label",)))
        cv2.imwrite(str(alternate), frame(rotation=2, shift=(8, 5)))
        spec = self.path / "config.json"
        spec.write_text(json.dumps(config()))
        profile = prepare(spec, reference, self.path / "local-model", {"label": alternate})
        inspector = Inspector.from_file(profile)
        self.assertEqual(inspector.inspect(read_image(alternate))["decision"], "OK")
        crops = inspector.review_crops()
        inspector.inspect(read_image(reference))
        self.assertTrue(np.any(crops["label"] != inspector.review_crops()["label"]))
        self.assertEqual(inspector.inspect(read_image(reference))["items"]["label"]["status"], "missing")

    def test_buffer_identity_across_repeated_full_frames(self):
        ids = (id(self.inspector.aligner.gray), id(self.inspector.aligner.aligned),
               *(id(values[0].result) for values in self.inspector.items.values()))
        for image in (frame(full=True), frame(missing=("label",), full=True), frame(full=True)):
            self.inspector.inspect(image)
        self.assertEqual(ids, (id(self.inspector.aligner.gray), id(self.inspector.aligner.aligned),
                              *(id(values[0].result) for values in self.inspector.items.values())))


if __name__ == "__main__":
    unittest.main()
