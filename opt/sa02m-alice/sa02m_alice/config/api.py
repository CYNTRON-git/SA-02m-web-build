"""Alice config API handlers (stdlib; CGI or optional unix HTTP).

Never reports fake pairing/link success when the gateway is down.
"""

from __future__ import annotations

import configparser
import json
import logging
import math
import os
import socketserver
import stat
import tempfile
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from .. import __version__
from ..common import binding_core
from ..common import binding_sources
from ..common import constants as C
from ..common.config_store import (
    cert_paths_present,
    clear_unlink_marker,
    client_enabled,
    cloud_control_enabled,
    controller_sn,
    default_client_cfg,
    empty_devices,
    gateway_urls,
    devices_lock,
    load_devices,
    save_devices,
    set_client_enabled,
    set_cloud_control_enabled,
    unlink_marker,
)
from . import models
from . import scene_devices
from .inventory import build_mqtt_inventory
from .topics import list_mqtt_topics

log = logging.getLogger("sa02m_alice.config.api")


def _rules_store():
    """sa02m_rules.store module, or None when the rules stack is absent.

    The lazy resolution lives in `scene_devices` (one home — the client
    daemon resolves the same sibling install without importing this module).
    """
    return scene_devices.rules_store()


def _controller_sn() -> str:
    """This board's identity — one home in `common.config_store`."""
    return controller_sn()


def _publish_binding(pems, claim, *, clear_marker=True):
    """Stage a complete enrollment and restore the old files on I/O failure.

    Writers and the TLS reader take the same directory lock. The backups
    are hard links to the original files, so recovery needs no data writes
    on an already full filesystem. All temporary names match the reset list.
    """
    os.makedirs(C.VAR_DIR, exist_ok=True)
    files = [(path, pem if pem.endswith("\n") else pem + "\n", mode)
             for path, pem, mode in pems]
    files.append((C.PENDING_CLAIM_FILE, json.dumps(claim, ensure_ascii=False), 0o600))
    staged, previous, published = {}, {}, []
    with devices_lock(C.CLIENT_CONF):
        try:
            for path, content, mode in files:
                fd, tmp = tempfile.mkstemp(dir=C.VAR_DIR, prefix="binding-", suffix=".tmp")
                staged[path] = tmp
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(content)
                    fh.flush()
                    os.chmod(tmp, mode)
                    os.fsync(fh.fileno())
            for path, tmp in staged.items():
                backup = tmp + ".old.tmp"
                try:
                    os.link(path, backup)
                except FileNotFoundError:
                    continue
                previous[path] = backup
            for path, tmp in staged.items():
                os.replace(tmp, path)
                published.append(path)
            if clear_marker:
                clear_unlink_marker()
        except OSError:
            for path in reversed(published):
                backup = previous.pop(path, None)
                try:
                    if backup is None:
                        os.unlink(path)
                    else:
                        os.replace(backup, path)
                except OSError:
                    # Keep a failed restore's backup for recovery. Continue
                    # restoring all other files even if this one failed.
                    log.exception("Cannot restore enrollment file %s", os.path.basename(path))
            raise
        finally:
            for tmp in (*staged.values(), *previous.values()):
                try:
                    os.unlink(tmp)
                except FileNotFoundError:
                    pass
                except OSError:
                    log.exception("Cannot remove enrollment staging file")


def _save_pending_claim(data: Dict[str, Any]) -> None:
    _publish_binding([], data, clear_marker=False)


