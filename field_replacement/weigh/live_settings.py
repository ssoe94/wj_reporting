"""Immediate local configuration edits with a durable audit and exact label recipes."""

from copy import deepcopy
import json
import sqlite3

from field_agent.protocol import encode
from field_agent.weigh import issuer_policy
from field_agent.weigh.settings import hash_json

from .render import ApprovedSettings


SCHEMA = (
    """CREATE TABLE IF NOT EXISTS compact_settings_recipes (
       digest TEXT PRIMARY KEY, content TEXT NOT NULL)""",
    """CREATE TRIGGER IF NOT EXISTS compact_settings_recipes_no_update
       BEFORE UPDATE ON compact_settings_recipes BEGIN SELECT RAISE(ABORT,'Settings recipe is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS compact_settings_recipes_no_delete
       BEFORE DELETE ON compact_settings_recipes BEGIN SELECT RAISE(ABORT,'Settings recipe is immutable'); END""",
    """CREATE TABLE IF NOT EXISTS compact_settings_snapshots (
       digest TEXT PRIMARY KEY, content TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS compact_settings_revisions (
       id INTEGER PRIMARY KEY, base_digest TEXT NOT NULL, applied_at TEXT NOT NULL,
       reason TEXT NOT NULL, before_digest TEXT NOT NULL REFERENCES compact_settings_snapshots(digest),
       after_digest TEXT NOT NULL REFERENCES compact_settings_snapshots(digest),
       event_seq INTEGER NOT NULL UNIQUE REFERENCES events(seq))""",
    """CREATE INDEX IF NOT EXISTS compact_settings_base_history ON compact_settings_revisions(base_digest,id)""",
    """CREATE TRIGGER IF NOT EXISTS compact_settings_snapshots_no_update
       BEFORE UPDATE ON compact_settings_snapshots BEGIN SELECT RAISE(ABORT,'Settings snapshot is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS compact_settings_snapshots_no_delete
       BEFORE DELETE ON compact_settings_snapshots BEGIN SELECT RAISE(ABORT,'Settings snapshot is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS compact_settings_revisions_no_update
       BEFORE UPDATE ON compact_settings_revisions BEGIN SELECT RAISE(ABORT,'Settings history is append-only'); END""",
    """CREATE TRIGGER IF NOT EXISTS compact_settings_revisions_no_delete
       BEFORE DELETE ON compact_settings_revisions BEGIN SELECT RAISE(ABORT,'Settings history is append-only'); END""",
)
_EDIT_TYPES = frozenset(("calibration", "tuning", "layout", "catalog", "device"))
_MAX_BYTES = 512 * 1024


def _latest(conn, base_digest):
    return conn.execute(
        """SELECT r.after_digest,s.content FROM compact_settings_revisions r
           JOIN compact_settings_snapshots s ON s.digest=r.after_digest
           WHERE r.base_digest=? ORDER BY r.id DESC LIMIT 1""", (base_digest,)
    ).fetchone()


def _project(previous, raw):
    if any(raw.get(field) != previous.raw_config.get(field) for field in ("mode", "site_code", "vendor_code")):
        raise ValueError("Operator settings cannot change the cutover mode or issuer namespace")
    if len(encode(raw)) > _MAX_BYTES:
        raise ValueError("Local weigh settings exceed the size limit")
    candidate = ApprovedSettings(raw, previous.data, fake=previous.mode == "test")
    candidate.base_config_digest = previous.base_config_digest
    for key in ("cutover", "cutover_print_db", "cutover_scan_db"):
        if hasattr(previous, key):
            setattr(candidate, key, getattr(previous, key))
    return candidate


def _project_grants(conn, ledger, settings):
    if settings.mode != "production":
        return
    stored = issuer_policy.current(conn)
    if not stored:
        raise ValueError("The station issuer policy is unavailable")
    policy = json.loads(stored["policy"])
    if policy["station_id"] != ledger.station_id:
        raise ValueError("Issuer policy is for a different station")
    namespace = issuer_policy.namespace(settings)
    authorized = {part for part, in conn.execute(
        "SELECT part_no FROM weigh_issuer_grants WHERE namespace=?", (namespace,)
    )}
    # Catalog edits and calibration may be completed before issuance approval.
    # The recorded catalog is independent of the active production selector.
    settings.products = {part: product for part, product in settings.products.items() if part in authorized}
    if not settings.products:
        raise ValueError("No calibrated PART remains eligible to issue labels at this station")
    if settings.default not in settings.products:
        settings.default = next(iter(settings.products))


def load_active(ledger, base):
    """Restore the latest commit for the sealed cutover input, if it exists."""
    with ledger.read() as conn:
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='compact_settings_revisions'"
        ).fetchone():
            return base
        row = _latest(conn, base.base_config_digest)
        if row is None:
            return base
        raw = json.loads(row["content"])
        if hash_json(raw) != row["after_digest"]:
            raise ValueError("The saved configuration snapshot does not match its digest")
        result = _project(base, raw)
        _project_grants(conn, ledger, result)
        return result


