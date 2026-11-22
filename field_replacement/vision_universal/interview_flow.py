"""Question order and recipe translation for the field interview."""

from copy import deepcopy
from hashlib import sha256
import re
from unicodedata import normalize

from .recipe import DEFAULT_ACCEPTANCE, RecipeError, identifier

MODELS = ("55", "65", "75", "85", "G7C7")
ATTACHMENTS = {
    "damper": ("댐퍼", "缓冲垫"),
    "label": ("라벨", "标签"),
    "sticker": ("스티커", "贴纸"),
    "screw": ("나사", "螺丝"),
}
EDIT_STEPS = {"attachments": "count", "regions": "attachment-check:1", "samples": "prepare"}


def bilingual(ko, zh):
    return {"ko": ko, "zh": zh}


def model_labels(model):
    return bilingual(f"{model}인치", f"{model}英寸") if model.isdecimal() and model in MODELS else bilingual(model, model)


def _text(value, label, *, length=64):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= length or not value.strip().isprintable():
        raise RecipeError(f"Enter {label} in 1–{length} characters")
    return value.strip()


def component_code(name):
    folded = normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    code = re.sub("[^a-z0-9]+", "-", folded).strip("-")[:48]
    if code:
        return code
    return "component-" + sha256(name.encode()).hexdigest()[:12]


def labels_for_part(answers, index):
    style = answers[f"attachment:{index}"]
    name = answers.get(f"attachment-name:{index}")
    label_ko, label_zh = ATTACHMENTS.get(style, ("", ""))
    if name:
        return bilingual(name, name)
    same = [i for i in range(1, answers.get("count", 0) + 1) if answers.get(f"attachment:{i}") == style]
    if len(same) > 1:
        return bilingual(f"{label_ko} {same.index(index) + 1}", f"{label_zh} {same.index(index) + 1}")
    return bilingual(label_ko, label_zh)


def steps(answers, *, archive=False):
    order = ["model"]
    if answers.get("model") == "other":
        order.append("new-model")
    order += ["part", "split"]
    if answers.get("split"):
        order += ["side:Cam1", "side:Cam2", "sku:A", "sku:B"]
    else:
        order.append("sku:single")
    order += ["flip", "rotate", "count"]
    for i in range(1, answers.get("count", 0) + 1):
        order.append(f"attachment:{i}")
        if answers.get(f"attachment:{i}") == "other":
            order.append(f"attachment-name:{i}")
        order.append(f"attachment-check:{i}")
        if answers.get(f"attachment-check:{i}") == "position":
            order.append(f"attachment-tolerance:{i}")
    order.append("extra")
    if answers.get("extra"):
        order.append("advanced-info")
    if archive and archive_answers(answers):
        order.append("archive-choice")
    return order


def archive_answers(answers):
    return (answers.get("model") == "65" and answers.get("part", "").casefold() == "2 pole stand"
            and answers.get("split") is True and answers.get("side:Cam1") == "A"
            and answers.get("side:Cam2") == "B" and answers.get("flip") is True and answers.get("rotate") is True
            and answers.get("count") == 3 and sorted(str(answers.get(f"attachment:{i}")) for i in (1, 2, 3))
            == ["damper", "damper", "label"] and not answers.get("extra"))


def answer_value(step, value, answers):
    kind = step.partition(":")[0]
    if kind == "model" and value in (*MODELS, "other"):
        return value
    if kind == "new-model":
        return identifier(_text(value, "a model code"), "model code")
    if kind in ("part", "attachment-name"):
        return _text(value, "a name")
    if kind in ("split", "flip", "rotate", "extra") and type(value) is bool:
        return value
    if kind == "side" and value in ("A", "B"):
        if step == "side:Cam2" and value == answers.get("side:Cam1"):
            raise RecipeError("Choose the other camera side")
        return value
    if kind == "sku":
        if value == "":
            return value
        part = identifier(_text(value, "a WJ part number"), "SKU")
        if any(key.startswith("sku:") and key != step and item.casefold() == part.casefold()
               for key, item in answers.items() if isinstance(item, str)):
            raise RecipeError("Choose a different part number for this side")
        return part
    if kind == "count" and type(value) is int and 0 <= value <= 6:
        return value
    if kind == "attachment" and value in (*ATTACHMENTS, "other"):
        return value
    if kind == "attachment-check" and value in ("presence", "position"):
        return value
    if kind == "attachment-tolerance" and value in ("strict", "normal", "wide"):
        return value
    if kind == "advanced-info" and value is True:
        return value
    if kind == "archive-choice" and value in ("archive", "new"):
        return value
    raise RecipeError("Choose an answer shown on the screen")


