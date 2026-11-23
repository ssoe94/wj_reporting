"""Run the read-only companion beside the separate barcode replacement."""

import argparse
import json
import os
from pathlib import Path
import sys

from field_agent.config import configure, station_lock

from .process import WindowsProbe
from .records import parse
from .retention import review
from .runtime import Vision, connection_for
from .settings import SettingsError, load, local_info


def selftest():
    from tkinter import Tcl
    from .window import _TEXT

    observed = parse("2026-01-02 08:00:01 023---执行|相机二运算结果为：NG".encode("gb18030"))
    if (observed is None or observed[1:] != ("2", "ng", "unreported")
            or _TEXT["ko"].keys() != _TEXT["zh"].keys() or not Tcl().eval("info patchlevel")):
        raise ValueError("Vision companion self-test failed")
    print("VISION SELFTEST OK")


def _run(data, settings):
    from tkinter import Tk
    from .window import Window

    with station_lock(data):
        request = data / "stop.request"
        if request.exists():
            local_info(request)
            request.unlink()
        vision = Vision(data, settings, WindowsProbe(settings.legacy_exe))
        try:
            root = Tk()
            Window(root, vision)
            vision.start()
            root.mainloop()
        finally:
            vision.close()


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path)
    command = parser.add_mutually_exclusive_group()
    command.add_argument("--selftest", action="store_true")
    command.add_argument("--check-config", action="store_true")
    command.add_argument("--import-connection", type=Path)
    command.add_argument("--review-retention", action="store_true")
    command.add_argument("--apply-retention", action="store_true")
    args = parser.parse_args(argv)
    if not args.selftest and (args.data_dir is None or not args.data_dir.is_absolute()):
        parser.error("--data-dir must be an absolute path")
    reason = "selftest" if args.selftest else "config_invalid"
    try:
        if args.selftest:
            selftest()
            return 0
        data = args.data_dir
        settings = load(data)
        reason = "connection_invalid" if args.check_config or args.import_connection else "operation_failed"
        if args.check_config:
            connection_for(data, settings)
            print("VISION CONFIG OK")
        elif args.import_connection:
            configure(data, args.import_connection, expected_station=settings.station_id)
            print("VISION CONNECTION IMPORTED")
        elif args.review_retention:
            print(json.dumps(review(settings), sort_keys=True))
        elif os.name != "nt":
            raise ValueError("Live vision observation and maintenance require Windows")
        elif args.apply_retention:
            with station_lock(data):
                probe = WindowsProbe(settings.legacy_exe)
                print(json.dumps(review(settings, apply=True, vacant=probe.vacant), sort_keys=True))
        else:
            _run(data, settings)
    except Exception as exc:
        # Do not expose local filesystem paths or registration settings.
        kind = type(exc).__name__
        if isinstance(exc, SettingsError):
            kind, reason = "ValueError", exc.code
        print(f"VISION ERROR: {kind} {reason}", file=sys.stderr)
        if not (args.selftest or args.check_config or args.import_connection or args.review_retention
                or args.apply_retention):
            from tkinter import Tk, TclError, messagebox
            try:
                root = Tk()
                root.withdraw()
                messagebox.showerror("WJ Vision", "비전 동반 모니터 설정을 확인하세요.\n请检查视觉伴随监控设置。")
                root.destroy()
            except TclError:
                pass
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
