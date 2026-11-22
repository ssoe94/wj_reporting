"""Compare 65 v1 to the archived 033 decisions and measure the recipe dispatch."""

import argparse
from collections import Counter
import csv
import json
from pathlib import Path

import cv2

from field_replacement.vision_inspect.evaluate import load_manifest, timings
from field_replacement.vision_inspect.inspector import read_image
from field_replacement.vision_inspect.replay_presence import write_csv

from .engine import Engine
from .recipe import RecipeError, digest, display_name


def _rows(path, columns):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return {tuple(r[k] for k in columns): r for r in csv.DictReader(stream)}


def _scalar(value, precision):
    return "" if value is None else str(round(value, precision))


def compare(workspace, recipe_path, output):
    workspace, recipe_path, output = workspace.resolve(strict=True), recipe_path.resolve(strict=True), output.resolve()
    if not recipe_path.is_relative_to(workspace) or not output.is_relative_to(workspace):
        raise RecipeError("Comparison inputs and outputs must remain local to the task workspace")
    archive = workspace / "replay-033"
    baseline = _rows(archive / "results.csv", ("sample_id",))
    prior_item = _rows(archive / "item-results.csv", ("sample_id", "item_id"))
    prior_type = _rows(archive / "type-results.csv", ("sample_id",))
    prior_direction = _rows(archive / "orientation-results.csv", ("sample_id",))
    recipe = json.loads(recipe_path.read_text())
    cv2.setNumThreads(1)
    engine = Engine(recipe, recipe_path.parent)
    samples = load_manifest(workspace / "data/samples.csv")
    ids = {(s.sample_id,) for s in samples}
    if len(ids) != 219 or any(ids != set(table) for table in (baseline, prior_type, prior_direction)) or len(prior_item) != 657:
        raise RecipeError("The baseline must contain 219 photos and 657 attachment decisions")
    results, differences = [], []
    for sample in samples:
        sid, camera = sample.sample_id, sample.camera
        value = engine.evaluate(camera, read_image(sample.raw_path))
        trace = value["trace"]
        before, bt, bd = baseline[sid,], prior_type[sid,], prior_direction[sid,]
        direction = trace["direction"]
        pairs = {
            "overall": (before["inspection_result"], value["overall"]),
            "capture.state": (before["validity"], trace["capture"]),
            "capture.reason": (before["validity_reason"], trace["capture_reason"]),
            "capture.prior": (before["prior_validity"], trace["prior_validity"]),
            "registration.reason": (before["registration_reason"], trace["registration_reason"]),
            "direction.status": (bd["orientation_status"], direction["orientation_status"]),
            "direction.evidence": (bd["orientation_evidence"], direction["orientation_evidence"]),
            "direction.reason": (bd["orientation_reason"], direction["orientation_reason"]),
            "direction.geometry": (bd["geometry"], direction["geometry"]),
            "direction.angle": (bd["rotation_deg"], "" if direction["rotation_deg"] is None else str(direction["rotation_deg"])),
            "direction.features": (json.loads(bd["orientation_features"]), direction["features"]),
        }
        for key, item in trace["items"].items():
            old = prior_item[sid, key]
            pairs[f"{key}.status"] = old["status"], item["status"]
            pairs[f"{key}.reason"] = old["reason"], item["reason"]
            pairs[f"{key}.score"] = old["score"], _scalar(item["score"], 4)
        for key, after in trace["head"].items():
            pairs[f"head.{key}"] = bt[key], _scalar(after, 5) if key.startswith("score") or key == "margin" else after
        for field, (old, after) in pairs.items():
            if old != after:
                differences.append({"sample_id": sid, "field": field, "baseline": old, "engine": after})
        results.append({"sample_id": sid, "camera": camera, "overall": value["overall"],
                        "capture": trace["capture"], "elapsed_ms": round(value["elapsed_ms"], 5)})
    output.mkdir(parents=True, exist_ok=True)
    write_csv(output / "results.csv", ("sample_id", "camera", "overall", "capture", "elapsed_ms"), results)
    write_csv(output / "differences.csv", ("sample_id", "field", "baseline", "engine"), differences)
    summary = {"photos": len(results), "different_values": len(differences),
               "different_photos": len({row["sample_id"] for row in differences}),
               "display_name": display_name(engine.recipe), "model_id": engine.model_id, "part_id": engine.part_id,
               "recipe_version": engine.version, "sha256": digest(recipe),
               "overall_counts": dict(Counter(row["overall"] for row in results)),
               "timing": {label: timings([row["elapsed_ms"] for row in results
                                           if label in ("all", row["camera"])])
                          for label in ("all", "Cam1", "Cam2")},
               "normal_timing": timings([row["elapsed_ms"] for row in results if row["capture"] == "normal"]),
               "timing_scope": "Decode and recipe loading excluded; recipe, localization and all checks included."}
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--recipe", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    work = args.workspace
    summary = compare(work, args.recipe or work / "universal-034/recipes/65/2-pole-stand/v1/recipe.json",
                      args.output or work / "universal-034/regression-65")
    print(json.dumps(summary, ensure_ascii=False))
    return 1 if summary["different_values"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