def build_recipe(answers, *, default_size=(320, 240), model_labels_override=None, part_id=None, version=1):
    model = answers.get("new-model") if answers.get("model") == "other" else answers["model"]
    part = answers["part"]
    split = answers["split"]
    cameras = {"Cam1": answers["side:Cam1"], "Cam2": answers["side:Cam2"]} if split else {"Cam1": "single"}
    directions = [case for answer, case in (("rotate", "upside-down"), ("flip", "back-side")) if answers[answer]]
    enabled = [
        {"id": f"attachment-{i}", "labels": labels_for_part(answers, i), "type": "presence",
         "criteria": (f"Placement inspected using in-band and displaced samples ({answers[f'attachment-tolerance:{i}']})"
                      if answers[f"attachment-check:{i}"] == "position" else "Verify attachment presence"),
         "params": ({"planned_defects": ["defect", "position"], "placement_tolerance": answers[f"attachment-tolerance:{i}"]}
                    if answers[f"attachment-check:{i}"] == "position" else {})}
        for i in range(1, answers["count"] + 1)
    ]
    if directions:
        enabled.append({"id": "direction", "labels": bilingual("방향", "方向"), "type": "direction",
                        "criteria": "Verify the configured physical orientation cases",
                        "params": {"planned_defects": directions}})
    slots = {}
    for camera, side in cameras.items():
        checks = [{"id": "capture", "labels": bilingual("사진 상태", "照片状态"), "type": "capture",
                   "criteria": "Require a visible product", "params": {}, "roi": [0, 0, *default_size]}] + deepcopy(enabled)
        if split:
            checks.append({"id": "shape", "labels": bilingual("좌우 구분", "左右区分"), "type": "shape",
                           "criteria": "Separate this side from its opposite side", "params": {"expected_class": side}})
        for box in checks:
            box.update(anchor="frame", critical=True)
            box.setdefault("roi", [0, 0, 4, 4])
        slots[camera] = {"side": side, "frame_size": list(default_size), "items": checks,
                         "alignment": {"method": "fixed", "anchors": [{"id": "frame", "box": [0, 0, 4, 4]}]}}
    parts = [{"number": answers[f"sku:{side}"], "side": side}
             for side in dict.fromkeys(cameras.values()) if answers.get(f"sku:{side}")]
    return {"schema_version": 1, "model_id": model, "part_id": part_id or component_code(part),
            "version": version, "labels": model_labels_override or model_labels(model),
            "part_labels": bilingual(part, part), "parts": parts, "acceptance": dict(DEFAULT_ACCEPTANCE), "slots": slots}


def answers_from_recipe(recipe):
    model = recipe["model_id"]
    cameras = recipe["slots"]
    checks = next(iter(cameras.values()))["items"]
    split = len(cameras) > 1 and any(item["type"] == "shape" for item in checks)
    if len(cameras) != (2 if split else 1) or set(cameras) != ({"Cam1", "Cam2"} if split else {"Cam1"}):
        raise RecipeError("This recipe uses custom camera slots. Edit it in Advanced.")
    parts = {binding["side"]: binding["number"] for binding in recipe["parts"]}
    if len(parts) != len(recipe["parts"]):
        raise RecipeError("This recipe has several part numbers on a side. Edit it in Advanced.")
    attachment = [item for item in checks if item["type"] == "presence"]
    if len(attachment) > 6:
        raise RecipeError("This recipe has more than six attachments. Edit it in Advanced.")
    direction = next((item for item in checks if item["type"] == "direction"), None)
    angles = direction["params"].get("planned_defects", ("upside-down", "back-side")) if direction else ()
    result = {"model": model if model in MODELS else "other", "part": recipe["part_labels"]["ko"],
              "split": split, "flip": "back-side" in angles, "rotate": "upside-down" in angles,
              "count": len(attachment), "extra": False}
    if model not in MODELS:
        result["new-model"] = model
    for camera, slot in cameras.items():
        side = slot["side"]
        if bool(side in ("A", "B")) != split:
            raise RecipeError("This recipe has custom camera sides. Edit it in Advanced.")
        if split:
            result[f"side:{camera}"] = side
        result[f"sku:{side}" if split else "sku:single"] = parts.get(side, "")
    for i, item in enumerate(attachment, 1):
        actual = item["labels"]["ko"]
        kind = next((key for key, label in ATTACHMENTS.items() if actual == label[0]), "other")
        tolerance = item["params"].get("placement_tolerance")
        result.update({
            f"attachment:{i}": kind,
            f"attachment-check:{i}": "position" if tolerance else "presence",
        })
        if kind == "other":
            result[f"attachment-name:{i}"] = actual
        if tolerance:
            result[f"attachment-tolerance:{i}"] = tolerance
    return result
