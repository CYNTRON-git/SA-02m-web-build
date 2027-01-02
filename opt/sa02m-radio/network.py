"""One zigpy controller per selected USB identity. No automatic network replacement."""
import asyncio
import logging
from pathlib import Path

from discovery import scan
from zcl import Endpoint

LOG = logging.getLogger("sa02m-radio")


class Refusal(Exception):
    pass


def controller(stack):
    if stack == "ember":
        from bellows.zigbee.application import ControllerApplication
    elif stack == "zboss":
        from zigpy_zboss.zigbee.application import ControllerApplication
    elif stack == "zstack":
        from zigpy_znp.zigbee.application import ControllerApplication
    else:
        raise Refusal("unsupported")
    return ControllerApplication


def configuration(db, port, channel):
    return {"device": {"path": port, "baudrate": 115200}, "database_path": str(db),
            "network": {"channel": channel}, "database_commit_interval": 3,
            "validate_network_settings": True,
            "ota": {"enabled": False, "broadcast_enabled": False}}


def stable_port(adapter):
    if adapter.get("multipan"):
        from multipan import virtual_port
        return virtual_port(adapter, scan())
    tty = Path("/dev") / adapter["port"]
    try:
        paths = []
        for group in ("by-id", "by-path"):
            if group == "by-id" and not adapter.get("persistent", True):
                continue
            paths = [entry for entry in Path("/dev/serial", group).glob("*")
                     if entry.is_symlink() and entry.resolve() == tty]
            if len(paths) == 1:
                break
    except OSError:
        raise Refusal("identity") from None
    if len(paths) != 1 or adapter not in scan():
        raise Refusal("identity")
    return str(paths[0])


async def initialize(app, stack, channel):
    from zigpy.exceptions import NetworkNotFormed, NetworkSettingsInconsistent

    previous = app.backups.most_recent_backup()
    if channel and previous is not None:
        raise Refusal("mismatch")
    await app.connect()
    if stack == "zboss":
        from zigpy_zboss import commands, types
        role = await app._api.request(commands.NcpConfig.GetZigbeeRole.Req(TSN=app.get_sequence()))
        if role.StatusCode != 0 or role.DeviceRole != types.DeviceRole.ZC:
            raise Refusal("mismatch")
    try:
        await app.load_network_info(load_devices=False)
    except NetworkNotFormed as exc:
        # With the pinned bellows version a router raises the same exception.
        if previous is not None or (stack == "ember" and str(exc) != "Node is not part of a network"):
            raise Refusal("mismatch") from None
        if channel is None:
            raise Refusal("not_formed") from None
        await app.form_network()
    else:
        if channel is not None:
            raise Refusal("mismatch")
    try:
        await app.initialize(auto_form=False)
    except (NetworkSettingsInconsistent, NetworkNotFormed):
        raise Refusal("mismatch") from None
    await app.permit(0)
    backup = await app.backups.create_backup(load_devices=True)
    if not backup.is_complete():
        raise Refusal("mismatch")


class Network:
    def __init__(self, changed, lost):
        self.changed = changed
        self.lost = lost
        self.app = None
        self.tasks = set()
        self.interviews = {}
        self.added = set()
        self.pairing = False
        self.points = {}
        self.slots = asyncio.Semaphore(2)
        self.closed = False
        self.connected = False

    async def open(self, adapter, directory, channel):
        try:
            cls = await asyncio.to_thread(controller, adapter["stack"])
        except ImportError:
            raise Refusal("dependencies") from None
        db = directory / (adapter["id"] + ".db")
        path = stable_port(adapter)
        cfg = configuration(db, path, channel)
        if adapter.get("name", "").lower() == "sonoff dongle plus mg24":
            from maintenance import read_private, valid_version
            selected = read_private(directory / (adapter["id"] + ".pmg"))
            if selected is not None:
                if not valid_version(selected) or selected["role"] != "ember":
                    raise Refusal("mismatch")
                cfg["device"]["baudrate"] = selected["baud"]
        self.app = await cls.new(cfg, start_radio=False)
        self.app.add_listener(self)
        if stable_port(adapter) != path:
            raise Refusal("identity")
        await initialize(self.app, adapter["stack"], channel)
        self.connected = True
        for dev in list(self.app.devices.values()):
            if getattr(dev, "is_initialized", False):
                self.add(dev, False)
        return int(self.app.state.network_info.channel)

    def spawn(self, coro):
        if self.closed:
            coro.close()
            return
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.finished)

    def finished(self, task):
        self.tasks.discard(task)
        if not task.cancelled() and task.exception():
            LOG.warning("device job: %s", type(task.exception()).__name__)

    async def prepare(self, point, configure):
        async with self.slots:
            if self.points.get(point.id) is point:
                await asyncio.wait_for(point.refresh(configure), 90)

    def add(self, device, configure):
        if self.closed or device.nwk == 0 or not hasattr(device, "endpoints"):
            return
        for num, ep in device.endpoints.items():
            if not 1 <= num <= 240 or len(self.points) >= 256:
                continue
            used = {p.zone_id for p in self.points.values() if 0x500 in p.clusters}
            zone = next((i for i in range(255) if i not in used), None)
            if zone is None and 0x500 in ep.in_clusters:
                LOG.error("zone capacity")
                continue
            point = Endpoint(ep, self.changed, self.spawn, zone)
            old = self.points.get(point.id)
            if old:
                old.detach()
            self.points[point.id] = point
            if configure:
                point.seen()
            if point.clusters:
                self.spawn(self.prepare(point, configure))
        self.changed()

    def device_joined(self, device):
        if not self.closed and self.pairing and len(self.interviews) < 64:
            self.interviews[str(device.ieee)] = int(device.nwk)
            self.changed()

    def device_initialized(self, device):
        self.add(device, True)
        key = str(device.ieee)
        if key in self.interviews:
            self.interviews.pop(key)
            self.added.add(key)
            self.changed()

    device_reinterviewed = device_initialized

    def handle_message(self, device, profile, cluster, source, destination, data):
        for point in self.points.values():
            if point.ep.device is device and point.ep.endpoint_id == source:
                point.seen()

    def device_left(self, device):
        for point in self.points.values():
            if point.ep.device is device:
                point.last_seen = 0
        self.changed()

    def device_removed(self, device):
        self.added.discard(str(device.ieee))
        self.interviews.pop(str(device.ieee), None)
        for key, point in list(self.points.items()):
            if point.ep.device is device:
                self.points.pop(key).detach()
        self.changed()

    def connection_lost(self, exc):
        if not self.closed:
            self.lost()

    async def close(self):
        self.closed = True
        for point in self.points.values():
            point.detach()
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        if self.app is not None:
            self.app.remove_listener(self)
            try:
                if self.connected:
                    await asyncio.wait_for(self.app.permit(0), 3)
            except Exception:
                pass
            await self.app.shutdown()
