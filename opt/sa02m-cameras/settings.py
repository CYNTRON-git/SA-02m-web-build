#!/usr/bin/env python3
"""Local panel camera settings on a protected Unix socket."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import socketserver
import stat
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "sa02m-devices")]

import configure
from registry import Registry, Rejected
from sa02m_devices.websession import DEFAULT_SESSION_DIR, check_csrf, check_session_store, csrf_error_body

SOCKET_PATH = Path("/run/sa02m-camera-settings/api.sock")
RESOURCE = "/api/cameras/v1/settings"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Do not log requests, settings, or session identifiers.

    def setup(self):
        super().setup()
        self.connection.settimeout(4)

    def _body(self):
        if self.headers.get_all("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) > 1:
            raise Rejected(400, "invalid_request")
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise Rejected(400, "invalid_request") from exc
        if size < 1 or size > configure.MAX_BYTES:
            raise Rejected(413, "invalid_size")
        if self.headers.get_content_type() != "application/json":
            raise Rejected(415, "json_required")
        body = self.rfile.read(size)
        if len(body) != size:
            raise Rejected(400, "invalid_request")
        try:
            return json.loads(body.decode("utf-8"), object_pairs_hook=configure.unique_object)
        except (ValueError, RecursionError) as exc:
            raise Rejected(400, "invalid_json") from exc

    def _request(self):
        if self.path != RESOURCE:
            raise Rejected(404, "not_found")
        if self.command not in ("GET", "PUT"):
            raise Rejected(405, "method_not_allowed")
        session_dir = self.server.session_dir
        cookie = self.headers.get("Cookie")
        if len(self.headers.get_all("Cookie", [])) != 1 or not check_session_store(cookie, session_dir):
            raise Rejected(401, "unauthorized")
        if self.command == "GET":
            return 200, self.server.registry.request()
        valid, reason = check_csrf(cookie, self.headers.get("X-SA02M-CSRF"), session_dir)
        if not valid:
            return 200, csrf_error_body(reason)  # app.js refreshes the CSRF token exactly once.
        if len(self.headers.get_all("X-SA02M-CSRF", [])) != 1:
            raise Rejected(400, "invalid_request")
        body = self._body()
        if not check_session_store(cookie, session_dir):
            raise Rejected(401, "unauthorized")
        return 200, self.server.registry.request(update=True, body=body)

    def _serve(self):
        try:
            status, result = self._request()
        except Rejected as exc:
            status, result = exc.status, {"error": exc.code}
        except (OSError, ValueError, KeyError, IndexError, TypeError, RecursionError, subprocess.SubprocessError):
            status, result = 503, {"error": "unavailable"}
        raw = json.dumps(result, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(raw)
        self.close_connection = True

    do_GET = do_PUT = do_POST = do_DELETE = do_HEAD = do_OPTIONS = _serve


class Server(socketserver.UnixStreamServer):
    """One writer at a time. No per-request threads or listening TCP port."""

    def __init__(self, path, registry, session_dir=DEFAULT_SESSION_DIR):
        self.registry, self.session_dir = registry, session_dir
        super().__init__(str(path), Handler)

    def handle_error(self, request, client_address):
        print("camera settings request failed", file=sys.stderr)


def main():
    registry = Registry()
    registry.recover()
    os.umask(0o077)
    if SOCKET_PATH.exists() or SOCKET_PATH.is_symlink():
        if not stat.S_ISSOCK(SOCKET_PATH.lstat().st_mode):
            raise RuntimeError("unexpected socket path")
        SOCKET_PATH.unlink()
    with Server(SOCKET_PATH, registry) as server:
        # RuntimeDirectory and the process are root:www-data. Only nginx and
        # the local panel group can reach this additional authentication gate.
        SOCKET_PATH.chmod(0o660)
        server.serve_forever()


if __name__ == "__main__":
    main()
