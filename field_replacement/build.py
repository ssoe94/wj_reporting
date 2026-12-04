"""Create separate, hash-pinned Windows deployment ZIPs without network access."""

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import stat
import tarfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from . import VERSION
from .vision import VERSION as VISION_VERSION

ROOT = Path(__file__).resolve().parents[1]
SITE = "python/Lib/site-packages"
PYTHON_NAME = "cpython-3.12.16+20261110-x86_64-pc-windows-msvc-install_only.tar.gz"
PYTHON_SHA = "e23fe5b16926de1d81661b1a97352e89fb167549c55a6825796ccd0f32ec7f1b"
PINNED_WHEELS = {
    "hidapi-0.15.0-cp312-cp312-win_amd64.whl": "9abc71a62bf8a8f1d70a6fd3613f86feb37ddb67e05ed934e734df79e27bf4f6",
    "python_barcode-0.16.1-py3-none-any.whl": "5776567478c9a0dae473374bb86631ba0b5ea99aaf302763b364e367ac51f367",
}
FPDF_NAME = "fpdf-1.7.2.tar.gz"
FPDF_SHA = "125840783289e7d12552b1e86ab692c37322e7a65b96a99e0ea86cca041b6779"
PYSERIAL = "pyserial-3.5-py2.py3-none-any.whl"
SLOTS = {
    "imm10": ("barcode", "barcode"),
    "imm11": ("weigh_label", "weigh"),
    "barcode": ("barcode", "barcode"),
    "barcode-vision": ("barcode", "barcode"),
}
BASE_AGENT = (
    "__init__.py", "config.py", "ledger.py", "protocol.py", "resources.py", "transport.py", "uploader.py",
)


def hash_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def pinned(path, expected):
    if not path.is_file() or path.is_symlink() or hash_file(path) != expected:
        raise ValueError("Missing approved input or hash mismatch: " + path.name)
    return path


def valid_name(name):
    parts = name.split("/")
    if (len(name) > 170 or any(part in {"", ".", ".."} or part.startswith(" ") or part.endswith((".", " "))
                            for part in parts)
            or any(re.search(r'(?i)^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)', part) for part in parts)
            or re.search(r'[<>:"\\|?*\x00-\x1f]', name)):
        raise ValueError("Unsafe Windows payload path: " + name)
    return PurePosixPath(name)


def python_runtime(path):
    with tarfile.open(path, "r:gz") as source:
        for item in source:
            member = valid_name(item.name)
            if not item.isfile() or member.parts[0] != "python" or item.size > 64 * 1024**2:
                raise ValueError("Unexpected standalone runtime member")
            if (member.suffix.lower() in {".pdb", ".chm", ".lib", ".pyc"}
                    or member.parts[1:2] in {("include",), ("libs",), ("Scripts",)}
                    or member.parts[1:3] in {("Lib", "test"), ("Lib", "ensurepip"), ("Lib", "site-packages")}):
                continue
            with source.extractfile(item) as stream:
                yield item.name, stream.read()


def wheel(path):
    with ZipFile(path) as source:
        for item in source.infolist():
            if item.is_dir():
                continue
            member = valid_name(item.filename)
            if (stat.S_ISLNK(item.external_attr >> 16) or member.parts[0].endswith(".data")
                    or item.file_size > 8 * 1024**2):
                raise ValueError("Unexpected approved wheel layout")
            yield f"{SITE}/{member}", source.read(item)


def fpdf(path):
    with tarfile.open(path, "r:gz") as source:
        for item in source:
            if item.isdir():
                continue
            parts = valid_name(item.name).parts
            if not item.isfile() or parts[0] != "fpdf-1.7.2" or item.size > 1024**2:
                raise ValueError("Unexpected FPDF source member")
            if parts[1] == "fpdf" or parts[1] == "PKG-INFO":
                relative = "/".join(parts[1:]) if parts[1] == "fpdf" else "fpdf-1.7.2.dist-info/PKG-INFO"
                with source.extractfile(item) as stream:
                    yield f"{SITE}/{relative}", stream.read()


def source_tree(package, valid_suffixes):
    for path in sorted((ROOT / package).rglob("*")):
        relative = path.relative_to(ROOT)
        if (path.is_file() and not path.is_symlink() and path.suffix in valid_suffixes
                and not {"tests", "__pycache__", ".git"}.intersection(relative.parts)
                and not path.name.startswith("test_")):
            yield f"{SITE}/{relative.as_posix()}", path.read_bytes()


