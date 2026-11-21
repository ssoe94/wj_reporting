"""Assemble an offline Win10 x64 rollout using the two approved inputs."""

import argparse
import hashlib
from pathlib import Path, PurePosixPath
import re
import stat
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from . import VERSION

PYTHON = "python-3.12.10-embed-amd64.zip"
SERIAL = "pyserial-3.5-py2.py3-none-any.whl"
ROOT = Path(__file__).resolve().parents[1]
AGENT_MODULES = (
    "__init__.py", "barcode_legacy.py", "config.py", "ledger.py", "protocol.py",
    "resources.py", "transport.py", "uploader.py", "weigh/__init__.py", "weigh/legacy.py",
    "weigh/rules.py", "weigh/serials.py", "weigh/settings.py",
)
PILOT_MODULES = (
    "__init__.py", "__main__.py", "barcode_observer.py", "db_profile.py", "diagnostics.py",
    "runtime.py", "ui.py", "vision_observer.py", "windows/probe.ps1",
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def approved(inputs, name):
    for line in (inputs / "approved-sha256.txt").read_text("ascii").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})\s+([\w.-]+)", line)
        if match and match[2] == name:
            source = inputs / "files" / name
            if not source.is_file() or digest(source.read_bytes()) != match[1]:
                raise ValueError("Approved input hash mismatch: " + name)
            return source
    raise ValueError("SHA-256 pin missing: " + name)


def runtime_members(inputs):
    entries = {}
    with ZipFile(approved(inputs, PYTHON)) as archive:
        for item in archive.infolist():
            if re.fullmatch(r"[A-Za-z0-9_.-]+", item.filename) and not item.is_dir() and not stat.S_ISLNK(item.external_attr >> 16):
                entries["python/" + item.filename] = archive.read(item)
            else:
                raise ValueError("Unexpected embed member")
    # Keep Python isolated from user site and environment but allow our code.
    entries["python/python312._pth"] = b"python312.zip\r\n.\r\n..\r\n"
    with ZipFile(approved(inputs, SERIAL)) as archive:
        for item in archive.infolist():
            path = PurePosixPath(item.filename)
            if (path.parts and path.parts[0] in {"serial", "pyserial-3.5.dist-info"} and not item.is_dir()
                    and ".." not in path.parts and "\\" not in item.filename
                    and not stat.S_ISLNK(item.external_attr >> 16)):
                entries["python/" + path.as_posix()] = archive.read(item)
    if not {"python/python.exe", "python/python312.dll", "python/python312.zip", "python/serial/__init__.py",
            "python/pyserial-3.5.dist-info/METADATA"} <= entries.keys():
        raise ValueError("Approved runtime members missing")
    if entries["python/python.exe"][:2] != b"MZ":
        raise ValueError("Embedded Windows executable missing")
    return entries


def compiler_members():
    for package, modules in (("field_agent", AGENT_MODULES), ("field_pilot", PILOT_MODULES)):
        for name in modules:
            relative = f"{package}/{name}"
            yield relative, (ROOT / relative).read_bytes()
    yield "VERSION.txt", (VERSION + "\r\n").encode("ascii")
    yield "start.cmd", (
        "@echo off\r\ncd /d \"%~dp0\"\r\n"
        "python\\python.exe -B -m field_pilot run --data-dir data --open-browser\r\n"
    ).encode("ascii")
    yield "stop.cmd", (
        "@echo off\r\ncd /d \"%~dp0\"\r\n"
        "if exist data\\pilot.json type nul > data\\stop.request\r\n"
    ).encode("ascii")


def build(inputs, output):
    entries = runtime_members(inputs)
    entries.update(compiler_members())
    entries["SHA256SUMS"] = "".join(
        f"{digest(data)}  {path}\n" for path, data in sorted(entries.items())
    ).encode("ascii")
    if len(entries) != len({name.casefold() for name in entries}):
        raise ValueError("Case-colliding payload path")
    with ZipFile(output, "x", ZIP_DEFLATED, compresslevel=6) as archive:
        for path, data in sorted(entries.items()):
            entry = ZipInfo(path, (2026, 11, 21, 0, 0, 0))
            archive.writestr(entry, data, compress_type=ZIP_DEFLATED, compresslevel=6)
    return digest(output.read_bytes())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(build(args.inputs, args.output), args.output.name)


if __name__ == "__main__":
    main()
