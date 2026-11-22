"""Match the registered structure of both head shapes in native image handedness."""

from dataclasses import dataclass
import json
from pathlib import Path

import cv2
import numpy as np

from .bracket_alignment import _edge_map
from .fast_alignment import _MaskedSearch
from .inspector import _integer, _number, load_reference


TYPES = ("A", "B")
CAMERA_TYPES = {"Cam1": "A", "Cam2": "B"}


@dataclass(frozen=True)
class TypeDecision:
    expected_type: str
    actual_type: str
    type_result: str
    score_a: float | None
    score_b: float | None
    margin: float | None
    type_reason: str


def canonical_crop(aligned, matrix, size):
    """Change the view to a common scale and origin while preserving left and right."""
    return cv2.warpAffine(aligned, matrix, size, flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)


def validate_view(raw):
    matrix = np.asarray(raw, dtype=np.float32)
    if matrix.shape != (2, 3) or not np.isfinite(matrix).all():
        raise ValueError("Invalid head coordinate transform")
    determinant = np.linalg.det(matrix[:, :2])
    if determinant <= 0 or not .35 <= determinant <= 3:
        raise ValueError("Head coordinate transform must preserve handedness and scale")
    return matrix


class HeadTypeProfile:
    """Score A and B from one edge crop. Only the result comparison uses camera identity."""

    def __init__(self, config, directory):
        if config.get("schema") != 1 or set(config["views"]) != set(CAMERA_TYPES):
            raise ValueError("Expected a schema 1 head profile for both cameras")
        width, height = config["size"]
        self.size = (_integer(width, "head crop width", 40, 400),
                     _integer(height, "head crop height", 30, 300))
        self.views = {camera: validate_view(raw) for camera, raw in config["views"].items()}
        corners = np.float32([[(0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1)]])
        self.bounds = {}
        for camera, view in self.views.items():
            xy = cv2.transform(corners, view)[0]
            x, y = np.floor(xy.min(axis=0)).astype(int)
            right, bottom = np.ceil(xy.max(axis=0)).astype(int) + 1
            self.bounds[camera] = (int(x), int(y), int(right - x), int(bottom - y))
        self.search = _integer(config["search_px"], "head template search", 1, 12)
        self.min_similarity = _number(config["min_similarity"], "head similarity", 0, 1)
        self.min_margin = _number(config["min_margin"], "head score margin", 0.01, 1)
        mask = load_reference(directory, config["mask"])
        if mask.shape != self.size[::-1]:
            raise ValueError("Head mask must match the canonical crop size")
        pad = self.search
        self.mask = np.uint8(mask[pad:-pad, pad:-pad] != 0) * 255
        if cv2.countNonZero(self.mask) < 60:
            raise ValueError("Head mask has too little structural support")
        if set(config["templates"]) != set(TYPES):
            raise ValueError("Both shape templates are required")
        self.templates = {}
        for kind in TYPES:
            image = load_reference(directory, config["templates"][kind])
            if image.shape != mask.shape:
                raise ValueError("Head template shape differs from the mask")
            template = _edge_map(image)[pad:-pad, pad:-pad].copy()
            if cv2.meanStdDev(template, mask=self.mask)[1].item() < 3:
                raise ValueError("Head template lacks shape contrast")
            self.templates[kind] = template
        self.matcher = _MaskedSearch(mask.shape, [(self.templates[kind], self.mask) for kind in TYPES])

    @classmethod
    def from_path(cls, path):
        path = Path(path)
        with path.open("rb") as source:
            raw = source.read(65537)
        if len(raw) > 65536:
            raise ValueError("Head profile exceeds the size limit")
        return cls(json.loads(raw.decode("utf-8-sig")), path.parent)

    def scores(self, patch):
        if patch.shape != self.size[::-1] or patch.dtype != np.uint8:
            raise ValueError("Expected a canonical grayscale head crop")
        feature = _edge_map(patch)
        return tuple(min(1.0, max(0.0, float(response.max()))) for response in self.matcher.responses(feature))

    def classify(self, patch, expected):
        score_a, score_b = self.scores(patch)
        margin = abs(score_a - score_b)
        if max(score_a, score_b) < self.min_similarity:
            return TypeDecision(expected, "", "undetermined", score_a, score_b, margin, "weak_head_shape")
        if margin < self.min_margin:
            return TypeDecision(expected, "", "undetermined", score_a, score_b, margin, "head_scores_too_close")
        actual = "A" if score_a > score_b else "B"
        return TypeDecision(expected, actual, "OK" if actual == expected else "NG",
                            score_a, score_b, margin, "expected_head_shape" if actual == expected else
                            "opposite_head_shape")

    def inspect(self, camera, validity, matrix, aligner):
        expected = CAMERA_TYPES[camera]
        if validity != "normal":
            return TypeDecision(expected, "", "not_inspected", None, None, None, "capture_not_normal"), None
        view = self.views[camera]
        if not aligner.fully_visible(matrix, self.bounds[camera]):
            return TypeDecision(expected, "", "undetermined", None, None, None, "head_out_of_frame"), None
        patch = canonical_crop(aligner.aligned, view, self.size)
        return self.classify(patch, expected), patch
