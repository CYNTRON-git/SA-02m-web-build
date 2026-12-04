# -*- coding: utf-8 -*-
"""
HTTP-сервис демона (stdlib http.server поверх unix-socket).

Слушает unix-socket (по умолчанию /run/sa02m-flasher/flasher.sock). Маршруты:
    GET  /ports                       — список COM-портов (конфиг + занятость). ?quick=1 — только пути/exists, без fuser и опроса systemd
    GET  /firmware                    — статус репозитория + список прошивок
    POST /firmware/refresh            — обновить манифест (JSON: {"download": bool, "keep_current": {"app": "...", "bootloader": "..."}})
    POST /firmware/upload             — multipart/form-data: file=<бинарь>
    POST /firmware/clear              — удалить все скачанные образы из локального кеша
    POST /scan                        — начать сканирование (JSON: port, mode, baudrates[], parity, stopbits, addr_min, addr_max)
    POST /flash                       — начать прошивку одного устройства
    POST /flash_batch                 — пакетная прошивка нескольких устройств
    POST /cancel                      — {job_id}: отменить задачу
    GET  /jobs                        — список последних задач (snapshot)
    GET  /jobs/<id>                   — снэпшот задачи
    GET  /jobs/<id>/events            — SSE-стрим событий
    GET  /status                      — активные задачи, poll_locked
    GET  /health                      — {"ok": true, "version": "...", "poll_locked": bool} (БЕЗ авторизации)

Every POST route additionally needs the panel's X-SA02M-CSRF token (1.0.6.65,
docs/decisions/selective-csrf-policy.md «Демоны»); a refusal is HTTP 200 +
{"ok":false,"error":"csrf","error_code":"E_CSRF","reason":…} — the CGI layer's
body, so the panel's one reaction covers both layers. GET routes: session only.
"""
from __future__ import annotations

import argparse
import grp
import io
import json
import logging
import os
import re
import signal
import socket
import socketserver
import stat
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from . import __version__
from . import mplc_lease
from .auth import check_csrf, check_internal_token, check_session_store, csrf_error_body
from .config import FlasherConfig, load_config
from .firmware_repo import FirmwareRepo
from .jobs import Job, JobKind, JobManager, JobState, format_sse
from .mplc_lease import port_lease, port_occupants, port_poll_service_labels
from .multipart_upload import read_file_field
from . import device_config, runner


_UNIT_UI_ALIASES = {
    "mplc": "MPLC4",
    "mplc4": "MPLC4",
    "vplc": "vPLC",
    "sa02m-vplc": "vPLC",
    "sa02m-modbus-mqtt": "MQTT",
    "modbus-mqtt": "MQTT",
}


def _unit_display_name(unit: Optional[str]) -> str:
    """Короткое имя для UI: mplc4 → MPLC4, sa02m-modbus-mqtt → MQTT."""
    if not unit:
        return ""
    s = str(unit).strip()
    for suf in (".service", ".socket"):
        if s.endswith(suf):
            s = s[: -len(suf)]
    return _UNIT_UI_ALIASES.get(s.lower(), s) if s else ""

log = logging.getLogger("sa02m_flasher.service")

_config_port_locks: Dict[str, threading.Lock] = {}
_config_port_locks_guard = threading.Lock()


def _device_config_port_lock(port: str) -> threading.Lock:
    with _config_port_locks_guard:
        lock = _config_port_locks.get(port)
        if lock is None:
            lock = threading.Lock()
            _config_port_locks[port] = lock
        return lock


# ─── Unix-socket HTTP server ──────────────────────────────────────────────────


class UnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    """HTTP-сервер поверх AF_UNIX. Почему не http.server.HTTPServer: нужен AF_UNIX, а не AF_INET."""
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, socket_path: str, handler_cls, context: "ServiceContext") -> None:
        self.socket_path = socket_path
        self.context = context
        Path(socket_path).parent.mkdir(parents=True, exist_ok=True)
        try:
            os.unlink(socket_path)
        except FileNotFoundError:
            pass
        super().__init__(socket_path, handler_cls)
        try:
            os.chown(socket_path, -1, grp.getgrnam("www-data").gr_gid)
        except KeyError:
            log.warning("Группа www-data не найдена, сокет останется в группе процесса")
        except OSError:
            log.exception("Не удалось сменить группу сокета %s на www-data", socket_path)
        # Права на сокет: владелец — демон, группа www-data, mode 0660.
        try:
            os.chmod(socket_path, stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IWGRP)
        except OSError:
            log.exception("Не удалось выставить права на сокет %s", socket_path)

    def get_request(self) -> Tuple[Any, Any]:
        sock, _ = self.socket.accept()
        return sock, ("unix", 0)

    def shutdown_server(self) -> None:
        try:
            self.shutdown()
            self.server_close()
        finally:
            try:
                os.unlink(self.socket_path)
            except FileNotFoundError:
                pass


# ─── Контекст: разделяемые объекты между handler'ами ─────────────────────────


