#!/usr/bin/env python3
"""Disposable Hub + PTY maintenance lab. It never accepts a serial or network address."""
import argparse
import asyncio
from contextlib import ExitStack
from copy import deepcopy
import hashlib
import json
import logging
import os
from pathlib import Path
import pty
import sys
import tempfile
import tty
from unittest.mock import AsyncMock, patch

if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--source", type=Path, required=True)
    cli.add_argument("--ember", type=Path, required=True)
    cli.add_argument("--thread", type=Path, required=True)
    args = cli.parse_args()
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(args.source),
                    str(args.source / "pmg24-vendor"), str(args.source / "vendor")]

from aiospinel import CommandID, HDLCLiteFrame, PropertyID, ResetReason, SpinelFrame
from bellows import ash
from bellows.ezsp import EZSP
from bellows.zigbee.application import ControllerApplication
from zigpy.backups import NetworkBackup
from zigpy.exceptions import NetworkNotFormed
from zigpy import state, types as t
from zigpy.zdo.types import LogicalType

import discovery
import hub
import maintenance
import network
import pmg24
import pmg24_worker
import pty_qa
import service

IEEE = t.EUI64.convert("de:ad:be:ef:10:20:30:40")
CHILD = t.EUI64.convert("00:11:22:33:44:55:66:77")
DEVICE = "zb_0011223344556677_1"


class RadioPeer:
    """Real wire framing, deterministic answers for the tested subset of EZSP v13."""
    def __init__(self, fd):
        self.fd = fd
        self.mode = "ember"
        self.buf = bytearray()
        self.version = (7, 4, 5, 0)
        self.nvram = None
        self.ieee = IEEE
        self.image = self.gecko = None
        self.failed = None
        self.records = []
        self.ash_seq = self.resets = self.spinel_queries = self.commands = 0

    def write_ash(self, frame):
        wire = ash.AshProtocol._stuff_bytes(frame.to_bytes())
        os.write(self.fd, wire + b"\x7e")

    def ncp(self, wire):
        if b"\x1a" in wire:
            wire = wire.rsplit(b"\x1a", 1)[1]
        try:
            frame = ash.parse_frame(ash.AshProtocol._unstuff_bytes(wire))
        except ash.ParsingError:
            return
        if isinstance(frame, ash.RstFrame):
            self.ash_seq = 0
            self.resets += 1
            self.write_ash(ash.RStackFrame(version=2, reset_code=11))
            return
        if isinstance(frame, ash.AckFrame):
            return
        assert isinstance(frame, ash.DataFrame), type(frame)
        self.commands += 1
        data = frame.ezsp_frame
        extended = data[2] == 1 and len(data) >= 5
        prefix = data[:1] + b"\x80" + data[2:5 if extended else 3]
        command = int.from_bytes(data[3:5], "little") if extended else data[2]
        if command == 0:  # version
            rsp = b"\x0d\x02\x50\x74"
        elif command == 71:  # No custom XNCP commands
            rsp = b"\x01\x00"
        elif command == 11:  # getMfgToken
            rsp = b"\x06SONOFF"
        elif command == 170:  # getValue(VALUE_VERSION_INFO)
            rsp = b"\x00\x06\x00\x00" + bytes(self.version)
        elif command == 38:
            rsp = self.ieee.serialize()
        elif command == 24:
            rsp = b"\x02" if self.nvram else b"\x00"
        elif command == 34:
            rsp = b"\x00"
        elif command == 143:  # launchStandaloneBootloader
            rsp = b"\x00"
        else:
            raise AssertionError(f"unexpected EZSP command {command}")
        self.write_ash(ash.DataFrame(frm_num=self.ash_seq, re_tx=False,
                                     ack_num=(frame.frm_num + 1) % 8, ezsp_frame=prefix + rsp))
        self.ash_seq = (self.ash_seq + 1) % 8
        if command == 143:
            # Wait for the ASH acknowledgement before switching to the menu.
            self.mode = "entering"

    def spinel(self, wire):
        try:
            frame = SpinelFrame.from_bytes(HDLCLiteFrame.from_bytes(wire).data)
        except (ValueError, IndexError):
            return
        if frame.command_id == CommandID.RESET:
            assert frame.data == ResetReason.BOOTLOADER.serialize()
            self.enter()
            return
        assert frame.command_id == CommandID.PROP_VALUE_GET
        assert frame.data == PropertyID.NCP_VERSION.serialize()
        payload = frame.data + b"SL-OPENTHREAD/2.4.4.0_GitHub-fixture; EFR32\x00"
        rsp = SpinelFrame(frame.header, CommandID.PROP_VALUE_IS, payload)
        self.spinel_queries += 1
        os.write(self.fd, HDLCLiteFrame(rsp.serialize()).serialize())

    def enter(self):
        assert self.image
        self.gecko = pty_qa.Emulator(self.fd, self.image)
        self.mode = "loader"

    def process(self):
        if self.mode == "loader":
            self.gecko.process()
            if self.gecko.mode == "spinel":
                target = pmg24.identify(self.image)
                self.records.append((target["role"], self.gecko.blocks, self.gecko.naks))
                self.mode = target["role"]
                self.nvram = None
            return
        self.buf.extend(os.read(self.fd, 4096))
        while b"\x7e" in self.buf:
            part, _, self.buf = self.buf.partition(b"\x7e")
            if not part:
                continue
            if self.mode == "ember":
                self.ncp(bytes(part))
            elif self.mode == "thread":
                self.spinel(bytes(part))
            else:
                assert self.mode == "entering", self.mode
                assert isinstance(ash.parse_frame(ash.AshProtocol._unstuff_bytes(part)), ash.AckFrame)
                self.enter()

    def ready(self):
        try:
            self.process()
        except Exception as exc:
            self.failed = exc
            asyncio.get_running_loop().remove_reader(self.fd)

    def check(self):
        if self.failed:
            raise self.failed


