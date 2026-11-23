from io import BytesIO
import json
import os
import sys
from unittest.mock import Mock

from field_replacement.jig import launcher
from field_replacement.jig.launcher import heartbeat_snapshot, read_owned_snapshot


def observation():
    return {
        "schema": 1, "running": True, "mode": "live", "day": "2026-01-03",
        "camera": "fault", "signal": "connected", "counts": {"OK": 10, "NG": 2, "INCOMPLETE": 1},
        "cycle_samples": 13, "cycle_p50_s": 4.2, "cycle_p90_s": 7.5,
        "exposure_adjustments": 2, "observed_judgments": 13, "adjustments_per_judgment": .154,
        "camera_faults": 1, "camera_fault": "timeout", "unused": "ignored",
    }


class Response(BytesIO):
    def __init__(self, body, instance):
        super().__init__(json.dumps(body).encode())
        self.headers = {"X-WJ-Jig-Instance": instance}


def test_read_uses_owned_live_child_only():
    payload = observation()
    for data, instance, result in ((payload, "expected", payload), (payload, "another", None),
                                   ({**payload, "mode": "replay"}, "expected", None),
                                   ({**payload, "cycle_p90_s": float("nan")}, "expected", None)):
        opener = Mock()
        opener.open.return_value = Response(data, instance)
        assert read_owned_snapshot(opener, "expected") == result
        assert opener.open.call_args.args[0].full_url == "http://127.0.0.1:8725/api/jig-monitor"


def test_heartbeat_is_bounded_and_offers_devices_and_integer_metrics():
    source = observation()
    source["counts"]["raw"] = "not sent"
    current = heartbeat_snapshot(source, {})
    app = current["apps"][0]
    assert app["app"] == "vision_backcover"
    assert app["mode"] == "test" and app["state"] == "fault"
    assert current["devices"][0]["state"] == "fault"
    assert current["devices"][1]["state"] == "connected"
    metrics = app["jig_metrics"]
    assert metrics["cycle_p50_ms"] == 4200
    assert metrics["adjustments_per_judgment_milli"] == 154
    assert "raw" not in metrics["counts"] and "unused" not in metrics
    offline = heartbeat_snapshot(None, {}, child_alive=False)["apps"][0]
    assert offline["state"] == "stopped" and "jig_metrics" not in offline


def test_both_app_children_ignore_inherited_python_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("PYTHONHOME", "runtime")
    monkeypatch.setenv("PythonPath", "other-application")
    monkeypatch.setenv("WJ_TEST_KEEP", "preserved")
    selftest = Mock(return_value=Mock(returncode=0))
    live = Mock()
    monkeypatch.setattr(launcher.subprocess, "run", selftest)
    monkeypatch.setattr(launcher.subprocess, "Popen", live)
    assert launcher.main(["--selftest"]) == 0
    launcher._new_child(tmp_path, tmp_path / "aravis", "instance")

    for call in (selftest.call_args, live.call_args):
        assert call.args[0][:6] == [
            sys.executable, "-B", "-E", "-s", "-m", "field_replacement.jig.app_simple",
        ]
        assert call.kwargs["cwd"] == launcher.ROOT
        env = call.kwargs["env"]
        assert {"PYTHONHOME", "PYTHONPATH"}.isdisjoint(key.upper() for key in env)
        assert env["WJ_TEST_KEEP"] == "preserved"
    assert selftest.call_args.args[0][-1] == "--selftest"
    assert live.call_args.kwargs["env"]["WJ_JIG_ARAVIS_BIN"] == str(tmp_path / "aravis")
    assert live.call_args.kwargs["env"]["WJ_JIG_INSTANCE"] == "instance"
    assert os.environ["PYTHONHOME"] == "runtime"