class ServiceContext:
    def __init__(self, cfg: FlasherConfig) -> None:
        self.cfg = cfg
        self.jobs = JobManager(events_log_path=cfg.log_dir / "events.log")
        self.repo = FirmwareRepo(
            cache_dir=cfg.cache_dir,
            manifest_url=cfg.manifest_url,
            firmware_base_url=cfg.firmware_base_url,
        )
        # Первый refresh — в фоне, чтобы не задерживать старт сервиса.
        t = threading.Thread(target=self._initial_refresh, daemon=True, name="repo-initial-refresh")
        t.start()

    def _initial_refresh(self) -> None:
        try:
            self.repo.refresh(download=False)
        except Exception:
            log.exception("Начальный refresh манифеста не удался")


# ─── Вспомогательные функции HTTP ─────────────────────────────────────────────


def _send_json(handler: BaseHTTPRequestHandler, data: Any, *, status: int = 200) -> None:
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=UTF-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def _send_error(handler: BaseHTTPRequestHandler, status: int, message: str) -> None:
    _send_json(handler, {"error": message}, status=status)


def _discard_body(handler: BaseHTTPRequestHandler, cap: int = 16 * 1024 * 1024) -> None:
    """Drain an unread request body before an early answer (the CSRF refusal).

    Closing a socket with unread inbound data sends a TCP RST, which can discard
    the queued response on the client side (nginx logs «upstream prematurely
    closed» and answers 502 instead of our body; reproduced on the dev box as
    WinError 10053), and on a kept-alive connection the leftover bytes would be
    parsed as the next request. A body past `cap` is not drained — the
    connection is closed instead (a refused multipart upload is rare and short).
    """
    try:
        length = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        length = 0
    if length <= 0:
        return
    if length > cap:
        handler.close_connection = True
        return
    remaining = length
    while remaining > 0:
        chunk = handler.rfile.read(min(65536, remaining))
        if not chunk:
            break
        remaining -= len(chunk)


def _read_json_body(handler: BaseHTTPRequestHandler) -> Dict[str, Any]:
    length = int(handler.headers.get("Content-Length") or 0)
    if length <= 0:
        return {}
    raw = handler.rfile.read(length)
    if not raw:
        return {}
    try:
        return json.loads(raw.decode("utf-8", errors="replace"))
    except Exception as exc:
        raise ValueError(f"Некорректный JSON: {exc}")


def _configuration_body_length(handler):
    lengths = handler.headers.get_all('Content-Length', [])
    if handler.headers.get('Transfer-Encoding') or len(lengths) != 1 or not re.fullmatch(r'[0-9]+', lengths[0]):
        raise ValueError('Configuration request requires one Content-Length')
    length = int(lengths[0])
    if not 0 < length <= 64 * 1024:
        raise ValueError('Configuration request exceeds 64 KiB or is empty')
    return length


