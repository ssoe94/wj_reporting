"""Gate item inspection on a single, visible bracket in the camera image."""

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .inspector import MAX_PIXELS, _integer, load_reference, load_settings


CAPTURE_STATES = ("normal", "no_product", "out_of_position", "occluded", "overlap", "abnormal")
PLAY_WIDTH, PLAY_HEIGHT = (306, 256)
SHAPE = (PLAY_HEIGHT, PLAY_WIDTH)
SUPPORT_CLOSE = np.ones((7, 5), np.uint8)
SMALL_KERNEL = np.ones((3, 3), np.uint8)


@dataclass(frozen=True)
class Component:
    x: int
    y: int
    width: int
    height: int
    area: int
    top_area: int = 0

    @property
    def end(self):
        return self.y + self.height

    @property
    def center_x(self):
        return self.x + self.width / 2


@dataclass(frozen=True)
class CaptureCheck:
    state: str
    reason: str
    support: int = 0
    bright_area: int = 0
    body_complete: bool = False


def components(mask, minimum_area, minimum_height, minimum_width, measure_top=False):
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    band_support = np.bincount(labels[:14].ravel(), minlength=len(stats)) if measure_top else None
    result = []
    for index, (x, y, width, height, area) in enumerate(stats[1:].tolist(), 1):
        if area >= minimum_area and height >= minimum_height and width >= minimum_width:
            top = int(band_support[index]) if band_support is not None else 0
            result.append(Component(x, y, width, height, area, top))
    return result


def arriving_chain(dark, highlights):
    """Look for overlapping/in-line bracket evidence extending from the top edge.

    A following piece visible at the bottom alone does not invalidate a clear
    bracket. Require top-edge material plus a connected long rail, another
    in-line segment, or a repeat of the long label shape.
    """
    for leading in dark:
        if leading.y > 8 or leading.top_area < 240:
            continue
        if leading.height >= 222:
            return True
        for following in dark:
            if (following != leading and following.height >= 30 and following.area >= 260
                    and abs(following.center_x - leading.center_x) <= 32
                    and -10 <= following.y - leading.end <= 44 and following.end >= 170):
                return True
        for first in highlights:
            if first.height < 18 or first.width > 16 or abs(first.center_x - leading.center_x) > 28:
                continue
            if any(abs(second.center_x - first.center_x) <= 25 and second.y - first.y >= 75
                   and second.height >= 18 and second.width <= 16 for second in highlights):
                return True
    return False


def complete_bracket_in_station(bracket, belt_width):
    """Provide framing evidence without interpreting any fitted item or face."""
    fragments = sorted((part for part in bracket if part.height >= 45 and part.area >= 650), key=lambda r: r.y)
    if len(fragments) == 1:
        part = fragments[0]
    elif len(fragments) == 2:
        first, last = fragments
        gap = last.y - first.end
        overlap = min(first.x + first.width, last.x + last.width) - max(first.x, last.x)
        # A specular band can break the dark outline. Require a single,
        # strongly overlapping axial footprint with only a narrow gap.
        if (not 0 <= gap <= 28 or max(first.height, last.height) > 120
                or overlap < .65 * min(first.width, last.width)):
            return False
        x = min(first.x, last.x)
        right = max(first.x + first.width, last.x + last.width)
        part = Component(x, first.y, right - x, last.end - first.y, first.area + last.area)
    else:
        return False
    center_y = part.y + part.height / 2
    return (160 <= part.height <= 202 and 15 <= part.width <= 88
            and 8 <= part.area / part.height <= 31
            and 7 <= part.y and part.end <= 248 and 96 <= center_y <= 150
            and 3 <= part.x and part.x + part.width <= belt_width - 3)


