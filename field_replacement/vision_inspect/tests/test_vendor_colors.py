import unittest

import cv2
import numpy as np

from field_replacement.vision_inspect.vendor_colors import Layout, VendorGlyphReader, vendor_row_name


class VendorGlyphTest(unittest.TestCase):
    def fixture(self):
        templates = {}
        for text in ("OK", "NG"):
            glyph = np.zeros((22, 45), np.uint8)
            cv2.putText(glyph, text, (0, 17), cv2.FONT_HERSHEY_SIMPLEX, 0.58, 255, 1, cv2.LINE_8)
            templates[text] = glyph > 0
        layout = Layout(90, 90, ((20, 10), (20, 22), (14, 34)))
        image = np.full((layout.height, layout.width, 3), 65, dtype=np.uint8)
        for status, (x, y) in zip(("NG", "OK", "NG"), layout.starts):
            template = templates[status]
            region = image[y:y + template.shape[0], x:x + template.shape[1]]
            region[template] = (0, 255, 0) if status == "OK" else (0, 0, 255)
        return VendorGlyphReader(templates, {(90, 90): layout}, 0.68, 0.26), image

    def test_overlapping_lines_are_read_in_order(self):
        reader, image = self.fixture()
        self.assertEqual([row.status for row in reader.read(image)], ["NG", "OK", "NG"])
        self.assertEqual(vendor_row_name("Cam1", 2), "A型检测")
        self.assertEqual(vendor_row_name("Cam2", 2), "B型检测")

    def test_color_rectangle_does_not_count_as_result_text(self):
        reader, image = self.fixture()
        image[:] = (0, 255, 0)
        rows = reader.read(image)
        self.assertTrue(all(row.status == "" and row.reason == "ambiguous_color_or_glyph" for row in rows))

    def test_cropped_or_missing_capture_does_not_fill_status(self):
        reader, image = self.fixture()
        for frame, reason in ((image[:-4], "unrecognized_capture_layout"), (None, "missing_or_unreadable_capture")):
            with self.subTest(reason=reason):
                rows = reader.read(frame)
                self.assertTrue(all(row.status == "" and row.reason == reason for row in rows))


if __name__ == "__main__":
    unittest.main()