class OtherRadio:
    """Captures accidental restarts of an unrelated simulated BLE adapter."""
    def __init__(self, changed, lost):
        self.closed = False

    async def open(self, row, directory):
        self.unit = row["id"]

    async def close(self):
        self.closed = True

    def status(self):
        return {"devices": []}


def application(peer):
    """Transport and ASH/EZSP are real. Network storage and RF reports are simulated."""
    class Application(ControllerApplication):
        async def connect(self):
            self._ezsp = EZSP(self.config["device"], self)
            await self._ezsp.connect(use_thread=False)
            assert (await self._ezsp.getEui64())[0] == peer.ieee

        async def disconnect(self):
            if self._ezsp:
                await self._ezsp.disconnect()

        async def load_network_info(self, *, load_devices=False):
            status, = await self._ezsp.networkState()
            if not status:
                raise NetworkNotFormed("Node is not part of a network")
            assert int(status) == 2
            self.state.node_info, self.state.network_info = deepcopy(peer.nvram)

        async def form_network(self, **kwargs):
            assert not peer.nvram and self.config["network"]["channel"] == 15
            peer.nvram = (state.NodeInfo(nwk=t.NWK(0), ieee=peer.ieee, logical_type=LogicalType.Coordinator),
                          state.NetworkInfo(
                              pan_id=t.PanId(0x3124), channel=15, extended_pan_id=t.ExtendedPanId([42]*8),
                              channel_mask=t.Channels.from_channel_list([15]), security_level=5,
                              network_key=state.Key(key=t.KeyData([73]*16), tx_counter=7700),
                              source="qa"))

        async def write_network_info(self, *, node_info, network_info):
            assert node_info.ieee == (await self._ezsp.getEui64())[0]
            assert not peer.nvram
            peer.nvram = deepcopy((node_info, network_info))

        async def initialize(self, *, auto_form=False):
            assert not auto_form
            await self.load_network_info(load_devices=True)
            if CHILD in self.state.network_info.children:
                self.announce()

        async def permit(self, seconds):
            status, = await self._ezsp.permitJoining(duration=seconds)
            assert int(status) == 0
            if seconds:
                assert seconds == 120 and not peer.nvram[1].children
                peer.nvram[1].children.append(CHILD)
                peer.nvram[1].nwk_addresses[CHILD] = t.NWK(0x2051)
                peer.nvram[1].key_table.append(state.Key(key=t.KeyData([14]*16), partner_ieee=CHILD))
                self.announce()

        def announce(self):
            dev = self.add_device(CHILD, t.NWK(0x2051))
            dev.model = "QA temperature"
            ep = dev.add_endpoint(1)
            cluster = ep.add_input_cluster(0x402)
            cluster.bind = AsyncMock(return_value=[0])
            cluster.configure_reporting = AsyncMock(return_value={0:0})
            cluster.read_attributes = AsyncMock(return_value=({0:2150}, {}))
            self.listener_event("device_joined", dev)
            self.listener_event("device_initialized", dev)
    return Application


