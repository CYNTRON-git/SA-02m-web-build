"""Bound local lighting scenes. Execute on the Rules thread, never via a shell or a run file."""
import grp
import json
import logging
import os
from pathlib import Path
import pwd
import re
import secrets
import socket
import stat
import struct
import time

from . import store

ROOT = Path("/run/sa02m-rules-ui")
LOG = logging.getLogger(__name__)
GEARS = {"dali_da1_0", "dali_da1_1", "dali_da3_u"}


def check(value, reason="invalid"):
    if not value:
        raise ValueError(reason)


def unique(pairs):
    obj = dict(pairs)
    check(len(obj) == len(pairs))
    return obj


def decimal(value):
    check(type(value) in (float, int) and 0 <= value <= 100 and value * 10 % 1 == 0)
    return value


def match(scene, home):
    if (scene.get("type") != "scene" or scene.get("trigger") or scene.get("end")
            or not re.fullmatch(r"dali-[a-f0-9]{24}", str(scene.get("id")))
            or len(scene.get("action", [])) != 1):
        return None
    a = scene["action"][0]
    if a != dict(kind="set", device=home, cap="range", instance="brightness", value=a.get("value")):
        return None
    return dict(id=scene["id"], name=scene["name"], value=decimal(a["value"]),
                enabled=scene.get("enabled") is True)


def request(app, body, deadline):
    from sa02m_alice.common import config_store
    from sa02m_alice.config import wb_inventory

    op = body.get("op")
    extra = {"list": set(), "create": {"name", "value"}, "run": {"id", "expected"}, "delete": {"id", "expected"}}
    check(isinstance(op, str) and op in extra and set(body) == {"op", "home", "gear", "parent"} | extra[op])
    home, gear, parent = body["home"], body["gear"], body["parent"]
    check(gear in GEARS and type(home) is str and store.ID_RE.fullmatch(home))
    check(isinstance(parent, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", parent))
    with config_store.devices_lock(), store.command_lock(app.path):
        lamps = [d for d in config_store.load_devices()["devices"] if d.get("id") == home]
        check(len(lamps) == 1 and wb_inventory.dali_gear(lamps[0]) == gear, "binding")
        topic = f"/devices/{parent}/controls/{gear}_level"
        check(any(c.get("mqtt") == topic for c in lamps[0]["capabilities"]), "binding")
        doc = store._read_raw(app.path)
        check(doc is not None and isinstance(doc.get("scenarios"), list), "store")
        rows = [pair for scene in doc["scenarios"] if (pair := match(scene, home))]
        if op == "list":
            return dict(ok=True, scenes=rows)
        sid = body.get("id")
        if op != "create":
            selected = [row for row in rows if row["id"] == sid]
            check(len(selected) == 1 and sum(s.get("id") == sid for s in doc["scenarios"]) == 1, "missing")
            check(decimal(body["expected"]) == selected[0]["value"], "changed")
        if op != "delete":
            app.reload()
            destination, refusal = app._index.resolve(home, "range", "brightness")
            check(not refusal and destination == topic and app._wb and app._wb.owns(topic), "unavailable")
        check(time.monotonic() < deadline, "expired")
        if op == "run":
            check(selected[0]["enabled"] and app.client.is_connected(), "offline")
            # A stored action can be edited elsewhere. Never run a stale scene.
            current = app.engine._scenario(sid)
            check(current and match(current, home) == selected[0], "changed")
            rec = app.engine.run_now(sid)
            check(rec and rec.get("ok") is True, "refused")
            return dict(ok=True, queued=True, id=sid, value=selected[0]["value"])
        if op == "delete":
            cmd = dict(id=sid, delete=True)
        else:
            name = body["name"]
            check(isinstance(name, str) and name == " ".join(name.split()) and store.NAME_RE.fullmatch(name))
            check(not any(s.get("name") == name for s in doc["scenarios"]), "duplicate")
            sid = "dali-" + secrets.token_hex(12)
            check(not any(s.get("id") == sid for s in doc["scenarios"]))
            cmd = dict(id=sid, type="scene", enabled=True, name=name, source="manual",
                       action=[dict(kind="set", cap="range", instance="brightness",
                                    device=home, value=decimal(body["value"]))])
        result = store.apply_command(cmd, app.path, preserve_unknown=True)
        check(result.get("ok") and not result.get("dropped"), "refused")
        app.reload()
        return dict(ok=True, id=sid)


class Server:
    """One local request per normal engine tick. Only the CGI worker may submit."""
    def __init__(self):
        self.sock = None
        self.used = {}
        if not ROOT.is_dir():
            return
        try:
            st = ROOT.lstat()
            check(st.st_uid == 0 and stat.S_ISDIR(st.st_mode) and not st.st_mode & 0o022)
            self.uid = pwd.getpwnam("www-data").pw_uid
            group = grp.getgrnam("www-data").gr_gid
            os.chown(ROOT, 0, group)
            ROOT.chmod(0o710)
            path = ROOT / "lighting.sock"
            if os.path.lexists(path):
                st = path.lstat()
                check(stat.S_ISSOCK(st.st_mode) and st.st_uid == 0)
                path.unlink()
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            listener.bind(str(path))
            os.chown(path, 0, group)
            path.chmod(0o660)
            listener.listen(4)
            listener.setblocking(False)
            self.sock = listener
        except (KeyError, ValueError, OSError):
            LOG.exception("Lighting API unavailable")

    def tick(self, app):
        if self.sock is None:
            return
        try:
            client, _ = self.sock.accept()
        except BlockingIOError:
            return
        with client:
            client.settimeout(0.1)
            pid, uid, _ = struct.unpack("3i", client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if uid != self.uid or pid < 1:
                return
            try:
                data = client.recv(2049)
                check(len(data) <= 2048)
                body = json.loads(data, object_pairs_hook=unique)
                check(type(body) is dict)
                issued, token = body.pop("issued"), body.pop("nonce")
                now = time.monotonic()
                check(type(issued) in (float, int) and 0 <= now - issued < 6, "expired")
                self.used = {key: t for key, t in self.used.items() if t > now}
                check(isinstance(token, str) and re.fullmatch("[0-9a-f]{32}", token) and token not in self.used)
                self.used[token] = now + 7
                reply = request(app, body, issued + 6)
            except ValueError as exc:
                reason = str(exc)
                known = {"binding", "duplicate", "missing", "expired", "refused", "changed", "offline", "unavailable"}
                reply = dict(ok=False, error=reason if reason in known else "invalid")
            except (KeyError, OSError, TypeError, IndexError, ImportError):
                reply = dict(ok=False, error="unavailable")
            client.sendall(json.dumps(reply, ensure_ascii=False, allow_nan=False).encode())
