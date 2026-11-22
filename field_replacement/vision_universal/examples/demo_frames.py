"""Synthetic two-label panel frames; this module has no field photographs."""

import cv2
import numpy as np


def panel_frame(sequence, condition):
    """Generate an independent simulated placement with a small pose and light change."""
    rng = np.random.default_rng(sequence)
    image = np.full((240, 320), 27, dtype=np.uint8)
    if condition == "invalid":
        cv2.rectangle(image, (201, 174), (268, 205), 58, -1)
    else:
        body = np.int32([(70, 48), (224, 48), (284, 92), (278, 184), (75, 189), (56, 143)])
        cv2.fillPoly(image, [body], 76)
        cv2.polylines(image, [body], True, 112, 2)
        cv2.rectangle(image, (81, 63), (105, 83), 155, -1)
        cv2.circle(image, (90, 70), 5, 36, -1)
        cv2.line(image, (99, 67), (99, 82), 222, 3)
        cv2.rectangle(image, (120, 94), (168, 127), 109, 2)
        cv2.rectangle(image, (203, 124), (261, 154), 108, 2)
        if condition != "label_left":
            cv2.rectangle(image, (125, 99), (162, 121), 228, -1)
            for x in range(129, 157, 4):
                cv2.line(image, (x, 103), (x, 116), 75, 1)
        if condition != "label_right":
            cv2.rectangle(image, (209, 129), (255, 148), 218, -1)
            for x in range(213, 251, 5):
                cv2.line(image, (x, 132), (x, 145), 87, 1)
        shift = (0, 0) if sequence == 0 else tuple(rng.integers(-4, 5, size=2))
        matrix = np.float32([[1, 0, shift[0]], [0, 1, shift[1]]])
        image = cv2.warpAffine(image, matrix, (320, 240), borderValue=27)
    noise = rng.integers(-3, 4, size=image.shape, dtype=np.int16)
    return np.clip(image.astype(np.int16) + noise + (sequence % 5) - 2, 0, 255).astype(np.uint8)
