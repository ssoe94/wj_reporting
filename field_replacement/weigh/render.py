"""Reproduce the notebook renderer from approved, unrendered inputs."""

from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import date
import re
from pathlib import Path

from field_agent.protocol import encode
from field_agent.weigh.serials import make_barcode
from field_agent.weigh.settings import PART, Settings, hash_json
from field_pilot.diagnostics import bounded_json, write_json

from .native.label_output import get_label_output_spec, render_tspl_row_parts
from .native.zpl_native import render_zpl_row_parts


@dataclass(frozen=True)
class Part:
    """Field label inputs. The resolved label PART text comes from the approved catalog."""

    size: str
    side: str
    part_no: str
    label_part_no: str
    color_ko: str
    color_zh: str
    color_zpl: str
    revision: str
    enabled: bool = True
    label_design: str = "auto"
    label_model_text: str = ""

    def label_text(self):
        return self.label_part_no


def _part(value):
    part = Part(**value)
    if any(not isinstance(item, str) or len(item) > 128 or not item.isprintable() and item != ""
           for key, item in value.items() if key != "enabled"):
        raise ValueError("Invalid approved source PART inputs")
    if part.enabled is not True or not part.label_part_no:
        raise ValueError("Use an enabled PART with resolved label text")
    return part


def render(recipe, barcode):
    language = recipe["language"]
    if language not in {"zpl", "tspl"}:
        raise ValueError("Approved printer command language required")
    part = _part(recipe["part"])
    if not barcode.startswith(part.part_no):
        raise ValueError("Label barcode/PART mismatch")
    if "label_revision" in recipe:
        if language != "zpl":
            raise ValueError("Approved editing requires ZPL")
        from .label_revisions import render_revision

        return render_revision(recipe, barcode, recipe["label_revision"])
    renderer = render_zpl_row_parts if language == "zpl" else render_tspl_row_parts
    parts = renderer(part, barcode, recipe["config"], label_mode=recipe["label_mode"])
    charset = "utf-8" if language == "zpl" else "ascii"
    return (
        (parts["preamble"].encode(charset), parts["epilogue"].encode(charset)),
        tuple(cell.encode(charset) for cell in parts["cells"]),
    )