class Lab:
    def __init__(self, directory, peer, port):
        self.folder, self.peer, self.port = directory, peer, port
        self.lock = directory / "hardware.lock"
        self.lock.touch()
        self.node = directory / "1-2"
        self.node.mkdir()
        for key, value in dict(idVendor="10c4", idProduct="ea60", manufacturer="SONOFF",
                               product="SONOFF Dongle Plus MG24", serial="QA000789", devnum="3").items():
            (self.node / key).write_text(value)
        self.cabled = True
        self.uart = "ttyUSB2"
        self.ble = dict(protocol="ble", variant="bt500", stack="bluez", interface=0, port="hci7",
                        name="QA secondary", id="d"*16, resource="e"*16, unit="f"*16,
                        driver="btusb", issue="", confirm=False, persistent=True, generation="22")

    def scan(self):
        with patch.object(discovery, "interfaces", return_value={0:(self.uart, "")}):
            return (discovery.profiles(self.node) if self.cabled else []) + [self.ble]

    def stable(self, adapter):
        if adapter not in self.scan() or self.peer.mode != "ember":
            raise network.Refusal("identity")
        return self.port

    def bind(self, port, identity=None):
        candidates = [row for row in self.scan() if row["protocol"] == "zigbee" and row["port"] == port]
        if len(candidates) != 1 or (identity is not None and identity != candidates[0]):
            raise pmg24.Error("changed")
        return candidates[0]

    def invoke(self, ticket, expected=None, image=b"", before=None):
        # Exercise the same real flasher in the controller process on a PTY.
        # Fake USB discovery and worker launch are confined to the fixture.
        def check():
            self.peer.check()
            self.bind(ticket["port"], ticket)
        target = firmware = None
        if expected is not None:
            target, firmware = pmg24_worker._parse(image, expected)
            self.peer.image = image
        try:
            return asyncio.run(pmg24_worker._job(self.port, check, before, target, firmware))
        finally:
            check()

    async def start(self):
        self.hub = hub.Hub(self.folder, self.folder, discover=self.scan, drivers=lambda _:OtherRadio)
        self.hub.maintenance.lock = self.lock
        self.sock = self.folder / "hub"
        self.server = await asyncio.start_unix_server(
            lambda r,w: service.client(self.hub, r, w), path=self.sock, limit=2048)
        await self.tick()

    async def stop(self):
        self.server.close()
        await self.server.wait_closed()
        await self.hub.shutdown()
        self.sock.unlink(missing_ok=True)

    async def tick(self):
        for _ in range(2):
            await self.hub.maintain()
            for slot in [self.hub,*self.hub.slots.values()]:
                if slot.opening:
                    await asyncio.wait_for(asyncio.wait({slot.opening}),timeout=30)
            if self.hub.network and self.hub.network.tasks:
                await asyncio.gather(*tuple(self.hub.network.tasks))
        self.hub.flush()
        self.peer.check()

    async def call(self, req=None, blob=b"", *, rejected=None):
        r,w = await asyncio.open_unix_connection(self.sock, limit=2**20)
        try:
            w.write((service.encode(req) if req is not None else b"GET") + b"\n" + blob)
            await w.drain()
            raw = await asyncio.wait_for(r.readline(), 10)
            result = json.loads(raw)
            assert b'network_key' not in raw and b'tc_link_key' not in raw
            if rejected:
                assert not result["ok"] and result["error"] in rejected, result.get("error")
            else:
                assert result["ok"], result.get("error")
            return result
        finally:
            w.close()
            await w.wait_closed()

    def request(self, op, **params):
        return dict(action="pmg24",operation=op,adapter=self.uid,generation=self.generation,**params)

    async def action(self, op, *, failure="", **params):
        await self.call(self.request(op, **params))
        task = self.hub.maintenance.task
        assert task
        await asyncio.wait_for(task, timeout=145)
        self.peer.check()
        job = (await self.call())["pmg24"]["job"]
        assert job["error"] == failure and job["state"] == ("error" if failure else "done"), job
        assert not self.hub.maintenance.resource

    async def prepare(self, image):
        blob = image.read_bytes()
        result = await self.call(self.request("stage",size=len(blob)), blob)
        assert result["image"]["sha256"] == hashlib.sha256(blob).hexdigest()
        return dict(ticket=result["ticket"], sha256=result["image"]["sha256"], confirm=True)

    async def reading(self):
        status = await self.call()
        assert status["state"] == "online", (status["state"],status["error"])
        dev, = status["devices"]
        assert dev["id"] == DEVICE and dev["values"]["temperature"] == 21.5, dev["id"]
        assert dev["name"] == "Temperature QA"

    async def cycle(self, rcp, ncp):
        self.uid = self.scan()[0]["id"]
        self.generation = "3"
        await self.start()
        start = dict(action="start",adapter=self.uid)
        await self.call(dict(action="start",protocol="ble",adapter=self.ble["id"],
                             generation=self.ble["generation"],confirmed=True))
        await self.call(start)
        await self.tick()
        assert (await self.call())["error"] == "not_formed"
        await self.call(dict(start,action="form",channel=15))
        await self.tick()
        assert self.hub.state == "online", self.hub.error
        await self.call(dict(action="join",seconds=120))
        await self.tick()
        assert (await self.call())["added"] == [str(CHILD)]
        await self.call(dict(action="rename",id=DEVICE,name="Temperature QA"))
        await self.call(dict(action="join",seconds=0))
        await self.reading()
        await self.call(self.request("probe"), rejected={"busy"})
        print("PASS Hub form, ASH/EZSP v13, join, ZCL temperature, name and busy denial")
        self.cabled=False
        await self.tick()
        assert (await self.call())["state"] == "missing"
        self.cabled=True
        self.uart = "ttyUSB3"
        (self.node / "serial").write_text("DIFFERENT")
        await self.tick()
        assert (await self.call())["state"] == "missing"
        (self.node / "serial").write_text("QA000789")
        self.generation = "4"
        (self.node / "devnum").write_text(self.generation)
        await self.tick()
        await self.reading()
        await self.stop()
        await self.start()
        await self.reading()
        print("PASS wrong USB rejected, original re-enumerated, hub restarted")
        other = self.hub.slots["ble"].owner
        assert other and not other.closed
        await self.call(dict(action="stop"))
        await self.action("probe")
        await self.action("backup")
        profile,backup = self.hub.maintenance.files(self.scan()[0])
        saved = NetworkBackup.from_dict(maintenance.read_private(backup)["data"])
        assert CHILD in saved.network_info.children and saved.is_complete()
        pending = await self.prepare(rcp)
        self.generation = "5"
        (self.node / "devnum").write_text(self.generation)
        await self.call(self.request("flash",**pending), rejected={"probe","changed"})
        assert not self.peer.records
        await self.action("probe")
        params = await self.prepare(rcp)
        replace = os.replace
        cut = False

        def fail_marker(source, destination):
            nonlocal cut
            if (destination == profile and
                    json.loads(source.read_bytes()).get("interrupted") is True):
                cut = True
                raise OSError("fixture: power loss before replacing marker")
            return replace(source, destination)

        with patch.object(maintenance.os, "replace", fail_marker):
            await self.action("flash", failure="backup", **params)
        assert cut and not self.peer.records
        assert maintenance.read_private(profile)["role"] == "ember"
        assert maintenance.read_private(backup)["ready"]
        await self.call(self.request("flash",**params),rejected={"changed","probe"})
        await self.action("probe")
        params = await self.prepare(rcp)
        await self.action("flash",**params)
        assert self.peer.mode == "thread" and self.peer.nvram is None
        await self.call(self.request("flash",**params),rejected={"changed","probe"})
        assert maintenance.read_private(profile)["role"] == "thread"
        assert maintenance.read_private(backup)["ready"]
        assert self.hub.slots["ble"].owner is other and not other.closed
        print("PASS stale grant denied, backup, NCP to Thread via XMODEM, Spinel verified")
        previous = maintenance.read_private(profile)
        await self.action("probe")
        params = await self.prepare(ncp)
        cut = False

        def fail_commit(source, destination):
            nonlocal cut
            if (destination == profile and
                    json.loads(source.read_bytes()).get("role") == "ember"):
                cut = True
                raise OSError("fixture: power loss after radio reset, before profile commit")
            return replace(source, destination)

        with patch.object(maintenance.os, "replace", fail_commit):
            await self.action("flash",failure="backup",**params)
        assert cut and self.peer.mode == "ember" and self.peer.nvram is None
        assert maintenance.read_private(profile) == {"interrupted": True}
        assert maintenance.read_private(backup)["ready"]
        await self.call(self.request("flash",**params),rejected={"changed","probe"})
        self.cabled = False
        await self.tick()
        # Simulate a stale settings snapshot. Reusing the old profile or a USB
        # generation to infer the active radio application must not be possible.
        maintenance.store(profile, previous)
        self.hub.maintenance = maintenance.Maintenance(self.hub, self.lock)
        self.uart = "ttyUSB7"
        self.generation = "6"
        (self.node / "devnum").write_text(self.generation)
        self.cabled = True
        await self.tick()
        old = (await self.call())["pmg24"]["adapters"][self.uid]
        assert not old["verified"] and old["restorable"] and old["firmware"]["role"] == "thread"
        await self.call(self.request("restore", confirm=True), rejected={"probe"})
        await self.action("probe")
        assert maintenance.read_private(profile)["role"] == "ember"
        print("PASS two simulated power cut boundaries, interrupted marker, USB moved, stale profile reconciled")
        await self.action("restore",confirm=True)
        current = NetworkBackup.from_dict(maintenance.read_private(backup)["data"])
        assert current.supersedes(saved) and current.network_info.children == saved.network_info.children
        await self.action("restore",confirm=True,failure="not_empty")
        await self.call(start)
        await self.tick()
        await self.reading()
        assert self.hub.slots["ble"].owner is other and not other.closed
        assert self.peer.records == [("thread",940,1),("ember",1968,1)]
        print("PASS Thread to Ember, same IEEE, restore, counter advance, nonempty refusal, live sensor and BLE continuity")
        print("Emulated NCP/air. Real wire", self.peer.commands,"EZSP requests,", self.peer.records,
              self.peer.spinel_queries,"Spinel reads")


