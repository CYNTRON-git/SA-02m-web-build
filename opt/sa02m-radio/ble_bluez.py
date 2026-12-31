"""One BlueZ discovery client, scoped to a selected kernel HCI index."""
import asyncio
from contextlib import suppress
import re

from ble_codec import BAS, BTHOME, ESS, GATT, decode_gatt
from network import Refusal

BLUEZ = "org.bluez"
DBUS = "org.freedesktop.DBus"
BUS_PATH = "/org/freedesktop/DBus"
PROPS = DBUS + ".Properties"
OBJECTS = DBUS + ".ObjectManager"
ADAPTER = BLUEZ + ".Adapter1"
DEVICE = BLUEZ + ".Device1"
CHAR = BLUEZ + ".GattCharacteristic1"
SERVICE = BLUEZ + ".GattService1"
ERRORS = {
    "AccessDenied": "denied", "NotAuthorized": "denied", "NotPermitted": "denied",
    "NotSupported": "unsupported", "InProgress": "busy", "AlreadyConnected": "busy",
    "NotReady": "offline", "NotConnected": "offline", "UnknownObject": "offline",
    "NotFound": "mismatch", "AlreadyExists": "mismatch", "Busy": "busy",
    "ServiceUnknown": "dependencies", "NameHasNoOwner": "dependencies", "NoReply": "timeout",
}


def plain(fields):
    return {k: v.value for k, v in fields.items()}


class BusCalls:
    """Direct all application calls to the initial D-Bus unique owner."""

    async def _call(self, path, interface, method, signature="", body=None, timeout=4):
        from dbus_next import Message, MessageType

        dest = DBUS if interface == DBUS else self.owner
        if not dest:
            raise Refusal("connection")
        message = Message(destination=dest, path=path, interface=interface, member=method,
                          signature=signature, body=body or [])
        try:
            reply = await asyncio.wait_for(self.bus.call(message), timeout)
        except TimeoutError:
            raise Refusal("timeout") from None
        except Exception:
            raise Refusal("connection") from None
        if reply.message_type == MessageType.ERROR:
            raise Refusal(ERRORS.get(reply.error_name.rsplit(".", 1)[-1], "failed"))
        if reply.sender != dest:
            raise Refusal("identity")
        return reply.body[0] if reply.body else None


