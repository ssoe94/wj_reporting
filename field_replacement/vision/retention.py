"""Bounded review and explicit offline application of native retention policy."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from hashlib import sha256
import os
from pathlib import Path
import re
from shutil import disk_usage

from field_agent.protocol import SHANGHAI
from field_pilot.vision_observer import _FILE

from .settings import local_info


REVIEW_ENTRIES = 16_384
APPLY_ENTRIES = 100_000
DELETE_LIMIT = 40
_IMAGE = re.compile(r"(\d{8})\d{6}_\d{1,12}\.(bmp|png|jpg|jpeg)", re.IGNORECASE)
_CAMERA = {"cam1", "cam2"}
_FORMAT = {"screenshot", "printscreen", "截图", "原图"}
_DATE_FOLDER = re.compile(r"\d{4}\.\d{1,2}\.\d{1,2}")


@dataclass(frozen=True)
class Item:
    path: Path
    date: date
    modified: date
    identity: tuple
    size: int
    sample: str | None = None
    kind: str | None = None


def _ymd(raw):
    return date.fromisoformat(f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}")


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def _log(parts):
    if len(parts) == 1 and _FILE.fullmatch(parts[0]):
        return _ymd(parts[0][:8]), None, "log"
    return None


def _image(parts):
    if _DATE_FOLDER.fullmatch(parts[0]):
        folder = date(*map(int, parts[0].split(".")))
        parts = parts[1:]
    else:
        folder = None
    if len(parts) not in (3, 4) or parts[0].casefold() not in _CAMERA:
        return None
    if len(parts) == 4 and parts[1].casefold() not in _FORMAT:
        return None
    camera, kind, name = parts[0].casefold(), parts[-2].casefold(), parts[-1]
    found = _IMAGE.fullmatch(name)
    if not found or kind not in {"ok", "ng"}:
        return None
    observed = _ymd(found[1])
    if folder is not None and observed != folder:
        return None
    sample = camera + ":" + name.rsplit(".", 1)[0]
    return observed, sample, kind


def _scan(root, classify, limit, depth):
    local_info(root, directory=True)
    items = []
    pending = [root]
    visited = 0
    while pending:
        directory = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                visited += 1
                if visited > limit:
                    return items, True
                path = directory / entry.name
                parts = path.relative_to(root).parts
                if entry.is_dir(follow_symlinks=False) and len(parts) < depth:
                    try:
                        local_info(path, directory=True)
                    except ValueError:  # Junctions are deliberately excluded.
                        continue
                    pending.append(path)
                    continue
                try:
                    metadata = classify(parts)
                    if metadata is None:
                        continue
                    info = local_info(path)
                except ValueError:  # Unrecognized date, link or device.
                    continue
                except FileNotFoundError:
                    return items, True
                observed, sample, kind = metadata
                modified = datetime.fromtimestamp(info.st_mtime, SHANGHAI).date()
                items.append(Item(path, observed, modified, _identity(info), info.st_size, sample, kind))
    return items, False


def _age(item, today):
    # Use both the recorded date and last write time to retain recently
    # restored/copied material and files from still-open production dates.
    return (today - max(item.date, item.modified)).days


def _log_plan(items, today, policy):
    if policy is None:
        return []
    remaining = sum(item.size for item in items)
    candidates = []
    for item in sorted(items, key=lambda item: (max(item.date, item.modified), item.path.name)):
        expired = _age(item, today) >= policy["keep_days"]
        if _age(item, today) > 1 and (expired or remaining > policy["max_bytes"]):
            candidates.append(item)
            remaining -= item.size
    return candidates


def _image_plan(items, today, policy):
    if policy is None:
        return []
    candidates = []
    for item in items:
        age = _age(item, today)
        sampled = int.from_bytes(sha256(item.sample.encode()).digest()[:8], "big") % policy["ok_sample_every"] == 0
        if age > 1 and (age >= policy["keep_days"] or (item.kind == "ok" and not sampled)):
            candidates.append(item)
    return sorted(candidates, key=lambda item: (item.kind == "ng", item.date, str(item.path)))


def review(settings, *, apply=False, vacant=None, today=None, usage=disk_usage):
    """Return only aggregate information. Write only on explicit offline apply."""
    if apply and settings.log_policy is None and settings.image_policy is None:
        raise ValueError("No native retention policy is enabled")
    if apply and (vacant is None or not vacant()):
        raise ValueError("Close all vision process owners before applying retention")
    today = today or datetime.now(SHANGHAI).date()
    limit = APPLY_ENTRIES if apply else REVIEW_ENTRIES
    logs, logs_partial = _scan(settings.record_dir, _log, limit, depth=1)
    if settings.image_dir is None:
        images, images_partial = [], False
        free = policy_free = None
    else:
        images, images_partial = _scan(settings.image_dir, _image, limit, depth=5)
        free = usage(settings.image_dir).free
        policy_free = settings.image_policy["min_free_bytes"] if settings.image_policy is not None else None
    entries = logs + images
    log_candidates = _log_plan(logs, today, settings.log_policy)
    image_candidates = _image_plan(images, today, settings.image_policy)
    candidates = log_candidates + image_candidates
    partial = logs_partial or images_partial
    summary = {"limited": partial, "logs": len(logs), "ok_images": sum(i.kind == "ok" for i in images),
               "ng_images": sum(i.kind == "ng" for i in images), "bytes": sum(i.size for i in entries),
               "candidate_logs": len(log_candidates), "candidate_images": len(image_candidates),
               "candidate_bytes": sum(i.size for i in candidates), "deleted": 0, "deleted_bytes": 0,
               "image_free_bytes": free, "image_free_below_limit": policy_free is not None and free < policy_free}
    if not apply:
        return summary
    if partial:
        raise ValueError("A complete bounded scan is required before applying retention")
    for item in candidates[:DELETE_LIMIT]:
        if not vacant():
            raise ValueError("Vision ownership changed during retention")
        for parent in reversed(item.path.parents):
            local_info(parent, directory=True)
        if _identity(local_info(item.path)) != item.identity:
            continue
        item.path.unlink()
        summary["deleted"] += 1
        summary["deleted_bytes"] += item.size
    summary["image_free_bytes"] = usage(settings.image_dir).free if settings.image_dir is not None else None
    summary["image_free_below_limit"] = policy_free is not None and summary["image_free_bytes"] < policy_free
    return summary
