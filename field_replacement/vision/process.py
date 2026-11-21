"""Observe the exact SLV process through bounded Windows queries."""

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from hashlib import file_digest
import os
import subprocess
from time import monotonic

from .settings import LEGACY_EXE, local_info


HUNG_SAMPLES = 3
RESTART_DELAY = 15
_OWNERS = {LEGACY_EXE, "wjvision.exe", "wj_vision.exe"}
_NULL = 0
_ABORT_BLOCK_EXIT = 0x0001 | 0x0002 | 0x0020
_QUERY_LIMITED_INFORMATION = 0x1000
_ERROR_TIMEOUT = 1460


class _Entry(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
        ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
        ("parent", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD),
        ("exe", wintypes.WCHAR * 260),
    ]


class _Memory(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
        (name, ctypes.c_size_t) for name in
        ("peak_rss", "rss", "peak_paged", "paged", "peak_nonpaged", "nonpaged", "pagefile", "peak_pagefile", "private")
    ]


def _bind(dll, name, result, *parameters):
    call = getattr(dll, name)
    call.restype, call.argtypes = result, parameters
    return call


def _ticks(value):
    return (value.dwHighDateTime << 32) | value.dwLowDateTime


def _same(left, right):
    return os.path.normcase(os.path.abspath(left)) == os.path.normcase(os.path.abspath(right))


