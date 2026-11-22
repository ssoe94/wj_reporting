"""Configuration-only inspection types for registered local image regions.

Inputs are uint8 grayscale or OpenCV BGR crops. Baseline samples are labelled
pairs of (crop, class). Calibration statistics are leave-one-out teaching
evidence. Blind validation is a separate workflow step.
"""

from collections import defaultdict
from dataclasses import dataclass
import math

import cv2
import numpy as np


SIDE = 16
FEATURE_SIZE = 3 * SIDE * SIDE
MAX_CROP_PIXELS = 16_000_000
MIN_CALIBRATION_PER_CLASS = 2
MIN_SEPARATION = .01


def calibration_crop(image):
    """Keep the same pixel input to the classifier without keeping the source frame in memory."""
    if not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.ndim not in (2, 3):
        raise ValueError("expected an 8-bit image crop")
    height, width = image.shape[:2]
    if min(height, width) < 4 or height * width > MAX_CROP_PIXELS:
        raise ValueError("image crop is empty or outside the supported size")
    if image.ndim == 3:
        if image.shape[2] != 3:
            raise ValueError("expected a BGR image crop")
        image = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    mode = cv2.INTER_AREA if min(height, width) >= SIDE else cv2.INTER_LINEAR
    return cv2.resize(image, (SIDE, SIDE), interpolation=mode)


def _feature(image):
    gray = calibration_crop(image).astype(np.float32) / 255
    horizontal = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3, scale=.125)
    vertical = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3, scale=.125)
    return np.stack((gray, horizontal, vertical)).reshape(3, SIDE * SIDE)


def _score(feature, prototype, luma_weight):
    mean_square = np.mean((feature - prototype) ** 2, axis=1)
    # Luminance adds contrast evidence even on a flat ROI. Signed derivatives
    # retain the positions and orientation of structural edges.
    distance = math.sqrt(float(luma_weight * mean_square[0]
                               + (1 - luma_weight) * np.mean(mean_square[1:])))
    return max(0., 1. - distance)


def _normalized_value(value):
    return type(value) in (int, float) and 0 <= value <= 1


def _blocked(stats, reason):
    return {"params": {}, "stats": stats, "separated": False, "reason": reason}


