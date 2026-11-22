"""Exercise replay accounting using artificial rows and stub detector outputs."""

import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from field_replacement.vision_inspect.evaluate import (
    ITEMS, Sample, evaluate, load_folder, load_human, load_manifest, write_reports,
)


class StubInspector:
    def __init__(self, camera, frames, items=ITEMS):
        self.camera = camera
        self.frames = frames
        self.items = dict.fromkeys(items)

    def inspect(self, image):
        decision, elapsed, *states = self.frames[image[0]]
        return {
            "camera": self.camera, "decision": decision, "timing_ms": elapsed, "reason": "synthetic",
            "items": {key: {"status": state, "reason": "synthetic", "score": 0.5}
                      for key, state in zip(self.items, states)},
        }


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_manifest_relative_paths_and_folder_status_are_explicit(self):
        tree = self.root / "Cam1" / "NG"
        tree.mkdir(parents=True)
        for name in ("frame.BMP", "._frame.BMP", "frame.png", "crop.png"):
            (tree / name).touch()
        other = self.root / "camera_2" / "unknown"
        other.mkdir(parents=True)
        (other / "NG_in_filename.bmp").touch()

        frames = load_folder(self.root)
        self.assertEqual([("Cam1", "NG"), ("Cam2", "")], [(s.camera, s.vendor_status) for s in frames])
        self.assertEqual(tree / "frame.png", frames[0].capture_path)
        self.assertEqual("NG", load_folder(tree)[0].vendor_status)

        manifest = self.root / "frames.csv"
        manifest.write_text(
            "sample_id,camera,vendor_status,raw_path,capture_path\n"
            "S01,cam1,NG,Cam1/NG/frame.BMP,Cam1/NG/frame.png\n"
            "S02,Cam1,NG,Cam1/NG/._frame.BMP,\n",
            encoding="utf-8-sig",
        )
        sample, = load_manifest(manifest)
        self.assertEqual(Sample("S01", "Cam1", "NG", tree / "frame.BMP", tree / "frame.png"), sample)

    def test_human_only_denominators_untested_and_mismatches(self):
        frames = [
            Sample("a", "Cam1", "NG", Path("a")),
            Sample("b", "Cam1", "NG", Path("b")),
            Sample("c", "Cam2", "NG", Path("c")),
        ]
        profiles = {"Cam1": StubInspector("cam1", {
            "a": ("OK", 90, "present", "present", "present"),
            "b": ("NG", 110, "undetermined", "present", "missing"),
        })}
        review = self.root / "review.csv"
        review.write_text(
            "sample_id,item_id,human_status,provisional_status\n"
            "a,damper_1,missing,present\n"
            "a,damper_2,undetermined,present\n"
            "a,label,,present\n"
            "b,damper_1,present,present\n"
            "b,damper_2,present,present\n"
            "b,label,present,missing\n"
            "c,label,missing,present\n"
            "not-in-input,damper_2,present,missing\n",
            encoding="utf-8",
        )
        read_ids = []
        def fake_read(path):
            read_ids.append(path.name)
            return [path.name]
        summary, results, items, mismatches = evaluate(frames, profiles, load_human(review), read_image=fake_read)

        self.assertEqual(["a", "b"], read_ids)
        self.assertEqual(1, summary["human_reviews_ignored_outside_input"])
        self.assertEqual("missing_profile", results[2]["state"])
        self.assertEqual(1, summary["cameras"]["Cam2"]["not_tested_missing_profile"])
        self.assertEqual(0, summary["cameras"]["Cam2"]["vendor"]["compared"])
        self.assertEqual(0, summary["cameras"]["Cam2"]["items"]["label"]["compared"])

        overall = summary["overall"]
        self.assertEqual((1, 2, None), (overall["vendor"]["matched"], overall["vendor"]["compared"],
                                       overall["vendor"]["ok_disagreement_rate"]))
        self.assertEqual((2, 1, 0), (overall["human"]["mismatched"], overall["human"]["reference_ok_compared"],
                                    overall["human"]["matched"]))
        damper1, damper2, label = (overall["items"][name] for name in ITEMS)
        self.assertEqual((2, 0, 1), (damper1["compared"], damper1["matched"],
                                    damper1["model_undetermined_among_compared"]))
        self.assertEqual((1, 1), (damper2["compared"], damper2["human_status_counts"]["undetermined"]))
        self.assertEqual((1, 1), (label["compared"], label["human_unreviewed"]))
        self.assertEqual((2, 100, 109, 1), tuple(overall["timing_ms"][key] for key in ("count", "p50", "p95", "over_100_ms")))
        self.assertEqual(
            {("vendor", "a", ""), ("human", "a", ""), ("human", "b", ""),
             ("human_item", "a", "damper_1"), ("human_item", "b", "damper_1"), ("human_item", "b", "label")},
            {(row["scope"], row["sample_id"], row["item_id"]) for row in mismatches},
        )

        output = self.root / "evaluation"
        write_reports(output, (summary, results, items, mismatches))
        self.assertEqual(summary, json.loads((output / "summary.json").read_text()))
        with (output / "mismatches.csv").open(encoding="utf-8-sig", newline="") as handle:
            self.assertEqual(mismatches, list(csv.DictReader(handle)))

    def test_unreadable_image_and_missing_camera_profile_are_never_decisions(self):
        samples = [Sample("bad", "Cam1", "OK", Path("bad")), Sample("other", "Cam2", "NG", Path("other"))]
        profiles = {"Cam1": StubInspector("Cam1", {})}

        def bad_file(_):
            raise ValueError("Invalid synthetic file bytes")

        summary, results, items, mismatches = evaluate(iter(samples), profiles, {}, read_image=bad_file)
        self.assertEqual(["input_error", "missing_profile"], [row["state"] for row in results])
        self.assertEqual(["", ""], [row["decision"] for row in results])
        self.assertEqual((1, 0, None), tuple(summary["overall"]["vendor"][field] for field in
                                            ("reference_ok_in_input", "reference_ok_compared", "ok_disagreement_rate")))
        self.assertTrue(all(row["status"] == "" for row in items))
        self.assertEqual([], mismatches)

    def test_profile_camera_conflict_is_not_silently_scored(self):
        frames = {"bad": ("NG", 1, "missing", "present", "present")}
        with self.assertRaisesRegex(ValueError, "profile selection Cam1"):
            evaluate([Sample("x", "Cam1", "NG", Path("bad"))], {"Cam1": StubInspector("Cam2", frames)}, {},
                     read_image=lambda _: ["bad"])

    def test_partial_profile_declares_camera_scope_and_ignores_unconfigured_reviews(self):
        one_item = StubInspector("Cam1", {"partial": ("OK", 10, "present")}, items=("damper_1",))
        frames = [Sample("partial", "Cam1", "NG", Path("partial")),
                  Sample("unfinished", "Cam1", "NG", Path("partial"))]
        ratings = {("partial", "damper_1"): "present", ("partial", "damper_2"): "not_inspected",
                   ("partial", "label"): "missing", ("unfinished", "label"): "missing"}
        summary, results, items, mismatches = evaluate(frames, {"Cam1": one_item}, ratings,
                                                      read_image=lambda path: [path.name])
        self.assertEqual(["damper_1"], summary["cameras"]["Cam1"]["profile_items"])
        self.assertEqual([("OK", 1, "damper_1"), ("", 0, "damper_1")],
                         [(row["human_status"], row["human_scope_known_items"], row["profile_items"])
                          for row in results])
        self.assertEqual(1, summary["overall"]["human"]["compared"])
        label = summary["overall"]["items"]["label"]
        self.assertEqual(0, label["compared"])
        self.assertEqual(2, label["not_measured_by_reason"]["item_not_configured"])
        self.assertEqual({"vendor"}, {row["scope"] for row in mismatches})
        self.assertEqual({"item_not_configured"}, {row["state"] for row in items if row["item_id"] == "label"})


if __name__ == "__main__":
    unittest.main()
