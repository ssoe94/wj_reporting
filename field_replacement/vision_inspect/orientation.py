"""Check molded front-side structure independently of attachment and A/B results."""

from dataclasses import dataclass
import json
from pathlib import Path

import cv2
import numpy as np

from .inspector import _integer, _number, load_reference


_FILTER_BORDER = 4
FEATURE_NAMES = ("round_socket", "molded_plate", "upper_web", "lower_web", "upper_wall", "lower_wall")


@dataclass(frozen=True)
class OrientationDecision:
    status: str
    reason: str
    features: dict


@dataclass(frozen=True)
class _Cue:
    name: str
    method: str
    box: tuple[int, int, int, int]
    pad: int
    min_score: float
    normal: tuple[np.ndarray, ...]
    alternatives: dict[str, tuple[np.ndarray, ...]]
    alternative_margin: float
    alternative_floor: float


def _appearance(gray, method):
    local = gray.astype(np.float32)
    if method == "engraving":
        return local - cv2.GaussianBlur(local, (7, 7), 1.25)
    soft = cv2.GaussianBlur(local, (3, 3), .75)
    horizontal = cv2.Sobel(soft, cv2.CV_32F, 1, 0)
    vertical = cv2.Sobel(soft, cv2.CV_32F, 0, 1)
    return cv2.magnitude(horizontal, vertical)


def _region(image, box, pad, method):
    x, y, width, height = box
    radius = pad + _FILTER_BORDER
    patch = image[y - radius:y + height + radius, x - radius:x + width + radius]
    processed = _appearance(patch, method)
    border = _FILTER_BORDER
    return np.ascontiguousarray(processed[border:-border, border:-border])


def _peak(area, template):
    response = cv2.matchTemplate(area, template, cv2.TM_CCOEFF_NORMED)
    return max(0., min(1., float(cv2.minMaxLoc(response)[1])))


def _settings(raw, size):
    if set(raw) != set(FEATURE_NAMES):
        raise ValueError("Expected all six orientation features")
    width, height = size
    parsed = {}
    for name, obj in raw.items():
        box = obj["box"]
        if len(box) != 4 or any(type(value) is not int for value in box):
            raise ValueError(f"Invalid orientation box for {name}")
        x, y, w, h = box
        pad = _integer(obj["pad"], "orientation search padding", 1, 25)
        border = pad + _FILTER_BORDER
        if min(w, h) < 8 or min(x, y) < border or x + w + border > width or y + h + border > height:
            raise ValueError(f"Orientation box outside image for {name}")
        method = obj.get("method")
        if method not in ("shape", "engraving"):
            raise ValueError(f"Unsupported orientation feature method for {name}")
        parsed[name] = (tuple(box), pad, method, _number(obj["min_score"], "orientation similarity", .05, 1))
    return parsed


class OrientationProfile:
    """Require several separated molded features on the front side of the aligned part."""

    def __init__(self, config, directory):
        cameras = ("Cam1", "Cam2")
        if config.get("schema") != 1 or set(config["cameras"]) != set(cameras):
            raise ValueError("Expected a schema 1 orientation reference for both cameras")
        references = {camera: load_reference(directory, config["cameras"][camera]["reference"]) for camera in cameras}
        if references["Cam1"].shape != references["Cam2"].shape:
            raise ValueError("Orientation reference dimensions must match")
        self.size = references["Cam1"].shape[::-1]
        regions = {camera: _settings(config["cameras"][camera]["features"], self.size) for camera in cameras}
        alternative_margin = _number(config["alternative_margin"], "orientation alternative margin", .02, .5)
        alternative_floor = _number(config["alternative_floor"], "orientation alternative score", .25, 1)
        engravings = {}
        for camera in cameras:
            box = regions[camera]["molded_plate"][0]
            extra = config["cameras"][camera].get("engraving_references", [])
            if not isinstance(extra, list) or len(extra) > 3:
                raise ValueError("Expected up to three locally aligned engraving exemplars")
            native = [_region(references[camera], box, 0, "engraving")]
            for file in extra:
                exemplar = load_reference(directory, file)
                border = _FILTER_BORDER
                if exemplar.shape != (box[3] + 2 * border, box[2] + 2 * border):
                    raise ValueError("Engraving exemplar must include its filter border")
                feature = _appearance(exemplar, "engraving")[border:-border, border:-border]
                native.append(np.ascontiguousarray(feature))
            engravings[camera] = tuple(native)

        self.cues = {}
        for camera, other in (("Cam1", "Cam2"), ("Cam2", "Cam1")):
            self.cues[camera] = []
            for name in FEATURE_NAMES:
                box, pad, method, minimum = regions[camera][name]
                normal = (engravings[camera] if name == "molded_plate"
                          else (_region(references[camera], box, 0, method),))
                if any(cv2.meanStdDev(template)[1].item() < 2 for template in normal):
                    raise ValueError(f"Reference detail too weak for {camera}/{name}")
                alternatives = {}
                if name == "molded_plate":
                    alternatives = {
                        "horizontal_mirror": tuple(cv2.flip(template, 1) for template in normal),
                        "vertical_mirror": tuple(cv2.flip(template, 0) for template in normal),
                        "rotation_180": tuple(cv2.flip(template, -1) for template in normal),
                        "opposite_camera_mirror": tuple(
                            cv2.flip(cv2.resize(template, box[2:]), 1) for template in engravings[other]),
                    }
                self.cues[camera].append(_Cue(name, method, box, pad, minimum, normal, alternatives,
                                              alternative_margin, alternative_floor))

    @classmethod
    def from_path(cls, path):
        path = Path(path)
        with path.open("rb") as source:
            content = source.read(65_537)
        if len(content) > 65_536:
            raise ValueError("Orientation profile exceeds the size limit")
        return cls(json.loads(content.decode("utf-8-sig")), path.parent)

    def inspect(self, camera, aligned_gray):
        if aligned_gray is None or aligned_gray.shape != self.size[::-1] or aligned_gray.dtype != np.uint8:
            return OrientationDecision("undetermined", "missing_aligned_front_view", {})
        details = {}
        weak = []
        contradictions = []
        for cue in self.cues[camera]:
            search = _region(aligned_gray, cue.box, cue.pad, cue.method)
            score = max(_peak(search, template) for template in cue.normal)
            scores = {kind: max(_peak(search, template) for template in templates)
                      for kind, templates in cue.alternatives.items()}
            for kind, alternative in scores.items():
                if alternative >= cue.alternative_floor and alternative - score >= cue.alternative_margin:
                    contradictions.append(f"{cue.name}:{kind}")
            if score < cue.min_score:
                weak.append(cue.name)
            details[cue.name] = {"expected": round(score, 4), "minimum": cue.min_score,
                                 **{kind: round(value, 4) for kind, value in scores.items()}}
        if contradictions:
            return OrientationDecision("NG", f"opposite_structure:{contradictions[0]}", details)
        if weak:
            return OrientationDecision("undetermined", f"weak_structure:{','.join(weak)}", details)
        return OrientationDecision("OK", "front_structure_consistent", details)
