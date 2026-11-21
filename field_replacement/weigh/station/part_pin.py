"""The original PART dialog can verify a locally configured installation PIN."""

from getpass import getpass
from hashlib import pbkdf2_hmac
from hmac import compare_digest
from secrets import token_bytes

from field_agent.weigh.serial_authority import local_admin_actor
from field_pilot.diagnostics import bounded_json, write_json


def _hash(pin, salt):
    return pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, 600_000)


def can_manage_parts(data, pin):
    if not isinstance(pin, str) or not 1 <= len(pin) <= 128:
        return False
    try:
        path = data.resolve().parent / "part-admin.json"
        if path.is_symlink():
            return False
        enrolled = bounded_json(path, 1024)
        salt, digest = bytes.fromhex(enrolled["salt"]), bytes.fromhex(enrolled["digest"])
        return len(salt) == 32 and len(digest) == 32 and compare_digest(_hash(pin, salt), digest)
    except (OSError, ValueError, TypeError, KeyError):
        return False


def configure_pin(data):
    local_admin_actor(data)
    first = getpass("PART 관리자 암호 / 料号管理密码: ")
    if not 6 <= len(first) <= 128 or not compare_digest(first.encode(), getpass("다시 입력 / 再次输入: ").encode()):
        raise ValueError("PART PIN must match and contain 6 to 128 characters")
    salt = token_bytes(32)
    write_json(data.resolve().parent / "part-admin.json", {"salt": salt.hex(), "digest": _hash(first, salt).hex()})
    return {"part_pin_configured": True}
