"""Register inspection images from bracket structure, independently of part presence."""

from dataclasses import dataclass
import math

import cv2
import numpy as np

from .inspector import Box, MAX_PIXELS, _integer, _number


def _edge_map(gray):
    softened = cv2.GaussianBlur(gray, (3, 3), .8)
    horizontal = cv2.Sobel(softened, cv2.CV_32F, 1, 0)
    vertical = cv2.Sobel(softened, cv2.CV_32F, 0, 1)
    magnitude = cv2.magnitude(horizontal, vertical)
    return cv2.convertScaleAbs(magnitude, alpha=.55)


def _correlation(search, template, mask):
    response = cv2.matchTemplate(search, template, cv2.TM_CCOEFF_NORMED, mask=mask)
    response[~np.isfinite(response)] = -1
    return response


def _limits(corners, width, height):
    return (np.all(corners >= 0) and np.all(corners[:, 0] < width - 1)
            and np.all(corners[:, 1] < height - 1))


def _corners(box):
    return np.array(((box.x, box.y, 1), (box.x + box.w - 1, box.y, 1),
                     (box.x, box.y + box.h - 1, 1), (box.x + box.w - 1, box.y + box.h - 1, 1)))


@dataclass(frozen=True)
class _Anchor:
    zone: str
    box: Box
    template: np.ndarray
    mask: np.ndarray


