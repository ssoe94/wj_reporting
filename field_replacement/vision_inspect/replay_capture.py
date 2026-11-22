"""Replay camera images through the validity gate and item inspection."""

import argparse
from collections import Counter
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
from time import perf_counter_ns

import cv2

from .capture_validity import CAPTURE_STATES, CaptureCheck, CaptureGate
from .evaluate import ITEMS, load_manifest, timings
from .inspector import read_image
from .presence import Assessment, PresenceProfile
from .replay_presence import SAMPLE_ID, partition, write_csv


STAGES = ("precheck_ms", "coarse_ms", "refine_ms", "warp_ms", "alignment_ms", "confirm_ms", "item_ms",
          "processing_ms", "decode_processing_ms")
RESULT_COLUMNS = ("sample_id", "camera", "date", "split", "vendor_image_status", "raw_path",
                  "validity", "validity_reason", "foreground_components", "bright_area",
                  "registration_reason", *STAGES)
ITEM_COLUMNS = ("sample_id", "camera", "date", "split", "vendor_image_status", "validity",
                "item_id", "status", "score", "reason", "crop_path")


def elapsed(start):
    return (perf_counter_ns() - start) / 1e6


def run_gate(profile, gate, frame):
    start = perf_counter_ns()
    first = gate.precheck(frame)
    measures = {"precheck_ms": elapsed(start)}
    matrix, registration = None, {"reason": "not_run"}
    capture = first
    if first.state == "pending":
        start = perf_counter_ns()
        matrix, registration = profile.aligner.align(frame)
        measures["alignment_ms"] = elapsed(start)
        for key in ("coarse_ms", "refine_ms", "warp_ms"):
            if key in registration:
                measures[key] = registration[key]
        start = perf_counter_ns()
        reasons = (profile.exclusion_reason(matrix, registration, key, item.box)
                   for key, item in profile.items.items())
        capture = gate.confirm(first, registration, all(reason is None for reason in reasons))
        measures["confirm_ms"] = elapsed(start)

    if capture.state == "normal":
        start = perf_counter_ns()
        assessments = profile.assess_aligned(matrix, registration)
        measures["item_ms"] = elapsed(start)
    else:
        assessments = {key: Assessment("undetermined", None, f"capture_invalid_{capture.state}")
                       for key in ITEMS}
    return capture, matrix, registration, assessments, measures


@dataclass
class FrameInspection:
    capture: CaptureCheck
    matrix: object
    registration: dict
    assessments: dict
    observed: dict
    head: object = None
    head_crop: object = None
    direction: object = None
    prior_validity: str = ""


def inspect_capture(profile, gate, raw, head_profile=None, recovery=None, direction=None):
    start = perf_counter_ns()
    frame = raw
    width, height = profile.aligner.size
    if head_profile and raw.shape == (height * 2, width * 2):
        frame = cv2.resize(raw, (width, height), interpolation=cv2.INTER_AREA)
    resize_ms = elapsed(start) if frame is not raw else None
    capture, matrix, registration, assessed, observed = run_gate(profile, gate, frame)
    if resize_ms is not None:
        observed["frame_resize_ms"] = resize_ms

    head, patch = None, None
    recovered = None
    if recovery and recovery.eligible(capture, registration):
        retry_start = perf_counter_ns()
        recovered = recovery.recover(capture, registration, frame)
        observed["type_recovery_ms"] = elapsed(retry_start)
    if recovered is not None:
        capture, matrix, registration = recovered.capture, recovered.matrix, recovered.registration
        item_start = perf_counter_ns()
        assessed = profile.assess_aligned(matrix, registration)
        observed["item_ms"] = elapsed(item_start)
        head, patch = recovered.decision, recovered.patch

    prior = capture.state
    direction_decision = None
    if direction:
        direction_start = perf_counter_ns()
        capture, direction_decision = direction.assess(capture, matrix, registration)
        if direction_decision.orientation_status != "not_inspected":
            observed["orientation_ms"] = elapsed(direction_start)
        if capture.state == "framed":
            assessed = {key: Assessment("undetermined", None, "orientation_gate_without_item_pose")
                        for key in ITEMS}
    if head_profile and recovered is None:
        type_start = perf_counter_ns()
        head, patch = head_profile.inspect(profile.camera, capture.state, matrix, profile.aligner)
        if capture.state == "normal":
            observed["type_ms"] = elapsed(type_start)

    observed["processing_ms"] = elapsed(start)
    return FrameInspection(capture, matrix, registration, assessed, observed, head, patch,
                           direction_decision, prior)


