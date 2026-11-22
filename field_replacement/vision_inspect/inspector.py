"""Two-step 2D alignment and presence checks with reusable working buffers."""

from dataclasses import dataclass
import json
import math
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np


ITEMS = frozenset(("damper_1", "damper_2", "label"))
MAX_ENCODED = 48 * 1024 * 1024
MAX_PIXELS = 16_000_000


def read_image(path):
    """Read a local, ordinary 8-bit image, including Windows Unicode paths."""
    path = Path(path)
    try:
        with path.open("rb") as stream:
            content = stream.read(MAX_ENCODED + 1)
        if not content or len(content) > MAX_ENCODED:
            raise ValueError("encoded image is empty or exceeds the byte limit")
        image = cv2.imdecode(np.frombuffer(content, np.uint8), cv2.IMREAD_UNCHANGED)
        if image is None or image.dtype != np.uint8 or image.shape[0] * image.shape[1] > MAX_PIXELS:
            raise ValueError("image must be a readable, bounded 8-bit frame")
        if image.ndim == 3 and image.shape[2] == 3:
            return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        if image.ndim != 2:
            raise ValueError("unsupported image channels")
        return image
    except (OSError, cv2.error) as exc:
        raise ValueError("could not read image") from exc


def _number(value, key, low, high):
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"invalid {key}")
    return value


def _integer(value, key, low, high):
    if type(value) != int or not low <= value <= high:
        raise ValueError(f"invalid {key}")
    return value


def load_settings(path):
    path = Path(path)
    with path.open("rb") as stream:
        raw = stream.read(64 * 1024 + 1)
    if len(raw) > 64 * 1024:
        raise ValueError("profile exceeds the size limit")
    settings = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(settings, dict) or settings.get("schema") != 1:
        raise ValueError("expected inspection profile schema 1")
    if settings.get("camera") not in ("Cam1", "Cam2"):
        raise ValueError("profile camera must be Cam1 or Cam2")
    return settings


def load_reference(directory, name):
    if not isinstance(name, str) or not name:
        raise ValueError("missing reference image path")
    relative = Path(name)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("profile references must remain with the profile")
    path = (directory / relative).resolve()
    if not path.is_relative_to(directory.resolve()):
        raise ValueError("profile reference resolves outside the profile directory")
    return read_image(path)


@dataclass(frozen=True)
class Box:
    x: int
    y: int
    w: int
    h: int

    @classmethod
    def relative(cls, values, width, height):
        if not isinstance(values, list) or len(values) != 4:
            raise ValueError("box must have four normalized coordinates")
        x, y, w, h = (_number(value, "box coordinate", 0, 1) for value in values)
        if x + w > 1 + 1e-9 or y + h > 1 + 1e-9:
            raise ValueError("box extends outside the frame")
        left, top = round(x * width), round(y * height)
        return cls(left, top, round((x + w) * width) - left, round((y + h) * height) - top)

    def crop(self, image):
        return image[self.y:self.y + self.h, self.x:self.x + self.w]

    def expand(self, margin):
        return Box(self.x - margin, self.y - margin, self.w + 2 * margin, self.h + 2 * margin)

    def inside(self, width, height):
        return self.x >= 0 and self.y >= 0 and self.x + self.w <= width and self.y + self.h <= height


class Matcher:
    def __init__(self, reference, box, margin):
        self.box = box
        self.search = box.expand(margin)
        height, width = reference.shape
        if min(box.w, box.h) < 10 or not self.search.inside(width, height):
            raise ValueError("template or search window is too small or outside the image")
        self.template = np.ascontiguousarray(box.crop(reference))
        if cv2.meanStdDev(self.template)[1].item() < 3:
            raise ValueError("template needs detectable contrast and shape")
        self.result = np.empty((2 * margin + 1, 2 * margin + 1), np.float32)

    def match(self, image):
        area = self.search.crop(image)
        cv2.matchTemplate(area, self.template, cv2.TM_CCOEFF_NORMED, result=self.result)
        _, confidence, _, (x, y) = cv2.minMaxLoc(self.result)
        return confidence, (self.search.x + x - self.box.x, self.search.y + y - self.box.y)


