"""Independent owners for radio protocols sharing the USB host."""
import asyncio
import importlib
import json
import logging
import re
import time

from network import Refusal

LOG = logging.getLogger("sa02m-radio")
MODULES = {"zwave": "zwave", "thread": "thread_radio", "ble": "ble", "mesh": "mesh", "matter": "matter"}
ACTIONS = {
    "ble": {"scan", "cancel", "read", "save", "remove", "rename"},
    "zwave": {"scan", "include", "exclude", "cancel", "read", "set", "rename"},
    "thread": {"scan", "refresh", "attach", "detach"},
    "mesh": {"create", "scan", "cancel"},
    "matter": {"refresh", "scan", "cancel", "read", "set", "rename"},
}
ID = re.compile(r"(zw|ble|mt)_[0-9a-f]{16}_[1-9][0-9]{0,2}")
UID = re.compile("[0-9a-f]{16}")
ERRORS = {"mismatch", "unsupported", "identity", "busy", "dependencies", "offline", "invalid",
          "denied", "timeout", "not_formed", "connection", "failed", "confirm", "unavailable"}
RETRY = {"busy", "connection", "timeout"}


def check(condition, reason="invalid"):
    if not condition:
        raise Refusal(reason)


def reason(error):
    if isinstance(error, Refusal) and str(error) in ERRORS:
        return str(error)
    if isinstance(error, TimeoutError):
        return "timeout"
    if isinstance(error, ImportError):
        return "dependencies"
    if isinstance(error, PermissionError):
        return "denied"
    return "connection" if isinstance(error, OSError) else "failed"


def validate(protocol, req):
    op = req.get("action")
    check(isinstance(op, str) and op in ACTIONS[protocol] | {"start", "stop"})
    fields = {"action", "adapter"}
    uid = req.get("adapter")
    check(type(uid) is str and UID.fullmatch(uid))
    if op == "start":
        fields.add("generation")
        check(type(req.get("generation")) is str and re.fullmatch("[0-9]{1,5}", req["generation"]))
    if protocol == "zwave" and op == "start" and "backend" in req:
        fields.add("backend")
        check(req["backend"] in ("classic", "zwave-js"))
    if op in ("start", "include", "exclude", "attach", "detach", "create"):
        fields.add("confirmed")
        check(req.get("confirmed") is True, "confirm")
    if op in ("rename", "read", "set", "save", "remove"):
        fields.add("id")
        mid = req.get("id")
        check(type(mid) is str and ID.fullmatch(mid) and
              mid.startswith({"ble": "ble_", "matter": "mt_", "zwave": "zw_"}[protocol]))
    if op == "rename":
        fields.add("name")
        text = req.get("name")
        check(type(text) is str and text.isprintable() and text.strip() and len(text) <= 64)
    if op == "set":
        fields.update(("value", "control"))
        value, tag = req.get("value"), req.get("control")
        check(type(value) is int and tag in ("power", "brightness") and
              0 <= value <= (1 if tag == "power" else 100))
    check(fields == req.keys())
    return op


def driver(protocol):
    return importlib.import_module(MODULES[protocol]).Driver


def backend(adapter):
    if adapter["protocol"] == "zwave":
        from zwave_js import configured
        return "zwave-js" if configured(adapter) else "classic"
    return adapter["protocol"]


