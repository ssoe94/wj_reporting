"""Entry point for the operator's elevated Windows desktop shortcut."""

import ctypes
import os
from pathlib import Path
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parent
ERROR_TITLE = "WJ 현장 설정 · WJ 现场设置"


def verify_operator(*, elevated=True):
    kernel = ctypes.windll.kernel32
    session = ctypes.c_uint32()
    if (not kernel.ProcessIdToSessionId(os.getpid(), ctypes.byref(session))
            or session.value == 0 or session.value != kernel.WTSGetActiveConsoleSessionId()
            or (elevated and not ctypes.windll.shell32.IsUserAnAdmin())):
        raise RuntimeError("Interactive elevated operator session required")
    system = ctypes.create_unicode_buffer(512)
    if not 0 < kernel.GetSystemDirectoryW(system, len(system)) < len(system):
        raise RuntimeError("Windows system directory unavailable")
    result = subprocess.run(
        [str(Path(system.value) / "whoami.exe"), "/user", "/fo", "csv", "/nh"],
        check=True, capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    identities = re.findall(rb'"(S-1-(?:[0-9]+-)+[0-9]+)"', result.stdout)
    if identities != [(ROOT / "operator.sid").read_bytes().strip()]:
        raise RuntimeError("Windows account differs from the installed operator")


def launch():
    smoke_only = sys.argv[1:] == ["--smoke-native"]
    try:
        if sys.argv[1:] and not smoke_only:
            raise ValueError("Unsupported launcher arguments")
        verify_operator(elevated=not smoke_only)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        ctypes.windll.user32.MessageBoxW(
            None,
            "설치할 때 지정한 Windows 작업자 계정의 바탕화면에서 아이콘을 열고 UAC에 동의해 주세요.\n"
            "请在安装时指定的 Windows 操作员桌面打开图标，并同意 UAC 提示。",
            ERROR_TITLE, 0x10,
        )
        return 1
    sys.path.insert(0, str(ROOT))
    try:
        from field_replacement.setup_wizard.__main__ import main

        if smoke_only:
            return main(["--smoke-native"])
        return main(["--profile", str(ROOT / "profile.json"), "--state-dir", str(ROOT / "state")])
    except Exception:
        ctypes.windll.user32.MessageBoxW(
            None,
            "마법사를 시작할 수 없습니다. Windows 기본 브라우저와 설치 상태를 담당자에게 확인해 주세요.\n"
            "无法启动向导。请让负责人检查 Windows 默认浏览器和安装状态。",
            ERROR_TITLE, 0x10,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(launch())
