"""Start the local wizard page through the non-elevated Windows desktop."""

import ctypes
from ctypes import wintypes
from pathlib import Path
import re
import subprocess


def _desktop_is_unelevated():
    user = ctypes.WinDLL("user32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    security = ctypes.WinDLL("advapi32", use_last_error=True)
    user.GetShellWindow.argtypes = []
    user.GetShellWindow.restype = wintypes.HWND
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowThreadProcessId.restype = wintypes.DWORD
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    security.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    security.OpenProcessToken.restype = wintypes.BOOL
    security.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    ]
    security.GetTokenInformation.restype = wintypes.BOOL

    desktop = user.GetShellWindow()
    process_id = wintypes.DWORD()
    if not desktop or not user.GetWindowThreadProcessId(desktop, ctypes.byref(process_id)):
        return False
    process = kernel.OpenProcess(0x1000, False, process_id)
    if not process:
        return False
    token = wintypes.HANDLE()
    try:
        if not security.OpenProcessToken(process, 0x0008, ctypes.byref(token)):
            return False
        try:
            elevation, size = wintypes.DWORD(), wintypes.DWORD()
            return bool(security.GetTokenInformation(
                token, 20, ctypes.byref(elevation), ctypes.sizeof(elevation), ctypes.byref(size),
            )) and elevation.value == 0
        finally:
            kernel.CloseHandle(token)
    finally:
        kernel.CloseHandle(process)


def _ask_explorer(mode, target):
    if not _desktop_is_unelevated():
        raise RuntimeError("An unelevated Windows desktop is required")
    buffer = ctypes.create_unicode_buffer(512)
    if not 0 < ctypes.windll.kernel32.GetSystemDirectoryW(buffer, len(buffer)) < len(buffer):
        raise RuntimeError("Windows system directory unavailable")
    executable = Path(buffer.value) / "WindowsPowerShell/v1.0/powershell.exe"
    root = Path(__file__).resolve().parents[2]
    try:
        subprocess.run(
            [str(executable), "-NoProfile", "-NonInteractive", "-Sta", "-ExecutionPolicy", "Bypass",
             "-File", str(root / "open-browser.ps1")],
            input=f"{mode}\n{target}\n".encode("utf-8"), cwd=root, capture_output=True, check=True,
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=20,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        raise RuntimeError("Windows Explorer could not open the requested target") from None


def open_local_url(url):
    if "\n" in url or "\r" in url:
        raise ValueError("Invalid loopback URL")
    _ask_explorer("url", url)


def open_local_app(target):
    target = Path(target)
    if (not target.is_absolute() or not re.fullmatch(r"[A-Za-z]:", target.drive)
            or (target.suffix.casefold() != ".exe" and target.name.casefold() != "start-station.cmd")
            or str(target.resolve(strict=True)).casefold() != str(target).casefold()
            or not target.is_file() or "\n" in str(target) or "\r" in str(target)):
        raise ValueError("Invalid operator app target")
    _ask_explorer("app", str(target))
