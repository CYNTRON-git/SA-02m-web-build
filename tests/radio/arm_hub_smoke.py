"""Simulated USB backends with the shipped Hub, UNIX socket and an isolated broker."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "opt/sa02m-radio"), str(ROOT / "tests/radio")]
from hub import Hub
from service import serve
from test_multi import Driver, profile
from arm_smoke import wait
import paho.mqtt.client as mqtt


async def exercise(folder):
    assert os.geteuid() != 0
    config = folder / "test.conf"
    config.write_text("listener 18933 127.0.0.1\nallow_anonymous true\npersistence false\n")
    with subprocess.Popen(["/usr/sbin/mosquitto", "-c", str(config)], stderr=subprocess.DEVNULL) as broker:
        try:
            await asyncio.sleep(.8)
            assert broker.poll() is None
            usb = [profile("zwave", "a", "A"), profile("thread", "c", "B"),
                   profile("ble", "d", "C"), profile("zigbee", "b", "B")]
            hub = Hub(folder, folder, lambda: usb[:], drivers=lambda _: Driver)
            runner = asyncio.create_task(serve(hub, 18933))
            sock = folder / "radio.sock"
            await wait(sock.exists)
            async def query(body):
                r, w = await asyncio.open_unix_connection(sock)
                w.write((body if isinstance(body, bytes) else json.dumps(body).encode()) + b"\n")
                await w.drain()
                resp = json.loads(await asyncio.wait_for(r.readline(), timeout=5))
                w.close()
                await w.wait_closed()
                return resp

            observer = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, protocol=mqtt.MQTTv5)
            received = []
            observer.on_message = lambda c,u,m: received.append((m.topic,m.payload))
            observer.connect("127.0.0.1",18933)
            observer.subscribe("/devices/#")
            observer.loop_start()
            try:
                assert (await query(b"PRESENCE")) == {"ok":True,"present":True,"multi":True}
                assert (await query(b"GET"))["adapters"][0]["issue"] == "verify_station"
                for target in usb[:3]:
                    name = target["protocol"]
                    req = dict(protocol=name,adapter=target["id"],action="start",
                               confirmed=True,generation=target["generation"])
                    assert (await query(req))["ok"]
                    await wait(lambda: hub.slots[name].online)
                assert (await query(b"GET"))["adapters"][0]["issue"] == "busy"
                assert len(json.loads(hub.home.read_text())["devices"]) == 1
                sensor = "ble_0000000000000001_1"
                assert (await query(dict(action="save", protocol="ble", adapter="d"*16, id=sensor)))["ok"]
                await wait(lambda: (f"/devices/{sensor}/controls/humidity", b"1") in received)
                driver = hub.slots["zwave"].owner
                topic = "/sa02m-radio/zw_0000000000000001_1/controls/power/on"
                observer.publish(topic, 0, retain=True)
                observer.publish(topic, 1)
                await wait(lambda: driver.commands)
                assert [cmd["value"] for cmd in driver.commands] == [1]
                usb.pop(0)
                await wait(lambda: not hub.slots["thread"].online and not hub.slots["zwave"].online)
                assert hub.slots["ble"].online
                await wait(lambda: ("/devices/zw_0000000000000001_1/meta/error",b"r") in received)
                print("PASS hub: simulated dual port ownership, isolated MQTT, save, retained rejection and unplug")
            finally:
                observer.disconnect()
                observer.loop_stop()
                runner.cancel()
                await runner
        finally:
            broker.terminate()
            broker.wait(timeout=5)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(exercise(Path(tmp)))