def _read_configuration_body(handler):
    """Bound partial bodies as a whole; never drain a refused configuration request."""
    handler.close_connection = True
    length = _configuration_body_length(handler)
    deadline = time.monotonic() + 2.0
    previous_timeout = handler.connection.gettimeout()
    chunks = []
    try:
        while length:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ValueError('Configuration request body deadline exceeded')
            handler.connection.settimeout(remaining)
            chunk = handler.rfile.read1(min(length, 8192))
            if not chunk:
                raise ValueError('Incomplete configuration request body')
            chunks.append(chunk)
            length -= len(chunk)
    except (TimeoutError, OSError) as exc:
        raise ValueError('Configuration request body deadline exceeded') from exc
    finally:
        handler.connection.settimeout(previous_timeout)

    def object_pairs(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError('Duplicate JSON key: ' + key)
            value[key] = item
        return value

    def invalid_constant(value):
        raise ValueError('Non-finite JSON number: ' + value)

    try:
        data = json.loads(b''.join(chunks).decode('utf-8'), object_pairs_hook=object_pairs,
                          parse_constant=invalid_constant)
    except (UnicodeError, RecursionError, json.JSONDecodeError) as exc:
        raise ValueError('Invalid configuration JSON') from exc
    if not isinstance(data, dict):
        raise ValueError('Configuration request must be an object')
    return data


def _extract_multipart(handler: BaseHTTPRequestHandler) -> Tuple[str, bytes]:
    """Вернуть (filename, raw_bytes) из multipart/form-data с полем 'file'."""
    # No `cgi` (removed in Python 3.13): the parser and its semantics live in
    # multipart_upload.py.
    return read_file_field(handler.headers, handler.rfile)


# ─── Handler ─────────────────────────────────────────────────────────────────


_ROUTE_JOB_EVENTS_RE = re.compile(r"^/jobs/([0-9a-fA-F]+)/events$")
_ROUTE_JOB_ID_RE = re.compile(r"^/jobs/([0-9a-fA-F]+)$")


def _truthy_query(q: Dict[str, List[str]], key: str) -> bool:
    for v in q.get(key) or []:
        if str(v).strip().lower() in ("1", "true", "yes", "on"):
            return True
    return False


def _poll_lock_held(cfg: FlasherConfig) -> bool:
    """True, если flock sa02m-flasher-* удерживается (идёт scan/flash)."""
    lock_dir = cfg.lock_dir
    if not lock_dir.is_dir():
        return False
    for path in lock_dir.glob("sa02m-flasher-*.lock"):
        try:
            fd = os.open(str(path), os.O_RDWR)
        except OSError:
            continue
        try:
            try:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(fd, fcntl.LOCK_UN)
                held = False
            except (ImportError, OSError):
                held = True
        finally:
            os.close(fd)
        if held:
            return True
    return False


def health_payload(ctx: ServiceContext) -> Dict[str, Any]:
    """Body of GET /health — the one route served BEFORE _check_auth().

    `poll_locked` is the same union the authenticated /status reports: the
    on-disk flock sweep OR any active job. It is published here because a root
    script (etc/sa02m-web-service-ctl.sh) must learn "is an RS-485 line held?"
    without holding a web session. It used to ask /status with a static cookie;
    that token was retired on 2026-07-12 and the probe has answered "not busy"
    ever since. The daemon is the single owner of this fact — this MOVES the
    value, it does not re-derive one (a shell-side flock sweep would drift
    against LOCK_DIR and miss the accepted-but-not-yet-flocked window).

    Exceptions are deliberately NOT swallowed into a fabricated `false`: an
    unreadable answer must reach the caller as a failure, because the caller's
    contract is to treat anything it cannot parse as BUSY (fail closed).
    Contract: docs/contracts/flasher-health.md.
    """
    return {
        "ok": True,
        "version": __version__,
        "poll_locked": _poll_lock_held(ctx.cfg) or bool(ctx.jobs.list_active_jobs()),
    }


def _guard_no_active_flasher_job(ctx: ServiceContext, *, port: str = "") -> None:
    """Блокировать release/restore/config, пока на любом COM идёт scan/flash."""
    if ctx.jobs.any_active_job():
        active = ctx.jobs.list_active_jobs()
        ports = sorted({str(j.get("port") or "") for j in active if j.get("port")})
        where = ", ".join(ports) if ports else "?"
        raise RuntimeError(
            f"Идёт задача прошивальщика на {where}. Дождитесь завершения или обновите страницу."
        )
    if port and ctx.jobs.active_job_on_port(port):
        raise RuntimeError(f"Порт {port} занят активной задачей")



class Handler(BaseHTTPRequestHandler):
    server_version = f"SA02M-Flasher/{__version__}"
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003 — http.server API
        log.info("%s - %s", self.address_string(), format % args)

    def address_string(self) -> str:
        return "unix"

    # ── Роутинг ───────────────────────────────────────────────────────────────

    def _check_auth(self) -> bool:
        ctx: ServiceContext = self.server.context  # type: ignore[attr-defined]
        cookie = self.headers.get("Cookie")
        # X-SA02M-Auth: docs/decisions/selective-csrf-policy.md «Демоны».
        token = self.headers.get("X-SA02M-Auth")
        if ctx.cfg.internal_token and check_internal_token(token, ctx.cfg.internal_token):
            return True
        return check_session_store(cookie, ctx.cfg.session_dir)

    def _internal_caller(self) -> bool:
        """True only for the local INTERNAL_TOKEN seam — never a browser.

        Why that seam is not a client credential:
        docs/decisions/selective-csrf-policy.md «Демоны». Such a caller has
        no panel session and no CSRF token, so the CSRF gate in _dispatch
        does not apply; INTERNAL_TOKEN stays as documented, unchanged and
        inert by default.
        A session-authenticated request is never exempt, whatever the config.
        """
        ctx: ServiceContext = self.server.context  # type: ignore[attr-defined]
        if not ctx.cfg.internal_token:
            return False
        return check_internal_token(self.headers.get("X-SA02M-Auth"), ctx.cfg.internal_token)

    def _dispatch(self, method: str, path: str) -> None:
        ctx: ServiceContext = self.server.context  # type: ignore[attr-defined]
        parsed = urlparse(path)
        p = parsed.path
        q = parse_qs(parsed.query)
        configuration_route = method == 'POST' and p in ('/device_config/export', '/device_config/import')

        try:
            # /health is answered BEFORE _check_auth() by design — the root-side
            # port-lease probe has no session. Moving this below the auth line
            # re-kills that gate silently; docs/contracts/flasher-health.md and
            # test_health_lease.py pin the ordering.
            if method == "GET" and p == "/health":
                return _send_json(self, health_payload(ctx))
            if configuration_route:
                self.close_connection = True
                _configuration_body_length(self)
            if not self._check_auth():
                return _send_error(self, HTTPStatus.UNAUTHORIZED, "unauthorized")
            # Every POST carries the panel's CSRF token (selective-csrf-policy.md
            # «Демоны», 1.0.6.65): ONE rule for every mutating route, checked
            # before the first route so no handler runs and no body is parsed
            # on a refusal (it is only drained — _discard_body). The refusal
            # rides HTTP 200 with the CGI-shaped E_CSRF body (the one deliberate
            # exception to this daemon's real-status idiom) so app.js's single
            # reaction — refresh the token once, retry once — covers this layer
            # too. Pinned by cgi-csrf-policy (DAEMON
            # ledger) + daemon-csrf-behaviour.
            if method == "POST" and not self._internal_caller():
                ok, reason = check_csrf(self.headers.get("Cookie"), self.headers.get("X-SA02M-CSRF"), ctx.cfg.session_dir)
                if not ok:
                    if not configuration_route:
                        _discard_body(self)
                    return _send_json(self, csrf_error_body(reason))

            if method == "GET" and p == "/status":
                return self._handle_status(ctx)
            if method == "GET" and p == "/ports":
                return self._handle_ports(ctx, q)
            if method == "POST" and p == "/ports/release":
                return self._handle_ports_release(ctx)
            if method == "POST" and p == "/ports/restore":
                return self._handle_ports_restore(ctx)
            if method == "GET" and p == "/firmware":
                return self._handle_firmware_list(ctx)
            if method == "POST" and p == "/firmware/refresh":
                return self._handle_firmware_refresh(ctx)
            if method == "POST" and p == "/firmware/upload":
                return self._handle_firmware_upload(ctx)
            if method == "POST" and p == "/firmware/clear":
                return self._handle_firmware_clear(ctx)
            if method == "POST" and p == "/scan":
                return self._handle_scan(ctx)
            if method == "POST" and p == "/flash":
                return self._handle_flash(ctx)
            if method == "POST" and p == "/flash_batch":
                return self._handle_flash_batch(ctx)
            if method == "POST" and p == "/device_config/snapshot":
                return self._handle_device_config_snapshot(ctx)
            if configuration_route:
                return self._handle_configuration_file(ctx, importing=p.endswith('/import'))
            if method == "POST" and p == "/device_config/network":
                return self._handle_device_config_network(ctx)
            if method == "POST" and p == "/device_config/holding":
                return self._handle_device_config_holding(ctx)
            if method == "POST" and p == "/device_config/coil":
                return self._handle_device_config_coil(ctx)
            if method == "POST" and p == "/carel_pid":
                return self._handle_carel_pid()
            if method == "POST" and p == "/device_config/carel_write":
                return self._handle_device_config_carel_write(ctx)
            if method == "POST" and p == "/device_config/led_write":
                return self._handle_device_config_led_write(ctx)
            if method == "POST" and p == "/bus_mode":
                return self._handle_bus_mode(ctx)
            if method == "POST" and p == "/bacnet/verify":
                return self._handle_bacnet_verify(ctx)
            if method == "POST" and p == "/bacnet/recover":
                return self._handle_bacnet_recover(ctx)
            if method == "POST" and p == "/cancel":
                return self._handle_cancel(ctx)
            if method == "GET" and p == "/jobs":
                return _send_json(self, {"jobs": ctx.jobs.list_jobs()})
            m = _ROUTE_JOB_EVENTS_RE.match(p)
            if method == "GET" and m:
                return self._handle_job_events(ctx, m.group(1), q)
            m = _ROUTE_JOB_ID_RE.match(p)
            if method == "GET" and m:
                return self._handle_job_snapshot(ctx, m.group(1))

            return _send_error(self, HTTPStatus.NOT_FOUND, f"Нет маршрута: {method} {p}")
        except ValueError as exc:
            return _send_error(self, HTTPStatus.BAD_REQUEST, str(exc))
        except FileNotFoundError as exc:
            return _send_error(self, HTTPStatus.NOT_FOUND, str(exc))
        except RuntimeError as exc:
            return _send_error(self, HTTPStatus.CONFLICT, str(exc))
        except Exception as exc:
            log.exception("Unhandled error on %s %s", method, p)
            return _send_error(self, HTTPStatus.INTERNAL_SERVER_ERROR, f"{type(exc).__name__}: {exc}")

    def do_GET(self) -> None:  # noqa: N802 — http.server API
        self._dispatch("GET", self.path)

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST", self.path)

    # ── Ручки ────────────────────────────────────────────────────────────────

    def _describe_port(
        self,
        ctx: ServiceContext,
        key: str,
        *,
        quick: bool = False,
    ) -> Dict[str, Any]:
        cfg = ctx.cfg
        if key not in cfg.ports_map:
            raise ValueError(f"Неизвестный порт: {key}")
        device_path = cfg.ports_map[key]
        label = cfg.ports_labels.get(key, key)
        exists = os.path.exists(device_path)
        active_job = ctx.jobs.active_job_on_port(key)
        # What a lease on this line pauses: the coordinator's configured scope
        # for the port (its status.json is the one home — never the legacy
        # MPLC_STOP_SERVICES list) plus the per-port MQTT pause.
        scope = mplc_lease.configured_scope(device_path)
        managed = [_unit_display_name(s) for s in scope]
        managed.append(_unit_display_name("sa02m-modbus-mqtt.service"))
        reserved = mplc_lease.is_reserved(device_path)
        restoration = mplc_lease.restoration_status(device_path)

        if quick:
            return {
                "key": key,
                "label": label,
                "device_path": device_path,
                "exists": exists,
                "busy_pids": None,
                "active_job": active_job,
                "mplc_active": False,
                "managed_services": managed,
                "whole_service_scope": scope,
                "reserved": reserved,
                "active_services": None,
                "released_services": None,
                **restoration,
            }

        occupants: List[str] = port_occupants(device_path) if exists else []
        port_labels: List[str] = port_poll_service_labels(device_path) if exists else []
        if port_labels:
            active_services = [_unit_display_name(l) for l in port_labels]
        else:
            active_services = []
        mplc_on_port = any(l in ("MPLC4", "MPLC") for l in active_services)
        return {
            "key": key,
            "label": label,
            "device_path": device_path,
            "exists": exists,
            "busy_pids": occupants,
            "active_job": active_job,
            "mplc_active": mplc_on_port,
            "managed_services": managed,
            "whole_service_scope": scope,
            "reserved": reserved,
            "active_services": active_services,
            "released_services": [_unit_display_name(a) for a in mplc_lease.released_services_for(device_path)],
            **restoration,
        }

    def _handle_status(self, ctx: ServiceContext) -> None:
        active = ctx.jobs.list_active_jobs()
        _send_json(
            self,
            {
                "busy": bool(active),
                "active_jobs": active,
                "poll_locked": _poll_lock_held(ctx.cfg) or bool(active),
            },
        )

    def _handle_ports(self, ctx: ServiceContext, q: Dict[str, List[str]]) -> None:
        cfg = ctx.cfg
        quick = _truthy_query(q, "quick") or _truthy_query(q, "lite")
        ports: list = []
        for key in cfg.ports_map:
            ports.append(self._describe_port(ctx, key, quick=quick))
        _send_json(self, {"ports": ports})

    def _handle_ports_release(self, ctx: ServiceContext) -> None:
        data = _read_json_body(self)
        port = str(data.get("port") or "").strip()
        if not port:
            raise ValueError("Поле 'port' обязательно")
        if port not in ctx.cfg.ports_map:
            raise ValueError(f"Неизвестный порт: {port}")
        _guard_no_active_flasher_job(ctx, port=port)
        result = mplc_lease.release_pollers(ctx.cfg.mplc_stop_services)
        port_info = self._describe_port(ctx, port)
        _send_json(self, {"ok": not result["failed"], "port": port_info, **result})

    def _handle_ports_restore(self, ctx: ServiceContext) -> None:
        data = _read_json_body(self)
        port = str(data.get("port") or "").strip()
        if not port:
            raise ValueError("Поле 'port' обязательно")
        if port not in ctx.cfg.ports_map:
            raise ValueError(f"Неизвестный порт: {port}")
        _guard_no_active_flasher_job(ctx, port=port)
        result = mplc_lease.restore_pollers(ctx.cfg.mplc_stop_services)
        _send_json(self, {"ok": not result["failed"], "port": self._describe_port(ctx, port), **result})

    def _handle_firmware_list(self, ctx: ServiceContext) -> None:
        _send_json(self, ctx.repo.status())

    def _handle_firmware_refresh(self, ctx: ServiceContext) -> None:
        data = _read_json_body(self)
        download = bool(data.get("download"))
        keep_current = data.get("keep_current")
        if keep_current is not None and not isinstance(keep_current, dict):
            keep_current = None
        status = ctx.repo.refresh(download=download, keep_current=keep_current)
        _send_json(self, status)

    def _handle_firmware_upload(self, ctx: ServiceContext) -> None:
        filename, raw = _extract_multipart(self)
        entry = ctx.repo.add_upload(raw, filename)
        _send_json(self, {"ok": True, "entry": entry.to_dict()})

    def _handle_firmware_clear(self, ctx: ServiceContext) -> None:
        cleared = ctx.repo.clear_cache()
        status = ctx.repo.status()
        status["ok"] = True
        status["cleared"] = cleared.get("cleared") or []
        _send_json(self, status)

    def _handle_scan(self, ctx: ServiceContext) -> None:
        data = _read_json_body(self)
        port = str(data.get("port") or "").strip()
        if not port:
            raise ValueError("Поле 'port' обязательно")

        def run_fn(job: Job, rctx: Dict[str, Any]) -> None:
            runner.run_scan_job(job, rctx, ctx.cfg)

        job = ctx.jobs.submit(JobKind.SCAN, port, data, run_fn)
        _send_json(self, {"job_id": job.id})

    def _handle_flash(self, ctx: ServiceContext) -> None:
        data = _read_json_body(self)
        port = str(data.get("port") or "").strip()
        if not port:
            raise ValueError("Поле 'port' обязательно")

        def run_fn(job: Job, rctx: Dict[str, Any]) -> None:
            rctx["mark_irreversible"] = lambda: ctx.jobs.mark_irreversible(job.id)
            runner.run_flash_job(job, rctx, ctx.cfg, ctx.repo)

        job = ctx.jobs.submit(JobKind.FLASH, port, data, run_fn)
        _send_json(self, {"job_id": job.id})

    def _handle_flash_batch(self, ctx: ServiceContext) -> None:
        data = _read_json_body(self)
        port = str(data.get("port") or "").strip()
        if not port:
            raise ValueError("Поле 'port' обязательно")
        targets = data.get("targets")
        if not isinstance(targets, list) or not targets:
            raise ValueError("Поле 'targets' обязательно (непустой список)")
        from sa02m_flasher.module_profiles import validate_batch_flash_targets

        batch_err = validate_batch_flash_targets(targets)
        if batch_err:
            raise ValueError(batch_err)

        def run_fn(job: Job, rctx: Dict[str, Any]) -> None:
            rctx["mark_irreversible"] = lambda: ctx.jobs.mark_irreversible(job.id)
            runner.run_flash_batch_job(job, rctx, ctx.cfg, ctx.repo)

        job = ctx.jobs.submit(JobKind.FLASH_BATCH, port, data, run_fn)
        _send_json(self, {"job_id": job.id})

    def _device_config_request(
        self,
        ctx: ServiceContext,
        data: Dict[str, Any],
    ) -> Tuple[str, Dict[str, Any]]:
        port = str(data.get("port") or "").strip()
        if not port:
            raise ValueError("Поле 'port' обязательно")
        device = data.get("device")
        if not isinstance(device, dict):
            raise ValueError("Поле 'device' обязательно")
        if port not in ctx.cfg.ports_map:
            raise ValueError(f"Неизвестный порт: {port}")
        _guard_no_active_flasher_job(ctx, port=port)
        device_path = ctx.cfg.ports_map[port]
        if not os.path.exists(device_path):
            raise FileNotFoundError(f"Устройство порта не найдено: {device_path}")
        return device_path, device

    def _run_device_config_modbus(
        self,
        ctx: ServiceContext,
        port: str,
        device_path: str,
        fn,
    ):
        """Modbus-сеанс настройки: освободить MQTT/MPLC на время операции (как scan/flash)."""
        with _device_config_port_lock(port):
            with port_lease(device_path, ctx.cfg.mplc_stop_services, preserve_released=True):
                return fn()

    def _handle_device_config_snapshot(self, ctx: ServiceContext) -> None:
        data = _read_json_body(self)
        device_path, device = self._device_config_request(ctx, data)
        port = str(data.get("port") or "").strip()
        detail = str(data.get("snapshot_detail") or "full").strip().lower()
        active_tab = data.get("active_tab")
        if isinstance(active_tab, str):
            active_tab = active_tab.strip() or None
        else:
            active_tab = None

        def _work():
            return device_config.snapshot_for_device(
                device_path,
                device,
                snapshot_detail=detail,
                active_tab=active_tab,
            )

        snap = self._run_device_config_modbus(ctx, port, device_path, _work)
        _send_json(self, {"ok": True, **snap})

    def _handle_configuration_file(self, ctx: ServiceContext, *, importing: bool) -> None:
        data = _read_configuration_body(self)
        allowed = {'port', 'device'} | ({'configuration', 'preview_only', 'allow_partial'} if importing else set())
        if set(data) - allowed:
            raise ValueError('Unknown configuration request keys')
        preview = data.get('preview_only', True)
        partial = data.get('allow_partial', False)
        if type(preview) is not bool or type(partial) is not bool:
            raise ValueError('preview_only and allow_partial must be boolean')
        if importing and not isinstance(data.get('configuration'), dict):
            raise ValueError('Configuration file object required')
        device_path, device = self._device_config_request(ctx, data)
        device_config.validate_configuration_selector(device)
        port = data['port']
        lock = _device_config_port_lock(port)
        if not lock.acquire(timeout=2.0):
            raise RuntimeError('Configuration port is busy')
        result = None
        try:
            _guard_no_active_flasher_job(ctx, port=port)
            try:
                with port_lease(device_path, ctx.cfg.mplc_stop_services, preserve_released=True,
                                acquire_deadline=time.monotonic() + 45.0, release_timeout=45.0):
                    result = device_config.configuration_file_operation(
                        device_path, device, configuration=data.get('configuration') if importing else None,
                        preview_only=preview, allow_partial=partial, deadline=time.monotonic() + 20.0)
            except Exception as exc:
                if result is None:
                    raise
                result.update(ok=False, complete=False, restoration_error=str(exc))
        finally:
            lock.release()
        _send_json(self, result)

    def _handle_device_config_network(self, ctx: ServiceContext) -> None:
        data = _read_json_body(self)
        device_path, device = self._device_config_request(ctx, data)
        port = str(data.get("port") or "").strip()
        network = data.get("network")
        if not isinstance(network, dict):
            raise ValueError("Поле 'network' обязательно")

        def _work():
            return device_config.apply_network_settings(device_path, device, network)

        snap = self._run_device_config_modbus(ctx, port, device_path, _work)
        _send_json(self, {"ok": True, **snap})

    def _handle_device_config_holding(self, ctx: ServiceContext) -> None:
        data = _read_json_body(self)
        device_path, device = self._device_config_request(ctx, data)
        port = str(data.get("port") or "").strip()
        reg = int(data.get("reg") or 0)
        value = int(data.get("value") or 0)

        def _work():
            return device_config.write_allowed_holding(device_path, device, reg, value)

        try:
            snap = self._run_device_config_modbus(ctx, port, device_path, _work)
        except device_config.CeFirmwareTooOldForCtWrite as exc:
            # Still the 400 a ValueError gets; the code lets the window name the
            # refusal instead of echoing the text.
            return _send_json(
                self,
                {
                    "ok": False,
                    "error": str(exc),
                    "error_code": exc.error_code,
                    "fw_version": exc.fw_version,
                    "min_fw": device_config.CE_CT_WRITE_MIN_FW_TEXT,
                },
                status=HTTPStatus.BAD_REQUEST,
            )
        if snap.get("ai_write", {}).get("status") == "accepted_unconfirmed":
            # A cached client treats every 2xx holding response as applied.
            return _send_json(self, {**snap, "ok": False, "error_code": "AI_TYPE_ACCEPTED_UNCONFIRMED",
                "error": "Команда смены типа AI принята. Применение не подтверждено."}, status=HTTPStatus.CONFLICT)
        _send_json(self, {"ok": True, **snap})

    def _handle_device_config_coil(self, ctx: ServiceContext) -> None:
        data = _read_json_body(self)
        device_path, device = self._device_config_request(ctx, data)
        port = str(data.get("port") or "").strip()
        intent = data.get('relay_action')
        if 'relay_action' in data and (type(intent) is not str or intent not in ('drive', 'fan')):
            raise ValueError('Unknown relay action')
        if intent is not None and (type(data.get('value')) is not bool or type(data.get('coil')) is not int):
            raise ValueError('Explicit relay action requires a boolean value and integer coil')
        coil = int(data.get("coil") or 0)
        on = bool(data.get("value"))

        def _work():
            return device_config.write_allowed_coil(device_path, device, coil, on,
                                                   **({'relay_action': intent} if intent is not None else {}))

        snap = self._run_device_config_modbus(ctx, port, device_path, _work)
        _send_json(self, {"ok": True, **snap})

    def _handle_carel_pid(self) -> None:
        self.close_connection = True
        if not 0 < _configuration_body_length(self) <= 1024:
            raise ValueError("Превышен размер запроса ПИД")
        data = _read_json_body(self)
        if not isinstance(data, dict) or set(data) - {"action", "device_id", "job_id"}:
            raise ValueError("Недопустимые параметры ПИД")
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(5)
                sock.connect("/run/sa02m-modbus-mqtt/carel-pid.sock")
                sock.sendall(json.dumps(data, ensure_ascii=False).encode() + b"\n")
                with sock.makefile("rb") as stream:
                    response = json.loads(stream.readline(16384))
        except (OSError, ValueError) as exc:
            log.warning("Carel PID bridge unavailable: %s", exc)
            return _send_error(self, HTTPStatus.SERVICE_UNAVAILABLE, "Сервис автонастройки моста СА недоступен")
        if not response.get("ok"):
            raise RuntimeError(response.get("error") or "Операция отклонена")
        _send_json(self, response["task"])

    def _handle_device_config_carel_write(self, ctx: ServiceContext) -> None:
        """POST /device_config/carel_write — команда приточной установки Carel.

        Тот же арендованный сеанс порта, что и остальные device_config-маршруты:
        пуск установки — последовательность записей, и MPLC/мост не должны
        вклиниться между разрешением сети и командой пуска. Разбор действия и
        сборка плана — в device_config.carel_write."""
        data = _read_json_body(self)
        device_path, device = self._device_config_request(ctx, data)
        port = str(data.get("port") or "").strip()
        action = str(data.get("action") or "").strip()
        params = data.get("params")
        if not isinstance(params, dict):
            params = {}

        def _work():
            return device_config.carel_write(device_path, device, action, params)

        result = self._run_device_config_modbus(ctx, port, device_path, _work)
        _send_json(self, {"ok": True, **result})

    def _handle_device_config_led_write(self, ctx: ServiceContext) -> None:
        """POST /device_config/led_write — команда окна светодиодной ленты.

        Тот же арендованный сеанс порта, что и остальные device_config-маршруты:
        половина команд ленты — это последовательность «снять блокировку рег. 410
        → записи по зависимостям → поставить блокировку», и MPLC/мост не должны
        вклиниться внутрь неё, оставив блок настроек открытым. Разбор действия,
        проверка параметров и сборка плана — в device_config.led_write.
        """
        data = _read_json_body(self)
        device_path, device = self._device_config_request(ctx, data)
        port = str(data.get("port") or "").strip()
        action = str(data.get("action") or "").strip()
        params = data.get("params")
        if not isinstance(params, dict):
            params = {}
        active_tab = data.get("active_tab")
        if isinstance(active_tab, str):
            active_tab = active_tab.strip() or None
        else:
            active_tab = None

        def _work():
            return device_config.led_write(
                device_path, device, action, params, active_tab=active_tab
            )

        result = self._run_device_config_modbus(ctx, port, device_path, _work)
        _send_json(self, {"ok": True, **result})

    def _handle_bus_mode(self, ctx: ServiceContext) -> None:
        """POST /bus_mode — 3-state field-bus selector write (§5.1).

        Synchronous, under the same leased device-config session as holding
        writes. Auth checked in _dispatch before this handler; family/value
        validation and gating are in device_config.write_bus_mode."""
        data = _read_json_body(self)
        device_path, device = self._device_config_request(ctx, data)
        port = str(data.get("port") or "").strip()
        mode = int(data.get("mode") if data.get("mode") is not None else data.get("value") or 0)

        def _work():
            return device_config.write_bus_mode(device_path, device, mode)

        result = self._run_device_config_modbus(ctx, port, device_path, _work)
        _send_json(self, {"ok": True, **result})

    def _handle_bacnet_verify(self, ctx: ServiceContext) -> None:
        """POST /bacnet/verify — passive MS/TP sniff as a daemon job (§5.2)."""
        data = _read_json_body(self)
        port = str(data.get("port") or "").strip()
        if not port:
            raise ValueError("Поле 'port' обязательно")
        if port not in ctx.cfg.ports_map:
            raise ValueError(f"Неизвестный порт: {port}")

        def run_fn(job: Job, rctx: Dict[str, Any]) -> None:
            runner.run_bacnet_verify_job(job, rctx, ctx.cfg)

        job = ctx.jobs.submit(JobKind.BACNET_VERIFY, port, data, run_fn)
        _send_json(self, {"job_id": job.id})

    def _handle_bacnet_recover(self, ctx: ServiceContext) -> None:
        """POST /bacnet/recover — in-band return to Modbus as a daemon job (§5.4)."""
        data = _read_json_body(self)
        port = str(data.get("port") or "").strip()
        if not port:
            raise ValueError("Поле 'port' обязательно")
        if port not in ctx.cfg.ports_map:
            raise ValueError(f"Неизвестный порт: {port}")

        def run_fn(job: Job, rctx: Dict[str, Any]) -> None:
            runner.run_bacnet_recover_job(job, rctx, ctx.cfg)

        job = ctx.jobs.submit(JobKind.BACNET_RECOVER, port, data, run_fn)
        _send_json(self, {"job_id": job.id})

    def _handle_cancel(self, ctx: ServiceContext) -> None:
        data = _read_json_body(self)
        job_id = str(data.get("job_id") or "").strip()
        if not job_id:
            raise ValueError("Поле 'job_id' обязательно")
        job = ctx.jobs.get(job_id)
        if job is None:
            return _send_error(self, HTTPStatus.NOT_FOUND, f"Задача {job_id} не найдена")
        if job.irreversible:
            return _send_error(
                self,
                HTTPStatus.CONFLICT,
                "flash_irreversible",
            )
        ok = ctx.jobs.cancel(job_id)
        _send_json(self, {"ok": ok})

    def _handle_job_snapshot(self, ctx: ServiceContext, job_id: str) -> None:
        job = ctx.jobs.get(job_id)
        if job is None:
            return _send_error(self, HTTPStatus.NOT_FOUND, f"Задача {job_id} не найдена")
        _send_json(self, job.snapshot())

    def _handle_job_events(self, ctx: ServiceContext, job_id: str, query: Dict[str, list]) -> None:
        job = ctx.jobs.get(job_id)
        if job is None:
            return _send_error(self, HTTPStatus.NOT_FOUND, f"Задача {job_id} не найдена")
        sub = ctx.jobs.subscribe(job_id)
        if sub is None:
            return _send_error(self, HTTPStatus.NOT_FOUND, f"Задача {job_id} не найдена")

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=UTF-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        try:
            # Heartbeat чтобы прокси не дропал idle.
            last_beat = time.time()
            while True:
                try:
                    ev = sub.queue.get(timeout=15.0)
                except Exception:
                    ev = None
                if ev is None:
                    # либо сигнал финализации, либо тайм-аут очереди
                    snap = job.snapshot()
                    if snap["state"] in (JobState.DONE.value, JobState.CANCELLED.value, JobState.ERROR.value):
                        final = (f"event: end\ndata: " + json.dumps({"state": snap["state"]}, ensure_ascii=False) + "\n\n").encode("utf-8")
                        self.wfile.write(final)
                        self.wfile.flush()
                        return
                    if time.time() - last_beat > 15.0:
                        self.wfile.write(b": heartbeat\n\n")
                        self.wfile.flush()
                        last_beat = time.time()
                    continue
                self.wfile.write(format_sse(ev))
                self.wfile.flush()
                last_beat = time.time()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            ctx.jobs.unsubscribe(job_id, sub)


# ─── Точка входа ─────────────────────────────────────────────────────────────


def _setup_logging(log_dir: Path) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "flasher.log"
    handler = logging.FileHandler(str(log_file), encoding="utf-8")
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    handler.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)

    stream = logging.StreamHandler(stream=sys.stderr)
    stream.setFormatter(fmt)
    root.addHandler(stream)


