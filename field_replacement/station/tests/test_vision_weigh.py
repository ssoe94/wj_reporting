"""Synthetic tests for the read-only vision status and plan variants."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from field_replacement.station.central import registration_history
from field_replacement.station.vision_status import read_vision_status
from field_replacement.vision_universal.interview import _valid_catalog, cached_wj_parts


class VisionWeighTests(TestCase):
    def test_camera_status_excludes_stale_unknown_and_unbounded_content(self):
        now = datetime(2026, 1, 2, 17, tzinfo=timezone.utc)
        data = {"schema": 1, "state": "stalled", "coverage": "ready", "day": "2026-01-03",
                "written_at": (now - timedelta(seconds=9)).isoformat(), "triggers": 10,
                "ng_signals": 1, "ng_rate_percent": 10.0, "processing_samples": 9,
                "p50_ms": 245, "p95_ms": 353, "max_ms": 400, "index_500_errors": 2,
                "unrelated": "not exposed"}
        with TemporaryDirectory() as directory:
            file = Path(directory, "vision-summary.json")
            file.write_text(json.dumps(data))
            checked = read_vision_status(directory, now)
            self.assertEqual(checked["state"], "stalled")
            self.assertEqual(checked["ng_signals"], 1)
            self.assertNotIn("unrelated", checked)
            self.assertIsNone(read_vision_status(directory, now + timedelta(seconds=22)))
            for invalid in ({"day": "2026-01-02"}, {"triggers": True}, {"ng_rate_percent": float("nan")}):
                file.write_text(json.dumps({**data, **invalid}))
                self.assertIsNone(read_vision_status(directory, now))
            file.write_bytes(b" " * 4097)
            self.assertIsNone(read_vision_status(directory, now))

    def test_current_plan_first_with_observed_variants_of_only_the_same_model(self):
        profile = {"preset": "vision_weigh", "production_process": "injection", "machine_number": 4}
        data = {"config": profile}
        for day, part, model in (("2026-05-01", "OLD-SKU", "DEMO-MODEL"), ("2026-10-01", "DEMO-A", "DEMO-MODEL"),
                                 ("2026-10-02", "DEMO-Z", "OTHER-MODEL"), ("2026-10-03", "DEMO-B", "DEMO-MODEL"),
                                 ("2026-10-04", "DEMO-C", "DEMO-MODEL")):
            data["catalog"] = {"business_date": day, "parts": [{"part_no": part, "model_name": model}]}
            data["registration_history"] = registration_history(data, profile, data["catalog"])
        self.assertEqual(
            [row["part_no"] for row in registration_history(data, {**profile, "machine_number": 5}, data["catalog"])],
            ["DEMO-C"],
        )
        with TemporaryDirectory() as directory:
            path = Path(directory, "plan.json")
            path.write_text(json.dumps(data))
            with patch.dict("os.environ", {"WJ_STATION_CONFIG_CACHE": str(path)}):
                rows = _valid_catalog(cached_wj_parts())
        self.assertEqual([row["part_no"] for row in rows], ["DEMO-C", "DEMO-A", "DEMO-B"])
        self.assertNotIn("observed_on", rows[0])
        self.assertEqual(rows[1]["observed_on"], "2026-10-01")

    def test_installation_keeps_single_camera_read_only_and_accepts_slim_manifest(self):
        root = Path(__file__).resolve().parents[1]
        deploy = (root / "windows/station-deploy.ps1").read_text()
        self.assertIn("companion=$entries.shell", deploy)
        self.assertIn("log_format='single_camera'", deploy)
        self.assertIn("restart_enabled=$false; log_policy=$null; image_policy=$null", deploy)
        self.assertIn("'--data-dir',$companionStage,'--check-config'", deploy)
