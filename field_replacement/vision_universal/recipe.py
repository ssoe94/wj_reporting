"""Domain validation for the universal inspection recipe and station boundary."""

import hashlib
import json
import math
from pathlib import Path
import re


IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", re.ASCII)
SHA256 = re.compile(r"[a-f0-9]{64}", re.ASCII)
TYPES = frozenset({"presence", "shape", "direction", "capture"})
RECIPE_DRIVER = "roi-v1"
BRACKET_DRIVER = "bracket-033"
DEFAULT_ACCEPTANCE = {
    "min_defect_recall": 1.0, "max_good_rejects": 0, "require_invalid_retake": True, "p95_ms": 20,
}


class RecipeError(ValueError):
    pass


def identifier(value, what):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise RecipeError(f"Invalid {what}")
    return value


def labels(value, what):
    if (not isinstance(value, dict) or set(value) != {"ko", "zh"}
            or any(not isinstance(s, str) or not s.strip() or len(s) > 100 for s in value.values())):
        raise RecipeError(f"{what} needs Korean and Chinese labels")


def box(value, what="region"):
    if not isinstance(value, (list, tuple)) or len(value) != 4 or any(type(x) is not int for x in value):
        raise RecipeError(f"Invalid {what}")
    x, y, width, height = value
    if min(width, height) < 2:
        raise RecipeError(f"{what} is too small")
    return x, y, width, height


def inside(rect, size):
    x, y, width, height = rect
    return min(x, y) >= 0 and x + width <= size[0] and y + height <= size[1]


def contains(outer, inner):
    x, y, w, h = outer
    a, b, iw, ih = inner
    return a >= x and b >= y and a + iw <= x + w and b + ih <= y + h


def acceptance(values=None):
    if values is None:
        return dict(DEFAULT_ACCEPTANCE)
    if not isinstance(values, dict) or set(values) - set(DEFAULT_ACCEPTANCE):
        raise RecipeError("Unknown acceptance criteria")
    levels = {**DEFAULT_ACCEPTANCE, **values}
    recall, p95 = levels["min_defect_recall"], levels["p95_ms"]
    rejects, retake = levels["max_good_rejects"], levels["require_invalid_retake"]
    if (type(recall) not in (int, float) or not math.isfinite(recall) or not 0 < recall <= 1
            or type(p95) not in (int, float) or not math.isfinite(p95) or not 0 < p95 <= 10000
            or type(rejects) is not int or rejects < 0 or type(retake) is not bool):
        raise RecipeError("Invalid acceptance criteria")
    return levels


def identify(recipe):
    model = identifier(recipe.get("model_id"), "model code")
    part = identifier(recipe.get("part_id"), "component code")
    version = recipe.get("version")
    if type(version) is not int or not 1 <= version < 10**9:
        raise RecipeError("Invalid recipe version")
    return model, part, version


def _slot(value, ready, driver):
    if not isinstance(value, dict):
        raise RecipeError("Each camera slot needs configuration")
    identifier(value.get("side"), "side")
    size = value.get("frame_size")
    if (not isinstance(size, (list, tuple)) or len(size) != 2
            or any(type(x) is not int or not 16 <= x <= 4096 for x in size)
            or math.prod(size) > 12_000_000):
        raise RecipeError("Invalid working frame size")
    alignment = value.get("alignment")
    if not isinstance(alignment, dict) or alignment.get("method") not in ("fixed", "translation"):
        raise RecipeError("Unknown alignment method")
    if driver == BRACKET_DRIVER and alignment["method"] != "fixed":
        raise RecipeError("033 coordinates are already in the bracket reference frame")
    anchor_list = alignment.get("anchors")
    if not isinstance(anchor_list, list) or not 1 <= len(anchor_list) <= 12:
        raise RecipeError("Set one to twelve alignment anchors")
    anchors = {}
    for record in anchor_list:
        if not isinstance(record, dict):
            raise RecipeError("Invalid anchor")
        key = identifier(record.get("id"), "anchor name")
        rect = box(record.get("box"), "anchor box")
        if key in anchors or not inside(rect, size):
            raise RecipeError("Anchor is duplicated or lies outside the reference")
        if alignment["method"] == "translation":
            search = box(record.get("search"), "anchor search area")
            if not inside(search, size) or not contains(search, rect):
                raise RecipeError("The anchor box must be contained in the search area")
            if ready and not isinstance(record.get("template"), list):
                raise RecipeError("Translation anchor has not been taught")
        anchors[key] = rect
    items = value.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= 32:
        raise RecipeError("Set one to thirty-two inspection items")
    ids = set()
    capture = 0
    for item in items:
        if not isinstance(item, dict):
            raise RecipeError("Invalid inspection item")
        key = identifier(item.get("id"), "item name")
        kind = item.get("type")
        if key in ids or not isinstance(kind, str) or kind not in TYPES:
            raise RecipeError("Duplicate item or unsupported inspection type")
        ids.add(key)
        labels(item.get("labels"), "Inspection item")
        anchor = identifier(item.get("anchor"), "item anchor")
        if anchor not in anchors:
            raise RecipeError("Inspection item references an unknown anchor")
        x, y, w, h = box(item.get("roi"))
        if driver == RECIPE_DRIVER and min(w, h) < 4:
            raise RecipeError("An inspection area must be at least 4 × 4 pixels")
        ax, ay, _, _ = anchors[anchor]
        if not inside((x + ax, y + ay, w, h), size):
            raise RecipeError("Inspection region lies outside the reference")
        if type(item.get("critical")) is not bool:
            raise RecipeError("Item importance is required")
        criteria = item.get("criteria")
        if not isinstance(criteria, str) or not criteria.strip() or len(criteria) > 1000:
            raise RecipeError("An inspection criterion is required")
        params = item.get("params")
        if not isinstance(params, dict) or (ready and not params):
            raise RecipeError("Inspection parameters have not been taught")
        if "planned_defects" in params:
            planned = params["planned_defects"]
            if kind == "direction":
                if (not isinstance(planned, list) or not 1 <= len(planned) <= 2
                        or any(name not in ("upside-down", "back-side") for name in planned)
                        or len(set(planned)) != len(planned)):
                    raise RecipeError("Choose valid physical orientation cases")
            elif (kind != "presence" or planned != ["defect", "position"]
                  or params.get("placement_tolerance") not in ("strict", "normal", "wide")):
                raise RecipeError("Choose valid attachment placement cases")
        if kind == "capture":
            capture += 1
            if not item["critical"]:
                raise RecipeError("The capture check must be critical")
    if capture != 1:
        raise RecipeError("A camera slot requires exactly one capture check")