async def exercise():
    assert pmg24.identify(args.ember)["factory"] and pmg24.identify(args.thread)["baud"] == 460800
    master, slave = pty.openpty()
    tty.setraw(slave)
    peer = RadioPeer(master)
    loop = asyncio.get_running_loop()
    loop.add_reader(master, peer.ready)
    try:
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            lab = Lab(Path(tmp),peer,os.ttyname(slave))
            cls = application(peer)
            for obj, key, value in [
                (hub, "host_claim", lambda:""),(hub,"policy",lambda:{}),
                (network,"controller",lambda _:cls),(network,"stable_port",lab.stable),
                (maintenance,"controller",lambda _:cls),(maintenance,"stable_port",lab.stable),
                (pmg24,"_binding",lab.bind),(pmg24,"available",lambda:True),(pmg24,"_invoke",lab.invoke),
            ]:
                stack.enter_context(patch.object(obj,key,value))
            import matter_link
            stack.enter_context(patch.object(matter_link,"profile",lambda:None))
            try:
                await lab.cycle(args.thread,args.ember)
            finally:
                if hasattr(lab,"hub"):
                    await lab.stop()
    finally:
        loop.remove_reader(master)
        os.close(master)
        os.close(slave)
        peer.check()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    logging.disable(logging.CRITICAL)
    asyncio.run(asyncio.wait_for(exercise(), timeout=390))
