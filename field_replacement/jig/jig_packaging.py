"""Build deterministic jig delivery code and DWS parts from tracked source."""

import argparse
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import re
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[2]
AGENT = ("__init__", "config", "ledger", "protocol", "resources", "transport", "uploader")
SIDECARS = ("jig-deploy.py", "jig-deploy.ps1", "jig-transfer.py", "README.md")
JIG = "field_replacement/jig/"
WINDOWS = JIG + "windows/"


def source(root, commit, path):
    return subprocess.check_output(["git", "show", f"{commit}:{path}"], cwd=root)


def archive_files(root, commit):
    common = ("field_replacement/__init__.py", "field_replacement/browser.py",
              *(f"field_agent/{name}.py" for name in AGENT))
    names = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", commit, JIG],
                                    cwd=root, text=True).splitlines()
    observed = []
    for name in names:
        relative = Path(name.removeprefix(JIG))
        if relative.parts[0] in ("tests", "windows") or relative.name == "jig_packaging.py":
            continue
        if relative.suffix not in (".py", ".js", ".html", ".css", ".md", ".txt", ".wav"):
            raise ValueError("Unexpected file in jig code subtree")
        if any(part.startswith(".") or part in {"data", "vendor", "__pycache__"} for part in relative.parts):
            raise ValueError("Unexpected file in jig code subtree")
        observed.append(name)
    return {name: source(root, commit, name) for name in (*common, *observed)}


def checksum_rows(paths):
    return "".join(f"{sha256(blob).hexdigest()}  {name}\n" for name, blob in sorted(paths.items()))


def build(root, output, version):
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){2}", version, re.ASCII):
        raise ValueError("A numeric three-part version is required")
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    paths = archive_files(root, commit)
    paths["RELEASE.json"] = (json.dumps({"component": "wj-jig", "schema": 1, "version": version},
                                       sort_keys=True) + "\n").encode("ascii")
    release_manifest = checksum_rows(paths).encode("ascii")
    output.mkdir(parents=True, exist_ok=False)
    name = f"WJ-Jig-{version}-source.zip"
    archive = output / name
    with ZipFile(archive, "x", ZIP_DEFLATED, compresslevel=6) as zipped:
        for filename, blob in sorted({**paths, "SHA256SUMS": release_manifest}.items()):
            info = ZipInfo(filename, (2026, 11, 23, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            zipped.writestr(info, blob, compresslevel=6)
    with ZipFile(archive) as zipped:
        if zipped.testzip() or set(zipped.namelist()) != {*paths, "SHA256SUMS"}:
            raise ValueError("Jig ZIP content check failed")
        for filename, contents in paths.items():
            if zipped.read(filename) != contents:
                raise ValueError("Jig ZIP differs from source")
    delivery = {sidecar: source(root, commit, WINDOWS + sidecar) for sidecar in SIDECARS}
    for filename, contents in delivery.items():
        (output / filename).write_bytes(contents)
    delivery[name] = archive.read_bytes()
    external = checksum_rows(delivery)
    (output / "SHA256SUMS").write_text(external, encoding="ascii", newline="\n")
    spec = importlib.util.spec_from_file_location("jig_transfer", output / "jig-transfer.py")
    transfer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(transfer)
    parts = transfer.split(archive, output / "parts", transfer.DEFAULT_CHUNK)
    return {"commit": commit, "version": version, "zip": name, "bytes": len(delivery[name]),
            "sha256": sha256(delivery[name]).hexdigest(), "code_files": len(paths),
            "delivery_checks": len(delivery), "parts": parts["parts"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--version", required=True)
    args = parser.parse_args()
    print(json.dumps(build(ROOT, args.output, args.version), ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
