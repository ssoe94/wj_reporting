"""Toggle fullscreen only on the foreground V60 Edge profile window."""
import ctypes
from ctypes import wintypes as win
import subprocess
import time

from .v60_edge import edge_profile_pids

VK_F11 = 0x7A
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
MONITOR_DEFAULTTONEAREST = 2


class MonitorInfo(ctypes.Structure):
    _fields_ = [('size', win.DWORD), ('monitor', win.RECT), ('work', win.RECT), ('flags', win.DWORD)]


def fullscreen(user, hwnd):
    info = MonitorInfo(size=ctypes.sizeof(MonitorInfo))
    monitor = user.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    rect = win.RECT()
    if not monitor or not user.GetMonitorInfoW(monitor, ctypes.byref(info)) or not user.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise ctypes.WinError(ctypes.get_last_error())
    return all(abs(getattr(rect, field) - getattr(info.monitor, field)) <= 2
               for field in ('left', 'top', 'right', 'bottom'))


def toggle_fullscreen(profile):
    try:
        owners = edge_profile_pids(profile)
    except subprocess.SubprocessError as exc:
        raise RuntimeError('Edge profile lookup failed') from exc
    user = ctypes.WinDLL('user32', use_last_error=True)
    user.GetForegroundWindow.restype = win.HWND
    user.GetWindowThreadProcessId.argtypes = (win.HWND, ctypes.POINTER(win.DWORD))
    user.GetClassNameW.argtypes = (win.HWND, win.LPWSTR, ctypes.c_int)
    user.MonitorFromWindow.argtypes = (win.HWND, win.DWORD)
    user.MonitorFromWindow.restype = win.HMONITOR
    user.GetMonitorInfoW.argtypes = (win.HMONITOR, ctypes.POINTER(MonitorInfo))
    user.GetWindowRect.argtypes = (win.HWND, ctypes.POINTER(win.RECT))
    user.PostMessageW.argtypes = (win.HWND, win.UINT, win.WPARAM, win.LPARAM)
    hwnd = user.GetForegroundWindow()
    owner = win.DWORD()
    name = ctypes.create_unicode_buffer(64)
    if (not hwnd or not user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            or owner.value not in owners or not user.GetClassNameW(hwnd, name, len(name))
            or name.value != 'Chrome_WidgetWin_1'):
        raise RuntimeError('The foreground window does not belong to the V60 Edge profile')
    before = fullscreen(user, hwnd)
    scan = user.MapVirtualKeyW(VK_F11, 0) << 16
    if not user.PostMessageW(hwnd, WM_KEYDOWN, VK_F11, scan | 1):
        raise ctypes.WinError(ctypes.get_last_error())
    if not user.PostMessageW(hwnd, WM_KEYUP, VK_F11, scan | 1 | (3 << 30)):
        raise ctypes.WinError(ctypes.get_last_error())
    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        if fullscreen(user, hwnd) != before:
            return not before
        time.sleep(.05)
    raise RuntimeError('Edge did not change fullscreen state')
