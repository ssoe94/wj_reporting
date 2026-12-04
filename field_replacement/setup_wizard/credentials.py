"""Write EFS-protected credentials using the existing field-agent file format."""

from contextlib import ExitStack, suppress
from dataclasses import dataclass, field
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import stat
from uuid import uuid4

from field_agent.config import CONFIG, Connection, _atomic_file, _stored_config, load_connection
from field_agent.config import station_lock
from field_agent.protocol import encode
from field_agent.transport import normalize_server_url


class CredentialUnavailable(ValueError):
    """The installed data roots cannot receive an encrypted connection."""


def local_root(path):
    root = Path(path)
    if not root.is_absolute() or str(root).startswith(("\\\\", "//")):
        raise CredentialUnavailable("invalid_data_root")
    for item in (root, *root.parents):
        attrs = getattr(item.lstat(), "st_file_attributes", 0)
        if item.is_symlink() or attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise CredentialUnavailable("invalid_data_root")
    if not root.is_dir():
        raise CredentialUnavailable("invalid_data_root")
    return root


def encrypted(path):
    if os.name != "nt":
        return False
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    attrs = kernel.GetFileAttributesW
    attrs.argtypes, attrs.restype = (wintypes.LPCWSTR,), wintypes.DWORD
    bits = attrs(str(path))
    return (bits != 0xFFFFFFFF and bool(bits & stat.FILE_ATTRIBUTE_ENCRYPTED)
            and not bits & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def encrypt_empty(path):
    if os.name != "nt":
        raise CredentialUnavailable("encryption_unavailable")
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    encrypt = advapi.EncryptFileW
    encrypt.argtypes, encrypt.restype = (wintypes.LPCWSTR,), wintypes.BOOL
    if not encrypt(str(path)) or not encrypted(path):
        raise CredentialUnavailable("encryption_unavailable")


def encrypted_handle(file):
    import msvcrt

    class BasicInfo(ctypes.Structure):
        _fields_ = [(name, ctypes.c_longlong) for name in ("create", "access", "write", "change")] + [
            ("attributes", wintypes.DWORD),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    read = kernel.GetFileInformationByHandleEx
    read.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    read.restype = wintypes.BOOL
    result = BasicInfo()
    handle = msvcrt.get_osfhandle(file.fileno())
    return (read(handle, 0, ctypes.byref(result), ctypes.sizeof(result))
            and bool(result.attributes & stat.FILE_ATTRIBUTE_ENCRYPTED)
            and not result.attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _encrypted_file(root, token):
    path = root / ("token-" + uuid4().hex + ".txt")
    with path.open("xb"):
        pass
    try:
        encrypt_empty(path)
        # Verify again on the same handle used for writing. An unencrypted
        # or substituted file never receives a credential.
        with path.open("r+b") as file:
            if not encrypted_handle(file):
                raise CredentialUnavailable("encryption_unavailable")
            file.write(token.encode("ascii"))
            file.flush()
            os.fsync(file.fileno())
        return path
    except BaseException:
        path.unlink(missing_ok=True)
        raise


@dataclass(frozen=True)
class SavedConnections:
    storage: tuple
    reusable: Connection | None = field(repr=False)
    audit: Connection | None = field(repr=False)
    conflict: bool


def _ordinary_file(path):
    attributes = path.lstat()
    if (not stat.S_ISREG(attributes.st_mode) or path.is_symlink()
            or getattr(attributes, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise CredentialUnavailable("invalid_data_root")


def _read_saved(raw, server, station_id):
    try:
        root = local_root(raw)
        _ordinary_file(root / CONFIG)
        body = _stored_config(root)
    except FileNotFoundError:
        return "missing", None
    except (OSError, ValueError):
        return "unreadable", None
    try:
        if body["station_id"] != station_id or normalize_server_url(body["server"]) != server:
            return "mismatch", None
        file = root / body["token_file"]
        _ordinary_file(file)
        storage = "encrypted" if encrypted(file) else "legacy"
        return storage, load_connection(root)
    except (OSError, ValueError):
        return "unreadable", None


def inspect_saved(profile):
    """Read the same inputs as shipped station binaries; expose no paths or tokens."""
    primary = profile["credential_roots"]
    station, server = profile["station_id"], profile["server"]
    storage, matches = [], []
    for raw in primary:
        state, connection = _read_saved(raw, server, station)
        storage.append({"role": "primary", "station_id": station, "state": state})
        if connection is not None:
            matches.append(connection)
    conflict = (
        any(item["state"] == "mismatch" for item in storage)
        or (bool(matches) and any(match != matches[0] for match in matches[1:]))
    )
    if conflict:
        for item in storage:
            if item["state"] in {"encrypted", "legacy"}:
                item["state"] = "mismatch"
    audit = matches[0] if matches and not conflict else None
    reusable = audit if len(matches) == len(primary) else None
    for entry in profile.get("companion_connections", []):
        state, _connection = _read_saved(entry["root"], server, entry["station_id"])
        storage.append({"role": "companion", "station_id": entry["station_id"], "state": state})
    return SavedConnections(tuple(storage), reusable, audit, conflict)


def encryption_capability(paths):
    """Early notice for Home/unsupported volumes. A write still verifies EFS."""
    if os.name != "nt":
        return "unknown"
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as node:
            edition = winreg.QueryValueEx(node, "EditionID")[0]
        if isinstance(edition, str) and (edition.casefold().startswith(("core", "home", "starter"))):
            return "unsupported"
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        volume = kernel.GetVolumeInformationW
        volume.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                           ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR,
                           wintypes.DWORD)
        volume.restype = wintypes.BOOL
        for raw in paths:
            root = local_root(raw)
            flags = wintypes.DWORD()
            if not volume(root.anchor, None, 0, None, None, ctypes.byref(flags), None, 0):
                return "unknown"
            if not flags.value & 0x20000:  # FILE_SUPPORTS_ENCRYPTION
                return "unsupported"
        return "available"
    except (OSError, ValueError):
        return "unknown"


def assert_idle(paths):
    with ExitStack() as locks:
        for raw in paths:
            locks.enter_context(station_lock(local_root(raw), existing_only=True))


def store_connection(paths, connection):
    """Replace metadata only after every destination has an encrypted file."""
    roots = tuple(sorted({local_root(path) for path in paths}))
    if not roots:
        raise CredentialUnavailable("credential_roots_missing")
    with ExitStack() as locks:
        for root in roots:
            locks.enter_context(station_lock(root))
        previous = {}
        for root in roots:
            try:
                body = _stored_config(root)
            except FileNotFoundError:
                if (root / "ledger.sqlite3").exists():
                    # Preserve the field agent's old-ledger association guard.
                    raise CredentialUnavailable("connection_identity_unknown") from None
                body = None
            if body and (body["server"], body["station_id"]) != (connection.server, connection.station_id):
                raise CredentialUnavailable("connection_identity_mismatch")
            previous[root] = body
        new = {}
        published = set()
        try:
            for root in roots:
                new[root] = _encrypted_file(root, connection.token)
            for root, path in new.items():
                _atomic_file(root / CONFIG, encode({
                    "server": connection.server, "station_id": connection.station_id, "token_file": path.name,
                }))
                published.add(root)
                if load_connection(root) != connection:
                    raise CredentialUnavailable("connection_readback_failed")
        except BaseException:
            # Roll back distinguishable metadata. If recovery itself fails,
            # leave the encrypted referenced file intact for an admin repair.
            for root in tuple(published):
                with suppress(OSError):
                    old = previous[root]
                    if old is None:
                        (root / CONFIG).unlink()
                    else:
                        _atomic_file(root / CONFIG, encode(old))
                    published.remove(root)
            for root in new.keys() - published:
                with suppress(OSError):
                    new[root].unlink(missing_ok=True)
            raise
        for root, body in previous.items():
            if body:
                (root / body["token_file"]).unlink(missing_ok=True)
