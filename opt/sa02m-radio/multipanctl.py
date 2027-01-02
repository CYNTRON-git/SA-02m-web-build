#!/usr/bin/python3.12 -IB
"""One privileged operation per call, no arguments, no uploaded paths or commands."""
import grp
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from multipan import (BUS_ERRORS, PROFILE, RUNTIME, UID, document, guard, panel, physical,
                      require, unique, validate, validate_lan, virtual_id)

DAEMON = Path("/opt/sa02m-thread/ot-daemon")
ERRORS = ("identity", "busy", "dependencies", "permission", "conflict", "unavailable", "invalid")


def active():
    if ((RUNTIME / "claim").exists() or Path("/run/openthread-wpan0.sock").exists() or
            Path("/sys/class/net/wpan0").exists()):
        return True
    cmd = ["/usr/bin/systemctl", "show", "--property=ActiveState", "--value", "sa02m-thread.service"]
    result = subprocess.run(cmd, timeout=3, capture_output=True, env={"PATH":"/usr/bin:/bin", "LC_ALL":"C"})
    require(result.returncode == 0, "unavailable")
    return result.stdout.strip() not in (b"inactive", b"failed")


def current():
    try:
        return validate(document(PROFILE))
    except FileNotFoundError:
        return None
    except BUS_ERRORS:
        raise ValueError("conflict") from None


def dependencies():
    from multipan_host import verified
    common = (Path("/etc/systemd/system/sa02m-thread.service").is_file() and
              DAEMON.with_name("host.py").is_file() and Path("/dev/net/tun").is_char_device())
    return (common and os.access(DAEMON, os.X_OK), common and verified())


def status():
    cfg = current()
    profile = None
    if cfg:
        profile = {k: cfg[k] for k in ("id", "baud", "lan", "flow")}
        profile["mode"] = cfg.get("mode", "otrcp")
    available, combined = dependencies()
    return dict(ok=True, profile=profile, available=available, multipan=combined, active=active())


def commit(profile, group):
    """Caller holds the lock. Sync the profile before making the new role visible."""
    if profile is None:
        PROFILE.unlink()
    else:
        with tempfile.NamedTemporaryFile(dir=PROFILE.parent, prefix=".thread.", delete=False) as f:
            path = Path(f.name)
            try:
                f.write((json.dumps(profile, separators=(",", ":")) + "\n").encode("ascii"))
                f.flush()
                os.fchown(f.fileno(), 0, group)
                os.fchmod(f.fileno(), 0o640)
                os.fsync(f.fileno())
                path.replace(PROFILE)
            finally:
                path.unlink(missing_ok=True)
    fd = os.open(PROFILE.parent, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def command(req):
    require(type(req) is dict)
    if req == {"action":"status"}:
        return status()
    action = req.get("action")
    remove = action == "remove"
    uid = req.get("id")
    require(type(uid) is str and UID.fullmatch(uid))
    if remove:
        require(set(req) == {"action", "id"})
    else:
        require(action == "configure" and set(req) == {
            "action", "id", "generation", "mode", "lan", "flow", "baud"})
        require(req["mode"] in ("otrcp", "multipan"))
        require(type(req["generation"]) is str and re.fullmatch(r"[0-9]{1,5}", req["generation"]))
    with guard():
        from discovery import scan
        from demand import policy
        from network import stable_port
        running = current()
        require(not active(), "busy")
        require(not running or running["id"] == uid, "conflict")
        require("thread" not in policy().get("disabled", []) and "all" not in policy().get("disabled", []), "permission")
        # Never change transports under the selected radio, even mid-disconnect.
        items = scan()
        if items or not remove or Path("/run/sa02m-radio/requested.json").exists():
            state = panel()
            require(not state["protocols"]["thread"]["selected"], "busy")
            blocked = {virtual_id(uid)}
            resources = {r["resource"] for r in items if r["id"] == uid}
            blocked.update(r["id"] for r in items if r["resource"] in resources)
            require(state["selected"] not in blocked, "busy")
        if remove:
            require(running is not None, "identity")
            commit(None, None)
        else:
            available, combined = dependencies()
            multi = req["mode"] == "multipan"
            require(combined if multi else available, "dependencies")
            matches = [r for r in items if r["id"] == uid]
            require(len(matches) == 1, "identity")
            radio = matches[0]
            require(radio["protocol"] == "thread" and radio["stack"] == "otrcp"
                    and radio["variant"] in ("nordic", "station", "sonoff") and
                    radio["persistent"] and not radio["issue"] and radio["generation"] == req["generation"]
                    and any(all(q.get(k) == v for k, v in radio.items()) for q in state["radios"]), "identity")
            if multi or radio["variant"] == "sonoff":
                physical(items, uid)
                require(req["flow"] is False)
            if multi:
                require("zigbee" not in policy().get("disabled", []), "permission")
            data = {k:req[k] for k in ("id", "baud", "flow", "lan")}
            if multi:
                data["mode"] = "multipan"
            data["serial"] = stable_port(radio)
            validate(data)
            validate_lan(data["lan"])
            require(not active() and radio in scan(), "busy")
            commit(data, grp.getgrnam("sa02m-radio").gr_gid)
    return status()


def invoke(raw):
    try:
        require(1 <= len(raw) <= 1024)
        return command(json.loads(raw.decode("utf-8"), object_pairs_hook=unique))
    except BlockingIOError:
        error = "busy"
    except PermissionError:
        error = "permission"
    except (ValueError, KeyError, RecursionError, TypeError) as exc:
        error = str(exc) if str(exc) in ERRORS else "invalid"
    except Exception:
        error = "unavailable"
    return dict(ok=False, error=error)


if __name__ == "__main__":
    os.umask(0o077)
    reply = (invoke(sys.stdin.buffer.read(1025)) if len(sys.argv) == 1 and os.geteuid() == 0 else
             dict(ok=False, error="permission"))
    print(json.dumps(reply, separators=(",", ":")))
