"""Loopback-only browser workbench for model registration and saved-image inspection."""

import argparse
import base64
import binascii
from dataclasses import dataclass
from getpass import getpass
from hashlib import pbkdf2_hmac
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import os
from pathlib import Path
import secrets
from socket import gethostname
from time import time
from urllib.parse import parse_qs, urlsplit

from field_agent.config import LanguagePreferences

from field_replacement.browser import GUARD_CSP

from .recipe import RecipeError, identifier


COOKIE = "wj_vision_session"
SESSION_SECONDS = 8 * 60 * 60
MAX_IMAGE = 12 * 1024 * 1024
MAX_JSON = 18 * 1024 * 1024
PBKDF_ROUNDS = 310_000
ROLES = {"operator", "engineer", "quality"}
ENGINEERING = {"engineer", "quality"}
ACTION_ROLES = {
    **{op: ENGINEERING for op in ("register", "clone", "plan", "add_sample", "save_regions", "teach", "validate")},
    **{op: {"quality"} for op in ("approve", "apply", "rollback")},
    **{op: ROLES for op in ("inspect", "feedback")},
    "acknowledge_wj": ROLES,
    "confirm_plan_binding": {"quality"},
    **{f"interview_{op}": ENGINEERING for op in (
        "list", "new", "state", "answer", "back", "continue", "review", "prepare", "sample",
        "suggest", "position", "undo_position", "teach", "more", "validate", "edit",
        "similar", "new_similar",
    )},
    "interview_activate": {"quality"},
    "interview_rollback": {"quality"},
    "interview_aliases": ENGINEERING,
    "interview_alias_save": ENGINEERING,
}
ASSETS = Path(__file__).with_name("web")
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/assets/app.css": ("app.css", "text/css; charset=utf-8"),
    "/assets/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/interview": ("interview.html", "text/html; charset=utf-8"),
    "/assets/interview.css": ("interview.css", "text/css; charset=utf-8"),
    "/assets/interview.js": ("interview.js", "text/javascript; charset=utf-8"),
}


def _password(password, salt):
    return pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF_ROUNDS)


def _token_bytes(value):
    return base64.urlsafe_b64decode(value.encode("ascii") + b"=" * (-len(value) % 4))


def _token_text(value):
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def add_account(path, username, role, password):
    """Add or rotate one local account with a salted password verifier."""
    path = Path(path)
    identifier(username, "account name")
    if role not in ROLES or not 10 <= len(password) <= 256:
        raise RecipeError("Choose an allowed role and a password of 10 to 256 characters")
    users = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    salt = secrets.token_bytes(16)
    users[username] = {"role": role, "salt": salt.hex(), "digest": _password(password, salt).hex()}
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(users, stream, indent=2)
    os.replace(tmp, path)


@dataclass(frozen=True)
class Identity:
    actor: str
    role: str
    confirmed_name: str = ""
    pc_name: str = ""

    def public(self):
        result = {"actor": self.actor, "role": self.role}
        if self.role == "field":
            result["pc_name"] = self.pc_name
        return result


