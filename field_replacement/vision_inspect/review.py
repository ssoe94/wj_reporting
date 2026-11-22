"""Build a local human-review page and one contact sheet per result group."""
from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from hashlib import sha256
from html import escape
from itertools import product
import json
import math
import os
from pathlib import Path
import re
from urllib.parse import quote

import cv2
import numpy as np

from .evaluate import MANIFEST_COLUMNS, csv_rows
from .replay_presence import ITEM_COLUMNS

CAMERAS = ("Cam1", "Cam2")
ITEMS = {
    "damper_1": ("1 · 댐퍼 1", "1  Damper 1"),
    "label": ("2 · 라벨", "2  Label"),
    "damper_2": ("3 · 댐퍼 2", "3  Damper 2"),
}
STATUSES = {
    "present": ("있음", "Present", (63, 112, 32)),
    "missing": ("없음", "Missing", (46, 63, 167)),
    "misplaced": ("들뜸·틀어짐", "Lifted / shifted", (20, 96, 136)),
    "undetermined": ("판단 불가", "Undetermined", (100, 86, 68)),
}
SPLITS = {"calibration": "기준 제작", "evaluation": "평가"}
REASONS = {
    "input_error": "원본을 읽지 못했습니다.",
    "invalid_shape_type_or_aspect": "원본 크기 또는 형식이 기준과 다릅니다.",
    "insufficient_scene_contrast": "영상 명암 차이가 작아 브래킷을 찾지 못했습니다.",
    "bracket_structure_not_confirmed": "브래킷의 고정 구조를 확인하지 못했습니다.",
    "bracket_geometry_outside_limit": "브래킷의 위치나 각도가 보정 범위를 벗어났습니다.",
    "multiple_bracket_poses": "브래킷 위치 후보가 여러 개입니다.",
    "item_roi_out_of_frame": "해당 검사 위치가 화면을 벗어났습니다.",
    "upper_socket_adjacent_structure": "위 소켓 앞에 다른 브래킷 구조가 겹쳐 있습니다.",
    "upper_region_not_confirmed": "위 소켓의 구조적 위치를 확인하기 어렵습니다.",
    "center_region_not_confirmed": "라벨 주변의 레일을 확인하기 어렵습니다.",
    "lower_region_not_confirmed": "아래 소켓의 구조적 위치를 확인하기 어렵습니다.",
    "inspection_area_truncated": "브래킷 후보가 화면에 충분히 들어오지 않았습니다.",
    "mounting_structure_not_confirmed": "가운데 연결부를 확인하기 어렵습니다.",
    "socket_rims_not_confirmed": "위·아래 소켓 테두리를 확인하기 어렵습니다.",
    "bracket_flange_not_found": "브래킷의 가운데 연결부 후보가 없습니다.",
    "low_local_contrast": "검사 위치의 명암 차이가 작습니다.",
    "competing_bright_components": "비슷한 밝은 모양이 여러 개 잡혔습니다.",
    "empty_reference_match": "빈 자리 기준과 일치합니다.",
    "weak_or_conflicting_item_evidence": "있는 모양과 빈 자리 중 어느 쪽도 충분히 확인되지 않았습니다.",
}
OFFSET_REASON = re.compile(r"(bright_shape|visible)_offset_([\d.]+)px_angle_([\d.]+)deg")
SCORE_FIELDS = ("provisional_score", "provisional_cue", "provisional_source")
REVIEW_FIELDS = ("sample_id", "item_id", "human_status", "provisional_status",
                 *SCORE_FIELDS, "split", "crop_path")
INVENTORY_FIELDS = ("sample_id", "role", "date", "filename_time", "pair_basis", "width", "height")
PNG_LIMIT = 1_000_000


def relative_url(path: Path, directory: Path) -> str:
    return quote(Path(os.path.relpath(path, directory)).as_posix())