class BracketAligner:
    """Register from the mounting flange and confirm the top and bottom socket perimeters.

    Matrix convention matches Inspector: coordinates in the reference map to
    coordinates in the working frame. Buffers are local to one inspection worker.
    """

    def __init__(self, raw_reference, settings):
        width = _integer(settings.get("working_width"), "working_width", 256, 4096)
        if not isinstance(raw_reference, np.ndarray) or raw_reference.ndim != 2 or raw_reference.dtype != np.uint8:
            raise ValueError("expected an 8-bit grayscale bracket reference")
        height = round(raw_reference.shape[0] * width / raw_reference.shape[1])
        if height < 200 or width * height > MAX_PIXELS:
            raise ValueError("unsupported working image dimensions")
        self.size = (width, height)
        scale = cv2.INTER_AREA if width <= raw_reference.shape[1] else cv2.INTER_LINEAR
        self.reference = cv2.resize(raw_reference, self.size, interpolation=scale)
        self.aligned = np.empty_like(self.reference)
        self._last_offsets = None
        self.policy = settings["alignment"]
        self.coarse_size = (round(width / 4), round(height / 4))
        self.coarse_min = _number(self.policy["coarse_score"], "coarse_score", .05, .99)
        self.anchor_min = _number(self.policy["anchor_score"], "anchor_score", .05, .99)
        self.max_rotation = _integer(self.policy["rotation_deg"], "rotation_deg", 5, 60)
        self.max_residual = _number(self.policy["residual_px"], "residual_px", 1, 12)
        self.margin_x = _integer(self.policy["margin_x_px"], "margin_x_px", 8, 96)
        self.margin_y = _integer(self.policy["margin_y_px"], "margin_y_px", 8, 72)
        self.upper_min = _number(self.policy["upper_rim_score"], "upper_rim_score", .05, .99)
        self.lower_min = _number(self.policy["lower_rim_score"], "lower_rim_score", .05, .99)
        self.rail_min = _number(self.policy["rail_score"], "rail_score", .05, .99)
        self.ambiguity = _number(self.policy["ambiguity_score"], "ambiguity_score", 0, .25)
        self.bounds = _corners(Box.relative(self.policy["inspection_bounds"], width, height)).astype(float)
        self.region_boxes = {zone: Box.relative(box, width, height) for zone, box in zip(
            ("upper", "center", "lower"), self.policy["exclude"], strict=True
        )}
        self.center = Box.relative(self.policy["mounting_flange"], width, height)
        self.anchor_specs = self.policy["anchors"]
        if not isinstance(self.anchor_specs, list) or not 6 <= len(self.anchor_specs) <= 8:
            raise ValueError("configure six to eight structural anchors")
        if {anchor["zone"] for anchor in self.anchor_specs} != {"upper", "center", "lower"}:
            raise ValueError("configure upper, center and lower structural anchors")

        feature = _edge_map(self.reference)
        mask = np.full(self.reference.shape, 255, np.uint8)
        for rect in self.policy["exclude"]:
            Box.relative(rect, width, height).crop(mask).fill(0)
        self.anchors = []
        for item in self.anchor_specs:
            box = Box.relative(item["box"], width, height)
            if min(box.w, box.h) < 10 or not box.inside(width, height):
                raise ValueError("invalid bracket anchor box")
            template = box.crop(feature).copy()
            weight = box.crop(mask).copy()
            if cv2.countNonZero(weight) < 40 or template[weight != 0].std() < 2:
                raise ValueError("bracket anchor lacks fixed structure")
            self.anchors.append(_Anchor(item["zone"], box, template, weight))

        coarse_reference = cv2.resize(self.reference, self.coarse_size, interpolation=cv2.INTER_AREA)
        coarse_feature = _edge_map(coarse_reference)
        coarse_mask = cv2.resize(mask, self.coarse_size, interpolation=cv2.INTER_NEAREST)
        coarse = Box.relative(self.policy["mounting_flange"], *self.coarse_size)
        if min(coarse.w, coarse.h) < 16 or not coarse.inside(*self.coarse_size):
            raise ValueError("invalid bracket flange template")
        cx, cy = (coarse.w - 1) / 2, (coarse.h - 1) / 2
        self.coarse_origin = np.array((coarse.x + cx, coarse.y + cy))
        self.pose_scale = np.array(self.size, dtype=float) / self.coarse_size
        flange = coarse.crop(coarse_feature)
        weight = coarse.crop(coarse_mask)
        pad = math.ceil(math.hypot(coarse.w, coarse.h) / 2)
        self.coarse_templates = []
        for angle in range(-self.max_rotation, self.max_rotation + 1, 5):
            rotation = cv2.getRotationMatrix2D((cx, cy), angle, 1)
            rotation[:, 2] += (pad - cx, pad - cy)
            view = cv2.warpAffine(flange, rotation, (2 * pad + 1, 2 * pad + 1))
            shape = cv2.warpAffine(weight, rotation, view.shape[::-1], flags=cv2.INTER_NEAREST)
            x, y, w, h = cv2.boundingRect(shape)
            self.coarse_templates.append((angle, view[y:y + h, x:x + w], shape[y:y + h, x:x + w],
                                          np.array((pad - x, pad - y))))
        self.centers = np.array([((p.box.w - 1) / 2 + p.box.x, (p.box.h - 1) / 2 + p.box.y)
                                 for p in self.anchors])
        self.zone_indices = {zone: [i for i, anchor in enumerate(self.anchors) if anchor.zone == zone]
                             for zone in ("upper", "center", "lower")}
        if (len(self.zone_indices["upper"]) != 2 or len(self.zone_indices["lower"]) != 2
                or len(self.zone_indices["center"]) < 2):
            raise ValueError("configure the rim and rail at each tip and two mounting anchors")
        self.control_y = [self.centers[self.zone_indices["upper"][0], 1],
                          float(np.mean(self.centers[self.zone_indices["center"], 1])),
                          self.centers[self.zone_indices["lower"][-1], 1]]
        if not self.control_y[0] < self.control_y[1] < self.control_y[2]:
            raise ValueError("bracket zones must be ordered vertically")
        self._prepare_warp()

    def _prepare_warp(self):
        self.output_y, self.output_x = np.indices(self.size[::-1], dtype=np.float32)

    def _coarse_responses(self, feature):
        for _, template, mask, _ in self.coarse_templates:
            yield _correlation(feature, template, mask)

    def _coarse_poses(self, gray):
        small = cv2.resize(gray, self.coarse_size, interpolation=cv2.INTER_AREA)
        feature = _edge_map(small)
        peaks = []
        templates = zip(self.coarse_templates, self._coarse_responses(feature), strict=True)
        for (angle, _, _, anchor), response in templates:
            for _ in range(3):
                _, score, _, (x, y) = cv2.minMaxLoc(response)
                if score < self.coarse_min:
                    break
                xy = np.array((x, y)) + anchor
                peaks.append((score, angle, xy))
                response[max(0, y - 12):y + 13, max(0, x - 12):x + 13] = -1
        proposals = []
        for score, angle, xy in sorted(peaks, key=lambda peak: -peak[0]):
            if any(np.linalg.norm(xy - matched_xy) < 7 and abs(angle - matched_angle) <= 10
                   for _, matched_angle, matched_xy in proposals):
                continue
            proposals.append((score, angle, xy))
            if len(proposals) >= 5:
                break
        for score, angle, xy in proposals:
            origin = (self.coarse_origin + .5) * self.pose_scale - .5
            observed = (xy + .5) * self.pose_scale - .5
            pose = cv2.getRotationMatrix2D(tuple(origin), angle, 1)
            pose[:, 2] += observed - origin
            yield score, pose

    def _responses_at_pose(self, gray, pose):
        work = cv2.warpAffine(gray, pose, self.size, flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
        return self._anchor_responses(work)

    def _anchor_responses(self, warped):
        feature = _edge_map(warped)
        responses = []
        for anchor in self.anchors:
            box = anchor.box
            search = Box(box.x - self.margin_x, box.y - self.margin_y,
                         box.w + 2 * self.margin_x, box.h + 2 * self.margin_y)
            if not search.inside(*self.size):
                raise ValueError("bracket anchor search extends beyond the reference")
            responses.append(_correlation(search.crop(feature), anchor.template, anchor.mask))
        return responses

    def _peak(self, response):
        _, score, _, (x, y) = cv2.minMaxLoc(response)
        return float(score), np.array((x - self.margin_x, y - self.margin_y))

    def _tip(self, responses, band, mid):
        rim, rail = self.zone_indices[band]
        upper = band == "upper"
        if not upper:
            rim, rail = rail, rim
        rim_min = self.upper_min if upper else self.lower_min
        side_tolerance = 9
        axial_tolerance = 13 if upper else 25
        support = cv2.dilate(responses[rail], np.ones((2 * axial_tolerance + 1, 2 * side_tolerance + 1), np.uint8))
        rim_scores = responses[rim]
        rank = .65 * rim_scores + .35 * support
        rank[(rim_scores < rim_min) | (support < self.rail_min)] = -1
        # The adjacent bracket coming in or out of the frame can have a high
        # rim score. Its distance from the flange does not fit this part.
        axial_band = 14 if upper else 18
        y = int(round(mid[1])) + self.margin_y
        rank[:max(0, y - axial_band)] = -1
        rank[y + axial_band + 1:] = -1
        score, offset = self._peak(rank)
        if score < 0:
            return None
        x, y = offset + (self.margin_x, self.margin_y)
        return offset, {rim: float(rim_scores[y, x]), rail: float(support[y, x])}

    def _mounting_group(self, responses):
        center = {i: self._peak(responses[i]) for i in self.zone_indices["center"]}
        keys = [i for i, (score, _) in center.items() if score >= self.anchor_min]
        groups = [[k for k in keys if np.linalg.norm(center[i][1] - center[k][1]) <= self.max_residual]
                  for i in keys]
        group = max(groups, key=lambda values: (len(values), sum(center[i][0] for i in values)), default=[])
        return center, group

    def _fit(self, responses):
        center, group = self._mounting_group(responses)
        if len(group) < 2:
            return None, "mounting_structure_not_confirmed", len(group)
        mid = np.median([center[i][1] for i in group], axis=0)
        upper = self._tip(responses, "upper", mid)
        lower = self._tip(responses, "lower", mid)
        scores = {i: center[i][0] for i in group}
        if upper is None and lower is None:
            return None, "socket_rims_not_confirmed", len(scores)
        upper_supported = upper is not None
        if upper is not None:
            up_offset, up_scores = upper
            scores.update(up_scores)
        else:
            # A neighboring bracket may cover the top rim while the label and
            # upper guide rail stay visible. The rail alone never clears the rim.
            rail = self.zone_indices["upper"][1]
            response = responses[rail].copy()
            y = int(round(mid[1])) + self.margin_y
            response[:max(0, y - 12)] = -1
            response[y + 13:] = -1
            rail_score, rail_offset = self._peak(response)
            upper_supported = bool(rail_score >= .53 and abs(rail_offset[0] - mid[0]) < self.margin_x - 4)
            up_offset = rail_offset if upper_supported else mid
        if lower is not None:
            low_offset, low_scores = lower
            scores.update(low_scores)
        else:
            low_offset = mid
        offsets = np.array((up_offset, mid, low_offset))
        if np.max(np.abs(offsets[:, 0] - mid[0])) > self.margin_x - 4:
            return None, "bracket_geometry_outside_limit", len(scores)
        valid = {"upper": upper is not None, "center": upper_supported, "lower": lower is not None}
        return (offsets, scores, valid), None, len(scores)

    def _corrections(self, y, offsets):
        return np.interp(y, self.control_y, offsets[:, 0]), np.interp(y, self.control_y, offsets[:, 1])

    def _mapped_box(self, pose, box, offsets):
        rows = [box.y, box.y + box.h - 1]
        rows += [y for y in self.control_y if rows[0] < y < rows[1]]
        corners = np.array([(x, y, 1) for x in (box.x, box.x + box.w - 1) for y in rows], dtype=float)
        dx, dy = self._corrections(corners[:, 1], offsets)
        corners[:, 0] += dx
        corners[:, 1] += dy
        return corners @ pose.T

    def map_points(self, pose, points):
        """Map aligned landmark centers through the observed piecewise pose."""
        points = np.asarray(points, dtype=float).copy()
        dx, dy = self._corrections(points[:, 1], self._last_offsets)
        points[:, 0] += dx
        points[:, 1] += dy
        return points @ pose[:, :2].T + pose[:, 2]

    def fully_visible(self, pose, box):
        """Check an item box using the last successful frame's local registration."""
        return self._last_offsets is not None and _limits(
            self._mapped_box(pose, Box(*box), self._last_offsets), *self.size
        )

    def _warp_corrected(self, gray, pose, offsets):
        pose = pose.astype(np.float32)
        rows = self.output_y[:, 0]
        dx, dy = self._corrections(rows, offsets)
        x = self.output_x + np.asarray(dx[:, None], np.float32)
        y = self.output_y + np.asarray(dy[:, None], np.float32)
        remap_x = pose[0, 0] * x + pose[0, 1] * y + pose[0, 2]
        remap_y = pose[1, 0] * x + pose[1, 1] * y + pose[1, 2]
        cv2.remap(gray, remap_x, remap_y, cv2.INTER_LINEAR, dst=self.aligned)

    def _upper_clearance_obstructed(self, pose):
        """Check for a dark neighboring bracket body directly above a matched rim."""
        slot = self.region_boxes["upper"]
        half = max(4, round(slot.h * .75))
        gap = max(2, round(slot.h * .25))
        middle = slot.x + slot.w // 2
        left = middle - 2 * half - gap
        top = slot.y - round(slot.h * .85)
        bottom = slot.y - round(slot.h * .38)
        area = Box(left, top, 4 * half + 2 * gap, bottom - top)
        if not area.inside(*self.size) or not self.fully_visible(pose, (area.x, area.y, area.w, area.h)):
            return False
        terrain = area.crop(self.aligned)
        flank = np.maximum(np.median(terrain[:, :half], axis=1), np.median(terrain[:, -half:], axis=1))
        center = terrain[:, half + gap:3 * half + gap]
        dark_fraction = np.mean(flank[:, None] - center >= 16)
        dark_depth = np.mean(flank - np.median(center, axis=1))
        return bool(dark_fraction >= .65 and dark_depth >= 26)

    def align(self, image):
        self._last_offsets = None
        if (not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.ndim != 2
                or min(image.shape) < 200 or math.prod(image.shape) > MAX_PIXELS):
            return None, {"reason": "invalid_shape_type_or_aspect"}
        w, h = self.size
        ih, iw = image.shape
        if abs(iw * h - ih * w) > .006 * ih * w:
            return None, {"reason": "invalid_shape_type_or_aspect"}
        gray = image if image.shape == (h, w) else cv2.resize(
            image, self.size, interpolation=cv2.INTER_AREA if iw > w else cv2.INTER_LINEAR)
        if float(gray[::8, ::8].std()) < 3:
            return None, {"reason": "insufficient_scene_contrast"}
        options = []
        reasons = []
        for score, pose in self._coarse_poses(gray):
            truncated = not _limits(self.bounds @ pose.T, w, h)
            responses = self._responses_at_pose(gray, pose)
            result, reason, count = self._fit(responses)
            if result is None:
                reasons.append(("inspection_area_truncated" if truncated else reason, score, count))
                continue
            offsets, scores, valid = result
            for region, box in self.region_boxes.items():
                valid[region] = bool(valid[region] and _limits(self._mapped_box(pose, box, offsets), w, h))
            if not any(valid.values()):
                reasons.append(("inspection_area_truncated", score, count))
                continue
            angle = math.degrees(math.atan2(pose[1, 0], pose[0, 0]))
            regions = sum(valid.values())
            mean = sum(scores.values()) / count
            quality = .65 * mean + .30 * score + .05 * count / len(self.anchors)
            diagnostics = {
                "reason": "position_aligned" if regions == 3 else "position_partially_aligned",
                "region_valid": valid, "score": round(float(quality), 4),
                "flange_score": round(float(score), 4), "rotation_deg": round(angle, 3),
                "zone_offsets_px": offsets.tolist(),
                "anchor_scores": {str(i): round(value, 4) for i, value in scores.items()},
            }
            options.append((regions, quality, pose, offsets, diagnostics))

        if not options:
            if not reasons:
                return None, {"reason": "bracket_flange_not_found"}
            reason, score, count = max(reasons, key=lambda entry: (entry[2], entry[1]))
            return None, {"reason": reason, "flange_score": round(float(score), 4), "anchor_count": count}
        options.sort(key=lambda option: (option[0], option[1]), reverse=True)
        regions, quality, matrix, offsets, details = options[0]
        center = np.array((self.center.x + self.center.w / 2, self.center.y + self.center.h / 2, 1))
        for candidate_regions, candidate_score, candidate, _, _ in options[1:]:
            if (candidate_regions == regions and quality - candidate_score <= self.ambiguity
                    and np.linalg.norm((matrix - candidate) @ center) > 28):
                return None, {"reason": "multiple_bracket_poses", "score": round(float(quality), 4)}
        self._last_offsets = offsets
        self._warp_corrected(gray, matrix, offsets)
        valid = details["region_valid"]
        if valid["upper"] and self._upper_clearance_obstructed(matrix):
            valid["upper"] = False
            details["region_reasons"] = {"upper": "upper_socket_adjacent_structure"}
            if not any(valid.values()):
                self._last_offsets = None
                return None, {**details, "reason": "upper_socket_clearance_not_confirmed"}
            details["reason"] = "position_partially_aligned"
        return matrix, details
