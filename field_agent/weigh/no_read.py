"""Interpret explicitly configured scanner No-Read frames without regex evaluation."""

import re

from .label_code import DAY_CODES, MONTH_CODES
from .serials import BASE34_DIGITS


# Any valid WJ label has at least one PART character, a three-character
# namespace and a date/serial tail. Do not accept patterns that could hide it.
_LABEL_SHAPE = re.compile(
    rf"[A-Z0-9][A-Z0-9_.-]{{0,31}}[A-Z0-9]{{3}}[0-9][{MONTH_CODES}][{DAY_CODES}][{BASE34_DIGITS}]{{4}}",
    re.ASCII,
)
_LABEL_CHARACTER = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-")


class NoReadMatch:
    """Full-frame literals and suffix wildcards after a non-label separator."""

    def __init__(self, patterns=None):
        if patterns is None:
            patterns = []
        if not isinstance(patterns, (list, tuple)) or len(patterns) > 16:
            raise ValueError("Use a list of up to 16 No-Read patterns")
        exact, prefixes = set(), set()
        for value in patterns:
            if (not isinstance(value, str) or not 1 <= len(value) <= 64
                    or any(ord(char) < 32 or ord(char) > 126 for char in value)):
                raise ValueError("No-Read patterns must be 1–64 printable ASCII characters")
            token = value.strip().upper()
            if token.startswith("#"):
                token = token[1:]
            if not token or _LABEL_SHAPE.fullmatch(token):
                raise ValueError("No-Read patterns cannot be empty or match a valid label")
            if "*" not in token:
                exact.add(token)
                continue
            prefix = token[:-1]
            if (len(prefix) < 2 or token.count("*") != 1 or not token.endswith("*")
                    or prefix[-1] in _LABEL_CHARACTER):
                raise ValueError("No-Read prefix wildcard must follow a separator")
            prefixes.add(prefix)
        self.exact = frozenset(exact)
        self.prefixes = tuple(sorted(prefixes))

    def matches(self, framed):
        token = framed.upper()
        return token in self.exact or token.startswith(self.prefixes)
