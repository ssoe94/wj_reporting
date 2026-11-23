"""Build the Windows 035 bundle on approved 0.3.3a bytes and 028 wheels."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
import stat

from .build import ROOT, SITE, hash_file, pinned, source_tree, valid_name


BASE = "1aec9ce51f3c3feff45e9b3b4937a53e1e91701c4a641b18cbd0029c56fd900c"
WHEELS = {
    "opencv_python_headless-5.1.0.95-cp37-abi3-win_amd64.whl":
        "2fd11ce2e88feb28869ad5762a31546ce0062e7c55c130c425ccd3918a19e4fa",
    "numpy-2.5.5-cp312-cp312-win_amd64.whl":
        "919eb420662b0b4ba34889df503f3d5329775b0c1d5f7e5f5af4fba8315b1e30",
}
CV_DLL = SITE + "/cv2/cv2.pyd"
COMPANION = SITE + "/field_replacement/vision/"
BARCODE = SITE + "/field_replacement/barcode/"
START = r"""@echo off
chcp 65001 >nul
if exist "%~dp0.vision-blocked" exit /b 1
if not exist "%~dp0.vision-workbench-enabled" (
  echo WJ 비전 등록이 비활성 상태입니다. WJ 视觉登记未启用。
  exit /b 1
)
"%~dp0python\python.exe" -I -B -m field_replacement.vision_universal.field_launcher --data-dir "%~dp0data"
if errorlevel 1 pause
"""


def _manifest(entries):
    return "".join(f"{sha256(data).hexdigest()}  {name}\n" for name, data in sorted(entries.items())).encode("ascii")


def _add(entries, seen, name, data):
    valid_name(name)
    cap = 96 * 1024**2 if name == CV_DLL else 64 * 1024**2
    if name.casefold() in seen or len(data) > cap:
        raise ValueError("Unexpected payload member: " + name)
    entries[name] = data
    seen.add(name.casefold())


def build(base, inputs, output):
    entries = {}
    seen = set()
    with ZipFile(pinned(base, BASE)) as archive:
        for item in archive.infolist():
            if item.filename != "SHA256SUMS":
                _add(entries, seen, item.filename, archive.read(item))
        if _manifest(entries) != archive.read("SHA256SUMS"):
            raise ValueError("Base ZIP payload checksums differ")
    barcode = {name: sha256(data).hexdigest() for name, data in entries.items() if name.startswith(BARCODE)}
    for filename, digest in WHEELS.items():
        with ZipFile(pinned(inputs / "028/files" / filename, digest)) as wheel:
            for item in wheel.infolist():
                if item.is_dir():
                    continue
                target = f"{SITE}/{item.filename}"
                cap = 96 * 1024**2 if target == CV_DLL else 64 * 1024**2
                if stat.S_ISLNK(item.external_attr >> 16) or item.file_size > cap:
                    raise ValueError("Unexpected Windows wheel member")
                _add(entries, seen, target, wheel.read(item))
    # Keep the independently verified base barcode and runtime bytes.
    for name, content in source_tree("field_replacement/vision", {".py"}):
        if name in entries:
            entries[name] = content
        else:
            _add(entries, seen, name, content)
    _add(entries, seen, f"{SITE}/field_replacement/browser.py", (ROOT / "field_replacement/browser.py").read_bytes())
    for package in ("vision_universal", "vision_inspect"):
        for name, data in source_tree(f"field_replacement/{package}", {".py", ".json", ".js", ".html", ".css"}):
            _add(entries, seen, name, data)
    _add(entries, seen, "start-vision-registration.cmd", START.replace("\n", "\r\n").encode("utf-8"))
    entries["VERSION.txt"] = b"0.3.4\r\n"
    if len(entries) > 11999 or sum(map(len, entries.values())) > 250 * 1024**2:
        raise ValueError("Payload exceeds installer limits")
    entries["SHA256SUMS"] = _manifest(entries)
    with ZipFile(output, "x", ZIP_DEFLATED, compresslevel=6) as archive:
        for name, data in sorted(entries.items()):
            archive.writestr(ZipInfo(name, (2026, 11, 22, 0, 0, 0)), data,
                             compress_type=ZIP_DEFLATED, compresslevel=6)
    with ZipFile(output) as archive:
        if archive.testzip() is not None:
            raise ValueError("ZIP payload failed its CRC check")
        if any(sha256(archive.read(name)).hexdigest() != checksum for name, checksum in barcode.items()):
            raise ValueError("A barcode app file changed")
    return {"sha256": hash_file(output), "bytes": output.stat().st_size,
            "payload_files": len(entries) - 1, "barcode_identical": len(barcode),
            "companion_files": sum(name.startswith(COMPANION) for name in entries)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.base, args.inputs, args.output)))


if __name__ == "__main__":
    main()
