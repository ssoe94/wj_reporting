"""Synthetic targets with inspection items and alignment marks that can vary independently."""

import cv2
import numpy as np


WIDTH, HEIGHT = 960, 803
ANCHORS = ((126, 112, 62, 51), (741, 125, 59, 58), (128, 623, 60, 54))
POSITIONS = {"damper_1": (288, 351), "damper_2": (662, 350), "label": (482, 579)}


def _relative(box):
    x, y, w, h = box
    return [x / WIDTH, y / HEIGHT, w / WIDTH, h / HEIGHT]


def config(width=WIDTH):
    ratio = width / WIDTH
    return {"schema": 1, "camera": "Cam1", "working_width": width,
            "alignment": {"anchors": [_relative(box) for box in ANCHORS], "search_px": round(65 * ratio),
                          "min_score": .56, "max_rotation_deg": 8, "max_shift_px": round(54 * ratio),
                          "max_scale_error": .05, "max_residual_px": 3.5 * ratio, "min_scene_std": 4},
            "items": {name: {"box": _relative((x - 42, y - 31, 84, 62)), "search_px": round(20 * ratio),
                             "present_score": .77, "missing_score": .27, "placement_px": round(6 * ratio)}
                      for name, (x, y) in POSITIONS.items()}}


def frame(*, missing=(), offset=None, rotation=0, shift=(0, 0), gain=1, bias=0, noise=0, full=False):
    image = np.full((HEIGHT, WIDTH), 172, np.uint8)
    cv2.rectangle(image, (72, 71), (883, 730), 118, -1)
    cv2.rectangle(image, (72, 71), (883, 730), 227, 4)
    for index, (x, y, w, h) in enumerate(ANCHORS):
        cv2.rectangle(image, (x + 4, y + 4), (x + w - 4, y + h - 4), 44, 4)
        cv2.line(image, (x + 6, y + 7), (x + w - 9, y + h - 9 - 8 * index), 218, 8)
        cv2.circle(image, (x + 43, y + 16 + index * 4), 5, 239, -1)
    for name, (x, y) in POSITIONS.items():
        if name in missing:
            continue
        if offset and name in offset:
            dx, dy = offset[name]
            x, y = x + dx, y + dy
        if name == "label":
            cv2.rectangle(image, (x - 32, y - 20), (x + 31, y + 19), 217, -1)
            for stripe in range(-25, 26, 6):
                cv2.line(image, (x + stripe, y - 11), (x + stripe, y + 11), 63, 2)
        else:
            cv2.ellipse(image, (x, y), (28, 17), 0, 0, 360, 46, -1)
            cv2.line(image, (x - 10, y - 8), (x + 12, y + 5), 161, 3)
    if rotation or shift != (0, 0):
        transform = cv2.getRotationMatrix2D((WIDTH / 2, HEIGHT / 2), rotation, 1)
        transform[:, 2] += shift
        image = cv2.warpAffine(image, transform, (WIDTH, HEIGHT), borderValue=172)
    if gain != 1 or bias or noise:
        presented = image.astype(np.float32) * gain + bias
        if noise:
            presented += np.random.default_rng(814).normal(0, noise, image.shape)
        image = np.clip(presented, 0, 255).astype(np.uint8)
    return cv2.resize(image, (2448, 2048), interpolation=cv2.INTER_LINEAR) if full else image
