"""Signed registration in millimetres, independent of label field geometry."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

OFFSET_KEYS = ('print_offset_x_mm', 'print_offset_y_mm')


def normalize_offset(value):
    try:
        if isinstance(value, bool):
            raise ValueError('invalid offset')
        number = Decimal(str(value))
        if not number.is_finite() or abs(number) > 10:
            raise ValueError('invalid offset')
        number = number.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)
        return format(number if number else Decimal('0.0'), '.1f')
    except (InvalidOperation, TypeError) as exc:
        raise ValueError('invalid offset') from exc


def offset_dots(value):
    return int((Decimal(normalize_offset(value)) * 300 / Decimal('25.4'))
               .to_integral_value(rounding=ROUND_HALF_UP))
