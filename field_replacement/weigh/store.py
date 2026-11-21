"""Store weigh results and immutable serial evidence, regenerating print bytes in memory."""

from datetime import date
from hashlib import sha256
import json
import sqlite3

from field_agent.protocol import event_time
from field_agent.weigh import issuer_policy, serial_authority
from field_agent.weigh.serials import get_date_code, int_to_base34, make_barcode
from field_agent.weigh.settings import MAX_SERIAL, hash_json
from field_agent.weigh.store import QUEUE_LIMIT, SCHEMA as CORE_SCHEMA, WeighStore, _id

from .. import VERSION
from . import handoff
from .live_settings import SCHEMA as LIVE_SETTINGS_SCHEMA
from .native.label_elements import SETTING as LABEL_ELEMENTS
from .render import render


def _compact(statement):
    return (statement
            .replace("fragments TEXT NOT NULL, fragments_sha TEXT NOT NULL", "recipe_id TEXT NOT NULL, label_sha TEXT NOT NULL")
            .replace("payload BLOB NOT NULL, payload_sha", "payload_sha")
            .replace("columns,fragments,fragments_sha ON weigh_jobs", "columns,recipe_id,label_sha ON weigh_jobs")
            .replace("peel,payload,payload_sha ON weigh_rows", "peel,payload_sha ON weigh_rows"))


def _digest(data):
    return sha256(data).hexdigest()


def _variants_hash(frames, cells):
    # Length-prefix each byte fragment so a different split is detectable.
    signed = sha256()
    for fragment in (frames[0], *cells, frames[1]):
        signed.update(len(fragment).to_bytes(4, "big"))
        signed.update(fragment)
    return signed.hexdigest()


_TUNING_FIELDS = frozenset(("zpl_darkness", "tspl_density", "barcode_width_by_model",
                            "print_offset_x_mm", "print_offset_y_mm", "small_label_revision_by_model",
                            LABEL_ELEMENTS))