class Client(BusCalls):
    def __init__(self, port, report, lost, valid, *, bus_address=None):
        if not re.fullmatch(r"hci[0-9]{1,5}", port):
            raise Refusal("identity")
        self.path = "/org/bluez/" + port
        self.pattern = re.compile(self.path + r"/dev_[A-F0-9]{2}(?:_[A-F0-9]{2}){5}")
        self.report, self.lost, self.valid = report, lost, valid
        self.bus_address = bus_address
        self.bus = self.owner = self.watch = None
        self.discovery = ""
        self.closing = False
        self.cache = {}

    def _remember(self, path, fields, live):
        if not self.pattern.fullmatch(path) or (path not in self.cache and len(self.cache) >= 512):
            return
        data = self.cache.setdefault(path, {})
        data.update({key: fields[key] for key in ("Adapter", "Address", "AddressType", "Name",
                    "UUIDs", "Connected", "ServicesResolved") if key in fields})
        if not live or not self.discovery or data.get("Adapter") != self.path:
            return
        address = data.get("Address", "").upper()
        if not path.endswith("/dev_" + address.replace(":", "_")):
            return
        # Never mark an old GetManagedObjects snapshot or a name change as a live packet.
        service = fields.get("ServiceData", {})
        if "RSSI" not in fields and not service:
            return
        advertised = dict(data, UUIDs=set(data.get("UUIDs", ())) | service.keys())
        self.report(address, advertised, fields.get("RSSI"), getattr(service.get(BTHOME), "value", None))

    def _signal(self, msg):
        from dbus_next import MessageType

        if self.closing or not self.owner or msg.message_type != MessageType.SIGNAL:
            return
        if (msg.sender == DBUS and msg.path == BUS_PATH and msg.interface == DBUS
                and msg.member == "NameOwnerChanged" and msg.body[:2] == [BLUEZ, self.owner]):
            self.lost()
            return
        if msg.sender != self.owner:
            return
        if msg.interface == OBJECTS and msg.member == "InterfacesRemoved":
            path, names = msg.body
            if path == self.path and ADAPTER in names:
                self.lost()
            if DEVICE in names:
                self.cache.pop(path, None)
        elif msg.interface == OBJECTS and msg.member == "InterfacesAdded":
            path, fields = msg.body
            if DEVICE in fields:
                self._remember(path, plain(fields[DEVICE]), True)
        elif msg.interface == PROPS and msg.member == "PropertiesChanged":
            iface, fields, invalidated = msg.body
            if msg.path == self.path and iface == ADAPTER:
                if plain(fields).get("Powered") is False:
                    self.lost()
            if iface == DEVICE:
                for key in invalidated:
                    self.cache.get(msg.path, {}).pop(key, None)
                self._remember(msg.path, plain(fields), True)

    async def _watch(self):
        try:
            await self.bus.wait_for_disconnect()
        except Exception:
            pass
        if not self.closing:
            self.lost()

    async def open(self):
        try:
            from dbus_next import BusType, Variant
            from dbus_next.aio import MessageBus
            self.bus = MessageBus(bus_type=BusType.SYSTEM, bus_address=self.bus_address)
            await asyncio.wait_for(self.bus.connect(), 6)
        except (ImportError, FileNotFoundError):
            raise Refusal("dependencies") from None
        except Exception:
            raise Refusal("connection") from None
        self.watch = asyncio.create_task(self._watch())
        self.bus.add_message_handler(self._signal)
        for rule in (f"sender='{DBUS}',interface='{DBUS}',member='NameOwnerChanged',arg0='{BLUEZ}'",
                     f"sender='{BLUEZ}',interface='{PROPS}',path_namespace='{self.path}'",
                     f"sender='{BLUEZ}',interface='{OBJECTS}'"):
            await self._call(BUS_PATH, DBUS, "AddMatch", "s", ["type='signal'," + rule])
        self.owner = await self._call(BUS_PATH, DBUS, "GetNameOwner", "s", [BLUEZ])
        initial = await self._call("/", OBJECTS, "GetManagedObjects")
        props = plain(initial.get(self.path, {}).get(ADAPTER, {}))
        if not props or not self.valid():
            raise Refusal("identity")
        for path, interfaces in initial.items():
            if DEVICE in interfaces:
                self._remember(path, plain(interfaces[DEVICE]), False)
        if not props.get("Powered"):
            await self._call(self.path, PROPS, "Set", "ssv", [ADAPTER, "Powered", Variant("b", True)])
            if not (await self._call(self.path, PROPS, "Get", "ss", [ADAPTER, "Powered"])).value:
                raise Refusal("offline")

    async def discover(self, mode):
        """Release only the discovery acquired by this D-Bus connection."""
        from dbus_next import Variant

        if mode == self.discovery:
            return
        if self.discovery:
            await self._call(self.path, ADAPTER, "StopDiscovery")
            self.discovery = ""
        if not mode:
            return
        if not self.valid():
            raise Refusal("identity")
        args = {"Transport": Variant("s", "le"), "DuplicateData": Variant("b", True)}
        if mode == "monitor":
            args["UUIDs"] = Variant("as", [BTHOME, BAS, ESS])
        await self._call(self.path, ADAPTER, "SetDiscoveryFilter", "a{sv}", [args])
        self.discovery = mode
        try:
            await self._call(self.path, ADAPTER, "StartDiscovery")
        except BaseException:
            # An interrupted call may have actually started. Release this bus owner.
            self.discovery = ""
            self.bus.disconnect()
            raise

    async def read(self, address, address_type):
        """Read only standard remote attributes on this device, never write or pair."""
        path = self.path + "/dev_" + address.replace(":", "_")
        if not self.pattern.fullmatch(path) or not self.valid():
            raise Refusal("identity")
        data = plain(await self._call(path, PROPS, "GetAll", "s", [DEVICE]))
        if (data.get("Address") != address or data.get("AddressType") != address_type
                or data.get("Adapter") != self.path):
            raise Refusal("identity")
        acquired = False
        try:
            async with asyncio.timeout(13):
                if not data.get("Connected"):
                    await self._call(path, DEVICE, "Connect", timeout=8)
                    acquired = True
                while not (await self._call(path, PROPS, "Get", "ss", [DEVICE, "ServicesResolved"])).value:
                    await asyncio.sleep(0.25)
                objects = await self._call("/", OBJECTS, "GetManagedObjects")
                return await self._measure(path, objects)
        except TimeoutError:
            raise Refusal("timeout") from None
        finally:
            if acquired and self.valid():
                with suppress(Refusal):
                    await self._call(path, DEVICE, "Disconnect", timeout=2)

    async def _measure(self, path, objects):
        values = {}
        for remote, interfaces in objects.items():
            if not remote.startswith(path + "/") or CHAR not in interfaces:
                continue
            props = plain(interfaces[CHAR])
            parent = props.get("Service", "")
            service = plain(objects.get(parent, {}).get(SERVICE, {}))
            prefix, key = service.get("UUID"), props.get("UUID")
            if (service.get("Device") != path or not parent.startswith(path + "/")
                    or (prefix, key) not in GATT or "read" not in props.get("Flags", ())):
                continue
            payload = await self._call(remote, CHAR, "ReadValue", "a{sv}", [{}])
            try:
                field, value = decode_gatt(prefix, key, payload)
            except ValueError:
                continue
            if field in values:
                raise Refusal("mismatch")
            values[field] = value
        if not values:
            raise Refusal("unsupported")
        return values

    async def close(self):
        self.closing = True
        if self.bus is None:
            return
        try:
            if self.discovery and self.bus.connected:
                with suppress(Refusal):
                    await self.discover("")
        finally:
            self.bus.disconnect()
            if self.watch:
                with suppress(TimeoutError):
                    await asyncio.wait_for(self.watch, 2)
            self.cache.clear()
