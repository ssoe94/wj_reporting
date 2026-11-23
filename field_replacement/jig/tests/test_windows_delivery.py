"""Emulate deployment transactions without Windows, a running app, or credentials."""

from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

import pytest


def load_tool(name):
    path = Path(__file__).resolve().parents[1] / "windows" / f"jig-{name}.py"
    specification = importlib.util.spec_from_file_location(name, path)
    tool = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(tool)
    return tool


deploy = load_tool("deploy")
transfer = load_tool("transfer")


def make_zip(path, version, code=b"fixture", *, extra=None):
    release = {"schema": 1, "component": "wj-jig", "version": version}
    files = {deploy.RELEASE: json.dumps(release).encode(),
             "field_replacement/jig/launcher.py": code,
             "field_replacement/jig/app_simple.py": b"synthetic test source"}
    with ZipFile(path, "x") as archive:
        for name, value in files.items():
            archive.writestr(name, value)
        archive.writestr(deploy.SUMS, "".join(
            f"{sha256(value).hexdigest()}  {name}\n" for name, value in files.items()
        ))
        if extra:
            archive.writestr(extra, b"unapproved")
    return sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def environment(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    layout = {name: root / name for name in ("aravis", "legacy", "data")}
    for directory in layout.values():
        directory.mkdir()
    layout["python"] = root / "python.exe"
    layout["python"].write_bytes(b"approved path fixture")
    for dll in deploy.DLLS:
        (layout["aravis"] / dll).write_bytes(b"approved path fixture")
    snapshots = {}
    for name in ("data", "legacy"):
        folder = layout[name]
        for relative in ("exposure.json", "stations/live/station.json", "history.csv", "history/test.jpg"):
            path = folder / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(f"preserve {name} {relative}".encode())
            snapshots[path] = path.read_bytes()
    monkeypatch.setattr(deploy, "preflight", lambda _paths, _folder: None)
    monkeypatch.setattr(deploy, "is_idle", lambda: None)
    return root, layout, snapshots


def test_install_update_verify_rollback_and_initial_disable_keep_state_bytes(environment):
    root, layout, snapshots = environment
    install = root / "jig-test"
    first = root / "first.zip"
    first_sum = make_zip(first, "1.2.3")
    second = root / "second.zip"
    second_sum = make_zip(second, "1.2.4")
    args = SimpleNamespace(production=False, no_browser=False)
    assert deploy.install(install, first, first_sum, layout)["Started"] is False
    assert deploy.operate("verify", install, args)["Version"] == "1.2.3"
    assert deploy.install(install, second, second_sum, layout)["Version"] == "1.2.4"
    assert deploy.operate("rollback", install, args)["Version"] == "1.2.3"
    assert deploy.operate("rollback", install, args)["Version"] is None
    assert deploy.operate("verify", install, args)["Enabled"] is False
    assert deploy.operate("rollback", install, args)["Version"] is None
    assert {path: path.read_bytes() for path in snapshots} == snapshots
    assert all((install / "releases" / version).is_dir() for version in ("1.2.3", "1.2.4"))


def test_failed_update_or_layout_change_keeps_active_code(environment):
    root, layout, _ = environment
    install = root / "jig-test"
    first = root / "first.zip"
    expected = make_zip(first, "1.2.3")
    deploy.install(install, first, expected, layout)
    state = (install / deploy.STATE).read_bytes()
    next_zip = root / "next.zip"
    following = make_zip(next_zip, "1.2.3", code=b"not the first release")
    with pytest.raises(ValueError, match="manifest hash"):
        deploy.install(install, next_zip, following, layout)
    with pytest.raises(ValueError, match="SHA256 differs"):
        deploy.install(install, next_zip, "0" * 64, layout)
    other = root / "other"
    other.mkdir()
    with pytest.raises(ValueError, match="paths"):
        deploy.install(install, next_zip, following, {**layout, "data": other})
    with pytest.raises(ValueError, match="must be separate"):
        deploy.install(install, next_zip, following, {**layout, "data": layout["legacy"]})
    assert (install / deploy.STATE).read_bytes() == state


def test_zip_rejects_unexpected_members_and_guard_blocks_updates(environment):
    root, layout, _ = environment
    install = root / "jig-test"
    first = root / "first.zip"
    expected = make_zip(first, "1.2.3")
    deploy.install(install, first, expected, layout)
    with deploy.guard(install):
        with pytest.raises(ValueError, match="in use"):
            deploy.install(install, first, expected, layout)
    attack = root / "bad.zip"
    attacker_digest = make_zip(attack, "1.2.4", extra="../outside.txt")
    with pytest.raises(ValueError, match="Invalid jig package entry"):
        deploy.install(install, attack, attacker_digest, layout)
    assert not (root / "outside.txt").exists()
    assert deploy.read_state(install)["active"]["version"] == "1.2.3"


def test_bad_previous_release_does_not_discard_working_pointer(environment):
    root, layout, _ = environment
    install = root / "jig-test"
    for version in ("1.2.3", "1.2.4"):
        source = root / (version + ".zip")
        deploy.install(install, source, make_zip(source, version), layout)
    path = install / "releases/1.2.3/field_replacement/jig/launcher.py"
    path.write_bytes(b"corruption")
    with pytest.raises(ValueError, match="Release member hash"):
        deploy.operate("rollback", install, SimpleNamespace())
    assert deploy.read_state(install)["active"]["version"] == "1.2.4"


def test_preflight_isolates_probe_and_launcher_from_inherited_python_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("PyThOnHoMe", "runtime")
    monkeypatch.setenv("PYTHONPATH", "other-application")
    monkeypatch.setenv("WJ_TEST_KEEP", "preserved")
    run = Mock(return_value=SimpleNamespace(returncode=0))
    monkeypatch.setattr(deploy.subprocess, "run", run)
    python = tmp_path / "python.exe"
    deploy.preflight({"python": python}, tmp_path)

    probe, launcher = run.call_args_list
    assert probe.args[0][:5] == [str(python), "-B", "-E", "-s", "-c"]
    assert launcher.args[0] == [str(python), "-B", "-E", "-s", "-m", deploy.ENTRY, "--selftest"]
    assert probe.kwargs["check"] is False and launcher.kwargs["check"] is True
    for call in (probe, launcher):
        assert call.kwargs["cwd"] == tmp_path
        env = call.kwargs["env"]
        assert {"PYTHONHOME", "PYTHONPATH"}.isdisjoint(key.upper() for key in env)
        assert env["WJ_TEST_KEEP"] == "preserved"


def test_failed_first_selftest_allows_retry_in_same_root_and_keeps_data(environment, monkeypatch):
    root, layout, snapshots = environment
    install = root / "jig-test"
    old = root / "old.zip"
    old_sum = make_zip(old, "0.4.2")
    preflight = Mock(side_effect=subprocess.CalledProcessError(1, ["python", "--selftest"]))
    monkeypatch.setattr(deploy, "preflight", preflight)

    with pytest.raises(subprocess.CalledProcessError):
        deploy.install(install, old, old_sum, layout)
    state = deploy.read_state(install)
    assert state["active"] is None and state["previous"] is None
    assert list((install / "releases").iterdir()) == []
    assert list(install.glob(".jig-stage-*")) == []

    patched = root / "patched.zip"
    patched_sum = make_zip(patched, "0.4.3")
    preflight.side_effect = None
    assert deploy.install(install, patched, patched_sum, layout)["Started"] is False
    assert deploy.operate("verify", install, SimpleNamespace())["Version"] == "0.4.3"
    assert deploy.read_state(install)["previous"] is None
    assert {path: path.read_bytes() for path in snapshots} == snapshots


def test_dws_parts_are_ordered_validated_and_reassemble_exactly(tmp_path):
    package = tmp_path / "original.zip"
    data = bytes(range(256)) * 3000
    package.write_bytes(data)
    expected = sha256(data).hexdigest()
    parts = tmp_path / "parts"
    manifest = transfer.split(package, parts, 256 * 1024)
    assert len(manifest["parts"]) == 3 and manifest["sha256"] == expected
    target = tmp_path / "new.zip"
    result = transfer.assemble(parts / "parts.json", target, expected)
    assert result == {"bytes": len(data), "parts": 3, "sha256": expected}
    assert target.read_bytes() == data
    with pytest.raises(ValueError, match="new output"):
        transfer.assemble(parts / "parts.json", target, expected)
    suspect = parts / manifest["parts"][0]["file"]
    suspect.write_bytes(b"x" * manifest["parts"][0]["bytes"])
    bad = tmp_path / "bad.zip"
    with pytest.raises(ValueError, match="member SHA256"):
        transfer.assemble(parts / "parts.json", bad, expected)
    assert not bad.exists()
