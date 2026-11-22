"""Translate the checks of an approved recipe into a new interview draft."""

from collections import defaultdict

from .interview_flow import answers_from_recipe, build_recipe
from .recipe import BRACKET_DRIVER, RecipeError


def _items(slot):
    by_type = defaultdict(list)
    for item in slot["items"]:
        by_type[item["type"]].append(item)
    return by_type


def matching_items(source, target):
    """Match by type and declared order within each camera, not by storage ID."""
    if source["slots"].keys() != target["slots"].keys():
        raise RecipeError("This recipe uses custom camera slots. Edit it in Advanced.")
    matches = {}
    for name, source_slot in source["slots"].items():
        target_slot = target["slots"][name]
        old, new = _items(source_slot), _items(target_slot)
        if (source_slot["side"] != target_slot["side"] or old.keys() != new.keys()
                or any(len(items) != len(new[kind]) for kind, items in old.items())):
            raise RecipeError("This recipe uses a custom inspection list. Edit it in Advanced.")
        matches[name] = {item["id"]: original for kind, rows in new.items()
                         for item, original in zip(rows, old[kind])}
    return matches


def _placement_case(recipe, item):
    # The archived bracket driver checks appearance and physical placement.
    # Model that as the guided position case, then learn criteria from new photos.
    if recipe.get("driver") == BRACKET_DRIVER and item["params"].get("legacy_role") in ("damper_1", "damper_2", "label"):
        return "normal"
    return item["params"].get("placement_tolerance")


def template_answers(recipe):
    answers = answers_from_recipe(recipe)
    first = next(iter(recipe["slots"].values()))
    for i, item in enumerate(_items(first)["presence"], 1):
        if tolerance := _placement_case(recipe, item):
            answers[f"attachment-check:{i}"] = "position"
            answers[f"attachment-tolerance:{i}"] = tolerance
    draft = build_recipe(answers)
    matches = matching_items(recipe, draft)
    for slot, items in matches.items():
        for item in draft["slots"][slot]["items"]:
            source = items[item["id"]]
            actual = source["params"]
            expected = item["params"]
            if item["type"] == "presence" and _placement_case(recipe, source) != expected.get("placement_tolerance"):
                raise RecipeError("This recipe uses different placement criteria by camera. Edit it in Advanced.")
            if (item["type"] == "direction" and "planned_defects" in actual
                    and set(actual["planned_defects"]) != set(expected["planned_defects"])):
                raise RecipeError("This recipe uses different orientation cases by camera. Edit it in Advanced.")
    # Model and SKU must be chosen for the new part. The component name is an editable suggestion.
    return {key: value for key, value in answers.items()
            if key not in ("model", "new-model") and not key.startswith("sku:")}


def keep_item_labels(source, target):
    matches = matching_items(source, target)
    for name, items in matches.items():
        for item in target["slots"][name]["items"]:
            item["labels"] = dict(items[item["id"]]["labels"])
