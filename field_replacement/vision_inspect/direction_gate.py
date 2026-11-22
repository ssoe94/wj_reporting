"""Apply the independent front/up direction check after capture framing."""

from collections import Counter
from dataclasses import asdict, dataclass, field
import json
import math

import numpy as np

from .capture_validity import CaptureCheck
from .replay_presence import write_csv


FRAMED = "framed"
ORIENTATION_COLUMNS = (
    "sample_id", "camera", "date", "split", "validity", "prior_validity",
    "orientation_status", "orientation_evidence", "orientation_reason", "geometry",
    "rotation_deg", "orientation_features",
)


@dataclass(frozen=True)
class DirectionDecision:
    orientation_status: str
    orientation_evidence: str
    orientation_reason: str
    geometry: str = ""
    rotation_deg: float | None = None
    features: dict = field(default_factory=dict)


def center(box):
    x, y, width, height = box
    return x + (width - 1) / 2, y + (height - 1) / 2


class DirectionGate:
    """Require direction proof on readable captures, without item or type verdicts."""

    def __init__(self, camera, presence, head_bounds, model):
        self.camera, self.presence, self.model = camera, presence, model
        self.aligner = presence.aligner
        self.landmark_boxes = [presence.items["damper_1"].box, presence.items["label"].box,
                               head_bounds, presence.items["damper_2"].box]
        self.landmarks = np.asarray([center(b) for b in self.landmark_boxes], dtype=float)
        self.nominal_gaps = np.diff(self.landmarks[:, 1])
        if min(self.nominal_gaps) <= 0:
            raise ValueError("Direction landmarks must be ordered top socket, label slot, head, lower socket")

    def check_geometry(self, matrix):
        angle = math.degrees(math.atan2(matrix[1, 0], matrix[0, 0]))
        if not np.isfinite(matrix).all() or abs(angle) > 42 or np.linalg.det(matrix[:, :2]) <= 0:
            return "invalid_direction_rotation", angle
        if any(not self.aligner.fully_visible(matrix, box) for box in self.landmark_boxes):
            return "direction_landmark_out_of_frame", angle
        points = self.aligner.map_points(matrix, self.landmarks)
        differences = np.diff(points, axis=0)
        # Remove the expected vertical tilt before comparing continuity along the body axis.
        along = differences @ matrix[:, 1]
        ratios = along / self.nominal_gaps
        if not (np.all(differences[:, 1] > 0) and np.all((ratios >= .68) & (ratios <= 1.34))
                and np.linalg.norm(points[-1] - points[0]) >= .78 * sum(self.nominal_gaps)):
            return "inconsistent_direction_landmark_order", angle
        return "", angle

    def assess(self, capture, matrix, registration):
        if capture.state != "normal":
            if capture.state == "out_of_position" and capture.body_complete:
                framed = CaptureCheck(FRAMED, "complete_bracket_pose_unconfirmed",
                                      capture.support, capture.bright_area, True)
                return framed, DirectionDecision("NG", "undetermined", "complete_bracket_pose_unconfirmed")
            return capture, DirectionDecision("not_inspected", "capture_invalid", "capture_invalid")
        if matrix is None:
            return capture, DirectionDecision("NG", "undetermined", "pose_unavailable")
        problem, angle = self.check_geometry(matrix)
        if problem:
            return capture, DirectionDecision("NG", "undetermined", problem, "failed", round(angle, 3))
        if registration.get("source_is_mirrored"):
            return capture, DirectionDecision("NG", "undetermined", "native_face_unconfirmed_after_mirrored_pose",
                                               "passed", round(angle, 3))
        orientation = self.model.inspect(self.camera, self.aligner.aligned)
        return capture, DirectionDecision("OK" if orientation.status == "OK" else "NG", orientation.status,
                                           orientation.reason, "passed", round(angle, 3), orientation.features)


class DirectionReplay:
    def __init__(self, workspace, profiles, head_profile):
        from .orientation import OrientationProfile

        self.profile = OrientationProfile.from_path(workspace / "profiles/orientation-033/profile.json")
        self.gates = {camera: DirectionGate(camera, presence, head_profile.bounds[camera], self.profile)
                      for camera, presence in profiles.items()}
        self.rows = []

    def record(self, base, capture, prior, decision):
        row = {key: base[key] for key in ("sample_id", "camera", "date", "split")}
        values = asdict(decision)
        values.pop("features")
        row.update(validity=capture.state, prior_validity=prior, **values,
                   orientation_features=json.dumps(decision.features, ensure_ascii=False, separators=(",", ":")))
        self.rows.append(row)

    def write(self, output):
        write_csv(output / "orientation-results.csv", ORIENTATION_COLUMNS, self.rows)
        rows = self.rows

        scope = {}
        for camera in ("all", "Cam1", "Cam2"):
            scope[camera] = {}
            for split in ("all", "calibration", "evaluation"):
                fields = [r for r in rows if camera in ("all", r["camera"])
                          and split in ("all", r["split"])]
                scope[camera][split] = {
                    "photos": len(fields),
                    "direction_status": dict(Counter(r["orientation_status"] for r in fields)),
                    "prior_validity": dict(Counter(r["prior_validity"] for r in fields)),
                    "status_on_prior_normal": dict(Counter(r["orientation_status"] for r in fields
                                                          if r["prior_validity"] == "normal")),
                    "reasons": dict(Counter(r["orientation_reason"] for r in fields)),
                }
        (output / "orientation-summary.json").write_text(json.dumps(scope, indent=2) + "\n", encoding="utf-8")
