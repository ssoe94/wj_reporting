"""Offline version registry with grouped sample collection and quality review."""

from collections import defaultdict
from contextlib import closing, contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

import cv2
import numpy as np

from field_agent.production_context import normalize_part

from .engine import Engine, PoseUnavailable, frame_for, teach_anchors
from .plan_bindings import SCHEMA as PLAN_BINDINGS_SCHEMA
from .plan_bindings import lookup, part_sides, plan_bindings
from .plugins import PLUGINS, calibration_crop
from .recipe import (DEFAULT_ACCEPTANCE, RECIPE_DRIVER, RecipeError, acceptance, canonical, digest, identifier,
                     identify, validate_recipe)


SCHEMA = """
CREATE TABLE IF NOT EXISTS revision (
    model TEXT, part TEXT, version INTEGER, payload TEXT NOT NULL,
    PRIMARY KEY(model, part, version)
);
CREATE TABLE IF NOT EXISTS sample_image (
    sha TEXT PRIMARY KEY, pixels BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS active (
    model TEXT, part TEXT, version INTEGER NOT NULL, PRIMARY KEY(model, part)
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY, model TEXT, part TEXT, entry TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS inspection (
    id INTEGER PRIMARY KEY, model TEXT, part TEXT, version INTEGER, entry TEXT NOT NULL
);
"""


def plan_cases(recipe):
    cases = []
    source = (
        ("good", {"ko": "양품", "zh": "良品"}, "OK"),
        ("invalid", {"ko": "촬영 무효", "zh": "拍摄无效"}, "retake"),
    )
    for slot, config in recipe["slots"].items():
        for name, labels, expected in source:
            cases.append({"slot": slot, "id": name, "labels": labels, "expected": expected,
                          "min_teach": 3, "min_blind": 5})
        for item in config["items"]:
            if item["type"] == "capture":
                continue
            variants = (
                ("upside-down", "위아래 회전", "上下倒转"), ("back-side", "앞면 뒤집기", "正反面翻转")
            ) if item["type"] == "direction" else (("defect", "의도 불량", "故意不良"),)
            if item["type"] == "presence" and item["params"].get("planned_defects") == ["defect", "position"]:
                variants += (("position", "위치·기울기 벗어남", "位置或倾角超限"),)
            if item["type"] == "direction" and "planned_defects" in item["params"]:
                variants = tuple(variant for variant in variants if variant[0] in item["params"]["planned_defects"])
            for key, ko, zh in variants:
                expected = "NG" if item["critical"] else "OK"
                cases.append({"slot": slot, "id": f"{item['id']}-{key}", "labels": {
                    "ko": f"{item['labels']['ko']} · {ko}", "zh": f"{item['labels']['zh']} · {zh}"},
                    "expected": expected, "item": item["id"], "min_teach": 3, "min_blind": 5})
    return cases


def checked_image(content):
    if not isinstance(content, bytes) or not 0 < len(content) <= 12 * 1024 * 1024:
        raise RecipeError("Image exceeds the local sample limits")
    if not content.startswith((bytes.fromhex("89504e470d0a1a0a"), bytes.fromhex("ffd8ff"), b"BM")):
        raise RecipeError("Use BMP, PNG or JPEG")
    gray = cv2.imdecode(np.frombuffer(content, np.uint8), cv2.IMREAD_GRAYSCALE)
    if gray is None or gray.size > 24_000_000 or min(gray.shape) < 4:
        raise RecipeError("Invalid sample image")
    return gray


def _reason(reason):
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 300:
        raise RecipeError("Record a reason in 1–300 characters")
    return reason.strip()


def _confirmation(actor):
    if actor.role != "field":
        return {}
    name = getattr(actor, "confirmed_name", None)
    pc = getattr(actor, "pc_name", None)
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 64 or not name.isprintable():
        raise RecipeError("Enter the operator name in 1–64 characters")
    if not isinstance(pc, str) or not pc or not pc.isprintable():
        raise RecipeError("Unable to determine the local PC name")
    return {"confirmed_name": name.strip(), "pc_name": pc, "authenticated": False}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _revision(recipe):
    return {"recipe": recipe, "status": "draft", "plan": [], "samples": [], "regions_defined": False,
            "references": {}, "proposal": None, "report": None, "approval": None}


