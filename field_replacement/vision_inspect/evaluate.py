"""Replay image folders against whole-image and independently reviewed item labels."""

import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
import sys


ITEMS = ("damper_1", "damper_2", "label")
DETERMINATE_ITEMS = ("present", "missing", "misplaced")
ITEM_STATES = DETERMINATE_ITEMS + ("undetermined",)
HUMAN_ITEM_STATES = ITEM_STATES + ("not_inspected",)
CAMERA_STATES = ("OK", "NG")
MANIFEST_COLUMNS = ("sample_id", "camera", "vendor_status", "raw_path")
HUMAN_COLUMNS = ("sample_id", "item_id", "human_status")
RESULT_COLUMNS = (
    "sample_id", "camera", "state", "profile_items", "human_scope_known_items",
    "vendor_status", "human_status", "decision", "reason", "timing_ms",
)
ITEM_COLUMNS = (
    "sample_id", "camera", "item_id", "state", "human_status", "status", "score", "reason",
)
MISMATCH_COLUMNS = ("sample_id", "camera", "scope", "item_id", "reference", "decision", "reason")


@dataclass(frozen=True)
class Sample:
    sample_id: str
    camera: str
    vendor_status: str
    raw_path: Path
    capture_path: Path | None = None


def camera_name(value):
    match = re.fullmatch(r"cam(?:era)?[ _-]*([1-9]\d*)", value.strip(), flags=re.IGNORECASE)
    if match is None:
        raise ValueError(f"Invalid camera label: {value!r}")
    return f"Cam{match[1]}"


def is_metadata(path):
    return any(part.startswith("._") for part in path.parts)


def csv_rows(path, required):
    with Path(path).open(encoding="utf-8-sig", newline="") as source:
        rows = csv.DictReader(source)
        if not set(required) <= set(rows.fieldnames or ()):
            raise ValueError(f"{Path(path).name} requires columns: {', '.join(required)}")
        for line_no, row in enumerate(rows, 2):
            if any(row[key] is None for key in required):
                raise ValueError(f"Incomplete CSV row {line_no} in {Path(path).name}")
            yield line_no, row


def load_manifest(path):
    path = Path(path)
    samples = []
    seen = set()
    for line_no, row in csv_rows(path, MANIFEST_COLUMNS):
        sample_id = row["sample_id"].strip()
        name = row["raw_path"].strip()
        if not sample_id or not name:
            raise ValueError(f"Missing sample_id or raw_path on manifest row {line_no}")
        raw = path.parent / name
        if is_metadata(raw):
            continue
        if sample_id in seen:
            raise ValueError(f"Duplicate manifest sample_id on row {line_no}: {sample_id}")
        seen.add(sample_id)
        vendor = row["vendor_status"].strip().upper()
        if vendor and vendor not in CAMERA_STATES:
            raise ValueError(f"Invalid vendor_status on manifest row {line_no}")
        capture_name = (row.get("capture_path") or "").strip()
        capture = path.parent / capture_name if capture_name else None
        if capture is not None and is_metadata(capture):
            capture = None
        samples.append(Sample(sample_id, camera_name(row["camera"]), vendor, raw, capture))
    return samples


def load_folder(root):
    """Replay raw BMP inputs. PNG captures are supporting files only."""
    root = Path(root)
    if not root.is_dir():
        raise ValueError("Replay root must be a directory")
    samples = []
    for raw in sorted(root.rglob("*")):
        if is_metadata(raw) or raw.suffix.lower() != ".bmp" or not raw.is_file():
            continue
        relative = raw.relative_to(root)
        cameras = set()
        ancestors = raw.parent.parts
        for part in ancestors:
            if re.fullmatch(r"cam(?:era)?[ _-]*[1-9]\d*", part, flags=re.IGNORECASE):
                cameras.add(camera_name(part))
        if len(cameras) != 1:
            raise ValueError(f"BMP path needs exactly one camera ancestor: {relative.as_posix()}")
        verdicts = {part.upper() for part in ancestors if part.upper() in CAMERA_STATES}
        vendor = next(iter(verdicts)) if len(verdicts) == 1 else ""
        capture = next((candidate for candidate in (raw.with_suffix(".png"), raw.with_suffix(".PNG"))
                        if candidate.is_file()), None)
        samples.append(Sample(relative.as_posix(), cameras.pop(), vendor, raw, capture))
    return samples


