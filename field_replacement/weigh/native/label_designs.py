"""Named base designs, independent of a PART's immutable production identity."""

DESIGN_IDS = ("auto", "vertical_ab", "small_standard", "small_oled")
AB_MODELS = ("55", "65")
SMALL_MODELS = ("75", "85", "OLED 55 - C7/97")
THREE_COLUMN_MODELS = ("75", "85")


class LabelDesignError(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def compatible_designs(model):
    if str(model) in AB_MODELS:
        return ("auto", "vertical_ab")
    if str(model) in SMALL_MODELS:
        return ("auto", "small_standard", "small_oled")
    return ()


def resolve_design(part):
    model = str(part.size)
    choices = compatible_designs(model)
    if not choices:
        raise LabelDesignError("LABEL_LAYOUT_UNSUPPORTED", "Unknown production label model: " + model)
    design = getattr(part, "label_design", "auto")
    if design not in choices:
        raise LabelDesignError("LABEL_DESIGN_INVALID", "The base design does not match this model")
    if design != "auto":
        return design
    return "vertical_ab" if model in AB_MODELS else (
        "small_oled" if model == "OLED 55 - C7/97" else "small_standard")


def model_text(part):
    custom = getattr(part, "label_model_text", "").strip()
    if custom:
        return custom
    return {"55": "50/55", "65": "60/65", "75": "70/75/86", "85": "85",
            "OLED 55 - C7/97": "55/65"}.get(str(part.size), str(part.size))
