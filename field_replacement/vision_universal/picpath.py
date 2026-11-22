"""Bounded, read-only import of recognized vendor PicPath originals."""

from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
import re
from secrets import token_bytes
from threading import Lock
from time import monotonic, time

from field_pilot.vision_observer import _open_read
from field_replacement.vision.settings import local_info

from .recipe import RecipeError


MAX_IMAGE = 12 * 1024**2
MAX_ENTRIES = 25_000
MAX_SELECTION = 64
MIN_AGE = 5
SEEN_FILE = re.compile(r"(\d{14})_(\d{1,12})\.bmp", re.IGNORECASE | re.ASCII)
DAY = re.compile(r"\d{4}([.-])\d{1,2}\1\d{1,2}", re.ASCII)


def _path_chain(path, *, directory):
    if not path.is_absolute() or path == Path(path.anchor) or str(path).startswith(("//", "\\\\")):
        raise RecipeError("Choose a dedicated folder on a local drive")
    if os.name == "nt":
        import ctypes
        get_drive = ctypes.windll.kernel32.GetDriveTypeW
        get_drive.argtypes = (ctypes.c_wchar_p,)
        get_drive.restype = ctypes.c_uint
        if get_drive(path.anchor) != 3:
            raise RecipeError("Choose a fixed local drive")
    for parent in reversed(path.parents):
        if parent != Path(parent.anchor):
            local_info(parent, directory=True)
    return local_info(path, directory=directory)


def _vendor_root(config):
    if config.name.casefold() != "config.ini":
        raise RecipeError("Choose the vendor config.ini")
    _path_chain(config, directory=False)
    with _open_read(config) as stream:
        data = stream.read(262145)
    if len(data) > 262144:
        raise RecipeError("Vendor config.ini is too large")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        contents = data.decode("utf-16")
    else:
        try:
            contents = data.decode("utf-8-sig")
        except UnicodeError:
            contents = data.decode("gb18030")
    picture_paths = []
    system = False
    for line in contents.splitlines():
        section = re.fullmatch(r"\s*\[([^]]+)\]\s*(?:[;#].*)?", line)
        if section:
            system = section[1].strip().casefold() == "system"
        elif system:
            value = re.fullmatch(r"\s*PicPath\s*=\s*(.*?)\s*", line, re.IGNORECASE)
            if value:
                picture_paths.append(value[1].strip('"'))
    if len(picture_paths) != 1:
        raise RecipeError("Vendor SYSTEM.PicPath is missing or repeated")
    configured = picture_paths[0]
    path = Path(configured)
    if (not configured or not configured.isprintable() or ".." in path.parts or path.drive and not path.is_absolute()
            or (os.name == "nt" and not path.is_absolute() and path.root)):
        raise RecipeError("PicPath is not a local source")
    root = config.parent / path
    _path_chain(root, directory=True)
    return root


def _same_day(label, date):
    if not DAY.fullmatch(label):
        return False
    try:
        year, month, day = (int(part) for part in re.split("[.-]", label))
        return (year, month, day) == (date.year, date.month, date.day)
    except ValueError:
        return False


def _classify(path):
    match = SEEN_FILE.fullmatch(path.name)
    if not match:
        return None
    try:
        capture = datetime.strptime(match[1], "%Y%m%d%H%M%S")
    except ValueError:
        return None
    folders = list(path.parts[:-1])
    if not 2 <= len(folders) <= 5:
        return None
    if DAY.fullmatch(folders[0]):
        if not _same_day(folders.pop(0), capture.date()):
            return None
    if len(folders) < 2 or folders[0].casefold() not in ("cam1", "cam2"):
        return None
    camera = folders.pop(0).capitalize()
    if folders[0] == "原图":
        folders.pop(0)
    if not folders or folders[0].casefold() not in ("ok", "ng"):
        return None
    verdict = folders.pop(0).upper()
    if folders and (len(folders) != 1 or not _same_day(folders[0], capture.date())):
        return None
    return capture, camera, verdict


def _stamp(info):
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size


class PicPath:
    def __init__(self, config, workspace):
        self.root = _vendor_root(Path(config))
        workspace = Path(workspace).absolute()
        if workspace.is_relative_to(self.root) or self.root.is_relative_to(workspace):
            raise RecipeError("Keep new work and original camera files in separate folders")
        self._key = token_bytes(32)
        self._selection = {}
        self._lock = Lock()

    def list_images(self):
        _path_chain(self.root, directory=True)
        pending = [self.root]
        candidates = []
        visited = 0
        cutoff = time() - MIN_AGE
        deadline = monotonic() + 1
        while pending and visited < MAX_ENTRIES and monotonic() < deadline:
            parent = pending.pop()
            try:
                local_info(parent, directory=True)
                with os.scandir(parent) as files:
                    for entry in files:
                        visited += 1
                        if visited > MAX_ENTRIES or monotonic() >= deadline:
                            break
                        path = Path(entry.path)
                        rel = path.relative_to(self.root)
                        if entry.name.startswith(".") or entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False) and len(rel.parts) <= 5:
                            try:
                                local_info(path, directory=True)
                            except (OSError, ValueError):
                                continue
                            pending.append(path)
                        elif metadata := _classify(rel):
                            try:
                                info = local_info(path)
                            except (OSError, ValueError):
                                continue
                            if info.st_mtime <= cutoff and 0 < info.st_size <= MAX_IMAGE:
                                candidates.append((*metadata, path, _stamp(info)))
            except (OSError, ValueError):
                continue
        chosen = sorted(candidates, key=lambda item: (item[0], item[3].name), reverse=True)[:MAX_SELECTION]
        records = []
        selection = {}
        for stamp, camera, verdict, path, identity in chosen:
            ref = sha256(self._key + os.fsencode(path.relative_to(self.root)) + repr(identity).encode("ascii")).hexdigest()
            selection[ref] = path, identity, camera
            records.append({"id": ref, "label": f"{camera} · {verdict} · {path.name}",
                            "modified_at": datetime.fromtimestamp(identity[2] / 1e9, timezone.utc).isoformat(),
                            "camera": camera, "captured_local": stamp.isoformat()})
        with self._lock:
            self._selection = selection
        return records

    def read_image(self, image_id, *, slot=None):
        if not isinstance(image_id, str):
            raise RecipeError("Choose a listed original")
        with self._lock:
            source = self._selection.get(image_id)
        if source is None:
            raise RecipeError("Reload original sample list")
        path, expected, camera = source
        if isinstance(slot, str) and slot.casefold() in ("cam1", "cam2") and slot.casefold() != camera.casefold():
            raise RecipeError("The original belongs to a different camera slot")
        if _stamp(_path_chain(path, directory=False)) != expected:
            raise RecipeError("Original changed since it was listed")
        with _open_read(path) as stream:
            if _stamp(os.fstat(stream.fileno())) != expected:
                raise RecipeError("Original changed during read")
            data = stream.read(expected[-1] + 1)
            if (len(data) != expected[-1] or not data.startswith(b"BM")
                    or _stamp(os.fstat(stream.fileno())) != expected):
                raise RecipeError("Original is incomplete or changed during read")
        return data
