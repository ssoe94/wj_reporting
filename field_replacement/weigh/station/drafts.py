"""Write verifiable maintenance drafts outside the active approved configuration."""

from uuid import uuid4

from field_pilot.diagnostics import bounded_json, write_json

from ..native.print_offsets import normalize_offset
from ..render import ApprovedSettings


def _draft(data, change):
    raw = bounded_json(data / 'weigh.json', 512 * 1024)
    change(raw)
    ApprovedSettings(raw, data)
    folder = data / 'setting-drafts'
    folder.mkdir(exist_ok=True)
    path = folder / ('weigh-' + uuid4().hex + '.json')
    write_json(path, raw)
    return path


def draft_profile(data, profile):
    def change(raw):
        product = next((item for item in raw['products']
                        if (item['model'], item['part_no']) == profile.key), None)
        if product is None:
            raise ValueError('Calibration product no longer belongs to the approved catalog')
        product.update(unit_weight_g=str(profile.unit_weight_g),
                       calibration_g=[str(weight) for weight in profile.calibration_g],
                       calibrated_at=profile.calibrated_at)
    return _draft(data, change)


def draft_tuning(data, model, density, width, offsets):
    if type(density) is not int or not 0 <= density <= 30 or width not in (100, 120):
        raise ValueError('Invalid printer settings')
    x, y = (normalize_offset(value) for value in offsets)

    def change(raw):
        tuning = raw['render']['config']
        tuning.update(zpl_darkness=density, print_offset_x_mm=x, print_offset_y_mm=y)
        tuning.setdefault('barcode_width_by_model', {})[model] = width
    return _draft(data, change)
