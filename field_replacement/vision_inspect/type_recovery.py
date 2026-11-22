"""Confirm an alternate pose when the mounting structure has opposite handedness."""

from dataclasses import dataclass

import cv2
import numpy as np

from .bracket_alignment import _edge_map
from .capture_validity import CaptureCheck
from .head_type import CAMERA_TYPES, TYPES, TypeDecision, canonical_crop


@dataclass(frozen=True)
class RecoveredTypePose:
    """The pose and alignment buffer refer to the horizontally mirrored source."""

    capture: CaptureCheck
    matrix: np.ndarray
    registration: dict
    decision: TypeDecision
    patch: np.ndarray


class TypePoseRecovery:
    """Recheck a narrowly eligible mounting rejection against mirrored geometry."""

    DOWNSCALE = 4
    SHORTLIST_SCORE = .57
    SHORTLIST_MARGIN = .12

    def __init__(self, camera, presence_profile, head_profile):
        self.camera = camera
        self.expected = CAMERA_TYPES[camera]
        self.opposite = next(kind for kind in TYPES if kind != self.expected)
        self.profile = presence_profile
        self.head = head_profile
        self.aligner = presence_profile.aligner
        self.mini_size = tuple(round(edge / self.DOWNSCALE) for edge in self.aligner.size)
        self.mini_scale = tuple(new / old for new, old in zip(self.mini_size, self.aligner.size, strict=True))
        native = canonical_crop(self.aligner.reference, self.head.views[camera], self.head.size)
        pad = self.head.search
        inset = native[pad:-pad, pad:-pad]
        template_size = tuple(round(edge / self.DOWNSCALE) for edge in inset.shape[::-1])
        # These templates schedule a pose retry using the same lens and
        # illumination. Final inspection still scores independent A/B assets.
        feature = _edge_map(cv2.resize(inset, template_size, interpolation=cv2.INTER_AREA))
        mask = cv2.resize(self.head.mask, template_size, interpolation=cv2.INTER_NEAREST)
        self.native = (feature, mask)
        self.mirrored = (cv2.flip(feature, 1), cv2.flip(mask, 1))

    @staticmethod
    def _peak(feature, template_mask):
        template, mask = template_mask
        response = cv2.matchTemplate(feature, template, cv2.TM_CCOEFF_NORMED, mask=mask)
        response[~np.isfinite(response)] = -1
        return cv2.minMaxLoc(response)[1]

    def _shortlist(self, raw, location):
        x, y = location
        sx, sy = self.mini_scale
        # The original template can mistake a wing for the mounting center.
        half_w, half_h = (self.head.size[0] / 2 + 100, self.head.size[1] / 2 + 95)
        left = max(0, int((x - half_w) * sx))
        top = max(0, int((y - half_h) * sy))
        right = min(self.mini_size[0], int((x + half_w) * sx))
        bottom = min(self.mini_size[1], int((y + half_h) * sy))
        rows, cols = self.native[0].shape
        if right - left < cols or bottom - top < rows:
            return False
        miniature = cv2.resize(raw, self.mini_size, interpolation=cv2.INTER_AREA)
        edge = _edge_map(miniature[top:bottom, left:right])
        opposite = self._peak(edge, self.mirrored)
        return (opposite >= self.SHORTLIST_SCORE
                and opposite - self._peak(edge, self.native) >= self.SHORTLIST_MARGIN)

    @staticmethod
    def eligible(prior_capture, registration):
        return (prior_capture.state == "out_of_position"
                and registration["reason"] == "mounting_structure_not_confirmed"
                and registration.get("coarse_flange_xy") is not None)

    def recover(self, prior_capture, registration, raw):
        """Return only a full alternate pose with independently confirmed opposite shape."""
        if (not self.eligible(prior_capture, registration)
                or not self._shortlist(raw, registration["coarse_flange_xy"])):
            return None

        # The original capture gate established foreground and found no
        # occlusion/neighbor. A failed wing match cannot waive those checks.
        mirrored = cv2.flip(raw, 1)
        matrix, alternate = self.aligner.align(mirrored)
        if matrix is None or alternate["reason"] != "position_aligned":
            return None
        if any(self.profile.exclusion_reason(matrix, alternate, key, item.box)
               for key, item in self.profile.items.items()):
            return None
        _, aligned_patch = self.head.inspect(self.camera, "normal", matrix, self.aligner)
        if aligned_patch is None:
            return None
        physical_patch = cv2.flip(aligned_patch, 1)
        decision = self.head.classify(physical_patch, self.expected)
        if decision.type_result != "NG" or decision.actual_type != self.opposite:
            return None
        capture = CaptureCheck("normal", "single_bracket_confirmed_after_opposite_shape",
                               prior_capture.support, prior_capture.bright_area, prior_capture.body_complete)
        return RecoveredTypePose(capture, matrix, {**alternate, "source_is_mirrored": True},
                                 decision, physical_patch)
