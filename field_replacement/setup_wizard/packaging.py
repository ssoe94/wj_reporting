"""Build the offline Windows setup wizard from previously verified local inputs."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import stat
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from field_replacement.build import PYTHON_NAME, PYTHON_SHA, ROOT, hash_file, pinned, python_runtime, valid_name


SOURCE = ROOT / "field_replacement/setup_wizard"
ZIP_NAME = "WJ-Field-Setup-050-win-x64.zip"
PRIVATE_NAME = "WJ-Field-Setup-050-imm11-private.zip"
PART_BYTES = 9_500_000
SOURCE_SUFFIXES = {".py", ".html", ".css", ".js"}
ARCHIVE_STAMP = (2026, 11, 23, 0, 0, 0)
LEGACY_KITS = {
    "0.4.1/final/WJ-Field-imm10-0.3.4-script-fix-039.zip": (
        "d98956bfe1434729b268c67cb4e67140fcb6b34255d82c5af5a1388d0837edd7",
        ("imm10", "barcode"),
    ),
    "0.4.1/final/WJ-Field-imm11-0.3.2b-script-fix-039.zip": (
        "ec01c3275de183b8cfa921a775fe835265434ccd7af0ccbea33866dd0fcaf859",
        ("imm11",),
    ),
    "0.4.0/WJ-Production-Inspection-Station-0.4.0-win-x64.zip": (
        "209734b732f6d2993dbfddd3a9ea2e0067b2bd3230c2420cf415dd84ee2a98e0",
        ("station040",),
    ),
    "0.4.1/final/imm11/WJ-Production-Inspection-Station-imm11-0.4.1-win-x64.zip": (
        "4ef97e258a67b35fdb7a4a3f6a6e8732238ccfda716dadd2fb4c4206fcb7fbdb",
        ("station041",),
    ),
}
JIG_FILES = {
    "jig-deploy.ps1": "7901a12a09961e76b237ab13c2e8c3f45d409a549efda82f301f6b7aa17a25d4",
    "jig-deploy.py": "3f67e66a079ab8679fe81019173042556a56115fe2354d5a539b3eaa6cad9ad0",
}
PRIVATE_FILES = {
    "imm11-issuer-plan-046.json": "2dc8e03f08ab48fe10dd1b3d3d5e083d79602ca917007185b80a066ef3854154",
    "imm11-issuer-precheck-046.py": "a96efa606038d057f43a4d9205c304690215781b6d18c6c6d8764aaf7cace44b",
}


def digest_rows(checks):
    return "".join(f"{digest}  {name}\n" for name, digest in sorted(checks.items())).encode("ascii")


def inspect_archive(path):
    with ZipFile(path) as archive:
        names = set()
        for entry in archive.infolist():
            name = entry.filename
            valid_name(name)
            if name.casefold() in names or stat.S_ISLNK(entry.external_attr >> 16):
                raise ValueError("Duplicate or linked archive entry")
            names.add(name.casefold())
        checks = {}
        for line in archive.read("SHA256SUMS").decode("ascii").splitlines():
            digest, name = line.split("  ", 1)
            valid_name(name)
            if not re.fullmatch(r"[0-9a-f]{64}", digest) or name in checks:
                raise ValueError("Invalid package manifest")
            checks[name] = digest
        if set(archive.namelist()) != {"SHA256SUMS", *checks}:
            raise ValueError("Package manifest differs from its archive")
        for name, expected in checks.items():
            with archive.open(name) as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                    raise ValueError(f"Package member checksum mismatch: {name}")
    return checks


def write_archive(path, members):
    checks = {}
    normalized = {"sha256sums"}
    with ZipFile(path, "x", ZIP_DEFLATED) as archive:
        for name, data in sorted(members.items()):
            valid_name(name)
            if name.casefold() in normalized:
                raise ValueError(f"Duplicate Windows member: {name}")
            normalized.add(name.casefold())
            checks[name] = hashlib.sha256(data).hexdigest()
            write_entry(archive, name, data)
        write_entry(archive, "SHA256SUMS", digest_rows(checks))
    return inspect_archive(path)


def write_entry(archive, name, data):
    info = ZipInfo(name, ARCHIVE_STAMP)
    info.compress_type = ZIP_DEFLATED
    archive.writestr(info, data, compresslevel=6)


def collect_code():
    payload = {}
    for directory in (SOURCE, ROOT / "field_agent"):
        for path in sorted(directory.rglob("*")):
            name = path.relative_to(ROOT)
            if (
                path.is_file() and not path.is_symlink() and path.suffix in SOURCE_SUFFIXES
                and not any(part.startswith(".") for part in name.parts)
                and not {"windows", "tests", "__pycache__"}.intersection(name.parts)
                and path.name != "packaging.py"
                and not path.name.startswith("test_")
            ):
                payload[name.as_posix()] = path.read_bytes()
    for name in ("field_replacement/__init__.py", "field_replacement/browser.py"):
        payload[name] = (ROOT / name).read_bytes()
    for name in ("run-wizard.py", "open-browser.ps1"):
        payload[name] = (SOURCE / "windows" / name).read_bytes()
    if "field_replacement/setup_wizard/__main__.py" not in payload:
        raise ValueError("Wizard entry point missing")
    return payload


def approved_scripts(packages):
    payload = {}
    for name, (digest, profiles) in LEGACY_KITS.items():
        with ZipFile(pinned(packages / name, digest)) as archive:
            for item in archive.infolist():
                path = Path(item.filename)
                if len(path.parts) == 1 and path.suffix in {".ps1", ".psd1"}:
                    if stat.S_ISLNK(item.external_attr >> 16):
                        raise ValueError("Linked PowerShell member")
                    content = archive.read(item)
                    for profile in profiles:
                        payload[f"scripts/{profile}/{path.name}"] = content
    for name, digest in JIG_FILES.items():
        path = pinned(packages / "jig-040/0.4.3" / name, digest)
        payload[f"scripts/jig043/{name}"] = path.read_bytes()
    return payload


def private_scripts(directory):
    return {f"private/{name}": pinned(directory / name, digest).read_bytes()
            for name, digest in PRIVATE_FILES.items()}


def split_package(archive, directory):
    directory.mkdir(exist_ok=False)
    parts = {}
    with archive.open("rb") as source:
        number = 1
        while data := source.read(PART_BYTES):
            name = f"wizard.part{number:02}"
            with (directory / name).open("xb") as output:
                output.write(data)
            parts[f"parts/{name}"] = hashlib.sha256(data).hexdigest()
            number += 1
    if number > 100:
        raise ValueError("Too many DWS parts")
    return parts


def build(project_root, output, *, include_imm11_private=False):
    project_root = Path(project_root)
    output = Path(output)
    runtime = pinned(project_root / "runtime-inputs/022/files" / PYTHON_NAME, PYTHON_SHA)
    payload = collect_code() | approved_scripts(project_root / "packages") | dict(python_runtime(runtime))
    if "python/pythonw.exe" not in payload:
        raise ValueError("Approved Windows launcher missing")
    private = private_scripts(project_root / "notes/work-046") if include_imm11_private else {}
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    path = output / ZIP_NAME
    zipped = write_archive(path, payload)
    hashes = {ZIP_NAME: hash_file(path)}
    hashes.update(split_package(path, output / "parts"))
    if private:
        write_archive(output / PRIVATE_NAME, private)
        hashes[PRIVATE_NAME] = hash_file(output / PRIVATE_NAME)
    for name in ("install-wizard.ps1", "README.md"):
        (output / name).write_bytes((SOURCE / "windows" / name).read_bytes())
        hashes[name] = hash_file(output / name)
    (output / "SHA256SUMS").write_bytes(digest_rows(hashes))
    return {"file": ZIP_NAME, "bytes": path.stat().st_size, "members": len(zipped),
            "runtime_sha256": PYTHON_SHA, "sha256": hashes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--include-imm11-private", action="store_true")
    args = parser.parse_args()
    print(json.dumps(build(args.project_root, args.output, include_imm11_private=args.include_imm11_private),
                     indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
