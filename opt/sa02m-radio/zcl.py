"""ZCL endpoints, conversion to SA engineering units and verified commands."""
import asyncio
import logging
import time

LOG = logging.getLogger("sa02m-radio")
# Server cluster -> attribute, channel, minimum change in native units.
ATTRS = {
    0x0001: [(0x21, "battery", 2)],
    0x0006: [(0, "power", 1)],
    0x0008: [(0, "brightness", 2)],
    0x0300: [(7, "color_temp", 2)],
    0x0400: [(0, "illuminance", 100)],
    0x0402: [(0, "temperature", 10)],
    0x0403: [(0, "pressure", 1)],
    0x0405: [(0, "humidity", 50)],
    0x0406: [(0, "occupancy", 1)],
    0x0500: [(2, "zone_status", 1)],
    0x0702: [(0, "energy", 1)],
    0x0B04: [(0x505, "voltage", 1), (0x50B, "electrical_power", 1)],
}
EXTRA = {0x0500: [1], 0x0300: [0x400A, 0x400B, 0x400C],
         0x0B04: [0x600, 0x601, 0x604, 0x605], 0x0702: [0x300, 0x301, 0x302]}
ZONE = {13: "occupancy", 21: "contact", 22: "contact", 40: "smoke", 42: "leak"}
SCALE = {"voltage": 0x600, "electrical_power": 0x604, "energy": 0x301}
WRITES = {"power": (6, 0), "brightness": (8, 0), "color_temp": (0x300, 7)}


def convert(name, raw, get):
    v = int(raw)
    if name == "temperature" and -27315 <= v <= 32767:
        return v / 100
    if name == "humidity" and 0 <= v <= 10000:
        return v / 100
    if name == "battery" and 0 <= v <= 200:
        return v / 2
    if name == "pressure" and -32768 < v <= 32767:
        return v / 10
    if name == "illuminance" and 0 <= v < 65535:
        return round(10 ** ((v - 1) / 10000), 2) if v else 0
    if name == "power" and v in (0, 1):
        return v
    if name in ("contact", "leak", "smoke", "occupancy"):
        return v & 1
    if name == "brightness" and 0 <= v <= 254:
        return round(100 * v / 254)
    if name == "color_temp" and 1 <= v < 65535:
        return v
    if name in SCALE:
        if (name == "energy" and (get(0x300) != 0 or v == 0xFFFFFFFFFFFF)
                or name == "voltage" and v == 65535
                or name == "electrical_power" and v == -32768):
            return None
        mult, div = get(SCALE[name]), get(SCALE[name] + 1)
        if mult and div:
            return round(v * mult / div, 6)
    return None


def label(value):
    return " ".join("".join(c if c.isprintable() else " " for c in str(value or "")).split())[:64]


class Listener:
    def __init__(self, endpoint, cluster):
        self.endpoint = endpoint
        self.cluster = cluster

    def attribute(self, event):
        self.endpoint.update(self.cluster, event.attribute_id, event.value)

    def cluster_command(self, tsn, command, args):
        if self.cluster.cluster_id != 0x500:
            return
        if command == 0:
            self.endpoint.update(self.cluster, 2, args.zone_status)
        elif command == 1:
            self.endpoint.zone = ZONE.get(int(args.zone_type))
            self.endpoint.spawn(self.cluster.enroll_response(0, self.endpoint.zone_id))


