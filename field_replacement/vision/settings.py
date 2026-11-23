"""Explicit local sources and disabled-by-default action policies."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import stat

from field_agent.config import _limited_read
from field_agent.protocol import STATION_ID


VISION_CONFIG = "vision.json"
LEGACY_EXE = "slv_standard.exe"


class SettingsError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def local_info(path, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    if not kind(info.st_mode) or reparse:
        raise ValueError("A vision source is not a regular local entry")
    return info


def _local_path(raw, name, data, *, directory=False):
    if not isinstance(raw, str) or not raw.isprintable() or raw.startswith(("//", "\\")):
        raise ValueError("Use an absolute local vision source")
    path = Path(os.path.abspath(raw))
    if not Path(raw).is_absolute() or path.name.casefold() != name:
        raise ValueError("Unexpected vision source name")
    # Reject aliases, junctions and symlink ancestors rather than following
    # them when actions such as expiry or an approved relaunch are enabled.
    for parent in reversed(path.parents):
        local_info(parent, directory=True)
    local_info(path, directory=directory)
    if path.is_relative_to(data.parent) or data.is_relative_to(path):
        raise ValueError("Vision sources must be outside the companion installation")
    return path


def _limits(value, allowed):
    if value is None:
        return None
    if not isinstance(value, dict) or value.keys() != allowed.keys():
        raise ValueError("Incomplete vision retention limits")
    for key, (minimum, maximum) in allowed.items():
        if type(value[key]) is not int or not minimum <= value[key] <= maximum:
            raise ValueError("Invalid vision retention limit")
    return value


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate vision setting")
    return result


@dataclass(frozen=True)
class Settings:
    station_id: str
    language: str
    legacy_exe: Path
    record_dir: Path
    image_dir: Path | None
    restart_enabled: bool
    restart_exe_sha256: str | None
    log_policy: dict | None
    image_policy: dict | None
    log_format: str = "dual_camera"


def load(data):
    data = Path(data).absolute()
    config = data / VISION_CONFIG
    local_info(config)
    raw = json.loads(_limited_read(config, 8192).decode("utf-8-sig"), object_pairs_hook=_object)
    required = {"schema", "station_id", "language", "legacy_exe", "record_dir", "image_dir",
                "restart_enabled", "log_policy", "image_policy"}
    optional = {"restart_exe_sha256", "log_format"}
    if (not isinstance(raw, dict) or not required <= raw.keys() or raw.keys() - required - optional
            or type(raw["schema"]) is not int or raw["schema"] != 1):
        raise ValueError("Invalid companion settings format")
    identity, language = raw["station_id"], raw["language"]
    if (not isinstance(identity, str) or not STATION_ID.fullmatch(identity)
            or not identity.casefold().endswith("-vision") or len(identity) <= len("-vision")
            or language not in ("ko", "zh")):
        raise ValueError("Use a separate companion station ID ending in -vision")
    enabled, digest = raw["restart_enabled"], raw.get("restart_exe_sha256")
    if (type(enabled) is not bool or (enabled and (
            not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest)))
            or (not enabled and digest is not None)):
        raise ValueError("A restart requires the approved exact executable SHA-256")
    exe = _local_path(raw["legacy_exe"], LEGACY_EXE, data)
    records = _local_path(raw["record_dir"], "recorddata", data, directory=True)
    image_dir = raw["image_dir"]
    if image_dir is not None and not isinstance(image_dir, str):
        raise SettingsError("image_dir_type", "Image directory must be a local path or null")
    images = None if image_dir is None else _local_path(image_dir, "pic", data, directory=True)
    log_policy = _limits(raw["log_policy"], {"keep_days": (1, 3650), "max_bytes": (1, 1024**4)})
    image_policy = _limits(raw["image_policy"], {
        "keep_days": (1, 3650), "ok_sample_every": (1, 10000), "min_free_bytes": (1, 1024**4),
    })
    if image_policy is not None and images is None:
        raise ValueError("Image retention requires a separate Pic folder")
    log_format = raw.get("log_format", "dual_camera")
    if log_format not in ("dual_camera", "single_camera"):
        raise SettingsError("log_format_invalid", "Unknown companion log format")
    if log_format == "single_camera" and (enabled or log_policy is not None or image_policy is not None):
        raise SettingsError("single_camera_readonly", "Single-camera observation is read-only")
    return Settings(identity, language, exe, records, images, enabled, digest, log_policy, image_policy, log_format)
