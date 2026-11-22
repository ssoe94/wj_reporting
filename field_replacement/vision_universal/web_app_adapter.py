"""Translate the loopback workbench requests into the local vision workflow."""

from collections import defaultdict
from dataclasses import replace
import json
from pathlib import Path
import sqlite3

from field_agent.production_context import normalize_part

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
                                        if field in ("expected_class", "defect_classes", "defects",
                                                     "planned_defects", "placement_tolerance")}}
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
    def __init__(self, workspace, comparison_root=None, *, field_mode=False, station_context=None, picpath=None,
                 interview_replay_workspace=None):
        from .interview import Interview
        from .onboarding import Registry

        self.field_mode = field_mode
        self.store = Registry(workspace, field_mode=field_mode)
        self.comparisons = _comparison_catalog(comparison_root)
        self.station_context = station_context
        self.picpath = picpath
        self.interview = Interview(self.store, comparison_root=comparison_root,
                                   replay_workspace=interview_replay_workspace, barcode=self._barcode_catalog)

    def _barcode_catalog(self):
        source = getattr(self.station_context, "source", None)
        if source is None or not hasattr(source, "_rules"):
            return []
        try:
            return source._rules().part_rules
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
            return []

    def current_station(self):
        return self.station_context.state() if self.station_context is not None else {"status": "unselected"}

    def picpath_images(self):
        return {"images": self.picpath.list_images() if self.picpath is not None else []}

    def _image_input(self, values):
        sample = values.get("picpath_id")
        if sample:
            if (not isinstance(sample, str) or not sample.isprintable() or len(sample) > 256
                    or self.picpath is None or values.get("image_b64")):
                raise RecipeError("Choose one original image")
            content = self.picpath.read_image(sample, slot=values.get("slot"))
        else:
            content = uploaded_image(values)
        _image_type(content)
        return content

    def _inspect(self, identity, values):
        pair = _key(values)
        slot = identifier(values["slot"], "camera slot")
        version = _version(values["version"])
        part_number = values.get("part_number", "")
        options = {}
        if self.field_mode:
            station = self.current_station()
            if not station.get("manual_selection"):
                selected = (station.get("model_id"), station.get("part_id"))
                part_number = station.get("barcode_part") or station.get("slot_parts", {}).get(slot)
                if station.get("inspection_status") == "unregistered":
                    raise RecipeError("No registered inspection for the current model")
                if not all(selected) or not part_number:
                    raise RecipeError("No active recipe for the current barcode")
                if pair != selected or (station.get("recipe_version") and version != station["recipe_version"]):
                    raise RecipeError("Barcode selection changed. Refresh the current recipe")
                if station.get("selected_wj_model"):
                    options["wj_model"] = station["selected_wj_model"]
        if part_number:
            if not options:
                identifier(part_number, "part number")
            elif normalize_part(part_number) != part_number:
                raise RecipeError("Invalid part number")
        content = self._image_input(values)
        decision = self.store.inspect(pair, slot, content, part_number, identity,
                                      expected_version=version, verify_shape=self.field_mode, **options)
        if hasattr(self.station_context, "record_preview"):
            try:
                self.station_context.record_preview(decision, part_number)
            except (OSError, ValueError, sqlite3.Error):
                pass
        return decision

    def state(self, identity, query):
        field_operator = self.field_mode and query.get("view") == "operator"
        engineering = identity.role != "operator" and not field_operator
        catalog = self.store.list_catalog(applied=not engineering)
        by_key = {(row["model_id"], row["part_id"]): row for row in catalog}
        selected = _selection()
        revision = None
        versions = []
        station = self.current_station() if field_operator else None
        barcode_selection = field_operator and not station.get("manual_selection")
        if barcode_selection:
            candidate = (station.get("model_id"), station.get("part_id"))
            pair = candidate if candidate in by_key else None
        elif query.get("model_id"):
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
            if query.get("version") and not barcode_selection:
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
        if self.field_mode:
            state["picpath"] = self.picpath is not None
            if field_operator:
                state["station_context"] = station
        return state

    def sample_image(self, identity, query):
        key = (*_key(query), _version(query["version"]))
        sample = identifier(query["sample_id"], "sample ID")
        content = self.store.sample_image(key, sample, identity)
        return content, IMAGE_TYPES[_image_type(content)]

    def action(self, identity, values):
        action = values["action"]
        if action.startswith("interview_"):
            return self.interview.action(identity, values,
                                         lambda slot: self._image_input({**values, "slot": slot}),
                                         picpath=self.picpath is not None)
        if action == "register":
            recipe = values["recipe"]
            model, _, _ = identify(recipe)
            if any(row["model_id"] == model and row["labels"] != recipe.get("labels") for row in self.comparisons):
                raise RecipeError("Use the existing display names for this model")
            return {"selected": _selection(*self.store.register(recipe, identity))}
        if action == "feedback":
            self.store.feedback(values["record_id"], values.get("reason", ""), identity)
            return {}
        if action == "acknowledge_wj":
            alert = values.get("alert_id")
            if not self.field_mode or self.station_context is None or not isinstance(alert, str) or not 1 <= len(alert) <= 128:
                raise RecipeError("No WJ alert to acknowledge")
            return self.station_context.acknowledge(alert, identity.pc_name or identity.actor)
        if action == "confirm_plan_binding":
            if not self.field_mode or not hasattr(self.station_context, "confirm_binding"):
                raise RecipeError("No WJ plan part to confirm")
            identity = replace(identity, confirmed_name=values.get("confirmed_name", ""))
            return self.station_context.confirm_binding(values, identity)
        if action == "inspect":
            return self._inspect(identity, values)
        pair = _key(values)
        version = _version(values["target_version"] if action in {"apply", "rollback"} else values["version"])
        key = (*pair, version)
        reason = values.get("reason", "")
        if action == "clone":
            return {"selected": _selection(*self.store.clone(key, reason, identity))}
        if action == "add_sample":
            self.store.add_sample(key, values, self._image_input(values), identity)
        elif action == "save_regions":
            self.store.save_regions(key, values["recipe"], identity, references=values.get("references"))
        elif action in {"approve", "apply", "rollback"}:
            operation = {"approve": self.store.approve, "apply": self.store.apply, "rollback": self.store.rollback}
            if self.field_mode and identity.role == "field":
                identity = replace(identity, confirmed_name=values.get("confirmed_name", ""))
            operation[action](key, reason, identity)
            return {"selected": _selection(*key)}
        else:
            operation = {"plan": self.store.generate_plan, "teach": self.store.teach, "validate": self.store.validate}
            operation[action](key, identity)
        return {}
