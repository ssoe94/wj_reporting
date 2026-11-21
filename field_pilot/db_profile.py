"""Bounded local inventory of an idle SQLite file; never opens a writable source."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time


MEMORY_LIMIT = 160 * 1024 * 1024
SQLITE_HEAP = 24 * 1024 * 1024
COUNT_LIMIT = 10_000
SAMPLE_ROWS = 48
PAGE_LIMIT = 256
TABLE_LIMIT = 32
COLUMN_LIMIT = 48
TIME_COLUMNS = (
    "finished_at", "submitted_at", "updated_at", "created_at", "released_at",
    "confirmed_at", "cancelled_at", "started_at", "last_attempt_at", "recorded_at",
    "occurred_at", "received_at", "time", "timestamp", "print_date", "business_day",
)
SCHEMA = "wj.field-pilot.db-profile.v1"


def _memory_bound():
    if sys.platform != "win32":
        import resource

        # Preserve any more restrictive inherited limit.
        old_soft, old_hard = resource.getrlimit(resource.RLIMIT_AS)
        soft = MEMORY_LIMIT if old_soft == resource.RLIM_INFINITY else min(old_soft, MEMORY_LIMIT)
        hard = MEMORY_LIMIT if old_hard == resource.RLIM_INFINITY else min(old_hard, MEMORY_LIMIT)
        resource.setrlimit(resource.RLIMIT_AS, (min(soft, hard), hard))
        return "rlimit-as"

    import ctypes
    from ctypes import wintypes as w

    class BasicLimit(ctypes.Structure):
        _fields_ = [
            ("process_time", ctypes.c_longlong), ("job_time", ctypes.c_longlong),
            ("flags", w.DWORD), ("minimum_working_set", ctypes.c_size_t),
            ("maximum_working_set", ctypes.c_size_t), ("active_processes", w.DWORD),
            ("affinity", ctypes.c_size_t), ("priority", w.DWORD), ("schedule", w.DWORD),
        ]

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "read_operations", "write_operations", "other_operations",
            "read_bytes", "write_bytes", "other_bytes",
        )]

    class ExtendedLimit(ctypes.Structure):
        _fields_ = [
            ("basic", BasicLimit), ("counters", IoCounters),
            ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
            ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t),
        ]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
    k32.CreateJobObjectW.restype = w.HANDLE
    k32.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    k32.SetInformationJobObject.restype = w.BOOL
    k32.GetCurrentProcess.restype = w.HANDLE
    k32.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    k32.AssignProcessToJobObject.restype = w.BOOL
    k32.CloseHandle.argtypes = [w.HANDLE]
    limit = ExtendedLimit()
    limit.basic.flags = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    limit.process_memory = MEMORY_LIMIT
    job = k32.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not k32.SetInformationJobObject(job, 9, ctypes.byref(limit), ctypes.sizeof(limit)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not k32.AssignProcessToJobObject(job, k32.GetCurrentProcess()):
            raise ctypes.WinError(ctypes.get_last_error())
        # Membership and its limits remain until this worker exits.
    finally:
        k32.CloseHandle(job)
    return "windows-job-process-memory"


def _sidecars(path):
    def snapshot(p):
        try:
            stat = p.stat()
        except FileNotFoundError:
            return None
        return stat.st_size, stat.st_mtime_ns, stat.st_dev, stat.st_ino

    return {suffix: snapshot(path.with_name(path.name + suffix))
            for suffix in ("", "-wal", "-shm", "-journal")}


def _q(name):
    return '"' + name.replace('"', '""') + '"'


class Budget:
    def __init__(self, db, seconds):
        self.db = db
        self.end = time.monotonic() + seconds
        self.warnings = set()

    def rows(self, key, sql, args=()):
        now = time.monotonic()
        if now >= self.end:
            self.warnings.add("total_query_deadline")
            return None
        end = min(now + 0.30, self.end)
        ticks = 0

        def interrupted():
            nonlocal ticks
            ticks += 1
            return ticks >= 100 or time.monotonic() >= end

        self.db.set_progress_handler(interrupted, 1_000)
        try:
            # Every caller explicitly limits the result count or returns a scalar.
            return self.db.execute(sql, args).fetchall()
        except sqlite3.Error as error:
            code = getattr(error, "sqlite_errorname", "SQLITE_ERROR")
            self.warnings.add(f"{key}:{code}")
            return None
        finally:
            self.db.set_progress_handler(None, 0)

    def scalar(self, key, sql, args=()):
        rows = self.rows(key, sql, args)
        return rows[0][0] if rows else None


def _stat_estimate(read, name):
    rows = read.rows("analyze_stats", "SELECT stat FROM sqlite_stat1 WHERE tbl=? LIMIT 16", (name,))
    estimates = [int(row[0].split()[0]) for row in rows or []
                 if isinstance(row[0], str) and re.match(r"^[0-9]{1,18}(?: |$)", row[0])]
    return max(estimates, default=None)


def _count(read, table, name, have_stats):
    count = read.scalar("bounded_count", f"SELECT count(*) FROM (SELECT 1 FROM {table} LIMIT ?)", (COUNT_LIMIT + 1,))
    if count is not None and count <= COUNT_LIMIT:
        return {"kind": "exact_within_bounded_probe", "rows": count}
    estimate = _stat_estimate(read, name) if have_stats else None
    if count is None:
        return {"kind": "cached_analyze_estimate", "rows": estimate} if estimate is not None else {"kind": "unavailable"}
    result = {"kind": "lower_bound", "rows": count}
    if estimate is not None:
        result["cached_analyze_estimate"] = estimate
    return result


def _valid_time(value):
    # Only return a parsed ISO date/timestamp or plausible Unix time. Never emit
    # arbitrary source strings that may contain job IDs, barcodes or part names.
    if isinstance(value, str) and len(value) <= 40 and re.match(r"^20[0-9]{2}-[0-9]{2}-[0-9]{2}(?:[T ]|$)", value):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).isoformat()
        except ValueError:
            return None
    if type(value) is int:
        if 946684800 <= value < 4102444800:
            return datetime.fromtimestamp(value, timezone.utc).isoformat()
        if 946684800000 <= value < 4102444800000:
            return datetime.fromtimestamp(value / 1000, timezone.utc).isoformat()
    return None


def _order_columns(columns, without_rowid):
    existing = {name.casefold() for name, *_ in columns}
    if not without_rowid:
        for name in ("_rowid_", "rowid", "oid"):
            if name not in existing:
                return [name], "rowid_tail"
    pk = sorted((position, name) for name, _, position in columns if position)
    return [_q(name) for _, name in pk], "primary_key_tail" if pk else "unordered_sample"


def _rowid_span(read, table, alias):
    first = read.scalar("rowid_min", f"SELECT {alias} FROM {table} ORDER BY {alias} LIMIT 1")
    last = read.scalar("rowid_max", f"SELECT {alias} FROM {table} ORDER BY {alias} DESC LIMIT 1")
    return last - first + 1 if type(first) is int and type(last) is int and last >= first else None


def _recent(read, table, columns, tail, basis):
    available = {name.casefold(): name for name, *_ in columns}
    result = {}
    for wanted in TIME_COLUMNS:
        if wanted not in available:
            continue
        name = available[wanted]
        column = _q(name)
        # Exact maximum only for an indexed query plan. Otherwise sample the
        # bounded insertion tail and label the result as sampled.
        exact_sql = f"SELECT {column} FROM {table} WHERE {column} IS NOT NULL ORDER BY {column} DESC LIMIT 1"
        plan = read.rows("time_plan", "EXPLAIN QUERY PLAN " + exact_sql)
        indexed = bool(plan and any("INDEX" in str(row[3]).upper() or "PRIMARY KEY" in str(row[3]).upper()
                                   for row in plan) and not any("TEMP B-TREE" in str(row[3]).upper() for row in plan))
        # Inspect SQL types only on bounded results; avoid converting arbitrary
        # large text/blobs. SQLite's length() is constant-space for BLOB values.
        select = f"CASE WHEN typeof({column}) IN ('integer','text') AND length({column})<=40 THEN {column} END"
        query = (f"SELECT {select} FROM ({exact_sql})" if indexed else
                 f"SELECT {select} FROM {table}{tail} LIMIT {SAMPLE_ROWS}")
        rows = read.rows("recent_time", query)
        readable = [x for row in rows or [] if (x := _valid_time(row[0])) is not None]
        if readable:
            def order_key(value):
                parsed = datetime.fromisoformat(value)
                return parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed

            result[name] = {"value": max(readable, key=order_key),
                            "kind": "indexed_maximum_of_stored_values" if indexed else basis,
                            "sample_rows": len(rows)}
        if len(result) >= 4:
            break
    return result


def _size_profile(read, table, columns, tail):
    fields = [_q(name) for name, *_ in columns]
    if not fields:
        return {}
    expressions = [f"CASE WHEN typeof({c}) IN ('blob','text') THEN length(CAST({c} AS BLOB)) END" for c in fields]
    rows = read.rows("sample_payloads", f"SELECT {','.join(expressions)} FROM {table}{tail} LIMIT {SAMPLE_ROWS}")
    if rows is None:
        return {}
    by_column = []
    total = 0
    for i, (name, declared, _) in enumerate(columns):
        observed = [row[i] for row in rows if type(row[i]) is int]
        if observed:
            size = sum(observed)
            total += size
            by_column.append({"column": name, "declared_type": declared[:32], "values_sampled": len(observed),
                              "sum_bytes": size, "max_bytes": max(observed)})
    by_column.sort(key=lambda item: (-item["sum_bytes"], item["column"]))
    return {"sample_rows": len(rows), "sampled_text_blob_bytes": total,
            "largest_columns": by_column[:8]}


def _db_pages(read, name):
    rows = read.rows("bounded_dbstat", "SELECT pgsize FROM dbstat WHERE name=? LIMIT ?", (name, PAGE_LIMIT + 1))
    if rows is None:
        return None
    return {"kind": "exact_page_bytes_within_bounded_probe" if len(rows) <= PAGE_LIMIT else "lower_bound_page_bytes",
            "pages_read": len(rows), "bytes": sum(r[0] for r in rows), "index_pages_included": False}


def _profile_idle(path, seconds):
    before = _sidecars(path)
    main = before[""]
    if not main:
        return {"status": "source_missing"}
    result = {"database_file_bytes": main[0], "tables": [], "source": "immutable-read-only"}
    if any(before[suffix] and before[suffix][0] for suffix in ("-journal", "-wal")):
        return dict(result, status="pending_sidecar_use_idle_snapshot")

    # immutable=1 prevents SQLite from creating/updating WAL and SHM, including
    # when mode=ro alone would create auxiliary files in a writable directory.
    # It does not supply a concurrent view; reject any observed source change.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0,
                                 isolation_level=None)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("PRAGMA cache_size=-2048")
        db.execute("PRAGMA mmap_size=0")
        actual_heap = db.execute(f"PRAGMA hard_heap_limit={SQLITE_HEAP}").fetchone()
        if not actual_heap or not 0 < actual_heap[0] <= SQLITE_HEAP:
            return dict(result, status="sqlite_memory_limit_unavailable")
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 4 * 1024 * 1024)
        read = Budget(db, seconds)
        page_size = read.scalar("page_size", "PRAGMA page_size")
        page_count = read.scalar("page_count", "PRAGMA page_count")
        free_pages = read.scalar("freelist_count", "PRAGMA freelist_count")
        result.update(page_size=page_size, total_pages=page_count, free_pages=free_pages,
                      free_page_bytes=page_size * free_pages if page_size is not None and free_pages is not None else None,
                      sqlite_version=sqlite3.sqlite_version)
        rows = read.rows("table_list", "SELECT name,wr FROM pragma_table_list WHERE schema='main' AND type='table' LIMIT ?",
                         (TABLE_LIMIT + 4,))
        if rows is None:
            return dict(result, status="schema_unavailable", warnings=sorted(read.warnings))
        have_stats = bool(read.scalar("analyze_stats_presence",
                                      "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='sqlite_stat1'"))
        rows = [(n, wr) for n, wr in rows if not n.startswith("sqlite_") and 0 < len(n) <= 128]
        have_dbstat = bool(read.scalar("dbstat_available", "SELECT sqlite_compileoption_used('ENABLE_DBSTAT_VTAB')"))
        result["dbstat_available"] = have_dbstat
        if len(rows) > TABLE_LIMIT:
            read.warnings.add("table_limit")
        for name, without_rowid in rows[:TABLE_LIMIT]:
            if time.monotonic() >= read.end:
                read.warnings.add("total_query_deadline")
                break
            table = _q(name)
            # SQLite names can contain quote characters; bind them as data in the
            # schema query, and escape double quotes when they become identifiers.
            columns = read.rows("table_columns", 'SELECT name,type,pk FROM pragma_table_xinfo(?) WHERE hidden=0 LIMIT ?',
                                (name, COLUMN_LIMIT + 1))
            if not columns:
                continue
            if len(columns) > COLUMN_LIMIT:
                read.warnings.add("column_limit")
            columns = [(n, t, pk) for n, t, pk in columns[:COLUMN_LIMIT] if 0 < len(n) <= 128]
            order, basis = _order_columns(columns, without_rowid)
            tail = " ORDER BY " + ",".join(c + " DESC" for c in order) if order else ""
            item = {"table": name, "row_count": _count(read, table, name, have_stats),
                    "sample_basis": basis, "recent_timestamps": _recent(read, table, columns, tail, basis),
                    "sample_storage": _size_profile(read, table, columns, tail)}
            count = item["row_count"]
            if basis == "rowid_tail" and count["kind"] == "lower_bound":
                if (span := _rowid_span(read, table, order[0])) is not None:
                    count["rowid_span_upper_bound"] = span
            if have_dbstat:
                item["table_size"] = _db_pages(read, name)
            if not item.get("table_size"):
                sample = item["sample_storage"]
                rows_sampled = sample.get("sample_rows", 0)
                if count["kind"] == "lower_bound":
                    estimate = count.get("cached_analyze_estimate")
                    basis = "cached_analyze_estimate"
                    if estimate is None:
                        estimate = count.get("rowid_span_upper_bound")
                        basis = "assume_dense_rowid_span_may_overestimate"
                else:
                    estimate = count.get("rows")
                    basis = count["kind"]
                item["table_size"] = {"kind": "estimated_text_blob_payload_bytes_not_total_table",
                                      "row_count_basis": basis,
                                      "bytes": (sample["sampled_text_blob_bytes"] * estimate // rows_sampled
                                                if estimate is not None and rows_sampled else None)}
            result["tables"].append(item)
        result["warnings"] = sorted(read.warnings)
    if before != _sidecars(path):
        return {"status": "source_changed_use_idle_snapshot", "database_file_bytes": main[0], "tables": []}
    result["status"] = "partial" if result["warnings"] else "ok"
    return result


def _worker(db_path, seconds):
    try:
        memory_method = _memory_bound()
    except (OSError, ValueError):
        return {"status": "process_memory_limit_unavailable", "tables": []}
    try:
        path = Path(db_path).resolve(strict=True)
        if not path.is_file() or (sys.platform == "win32" and path.drive.startswith("\\\\")):
            return {"status": "source_not_local_regular_file", "tables": []}
        result = _profile_idle(path, seconds)
    except FileNotFoundError:
        result = {"status": "source_missing", "tables": []}
    except (OSError, sqlite3.Error, MemoryError, ValueError) as error:
        result = {"status": "read_failed", "code": getattr(error, "sqlite_errorname", type(error).__name__), "tables": []}
    return dict(result, process_memory_limit_bytes=MEMORY_LIMIT, process_memory_limit_method=memory_method,
                sqlite_heap_limit_bytes=SQLITE_HEAP)


def _run(db_path, seconds):
    start = time.monotonic()
    try:
        child = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).resolve()), "--worker", "--db", str(db_path),
             "--seconds", str(max(1, seconds - 2))],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=seconds, check=False,
        )
        if child.returncode != 0:
            result = {"status": "worker_failed", "tables": []}
        else:
            result = json.loads(child.stdout)
    except subprocess.TimeoutExpired:
        result = {"status": "worker_deadline", "tables": []}
    except (OSError, ValueError):
        result = {"status": "worker_unavailable", "tables": []}
    return dict(result, schema=SCHEMA, created_at=datetime.now(timezone.utc).isoformat(),
                elapsed_ms=round((time.monotonic() - start) * 1000), timeout_seconds=seconds)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--output", type=Path, help="A new report in the pilot output folder, outside the source DB folder")
    parser.add_argument("--seconds", type=int, default=25)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.worker:
        print(json.dumps(_worker(args.db, min(60, max(1, args.seconds))), ensure_ascii=True))
        return 0
    if not 5 <= args.seconds <= 60:
        parser.error("--seconds must be 5–60")
    if not args.db.is_absolute() or args.output is None or not args.output.is_absolute():
        parser.error("use absolute --db and --output paths")
    db_path = args.db.resolve()
    output = args.output.resolve()
    if output.suffix.lower() != ".json" or output.is_relative_to(db_path.parent):
        parser.error("--output must be a new JSON path outside the source DB folder")
    if output.exists() or not output.parent.is_dir():
        parser.error("--output must be new and its parent directory must exist")
    result = _run(db_path, args.seconds)
    try:
        with output.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
    except OSError:
        print("profile_report_write_failed", file=sys.stderr)
        return 2
    print(result["status"])
    return 0 if result["status"] in ("ok", "partial") else 2


if __name__ == "__main__":
    raise SystemExit(main())
