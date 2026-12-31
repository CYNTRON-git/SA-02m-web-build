"""Local unprovisioned Mesh beacons via one explicitly assigned BlueZ Mesh daemon."""
import asyncio
import contextlib
import json
import math
import os
from pathlib import Path
import stat
import time
import uuid

from ble_bluez import BUS_PATH, DBUS, OBJECTS, BusCalls
from discovery import scan
from mesh_daemon import arguments, proof_file
from network import Refusal

MESH = "org.bluez.mesh"
ROOT = "/org/bluez/mesh"
NETWORK = MESH + ".Network1"
MANAGE = MESH + ".Management1"
APP = MESH + ".Application1"
PROVISIONER = MESH + ".Provisioner1"
AGENT = MESH + ".ProvisionAgent1"
ELEMENT = MESH + ".Element1"
BASE = "/ru/cyntron/mesh"
APPLICATION = BASE + "/application"
WINDOW = 60


def verify_binding(adapter, pid):
    """Require the same service instance, UID, USB generation and HCI binding."""
    try:
        expected = arguments(adapter)
        proc = Path("/proc") / str(pid)
        proof = proof_file(adapter["id"])
        info = proof.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022
                or info.st_size > 4096 or proc.stat().st_uid != 0):
            return False
        if json.loads(proof.read_bytes()) != {"pid": pid, "adapter": adapter}:
            return False
        instance = "/sa02m-mesh@" + adapter["id"] + ".service"
        if not any(line.endswith(instance) for line in (proc / "cgroup").read_text().splitlines()):
            return False
        argv = (proc / "cmdline").read_bytes().split(b"\x00")
        return argv == [os.fsencode(arg) for arg in expected] + [b""] and adapter in scan()
    except (OSError, ValueError, TypeError, KeyError):
        return False


def objects():
    from dbus_next import Variant as V

    # No vendor models or remote provisioning. FFFF is a lab placeholder,
    # not a manufacturer's assigned Bluetooth company number.
    return {
        APPLICATION: {APP: {"CompanyID": V("q", 0xffff), "ProductID": V("q", 1),
                           "VersionID": V("q", 1)}, PROVISIONER: {}},
        BASE + "/agent": {AGENT: {"Capabilities": V("as", [])}},
        BASE + "/ele00": {ELEMENT: {"Index": V("y", 0), "Models": V("a(qa{sv})", []),
                                  "VendorModels": V("a(qqa{sv})", [])}},
    }