def _load_pending_claim() -> Dict[str, Any]:
    try:
        with devices_lock(C.CLIENT_CONF), open(C.PENDING_CLAIM_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _claim_is_fresh(claim: Dict[str, Any]) -> bool:
    try:
        deadline = float(claim.get("expires_at"))
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(deadline) and time.time() < deadline


def read_status_file() -> Dict[str, Any]:
    try:
        with open(C.STATUS_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"state": "unknown"}


# `cert_check` values reported next to `mtls.cert_present`.
CERT_CHECK_CLIENT = "client"        # taken from the client's status file
CERT_CHECK_LOCAL = "local"          # this process could isfile() the cert dir
CERT_CHECK_UNREADABLE = "unreadable"  # cert dir not traversable → unknown


def cert_presence(status: Dict[str, Any]) -> Tuple[Optional[bool], str]:
    """(cert_present, cert_check) — True/False when known, None when unknowable.

    The state dir is www-data-owned 0700 (tmpfiles.d/sa02m-alice.conf), so the
    CGI (www-data) can enter it — but a caller running as another non-root user
    still cannot: there `os.path.isfile()` returns False for files that exist.
    So the client's status file (written by the client service, the actual cert
    user) is the first source; a local isfile() only when this process can
    actually enter the dir; otherwise an honest None — never a false False.
    """
    val = status.get("cert_present")
    if isinstance(val, bool):
        return val, CERT_CHECK_CLIENT
    cert_dir = os.path.dirname(C.CERT_FILE) or "."
    try:
        os.stat(cert_dir)
    except FileNotFoundError:
        # No dir at all (never enrolled) — a definite absence, not "unknown".
        return False, CERT_CHECK_LOCAL
    except OSError:
        return None, CERT_CHECK_UNREADABLE
    if os.access(cert_dir, os.X_OK):
        return cert_paths_present(), CERT_CHECK_LOCAL
    return None, CERT_CHECK_UNREADABLE


def read_cloud_status_file() -> Dict[str, Any]:
    try:
        with open(C.STATUS_FILE_CLOUD, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"state": "unknown"}


def _cloud_identity_files_present() -> Optional[bool]:
    """Do the cloud agent's identity files exist? True / False / None (unknown).

    Presence only — this process (www-data) must NEVER open the device secret
    (0600 root): `os.path.exists` stats it and reads nothing. `agent.conf`
    (0640) is parsed for `device_id` / `serial`; if even that is not readable
    the answer is None, not a false False.
    """
    if not os.path.exists(C.CLOUD_DEVICE_SECRET):
        return False
    cfg = configparser.ConfigParser()
    try:
        with open(C.CLOUD_AGENT_CONF, encoding="utf-8") as fh:
            cfg.read_file(fh)
    except FileNotFoundError:
        return False
    except (OSError, configparser.Error):
        return None
    device_id = cfg.get("cloud", "device_id", fallback="").strip()
    serial = cfg.get("device", "serial", fallback="").strip()
    return bool(device_id or serial)


def cloud_identity_presence(status: Dict[str, Any]) -> Tuple[Optional[bool], str]:
    """(cloud_enrolled, cloud_check) — the cloud twin of cert_presence().

    /etc/sa02m-cloud is 750 root:root on an installed board
    (scripts/05-cloud-agent.sh), so this process (www-data) normally cannot
    even enter it: the cloud-profile client (root) publishes
    `identity_present` in its status file on every write and that is the
    practical source. A local check runs only when the dir is traversable
    (a bench / a hand-widened install) and is presence-only — it never opens
    the secret (see _cloud_identity_files_present). Otherwise an honest None,
    never a false False (a false `false` would lock the «Управление из
    облака» button on an enrolled board).
    """
    val = status.get("identity_present")
    if isinstance(val, bool):
        return val, CERT_CHECK_CLIENT
    cloud_dir = os.path.dirname(C.CLOUD_DEVICE_SECRET) or "."
    try:
        os.stat(cloud_dir)
    except FileNotFoundError:
        return False, CERT_CHECK_LOCAL
    except OSError:
        return None, CERT_CHECK_UNREADABLE
    if not os.access(cloud_dir, os.X_OK):
        return None, CERT_CHECK_UNREADABLE
    present = _cloud_identity_files_present()
    if present is None:
        return None, CERT_CHECK_UNREADABLE
    return present, CERT_CHECK_LOCAL


def cloud_control_block(cfg=None) -> Dict[str, Any]:
    """`cloud_control` view for the UI: enable flag + the cloud client's
    status file + tri-state enrollment (identity files present)."""
    status = read_cloud_status_file()
    enabled = cloud_control_enabled(cfg)
    enrolled, check = cloud_identity_presence(status)
    # Flag off ⇒ `disabled`, whatever the file still says: the disable verb
    # restarts the unit and the file catches up, but the flag is the truth
    # the operator just set and the card must not show a stale `connected`.
    state = (status.get("state") or "unknown") if enabled else C.STATE_DISABLED
    return {
        "enabled": enabled,
        "state": state,
        "ts": status.get("ts"),
        "error": status.get("error"),
        "cloud_enrolled": enrolled,
        "cloud_check": check,
        "status_file": C.STATUS_FILE_CLOUD,
    }


def probe_gateway(http_url: Optional[str] = None, timeout: float = C.GATEWAY_PROBE_TIMEOUT_S) -> Dict[str, Any]:
    """HEAD/GET gateway /v1.0/ping. Clear error when unreachable (Phase 0 may be down)."""
    _, http, _ = gateway_urls()
    base = (http_url or http).rstrip("/")
    url = base + C.GATEWAY_PING_PATH
    try:
        req = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            code = getattr(resp, "status", 200)
            if code == 200:
                return {"ok": True, "available": True, "url": url, "http_status": code}
            return {
                "ok": True,
                "available": False,
                "url": url,
                "http_status": code,
                "error": "gateway_bad_status",
                "message": "Gateway ping returned HTTP %s" % code,
            }
    except urllib.error.HTTPError as exc:
        # Some stacks reject HEAD — retry GET
        if exc.code in (405, 501):
            try:
                req = urllib.request.Request(url, method="GET")
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    code = getattr(resp, "status", 200)
                    return {
                        "ok": True,
                        "available": code == 200,
                        "url": url,
                        "http_status": code,
                    }
            except Exception as exc2:
                return {
                    "ok": True,
                    "available": False,
                    "url": url,
                    "error": "gateway_unreachable",
                    "message": str(exc2),
                }
        return {
            "ok": True,
            "available": False,
            "url": url,
            "http_status": exc.code,
            "error": "gateway_http_error",
            "message": str(exc),
        }
    except Exception as exc:
        return {
            "ok": True,
            "available": False,
            "url": url,
            "error": "gateway_unreachable",
            "message": str(exc),
        }


# ── Gateway reachability for the status poll ────────────────────────────────
# The card polls full_config() every 5 s. Probing the gateway on each poll made
# every status GET pay a 5 s-timeout network round trip and let one slow ping
# flip the card to «Шлюз недоступен» while the client stayed connected (bench
# 1.135, 2026-09-28: 8 of 22 polls). The rule and its fields are homed in
# docs/contracts/alice-mqtt-mapping.md §Gateway reachability.

def _probe_cache_path() -> str:
    return os.path.join(C.VAR_DIR, "gateway_probe.json")


def _probe_lock_path() -> str:
    return os.path.join(C.VAR_DIR, "gateway_probe.lock")


def _read_probe_cache() -> Optional[Dict[str, Any]]:
    try:
        with open(_probe_cache_path(), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("probe"), dict):
        return None
    # Every field the poll computes with is checked here, once: a malformed one
    # makes the whole cache "no evidence" (refreshed and overwritten) instead of
    # an exception out of full_config() or a bogus success on record. bool is an
    # int subclass in Python and is refused explicitly. json.load accepts NaN and
    # Infinity, so a timestamp must also be finite, and not in the future beyond
    # the clock skew — a cache written before a backward clock step would
    # otherwise freeze its verdict until the clock caught up (review A10).
    horizon = time.time() + C.GATEWAY_PROBE_CLOCK_SKEW_S

    def _stamp_ok(v: Any) -> bool:
        return (not isinstance(v, bool) and isinstance(v, (int, float))
                and math.isfinite(v) and v <= horizon)

    if not _stamp_ok(data.get("ts")):
        return None
    fail_count = data.get("fail_count", 0)
    if isinstance(fail_count, bool) or not isinstance(fail_count, int) or fail_count < 0:
        return None
    ok_ts = data.get("ok_ts")
    if ok_ts is not None and not _stamp_ok(ok_ts):
        return None
    return data


def _record_probe(probe: Dict[str, Any]) -> Dict[str, Any]:
    """Fold one probe result into the cache (consecutive-failure count, last
    success) and write it atomically. The state dir is created by
    tmpfiles.d, never here: without it the result is returned uncached."""
    now = time.time()
    prev = _read_probe_cache() or {}
    ok = bool(probe.get("available"))
    cache = {
        "ts": now,
        "probe": probe,
        "ok_ts": now if ok else prev.get("ok_ts"),
        "fail_count": 0 if ok else int(prev.get("fail_count") or 0) + 1,
    }
    if os.path.isdir(C.VAR_DIR):
        tmp = _probe_cache_path() + ".%d.tmp" % os.getpid()
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(cache, fh)
            os.chmod(tmp, 0o644)
            os.replace(tmp, _probe_cache_path())
        except OSError as exc:
            log.warning("gateway probe cache not written: %s", exc)
            try:
                os.unlink(tmp)
            except OSError:
                pass
    return cache


def refresh_probe_cache() -> Dict[str, Any]:
    return _record_probe(probe_gateway())


def _take_probe_lock() -> bool:
    path = _probe_lock_path()
    for _ in range(2):
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            return True
        except FileExistsError:
            try:
                age = time.time() - os.stat(path).st_mtime
            except OSError:
                continue  # vanished between the two calls — try again
            if age <= C.GATEWAY_PROBE_LOCK_STALE_S:
                return False
            try:
                os.unlink(path)  # a refresher killed mid-probe
            except OSError:
                return False
        except OSError:
            return False
    return False


def _release_probe_lock() -> None:
    try:
        os.unlink(_probe_lock_path())
    except OSError:
        pass


def _spawn_probe_refresh() -> bool:
    """Refresh the probe cache in a detached grandchild and return at once.

    The CGI's stdout is the pipe its bash wrapper captures, so the grandchild
    points fds 0-2 at /dev/null before probing — otherwise the response would
    wait for the probe. setsid() takes it out of the process group the CGI's
    `timeout` signals. Double fork: the CGI reaps the first child at once and
    leaves no zombie. Returns False where it cannot run (no fork, no state dir,
    another refresher holds the lock)."""
    if not hasattr(os, "fork") or not os.path.isdir(C.VAR_DIR):
        return False
    if not _take_probe_lock():
        return False
    try:
        pid = os.fork()
    except OSError:
        _release_probe_lock()
        return False
    if pid:
        try:
            os.waitpid(pid, 0)
        except OSError:
            pass
        return True
    try:
        os.setsid()
        if os.fork():
            os._exit(0)
        devnull = os.open(os.devnull, os.O_RDWR)
        for fd in (0, 1, 2):
            os.dup2(devnull, fd)
        try:
            refresh_probe_cache()
        finally:
            _release_probe_lock()
    except BaseException:  # noqa: BLE001 — a detached child never unwinds into the caller
        pass
    os._exit(0)


def _client_session_live(status: Dict[str, Any]) -> bool:
    # A client older than the 30 s heartbeat writes no `ts`; its `connected`
    # is what link.linked has always trusted. With a `ts`, a file the client
    # stopped refreshing (killed without a final write) is not proof.
    if status.get("state") != C.STATE_CONNECTED:
        return False
    ts = status.get("ts")
    if not isinstance(ts, (int, float)):
        return True
    return time.time() - ts <= C.STATUS_STALE_S


def gateway_reachability(status: Dict[str, Any]) -> Dict[str, Any]:
    """{available, state, source, probe[, checked_at]} for the status poll."""
    if _client_session_live(status):
        return {
            "available": True,
            "state": "reachable",
            "source": "client",
            "probe": {"ok": True, "available": True, "source": "client"},
        }
    cache = _read_probe_cache()
    now = time.time()
    if cache is not None:
        ttl = C.GATEWAY_PROBE_TTL_S if cache["probe"].get("available") else C.GATEWAY_PROBE_RETRY_S
        due = now - cache["ts"] >= ttl
    else:
        due = True
    if due:
        if os.environ.get("SA02M_ALICE_PROBE_REFRESH") == "spawn":
            _spawn_probe_refresh()
        else:
            cache = refresh_probe_cache()
            now = time.time()
    if cache is None or now - cache["ts"] > C.GATEWAY_PROBE_MAX_AGE_S:
        return {
            "available": False,
            "state": "checking",
            "source": "probe",
            "probe": cache["probe"] if cache else None,
        }
    probe = cache["probe"]
    available = bool(probe.get("available")) or bool(
        cache.get("ok_ts") and int(cache.get("fail_count") or 0) < C.GATEWAY_PROBE_FAIL_THRESHOLD
    )
    return {
        "available": available,
        "state": "reachable" if available else "unreachable",
        "source": "probe",
        "probe": probe,
        "checked_at": int(cache["ts"]),
    }


def full_config() -> Dict[str, Any]:
    cfg = default_client_cfg()
    _wss, http, _path = gateway_urls()
    devices = models.protect_led_readings(load_devices())
    # ONE scenario-store read feeds both scene blocks of the card.
    rules_doc, rules_ok = scene_devices.read_rules_doc()
    status = read_status_file()
    reach = gateway_reachability(status)
    enabled = client_enabled(cfg)
    cert_present, cert_check = cert_presence(status)
    connected = status.get("state") == C.STATE_CONNECTED
    # Stored OAuth URL while a claim is pending (started, not yet issued):
    # popup blockers eat window.open and an F5 must not strand the operator
    # with no way back to the link page. The claim file outlives enrollment
    # marked issued=True — gate on that flag.
    _claim = _load_pending_claim()
    # Only claims WITH a stored deadline are servable: a pre-1.0.6.14 abandoned
    # claim (no expires_at, never issued) must NOT lock the UI into a dead
    # «Завершить привязку» forever — pressing «Привязать» writes a fresh claim
    # with the field and recovers.
    pending_reg_url = (
        _claim.get("registration_url")
        if _claim.get("claim_token") and not _claim.get("issued") and _claim_is_fresh(_claim)
        else None
    )
    out = {
        "ok": True,
        "version": __version__,
        "client_enabled": enabled,
        "gateway": {
            "wss_url": _wss,
            "http_url": http,
            "available": reach["available"],
            # reachable | unreachable | checking (no evidence yet — the UI
            # shows a neutral «проверка», never «недоступен»)
            "state": reach["state"],
            # client (live session is the proof) | probe (cached ping)
            "source": reach["source"],
            "checked_at": reach.get("checked_at"),
            "probe": reach["probe"],
        },
        "mtls": {
            # True / False when known; None when this process cannot tell
            # (see cert_presence) — the UI renders None as «н/д», never «Нет».
            "cert_present": cert_present,
            "cert_check": cert_check,
            "cert_file": C.CERT_FILE,
            "key_file": C.KEY_FILE,
        },
        "status": status,
        # Read-only: the scenes marked «в Алису» in the cloud editor, shown
        # on the «Умный дом» card beside the bound devices. One 0644 JSON
        # read per Alice poll, beside the status-file read already here. An
        # older cached bundle simply ignores the key; a newer bundle against
        # an older CGI renders no rows (`(d.scene_devices || [])`).
        "scene_devices": scene_devices.web_scene_rows(devices, rules_doc),
        # Second unit (sa02m-cloud-control, `--profile cloud`): enable flag,
        # its own status file, tri-state enrollment like mtls.cert_present.
        "cloud_control": cloud_control_block(cfg),
        "devices": devices,
        "link": {
            # Honest link state — never invent "linked" when gateway/cert missing.
            # A live mTLS session (state connected) is itself proof the cert is
            # present, so only an explicit False vetoes; unknown does not.
            "linked": bool(
                enabled
                and cert_present is not False
                and reach["available"]
                and connected
            ),
            "state": status.get("state") or ("disabled" if not enabled else "unknown"),
            "registration_url": pending_reg_url,
            # Server truth for the UI's «ожидание завершения» state: True only
            # while a FRESH un-issued claim exists. An expired/abandoned claim
            # reads False, which returns the card to «Привязать» — the UI's
            # session-local pending mark alone must never hold that lock.
            "pending": pending_reg_url is not None,
        },
    }
    # «Сцены в HomeKit»: every scene row, only when the store was read — no
    # rules stack (or an unreadable store) ⇒ no key ⇒ the card hides the block.
    # An older cached bundle ignores the key.
    if rules_ok:
        out["scene_catalog"] = scene_devices.scene_catalog(rules_doc)
    return out


def set_enable(enabled: bool) -> Dict[str, Any]:
    set_client_enabled(bool(enabled))
    # Best-effort restart hint for CGI/systemd (caller may systemctl restart)
    return {
        "ok": True,
        "client_enabled": bool(enabled),
        "message": (
            "Client enabled — start sa02m-alice-client"
            if enabled
            else "Client disabled — client exits 0 on next start"
        ),
        "restart_unit": "sa02m-alice-client",
    }


def set_cloud_control(enabled: bool) -> Dict[str, Any]:
    """Flip `cloud_control_enabled` — gates sa02m-cloud-control.service exactly
    as client_enabled gates the Yandex unit. Refuses nothing here: an
    un-enrolled board simply lands in `missing_identity` standby, which the UI
    already names — the CGI's sudo trigger does the unit restart."""
    set_cloud_control_enabled(bool(enabled))
    return {
        "ok": True,
        "cloud_control_enabled": bool(enabled),
        "message": (
            "Cloud control enabled — start sa02m-cloud-control"
            if enabled
            else "Cloud control disabled — client exits 0 on next start"
        ),
        "restart_unit": "sa02m-cloud-control",
    }


def _reset_in_progress() -> bool:
    # If the INI itself is read-only only the client's /run status carries
    # the failed wipe. Never overwrite a pending retry with a fresh claim.
    return bool(binding_sources.read_pending()[0]) or read_status_file().get("state") == C.STATE_UNLINK_FAILED


def _nonblank(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _claim_after_probe(generation: tuple) -> Optional[Dict[str, Any]]:
    # An operator in another tab may have started a different claim during
    # the network probe. Do not send that claim on behalf of this request.
    with devices_lock(C.CLIENT_CONF):
        if binding_sources.binding_generation() != generation:
            return None
        return _load_pending_claim()


def start_link() -> Dict[str, Any]:
    """Begin pairing/enrollment. Fails clearly when Phase 0 gateway is down."""
    if _reset_in_progress():
        return {"ok": False, "error": "wipe_failed"}
    generation = binding_sources.binding_generation()
    probe = probe_gateway()
    if not probe.get("available"):
        return {
            "ok": False,
            "error": "gateway_unavailable",
            "message": (
                "Alice gateway is not reachable (%s). "
                "Phase 0 (alice.cyntron.ru) must be deployed before pairing can succeed."
                % (probe.get("url") or C.DEFAULT_GATEWAY_HTTP)
            ),
            "probe": probe,
        }
    # Enrollment API — real call; do not fake success
    _, http, _ = gateway_urls()
    url = http.rstrip("/") + C.GATEWAY_ENROLL_PATH
    try:
        body = json.dumps({"action": "claim"}).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=C.GATEWAY_PROBE_TIMEOUT_S) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                data = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                return {
                    "ok": False,
                    "error": "gateway_bad_response",
                    "message": "Enrollment endpoint returned non-JSON",
                    "http_status": getattr(resp, "status", None),
                }
            if (not isinstance(data, dict) or data.get("ok", True) is not True
                    or not _nonblank(data.get("claim_token"))
                    or not _nonblank(data.get("registration_url"))):
                return {
                    "ok": False,
                    "error": "enrollment_incomplete",
                    "message": "Gateway did not confirm the registration URL and claim",
                }
            ttl = float(data.get("expires_in", 600))
            if not math.isfinite(ttl) or ttl <= 0:
                return {"ok": False, "error": "enrollment_incomplete"}
            pending = {
                "claim_token": data.get("claim_token"),
                "registration_url": data.get("registration_url"),
                "controller_sn": _controller_sn(),
                # The gateway's claim lifetime — lets the status stop serving
                # a dead OAuth link once the claim has expired server-side.
                "expires_at": time.time() + ttl,
            }
            with devices_lock(C.CLIENT_CONF):
                if generation != binding_sources.binding_generation() or _reset_in_progress():
                    return {"ok": False, "error": "enrollment_changed"}
                ca = [(C.CA_FILE, str(data["ca_pem"]), 0o644)] if data.get("ca_pem") else []
                _publish_binding(ca, pending)
            return {"ok": True, "enrollment": data, "pending": pending}
    except Exception as exc:
        return {
            "ok": False,
            "error": "enrollment_failed",
            "message": str(exc),
            "url": url,
        }


def complete_link() -> Dict[str, Any]:
    """After OAuth in browser: issue mTLS certs for this controller SN."""
    if _reset_in_progress():
        return {"ok": False, "error": "wipe_failed"}
    generation = binding_sources.binding_generation()
    probe = probe_gateway()
    if not probe.get("available"):
        return {
            "ok": False,
            "error": "gateway_unavailable",
            "message": "Alice gateway is not reachable; cannot complete enrollment.",
            "probe": probe,
        }
    pending = _claim_after_probe(generation)
    if pending is None:
        return {"ok": False, "error": "enrollment_changed"}
    token = pending.get("claim_token")
    sn = pending.get("controller_sn") or _controller_sn()
    if not token:
        return {
            "ok": False,
            "error": "no_pending_claim",
            "message": "No pending claim — press «Привязать» first, then finish OAuth.",
        }
    _, http, _ = gateway_urls()
    url = http.rstrip("/") + C.GATEWAY_ENROLL_PATH
    try:
        body = json.dumps(
            {"action": "issue", "claim_token": token, "controller_sn": sn}
        ).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=C.GATEWAY_PROBE_TIMEOUT_S) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw) if raw else {}
    except Exception as exc:
        return {
            "ok": False,
            "error": "issue_failed",
            "message": str(exc),
            "hint": "Finish OAuth account linking in the browser, then retry complete.",
        }
    if (not isinstance(data, dict) or data.get("ok") is not True
            or data.get("controller_sn", sn) != sn):
        return {
            "ok": False,
            "error": "issue_rejected",
            "message": "Gateway refused issue (OAuth bind missing or claim expired?)",
        }
    files = (
        ("device.crt.pem", C.CERT_FILE, 0o644),
        ("device.key.pem", C.KEY_FILE, 0o600),
        ("ca.crt.pem", C.CA_FILE, 0o644),
    )
    # A partial response must not publish even the first file. A cert and
    # key alone would wake the reconnect loop before the CA was checked.
    for key, _, _ in files:
        if not _nonblank(data.get(key)):
            return {
                "ok": False,
                "error": "issue_incomplete",
                "message": "Missing %s in issue response" % key,
            }
    with devices_lock(C.CLIENT_CONF):
        if generation != binding_sources.binding_generation() or _reset_in_progress():
            return {"ok": False, "error": "enrollment_changed"}
        # Keep the issued claim: it is required for a later local unlink.
        issued = {"claim_token": token, "controller_sn": sn, "issued": True}
        try:
            _publish_binding([(path, data[key], mode) for key, path, mode in files], issued)
        except OSError:
            log.exception("Failed to publish Alice enrollment")
            return {"ok": False, "error": "issue_failed",
                    "message": "Cannot install the enrollment files"}
    return {
        "ok": True,
        "controller_sn": sn,
        "cert_present": cert_paths_present(),
        "message": "mTLS certs installed — enable client and restart sa02m-alice-client",
        "restart_unit": "sa02m-alice-client",
    }


