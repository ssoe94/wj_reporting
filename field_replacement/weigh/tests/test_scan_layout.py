"""Barcode trial geometry and compatibility of saved recipes."""

from datetime import date
from hashlib import sha256
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory
import re
import unittest

from field_agent.weigh.serials import make_barcode
from field_agent.weigh.settings import hash_json
from field_replacement.weigh.native.label_output import LabelOutputError
from field_replacement.weigh.render import ApprovedSettings, render

from field_replacement.weigh.tests.test_compact import CODE, PART, SOURCE_PART, config


LABEL = make_barcode(PART, 1, CODE, date(2026, 11, 21))
BASE = {
    "barcode_width_by_model": {"75": 120},
    "small_label_revision_by_model": {"75": "scan-v2"},
    "print_offset_y_mm": "1.0",
    "zpl_darkness": 0,
}


def recipe(**options):
    return {
        "language": "zpl", "label_mode": "device",
        "part": {"size": "75", "side": "", "part_no": PART, **SOURCE_PART},
        "config": {**BASE, **options},
    }


def output(document):
    frame, cells = render(document, LABEL)
    return frame[0] + b"".join(cells) + frame[1]


def margins(payload):
    feed = int(re.search(rb"\^LL(\d+)", payload)[1])
    registration = int(re.search(rb"\^LT(-?\d+)", payload)[1])
    result = []
    for y, count, row_size, graphic in re.findall(
        rb"\^FO\d+,(\d+)\^GFA,(\d+),\d+,(\d+),([0-9A-F]+)\^FS", payload,
    ):
        data = bytes.fromhex(graphic.decode("ascii"))
        assert len(data) == int(count)
        stride = int(row_size)
        runs = [sum(1 for _ in group) for _, group in groupby(
            bool(data[position]) for position in range(0, len(data), stride)
        )]
        width = sum(runs)
        leading = int(y) + registration
        result.append((leading, feed - leading - width, width, min(runs)))
    assert len(result) == 3
    return result


class ScanLayoutTests(unittest.TestCase):
    def test_absent_and_explicitly_disabled_flags_produce_the_same_bytes(self):
        unchanged = output(recipe())
        self.assertEqual(unchanged, output(recipe(quiet_zone_10x=False, narrow_bar_3dot=False)))
        self.assertEqual(margins(unchanged), [(59, 12, 638, 2)] * 3)

    def test_quiet_trial_only_moves_origins_and_preserves_width_on_current_stock(self):
        unchanged = output(recipe())
        quiet_trial = output(recipe(quiet_zone_10x=True))
        self.assertEqual(margins(quiet_trial), [(35, 36, 638, 2)] * 3)
        self.assertEqual(quiet_trial, re.sub(rb"(\^FO\d+),47(\^GFA)", rb"\g<1>,23\g<2>", unchanged))
        self.assertNotEqual(sha256(quiet_trial).digest(), sha256(unchanged).digest())

    def test_three_dot_layout_requires_sufficient_explicit_media_and_both_quiet_zones(self):
        for length in (60, 72):
            with self.subTest(length=length), self.assertRaisesRegex(LabelOutputError, "858 feed dots"):
                output(recipe(narrow_bar_3dot=True, label_feed_length_mm=length))
        narrow_trial = output(recipe(narrow_bar_3dot=True, label_feed_length_mm=73))
        self.assertIn(b"^LL862", narrow_trial)
        self.assertEqual(margins(narrow_trial), [(32, 32, 798, 3)] * 3)
        self.assertEqual(narrow_trial, output(
            recipe(quiet_zone_10x=True, narrow_bar_3dot=True, label_feed_length_mm=73)
        ))

    def test_bad_options_and_unsupported_geometry_fail_before_sending(self):
        for options in (
            {"quiet_zone_10x": "true"},
            {"quiet_zone_10x": True, "label_feed_length_mm": 73},
            {"quiet_zone_10x": True, "small_label_revision_by_model": {}},
            {"quiet_zone_10x": True, "print_offset_y_mm": "10.0"},
            {"quiet_zone_10x": True, "print_offset_x_mm": "10.0"},
            {"quiet_zone_10x": True, "label_elements_by_model": {"75|small_standard": {
                "heading": {"dy_01mm": 40},
            }}},
        ):
            with self.subTest(options=options), self.assertRaises(LabelOutputError):
                output(recipe(**options))
        document = recipe(quiet_zone_10x=True)
        document["language"] = "tspl"
        with self.assertRaisesRegex(LabelOutputError, "require native ZPL"):
            output(document)

    def test_frozen_legacy_recipe_reopens_after_enabling_quiet_trial(self):
        initial = config(model="75")
        initial["render"]["config"] = BASE.copy()
        trial = config(model="75")
        trial["render"]["config"] = dict(BASE, quiet_zone_10x=True)
        with TemporaryDirectory() as stage:
            old = ApprovedSettings(initial, Path(stage), fake=True)
            old.record_recipes()
            frozen = old.render_recipes[PART]
            digest = hash_json(frozen)
            new = ApprovedSettings(trial, Path(stage), fake=True)
            new.record_recipes()
            self.assertNotEqual(digest, hash_json(new.render_recipes[PART]))
            self.assertEqual(output(new.recipe(digest)), output(frozen))
