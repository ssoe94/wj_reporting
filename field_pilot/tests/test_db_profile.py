from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from field_pilot import db_profile


class ProfileTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / "汉字 source").mkdir()
        self.source = self.root / "汉字 source" / "生产.sqlite3"

    def snapshot(self):
        return {path.name: (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
                for path in self.source.parent.iterdir()}

    def test_reports_bounded_counts_latest_timestamp_and_payload_sizes_only(self):
        with closing(sqlite3.connect(self.source)) as db, db:
            db.executescript('''CREATE TABLE jobs (id INTEGER PRIMARY KEY, created_at TEXT, payload BLOB, "引号" TEXT);
                CREATE INDEX jobs_created ON jobs(created_at);
                CREATE TABLE small (id INTEGER PRIMARY KEY, submitted_at TEXT);''')
            db.executemany('INSERT INTO jobs VALUES (?,?,?,?)', (
                (int(i), '2026-11-19T14:39:42+08:00', b'SYNTHETIC-DO-NOT-REPORT', '样本')
                for i in range(db_profile.COUNT_LIMIT + 5)
            ))
            db.execute('INSERT INTO jobs VALUES (?,?,?,?)',
                       (99_999, '2026-11-21T16:09:59+08:00', b'x' * 65_536, '样本'))
            db.execute('INSERT INTO small VALUES (1,?)', ('2026-11-21T17:23:10+08:00',))
            db.execute('ANALYZE')
        before = self.snapshot()
        profile = db_profile._profile_idle(self.source, 5)
        self.assertIn(profile['status'], ('ok', 'partial'))
        job = next(x for x in profile['tables'] if x['table'] == 'jobs')
        self.assertEqual(job['row_count']['kind'], 'lower_bound')
        self.assertEqual(job['row_count']['rows'], db_profile.COUNT_LIMIT + 1)
        self.assertEqual(job['row_count']['cached_analyze_estimate'], db_profile.COUNT_LIMIT + 6)
        self.assertEqual(job['row_count']['rowid_span_upper_bound'], 100_000)
        self.assertEqual(job['recent_timestamps']['created_at']['value'], '2026-11-21T16:09:59+08:00')
        self.assertLessEqual(job['sample_storage']['sample_rows'], db_profile.SAMPLE_ROWS)
        self.assertEqual(job['sample_storage']['largest_columns'][0]['column'], 'payload')
        self.assertEqual(job['sample_storage']['largest_columns'][0]['max_bytes'], 65_536)
        small = next(x for x in profile['tables'] if x['table'] == 'small')
        self.assertEqual(small['row_count'], {'kind': 'exact_within_bounded_probe', 'rows': 1})
        self.assertEqual(small['recent_timestamps']['submitted_at']['kind'], 'rowid_tail')
        self.assertNotIn('SYNTHETIC-DO-NOT-REPORT', json.dumps(profile))
        self.assertEqual(before, self.snapshot())

    def test_pending_wal_is_skipped_without_sidecar_or_source_writes(self):
        with closing(sqlite3.connect(self.source)) as db:
            db.execute('PRAGMA journal_mode=WAL')
            with db:
                db.execute('CREATE TABLE jobs(id INTEGER PRIMARY KEY)')
                db.execute('INSERT INTO jobs VALUES(1)')
            before = self.snapshot()
            self.assertIn(self.source.name + '-wal', before)
            profile = db_profile._profile_idle(self.source, 5)
            self.assertEqual(profile['status'], 'pending_sidecar_use_idle_snapshot')
            self.assertEqual(profile['tables'], [])
            self.assertEqual(before, self.snapshot())

    def test_working_set_discarded_on_source_change(self):
        with closing(sqlite3.connect(self.source)) as db, db:
            db.execute('CREATE TABLE jobs(id INTEGER PRIMARY KEY)')
        before = db_profile._sidecars(self.source)
        changed = dict(before)
        changed['-wal'] = (1000, 1, 1, 1)
        with patch.object(db_profile, '_sidecars', side_effect=(before, changed)):
            profile = db_profile._profile_idle(self.source, 5)
        self.assertEqual(profile['status'], 'source_changed_use_idle_snapshot')
        self.assertEqual(profile['tables'], [])

    def test_statement_budget_interrupts_and_worker_timeout_reported(self):
        with closing(sqlite3.connect(':memory:')) as db:
            reader = db_profile.Budget(db, 1)
            query = 'WITH RECURSIVE t(i) AS (VALUES(0) UNION ALL SELECT i+1 FROM t) SELECT sum(i) FROM t'
            self.assertIsNone(reader.scalar('probe', query))
            self.assertIn('probe:SQLITE_INTERRUPT', reader.warnings)
        with patch.object(db_profile.subprocess, 'run', side_effect=subprocess.TimeoutExpired('worker', 5)) as run:
            result = db_profile._run(self.source, 5)
        self.assertEqual(result['status'], 'worker_deadline')
        self.assertEqual(run.call_args.kwargs['timeout'], 5)

    def test_output_rejects_overwrite_and_source_folder(self):
        output = self.root / 'profile.json'
        output.write_text('SYNTHETIC', encoding='utf-8')
        for forbidden in (output, self.source.parent / 'profile.json'):
            with patch.object(db_profile, '_run') as run, self.assertRaises(SystemExit):
                db_profile.main(['--db', str(self.source), '--output', str(forbidden)])
            run.assert_not_called()
        self.assertEqual(output.read_text(encoding='utf-8'), 'SYNTHETIC')


if __name__ == '__main__':
    unittest.main()