def load_human(path):
    """The human_status column is the only item reference."""
    labels = {}
    for line_no, row in csv_rows(path, HUMAN_COLUMNS):
        status = row["human_status"].strip().lower()
        if not status:
            continue
        sample_id = row["sample_id"].strip()
        item_id = row["item_id"].strip().lower()
        if not sample_id or item_id not in ITEMS or status not in HUMAN_ITEM_STATES:
            raise ValueError(f"Invalid human review on row {line_no}")
        key = (sample_id, item_id)
        if key in labels:
            raise ValueError(f"Duplicate human review on row {line_no}: {sample_id}/{item_id}")
        labels[key] = status
    return labels


def human_camera_status(statuses):
    if any(status in ("missing", "misplaced") for status in statuses):
        return "NG"
    if statuses and all(status == "present" for status in statuses):
        return "OK"
    return ""


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def timings(values):
    ordered = sorted(values)

    def percentile(percent):
        if not ordered:
            return None
        index = (len(ordered) - 1) * percent
        lower, upper = math.floor(index), math.ceil(index)
        return round(ordered[lower] + (ordered[upper] - ordered[lower]) * (index - lower), 4)

    return {
        "count": len(ordered),
        "p50": percentile(0.5),
        "p90": percentile(0.9),
        "p95": percentile(0.95),
        "p99": percentile(0.99),
        "max": percentile(1),
        "over_100_ms": sum(value > 100 for value in ordered),
    }


def camera_comparison(rows, field):
    labeled = [row for row in rows if row[field] in CAMERA_STATES]
    compared = [row for row in labeled if row["state"] == "inspected"]
    matched = sum(row["decision"] == row[field] for row in compared)
    reference_ok = sum(row[field] == "OK" for row in compared)
    reference_ng = len(compared) - reference_ok
    ok_as_ng = sum(row[field] == "OK" and row["decision"] == "NG" for row in compared)
    ng_as_ok = sum(row[field] == "NG" and row["decision"] == "OK" for row in compared)
    return {
        "labeled": len(labeled),
        "compared": len(compared),
        "matched": matched,
        "mismatched": len(compared) - matched,
        "reference_ok_in_input": sum(row[field] == "OK" for row in labeled),
        "reference_ok_compared": reference_ok,
        "reference_ng_compared": reference_ng,
        "reference_ok_predicted_ng": ok_as_ng,
        "reference_ng_predicted_ok": ng_as_ok,
        "exact_agreement": ratio(matched, len(compared)),
        "ok_disagreement_rate": ratio(ok_as_ng, reference_ok),
        "ng_disagreement_rate": ratio(ng_as_ok, reference_ng),
    }


def item_comparison(rows):
    human = Counter(row["human_status"] for row in rows)
    model = Counter(row["status"] for row in rows)
    states = Counter(row["state"] for row in rows)
    compared = [row for row in rows if row["state"] == "inspected" and row["human_status"] in DETERMINATE_ITEMS]
    matched = sum(row["status"] == row["human_status"] for row in compared)
    return {
        "human_status_counts": {key: human[key] for key in HUMAN_ITEM_STATES},
        "human_unreviewed": human[""],
        "model_status_counts": {key: model[key] for key in ITEM_STATES},
        "not_measured_by_reason": {key: states[key] for key in ("missing_profile", "input_error", "item_not_configured")},
        "human_present_compared": sum(row["human_status"] == "present" for row in compared),
        "compared": len(compared),
        "matched": matched,
        "mismatched": len(compared) - matched,
        "model_undetermined_among_compared": sum(row["status"] == "undetermined" for row in compared),
        "exact_agreement": ratio(matched, len(compared)),
    }