def _ensure_draft(revision):
    if revision["approval"]:
        raise RecipeError("Create a new version before changing an approved revision")


class Registry:
    def __init__(self, workspace, *, field_mode=False):
        self.field_mode = field_mode
        workspace = Path(workspace)
        workspace.mkdir(parents=True, exist_ok=True)
        self.database = workspace / "vision-registry.sqlite3"
        with closing(sqlite3.connect(self.database)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA + PLAN_BINDINGS_SCHEMA)

    @contextmanager
    def transaction(self, *, write=False):
        db = sqlite3.connect(self.database)
        try:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        finally:
            db.close()

    @staticmethod
    def _load(db, key):
        result = db.execute("SELECT payload FROM revision WHERE (model,part,version)=(?,?,?)", key).fetchone()
        if result is None:
            raise RecipeError("Recipe version is not registered")
        return json.loads(result[0])

    @staticmethod
    def _put(db, rev):
        db.execute("INSERT OR REPLACE INTO revision VALUES(?,?,?,?)", (*identify(rev["recipe"]), canonical(rev)))

    @staticmethod
    def _audit(db, key, actor, action, reason, **detail):
        entry = {"actor": actor.actor, "at": _now(), "action": action, "version": key[2],
                 "reason": reason, **detail}
        db.execute("INSERT INTO audit(model,part,entry) VALUES(?,?,?)", (*key[:2], canonical(entry)))

    def _role(self, actor, *roles):
        if actor.role not in roles and not (self.field_mode and actor.role == "field"):
            raise PermissionError("This action requires a different role")
        identifier(actor.actor, "actor")

    def _acceptance(self, recipe):
        criteria = acceptance(recipe.get("acceptance"))
        if self.field_mode and criteria != DEFAULT_ACCEPTANCE:
            raise RecipeError("Field recipes must use the fixed acceptance criteria")
        return criteria

    def list_catalog(self, *, applied=False):
        with self.transaction() as db:
            rows = db.execute("""SELECT r.payload,a.version FROM revision r
                JOIN (SELECT model,part,MAX(version) version FROM revision GROUP BY model,part) v
                ON (r.model,r.part)=(v.model,v.part)
                LEFT JOIN active a ON (r.model,r.part)=(a.model,a.part)
                WHERE r.version = CASE WHEN ? THEN a.version ELSE v.version END
                ORDER BY r.model,r.part""", (applied,)).fetchall()
        out = []
        for body, active in rows:
            recipe = json.loads(body)["recipe"]
            out.append({k: recipe[k] for k in ("model_id", "part_id", "labels", "part_labels")} |
                       {"version": recipe["version"], "active_version": active})
        return out

    def list_versions(self, model, part):
        with self.transaction() as db:
            active = db.execute("SELECT version FROM active WHERE (model,part)=(?,?)", (model, part)).fetchone()
            revisions = db.execute(
                "SELECT version,payload FROM revision WHERE (model,part)=(?,?) ORDER BY version DESC", (model, part))
            return [{"version": version, "status": json.loads(payload)["status"], "active": active == (version,)}
                    for version, payload in revisions]

    def history(self, model, part):
        with self.transaction() as db:
            return [json.loads(row[0]) for row in db.execute(
                "SELECT entry FROM audit WHERE (model,part)=(?,?) ORDER BY id DESC", (model, part))]

    def get_revision(self, model, part, version):
        with self.transaction() as db:
            return self._load(db, (model, part, version))

    def register(self, recipe, actor):
        self._role(actor, "engineer", "quality")
        draft = deepcopy(validate_recipe(recipe, ready=False))
        self._acceptance(draft)
        key = identify(draft)
        if key[2] != 1 or draft.get("driver", RECIPE_DRIVER) != RECIPE_DRIVER:
            raise RecipeError("New local registration requires a version 1 ROI recipe")
        with self.transaction(write=True) as db:
            rows = [json.loads(row[0])["recipe"] for row in db.execute(
                "SELECT payload FROM revision WHERE model=?", key[:1])]
            if any(row["part_id"] == key[1] for row in rows):
                raise RecipeError("This model and component are already registered")
            if any(row["labels"] != draft["labels"] for row in rows):
                raise RecipeError("Use the existing display names for this model")
            self._put(db, _revision(draft))
            self._audit(db, key, actor, "register", "Register model and component")
        return key

    def clone(self, key, reason, actor):
        self._role(actor, "engineer", "quality")
        reason = _reason(reason)
        with self.transaction(write=True) as db:
            current = self._load(db, key)
            version = db.execute("SELECT MAX(version) FROM revision WHERE (model,part)=(?,?)", key[:2]).fetchone()[0] + 1
            draft = current["recipe"]
            draft["version"] = version
            if self.field_mode:
                draft["acceptance"] = dict(DEFAULT_ACCEPTANCE)
            self._put(db, _revision(draft))
            self._audit(db, (*key[:2], version), actor, "clone", reason, source_version=key[2])
        return (*key[:2], version)

    def generate_plan(self, key, actor):
        self._role(actor, "engineer", "quality")
        with self.transaction(write=True) as db:
            revision = self._load(db, key)
            _ensure_draft(revision)
            revision["plan"] = plan_cases(revision["recipe"])
            if not revision["samples"]:
                revision["status"] = "planned"
            self._put(db, revision)
            self._audit(db, key, actor, "plan", "Generate sample plan")
        return {"version": key[2]}

    def add_sample(self, key, values, content, actor, *, interview=False, template_source=None):
        self._role(actor, "engineer", "quality")
        sample, physical = (identifier(values.get(k), k) for k in ("sample_id", "physical_id"))
        reason = _reason(values.get("reason"))
        gray = checked_image(content)
        checksum = sha256(gray.tobytes() + str(gray.shape).encode()).hexdigest()
        slot, case_id = values.get("slot"), values.get("case_id")
        lot = str(values.get("lot") or "")[:80]
        shift = str(values.get("shift") or "")[:80]
        with self.transaction(write=True) as db:
            revision = self._load(db, key)
            _ensure_draft(revision)
            if revision["report"] is not None:
                raise RecipeError("Create a new version before changing a revealed validation set")
            case = next((row for row in revision["plan"] if (slot, case_id) == (row["slot"], row["id"])), None)
            if case is None:
                raise RecipeError("Select a planned condition for this slot")
            if template_source is not None:
                original = self._load(db, template_source)["samples"]
                if any(sample["sha"] == checksum for sample in original):
                    raise RecipeError("Capture a new image for this part instead of reusing a reference sample")
            slot_recipe = revision["recipe"]["slots"][slot]
            if interview and case_id == "good" and not any(row["slot"] == slot for row in revision["samples"]):
                height, width = gray.shape
                scale = min(1, 640 / width, 640 / height)
                slot_recipe["frame_size"] = [round(width * scale), round(height * scale)]
                capture = next(item for item in slot_recipe["items"] if item["type"] == "capture")
                capture["roi"] = [0, 0, *slot_recipe["frame_size"]]
                validate_recipe(revision["recipe"], ready=False)
            frame_for(gray, slot_recipe["frame_size"])
            samples = revision["samples"]
            if any(row["sha"] == checksum or row["sample_id"] == sample for row in samples):
                raise RecipeError("This sample or image is already recorded")
            same_group = next((row for row in samples if row["physical_id"].casefold() == physical.casefold()), None)
            by_case = {row["physical_id"].casefold() for row in samples if
                       (row["slot"], row["case_id"], row["split"]) == (slot, case_id, "calibration")}
            role = "calibration" if len(by_case) < case["min_teach"] else "evaluation"
            if same_group:
                role = same_group["split"]
            if role == "evaluation":
                previous = db.execute("SELECT payload FROM revision WHERE model=? AND part=? AND version<?", key)
                if any(row["sha"] == checksum or row["physical_id"].casefold() == physical.casefold()
                       for (data,) in previous for row in json.loads(data)["samples"]):
                    raise RecipeError("A blind sample needs a physical ID and image unused in earlier versions")
            samples.append({"sample_id": sample, "physical_id": physical, "slot": slot, "case_id": case_id,
                            "split": role, "sha": checksum, "reason": reason, "lot": lot, "shift": shift})
            db.execute("INSERT OR IGNORE INTO sample_image VALUES(?,?)", (checksum, content))
            revision.update(status="collecting", proposal=None, report=None)
            self._put(db, revision)
            self._audit(db, key, actor, "add_sample", reason, sample_id=sample)
        return {"version": key[2]}

    def sample_image(self, key, sample_id, actor):
        self._role(actor, "engineer", "quality")
        with self.transaction() as db:
            revision = self._load(db, key)
            sample = next((row for row in revision["samples"] if row["sample_id"] == sample_id), None)
            if sample is None or sample["split"] != "calibration":
                raise PermissionError("Only calibration images are visible during registration")
            frame = self._image(db, sample)
            return cv2.imencode(".png", frame)[1].tobytes()

    @staticmethod
    def _image(db, sample):
        data = db.execute("SELECT pixels FROM sample_image WHERE sha=?", (sample["sha"],)).fetchone()[0]
        image = checked_image(data)
        checksum = sha256(image.tobytes() + str(image.shape).encode()).hexdigest()
        if checksum != sample["sha"]:
            raise RecipeError("Stored sample digest mismatch")
        return image

    def save_regions(self, key, recipe, actor, *, references=None):
        self._role(actor, "engineer", "quality")
        recipe = deepcopy(validate_recipe(recipe, ready=False))
        self._acceptance(recipe)
        if identify(recipe) != key or recipe.get("driver", RECIPE_DRIVER) != RECIPE_DRIVER:
            raise RecipeError("Region data must retain the current recipe identity")
        references = {} if references is None else references
        if not isinstance(references, dict) or set(references) - set(recipe["slots"]):
            raise RecipeError("Unknown reference image slot")
        with self.transaction(write=True) as db:
            rev = self._load(db, key)
            _ensure_draft(rev)
            if rev["report"] is not None:
                raise RecipeError("Create a new version after blind results are revealed")
            if plan_cases(rev["recipe"]) != plan_cases(recipe):
                raise RecipeError("Register the inspection list before collecting samples")
            if any(recipe[field] != rev["recipe"][field] for field in ("labels", "part_labels", "parts")):
                raise RecipeError("Keep the registered model, component and part number bindings")
            if not rev["samples"]:
                raise RecipeError("Collect calibration samples before saving regions")
            chosen = {}
            for slot in recipe["slots"]:
                candidates = [row["sample_id"] for row in rev["samples"] if row["slot"] == slot
                              and row["case_id"] == "good" and row["split"] == "calibration"]
                if not candidates or (slot in references and references[slot] not in candidates):
                    raise RecipeError(f"{slot}: select a good calibration sample as the reference")
                chosen[slot] = references.get(slot, candidates[0])
            rev.update(recipe=recipe, references=chosen, regions_defined=True, status="defined",
                       proposal=None, report=None)
            self._put(db, rev)
            self._audit(db, key, actor, "save_regions", "Define anchor-relative inspection areas")
        return {"version": key[2]}

    def _check_plan(self, revision, split):
        for case in revision["plan"]:
            required = case["min_teach" if split == "calibration" else "min_blind"]
            count = len({row["physical_id"].casefold() for row in revision["samples"] if
                         (row["slot"], row["case_id"], row["split"]) == (case["slot"], case["id"], split)})
            if count < required:
                raise RecipeError(f"{case['slot']} / {case['id']}: {count}/{required} distinct {split} samples")

    def teach(self, key, actor):
        self._role(actor, "engineer", "quality")
        with self.transaction() as db:
            rev = self._load(db, key)
            _ensure_draft(rev)
            if rev["report"] is not None:
                raise RecipeError("Create a new version after blind results are revealed")
            if not rev["regions_defined"]:
                raise RecipeError("Save inspection areas before proposing criteria")
            self._check_plan(rev, "calibration")
            recipe = deepcopy(rev["recipe"])
            calibration = [row for row in rev["samples"] if row["split"] == "calibration"]
            cases = {(c["slot"], c["id"]): c for c in rev["plan"]}
            for slot, cfg in recipe["slots"].items():
                selected = rev.get("references", {}).get(slot)
                reference = next(row for row in calibration if row["slot"] == slot and row["case_id"] == "good"
                                 and (selected is None or row["sample_id"] == selected))
                recipe["slots"][slot] = teach_anchors(cfg, self._image(db, reference))
            engine = Engine(recipe, draft=True)
            evidence = defaultdict(list)
            lost = set()
            seen = set()
            for sample in calibration:
                slot = sample["slot"]
                case = cases[slot, sample["case_id"]]
                placement = (slot, case["id"], sample["physical_id"].casefold())
                if placement in seen:
                    continue
                seen.add(placement)
                invalid = case["expected"] == "retake"
                try:
                    crops = engine.regions(slot, self._image(db, sample), allow_unaligned=invalid)
                except PoseUnavailable:
                    lost.add(slot)
                    continue
                for item in recipe["slots"][slot]["items"]:
                    item_id, kind = item["id"], item["type"]
                    if kind == "capture":
                        target = "invalid" if invalid else "valid"
                    elif invalid:
                        continue
                    elif kind == "shape":
                        target = item["params"].get("expected_class", "")
                        if not target:
                            raise RecipeError(f"Set the expected class of {item_id}")
                        if item_id == case.get("item"):
                            target = "different" if target != "different" else "other"
                    else:
                        target = "ng" if item_id == case.get("item") else "ok"
                    evidence[slot, item_id].append((calibration_crop(crops[item_id]), target))
            rows = []
            for slot, config in recipe["slots"].items():
                for item in config["items"]:
                    item_id = item["id"]
                    if slot in lost:
                        learned = {"params": {}, "stats": {}, "separated": False, "reason": "calibration_pose_unavailable"}
                    else:
                        learned = PLUGINS[item["type"]].teach(evidence[slot, item_id])
                    item["params"] = {**learned["params"], **{k: v for k, v in item["params"].items()
                                      if k in ("expected_class", "planned_defects", "placement_tolerance")}}
                    rows.append({"slot": slot, "item_id": item_id, **learned})
            separated = all(row["separated"] for row in rows)
        with self.transaction(write=True) as db:
            if self._load(db, key) != rev:
                raise RecipeError("Draft changed during computation. Refresh and try again.")
            rev.update(status="taught" if separated else "defined", recipe=recipe,
                       proposal={"items": rows, "separated": separated}, report=None)
            self._put(db, rev)
            self._audit(db, key, actor, "teach", "Propose from calibration samples", separated=separated)
        return {"version": key[2], "separated": separated}

    def validate(self, key, actor):
        self._role(actor, "engineer", "quality")
        with self.transaction() as db:
            rev = self._load(db, key)
            _ensure_draft(rev)
            if rev["report"] is not None:
                return {"version": key[2], "passed": rev["report"]["passed"]}
            if not rev["proposal"] or not rev["proposal"]["separated"]:
                raise RecipeError("Calibration thresholds have not separated")
            self._check_plan(rev, "evaluation")
            cases = {(c["slot"], c["id"]): c for c in rev["plan"]}
            engine = Engine(rev["recipe"])
            rows = []
            for sample in rev["samples"]:
                if sample["split"] != "evaluation":
                    continue
                slot = sample["slot"]
                case = cases[slot, sample["case_id"]]
                expected, item = case["expected"], case.get("item")
                result = engine.evaluate(slot, self._image(db, sample))
                status = result["overall"]
                detected = None
                if item:
                    others = (definition["id"] for definition in rev["recipe"]["slots"][slot]["items"]
                              if definition["critical"] and definition["id"] != item)
                    detected = (status == expected and result["items"][item]["status"] == "NG"
                                and all(result["items"][other]["status"] == "OK" for other in others))
                rows.append({"slot": slot, "sample_id": sample["sample_id"], "case_id": case["id"],
                             "expected": expected, "overall": status, "elapsed_ms": result["elapsed_ms"],
                             "item": item, "defect_detected": detected, "items": result["items"]})
            times = [row["elapsed_ms"] for row in rows]
            active_defects = [row for row in rows if row["item"]]
            recall = sum(row["defect_detected"] for row in active_defects) / len(active_defects) if active_defects else 1.0
            good_rejects = sum(row["case_id"] == "good" and row["overall"] != "OK" for row in rows)
            missed_retakes = sum(row["expected"] == "retake" and row["overall"] != "retake" for row in rows)
            budget = self._acceptance(rev["recipe"])
            p95 = float(np.percentile(times, 95))
            passed = (recall >= budget["min_defect_recall"] and good_rejects <= budget["max_good_rejects"]
                      and (not budget["require_invalid_retake"] or missed_retakes == 0) and p95 <= budget["p95_ms"])
            report = {"passed": passed, "metrics": {"defect_recall": recall, "good_rejects": good_rejects,
                      "missed_retakes": missed_retakes, "p95_ms": p95}, "results": rows, "criteria": budget,
                      "recipe_sha256": digest(rev["recipe"]), "by": actor.actor, "at": _now()}
        with self.transaction(write=True) as db:
            if self._load(db, key) != rev:
                raise RecipeError("Draft changed during computation. Refresh and try again.")
            rev.update(status="validated" if passed else "taught", report=report)
            self._put(db, rev)
            self._audit(db, key, actor, "validate", "Validate held-out samples", passed=passed)
        return {"version": key[2], "passed": passed}

    def approve(self, key, reason, actor):
        self._role(actor, "quality")
        reason = _reason(reason)
        keeper = _confirmation(actor)
        with self.transaction(write=True) as db:
            rev = self._load(db, key)
            _ensure_draft(rev)
            report = rev["report"]
            if not report or not report["passed"] or report["recipe_sha256"] != digest(rev["recipe"]):
                raise RecipeError("This recipe has not passed blind validation")
            criteria = self._acceptance(rev["recipe"])
            if self.field_mode and report.get("criteria") != criteria:
                raise RecipeError("Field recipes must use the fixed acceptance criteria")
            if actor.role != "field" and report["by"] == actor.actor:
                raise PermissionError("Use a different quality approver")
            rev.update(status="approved", approval={"actor": actor.actor, "at": _now(), "reason": reason,
                       "recipe_sha256": digest(rev["recipe"]), "report_sha256": digest(report), **keeper})
            self._put(db, rev)
            self._audit(db, key, actor, "approve", reason, **keeper)
        return {"version": key[2]}

    def _activate(self, key, reason, actor, action):
        self._role(actor, "quality")
        reason = _reason(reason)
        keeper = _confirmation(actor)
        with self.transaction(write=True) as db:
            rev = self._load(db, key)
            approval = rev["approval"]
            if not approval or approval["recipe_sha256"] != digest(rev["recipe"]) or approval["report_sha256"] != digest(rev["report"]):
                raise RecipeError("Only intact approved recipes can be applied")
            criteria = self._acceptance(rev["recipe"])
            if self.field_mode and rev["report"].get("criteria") != criteria:
                raise RecipeError("Field recipes must use the fixed acceptance criteria")
            previous = db.execute("SELECT version FROM active WHERE (model,part)=(?,?)", key[:2]).fetchone()
            if action == "rollback" and (previous is None or previous[0] <= key[2]):
                raise RecipeError("Choose an earlier approved version")
            if previous != (key[2],):
                db.execute("INSERT OR REPLACE INTO active VALUES(?,?,?)", key)
                self._audit(db, key, actor, action, reason, previous_version=previous[0] if previous else None, **keeper)
        return {"version": key[2]}

    def apply(self, key, reason, actor):
        return self._activate(key, reason, actor, "apply")

    def rollback(self, key, reason, actor):
        return self._activate(key, reason, actor, "rollback")

    def plan_bindings(self, wj_model_names):
        with self.transaction() as db:
            return plan_bindings(db, {name.casefold() for name in wj_model_names})

    def confirm_plan_binding(self, key, wj_model, number, side, actor):
        self._role(actor, "quality")
        keeper = _confirmation(actor)
        if not isinstance(wj_model, str) or not 1 <= len(wj_model) <= 150 or not wj_model.isprintable():
            raise RecipeError("Invalid WJ model name")
        if not number or normalize_part(number) != number:
            raise RecipeError("Invalid part number")
        with self.transaction(write=True) as db:
            active = db.execute("SELECT version FROM active WHERE (model,part)=(?,?)", key[:2]).fetchone()
            if active != (key[2],):
                raise RecipeError("Applied recipe changed. Refresh the current plan")
            revision = self._load(db, key)
            recipe = revision["recipe"]
            if revision["approval"]["recipe_sha256"] != digest(recipe):
                raise RecipeError("Applied recipe no longer matches its approval")
            known_sides = part_sides(recipe, number)
            if not any(slot["side"] == side for slot in recipe["slots"].values()) or (known_sides and known_sides != {side}):
                raise RecipeError("Choose the matching side of the approved recipe")
            current = lookup(db, wj_model, number, key[2])
            if current:
                if current[:3] != key or current[4] != side:
                    raise RecipeError("The part already has a different confirmed link")
                return
            old_scope = db.execute("""SELECT DISTINCT model,part FROM vision_plan_binding
                                     WHERE wj_model_key=? AND number_key=?""",
                                   (wj_model.casefold(), number.casefold())).fetchall()
            if old_scope and old_scope != [key[:2]]:
                raise RecipeError("The part already has a different confirmed link")
            db.execute("INSERT INTO vision_plan_binding VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (wj_model.casefold(), number.casefold(), *key, wj_model, number, side,
                        actor.actor, keeper.get("confirmed_name", actor.actor), _now()))
            self._audit(db, key, actor, "plan_part_link", "Confirm WJ model and part number to recipe side",
                        wj_model_name=wj_model, part_no=number, side=side, **keeper)

    def inspect(self, pair, slot, content, part_number, actor, *, expected_version=None, verify_shape=False,
                wj_model=None):
        self._role(actor, "operator", "engineer", "quality")
        if not isinstance(part_number, str) or (part_number and wj_model is not None and normalize_part(part_number) != part_number):
            raise RecipeError("Invalid part number")
        if wj_model is None and len(part_number) > 64:
            raise RecipeError("Invalid part number")
        with self.transaction(write=True) as db:
            active = db.execute("SELECT version FROM active WHERE (model,part)=(?,?)", pair).fetchone()
            if not active:
                raise RecipeError("There is no active recipe for this component")
            if expected_version is not None and active[0] != expected_version:
                raise RecipeError("Applied recipe changed. Reload the current version before inspection")
            key = (*pair, active[0])
            revision = self._load(db, key)
            recipe = revision["recipe"]
            self._acceptance(recipe)
            if revision["approval"]["recipe_sha256"] != digest(recipe):
                raise RecipeError("Applied recipe no longer matches its approval")
            if slot not in recipe["slots"]:
                raise RecipeError("Slot is not part of this recipe")
            side = recipe["slots"][slot]["side"]
            valid_sides = part_sides(recipe, part_number)
            if part_number and wj_model is not None and not valid_sides:
                link = lookup(db, wj_model, part_number, key[2])
                if link and link[:3] == key:
                    valid_sides.add(link[4])
            if part_number and side not in valid_sides:
                result = {"model_id": pair[0], "part_id": pair[1], "version": key[2], "slot": slot,
                          "overall": "model_mismatch", "reason": "model_mismatch", "items": {}}
            else:
                result = Engine(recipe).evaluate(slot, checked_image(content))
                if verify_shape and result["capture"]["status"] == "OK":
                    checked = [result["items"][item["id"]] for item in recipe["slots"][slot]["items"]
                               if item["type"] == "shape"]
                    hold = None
                    if any(item["status"] == "NG" and item.get("class") for item in checked):
                        hold = "model_mismatch"
                    elif not checked or any(item["status"] != "OK" for item in checked):
                        hold = "model_unverified"
                    if hold:
                        result = {**result, "overall": hold, "reason": hold}
            entry = {"actor": actor.actor, "at": _now(), "result": result, "mode": "test",
                     "frame_sha256": sha256(content).hexdigest()}
            record = db.execute("INSERT INTO inspection(model,part,version,entry) VALUES(?,?,?,?)",
                                (*key, canonical(entry))).lastrowid
        return {"record_id": record, "result": result}

    def feedback(self, record_id, reason, actor):
        self._role(actor, "operator", "engineer", "quality")
        reason = _reason(reason)
        if type(record_id) is not int or record_id <= 0:
            raise RecipeError("Invalid inspection record ID")
        with self.transaction(write=True) as db:
            row = db.execute("SELECT model,part,version,entry FROM inspection WHERE id=?", (record_id,)).fetchone()
            if row is None or (actor.role == "operator" and json.loads(row[3])["actor"] != actor.actor):
                raise RecipeError("Inspection record is unavailable")
            self._audit(db, row[:3], actor, "feedback", reason, record_id=record_id, learning_candidate=True)
        return {"record_id": record_id}
