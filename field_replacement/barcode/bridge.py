"""Transfer committed scan events from the shared archive to WJField v1."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
from threading import Event, Thread
from uuid import uuid4

from field_agent.protocol import event_bytes


TABLE = "wj_replacement_scan_outbox"
STREAM = "wj_replacement_scan_stream"


def initialize_outbox(conn):
    conn.execute(f"""CREATE TABLE IF NOT EXISTS {TABLE} (
        relay_seq INTEGER PRIMARY KEY AUTOINCREMENT, payload BLOB NOT NULL
    )""")
    conn.execute("INSERT OR IGNORE INTO app_meta(key, value) VALUES(?, ?)", (STREAM, str(uuid4())))


def enqueue_event(conn, event):
    conn.execute(f"INSERT INTO {TABLE}(payload) VALUES(?)", (event_bytes(event),))


def pending_count(path):
    with closing(sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True, timeout=0.2)) as conn:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (TABLE,),
        ).fetchone()
        return conn.execute(f"SELECT COUNT(*) FROM {TABLE}").fetchone()[0] if exists else 0


class BarcodeOutbox:
    """A local worker relays compact batches without holding a production lock."""

    def __init__(self, manager, runtime):
        self.manager = manager
        self.runtime = runtime
        self.wakeup = Event()
        self.stop = Event()
        self.worker = Thread(target=self.run, name="WJ-barcode-event-relay", daemon=True)

    def transfer(self):
        with self.manager.db_lock:
            source = self.manager.conn.execute(
                "SELECT value FROM app_meta WHERE key=?", (STREAM,),
            ).fetchone()[0]
            rows = self.manager.conn.execute(
                f"SELECT relay_seq, payload FROM {TABLE} ORDER BY relay_seq LIMIT 64",
            ).fetchall()
        if not rows:
            return False

        with self.runtime.ledger.transaction() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS barcode_relay_checkpoints (
                stream TEXT PRIMARY KEY, last_relay_seq INTEGER NOT NULL
            )""")
            prior = conn.execute(
                "SELECT last_relay_seq FROM barcode_relay_checkpoints WHERE stream=?", (source,),
            ).fetchone()
            last = prior[0] if prior else 0
            for relay_seq, body in rows:
                if relay_seq > last:
                    self.runtime.ledger.append(conn, json.loads(body))
                    last = relay_seq
            conn.execute("""INSERT INTO barcode_relay_checkpoints(stream, last_relay_seq) VALUES(?,?)
                ON CONFLICT(stream) DO UPDATE SET last_relay_seq=excluded.last_relay_seq""", (source, last))
        # On a crash here, the destination checkpoint prevents double emission.
        with self.manager.db_lock, self.manager.conn:
            self.manager.conn.execute(f"DELETE FROM {TABLE} WHERE relay_seq <= ?", (last,))
        self.runtime.uploader.wake()
        return True

    def run(self):
        while not self.stop.is_set():
            self.wakeup.clear()
            try:
                # Yield between batches and preserve pending rows on errors.
                if self.transfer():
                    self.wakeup.wait(0.05)
                    continue
            except (sqlite3.Error, OSError, ValueError) as exc:
                self.runtime.log.fault("program", "barcode_event_relay_failed", exc)
            self.wakeup.wait(0.5)

    def close(self):
        self.stop.set()
        self.wakeup.set()
        if self.worker.is_alive():
            self.worker.join()
        # The worker is joined before the Tk app closes its shared connection.
        # Bound the shutdown drain. Pending entries survive for a later start.
        try:
            for _ in range(4):
                if not self.transfer():
                    break
        except (sqlite3.Error, OSError, ValueError) as exc:
            self.runtime.log.fault("program", "barcode_event_relay_deferred", exc)
