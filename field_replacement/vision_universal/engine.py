"""Inspection dispatch with configurable anchors and relative item regions."""

from copy import deepcopy
from time import perf_counter_ns

import cv2
import numpy as np

from .recipe import BRACKET_DRIVER, RecipeError, box, identify, inside, validate_recipe


class PoseUnavailable(RecipeError):
    pass


def _crop(image, region):
    x, y, w, h = region
    return image[y:y + h, x:x + w]


def frame_for(frame, size):
    if not isinstance(frame, np.ndarray) or frame.ndim != 2 or frame.dtype != np.uint8 or min(frame.shape) < 2:
        raise PoseUnavailable("Unsupported grayscale frame")
    w, h = size
    sh, sw = frame.shape
    if abs(sw * h - sh * w) > .006 * sh * w:
        raise PoseUnavailable("Frame aspect ratio differs from the recipe")
    return frame if (sw, sh) == (w, h) else cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA)


def teach_anchors(slot_recipe, gray):
    """Learn the fixed reference patches from a calibration frame."""
    taught = deepcopy(slot_recipe)
    alignment = taught["alignment"]
    if alignment["method"] == "fixed":
        return taught
    image = frame_for(gray, taught["frame_size"])
    for anchor in alignment["anchors"]:
        patch = _crop(image, box(anchor["box"]))
        if patch.size == 0 or cv2.meanStdDev(patch)[1].item() < 3:
            raise RecipeError(f"Anchor {anchor['id']} is too flat to locate")
        anchor["template"] = patch.tolist()
    return taught


def _partial(status, reason):
    return {"status": status, "score": None, "reason": reason, "class": ""}


class _Slot:
    def __init__(self, config, *, draft):
        self.size = tuple(config["frame_size"])
        self.items = config["items"]
        self.capture = next(item for item in self.items if item["type"] == "capture")
        alignment = config["alignment"]
        self.anchors = {anchor["id"]: box(anchor["box"]) for anchor in alignment["anchors"]}
        self.seek = []
        self.translation = alignment["method"] == "translation"
        self.min_score = alignment.get("min_score", .72)
        self.max_offset_spread = alignment.get("max_offset_spread", 5)
        if (type(self.min_score) not in (float, int) or not .1 <= self.min_score <= 1
                or type(self.max_offset_spread) is not int or not 0 <= self.max_offset_spread <= 30):
            raise RecipeError("Invalid alignment thresholds")
        if self.translation:
            for anchor in alignment["anchors"]:
                if draft and "template" not in anchor:
                    continue
                x, y, w, h = self.anchors[anchor["id"]]
                rows = anchor["template"]
                if (not isinstance(rows, list) or len(rows) != h
                        or any(not isinstance(row, list) or len(row) != w for row in rows)
                        or any(type(pixel) is not int or not 0 <= pixel <= 255 for row in rows for pixel in row)):
                    raise RecipeError("Invalid anchor template pixels")
                template = np.asarray(rows, dtype=np.uint8)
                if cv2.meanStdDev(template)[1].item() < 3:
                    raise RecipeError("Anchor template is too flat")
                self.seek.append((x, y, box(anchor["search"]), template))

    def offsets(self, gray):
        if not self.translation:
            return 0, 0
        if len(self.seek) != len(self.anchors):
            raise PoseUnavailable("Untaught alignment anchor")
        offsets = []
        for x, y, search, template in self.seek:
            response = cv2.matchTemplate(_crop(gray, search), template, cv2.TM_CCOEFF_NORMED)
            _, maximum, _, (tx, ty) = cv2.minMaxLoc(response)
            if not np.isfinite(maximum) or maximum < self.min_score:
                raise PoseUnavailable("Anchor was not confirmed")
            # A distant near-tie indicates a repeating feature, not a stable pose.
            gap = 4
            response[max(0, ty-gap):ty+gap+1, max(0, tx-gap):tx+gap+1] = -1
            if float(response.max()) > maximum - .035:
                raise PoseUnavailable("Multiple placements match the same anchor")
            offsets.append((search[0] + tx - x, search[1] + ty - y))
        bounds = np.asarray(offsets)
        if np.ptp(bounds, axis=0).max() > self.max_offset_spread:
            raise PoseUnavailable("Anchors disagree on the translation")
        return tuple(np.median(bounds, axis=0).round().astype(int))

    def crop(self, gray, item, offset):
        dx, dy = offset
        x, y, w, h = item["roi"]
        ax, ay, _, _ = self.anchors[item["anchor"]]
        region = x + ax + dx, y + ay + dy, w, h
        if not inside(region, self.size):
            raise PoseUnavailable("An inspection region is outside the frame")
        return _crop(gray, region)