def summarize(results, item_rows, *, head_type=False, orientation=False):
    stages = STAGES + (("frame_resize_ms", "type_ms", "type_recovery_ms") if head_type else ())
    states = CAPTURE_STATES
    if orientation:
        stages += ("orientation_ms",)
        states += ("framed",)
    summary = {}
    for camera in ("all", "Cam1", "Cam2"):
        rows = [row for row in results if camera in ("all", row["camera"])]
        normal = [row for row in rows if row["validity"] == "normal"]
        ng = [row for row in rows if row["vendor_image_status"] == "NG"]
        counts = Counter(row["validity"] for row in rows)
        reasons = Counter((row["validity"], row["validity_reason"]) for row in rows)
        items = Counter((row["item_id"], row["status"]) for row in item_rows if
                        row["validity"] == "normal" and camera in ("all", row["camera"]))
        summary[camera] = {
            "images": len(rows),
            "vendor_ng_images": len(ng),
            "vendor_ng_invalid_images": sum(r["validity"] not in {"normal", "framed"} for r in ng),
            "validity": {state: counts[state] for state in states},
            "validity_reasons": {state: {reason: n for (label, reason), n in sorted(reasons.items())
                                         if label == state} for state in states},
            "normal_items": {key: {state: items[key, state] for state in ("present", "missing", "misplaced", "undetermined")}
                             for key in ITEMS},
            "timing": {stage: timings([row[stage] for row in rows if stage in row]) for stage in stages},
            "normal_timing": {stage: timings([row[stage] for row in normal if stage in row]) for stage in stages},
        }
    return summary


