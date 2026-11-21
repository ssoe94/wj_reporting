"""Inspect idle legacy sources and fence serial transfer to/from the replacement."""

from contextlib import contextmanager, closing
from datetime import date
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
from time import monotonic
from uuid import uuid4

from field_agent.config import station_lock
from field_agent.ledger import Ledger
from field_agent.protocol import timestamp
from field_agent.weigh import issuer_policy
from field_agent.weigh.serial_authority import local_admin_actor
from field_agent.weigh.serials import get_date_code, make_barcode
from field_agent.weigh.settings import MAX_SERIAL, PART, hash_json
from field_pilot.diagnostics import bounded_json, write_json

from ..common import check_legacy_stopped, read_settings


CUTOVER = "weigh-cutover.json"
FENCE = "weigh-serial-guard.sqlite3"
CARRY_PLAN = "weigh-carry-plan.json"
CARRY_RECEIPT = "weigh-carry-receipt.json"
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS compact_cutover (
       id INTEGER PRIMARY KEY CHECK(id=1), digest TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS compact_legacy_floors (
       print_date TEXT NOT NULL, date_code TEXT NOT NULL, part_no TEXT NOT NULL, floor INTEGER NOT NULL,
       PRIMARY KEY(print_date,part_no))""",
    """CREATE INDEX IF NOT EXISTS compact_print_code ON compact_legacy_floors(part_no,date_code,floor)""",
    """CREATE TABLE IF NOT EXISTS compact_rollback (
       id INTEGER PRIMARY KEY CHECK(id=1), cutover_digest TEXT NOT NULL, completed_at TEXT NOT NULL)""",
)


def _signature(path):
    try:
        value = path.stat()
    except FileNotFoundError:
        return None
    if not path.is_file() or path.is_symlink():
        raise ValueError("Use a regular local SQLite file")
    return [value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns]


def signatures(path):
    identity = [_signature(Path(str(path) + suffix)) for suffix in ("", "-wal", "-shm", "-journal")]
    if identity[0] is None:
        raise ValueError("Legacy database is missing")
    # The old process must close cleanly so immutable mode cannot skip novel WAL rows.
    if any(identity[index] and identity[index][2] for index in (1, 3)):
        raise ValueError("Legacy journal contains data; cleanly close the source application")
    return identity


@contextmanager
def idle_source(path, *, seconds=3.0):
    path = Path(path)
    before = signatures(path)
    end = monotonic() + seconds
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        conn.set_progress_handler(lambda: int(monotonic() > end), 3000)
        yield conn
    if signatures(path) != before:
        raise ValueError("Legacy source changed during read")


def _validated_floor(part, day, serial):
    if not isinstance(part, str) or not PART.fullmatch(part):
        raise ValueError("Invalid PART in legacy serial evidence")
    parsed = date.fromisoformat(day)
    if parsed.isoformat() != day or type(serial) is not int or not 0 <= serial <= MAX_SERIAL:
        raise ValueError("Invalid date or ceiling in legacy serial evidence")
    return day, part, serial


def source_floors(conn):
    """Maximum across all job states and legacy counters, including cancellations."""
    rows = conn.execute("""SELECT print_date,part_no, MAX(last_serial) AS last,
                                  MIN(last_serial) AS first, COUNT(*) AS records, COUNT(last_serial) AS valid
        FROM (SELECT print_date,part_no,last_serial FROM serials
              UNION ALL SELECT print_date,part_no,last_serial FROM jobs)
        GROUP BY print_date, part_no""").fetchmany(65537)
    if not rows or len(rows) > 65536:
        raise ValueError("Legacy serial evidence is empty or outside the supported bound")
    output = {}
    for row in rows:
        if row["records"] != row["valid"]:
            raise ValueError("Legacy serial evidence has NULL records")
        _validated_floor(row["part_no"], row["print_date"], row["first"])
        day, part, serial = _validated_floor(row["part_no"], row["print_date"], row["last"])
        output[day, part] = serial
    return output


def assert_legacy_idle(conn):
    # Both the old queue and out-of-queue prepared deliveries need a decision.
    pending = conn.execute("""SELECT 1 FROM jobs j
       LEFT JOIN print_queue q USING(job_id) LEFT JOIN reconciliations r USING(job_id)
       LEFT JOIN automatic_releases a USING(job_id) LEFT JOIN transport_rejections t USING(job_id)
       WHERE (q.state IN ('waiting','dispatching'))
          OR (r.job_id IS NULL AND a.job_id IS NULL AND t.job_id IS NULL AND (
                q.state='uncertain' OR (q.job_id IS NULL AND j.status IN ('prepared','uncertain'))))
       LIMIT 1""").fetchone()
    pending = pending or conn.execute("SELECT 1 FROM queue_delivery_gate LIMIT 1").fetchone()
    pending = pending or conn.execute(
        "SELECT 1 FROM physical_row_attempts WHERE outcome='dispatching' LIMIT 1"
    ).fetchone()
    if pending:
        raise ValueError("Resolve old label, print or peel work before cutover")


def _check_namespace(conn, settings, policy):
    namespace = issuer_policy.namespace(settings)
    for grant in policy["grants"]:
        if grant["namespace"] != namespace:
            continue
        part = grant["part_no"]
        job = conn.execute("""SELECT print_date, first_serial, last_serial, barcodes_json FROM jobs
            WHERE part_no=? ORDER BY print_date DESC,last_serial DESC LIMIT 1""", (part,)).fetchone()
        if job is None:
            # Issuer approval can introduce an entirely new PART, but still
            # requires a readable and identified old issuing database.
            continue
        day = date.fromisoformat(job["print_date"])
        raw = json.loads(job["barcodes_json"])
        if (not isinstance(raw, list) or not 1 <= len(raw) <= 5
                or job["last_serial"] - job["first_serial"] + 1 != len(raw)
                or raw != [make_barcode(part, number, settings.code, day)
                           for number in range(job["first_serial"], job["last_serial"] + 1)]):
            raise ValueError("An owner grant does not match the original barcode namespace")


def _paths(legacy_root, print_db, scan_db):
    root = Path(legacy_root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Legacy station folder is missing")
    expected = [root / "production" / filename for filename in ("production.sqlite3", "scans.sqlite3")]
    resolved = []
    for supplied, path in zip((print_db, scan_db), expected):
        if supplied is not None and not Path(supplied).is_absolute():
            raise ValueError("Supply absolute paths to legacy sources")
        actual = Path(supplied or path).resolve(strict=True)
        if actual != path or signatures(actual)[0][2] < 100:
            raise ValueError("Use the expected existing databases of the installed legacy application")
        resolved.append(actual)
    return tuple(resolved)


def _assert_grants(policy, settings, station_id):
    if policy["station_id"] != station_id:
        raise ValueError("Issuer policy is for a different station")
    namespace = issuer_policy.namespace(settings)
    eligible = {entry["part_no"] for entry in policy["grants"] if entry["namespace"] == namespace}
    if settings.products.keys() - eligible:
        raise ValueError("An active configured PART is missing its station issuer grant")


def _outstanding(conn):
    return (
        conn.execute("""SELECT 1 FROM weigh_jobs j LEFT JOIN weigh_reconciliations r USING(row_id)
            WHERE j.state IN ('waiting','dispatching') OR (j.state='uncertain' AND r.row_id IS NULL)
            LIMIT 1""").fetchone()
        or conn.execute("SELECT 1 FROM weigh_peel LIMIT 1").fetchone()
    )


def _print_or_read_followup(conn):
    return (
        conn.execute("""SELECT 1 FROM weigh_jobs WHERE mode='production' AND state IN ('submitted','reconciled')
            LIMIT 1""").fetchone() or
        conn.execute("SELECT 1 FROM weigh_confirmations WHERE mode='production' LIMIT 1").fetchone()
    )


def import_floor(data, legacy_root, print_db, scan_db, policy_path):
    """The only live trial source is the installed legacy producer, stopped at cutover."""
    from .render import load
    from .store import CompactWeighStore

    data = Path(data).resolve()
    if not Path(legacy_root).is_absolute():
        raise ValueError("Use the absolute legacy installation directory")
    station = read_settings(data, "weigh_label")
    if Path(legacy_root).resolve() != Path(station["legacy_root"]).resolve():
        raise ValueError("Legacy source does not match the installation")
    check_legacy_stopped("weigh_label")
    local_admin_actor(data)
    if (data.parent / "activation.json").exists():
        raise ValueError("Deactivate the replacement before refreshing cutover evidence")
    old_print, old_scan = _paths(legacy_root, print_db, scan_db)
    settings = load(data)
    policy = issuer_policy.prepare_policy(policy_path)
    _assert_grants(policy, settings, station["station_id"])

    with station_lock(data):
        print_id, scan_id = signatures(old_print), signatures(old_scan)
        with idle_source(old_print, seconds=12.0) as conn:
            assert_legacy_idle(conn)
            floors = source_floors(conn)
            _check_namespace(conn, settings, policy)
        with idle_source(old_scan) as conn:
            for table in ("label_confirmations", "external_confirmations"):
                conn.execute(f"SELECT scan_id,barcode FROM {table} LIMIT 1").fetchone()
        if signatures(old_print) != print_id or signatures(old_scan) != scan_id:
            raise ValueError("Legacy evidence changed before floor commit")
        check_legacy_stopped("weigh_label")
        settings.record_recipes()
        record = {
            "schema": "wj.weigh.cutover.v1",
            "station_id": station["station_id"], "legacy_root": str(Path(legacy_root).resolve()),
            "print_source": print_id, "scan_source": scan_id,
            "config_digest": settings.config_digest, "source_pairs": len(floors),
            "policy_revision": policy["revision"], "policy_digest": hash_json(policy),
        }
        digest = hash_json(record)
        with closing(Ledger(data / "field-events.sqlite3", station["station_id"])) as ledger:
            previous = issuer_policy.checkpoint(data, ledger.station_id)
            expected = (policy["revision"], record["policy_digest"])
            if previous is not None and (expected[0] < previous[0] or expected[0] == previous[0] and expected != previous):
                raise ValueError("Station issuer policy checkpoint refuses this revision")
            with ledger.transaction() as conn:
                for statement in CompactWeighStore.schema:
                    conn.execute(statement)
                last = conn.execute("SELECT digest FROM compact_cutover WHERE id=1").fetchone()
                restored = conn.execute("SELECT 1 FROM compact_rollback LIMIT 1").fetchone()
                if restored:
                    raise ValueError("This ledger was returned to legacy; a new handoff starts a new installation")
                if last and last["digest"] != digest and _outstanding(conn):
                    raise ValueError("Resolve the replacement queue before changing activation evidence")
                initialized = conn.execute("SELECT 1 FROM weigh_serials LIMIT 1").fetchone() is not None
            setup_guard(ledger, allow_create=not initialized)
            issuer_policy.apply(ledger, policy, weigh_schema=CompactWeighStore.schema)
            with ledger.transaction() as conn:
                conn.executemany("""INSERT INTO compact_legacy_floors VALUES(?,?,?,?)
                    ON CONFLICT(print_date,part_no) DO UPDATE SET floor=MAX(floor,excluded.floor)""",
                    [(day, get_date_code(date.fromisoformat(day)), part, floor)
                     for (day, part), floor in floors.items()])
                conn.execute("INSERT OR REPLACE INTO compact_cutover VALUES(1,?)", (digest,))
            issuer_policy.save_checkpoint(data, ledger.station_id, expected)
        write_json(data / CUTOVER, record)
    return {"cutover_ready": True, "source_pairs": record["source_pairs"], "policy_revision": policy["revision"]}


def validated_sources(data, station, settings, ledger, *, carry_recovery=False):
    if not carry_recovery and (Path(data) / CARRY_PLAN).exists():
        raise ValueError("Complete or review the existing rollback intent before activation")
    record = bounded_json(Path(data) / CUTOVER)
    if (record.get("schema") != "wj.weigh.cutover.v1" or record.get("station_id") != station["station_id"]
            or record.get("config_digest") != settings.config_digest
            or Path(record.get("legacy_root", "")).resolve() != Path(station["legacy_root"]).resolve()):
        raise ValueError("Refresh cutover evidence for this station and source configuration")
    print_db, scan_db = _paths(station["legacy_root"], None, None)
    if ((not carry_recovery and signatures(print_db) != record["print_source"])
            or signatures(scan_db) != record["scan_source"]):
        raise ValueError("Legacy DB changed after cutover review")
    with ledger.read() as conn:
        bound = conn.execute("SELECT digest FROM compact_cutover WHERE id=1").fetchone()
        if (not bound or bound["digest"] != hash_json(record)
                or (not carry_recovery and conn.execute("SELECT 1 FROM compact_rollback LIMIT 1").fetchone())):
            raise ValueError("Local cutover evidence does not match the station ledger")
        current = issuer_policy.current(conn)
        if (not current or current["sha256"] != record["policy_digest"]
                or current["revision"] != record["policy_revision"]):
            raise ValueError("Issuer policy no longer matches the activation evidence")
        _assert_grants(json.loads(current["policy"]), settings, station["station_id"])
    issuer_policy.check_runtime_checkpoint(ledger)
    return record, print_db, scan_db


@contextmanager
def _serial_guard(ledger, *, create=False):
    path = ledger.path.parent / FENCE
    if path.is_symlink():
        raise ValueError("Invalid serial guard path")
    uri = path.as_uri() + ("?mode=rwc" if create else "?mode=rw")
    with closing(sqlite3.connect(uri, uri=True, isolation_level=None, timeout=1)) as db:
        db.execute("PRAGMA synchronous=FULL")
        if create:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE identity (station_id TEXT NOT NULL, database_id TEXT NOT NULL)")
            db.execute("INSERT INTO identity VALUES(?,?)", (ledger.station_id, ledger.database_id))
            db.execute("""CREATE TABLE ceiling (
                print_date TEXT NOT NULL, date_code TEXT NOT NULL, part_no TEXT NOT NULL, floor INTEGER NOT NULL,
                PRIMARY KEY(print_date,part_no))""")
            db.execute("CREATE INDEX ceiling_code ON ceiling(part_no,date_code,floor)")
            db.commit()
        if db.execute("SELECT * FROM identity").fetchall() != [(ledger.station_id, ledger.database_id)]:
            raise ValueError("Replacement station identity changed; verify the serial history")
        yield db


def setup_guard(ledger, *, allow_create):
    path = ledger.path.parent / FENCE
    if not path.exists() and not allow_create:
        raise ValueError("Existing issuance requires the original serial guard")
    with _serial_guard(ledger, create=not path.exists()):
        pass


def guard_ceiling(ledger, part, date_code):
    with _serial_guard(ledger) as db:
        value = db.execute("SELECT MAX(floor) FROM ceiling WHERE part_no=? AND date_code=?",
                           (part, date_code)).fetchone()[0]
    if value is None:
        return 0
    if type(value) is not int or not 0 <= value <= MAX_SERIAL:
        raise ValueError("Invalid local serial guard ceiling")
    return value


def reserve_guard(ledger, day, part, last, first):
    """Commit a ceiling before business commit; a crash only burns numbers."""
    code = get_date_code(date.fromisoformat(day))
    with _serial_guard(ledger) as db:
        db.execute("BEGIN IMMEDIATE")
        ceiling = db.execute("SELECT MAX(floor) FROM ceiling WHERE part_no=? AND date_code=?",
                             (part, code)).fetchone()[0]
        if ceiling is not None and (type(ceiling) is not int or ceiling >= first):
            raise ValueError("Local serial guard refuses reuse")
        db.execute("""INSERT INTO ceiling VALUES(?,?,?,?)
            ON CONFLICT(print_date,part_no) DO UPDATE SET floor=MAX(floor,excluded.floor)""",
                   (day, code, part, last))
        db.commit()


def _backup(path, backup_dir):
    directory = Path(backup_dir).resolve(strict=True)
    if not directory.is_dir() or directory.is_relative_to(path.parent):
        raise ValueError("Choose an existing backup directory outside the legacy production directory")
    if shutil.disk_usage(directory).free < path.stat().st_size + 128 * 1024 * 1024:
        raise ValueError("Insufficient space for a legacy database backup")
    backup = directory / ("production-before-carry-" + uuid4().hex + ".sqlite3")
    expected = sha256()
    before = signatures(path)
    with path.open("rb") as source, backup.open("xb") as target:
        while block := source.read(1024 * 1024):
            expected.update(block)
            target.write(block)
        target.flush()
        os.fsync(target.fileno())
    with backup.open("rb") as target:
        copied = file_digest(target, "sha256").hexdigest()
    if copied != expected.hexdigest() or signatures(path) != before:
        raise ValueError("Backup hash or source verification failed; legacy was not updated")
    with idle_source(backup, seconds=12.0) as check:
        source_floors(check)
    return backup, copied


def _floor_digest(floors):
    return hash_json([(day, part, value) for (day, part), value in sorted(floors.items())])


def _jobs_digest(conn):
    digest = sha256()
    for row in conn.execute("""SELECT job_id, print_date, part_no, first_serial, last_serial,
                                    status, quantity FROM jobs ORDER BY job_id"""):
        digest.update(json.dumps(tuple(row), ensure_ascii=True, separators=(",", ":")).encode("ascii") + b"\n")
    return digest.hexdigest()


def _apply_legacy_ceiling(path, updates):
    if not updates:
        return
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=1)) as source:
        with source:
            source.execute("BEGIN IMMEDIATE")
            source.executemany("""INSERT INTO serials(print_date,part_no,last_serial) VALUES(?,?,?)
                ON CONFLICT(print_date,part_no) DO UPDATE SET last_serial=MAX(last_serial,excluded.last_serial)""", updates)
            for day, part, value in updates:
                observed = source.execute("SELECT last_serial FROM serials WHERE print_date=? AND part_no=?",
                                          (day, part)).fetchone()[0]
                if observed < value:
                    raise ValueError("Legacy serial carry-forward verification failed")


def carry_forward(data, print_path, backup_dir, *, apply=False, verify=False):
    """Copy only monotonic ceilings after verifying a full old DB backup."""
    from .render import load

    data = Path(data).resolve()
    station = read_settings(data, "weigh_label")
    local_admin_actor(data)
    check_legacy_stopped("weigh_label")
    if (data.parent / "activation.json").exists():
        raise ValueError("Deactivate and stop the replacement before carrying ceilings")
    chosen, _ = _paths(station["legacy_root"], print_path, None)
    with station_lock(data), closing(Ledger(data / "field-events.sqlite3", station["station_id"])) as ledger:
        settings = load(data)
        plan_path = data / CARRY_PLAN
        plan = bounded_json(plan_path, 8 * 1024 * 1024) if plan_path.exists() else None
        receipt_path = data / CARRY_RECEIPT
        if verify and not receipt_path.is_file():
            raise ValueError("Carry-forward verification requires a completion receipt")
        record, print_db, _ = validated_sources(data, station, settings, ledger, carry_recovery=plan is not None)
        if print_db != chosen:
            raise ValueError("Carry-forward source differs from approved legacy database")
        with ledger.read() as conn:
            if _outstanding(conn):
                raise ValueError("Resolve replacement pending, uncertain and peel work before rollback")
            needs_review = bool(_print_or_read_followup(conn))
            floors = {(day, part): _validated_floor(part, day, value)[2] for day, part, value in
                      conn.execute("SELECT print_date,part_no,last_serial FROM weigh_serials")}
        with _serial_guard(ledger) as guard:
            for day, part, number in guard.execute("SELECT print_date,part_no,floor FROM ceiling"):
                _validated_floor(part, day, number)
                floors[day, part] = max(floors.get((day, part), 0), number)
        with idle_source(print_db, seconds=12.0) as source:
            assert_legacy_idle(source)
            old = source_floors(source)
            jobs_sha = _jobs_digest(source)
        if needs_review and (apply or verify):
            raise ValueError("Rollback after submitted production or confirmed re-reads requires a reconciled legacy handoff")
        result = {"serial_keys_to_raise": sum(value > old.get(key, 0) for key, value in floors.items()),
                  "reread_reconciliation_required": needs_review, "carry_pending": plan is not None}
        if not apply and not verify:
            return dict(result, original_unchanged=True)
        cutover_digest = hash_json(record)
        if plan is None:
            backup, digest = _backup(print_db, backup_dir)
            check_legacy_stopped("weigh_label")
            if signatures(print_db) != record["print_source"]:
                raise ValueError("Legacy source changed during verified backup")
            updates = [(day, part, value) for (day, part), value in floors.items() if value > old.get((day, part), 0)]
            advanced = old | {(day, part): value for day, part, value in updates}
            plan = {
                "database_id": ledger.database_id, "cutover_digest": cutover_digest,
                "backup_file": str(backup), "backup_sha256": digest, "jobs_sha256": jobs_sha,
                "guard_sha256": _floor_digest(floors), "before_sha256": _floor_digest(old),
                "after_sha256": _floor_digest(advanced), "updates": updates,
            }
            write_json(plan_path, plan)
        else:
            if (plan["database_id"] != ledger.database_id or plan["cutover_digest"] != cutover_digest
                    or plan["jobs_sha256"] != jobs_sha or plan["guard_sha256"] != _floor_digest(floors)
                    or signatures(print_db)[0][:2] != record["print_source"][0][:2]
                    or Path(plan["backup_file"]).parent != Path(backup_dir).resolve()):
                raise ValueError("Carry-forward recovery evidence differs from the prepared plan")
            backup = Path(plan["backup_file"])
            with backup.open("rb") as source:
                if file_digest(source, "sha256").hexdigest() != plan["backup_sha256"]:
                    raise ValueError("Carry-forward backup no longer matches its attested hash")
        if verify:
            receipt = bounded_json(receipt_path)
            with ledger.read() as conn:
                completed = conn.execute("SELECT cutover_digest FROM compact_rollback WHERE id=1").fetchone()
            if (receipt["plan_sha256"] != hash_json(plan) or receipt["print_source"] != signatures(print_db)
                    or _floor_digest(old) != plan["after_sha256"] or not completed
                    or completed["cutover_digest"] != cutover_digest):
                raise ValueError("Original carry-forward receipt or serial ceiling changed")
            return dict(result, legacy_may_resume=True, backup=Path(plan["backup_file"]).name,
                        backup_sha256=plan["backup_sha256"], verified=True)
        previous = _floor_digest(old)
        if previous != plan["after_sha256"]:
            if previous != plan["before_sha256"] or signatures(print_db) != record["print_source"]:
                raise ValueError("Legacy serials changed outside the planned carry-forward")
            check_legacy_stopped("weigh_label")
            _apply_legacy_ceiling(print_db, plan["updates"])
        with idle_source(print_db, seconds=12.0) as snapshot:
            saved = source_floors(snapshot)
            if _floor_digest(saved) != plan["after_sha256"] or _jobs_digest(snapshot) != plan["jobs_sha256"]:
                raise ValueError("Legacy ceiling failed verification after commit")
        with ledger.transaction() as conn:
            conn.execute("INSERT OR IGNORE INTO compact_rollback VALUES(1,?,?)", (cutover_digest, timestamp()))
        write_json(receipt_path, {"plan_sha256": hash_json(plan), "print_source": signatures(print_db)})
        return dict(result, original_unchanged=not plan["updates"], legacy_may_resume=True,
                    backup=Path(plan["backup_file"]).name, backup_sha256=plan["backup_sha256"])
