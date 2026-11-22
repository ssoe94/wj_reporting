"""Compare screen text-color readings with valid captures, preserving scope uncertainty."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

from .evaluate import ITEMS, csv_rows
from .replay_presence import write_csv


OUR_NG = {"missing", "misplaced"}
CONFIRMED = "label_confirmed"
PROXY = "pad_scope_unverified"
TYPE = "type_detection_unverified"
MAPPINGS = {CONFIRMED, PROXY, TYPE, "layout_unverified"}
COMPARISON_COLUMNS = (
    "sample_id", "camera", "item_id", "validity", "vendor_status", "vendor_reason", "vendor_mapping",
    "vendor_row", "vendor_confidence", "our_status", "comparison", "crop_path",
)
CANDIDATE_COLUMNS = (
    "sample_id", "camera", "validity", "confirmed_vendor_only_items",
    "provisional_vendor_only_items", "vendor_ng_rows", "vendor_unreadable_rows", "our_items",
)
CHANGE_COLUMNS = ("sample_id", "camera", "validity", "validity_reason", "items_030", "items_031", "changed_items")

ITEM_ORDER = ("damper_1", "label", "damper_2")


def records(path, required, key_fields):
    output = {}
    for line, row in csv_rows(path, required):
        key = tuple(row[name] for name in key_fields)
        if key in output:
            raise ValueError(f"Duplicate identity on line {line} in {path.name}")
        output[key] = row
    return output


def comparison(validity, vendor_status, vendor_mapping, our_status):
    if validity != "normal":
        return "capture_invalid"
    if not vendor_status:
        return "vendor_unreadable"
    if vendor_mapping not in {CONFIRMED, PROXY}:
        return "scope_unverified"
    if our_status not in {"present", *OUR_NG}:
        return "our_undetermined"
    if vendor_status == "NG":
        result = "agreement_ng" if our_status in OUR_NG else "vendor_only_ng"
    else:
        result = "our_only_ng" if our_status in OUR_NG else "agreement_ok"
    return result + "_provisional" if vendor_mapping == PROXY else result


def summarize(rows):
    out = {}
    for camera in ("all", "Cam1", "Cam2"):
        selected = [row for row in rows if camera in ("all", row["camera"])]
        subsets = {}
        for key in ITEM_ORDER:
            records = [r for r in selected if r["item_id"] == key]
            subsets[key] = {
                "images": len(records),
                "vendor_colors": dict(Counter(r["vendor_status"] or "unknown" for r in records)),
                "mapping": dict(Counter(r["vendor_mapping"] for r in records)),
                "normal_vendor_colors": dict(Counter(r["vendor_status"] or "unknown" for r in records
                                                    if r["validity"] == "normal")),
                "comparison": dict(Counter(r["comparison"] for r in records)),
                "normal_comparison": dict(Counter(r["comparison"] for r in records if r["validity"] == "normal")),
            }
        out[camera] = subsets
    return out


def prepare_candidates(groups):
    summaries = []
    for sample, by_item in groups.items():
        r = by_item["label"]
        categories = {name: [k for k in ITEM_ORDER if by_item[k]["comparison"] == name]
                      for name in ("vendor_only_ng", "vendor_only_ng_provisional")}
        summaries.append({
            "sample_id": sample, "camera": r["camera"], "validity": r["validity"],
            "confirmed_vendor_only_items": "|".join(categories["vendor_only_ng"]),
            "provisional_vendor_only_items": "|".join(categories["vendor_only_ng_provisional"]),
            "vendor_ng_rows": "|".join(f"{by_item[k]['vendor_row']}:{by_item[k]['vendor_mapping']}"
                                       for k in ITEM_ORDER if by_item[k]["vendor_status"] == "NG"),
            "vendor_unreadable_rows": "|".join(str(by_item[k]["vendor_row"]) for k in ITEM_ORDER
                                              if not by_item[k]["vendor_status"]),
            "our_items": "|".join(f"{k}:{by_item[k]['our_status']}" for k in ITEM_ORDER),
        })
    return summaries


def compare(workspace, replay, vendor, baseline):
    workspace = workspace.resolve(strict=True)
    replay = replay.resolve(strict=True)
    vendor = vendor.resolve(strict=True)
    baseline = baseline.resolve(strict=True)
    if not all(path.is_relative_to(workspace) for path in (replay, vendor, baseline)):
        raise ValueError("Comparison data must stay in the local workspace")
    ids = ("sample_id", "item_id")
    ours = records(replay / "item-results.csv", (*ids, "camera", "validity", "status", "crop_path"), ids)
    readings = records(vendor, (*ids, "camera", "vendor_status", "mapping", "confidence", "reason"), ids)
    old = records(baseline / "item-results.csv", (*ids, "camera", "status"), ids)
    if set(ours) != set(readings) or set(ours) != set(old):
        raise ValueError("Item replay, vendor readings and 030 baseline must have the same identities")
    photos = records(replay / "results.csv", ("sample_id", "validity", "validity_reason"), ("sample_id",))
    prior = records(baseline / "vendor-ng-all-present.csv", ("sample_id",), ("sample_id",))
    groups = defaultdict(dict)
    compared = []
    for (sample, item), r in ours.items():
        vendor_row = readings[sample, item]
        old_row = old[sample, item]
        mapping, color = vendor_row["mapping"], vendor_row["vendor_status"]
        if (item not in ITEMS or mapping not in MAPPINGS or color not in ("", "OK", "NG")
                or r["camera"] != vendor_row["camera"] or r["camera"] != old_row["camera"]
                or r["validity"] != photos[(sample,)]["validity"]):
            raise ValueError(f"Invalid or incompatible result for {sample}/{item}")
        row = {
            "sample_id": sample, "camera": r["camera"], "item_id": item, "validity": r["validity"],
            "vendor_status": color, "vendor_reason": vendor_row["reason"], "vendor_mapping": mapping,
            "vendor_row": vendor_row.get("vendor_row", str(ITEM_ORDER.index(item) + 1)),
            "vendor_confidence": vendor_row["confidence"], "our_status": r["status"],
            "comparison": comparison(r["validity"], color, mapping, r["status"]),
            "crop_path": r["crop_path"],
        }
        compared.append(row)
        groups[sample][item] = row
    if set(groups) != {key[0] for key in photos} or any(set(group) != set(ITEMS) for group in groups.values()):
        raise ValueError("A photograph is missing an item")
    candidates = prepare_candidates(groups)
    prior_ids = {key[0] for key in prior}
    if prior_ids - set(groups):
        raise ValueError("Reference vendor-NG candidate absent from replay")
    prior_rows = [r for r in candidates if r["sample_id"] in prior_ids]
    changes = []
    for sample, item_rows in groups.items():
        baseline_comp = {k: old[sample, k]["status"] for k in ITEM_ORDER}
        latest = {k: item_rows[k]["our_status"] for k in ITEM_ORDER}
        difference = [k for k in ITEM_ORDER if baseline_comp[k] != latest[k]]
        if not difference:
            continue
        r = photos[(sample,)]
        changes.append({"sample_id": sample, "camera": item_rows["label"]["camera"], "validity": r["validity"],
                        "validity_reason": r["validity_reason"],
                        "items_030": "|".join(f"{k}:{v}" for k, v in baseline_comp.items()),
                        "items_031": "|".join(f"{k}:{v}" for k, v in latest.items()),
                        "changed_items": "|".join(difference)})

    write_csv(replay / "comparison.csv", COMPARISON_COLUMNS, compared)
    write_csv(replay / "prior-030-all-present-photos.csv", CANDIDATE_COLUMNS, prior_rows)
    write_csv(replay / "prior-030-all-present-items.csv", COMPARISON_COLUMNS,
              [r for r in compared if r["sample_id"] in prior_ids])
    write_csv(replay / "changes-from-030.csv", CHANGE_COLUMNS, changes)
    confirmed = [r for r in candidates if r["confirmed_vendor_only_items"]]
    provisional = [r for r in candidates if r["provisional_vendor_only_items"]]
    write_csv(replay / "vendor-only-ng-photos.csv", CANDIDATE_COLUMNS,
              [r for r in candidates if r["confirmed_vendor_only_items"] or r["provisional_vendor_only_items"]])
    overall = {
        "cameras": summarize(compared),
        "vendor_only_ng_photos_confirmed": len(confirmed),
        "vendor_only_ng_photos_provisional_pad": len(provisional),
        "vendor_only_ng_photos_both": len({r["sample_id"] for r in confirmed} & {r["sample_id"] for r in provisional}),
        "prior_030": {
            "photos": len(prior_rows),
            "validity": dict(Counter(r["validity"] for r in prior_rows)),
            "confirmed_vendor_only_photos": sum(bool(r["confirmed_vendor_only_items"]) for r in prior_rows),
            "provisional_vendor_only_photos": sum(bool(r["provisional_vendor_only_items"]) for r in prior_rows),
            "colors_on_normal": {key: dict(Counter(groups[r["sample_id"]][key]["vendor_status"] or "unknown"
                                                    for r in prior_rows if r["validity"] == "normal"))
                                 for key in ITEM_ORDER},
            "comparison_on_normal": dict(Counter(r["comparison"] for r in compared
                                                  if r["sample_id"] in prior_ids and r["validity"] == "normal")),
        },
        "changes_from_030": {"changed_photos": len(changes),
                             "changed_items": sum(len(r["changed_items"].split("|")) for r in changes),
                             "changed_photos_by_validity": dict(Counter(r["validity"] for r in changes))},
    }
    (replay / "comparison-summary.json").write_text(json.dumps(overall, indent=2) + "\n", encoding="utf-8")
    return overall


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workspace", type=Path, required=True)
    p.add_argument("--vendor", type=Path)
    args = p.parse_args()
    work = args.workspace
    overall = compare(work, work / "replay-031", args.vendor or work / "vendor-031/vendor-items.csv",
                      work / "replay-030")
    print(json.dumps({key: value for key, value in overall.items() if key != "cameras"}))


if __name__ == "__main__":
    main()
