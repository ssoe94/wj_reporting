"""Start the bounded Windows registration and shadow inspection workbench."""

import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import sys
from threading import Event, Thread
from field_replacement.browser import open_local_screen


MEMORY_BYTES = 448 * 1024**2
FIELD_PORT = 8766
ENABLED = ".vision-workbench-enabled"


def _windows_limit():
    import ctypes
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [
            ("per_process_time", ctypes.c_longlong), ("per_job_time", ctypes.c_longlong),
            ("flags", wintypes.DWORD), ("min_working_set", ctypes.c_size_t),
            ("max_working_set", ctypes.c_size_t), ("processes", wintypes.DWORD),
            ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD),
        ]

    class IOCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in
                    ("read", "write", "other", "read_bytes", "write_bytes", "other_bytes")]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("basic", BasicLimits), ("io", IOCounters), ("process_memory", ctypes.c_size_t),
            ("job_memory", ctypes.c_size_t), ("peak_process", ctypes.c_size_t), ("peak_job", ctypes.c_size_t),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)

    def bind(name, result, *parameters):
        function = getattr(kernel, name)
        function.restype, function.argtypes = result, parameters
        return function

    handle, boolean, dword = wintypes.HANDLE, wintypes.BOOL, wintypes.DWORD
    current = bind("GetCurrentProcess", handle)()
    set_priority = bind("SetPriorityClass", boolean, handle, dword)
    create = bind("CreateJobObjectW", handle, ctypes.c_void_p, wintypes.LPCWSTR)
    configure = bind("SetInformationJobObject", boolean, handle, ctypes.c_int, ctypes.c_void_p, dword)
    assign = bind("AssignProcessToJobObject", boolean, handle, handle)
    close = bind("CloseHandle", boolean, handle)
    if not set_priority(current, 0x4000):  # BELOW_NORMAL_PRIORITY_CLASS
        raise ctypes.WinError(ctypes.get_last_error())
    job = create(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        limits = ExtendedLimits()
        # PROCESS_MEMORY caps commit. SILENT_BREAKAWAY leaves Edge outside this job.
        limits.basic.flags = 0x100 | 0x1000
        limits.process_memory = MEMORY_BYTES
        if not configure(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)) or not assign(job, current):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        close(job)


def _configure_threads():
    for key, value in (
        ("OPENBLAS_NUM_THREADS", "1"), ("OMP_NUM_THREADS", "1"), ("OPENCV_FOR_THREADS_NUM", "1"),
        ("OPENCV_IO_MAX_IMAGE_PIXELS", "24000000"), ("OPENCV_IO_MAX_IMAGE_WIDTH", "8192"),
        ("OPENCV_IO_MAX_IMAGE_HEIGHT", "8192"),
    ):
        os.environ[key] = value


def serve_field(data, port, *, open_browser=True):
    from field_agent.config import CONFIG, load_connection, station_lock
    from field_agent.ledger import Ledger
    from field_replacement.common import read_settings
    from field_replacement.vision.settings import VISION_CONFIG, load as load_vision, local_info
    from .onboarding import Registry
    from .picpath import PicPath
    from field_agent.production_context import WJClient
    from .station_context import BarcodeSource, ComparisonJournal, StationContext
    from .web import serve

    data = Path(data).resolve(strict=True)
    switch = data.parent / ENABLED
    blocked = data.parent / ".vision-blocked"
    if not switch.is_file() or blocked.exists():
        raise ValueError("WJ 비전 등록이 비활성 상태입니다 · WJ 视觉登记未启用")
    local_info(switch)
    settings = read_settings(data, "barcode")
    station = settings["station_id"] + "-vision"
    if len(station) > 64:
        raise ValueError("The vision station identifier is too long")
    workspace = data / "vision-universal"
    workspace.mkdir(exist_ok=True)
    local_info(workspace, directory=True)
    comparison = workspace / "comparison-recipes"
    vision_data = data / "vision"
    vision_data.mkdir(exist_ok=True)
    local_info(vision_data, directory=True)
    vision_settings = load_vision(vision_data) if (vision_data / VISION_CONFIG).exists() else None
    if vision_settings is not None and vision_settings.station_id != station:
        raise ValueError("The barcode and companion station identifiers disagree")
    config = vision_settings.legacy_exe.parent / "config.ini" if vision_settings else None
    try:
        picpath = PicPath(config, workspace) if config and config.is_file() else None
    except (OSError, ValueError):
        picpath = None

    client = None
    if (vision_data / CONFIG).is_file():
        try:
            connection = load_connection(vision_data)
            if connection.station_id == station:
                client = WJClient(connection)
        except (OSError, ValueError, KeyError):
            pass
    stop_file = workspace / "stop.request"
    process_done = Event()

    def on_listening(server):
        def watch_stop():
            while not process_done.wait(.5):
                if stop_file.exists() or not switch.exists() or blocked.exists():
                    server.shutdown()
                    return
        Thread(target=watch_stop, daemon=True, name="vision-registration-stop").start()
        if open_browser:
            Thread(target=open_local_screen, args=(server.server_port, workspace / "browser-profile"),
                   daemon=True, name="vision-browser").start()

    with ExitStack() as resources:
        resources.enter_context(station_lock(workspace))
        if stop_file.is_file():
            local_info(stop_file)
            stop_file.unlink()
        ledger_path = vision_data / "vision-events.sqlite3"
        if ledger_path.exists():
            local_info(ledger_path)
            ledger = Ledger(ledger_path, station)
        else:
            with station_lock(vision_data):
                ledger = Ledger(ledger_path, station)
        resources.callback(ledger.close)
        store = Registry(workspace)
        context = StationContext(BarcodeSource(settings["legacy_root"], data), store, ComparisonJournal(ledger), client)
        context.start()
        resources.callback(context.close)
        resources.callback(process_done.set)
        serve(workspace, None, port, comparison if comparison.is_dir() else None, field_mode=True,
              station_context=context, picpath=picpath, default_language=settings["language"],
              on_listening=on_listening)


