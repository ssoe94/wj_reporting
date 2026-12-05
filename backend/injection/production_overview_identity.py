"""Overview-only C/T identity; do not change production-plan allocation."""
import re

from production.cavity import normalize_part_no


def normalize_ct_part_no(value):
    return re.sub(r'\s*\(\s*\d+\s*#\s*\)\s*$', '', normalize_part_no(value)).strip()


def normalize_history_part_no(value):
    """Exclude placeholders without changing production allocation identities."""
    name = normalize_ct_part_no(value)
    return name if any(character.isalnum() for character in name) else ''