class CaptureGate:
    """Low-cost foreground check followed by confirmation of all three regions."""

    def __init__(self, config, directory):
        directory = Path(directory)
        self.background = load_reference(directory, config["background"])
        if self.background.shape != SHAPE:
            raise ValueError("Capture background must be 306×256 grayscale")
        left, right = config["belt_x"]
        _integer(left, "belt_x start", 0, PLAY_WIDTH - 48)
        _integer(right, "belt_x end", left + 48, PLAY_WIDTH)
        self.belt = slice(left, right)
        self.base_belt = self.background[:, self.belt].astype(np.int16)
        self.dark_delta = _integer(config["dark_delta"], "dark_delta", 10, 70)
        self.hot_delta = _integer(config["hot_delta"], "hot_delta", 20, 90)
        self.hot_area = _integer(config["hot_area"], "hot_area", 300, 5000)

    @classmethod
    def from_path(cls, path):
        path = Path(path)
        return cls(load_settings(path), path.parent)

    def precheck(self, image):
        if (not isinstance(image, np.ndarray) or image.ndim != 2 or image.dtype != np.uint8
                or min(image.shape) < PLAY_HEIGHT or image.size > MAX_PIXELS):
            return CaptureCheck("abnormal", "invalid_frame_format")
        height, width = image.shape
        if abs(width * PLAY_HEIGHT - height * PLAY_WIDTH) > .006 * height * PLAY_WIDTH:
            return CaptureCheck("abnormal", "invalid_frame_aspect")
        miniature = cv2.resize(image, (PLAY_WIDTH, PLAY_HEIGHT), interpolation=cv2.INTER_AREA)
        belt = miniature[:, self.belt]
        coarse = belt[::5, ::5]
        if np.std(coarse) < 5 or np.mean((coarse <= 6) | (coarse >= 249)) > .72:
            return CaptureCheck("abnormal", "flat_or_clipped_frame")
        difference = np.subtract(belt, self.base_belt, dtype=np.int16)
        # Exposure shift is derived from a sparse lattice dominated by the belt.
        difference -= int(np.median(difference[::6, ::6]))
        hot = ((difference >= self.hot_delta) & (belt >= 182)).astype(np.uint8)
        hot = cv2.morphologyEx(hot, cv2.MORPH_CLOSE, SMALL_KERNEL)
        highlights = components(hot, 85, 7, 3)
        max_bright = max((p.area for p in highlights), default=0)
        if any(p.area >= self.hot_area and p.width >= 18 and p.height >= 14
               and p.y < 222 and p.end > 12 for p in highlights):
            return CaptureCheck("occluded", "large_bright_foreground", bright_area=max_bright)
        dark = ((difference <= -self.dark_delta) & (belt < 154)).astype(np.uint8)
        dark = cv2.morphologyEx(dark, cv2.MORPH_CLOSE, SUPPORT_CLOSE)
        dark = cv2.morphologyEx(dark, cv2.MORPH_OPEN, SMALL_KERNEL)
        bracket = components(dark, 125, 20, 6, measure_top=True)
        if not bracket:
            return CaptureCheck("no_product", "no_bracket_foreground", bright_area=max_bright)
        if arriving_chain(bracket, highlights):
            return CaptureCheck("overlap", "connected_or_in_line_bracket_foreground", len(bracket), max_bright)
        return CaptureCheck("pending", "bracket_foreground_detected", len(bracket), max_bright,
                            complete_bracket_in_station(bracket, belt.shape[1]))

    def confirm(self, initial, registration, all_crops_visible):
        if initial.state != "pending":
            return initial
        regions = registration.get("region_valid", {})
        kwargs = {"support": initial.support, "bright_area": initial.bright_area, "body_complete": initial.body_complete}
        if ("upper_socket_adjacent_structure" in registration.get("region_reasons", {}).values()
                or registration["reason"] in {"multiple_bracket_poses", "upper_socket_clearance_not_confirmed"}):
            return CaptureCheck("overlap", "neighboring_bracket_structure", **kwargs)
        if set(regions) == {"upper", "center", "lower"} and all(regions.values()) and all_crops_visible:
            return CaptureCheck("normal", "single_bracket_all_regions_confirmed", **kwargs)
        return CaptureCheck("out_of_position", registration["reason"], **kwargs)