def unlink_controller() -> Dict[str, Any]:
    """Ask the gateway to unlink, then erase the local binding on success.

    When the gateway is down — return an error and wipe NOTHING; the same
    "never erase on an outage" rule the gateway-driven path holds. Both refusals
    below (unreachable, HTTP >= 400) return BEFORE the wipe, and the HTTP call
    itself must stay ahead of it: the claim_token that authenticates
    /controller/unlink lives in pending_claim.json, which the wipe deletes.

    Since 1.0.6.32 this shares the binding-reset core with the gateway-driven
    path — same erase-list, same durable marker, same never-on-doubt rule.
    Leaving certificates behind after a CONFIRMED unlink is exactly what
    produced the false «привязан» card: the page treats a certificate on disk as
    proof of binding.

    NOTE the two namespaces one word apart: `unlink_failed` below is this API's
    ERROR TOKEN for a gateway refusal, distinct from the client status STATE of
    the same name (a wipe that could not complete).
    """
    generation = binding_sources.binding_generation()
    probe = probe_gateway()
    if not probe.get("available"):
        return {
            "ok": False,
            "error": "gateway_unavailable",
            "message": (
                "Cannot unlink via gateway — gateway is unreachable. "
                "You may disable the local client, but cloud unlink did not complete."
            ),
            "probe": probe,
            "local_disabled": False,
        }
    _, http, _ = gateway_urls()
    url = http.rstrip("/") + C.GATEWAY_UNLINK_PATH
    pending = _claim_after_probe(generation)
    if pending is None:
        return {"ok": False, "error": "enrollment_changed"}
    payload = {
        "controller_sn": pending.get("controller_sn") or _controller_sn(),
    }
    if pending.get("claim_token"):
        payload["claim_token"] = pending["claim_token"]
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=C.GATEWAY_PROBE_TIMEOUT_S) as resp:
                code = getattr(resp, "status", 200)
                raw = resp.read() if hasattr(resp, "read") else b""
        except urllib.error.HTTPError as exc:
            code = int(exc.code or 0)
            raw = exc.read() if exc.fp is not None else b""
        detail = _unlink_gateway_detail(raw)
        already = _gateway_already_unlinked(code, _unlink_gateway_json_detail(raw), url)
        if not already and not _gateway_confirmed_unlink(code, raw, payload["controller_sn"]):
            return {
                "ok": False,
                "error": "unlink_failed",
                "message": (
                    str(detail).strip()
                    or ("Gateway unlink HTTP %s" % code)
                ),
                "http_status": code,
                "url": url,
            }
        with devices_lock(C.CLIENT_CONF):
            current = binding_sources.binding_generation()
            if current != generation and any(current):
                return {"ok": False, "error": "enrollment_changed"}
            if not any(current) and unlink_marker()[0]:
                # The gateway can deliver the event before the POST returns.
                # Preserve its receipt and do not run the reset a second time.
                return _unlink_success()
            return _commit_local_unlink()
    except Exception as exc:
        return {
            "ok": False,
            "error": "unlink_failed",
            "message": str(exc),
            "url": url,
        }


