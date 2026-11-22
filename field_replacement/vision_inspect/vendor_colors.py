"""Read vendor status glyphs from known local screenshot layouts."""

import argparse
from collections import Counter
import csv
from dataclasses import dataclass
import json
import math
from pathlib import Path

import cv2
import numpy as np

from .evaluate import load_manifest
from .inspector import load_reference


# Item IDs keep the requested positional table join. Only the label row has
# a confirmed physical-item mapping; the pad scope and type rows stay explicit.
ROW_MAP = (
    ("damper_1", "pad_scope_unverified"),
    ("label", "label_confirmed"),
    ("damper_2", "type_detection_unverified"),
)
FIELDS = (
    "sample_id", "camera", "item_id", "vendor_row", "vendor_row_text", "mapping",
    "row_name_source", "vendor_status", "confidence", "reason", "ok_score",
    "ng_score", "width", "height",
)
STATUS_CHANNEL = {"OK": 1, "NG": 2}


@dataclass(frozen=True)
class GlyphReading:
    status: str = ""
    confidence: float | None = None
    reason: str = ""
    ok_score: float | None = None
    ng_score: float | None = None


@dataclass(frozen=True)
class Layout:
    width: int
    height: int
    starts: tuple


def read_capture(path):
    if path is None:
        return None
    try:
        with path.open("rb") as stream:
            raw = stream.read(8 * 1024 ** 2 + 1)
        if len(raw) > 8 * 1024 ** 2 or not raw.startswith(b"\x89PNG\r\n\x1a\n"):
            return None
        return cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    except (OSError, cv2.error):
        return None


def glyph_score(image, template, status):
    channel = STATUS_CHANNEL[status]
    color = ((image[:, :, channel] >= 245) & (image[:, :, 0] <= 10)
             & (image[:, :, 3 - channel] <= 10))
    overlap = int(np.count_nonzero(color & template))
    if not overlap:
        return 0.0
    # Combining coverage and precision rejects both a stray stroke and an
    # unrelated filled region in the same color.
    return overlap / math.sqrt(np.count_nonzero(template) * np.count_nonzero(color))


class VendorGlyphReader:
    def __init__(self, templates, layouts, min_score, min_margin):
        self.templates = templates
        self.layouts = layouts
        self.min_score = min_score
        self.min_margin = min_margin

    @classmethod
    def load(cls, config_path):
        config = json.loads(config_path.read_text(encoding="utf-8"))
        if config.get("schema") != 1:
            raise ValueError("Unsupported vendor glyph profile")
        templates = {status: load_reference(config_path.parent, config["templates"][status]) > 0
                     for status in STATUS_CHANNEL}
        template_size = {template.shape for template in templates.values()}
        if len(template_size) != 1 or any(not 0 < template.sum() < template.size for template in templates.values()):
            raise ValueError("Invalid OK and NG glyph templates")
        glyph_h, glyph_w = next(iter(template_size))
        layouts = {}
        for row in config["layouts"]:
            width, height = row["width"], row["height"]
            if any(type(value) is not int or value < 1 for value in (width, height)):
                raise ValueError("Invalid screenshot dimensions")
            starts = tuple(tuple(pair) for pair in row["starts"])
            if len(starts) != len(ROW_MAP) or not all(
                len(pair) == 2 and all(type(value) is int for value in pair)
                and 0 <= pair[0] <= width - glyph_w and 0 <= pair[1] <= height - glyph_h
                for pair in starts
            ):
                raise ValueError("Invalid screenshot glyph positions")
            if any(bottom[1] - top[1] < 8 for top, bottom in zip(starts, starts[1:])):
                raise ValueError("Screenshot rows too close to separate")
            if (width, height) in layouts:
                raise ValueError("Duplicate screenshot size")
            layouts[width, height] = Layout(width, height, starts)
        thresholds = config["min_score"], config["min_margin"]
        if any(not isinstance(value, (float, int)) or not 0 < value < 1 for value in thresholds):
            raise ValueError("Invalid glyph acceptance thresholds")
        return cls(templates, layouts, *thresholds)

    def read(self, image):
        if image is None:
            return [GlyphReading(reason="missing_or_unreadable_capture")] * len(ROW_MAP)
        height, width = image.shape[:2]
        layout = self.layouts.get((width, height))
        if layout is None:
            return [GlyphReading(reason="unrecognized_capture_layout")] * len(ROW_MAP)
        output = []
        for n, (x, y) in enumerate(layout.starts):
            # Narrow layouts can overpaint the end of one row with the row
            # below. Score only the span before the next glyph starts.
            next_y = layout.starts[n + 1][1] if n + 1 < len(layout.starts) else height
            scores = {}
            for status, template in self.templates.items():
                h, w = template.shape
                span = min(next_y - y, h)
                scores[status] = glyph_score(image[y:y + span, x:x + w], template[:span], status)
            winner = max(scores, key=scores.get)
            score = scores[winner]
            margin = abs(scores["OK"] - scores["NG"])
            accepted = score >= self.min_score and margin >= self.min_margin
            output.append(GlyphReading(
                winner if accepted else "", score, "color_and_glyph_match" if accepted else "ambiguous_color_or_glyph",
                scores["OK"], scores["NG"],
            ))
        return output


