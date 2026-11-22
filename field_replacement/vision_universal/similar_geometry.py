"""Propose region positions from the measured scale of a similar bracket."""

import math

import cv2
import numpy as np

from .engine import PoseUnavailable, frame_for
from .recipe import box, inside


def absolute_regions(slot):
    """Convert the sealed recipe's relative regions to source-picture pixels."""
    anchors = {anchor["id"]: box(anchor["box"]) for anchor in slot["alignment"]["anchors"]}
    regions = {}
    for item in slot["items"]:
        if item["type"] != "capture":
            x, y, width, height = box(item["roi"])
            left, top, _, _ = anchors[item["anchor"]]
            regions[item["id"]] = [left + x, top + y, width, height]
    return regions


def _image(image, size):
    if (isinstance(image, np.ndarray) and image.dtype == np.uint8
            and image.ndim == 3 and image.shape[2] == 3):
        image = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    return frame_for(image, size)


def _foreground(image):
    """Use an unambiguous elongated silhouette when no source bounds are known."""
    height, width = image.shape
    border = np.concatenate((image[0], image[-1], image[:, 0], image[:, -1]))
    threshold, foreground = cv2.threshold(image, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if np.median(border) > threshold:
        foreground = cv2.bitwise_not(foreground)
    foreground = cv2.morphologyEx(foreground, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(foreground)
    options = []
    for x, y, w, h, area in stats[1:]:
        if (x > 1 and y > 1 and x + w < width - 1 and y + h < height - 1
                and min(w, h) >= 8 and max(w, h) >= 1.65 * min(w, h)
                and area >= max(64, width * height * .005) and area >= w * h * .22):
            options.append((int(area), [int(x), int(y), int(w), int(h)]))
    options.sort(reverse=True)
    if not options or (len(options) > 1 and options[1][0] >= .6 * options[0][0]):
        return None
    return options[0][1]


def _edges(image):
    smooth = cv2.GaussianBlur(image, (3, 3), .7)
    dx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0)
    dy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1)
    return cv2.magnitude(dx, dy)


def _resize(image, width, height):
    method = cv2.INTER_AREA if width < image.shape[1] else cv2.INTER_LINEAR
    return cv2.resize(image, (width, height), interpolation=method)


def _matches(picture, source, sizes):
    for width, height in sizes:
        template = _resize(source, width, height)
        if template.std() < 2:
            continue
        scores = cv2.matchTemplate(picture, template, cv2.TM_CCOEFF_NORMED)
        # A clipped placement does not establish the bracket's endpoints.
        scores[:2] = scores[-2:] = -1
        scores[:, :2] = scores[:, -2:] = -1
        _, first, _, (x, y) = cv2.minMaxLoc(scores)
        yield first, x, y, width, height
        gap_x, gap_y = max(3, width // 8), max(3, height // 8)
        scores[max(0, y - gap_y):y + gap_y + 1, max(0, x - gap_x):x + gap_x + 1] = -1
        _, second, _, (x, y) = cv2.minMaxLoc(scores)
        yield second, x, y, width, height


def _same_location(first, second):
    _, x, y, width, height = first
    _, a, b, w, h = second
    return (abs(x + width / 2 - a - w / 2) <= max(4, width * .12)
            and abs(y + height / 2 - b - h / 2) <= max(4, height * .12)
            and abs(max(w, h) - max(width, height)) <= max(4, max(width, height) * .12))


def _end_evidence(template, picture):
    if template.shape[0] < template.shape[1]:
        template, picture = template.T, picture.T
    length = max(4, template.shape[0] // 3)
    for inset in (slice(None, length), slice(-length, None)):
        reference, observed = template[inset], picture[inset]
        if min(reference.std(), observed.std()) < 2:
            return False
        score = cv2.matchTemplate(observed, reference, cv2.TM_CCOEFF_NORMED)[0, 0]
        if not np.isfinite(score) or score < .42:
            return False
    return True


def _placement(picture, template):
    target_h, target_w = picture.shape
    h, w = template.shape
    smallest = max(.18, 8 / min(w, h), 22 / max(w, h))
    largest = min(3.5, (target_w - 5) / w, (target_h - 5) / h)
    if not smallest < largest:
        return None
    samples = math.ceil(math.log(largest / smallest, 1.045)) + 1
    sizes = {(round(w * scale), round(h * scale)) for scale in np.geomspace(smallest, largest, samples)}
    coarse = sorted(_matches(picture, template, sorted(sizes)), reverse=True)
    if not coarse or coarse[0][0] < .55:
        return None
    length = max(coarse[0][3:])
    original = max(w, h)
    margin = max(1, math.ceil(length * .046))
    fine = {(round(w * step / original), round(h * step / original))
            for step in range(length - margin, length + margin + 1)
            if smallest <= step / original <= largest}
    ranked = sorted([*coarse, *_matches(picture, template, sorted(fine - sizes))], reverse=True)
    first, *others = ranked
    score, x, y, width, height = first
    if score < .65 or any(candidate[0] > score - .07 and not _same_location(first, candidate) for candidate in others):
        return None
    view = picture[y:y + height, x:x + width]
    return first if _end_evidence(_resize(template, width, height), view) else None


def scale_regions(source_image, target_image, *, source_size, target_size, regions, source_bounds=None):
    """Return a proposed bracket length ratio and new boxes; never approve them."""
    try:
        source = _image(source_image, source_size)
        target = _image(target_image, target_size)
    except PoseUnavailable:
        return None
    bounds = box(source_bounds) if source_bounds is not None else _foreground(source)
    if bounds is None or not inside(bounds, source_size) or min(bounds[2:]) < 8:
        return None
    left, top, width, height = bounds
    template = _edges(source)[top:top + height, left:left + width]
    match = _placement(_edges(target), template)
    if match is None:
        return None
    _, x, y, w, h = match
    ratio = max(w, h) / max(width, height)
    boxes = {}
    for code, region in regions.items():
        a, b, rw, rh = box(region)
        x1, y1 = round(x + (a - left) * ratio), round(y + (b - top) * ratio)
        x2, y2 = round(x + (a + rw - left) * ratio), round(y + (b + rh - top) * ratio)
        result = [x1, y1, x2 - x1, y2 - y1]
        if inside(result, target_size) and min(result[2:]) >= 4:
            boxes[code] = result
    return {"ratio": round(ratio, 4), "boxes": boxes} if boxes else None
