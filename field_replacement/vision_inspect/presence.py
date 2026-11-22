"""Bracket-relative, offline presence and visible displacement scoring."""

from dataclasses import dataclass
import math
from pathlib import Path

import cv2
import numpy as np

from .evaluate import ITEMS
from .inspector import load_reference, load_settings


ITEM_ZONE = {"damper_1": "upper", "label": "center", "damper_2": "lower"}
SHAPE_KERNEL = np.ones((5, 5), dtype=np.uint8)


@dataclass(frozen=True)
class BrightPart:
    x: float
    y: float
    long_side: float
    short_side: float
    angle: float
    rectangularity: float
    contrast: float


def bright_parts(gray, min_gray, min_contrast):
    background = float(np.median(gray))
    threshold = max(min_gray, min(254, math.ceil(background + min_contrast)))
    _, mask = cv2.threshold(gray, threshold - 1, 255, cv2.THRESH_BINARY)
    # Thin specular ribs sometimes touch the label. Open the mask so they
    # cannot connect the label outline to the adjacent highlight or ROI edge.
    shape_mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, SHAPE_KERNEL)
    contours, _ = cv2.findContours(shape_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    parts = []
    for contour in contours:
        area = cv2.contourArea(contour)
        if area < 12:
            continue
        x, y, w, h = cv2.boundingRect(contour)
        if x == 0 or y == 0 or x + w == gray.shape[1] or y + h == gray.shape[0]:
            continue
        (cx, cy), (width, height), angle = cv2.minAreaRect(contour)
        if min(width, height) < 2:
            continue
        if width < height:
            angle += 90
        contrast = float(np.percentile(gray[y:y + h, x:x + w], 80)) - background
        parts.append(BrightPart(cx, cy, max(width, height), min(width, height),
                                angle, min(1.0, area / (width * height)), contrast))
    return parts


def angular_difference(observed, nominal, period):
    return abs((observed - nominal + period / 2) % period - period / 2)


def crop_box(frame, box):
    x, y, w, h = box
    return frame[y:y + h, x:x + w]


def validate_box(box, size, item_id):
    if not isinstance(box, list) or len(box) != 4 or any(type(value) is not int for value in box):
        raise ValueError(f"Invalid pixel box for {item_id}")
    x, y, w, h = box
    width, height = size
    if min(x, y) < 0 or min(w, h) < 8 or x + w > width or y + h > height:
        raise ValueError(f"Pixel box outside profile for {item_id}")


@dataclass(frozen=True)
class Assessment:
    status: str
    score: float | None
    reason: str


@dataclass
class PresenceItem:
    box: list
    expected: BrightPart
    empty_box: list
    empty_template: np.ndarray
    min_gray: int
    min_contrast: float
    min_empty_match: float
    position_limit: float
    angle_limit: float
    angle_period: float

    @classmethod
    def from_config(cls, item_id, settings, directory, size):
        box = settings["box"]
        validate_box(box, size, item_id)
        empty_box = settings["empty_search_box"]
        validate_box(empty_box, (box[2], box[3]), item_id)
        empty = load_reference(directory, settings["empty_reference"])
        if any(a > b for a, b in zip(empty.shape, (empty_box[3], empty_box[2]))) or empty.std() < 3:
            raise ValueError(f"Invalid empty template for {item_id}")
        expected = BrightPart(**settings["expected"])
        if not (0 <= expected.x < box[2] and 0 <= expected.y < box[3]
                and 2 <= expected.short_side <= expected.long_side <= max(box[2:])):
            raise ValueError(f"Invalid bright geometry for {item_id}")
        numbers = (settings["min_gray"], settings["min_contrast"], settings["min_empty_match"],
                   settings["position_limit"], settings["angle_limit"])
        if not all(isinstance(value, (int, float)) and math.isfinite(value) and value > 0 for value in numbers):
            raise ValueError(f"Invalid threshold for {item_id}")
        if not 0 < numbers[0] < 255 or not 0 < numbers[2] <= 1:
            raise ValueError(f"Invalid gray/empty threshold for {item_id}")
        return cls(box, expected, empty_box, empty, *numbers, 180 if item_id == "label" else 90)

    def assess(self, patch):
        if np.std(patch) < 5:
            return Assessment("undetermined", None, "low_local_contrast")
        expected = self.expected
        candidates = []
        for part in bright_parts(patch, self.min_gray, self.min_contrast):
            dx, dy = part.x - expected.x, part.y - expected.y
            offset = math.hypot(dx, dy)
            if (abs(dx) > max(14.0, expected.short_side * 0.7)
                    or abs(dy) > max(14.0, expected.long_side * 0.27)):
                continue
            short_ratio = part.short_side / expected.short_side
            long_ratio = part.long_side / expected.long_side
            if (not 0.60 <= short_ratio <= 1.50 or not 0.63 <= long_ratio <= 1.46
                    or part.rectangularity < 0.62 or part.contrast < self.min_contrast):
                continue
            agreement = min(short_ratio, 1 / short_ratio, long_ratio, 1 / long_ratio)
            score = 0.40 * agreement + 0.35 * part.rectangularity + 0.25 * min(1, part.contrast / 110)
            angle = angular_difference(part.angle, expected.angle, self.angle_period)
            candidates.append((score, offset, angle))
        if candidates:
            candidates.sort(reverse=True)
            score, offset, angle = candidates[0]
            if len(candidates) > 1 and candidates[1][0] >= score - 0.08:
                return Assessment("undetermined", score, "competing_bright_components")
            if offset > self.position_limit or angle > self.angle_limit:
                return Assessment("misplaced", score, f"visible_offset_{offset:.1f}px_angle_{angle:.1f}deg")
            return Assessment("present", score, f"bright_shape_offset_{offset:.1f}px_angle_{angle:.1f}deg")

        search = crop_box(patch, self.empty_box)
        empty_score = float(cv2.matchTemplate(search, self.empty_template, cv2.TM_CCOEFF_NORMED).max())
        # A reflected or partly visible bright part must not be mistaken for a known empty socket.
        bright_fraction = float(np.count_nonzero(search >= self.min_gray)) / search.size
        if empty_score >= self.min_empty_match and bright_fraction <= 0.12:
            return Assessment("missing", empty_score, "empty_reference_match")
        return Assessment("undetermined", max(0.0, empty_score), "weak_or_conflicting_item_evidence")


class PresenceProfile:
    """Evaluate one camera's registered frame and three local item profiles."""

    def __init__(self, profile_path, aligner_class=None):
        from .bracket_alignment import BracketAligner

        profile_path = Path(profile_path)
        config = load_settings(profile_path)
        directory = profile_path.parent
        aligner_class = aligner_class or BracketAligner
        self.aligner = aligner_class(load_reference(directory, config["reference"]), config)
        self.camera = config["camera"]
        if set(config["items"]) != set(ITEMS):
            raise ValueError("Presence profile needs both damper positions and the label")
        self.items = {key: PresenceItem.from_config(key, config["items"][key], directory, self.aligner.size)
                      for key in ITEMS}

    def exclusion_reason(self, matrix, diagnostics, key, box):
        if matrix is None:
            return diagnostics["reason"]
        zone = ITEM_ZONE[key]
        if not diagnostics["region_valid"][zone]:
            return diagnostics.get("region_reasons", {}).get(zone, f"{zone}_region_not_confirmed")
        if not self.aligner.fully_visible(matrix, box):
            return "item_roi_out_of_frame"
        return None

    def inspect(self, image):
        matrix, diagnostics = self.aligner.align(image)
        return matrix, diagnostics, self.assess_aligned(matrix, diagnostics)

    def assess_aligned(self, matrix, diagnostics):
        assessments = {}
        for key, item in self.items.items():
            reason = self.exclusion_reason(matrix, diagnostics, key, item.box)
            if reason:
                assessments[key] = Assessment("undetermined", None, reason)
            else:
                assessments[key] = item.assess(crop_box(self.aligner.aligned, item.box))
        return assessments

    def crops(self, matrix, diagnostics):
        if matrix is None:
            return {}
        return {key: crop_box(self.aligner.aligned, item.box)
                for key, item in self.items.items() if self.exclusion_reason(matrix, diagnostics, key, item.box) is None}