def vendor_row_name(camera, row):
    return ("垫子检测", "标签检测", "A型检测" if camera == "Cam1" else "B型检测")[row]


def rows_for_sample(sample, reader):
    image = read_capture(sample.capture_path)
    h, w = image.shape[:2] if image is not None else ("", "")
    statuses = reader.read(image)
    for n, ((item, mapping), result) in enumerate(zip(ROW_MAP, statuses)):
        if result.status:
            name = vendor_row_name(sample.camera, n)
            source = "readable_wide_capture" if w >= 500 else "matching_row_position_same_camera"
        else:
            name, source = "", "not_inferred"
        yield {"sample_id": sample.sample_id, "camera": sample.camera, "item_id": item,
               "vendor_row": n + 1, "vendor_row_text": name, "mapping": mapping,
               "row_name_source": source, "vendor_status": result.status,
               "confidence": number(result.confidence), "reason": result.reason,
               "ok_score": number(result.ok_score), "ng_score": number(result.ng_score),
               "width": w, "height": h}


def number(value):
    return round(value, 4) if value is not None else ""


def summarize(rows):
    summary = {}
    for camera in ("Cam1", "Cam2", "all"):
        group = [row for row in rows if row["camera"] == camera or camera == "all"]
        per_row = {}
        for n, (_, mapping) in enumerate(ROW_MAP, 1):
            matching = [row for row in group if row["vendor_row"] == n]
            counts = Counter(row["vendor_status"] or "unresolved" for row in matching)
            resolved_scores = [row["confidence"] for row in matching if row["vendor_status"]]
            per_row[str(n)] = {"mapping": mapping, "counts": dict(counts),
                               "min_resolved_score": min(resolved_scores, default=None)}
        summary[camera] = per_row
    return {"rows": len(rows), "recognized_rows": sum(bool(row["vendor_status"]) for row in rows),
            "by_camera": summary}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("workspace", "profile", "manifest", "output"):
        parser.add_argument("--" + arg, required=True, type=Path)
    args = parser.parse_args()
    root = args.workspace.resolve(strict=True)
    config = args.profile.resolve(strict=True)
    output = args.output.resolve()
    if not config.is_relative_to(root) or not output.is_relative_to(root):
        raise ValueError("Vendor profiles and output must stay within the local workspace")
    reader = VendorGlyphReader.load(config)
    samples = load_manifest(args.manifest)
    rows = [row for sample in samples for row in rows_for_sample(sample, reader)]
    output.mkdir(parents=True, exist_ok=True)
    with (output / "vendor-items.csv").open("w", newline="", encoding="utf-8-sig") as target:
        writer = csv.DictWriter(target, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    final = summarize(rows)
    (output / "vendor-summary.json").write_text(json.dumps(final, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