def _snapshot(conn, raw):
    digest = hash_json(raw)
    conn.execute("INSERT OR IGNORE INTO compact_settings_snapshots VALUES (?,?)",
                 (digest, encode(raw).decode("utf-8")))
    record = conn.execute("SELECT content FROM compact_settings_snapshots WHERE digest=?", (digest,)).fetchone()
    if hash_json(json.loads(record["content"])) != digest:
        raise ValueError("The configuration backup does not match its digest")
    return digest


def _record_recipes(conn, settings):
    for value in settings.render_recipes.values():
        digest = hash_json(value)
        conn.execute("INSERT OR IGNORE INTO compact_settings_recipes VALUES (?,?)",
                     (digest, encode(value).decode("utf-8")))
        record = conn.execute("SELECT content FROM compact_settings_recipes WHERE digest=?", (digest,)).fetchone()
        if hash_json(json.loads(record["content"])) != digest:
            raise ValueError("The saved rendering input does not match its digest")


class LiveSettings:
    """Apply local edits under the same lock as weighing, reservations and dispatch."""

    def __init__(self, app):
        self.app = app

    def raw(self):
        with self.app.lock:
            return deepcopy(self.app.settings.raw_config)

    def _candidate(self, mutator, reason, hardware):
        if reason not in _EDIT_TYPES or hardware != (reason == "device"):
            raise ValueError("Invalid operator settings action")
        if self.app.storage_error:
            raise ValueError("Resolve the storage fault before changing settings")
        previous = self.app.settings
        raw = deepcopy(previous.raw_config)
        mutator(raw)
        if not hardware and raw.get("devices") != previous.raw_config.get("devices"):
            raise ValueError("Use the device editor for equipment changes")
        if raw["render"]["language"] != previous.raw_config["render"]["language"]:
            raise ValueError("The installed native command language cannot be changed")
        return _project(previous, raw)

    def _check_queue(self, conn, reason):
        store = self.app.store
        active = ("dispatching", "uncertain") if reason in ("tuning", "layout") else (
            "waiting", "dispatching", "uncertain"
        )
        if store._active(conn, active) or (
            reason in ("catalog", "device") and conn.execute("SELECT 1 FROM weigh_peel LIMIT 1").fetchone()
        ):
            raise ValueError("Finish or resolve the pending print and peel work")

    def preview(self, mutator, *, reason, hardware=False):
        with self.app.lock:
            candidate = self._candidate(mutator, reason, hardware)
            with self.app.store.ledger.read() as conn:
                self._check_queue(conn, reason)
                _project_grants(conn, self.app.store.ledger, candidate)
            return candidate

    def apply(self, mutator, *, reason, hardware=False):
        with self.app.lock:
            app, store = self.app, self.app.store
            previous = app.settings
            effective = self._candidate(mutator, reason, hardware)
            if previous.raw_config == effective.raw_config:
                return previous
            try:
                with store.ledger.transaction() as conn:
                    self._check_queue(conn, reason)
                    _project_grants(conn, store.ledger, effective)
                    persisted = _latest(conn, previous.base_config_digest)
                    if persisted is not None and persisted["after_digest"] != hash_json(previous.raw_config):
                        raise ValueError("The saved local configuration changed")
                    # Include both sides in the same commit as the audit and
                    # active version. Neither a partial file nor a second write
                    # is needed to reproduce old jobs or a committed new one.
                    _record_recipes(conn, previous)
                    _record_recipes(conn, effective)
                    backup = _snapshot(conn, previous.raw_config)
                    version = _snapshot(conn, effective.raw_config)
                    part = store.product.profile.part_no
                    if part not in effective.products:
                        part = effective.default
                    product = store._load_product(conn, part, settings=effective)
                    at = store.clock()
                    seq = store._emit(conn, "config.applied", "weigh_settings_applied", moment=at,
                                      part_no=part, version=product.version,
                                      detail={"action": reason, "previous_config_version": store.product.version,
                                              "before_sha256": backup, "settings_sha256": version})
                    conn.execute(
                        """INSERT INTO compact_settings_revisions
                           (base_digest,applied_at,reason,before_digest,after_digest,event_seq) VALUES (?,?,?,?,?,?)""",
                        (previous.base_config_digest, at, reason, backup, version, seq),
                    )
                    conn.execute("UPDATE weigh_state SET part_no=?,version=? WHERE id=1", (part, product.version))
                store.settings = app.settings = effective
                store.product = product
                if reason in ("calibration", "catalog", "device"):
                    app.set_operator_active(app._operator_active)
                app._refresh()
            except sqlite3.Error as error:
                app._fault(error)
                raise RuntimeError("The weigh settings could not be synchronized with the ledger") from error
            app._notify(state_changed=True, activity=False)
            return effective
