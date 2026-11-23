"""Durable, case-led vision registration at the localhost workbench."""

from copy import deepcopy
from dataclasses import replace
from datetime import date
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
from shutil import copyfile
from threading import RLock
from uuid import uuid4

from .engine import Engine
from .interview_flow import (EDIT_STEPS, answer_value, answers_from_recipe, archive_answers,
                             build_recipe, model_labels, steps)
from .interview_location import propose_box
from .model_aliases import aliases, initialize as initialize_aliases, model_key, save_alias
from .onboarding import _now, _revision, checked_image, plan_cases
from .recipe import BRACKET_DRIVER, RecipeError, box, canonical, contained_file, digest, identifier, inside
from .recipe import validate_recipe
from .similar_geometry import absolute_regions, scale_regions
from .similar_recipe import keep_item_labels, matching_items, template_answers

ARCHIVE_KEY = ("65", "2-pole-stand", 1)
ARCHIVE_DIGEST = "ef028687bb2af683f8bf089eed2396910781b813d3a0dd843e773d2cd3aa4b96"
CREATE = """
CREATE TABLE IF NOT EXISTS guided_interview (
    id TEXT PRIMARY KEY, revision INTEGER NOT NULL, state TEXT NOT NULL, updated TEXT NOT NULL
)
"""


def cached_wj_parts():
    """Read a bounded snapshot from the station shell; its connection stays separate."""
    cache = os.environ.get("WJ_STATION_CONFIG_CACHE")
    if not cache:
        return []
    try:
        with Path(cache).open("rb") as source:
            data = source.read(512 * 1024 + 1)
        if len(data) > 512 * 1024:
            return []
        payload = json.loads(data)
    except (OSError, TypeError, ValueError):
        return []
    if not isinstance(payload, dict):
        return []
    catalog = payload.get("catalog")
    rows = catalog.get("parts", []) if isinstance(catalog, dict) else []
    if not rows:
        current = payload.get("wj_plan")
        if isinstance(current, dict) and isinstance(current.get("parts"), list):
            meta = {key: current.get(key) for key in ("model_name", "part_spec", "product_family_code", "product_family_name")}
            details = {row.get("part_no"): row for row in current.get("part_details") or []
                       if isinstance(row, dict) and isinstance(row.get("part_no"), str)}
            rows = [details.get(part, dict(meta, part_no=part)) if isinstance(part, str) else part
                    for part in current["parts"]]
    rows = rows if isinstance(rows, list) else []
    current_rows = [row for row in rows if isinstance(row, dict)]
    names = {model_key(row["model_name"]) for row in current_rows
             if isinstance(row.get("model_name"), str) and row["model_name"]}
    history = payload.get("registration_history")
    if len(names) != 1 or not isinstance(history, list):
        return rows
    current_codes = {row["part_no"].casefold() for row in current_rows if isinstance(row.get("part_no"), str)}
    earlier = [row for row in history[:60] if isinstance(row, dict)
               and isinstance(row.get("part_no"), str) and row["part_no"].casefold() not in current_codes
               and isinstance(row.get("model_name"), str) and model_key(row["model_name"]) in names]
    return [*rows, *earlier]


def _valid_catalog(rows):
    out = {}
    for row in (rows or ())[:1000]:
        if isinstance(row, str):
            row = {"part_no": row}
        if not isinstance(row, dict):
            continue
        try:
            code = identifier(row.get("part_no"), "SKU")
        except RecipeError:
            continue
        item = {"part_no": code, **{
            key: row[key][:150].strip() if isinstance(row.get(key), str) and row[key].isprintable() else ""
            for key in ("model_name", "part_spec", "product_family_code", "product_family_name")
        }}
        if "observed_on" in row:
            try:
                item["observed_on"] = date.fromisoformat(row["observed_on"]).isoformat()
            except (ValueError, TypeError):
                continue
        out.setdefault(code.casefold(), item)
    return sorted(out.values(), key=lambda row: ("observed_on" in row, row["model_name"], row["part_no"]))


def _model_hint(plan, mapping):
    name = plan.get("model_name")
    return mapping.get(model_key(name)) if isinstance(name, str) else None


