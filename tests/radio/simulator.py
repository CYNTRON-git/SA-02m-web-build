"""Real zigpy endpoints with simulated NCP, networking and ZCL command replies."""
import asyncio
from unittest.mock import AsyncMock
from network import Network, controller, Refusal

ADAPTER = dict(id="a1b2c3d4e5f67890", name="SONOFF Dongle Plus MG24",
               stack="ember", driver="cp210x", port="ttyUSB0", issue="")
MID = "zb_0011223344556677_1"


class Simulator(Network):
    async def open(self, adapter, directory, channel):
        cls = await asyncio.to_thread(controller, adapter["stack"])
        import zigpy.types as t
        self.app = cls({"device": {"path": "/dev/null"}})
        self.app.permit = AsyncMock()
        self.app.shutdown = AsyncMock()
        self.app.remove = AsyncMock(side_effect=self.remove)
        self.app.add_listener(self)
        self.connected = True
        dev = self.app.add_device(t.EUI64.convert("00:11:22:33:44:55:66:77"), t.NWK(0x1234))
        dev.model, dev.lqi = "SA simulated lamp", 189
        ep = dev.add_endpoint(1)
        self.raw = {6: 0, 8: 1, 0x402: 2150}
        for cid in self.raw:
            cluster = ep.add_input_cluster(cid)
            async def read(ids, allow_cache, cid=cid):
                return {0: self.raw[cid]}, {}
            cluster.read_attributes = read
        def update(cid, raw):
            self.raw[cid] = raw
            if cid == 8:
                self.raw[6] = int(raw > 0)
        ep.in_clusters[6].on = AsyncMock(side_effect=lambda: update(6, 1))
        ep.in_clusters[6].off = AsyncMock(side_effect=lambda: update(6, 0))
        ep.in_clusters[8].move_to_level_with_on_off = AsyncMock(side_effect=lambda level, duration: update(8, level))
        self.add(dev, False)
        await asyncio.gather(*self.tasks)
        return channel or 15

    async def remove(self, ieee, **kwargs):
        self.device_removed(self.app.devices.pop(ieee))


class Blank(Simulator):
    async def open(self, adapter, directory, channel):
        if not channel:
            raise Refusal("not_formed")
        return await super().open(adapter, directory, channel)
