"""Translate the installed notebook's approved settings without modifying them."""

from pathlib import Path

from field_agent.protocol import encode
from field_agent.weigh.issuer_policy import prepare_policy
from field_pilot.diagnostics import bounded_json

from .native.label_elements import SETTING
from .native.print_offsets import OFFSET_KEYS
from .render import ApprovedSettings


def prepare_config(legacy_root, output, policy_path):
    legacy_root = Path(legacy_root).resolve(strict=True)
    output = Path(output)
    if not output.is_absolute() or output.resolve().is_relative_to(legacy_root):
        raise ValueError("Write a new configuration outside the old installation")
    policy = prepare_policy(policy_path)
    app = bounded_json(legacy_root / "config" / "app_settings.json", 256 * 1024)
    scanner = bounded_json(legacy_root / "config" / "scanner_settings.json", 512 * 1024)
    catalog = bounded_json(legacy_root / "config" / "parts.json", 512 * 1024)
    profiles = bounded_json(legacy_root / "data" / "scale_weight_profiles.json", 512 * 1024)
    if app.get("completion_mode") != "automatic" or app.get("printer_mode") != "idprt_usb":
        raise ValueError("Automatic USB/ZPL commissioning must match the installed imm11 configuration")
    if app.get("idprt_command_language") != "zpl" or app.get("label_mode") not in ("device", "peel"):
        raise ValueError("Explicit native ZPL and label mode are required")
    if not scanner.get("enabled"):
        raise ValueError("Review the inactive legacy scanner setup before changing owners")
    by_part = {(row["size"], row["part_no"]): row for row in profiles["profiles"]}
    products = []
    codes = set()
    for item in catalog["parts"]:
        if item["enabled"] is not True:
            continue
        part_no, size = item["part_no"], item["size"]
        matching = {grant["namespace"] for grant in policy["grants"] if grant["part_no"] == part_no}
        if not matching:
            continue
        if len(matching) != 1:
            raise ValueError("A configured PART has ambiguous namespace")
        if not item["label_part_no"].startswith("MEZ"):
            raise ValueError("Review resolved original label text before enabling this PART")
        profile = by_part.get((size, part_no))
        if not profile:
            raise ValueError("Missing exact PART/model calibration")
        rules = scanner.get("part_rules", []) if scanner.get("lane_policy") == "handoff" else []
        match = [rule for rule in rules if part_no.startswith(rule.get("part_no", "\0"))]
        lane = max(match, key=lambda row: len(row["part_no"]))["scanner"] if match else "ANY"
        products.append({
            "part_no": part_no, "name": part_no, "model": size,
            "unit_weight_g": profile["unit_weight_g"], "calibration_g": profile["calibration_g"],
            "calibrated_at": profile["calibrated_at"], "scanner": lane, "label_mode": app["label_mode"],
            "render_part": {key: val for key, val in item.items() if key not in {"part_no", "size"}},
        })
        codes.update(matching)
    selected = app.get("startup_part_no")
    if len(codes) != 1 or selected not in {product["part_no"] for product in products}:
        raise ValueError("Use the current configured PART and its exact issuer grant")
    namespace, = codes
    printer_fields = {"printer_mode", "idprt_device_path", "idprt_command_language",
                      "printer_host", "printer_port", "windows_printer"}
    signal_fields = {"light_mode", "light_device_path", "light_serial_port"}
    render_fields = {
        "dpi", "max_print_width_mm", "zpl_darkness", "zpl_speed", "left_offset", "upper_offset",
        "small_column_gap_mm", "vertical_column_gap_mm", "barcode_width_by_model",
        "small_label_revision_by_model", SETTING, *OFFSET_KEYS,
    }
    raw = {
        "mode": "production", "site_code": namespace[0], "vendor_code": namespace[1:],
        "selected_part": selected, "products": products,
        "devices": {
            "scale": {"port": app["scale_port"], "baudrate": 9600},
            "printer": {key: app[key] for key in printer_fields if key in app},
            "signal": {key: app[key] for key in signal_fields if key in app},
            "scanner": {key: val for key, val in scanner.items() if key not in {"part_rules", "lane_policy"}},
        },
        "render": {"language": "zpl", "config": {key: app[key] for key in render_fields if key in app}},
    }
    ApprovedSettings(raw, output.parent)
    with output.open("xb") as stream:
        stream.write(encode(raw) + b"\n")
    return {"config_prepared": True, "products": len(products), "production_devices_opened": False}
