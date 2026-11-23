"""Loopback HTTP surface for the production station shell."""

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import urlsplit

from field_replacement.browser import GUARD_CSP


ASSETS = Path(__file__).with_name("web")
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/assets/station.css": ("station.css", "text/css; charset=utf-8"),
    "/assets/station.js": ("station.js", "text/javascript; charset=utf-8"),
}
ACTIONS = frozenset({
    "save_config", "language", "preflight", "start", "stop", "restore_config", "history",
})
MAX_BODY = 128 * 1024


class StationHandler(BaseHTTPRequestHandler):
    server_version = "WJStationLocal"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, *_):
        # Log review belongs to the core. HTTP paths may contain local operation IDs.
        pass

    def _content(self, status, data, mime):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         f"default-src 'none'; script-src 'self' '{GUARD_CSP}'; style-src 'self'; "
                         "img-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
                         "form-action 'self'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, status, value):
        self._content(status, json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                      "application/json; charset=utf-8")

    def _error(self, status, code, detail=None):
        self._json(status, {"error": code, **({"detail": detail} if detail else {})})

    def _valid_host(self):
        port = self.server.server_port
        return self.headers.get("Host") in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def do_GET(self):
        if not self._valid_host():
            self._error(HTTPStatus.FORBIDDEN, "local_only")
            return
        path = urlsplit(self.path).path
        if path in STATIC:
            filename, mime = STATIC[path]
            self._content(HTTPStatus.OK, (ASSETS / filename).read_bytes(), mime)
            return
        if path == "/api/state":
            try:
                self._json(HTTPStatus.OK, self.server.core.state())
            except (OSError, ValueError, RuntimeError):
                self._error(HTTPStatus.SERVICE_UNAVAILABLE, "state_unavailable")
            return
        self._error(HTTPStatus.NOT_FOUND, "route_missing")

    def _read_action(self):
        if self.headers.get_content_type() != "application/json":
            raise ValueError("json_required")
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= MAX_BODY:
            raise ValueError("invalid_body")
        payload = json.loads(self.rfile.read(length))
        if not isinstance(payload, dict):
            raise ValueError("invalid_body")
        action = payload.pop("action", None)
        if not isinstance(action, str) or action not in ACTIONS:
            raise ValueError("action_missing")
        return action, payload

    def do_POST(self):
        host = self.headers.get("Host")
        if (not self._valid_host() or self.headers.get("Origin") != f"http://{host}"
                or self.headers.get("X-WJ-Station") != "1"):
            self._error(HTTPStatus.FORBIDDEN, "local_only")
            return
        if urlsplit(self.path).path != "/api/action":
            self._error(HTTPStatus.NOT_FOUND, "route_missing")
            return
        try:
            action, values = self._read_action()
        except (TimeoutError, ValueError):
            self._error(HTTPStatus.BAD_REQUEST, "invalid_body")
            return
        try:
            result = self.server.core.action(action, values)
            self._json(HTTPStatus.OK, result if result is not None else {})
        except PermissionError:
            self._error(HTTPStatus.FORBIDDEN, "action_denied")
        except (KeyError, ValueError) as exc:
            # Core validation messages contain field names and input rules.
            self._error(HTTPStatus.BAD_REQUEST, "invalid_action", str(exc)[:220])
        except (OSError, RuntimeError):
            self._error(HTTPStatus.SERVICE_UNAVAILABLE, "action_unavailable")


def serve(core, port=8767, *, on_listening=None):
    """Bind IPv4 loopback only and serve the shell without remote controls."""
    with ThreadingHTTPServer(("127.0.0.1", port), StationHandler) as server:
        server.core = core
        if on_listening is not None:
            on_listening(server)
        server.serve_forever()