class ApprovedSettings(Settings):
    """Preserve the real source renderer rather than approximating its ZPL."""

    def __init__(self, raw, data, *, fake=False):
        if not isinstance(raw, dict):
            raise ValueError("Invalid native weigh configuration")
        self.raw_config = deepcopy(raw)
        raw = deepcopy(raw)
        self.catalog = {}
        self.render_recipes = {}
        shared = raw.pop("render")
        if not isinstance(shared, dict) or set(shared) != {"language", "config"}:
            raise ValueError("Approved native render configuration required")
        if (shared["language"] not in {"zpl", "tspl"} or not isinstance(shared["config"], dict)
                or len(encode(shared["config"])) > 24 * 1024):
            raise ValueError("Invalid native render configuration")
        codes = {key: raw[key] for key in ("site_code", "vendor_code")}
        active = []
        for item in raw["products"]:
            if set(item).intersection({"templates", "template", "columns", "peel"}):
                raise ValueError("Label columns, layout and peel are derived from approved source values")
            identity = item["part_no"]
            enabled = item.pop("enabled", True)
            profile_fields = {"unit_weight_g", "calibration_g", "calibrated_at"} & item.keys()
            if (not isinstance(identity, str) or not PART.fullmatch(identity) or identity in self.catalog
                    or type(enabled) is not bool or len(profile_fields) not in (0, 3)
                    or not isinstance(item["name"], str) or not 1 <= len(item["name"]) <= 80
                    or not item["name"].isprintable()):
                raise ValueError("Invalid or duplicate PART")
            raw_part = item.pop("render_part")
            if set(raw_part).intersection({"size", "part_no"}):
                raise ValueError("PART identity comes from the product definition")
            raw_part = dict(raw_part, size=item["model"], part_no=identity)
            part = _part(raw_part)
            label_mode = item.pop("label_mode")
            if label_mode not in ("device", "peel") or item.get("scanner", "ANY") not in ("A", "B", "ANY"):
                raise ValueError("Invalid PART label mode or scanner")
            self.catalog[identity] = {"part": part, "enabled": enabled, "calibrated": bool(profile_fields)}
            if not enabled:
                continue
            layout = get_label_output_spec(part, shared["config"])
            recipe = {
                "renderer": "weighing_laptop_current-v1", **shared,
                "part": raw_part, "label_mode": label_mode,
            }
            _, cells = render(recipe, make_barcode(identity, 1, codes, date(2026, 1, 2)))
            if not 1 <= layout.columns == len(cells) <= 3:
                raise ValueError("Approved layout has an unsupported column count")
            self.render_recipes[identity] = recipe
            if not profile_fields:
                continue
            item.update(columns=layout.columns, peel=label_mode == "peel")
            # E2 lists the approved layout in its preview. Only the imported
            # native renderer above is allowed to create the transport buffer.
            item["template"] = ({"language": "zpl", "prefix": "^XA", "suffix": "^XZ",
                                 "cells": ["^FD{barcode}^FS"] * layout.columns}
                                if shared["language"] == "zpl" else
                                {"language": "tspl", "prefix": "CLS\n", "suffix": "PRINT 1,1\n",
                                 "cells": ['BARCODE 10,10,"128",60,0,0,2,2,"{barcode}"\n'] * layout.columns})
            active.append(item)
        raw["products"] = active
        if raw.get("selected_part") in self.catalog and not any(
            item["part_no"] == raw["selected_part"] for item in active
        ):
            raw.pop("selected_part")
        if fake:
            raw["mode"] = "test"
        elif raw.get("mode") != "production":
            raise ValueError("Live configuration must define production explicitly")
        # A separate cutover command owns the legacy DB association.
        if "legacy_print_db" in raw:
            raise ValueError("Use import-floor for legacy DB association")
        super().__init__(raw, base=data)
        self.data = Path(data)
        # The source/cutover seal and previous LiveSettings snapshots retain
        # their original identifiers. The product digest binds each revision.
        self.config_digest = hash_json({"settings": raw, "render_recipes": self.render_recipes})
        self.base_config_digest = self.config_digest
        self._apply_label_revisions(shared["language"], codes)
        self.products = {
            part: replace(product, version=hash_json({
                "product": product.version, "native_recipe": hash_json(self.render_recipes[part]),
            }))
            for part, product in self.products.items()
        }
    def _apply_label_revisions(self, language, codes):
        directory = self.data.parent / "label-revisions"
        if not directory.exists():
            return
        from .label_revisions import LabelRevisions

        revisions = LabelRevisions(directory)
        for key, recipe in self.render_recipes.items():
            part = self.catalog[key]["part"]
            selected = revisions.approved_selection(key, part.size)
            if selected is None:
                continue
            if language != "zpl":
                raise ValueError("Approved editing requires ZPL")
            revision, document = selected
            prepared = dict(recipe, label_revision=document, label_revision_id=revision,
                            label_namespace=(codes["site_code"] + codes["vendor_code"]).upper())
            barcode = make_barcode(key, 1, codes, date(2026, 1, 2))
            _, cells = render(prepared, barcode)
            if get_label_output_spec(part, recipe["config"]).columns != len(cells) or len(encode(prepared)) > 32768:
                raise ValueError("Approved template changes the label stock or exceeds the recipe limit")
            self.render_recipes[key] = prepared

    def recipe(self, digest):
        if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ValueError("Invalid approved recipe identifier")
        value = bounded_json(self.data / "approved-render-inputs" / (digest + ".json"), 32 * 1024)
        if (hash_json(value) != digest or value.get("renderer") != "weighing_laptop_current-v1"):
            raise ValueError("Approved rendering inputs no longer match")
        return value

    def record_recipes(self):
        directory = self.data / "approved-render-inputs"
        directory.mkdir(exist_ok=True)
        for recipe in self.render_recipes.values():
            digest = hash_json(recipe)
            target = directory / (digest + ".json")
            if target.exists():
                self.recipe(digest)
            else:
                write_json(target, recipe)


def load(data, *, fake=False):
    data = Path(data)
    return ApprovedSettings(bounded_json(data / "weigh.json", 512 * 1024), data, fake=fake)
