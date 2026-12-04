"""Open the WJ setup wizard in the interactive Windows session."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import os
from pathlib import Path
from secrets import token_urlsafe
from time import monotonic

from field_agent.config import station_lock
from field_agent.protocol import encode
from field_agent.transport import _unique_object

from .service import Wizard, read_profile


WEB = Path(__file__).with_name("web")
ASSETS = {
    "/wizard.css": ("wizard.css", "text/css; charset=utf-8"),
    "/wizard.js": ("wizard.js", "text/javascript; charset=utf-8"),
}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class LocalServer(ThreadingHTTPServer):
    daemon_threads = False
    timeout = 1

    def __init__(self, wizard):
        self.wizard = wizard
        self.nonce = token_urlsafe(32)
        self.entry = "/open/" + token_urlsafe(32)
        self.last_request = monotonic()
        super().__init__(("127.0.0.1", 0), Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = "http://" + self.host

    def handle_error(self, request, client_address):
        # The traceback and request can include credentials or the capability.
        pass


class Handler(BaseHTTPRequestHandler):
    server_version = "WJ"
    sys_version = ""

    def setup(self):
        self.request.settimeout(8)
        super().setup()

    def log_message(self, format, *args):
        pass

    def _respond(self, code, body=b"", mime="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _local(self):
        return (self.headers.get_all("Host") == [self.server.host]
                and self.headers.get("Sec-Fetch-Site") in {None, "none", "same-origin"})

    def _authorized(self):
        supplied = self.headers.get_all("X-WJ-Wizard")
        return (self._local() and supplied and len(supplied) == 1 and supplied[0].isascii()
                and hmac.compare_digest(self.server.nonce, supplied[0]))

    def do_GET(self):
        if not self._local():
            self._respond(403)
            return
        if self.path == self.server.entry:
            self.server.last_request = monotonic()
            html = (WEB / "index.html").read_text(encoding="utf-8")
            body = html.replace("{{WJ_WIZARD_NONCE}}", self.server.nonce).encode("utf-8")
            self._respond(200, body, "text/html; charset=utf-8")
        elif self.path in ASSETS:
            filename, mime = ASSETS[self.path]
            self._respond(200, (WEB / filename).read_bytes(), mime)
        elif self.path == "/api/state" and self._authorized():
            self.server.last_request = monotonic()
            self._respond(200, encode(self.server.wizard.state()))
        else:
            self._respond(404)

    def do_POST(self):
        if (self.path != "/api/action" or not self._authorized()
                or self.headers.get_all("Origin") != [self.server.origin]
                or self.headers.get_content_type() != "application/json"
                or self.headers.get("Transfer-Encoding") is not None):
            self._respond(403)
            return
        length = self.headers.get_all("Content-Length")
        if not length or len(length) != 1 or not length[0].isascii() or not length[0].isdigit() or len(length[0]) > 4:
            self._respond(400)
            return
        size = int(length[0])
        if not 1 <= size <= 1024:
            self._respond(413)
            return
        try:
            request = json.loads(self.rfile.read(size), object_pairs_hook=_unique_object)
            if not isinstance(request, dict):
                raise ValueError()
        except (ValueError, RecursionError, OSError):
            self._respond(400)
            return
        self.server.last_request = monotonic()
        try:
            result = self.server.wizard.action(request)
        except (OSError, ValueError, RuntimeError, KeyError):
            self._respond(400, encode({"ok": False, "state": None}))
            return
        finally:
            request.clear()
        self.server.last_request = monotonic()
        self._respond(200 if result["state"] is not None else 400, encode(result))


def _alert():
    if os.name == "nt":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, "설정 마법사를 열 수 없습니다. 현장 담당자에게 알려 주세요.\n"
                                        "无法打开设置向导，请联系现场负责人。", "WJ", 0x10)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--state-dir", type=Path)
    parser.add_argument("--smoke-native", action="store_true")
    args = parser.parse_args(argv)
    if args.smoke_native and (args.profile is not None or args.state_dir is not None):
        parser.error("The synthetic smoke test accepts no profile or state directory")
    if not args.smoke_native and (args.profile is None or args.state_dir is None):
        parser.error("Use the installed profile and state directory")
    try:
        if os.name != "nt":
            raise RuntimeError("interactive_windows_required")
        from .native import run_maintenance, smoke

        if args.smoke_native:
            smoke()
            print("WJ_SETUP_NATIVE_SMOKE_OK")
            return 0

        from .windows_launch import _desktop_is_unelevated, open_local_url

        profile = read_profile(args.profile)
        with station_lock(args.state_dir):
            wizard = Wizard(profile, args.state_dir)
            try:
                if wizard.maintenance_only or not _desktop_is_unelevated():
                    wizard.maintenance_only = wizard.manual_launch = True
                    run_maintenance(wizard)
                    return 0
                with LocalServer(wizard) as server:
                    open_local_url(server.origin + server.entry)
                    # The browser offer expires without a console command.
                    while monotonic() - server.last_request < 20 * 60:
                        server.handle_request()
            finally:
                wizard.close()
    except (OSError, ValueError, RuntimeError):
        _alert()
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