class Aligner:
    """Locate stable part features and accept only a plausible similarity transform."""

    def __init__(self, raw_reference, settings):
        width = _integer(settings.get("working_width"), "working_width", 256, 4096)
        height = round(raw_reference.shape[0] * width / raw_reference.shape[1])
        if min(height, width) < 200 or width * height > MAX_PIXELS:
            raise ValueError("unsupported working image dimensions")
        self.size = (width, height)
        scale = cv2.INTER_AREA if width < raw_reference.shape[1] else cv2.INTER_LINEAR
        self.reference = cv2.resize(raw_reference, self.size, interpolation=scale)
        self.gray = np.empty((height, width), np.uint8)
        self.aligned = np.empty_like(self.gray)
        self.color = None

        policy = settings.get("alignment")
        if not isinstance(policy, dict):
            raise ValueError("alignment settings are required")
        anchors = policy.get("anchors")
        if not isinstance(anchors, list) or not 2 <= len(anchors) <= 6:
            raise ValueError("configure two to six stable alignment anchors")
        margin = _integer(policy.get("search_px"), "alignment search_px", 1, 192)
        self.min_score = _number(policy.get("min_score"), "anchor min_score", .05, 1)
        self.max_rotation = _number(policy.get("max_rotation_deg"), "max_rotation_deg", 0, 20)
        self.max_shift = _number(policy.get("max_shift_px"), "max_shift_px", 0, margin)
        self.scale_error = _number(policy.get("max_scale_error"), "max_scale_error", 0, .2)
        self.max_error = _number(policy.get("max_residual_px"), "max_residual_px", .1, 20)
        self.min_scene_std = _number(policy.get("min_scene_std"), "min_scene_std", 0, 64)
        self.matchers = [Matcher(self.reference, Box.relative(box, width, height), margin) for box in anchors]
        self.centers = np.array([(item.box.x + item.box.w / 2, item.box.y + item.box.h / 2)
                                 for item in self.matchers], dtype=np.float64)
        delta = self.centers[:, None] - self.centers
        if np.linalg.norm(delta, axis=2).max() < .2 * min(width, height):
            raise ValueError("alignment anchors must be spread over the part")
        # Expected anchor positions are constant, so compute the fit operator once.
        system = np.array([(x, -y, 1, 0) if axis == 0 else (y, x, 0, 1)
                           for x, y in self.centers for axis in (0, 1)])
        self.fit = np.linalg.pinv(system)
        self.homogeneous = np.column_stack((self.centers, np.ones(len(self.centers))))

    def _working_gray(self, image):
        width, height = self.size
        if (not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.ndim not in (2, 3)
                or (image.ndim == 3 and image.shape[2] != 3)):
            return None
        h, w = image.shape[:2]
        if min(w, h) < 200 or w * h > MAX_PIXELS or abs(w * height - h * width) > .006 * h * width:
            return None
        if image.ndim == 2 and (w, h) == self.size:
            return image
        scale = cv2.INTER_AREA if w > width else cv2.INTER_LINEAR
        if image.ndim == 2:
            cv2.resize(image, self.size, dst=self.gray, interpolation=scale)
        else:
            if self.color is None:
                self.color = np.empty((height, width, 3), np.uint8)
            cv2.resize(image, self.size, dst=self.color, interpolation=scale)
            cv2.cvtColor(self.color, cv2.COLOR_BGR2GRAY, dst=self.gray)
        return self.gray

    def align(self, image):
        gray = self._working_gray(image)
        if gray is None:
            return None, {"reason": "invalid_shape_type_or_aspect"}
        if cv2.meanStdDev(gray[::6, ::6])[1].item() < self.min_scene_std:
            return None, {"reason": "insufficient_scene_contrast"}
        matches = [matcher.match(gray) for matcher in self.matchers]
        scores = [round(confidence, 4) for confidence, _ in matches]
        if min(confidence for confidence, _ in matches) < self.min_score:
            return None, {"reason": "anchor_not_found", "scores": scores}
        observed = self.centers + [offset for _, offset in matches]
        a, b, dx, dy = self.fit @ observed.ravel()
        matrix = np.array(((a, -b, dx), (b, a, dy)), dtype=np.float64)
        residual = float(np.max(np.linalg.norm(self.homogeneous @ matrix.T - observed, axis=1)))
        width, height = self.size
        center = np.array((width / 2, height / 2, 1))
        shift = np.linalg.norm(matrix @ center - center[:2])
        angle = math.degrees(math.atan2(b, a))
        scale = math.hypot(a, b)
        details = {"scores": scores, "rotation_deg": round(angle, 3), "scale": round(scale, 4),
                   "residual_px": round(residual, 3), "center_shift_px": round(float(shift), 3)}
        if (abs(angle) > self.max_rotation or shift > self.max_shift
                or abs(scale - 1) > self.scale_error or residual > self.max_error):
            return None, {"reason": "position_outside_limit", **details}
        cv2.warpAffine(gray, matrix, self.size, dst=self.aligned, flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
        return matrix, {"reason": "position_aligned", **details}


class Inspector:
    """One camera profile and one processing worker. Inspect calls reuse image buffers."""

    @classmethod
    def from_file(cls, profile_path):
        profile_path = Path(profile_path)
        settings = load_settings(profile_path)
        return cls(settings, load_reference(profile_path.parent, settings.get("reference")), profile_path.parent)

    def __init__(self, settings, reference, directory):
        self.camera = settings["camera"]
        self.aligner = Aligner(reference, settings)
        items = settings.get("items")
        if not isinstance(items, dict) or not items or not items.keys() <= ITEMS:
            raise ValueError("profile items must be a nonempty subset of the approved inspection items")
        self.items = {}
        width, height = self.aligner.size
        for name, item in items.items():
            if not isinstance(item, dict):
                raise ValueError("invalid inspection item settings")
            item_reference = self.aligner.reference
            if "reference" in item:
                item_reference = load_reference(directory, item["reference"])
                if item_reference.shape != (height, width):
                    raise ValueError("item reference must be aligned at the configured working size")
            margin = _integer(item.get("search_px"), "item search_px", 1, 192)
            matcher = Matcher(item_reference, Box.relative(item.get("box"), width, height), margin)
            present = _number(item.get("present_score"), "present_score", .01, 1)
            missing = _number(item.get("missing_score"), "missing_score", -1, .99)
            shift = _number(item.get("placement_px"), "placement_px", 0, margin)
            if missing >= present:
                raise ValueError("missing_score must be below present_score")
            self.items[name] = (matcher, present, missing, shift)

    def inspect(self, image):
        start = perf_counter()
        self.has_alignment = False
        matrix, alignment = self.aligner.align(image)
        result = {}
        if matrix is not None:
            self.has_alignment = True
        for name, (matcher, present, missing, shift) in self.items.items():
            if matrix is None:
                result[name] = {"status": "undetermined", "score": None, "reason": alignment["reason"]}
                continue
            search = matcher.search
            corners = np.array(((search.x, search.y, 1), (search.x + search.w - 1, search.y, 1),
                                (search.x, search.y + search.h - 1, 1),
                                (search.x + search.w - 1, search.y + search.h - 1, 1)))
            mapped = corners @ matrix.T
            width, height = self.aligner.size
            if (mapped.min() < 0 or np.max(mapped[:, 0]) >= width - 1 or np.max(mapped[:, 1]) >= height - 1):
                result[name] = {"status": "undetermined", "score": None, "reason": "inspection_area_truncated"}
                continue
            score, offset = matcher.match(self.aligner.aligned)
            if score >= present:
                status, reason = ("present", "appearance_and_placement_match") if math.hypot(*offset) <= shift else (
                    "misplaced", "appearance_matches_outside_placement_tolerance")
            elif score <= missing:
                status, reason = "missing", "expected_appearance_not_detected"
            else:
                status, reason = "undetermined", "appearance_confidence_in_review_band"
            result[name] = {"status": status, "score": round(score, 4), "offset_px": list(offset), "reason": reason}
        ok = all(item["status"] == "present" for item in result.values())
        return {"camera": self.camera, "decision": "OK" if ok else "NG",
                "reason": "all_items_present" if ok else "item_not_confirmed", "alignment": alignment,
                "items": result, "timing_ms": (perf_counter() - start) * 1000}

    def review_crops(self):
        """Copy aligned ROI pixels for an explicitly requested local review."""
        if not getattr(self, "has_alignment", False):
            return {}
        return {name: matcher.box.crop(self.aligner.aligned).copy()
                for name, (matcher, _, _, _) in self.items.items()}
