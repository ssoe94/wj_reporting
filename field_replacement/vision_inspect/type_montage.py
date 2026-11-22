"""Render side-by-side local comparisons of the vendor's A/B checks."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from html import escape
import json
import math
from pathlib import Path

import cv2
import numpy as np

from .evaluate import csv_rows
from .montage import CANVAS, CAPTURE_LABELS, INK, MATTE, PAPER, header
from .review import PNG_LIMIT, _crop_on_card, _text, local_path, read_crop


CAMERAS = {"Cam1": "A", "Cam2": "B"}
VENDOR_STATES = {"OK": ("OK", (91, 110, 37)), "NG": ("NG", (52, 75, 174)),
                 "": ("Unavailable", (123, 102, 74))}
RESULT_LABELS = {"OK": "OK", "NG": "NG", "UNDETERMINED": "Unclear", "NOT_INSPECTED": "Not read"}
COLUMNS = ("sample_id", "camera", "validity", "expected_type", "actual_type",
           "type_result", "score_a", "score_b", "margin", "vendor_type_status", "crop_path")
TILE_WIDTH, TILE_HEIGHT = 158, 152
HEADER_HEIGHT = 70
OVERVIEW_PER_GROUP = 4
PAGE_SIZE = 12


@dataclass(frozen=True)
class TypeCase:
    sample_id: str
    actual: str
    result: str
    score_a: float | None
    score_b: float | None
    margin: float | None
    crop: np.ndarray | None


def optional_number(value: str, line: int) -> float | None:
    if not value:
        return None
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"Non-finite score on type results line {line}")
    return number


def load_cases(workspace: Path, source: Path) -> tuple[dict, int]:
    groups = defaultdict(list)
    seen = set()
    skipped = 0
    for line, row in csv_rows(source, COLUMNS):
        sample_id = row["sample_id"]
        camera = row["camera"]
        expected = row["expected_type"].strip().upper()
        vendor = row["vendor_type_status"].strip().upper()
        validity = row["validity"]
        result = row["type_result"].strip().upper()
        raw_actual = row["actual_type"].strip().upper()
        actual = raw_actual if raw_actual in CAMERAS.values() else None
        if (not sample_id or len(sample_id) > 30 or sample_id in seen or camera not in CAMERAS
                or expected != CAMERAS[camera] or vendor not in VENDOR_STATES or validity not in CAPTURE_LABELS
                or result not in RESULT_LABELS or raw_actual not in {"A", "B", "", "UNDETERMINED", "UNKNOWN"}):
            raise ValueError(f"Invalid type results line {line}")
        seen.add(sample_id)
        if validity != "normal":
            if result != "NOT_INSPECTED" or actual or row["crop_path"]:
                raise ValueError(f"Invalid capture was inspected on line {line}")
            skipped += 1
            continue
        if result in {"OK", "NG"} and (actual is None or result != ("OK" if actual == expected else "NG")):
            raise ValueError(f"Inconsistent type outcome on line {line}")
        candidate = local_path(workspace, source.parent / row["crop_path"]) if row["crop_path"] else None
        crop = read_crop(candidate, sample_id)
        if result in {"OK", "NG"} and crop is None:
            raise ValueError(f"Determined type has no aligned crop on line {line}")
        scores = [optional_number(row[column], line) for column in ("score_a", "score_b", "margin")]
        groups[camera, vendor].append(TypeCase(sample_id, actual or "-", result, *scores, crop))
    return groups, skipped


def examples(cases: list[TypeCase], limit: int) -> list[TypeCase]:
    """Favor unexpected and uncertain types, then span the remaining score range."""
    exceptions = [case for case in cases if case.result != "OK"]
    if len(exceptions) >= limit:
        return exceptions[:limit]
    in_range = sorted((case for case in cases if case.result == "OK"),
                      key=lambda case: (case.margin is None, case.margin or 0.0, case.sample_id))
    take = min(len(in_range), limit - len(exceptions))
    indices = ([len(in_range) // 2] if take == 1 else
               [round(i * (len(in_range) - 1) / max(1, take - 1)) for i in range(take)])
    return [*exceptions, *(in_range[i] for i in indices)]


def number(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}"


def paint_tile(frame: np.ndarray, case: TypeCase, x: int, y: int) -> None:
    frame[y:y + TILE_HEIGHT - 5, x:x + TILE_WIDTH - 5] = PAPER
    left, top, width, height = x + 5, y + 5, TILE_WIDTH - 15, 88
    frame[top:top + height, left:left + width] = MATTE
    if case.crop is not None:
        _crop_on_card(frame, case.crop, left, top, width, height, 256)
    else:
        _text(frame, "No aligned crop", (left + 9, top + 46), .40, PAPER)
    color = {"OK": VENDOR_STATES["OK"][1], "NG": VENDOR_STATES["NG"][1]}.get(case.result, (34, 101, 161))
    _text(frame, case.sample_id, (left + 1, y + 109), .42, INK)
    _text(frame, f"Our {case.actual}   {RESULT_LABELS[case.result]}", (left + 1, y + 126), .40, color)
    _text(frame, f"A {number(case.score_a)}  B {number(case.score_b)}  D {number(case.margin)}",
          (left + 1, y + 140), .33, INK)


def overview(groups: dict) -> np.ndarray:
    width, band_height, panel_width = 1284, 204, TILE_WIDTH * OVERVIEW_PER_GROUP
    frame = header(width, HEADER_HEIGHT + band_height * len(CAMERAS) + 6, "A/B type review",
                   "Provisional head crops  |  A / B: match scores   D: reported score difference", INK)
    for row, (camera, expected) in enumerate(CAMERAS.items()):
        y = HEADER_HEIGHT + row * band_height
        _text(frame, f"{camera}  /  Expected {expected}", (9, y + 13), .53, INK, 1)
        for col, vendor in enumerate(("OK", "NG")):
            x = 9 + col * panel_width
            cases = groups[camera, vendor]
            _, color = VENDOR_STATES[vendor]
            _text(frame, f"Vendor {vendor}   {len(cases)} photos", (x, y + 31), .47, color, 1)
            for index, case in enumerate(examples(cases, OVERVIEW_PER_GROUP)):
                paint_tile(frame, case, x + index * TILE_WIDTH, y + 37)
    return frame


def detail(camera: str, vendor: str, cases: list[TypeCase], page: int, total: int) -> np.ndarray:
    tile_columns = min(6, len(cases))
    rows = (len(cases) + tile_columns - 1) // tile_columns
    name, color = VENDOR_STATES[vendor]
    subtitle = f"{total} photos in this group  |  A / B: match scores   D: score difference"
    frame = header(max(635, 18 + tile_columns * TILE_WIDTH), HEADER_HEIGHT + rows * TILE_HEIGHT,
                   f"{camera} / Expected {CAMERAS[camera]} / Vendor {name} / Page {page}", subtitle, color)
    for index, case in enumerate(cases):
        x = 9 + index % tile_columns * TILE_WIDTH
        y = HEADER_HEIGHT + index // tile_columns * TILE_HEIGHT
        paint_tile(frame, case, x, y)
    return frame


def encode(frame: np.ndarray) -> bytes | None:
    ok, data = cv2.imencode(".png", frame, [cv2.IMWRITE_PNG_COMPRESSION, 7])
    return data.tobytes() if ok and data.nbytes < PNG_LIMIT else None


def write_pages(directory: Path, camera: str, vendor: str, cases: list[TypeCase]) -> list[dict]:
    pages = []
    start = 0
    while start < len(cases):
        take = min(PAGE_SIZE, len(cases) - start)
        page = len(pages) + 1
        while take:
            block = cases[start:start + take]
            data = encode(detail(camera, vendor, block, page, len(cases)))
            if data:
                break
            take //= 2
        if not take:
            raise ValueError("Cannot fit a type comparison PNG within 1 MB")
        name = f"type-{camera.lower()}-{vendor.lower() or 'unavailable'}-{page:02d}.png"
        local_path(directory, directory / name).write_bytes(data)
        pages.append({"file": name, "bytes": len(data), "ids": [case.sample_id for case in block]})
        start += take
    return pages


def write_index(directory: Path, groups: list[dict], skipped: int) -> None:
    rows = []
    for group in groups:
        if not group["vendor"] and not group["photos"]:
            continue
        counts = group["our_counts"]
        links = " ".join(f'<a href="{escape(page["file"])}">{i}쪽 · {len(page["ids"])}장</a>'
                         for i, page in enumerate(group["pages"], 1)) or "해당 없음"
        rows.append(
            f'<tr><th scope="row">{group["camera"]} · {group["expected"]}형</th>'
            f'<td>{group["vendor"] or "판독 없음"}</td><td>{group["photos"]}</td><td>{counts["OK"]}</td>'
            f'<td>{counts["NG"]}</td><td>{counts["UNDETERMINED"] + counts["NOT_INSPECTED"]}</td><td>{links}</td></tr>'
        )
    normal = sum(group["photos"] for group in groups)
    dest = local_path(directory, directory / "vendor-type-index.html")
    dest.write_text(f"""<!doctype html>