class Auth:
    def __init__(self, account_file):
        raw = json.loads(Path(account_file).read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or not raw:
            raise RecipeError("Provision at least one local account")
        self.users = {}
        for name, values in raw.items():
            identifier(name, "account name")
            role, salt, digest = values["role"], bytes.fromhex(values["salt"]), bytes.fromhex(values["digest"])
            if role not in ROLES or len(salt) != 16 or len(digest) != 32:
                raise RecipeError("Invalid local account verifier")
            self.users[name] = role, salt, digest
        self.secret = secrets.token_bytes(32)
        self.fake_salt = secrets.token_bytes(16)

    def login(self, actor, password):
        if not isinstance(actor, str) or not isinstance(password, str) or len(password) > 256:
            return None
        entry = self.users.get(actor)
        salt = entry[1] if entry else self.fake_salt
        candidate = _password(password, salt)
        if entry and hmac.compare_digest(candidate, entry[2]):
            return Identity(actor, entry[0])
        return None

    def cookie(self, identity, *, expire=False):
        jar = SimpleCookie()
        if expire:
            jar[COOKIE] = ""
            jar[COOKIE]["max-age"] = 0
        else:
            payload = json.dumps([identity.actor, int(time()) + SESSION_SECONDS], separators=(",", ":")).encode()
            signature = hmac.digest(self.secret, payload, "sha256")
            jar[COOKIE] = f"{_token_text(payload)}.{_token_text(signature)}"
            jar[COOKIE]["max-age"] = SESSION_SECONDS
        jar[COOKIE]["httponly"] = True
        jar[COOKIE]["samesite"] = "Strict"
        jar[COOKIE]["path"] = "/"
        return jar[COOKIE].OutputString()

    def identify(self, header):
        try:
            jar = SimpleCookie(header)
            token = jar[COOKIE].value
            if len(token) > 512:
                return None
            raw, sig = token.split(".", 1)
            payload, signature = _token_bytes(raw), _token_bytes(sig)
            if not hmac.compare_digest(signature, hmac.digest(self.secret, payload, "sha256")):
                return None
            actor, expiry = json.loads(payload)
            entry = self.users.get(actor)
            if entry and type(expiry) is int and expiry >= time():
                return Identity(actor, entry[0])
        except (KeyError, ValueError, TypeError, CookieError, UnicodeError, binascii.Error):
            pass
        return None


def uploaded_image(values):
    data = values.get("image_b64")
    if not isinstance(data, str) or len(data) > MAX_IMAGE * 4 // 3 + 8:
        raise RecipeError("Choose a BMP, PNG or JPEG image under 12 MB")
    try:
        content = base64.b64decode(data, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise RecipeError("Invalid uploaded image") from exc
    if not content or len(content) > MAX_IMAGE:
        raise RecipeError("Choose a BMP, PNG or JPEG image under 12 MB")
    return content


def _query(uri):
    query = parse_qs(uri.query, keep_blank_values=True, max_num_fields=20)
    if any(len(values) != 1 for values in query.values()):
        raise RecipeError("Repeated query key")
    return {key: values[0] for key, values in query.items()}


class Handler(BaseHTTPRequestHandler):
    server_version = "WJVisionLocal"

    def _send(self, status, content, mime, cookie=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         f"default-src 'none'; script-src 'self' '{GUARD_CSP}'; style-src 'self' 'unsafe-inline'; "
                         "img-src 'self'; connect-src 'self'; frame-ancestors 'none'; form-action 'self'")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(content)

    def _json(self, status, payload, cookie=None):
        content = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self._send(status, content, "application/json; charset=utf-8", cookie)

    def _error(self, status, message):
        self._json(status, {"error": message})

    def _safe_host(self):
        host = self.headers.get("Host", "")
        port = self.server.server_port
        return host in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def _identity(self):
        field = getattr(self.server, "field_identity", None)
        if field is not None:
            return field
        identity = self.server.auth.identify(self.headers.get("Cookie", ""))
        if identity is None:
            self._error(HTTPStatus.UNAUTHORIZED, "Sign in with a local account")
        return identity

    def _post_body(self):
        if self.headers.get_content_type() != "application/json":
            raise RecipeError("Use a JSON request")
        length = int(self.headers.get("Content-Length", "0"))
        if not (0 < length <= MAX_JSON):
            raise RecipeError("Request size is invalid")
        raw = self.rfile.read(length)
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise RecipeError("Expected JSON object")
        return payload

    def do_GET(self):
        if not self._safe_host():
            self._error(HTTPStatus.FORBIDDEN, "Use the local workbench address")
            return
        uri = urlsplit(self.path)
        if uri.path in STATIC:
            asset, mime = STATIC[uri.path]
            self._send(HTTPStatus.OK, (ASSETS / asset).read_bytes(), mime)
            return
        if uri.path == "/api/preferences":
            self._json(HTTPStatus.OK, {"language": self.server.preferences.get()})
            return
        if uri.path not in {"/api/session", "/api/state", "/api/sample-image", "/api/station-context", "/api/picpath"}:
            self._error(HTTPStatus.NOT_FOUND, "Page not found")
            return
        identity = self._identity()
        if identity is None:
            return
        try:
            if uri.path == "/api/session":
                self._json(HTTPStatus.OK, identity.public())
            elif uri.path == "/api/state":
                self._json(HTTPStatus.OK, self.server.application.state(identity, _query(uri)))
            elif uri.path == "/api/station-context":
                self._json(HTTPStatus.OK, self.server.application.current_station())
            elif uri.path == "/api/picpath" and identity.role in ENGINEERING | {"field"}:
                self._json(HTTPStatus.OK, self.server.application.picpath_images())
            elif uri.path == "/api/sample-image" and identity.role in ENGINEERING | {"field"}:
                content, mime = self.server.application.sample_image(identity, _query(uri))
                self._send(HTTPStatus.OK, content, mime)
            else:
                self._error(HTTPStatus.FORBIDDEN, "Engineering access is required")
        except PermissionError as exc:
            self._error(HTTPStatus.FORBIDDEN, str(exc))
        except (KeyError, ValueError, FileNotFoundError) as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))

    def do_POST(self):
        if not self._safe_host() or self.headers.get("Origin") != f"http://{self.headers.get('Host')}":
            self._error(HTTPStatus.FORBIDDEN, "Use the local workbench address")
            return
        path = urlsplit(self.path).path
        if path not in {"/api/login", "/api/logout", "/api/action", "/api/preferences"}:
            self._error(HTTPStatus.NOT_FOUND, "Operation not found")
            return
        try:
            values = self._post_body()
            if path == "/api/preferences":
                self.server.preferences.set(values.get("language"))
                self._json(HTTPStatus.OK, {"language": self.server.preferences.get()})
                return
            if getattr(self.server, "field_identity", None) is not None and path in {"/api/login", "/api/logout"}:
                self._error(HTTPStatus.NOT_FOUND, "Field mode has no account login")
                return
            if path == "/api/login":
                identity = self.server.auth.login(values.get("username"), values.get("password"))
                if identity is None:
                    self._error(HTTPStatus.UNAUTHORIZED, "Invalid local account or password")
                    return
                self._json(HTTPStatus.OK, identity.public(), self.server.auth.cookie(identity))
                return
            identity = self._identity()
            if identity is None:
                return
            if path == "/api/logout":
                self._json(HTTPStatus.OK, {}, self.server.auth.cookie(identity, expire=True))
                return
            action = values.get("action")
            allowed = ACTION_ROLES.get(action, ()) if isinstance(action, str) else ()
            if not allowed or (identity.role not in allowed and identity.role != "field"):
                self._error(HTTPStatus.FORBIDDEN, "This operation requires a different role")
                return
            self._json(HTTPStatus.OK, self.server.application.action(identity, values))
        except PermissionError as exc:
            self._error(HTTPStatus.FORBIDDEN, str(exc))
        except (KeyError, ValueError, FileNotFoundError) as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))

    def log_message(self, format, *args):
        """Avoid logging sample IDs, query strings, and names."""


