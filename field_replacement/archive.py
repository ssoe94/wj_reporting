"""Prepare and relay bounded historical WJ Field v1 evidence without touching live ledgers."""

import argparse
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5

from field_agent.config import load_connection, station_lock
from field_agent.protocol import CONTRACT, MAX_BODY, MAX_SEQUENCE, encode, event_bytes, event_time
from field_agent.transport import DeliveryError, Transport
from field_agent.uploader import Batch, validate_ack
from field_pilot.diagnostics import write_json

from .common import check_legacy_stopped, read_settings


SCHEMA = """
CREATE TABLE streams (
    name TEXT PRIMARY KEY, database_id TEXT NOT NULL, acked_seq INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE events (
    stream TEXT NOT NULL REFERENCES streams(name), seq INTEGER NOT NULL,
    occurred_at TEXT NOT NULL, payload BLOB NOT NULL, PRIMARY KEY(stream,seq)
);
"""
SNAPSHOTS = {
    "barcode": (("barcode_scan", "data/barcodes.db"),),
    "weigh_label": (("weigh_print", "production/production.sqlite3"), ("weigh_scan", "production/scans.sqlite3")),
}
PRINT_SLOTS = {
    "jobs": 0, "queue_attempts": 2, "physical_row_attempts": 3,
    "physical_rows": 4, "queue_cancellations": 5, "reconciliations": 6,
}
LOG_LIMIT = 64 * 1024**2
MAX_EVENTS = 2_000_000
MAX_EVENT_BYTES = 4 * 1024
MAX_BATCH_EVENTS = 64
FREE_RESERVE = 1024**3
RESET_LINE = re.compile(
    r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)(?:,(\d{3}))? - INFO - "
    r"(?:모든 데이터가 초기화되었습니다\.|모든 데이터 초기화 완료|所有数据已清除[。.]|所有数据已重置[。.]?)$"
)


def signature(path, *, database=False):
    if path.is_symlink() or not path.is_file():
        raise ValueError("A regular local source file is required")
    data = path.stat()
    if database:
        for suffix in ("-wal", "-journal", "-shm"):
            sidecar = path.with_name(path.name + suffix)
            if sidecar.is_symlink() or sidecar.exists() and (
                not sidecar.is_file() or suffix != "-shm" and sidecar.stat().st_size
            ):
                raise ValueError("Source SQLite is busy. Close the legacy program and keep its journal.")
    return data.st_dev, data.st_ino, data.st_size, data.st_mtime_ns


def snapshot(path, target, *, database=False):
    """Copy an idle file byte-for-byte; changing inputs abort the plan."""
    before = signature(path, database=database)
    digest = sha256()
    with path.open("rb") as source, target.open("xb") as copied:
        for chunk in iter(lambda: source.read(1024**2), b""):
            copied.write(chunk)
            digest.update(chunk)
    if signature(path, database=database) != before or target.stat().st_size != before[2]:
        raise ValueError("Source changed while copying; prepare a new idle snapshot")
    return {"bytes": before[2], "sha256": digest.hexdigest()}


def read_snapshot(path):
    conn = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    conn.execute("PRAGMA cache_size=-4096")
    conn.execute("PRAGMA mmap_size=0")
    return conn


def _hash(*parts):
    return sha256(encode(parts)).hexdigest()


def _timestamped(event):
    return (event["reason"] != "legacy_source_gap"
            and event.get("detail", {}).get("time_basis") != "legacy_status_observed"
            and event["occurred_at"] is not None)


def _archive(name, database_id, sequence, event):
    if type(sequence) is not int or not 1 <= sequence <= MAX_SEQUENCE:
        raise ValueError("Source row ID is outside the archive sequence range")
    event = {key: value for key, value in event.items()
             if key not in ("app_version", "agent_version", "config_version")}
    mode = event.get("mode", "unknown")
    if mode != "unknown":
        event["detail"] = dict(event.get("detail", {}), source_mode=mode)
    event["mode"] = "unknown"
    event["archive_source"] = name
    ref = dict(event.get("ref", {}))
    ref["source_key"] = f"archive:{database_id}:{sequence}"
    event["ref"] = ref
    body = event_bytes(event)
    if len(body) > MAX_EVENT_BYTES:
        raise ValueError("Historical event exceeds its size limit")
    return body