def _overall(capture, items, critical):
    if capture["status"] != "OK":
        return "retake"
    statuses = [items[key]["status"] for key in critical]
    if "NG" in statuses:
        return "NG"
    if any(result != "OK" for result in statuses):
        return "undetermined"
    return "OK"


class Engine:
    """A reusable local engine instance, bound to one recipe version."""

    def __init__(self, recipe, asset_root=None, *, draft=False):
        self.recipe = deepcopy(validate_recipe(recipe, ready=not draft))
        self.model_id, self.part_id, self.version = identify(self.recipe)
        self.slots = self.recipe["slots"]
        self.driver = None
        if self.recipe.get("driver") == BRACKET_DRIVER:
            from .bracket033 import Bracket033
            self.driver = Bracket033(self.recipe, asset_root)
        else:
            self._slots = {name: _Slot(cfg, draft=draft) for name, cfg in self.slots.items()}

    def regions(self, slot, gray, *, allow_unaligned=False):
        """Get crops from the taught geometry, without making a decision."""
        if self.driver:
            raise RecipeError("The 033 compatibility recipe uses pre-existing structural references")
        template = self._slots[slot]
        frame = frame_for(gray, template.size)
        evidence = {template.capture["id"]: template.crop(frame, template.capture, (0, 0))}
        try:
            offset = template.offsets(frame)
            aligned = {item["id"]: template.crop(frame, item, offset)
                       for item in template.items if item["type"] != "capture"}
        except PoseUnavailable:
            if not allow_unaligned:
                raise
        else:
            evidence.update(aligned)
        return evidence

    def _generic(self, slot, gray):
        from .plugins import PLUGINS

        template = self._slots[slot]
        capture_item = template.capture
        cap_id = capture_item["id"]
        try:
            frame = frame_for(gray, template.size)
        except PoseUnavailable as exc:
            capture = _partial("retake", str(exc))
        else:
            capture = PLUGINS["capture"].evaluate(template.crop(frame, capture_item, (0, 0)),
                                                   capture_item["params"])
            if capture["status"] != "OK":
                capture = {**capture, "status": "retake"}
        if capture["status"] != "OK":
            return capture, {cap_id: capture}, {}
        try:
            offset = template.offsets(frame)
            crops = {item["id"]: template.crop(frame, item, offset)
                     for item in template.items if item["type"] != "capture"}
        except PoseUnavailable as exc:
            capture = _partial("retake", str(exc))
            return capture, {cap_id: capture}, {}
        results = {cap_id: capture}
        for item in template.items:
            name, kind = item["id"], item["type"]
            if kind == "capture":
                continue
            decision = PLUGINS[kind].evaluate(crops[name], item["params"])
            if kind == "direction" and decision["status"] != "OK":
                decision = {**decision, "status": "NG"}
            results[name] = decision
        return capture, results, {}

    def evaluate(self, slot, gray):
        if slot not in self.slots:
            raise RecipeError("Camera slot is not in the selected recipe")
        start = perf_counter_ns()
        if self.driver:
            capture, evidence, trace = self.driver.evaluate(slot, gray)
        else:
            capture, evidence, trace = self._generic(slot, gray)
        items = {}
        for entry in self.slots[slot]["items"]:
            name = entry["id"]
            items[name] = evidence.get(name, _partial("not_inspected", "capture_invalid"))
        critical = [entry["id"] for entry in self.slots[slot]["items"] if entry["critical"]]
        return {"model_id": self.model_id, "part_id": self.part_id, "version": self.version, "slot": slot,
                "capture": capture, "overall": _overall(capture, items, critical), "items": items, "trace": trace,
                "elapsed_ms": (perf_counter_ns() - start) / 1e6}
