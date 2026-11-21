"""Optional 300 dpi Code 128 B width trial, embedded as a monochrome ZPL field.

Round cumulative module boundaries, not individual bars, so rounding cannot
accumulate across the symbol. Native ZPL remains the 100% default.
"""
import re
from barcode.charsets import code128
from .label_output import LabelOutputError


def symbol_bits(value):
    if not value or any(not 32 <= ord(char) <= 126 for char in value):
        raise LabelOutputError('LABEL_CONTENT_INVALID', 'Code128 B requires printable ASCII')
    codes = [104] + [ord(char) - 32 for char in value]
    checksum = (104 + sum(index * code for index, code in enumerate(codes[1:], 1))) % 103
    return ''.join(code128.CODES[code] for code in codes + [checksum]) + code128.STOP + '11'


def scaled_bits(value, percent):
    bits = symbol_bits(value)
    # Original narrow module is two printer dots. Integer arithmetic gives
    # deterministic half-up rounding of every boundary at 2.4 dots for 120%.
    positions = [(index * 2 * percent + 50) // 100 for index in range(len(bits) + 1)]
    return ''.join(bit * (positions[index + 1] - positions[index]) for index, bit in enumerate(bits))


def packed_row(bits):
    padded = bits + '0' * (-len(bits) % 8)
    return bytes(int(padded[index:index + 8], 2) for index in range(0, len(padded), 8))


def widen_field(field, barcode, percent, axis_start, axis_length):
    match = re.search(r'\^BC([NR]),(\d+)', field)
    if not match or percent == 100:
        return field
    origin = re.match(r'\^FO(-?\d+),(-?\d+)', field)
    if origin is None:
        raise LabelOutputError('LABEL_LAYOUT_INVALID', 'Barcode origin missing')
    x, y = map(int, origin.groups())
    orientation, height = match[1], int(match[2])
    original_width = len(symbol_bits(barcode)) * 2
    bits = scaled_bits(barcode, percent)
    width = len(bits)
    shift = (width - original_width) // 2
    start = (x if orientation == 'N' else y) - shift
    quiet = (20 * percent + 99) // 100
    if start - quiet < axis_start or start + width + quiet > axis_start + axis_length:
        raise LabelOutputError('LABEL_CONTENT_OVERFLOW', 'Expanded barcode and quiet zones exceed this label')
    x, y = (start, y) if orientation == 'N' else (x, start)
    return graphic_field(x, y, orientation, height, bits)


def graphic_field(x, y, orientation, height, bits):
    """Pack the scan-axis bits as an uncompressed ZPL graphic."""
    if orientation == 'N':
        row = packed_row(bits)
        data, row_bytes = row * height, len(row)
    else:
        black, white = packed_row('1' * height), packed_row('0' * height)
        data = b''.join(black if bit == '1' else white for bit in bits)
        row_bytes = len(black)
    return f'^FO{x},{y}^GFA,{len(data)},{len(data)},{row_bytes},{data.hex().upper()}^FS'
