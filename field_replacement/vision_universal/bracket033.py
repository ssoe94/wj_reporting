"""Legacy geometry adapter for a versioned bracket recipe.

The older projector and its proven checks stay available during migration;
model and item labels, slots and the exposed check roles come from the recipe.
"""

from dataclasses import asdict
import hashlib
import json
from pathlib import Path

from field_replacement.vision_inspect.capture_validity import CaptureGate
from field_replacement.vision_inspect.direction_gate import DirectionGate
from field_replacement.vision_inspect.fast_alignment import FastBracketAligner
from field_replacement.vision_inspect.head_type import CAMERA_TYPES, HeadTypeProfile
from field_replacement.vision_inspect.orientation import OrientationProfile
from field_replacement.vision_inspect.presence import PresenceProfile
from field_replacement.vision_inspect.replay_capture import inspect_capture
from field_replacement.vision_inspect.type_recovery import TypePoseRecovery

from .recipe import RecipeError, SHA256, box, contained_file


ROLE_TYPES = {"capture": "capture", "damper_1": "presence", "damper_2": "presence", "label": "presence",
              "head_type": "shape", "front_direction": "direction"}


def _decision(status, score, reason, label=""):
    return {"status": status, "score": score, "reason": reason, "class": label}


def profile_images(kind, config):
    if kind == "head":
        return [config["mask"], *config["templates"].values()]
    if kind == "direction":
        return [image for camera in config["cameras"].values()
                for image in (camera["reference"], *camera.get("engraving_references", []))]
    if kind == "capture":
        return [config["background"]]
    if kind == "presence":
        return [config["reference"], *(image for item in config["items"].values()
                                      for image in (item["empty_reference"], item["present_reference"]))]
    raise RecipeError("Unknown 033 profile type")


class Bracket033:
    def __init__(self, recipe, asset_root):
        bundle = recipe.get("bracket")
        if not isinstance(bundle, dict) or asset_root is None:
            raise RecipeError("The 033 driver requires its local asset bundle")
        hashes = bundle.get("assets", {})
        if not isinstance(hashes, dict) or not hashes:
            raise RecipeError("The 033 asset manifest is required")
        slots = bundle.get("slots")
        if not isinstance(slots, dict) or set(slots) != set(recipe["slots"]):
            raise RecipeError("The 033 asset manifest must cover each recipe slot")
        files = {}
        for name, checksum in hashes.items():
            if not isinstance(checksum, str) or not SHA256.fullmatch(checksum):
                raise RecipeError("Invalid 033 asset checksum")
            files[name] = contained_file(asset_root, name)
            with files[name].open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != checksum:
                    raise RecipeError(f"033 asset checksum differs: {name}")

        def asset(name, kind):
            if not isinstance(name, str) or name not in files:
                raise RecipeError("033 profile is missing from the asset manifest")
            for reference in profile_images(kind, json.loads(files[name].read_text(encoding="utf-8"))):
                rel = Path(reference)
                asset_path = (Path(name).parent / rel).as_posix()
                if rel.is_absolute() or ".." in rel.parts or asset_path not in files:
                    raise RecipeError("033 referenced image is missing from the asset manifest")
            return files[name]

        self.head = HeadTypeProfile.from_path(asset(bundle.get("head_profile"), "head"))
        direction = OrientationProfile.from_path(asset(bundle.get("orientation_profile"), "direction"))
        self.profiles, self.capture, self.recovery, self.direction, self.mapping = {}, {}, {}, {}, {}
        for slot, cfg in recipe["slots"].items():
            details = slots[slot]
            if not isinstance(details, dict) or details.get("profile_camera") not in tuple(CAMERA_TYPES):
                raise RecipeError("The recipe slot needs a verified 033 camera")
            camera = details["profile_camera"]
            profile = PresenceProfile(asset(details.get("attachment_profile"), "presence"), FastBracketAligner)
            if profile.camera != camera or tuple(cfg["frame_size"]) != profile.aligner.size:
                raise RecipeError("Bracket source camera or frame size is inconsistent")
            self.profiles[slot] = profile
            self.capture[slot] = CaptureGate.from_path(asset(details.get("capture_profile"), "capture"))
            self.recovery[slot] = TypePoseRecovery(camera, profile, self.head)
            self.direction[slot] = DirectionGate(camera, profile, self.head.bounds[camera], direction)
            roles = {item["params"].get("legacy_role"): item for item in cfg["items"]}
            if (set(roles) != set(ROLE_TYPES) or len(cfg["items"]) != len(ROLE_TYPES)
                    or any(roles[role]["type"] != kind or not roles[role]["critical"]
                           for role, kind in ROLE_TYPES.items())):
                raise RecipeError("The 033 asset bundle requires its original six critical check roles")
            if cfg["side"] != CAMERA_TYPES[camera] or roles["head_type"]["params"].get("expected_class") != cfg["side"]:
                raise RecipeError("The 033 camera must keep its verified A/B side")
            anchors = {anchor["id"]: box(anchor["box"]) for anchor in cfg["alignment"]["anchors"]}
            expected_regions = {"capture": (0, 0, *profile.aligner.size),
                                "head_type": self.head.bounds[camera],
                                **{name: tuple(item.box) for name, item in profile.items.items()}}
            for role, region in expected_regions.items():
                definition = roles[role]
                x, y, w, h = definition["roi"]
                ax, ay, _, _ = anchors[definition["anchor"]]
                if region != (x+ax, y+ay, w, h):
                    raise RecipeError("033 region display must match the verified asset bundle")
            self.mapping[slot] = {role: item["id"] for role, item in roles.items()}

    def evaluate(self, slot, gray):
        frame = inspect_capture(self.profiles[slot], self.capture[slot], gray, self.head,
                                self.recovery[slot], self.direction[slot])
        state = frame.capture.state
        capture = _decision("OK" if state in {"normal", "framed"} else "retake",
                            None, frame.capture.reason, state)
        head, direction = frame.head, frame.direction
        head_score = max(head.score_a, head.score_b) if head.score_a is not None else None
        roles = {"capture": capture, "head_type": _decision(head.type_result, head_score, head.type_reason, head.actual_type),
                 "front_direction": _decision(direction.orientation_status, None, direction.orientation_reason,
                                              direction.orientation_evidence)}
        states = {"present": "OK", "missing": "NG", "misplaced": "NG", "undetermined": "undetermined"}
        for key, value in frame.assessments.items():
            roles[key] = _decision(states[value.status], value.score, value.reason, value.status)
        trace = {"capture": state, "capture_reason": frame.capture.reason,
                 "prior_validity": frame.prior_validity, "registration_reason": frame.registration["reason"],
                 "items": {key: asdict(value) for key, value in frame.assessments.items()},
                 "head": asdict(head), "direction": asdict(direction)}
        return capture, {self.mapping[slot][key]: value for key, value in roles.items()}, trace
