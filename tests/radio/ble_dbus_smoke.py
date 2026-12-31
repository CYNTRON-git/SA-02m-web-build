"""Exercise the BLE driver with a private dbus-daemon and a simulated org.bluez service."""
import asyncio
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "opt/sa02m-radio"))

import ble
from ble_bluez import ADAPTER, BLUEZ, CHAR, DEVICE, OBJECTS, PROPS, SERVICE, Client
from ble_codec import BAS, BTHOME, uuid
from dbus_next import Message, MessageType, Variant
from dbus_next.aio import MessageBus

RADIO = {"id": "abcdef0123456789", "port": "hci3", "protocol": "ble", "stack": "bluez"}
PATH = "/org/bluez/hci3"
SENSOR = PATH + "/dev_AA_BB_CC_DD_EE_FF"
PATH_SERVICE = SENSOR + "/service0001"
PATH_CHAR = PATH_SERVICE + "/char0010"
PROPS_DEVICE = dict(Address=Variant("s", "AA:BB:CC:DD:EE:FF"), Adapter=Variant("o", PATH),
                    AddressType=Variant("s", "public"), UUIDs=Variant("as", [BAS]),
                    Connected=Variant("b", False), Name=Variant("s", "QA sensor"))


async def exercise(address, scratch):
    fake = await MessageBus(bus_address=address).connect()
    await fake.request_name(BLUEZ)
    events, sessions = [], set()
    objects = {
        PATH: {ADAPTER: {"Powered": Variant("b", True)}},
        SENSOR: {DEVICE: dict(PROPS_DEVICE, RSSI=Variant("n", -40))},
        PATH_SERVICE: {SERVICE: {"UUID": Variant("s", BAS), "Device": Variant("o", SENSOR)}},
        PATH_CHAR: {CHAR: {"UUID": Variant("s", uuid(0x2a19)), "Flags": Variant("as", ["read"]),
                           "Service": Variant("o", PATH_SERVICE)}},
    }

    def handler(msg):
        if msg.message_type != MessageType.METHOD_CALL:
            return
        events.append(msg.member)
        reply = Message.new_method_return
        if msg.member == "GetManagedObjects":
            return reply(msg, "a{oa{sa{sv}}}", [objects])
        if msg.member == "SetDiscoveryFilter":
            assert msg.path == PATH and msg.body[0]["Transport"].value == "le"
            return reply(msg)
        if msg.member in ("StartDiscovery", "StopDiscovery"):
            assert msg.path == PATH
            if msg.member == "StartDiscovery":
                sessions.add(msg.sender)
            else:
                sessions.remove(msg.sender)
            return reply(msg)
        if msg.member == "GetAll":
            return reply(msg, "a{sv}", [PROPS_DEVICE])
        if msg.member == "Get":
            return reply(msg, "v", [Variant("b", True)])
        if msg.member in ("Connect", "Disconnect"):
            assert msg.path == SENSOR
            return reply(msg)
        if msg.member == "ReadValue":
            assert msg.path == PATH_CHAR
            return reply(msg, "ay", [b"\x57"])
        raise AssertionError(msg.member)

    fake.add_message_handler(handler)
    lost, changed = asyncio.Event(), asyncio.Event()

    async def ready(predicate):
        async with asyncio.timeout(2):
            while not predicate():
                await asyncio.sleep(0.01)

    def make_client(*args):
        return Client(*args, bus_address=address)

    def signal(path, value):
        return Message.new_signal(path, PROPS, "PropertiesChanged", "sa{sv}as", [DEVICE, value, []])

    other = await MessageBus(bus_address=address).connect()
    driver = ble.Driver(changed.set, lost.set)
    with patch.object(ble, "scan", return_value=[RADIO]), patch.object(ble, "Client", make_client):
        try:
            await driver.open(RADIO, scratch)
            await other.call(Message(destination=BLUEZ, path=PATH, interface=ADAPTER, member="StartDiscovery"))
            await driver.command({"action": "scan"})
            assert len(sessions) == 2 and not lost.is_set()
            assert not driver.status()["devices"]
            await other.send(signal(SENSOR, {"RSSI": Variant("n", -10)}))
            await fake.send(signal(SENSOR.replace("hci3", "hci1"), {"RSSI": Variant("n", -20)}))
            await asyncio.sleep(0.05)
            assert not driver.status()["devices"]
            await fake.send(signal(SENSOR, {"RSSI": Variant("n", -61)}))
            await ready(lambda: driver.status()["devices"])
            key = driver.status()["devices"][0]["id"]
            await driver.command({"action": "save", "id": key})
            await driver.command({"action": "read", "id": key})
            assert driver.status()["devices"][0]["values"] == {"battery": 87}
            assert "Connect" in events and "Disconnect" in events
            path = PATH + "/dev_CC_DD_EE_00_11_22"
            properties = dict(PROPS_DEVICE, Address=Variant("s", "CC:DD:EE:00:11:22"),
                              ServiceData=Variant("a{sv}", {BTHOME: Variant("ay", bytes.fromhex("4002c40903bf13"))}))
            await fake.send(Message.new_signal("/", OBJECTS, "InterfacesAdded", "oa{sa{sv}}",
                                              [path, {DEVICE: properties}]))
            await ready(lambda: len(driver.status()["devices"]) == 2)
            assert driver.status()["devices"][1]["values"] == {"temperature": 25, "humidity": 50.55}
            await driver.command({"action": "cancel"})
            assert len(sessions) == 2
            await driver.command({"action": "remove", "id": key})
            assert sessions == {other.unique_name}
            assert "RemoveDevice" not in events
            await fake.release_name(BLUEZ)
            await asyncio.wait_for(lost.wait(), 2)
            print("PASS private D-Bus: owner, hci3, 2 clients, GATT, BTHome, cleanup, owner loss")
        finally:
            await driver.close()
            other.disconnect()
            fake.disconnect()


def run():
    with tempfile.TemporaryDirectory() as path:
        scratch = Path(path)
        conf = scratch / "bus.conf"
        address = "unix:path=" + str(scratch / "bus")
        conf.write_text(f"""<busconfig>
  <type>session</type><listen>{address}</listen><auth>EXTERNAL</auth>
  <policy context="default"><allow send_destination="*"/><allow receive_sender="*"/>
    <allow own="*"/></policy>
</busconfig>""")
        bus = subprocess.Popen(["dbus-daemon", "--nofork", "--config-file=" + str(conf), "--print-address=1"],
                               stdout=subprocess.PIPE, text=True)
        try:
            assert bus.stdout.readline().startswith(address)
            asyncio.run(exercise(address, scratch))
        finally:
            bus.terminate()
            bus.wait(timeout=4)


if __name__ == "__main__":
    run()