def _barcode_rows(conn):
    from field_agent.barcode_legacy import SOURCE_FIELDS, _scan_event

    for row in conn.execute(f"SELECT {SOURCE_FIELDS} FROM barcodes ORDER BY id"):
        event = _scan_event("archive", tuple(row))
        if row["scanner"] in ("A", "B"):
            event["device"] = row["scanner"]
        yield row["id"], event


def _weigh_rows(conn, name):
    from field_agent.weigh.legacy import _print_streams, _scan_stream, _tables

    tables = _tables(conn)
    specs = _scan_stream(conn, tables) if name == "weigh_scan" else _print_streams(conn, tables)
    groups = set()
    for spec in specs:
        for row in conn.execute(f"{spec.query} ORDER BY {spec.key}"):
            source_id = row["source_id"]
            identity = f"{spec.table}:{source_id}"
            if name == "weigh_scan":
                yield source_id, next(spec.project(conn, row, identity))
                continue
            sequence = source_id * 8 + PRINT_SLOTS[spec.table] + 1
            for event in spec.project(conn, row, identity):
                if event["type"] == "weigh.result":
                    key = event.get("ref", {}).get("cycle_id")
                    if key in groups:
                        continue
                    if len(groups) >= MAX_EVENTS:
                        raise ValueError("Too many distinct weigh cycles in one archive")
                    groups.add(key)
                    yield sequence, event
                elif spec.table == "jobs":
                    yield sequence + 1, event
                else:
                    yield sequence, event


def _reset_rows(paths):
    from field_agent.barcode_legacy import _legacy_time

    seen = set()
    for path in paths:
        with path.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                match = RESET_LINE.fullmatch(line.strip())
                if not match:
                    continue
                occurred = _legacy_time(match[1])
                if occurred is None:
                    continue
                occurred = occurred.replace(".000", "." + (match[2] or "000"), 1)
                sequence = int(event_time(occurred).timestamp()) * 1000 + int(match[2] or 0)
                if sequence not in seen:
                    seen.add(sequence)
                    yield sequence, {"app": "barcode", "type": "operator.action", "result": "info",
                                     "reason": "barcode_reset", "occurred_at": occurred,
                                     "detail": {"action": "reset", "time_basis": "legacy_log"}}


def _identity(station, name, conn):
    if name == "barcode_reset":
        generation = "reset-log"
    elif name == "barcode_scan":
        from field_agent.barcode_legacy import _database_id

        first = conn.execute("SELECT id,time,scanner,CAST(substr(barcode,1,256) AS TEXT) "
                             "FROM barcodes ORDER BY id LIMIT 1").fetchone()
        generation = _database_id(conn) or _hash(*tuple(first or ()))
    else:
        from field_agent.weigh.legacy import _database_id, _tables

        first = conn.execute("SELECT id,time,scanner,CAST(substr(barcode,1,256) AS TEXT) "
                             "FROM scan_archive ORDER BY id LIMIT 1"
                             if name == "weigh_scan" else
                             "SELECT rowid,created_at,job_id FROM jobs ORDER BY rowid LIMIT 1").fetchone()
        generation = _database_id(conn, _tables(conn)) or _hash(*tuple(first or ()))
    return uuid5(NAMESPACE_URL, f"wj-field-legacy-v1:{station}:{name}:{generation}")


def stage_source(store, station, name, conn, reset_logs=(), *, check_space=None):
    database_id = _identity(station, name, conn)
    store.execute("INSERT INTO streams(name,database_id) VALUES(?,?)", (name, str(database_id)))
    rows = (_reset_rows(reset_logs) if name == "barcode_reset" else _barcode_rows(conn)
            if name == "barcode_scan" else _weigh_rows(conn, name))
    counts = Counter()
    body_bytes = staged = 0
    start = end = None
    for sequence, event in rows:
        if not _timestamped(event):
            counts["no_original_timestamp"] += 1
            continue
        body = _archive(name, database_id, sequence, event)
        when = event["occurred_at"]
        previous = store.execute("INSERT OR IGNORE INTO events VALUES(?,?,?,?)", (name, sequence, when, body))
        if not previous.rowcount:
            cached = store.execute("SELECT payload FROM events WHERE stream=? AND seq=?", (name, sequence)).fetchone()
            if cached[0] != body:
                raise ValueError("Two historical records have the same source sequence")
            continue
        counts[event["type"]] += 1
        staged += 1
        if staged > MAX_EVENTS:
            raise ValueError("Historical stream exceeds its event limit")
        if check_space and staged % 1000 == 0:
            check_space()
        body_bytes += len(body)
        start, end = min(start or when, when), max(end or when, when)
    return {"counts": dict(counts), "event_bytes": body_bytes, "from": start, "to": end}


