"""Split and reassemble a verified jig ZIP without installing it."""

import argparse
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory


MAX_ARCHIVE = 64 * 1024**2
MAX_PARTS = 256
DEFAULT_CHUNK = 8 * 1024**2
HEX = re.compile(r"[a-f0-9]{64}", re.ASCII)


def split(package, target, size):
    if not 256 * 1024 <= size <= DEFAULT_CHUNK:
        raise ValueError("Use a split size between 256 KiB and 8 MiB")
    length = package.stat().st_size
    if not 0 < length <= MAX_ARCHIVE:
        raise ValueError("Unsupported jig ZIP size")
    target.mkdir()
    total = sha256()
    parts = []
    with package.open("rb") as source:
        for index, payload in enumerate(iter(lambda: source.read(size), b""), 1):
            part = f"jig-part-{index:03d}.bin"
            (target / part).write_bytes(payload)
            parts.append({"file": part, "bytes": len(payload), "sha256": sha256(payload).hexdigest()})
            total.update(payload)
    if sum(part["bytes"] for part in parts) != length:
        raise ValueError("Jig ZIP size changed while splitting")
    document = {"schema": 1, "bytes": length, "sha256": total.hexdigest(), "parts": parts}
    (target / "parts.json").write_text(json.dumps(document, indent=2) + "\n", encoding="ascii")
    return document


def assemble(manifest, output, trusted):
    if not HEX.fullmatch(trusted) or manifest.stat().st_size > 64 * 1024:
        raise ValueError("Supply the approved ZIP SHA256")
    with manifest.open("rb") as stream:
        document = json.loads(stream.read(64 * 1024 + 1))
    parts = document["parts"]
    if (document["schema"] != 1 or document["sha256"] != trusted
            or type(document["bytes"]) is not int or not 0 < document["bytes"] <= MAX_ARCHIVE
            or not isinstance(parts, list) or not 0 < len(parts) <= MAX_PARTS):
        raise ValueError("Invalid or unapproved split manifest")
    if os.path.lexists(output):
        raise ValueError("Use a new output ZIP path")
    with TemporaryDirectory(dir=output.parent, prefix=".jig-transfer-") as working:
        temporary = Path(working) / "jig.zip"
        with temporary.open("xb") as destination:
            for index, part in enumerate(parts, 1):
                name = f"jig-part-{index:03d}.bin"
                length = part["bytes"]
                if (part["file"] != name or type(length) is not int or not 0 < length <= DEFAULT_CHUNK
                        or not HEX.fullmatch(part["sha256"])):
                    raise ValueError("Invalid split member")
                path = manifest.parent / name
                if path.is_symlink() or path.stat().st_size != length:
                    raise ValueError("Split member size differs")
                with path.open("rb") as source:
                    data = source.read(length + 1)
                if len(data) != length or sha256(data).hexdigest() != part["sha256"]:
                    raise ValueError("Split member SHA256 differs")
                destination.write(data)
                if destination.tell() > document["bytes"]:
                    raise ValueError("Reassembled ZIP exceeds approved size")
            if destination.tell() != document["bytes"]:
                raise ValueError("Reassembled ZIP size differs")
        with temporary.open("rb") as source:
            if file_digest(source, "sha256").hexdigest() != trusted:
                raise ValueError("Reassembled ZIP SHA256 differs")
        if os.name == "nt":
            temporary.rename(output)  # Windows does not replace an existing target.
        else:
            os.link(temporary, output)
    return {"bytes": document["bytes"], "sha256": trusted, "parts": len(parts)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    operations = parser.add_subparsers(dest="action", required=True)
    divide = operations.add_parser("split")
    divide.add_argument("--package", type=Path, required=True)
    divide.add_argument("--out-dir", type=Path, required=True)
    divide.add_argument("--chunk-bytes", type=int, default=DEFAULT_CHUNK)
    join = operations.add_parser("assemble")
    join.add_argument("--manifest", type=Path, required=True)
    join.add_argument("--output", type=Path, required=True)
    join.add_argument("--sha256", required=True)
    args = parser.parse_args()
    if args.action == "split":
        result = split(args.package, args.out_dir, args.chunk_bytes)
    else:
        result = assemble(args.manifest, args.output, args.sha256)
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
