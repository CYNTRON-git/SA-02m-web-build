"""Run as a dedicated unprivileged user with isolated run/data directories and MQTT."""
import asyncio
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "opt/sa02m-radio"), str(ROOT / "tests/radio")]
from service import Radio, serve
from simulator import ADAPTER, Simulator, MID
import paho.mqtt.client as mqtt


async def wait(test, deadline=10):
    limit = time.monotonic() + deadline
    while not test():
        if time.monotonic() > limit:
            raise TimeoutError
        await asyncio.sleep(0.05)


async def main(tmp):
    assert os.geteuid() != 0
    port = 18932
    conf = tmp / "mosquitto.conf"
    conf.write_text(f"listener {port} 127.0.0.1\nallow_anonymous true\npersistence false\n")
    broker = subprocess.Popen(["/usr/sbin/mosquitto", "-c", str(conf)], stderr=subprocess.DEVNULL)
    try:
        await asyncio.sleep(1)
        assert broker.poll() is None, "private broker did not start"
        devices = []
        radio = Radio(tmp, tmp, lambda: list(devices), Simulator)
        runner = asyncio.create_task(serve(radio, port))
        await wait(lambda: (tmp / "radio.sock").exists() or runner.done())
        if runner.done():
            await runner
        observer = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, protocol=mqtt.MQTTv5)
        messages = []
        observer.on_message = lambda c, u, m: messages.append((m.topic, m.payload))
        observer.connect("127.0.0.1", port)
        observer.subscribe("/devices/#")
        observer.loop_start()
        async def api(payload):
            r, w = await asyncio.open_unix_connection(tmp / "radio.sock")
            w.write((payload if isinstance(payload, bytes) else json.dumps(payload).encode()) + b"\n")
            reply = json.loads(await asyncio.wait_for(r.readline(), 5))
            w.close()
            await w.wait_closed()
            return reply
        try:
            assert not (await api(b"PRESENCE"))["present"]
            devices.append(ADAPTER)
            await wait(lambda: radio.adapters)
            assert (await api(b"PRESENCE"))["present"]
            start = time.monotonic()
            assert (await api(dict(action="start", adapter=ADAPTER["id"])))["ok"]
            samples = []
            while radio.state == "starting" and time.monotonic() - start < 50:
                t0 = time.monotonic()
                assert (await api(b"GET"))["ok"]
                samples.append(time.monotonic() - t0)
                await asyncio.sleep(0.2)
            assert radio.state == "online", radio.error
            print("start(s)", round(time.monotonic()-start, 2), "max GET(ms)", round(max(samples)*1000),
                  "RSS(KiB)", resource.getrusage(0).ru_maxrss)
            status = await api(b"GET")
            assert status["devices"][0]["values"]["temperature"] == 21.5
            cmd = f"/sa02m-radio/{MID}/controls/"
            state = f"/devices/{MID}/controls/"
            observer.publish(cmd+"power/on", "1", retain=True)
            await asyncio.sleep(1)
            assert radio.network.raw[6] == 0, "live retained write"
            radio.bridge.client.disconnect()
            await asyncio.to_thread(radio.bridge.client.loop_stop)
            radio.bridge.client.reconnect()
            radio.bridge.client.loop_start()
            await asyncio.sleep(1)
            assert radio.network.raw[6] == 0, "replayed retained write"
            observer.publish(cmd+"power/on", "1")
            observer.publish(cmd+"brightness/on", "70")
            await asyncio.sleep(1)
            await wait(lambda: (state+"power", b"1") in messages and (state+"brightness", b"70") in messages)
            assert (await api(dict(action="join", seconds=120)))["ok"]
            assert (await api(b"GET"))["join"] > 0
            devices.clear()
            await wait(lambda: radio.state == "missing")
            await wait(lambda: (f"/devices/{MID}/meta/error", b"r") in messages)
            assert not json.loads(radio.home.read_bytes())["devices"][0]["online"]
            assert (await api(b"GET"))["join"] == 0
            print("PASS isolated MQTT retained/reconnect, FIFO, readback, unplug, availability, join")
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
        asyncio.run(main(Path(tmp)))