def serve_managed(data, config_path, port, *, open_browser=False):
    from field_agent.config import station_lock
    from field_agent.ledger import Ledger
    from field_agent.production_context import LocalPlanSource
    from field_agent.protocol import STATION_ID
    from field_pilot.diagnostics import bounded_json
    from field_replacement.common import read_settings
    from field_replacement.vision.settings import VISION_CONFIG, load as load_vision, local_info
    from .onboarding import Registry
    from .picpath import PicPath
    from .station_context import BarcodeSource, ComparisonJournal, StationContext
    from .web import serve

    workspace = data.resolve(strict=True)
    local_info(workspace, directory=True)
    local_info(config_path)
    config = bounded_json(config_path, 8192)
    if (set(config) != {"station_id", "language", "barcode_data", "companion_data"}
            or not STATION_ID.fullmatch(config["station_id"]) or config["language"] not in ("ko", "zh")):
        raise ValueError("Invalid managed vision setup")
    stop_file = workspace / "stop.request"
    if stop_file.exists():
        raise ValueError("Managed vision is stopped")
    barcode = None
    if config["barcode_data"]:
        barcode_data = Path(config["barcode_data"])
        native = read_settings(barcode_data, "barcode")
        barcode = BarcodeSource(native["legacy_root"], barcode_data)
    picpath = None
    if config["companion_data"]:
        companion_data = Path(config["companion_data"])
        if (companion_data / VISION_CONFIG).is_file():
            legacy = load_vision(companion_data).legacy_exe.parent
            if (legacy / "config.ini").is_file():
                picpath = PicPath(legacy / "config.ini", workspace)
    plan = LocalPlanSource(config_path.parent / "wj-station-context.json", config["station_id"])
    done = Event()

    def listen(server):
        def watch():
            while not done.wait(.5):
                if stop_file.exists():
                    server.shutdown()
                    return
        Thread(target=watch, daemon=True, name="managed-vision-stop").start()
        if open_browser:
            Thread(target=open_local_screen, args=(server.server_port, config_path.parent / "vision-browser-profile"),
                   daemon=True, name="vision-browser").start()

    with ExitStack() as resources:
        resources.enter_context(station_lock(workspace))
        ledger = Ledger(workspace / "station-vision-events.sqlite3", config["station_id"])
        resources.callback(ledger.close)
        store = Registry(workspace, field_mode=True)
        context = StationContext(barcode, store, ComparisonJournal(ledger), plan, manual_selection=True)
        context.start()
        resources.callback(context.close)
        resources.callback(done.set)
        comparison = workspace / "comparison-recipes"
        serve(workspace, None, port, comparison if comparison.is_dir() else None, field_mode=True,
              station_context=context, picpath=picpath, default_language=config["language"], on_listening=listen)


def selftest():
    import cv2
    import numpy as np

    from .engine import frame_for
    from field_agent.production_context import CONTEXT_PATH
    from .web_app_adapter import Workbench  # Verify installed imports as well as wheel loading.

    if frame_for(np.zeros((16, 16), dtype=np.uint8), (16, 16)).shape != (16, 16) or not CONTEXT_PATH or Workbench is None:
        raise ValueError("Vision registration self-test failed")
    cv2.setNumThreads(1)
    print("VISION REGISTRATION SELFTEST OK")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--port", type=int, default=FIELD_PORT)
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--managed-setup", type=Path)
    args = parser.parse_args(argv)
    if not args.selftest and (args.data_dir is None or not 1024 <= args.port <= 65535):
        parser.error("Choose a local data directory and port")
    _configure_threads()
    try:
        if args.selftest:
            selftest()
        else:
            if os.name == "nt":
                _windows_limit()
            if args.managed_setup:
                serve_managed(args.data_dir, args.managed_setup, args.port, open_browser=not args.no_browser)
            else:
                serve_field(args.data_dir, args.port, open_browser=not args.no_browser)
    except (OSError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