class Driver(BusCalls):
    def __init__(self, changed, lost):
        self.changed, self.lost = changed, lost
        self.bus = self.owner = self.pid = self.watch = None
        self.node = self.pending = None
        self.failed = self.closing = False
        self.deadline = 0
        self.found = {}
        self.lock = asyncio.Lock()

    def _valid(self):
        return (self.pid and not self.failed and verify_binding(self.adapter, self.pid))

    def _lost(self):
        if self.closing or self.failed:
            return
        self.failed = True
        self.deadline = 0
        if self.pending and not self.pending.done():
            self.pending.set_result(False)
        self.lost()

    async def _watch(self):
        try:
            await self.bus.wait_for_disconnect()
        except Exception:
            pass
        self._lost()

    def _receive(self, msg):
        from dbus_next import Message, MessageType
        if self.closing or self.failed:
            return
        if (msg.message_type == MessageType.SIGNAL and msg.sender == DBUS
                and msg.interface == DBUS and msg.path == BUS_PATH and msg.member == "NameOwnerChanged"
                and self.owner and msg.body[:2] == [MESH, self.owner]):
            self._lost()
            return
        if (msg.message_type != MessageType.METHOD_CALL or not self.owner or msg.sender != self.owner
                or not self._valid()):
            return
        reply = Message.new_method_return
        if (msg.path == BASE and msg.interface == OBJECTS and msg.member == "GetManagedObjects"
                and not msg.signature):
            return reply(msg, "a{oa{sa{sv}}}", [objects()])
        if msg.path != APPLICATION:
            return
        if msg.interface == APP and self.pending and not self.pending.done():
            if msg.member == "JoinComplete" and msg.signature == "t":
                try:
                    self._store(msg.body[0])
                except OSError:
                    self.pending.set_result(False)
                    return Message.new_error(msg, MESH + ".Error.Failed", "storage")
                self.pending.set_result(True)
                return reply(msg)
            if msg.member == "JoinFailed":
                self.pending.set_result(False)
                return reply(msg)
        if (msg.interface == PROVISIONER and msg.member == "ScanResult"
                and msg.signature == "naya{sv}"):
            rssi, data, options = msg.body
            # BlueZ reports the primary local unicast address as Server.
            if "Server" not in options or options["Server"].value == 1:
                self._beacon(rssi, data)
            return reply(msg)
        # This client never provisions remote nodes or supplies network data.
        return Message.new_error(msg, MESH + ".Error.NotAuthorized", "unsupported")

    def _beacon(self, rssi, raw):
        if (time.monotonic() >= self.deadline or len(raw) not in (16, 18, 22)
                or not -127 <= rssi <= 20 or not any(raw[:16])):
            return
        identity = uuid.UUID(bytes=raw[:16])
        key = "mesh_" + identity.hex
        if key not in self.found and len(self.found) >= 128:
            return
        self.found[key] = dict(id=key, uuid=str(identity), name="Mesh · " + identity.hex[:8],
                               model="PB-ADV", kind="mesh", rssi=rssi, last_seen=int(time.time()),
                               saved=False, controls=[], values={}, observed={})
        self.changed()

    def _store(self, token):
        tmp = self.file.with_suffix(".tmp")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_TRUNC, 0o600), "w") as f:
            os.fchmod(f.fileno(), 0o600)
            json.dump({"uuid": self.identity.hex, "token": token}, f)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(self.file)
        directory = os.open(self.file.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    def _load(self):
        try:
            info = self.file.lstat()
        except FileNotFoundError:
            return None
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 256
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_uid != os.geteuid()):
            raise Refusal("mismatch")
        try:
            data = json.loads(self.file.read_bytes())
            self.identity = uuid.UUID(hex=data["uuid"])
            token = data["token"]
            if type(token) is not int or not 0 <= token < 2**64:
                raise ValueError
            return token
        except (TypeError, ValueError, KeyError, AttributeError):
            # Includes a pending CreateNetwork after an uncertain interruption.
            raise Refusal("mismatch") from None

    async def _attach(self, token):
        if not self._valid():
            raise Refusal("identity")
        path = await self._call(ROOT, NETWORK, "Attach", "ot", [BASE, token])
        if not isinstance(path, str) or path.lower() != ROOT + "/node" + self.identity.hex:
            raise Refusal("mismatch")
        self.node = path

    async def _connect(self):
        try:
            from dbus_next import BusType
            from dbus_next.aio import MessageBus
            self.bus = MessageBus(bus_type=BusType.SYSTEM)
            await asyncio.wait_for(self.bus.connect(), 4)
        except (ImportError, FileNotFoundError):
            raise Refusal("dependencies") from None
        except Exception:
            raise Refusal("connection") from None
        self.watch = asyncio.create_task(self._watch())
        self.bus.add_message_handler(self._receive)
        rule = f"type='signal',sender='{DBUS}',interface='{DBUS}',member='NameOwnerChanged',arg0='{MESH}'"
        await self._call(BUS_PATH, DBUS, "AddMatch", "s", [rule])
        # GetNameOwner cannot activate a default --io=auto daemon.
        self.owner = await self._call(BUS_PATH, DBUS, "GetNameOwner", "s", [MESH])
        user = await self._call(BUS_PATH, DBUS, "GetConnectionUnixUser", "s", [self.owner])
        self.pid = await self._call(BUS_PATH, DBUS, "GetConnectionUnixProcessID", "s", [self.owner])
        if user != 0 or not self._valid():
            raise Refusal("identity")

    async def open(self, adapter, directory):
        if adapter not in scan():
            raise Refusal("identity")
        try:
            arguments(adapter)
        except (ValueError, KeyError, TypeError):
            raise Refusal("identity") from None
        self.adapter = adapter
        self.file = directory / ("mesh-" + adapter["id"] + ".json")
        token = self._load()
        try:
            await self._connect()
            if token is not None:
                await self._attach(token)
        except BaseException:
            await self.close()
            raise

    def status(self):
        seconds = max(0, math.ceil(self.deadline - time.monotonic()))
        return dict(info="BlueZ Mesh · PB-ADV", created=bool(self.node), seconds=seconds,
                    mode="scan" if seconds else "", devices=[
                        dict(row, online=bool(seconds) and int(time.time()) - row["last_seen"] < WINDOW)
                        for row in self.found.values()])

    async def _create(self):
        if self.node or self.file.exists():
            raise Refusal("mismatch")
        self.identity = uuid.uuid4()
        self._store(None)
        self.pending = asyncio.get_running_loop().create_future()
        try:
            await self._call(ROOT, NETWORK, "CreateNetwork", "oay", [BASE, self.identity.bytes])
            if not await asyncio.wait_for(self.pending, 5):
                raise Refusal("failed")
            token = self._load()
            if token is None:
                raise Refusal("mismatch")
            await self._attach(token)
        except BaseException:
            # A timeout is not proof that the daemon skipped network creation.
            self._lost()
            raise
        finally:
            self.pending = None

    async def command(self, req):
        if self.lock.locked():
            raise Refusal("busy")
        async with self.lock:
            if self.closing or not self._valid():
                raise Refusal("identity")
            action = req["action"]
            if action == "create":
                await self._create()
            elif action not in ("scan", "cancel"):
                raise Refusal("unsupported")
            elif not self.node:
                raise Refusal("not_formed")
            elif action == "scan":
                if self.deadline > time.monotonic():
                    raise Refusal("busy")
                from dbus_next import Variant
                self.found.clear()
                self.deadline = time.monotonic() + WINDOW
                try:
                    await self._call(self.node, MANAGE, "UnprovisionedScan", "a{sv}",
                                     [{"Seconds": Variant("q", WINDOW)}])
                except BaseException:
                    self.deadline = 0
                    raise
            elif self.deadline:
                await self._call(self.node, MANAGE, "UnprovisionedScanCancel")
                self.deadline = 0
            self.changed()

    async def close(self):
        self.closing = True
        if self.bus is not None:
            try:
                if self.node and self.deadline > time.monotonic() and self._valid():
                    with contextlib.suppress(Refusal):
                        await self._call(self.node, MANAGE, "UnprovisionedScanCancel")
            finally:
                self.bus.disconnect()
                if self.watch:
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(self.watch, 2)
                self.bus = None
        self.deadline = 0
        self.node = self.owner = self.pid = None
        self.found.clear()
