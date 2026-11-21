"""Adapt the original PART dialogs to the compact station's versioned catalog."""

from dataclasses import asdict
import re
import unicodedata

from ..native.label_designs import AB_MODELS, SMALL_MODELS, compatible_designs
from ..native.station_catalog import TEST_MODEL, TEST_PART_NO
from ..render import Part


SUPPORTED_MODELS = AB_MODELS + SMALL_MODELS
PART_FIELDS = ("size", "side", "part_no", "label_part_no", "color_ko", "color_zh", "color_zpl", "revision")
FORM_FIELDS = PART_FIELDS + ("label_design", "label_model_text")
_PART_NO = re.compile(r"[A-Z0-9][A-Z0-9_.-]{0,31}\Z")
_LIMITS = {"size": 32, "side": 1, "part_no": 32, "label_part_no": 32, "color_ko": 64,
           "color_zh": 64, "color_zpl": 24, "revision": 8, "label_design": 32, "label_model_text": 32}


class CatalogError(ValueError):
    def __init__(self, code, *, field=None):
        super().__init__(code)
        self.code, self.field = code, field


def _text(value, field):
    if not isinstance(value, str) or any(
        character in "^~" or unicodedata.category(character).startswith("C")
        or unicodedata.category(character) in ("Zl", "Zp") for character in value
    ):
        raise CatalogError("INVALID_FIELD", field=field)
    value = value.strip()
    if len(value) > _LIMITS[field]:
        raise CatalogError("INVALID_FIELD", field=field)
    return value


class PartCatalog:
    """Translate original catalog operations into atomic station setting edits."""

    def __init__(self, manager):
        self.manager = manager

    @staticmethod
    def part(item):
        fields = dict(item["render_part"])
        fields["enabled"] = item.get("enabled", fields.get("enabled", True))
        return Part(**fields, size=item["model"], part_no=item["part_no"])

    def list_parts(self, *, include_test=True):
        return [
            part for part in map(self.part, self.manager.raw()["products"])
            if part.enabled and (include_test or (part.size != TEST_MODEL and part.part_no != TEST_PART_NO))
        ]

    @staticmethod
    def _validated(fields, products):
        if not set(PART_FIELDS) <= fields.keys() or set(fields) - set(FORM_FIELDS):
            raise CatalogError("INVALID_PART_FIELDS")
        cleaned = {name: _text(fields.get(name, "auto" if name == "label_design" else ""), name) for name in FORM_FIELDS}
        model, part_no = cleaned["size"], cleaned["part_no"].upper()
        side, label_part = cleaned["side"].upper(), cleaned["label_part_no"].upper()
        if model == TEST_MODEL or part_no == TEST_PART_NO:
            raise CatalogError("TEST_PROTECTED")
        if model not in SUPPORTED_MODELS:
            raise CatalogError("INVALID_MODEL", field="size")
        if not _PART_NO.fullmatch(part_no):
            raise CatalogError("INVALID_PART_NO", field="part_no")
        if model in AB_MODELS and side not in ("A", "B"):
            raise CatalogError("SIDE_REQUIRED", field="side")
        if model not in AB_MODELS and side:
            raise CatalogError("SIDE_NOT_APPLICABLE", field="side")
        if cleaned["label_design"] not in compatible_designs(model):
            raise CatalogError("INVALID_LABEL_DESIGN", field="label_design")
        if not label_part:
            # Defaults come exclusively from the local catalog. If the
            # operator's model/side has several values, require explicit text.
            reference = {part.label_part_no for part in map(PartCatalog.part, products)
                         if part.enabled and (part.size, part.side) == (model, side)}
            if len(reference) == 1:
                label_part, = reference
        if not label_part.startswith("MEZ"):
            raise CatalogError("INVALID_FIELD", field="label_part_no")
        cleaned.update(part_no=part_no, side=side, label_part_no=label_part)
        return Part(**cleaned)

    @staticmethod
    def _render_part(part):
        return {field: value for field, value in asdict(part).items() if field not in ("size", "part_no")}

    @staticmethod
    def _lookup(raw, identity):
        model, part_no = identity
        if model == TEST_MODEL or part_no == TEST_PART_NO:
            raise CatalogError("TEST_PROTECTED")
        item = next((item for item in raw["products"] if (item["model"], item["part_no"]) == identity), None)
        if item is None or not PartCatalog.part(item).enabled:
            raise CatalogError("PART_NOT_FOUND")
        return item

    def add(self, fields):
        part = None

        def change(raw):
            nonlocal part
            part = self._validated(fields, raw["products"])
            if any(item["part_no"] == part.part_no for item in raw["products"]):
                raise CatalogError("DUPLICATE_PART", field="part_no")
            active = [item for item in raw["products"] if item.get("enabled", True) and "calibration_g" in item]
            selected_part = raw.get("selected_part")
            selected = next((item for item in active if item["part_no"] == selected_part), active[0])
            raw["products"].append({
                "part_no": part.part_no, "model": part.size, "name": part.part_no,
                "label_mode": selected["label_mode"], "scanner": part.side or "ANY",
                "render_part": self._render_part(part),
            })

        self.manager.apply(change, reason="catalog")
        return part

    def update(self, identity, fields):
        if set(fields) - set(FORM_FIELDS):
            raise CatalogError("INVALID_PART_FIELDS")
        for field, expected in zip(("size", "part_no"), identity):
            if field in fields and fields[field] != expected:
                raise CatalogError("IDENTITY_READONLY", field=field)
        part = None

        def change(raw):
            nonlocal part
            item = self._lookup(raw, identity)
            existing = self.part(item)
            merged = {key: getattr(existing, key) for key in FORM_FIELDS}
            part = self._validated({**merged, **fields}, raw["products"])
            item["render_part"] = self._render_part(part)

        self.manager.apply(change, reason="catalog")
        return part

    def delete(self, identity):
        previous = None

        def change(raw):
            nonlocal previous
            item = self._lookup(raw, identity)
            previous = self.part(item)
            item["enabled"] = False

        self.manager.apply(change, reason="catalog")
        return previous