class Endpoint:
    def __init__(self, ep, changed, spawn, zone_id):
        self.ep, self.changed, self.spawn = ep, changed, spawn
        self.id = f"zb_{str(ep.device.ieee).replace(':', '').lower()}_{ep.endpoint_id}"
        self.values, self.observed = {}, {}
        self.zone_id = zone_id
        self.configured = None
        self.zone = None
        self.last_seen = 0
        self.clusters = {cid: cluster for cid, cluster in ep.in_clusters.items() if cid in ATTRS}
        from zigpy.zcl import AttributeReportedEvent, AttributeUpdatedEvent

        self.listeners = []
        self.unsubscribe = []
        for cid, cluster in self.clusters.items():
            listener = Listener(self, cluster)
            for event in (AttributeReportedEvent, AttributeUpdatedEvent):
                self.unsubscribe.append(cluster.on_event(event.event_type, listener.attribute))
            cluster.add_listener(listener)
            self.listeners.append((cluster, listener))
            if cid == 0x500:
                self.zone = ZONE.get(cluster.get(1))
        self.lock = asyncio.Lock()

    def detach(self):
        for unsubscribe in self.unsubscribe:
            unsubscribe()
        for cluster, handle in self.listeners:
            cluster.remove_listener(handle)

    def seen(self):
        self.last_seen = time.time()
        lqi = self.ep.device.lqi
        if lqi is not None:
            self.values["linkquality"] = int(lqi)
            self.observed["linkquality"] = self.last_seen
        self.changed()

    def update(self, cluster, attr, raw):
        if raw is None:
            return
        cid = cluster.cluster_id
        if cid == 0x500 and attr == 1:
            self.zone = ZONE.get(int(raw))
        for index, channel, _ in ATTRS[cid]:
            if index != attr:
                continue
            if cid == 0x500:
                channel = self.zone
            if not channel:
                continue
            val = convert(channel, raw, cluster.get)
            if val is None:
                self.values.pop(channel, None)
                self.observed.pop(channel, None)
            else:
                self.values[channel] = val
                self.observed[channel] = time.time()
            self.seen()

    def controls(self):
        tags = []
        for cid, cluster in self.clusters.items():
            for _, name, _ in ATTRS[cid]:
                if name == "zone_status":
                    if self.zone:
                        tags.append(self.zone)
                elif name == "color_temp":
                    if int(cluster.get(0x400A) or 0) & 16 or name in self.values:
                        tags.append(name)
                elif name not in SCALE or name in self.values:
                    tags.append(name)
        return list(dict.fromkeys(tags + ["linkquality"]))

    def snapshot(self, name):
        dev = self.ep.device
        model = label(dev.model)
        sleepy = dev.node_desc is None or dev.node_desc.is_end_device
        role = ("end" if sleepy else "router") if dev.node_desc else "unknown"
        return dict(id=self.id, model=model, name=name or model or self.id,
                    manufacturer=label(dev.manufacturer), ieee=str(dev.ieee),
                    endpoint=int(self.ep.endpoint_id), nwk=f"0x{int(dev.nwk):04X}",
                    role=role, identify=3 in self.ep.in_clusters, configured=self.configured,
                    clusters=sorted(int(cid) for cid in self.ep.in_clusters)[:64],
                    controls=self.controls(), values=dict(self.values), observed=dict(self.observed),
                    last_seen=int(self.last_seen),
                    online=0 <= time.time() - self.last_seen < (90000 if sleepy else 1200))

    async def refresh(self, configure=False):
        ok = False
        complete = True
        async with self.lock:
            for cid, cluster in self.clusters.items():
                if configure:
                    try:
                        if cid == 0x500:
                            cie = self.ep.device.application.state.node_info.ieee
                            reply = await cluster.write_attributes({"cie_addr": cie})
                            if (not reply or not reply[0] or
                                    any(record.status != 0 for record in reply[0])):
                                complete = False
                            enrolled, _ = await cluster.read_attributes([0, 0x10], allow_cache=False)
                            if enrolled.get(0) != 1 or enrolled.get(0x10) != cie:
                                complete = False
                        else:
                            status = await cluster.bind()
                            if not status or status[0] != 0:
                                complete = False
                            for attr, _, delta in ATTRS[cid]:
                                result = await cluster.configure_reporting(attr, 1, 600, delta)
                                if not result or any(code != 0 for code in result.values()):
                                    complete = False
                    except Exception as exc:
                        complete = False
                        LOG.info("bind/report %04x %s", cid, type(exc).__name__)
                try:
                    ids = EXTRA.get(cid, []) + [attr for attr, _, _ in ATTRS[cid]]
                    values, _ = await cluster.read_attributes(ids, allow_cache=False)
                    for attr, raw in values.items():
                        self.update(cluster, attr, raw)
                    ok |= bool(values)
                except Exception as exc:
                    LOG.info("read %04x %s", cid, type(exc).__name__)
        if configure:
            self.configured = bool(ok and complete)
            self.changed()
        if not ok or (configure and not complete):
            raise RuntimeError("incomplete setup or no observations")

    async def identify(self):
        async with self.lock:
            result = await self.ep.in_clusters[3].identify(5)
            if getattr(result, "status", None) != 0:
                raise RuntimeError("no identify confirmation")

    async def write(self, control, value):
        cid, attr = WRITES[control]
        cluster = self.clusters[cid]
        async with self.lock:
            if control == "power":
                await (cluster.on() if value else cluster.off())
            elif control == "brightness":
                await cluster.move_to_level_with_on_off(round(value * 254 / 100), 0)
            else:
                if not (cluster.get(0x400B) or 1) <= value <= (cluster.get(0x400C) or 65534):
                    raise ValueError("range")
                await cluster.move_to_color_temp(value, 0)
            values, _ = await cluster.read_attributes([attr], allow_cache=False)
            if attr not in values:
                raise RuntimeError("readback")
            self.update(cluster, attr, values[attr])
            if control == "brightness" and 6 in self.clusters:
                power = self.clusters[6]
                self.values.pop("power", None)
                self.observed.pop("power", None)
                state, _ = await power.read_attributes([0], allow_cache=False)
                if 0 not in state:
                    raise RuntimeError("power readback")
                self.update(power, 0, state[0])
            if self.values.get(control) != value:
                raise RuntimeError("readback")