class Slot:
    def __init__(self, hub, protocol, factory=driver):
        self.hub, self.protocol, self.factory = hub, protocol, factory
        self.file = hub.directory / (protocol + "-selection.json")
        self.guard = asyncio.Lock()
        self.owner = self.port = self.opening = None
        self.error = ""
        self.failed = False
        self.retry, self.attempt = 0, 0
        self.selected = ""
        self.backend = "classic" if protocol == "zwave" else protocol
        self.volatile = False
        self.dependency = None
        self.generation = 0
        self.names = {}
        self.previous = []
        self.state = "idle"
        if self.file.exists():
            try:
                conf = json.loads(self.file.read_bytes())
                uid = conf["selected"]
                names = conf["names"]
                if not isinstance(names, dict) or (uid != "" and not UID.fullmatch(uid)):
                    raise ValueError
                self.names, self.selected = names, uid
                self.backend = conf.get("backend", self.backend)
            except (KeyError, TypeError, ValueError, OSError):
                self.error, self.state = "mismatch", "error"

    def save(self, uid, names):
        self.hub.write_config(self.file, {"selected": uid, "names": names, "backend": self.backend})
        self.names = names

    def lost(self):
        self.failed = True
        self.hub.changed()

    @property
    def online(self):
        return self.state == "online" and not self.failed and self.owner is not None

    def status(self):
        result = self.owner.status() if self.online else {"devices": [], "mode": "", "seconds": 0}
        rows = [dict(d, name=self.names.get(d["id"], d.get("name", ""))) for d in result["devices"]]
        return dict(result, state=self.state if not self.failed else "error",
                    error="connection" if self.failed else self.error, selected=self.selected,
                    devices=rows)

    def home(self):
        if self.protocol in ("thread", "mesh"):
            return []
        if self.online:
            rows = self.status()["devices"]
            self.previous = [
                {key: row.get(key) for key in ("id", "name", "online", "model", "last_seen",
                                              "controls", "values", "observed", "device_type")
                 if key != "device_type" or (self.protocol == "matter" and key in row)}
                for row in rows if row.get("controls") and ID.fullmatch(row["id"])
                and (self.protocol != "ble" or row.get("saved") is True)
                and not row.get("secure")
            ]
            return self.previous
        return [dict(row, online=False) for row in self.previous]

    async def open(self, adapter):
        if backend(adapter) != self.backend:
            self.state, self.error = "error", "mismatch"
            return
        self.port = adapter
        self.volatile = not adapter["persistent"]
        self.state, self.error, self.failed = "starting", "", False
        async def start():
            cls = await asyncio.to_thread(self.factory, self.protocol)
            if self.protocol == "zwave":
                import zwave_js
                cls = zwave_js.choose(adapter, cls)
                check((cls is zwave_js.Driver) == (self.backend == "zwave-js"), "mismatch")
            self.owner = cls(self.hub.changed, self.lost)
            await self.owner.open(adapter, self.hub.directory)
        self.opening = asyncio.create_task(asyncio.wait_for(start(), 65))
        self.hub.changed()

    async def close(self):
        self.state, self.error = "idle", ""
        self.generation += 1
        self.hub.changed()
        if self.opening:
            self.opening.cancel()
            await asyncio.gather(self.opening, return_exceptions=True)
            self.opening = None
        if self.owner:
            try:
                await asyncio.wait_for(self.owner.close(), 10)
            except Exception as exc:
                LOG.error("%s close: %s", self.protocol, type(exc).__name__)
                raise SystemExit(1) from None
        self.owner = self.port = None
        self.failed = False

    async def maintain(self):
        if self.guard.locked() or not self.selected:
            return
        async with self.guard:
            adapter = self.hub.allowed(self.protocol, self.selected)
            if self.dependency and self.dependency != adapter:
                # A volatile request must never follow a replacement controller.
                if not self.dependency["persistent"]:
                    adapter = None
                    self.selected = ""
                self.dependency = None
            if adapter and self.backend != backend(adapter):
                # Changing the serial owner is an administrative transition.
                # A removed S2 profile must not silently open the same tty as Classic.
                if self.port:
                    await self.close()
                self.state, self.error = "error", "mismatch"
                return
            if (self.port and self.port != adapter) or not adapter:
                if self.port:
                    local = not self.port.get("persistent", False)
                    await self.close()
                    if local:
                        self.selected = ""
                        return
                self.state = "missing"
                self.attempt = self.retry = 0
                if not adapter:
                    return
            if self.failed or self.opening and self.opening.done():
                try:
                    check(not self.failed, "connection")
                    self.opening.result()
                except Exception as exc:
                    code = reason(exc)
                    await self.close()
                    self.state, self.error = "error", code
                    waiting = (self.protocol in ("mesh", "ble") and
                               code in ("dependencies", "connection", "timeout", "busy"))
                    if waiting:
                        self.dependency = adapter
                    if self.volatile and not waiting:
                        self.selected = ""
                        self.volatile = False
                        return
                    self.attempt = min(self.attempt + 1, 6)
                    self.retry = time.monotonic() + 2 ** self.attempt
                    return
                self.opening = None
                self.dependency = None
                self.state, self.error, self.attempt = "online", "", 0
                self.hub.changed()
            retryable = self.error in RETRY | {""}
            if self.protocol in ("mesh", "ble", "matter") and self.error == "dependencies":
                retryable = True
            if self.protocol == "mesh" and self.error == "identity":
                # A replacement daemon may still be publishing its new proof.
                # Open always performs the full USB, peer and proof checks.
                retryable = self.selected == adapter["id"] and adapter["persistent"]
            if self.protocol == "thread" and self.error == "dependencies":
                from thread_radio import DAEMON_SOCKET
                retryable = adapter["stack"] == "otrcp" and DAEMON_SOCKET.is_socket()
            if (not self.port and retryable and self.state != "idle"
                    and time.monotonic() >= self.retry):
                await self.open(adapter)
            elif not self.port and self.state == "idle":
                await self.open(adapter)

    async def execute(self, op, req):
        uid = req["adapter"]
        if op == "stop":
            check(uid == self.selected, "offline")
            self.save("", self.names)
            self.selected = ""
            self.dependency = None
            await self.close()
            return
        adapter = self.hub.allowed(self.protocol, uid)
        check(adapter, "unavailable")
        if op == "start":
            check(adapter["generation"] == req["generation"], "identity")
            check(not self.port, "busy")
            chosen = backend(adapter)
            if self.protocol == "zwave":
                check(req.get("backend", "classic") == chosen, "confirm")
            self.backend = chosen
            self.save(uid if adapter["persistent"] else "", self.names)
            self.selected = uid
            self.retry = self.attempt = 0
            await self.open(adapter)
            return
        check(self.online and self.port == adapter and self.selected == uid
              and self.backend == backend(adapter), "offline")
        if self.backend == "zwave-js":
            check(op not in ("include", "exclude"), "unsupported")
        if op == "rename":
            check(any(row["id"] == req["id"] and row.get("saved", True)
                      for row in self.status()["devices"]), "offline")
            self.save(uid if adapter["persistent"] else "",
                      {**self.names, req["id"]: req["name"].strip()})
            return
        body = {k: v for k, v in req.items() if k not in ("adapter", "confirmed")}
        await self.owner.command(body)
        if op == "remove" and req["id"] in self.names:
            self.save(uid if adapter["persistent"] else "",
                      {k: v for k, v in self.names.items() if k != req["id"]})

    async def dispatch(self, req):
        try:
            op = validate(self.protocol, req)
            check(not self.guard.locked(), "busy")
            async with self.guard:
                await asyncio.wait_for(self.execute(op, req), 18)
                self.hub.changed()
                self.hub.flush()
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": reason(exc)}