def serve(workspace, accounts, port, comparison_root=None, *, field_mode=False,
          station_context=None, picpath=None, default_language="ko", on_listening=None,
          interview_replay_workspace=None):
    import cv2
    from .web_app_adapter import Workbench

    cv2.setNumThreads(1)
    auth = None if field_mode else Auth(accounts)
    application = Workbench(workspace, comparison_root, field_mode=field_mode,
                            station_context=station_context, picpath=picpath,
                            interview_replay_workspace=interview_replay_workspace)
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        server.auth = auth
        server.field_identity = Identity("local-pc", "field", pc_name=gethostname()) if field_mode else None
        server.application = application
        server.preferences = LanguagePreferences(workspace)
        if not server.preferences.persisted and default_language != server.preferences.get():
            server.preferences.set(default_language)
        print(f"http://127.0.0.1:{server.server_port}", flush=True)
        if on_listening is not None:
            on_listening(server)
        server.serve_forever()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    local = commands.add_parser("serve", help="Open the workbench on this computer only")
    local.add_argument("--workspace", type=Path, required=True)
    access = local.add_mutually_exclusive_group(required=True)
    access.add_argument("--accounts", type=Path)
    access.add_argument("--field-mode", action="store_true", help="Allow confirmation from this PC without an account")
    local.add_argument("--comparison-root", type=Path, help="Local directory of read-only comparison bundles")
    local.add_argument("--interview-replay-workspace", type=Path, help="Local USB replay evidence for the 65 comparison")
    local.add_argument("--port", type=int, default=8765)
    local.add_argument("--lang", choices=("ko", "zh"), default="ko")
    account = commands.add_parser("account", help="Provision a local password verifier")
    account.add_argument("--accounts", type=Path, required=True)
    account.add_argument("--username", required=True)
    account.add_argument("--role", choices=sorted(ROLES), required=True)
    args = parser.parse_args()
    if args.command == "serve":
        try:
            serve(args.workspace, args.accounts, args.port, args.comparison_root,
                  field_mode=args.field_mode, default_language=args.lang,
                  interview_replay_workspace=args.interview_replay_workspace)
        except KeyboardInterrupt:
            return
    else:
        first = getpass("Local password: ")
        if first != getpass("Repeat local password: "):
            parser.error("Passwords differ")
        add_account(args.accounts, args.username, args.role, first)


if __name__ == "__main__":
    main()