def prepare(station, app, legacy, archive, *, source_idle=None):
    """Publish a complete immutable collection before any connection is attempted."""
    if archive.exists() or archive.is_symlink() or archive.is_relative_to(legacy):
        raise ValueError("Choose a new archive folder outside the legacy installation")
    paths = {name: legacy / path for name, path in SNAPSHOTS[app]}
    log_paths = sorted(path for path in (legacy / "logs").glob("app.log*")
                       if re.fullmatch(r"app\.log(?:\.\d+)?", path.name)) if app == "barcode" else []
    for path in (*paths.values(), *log_paths):
        if not path.resolve().is_relative_to(legacy):
            raise ValueError("A source file points outside the legacy installation")
    fingerprints = {path: signature(path, database=True) for path in paths.values()}
    log_fingerprints = {path: signature(path) for path in log_paths}
    db_sizes = sum(value[2] for value in fingerprints.values())
    log_sizes = sum(value[2] for value in log_fingerprints.values())
    if log_sizes > LOG_LIMIT or len(log_paths) > 32:
        raise ValueError("Select a smaller verified collection of legacy logs")
    def check_space(required=0):
        if shutil.disk_usage(archive.parent).free < required + FREE_RESERVE:
            raise ValueError("Too little free space to take the archive snapshots")

    check_space(db_sizes + log_sizes)
    manifest = {"version": 1, "station_id": station, "app": app, "sources": {}}
    with TemporaryDirectory(prefix=".field-archive-", dir=archive.parent) as temporary:
        stage = Path(temporary) / "archive"
        stage.mkdir()
        copies = stage / "snapshots"
        copies.mkdir()
        with closing(sqlite3.connect(stage / "events.sqlite3")) as store, store:
            store.executescript(SCHEMA)
            for name, path in paths.items():
                copy = copies / (name + ".sqlite3")
                info = snapshot(path, copy, database=True)
                with closing(read_snapshot(copy)) as source:
                    manifest["sources"][name] = dict(
                        stage_source(store, station, name, source, check_space=check_space), snapshot=info)
            if app == "barcode":
                copied_logs = []
                log_meta = []
                for index, path in enumerate(log_paths):
                    copy = copies / f"reset-{index:02}.log"
                    log_meta.append(snapshot(path, copy))
                    copied_logs.append(copy)
                manifest["sources"]["barcode_reset"] = dict(
                    stage_source(store, station, "barcode_reset", None, copied_logs, check_space=check_space),
                    snapshots=log_meta)
        if source_idle is not None:
            source_idle()
        if (any(signature(p, database=True) != value for p, value in fingerprints.items())
                or any(signature(p) != value for p, value in log_fingerprints.items())):
            raise ValueError("Source changed across collection. Prepare a new idle snapshot.")
        write_json(stage / "manifest.json", manifest)
        stage.rename(archive)
    return manifest


def read_manifest(archive):
    path = archive / "manifest.json"
    if not path.is_file() or path.stat().st_size > 32 * 1024:
        raise ValueError("A prepared archive manifest is required")
    manifest = json.loads(path.read_bytes())
    if manifest.get("version") != 1 or manifest.get("app") not in SNAPSHOTS:
        raise ValueError("Invalid historical import manifest")
    return manifest


def status(archive):
    manifest = read_manifest(archive)
    with closing(sqlite3.connect((archive / "events.sqlite3").as_uri() + "?mode=ro", uri=True)) as store:
        progress = {}
        for name, database_id, acked_seq in store.execute("SELECT * FROM streams ORDER BY name"):
            count = store.execute("SELECT count(*) FROM events WHERE stream=? AND seq>?", (name, acked_seq)).fetchone()[0]
            total = store.execute("SELECT count(*) FROM events WHERE stream=?", (name,)).fetchone()[0]
            progress[name] = {"acked": total - count, "pending": count, "database_id": database_id}
    return dict(manifest, progress=progress)


