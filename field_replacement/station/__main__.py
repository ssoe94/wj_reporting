"""Start the loopback inspection station or prepare its fallback profile."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Thread

from field_agent.config import station_lock
from field_replacement.browser import browser_info, open_local_screen

from .core import Station
from .processes import load_module_map
from .setup import MODULES, PRESETS, SetupStore
from .web import serve


def selftest():
    from tkinter import Tcl
    from .web import ASSETS, STATIC

    if not all((ASSETS / name).is_file() for name, _ in STATIC.values()):
        raise RuntimeError("Station web assets are missing")
    if not Tcl().eval("info patchlevel"):
        raise RuntimeError("Station Tcl runtime is unavailable")
    print("STATION SELFTEST OK")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("serve")
    run.add_argument("--data-dir", type=Path, required=True)
    run.add_argument("--module-map", type=Path, required=True)
    run.add_argument("--port", type=int, default=8767)
    run.add_argument("--no-browser", action="store_true")
    run.add_argument("--sidecar", action="store_true")
    commands.add_parser("selftest")
    commands.add_parser("browser-info")
    config = commands.add_parser("configure")
    config.add_argument("--data-dir", type=Path, required=True)
    config.add_argument("--station-id", required=True)
    config.add_argument("--preset", choices=PRESETS, required=True)
    config.add_argument("--modules")
    config.add_argument("--language", choices=("ko", "zh"), default="zh")
    args = parser.parse_args(argv)
    if args.command == "selftest":
        return selftest()
    if args.command == "browser-info":
        print(json.dumps(browser_info(), sort_keys=True))
        return 0
    if not args.data_dir.is_absolute():
        parser.error("Use an absolute local data directory")
    directory = args.data_dir.resolve(strict=True)
    with station_lock(directory):
        if args.command == "configure":
            setup = SetupStore(directory, set(MODULES))
            values = {"station_id": args.station_id, "preset": args.preset, "language": args.language,
                      "modules": args.modules.split(",") if args.modules else list(PRESETS[args.preset])}
            setup.put(values, setup.read()["revision"], "owner bootstrap")
            return 0
        if not 1024 <= args.port <= 65535:
            parser.error("Choose a valid loopback port")
        station = Station(directory, load_module_map(args.module_map))
        sidecar = None

        def listened(server):
            nonlocal sidecar
            station.start()
            if args.sidecar:
                isolation = ["-I"] if os.name == "nt" else []
                sidecar = subprocess.Popen(
                    [sys.executable, *isolation, "-B", "-m", "field_replacement.station.sidecar",
                     "--port", str(server.server_port)],
                    stdin=subprocess.DEVNULL,
                )
            if not args.no_browser:
                Thread(target=open_local_screen, args=(server.server_port, directory / "browser-profile"), daemon=True).start()

        try:
            serve(station, args.port, on_listening=listened)
        except KeyboardInterrupt:
            pass
        finally:
            station.close()
            if sidecar is not None and sidecar.poll() is None:
                sidecar.terminate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