class CompactWeighStore(WeighStore):
    schema = tuple(_compact(statement) for statement in CORE_SCHEMA) + handoff.SCHEMA + LIVE_SETTINGS_SCHEMA + (
        "CREATE INDEX IF NOT EXISTS compact_weigh_attempts_submitted ON weigh_attempts(row_id) WHERE outcome='submitted'",
    )

    def __init__(self, ledger, settings, **kwargs):
        self.cutover = getattr(settings, "cutover", None)
        self.legacy_print_db = getattr(settings, "cutover_print_db", None)
        self.legacy_scan_db = getattr(settings, "cutover_scan_db", None)
        super().__init__(ledger, settings, **kwargs)

    def _verify_schema(self, conn):
        names = {column[1] for column in conn.execute("PRAGMA table_info(weigh_jobs)")}
        if "recipe_id" not in names or "fragments" in names:
            raise ValueError("Use a new compact replacement ledger")

    def _emit(self, conn, kind, reason, *, moment=None, version=None, mode=None, **fields):
        if kind == "weigh.result":
            fields["detail"] = dict(fields["detail"], software_stable=True)
        return super()._emit(conn, kind, reason, moment=moment, version=version, mode=mode,
                             app_version=VERSION, agent_version=VERSION, **fields)

    def _legacy_current(self):
        if self.settings.mode == "test" and self.cutover is None:
            return
        handoff.check_legacy_stopped("weigh_label")
        if (self.cutover is None or handoff.signatures(self.legacy_print_db) != self.cutover["print_source"]
                or handoff.signatures(self.legacy_scan_db) != self.cutover["scan_source"]):
            raise ValueError("Legacy source changed after verified cutover")

    def _reservation(self, conn, part, moment, quantity):
        assignment = issuer_policy.grant(conn, self.issuer_namespace, part)
        if assignment is None:
            return None, issuer_policy.NOT_ALLOWED
        if self._unresolved(conn):
            return None, "uncertain"
        if self._active(conn, ("waiting", "dispatching")) + quantity > QUEUE_LIMIT:
            return None, "queue_full"
        calendar = event_time(moment).date()
        day, date_code = calendar.isoformat(), get_date_code(calendar)
        transferred, blocked = issuer_policy.transfer_floor(conn, assignment, calendar)
        if blocked:
            return None, blocked
        try:
            self._legacy_current()
            old = conn.execute("SELECT MAX(floor) FROM compact_legacy_floors WHERE part_no=? AND date_code=?",
                               (part, date_code)).fetchone()[0]
            floor = max(old or 0, transferred or 0,
                        serial_authority.local_today(conn, part, day) or 0,
                        serial_authority.historical_max(conn, part, day),
                        handoff.guard_ceiling(self.ledger, part, date_code))
        except (OSError, ValueError, sqlite3.Error):
            return None, "cutover_evidence_invalid"
        if floor + quantity > MAX_SERIAL:
            return None, "serial_exhausted"
        return floor + 1, None

    def serial_status(self, calendar):
        with self.ledger.read() as conn:
            _first, blocked = self._reservation(conn, self.product.profile.part_no,
                                                self.clock(), 1)
        return {"part_no": self.product.profile.part_no, "day": calendar.isoformat(),
                "date_code": get_date_code(calendar), "status": blocked or "established"}

    def _recipe(self, conn, recipe_id):
        try:
            row = conn.execute(
                "SELECT content FROM compact_settings_recipes WHERE digest=?", (recipe_id,)
            ).fetchone()
        except sqlite3.OperationalError as exc:
            # Older carry/render-check ledgers may not yet have the additive
            # table because the operator has not launched the newer app.
            if str(exc) != "no such table: compact_settings_recipes":
                raise
            row = None
        if row is None:
            return self.settings.recipe(recipe_id)
        recipe = json.loads(row["content"])
        if hash_json(recipe) != recipe_id or recipe.get("renderer") != "weighing_laptop_current-v1":
            raise ValueError("Saved label recipe does not match its digest")
        return recipe

    def _reserve(self, conn, cycle_id, product, moment, quantity, first):
        calendar = event_time(moment).date()
        day, part = calendar.isoformat(), product.profile.part_no
        assignment = issuer_policy.grant(conn, self.issuer_namespace, part)
        recipe_id = hash_json(self.settings.render_recipes[part])
        recipe = self._recipe(conn, recipe_id)
        # All chosen values are checked before writing the independent guard.
        # If the second commit fails, the next attempt skips this sequence range.
        labels = []
        for number in range(first, first + quantity):
            barcode = make_barcode(part, number, self.settings.code, calendar)
            frames, cells = render(recipe, barcode)
            labels.append((number, barcode, _variants_hash(frames, cells)))
        handoff.reserve_guard(self.ledger, day, part, first + quantity - 1, first)
        for serial, barcode, checksum in labels:
            job = _id("job-")
            conn.execute("""INSERT INTO weigh_jobs
               (job_id,cycle_id,barcode,part_no,model,print_date,serial,label_index,mode,config_version,
                route,peel,columns,recipe_id,label_sha,state)
                VALUES(?,?,?,?,?,?,?,0,?,?,?,?,?,?,?,'waiting')""",
                         (job, cycle_id, barcode, part, product.profile.size, day, serial,
                          self.settings.mode, product.version, self.settings.printer_route,
                          int(product.peel), product.columns, recipe_id, checksum))
            self._emit(conn, "label.reserved", "label_reserved", moment=moment, part_no=part,
                       barcode=barcode, serial=int_to_base34(serial), status_raw="waiting",
                       ref={"cycle_id": cycle_id, "job_id": job},
                       detail={"quantity": 1, "print_date": day, "label_index": 0, "payload_sha256": checksum,
                               "payload_basis": "verified_native_cells_v1",
                               "issuer_assignment_id": assignment, "issuer_namespace": self.issuer_namespace,
                               "issuer_policy_sha256": self.issuer_sha256})
        conn.execute("""INSERT INTO weigh_serials VALUES(?,?,?)
            ON CONFLICT(print_date,part_no) DO UPDATE SET last_serial=excluded.last_serial""",
                     (day, part, first + quantity - 1))

    def _render_row(self, conn, jobs):
        if not jobs:
            raise ValueError("Missing physical row members")
        reference = None
        output = []
        recipe = self._recipe(conn, jobs[0]["recipe_id"])
        for position, job in enumerate(jobs):
            if job["recipe_id"] != jobs[0]["recipe_id"]:
                raise ValueError("Physical row recipe mismatch")
            frames, cells = render(recipe, job["barcode"])
            if len(cells) != job["columns"] or _variants_hash(frames, cells) != job["label_sha"]:
                raise ValueError("Saved label bytes cannot be reproduced")
            if reference is not None and frames != reference:
                raise ValueError("Physical row framing changed")
            reference = frames
            output.append(cells[position])
        return reference[0] + b"".join(output) + reference[1]

    @staticmethod
    def _prefix(waiting):
        compatible = WeighStore._prefix(waiting)
        first = compatible[0]
        for position, row in enumerate(compatible[1:], 1):
            if (row["part_no"] != first["part_no"] or row["print_date"] != first["print_date"]
                    or row["serial"] != first["serial"] + position):
                return compatible[:position]
        return compatible

    def _tuning_boundary(self, conn, waiting, count):
        """Mirror the source's partial-drain rule at a live tuning or label edit."""
        if not 0 < count < len(waiting):
            return False
        first, following = waiting[0], waiting[count]
        common = ("part_no", "model", "print_date", "route", "mode", "peel", "columns")
        if (following["row_id"] is not None or count >= first["columns"]
                or first["recipe_id"] == following["recipe_id"]
                or any(first[key] != following[key] for key in common)
                or following["serial"] != waiting[count - 1]["serial"] + 1):
            return False
        try:
            before, after = (self._recipe(conn, job["recipe_id"]) for job in (first, following))
            normalized = [{**recipe, "config": {key: val for key, val in recipe["config"].items()
                                               if key not in _TUNING_FIELDS}}
                          for recipe in (before, after)]
            return normalized[0] == normalized[1]
        except (OSError, TypeError, ValueError, KeyError):
            return False

    def _partial_count(self, conn, waiting):
        count = super()._partial_count(conn, waiting)
        return 0 if count and self._tuning_boundary(conn, waiting, count) else count

    def _form_row(self, conn, jobs, *, flush=False):
        first = jobs[0]
        if first["row_id"]:
            return self._row(conn, first["row_id"])
        tuning_boundary = False
        if not flush and len(jobs) < first["columns"]:
            tuning_boundary = self._tuning_boundary(conn, self._waiting(conn), len(jobs))
            if not tuning_boundary:
                return None
        if flush and len(jobs) == first["columns"]:
            raise ValueError("Only an incomplete row can be flushed")
        try:
            payload = self._render_row(conn, jobs)
        except (OSError, TypeError, IndexError, KeyError, ValueError):
            self._pause(conn, "payload_corrupt")
            return None
        row_id = _id("row-")
        conn.execute("INSERT INTO weigh_rows VALUES(?,?,?,?,?,?,?,?,'waiting')",
                     (row_id, len(jobs), first["columns"], first["mode"], first["config_version"], first["route"],
                      first["peel"], _digest(payload)))
        conn.executemany("UPDATE weigh_jobs SET row_id=? WHERE job_id=?", [(row_id, job["job_id"]) for job in jobs])
        row = self._row(conn, row_id)
        if flush or tuning_boundary:
            detail = {"row_id": row_id, "quantity": row["quantity"], "columns": row["columns"],
                      "job_ids": [job["job_id"] for job in jobs],
                      "action": "tuning_boundary" if tuning_boundary else "operator_flush"}
            reason = "print_tuning_boundary" if tuning_boundary else "partial_flush_approved"
            self._emit(conn, "queue.partial_flush", reason, version=row["config_version"],
                       mode=row["mode"], ref={"row_id": row_id}, detail=detail)
        if flush:
            self._emit(conn, "operator.action", "weigh_partial_flush_confirmed", version=row["config_version"],
                       mode=row["mode"], ref={"row_id": row_id}, detail=detail)
        return row

    def _dispatch_payload(self, conn, row):
        try:
            self._legacy_current()
            jobs = conn.execute("SELECT * FROM weigh_jobs WHERE row_id=? ORDER BY sequence", (row["row_id"],)).fetchall()
            if len(jobs) != row["quantity"]:
                raise ValueError("Physical row member count differs")
            return self._render_row(conn, jobs)
        except (OSError, TypeError, IndexError, KeyError, ValueError):
            return None

    def _lookup(self, conn, barcode):
        local = super()._lookup(conn, barcode)
        if local or self.legacy_print_db is None:
            return local
        self._legacy_current()
        with handoff.idle_source(self.legacy_print_db, seconds=0.8) as source:
            matches = source.execute("""SELECT j.job_id,j.print_date,j.part_no,j.model,j.quantity,j.status,j.barcodes_json,
                    q.state AS queue_state,r.confirmed_quantity,t.job_id IS NOT NULL AS rejected
                FROM jobs j LEFT JOIN print_queue q USING(job_id)
                LEFT JOIN reconciliations r USING(job_id) LEFT JOIN transport_rejections t USING(job_id)
                WHERE instr(j.barcodes_json,?) > 0 LIMIT 2""", ('"' + barcode + '"',)).fetchall()
        if not matches:
            return None
        if len(matches) != 1:
            raise ValueError("Legacy barcode is allocated more than once")
        job = dict(matches[0])
        values = json.loads(job["barcodes_json"])
        if (not isinstance(values, list) or not 1 <= len(values) == job["quantity"] <= 5
                or len(set(values)) != len(values) or barcode not in values):
            raise ValueError("Legacy barcode list is corrupt")
        queue_state = job["queue_state"]
        if job["rejected"] or queue_state == "cancelled" or job["confirmed_quantity"] == 0:
            state = "cancelled"
        elif job["status"] == "uncertain" or queue_state in ("dispatching", "uncertain"):
            state = "uncertain"
            job["confirmed_quantity"] = None
        elif job["status"] != "submitted" or queue_state == "waiting":
            state = "waiting"
        else:
            state = "submitted"
        return dict(job, row_state=queue_state or job["status"], state=state, label_index=values.index(barcode),
                    row_quantity=job["quantity"], mode="production")

    def _first_confirmation(self, conn, barcode):
        known = super()._first_confirmation(conn, barcode)
        if known or self.legacy_scan_db is None:
            return known
        self._legacy_current()
        with handoff.idle_source(self.legacy_scan_db, seconds=0.4) as source:
            return source.execute("""SELECT scan_id FROM (
                    SELECT scan_id FROM label_confirmations WHERE barcode=?
                    UNION ALL SELECT scan_id FROM external_confirmations WHERE barcode=?
                ) ORDER BY scan_id LIMIT 1""", (barcode, barcode)).fetchone()

    def _reread_details(self, conn, data):
        if data["label_origin"] != "local" or not data["job_id"]:
            return {}
        attempts = conn.execute("""SELECT a.finished_at FROM weigh_jobs j
            JOIN weigh_attempts a USING(row_id)
            WHERE j.job_id=? AND j.barcode=? AND j.state='submitted' AND a.outcome='submitted'
            LIMIT 2""", (data["job_id"], data["barcode"])).fetchall()
        if len(attempts) != 1:
            return {}
        try:
            delay = event_time(data["time"]) - event_time(attempts[0]["finished_at"])
        except ValueError:
            return {}
        if delay.days < 0:
            return {}
        delay_ms = (delay.days * 86400 + delay.seconds) * 1000 + delay.microseconds // 1000
        return {"print_to_first_ok_ms": delay_ms}

    def payload_proof(self, job_id):
        """Demonstrate re-rendering without writing files or sending to a printer."""
        with self.ledger.read() as conn:
            job = conn.execute("SELECT * FROM weigh_jobs WHERE job_id=?", (job_id,)).fetchone()
            if job is None:
                raise ValueError("Unknown replacement job")
            if job["row_id"]:
                row = self._row(conn, job["row_id"])
                payload = self._dispatch_payload(conn, row)
                if payload is None or _digest(payload) != row["payload_sha"]:
                    raise ValueError("Saved row cannot be reproduced")
            else:
                payload = self._render_row(conn, [job])
        return {"bytes": len(payload), "sha256": _digest(payload), "print_sent": False}