class WindowsProbe:
    def __init__(self, exe):
        self.exe, self.previous = exe, None
        self.cpu_count = os.cpu_count() or 1
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        handle, boolean, dword = wintypes.HANDLE, wintypes.BOOL, wintypes.DWORD
        self.snapshot = _bind(self.kernel, "CreateToolhelp32Snapshot", handle, dword, dword)
        self.first = _bind(self.kernel, "Process32FirstW", boolean, handle, ctypes.POINTER(_Entry))
        self.next = _bind(self.kernel, "Process32NextW", boolean, handle, ctypes.POINTER(_Entry))
        self.close = _bind(self.kernel, "CloseHandle", boolean, handle)
        self.open = _bind(self.kernel, "OpenProcess", handle, dword, boolean, dword)
        self.image = _bind(self.kernel, "QueryFullProcessImageNameW", boolean, handle, dword,
                           wintypes.LPWSTR, ctypes.POINTER(dword))
        self.memory = _bind(psapi, "GetProcessMemoryInfo", boolean, handle, ctypes.POINTER(_Memory), dword)
        self.handles = _bind(self.kernel, "GetProcessHandleCount", boolean, handle, ctypes.POINTER(dword))
        times = ctypes.POINTER(wintypes.FILETIME)
        self.times = _bind(self.kernel, "GetProcessTimes", boolean, handle, times, times, times, times)
        self.callback_type = ctypes.WINFUNCTYPE(boolean, wintypes.HWND, wintypes.LPARAM)
        self.enumerate_windows = _bind(self.user, "EnumWindows", boolean, self.callback_type, wintypes.LPARAM)
        self.visible = _bind(self.user, "IsWindowVisible", boolean, wintypes.HWND)
        self.window_pid = _bind(self.user, "GetWindowThreadProcessId", dword, wintypes.HWND, ctypes.POINTER(dword))
        self.message = _bind(self.user, "SendMessageTimeoutW", ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                             wintypes.WPARAM, wintypes.LPARAM, wintypes.UINT, wintypes.UINT,
                             ctypes.POINTER(ctypes.c_size_t))

    @contextmanager
    def _owned(self, handle):
        try:
            yield handle
        finally:
            self.close(handle)

    def owners(self):
        handle = self.snapshot(2, 0)
        if not handle or handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        entry = _Entry()
        entry.size = ctypes.sizeof(entry)
        found = []
        with self._owned(handle):
            if not self.first(handle, ctypes.byref(entry)):
                raise ctypes.WinError(ctypes.get_last_error())
            while True:
                if entry.exe.casefold() in _OWNERS:
                    found.append((entry.pid, entry.exe.casefold(), entry.threads))
                if not self.next(handle, ctypes.byref(entry)):
                    if ctypes.get_last_error() != 18:  # End of process snapshot.
                        raise ctypes.WinError(ctypes.get_last_error())
                    break
        return found

    def vacant(self):
        return not self.owners()

    def _window(self, pid):
        windows = []

        @self.callback_type
        def remember(window, _):
            owner = wintypes.DWORD()
            if self.window_pid(window, ctypes.byref(owner)) and owner.value == pid and self.visible(window):
                windows.append(window)
            return len(windows) < 3

        self.enumerate_windows(remember, 0)
        timeouts = 0
        for window in windows:
            ctypes.set_last_error(0)
            answer = ctypes.c_size_t()
            if self.message(window, _NULL, 0, 0, _ABORT_BLOCK_EXIT, 150, ctypes.byref(answer)):
                return "responsive"
            # Windows may report no code when aborting a hung window.
            # Exclude targets that vanished or changed PID in that window.
            error = ctypes.get_last_error()
            owner = wintypes.DWORD()
            if (error in (0, _ERROR_TIMEOUT) and self.window_pid(window, ctypes.byref(owner))
                    and owner.value == pid):
                timeouts += 1
        return "unresponsive" if windows and timeouts == len(windows) else "unknown"

    def sample(self):
        owners = self.owners()
        if not owners:
            self.previous = None
            return {"state": "absent"}
        if len(owners) != 1 or owners[0][1] != LEGACY_EXE:
            self.previous = None
            return {"state": "ambiguous"}
        pid, _, thread_count = owners[0]
        handle = self.open(_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return {"state": "unknown"}
        with self._owned(handle):
            filename, length = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
            if not self.image(handle, 0, filename, ctypes.byref(length)) or not _same(filename.value, self.exe):
                return {"state": "unknown"}
            mem, handles = _Memory(), wintypes.DWORD()
            mem.size = ctypes.sizeof(mem)
            has_memory = self.memory(handle, ctypes.byref(mem), mem.size)
            handle_count = handles.value if self.handles(handle, ctypes.byref(handles)) else None
            created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
            birth = cpu = None
            if self.times(handle, *(ctypes.byref(item) for item in (created, exited, kernel, user))):
                birth, ticks, at = _ticks(created), _ticks(kernel) + _ticks(user), monotonic()
                if self.previous and self.previous[:2] == (pid, birth):
                    _, _, prior_ticks, prior_at = self.previous
                    if prior_at < at:
                        cpu = round(min(100, max(0, (ticks - prior_ticks) / 100000 / (at - prior_at) / self.cpu_count)), 2)
                self.previous = (pid, birth, ticks, at)
        return {"state": self._window(pid), "pid": pid, "birth": birth, "cpu_pct": cpu,
                "rss_bytes": mem.rss if has_memory else None, "private_bytes": mem.private if has_memory else None,
                "handles": handle_count, "threads": thread_count}


def _start_exact(exe, expected, vacant):
    for directory in reversed(exe.parents):
        local_info(directory, directory=True)
    first = local_info(exe)
    if exe.name.casefold() != LEGACY_EXE or not 0 < first.st_size <= 64 * 1024**2:
        raise ValueError("Unapproved executable")
    with exe.open("rb") as stream:
        # file_digest streams one small buffer rather than reading an image
        # or arbitrary file into the companion's working set.
        digest = file_digest(stream, "sha256").hexdigest()
    last = local_info(exe)
    if (digest != expected or (first.st_ino, first.st_size, first.st_mtime_ns) !=
            (last.st_ino, last.st_size, last.st_mtime_ns)):
        raise ValueError("Executable no longer matches operator approval")
    if not vacant():
        raise ValueError("A different vision process may still own the equipment")
    # Call the Windows loader directly with the same working directory as the
    # approved installation. No shell, args, process terminate or device I/O.
    subprocess.Popen([str(exe)], cwd=exe.parent, shell=False, close_fds=True)


class RestartGate:
    """Warn on consecutive timeouts; optionally relaunch once after natural exit."""

    def __init__(self, settings, probe, *, clock=monotonic, launch=_start_exact):
        self.settings, self.probe, self.clock, self.launch = settings, probe, clock, launch
        self.target = None
        self.hits = 0
        self.absent_since = None
        self.attempted = False

    def poll(self):
        sample = self.probe.sample()
        state = sample["state"]
        result = {"restart": "disabled" if not self.settings.restart_enabled else "armed_after_hang"}
        if state == "unresponsive":
            target = (sample.get("pid"), sample.get("birth"))
            self.hits = self.hits + 1 if self.target == target else 1
            self.target, self.absent_since = target, None
            if self.hits >= HUNG_SAMPLES:
                sample["state"] = "hung"
                result["restart"] = "waiting_for_process_exit" if self.settings.restart_enabled else "disabled"
        elif state == "absent" and self.hits >= HUNG_SAMPLES and self.settings.restart_enabled and not self.attempted:
            at = self.clock()
            if self.absent_since is None:
                self.absent_since = at
            result["restart"] = "waiting_for_confirmed_absence"
            if at - self.absent_since >= RESTART_DELAY:
                self.attempted = True
                if self.target[1] is None:
                    result["restart"] = "identity_unconfirmed"
                else:
                    try:
                        self.launch(self.settings.legacy_exe, self.settings.restart_exe_sha256, self.probe.vacant)
                        result["restart"] = "launched"
                    except (OSError, ValueError):
                        result["restart"] = "blocked"
        else:
            self.target, self.hits, self.absent_since = None, 0, None
        if self.attempted and "restart" in result and result["restart"] in {"waiting_for_process_exit", "armed_after_hang"}:
            result["restart"] = "attempt_used"
        return {**sample, **result}