def _gateway_confirmed_unlink(code: int, raw: bytes, sn: str) -> bool:
    """A completed unlink, including the legacy empty JSON object response."""
    if code != 200:
        return False
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return False
    return data == {} or (
        isinstance(data, dict) and data.get("ok") is True and data.get("controller_sn", sn) == sn
    )


def _unlink_gateway_json_detail(raw: Any) -> str:
    """The gateway's own `detail` — a str (or the first of a list) parsed
    from a JSON object body — else "". Never the raw text: an HTML 404 page
    or a proxy error that happens to contain the words is not the gateway
    speaking, and only the gateway's word may confirm an unlink."""
    if isinstance(raw, bytes):
        text = raw.decode("utf-8", errors="replace")
    else:
        text = str(raw or "")
    try:
        data = json.loads(text.strip() or "null")
    except (TypeError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    detail = data.get("detail")
    if isinstance(detail, str):
        return detail
    if isinstance(detail, list) and detail and isinstance(detail[0], str):
        return detail[0]
    return ""


def _unlink_gateway_detail(raw: Any) -> str:
    """The text shown to the operator on a refusal: the JSON `detail` when
    there is one, else the first 240 chars of the body. Display only — the
    unlink DECISION reads `_unlink_gateway_json_detail`."""
    if isinstance(raw, bytes):
        text = raw.decode("utf-8", errors="replace")
    else:
        text = str(raw or "")
    text = text.strip()
    if not text:
        return ""
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return text[:240]
    if isinstance(data, dict):
        detail = data.get("detail")
        if isinstance(detail, str):
            return detail
        if isinstance(detail, list) and detail:
            return str(detail[0])[:240]
    return text[:240]


def _gateway_already_unlinked(code: int, json_detail: str, url: str) -> bool:
    """The live gateway answers HTTP 404 `controller not linked` when the
    cloud record is already gone. That is a confirmed unlink, not a missing
    route — urllib raises HTTPError 404 and the card used to show
    `HTTP Error 404: Not Found` while leaving the mTLS files on disk.

    Honoured only over `https` (urlopen's default verifying TLS context is
    what makes the 404 the gateway's: `[gateway] http_url` is
    operator-settable, and a plain-http value would let a LAN peer answer
    the unlink POST and wipe the enrollment) and only on the parsed JSON
    `detail` (`_unlink_gateway_json_detail`), never the raw body."""
    if int(code or 0) != 404:
        return False
    if urlparse(str(url or "")).scheme.lower() != "https":
        return False
    text = (json_detail or "").strip().lower()
    return text in ("controller not linked", "controller already unlinked", "already unlinked")


def _commit_local_unlink() -> Dict[str, Any]:
    spec = binding_sources.yandex_source()
    rc = binding_core.stand_down(
        spec, C.REFUSAL_CLASS_UNLINKED, binding_sources.SOURCE_LOCAL
    )
    if rc != "repair":
        # The gateway unlinked us but the files are still on disk. Say
        # so: never «отвязано» on a board that is not.
        #
        # This process cannot finish the job and must not pretend it
        # will: it exits the moment it answers, and /run/sa02m-alice is
        # root-only so it cannot even write the status file. What it CAN
        # do is hand the stand-down over durably — the core wrote it
        # into the client INI — and the running client adopts it on its
        # next watchdog tick and retries.
        #
        # So the answer distinguishes the two outcomes instead of
        # promising one of them: `wipe_failed` = handed over, the client
        # retries; `wipe_failed_not_recorded` = the hand-over failed too
        # (the same read-only filesystem, most likely), nothing is
        # retrying, and the operator has to press the button again. Read
        # BACK from disk rather than trusted — a claim about a write is
        # only worth what a read confirms.
        handed_over = bool(binding_sources.read_pending()[0])
        return {
            "ok": False,
            "error": "wipe_failed" if handed_over else "wipe_failed_not_recorded",
            "message": (
                "Gateway unlinked the controller, but the local binding "
                "could not be erased; the running client has taken the "
                "retry over."
                if handed_over else
                "Gateway unlinked the controller, but the local binding "
                "could not be erased and the retry could not be recorded; "
                "nothing is retrying — repeat the unlink."
            ),
            "client_enabled": client_enabled(),
        }
    return _unlink_success()


def _unlink_success() -> Dict[str, Any]:
    # client_enabled stays ON: the client goes quiet because the binding
    # is gone, not because the flag was cleared — with no certificate
    # the loop routes into its soft wait on every transport
    # (client/main.py::_should_wait_for_cert). Switching the flag off
    # would HIDE the link row on the card (app/alice.js) — the very
    # «Привязать» button the next owner needs. The operator can still
    # disable the unit from the card or SSH after this.
    return {
        "ok": True,
        "message": "Unlinked; local cloud binding erased",
        "client_enabled": client_enabled(),
    }


def _listed_groups(doc: Dict[str, Any]) -> list:
    out = []
    for g in doc.get("groups") or []:
        if not isinstance(g, dict) or not g.get("id"):
            continue
        ids = []
        for item in g.get("device_ids") if isinstance(g.get("device_ids"), list) else []:
            if isinstance(item, str) and item:
                ids.append(item)
        row = {"id": str(g["id"]), "name": str(g.get("name") or ""), "device_ids": ids}
        if g.get("icon") in C.GROUP_ICONS:
            row["icon"] = g["icon"]
        out.append(row)
    return out


def apply_groups(body: Dict[str, Any]) -> Dict[str, Any]:
    """One atomic write: upsert or delete a lighting group.

    Membership lives only on the group (`device_ids`). Delete drops the
    group and never the devices. Unknown device ids are refused.
    """
    if not isinstance(body, dict):
        return {"ok": False, "error": "invalid_group", "message": "group must be an object"}
    delete = body.get("delete") is True
    gid = body.get("id")
    if gid is not None:
        if not isinstance(gid, str) or not models._ID_RE.match(gid.strip()):
            return {"ok": False, "error": "invalid_group", "message": "invalid group id"}
        gid = gid.strip()
    if delete:
        if not gid:
            return {"ok": False, "error": "not_found", "message": "group id required"}
        return delete_group(gid)
    name = body.get("name")
    if not isinstance(name, str):
        return {"ok": False, "error": "invalid_name", "message": "invalid group name"}
    name = name.strip()
    if not name or not models._NAME_RE.match(name):
        return {"ok": False, "error": "invalid_name", "message": "invalid group name"}
    if not gid:
        gid = models.new_id()
    devices = body.get("device_ids")
    if devices is None:
        devices = body.get("devices")
    bind = None
    if devices is not None:
        if not isinstance(devices, list):
            return {"ok": False, "error": "invalid_devices", "message": "device_ids must be a list"}
        bind = []
        for item in devices:
            if not isinstance(item, str) or not models._ID_RE.match(item.strip()):
                return {"ok": False, "error": "invalid_device", "message": "invalid device id"}
            bind.append(item.strip())
    with devices_lock():
        doc = load_devices()
        groups = doc.setdefault("groups", [])
        existing = None
        idx = None
        for i, g in enumerate(groups):
            if isinstance(g, dict) and g.get("id") == gid:
                existing = g
                idx = i
                break
        if body.get("id") and existing is None:
            return {"ok": False, "error": "not_found", "message": "group not found"}
        if existing is None and len(groups) >= C.COLLECTION_CAP:
            return {"ok": False, "error": "too_many",
                    "message": "too many groups (cap %d)" % C.COLLECTION_CAP}
        if bind is not None:
            known = {
                d.get("id") for d in (doc.get("devices") or []) if isinstance(d, dict) and d.get("id")
            }
            for did in bind:
                if did not in known:
                    return {"ok": False, "error": "not_found", "message": "device not found"}
        row = {"id": gid, "name": name, "device_ids": list(bind) if bind is not None else (
            list(existing.get("device_ids") or []) if existing else [])}
        # Group tile icon (`light`/`ahu`, docs/contracts/alice-gateway.md §groups):
        # set when the body carries a valid one, preserved from the stored group
        # when the body omits it — same upsert rule as `device_ids`.
        icon = body.get("icon")
        if icon in C.GROUP_ICONS:
            row["icon"] = icon
        elif existing and existing.get("icon") in C.GROUP_ICONS:
            row["icon"] = existing["icon"]
        if existing is None:
            groups.append(row)
        else:
            groups[idx] = row
        save_devices(doc)
    group_out = {"id": row["id"], "name": row["name"],
                 "device_ids": list(row["device_ids"])}
    if "icon" in row:
        group_out["icon"] = row["icon"]
    return {"ok": True, "group": group_out,
            "groups": _listed_groups(doc)}


def delete_group(group_id: str) -> Dict[str, Any]:
    with devices_lock():
        doc = load_devices()
        before = len(doc.get("groups") or [])
        doc["groups"] = [
            g for g in (doc.get("groups") or [])
            if not (isinstance(g, dict) and g.get("id") == group_id)
        ]
        if len(doc["groups"]) == before:
            return {"ok": False, "error": "not_found", "message": "group not found"}
        save_devices(doc)
    return {"ok": True, "groups": _listed_groups(doc)}


def _listed_rooms(doc: Dict[str, Any]) -> list:
    out = []
    for r in doc.get("rooms") or []:
        if isinstance(r, dict) and r.get("id"):
            out.append({"id": str(r["id"]), "name": str(r.get("name") or "")})
    return out


def _listed_room_devices(doc: Dict[str, Any]) -> list:
    names = {
        r.get("id"): str(r.get("name") or "")
        for r in (doc.get("rooms") or [])
        if isinstance(r, dict) and r.get("id")
    }
    out = []
    for d in doc.get("devices") or []:
        if not isinstance(d, dict) or not d.get("id"):
            continue
        rid = d.get("room_id") if isinstance(d.get("room_id"), str) else ""
        out.append({"id": d["id"], "room_id": rid, "room": names.get(rid, "")})
    return out


def _rebind_room_devices(doc: Dict[str, Any], room_id: str,
                         bind: List[str]) -> Optional[Dict[str, Any]]:
    """Rewrite BOTH sides of one room's membership; `bind` is the complete set.

    Members get `room_id`, former members DROP the key (an empty string would
    still serialise), the room's own list becomes `bind`, and every other room
    loses the ids that just joined. Returns an error payload — nothing mutated
    — when an id names no known device; `None` on success. One home for the
    rebind: `apply_rooms` (the atomic room-editor path) and `upsert_room` (a
    create/rename body that carries `devices`) both call it, so the two can
    never drift (docs/contracts/alice-mqtt-mapping.md §Room membership).
    """
    known = {
        d.get("id") for d in (doc.get("devices") or []) if isinstance(d, dict) and d.get("id")
    }
    for did in bind:
        if did not in known:
            return {"ok": False, "error": "not_found", "message": "device not found"}
    bind_set = set(bind)
    for d in doc.get("devices") or []:
        if not isinstance(d, dict):
            continue
        if d.get("id") in bind_set:
            d["room_id"] = room_id
        elif d.get("room_id") == room_id:
            # Unassigned devices DROP the key (an empty string would still
            # serialise into the stored doc — docs/contracts/cloud-scenarios.md).
            d.pop("room_id", None)
    for r in doc.get("rooms") or []:
        if not isinstance(r, dict):
            continue
        if r.get("id") == room_id:
            r["devices"] = list(bind)
        elif isinstance(r.get("devices"), list):
            r["devices"] = [x for x in r["devices"] if x not in bind_set]
    return None


def apply_rooms(body: Dict[str, Any]) -> Dict[str, Any]:
    """One atomic write: upsert or delete a room and bind listed devices.

    Checking a device sets its `room_id` to this room (a move, if it was
    elsewhere). Unchecking removes it from THIS room only — it becomes
    unassigned, never deleted. A room delete unassigns its devices; it
    never unlinks the controller or wipes the catalogue.
    """
    if not isinstance(body, dict):
        return {"ok": False, "error": "invalid_room", "message": "room must be an object"}
    delete = body.get("delete") is True
    rid = body.get("id")
    if rid is not None:
        if not isinstance(rid, str) or not models._ID_RE.match(rid.strip()):
            return {"ok": False, "error": "invalid_room", "message": "invalid room id"}
        rid = rid.strip()
    if delete:
        if not rid:
            return {"ok": False, "error": "not_found", "message": "room id required"}
        return delete_room(rid)
    name = body.get("name")
    if not isinstance(name, str):
        return {"ok": False, "error": "invalid_name", "message": "invalid room name"}
    room_in: Dict[str, Any] = {"name": name}
    if rid:
        room_in["id"] = rid
    cleaned, err = models.validate_room(room_in)
    if err:
        key = "invalid_name" if "name" in (err or "") else "invalid_room"
        return {"ok": False, "error": key, "message": err}
    devices = body.get("devices")
    bind = None
    if devices is not None:
        if not isinstance(devices, list):
            return {"ok": False, "error": "invalid_devices", "message": "devices must be a list"}
        bind = []
        for item in devices:
            if not isinstance(item, str) or not models._ID_RE.match(item.strip()):
                return {"ok": False, "error": "invalid_device", "message": "invalid device id"}
            bind.append(item.strip())
    with devices_lock():
        doc = load_devices()
        rooms = doc.setdefault("rooms", [])
        existing = None
        idx = None
        for i, r in enumerate(rooms):
            if isinstance(r, dict) and r.get("id") == cleaned["id"]:
                existing = r
                idx = i
                break
        if rid and existing is None:
            return {"ok": False, "error": "not_found", "message": "room not found"}
        if existing is None and len(rooms) >= C.COLLECTION_CAP:
            return {"ok": False, "error": "too_many",
                    "message": "too many rooms (cap %d)" % C.COLLECTION_CAP}
        if existing is None:
            rooms.append(cleaned)
            existing = cleaned
            idx = len(rooms) - 1
        else:
            existing["name"] = cleaned["name"]
            rooms[idx] = existing
        if bind is not None:
            refused = _rebind_room_devices(doc, cleaned["id"], bind)
            if refused is not None:
                return refused
        save_devices(doc)
    room_out = {"id": cleaned["id"], "name": cleaned["name"]}
    return {
        "ok": True,
        "room": room_out,
        "rooms": _listed_rooms(doc),
        "devices": _listed_room_devices(doc),
    }


def upsert_room(room: Dict[str, Any]) -> Dict[str, Any]:
    """Create or rename a room; membership follows the BODY, never the default.

    `validate_room` fills `devices: []` when the body omits the key, so storing
    the validated row wholesale wiped an existing room's membership on a plain
    rename while every device kept a `room_id` naming it — the room side of the
    desync class `upsert_device` had. So: a body that OMITS `devices` preserves
    the stored list (and a pre-list room keeps its shape); a body that CARRIES
    one rebinds both sides through the same helper the atomic room-editor path
    uses (docs/contracts/alice-mqtt-mapping.md §Room membership).
    """
    cleaned, err = models.validate_room(room)
    if err:
        return {"ok": False, "error": "invalid_room", "message": err}
    # `validate_room` cannot tell the caller apart afterwards — it defaults the
    # key — so the omitted-vs-carried question is asked of the raw body.
    rebind = isinstance(room, dict) and room.get("devices") is not None
    with devices_lock():
        doc = load_devices()
        rooms = doc.setdefault("rooms", [])
        stored = None
        for r in rooms:
            if isinstance(r, dict) and r.get("id") == cleaned["id"]:
                stored = r
                break
        if stored is None:
            if len(rooms) >= C.COLLECTION_CAP:
                return {"ok": False, "error": "too_many",
                        "message": "too many rooms (cap %d)" % C.COLLECTION_CAP}
            stored = cleaned
            rooms.append(stored)
        else:
            stored["name"] = cleaned["name"]
        if rebind:
            refused = _rebind_room_devices(doc, stored["id"], list(cleaned["devices"]))
            if refused is not None:
                return refused
        save_devices(doc)
        # The payload keeps its shape for the hub — `devices` was always
        # present (it echoed the body); it now reports the row's real
        # membership, `[]` for a room stored before the list existed.
        listed = stored.get("devices")
        return {"ok": True, "room": {
            "id": stored["id"], "name": stored["name"],
            "devices": list(listed) if isinstance(listed, list) else [],
        }}


def delete_room(room_id: str) -> Dict[str, Any]:
    with devices_lock():
        doc = load_devices()
        before = len(doc.get("rooms") or [])
        doc["rooms"] = [
            r for r in (doc.get("rooms") or [])
            if not (isinstance(r, dict) and r.get("id") == room_id)
        ]
        if len(doc["rooms"]) == before:
            return {"ok": False, "error": "not_found", "message": "room not found"}
        for d in doc.get("devices") or []:
            if isinstance(d, dict) and d.get("room_id") == room_id:
                d.pop("room_id", None)
        save_devices(doc)
    return {
        "ok": True,
        "rooms": _listed_rooms(doc),
        "devices": _listed_room_devices(doc),
    }


def _sync_room_membership(doc: Dict[str, Any], device_id: str, room_id: str) -> None:
    """Make every `room.devices` list agree with the device's `room_id`.

    Membership is stored on BOTH sides (`apply_rooms` writes both), so a device
    that moved rooms has to leave its old room's list as well as join the new
    one; `room_id` empty means it joins none. A room that carries no `devices`
    key keeps that shape unless it is the one being joined.
    """
    for r in doc.get("rooms") or []:
        if not isinstance(r, dict):
            continue
        listed = r.get("devices")
        joining = bool(room_id) and r.get("id") == room_id
        if not isinstance(listed, list) and not joining:
            continue
        ids = [x for x in listed if x != device_id] if isinstance(listed, list) else []
        if joining:
            ids.append(device_id)
        r["devices"] = ids


def upsert_device(dev: Dict[str, Any]) -> Dict[str, Any]:
    cleaned, err = models.validate_device(dev)
    if err:
        return {"ok": False, "error": "invalid_device", "message": err}
    with devices_lock():
        doc = load_devices()
        # `validate_device` can only check the id's SHAPE. A shape-valid id
        # naming no room would leave the device in a room the UI cannot
        # resolve (the name comes back empty) — refuse it instead of storing
        # the dangling reference. Checked under the lock: only the loaded
        # document knows which rooms exist.
        rid = str(cleaned.get("room_id") or "")
        if rid and not any(
            isinstance(r, dict) and r.get("id") == rid for r in (doc.get("rooms") or [])
        ):
            return {"ok": False, "error": "invalid_room", "message": "room not found"}
        devices = doc.setdefault("devices", [])
        replaced = False
        for i, d in enumerate(devices):
            if isinstance(d, dict) and d.get("id") == cleaned["id"]:
                devices[i] = cleaned
                replaced = True
                break
        if not replaced:
            devices.append(cleaned)
        # BOTH branches re-attach: the edit branch used to return above this
        # point, so a device moved to another room stayed listed by its old
        # one forever (docs/contracts/alice-mqtt-mapping.md §Room membership).
        _sync_room_membership(doc, cleaned["id"], rid)
        save_devices(doc)
        return {"ok": True, "device": cleaned}


def rename_device(device_id: str, name: Any) -> Dict[str, Any]:
    """Patch only the catalogue `name`. Bindings, type and icon stay as stored.

    The success payload is exactly {ok, name} — the hub cache patches itself
    from those keys (docs/contracts/cloud-scenarios.md §Channel).
    """
    did = str(device_id or "").strip()
    if not models._ID_RE.match(did):
        return {"ok": False, "error": "not_found", "message": "device not found"}
    if not isinstance(name, str):
        return {"ok": False, "error": "invalid_name", "message": "invalid device name"}
    cleaned = name.strip()
    if not cleaned or not models._NAME_RE.match(cleaned):
        return {"ok": False, "error": "invalid_name", "message": "invalid device name"}
    with devices_lock():
        doc = load_devices()
        for d in doc.get("devices") or []:
            if isinstance(d, dict) and d.get("id") == did:
                d["name"] = cleaned
                save_devices(doc)
                return {"ok": True, "name": cleaned}
    return {"ok": False, "error": "not_found", "message": "device not found"}


def set_scene_homekit(scene_id: Any, visible: Any) -> Dict[str, Any]:
    """Tick / untick one scene for Apple Home (`homekit_scenes`, the device
    document — docs/contracts/homekit-bridge.md §2). Not a binding mutation:
    the CGI's restart list does not name it, so no Alice unit restarts, and
    the Alice catalogue never reads the list.

    Ids that are no longer `type: scene` rows are pruned ONLY when the store
    was read (`scene_devices.read_rules_doc` decides): a corrupt or unopenable
    store or a missing rules stack prunes nothing (and a tick then answers
    not_found — nothing can be verified to tick).
    """
    if not models.id_ok(scene_id):
        return {"ok": False, "error": "invalid_id", "message": "invalid scene_id"}
    if not isinstance(visible, bool):
        return {"ok": False, "error": "invalid_visible", "message": "visible must be a bool"}
    rules_doc, readable = scene_devices.read_rules_doc()
    if not readable:
        log.error("scenario store not read, homekit_scenes not pruned")
    scene_ids = [row["scene_id"] for row in scene_devices.scene_catalog(rules_doc)] if readable else []
    with devices_lock():
        doc = load_devices()
        current = scene_devices.homekit_ticked(doc)
        if readable:
            current = [sid for sid in current if sid in scene_ids]
        if visible:
            if not readable or scene_id not in scene_ids:
                return {"ok": False, "error": "not_found", "message": "scene not found"}
            if scene_id not in current:
                current.append(scene_id)
        else:
            current = [sid for sid in current if sid != scene_id]
        cleaned, err = models.validate_homekit_scenes(current)
        if err:
            return {"ok": False, "error": err, "message": "invalid homekit_scenes"}
        doc["homekit_scenes"] = cleaned
        save_devices(doc)
    return {"ok": True, "homekit_scenes": cleaned}


def set_homekit_visible(visible: Any) -> Dict[str, Any]:
    """Tick / untick many devices for Apple Home in ONE write (`homekit_visible`
    — docs/contracts/homekit-bridge.md §2), for the «Apple HomeKit» card's
    device list: one request instead of one `upsert_device` per device, which
    timed out behind nginx on a loaded board (bench 1.135).

    `visible` maps existing device ids to a strict bool. All-or-nothing: an
    unknown id refuses the whole request. Only the named rows change, and only
    that key — no other row is re-validated, so a stored row the current
    validator would refuse does not block its neighbours. Not a binding
    mutation: the CGI's restart list does not name it (the Alice catalogue
    never reads `homekit_visible`; the bridge rebuilds on the document change).
    """
    cleaned, err = models.validate_homekit_visible(visible)
    if err:
        return {"ok": False, "error": err, "message": "invalid homekit_visible"}
    with devices_lock():
        doc = load_devices()
        rows = {d.get("id"): d for d in doc.get("devices") or [] if isinstance(d, dict)}
        if any(did not in rows for did in cleaned):
            return {"ok": False, "error": "not_found", "message": "device not found"}
        changed = 0
        for did, flag in cleaned.items():
            if rows[did].get("homekit_visible") is not flag:
                rows[did]["homekit_visible"] = flag
                changed += 1
        if changed:
            save_devices(doc)
        shown = sorted(did for did, d in rows.items()
                       if isinstance(did, str) and d.get("homekit_visible") is True)
    return {"ok": True, "changed": changed, "visible": shown}


def delete_device(device_id: str) -> Dict[str, Any]:
    with devices_lock():
        doc = load_devices()
        before = len(doc.get("devices") or [])
        doc["devices"] = [
            d for d in (doc.get("devices") or [])
            if not (isinstance(d, dict) and d.get("id") == device_id)
        ]
        if len(doc["devices"]) == before:
            return {"ok": False, "error": "not_found", "message": "device not found"}
        for r in doc.get("rooms") or []:
            if isinstance(r, dict) and isinstance(r.get("devices"), list):
                r["devices"] = [x for x in r["devices"] if x != device_id]
        for g in doc.get("groups") or []:
            if isinstance(g, dict) and isinstance(g.get("device_ids"), list):
                g["device_ids"] = [x for x in g["device_ids"] if x != device_id]
        save_devices(doc)
    return {"ok": True}


def reset_mappings() -> Dict[str, Any]:
    """Factory-reset helper: clear devices, keep certs, disable both clients
    (the cloud flag mirrors client_enabled — same conf, same policy row)."""
    with devices_lock():
        save_devices(empty_devices())
    set_client_enabled(False)
    set_cloud_control_enabled(False)
    return {
        "ok": True,
        "client_enabled": False,
        "cloud_control_enabled": False,
        "devices": empty_devices(),
    }


# ── Cloud scenario channel (alice_devices_scenarios) ────────────────────────
# Event payloads arrive with a hub-minted request_id; the handlers below only
# touch the local JSON documents and answer the dict the hub cache patches
# from (docs/contracts/alice-gateway.md, docs/contracts/cloud-scenarios.md).
# rename/rooms/groups are served by the same functions the local CGI uses
# (above) — one write path, one validation rule set.


def listed_scenarios() -> Optional[Dict[str, Any]]:
    """Scenario store snapshot for the cloud-profile list payload.

    None when the rules stack is not installed or has never written its store
    — the hub reads the ABSENT key as «scenarios unsupported» and the editor
    shows «контроллер не поддерживает сценарии» (cloud-scenarios.md).
    """
    store = _rules_store()
    if store is None:
        return None
    path = getattr(store, "DEFAULT_PATH", "")
    if not path or not os.path.exists(path):
        return None
    try:
        doc = store.load()
        return {
            "scenarios": store.listed(doc),
            "runs": list(doc.get("runs") or [])[-20:],
            "notify_queue": list(doc.get("notify_queue") or []),
            "library": doc.get("library") or "",
            "rules_engine": int(getattr(store, "RULES_ENGINE", 1)),
        }
    except Exception as exc:
        log.error("listed_scenarios failed: %s", exc)
        return None


def apply_scenarios(data: Dict[str, Any]) -> Dict[str, Any]:
    """`alice_devices_scenarios`: hand the document to sa02m_rules.store.

    The store answers the full ok payload (scenarios + runs + notify_queue +
    library); `rules_engine` rides along so the hub cache records the board
    engine version on every exchange, not only on the list fetch.
    """
    store = _rules_store()
    if store is None:
        return {"ok": False, "error": "rules_unavailable"}
    if not isinstance(data, dict):
        return {"ok": False, "error": "bad json"}
    body = {k: v for k, v in data.items() if k != "request_id"}
    try:
        result = store.apply_command(body)
    except Exception as exc:
        log.error("apply_scenarios failed: %s", exc)
        return {"ok": False, "error": "internal"}
    if isinstance(result, dict) and result.get("ok"):
        result.setdefault("rules_engine", int(getattr(store, "RULES_ENGINE", 1)))
    return result if isinstance(result, dict) else {"ok": False, "error": "internal"}


def dispatch(method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Tuple[int, Dict[str, Any]]:
    """Route REST-like paths used by CGI/UI."""
    body = body or {}
    path = path.rstrip("/") or "/"
    m = method.upper()

    if path in ("/", "/integrations/alice", "/integrations/alice/") and m == "GET":
        return 200, full_config()
    if path.endswith("/available") and m == "GET":
        return 200, probe_gateway()
    if path.endswith("/enable_client"):
        if m == "GET":
            return 200, {"ok": True, "client_enabled": client_enabled()}
        if m == "POST":
            enabled = body.get("client_enabled", body.get("enabled", True))
            return 200, set_enable(bool(enabled))
    if path.endswith("/link") and m == "POST":
        return 200, start_link()
    if path.endswith("/unlink_controller") and m in ("PUT", "POST"):
        return 200, unlink_controller()
    if path.endswith("/mqtt-topics") and m == "GET":
        return 200, list_mqtt_topics()
    if path.endswith("/mqtt-inventory") and m == "GET":
        return 200, build_mqtt_inventory()
    if path.endswith("/room"):
        if m in ("POST", "PUT"):
            return 200, upsert_room(body.get("room") or body)
        if m == "DELETE":
            return 200, delete_room(str(body.get("id") or ""))
    if path.endswith("/device"):
        if m in ("POST", "PUT"):
            return 200, upsert_device(body.get("device") or body)
        if m == "DELETE":
            return 200, delete_device(str(body.get("id") or ""))
    if path.endswith("/reset_mappings") and m == "POST":
        return 200, reset_mappings()

    # action-style (CGI JSON)
    action = str(body.get("action") or "")
    if action == "status" or (m == "GET" and path in ("", "/")):
        return 200, full_config()
    if action == "available":
        return 200, probe_gateway()
    if action == "enable":
        return 200, set_enable(True)
    if action == "disable":
        return 200, set_enable(False)
    if action == "cloud_control_enable":
        return 200, set_cloud_control(True)
    if action == "cloud_control_disable":
        return 200, set_cloud_control(False)
    if action == "link":
        return 200, start_link()
    if action == "complete_link":
        return 200, complete_link()
    if action == "unlink":
        return 200, unlink_controller()
    if action == "mqtt_topics":
        return 200, list_mqtt_topics()
    if action == "mqtt_inventory":
        return 200, build_mqtt_inventory()
    if action == "upsert_room":
        return 200, upsert_room(body.get("room") or body)
    if action == "delete_room":
        return 200, delete_room(str(body.get("id") or ""))
    if action == "upsert_device":
        return 200, upsert_device(body.get("device") or body)
    if action == "delete_device":
        return 200, delete_device(str(body.get("id") or ""))
    if action == "rename_device":
        return 200, rename_device(str(body.get("id") or body.get("device") or ""), body.get("name"))
    if action == "set_scene_homekit":
        return 200, set_scene_homekit(body.get("scene_id"), body.get("visible"))
    if action == "set_homekit_visible":
        return 200, set_homekit_visible(body.get("visible"))

    return 404, {"ok": False, "error": "not_found", "message": "unknown path %s" % path}


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # noqa: A003
        return

    def _handle(self) -> None:
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        body: Dict[str, Any] = {}
        if raw:
            try:
                body = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"ok":false,"error":"invalid_json"}')
                return
        code, result = dispatch(self.command, parsed.path, body)
        data = json.dumps(result, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = _handle  # noqa: N815
    do_POST = _handle  # noqa: N815
    do_PUT = _handle  # noqa: N815
    do_DELETE = _handle  # noqa: N815


# AF_UNIX (and socketserver.UnixStreamServer) exist only on POSIX; the target is
# Linux. Guard the class so this module still imports on a Windows dev box, where
# the server is never run. `_UnixConfigServer` is simply absent off-POSIX.
_HAVE_AF_UNIX = hasattr(socketserver, "UnixStreamServer")

if _HAVE_AF_UNIX:

    class _UnixConfigServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        """HTTP over AF_UNIX for the local config API. Filesystem permissions on the
        socket ARE the access control — see serve_unix(). Why not http.server: it is
        AF_INET only; the flasher daemon uses the same AF_UNIX shape for the same
        reason (opt/sa02m-flasher/sa02m_flasher/service.py)."""

        daemon_threads = True
        allow_reuse_address = True

        def get_request(self) -> Tuple[Any, Any]:
            sock, _ = self.socket.accept()
            return sock, ("unix", 0)


def serve_unix(sock_path: str = "/run/sa02m-alice/config.sock") -> None:
    """Local config API over a root-only AF_UNIX socket (sa02m-alice-config.service).

    The web UI does NOT talk to this socket — sa02m_alice_api.cgi dispatches
    in-process behind session auth. This endpoint is for root-local tooling / a
    future nginx proxy.

    It previously bound 127.0.0.1:8012 over TCP with NO authentication of any kind
    (the name "serve_unix" was itself a lie), so ANY local process — www-data
    (bypassing the session + CSRF the CGI enforces), mosquitto, nodered, CODESYS —
    could drive enable/disable/link/unlink/upsert_device/delete_device as root
    (audit 2026-08-28, M5). It now binds an AF_UNIX socket at mode 0600 owned by the
    service user (root), so the only reach is a process already running as root. A
    future caller that legitimately needs it gets an explicit group grant then;
    nothing today does.
    """
    if not _HAVE_AF_UNIX:
        raise RuntimeError("AF_UNIX sockets are unavailable on this platform")
    parent = os.path.dirname(sock_path) or "/run/sa02m-alice"
    os.makedirs(parent, exist_ok=True)
    # An upgraded board can still carry the breadcrumb the TCP era wrote beside
    # the socket ("<sock>.tcp", holding the old loopback endpoint named in the
    # docstring above). Nothing reads it any more, but leaving it advertises a
    # listener that no longer exists. /run is tmpfs so a reboot would clear it
    # anyway — remove it here so the first start after the upgrade does
    # (security review 1.0.6.24, F6). The port literal is deliberately NOT
    # repeated: tests/test_config_api_socket.py asserts this function's body
    # names it nowhere, which is what keeps the retired endpoint from creeping
    # back in.
    try:
        os.unlink(sock_path + ".tcp")
    except OSError:
        pass
    # bind() creates the path before listen(). Prepare both in a private
    # directory and publish the ready listener without changing process umask.
    httpd = None
    try:
        with tempfile.TemporaryDirectory(dir=parent, prefix=".") as stage:
            pending = os.path.join(stage, "s")
            httpd = _UnixConfigServer(pending, _Handler)
            os.chmod(pending, stat.S_IRUSR | stat.S_IWUSR)
            os.replace(pending, sock_path)
        httpd.serve_forever()
    finally:
        if httpd is not None:
            httpd.server_close()


def main() -> int:
    serve_unix()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