def _batch(store, station, name, database_id, acked_seq):
    events = []
    for sequence, raw in store.execute("SELECT seq,payload FROM events WHERE stream=? AND seq>? ORDER BY seq LIMIT ?",
                                       (name, acked_seq, MAX_BATCH_EVENTS)):
        event = {"seq": sequence, **json.loads(raw)}
        events.append(event)
    if not events:
        return None
    first, last = events[0]["seq"], events[-1]["seq"]
    batch_id = str(uuid5(NAMESPACE_URL, f"wj-field-legacy-batch-v1:{database_id}:{first}:{last}"))
    body = encode({"contract": CONTRACT, "station_id": station, "database_id": database_id,
                   "batch_id": batch_id, "events": events})
    if len(body) > MAX_BODY:
        raise ValueError("Historical batch exceeded the WJ Field limit")
    return Batch(batch_id, body, sha256(body).hexdigest(), first, last, len(events))


def _post(transport, payload, pause):
    for attempt in range(4):
        try:
            return transport.post("archive-ingest", payload)
        except DeliveryError as error:
            if not error.retryable or attempt == 3 or error.retry_after > 60:
                raise
            pause(max(2 ** (attempt + 1), error.retry_after))
    raise AssertionError("Unreachable archive retry state")


def upload(archive, station, transport, *, kib_per_second=12, pause=sleep, clock=monotonic, progress=None):
    if not 1 <= kib_per_second <= 64:
        raise ValueError("Use a transfer limit between 1 and 64 KiB/s")
    with station_lock(archive):
        manifest = read_manifest(archive)
        if manifest["station_id"] != station:
            raise ValueError("Historical archive station differs from the configured station")
        with closing(sqlite3.connect(archive / "events.sqlite3")) as store:
            streams = store.execute("SELECT * FROM streams ORDER BY name").fetchall()
            if not streams:
                raise ValueError("No source streams were prepared")
            first_identity = dict(contract=CONTRACT, station_id=station, database_id=streams[0][1])
            preflight = _post(transport, encode(dict(first_identity, archive_capability=True)), pause)
            if preflight != dict(first_identity, archive_capability=1):
                raise DeliveryError("archive_capability_mismatch")
            for name, database_id, acked in streams:
                total, already = store.execute(
                    "SELECT count(*),count(CASE WHEN seq<=? THEN 1 END) FROM events WHERE stream=?",
                    (acked, name),
                ).fetchone()
                while (batch := _batch(store, station, name, database_id, acked)) is not None:
                    began = clock()
                    ack = _post(transport, batch.body, pause)
                    identity = SimpleNamespace(station_id=station, database_id=database_id)
                    validate_ack(ack, identity, batch)
                    with store:
                        store.execute("UPDATE streams SET acked_seq=? WHERE name=?", (batch.last_seq, name))
                    acked = batch.last_seq
                    already += batch.event_count
                    if progress:
                        progress({"source": name, "acked": already, "total": total,
                                  "percent": round(100 * already / total, 1), "acked_seq": acked})
                    pause(max(0.0, len(batch.body) / (kib_per_second * 1024) - (clock() - began)))
        summary = status(archive)
        write_json(archive / "result.json", summary)
        return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "status", "upload"))
    parser.add_argument("--archive-dir", type=Path, required=True)
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--kib-per-second", type=int, default=12)
    args = parser.parse_args(argv)
    if not args.archive_dir.is_absolute() or (
        args.action != "status" and (args.data_dir is None or not args.data_dir.is_absolute())
    ):
        parser.error("Use absolute local data and archive directories")
    archive = args.archive_dir.resolve()
    try:
        if args.action == "status":
            summary = status(archive)
        else:
            data = args.data_dir.resolve()
            settings = read_settings(data)
            station = settings["station_id"]
            if args.action == "prepare":
                legacy = Path(settings["legacy_root"]).resolve(strict=True)
                with station_lock(data):
                    app = settings["app"]
                    check_legacy_stopped(app)
                    summary = prepare(station, app, legacy, archive, source_idle=lambda: check_legacy_stopped(app))
            else:
                connection = load_connection(data)
                if connection.station_id != station or read_manifest(archive)["app"] != settings["app"]:
                    raise ValueError("The archive does not belong to this installation")
                summary = upload(archive, station, Transport(connection.server, connection.token),
                                 kib_per_second=args.kib_per_second,
                                 progress=lambda item: print(json.dumps(item), flush=True))
        print(json.dumps(summary, ensure_ascii=False))
    except (DeliveryError, KeyboardInterrupt, OSError, ValueError, sqlite3.Error) as error:
        print(f"ARCHIVE STOPPED: {getattr(error, 'code', type(error).__name__)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