def _with_model_hint(plan, mapping):
    model = _model_hint(plan, mapping)
    barcode = plan.get("barcode_model")
    return {**plan, "model_hint": model,
            "mismatch": bool(barcode and model and barcode.casefold() != model.casefold())}


def _descriptor(draft, stage, **details):
    return {"interview_id": draft["id"], "revision": draft["revision"], "answers": draft["answers"],
            "selected": draft.get("key"), "state": stage, **details}


class Interview:
    def __init__(self, store, *, comparison_root=None, replay_workspace=None, parts=cached_wj_parts, barcode=None):
        self.store = store
        self.workspace = store.database.parent
        self.comparison_root = Path(comparison_root) if comparison_root is not None else None
        self.replay_workspace = Path(replay_workspace) if replay_workspace is not None else None
        self.parts = parts
        self.barcode = barcode
        self.guard = RLock()
        with store.transaction(write=True) as db:
            db.execute(CREATE)
            initialize_aliases(db)

    def _alias_mapping(self):
        with self.store.transaction() as db:
            return {model_key(row["wj_model"]): row["model_code"] for row in aliases(db)}

    def _catalog(self):
        rows = _valid_catalog(self.parts())
        mapping = self._alias_mapping()
        expected = {}
        if self.barcode is not None:
            for row in self.barcode():
                if row.get("enabled", True) and isinstance(row.get("part_no"), str):
                    expected[row["part_no"].casefold()] = str(row.get("size", ""))
        rows = [_with_model_hint({**row, "barcode_model": expected.get(row["part_no"].casefold())}, mapping)
                for row in rows]
        known = [{"part_no": code.upper(), "model_name": model} for code, model in sorted(expected.items())][:1000]
        return rows, known

    def _archive_path(self):
        if self.comparison_root is not None:
            try:
                return contained_file(self.comparison_root, "65/2-pole-stand/v1/recipe.json")
            except (OSError, ValueError):
                pass
        return None

    def _template_recipe(self, db, selection):
        kind, model, part, version = selection
        if kind == "archive":
            path = self._archive_path()
            if path is None or (model, part, version) != ARCHIVE_KEY:
                raise RecipeError("This comparison archive is unavailable")
            recipe = json.loads(path.read_bytes())
            if digest(recipe) != ARCHIVE_DIGEST or recipe.get("driver") != BRACKET_DRIVER:
                raise RecipeError("The archived recipe no longer matches the approved comparison hash")
            return recipe, None, path.parent
        revision = self.store._load(db, (model, part, version))
        recipe = revision["recipe"]
        if (revision.get("approval") or {}).get("recipe_sha256") != digest(recipe):
            raise RecipeError("Choose an intact approved recipe")
        return recipe, revision, None

    def _templates(self):
        selections = [
            ["active", row["model_id"], row["part_id"], row["active_version"]]
            for row in self.store.list_catalog(applied=True)[:60]
        ]
        if self._archive_path() is not None and not any(tuple(row[1:]) == ARCHIVE_KEY for row in selections):
            selections.append(["archive", *ARCHIVE_KEY])
        choices = []
        with self.store.transaction() as db:
            for selection in selections:
                try:
                    recipe, _, _ = self._template_recipe(db, selection)
                    template_answers(recipe)
                except (OSError, ValueError):
                    continue
                choices.append({"key": selection, "model": recipe["labels"], "part": recipe["part_labels"],
                                "version": recipe["version"]})
        return choices

    @staticmethod
    def _inherit_template(draft):
        if draft.get("template"):
            draft["answers"].update(draft["template"]["layout"])

    def _start_similar(self, selection, *, picpath):
        choice = next((row for row in self._templates() if row["key"] == selection), None)
        if choice is None:
            raise RecipeError("Choose an approved reference from the list")
        selection = choice["key"]
        with self.store.transaction() as db:
            recipe, _, _ = self._template_recipe(db, selection)
        first_slot = next(iter(recipe["slots"].values()))
        template = {"key": selection, "sha256": digest(recipe), "layout": template_answers(recipe),
                    "model": recipe["labels"], "part": recipe["part_labels"],
                    "attachments": [item["labels"] for item in first_slot["items"] if item["type"] == "presence"]}
        return self._start(picpath=picpath, template=template)

    def _list(self):
        with self.store.transaction() as db:
            rows = db.execute("SELECT state FROM guided_interview ORDER BY updated DESC,id DESC LIMIT 30").fetchall()
        drafts = [json.loads(row[0]) for row in rows]
        return {"drafts": [{"id": draft["id"], "key": draft.get("key"),
                            "title": draft["answers"].get("part") or "", "updated": draft["updated"],
                            "complete": bool(draft.get("archive") or draft.get("applied"))} for draft in drafts],
                "catalog_available": bool(self._catalog()[0])}

    def _load(self, id_):
        id_ = identifier(id_, "interview session")
        with self.store.transaction() as db:
            row = db.execute("SELECT state FROM guided_interview WHERE id=?", (id_,)).fetchone()
        if row is None:
            raise RecipeError("This saved interview is unavailable")
        draft = json.loads(row[0])
        if "model_confirmed" not in draft:
            answers = draft["answers"]
            # Earlier drafts prefilled the model from WJ. Reaching a later
            # question or answering a later inspection question proves an
            # explicit model choice, even if the operator later went back.
            draft["model_confirmed"] = "model" in answers and (
                not draft.get("plan") or bool(draft.get("key") or draft.get("source"))
                or draft["cursor"] > int(draft["use_plan"])
                or bool(answers.keys() & {"split", "flip", "rotate", "count", "extra"})
            )
        return draft

    @staticmethod
    def _put(db, draft):
        draft["revision"] += 1
        draft["updated"] = _now()
        db.execute("INSERT OR REPLACE INTO guided_interview VALUES(?, ?, ?, ?)",
                   (draft["id"], draft["revision"], canonical(draft), draft["updated"]))

    def _save(self, draft):
        with self.store.transaction(write=True) as db:
            self._put(db, draft)

    def _questions(self, draft):
        answers = draft["answers"]
        if draft.get("template"):
            questions = ["model", *(["new-model"] if answers.get("model") == "other" else []), "part"]
            questions += ["sku:A", "sku:B"] if answers["split"] else ["sku:single"]
            questions.append("similar-check")
        else:
            questions = steps(answers, archive=self._archive_path() is not None and not draft.get("source"))
        if draft["use_plan"]:
            questions = ["catalog", *questions]
        return questions

    @staticmethod
    def _parts_receipt(draft, rev):
        return {
            "count": len(rev["samples"]),
            "regions": len(draft["positions"]),
            "proposal": rev["proposal"] is not None,
            "report": rev["report"] is not None,
        }

    @staticmethod
    def _ordered_plan(rev):
        slots = list(rev["recipe"]["slots"])
        return sorted(rev["plan"], key=lambda row: (slots.index(row["slot"]),
                      0 if row["id"] == "good" else 2 if row["id"] == "invalid" else 1))

    @staticmethod
    def _case_count(rev, row):
        good, hidden = set(), set()
        for sample in rev["samples"]:
            if sample["slot"] == row["slot"] and sample["case_id"] == row["id"]:
                (good if sample["split"] == "calibration" else hidden).add(sample["physical_id"])
        return len(good), len(hidden)

    @staticmethod
    def _position_tasks(rev):
        return [(slot, item["id"]) for slot, data in rev["recipe"]["slots"].items()
                for item in data["items"] if item["type"] != "capture"]

    def view(self, draft):
        answers = draft["answers"]
        if draft.get("archive"):
            return _descriptor(draft, "historic", archive=draft["archive"])
        key = draft.get("key")
        if not key:
            order = self._questions(draft)
            if draft["cursor"] >= len(order):
                return _descriptor(draft, "prepare", total=len(order), plan=draft.get("plan"))
            step = order[draft["cursor"]]
            result = _descriptor(draft, "question", step=step, index=draft["cursor"] + 1, total=len(order),
                                 plan=draft.get("plan"), current=answers.get(step))
            if step == "model":
                if result["plan"]:
                    result["plan"] = _with_model_hint(result["plan"], self._alias_mapping())
                if not draft.get("model_confirmed"):
                    result["current"] = None
                    result["answers"] = {key: value for key, value in answers.items()
                                         if key not in {"model", "new-model"}}
            if step == "catalog":
                result["wj"], _ = self._catalog()
            if step.startswith("sku:"):
                _, result["barcode"] = self._catalog()
                result["wants_part"] = (draft.get("plan") or {}).get("part_no")
            if step == "similar-check":
                result["template"] = {name: draft["template"].get(name) for name in ("key", "model", "part", "attachments")}
            return result

        rev = self.store.get_revision(*key)
        receipt = self._parts_receipt(draft, rev)
        if draft.get("applied"):
            versions = self.store.list_versions(*key[:2])
            last = next((row["version"] for row in versions if row["active"]), key[2])
            candidates = [row["version"] for row in versions if row["version"] < last and row["status"] == "approved"]
            return _descriptor(draft, "done", receipt=receipt, active=last, rollback=candidates)
        if draft.get("review") is not None:
            questions = self._questions(draft)
            step = questions[draft["review"]]
            return _descriptor(draft, "review", receipt=receipt, step=step, current=answers[step],
                               index=draft["review"] + 1, total=len(questions))

        ordered = self._ordered_plan(rev)
        counts = [(row, self._case_count(rev, row)) for row in ordered]
        outstanding = [(row, count) for row, count in counts if count[0] < row["min_teach"] or count[1] < row["min_blind"]]
        if outstanding:
            row, count = outstanding[0]
            total = sum(c["min_teach"] + c["min_blind"] for c in ordered)
            received = sum(min(good, c["min_teach"]) + min(hidden, c["min_blind"])
                           for c, (good, hidden) in counts)
            return _descriptor(draft, "take", receipt=receipt, case=row, current=sum(count),
                               required=row["min_teach"] + row["min_blind"], received=received, total_samples=total,
                               picpath=bool(draft.get("picpath")),
                               parts_seen=list(dict.fromkeys(
                                   sample["physical_id"] for sample in rev["samples"] if sample["slot"] == row["slot"]
                               ))[-25:])

        positions = self._position_tasks(rev)
        next_position = next(((slot, item) for slot, item in positions if f"{slot}/{item}" not in draft["positions"]), None)
        if next_position:
            slot, item = next_position
            sample = self._good_reference(rev, slot)
            definition = next(kind for kind in rev["recipe"]["slots"][slot]["items"] if kind["id"] == item)
            return _descriptor(draft, "locate", receipt=receipt, slot=slot, item=item, labels=definition["labels"],
                               item_type=definition["type"], size=rev["recipe"]["slots"][slot]["frame_size"],
                               reference=sample["sample_id"], box=draft["suggestions"].get(f"{slot}/{item}"),
                               suggested=f"{slot}/{item}" in draft["suggestions"], points=len(positions),
                               similar=bool(draft.get("template")), scale=draft.get("template_scales", {}).get(slot))
        if not rev["proposal"] or not rev["proposal"]["separated"]:
            failures = [] if not rev["proposal"] else [item for item in rev["proposal"]["items"] if not item["separated"]]
            return _descriptor(draft, "teach", receipt=receipt,
                               failures=[self._failure_card(rev, item) for item in failures])
        if not rev["report"] or not rev["report"]["passed"]:
            report = rev["report"]
            failures = [] if not report else [
                {key: row.get(key) for key in ("slot", "case_id", "expected", "overall", "item", "items")}
                for row in report["results"] if row["overall"] != row["expected"]
                or (row["item"] is not None and not row["defect_detected"])
            ]
            return _descriptor(draft, "verify", receipt=receipt, failed=bool(report),
                               failures=failures[:20], metrics=report["metrics"] if report else {})
        return _descriptor(draft, "activate", receipt=receipt, metrics=rev["report"]["metrics"])

    @staticmethod
    def _failure_card(rev, record):
        slot, item = record["slot"], record["item_id"]
        definition = next(kind for kind in rev["recipe"]["slots"][slot]["items"] if kind["id"] == item)
        case = next((row["id"] for row in rev["plan"] if row["slot"] == slot and row.get("item") == item),
                    "invalid" if item == "capture" else "good")
        return {"slot": slot, "item": item, "case": case, "labels": definition["labels"], "reason": record["reason"]}

    @staticmethod
    def _good_reference(rev, slot):
        return next(sample for sample in rev["samples"] if sample["slot"] == slot and sample["case_id"] == "good"
                    and sample["split"] == "calibration")

    def _start(self, old=None, edit=None, *, picpath=False, template=None):
        answers = {}
        source = None
        if old is not None:
            source = old.get("key")
            if not source:
                raise RecipeError("Choose a version to edit")
            rev = self.store.get_revision(*source)
            answers = answers_from_recipe(rev["recipe"])
        draft = {"id": uuid4().hex, "revision": 0, "answers": answers, "cursor": 0, "source": source,
                 "use_plan": source is None and bool(self._catalog()[0]), "picpath": picpath,
                 "positions": {}, "suggestions": {}, "model_confirmed": bool(source)}
        if template is not None:
            draft["template"] = template
            self._inherit_template(draft)
        if source:
            order = self._questions(draft)
            first = EDIT_STEPS.get(edit)
            draft["cursor"] = order.index(first) if first in order else len(order)
        self._save(draft)
        return self.view(draft)

    def _answer(self, draft, values):
        order = self._questions(draft)
        cursor = draft["cursor"]
        if cursor >= len(order) or values.get("step") != order[cursor]:
            raise RecipeError("Review the current question before continuing")
        step = order[cursor]
        value = values.get("value")
        answers = draft["answers"]
        if step == "similar-check":
            if value is not True:
                raise RecipeError("Confirm the inherited inspections before continuing")
            answers[step] = True
        elif step == "catalog":
            catalog, _ = self._catalog()
            chosen = next((row for row in catalog if row["part_no"] == value), None)
            if chosen is None and value != "manual":
                raise RecipeError("This planned part is no longer in the WJ cache")
            answers.clear()
            self._inherit_template(draft)
            draft["plan"] = chosen
            draft["model_confirmed"] = False
            answers["catalog"] = value
            if chosen:
                if chosen["part_spec"]:
                    answers["part"] = chosen["part_spec"][:64]
        else:
            value = answer_value(step, value, answers)
            prior = answers.get(step)
            if step == "model":
                if not draft.get("model_confirmed") or prior != value:
                    answers.pop("new-model", None)
                draft["model_confirmed"] = True
            if prior != value:
                if step == "split":
                    for key in ("side:Cam1", "side:Cam2", "sku:A", "sku:B", "sku:single"):
                        answers.pop(key, None)
                if step.startswith("attachment:"):
                    if value != "other":
                        answers.pop(step.replace("attachment:", "attachment-name:"), None)
                if step.startswith("attachment-check:") and value != "position":
                    answers.pop(step.replace("attachment-check:", "attachment-tolerance:"), None)
                if step == "count":
                    for key in list(answers):
                        if key.startswith("attachment") and int(key.split(":")[1]) > value:
                            del answers[key]
                if step == "side:Cam1" and answers.get("side:Cam2") == value:
                    answers.pop("side:Cam2", None)
                if step == "extra" and not value:
                    answers.pop("advanced-info", None)
                # Archive acceptance is always re-confirmed after edits.
                if step != "archive-choice":
                    answers.pop("archive-choice", None)
            answers[step] = value
        draft["cursor"] = self._questions(draft).index(step) + 1
        self._save(draft)

    def _prepare(self, draft, actor):
        if any(step not in draft["answers"] for step in self._questions(draft)):
            raise RecipeError("Finish the displayed questions first")
        answers = draft["answers"]
        if answers.get("archive-choice") == "archive":
            return self._restore_archive(draft)
        if draft.get("key"):
            return
        model = answers.get("new-model") if answers.get("model") == "other" else answers["model"]
        source = draft.get("source")
        with self.store.transaction(write=True) as db:
            previous = self.store._load(db, tuple(source))["recipe"] if source else None
            version = 1 if not source else db.execute(
                "SELECT MAX(version) FROM revision WHERE model=? AND part=?", source[:2]).fetchone()[0] + 1
            if source and (model != source[0] or answers["part"] != previous["part_labels"]["ko"]):
                raise RecipeError("Keep the original model and part when creating a new version")
            known = db.execute("SELECT payload FROM revision WHERE model=? ORDER BY version DESC LIMIT 1", (model,)).fetchone()
            chosen_labels = json.loads(known[0])["recipe"]["labels"] if known else model_labels(model)
            recipe = build_recipe(answers, model_labels_override=chosen_labels,
                                  part_id=source[1] if source else None, version=version)
            template = draft.get("template")
            if template:
                reference, _, _ = self._template_recipe(db, template["key"])
                if digest(reference) != template["sha256"]:
                    raise RecipeError("The reference recipe changed. Select it again.")
                keep_item_labels(reference, recipe)
            key = (model, recipe["part_id"], version)
            if db.execute("SELECT 1 FROM revision WHERE (model,part,version)=(?,?,?)", key).fetchone():
                raise RecipeError("This model and component are already registered")
            validate_recipe(recipe, ready=False)
            self.store._acceptance(recipe)
            rev = _revision(recipe)
            rev.update(plan=plan_cases(recipe), status="planned")
            self.store._put(db, rev)
            provenance = {"source_version": source[2]} if source else {}
            if template:
                provenance.update(template_key=template["key"], template_sha256=template["sha256"])
            self.store._audit(db, key, actor, "interview_revise" if source else "interview_register",
                              "Guided field registration", **provenance)
            draft["key"] = list(key)
            self._put(db, draft)

    def _restore_archive(self, draft):
        source = self._archive_path()
        if not archive_answers(draft["answers"]) or source is None:
            raise RecipeError("This comparison archive is unavailable")
        recipe = json.loads(source.read_bytes())
        if digest(recipe) != ARCHIVE_DIGEST or recipe.get("driver") != BRACKET_DRIVER:
            raise RecipeError("The archived recipe no longer matches the approved comparison hash")
        Engine(recipe, source.parent)
        output = self.workspace / "interview-archives" / draft["id"]
        if not output.resolve().is_relative_to(self.workspace.resolve()):
            raise RecipeError("The comparison result must stay in the interview workspace")
        output.mkdir(parents=True, exist_ok=True)
        for name, expected in recipe["bracket"]["assets"].items():
            path = contained_file(source.parent, name)
            with path.open("rb") as handle:
                if file_digest(handle, "sha256").hexdigest() != expected:
                    raise RecipeError("An archive reference failed its checksum")
            destination = output / name
            if not destination.resolve().is_relative_to(output.resolve()):
                raise RecipeError("The comparison result must stay in the interview workspace")
            destination.parent.mkdir(parents=True, exist_ok=True)
            copyfile(path, destination)
        target = output / "recipe.json"
        if not target.resolve().is_relative_to(output.resolve()):
            raise RecipeError("The comparison result must stay in the interview workspace")
        copyfile(source, target)
        copied = json.loads(target.read_bytes())
        if digest(copied) != ARCHIVE_DIGEST:
            raise RecipeError("The copied archive no longer matches the comparison hash")
        Engine(copied, output)
        receipt = {"sha256": ARCHIVE_DIGEST, "read_only": True, "version": ARCHIVE_KEY[2]}
        if self.replay_workspace is not None:
            from .compare_65 import compare
            result = compare(self.replay_workspace, target, output / "replay")
            receipt.update({key: result[key] for key in ("photos", "different_photos", "overall_counts")})
        draft["archive"] = receipt
        self._save(draft)

    @staticmethod
    def _archive_image(recipe, folder, slot):
        references = recipe["bracket"]

        def asset(name):
            path = contained_file(folder, name)
            with path.open("rb") as handle:
                content = handle.read(12 * 1024 * 1024 + 1)
            if sha256(content).hexdigest() != references["assets"].get(name):
                raise RecipeError("An archive reference failed its checksum")
            return content

        profile = json.loads(asset(references["slots"][slot]["attachment_profile"]))
        return checked_image(asset(profile["reference"]))

    def _template_prediction(self, draft, slot):
        template = draft["template"]
        with self.store.transaction() as db:
            source, previous, folder = self._template_recipe(db, template["key"])
            if digest(source) != template["sha256"]:
                raise RecipeError("The reference recipe changed. Select it again.")
            revision = self.store._load(db, tuple(draft["key"]))
            target = revision["recipe"]
            if previous is None:
                old_image = self._archive_image(source, folder, slot)
            else:
                reference_id = previous.get("references", {}).get(slot)
                reference = next((sample for sample in previous["samples"] if sample["slot"] == slot
                                  and sample["case_id"] == "good" and sample["split"] == "calibration"
                                  and sample["sample_id"] == reference_id), None)
                if reference is None:
                    return None
                old_image = self.store._image(db, reference)
            new_image = self.store._image(db, self._good_reference(revision, slot))

        old_slot, new_slot = source["slots"][slot], target["slots"][slot]
        mapping = matching_items(source, target)[slot]
        regions = absolute_regions(old_slot)
        bounds = old_slot["alignment"]["anchors"][0]["box"] if source.get("driver") == BRACKET_DRIVER else None
        return scale_regions(old_image, new_image, source_size=old_slot["frame_size"],
                             target_size=new_slot["frame_size"], regions={
                                 name: regions[item["id"]] for name, item in mapping.items()
                                 if item["type"] != "capture"
                             }, source_bounds=bounds)

    def _suggest_template(self, draft, screen):
        slot = screen["slot"]
        try:
            prediction = self._template_prediction(draft, slot)
        except (OSError, ValueError):
            prediction = None
        draft.setdefault("template_scales", {})[slot] = prediction["ratio"] if prediction else None
        for camera, item in self._position_tasks(self.store.get_revision(*draft["key"])):
            if camera == slot:
                draft["suggestions"][f"{slot}/{item}"] = prediction["boxes"].get(item) if prediction else None
        self._save(draft)

    def _suggest(self, draft, screen):
        if draft.get("template"):
            return self._suggest_template(draft, screen)
        key = tuple(draft["key"])
        slot, item = screen["slot"], screen["item"]
        if screen["item_type"] != "presence":
            draft["suggestions"][f"{slot}/{item}"] = None
            return self._save(draft)
        with self.store.transaction() as db:
            rev = self.store._load(db, key)
            good, missing = [], []
            for sample in rev["samples"]:
                if sample["slot"] != slot or sample["split"] != "calibration":
                    continue
                group = good if sample["case_id"] == "good" else missing if sample["case_id"] == item + "-defect" else None
                if group is not None and len(group) < 3:
                    group.append(self.store._image(db, sample))
        draft["suggestions"][f"{slot}/{item}"] = propose_box(good, missing, screen["size"])
        self._save(draft)

    def _position(self, draft, screen, values):
        chosen = list(box(values.get("box"), "picture rectangle"))
        if not inside(chosen, screen["size"]) or min(chosen[2:]) < 4:
            raise RecipeError("Draw a rectangle inside the whole picture")
        draft["positions"][f"{screen['slot']}/{screen['item']}"] = chosen
        self._save(draft)

    def _teach(self, draft, actor):
        key = tuple(draft["key"])
        rev = self.store.get_revision(*key)
        recipe = deepcopy(rev["recipe"])
        for slot, config in recipe["slots"].items():
            for item in config["items"]:
                if item["type"] != "capture":
                    item["roi"] = draft["positions"][f"{slot}/{item['id']}"]
        references = {slot: self._good_reference(rev, slot)["sample_id"] for slot in recipe["slots"]}
        self.store.save_regions(key, recipe, actor, references=references)
        self.store.teach(key, actor)
        self._save(draft)

    def _add_sample(self, draft, screen, values, actor, image):
        slot, case = screen["case"]["slot"], screen["case"]["id"]
        sample_id = uuid4().hex
        selected = values.get("physical", "new")
        if selected != "new" and selected not in screen["parts_seen"]:
            raise RecipeError("Choose a known physical example or use a new one")
        if selected == "new" and values.get("new_physical") is not True:
            raise RecipeError("Confirm that this is a different physical part")
        physical = sample_id if selected == "new" else selected
        template = draft.get("template")
        source = tuple(template["key"][1:]) if template and template["key"][0] == "active" else None
        self.store.add_sample(tuple(draft["key"]), {"sample_id": sample_id, "physical_id": physical, "slot": slot,
                              "case_id": case, "reason": "Guided interview capture"}, image(slot), actor,
                              interview=True, template_source=source)
        self._save(draft)

    def _more(self, draft, slot, case, actor):
        key = tuple(draft["key"])
        with self.store.transaction(write=True) as db:
            revision = self.store._load(db, key)
            scenario = next(row for row in revision["plan"] if (row["slot"], row["id"]) == (slot, case))
            if scenario["min_teach"] >= 12:
                raise RecipeError("Review the picture location before adding more teaching examples")
            scenario["min_teach"] += 3
            revision["proposal"] = None
            self.store._put(db, revision)
            self.store._audit(db, key, actor, "interview_more_samples", "Add three teaching examples", slot=slot, case=case)
            self._put(db, draft)

    def action(self, actor, values, image, *, picpath=False):
        self.store._role(actor, "engineer", "quality")
        action = values["action"].removeprefix("interview_")
        with self.guard:
            if action == "list":
                return self._list()
            if action in {"aliases", "alias_save"}:
                with self.store.transaction(write=action == "alias_save") as db:
                    if action == "alias_save":
                        save_alias(db, values.get("wj_model"), values.get("model_code"), values.get("previous_model_code"))
                    return {"state": "aliases", "aliases": aliases(db)}
            if action == "new":
                return self._start(picpath=picpath)
            if action == "similar":
                return {"state": "templates", "templates": self._templates()}
            if action == "new_similar":
                return self._start_similar(values.get("template"), picpath=picpath)
            draft = self._load(values.get("interview_id"))
            if action == "state":
                return self.view(draft)
            if type(values.get("revision")) is not int or values["revision"] != draft["revision"]:
                raise RecipeError("Open the most recent saved question and try again")
            screen = self.view(draft)
            stage = screen["state"]
            if action == "answer" and stage == "question":
                self._answer(draft, values)
            elif action == "back" and stage in {"question", "prepare"}:
                draft["cursor"] = max(0, draft["cursor"] - 1)
                self._save(draft)
            elif action in {"back", "continue"} and stage == "review":
                direction = -1 if action == "back" else 1
                next_step = max(0, draft["review"] + direction)
                draft["review"] = next_step if next_step < len(self._questions(draft)) else None
                self._save(draft)
            elif action == "review" and stage in {"take", "locate", "teach", "verify", "activate"}:
                draft["review"] = len(self._questions(draft)) - 1
                self._save(draft)
            elif action == "prepare" and stage == "prepare":
                self._prepare(draft, actor)
            elif action == "sample" and stage == "take":
                self._add_sample(draft, screen, values, actor, image)
            elif action == "suggest" and stage == "locate":
                self._suggest(draft, screen)
            elif action == "position" and stage == "locate":
                self._position(draft, screen, values)
            elif action == "undo_position" and stage in {"locate", "teach"} and draft["positions"]:
                draft["positions"].popitem()
                self._save(draft)
            elif action == "teach" and stage == "teach":
                self._teach(draft, actor)
            elif action == "more" and stage == "teach" and screen["failures"]:
                slot, case = values.get("slot"), values.get("case")
                if (slot, case) not in {(row["slot"], row["case"]) for row in screen["failures"]}:
                    raise RecipeError("Choose an indicated photo situation")
                self._more(draft, slot, case, actor)
            elif action == "validate" and stage == "verify" and not screen["failed"]:
                self.store.validate(tuple(draft["key"]), actor)
                self._save(draft)
            elif action == "edit" and stage in {"done", "verify", "activate", "take", "locate", "teach"}:
                edit = values.get("edit")
                if edit not in EDIT_STEPS:
                    raise RecipeError("Choose a change type")
                return self._start(draft, edit, picpath=picpath)
            elif action in {"activate", "rollback"} and stage in {"activate", "done"}:
                self._apply(draft, actor, action, values)
            else:
                raise RecipeError("This question cannot be changed here")
            result = self.view(draft)
            if result["state"] == "locate" and not result["suggested"]:
                self._suggest(draft, result)
                result = self.view(draft)
            return result

    def _apply(self, draft, actor, action, values):
        self.store._role(actor, "quality")
        if actor.role == "field":
            actor = replace(actor, confirmed_name=values.get("confirmed_name", ""))
        reason = values.get("reason", "")
        key = tuple(draft["key"])
        if action == "rollback":
            target = values.get("target_version")
            if type(target) is not int:
                raise RecipeError("Choose an earlier version")
            self.store.rollback((*key[:2], target), reason, actor)
            self._save(draft)
            return
        rev = self.store.get_revision(*key)
        if not rev["approval"]:
            self.store.approve(key, reason, actor)
        self.store.apply(key, reason, actor)
        draft["applied"] = True
        self._save(draft)
