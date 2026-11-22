"""Translate the loopback workbench requests into the local vision workflow."""

from collections import defaultdict
import json
from pathlib import Path

from .recipe import RecipeError, contained_file, identify, identifier, validate_recipe
from .web import uploaded_image


def _comparison_catalog(root):
    if root is None:
        return []
    root = Path(root).resolve(strict=True)
    catalog = []
    for candidate in sorted(root.glob("*/*/v*/recipe.json")):
        file = contained_file(root, candidate.relative_to(root).as_posix())
        recipe = validate_recipe(json.loads(file.read_text(encoding="utf-8")))
        model, part, version = identify(recipe)
        if file.relative_to(root).parts != (model, part, f"v{version}", "recipe.json"):
            raise RecipeError("Comparison recipe folder does not match its identity")
        catalog.append({
            "model_id": model, "part_id": part, "version": version,
            "labels": recipe["labels"], "part_labels": recipe["part_labels"],
            "slots": [f"{name} · {slot['side']}" for name, slot in recipe["slots"].items()],
        })
    return catalog


def _recipe_view(recipe, engineering):
    overview = {key: recipe[key] for key in ("model_id", "part_id", "version", "labels", "part_labels")}
    if not engineering:
        return overview | {
            "slots": {
                key: {"side": slot["side"], "items": [
                    {field: item[field] for field in ("id", "labels", "type")} for item in slot["items"]
                ]} for key, slot in recipe["slots"].items()
            }
        }
    return {
        **recipe, "slots": {
            key: {
                **slot,
                "alignment": {**slot["alignment"], "anchors": [
                    {field: value for field, value in anchor.items() if field != "template"}
                    for anchor in slot["alignment"]["anchors"]
                ]},
                "items": [
                    {**item, "params": {field: value for field, value in item["params"].items()
                                        if field in ("expected_class", "defect_classes", "defects")}}
                    for item in slot["items"]
                ],
            } for key, slot in recipe["slots"].items()
        }
    }


IMAGE_TYPES = {".bmp": "image/bmp", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}


def _image_type(content):
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if content.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if content.startswith(b"BM"):
        return ".bmp"
    raise RecipeError("Choose a BMP, PNG or JPEG image")


def _selection(model="", part="", version=""):
    return {"model_id": model, "part_id": part, "version": version}


def _version(value):
    if type(value) is int:
        version = value
    elif isinstance(value, str) and value.isascii() and value.isdigit() and len(value) < 10:
        version = int(value)
    else:
        raise RecipeError("Invalid recipe version")
    if not 1 <= version < 10**9:
        raise RecipeError("Invalid recipe version")
    return version


def _key(values):
    return (identifier(values["model_id"], "model code"),
            identifier(values["part_id"], "component code"))



CALIBRATION_SPLITS = {"teach", "calibration", "training"}


def _plan_view(plan, samples):
    groups = defaultdict(set)
    for row in samples:
        case_key = (row["slot"], row["case_id"], row["split"] in CALIBRATION_SPLITS)
        groups[case_key].add(row["physical_id"].casefold())
    rows = plan.get("cases", []) if isinstance(plan, dict) else plan or []
    return [{**row, **{
        field: row.get(field, len(groups[(row["slot"], row["id"], calibration)]))
        for field, calibration in (("collected_calibration", True), ("collected_evaluation", False))
    }} for row in rows]


def _sample_metadata(row):
    values = {key: row[key] for key in ("slot", "sample_id", "id", "physical_id", "specimen_id",
                                        "split", "lot", "shift") if key in row}
    if row.get("split") in CALIBRATION_SPLITS:
        values.update({key: row[key] for key in ("case_id", "case", "kind", "labels") if key in row})
    return values