@dataclass(frozen=True)
class AppearancePlugin:
    name: str
    luma_weight: float
    required_labels: frozenset[str] | None = None

    def teach(self, samples):
        groups = defaultdict(list)
        for index, sample in enumerate(samples, 1):
            if not isinstance(sample, (tuple, list)) or len(sample) != 2:
                return _blocked({"sample_index": index}, "invalid_training_sample")
            image, label = sample
            if (not isinstance(label, str) or not label or len(label) > 64
                    or (self.required_labels is not None and label not in self.required_labels)):
                return _blocked({"sample_index": index}, "invalid_training_label")
            try:
                feature = _feature(image)
            except (ValueError, cv2.error):
                return _blocked({"sample_index": index}, "invalid_training_crop")
            groups[label].append(feature)

        labels = sorted(groups)
        counts = {label: len(groups[label]) for label in labels}
        stats = {"class_counts": counts, "samples": []}
        if (len(labels) < 2
                or (self.required_labels is not None and set(labels) != self.required_labels)
                or any(count < MIN_CALIBRATION_PER_CLASS for count in counts.values())):
            return _blocked(stats, "insufficient_calibration_classes")

        sums = {label: np.sum(groups[label], axis=0, dtype=np.float64) for label in labels}
        reference = {label: (sums[label] / counts[label]).astype(np.float32) for label in labels}
        distribution = []
        for label in labels:
            for feature in groups[label]:
                own_reference = ((sums[label] - feature) / (counts[label] - 1)).astype(np.float32)
                own_score = _score(feature, own_reference, self.luma_weight)
                rival_score = max(_score(feature, reference[rival], self.luma_weight)
                                  for rival in labels if rival != label)
                distribution.append((label, own_score, rival_score, own_score - rival_score))

        min_own = min(row[1] for row in distribution)
        max_rival = max(row[2] for row in distribution)
        min_margin = min(row[3] for row in distribution)
        stats.update(
            own_score_range=[round(min_own, 6), round(max(row[1] for row in distribution), 6)],
            rival_score_range=[round(min(row[2] for row in distribution), 6), round(max_rival, 6)],
            gap=round(min_own - max_rival, 6),
            minimum_margin=round(min_margin, 6),
            samples=[{"class": label, "own_score": round(own, 6), "rival_score": round(rival, 6),
                      "margin": round(margin, 6)}
                     for label, own, rival, margin in distribution],
        )
        if min_own - max_rival < MIN_SEPARATION or min_margin < MIN_SEPARATION:
            return _blocked(stats, "overlapping_score_distributions")

        params = {
            "feature_schema": 1,
            "prototypes": {label: reference[label].ravel().round(6).astype(float).tolist() for label in labels},
            "min_score": round((min_own + max_rival) / 2, 6),
            "min_margin": round(min_margin / 2, 6),
        }
        return {"params": params, "stats": stats, "separated": True, "reason": "separated_calibration_scores"}

    def _uncertain(self, reason, score=None):
        status = "retake" if self.name == "capture" else "undetermined"
        return {"status": status, "score": score, "reason": reason, "class": ""}

    def evaluate(self, image, params):
        if not isinstance(params, dict) or params.get("feature_schema") != 1:
            return self._uncertain("invalid_reference_parameters")
        references = params.get("prototypes")
        min_score = params.get("min_score")
        min_margin = params.get("min_margin")
        if (not isinstance(references, dict) or len(references) < 2
                or (self.required_labels is not None and set(references) != self.required_labels)
                or not _normalized_value(min_score) or not _normalized_value(min_margin)):
            return self._uncertain("invalid_reference_parameters")
        expected = params.get("expected_class") if self.name == "shape" else (
            "valid" if self.name == "capture" else "ok")
        if not isinstance(expected, str) or expected not in references:
            return self._uncertain("expected_class_missing")
        try:
            feature = _feature(image)
        except (ValueError, cv2.error):
            return self._uncertain("invalid_inspection_crop")

        similarities = []
        try:
            for label, encoded in references.items():
                if not isinstance(label, str) or not label or len(label) > 64:
                    return self._uncertain("invalid_reference_parameters")
                prototype = np.asarray(encoded, dtype=np.float32)
                if (prototype.shape != (FEATURE_SIZE,) or not np.isfinite(prototype).all()
                        or np.any(np.abs(prototype) > 1)):
                    return self._uncertain("invalid_reference_parameters")
                score = _score(feature, prototype.reshape(3, SIDE * SIDE), self.luma_weight)
                similarities.append((score, label))
        except (TypeError, ValueError, OverflowError):
            return self._uncertain("invalid_reference_parameters")
        similarities.sort(reverse=True)
        score, actual = similarities[0]
        score_out = round(score, 6)
        if score < min_score:
            return self._uncertain("reference_similarity_below_threshold", score_out)
        if score - similarities[1][0] < max(min_margin, MIN_SEPARATION / 2):
            return self._uncertain("competing_reference_scores", score_out)
        status = "OK" if actual == expected else ("retake" if self.name == "capture" else "NG")
        reason = "expected_class_matched" if status == "OK" else "different_class_matched"
        return {"status": status, "score": score_out, "reason": reason, "class": actual}


_BINARY = frozenset(("ok", "ng"))
PLUGINS = {
    "presence": AppearancePlugin("presence", .85, _BINARY),
    "shape": AppearancePlugin("shape", .65),
    "direction": AppearancePlugin("direction", .65, _BINARY),
    "capture": AppearancePlugin("capture", .80, frozenset(("valid", "invalid"))),
}
