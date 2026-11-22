"""Record the fourth item and compare it with the vendor's A/B inspection row."""

from collections import Counter
from dataclasses import asdict
import json

import cv2

from .evaluate import csv_rows
from .head_type import HeadTypeProfile
from .replay_presence import write_csv


TYPE_RESULT_COLUMNS = (
    "sample_id", "camera", "date", "split", "validity", "expected_type", "actual_type", "type_result",
    "score_a", "score_b", "margin", "type_reason", "vendor_type_status", "vendor_type_text",
    "vendor_type_score", "comparison", "crop_path",
)
TYPE_RESULTS = ("OK", "NG", "undetermined", "not_inspected")


def inspection_result(validity, assessment, type_result, orientation_status=None):
    if validity == "framed" and orientation_status == "NG":
        return "NG"
    if validity != "normal":
        return "retake"
    if orientation_status not in {None, "OK"} or type_result == "NG" or any(item.status in {"missing", "misplaced"} for item in assessment.values()):
        return "NG"
    if type_result == "OK" and all(item.status == "present" for item in assessment.values()):
        return "OK"
    return "undetermined"


def comparison(validity, our, vendor):
    if validity == "framed":
        return "orientation_without_item_pose"
    if validity != "normal" or our == "not_inspected":
        return "capture_invalid"
    if our == "undetermined":
        return "our_unresolved"
    if not vendor:
        return "vendor_unreadable"
    if vendor == our:
        return "agree_ok" if our == "OK" else "agree_ng"
    return "vendor_only_ng" if vendor == "NG" else "our_only_ng"


class TypeReplay:
    """Offline outputs for one head profile and its vendor comparison source."""

    def __init__(self, workspace, samples):
        self.profile = HeadTypeProfile.from_path(workspace / "profiles/type-032/profile.json")
        path = workspace / "vendor-031/vendor-items.csv"
        self.vendor = {}
        columns = ("sample_id", "camera", "vendor_row", "vendor_status", "vendor_row_text", "confidence")
        for line, row in csv_rows(path, columns):
            if row["vendor_row"] != "3":
                continue
            sid = row["sample_id"]
            if sid in self.vendor or row["vendor_status"] not in ("OK", "NG", ""):
                raise ValueError(f"Invalid or duplicate vendor type row on line {line}")
            self.vendor[sid] = row
        if set(self.vendor) != {s.sample_id for s in samples} or any(
                self.vendor[s.sample_id]["camera"] != s.camera for s in samples):
            raise ValueError("Vendor type ledger does not match the replay manifest")
        self.rows = []

    def record(self, base, validity, decision, patch, output, save_crops):
        vendor = self.vendor[base["sample_id"]]
        row = {key: base[key] for key in ("sample_id", "camera", "date", "split")}
        row.update(validity=validity, **asdict(decision), vendor_type_status=vendor["vendor_status"],
                   vendor_type_text=vendor["vendor_row_text"], vendor_type_score=vendor["confidence"],
                   comparison=comparison(validity, decision.type_result, vendor["vendor_status"]), crop_path="")
        for score in ("score_a", "score_b", "margin"):
            if row[score] is not None:
                row[score] = round(row[score], 5)
        if patch is not None and save_crops:
            crop_dir = output / "head-crops"
            crop_dir.mkdir(exist_ok=True)
            path = crop_dir / f"{base['sample_id']}-head.png"
            if not cv2.imwrite(str(path), patch, [cv2.IMWRITE_PNG_COMPRESSION, 3]):
                raise OSError("Cannot write head crop")
            row["crop_path"] = path.relative_to(output).as_posix()
        self.rows.append(row)

    def write(self, output):
        write_csv(output / "type-results.csv", TYPE_RESULT_COLUMNS, self.rows)
        summary = {}
        for camera in ("all", "Cam1", "Cam2"):
            summary[camera] = {}
            for split in ("all", "calibration", "evaluation"):
                selected = [r for r in self.rows if camera in ("all", r["camera"]) and split in ("all", r["split"])]
                normal = [r for r in selected if r["validity"] == "normal"]
                counts = Counter(r["type_result"] for r in selected)
                vendor = Counter((r["vendor_type_status"] or "unreadable", r["type_result"]) for r in normal)
                summary[camera][split] = {
                    "photos": len(selected),
                    "normal": len(normal),
                    "results": {key: counts[key] for key in TYPE_RESULTS},
                    "shapes": dict(Counter(r["actual_type"] for r in normal if r["actual_type"])),
                    "comparison": dict(Counter(r["comparison"] for r in normal)),
                    "normal_vendor_type": {v: {state: vendor[v, state] for state in TYPE_RESULTS}
                                           for v in ("OK", "NG", "unreadable")},
                }
        (output / "type-summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        return summary