def code_members(app, module):
    common = (
        "field_replacement/__init__.py", "field_replacement/common.py", "field_replacement/maintenance.py",
        "field_replacement/archive.py", "field_agent/barcode_legacy.py",
        "field_pilot/__init__.py", "field_pilot/diagnostics.py",
        *(f"field_agent/{name}" for name in BASE_AGENT),
    )
    extra = ("field_agent/barcode_logic.py", "field_agent/barcode_devices.py", "field_pilot/vision_observer.py") if app == "barcode" else (
        "field_agent/local_ui.py", "field_agent/backup.py", "field_agent/production_context.py",
    )
    for relative in (*common, *extra):
        yield f"{SITE}/{relative}", (ROOT / relative).read_bytes()
    yield from source_tree(f"field_replacement/{module}", {".py", ".css", ".js", ".html", ".json", ".txt"})
    if app == "barcode":
        yield from source_tree("field_replacement/vision", {".py"})
        yield "start-vision.cmd", (
            "@echo off\r\n"
            'if exist "%~dp0.vision-blocked" exit /b 1\r\n'
            'if not exist "%~dp0data\\vision\\vision.json" exit /b 1\r\n'
            'start "" "%~dp0python\\pythonw.exe" -I -B -m field_replacement.vision '
            '--data-dir "%~dp0data\\vision"\r\n'
        ).encode("ascii")
    if app == "weigh_label":
        yield from source_tree("field_agent/weigh", {".py"})
        yield from source_tree("field_agent/static", {".js", ".css", ".html"})
        for name in ("start-count-trial.cmd", "start-count-production.cmd", "start-label-admin.cmd"):
            yield name, (ROOT / "field_replacement" / "weigh" / "windows049" / name).read_bytes()
    yield "APP.txt", (app + "\r\n").encode("ascii")
    bundle_version = VISION_VERSION if app == "barcode" else VERSION
    yield "VERSION.txt", (bundle_version + "\r\n").encode("ascii")
    yield "start.cmd", (
        "@echo off\r\ncd /d \"%~dp0\"\r\n"
        f"python\\python.exe -I -B -m field_replacement.{module} "
        + ("run " if app == "weigh_label" else "")
        + '--data-dir "%~dp0data"\r\n'
        + "set \"WJ_REPLACEMENT_START_EXIT=%ERRORLEVEL%\"\r\n"
        + "if not \"%WJ_REPLACEMENT_START_EXIT%\"==\"0\" (echo Start failed. Check activation and logs. & pause)\r\n"
        + "exit /b %WJ_REPLACEMENT_START_EXIT%\r\n"
    ).encode("ascii")
    yield "stop.cmd", (
        "@echo off\r\ncd /d \"%~dp0\"\r\n"
        "if exist replacement.json if exist \"data\\.\" type nul > data\\stop.request\r\n"
    ).encode("ascii")


def build(inputs, slot, output):
    app, module = SLOTS[slot]
    official = inputs / "022" / "files"
    source = [python_runtime(pinned(official / PYTHON_NAME, PYTHON_SHA))]
    pyserial_pin = next(line.split()[0] for line in (inputs / "approved-sha256.txt").read_text().splitlines()
                        if line.split() and line.split()[-1] == PYSERIAL)
    source.append(wheel(pinned(inputs / "files" / PYSERIAL, pyserial_pin)))
    if app == "barcode":
        source.append(fpdf(pinned(official / FPDF_NAME, FPDF_SHA)))
    else:
        source.extend(wheel(pinned(official / name, digest)) for name, digest in PINNED_WHEELS.items())
    source.append(code_members(app, module))
    entries = {}
    seen = set()
    for group in source:
        for name, data in group:
            valid_name(name)
            folded = name.casefold()
            if folded in seen or len(data) > 64 * 1024**2:
                raise ValueError("Duplicate or oversized payload member: " + name)
            entries[name] = data
            seen.add(folded)
    required = {
        "python/python.exe", "python/pythonw.exe", "python/python312.dll", "python/DLLs/_tkinter.pyd",
        "python/DLLs/tcl86t.dll", "python/DLLs/tk86t.dll", "python/tcl/tcl8.6/init.tcl",
        "python/tcl/tk8.6/tk.tcl", f"{SITE}/field_replacement/{module}/__main__.py",
    }
    if app == "weigh_label":
        required |= {f"{SITE}/hid.cp312-win_amd64.pyd", f"{SITE}/barcode/__init__.py"}
    if app == "barcode":
        required |= {"start-vision.cmd", f"{SITE}/field_replacement/vision/__main__.py"}
    if not required <= entries.keys():
        raise ValueError("Missing Windows runtime members: " + repr(sorted(required - entries.keys())))
    if len(entries) > 11999 or sum(map(len, entries.values())) > 250 * 1024**2:
        raise ValueError("Payload exceeds installer limits")
    entries["SHA256SUMS"] = "".join(
        f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in sorted(entries.items())
    ).encode("ascii")
    with ZipFile(output, "x", ZIP_DEFLATED, compresslevel=6) as zip_out:
        for name, data in sorted(entries.items()):
            info = ZipInfo(name, (2026, 11, 21, 0, 0, 0))
            zip_out.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=6)
    return {"app": app, "slot": slot, "file": output.name, "sha256": hash_file(output),
            "bytes": output.stat().st_size, "payload_files": len(entries) - 1}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--slot", choices=SLOTS, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.inputs, args.slot, args.output)))


if __name__ == "__main__":
    main()