def summarize(results, item_rows, scopes):
    by_camera = defaultdict(list)
    items_by_camera = defaultdict(list)
    for row in results:
        by_camera[row["camera"]].append(row)
    for row in item_rows:
        items_by_camera[row["camera"]].append(row)

    def stats(rows, items):
        states = Counter(row["state"] for row in rows)
        return {
            "samples": len(rows),
            "inspected": states["inspected"],
            "not_tested_missing_profile": states["missing_profile"],
            "input_errors": states["input_error"],
            "vendor": camera_comparison(rows, "vendor_status"),
            "human": camera_comparison(rows, "human_status"),
            "items": {name: item_comparison([row for row in items if row["item_id"] == name]) for name in ITEMS},
            "timing_ms": timings(row["timing_ms"] for row in rows if row["state"] == "inspected"),
        }

    return {
        "overall": stats(results, item_rows),
        "cameras": {camera: {"profile_provided": camera in scopes,
                              "profile_items": list(scopes.get(camera, ())),
                              **stats(rows, items_by_camera[camera])}
                    for camera, rows in sorted(by_camera.items())},
        "interpretation": {
            "vendor": "Whole-image folder/manifest labels only, compared with the configured camera scope. Agreement does not establish accuracy where scopes differ.",
            "human": "Only the explicit camera profile items are considered. Any missing or misplaced item supports NG; OK requires every configured item to be independently reviewed as present. No camera aggregate is inferred without a profile.",
            "items": "Only configured, inspected items with a determinate human label are compared. Vendor and provisional labels are excluded.",
            "undetermined": "Model undetermined counts separately and disagrees with determinate item references.",
            "timing": "Inspector processing only, excluding image decode and report output.",
            "false_positive_rate": "Formal over-rejection measurement requires a representative set of independently verified whole-image OK originals. An OK disagreement rate is null when its compared OK denominator is zero.",
        },
    }


def evaluate(samples, profiles, human, *, read_image):
    """Evaluate one raw image at a time, retaining report metadata only."""
    results = []
    items = []
    mismatches = []
    sample_ids = set()
    scopes = {}
    for camera, inspector in profiles.items():
        if camera_name(inspector.camera) != camera:
            raise ValueError(f"Inspector camera disagrees with profile selection {camera}")
        if not inspector.items or not inspector.items.keys() <= set(ITEMS):
            raise ValueError(f"Invalid profile item scope for {camera}")
        scopes[camera] = tuple(item for item in ITEMS if item in inspector.items)

    for sample in samples:
        sample_ids.add(sample.sample_id)
        ratings = {item: human.get((sample.sample_id, item), "") for item in ITEMS}
        scope = scopes.get(sample.camera, ())
        scoped_ratings = tuple(ratings[item] for item in scope)
        frame = {
            "sample_id": sample.sample_id, "camera": sample.camera, "state": "missing_profile",
            "profile_items": "|".join(scope),
            "human_scope_known_items": sum(rating in DETERMINATE_ITEMS for rating in scoped_ratings),
            "vendor_status": sample.vendor_status, "human_status": human_camera_status(scoped_ratings),
            "decision": "", "reason": "profile_missing", "timing_ms": "",
        }
        measurement = {}
        if sample.camera in profiles:
            try:
                image = read_image(sample.raw_path)
            except (OSError, ValueError):
                frame.update(state="input_error", reason="image_read_failed")
            else:
                measurement = profiles[sample.camera].inspect(image)
                del image
                if camera_name(measurement["camera"]) != sample.camera:
                    raise ValueError(f"Inspector camera disagrees with profile selection {sample.camera}")
                elapsed = float(measurement["timing_ms"])
                if not math.isfinite(elapsed) or elapsed < 0 or measurement["decision"] not in CAMERA_STATES:
                    raise ValueError("Inspector returned an invalid decision or processing time")
                frame.update(state="inspected", decision=measurement["decision"], reason=measurement["reason"],
                             timing_ms=elapsed)
        results.append(frame)
        key = {"sample_id": sample.sample_id, "camera": sample.camera}
        for reference in ("vendor", "human"):
            label = frame[f"{reference}_status"]
            if frame["state"] == "inspected" and label in CAMERA_STATES and label != frame["decision"]:
                mismatches.append(dict(key, scope=reference, item_id="", reference=label,
                                       decision=frame["decision"], reason=frame["reason"]))
        for item, rating in ratings.items():
            state = frame["state"] if not scope or item in scope else "item_not_configured"
            row = dict(key, item_id=item, state=state, human_status=rating, status="", score=None, reason="")
            if state == "inspected":
                finding = measurement.get("items", {}).get(item, {})
                status = finding.get("status", "undetermined")
                if status not in ITEM_STATES:
                    raise ValueError(f"Inspector returned an invalid status for {item}")
                row.update(status=status, score=finding.get("score"), reason=finding.get("reason", "item_not_measured"))
            items.append(row)
            if state == "inspected" and rating in DETERMINATE_ITEMS and rating != row["status"]:
                mismatches.append(dict(key, scope="human_item", item_id=item, reference=rating,
                                       decision=row["status"], reason=row["reason"]))

    summary = summarize(results, items, scopes)
    summary["human_reviews_ignored_outside_input"] = sum(sample_id not in sample_ids for sample_id, _ in human)
    return summary, results, items, mismatches


