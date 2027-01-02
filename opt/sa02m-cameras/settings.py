#!/usr/bin/env python3
"""Local panel camera settings on a protected Unix socket."""
from __future__ import annotations

from collections import deque
import hashlib
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import socket
import socketserver
import stat
import subprocess
import sys
import threading
from time import monotonic

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "sa02m-devices")]

import configure
import discover
from registry import Registry, Rejected
from sa02m_devices.websession import (DEFAULT_SESSION_DIR, check_csrf, check_session_store,
                                      csrf_error_body, session_token_from_cookie)

SOCKET_PATH = Path("/run/sa02m-camera-settings/api.sock")
RESOURCE = "/api/cameras/v1/settings"
DISCOVER = "/api/cameras/v1/discover"
GRANT_TTL = 300


PROBE_SOCKET = "/run/sa02m-camera-probe.sock"


def _probe(host):
    # The ARM panel service cannot switch UID. PID 1 starts an unprivileged,
    # single-use worker. The root-only socket carries just a validated IPv4.
    deadline = monotonic() + 12
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as worker:
        worker.settimeout(2)
        worker.connect(PROBE_SOCKET)
        worker.sendall(host.encode("ascii"))
        worker.shutdown(socket.SHUT_WR)
        raw = bytearray()
        while len(raw) <= configure.MAX_BYTES:
            left = deadline - monotonic()
            if left <= 0:
                raise TimeoutError()
            worker.settimeout(left)
            part = worker.recv(4096)
            if not part:
                break
            raw.extend(part)
    if not raw or len(raw) > configure.MAX_BYTES:
        raise ValueError("invalid camera reply")
    return json.loads(raw, object_pairs_hook=configure.unique_object)


class Discoveries:
    """A single server process handles requests serially, including the probe."""

    def __init__(self):
        self.attempts = deque()
        self.entries = {}

    def _purge(self, now):
        while self.attempts and now - self.attempts[0] >= 60:
            self.attempts.popleft()
        self.entries = {key: value for key, value in self.entries.items() if value[0] > now}

    def inspect(self, session, body):
        if not isinstance(body, dict) or set(body) != {"host"} or not discover.validate_host(body["host"]):
            raise Rejected(400, "invalid_host")
        now = monotonic()
        self._purge(now)
        # Global budget, including unsuccessful attempts and new sessions.
        if len(self.attempts) >= 12 or (self.attempts and now - self.attempts[-1] < 2):
            raise Rejected(429, "rate_limited")
        self.attempts.append(now)
        host = body["host"]
        self.entries.pop((session, host), None)
        try:
            result = _probe(host)
        except TimeoutError:
            raise Rejected(504, "timeout") from None
        if result["host"] != host or len(result["profiles"]) > discover.MAX_PATHS:
            raise Rejected(503, "unavailable")
        approved = set()
        for profile in result["profiles"]:
            source = "rtsp://" + host + ":554" + profile["path"]
            if len(source) > 256 or not configure.SOURCE.fullmatch(source):
                raise Rejected(503, "unavailable")
            if profile["supported"] is True and profile["codec"] == "H264":
                approved.add(profile["path"])
        if approved and not result["error"] and (result["recommended"] == "" or result["recommended"] in approved):
            self.entries[(session, host)] = monotonic() + GRANT_TTL, approved
        return result

    def verified(self, session):
        self._purge(monotonic())
        return frozenset((host, path) for (owner, host), (_, paths) in self.entries.items()
                         if owner == session for path in paths)

    def forget_removed(self, removed):
        # A deleted source must not be re-added via a pre-deletion probe.
        for (_, host), (_, paths) in self.entries.items():
            paths.difference_update(path for address, path in removed if address == host)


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
        methods = {RESOURCE: ("GET", "PUT"), DISCOVER: ("POST",)}
        if self.path not in methods:
            raise Rejected(404, "not_found")
        if self.command not in methods[self.path]:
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
        session = hashlib.sha256(session_token_from_cookie(cookie).encode("ascii")).digest()
        discoveries = self.server.discoveries
        if self.path == DISCOVER:
            result = discoveries.inspect(session, body)
            if not check_session_store(cookie, session_dir):
                raise Rejected(401, "unauthorized")
            return 200, result
        result = self.server.registry.request(update=True, body=body, discoveries=discoveries, session=session)
        return 200, result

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


class SessionCheck(BaseHTTPRequestHandler):
    """Only nginx's internal auth subrequest. No video, registry or command access."""

    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(2)

    def do_GET(self):
        cookies = self.headers.get_all("Cookie", [])
        allowed = (self.path == "/_camera_session" and len(cookies) == 1
                   and check_session_store(cookies[0], self.server.session_dir))
        self.send_response(204 if allowed else 401)
        self.send_header("Connection", "close")
        self.end_headers()


class Server(socketserver.UnixStreamServer):
    """One writer at a time. No per-request threads or listening TCP port."""

    def __init__(self, path, registry, session_dir=DEFAULT_SESSION_DIR, handler=Handler):
        self.registry, self.session_dir = registry, session_dir
        self.discoveries = Discoveries()
        super().__init__(str(path), handler)

    def handle_error(self, request, client_address):
        print("camera settings request failed", file=sys.stderr)


def main():
    registry = Registry()
    registry.recover()
    os.umask(0o077)
    auth_path = SOCKET_PATH.with_name("session.sock")
    for path in (SOCKET_PATH, auth_path):
        if path.exists() or path.is_symlink():
            if not stat.S_ISSOCK(path.lstat().st_mode):
                raise RuntimeError("unexpected socket path")
            path.unlink()
    # Keep the per-segment cookie check out of both fcgiwrap and the slow
    # camera discovery queue. Exactly one extra thread, no persistent cache.
    with Server(SOCKET_PATH, registry) as server, Server(auth_path, None, handler=SessionCheck) as auth:
        SOCKET_PATH.chmod(0o660)
        auth_path.chmod(0o660)
        thread = threading.Thread(target=auth.serve_forever, daemon=True)
        thread.start()
        try:
            server.serve_forever()
        finally:
            auth.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
