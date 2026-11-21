"""Bounded read-side projection for the familiar Tk history and counters."""

from datetime import datetime, timedelta
import json
import sqlite3

from field_agent.protocol import SHANGHAI, business_day, event_time, timestamp

from .. import handoff


def merge_scans(*sources):
    return sorted((row for source in sources for row in source),
                  key=lambda row: event_time(row['time']), reverse=True)[:200]


class OperatorRecords:
    def __init__(self, store, report):
        self.store, self.report = store, report
        self.signature = None
        self.projection = {}
        self.legacy_submitted = 0
        self.legacy_day = None
        self.legacy_stats = {}
        self.legacy_scans = []
        self.legacy_awaiting = None
        self.legacy_loaded = False

    def _load_legacy(self, day, part_no):
        if self.store.legacy_print_db:
            with handoff.idle_source(self.store.legacy_print_db) as conn:
                if not self.legacy_loaded:
                    self.legacy_submitted = conn.execute(
                        "SELECT COALESCE(SUM(quantity),0) FROM jobs WHERE status='submitted'"
                    ).fetchone()[0]
                start = datetime.fromisoformat(day).replace(hour=8, tzinfo=SHANGHAI)
                end = start + timedelta(days=1)
                codes = set()
                for row in conn.execute("""SELECT created_at,barcodes_json,quantity FROM jobs
                    WHERE status='submitted' AND part_no=? AND created_at>=? AND created_at<?""",
                                        (part_no, day, (end.date() + timedelta(days=1)).isoformat())):
                    at = datetime.fromisoformat(row['created_at'])
                    at = at.replace(tzinfo=SHANGHAI) if at.tzinfo is None else at.astimezone(SHANGHAI)
                    if start <= at < end:
                        group = json.loads(row['barcodes_json'])
                        if not isinstance(group, list) or len(group) != row['quantity'] or codes.intersection(group):
                            raise ValueError('Old print evidence does not match the list of labels')
                        codes.update(group)
                self.legacy_awaiting = codes
        if self.store.legacy_scan_db:
            with handoff.idle_source(self.store.legacy_scan_db) as conn:
                self.legacy_stats = dict(conn.execute(
                    '''SELECT a.status,COUNT(*) FROM scan_attempts s JOIN scan_archive a USING (id)
                       WHERE s.business_day=? AND (s.part_no=? OR s.expected_part_no=?)
                       GROUP BY a.status''', (day, part_no, part_no)
                ).fetchall())
                if not self.legacy_loaded:
                    rows = conn.execute("""SELECT r.time, a.normalized_barcode AS barcode, r.status,
                        CASE WHEN a.input_device IN ('A','B','W','KEYBOARD') THEN a.input_device ELSE NULL END AS device,
                        a.source, a.job_id, a.label_origin
                        FROM scan_attempts a JOIN scan_archive r USING (id)
                        ORDER BY a.id DESC LIMIT 200""").fetchall()
                    self.legacy_scans = [dict(row) for row in rows]
                codes = list(self.legacy_awaiting or ())
                for offset in range(0, len(codes), 500):
                    batch = codes[offset:offset + 500]
                    marks = ','.join(['?'] * len(batch))
                    self.legacy_awaiting.difference_update(row[0] for row in conn.execute(
                        f'SELECT barcode FROM label_confirmations WHERE barcode IN ({marks})', batch))
        self.legacy_loaded = True
        self.legacy_day = (day, part_no)

    def snapshot(self, weigh, now):
        day = business_day(now)
        last_scan, last_weight = (weigh.get(name) or {} for name in ('last_reread', 'last_result'))
        part_no = weigh['part_no']
        key = (day, part_no, last_scan.get('seq'), last_weight.get('seq'), weigh['queue']['submitted'])
        if key == self.signature:
            return self.projection
        if self.legacy_day != (day, part_no):
            try:
                self._load_legacy(day, part_no)
            except (OSError, ValueError, sqlite3.Error) as exc:
                self.legacy_day = (day, part_no)
                self.legacy_stats = {}
                self.legacy_awaiting = None
                self.report(exc)
        start = datetime.fromisoformat(day).replace(hour=8, tzinfo=SHANGHAI)
        window = (timestamp(start), timestamp(start + timedelta(days=1)))
        with self.store.ledger.read() as conn:
            scans = []
            for row in conn.execute("""SELECT s.response, e.payload FROM weigh_scans s
                JOIN events e USING (seq) ORDER BY s.seq DESC LIMIT 200"""):
                read = json.loads(row['response'])
                read['source'] = json.loads(row['payload']).get('detail', {}).get('source')
                scans.append(read)
            weights = [json.loads(row[0]) for row in conn.execute(
                'SELECT record FROM weigh_cycles ORDER BY rowid DESC LIMIT 100')]
            totals = dict(conn.execute("""SELECT status,COUNT(*) FROM (
                SELECT json_extract(s.response,'$.status') AS status
                FROM events e JOIN weigh_scans s USING (seq)
                WHERE e.kind='label.reread' AND e.occurred_at>=? AND e.occurred_at<?
                  AND (json_extract(e.payload,'$.part_no')=? OR json_extract(e.payload,'$.detail.expected_part_no')=?)
                ) GROUP BY status""", (*window, part_no, part_no)).fetchall())
            awaiting = conn.execute("""SELECT COUNT(DISTINCT j.job_id) FROM weigh_attempts a
                JOIN weigh_jobs j USING (row_id)
                LEFT JOIN weigh_confirmations c ON c.mode=j.mode AND c.barcode=j.barcode
                WHERE a.outcome='submitted' AND a.finished_at>=? AND a.finished_at<?
                  AND j.part_no=? AND j.state='submitted' AND c.scan_seq IS NULL""", (*window, part_no)).fetchone()[0]
            old_codes = list(self.legacy_awaiting or ())
            old_confirmed = 0
            for offset in range(0, len(old_codes), 500):
                batch = old_codes[offset:offset + 500]
                marks = ','.join(['?'] * len(batch))
                old_confirmed += conn.execute(
                    f'SELECT COUNT(*) FROM weigh_confirmations WHERE mode=? AND barcode IN ({marks})',
                    (self.store.settings.mode, *batch)).fetchone()[0]
        totals = {status: totals.get(status, 0) + self.legacy_stats.get(status, 0)
                  for status in totals.keys() | self.legacy_stats.keys()}
        ok = totals.get('ok', 0)
        try:
            all_scans = merge_scans(scans, self.legacy_scans)
        except ValueError:
            all_scans = scans
        self.signature = key
        self.projection = {'legacy_submitted': self.legacy_submitted, 'scans': all_scans,
                           'weights': weights, 'stats': {'day': day, 'ok': ok, 'ng': sum(totals.values()) - ok,
                                                        'duplicate': totals.get('duplicate', 0),
                                                        'awaiting': (awaiting + len(old_codes) - old_confirmed
                                                                     if self.legacy_awaiting is not None
                                                                     or not self.store.legacy_print_db else None)}}
        return self.projection
