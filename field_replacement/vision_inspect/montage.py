"""Create local 031 capture and vendor-only NG sheets from completed replay tables."""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass
from html import escape
import json
from pathlib import Path

import cv2
import numpy as np

from .evaluate import csv_rows, load_manifest
from .inspector import read_image
from .review import ITEMS, PNG_LIMIT, _crop_on_card, _text, local_path, read_crop


CAPTURE_LABELS = {
    "normal": ("정상 위치", "Normal position", (91, 110, 37)),
    "no_product": ("제품 없음", "No product", (123, 102, 74)),
    "out_of_position": ("위치 벗어남", "Out of position", (36, 110, 161)),
    "occluded": ("가림", "Occluded", (45, 70, 168)),
    "overlap": ("제품 겹침·연결", "Overlapping / connected", (57, 78, 154)),
    "abnormal": ("영상 이상", "Abnormal image", (96, 72, 129)),
}
CAPTURE_COLUMNS = ("sample_id", "camera", "validity", "validity_reason")
ITEM_COLUMNS = ("sample_id", "camera", "item_id", "status", "crop_path")
COMPARISON_COLUMNS = ("sample_id", "camera", "item_id", "vendor_status", "our_status", "comparison")
US_LABELS = {
    "present": "OK / present",
    "missing": "NG / missing",
    "misplaced": "NG / displaced",
    "undetermined": "unresolved",
}
CANVAS = (243, 239, 234)
INK = (51, 42, 28)
PAPER = (255, 255, 255)
MATTE = (34, 34, 34)
REVIEW_ACCENT = (52, 75, 174)
PAD_ACCENT = (18, 101, 170)
VENDOR_DIFFERENCES = {"vendor_only_ng": "label", "vendor_only_ng_provisional": "damper_1"}
SCENE_WIDTH, SCENE_HEIGHT = 306, 256
HEADER_HEIGHT = 76


@dataclass(frozen=True)
class Capture:
    sample_id: str
    camera: str
    state: str
    raw: Path


@dataclass(frozen=True)
class ReviewItem:
    status: str
    crop: Path | None
    vendor: str
    comparison: str


@dataclass(frozen=True)
class VendorCase:
    capture: Capture
    items: dict[str, ReviewItem]


def load_data(workspace: Path, captures_path: Path, items_path: Path, comparison_path: Path):
    manifest = local_path(workspace, workspace / "data/samples.csv")
    samples = {sample.sample_id: sample for sample in load_manifest(manifest)}
    captures = {}
    by_state = defaultdict(list)
    for _, row in csv_rows(captures_path, CAPTURE_COLUMNS):
        sample_id, camera, state = (row[field] for field in ("sample_id", "camera", "validity"))
        sample = samples.get(sample_id)
        if sample is None or sample.camera != camera or sample_id in captures or state not in CAPTURE_LABELS:
            raise ValueError(f"Invalid or duplicate capture row: {sample_id}")
        capture = Capture(sample_id, camera, state, sample.raw_path)
        captures[sample_id] = capture
        by_state[state].append(capture)
    if captures.keys() != samples.keys():
        raise ValueError("Capture results and the original manifest have different sample IDs")

    items = {}
    for _, row in csv_rows(items_path, ITEM_COLUMNS):
        key = row["sample_id"], row["item_id"]
        if key in items or key[0] not in captures or key[1] not in ITEMS or row["camera"] != captures[key[0]].camera:
            raise ValueError(f"Invalid or duplicate item row: {'/'.join(key)}")
        items[key] = row["status"], row["crop_path"]

    comparisons = {}
    vendor_samples = set()
    for _, row in csv_rows(comparison_path, COMPARISON_COLUMNS):
        key = row["sample_id"], row["item_id"]
        if (key in comparisons or key[0] not in captures or key[1] not in ITEMS
                or row["camera"] != captures[key[0]].camera
                or (key in items and row["our_status"] != items[key][0])):
            raise ValueError(f"Invalid or duplicate comparison row: {'/'.join(key)}")
        comparisons[key] = row
        if row["comparison"] in VENDOR_DIFFERENCES:
            if (captures[key[0]].state != "normal" or row["vendor_status"] != "NG"
                    or key[1] != VENDOR_DIFFERENCES[row["comparison"]]
                    or items.get(key, ("", ""))[0] != "present"):
                raise ValueError(f"Inconsistent vendor-only NG row: {'/'.join(key)}")
            vendor_samples.add(key[0])

    cases = []
    for sample_id, capture in captures.items():
        if sample_id not in vendor_samples:
            continue
        review_items = {}
        for item_id in ITEMS:
            key = sample_id, item_id
            status, raw_crop = items.get(key, ("undetermined", ""))
            outcome = comparisons.get(key, {})
            vendor = outcome.get("vendor_status", "")
            crop = local_path(workspace, items_path.parent / raw_crop) if raw_crop else None
            if crop is not None and not crop.is_file():
                raise ValueError(f"Missing aligned crop: {'/'.join(key)}")
            review_items[item_id] = ReviewItem(status, crop, vendor, outcome.get("comparison", ""))
        cases.append(VendorCase(capture, review_items))
    return by_state, cases


