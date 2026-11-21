"""Local device-free checks and preparation for a planned cutover."""

import argparse
from contextlib import closing
import hashlib
from pathlib import Path
import shutil
import sqlite3
import sys

from field_agent.config import station_lock
from field_pilot.diagnostics import write_json

from .common import check_legacy_stopped, owner_import, read_settings


def _stat(path):
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _safe_regular(path):
    if path.is_symlink() or not path.is_file() or path.resolve() != path:
        raise ValueError("Expected a regular local cutover input")


def _quiescent(path):
    _safe_regular(path)
    for suffix in ("-wal", "-journal"):
        auxiliary = path.with_name(path.name + suffix)
        if auxiliary.is_symlink() or (auxiliary.exists() and auxiliary.stat().st_size > 0):
            raise ValueError("Legacy database still has pending SQLite sidecar data")
    return _stat(path)


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def backup_barcode(data, destination, *, process_check=check_legacy_stopped):
    data, destination = Path(data).resolve(), Path(destination)
    settings = read_settings(data, "barcode")
    legacy = Path(settings["legacy_root"]).resolve()
    if (not destination.is_absolute() or destination.exists() or not destination.parent.is_dir()
            or destination.resolve().is_relative_to(legacy)
            or destination.resolve().is_relative_to(data.parent)):
        raise ValueError("Use a new backup folder outside both installations")
    database = legacy / "data" / "barcodes.db"
    config = legacy / "config.json"
    with station_lock(data):
        process_check("barcode")
        db_stat = _quiescent(database)
        _safe_regular(config)
        config_stat = _stat(config)
        destination.mkdir()
        manifest = {}
        for source in (database, config):
            target = destination / source.name
            shutil.copyfile(source, target)
            copied = _digest(target)
            if _digest(source) != copied:
                raise ValueError("Legacy backup did not verify")
            manifest[source.name] = copied
        frozen = destination / database.name
        with closing(sqlite3.connect(frozen.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
            if conn.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise ValueError("Barcode database backup did not pass quick_check")
            names = {name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "barcodes" not in names:
                raise ValueError("Barcode database schema was not recognized")
        process_check("barcode")
        if _quiescent(database) != db_stat or _stat(config) != config_stat:
            raise ValueError("Legacy barcode inputs changed during backup")
        write_json(destination / "sha256.json", manifest)


def selftest(app):
    import serial
    import ssl
    import tkinter

    if sys.version_info[:2] != (3, 12) or not hasattr(serial, "Serial"):
        raise RuntimeError("Approved Python or serial package missing")
    if not tkinter.Tcl().eval("info patchlevel") or not ssl.create_default_context():
        raise RuntimeError("Tcl or TLS missing")
    with closing(sqlite3.connect(":memory:")) as conn:
        if conn.execute("SELECT 1").fetchone() != (1,):
            raise RuntimeError("SQLite missing")
    if app == "weigh_label":
        import barcode
        import hid

        if not hasattr(hid, "enumerate") or not hasattr(barcode, "get"):
            raise RuntimeError("HID or barcode runtime missing")
    else:
        from fpdf import FPDF

        if not FPDF:
            raise RuntimeError("PDF runtime missing")
    print("REPLACEMENT SELFTEST OK")


def main(argv=None):
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    owner = subparsers.add_parser("owner-import")
    owner.add_argument("--data-dir", type=Path, required=True)
    owner.add_argument("--connection", type=Path, required=True)
    activate = subparsers.add_parser("backup-barcode")
    activate.add_argument("--data-dir", type=Path, required=True)
    activate.add_argument("--backup-dir", type=Path, required=True)
    check = subparsers.add_parser("selftest")
    check.add_argument("--app", required=True, choices=("barcode", "weigh_label"))
    args = parser.parse_args(argv)
    try:
        if args.command == "owner-import":
            owner_import(args.data_dir, args.connection)
            print("OWNER CONNECTION SAVED")
        elif args.command == "backup-barcode":
            backup_barcode(args.data_dir, args.backup_dir)
            print("BARCODE BACKUP VERIFIED")
        else:
            selftest(args.app)
    except Exception as exc:
        print("교대 점검 실패 / 交接检查失败 / Cutover check failed: " + type(exc).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
