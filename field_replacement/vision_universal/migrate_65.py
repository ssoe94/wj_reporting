"""Make an offline v1 recipe bundle from the locally validated 033 profiles."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil

from field_replacement.vision_inspect.head_type import HeadTypeProfile
from field_replacement.vision_inspect.inspector import read_image

from .bracket033 import profile_images
from .recipe import BRACKET_DRIVER, DEFAULT_ACCEPTANCE, RecipeError, contained_file, validate_recipe


ITEMS = {
    "capture": ("capture", "촬영 유효성", "拍摄有效性", "재촬영과 전체 제품의 방향 미확인을 구분"),
    "damper_1": ("presence", "상단 댐퍼", "上部缓冲垫", "상단 소켓의 부착과 위치"),
    "label": ("presence", "라벨", "标签", "라벨의 부착과 위치. 인쇄 내용은 후속 항목"),
    "damper_2": ("presence", "하단 댐퍼", "下部缓冲垫", "하단 소켓의 부착과 위치"),
    "head_type": ("shape", "A/B형", "A/B型", "카메라 자리에 맞는 타입"),
    "front_direction": ("direction", "앞면·방향", "正面与方向", "앞면 구조와 정방향을 독립 확인"),
}


def _item(role, origin, absolute, side):
    kind, ko, zh, criterion = ITEMS[role]
    params = {"legacy_role": role}
    if role == "head_type":
        params["expected_class"] = side
    return {"id": role, "type": kind, "labels": {"ko": ko, "zh": zh},
            "anchor": "bracket", "roi": [absolute[0] - origin[0], absolute[1] - origin[1], *absolute[2:]],
            "critical": True, "criteria": criterion, "params": params}


def migrate(workspace, output):
    workspace = workspace.resolve(strict=True)
    output = output.resolve()
    if output == workspace or not output.is_relative_to(workspace):
        raise RecipeError("Recipe bundle must remain in the local task workspace")
    profiles = workspace / "profiles"
    head_name = "type-032/profile.json"
    orientation_name = "orientation-033/profile.json"
    assets = {head_name, orientation_name}
    attachment = HeadTypeProfile.from_path(contained_file(profiles, head_name))

    def profile_file(name):
        return json.loads(contained_file(profiles, name).read_text(encoding="utf-8"))

    def add_images(profile, kind, settings):
        assets.update((Path(profile).parent / image).as_posix() for image in profile_images(kind, settings))

    add_images(head_name, "head", profile_file(head_name))
    add_images(orientation_name, "direction", profile_file(orientation_name))
    slots = {}
    legacy_slots = {}
    for cam, side in (("Cam1", "A"), ("Cam2", "B")):
        presence_name, capture_name = f"{cam}.json", f"capture-031/{cam}.json"
        ref = profile_file(presence_name)
        cap = profile_file(capture_name)
        assets.update((presence_name, capture_name))
        add_images(presence_name, "presence", ref)
        add_images(capture_name, "capture", cap)
        width = ref["working_width"]
        reference_path = contained_file(profiles, ref["reference"])
        gray = read_image(reference_path)
        height = round(gray.shape[0] / gray.shape[1] * width)
        ax, ay, aw, ah = ref["alignment"]["inspection_bounds"]
        anchor = [round(ax * width), round(ay * height), round(aw * width), round(ah * height)]
        roles = {"capture": [0, 0, width, height], "head_type": list(attachment.bounds[cam]),
                 "front_direction": anchor, **{name: item["box"] for name, item in ref["items"].items()}}
        slots[cam] = {"side": side, "frame_size": [width, height],
                      "alignment": {"method": "fixed", "anchors": [{"id": "bracket", "box": anchor}]},
                      "items": [_item(role, anchor, roles[role], side) for role in ITEMS]}
        legacy_slots[cam] = {"profile_camera": cam, "attachment_profile": presence_name,
                             "capture_profile": capture_name}
    hashes = {}
    sources = {name: contained_file(profiles, name) for name in sorted(assets)}
    for name, source in sources.items():
        with source.open("rb") as stream:
            hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    result = {
        "schema_version": 1, "model_id": "65", "part_id": "2-pole-stand", "version": 1, "driver": BRACKET_DRIVER,
        "labels": {"ko": "65인치", "zh": "65英寸"}, "part_labels": {"ko": "2 POLE STAND", "zh": "2 POLE STAND"},
        "parts": [], "acceptance": dict(DEFAULT_ACCEPTANCE), "slots": slots,
        "bracket": {"head_profile": head_name, "orientation_profile": orientation_name,
                    "slots": legacy_slots, "assets": hashes},
    }
    validate_recipe(result)
    output.mkdir(parents=True)
    for name, source in sources.items():
        destination = output / name
        destination.parent.mkdir(exist_ok=True)
        with source.open("rb") as reader, destination.open("xb") as writer:
            shutil.copyfileobj(reader, writer)
    recipe = output / "recipe.json"
    recipe.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return recipe


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    work = args.workspace
    print(migrate(work, args.output or work / "universal-034/recipes/65/2-pole-stand/v1"))


if __name__ == "__main__":
    main()
