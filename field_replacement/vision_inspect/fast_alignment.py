"""Coarse-to-fine bracket registration for single-thread replay."""

import math
from time import perf_counter_ns

import cv2
import numpy as np

from .bracket_alignment import BracketAligner, _edge_map
from .inspector import Box


def _shifted_pose(pose, x, y):
    local = pose.copy()
    local[:, 2] += pose[:, 0] * x + pose[:, 1] * y
    return local


class _MaskedSearch:
    """Precompute the spectra for exact binary-masked normalized correlation."""

    _INVERSE = cv2.DFT_REAL_OUTPUT | cv2.DFT_INVERSE | cv2.DFT_SCALE

    def __init__(self, shape, templates):
        self._padded = np.empty(tuple(cv2.getOptimalDFTSize(value) for value in shape), np.float32)
        self.bank = []
        for template, mask in templates:
            weights = (mask != 0).astype(np.float32)
            count = float(weights.sum())
            center = (template - float((template * weights).sum()) / count) * weights
            energy = float(np.sum(center * center))
            shape_out = tuple(old - new + 1 for old, new in zip(shape, template.shape, strict=True))
            self.bank.append((self._dft(center), self._dft(weights), count, max(energy, .001), shape_out))

    def _dft(self, image):
        h, w = image.shape
        self._padded.fill(0)
        self._padded[:h, :w] = image
        return cv2.dft(self._padded, nonzeroRows=h)

    def _cross(self, image, template, shape):
        rows, cols = shape
        spectrum = cv2.mulSpectrums(image, template, 0, conjB=True)
        return cv2.dft(spectrum, flags=self._INVERSE, nonzeroRows=rows)[:rows, :cols]

    def responses(self, image):
        signal = self._dft(image)
        square = self._dft(cv2.multiply(image, image, dtype=cv2.CV_32F))
        for template, weights, count, energy, shape in self.bank:
            numerator = self._cross(signal, template, shape)
            first = self._cross(signal, weights, shape)
            variance = self._cross(square, weights, shape)
            variance -= first * first / count
            low_contrast = variance < count * .02
            np.maximum(variance, count * .02, out=variance)
            variance *= energy
            np.sqrt(variance, out=variance)
            numerator /= variance
            numerator[low_contrast] = -1
            yield numerator


class FastBracketAligner(BracketAligner):
    """Reuse a shared coarse transform and warp just the structural search windows."""

    def __init__(self, raw_reference, settings):
        super().__init__(raw_reference, settings)
        self._coarse_search = _MaskedSearch(self.coarse_size[::-1], [
            (template, mask) for _, template, mask, _ in self.coarse_templates
        ])
        self._search_groups = []
        for zone in ("center", "upper", "lower"):
            indices = self.zone_indices[zone]
            boxes = [self.anchors[index].box for index in indices]
            x = min(box.x for box in boxes) - self.margin_x - 2
            y = min(box.y for box in boxes) - self.margin_y - 2
            right = max(box.x + box.w for box in boxes) + self.margin_x + 2
            bottom = max(box.y + box.h for box in boxes) + self.margin_y + 2
            group = Box(max(0, x), max(0, y), min(self.size[0], right) - max(0, x),
                        min(self.size[1], bottom) - max(0, y))
            searches = []
            for index, box in zip(indices, boxes, strict=True):
                search = Box(box.x - self.margin_x, box.y - self.margin_y,
                             box.w + 2 * self.margin_x, box.h + 2 * self.margin_y)
                if not search.inside(*self.size):
                    raise ValueError("bracket anchor search extends beyond the reference")
                local = Box(search.x - group.x, search.y - group.y, search.w, search.h)
                anchor = self.anchors[index]
                masked = cv2.countNonZero(anchor.mask) != anchor.mask.size
                matcher = _MaskedSearch((search.h, search.w), [(anchor.template, anchor.mask)]) if masked else None
                searches.append((index, local, anchor.template, matcher))
            buffer = np.empty((group.h, group.w), np.uint8)
            self._search_groups.append((zone, group, searches, buffer))

    def _prepare_warp(self):
        # Piecewise affine output needs only the shared aligned frame.
        self._coarse_center = (*((self.coarse_origin + .5) * self.pose_scale - .5), 1.)

    def _coarse_responses(self, feature):
        return self._coarse_search.responses(feature)

    def _coarse_poses(self, gray):
        start = perf_counter_ns()
        rest = super()._coarse_poses(gray)
        first = next(rest, None)
        self._coarse_time = (perf_counter_ns() - start) / 1e6
        if first is not None:
            _, pose = first
            self._best_flange = tuple(round(float(value), 2) for value in pose @ self._coarse_center)
            yield first
            yield from rest

    def _responses_at_pose(self, gray, pose):
        responses = [None] * len(self.anchors)
        for zone, group, searches, buffer in self._search_groups:
            local = _shifted_pose(pose, group.x, group.y)
            cv2.warpAffine(gray, local, (group.w, group.h), dst=buffer,
                           flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
            feature = _edge_map(buffer)
            for index, box, template, matcher in searches:
                window = box.crop(feature)
                if matcher is None:
                    responses[index] = cv2.matchTemplate(window, template, cv2.TM_CCOEFF_NORMED)
                else:
                    responses[index] = next(matcher.responses(window))
            if zone == "center" and len(self._mounting_group(responses)[1]) < 2:
                break
        return responses

    def _warp_corrected(self, gray, pose, offsets):
        start = perf_counter_ns()
        w, h = self.size
        breaks = [0, *(math.ceil(y) for y in self.control_y), h]
        for top, bottom in zip(breaks[:-1], breaks[1:], strict=True):
            if bottom <= top:
                continue
            dx, dy = self._corrections(np.asarray([top, bottom - 1]), offsets)
            span = max(1, bottom - top - 1)
            piece = _shifted_pose(pose, dx[0], top + dy[0])
            piece[:, 1] += pose[:, 0] * (dx[1] - dx[0]) / span + pose[:, 1] * (dy[1] - dy[0]) / span
            cv2.warpAffine(gray, piece, (w, bottom - top), dst=self.aligned[top:bottom],
                           flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
        self._warp_time = (perf_counter_ns() - start) / 1e6

    def align(self, image):
        self._best_flange = None
        self._coarse_time = self._warp_time = 0.0
        start = perf_counter_ns()
        pose, diagnostics = super().align(image)
        total = (perf_counter_ns() - start) / 1e6
        diagnostics.update(coarse_flange_xy=self._best_flange, coarse_ms=round(self._coarse_time, 4),
                           refine_ms=round(total - self._coarse_time - self._warp_time, 4),
                           warp_ms=round(self._warp_time, 4))
        return pose, diagnostics