def validate_recipe(recipe, *, ready=True):
    if not isinstance(recipe, dict) or type(recipe.get("schema_version")) is not int or recipe["schema_version"] != 1:
        raise RecipeError("Expected recipe schema version 1")
    identify(recipe)
    labels(recipe.get("labels"), "Model")
    labels(recipe.get("part_labels"), "Component")
    driver = recipe.get("driver", RECIPE_DRIVER)
    if driver not in (RECIPE_DRIVER, BRACKET_DRIVER):
        raise RecipeError("Unsupported inspection driver")
    parts = recipe.get("parts")
    if not isinstance(parts, list) or len(parts) > 128:
        raise RecipeError("Invalid SKU bindings")
    slots = recipe.get("slots")
    if not isinstance(slots, dict) or not 1 <= len(slots) <= 12:
        raise RecipeError("A recipe needs at least one camera slot")
    for key, slot in slots.items():
        identifier(key, "slot name")
        _slot(slot, ready, driver)
    numbers = set()
    sides = {slot["side"] for slot in slots.values()}
    for part in parts:
        if not isinstance(part, dict):
            raise RecipeError("Invalid SKU binding")
        number = identifier(part.get("number"), "SKU")
        side = identifier(part.get("side"), "SKU side")
        if number.casefold() in numbers or side not in sides:
            raise RecipeError("SKU is duplicated or has no camera side")
        numbers.add(number.casefold())
    acceptance(recipe.get("acceptance"))
    return recipe


def canonical(value):
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise RecipeError("Recipe data must be valid JSON") from exc


def digest(recipe):
    return hashlib.sha256(canonical(recipe).encode("utf-8")).hexdigest()


def display_name(recipe, language="ko"):
    return f"{recipe['labels'][language]} {recipe['part_labels'][language]}"


def contained_file(root, name):
    if not isinstance(name, str) or not name or "\\" in name:
        raise RecipeError("Invalid local asset path")
    relative = Path(name)
    if relative.is_absolute() or ".." in relative.parts:
        raise RecipeError("Asset path must be local to the recipe")
    root = Path(root).resolve(strict=True)
    file = (root / relative).resolve(strict=True)
    if not file.is_relative_to(root) or not file.is_file():
        raise RecipeError("Asset is outside the recipe or missing")
    return file


def validate_station(station):
    """I/O identity stays at the station, never in a recipe."""
    if not isinstance(station, dict):
        raise RecipeError("Invalid station configuration")
    identifier(station.get("station_id"), "station code")
    slots = station.get("slots")
    if not isinstance(slots, dict) or not slots:
        raise RecipeError("A station requires camera slots")
    serials = set()
    for slot, binding in slots.items():
        identifier(slot, "station slot")
        identifier(binding.get("side"), "station side")
        serial = identifier(binding.get("camera_serial"), "camera serial")
        if serial in serials:
            raise RecipeError("A camera serial may appear at only one slot")
        serials.add(serial)
        for key in ("trigger_input", "ng_output"):
            identifier(binding.get(key), key)
        pulse = binding.get("ng_pulse_ms")
        if type(pulse) is not int or not 1 <= pulse <= 10000:
            raise RecipeError("Invalid NG pulse duration")
    return station