def main() -> int:
    parser = argparse.ArgumentParser(description="SA-02m flasher daemon")
    parser.add_argument("--config", help="Путь к /etc/sa02m_flasher.conf", default=None)
    parser.add_argument("--socket", help="Путь к unix-сокету", default=None)
    parser.add_argument("--log-dir", help="Каталог логов", default=None)
    args = parser.parse_args()

    cfg = load_config(Path(args.config) if args.config else None)
    if args.socket:
        cfg.socket_path = args.socket
    if args.log_dir:
        cfg.log_dir = Path(args.log_dir)

    _setup_logging(cfg.log_dir)
    log.info("sa02m-flasher %s стартует (socket=%s, cache=%s)", __version__, cfg.socket_path, cfg.cache_dir)

    ctx = ServiceContext(cfg)
    server = UnixHTTPServer(cfg.socket_path, Handler, ctx)

    def _shutdown(*_args: Any) -> None:
        if stop_event.is_set():
            return
        log.info("Получен сигнал остановки, закрываю сервер")
        stop_event.set()
        def _shutdown_worker() -> None:
            try:
                mplc_lease._restore_all_on_exit()
            finally:
                server.shutdown_server()
        threading.Thread(target=_shutdown_worker, name="sa02m-flasher-shutdown", daemon=True).start()

    stop_event = threading.Event()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    try:
        signal.signal(signal.SIGHUP, _shutdown)
    except (AttributeError, ValueError):
        pass

    try:
        server.serve_forever(poll_interval=0.5)
    except Exception:
        log.exception("Сервер аварийно завершился")
        return 1
    log.info("sa02m-flasher остановлен")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
