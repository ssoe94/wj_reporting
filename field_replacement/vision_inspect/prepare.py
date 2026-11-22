"""Prepare a portable local camera profile from reviewed reference images."""

import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import cv2

from .inspector import Aligner, Inspector, ITEMS, load_settings, read_image


def _save_png(path, image):
    written, data = cv2.imencode(".png", image, (cv2.IMWRITE_PNG_COMPRESSION, 3))
    if not written:
        raise ValueError("could not encode prepared reference")
    with path.open("xb") as stream:
        stream.write(memoryview(data))


def prepare(config, reference_path, out, item_images=None):
    config, out = Path(config), Path(out)
    if out.exists() or not out.parent.is_dir():
        raise ValueError("choose a new output directory under an existing local directory")
    settings = load_settings(config)
    items = settings.get("items")
    if not isinstance(items, dict) or not items or not items.keys() <= ITEMS:
        raise ValueError("configure the items visible to this camera")
    item_images = item_images or {}
    if not item_images.keys() <= items.keys():
        raise ValueError("item image must match a configured item")
    for item in items.values():
        if not isinstance(item, dict):
            raise ValueError("invalid item settings")
        if "reference" in item:
            raise ValueError("provide item images through --item-image, not a profile reference path")

    reference = read_image(reference_path)
    aligner = Aligner(reference, settings)
    with TemporaryDirectory(prefix=".vision-profile-", dir=out.parent) as scratch:
        stage = Path(scratch)
        settings["reference"] = "reference.png"
        _save_png(stage / settings["reference"], aligner.reference)
        for name, path in item_images.items():
            matrix, status = aligner.align(read_image(path))
            if matrix is None:
                raise ValueError(f"{name} reference could not be aligned ({status['reason']})")
            item_ref = f"reference-{name}.png"
            settings["items"][name]["reference"] = item_ref
            _save_png(stage / item_ref, aligner.aligned)
        profile = stage / "profile.json"
        profile.write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        Inspector.from_file(profile)
        stage.rename(out)
    return out / "profile.json"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True, help="camera profile settings without image paths")
    parser.add_argument("--reference", type=Path, required=True, help="reviewed position-alignment reference")
    parser.add_argument("--item-image", action="append", default=[], metavar="ITEM=PATH",
                        help="an image reviewed as present for the given item")
    parser.add_argument("--output", type=Path, required=True, help="new local profile directory")
    args = parser.parse_args(argv)
    item_images = {}
    for mapping in args.item_image:
        name, separator, path = mapping.partition("=")
        if not separator or not path or name in item_images:
            parser.error("item image must be a distinct ITEM=PATH")
        item_images[name] = Path(path)
    try:
        cv2.setNumThreads(1)
        print(prepare(args.config, args.reference, args.output, item_images))
    except (ValueError, OSError, cv2.error) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