<html lang="ko">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' file:; style-src 'unsafe-inline';">
<title>A/B형 업체 판정 대조</title>
<style>
:root {{ font: 16px/1.55 system-ui,sans-serif; color: #173040; background: #f3f5f7; }}
main {{ max-width: 1200px; margin: auto; padding: 20px; }}
h1 {{ margin: 6px 0; line-height: 1.2; }}
table {{ width: 100%; border-collapse: collapse; background: white; }}
th,td {{ padding: 8px; border: 1px solid #d4dce1; text-align: left; vertical-align: top; }}
th {{ background: #e9eef2; white-space: nowrap; }}
a {{ color: #18567e; font-weight: 650; display: inline-block; margin-right: .5rem; }}
a:focus-visible {{ outline: 3px solid #3182ab; outline-offset: 3px; }}
img {{ display: block; max-width: 100%; height: auto; }}
section {{ overflow-x: auto; }}
</style>
<main>
<h1>A/B형 업체 판정 대조</h1>
<p>Cam1은 A형, Cam2는 B형이 기대 형식입니다. 정상 위치 {normal}장을 업체 OK·NG별로 모았습니다.
   촬영 무효 {skipped}장은 형식 비교에서 제외했습니다.</p>
<p>타일의 A·B는 각 기준의 점수, D는 두 점수의 차이입니다. 헤드 위치가 확정되기 전의 잠정 결과입니다.</p>
<a href="vendor-type-overview.png"><img src="vendor-type-overview.png"
    alt="Cam1과 Cam2의 업체 OK·NG 헤드 조각 대표 표본" width="1284" height="484"></a>
<section>
<table>
<thead><tr><th scope="col">카메라·기대 형식</th><th scope="col">업체</th><th scope="col">사진</th>
<th scope="col">자체 OK</th><th scope="col">형식 불일치</th><th scope="col">판단 보류</th><th scope="col">전수 모음</th></tr></thead>
<tbody>{"".join(rows)}</tbody>
</table>
</section>
</main>
</html>
""", encoding="utf-8")


def write_type_montage(workspace: Path, source: Path) -> dict:
    workspace = workspace.resolve()
    groups, skipped = load_cases(workspace, local_path(workspace, workspace / source))
    directory = local_path(workspace, workspace / "review-sheets-032")
    directory.mkdir(exist_ok=True)
    image = encode(overview(groups))
    if image is None:
        raise ValueError("Cannot fit the type overview PNG within 1 MB")
    local_path(directory, directory / "vendor-type-overview.png").write_bytes(image)
    entries = []
    for camera, expected in CAMERAS.items():
        for vendor in VENDOR_STATES:
            cases = groups[camera, vendor]
            pages = write_pages(directory, camera, vendor, cases)
            counts = Counter(case.result for case in cases)
            entries.append({"camera": camera, "expected": expected, "vendor": vendor, "photos": len(cases),
                            "our_counts": {key: counts[key] for key in RESULT_LABELS}, "pages": pages})
    overview_groups = {f"{camera}-{vendor}": [case.sample_id for case in examples(groups[camera, vendor], OVERVIEW_PER_GROUP)]
                       for camera in CAMERAS for vendor in ("OK", "NG")}
    manifest = {"normal": sum(entry["photos"] for entry in entries), "invalid_excluded": skipped,
                "overview": {"file": "vendor-type-overview.png", "bytes": len(image), "examples": overview_groups},
                "groups": entries}
    local_path(directory, directory / "vendor-type-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_index(directory, entries, skipped)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--source", type=Path, default=Path("replay-032/type-results.csv"))
    args = parser.parse_args()
    cv2.setNumThreads(1)
    report = write_type_montage(args.workspace, args.source)
    print(f'{report["normal"]} comparisons, {report["invalid_excluded"]} invalid captures excluded')


if __name__ == "__main__":
    main()