def write_reports(output, evaluation):
    summary, results, items, mismatches = evaluation
    output.mkdir(parents=True, exist_ok=True)
    for name, columns, rows in (
        ("results.csv", RESULT_COLUMNS, results),
        ("item-results.csv", ITEM_COLUMNS, items),
        ("mismatches.csv", MISMATCH_COLUMNS, mismatches),
    ):
        with (output / name).open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, columns)
            writer.writeheader()
            writer.writerows(rows)
    (output / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--manifest", type=Path, help="CSV with sample IDs, cameras, labels, and raw paths")
    source.add_argument("--root", type=Path, help="Raw BMP tree; expects explicit Cam1/Cam2 and optional OK/NG folders")
    parser.add_argument("--profile", action="append", default=[], metavar="CAMERA=FILE")
    parser.add_argument("--human", type=Path, help="Optional CSV with independent human status per item")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)

    import cv2

    from .inspector import Inspector, read_image

    try:
        cv2.setNumThreads(1)
        samples = load_manifest(args.manifest) if args.manifest is not None else load_folder(args.root)
        human = load_human(args.human) if args.human is not None else {}
        profiles = {}
        for pair in args.profile:
            label, sep, filename = pair.partition("=")
            if not sep or not filename.strip():
                raise ValueError("Expected --profile CAMERA=FILE")
            camera = camera_name(label)
            if camera in profiles:
                raise ValueError(f"Duplicate profile for {camera}")
            profiles[camera] = Inspector.from_file(Path(filename))
        evaluation = evaluate(samples, profiles, human, read_image=read_image)
        # On macOS GCD the getter reports pool capacity even with serial parallel_for.
        evaluation[0]["opencv_threads"] = {
            "requested": 1, "backend_reported_value": cv2.getNumThreads(),
        }
        write_reports(args.output, evaluation)
    except (OSError, ValueError) as exc:
        print(f"Replay error: {exc}", file=sys.stderr)
        return 2
    counts = evaluation[0]["overall"]
    print(f"Replay: {counts['inspected']}/{counts['samples']} inspected, "
          f"{counts['not_tested_missing_profile']} without profile, {counts['input_errors']} unreadable")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