def scene(capture: Capture):
    try:
        return read_image(capture.raw)
    except ValueError:
        if capture.state == "abnormal":
            return None
        raise


def header(width: int, height: int, label: str, subtitle: str, accent) -> np.ndarray:
    frame = np.full((height, width, 3), CANVAS, dtype=np.uint8)
    frame[:6] = accent
    _text(frame, label, (14, 32), .7, accent, 2)
    _text(frame, subtitle, (14, 57), .48, INK)
    return frame


def place_scene(frame: np.ndarray, capture: Capture, x: int, y: int) -> None:
    frame[y:y + SCENE_HEIGHT, x:x + SCENE_WIDTH] = MATTE
    image = scene(capture)
    if image is None:
        _text(frame, "Unreadable input", (x + 12, y + SCENE_HEIGHT // 2), .48, PAPER)
    else:
        _crop_on_card(frame, image, x, y, SCENE_WIDTH, SCENE_HEIGHT, 256)


def capture_sheet(state: str, cards: list[Capture], part: int) -> np.ndarray:
    _, label, accent = CAPTURE_LABELS[state]
    tile_width, tile_height = 322, 290
    columns = min(3, len(cards))
    rows = (len(cards) + columns - 1) // columns
    frame = header(max(520, 16 + columns * tile_width), HEADER_HEIGHT + rows * tile_height,
                   f"{label}  /  Page {part}", "Capture review | Complete image", accent)
    for i, capture in enumerate(cards):
        x = 8 + (i % columns) * tile_width
        y = HEADER_HEIGHT + (i // columns) * tile_height
        frame[y:y + tile_height - 8, x:x + tile_width - 8] = PAPER
        place_scene(frame, capture, x + 4, y + 4)
        _text(frame, f"{capture.sample_id}  {capture.camera}", (x + 6, y + tile_height - 16), .46, INK, 1)
    return frame


def vendor_sheet(cards: list[VendorCase], part: int, confirmed: bool) -> np.ndarray:
    row_height, width = 297, 904
    label = "Label NG candidates" if confirmed else "Pad NG candidates / scope unverified"
    accent = REVIEW_ACCENT if confirmed else PAD_ACCENT
    frame = header(width, HEADER_HEIGHT + row_height * len(cards), f"{label}  /  Page {part}",
                   "Red: label NG vs our OK. Amber: pad line NG, scope unverified.", accent)
    for i, case in enumerate(cards):
        y = HEADER_HEIGHT + i * row_height
        frame[y:y + row_height - 10, 8:width - 8] = PAPER
        _text(frame, f"{case.capture.sample_id}  {case.capture.camera}", (15, y + 19), .49, INK, 1)
        place_scene(frame, case.capture, 15, y + 24)
        for j, item_id in enumerate(ITEMS):
            item = case.items[item_id]
            x, top = 336 + j * 184, y + 27
            candidate = item.comparison in VENDOR_DIFFERENCES
            color = {"vendor_only_ng": REVIEW_ACCENT, "vendor_only_ng_provisional": PAD_ACCENT}.get(
                item.comparison, (122, 116, 107))
            cv2.rectangle(frame, (x, top), (x + 176, top + 250), color, 3 if candidate else 1)
            _text(frame, ITEMS[item_id][1], (x + 9, top + 22), .45, INK)
            crop_left, crop_top, crop_width, crop_height = x + 8, top + 32, 160, 152
            frame[crop_top:crop_top + crop_height, crop_left:crop_left + crop_width] = MATTE
            crop = read_crop(item.crop, case.capture.sample_id)
            if crop is not None:
                _crop_on_card(frame, crop, crop_left, crop_top, crop_width, crop_height, 256)
            else:
                _text(frame, "No aligned crop", (crop_left + 8, crop_top + 82), .42, PAPER)
            vendor_label = item.vendor if item.vendor in {"OK", "NG"} else "unreadable"
            our_label = US_LABELS.get(item.status, "unresolved")
            if item_id == "damper_2":
                _text(frame, "Vendor damper 2: n/a", (x + 9, top + 202), .41, INK)
                _text(frame, f"Separate A/B: {vendor_label}", (x + 9, top + 241), .39, INK)
            else:
                scope = "pad" if item_id == "damper_1" else "label"
                _text(frame, f"Vendor {scope}: {vendor_label}", (x + 9, top + 202), .43, color)
            _text(frame, f"Our: {our_label}", (x + 9, top + 222), .43, INK)
    return frame


def save_pages(directory: Path, section: str, state: str, cards: list, page_size: int, render) -> list[dict]:
    pages = []
    start = 0
    while start < len(cards):
        take = min(page_size, len(cards) - start)
        part = len(pages) + 1
        while take:
            batch = cards[start:start + take]
            frame = render(batch, part)
            ok, encoded = cv2.imencode(".png", frame, [cv2.IMWRITE_PNG_COMPRESSION, 7])
            if ok and encoded.nbytes < PNG_LIMIT:
                break
            take //= 2
        if not take:
            raise ValueError("Cannot fit a montage page within 1 MB")
        name = f"{state}-{part:02d}.png"
        path = local_path(directory, directory / name)
        path.write_bytes(encoded.tobytes())
        if section == "capture":
            photo_ids = [card.sample_id for card in batch]
        else:
            photo_ids = [card.capture.sample_id for card in batch]
        pages.append({"section": section, "state": state, "page": part, "file": name,
                      "bytes": int(encoded.nbytes), "samples": photo_ids})
        start += take
    return pages


def write_montage_index(directory: Path, manifest: dict) -> None:
    def links(key):
        group = [page for page in manifest["pages"] if page["state"] == key]
        if not group:
            return "해당 사진 없음"
        return " ".join(f'<a href="{escape(page["file"])}">{page["page"]}쪽 · {len(page["samples"])}장</a>'
                        for page in group)

    capture_rows = "".join(
        f'<tr><th scope="row">{label}</th><td>{manifest["capture_counts"][state]}장</td>'
        f'<td>{links(state)}</td></tr>'
        for state, (label, _, _) in CAPTURE_LABELS.items()
    )
    candidates = manifest["vendor_only_ng_photos"]
    provisional = manifest["vendor_provisional_only_photos"]
    overlaps = manifest["vendor_provisional_photos"] - provisional
    overlap_note = (f"<p>라벨 후보 모음에 패드 줄 후보도 함께 표시된 사진은 {overlaps}장입니다.</p>"
                    if overlaps else "")
    mismatch_rows = links("vendor-only-ng")
    provisional_rows = links("vendor-pad-provisional")
    index_path = local_path(directory, directory / "index.html")
    index_path.write_text(f"""<!doctype html>
<html lang="ko">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline';">
<title>촬영과 업체 판정 검토</title>
<style>
  :root {{ font: 16px/1.55 system-ui, sans-serif; color: #172c39; background: #f3f5f7; }}
  main {{ max-width: 860px; margin: auto; padding: 20px; }}
  h1, h2 {{ line-height: 1.2; }}
  table {{ width: 100%; border-collapse: collapse; background: white; }}
  th, td {{ padding: 8px 10px; border: 1px solid #d4dce1; text-align: left; vertical-align: top; }}
  th {{ background: #e9eef2; }}
  th[scope="row"], td:nth-child(2) {{ white-space: nowrap; }}
  a {{ color: #18567e; font-weight: 650; display: inline-block; margin-right: .65rem; line-height: 1.7; }}
  a:focus-visible {{ outline: 3px solid #3182ab; outline-offset: 3px; }}
</style>
<main>
  <h1>촬영과 업체 판정 검토</h1>
  <h2>촬영 유효성</h2>
  <p>전체 화면 축소본 {manifest["capture_count"]}장입니다. 각 사진에 원본 ID와 카메라를 표시했습니다.</p>
  <table>
    <thead><tr><th scope="col">촬영 상태</th><th scope="col">사진</th><th scope="col">PNG 모음</th></tr></thead>
    <tbody>{capture_rows}</tbody>
  </table>
  <h2>업체만 NG 후보</h2>
  <p>정상 위치 사진의 전체 화면과 1번 위 댐퍼, 2번 라벨, 3번 아래 댐퍼 조각을 함께 볼 수 있습니다.
     빨간 테두리는 업체 라벨 NG · 우리 라벨 OK 항목입니다. 주황 테두리는 검사 범위가 미확정인 업체 패드 줄입니다.
     업체 A/B 줄은 별도로 표시하며 아래 댐퍼 판정 비교에서 제외합니다.</p>
  <h3>라벨 대응 확인 · {candidates}장</h3>
  <p>{mismatch_rows}</p>
  {overlap_note}
  <h3>패드 줄만 후보 · {provisional}장</h3>
  <p>{provisional_rows}</p>
</main>
</html>
""", encoding="utf-8")


def write_montages(workspace: Path, captures_path: Path, items_path: Path, comparison_path: Path) -> dict:
    paths = [local_path(workspace, workspace / path) for path in (captures_path, items_path, comparison_path)]
    by_state, cases = load_data(workspace, *paths)
    directory = local_path(workspace, workspace / "review-sheets-031")
    directory.mkdir()
    pages = []
    for state in CAPTURE_LABELS:
        pages.extend(save_pages(directory, "capture", state, by_state[state], 9,
                                lambda batch, part: capture_sheet(state, batch, part)))
    confirmed = [case for case in cases if case.items["label"].comparison == "vendor_only_ng"]
    provisional = [case for case in cases if case.items["damper_1"].comparison == "vendor_only_ng_provisional"]
    provisional_only = [case for case in provisional if case.items["label"].comparison != "vendor_only_ng"]
    pages.extend(save_pages(directory, "vendor", "vendor-only-ng", confirmed, 3,
                            lambda batch, part: vendor_sheet(batch, part, True)))
    pages.extend(save_pages(directory, "vendor", "vendor-pad-provisional", provisional_only, 3,
                            lambda batch, part: vendor_sheet(batch, part, False)))
    manifest = {
        "capture_count": sum(map(len, by_state.values())),
        "capture_counts": {state: len(by_state[state]) for state in CAPTURE_LABELS},
        "vendor_only_ng_photos": len(confirmed),
        "vendor_only_ng_items": len(confirmed),
        "vendor_provisional_photos": len(provisional),
        "vendor_provisional_only_photos": len(provisional_only),
        "vendor_provisional_items": len(provisional),
        "pages": pages,
    }
    write_montage_index(directory, manifest)
    manifest_path = local_path(directory, directory / "manifest.json")
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--captures", type=Path, default=Path("replay-031/results.csv"))
    parser.add_argument("--items", type=Path, default=Path("replay-031/item-results.csv"))
    parser.add_argument("--comparison", type=Path, default=Path("replay-031/comparison.csv"))
    args = parser.parse_args()
    cv2.setNumThreads(1)
    manifest = write_montages(args.workspace.resolve(), args.captures, args.items, args.comparison)
    print(f'{manifest["capture_count"]} photos, {manifest["vendor_only_ng_photos"]} candidates, '
          f'{len(manifest["pages"])} PNGs')


if __name__ == "__main__":
    main()
