"""Home Connect retained cleanup on an isolated loopback broker (no BSH calls)."""
from __future__ import annotations

import importlib.metadata as md
import json
from pathlib import Path
import queue
import socket
import subprocess
import sys
import tempfile
import time

import paho.mqtt.client as mqtt

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sa02m_homeconnect.main import Appliance, Daemon
from sa02m_homeconnect.mqtt_link import MqttLink
from sa02m_homeconnect.status import StatusWriter


def wait_for(predicate, seconds=8):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise TimeoutError("loopback fixture did not reach the expected phase")


def run(mosquitto, root, *, partial):
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    conf = root / "broker.conf"
    conf.write_text(f"listener {port} 127.0.0.1\nallow_anonymous true\npersistence false\n")
    broker = subprocess.Popen([mosquitto, "-c", str(conf)], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)
    try:
        observer = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="hc-local-observer")
    except AttributeError:  # distro Paho 1.x
        observer = mqtt.Client(client_id="hc-local-observer")
    created = []
    actual = "fixture"
    dev = "hc-fixture"
    history = queue.Queue()
    topic = f"/devices/{dev}/meta/name"

    def make():
        run_dir = root / "status"
        run_dir.mkdir(exist_ok=True)
        app = Daemon(appliances_path=str(root / "appliances.json"),
                     status=StatusWriter(str(run_dir)),
                     mqtt_factory=lambda: MqttLink(host="127.0.0.1", port=port))
        app.mqtt = app._make_mqtt()
        created.append(app.mqtt)
        return app

    try:
        def connect():
            try:
                observer.connect("127.0.0.1", port, 10)
                return True
            except ConnectionRefusedError:
                return False

        wait_for(connect)
        subscribed = []
        observer.on_subscribe = lambda *_a: subscribed.append(True)
        observer.on_message = lambda _c, _u, msg: history.put(msg.payload.decode())
        observer.loop_start()
        observer.subscribe(topic, qos=1)
        wait_for(lambda: subscribed)

        old = make()
        old.mqtt.start()
        wait_for(lambda: old.mqtt.connected)
        old.apps[actual] = Appliance(actual, dev)
        old.publisher.announce(dev, "Old", "Oven")
        assert history.get(timeout=5) == "Old"

        # The producer is gone while Mosquitto still holds its old snapshot.
        old.mqtt.stop()
        old._drop_all_appliances()
        assert json.loads(Path(old.appliances_path).read_text())["pending_cleanup"] == [dev]
        assert history.empty()

        new = make()
        new._load_known()
        assert dev in new._pending_cleanup
        new.apps[actual] = Appliance(actual, dev)
        new.publisher.announce(dev, "New", "Oven")
        assert new.publisher.republish_all() == 0
        new.mqtt.start()
        if partial:
            batch = new.mqtt.publish_deletions
            failed = False

            def mixed(topics):
                nonlocal failed
                if not failed:
                    failed = True
                    # One real QoS1 publish goes out. The rest of the batch
                    # does not obtain a transport receipt. It must be
                    # retried in a clean epoch without releasing the owner.
                    info = batch((topic,))
                    assert info is not None
                    wait_for(info)
                    assert history.get(timeout=5) == ""
                    return None
                return batch(topics)

            new.mqtt.publish_deletions = mixed

        def drain():
            new._cleanup_tick()
            return not new._pending_cleanup

        wait_for(drain)
        assert [history.get(timeout=5), history.get(timeout=5)] == ["", "New"]
        assert json.loads(Path(new.appliances_path).read_text())["pending_cleanup"] == []
        time.sleep(0.3)
        assert history.empty()
        return {"paho": md.version("paho-mqtt"), "offline_record_survived_reload": True,
                "partial_receipt_retried": partial, "confirmed_deletion_preceded_new_owner": True,
                "duplicate_after_release": False}
    finally:
        for link in reversed(created):
            link.stop()
        observer.disconnect()
        observer.loop_stop()
        broker.terminate()
        broker.wait(timeout=8)


if __name__ == "__main__":
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_absolute():
        raise SystemExit("usage: cleanup_local_fixture.py /absolute/path/to/mosquitto")
    for partial in (False, True):
        with tempfile.TemporaryDirectory(prefix="homeconnect-local-") as path:
            print(json.dumps(run(sys.argv[1], Path(path), partial=partial), sort_keys=True))
