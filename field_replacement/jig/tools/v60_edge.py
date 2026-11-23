"""Launch and close Windows Edge windows scoped to V60's dedicated profile."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess


def edge_executable():
    for name in ('ProgramFiles(x86)', 'ProgramFiles'):
        base = os.environ.get(name)
        if base:
            edge = Path(base) / 'Microsoft/Edge/Application/msedge.exe'
            if edge.is_file():
                return edge
    raise RuntimeError('Microsoft Edge를 찾을 수 없습니다.')


class EdgeApp:
    def __init__(self, profile, url):
        self.executable = edge_executable()
        self.profile = profile
        self.url = url
        self.opened = False

    def open(self):
        subprocess.Popen([str(self.executable), '--app=' + self.url, '--start-fullscreen',
                          '--no-first-run', '--autoplay-policy=no-user-gesture-required',
                          '--user-data-dir=' + str(self.profile)])
        self.opened = True

    def close(self, log):
        if self.opened:
            count = close_profile_windows(self.profile)
            log(f'Edge profile windows asked to close: {count}')


def windows_args(command):
    parse = ctypes.windll.shell32.CommandLineToArgvW
    parse.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int))
    parse.restype = ctypes.POINTER(wintypes.LPWSTR)
    count = ctypes.c_int()
    values = parse(command, ctypes.byref(count))
    if not values:
        raise OSError('Unable to parse Edge command line')
    free = ctypes.windll.kernel32.LocalFree
    free.argtypes = (ctypes.c_void_p,)
    free.restype = ctypes.c_void_p
    try:
        return values[:count.value]
    finally:
        free(values)


def edge_profile_pids(profile):
    query = (
        '[Console]::OutputEncoding=[Text.Encoding]::UTF8; '
        '$ErrorActionPreference="Stop"; '
        "$rows=Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" "
        '| Select-Object ProcessId,CommandLine; ConvertTo-Json -Compress -InputObject @($rows)'
    )
    result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', query],
                            check=True, capture_output=True, encoding='utf-8-sig',
                            creationflags=subprocess.CREATE_NO_WINDOW, timeout=8)
    profile_arg = '--user-data-dir=' + os.path.normcase(str(profile))
    owners = set()
    for row in json.loads(result.stdout):
        if row['CommandLine']:
            args = windows_args(row['CommandLine'])
            if not any(arg.startswith('--type=') for arg in args) and profile_arg in map(os.path.normcase, args):
                owners.add(row['ProcessId'])
    return owners


def close_profile_windows(profile):
    owners = edge_profile_pids(profile)
    if not owners:
        return 0
    user = ctypes.WinDLL('user32', use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows.argtypes = (callback_type, wintypes.LPARAM)
    user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user.IsWindowVisible.argtypes = (wintypes.HWND,)
    user.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    closed = 0

    @callback_type
    def close_if_owned(hwnd, _):
        nonlocal closed
        pid = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in owners and user.IsWindowVisible(hwnd):
            name = ctypes.create_unicode_buffer(64)
            user.GetClassNameW(hwnd, name, len(name))
            if name.value == 'Chrome_WidgetWin_1' and user.PostMessageW(hwnd, 0x0010, 0, 0):
                closed += 1
        return True

    if not user.EnumWindows(close_if_owned, 0):
        raise ctypes.WinError(ctypes.get_last_error())
    return closed
