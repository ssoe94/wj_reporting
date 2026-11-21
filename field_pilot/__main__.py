"""Local CLI for rollout, one-shot verification and owner-only credential import."""

import argparse
from pathlib import Path
import signal
import sys
from time import monotonic
import webbrowser

from field_agent.config import LanguagePreferences, configure, station_lock

from .runtime import Pilot, load_settings
from .ui import start_ui


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("run", "observe-once", "owner-import", "selftest"))
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--connection", type=Path)
    parser.add_argument("--open-browser", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "selftest":
        import serial
        import sqlite3
        import ssl

        assert hasattr(serial, "Serial") and sys.version_info[:2] == (3, 12)
        with sqlite3.connect(":memory:") as connection:
            assert connection.execute("SELECT 1").fetchone() == (1,)
        assert ssl.create_default_context()
        print("SELFTEST OK")
        return 0
    if args.data_dir is None:
        parser.error("--data-dir is required")
    try:
        root = args.data_dir.resolve()
        if args.command == "owner-import":
            if args.connection is None:
                raise ValueError("--connection is required")
            settings, _ = load_settings(root)
            configure(root, args.connection, expected_station=settings["station_id"])
            print("OWNER CONNECTION SAVED")
            return 0
        if args.connection is not None:
            raise ValueError("Connection import is owner-only")
        with station_lock(root):
            settings, _ = load_settings(root)
            stop_file = root / "stop.request"
            if args.command == "run":
                stop_file.unlink(missing_ok=True)
            pilot = Pilot(root, network=args.command == "run")
            server = None
            try:
                if args.command == "observe-once":
                    pilot.poll_once(refresh_windows=True)
                    print("LOCAL OBSERVATION OK")
                    return 0
                prefs = LanguagePreferences(root)
                if not prefs.persisted:
                    prefs.set(settings["language"])
                server = start_ui(root, prefs, settings["port"])
                pilot.start_sender()
                if args.open_browser:
                    webbrowser.open(f"http://127.0.0.1:{settings['port']}/")
                for signum in (signal.SIGINT, signal.SIGTERM):
                    signal.signal(signum, lambda *_: pilot.stop.set())
                next_poll = 0.0
                while not pilot.stop.is_set() and not stop_file.exists():
                    if monotonic() >= next_poll:
                        pilot.poll_once()
                        next_poll = monotonic() + 10
                    pilot.stop.wait(0.4)
                pilot.log.record("program", "stopped")
            except Exception as exc:
                pilot.log.fault("program", "observer_stopped_with_error", exc)
                raise
            finally:
                if server:
                    server.shutdown()
                    server.server_close()
                pilot.close()
    except Exception as exc:
        print("FIELD PILOT ERROR / 현장 진단 오류 / 现场诊断错误: " + type(exc).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