def replay(workspace, manifest, split_file, profile_dir, output, engine, save_crops, *,
           head_type=False, orientation=False):
    head_type = head_type or orientation
    workspace = workspace.resolve(strict=True)
    output = output.resolve()
    profile_dir = profile_dir.resolve(strict=True)
    if not output.is_relative_to(workspace) or not profile_dir.is_relative_to(workspace / "profiles"):
        raise ValueError("Profile and outputs must stay within the local workspace")
    if engine == "fast":
        from .fast_alignment import FastBracketAligner
        aligner_class = FastBracketAligner
    else:
        aligner_class = None
    samples = load_manifest(manifest)
    type_replay = None
    recovery = {}
    if head_type:
        from .type_replay import TypeReplay, inspection_result
        type_replay = TypeReplay(workspace, samples)
    split = partition(split_file)
    if {sample.sample_id for sample in samples} != set(split):
        raise ValueError("Manifest and split ledger must contain identical sample IDs")
    cameras = {sample.camera for sample in samples}
    profiles = {camera: PresenceProfile(profile_dir / f"{camera}.json", aligner_class) for camera in cameras}
    if any(name != profile.camera for name, profile in profiles.items()):
        raise ValueError("Profile camera does not match filename")
    if type_replay and engine == "fast":
        from .type_recovery import TypePoseRecovery
        recovery = {camera: TypePoseRecovery(camera, profile, type_replay.profile)
                    for camera, profile in profiles.items()}
    direction_replay = None
    if orientation:
        from .direction_gate import DirectionReplay
        direction_replay = DirectionReplay(workspace, profiles, type_replay.profile)
    gates = {camera: CaptureGate.from_path(profile_dir / "capture-031" / f"{camera}.json") for camera in cameras}
    output.mkdir(parents=True, exist_ok=True)
    crop_dir = output / "crops"
    if save_crops:
        crop_dir.mkdir(exist_ok=True)

    results = []
    items = []
    for sample in samples:
        if SAMPLE_ID.fullmatch(sample.sample_id) is None:
            raise ValueError("Unsafe sample ID")
        date, split_name = split[sample.sample_id]
        base = {"sample_id": sample.sample_id, "camera": sample.camera, "date": date,
                "split": split_name, "vendor_image_status": sample.vendor_status}
        profile = profiles[sample.camera]
        decode_start = perf_counter_ns()
        try:
            raw = read_image(sample.raw_path)
        except ValueError:
            capture = CaptureCheck("abnormal", "image_decode_failed")
            matrix, registration = None, {"reason": "not_run"}
            assessed = {key: Assessment("undetermined", None, "capture_invalid_abnormal") for key in ITEMS}
            run = FrameInspection(capture, matrix, registration, assessed, {}, prior_validity=capture.state)
            if type_replay:
                run.head, run.head_crop = type_replay.profile.inspect(sample.camera, capture.state, None, profile.aligner)
            if direction_replay:
                _, run.direction = direction_replay.gates[sample.camera].assess(capture, None, registration)
        else:
            run = inspect_capture(profile, gates[sample.camera], raw,
                                  type_replay.profile if type_replay else None, recovery.get(sample.camera),
                                  direction_replay.gates[sample.camera] if direction_replay else None)
        run.observed["decode_processing_ms"] = elapsed(decode_start)
        capture, matrix, registration, assessed, observed = (
            run.capture, run.matrix, run.registration, run.assessments, run.observed)
        extra = {}
        if type_replay:
            type_replay.record(base, capture.state, run.head, run.head_crop, output, save_crops)
            direction_status = run.direction.orientation_status if direction_replay else None
            extra = {"inspection_result": inspection_result(capture.state, assessed, run.head.type_result,
                                                             direction_status),
                     "type_pose_source": "mirrored" if registration.get("source_is_mirrored") else ""}
        if direction_replay:
            direction_replay.record(base, capture, run.prior_validity, run.direction)
            extra.update(prior_validity=run.prior_validity, orientation_status=run.direction.orientation_status,
                         orientation_reason=run.direction.orientation_reason)
        results.append({**base, "raw_path": os.path.relpath(sample.raw_path.resolve(), output),
                        "validity": capture.state, "validity_reason": capture.reason,
                        "foreground_components": capture.support, "bright_area": capture.bright_area,
                        "registration_reason": registration["reason"], **extra,
                        **{stage: round(value, 4) for stage, value in observed.items()}})
        crops = profile.crops(matrix, registration) if save_crops and capture.state == "normal" else {}
        for key, result in assessed.items():
            row = {**base, "validity": capture.state, "item_id": key, **asdict(result), "crop_path": ""}
            row["score"] = round(result.score, 4) if result.score is not None else ""
            if key in crops:
                path = crop_dir / f"{sample.sample_id}-{key}.png"
                if not cv2.imwrite(str(path), crops[key], [cv2.IMWRITE_PNG_COMPRESSION, 3]):
                    raise OSError("Cannot write crop")
                row["crop_path"] = path.relative_to(output).as_posix()
            items.append(row)
    fields = RESULT_COLUMNS + (("inspection_result", "type_pose_source", "frame_resize_ms", "type_ms", "type_recovery_ms") if type_replay else ())
    if direction_replay:
        fields += ("prior_validity", "orientation_status", "orientation_reason", "orientation_ms")
        direction_replay.write(output)
    write_csv(output / "results.csv", fields, results)
    write_csv(output / "item-results.csv", ITEM_COLUMNS, items)
    if type_replay:
        type_replay.write(output)
    summary = {
        "engine": engine, "opencv_threads": cv2.getNumThreads(),
        "cameras": summarize(results, items, head_type=head_type, orientation=orientation),
        "timing_note": "Processing excludes file read/decode and outputs; sub-stage percentiles are not additive.",
    }
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--engine", choices=("fast", "legacy"), default="fast")
    parser.add_argument("--crops", action="store_true")
    parser.add_argument("--head-type", action="store_true", help="Also run the A/B head check")
    parser.add_argument("--orientation", action="store_true", help="Require front/up direction proof")
    args = parser.parse_args()
    cv2.setNumThreads(1)
    work = args.workspace
    profiles = work / "profiles"
    default_directory = "replay-033" if args.orientation else "replay-032" if args.head_type else "replay-031"
    summary = replay(work, work / "data/samples.csv", profiles / "split-030.csv", profiles,
                     args.output or work / default_directory, args.engine, args.crops,
                     head_type=args.head_type, orientation=args.orientation)
    print(json.dumps(summary["cameras"]["all"]["validity"]))


if __name__ == "__main__":
    main()
