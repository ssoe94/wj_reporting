"""Offline per-camera presence replay with separate calibration and evaluation rows."""

import argparse
from collections import Counter
import csv
from dataclasses import asdict
import json
from pathlib import Path
import re
from time import perf_counter_ns

import cv2

from .evaluate import ITEM_STATES, ITEMS, csv_rows, load_manifest, timings
from .inspector import read_image
from .presence import Assessment, PresenceProfile


SPLITS = ("calibration", "evaluation")
RESULT_COLUMNS = ("sample_id", "camera", "date", "split", "vendor_status",
                  "registered", "registration_status", "registration_reason", "registration_score",
                  "upper_valid", "center_valid", "lower_valid", "processing_ms", "decode_processing_ms")
ITEM_COLUMNS = ("sample_id", "camera", "date", "split", "vendor_status", "item_id",
                "status", "score", "reason", "crop_path")
SAMPLE_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")


def partition(path):
    parts = {}
    for line, row in csv_rows(path, ("sample_id", "date", "split")):
        sample = row["sample_id"]
        if not SAMPLE_ID.fullmatch(sample) or sample in parts or row["split"] not in SPLITS:
            raise ValueError(f"Invalid or duplicate split record on line {line}")
        parts[sample] = row["date"], row["split"]
    return parts


def write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as destination:
        writer = csv.DictWriter(destination, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def summarize(results, items):
    rows = {}
    for camera in ("all", "Cam1", "Cam2"):
        rows[camera] = {}
        for split in ("all", *SPLITS):
            def selected(row):
                return camera in ("all", row["camera"]) and split in ("all", row["split"])

            filtered = [row for row in results if selected(row)]
            filtered_items = [row for row in items if selected(row)]
            counts = Counter((row["item_id"], row["status"]) for row in filtered_items)
            failures = Counter(row["registration_reason"] for row in filtered if row["registration_status"] == "failed")
            partial = Counter(row["registration_reason"] for row in filtered if row["registration_status"] == "partial")
            coverage = {zone: sum(row[f"{zone}_valid"] for row in filtered) for zone in ("upper", "center", "lower")}
            rows[camera][split] = {
                "images": len(filtered),
                "registration_passed": sum(row["registered"] for row in filtered),
                "registration_failures": dict(sorted(failures.items())),
                "registration_partial": sum(partial.values()),
                "registration_partial_reasons": dict(sorted(partial.items())),
                "regions_aligned": coverage,
                "input_errors": failures["input_error"],
                "items": {item: {state: counts[item, state] for state in ITEM_STATES} for item in ITEMS},
                "processing_ms": timings([row["processing_ms"] for row in filtered if row["processing_ms"] is not None]),
                "registered_processing_ms": timings([row["processing_ms"] for row in filtered if row["registered"]]),
                "decode_processing_ms": timings([row["decode_processing_ms"] for row in filtered]),
            }
    return rows


def replay(workspace, manifest, split_file, profile_dir, output, scope, save_crops):
    workspace = workspace.resolve(strict=True)
    output = output.resolve()
    profile_dir = profile_dir.resolve(strict=True)
    if not output.is_relative_to(workspace) or not profile_dir.is_relative_to(workspace / "profiles"):
        raise ValueError("Profile and output must stay inside the local workspace and its profiles directory")
    samples = load_manifest(manifest)
    splits = partition(split_file)
    if {s.sample_id for s in samples} != set(splits):
        raise ValueError("Manifest and split ledger must contain identical sample IDs")
    profiles = {name: PresenceProfile(profile_dir / f"{name}.json") for name in {s.camera for s in samples}}
    if any(profile.camera != name for name, profile in profiles.items()):
        raise ValueError("Profile camera does not match filename")
    output.mkdir(parents=True)
    crop_dir = output / "crops"
    if save_crops:
        crop_dir.mkdir()
    results = []
    items = []
    vendor_candidates = []
    for sample in samples:
        date, split = splits[sample.sample_id]
        if scope not in ("all", split):
            continue
        base = {"sample_id": sample.sample_id, "camera": sample.camera, "date": date,
                "split": split, "vendor_status": sample.vendor_status}
        profile = profiles[sample.camera]
        start = perf_counter_ns()
        try:
            raw = read_image(sample.raw_path)
        except ValueError:
            matrix, diagnostics = None, {"reason": "input_error"}
            decisions = {key: Assessment("undetermined", None, "input_error") for key in ITEMS}
            elapsed = None
        else:
            decoded = perf_counter_ns()
            matrix, diagnostics, decisions = profile.inspect(raw)
            elapsed = round((perf_counter_ns() - decoded) / 1e6, 4)
        total = round((perf_counter_ns() - start) / 1e6, 4)
        coverage = {f"{zone}_valid": int(valid) for zone, valid in diagnostics["region_valid"].items()} if matrix is not None else {
            "upper_valid": 0, "center_valid": 0, "lower_valid": 0}
        full = all(coverage.values())
        registration = "full" if full else "partial" if matrix is not None else "failed"
        results.append({**base, "registered": int(full), "registration_status": registration,
                        "registration_reason": diagnostics["reason"], "registration_score": diagnostics.get("score", ""),
                        **coverage, "processing_ms": elapsed, "decode_processing_ms": total})
        crops = profile.crops(matrix, diagnostics) if save_crops else {}
        sample_items = []
        for key, assessment in decisions.items():
            row = {**base, "item_id": key, **asdict(assessment), "crop_path": ""}
            row["score"] = round(assessment.score, 4) if assessment.score is not None else ""
            if key in crops:
                path = crop_dir / f"{sample.sample_id}-{key}.png"
                if not cv2.imwrite(str(path), crops[key], [cv2.IMWRITE_PNG_COMPRESSION, 3]):
                    raise OSError("Cannot write crop")
                row["crop_path"] = path.relative_to(output).as_posix()
            items.append(row)
            sample_items.append(row)
        if sample.vendor_status == "NG" and all(row["status"] == "present" for row in sample_items):
            vendor_candidates.append({**base, "lowest_item_score": min(row["score"] for row in sample_items)})
    write_csv(output / "results.csv", RESULT_COLUMNS, results)
    write_csv(output / "item-results.csv", ITEM_COLUMNS, items)
    write_csv(output / "vendor-ng-all-present.csv",
              ("sample_id", "camera", "date", "split", "vendor_status", "lowest_item_score"),
              vendor_candidates)
    stats = summarize(results, items)
    summary = {
        "scope": scope,
        "cameras": stats,
        "vendor_ng_all_present": {camera: {split: sum(camera in ("all", row["camera"]) and
                                                      split in ("all", row["split"]) for row in vendor_candidates)
                                             for split in ("all", *SPLITS)}
                                  for camera in ("all", "Cam1", "Cam2")},
        "measurement": {"processing": "Registration, resize and item assessment; excludes decoding and output.",
                        "decode_processing": "Reading, decoding and processing; excludes output.",
                        "item_score": "State-specific visual support from 0 to 1, not a probability."},
    }
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                         encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("workspace", "manifest", "split", "profiles", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--scope", choices=("all", *SPLITS), default="all")
    parser.add_argument("--crops", action="store_true")
    args = parser.parse_args()
    cv2.setNumThreads(1)
    summary = replay(args.workspace, args.manifest, args.split, args.profiles, args.output, args.scope, args.crops)
    print(json.dumps({"images": summary["cameras"]["all"]["all"]["images"],
                      "registration_passed": summary["cameras"]["all"]["all"]["registration_passed"],
                      "vendor_ng_all_present": summary["vendor_ng_all_present"]["all"]["all"]}))


if __name__ == "__main__":
    main()
