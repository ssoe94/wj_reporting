"""Overview-only C/T identity; do not change production-plan allocation."""
import re

from production.cavity import normalize_part_no


def normalize_ct_part_no(value):
    return re.sub(r'\s*\(\s*\d+\s*#\s*\)\s*$', '', normalize_part_no(value)).strip()
