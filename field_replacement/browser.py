"""Open local field screens in an installed, supported Chromium browser."""

from dataclasses import asdict, dataclass
import os
from pathlib import Path
import subprocess


MIN_CHROMIUM = 109
GUARD_CSP = "sha256-5J5TVRrgMSM4FcLhbfOXdbGCS+rWo7JNUVTUF85vh6g="


@dataclass(frozen=True)
class Browser:
    name: str | None = None
    path: str | None = None
    version: str | None = None


def _registry_paths(executable):
    import winreg

    key = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{executable}"
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0, winreg.KEY_READ | view) as opened:
                path, kind = winreg.QueryValueEx(opened, None)
            if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                yield Path(os.path.expandvars(path).strip('"'))
        except OSError:
            continue


def _candidates(executable, product):
    for variable in ("ProgramFiles(x86)", "ProgramW6432", "ProgramFiles", "LOCALAPPDATA"):
        root = os.environ.get(variable)
        if root:
            yield Path(root) / product / "Application" / executable
    yield from _registry_paths(executable)


def _file_version(path):
    import ctypes
    from ctypes import wintypes

    dll = ctypes.WinDLL("version.dll")
    size = dll.GetFileVersionInfoSizeW
    size.argtypes, size.restype = (wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)), wintypes.DWORD
    read = dll.GetFileVersionInfoW
    read.argtypes, read.restype = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p), wintypes.BOOL
    query = dll.VerQueryValueW
    query.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
                      ctypes.POINTER(wintypes.UINT))
    query.restype = wintypes.BOOL
    length = size(path, None)
    if not 0 < length <= 1024 * 1024:
        return None
    version = ctypes.create_string_buffer(length)
    value, size_out = ctypes.c_void_p(), wintypes.UINT()
    if not read(path, 0, length, version) or not query(version, "\\", ctypes.byref(value), ctypes.byref(size_out)):
        return None
    if size_out.value < 16 or not value.value:
        return None
    signature, _, high, low = (wintypes.DWORD * 4).from_address(value.value)
    if signature != 0xFEEF04BD:
        return None
    return f"{high >> 16}.{high & 65535}.{low >> 16}.{low & 65535}"


def find_browser():
    if os.name != "nt":
        return Browser()
    for name, executable, product in (
        ("edge", "msedge.exe", "Microsoft/Edge"), ("chrome", "chrome.exe", "Google/Chrome"),
    ):
        for path in dict.fromkeys(_candidates(executable, product)):
            if (not path.is_absolute() or path.name.casefold() != executable
                    or path.drive.startswith(("\\", "/")) or not path.is_file()):
                continue
            version = _file_version(str(path))
            if version and int(version.partition(".")[0]) >= MIN_CHROMIUM:
                return Browser(name, str(path), version)
    return Browser()


def browser_info():
    return asdict(find_browser())


def _show_address(url):
    from tkinter import TclError, Tk, messagebox

    try:
        root = Tk()
        root.withdraw()
        try:
            messagebox.showinfo("WJ", "Edge 또는 Chrome에서 여세요 · 请使用 Edge 或 Chrome 打开\n\n" + url,
                                parent=root)
        finally:
            root.destroy()
    except TclError:
        print("Edge 또는 Chrome에서 여세요 · 请使用 Edge 或 Chrome 打开", url, flush=True)


def open_local_screen(port, profile, browser=None):
    if os.name != "nt":
        return
    url = f"http://127.0.0.1:{port}/"
    try:
        browser = find_browser() if browser is None else browser
        if browser.path:
            subprocess.Popen(
                [browser.path, f"--app={url}", f"--user-data-dir={profile}",
                 "--no-first-run", "--no-default-browser-check"], stdin=subprocess.DEVNULL,
            )
            return
    except OSError:
        pass
    _show_address(url)
