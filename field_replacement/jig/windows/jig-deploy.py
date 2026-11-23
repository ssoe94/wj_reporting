"""Maintain immutable source releases while keeping jig data and legacy files in place."""

import argparse
from contextlib import contextmanager
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import BadZipFile, ZipFile


STATE = "jig-install.json"
SUMS = "SHA256SUMS"
RELEASE = "RELEASE.json"
VERSION = re.compile(r"[0-9]+(?:\.[0-9]+){2}", re.ASCII)
DIGEST = re.compile(r"[a-f0-9]{64}", re.ASCII)
MAX_ARCHIVE = 64 * 1024**2
MAX_MEMBER = 8 * 1024**2
MAX_MEMBERS = 1024
PORTS = (8724, 8725)
DLLS = ("libaravis-0.8-0.dll", "libglib-2.0-0.dll", "libgobject-2.0-0.dll")
ENTRY = "field_replacement.jig.launcher"


def plain(path, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if not kind(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError("A linked or special path is not supported")
    return info


def path_checked(raw, directory=True, new=False):
    path = Path(raw)
    if not path.is_absolute() or ".." in path.parts or str(path).startswith(("//", "\\\\")):
        raise ValueError("Supply an absolute local path")
    if os.name == "nt":
        from ctypes import windll

        if ":" in str(path)[len(path.anchor):] or windll.kernel32.GetDriveTypeW(str(path.anchor)) != 3:
            raise ValueError("Supply a fixed-drive path")
    for parent in reversed(path.parents):
        plain(parent, directory=True)
    if not new or os.path.lexists(path):
        plain(path, directory=directory)
        return path.resolve(strict=True)
    return path.parent.resolve(strict=True) / path.name


def disjoint(first, second):
    return not (first.is_relative_to(second) or second.is_relative_to(first))


def json_value(path, limit=64 * 1024):
    plain(path)
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Oversize JSON document")
    return json.loads(raw)


def save_state(root, value):
    temporary = root / (".state-" + uuid4().hex)
    try:
        with temporary.open("x", encoding="ascii") as stream:
            json.dump(value, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, root / STATE)
    finally:
        temporary.unlink(missing_ok=True)


def member_allowed(name):
    if name in (RELEASE, SUMS):
        return True
    parts = name.split("/")
    if (len(name) > 172 or any(not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", part)
                               or part.endswith(".") for part in parts)
            or any(re.fullmatch(r"(?:COM[1-9]|LPT[1-9]|CON|PRN|AUX|NUL)(?:\..*)?", part, re.I)
                   for part in parts)):
        return False
    if len(parts) == 2 and parts[0] in ("field_agent", "field_replacement"):
        return parts[1].endswith(".py")
    return (len(parts) >= 3 and parts[:2] == ["field_replacement", "jig"]
            and not {"tests", "__pycache__", "data", "windows", "vendor"} & set(parts[2:])
            and Path(name).suffix in {".py", ".js", ".html", ".css", ".wav", ".md", ".txt"})


def sums(raw):
    if len(raw) > 256 * 1024:
        raise ValueError("Oversize SHA256SUMS")
    files = {}
    names = set()
    for row in raw.decode("ascii").splitlines():
        checksum, name = row.split("  ", 1)
        if (not DIGEST.fullmatch(checksum) or not member_allowed(name) or name == SUMS
                or name.casefold() in names or len(files) >= MAX_MEMBERS):
            raise ValueError("Invalid SHA256SUMS")
        files[name] = checksum
        names.add(name.casefold())
    if not {RELEASE, "field_replacement/jig/launcher.py", "field_replacement/jig/app_simple.py"} <= files.keys():
        raise ValueError("Required jig files are missing")
    return files


def digest(path):
    plain(path)
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def verify_release(folder, item):
    plain(folder, directory=True)
    manifest = folder / SUMS
    info = plain(manifest)
    if info.st_size > 256 * 1024 or digest(manifest) != item["manifest"]:
        raise ValueError("Release manifest hash differs")
    files = sums(manifest.read_bytes())
    expected = set(files) | {SUMS}
    observed = set()
    for parent, directories, filenames in os.walk(folder):
        parent = Path(parent)
        for name in directories:
            plain(parent / name, directory=True)
        for name in filenames:
            path = parent / name
            relative = path.relative_to(folder).as_posix()
            if (relative not in expected or plain(path).st_size > MAX_MEMBER
                    or (relative != SUMS and digest(path) != files[relative])):
                raise ValueError("Release member hash or name differs")
            observed.add(relative)
    if expected != observed:
        raise ValueError("Release files are missing")
    required = {"component": "wj-jig", "schema": 1, "version": item["version"]}
    if json_value(folder / RELEASE) != required:
        raise ValueError("Release identity differs")


def stage_package(package, approved, temporary):
    if not DIGEST.fullmatch(approved) or plain(package).st_size > MAX_ARCHIVE:
        raise ValueError("A trusted SHA256 and a bounded package are required")
    with package.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != approved:
            raise ValueError("Jig package SHA256 differs")
        stream.seek(0)
        with ZipFile(stream) as zipped:
            infos = zipped.infolist()
            if len(infos) > MAX_MEMBERS or sum(entry.file_size for entry in infos) > MAX_ARCHIVE:
                raise ValueError("Jig package exceeds release limits")
            names = set()
            for entry in infos:
                if (not member_allowed(entry.filename) or entry.is_dir()
                        or stat.S_ISLNK(entry.external_attr >> 16) or entry.file_size > MAX_MEMBER
                        or entry.filename.casefold() in names):
                    raise ValueError("Invalid jig package entry")
                names.add(entry.filename.casefold())
            if zipped.getinfo(SUMS).file_size > 256 * 1024 or zipped.getinfo(RELEASE).file_size > 1024:
                raise ValueError("Jig release metadata is too large")
            manifest = zipped.read(SUMS)
            files = sums(manifest)
            if set(zipped.namelist()) != set(files) | {SUMS}:
                raise ValueError("Package entries differ from manifest")
            release = json.loads(zipped.read(RELEASE))
            version = release.get("version") if isinstance(release, dict) else None
            if not isinstance(version, str) or not VERSION.fullmatch(version):
                raise ValueError("Jig release version is invalid")
            for name, expected in files.items():
                data = zipped.read(name)
                if sha256(data).hexdigest() != expected:
                    raise ValueError("Package member SHA256 differs")
                path = temporary / name
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as target:
                    target.write(data)
            (temporary / SUMS).write_bytes(manifest)
    item = {"version": version, "manifest": sha256(manifest).hexdigest(), "package": approved}
    verify_release(temporary, item)
    return item


def validate_layout(root, values):
    paths = {
        "python": path_checked(values["python"], directory=False),
        "aravis": path_checked(values["aravis"]),
        "legacy": path_checked(values["legacy"]),
        "data": path_checked(values["data"]),
    }
    if not disjoint(root, paths["legacy"]) or not disjoint(root, paths["data"]) or not disjoint(paths["legacy"], paths["data"]):
        raise ValueError("Installation, original, and copied data roots must be separate")
    if paths["python"].is_relative_to(root) or paths["aravis"].is_relative_to(root):
        raise ValueError("Supply the existing approved Python and Aravis paths")
    if os.name == "nt" and paths["python"].name.casefold() != "python.exe":
        raise ValueError("Supply the approved Python 3.12 executable")
    for filename in DLLS:
        plain(paths["aravis"] / filename)
    return paths


def run_python(paths, folder, args, *, check):
    env = {key: value for key, value in os.environ.items() if key.upper() not in {"PYTHONPATH", "PYTHONHOME"}}
    return subprocess.run([str(paths["python"]), "-B", "-E", "-s", *args],
                          cwd=folder, env=env, check=check)


def launch_command(paths, folder, args):
    return run_python(paths, folder, ["-m", ENTRY, *args], check=True)


def preflight(paths, folder):
    probe = run_python(paths, folder, [
        "-c", "import struct,sys; assert sys.version_info[:2] == (3,12) and struct.calcsize('P') == 8",
    ], check=False)
    if probe.returncode:
        raise ValueError("Python 3.12 x64 is required")
    launch_command(paths, folder, ["--selftest"])


def is_idle():
    if os.name != "nt":
        return
    for port in PORTS:
        with socket.socket() as check:
            check.settimeout(.2)
            if check.connect_ex(("127.0.0.1", port)) == 0:
                raise ValueError("Close the jig inspection and original application first")


@contextmanager
def guard(root):
    path = root / ".jig.lock"
    if os.path.lexists(path):
        plain(path)
    with path.open("a+b") as stream:
        if stream.seek(0, 2) == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ValueError("Jig release is in use") from error
        yield


def read_state(root):
    if not os.path.lexists(root / STATE):
        raise ValueError("No managed jig install")
    state = json_value(root / STATE)
    if (not isinstance(state, dict) or state.get("schema") != 1 or set(state) != {"schema", "layout", "active", "previous"}
            or not isinstance(state["layout"], dict)
            or set(state["layout"]) != {"python", "aravis", "legacy", "data"}):
        raise ValueError("Invalid managed jig state")
    for name in ("active", "previous"):
        item = state[name]
        if (item is not None and (not isinstance(item, dict)
                or set(item) != {"version", "manifest", "package"}
                or not VERSION.fullmatch(item["version"])
                or not DIGEST.fullmatch(item["manifest"]) or not DIGEST.fullmatch(item["package"]))):
            raise ValueError("Invalid jig release pointer")
    return state


def verified_folder(root, item):
    if item is None:
        raise ValueError("No enabled jig release")
    folder = root / "releases" / item["version"]
    path_checked(folder)
    verify_release(folder, item)
    return folder


def install(root, package, approved, layout):
    paths = validate_layout(root, layout)
    package = path_checked(package, directory=False)
    state_file = root / STATE
    if not os.path.lexists(state_file):
        if root.exists() and any(root.iterdir()):
            raise ValueError("Use an empty folder for the first managed install")
        root.mkdir(exist_ok=True)
        is_idle()
        with guard(root):
            state = {"schema": 1, "layout": {key: str(value) for key, value in paths.items()},
                     "active": None, "previous": None}
            save_state(root, state)
    with guard(root):
        is_idle()
        state = read_state(root)
        if paths != validate_layout(root, state["layout"]):
            raise ValueError("A patch cannot change the runtime or data paths")
        versions = root / "releases"
        versions.mkdir(exist_ok=True)
        path_checked(versions)
        with TemporaryDirectory(prefix=".jig-stage-", dir=root) as temp:
            staged = Path(temp) / "code"
            staged.mkdir()
            item = stage_package(package, approved, staged)
            preflight(paths, staged)
            destination = versions / item["version"]
            if os.path.lexists(destination):
                verified_folder(root, item)
            else:
                staged.rename(destination)
        if state["active"] != item:
            if state["active"] is not None:
                state["previous"] = state["active"]
            state["active"] = item
            save_state(root, state)
        return {"Action": "Install", "Version": item["version"], "Started": False, "DataPreserved": True}


def operate(action, root, args):
    if action == "stop":
        state = read_state(root)
        paths = validate_layout(root, state["layout"])
        folder = verified_folder(root, state["active"])
        launch_command(paths, folder, ["--request-stop", "--data-dir", str(paths["data"])])
        return {"Action": "StopRequested"}
    with guard(root):
        state = read_state(root)
        paths = validate_layout(root, state["layout"])
        is_idle()
        if action == "rollback":
            if state["active"] is None:
                return {"Action": "Rollback", "Version": None, "Started": False, "DataPreserved": True}
            target = state["previous"]
            if target is not None:
                preflight(paths, verified_folder(root, target))
            state["active"], state["previous"] = target, None
            save_state(root, state)
            return {"Action": "Rollback", "Version": target["version"] if target else None,
                    "Started": False, "DataPreserved": True}
        if action == "verify" and state["active"] is None:
            return {"Action": "Verify", "Version": None, "Enabled": False, "Started": False}
        folder = verified_folder(root, state["active"])
        if action == "verify":
            preflight(paths, folder)
            return {"Action": "Verify", "Version": state["active"]["version"], "Enabled": True, "Started": False}
        if action == "import-connection":
            connection = path_checked(args.connection, directory=False)
            launch_command(paths, folder, ["--data-dir", str(paths["data"]), "--import-connection", str(connection),
                                           "--expected-station", args.expected_station])
            return {"Action": "ConnectionImported"}
        command = ["--data-dir", str(paths["data"]), "--aravis-bin", str(paths["aravis"])]
        if args.production:
            command.append("--production")
        if args.no_browser:
            command.append("--no-browser")
        launch_command(paths, folder, command)
        return {"Action": "Stopped"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "verify", "rollback", "start", "stop", "import-connection"))
    parser.add_argument("--root", required=True)
    parser.add_argument("--package")
    parser.add_argument("--sha256")
    parser.add_argument("--python")
    parser.add_argument("--aravis")
    parser.add_argument("--legacy")
    parser.add_argument("--data")
    parser.add_argument("--connection")
    parser.add_argument("--expected-station")
    parser.add_argument("--production", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    try:
        root = path_checked(args.root, new=args.action == "install")
        if args.action == "install":
            values = {key: getattr(args, key) for key in ("python", "aravis", "legacy", "data")}
            if not args.package or not args.sha256 or any(not value for value in values.values()):
                parser.error("An install needs the package, approved SHA256, Python, Aravis, original and data paths")
            result = install(root, args.package, args.sha256, values)
        else:
            if args.action == "import-connection" and not (args.connection and args.expected_station):
                parser.error("Owner connection import needs the file and expected station ID")
            result = operate(args.action, root, args)
        print(json.dumps(result, separators=(",", ":")))
    except (BadZipFile, KeyError, OSError, RuntimeError, TypeError, ValueError, subprocess.CalledProcessError) as error:
        # Errors from the utility contain fixed strings. Native exceptions can include private paths.
        print(f"JIG DEPLOY ERROR: {error if type(error) is ValueError else type(error).__name__}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
