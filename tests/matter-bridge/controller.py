"""Matter.js bridge acceptance using the official OHF controller in a private Docker network."""
import asyncio
import json
import os
import socket
from pathlib import Path
import sys


def setup():
    from pyroute2 import IPRoute

    with IPRoute() as ip:
        assert [link.get_attr("IFLA_IFNAME") for link in ip.get_links()] == ["lo"]
        for idx in (0, 1):
            interface = f"eth{idx}"
            ip.link("add", ifname=interface, kind="dummy")
            index, = ip.link_lookup(ifname=interface)
            ip.link("set", index=index, state="up")
            ip.addr("add", index=index, address=f"fd31:2019:{4+idx}::1", prefixlen=64)
            ip.addr("add", index=index, address=f"192.0.{2+idx}.1", prefixlen=24)
    print("PASS two isolated IPv6 interfaces")


class Bridge:
    def __init__(self):
        self.serial = 0
        self.pending = {}
        self.actions = []
        self.confirm = True
        self.defer = None
        self.rows = [dict(key=f"{i:024x}", kind=k, online=True, name=k, values=v)
                     for i, (k, v) in enumerate([
                         ("light", {"power": False}), ("dimmer", {"power": False, "brightness": 50}),
                         ("outlet", {"power": True}), ("contact", {"value": True}),
                         ("temperature", {"value": 23.44}), ("humidity", {"value": 53.4}),
                         ("motion", {"value": True}), ("leak", {"value": True}),
                         ("illuminance", {"value": 100}),
                     ])]

    def send(self, data):
        self.process.stdin.write(json.dumps(data).encode()+b"\n")

    async def read(self):
        while line := await self.process.stdout.readline():
            msg = json.loads(line)
            if msg.get("op") != "write":
                self.pending.pop(msg["id"]).set_result(msg)
                continue
            self.actions.append(msg["values"])
            row, = [item for item in self.rows if item["key"] == msg["key"]]
            if self.confirm:
                row["values"].update(msg["values"])
                if "brightness" in msg["values"]:
                    row["values"]["power"] = True
            ack = dict(op="ack", token=msg["token"], ok=self.confirm, values=row["values"])
            if self.defer is None:
                self.send(ack)
            else:
                self.defer.set_result(ack)

    async def command(self, op, **kwargs):
        self.serial += 1
        future = asyncio.get_running_loop().create_future()
        self.pending[self.serial] = future
        self.send(dict(id=self.serial, op=op, **kwargs))
        result = await asyncio.wait_for(future, timeout=18)
        assert result["ok"] is True, (op, result.get("error"))
        assert result.get("attestation")=="test"
        assert not set(result).intersection({"vendorId","productId","serialNumber","key","dac","pai","cd"})
        if op != "open":
            assert "code" not in result and "qr" not in result
        return result

    async def start(self):
        self.process = await asyncio.create_subprocess_exec(
            "node", "--max-old-space-size=70", "--max-semi-space-size=2", "bridge.mjs", "--interface", "eth0", "--port", "5541", "--storage", "/lab/bridge",
            stdout=asyncio.subprocess.PIPE, stdin=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        self.reader = asyncio.create_task(self.read())
        stat = await self.command("start", devices=self.rows)
        assert stat["count"] == len(self.rows) and not stat["window"]
        return stat

    async def stop(self):
        await self.command("stop")
        assert await asyncio.wait_for(self.process.wait(), timeout=12) == 0
        await self.reader
        stderr = await self.process.stderr.read()
        assert b"MT:" not in stderr and b"pairingCode" not in stderr


async def main():
    from matter_link import Link
    from network import Refusal

    Path("/lab/bridge").mkdir(mode=0o700)
    # A previously bound production store cannot quietly revert to the
    # development profile, even when a caller bypasses the normal supervisor.
    marker = Path("/lab/bridge/endpoint-ids.json")
    state = dict(serial="a"*24,identity="b"*64,keys=[])
    marker.write_text(json.dumps(state))
    guard = await asyncio.create_subprocess_exec(
        "node","bridge.mjs","--storage","/lab/bridge","--interface","eth0","--port","5541",
        "--attestation","test",stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE)
    guard.stdin.write(b'{"id":1,"op":"start","devices":[]}\n')
    await guard.stdin.drain()
    assert json.loads(await asyncio.wait_for(guard.stdout.readline(),18)) == dict(id=1,ok=False,error="attestation")
    assert await asyncio.wait_for(guard.wait(),10) != 0
    assert not await guard.stderr.read()
    assert json.loads(marker.read_text()) == state
    marker.unlink()
    print("PASS production state blocks downgrade without changing recorded fabric")
    sim = Bridge()
    link = Link(lambda *_: None, lambda: None)
    try:
        await link.open(None)
        assert link.schema == 15 and not await link.call("start_listening")
        baseline = await sim.start()
        assert not baseline["commissioned"]
        second = await sim.command("open", seconds=180)
        assert second["window"] and second["qr"].startswith("MT:")
        print("PASS 9 endpoints and commissioning window")
        devices = await link.call("discover", timeout=45)
        assert len(devices) == 1, len(devices)
        # The OHF commissioner and bridge share one MAC in this lab, so the mDNS
        # cache can also include the commissioner's scoped link-local address.
        addresses = set(devices[0]["addresses"])
        operational = {"fd31:2019:4::1", "192.0.2.1"}
        assert operational <= addresses
        for extra in addresses - operational:
            assert extra.startswith("fe80:") and extra.endswith("%eth0")
        # Check real UDP binds in both families independently of that cache.
        for family, admitted, isolated in ((socket.AF_INET, "192.0.2.1", "192.0.3.1"),
                                            (socket.AF_INET6, "fd31:2019:4::1", "fd31:2019:5::1")):
            with socket.socket(family, socket.SOCK_DGRAM) as probe:
                probe.bind((isolated, 5541))
            with socket.socket(family, socket.SOCK_DGRAM) as probe:
                try:
                    probe.bind((admitted, 5541))
                except OSError as err:
                    assert err.errno == 98
                else:
                    raise AssertionError("missing operational socket")
        print("PASS mDNS discovery")
        added = await link.call("commission_with_code", dict(code=second["code"], network_only=True,
                                                             discovery_timeout_s=15), timeout=55)
        await asyncio.sleep(2)
        nid = added["node_id"]
        status = await sim.command("status")
        assert status["commissioned"] and not status["window"]
        data, = await link.call("get_nodes")
        assert data["node_id"] == nid and data["available"] and data["is_bridge"]
        print("PASS commission over IP, identified as bridge")

        async def read(ep, cluster, attr=0):
            key = f"{ep}/{cluster}/{attr}"
            attrs = await link.call("read", {"node_id": nid, "attribute_paths": [key],
                                             "fabric_filtered": True}, timeout=8)
            return attrs["attributes"][key]

        async def write(ep, command, value=None):
            args = dict(node_id=nid, endpoint_id=ep, cluster_id=8 if value is not None else 6,
                        command_name=command, payload={} if value is None else
                        dict(level=value, transitionTime=0, optionsMask=0, optionsOverride=0))
            await link.call("device_command", args, timeout=9)

        assert await read(2, 6) is False
        assert (await sim.command("sync", devices=sim.rows))["updated"] == 0
        sim.defer = asyncio.get_running_loop().create_future()
        command = asyncio.create_task(write(2, "On"))
        acknowledgement = await asyncio.wait_for(sim.defer, timeout=4)
        # The source can report the new value before its receipt arrives.
        # A busy endpoint must neither be applied nor seed the fast path.
        assert (await sim.command("sync", devices=sim.rows))["updated"] == 0
        sim.send(acknowledgement)
        sim.defer = None
        await command
        assert await read(2, 6) is True
        assert (await sim.command("sync", devices=sim.rows))["updated"] == 1
        assert (await sim.command("sync", devices=sim.rows))["updated"] == 0
        print("PASS busy endpoint skipped, acknowledged readback resynced once")
        assert sim.actions == [{"power": True}]
        await write(3, "MoveToLevelWithOnOff", 203)
        assert await read(3, 6) is True and await read(3, 8) == 203
        assert sim.actions[-1] == {"brightness": 80}
        assert (await sim.command("sync", devices=sim.rows))["updated"] == 1
        print("PASS remote power and brightness commands with readback")
        sim.confirm = False
        try:
            await write(4, "Off")
        except Refusal:
            pass
        else:
            raise AssertionError("unconfirmed write accepted")
        assert await read(4, 6) is True
        assert len(sim.actions) == 3
        assert (await sim.command("sync", devices=sim.rows))["updated"] == 1
        assert (await sim.command("sync", devices=sim.rows))["updated"] == 0
        print("PASS rejected command, no speculative state change")
        assert await read(5, 69) is False
        assert await read(6, 1026) == 2344
        assert await read(7, 1029) == 5340
        assert await read(9, 69) is True
        assert await read(10, 1024) == 20001
        sim.rows[0]["online"] = False
        sim.rows[4]["values"] = {"value": -1}
        assert (await sim.command("sync", devices=sim.rows))["updated"] == 2
        assert await read(6, 1026) == -100
        assert await read(2, 57, 17) is False
        try:
            await write(2, "Off")
        except Refusal:
            pass
        else:
            raise AssertionError("offline write accepted")
        assert len(sim.actions) == 3
        print("PASS sensors, local update, offline isolation")
        await sim.command("sync", devices=sim.rows[:-2])
        assert (await sim.command("sync", devices=sim.rows))["endpoints"] == baseline["endpoints"]
        await sim.stop()
        sim.rows.reverse()
        restarted = await sim.start()
        assert restarted["commissioned"] and restarted["endpoints"] == baseline["endpoints"]
        assert (await sim.command("sync",devices=sim.rows))["updated"] == 0
        assert await read(6, 1026) == -100
        assert await read(2, 57, 17) is False
        print("PASS fabric and endpoint identity after remove, add, restart and reorder")
        reopened = await sim.command("open", seconds=15)
        assert reopened["window"] and reopened["code"] != second["code"]
        await asyncio.sleep(16)
        assert not (await sim.command("status"))["window"]
        assert (await sim.command("open", seconds=90))["window"]
        assert not (await sim.command("close"))["window"]
        print("PASS expiry, code rotation, explicit close")
        print(next(line for line in Path(f"/proc/{sim.process.pid}/status").read_text().splitlines()
                   if line.startswith("VmRSS:")))
        await sim.stop()
    finally:
        await link.close()
        if hasattr(sim, "process") and sim.process.returncode is None:
            sim.process.terminate()
            await sim.process.wait()


if __name__ == "__main__":
    if not (os.geteuid() == 0 and Path("/.dockerenv").is_file() and Path.cwd() == Path("/lab")):
        raise SystemExit("Requires disposable lab")
    if sys.argv[1:] == ["setup"]:
        setup()
    elif sys.argv[1:] == ["run"]:
        asyncio.run(main())
    else:
        raise SystemExit(2)