def local_path(workspace: Path, path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(workspace):
        raise ValueError(f"Review output or crop escapes its workspace: {path.name}")
    return resolved


def review_cue(reason: str) -> str:
    match = OFFSET_REASON.fullmatch(reason)
    if match:
        kind, offset, angle = match.groups()
        hint = "밝은 부품 모양을 확인했습니다." if kind == "bright_shape" else "위치 또는 각도 편차를 확인했습니다."
        return f"{hint} 기준 대비 이동 {offset} px, 각도 차 {angle}°."
    return REASONS.get(reason, reason)


def item_results(workspace: Path, source: Path, data_dir: Path) -> dict:
    results = {}
    for _, row in csv_rows(source, ITEM_COLUMNS):
        key = row["sample_id"], row["item_id"]
        status, split = row["status"], row["split"]
        if key in results or status not in STATUSES or key[1] not in ITEMS or split not in SPLITS:
            raise ValueError(f"Invalid or duplicate item result: {'/'.join(key)}")
        score = float(row["score"]) if row["score"] else None
        if score is not None and not (math.isfinite(score) and 0 <= score <= 1):
            raise ValueError(f"Invalid item score: {'/'.join(key)}")
        crop = None
        if row["crop_path"]:
            crop = local_path(workspace, source.parent / row["crop_path"])
            if not crop.is_file():
                raise ValueError(f"Item crop is unavailable: {'/'.join(key)}")
        elif status != "undetermined":
            raise ValueError(f"Determined result has no aligned crop: {'/'.join(key)}")
        results[key] = (
            row,
            {
                "sample_id": key[0],
                "item_id": key[1],
                "human_status": "",
                "provisional_status": status,
                "provisional_score": f"{score:.3f}" if score is not None else "",
                "provisional_cue": row["reason"],
                "cue_label": review_cue(row["reason"]),
                "provisional_source": "local image replay",
                "split": split,
                "crop_path": relative_url(crop, data_dir) if crop is not None else "",
            },
            crop,
        )
    return results


def datasets(workspace: Path, source: Path, data_dir: Path) -> tuple[dict, dict]:
    results = item_results(workspace, source, data_dir)
    facts = {(row["sample_id"], row["role"]): row
             for _, row in csv_rows(data_dir / "inventory.csv", INVENTORY_FIELDS)}
    samples_path = data_dir / "samples.csv"
    page_rows = []
    groups = defaultdict(list)
    seen = set()
    for _, sample in csv_rows(samples_path, (*MANIFEST_COLUMNS, "capture_path")):
        sid, camera = sample["sample_id"], sample["camera"]
        if camera not in CAMERAS or sid in seen:
            raise ValueError(f"Invalid or duplicate sample: {sid}")
        seen.add(sid)
        raw, capture = (facts[(sid, role)] for role in ("raw", "capture"))
        items = []
        for item_id in ITEMS:
            if (sid, item_id) not in results:
                raise ValueError(f"Missing item result: {sid}/{item_id}")
            row, item, crop = results.pop((sid, item_id))
            if (camera, raw["date"], sample["vendor_status"]) != (row["camera"], row["date"], row["vendor_status"]):
                raise ValueError(f"Item result disagrees with inventory: {sid}/{item_id}")
            items.append(item)
            groups[(camera, item_id, item["provisional_status"])].append((item, crop))
        splits = {item["split"] for item in items}
        if len(splits) != 1:
            raise ValueError(f"Inconsistent sample split: {sid}")
        page_rows.append({
            **sample,
            "date": raw["date"],
            "time": raw["filename_time"][-6:],
            "pair_basis": raw["pair_basis"],
            "raw_size": f"{raw['width']} × {raw['height']}",
            "capture_size": f"{capture['width']} × {capture['height']}",
            "split": splits.pop(),
            "vendor_ng_all_present": sample["vendor_status"] == "NG"
                                     and all(item["provisional_status"] == "present" for item in items),
            "items": items,
        })
    if results:
        raise ValueError("Item results include samples outside the review inventory")
    page = {
        "dataset": sha256(samples_path.read_bytes()).hexdigest()[:20],
        "rows": page_rows,
        "fields": REVIEW_FIELDS,
        "names": {key: labels[0] for key, labels in ITEMS.items()},
        "splits": SPLITS,
    }
    return page, groups


def write_review(data_dir: Path, page: dict) -> None:
    template = Path(__file__).with_name("review_template.html").read_text(encoding="utf-8")
    with (data_dir / "review.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=REVIEW_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(item for row in page["rows"] for item in row["items"])
    payload = json.dumps(page, ensure_ascii=False, separators=(",", ":"))
    html = template.replace("__DATA__", payload.replace("<", "\\u003c"))
    (data_dir / "review.html").write_text(html, encoding="utf-8")


def _text(frame: np.ndarray, label: str, xy: tuple[int, int], scale: float,
          color: tuple[int, int, int] = (56, 45, 28), weight: int = 1) -> None:
    cv2.putText(frame, label, xy, cv2.FONT_HERSHEY_SIMPLEX, scale, color, weight, cv2.LINE_AA)


def read_crop(path: Path | None, sample_id: str) -> np.ndarray | None:
    if path is None:
        return None
    crop = cv2.imdecode(np.frombuffer(path.read_bytes(), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if crop is None:
        raise ValueError(f"Cannot decode the aligned crop: {sample_id}")
    return crop


def _crop_on_card(frame: np.ndarray, crop: np.ndarray, x: int, y: int,
                  width: int, height: int, levels: int) -> None:
    ratio = min(width / crop.shape[1], height / crop.shape[0])
    resized = cv2.resize(crop, (max(1, round(crop.shape[1] * ratio)), max(1, round(crop.shape[0] * ratio))),
                         interpolation=cv2.INTER_AREA if ratio <= 1 else cv2.INTER_LINEAR)
    if levels < 256:
        step = 256 // levels
        resized = (resized // step) * step + step // 2
    offset_x = x + (width - resized.shape[1]) // 2
    offset_y = y + (height - resized.shape[0]) // 2
    frame[offset_y:offset_y + resized.shape[0], offset_x:offset_x + resized.shape[1]] = resized[..., None]


def _contact_sheet(key: tuple[str, str, str], cards: list, scale: float, levels: int) -> np.ndarray:
    camera, item, status = key
    status_name, accent = STATUSES[status][1:]
    count = len(cards)
    columns = min(count, 6 if count <= 24 else 10 if count <= 80 else 12)
    rows = (count + columns - 1) // columns
    tile_width, tile_height = round(140 * scale), round(123 * scale)
    header, gutter = 90, 10
    width = max(610, tile_width * columns + gutter * 2)
    height = header + tile_height * rows + gutter
    frame = np.full((height, width, 3), (241, 238, 232), dtype=np.uint8)
    frame[:6] = accent
    _text(frame, f"{camera}  /  {ITEMS[item][1]}  /  {status_name}", (16, 34), .70, accent, 2)
    _text(frame, f"{count} crops or placeholders  |  C: calibration", (16, 59), .48)
    _text(frame, "Local image replay  |  Scores show evidence strength", (16, 79), .45)
    for index, (record, crop) in enumerate(cards):
        x = gutter + (index % columns) * tile_width
        y = header + (index // columns) * tile_height
        crop_margin = 5
        crop_width = tile_width - 2 * crop_margin - 3
        crop_height = tile_height - 34
        frame[y:y + tile_height - 3, x:x + tile_width - 3] = (255, 255, 255)
        frame[y + crop_margin:y + crop_margin + crop_height,
              x + crop_margin:x + crop_margin + crop_width] = (32, 32, 32)
        if crop is not None:
            _crop_on_card(frame, crop, x + crop_margin, y + crop_margin, crop_width, crop_height, levels)
        else:
            _text(frame, "No aligned crop", (x + 8, y + crop_height // 2 + 7), .31, (220, 220, 220))
        sid = record["sample_id"]
        if record["split"] == "calibration":
            sid += "  C"
        score = record["provisional_score"]
        _text(frame, sid, (x + 6, y + tile_height - 16), .34, weight=1)
        _text(frame, score or "--", (x + 6, y + tile_height - 5), .30, accent)
    return frame


def write_contact_sheet(path: Path, key: tuple[str, str, str], group: list) -> None:
    cards = [(item, read_crop(crop, item["sample_id"])) for item, crop in group]
    for scale, levels in ((1.0, 256), (1.0, 32), (.9, 32), (.8, 32), (.8, 16), (.72, 16)):
        canvas = _contact_sheet(key, cards, scale, levels)
        ok, encoded = cv2.imencode(".png", canvas, [cv2.IMWRITE_PNG_COMPRESSION, 7])
        if ok and encoded.nbytes < PNG_LIMIT:
            path.write_bytes(encoded.tobytes())
            return
    raise ValueError(f"Cannot fit {path.name} within {PNG_LIMIT:,} bytes")


def write_index(directory: Path, entries: dict, candidate_count: int) -> None:
    rows = []
    for camera, item in product(CAMERAS, ITEMS):
        cells = []
        for status in STATUSES:
            entry = entries.get((camera, item, status))
            if entry:
                name, count = entry
                caption = f"{camera} {ITEMS[item][0]} {STATUSES[status][0]} {count}건"
                cells.append(f'<td><a href="{escape(name)}" aria-label="{escape(caption)}">{count}건</a></td>')
            else:
                cells.append("<td>0건</td>")
        rows.append(f'<tr><th scope="row">{camera} · {ITEMS[item][0]}</th>{"".join(cells)}</tr>')
    headings = "".join(f'<th scope="col">{label[0]}</th>' for label in STATUSES.values())
    candidates = (
        '<p><a href="../data/review.html?focus=vendor-ng-all-present">'
        f'업체 NG · 세 항목 있음 {candidate_count}장 검토</a></p>'
        if candidate_count else ""
    )
    (directory / "index.html").write_text(f"""<!doctype html>
<html lang="ko">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline';">
<title>댐퍼·라벨 검토 모음</title>
<style>
  :root {{ font: 16px/1.5 system-ui, sans-serif; color: #1c2d38; background: #f3f5f7; }}
  main {{ max-width: 880px; margin: auto; padding: 20px; }}
  h1 {{ margin: 0; }}
  p {{ margin: 8px 0 14px; }}
  table {{ width: 100%; border-collapse: collapse; background: #fff; }}
  th, td {{ padding: 9px; border: 1px solid #d4dce1; text-align: left; }}
  th {{ background: #e9eef2; }}
  a {{ color: #18567e; font-weight: 650; }}
  a:focus-visible {{ outline: 3px solid #3182ab; outline-offset: 3px; }}
</style>
<main>
  <h1>댐퍼·라벨 검토 모음</h1>
  <p>{len(entries)}장. 판정 건수를 선택하면 해당 PNG가 열립니다.</p>
  <table>
    <thead><tr><th scope="col">카메라 · 항목</th>{headings}</tr></thead>
    <tbody>{"".join(rows)}</tbody>
  </table>
  {candidates}
  <p>모음에 표시된 사진 ID를 <a href="../data/review.html">개별 검토표</a>에서 열 수 있습니다.</p>
  <p><strong>C</strong>는 기준 제작 사진입니다. <strong>No aligned crop</strong>은 위치 보정에 실패해 보여 줄 조각이 없는 사진입니다.</p>
</main>
</html>
""", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--results", type=Path, required=True)
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    source = local_path(workspace, workspace / args.results)
    data_dir = local_path(workspace, workspace / "data")
    sheet_dir = local_path(workspace, workspace / "review-sheets")
    page, groups = datasets(workspace, source, data_dir)
    sheet_dir.mkdir(exist_ok=True)
    entries = {}
    for key in product(CAMERAS, ITEMS, STATUSES):
        if key in groups:
            name = "-".join(key) + ".png"
            write_contact_sheet(local_path(workspace, sheet_dir / name), key, groups[key])
            entries[key] = (name, len(groups[key]))
    local_path(workspace, sheet_dir / "index.html")
    local_path(workspace, data_dir / "review.html")
    local_path(workspace, data_dir / "review.csv")
    write_index(sheet_dir, entries, sum(row["vendor_ng_all_present"] for row in page["rows"]))
    write_review(data_dir, page)
    print(f"{len(page['rows'])} photos, {sum(map(len, groups.values()))} items, {len(entries)} sheets")


if __name__ == "__main__":
    main()
