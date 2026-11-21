"""Start the barcode scanner only after an explicit local cutover."""

import argparse
from pathlib import Path
import sys
import tkinter as tk
from tkinter import messagebox

from field_agent.barcode_logic import BarcodeRules
from field_agent.config import station_lock
from field_replacement.common import check_legacy_stopped, read_settings, session

from . import app
from .bridge import pending_count
from .install_ports import apply_pending_ports


def selftest():
    interpreter = tk.Tcl()
    if not interpreter.eval("info patchlevel"):
        raise RuntimeError("The Tcl runtime is unavailable")
    # Both production surfaces must be complete in the shipped runtime.
    if app.LANG["ko"].keys() != app.LANG["zh"].keys():
        raise RuntimeError("Barcode language entries differ")
    if app.WORK_TEXT["ko"].keys() != app.WORK_TEXT["zh"].keys():
        raise RuntimeError("Barcode work screen language entries differ")
    if BarcodeRules({}).evaluate("A", "TEST").status != "invalid":
        raise RuntimeError("Barcode rules failed the offline check")
    print("BARCODE SELFTEST OK")


def check_handoff(data):
    settings = read_settings(data, "barcode")
    with station_lock(data):
        check_legacy_stopped("barcode")
        path = Path(settings["legacy_root"]).resolve(strict=True) / "data" / "barcodes.db"
        pending = pending_count(path)
        if pending:
            raise ValueError("Committed events still await transfer to the field ledger")
    print("BARCODE HANDOFF OK")


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--selftest", action="store_true")
    mode.add_argument("--check-handoff", action="store_true")
    args = parser.parse_args(argv)
    if not args.selftest and (args.data_dir is None or not args.data_dir.is_absolute()):
        parser.error("--data-dir must be an absolute path")
    try:
        if args.selftest:
            selftest()
        elif args.check_handoff:
            check_handoff(args.data_dir)
        else:
            with session(args.data_dir, "barcode") as runtime:
                app.initialize(runtime)
                language = app.PREFERENCES.get()
                group = app.select_product_group_startup(language)
                if not group or runtime.stop.is_set():
                    return 0
                runtime.mode = "production"
                check_legacy_stopped("barcode")
                ports = apply_pending_ports(runtime.data, app)
                if ports is not None:
                    runtime.log.record("program", "barcode_install_ports_applied", selected_ports=ports)
                root = tk.Tk()
                barcode = app.BarcodeApp(root, language, group)
                root.mainloop()
                if not barcode.closing:
                    barcode.close()
        return 0
    except Exception as exc:
        print(f"BARCODE ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        if not (args.selftest or args.check_handoff):
            try:
                root = tk._default_root or tk.Tk()
                root.withdraw()
                lang = app.PREFERENCES.get() if app.PREFERENCES else "ko"
                labels = app.LANG[lang]
                messagebox.showerror(labels["error_title"], labels["startup_fault"], parent=root)
                root.destroy()
            except tk.TclError:
                pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
