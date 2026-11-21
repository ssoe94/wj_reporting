"""Small cross-process file lock used for config writes and master ownership."""

import os
import time
from pathlib import Path


class InterProcessFileLock:
    def __init__(self, path, timeout=5.0, retry_seconds=0.05):
        self.path = Path(path)
        self.timeout = max(float(timeout), 0.0)
        self.retry_seconds = max(float(retry_seconds), 0.01)
        self.handle = None
        self.acquired = False

    def acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = open(self.path, "a+b")
        if self.handle.tell() == 0:
            self.handle.write(b"\0")
            self.handle.flush()
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                self.handle.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.acquired = True
                return True
            except (OSError, IOError):
                if time.monotonic() >= deadline:
                    self.release()
                    return False
                time.sleep(min(self.retry_seconds, max(deadline - time.monotonic(), 0.0)))

    def release(self):
        if not self.handle:
            return
        if self.acquired:
            try:
                self.handle.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
            except (OSError, IOError):
                pass
        self.acquired = False
        try:
            self.handle.close()
        finally:
            self.handle = None

    def __enter__(self):
        if not self.acquire():
            raise TimeoutError("Could not acquire process lock: {}".format(self.path))
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.release()
