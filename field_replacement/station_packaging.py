"""Build the offline Windows station package from the two checked 035 bundles."""

import argparse
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from .build import ROOT, SITE, hash_file, pinned, source_tree, valid_name


VERSION = "0.4.1"
OLD_WEIGH = "WJ-Field-Production-imm11-0.3.2b-win-x64.zip"
OLD_VISION = "WJ-Field-Production-barcode-vision-0.3.4-win-x64.zip"
WEIGH_HASH = "8a5546b1dec4bde48348d2f9fb46de755fc3a5c13c6d69f76c7bfbf73c669259"
VISION_HASH = "990b8139f9a17c0e96f978de70e9e2d1bde763016163f574602937110595c43a"
CV_DLL = SITE + "/cv2/cv2.pyd"
WINDOWS = ROOT / "field_replacement/station/windows"
PINNED_WEIGH_TEST_IGNORE = SITE + "/tests/test_outputs/.gitignore"
PRIVATE_MEMBER = re.compile(r"^data(?:/|$)|(?:^|/)\.(?:env|git|_)[^/]*(?:/|$)|(?:^|/)activation\.json$", re.I)
CORE = "components/barcode-companion.zip"
MODULES = {"shell": "components/shell.zip", "barcode": CORE, "companion": CORE,
           "weigh": "components/weigh.zip", "vision": "components/vision.zip"}
IMM11_MODULES = {"shell": MODULES["shell"], "companion": MODULES["shell"],
                 "weigh": MODULES["weigh"], "vision": MODULES["vision"]}
PROFILES = {"full": MODULES, "imm11": IMM11_MODULES}


def _read_checks(archive):
    result = {}
    for line in archive.read("SHA256SUMS").decode("ascii").splitlines():
        code, name = line.split("  ", 1)
        valid_name(name)
        if len(code) != 64 or any(char not in "0123456789abcdef" for char in code) or name.casefold() in result:
            raise ValueError("Invalid package manifest entry")
        result[name.casefold()] = (name, code)
    return dict(result.values())


def _check_inner(archive):
    checks = _read_checks(archive)
    names = set()
    total = 0
    for item in archive.infolist():
        name = item.filename
        valid_name(name)
        if ((name != PINNED_WEIGH_TEST_IGNORE and PRIVATE_MEMBER.search(name))
                or name.casefold() in names or stat.S_ISLNK(item.external_attr >> 16)
                or item.file_size > (96 if name == CV_DLL else 64) * 1024**2):
            raise ValueError("Invalid inner package entry: " + name)
        names.add(name.casefold())
        total += item.file_size
    if (set(archive.namelist()) != {"SHA256SUMS", *checks} or len(names) > 12000
            or total > 256 * 1024**2 or not {"python/python.exe", "VERSION.txt"} <= checks.keys()):
        raise ValueError("Unexpected inner package contents")
    for name, expected in checks.items():
        with archive.open(name) as stream:
            if file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError("Inner package checksum mismatch: " + name)
    return checks


def _entry(name, compression=ZIP_DEFLATED):
    info = ZipInfo(name, (2026, 11, 22, 0, 0, 0))
    info.compress_type = compression
    return info


def _transfer(source, writer):
    checksum = sha256()
    while data := source.read(1024 * 1024):
        writer.write(data)
        checksum.update(data)
    return checksum.hexdigest()


def _payload_file(name):
    return not any(part.startswith(".") for part in name.split("/"))


def _rewrite(base, target, select, updated):
    with ZipFile(base) as source, ZipFile(target, "x", ZIP_DEFLATED, compresslevel=6) as package:
        old_names = {name for name in source.namelist()
                     if name != "SHA256SUMS" and _payload_file(name) and select(name)}
        updated = {name: data for name, data in updated.items() if _payload_file(name)}
        manifest = []
        for name in sorted(old_names | updated.keys()):
            valid_name(name)
            if name in updated:
                data = updated[name]
                package.writestr(_entry(name), data)
                digest = sha256(data).hexdigest()
            else:
                with source.open(name) as payload, package.open(_entry(name), "w") as writer:
                    digest = _transfer(payload, writer)
            manifest.append(f"{digest}  {name}\n")
        package.writestr(_entry("SHA256SUMS"), "".join(manifest).encode("ascii"))


def _shell_files(name):
    if not name.startswith(f"{SITE}/"):
        return name.startswith("python/") or name in ("APP.txt", "VERSION.txt")
    return (name.startswith(f"{SITE}/field_agent/") or name.startswith(f"{SITE}/field_pilot/")
            or name.startswith(f"{SITE}/serial/")
            or name == f"{SITE}/field_replacement/__init__.py")


def _shared_module_files(name):
    relative = name.removeprefix(f"{SITE}/")
    return not (
        relative.startswith(("cv2/", "numpy/", "numpy.libs/", "numpy-", "opencv_python_headless-",
                             "field_replacement/vision_inspect/", "field_replacement/vision_universal/"))
        or name == "start-vision-registration.cmd"
    )


def _without_barcode(name):
    relative = name.removeprefix(f"{SITE}/")
    return name != "start.cmd" and not relative.startswith((
        "field_replacement/barcode/", "field_agent/barcode_", "field_pilot/barcode_observer.py",
    ))


