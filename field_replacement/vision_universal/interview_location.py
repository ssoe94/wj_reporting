"""Find a conservative rectangle from good and missing-part teaching photos."""

import cv2
import numpy as np

from .engine import frame_for


def _register(reference, image):
    if np.array_equal(image, reference):
        return image
    shift, response = cv2.phaseCorrelate(reference.astype(np.float32), image.astype(np.float32))
    h, w = reference.shape
    if (not np.isfinite((*shift, response)).all() or response < .08
            or abs(shift[0]) > w * .035 or abs(shift[1]) > h * .035):
        return None
    matrix = np.float32([[1, 0, -shift[0]], [0, 1, -shift[1]]])
    return cv2.warpAffine(image, matrix, (w, h), borderMode=cv2.BORDER_REFLECT)


def propose_box(good, defect, size):
    if len(good) < 3 or len(defect) < 3:
        return None
    reference = frame_for(good[0], size)
    good = [_register(reference, frame_for(frame, size)) for frame in good]
    defect = [_register(reference, frame_for(frame, size)) for frame in defect]
    if any(frame is None for frame in (*good, *defect)):
        return None
    base = np.median(good, axis=0)
    delta = base - np.median(defect, axis=0)
    delta -= np.median(delta)
    noise = np.median(np.abs(np.asarray(good, dtype=np.float32) - base), axis=0)
    threshold = max(18, float(np.median(np.abs(delta))) * 5)
    mask = (np.abs(delta) > threshold + noise * 3).astype(np.uint8)
    h, w = reference.shape
    border = max(2, round(min(w, h) * .025))
    mask[:border] = mask[-border:] = 0
    mask[:, :border] = mask[:, -border:] = 0
    kernel = np.ones((3, 3), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    candidates = sorted([list(map(int, component)) for component in stats[1:]
                         if component[4] >= max(8, w * h * .00075)], key=lambda component: -component[4])
    if not candidates:
        return None
    x, y, bw, bh, area = candidates[0]
    if (min(bw, bh) < 4 or bw * bh > w * h * .22
            or len(candidates) > 1 and area < sum(other[4] for other in candidates) * .65):
        return None
    pad = max(3, round(max(bw, bh) * .16))
    left, top = max(0, x - pad), max(0, y - pad)
    return [left, top, min(w, x + bw + pad) - left, min(h, y + bh + pad) - top]
