"""Aggregate independently selected radio interfaces behind the existing panel socket."""
import asyncio
from pathlib import Path

from discovery import scan
from demand import policy, visible
from extension import ID, MODULES, Slot, backend, driver
from network import Network
from service import Radio, DATA, RUNTIME, atomic


THREAD_CLAIM = Path("/run/sa02m-thread/claim")


def host_claim():
    # RuntimeDirectory belongs to the privileged Thread service. Its radio
    # remains occupied even after the panel releases the UNIX client.
    try:
        return THREAD_CLAIM.read_text(encoding="ascii")
    except (OSError, UnicodeError):
        return ""


class Hub(Radio):
    def __init__(self, runtime=RUNTIME, directory=DATA, discover=scan, factory=Network, drivers=driver):
        self.probe = discover
        self.requested = None
        self.usb = []
        super().__init__(runtime, directory, self.zigbee, factory)
        self.slots = {key: Slot(self, key, drivers) for key in MODULES}
        from maintenance import Maintenance
        self.maintenance = Maintenance(self)

    @staticmethod
    def write_config(path, conf):
        atomic(path, conf, True)

    def inventory(self):
        # One physical endpoint can run one firmware role. A Z-Station gets two
        # independent resources, not one global lock on its USB serial number.
        claims = {a["resource"]: a["id"] for a in self.usb
                  if a["id"] in (self.selected, *(s.selected for s in self.slots.values()))}
        # A stop commits the desired selection before awaiting the physical close.
        # Keep the old claim until its last descriptor has actually closed.
        for port in (self.port, *(slot.port for slot in self.slots.values())):
            if port is not None:
                claims[port["resource"]] = port["id"]
        bound = host_claim()
        for item in self.usb:
            if item["protocol"] == "thread" and item["id"] == bound:
                claims[item["resource"]] = bound
        zw = self.slots["zwave"]
        verified = zw.port if zw.online and zw.port in self.usb else None
        for item in self.usb:
            issue = item["issue"]
            if not issue and self.maintenance.resource and item["resource"] == self.maintenance.resource:
                issue = "busy"
            if not issue and claims.get(item["resource"], item["id"]) != item["id"]:
                issue = "busy"
            if (not issue and item["variant"] == "station" and item["interface"] == 1
                    and (not verified or verified["unit"] != item["unit"])):
                issue = "verify_station"
            yield dict(item, issue=issue) if issue else item

    def allowed(self, protocol, uid):
        return next((row for row in self.inventory() if row["protocol"] == protocol
                     and row["id"] == uid and not row["issue"]), None)

    def refresh(self):
        from matter_link import profile
        self.usb = list(self.probe())
        fabric = profile()
        if fabric is not None:
            self.usb.append(fabric)
        self.usb = visible(self.usb, policy())

    def zigbee(self):
        return [row for row in self.inventory() if row["protocol"] == "zigbee"]

    def presence(self):
        return dict(ok=True, present=bool(self.usb), multi=any(
            row["protocol"] != "zigbee" for row in self.usb))

    def status(self):
        status = super().status()
        status["adapters"] = self.zigbee()
        if any(item.get("variant") == "sonoff" for item in self.usb):
            status["pmg24"] = self.maintenance.public()
        status["radios"] = [dict(row, backend=backend(row)) for row in self.inventory()
                            if row["protocol"] != "zigbee"]
        status["protocols"] = {k: s.status() for k, s in self.slots.items()}
        return status

    def request_hosts(self):
        # Publish the selected role only, never keys, names or service commands.
        # A volatile Mesh selection is valid solely for this USB generation.
        requests = {}
        for key in ("thread", "mesh"):
            slot = self.slots[key]
            if slot.selected and self.allowed(key, slot.selected):
                requests[key] = slot.selected
        if self.requested != requests:
            atomic(self.runtime / "requested.json", requests, True)
            self.requested = requests

    async def maintain(self):
        self.refresh()
        # Keep an unavailable interface from monopolising the other transports.
        await asyncio.gather(*(slot.maintain() for slot in self.slots.values()), super().maintain())
        self.request_hosts()

    def export(self, rows, pulse):
        online = self.state == "online" and not self.failed
        merged = list(rows)
        for slot in self.slots.values():
            merged.extend(slot.home())
            online |= slot.online
        atomic(self.home, {"version": 1, "devices": merged}, False)
        if self.bridge:
            self.bridge.publish(merged, online, pulse)

    async def dispatch(self, req, payload=None):
        if not isinstance(req, dict):
            return {"ok": False, "error": "invalid"}
        self.refresh()
        self.adapters = self.zigbee()
        if req.get("action") == "pmg24":
            return self.maintenance.request(req, payload)
        if "protocol" in req:
            body = dict(req)
            key = body.pop("protocol")
            if type(key) is not str or key not in self.slots:
                return {"ok": False, "error": "invalid"}
            reply = await self.slots[key].dispatch(body)
            self.request_hosts()
            return reply
        if req.get("action") in ("start", "form"):
            adapter = self.match(req.get("adapter"))
            if adapter and adapter.get("confirm"):
                if req.get("confirmed") is not True or req.get("generation") != adapter["generation"]:
                    return {"ok": False, "error": "confirm"}
                req = {k: v for k, v in req.items() if k not in ("confirmed", "generation")}
        return await super().dispatch(req)

    def command_epoch(self, owner):
        if owner == "zb":
            return self.generation
        return self.slots[{"zw": "zwave", "mt": "matter"}[owner]].generation

    async def mqtt_dispatch(self, req):
        key = req.get("id", "")
        if key.startswith(("mt_", "zw_")) and ID.fullmatch(key):
            slot = self.slots["matter" if key.startswith("mt_") else "zwave"]
            if not slot.online:
                return {"ok": False, "error": "offline"}
            req = dict(req, protocol=slot.protocol, adapter=slot.selected)
        return await self.dispatch(req)

    async def shutdown(self):
        self.maintenance.stopping = True
        if self.maintenance.task and not self.maintenance.task.done():
            await asyncio.shield(self.maintenance.task)
        async def stop(slot):
            async with slot.guard:
                await slot.close()
        await asyncio.gather(*(stop(s) for s in self.slots.values()))
        await super().shutdown()
