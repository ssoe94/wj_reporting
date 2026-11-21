"""Maintain only the replacement ledger and sample storage on the local station."""

import shutil
import sqlite3
from time import monotonic


LOW_DISK_BYTES = 1024**3
SAMPLE_SECONDS = 30.0
CHECKPOINT_SECONDS = 300.0
QUICK_CHECK_SECONDS = 5.0


class LocalStorage:
    def __init__(self, ledger, log, *, tick=monotonic):
        self.ledger, self.log, self.tick = ledger, log, tick
        self.checked_ms = None
        self.sample_due = self.checkpoint_due = 0.0
        self.free_bytes = self.ledger_bytes = None
        self.disk = None
        self.wal = None

    def verify(self):
        """Fail closed before the uploader, operator or hardware workers start."""
        began = self.tick()
        deadline = began + QUICK_CHECK_SECONDS
        try:
            with self.ledger.read() as conn:
                conn.set_progress_handler(lambda: int(self.tick() >= deadline), 1000)
                result = conn.execute("PRAGMA quick_check(1)").fetchone()
        except sqlite3.Error as exc:
            raise RuntimeError("Local ledger could not complete startup quick_check") from exc
        if result is None or result[0] != "ok" or self.tick() >= deadline:
            raise RuntimeError("Local ledger did not pass startup quick_check")
        self.checked_ms = round((self.tick() - began) * 1000)

    def maintain(self, *, idle):
        now = self.tick()
        if now >= self.sample_due:
            self.sample_due = now + SAMPLE_SECONDS
            self._sample_space()
        if idle and now >= self.checkpoint_due:
            self.checkpoint_due = now + CHECKPOINT_SECONDS
            try:
                busy, pages, checkpointed = self.ledger.passive_checkpoint()
                state = "pending" if busy or pages != checkpointed else "current"
                self.wal = {"state": state, "pages": pages, "checkpointed": checkpointed}
            except sqlite3.Error:
                self.wal = {"state": "unavailable"}

    def _sample_space(self):
        path = self.ledger.path
        try:
            self.free_bytes = shutil.disk_usage(path.parent).free
            self.ledger_bytes = path.stat().st_size
            for suffix in ("-wal", "-shm"):
                try:
                    self.ledger_bytes += path.with_name(path.name + suffix).stat().st_size
                except FileNotFoundError:
                    pass
            state = "low" if self.free_bytes < LOW_DISK_BYTES else "normal"
        except OSError:
            self.free_bytes = self.ledger_bytes = None
            state = "unavailable"
        if state != self.disk:
            self.disk = state
            try:
                self.log.record("program", "local_disk_status", state=state, free_bytes=self.free_bytes)
            except OSError:
                pass

    def status(self):
        return {"quick_check_ms": self.checked_ms, "disk": self.disk, "free_bytes": self.free_bytes,
                "ledger_bytes": self.ledger_bytes, "wal": self.wal}


def prepare_storage(runtime):
    runtime.storage = LocalStorage(runtime.ledger, runtime.log)
    runtime.storage.verify()