class Workbench:
    def __init__(self, workspace, comparison_root=None):
        from .onboarding import Registry

        self.store = Registry(workspace)
        self.comparisons = _comparison_catalog(comparison_root)

    def state(self, identity, query):
        engineering = identity.role != "operator"
        catalog = self.store.list_catalog(applied=not engineering)
        by_key = {(row["model_id"], row["part_id"]): row for row in catalog}
        selected = _selection()
        revision = None
        versions = []
        if query.get("model_id"):
            pair = _key(query)
            if pair not in by_key:
                raise RecipeError("Choose a listed model and component")
        else:
            pair = next(iter(by_key), None) if not engineering else None
        if pair:
            versions = self.store.list_versions(*pair)
            if not engineering:
                versions = [row for row in versions if row["active"]]
            permitted = {row["version"] for row in versions}
            if query.get("version"):
                version = _version(query["version"])
                if version not in permitted:
                    raise PermissionError("This recipe version is unavailable")
            else:
                version = max(permitted, default=None)
            if version is not None:
                selected = _selection(*pair, version)
                source = self.store.get_revision(*pair, version)
                revision = {"recipe": _recipe_view(source["recipe"], engineering), "status": source["status"]}
                if engineering:
                    proposal = source.get("proposal")
                    if isinstance(proposal, dict) and isinstance(proposal.get("items"), list):
                        proposal = {**proposal, "items": [{**row, "params": {
                            key: value for key, value in row.get("params", {}).items()
                            if key in ("min_score", "min_margin")
                        }} for row in proposal["items"]]}
                    samples = source.get("samples") or []
                    revision.update(
                        plan=_plan_view(source.get("plan"), samples),
                        samples=[_sample_metadata(row) for row in samples],
                        proposal=proposal,
                        report=source.get("report"),
                        regions_defined=source.get("regions_defined", False),
                        references=source.get("references", {}),
                        history=self.store.history(*pair),
                    )
        state = {"catalog": catalog, "versions": versions, "selected": selected, "revision": revision}
        if engineering:
            state["comparisons"] = self.comparisons
        return state

    def sample_image(self, identity, query):
        key = (*_key(query), _version(query["version"]))
        sample = identifier(query["sample_id"], "sample ID")
        content = self.store.sample_image(key, sample, identity)
        return content, IMAGE_TYPES[_image_type(content)]

    def action(self, identity, values):
        action = values["action"]
        if action == "register":
            recipe = values["recipe"]
            model, _, _ = identify(recipe)
            if any(row["model_id"] == model and row["labels"] != recipe.get("labels") for row in self.comparisons):
                raise RecipeError("Use the existing display names for this model")
            return {"selected": _selection(*self.store.register(recipe, identity))}
        if action == "feedback":
            self.store.feedback(values["record_id"], values.get("reason", ""), identity)
            return {}
        pair = _key(values)
        if action == "inspect":
            slot = identifier(values["slot"], "camera slot")
            content = uploaded_image(values)
            _image_type(content)
            part_number = values.get("part_number", "")
            if part_number:
                identifier(part_number, "part number")
            return self.store.inspect(pair, slot, content, part_number, identity,
                                      expected_version=_version(values["version"]))
        version = _version(values["target_version"] if action in {"apply", "rollback"} else values["version"])
        key = (*pair, version)
        reason = values.get("reason", "")
        if action == "clone":
            return {"selected": _selection(*self.store.clone(key, reason, identity))}
        if action == "add_sample":
            content = uploaded_image(values)
            _image_type(content)
            self.store.add_sample(key, values, content, identity)
        elif action == "save_regions":
            self.store.save_regions(key, values["recipe"], identity, references=values.get("references"))
        elif action in {"approve", "apply", "rollback"}:
            operation = {"approve": self.store.approve, "apply": self.store.apply, "rollback": self.store.rollback}
            operation[action](key, reason, identity)
            return {"selected": _selection(*key)}
        else:
            operation = {"plan": self.store.generate_plan, "teach": self.store.teach, "validate": self.store.validate}
            operation[action](key, identity)
        return {}
