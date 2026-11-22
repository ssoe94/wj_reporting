import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from field_replacement.vision_inspect.orientation import FEATURE_NAMES, OrientationProfile


class OrientationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.boxes = {name: (20 + (i % 3) * 75, 20 + (i // 3) * 85, 42, 42)
                      for i, name in enumerate(FEATURE_NAMES)}
        self.a = self.frame("A74")
        self.b = self.frame("B56")
        config = {"schema": 1, "alternative_margin": .07, "alternative_floor": .32, "cameras": {}}
        for camera, image in (("Cam1", self.a), ("Cam2", self.b)):
            reference = f"{camera}.png"
            self.assertTrue(cv2.imwrite(str(self.directory / reference), image))
            config["cameras"][camera] = {
                "reference": reference,
                "features": {name: {"box": box, "pad": 5, "min_score": .45,
                                    "method": "engraving" if name == "molded_plate" else "shape"}
                             for name, box in self.boxes.items()},
            }
        self.profile = OrientationProfile(config, self.directory)

    def frame(self, text):
        frame = np.full((180, 250), 70, dtype=np.uint8)
        for i, (name, (x, y, w, h)) in enumerate(self.boxes.items()):
            if name == "molded_plate":
                cv2.putText(frame, text, (x + 3, y + 25), cv2.FONT_HERSHEY_SIMPLEX, .54, 190, 2, cv2.LINE_AA)
            else:
                cv2.rectangle(frame, (x + 4, y + 8), (x + 16, y + h - 7), 130, 3)
                cv2.circle(frame, (x + 29, y + 13), 5 + i, 200, 2)
                cv2.line(frame, (x + 13, y + h - 8), (x + w - 4, y + 10), 160, 1)
        return frame

    def cut(self, view, zone):
        x, y, w, h = self.boxes[zone]
        return view[y:y + h, x:x + w]

    def test_native_orientation_without_attachment_verdicts(self):
        with_marking_outside_cues = self.a.copy()
        with_marking_outside_cues[81:96, 75:180] = 255
        decision = self.profile.inspect("Cam1", with_marking_outside_cues)
        self.assertEqual(decision.status, "OK")
        self.assertEqual(tuple(decision.features), FEATURE_NAMES)

    def test_reflected_emboss_on_correct_silhouette_is_rejected(self):
        counterfeit = self.a.copy()
        self.cut(counterfeit, "molded_plate")[:] = cv2.flip(self.cut(self.b, "molded_plate"), 1)
        decision = self.profile.inspect("Cam1", counterfeit)
        self.assertEqual(decision.status, "NG")
        self.assertTrue(decision.reason.startswith("opposite_structure:molded_plate"))
        self.assertGreater(decision.features["molded_plate"]["opposite_camera_mirror"],
                           decision.features["molded_plate"]["expected"])

    def test_one_absent_feature_is_undetermined(self):
        damaged = self.a.copy()
        self.cut(damaged, "lower_web")[:] = 70
        decision = self.profile.inspect("Cam1", damaged)
        self.assertEqual(decision.status, "undetermined")
        self.assertIn("lower_web", decision.reason)
        self.assertEqual(self.profile.inspect("Cam1", None).status, "undetermined")


if __name__ == "__main__":
    unittest.main()
