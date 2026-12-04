"""Validate the full approved station snapshot without accepting printer/serial commands."""
import re

from .label_format import PART, canonical, normalize, preview


def require(condition, code):
    if not condition:
        raise ValueError(code)


def keys(value, names):
    require(isinstance(value, dict) and set(value) == set(names.split()), "invalid_fields")


def items(value, limit):
    require(isinstance(value, list) and len(value) <= limit, "list_limit")
    return value


def text(value, limit, *, empty=False):
    require(isinstance(value, str) and ((empty and value == "") or
            (value.isprintable() and value == value.strip() and 1 <= len(value) <= limit)), "invalid_text")
    return value


def validate(document, station_id):
    keys(document, "parts reading_rules labels settings")
    require(len(canonical(document)) <= 48 * 1024, "document_too_large")
    settings = document["settings"]
    keys(settings, "model_groups ports printer")
    groups = [text(v, 48) for v in items(settings["model_groups"], 32)]
    require(len(groups) == len(set(groups)), "duplicate_model_group")
    text(settings["printer"], 120, empty=True)
    ports = settings["ports"]
    require(isinstance(ports, dict) and not set(ports) - {"scanner_a", "scanner_b", "scale", "reader"}, "invalid_ports")
    for v in ports.values():
        require(isinstance(v, str) and re.fullmatch(r"COM[1-9][0-9]{0,2}", v), "invalid_ports")
    require(len(set(ports.values())) == len(ports), "duplicate_port")
    parts = {}
    for row in items(document["parts"], 250):
        keys(row, "part_no enabled model_group side")
        part = text(row["part_no"], 32)
        require(PART.fullmatch(part) and part not in parts, "invalid_part")
        require(type(row["enabled"]) is bool and row["side"] in ("", "A", "B")
                and row["model_group"] in groups, "invalid_part")
        parts[part] = row
    rules = set()
    for rule in items(document["reading_rules"], 250):
        keys(rule, "part_no prefix min_length max_length")
        part = text(rule["part_no"], 32)
        require(part in parts and part not in rules, "invalid_rule_part")
        prefix = text(rule["prefix"], 64, empty=True)
        lo, hi = rule["min_length"], rule["max_length"]
        require(type(lo) is int and type(hi) is int and 1 <= lo <= hi <= 128 and len(prefix) <= hi
                and re.fullmatch(r"[A-Za-z0-9_.:/-]*", prefix), "invalid_reading_rule")
        rules.add(part)
    scopes, labels = set(), []
    for label in items(document["labels"], 24):
        normalized = normalize(label)
        preview(normalized)
        for part in normalized["parts"]:
            require(part in parts and part not in scopes, "invalid_label_part_scope")
            require(parts[part]["enabled"], "disabled_label_part")
            require(not (station_id == "imm11" and part == "MAM66002511"), "weight_count_only")
            scopes.add(part)
        labels.append(normalized)
    return {**document, "labels": labels}
