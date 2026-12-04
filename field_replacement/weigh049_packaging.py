"""Build 049 from the already approved Windows weigh runtime wheels."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile

from .build import ROOT, build, hash_file


ZIP_NAME = "WJ-Field-Weigh-049-0.3.3-win-x64.zip"
PART_SIZE = 9_500_000


def package(inputs, output):
    output.mkdir(mode=0o700, exist_ok=False, parents=True)
    path = output / ZIP_NAME
    result = build(inputs, "imm11", path)
    parts = output / "parts"
    parts.mkdir()
    with path.open("rb") as archive:
        for index, block in enumerate(iter(lambda: archive.read(PART_SIZE), b""), 1):
            (parts / f"weigh049.part{index:02}").write_bytes(block)
    source = ROOT / "field_replacement/weigh/windows049"
    for name in ("count-deploy.ps1", "README.md"):
        (output / name).write_bytes((source / name).read_bytes())
    delivery = [path, output / "README.md", output / "count-deploy.ps1", *sorted(parts.glob("weigh049.part*"))]
    (output / "SHA256SUMS").write_text("".join(
        f"{hash_file(item)}  {item.relative_to(output).as_posix()}\n" for item in delivery), encoding="ascii")
    with ZipFile(path) as archive:
        names = set(archive.namelist())
        required = {f"python/Lib/site-packages/{name}" for name in (
            "field_agent/production_context.py", "field_replacement/weigh/count_only.py",
            "field_replacement/weigh/count_window.py", "field_replacement/weigh/label_revisions.py",
            "field_replacement/weigh/station/label_revision_admin.py",
        )}
        if not required <= names or archive.testzip():
            raise ValueError("Windows 049 delivery is incomplete")
    return {**result, "parts": index}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(package(args.inputs, args.output), sort_keys=True))


if __name__ == "__main__":
    main()