def _derive(base, folder, profile):
    version = {"APP.txt": b"station\r\n", "VERSION.txt": (VERSION + "\r\n").encode("ascii")}
    shell = dict(source_tree("field_replacement/station", {".py", ".js", ".css", ".html", ".json"}))
    if f"{SITE}/field_replacement/station/__main__.py" not in shell:
        raise ValueError("The station entry point is required before a release build")
    shared_path = "field_agent/production_context.py"
    shared = {f"{SITE}/{shared_path}": (ROOT / shared_path).read_bytes()}
    uploader_path = "field_agent/uploader.py"
    uploader = {f"{SITE}/{uploader_path}": (ROOT / uploader_path).read_bytes()}
    browser_path = "field_replacement/browser.py"
    browser = {f"{SITE}/{browser_path}": (ROOT / browser_path).read_bytes()}
    companion = dict(source_tree("field_replacement/vision", {".py"}))
    shell_sources = shell | version | shared | uploader | browser
    vision = dict(source_tree("field_replacement/vision_universal", {".py", ".js", ".css", ".html", ".json"}))
    vision_sources = vision | shared | browser
    shell_target = folder / "shell.zip"
    vision_target = folder / "vision.zip"
    if profile == "imm11":
        # The shell and companion use the same portable Python in the transfer.
        _rewrite(base, shell_target, lambda name: _shell_files(name) and _without_barcode(name),
                 shell_sources | companion)
        _rewrite(base, vision_target, _without_barcode, vision_sources | companion | {"APP.txt": b"vision\r\n"})
    else:
        _rewrite(base, shell_target, _shell_files, shell_sources)
        barcode_path = "field_replacement/barcode/app.py"
        barcode = {f"{SITE}/{barcode_path}": (ROOT / barcode_path).read_bytes()}
        _rewrite(base, folder / "barcode-companion.zip", _shared_module_files, barcode | companion)
        _rewrite(base, vision_target, lambda name: True, vision_sources)


def _windows_artifacts():
    return {path.name: path.read_bytes() for path in WINDOWS.iterdir()
            if path.is_file() and not path.name.startswith("._") and path.suffix in {".ps1", ".md"}}


def build(approved_root, output, *, profile="full"):
    if profile not in PROFILES:
        raise ValueError("Unknown station package profile")
    modules = PROFILES[profile]
    approved_root = Path(approved_root)
    output = Path(output)
    barcode_source = pinned(approved_root / "0.3.4/field-035" / OLD_VISION, VISION_HASH)
    weigh_source = pinned(approved_root / "0.3.2b" / OLD_WEIGH, WEIGH_HASH)
    inputs = {"0.3.4": VISION_HASH, "0.3.2b": WEIGH_HASH}
    counts = {}
    with TemporaryDirectory(prefix="station-release-", dir=output.parent) as working:
        directory = Path(working)
        _derive(barcode_source, directory, profile)
        payload = {}
        for member in sorted(set(modules.values())):
            source = weigh_source if member == modules["weigh"] else directory / Path(member).name
            with ZipFile(source) as zip_source:
                checks = _check_inner(zip_source)
            payload[member] = hash_file(source), source
            counts[member] = len(checks)
        release = {"schema": 1, "version": VERSION, "modules": modules,
                   "sha256": {name: checksum for name, (checksum, _) in payload.items()}, "bases": inputs}
        if profile != "full":
            release["profile"] = profile
        with ZipFile(output, "x") as archive:
            outer_hashes = {}
            artifacts = _windows_artifacts()
            artifacts["release.json"] = (json.dumps(release, indent=2, sort_keys=True) + "\n").encode("ascii")
            for name, data in sorted(artifacts.items()):
                archive.writestr(_entry(name), data)
                outer_hashes[name] = sha256(data).hexdigest()
            for name, (expected, source) in sorted(payload.items()):
                with source.open("rb") as stream, archive.open(_entry(name, ZIP_STORED), "w") as writer:
                    observed = _transfer(stream, writer)
                if observed != expected:
                    raise ValueError("A checked package changed during the build")
                outer_hashes[name] = expected
            archive.writestr(_entry("SHA256SUMS"),
                             "".join(f"{checksum}  {name}\n" for name, checksum in sorted(outer_hashes.items())))
    with ZipFile(output) as verified:
        if verified.testzip() is not None:
            raise ValueError("Failed package CRC check")
    return {"file": output.name, "sha256": hash_file(output), "bytes": output.stat().st_size,
            "component_paths": modules, "checked_inner_entries": counts,
            "imm11_zip_byte_identical": True, "bases": inputs}


def write_delivery_sidecars(output):
    """Export the four exact scripts and README beside the independently hashed ZIP."""
    output = Path(output)
    names = ("install.ps1", "verify.ps1", "rollback.ps1", "station-deploy.ps1", "README.md")
    targets = [output.parent / name for name in (*names, "SHA256SUMS")]
    if any(path.exists() or path.is_symlink() for path in targets):
        raise ValueError("Use a new output directory for release scripts")
    manifest = {output.name: hash_file(output)}
    with ZipFile(output) as archive:
        for name in names:
            target = output.parent / name
            data = archive.read(name)
            with target.open("xb") as handle:
                handle.write(data)
            manifest[name] = sha256(data).hexdigest()
    with (output.parent / "SHA256SUMS").open("x", encoding="ascii", newline="\n") as handle:
        handle.writelines(f"{digest}  {name}\n" for name, digest in sorted(manifest.items()))
    return manifest


def main(argv=None):
    argument = argparse.ArgumentParser(description=__doc__)
    argument.add_argument("--packages", type=Path, required=True)
    argument.add_argument("--output", type=Path, required=True)
    argument.add_argument("--sidecars", action="store_true")
    argument.add_argument("--profile", choices=PROFILES, default="full")
    args = argument.parse_args(argv)
    result = build(args.packages, args.output, profile=args.profile)
    if args.sidecars:
        result["delivery_files"] = write_delivery_sidecars(args.output)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
