"""An unfinished DTV mapping still receives the first published distance."""
from contextlib import contextmanager
from functools import partial
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sa02m_alice.client import auto_provision, main
from sa02m_alice.common import config_store as store
from sa02m_alice.config import inventory, scene_devices, topics


@contextmanager
def offline_catalogue():
    # The shared harness also builds a reference catalogue at import time.
    with patch.object(topics, "_controller_device_id", return_value="fixture"), \
            patch.object(scene_devices, "board_key", return_value="fixture"), \
            patch.object(scene_devices, "rules_store_path", return_value=""), \
            patch.object(scene_devices, "load_rules_doc", return_value={}), \
            patch.object(inventory, "bridge_config_fingerprint", return_value=()):
        yield


with offline_catalogue():
    if __package__:
        from .test_mqtt_reconnect_run import _RunHarness
    else:
        from test_mqtt_reconnect_run import _RunHarness

BASE = "/devices/dtv-COM4-3/"
META = BASE + "meta/name"
PRESENCE = BASE + "controls/presence"
DISTANCE = BASE + "controls/detect_distance"


def reconnect(client):
    client.drop()
    client.subscribed.clear()
    client.unsubscribed.clear()
    client.accept(session_present=0)


def publish(client, topic, value, *, retain=True):
    # FakePaho.deliver bypasses routing. Use only filters from the current session.
    parts = topic.split("/")
    for name, qos in client.subscribed:
        pattern = name.split("/")
        if (client.up and name not in client.unsubscribed and qos == 1 and len(parts) == len(pattern)
                and all(p == "+" or p == part for p, part in zip(pattern, parts))):
            client.deliver(topic, value, retain=retain)
            return True
    return False


class TestDistanceReconnect(_RunHarness):
    def run_discovery(self, script, *, clock=None):
        store.save_devices(store.empty_devices())
        factory = partial(auto_provision.AutoProvisioner, yaml_ids=set, settle_s=0)
        if clock is not None:
            factory = partial(auto_provision.AutoProvisioner, yaml_ids=set, clock=clock)
        with offline_catalogue(), patch.object(main, "AutoProvisioner", factory), \
                patch.object(main, "controller_sn", return_value="fixture"), \
                patch.object(main, "get_fw_version", return_value="fixture"):
            self.assertEqual(self.run_client(script), 0)

    def test_clean_session_before_the_first_presence(self):
        delivered = []

        def script(n, clock):
            if n == 1:
                client = self.paho()
                delivered.append(publish(client, META, "DTV"))
                reconnect(client)
                delivered.append(publish(client, PRESENCE, "1"))
            else:
                main._stop.set()

        self.run_discovery(script)
        self.assertEqual(delivered, [True, True])
        self.assertEqual(store.load_devices()["devices"][0]["properties"][0]["mqtt"], PRESENCE)

    def test_clean_session_after_metadata_only_window_without_yaml(self):
        now = [0.0]
        delivered, snapshots = [], []

        def script(n, clock):
            client = self.paho()
            if n == 1:
                delivered.append(publish(client, META, "DTV"))
                client.drop()
                client.subscribed.clear()
                client.unsubscribed.clear()
                now[0] = 2.0  # The normal one-second settle expires while offline.
            elif n == 2:
                snapshots.append(store.load_devices())
                client.accept(session_present=0)
            elif n == 3:
                # No repeat of retained metadata. Controls arrive on a later tick.
                delivered.append(publish(client, PRESENCE, "1"))
                now[0] += 2.0
            elif n == 4:
                snapshots.append(store.load_devices())
                reconnect(client)
                delivered.append(publish(client, DISTANCE, "125", retain=False))
                now[0] += 2.0
            else:
                reconnect(client)
                main._stop.set()

        self.run_discovery(script, clock=lambda: now[0])
        self.assertEqual(delivered, [True, True, True])
        self.assertEqual(snapshots[0]["devices"], [])
        self.assertEqual([p["mqtt"] for p in snapshots[1]["devices"][0]["properties"]], [PRESENCE])
        devices = store.load_devices()["devices"]
        self.assertEqual(len(devices), 1)
        self.assertEqual([p["mqtt"] for p in devices[0]["properties"]], [PRESENCE, DISTANCE])
        self.assertFalse(any(name in (DISTANCE, BASE + "controls/moving_distance", BASE + "controls/+")
                             for name, _ in self.paho().subscribed))

    def test_distance_before_presence_stays_idle_until_new_evidence(self):
        store.save_devices(store.empty_devices())
        probes = []
        watcher = auto_provision.AutoProvisioner(yaml_ids=lambda: probes.append(1) or set(), settle_s=0)
        watcher.note(META, "DTV")
        self.assertFalse(watcher.tick())
        self.assertFalse(watcher.tick())
        self.assertEqual(len(probes), 1)
        watcher.note(DISTANCE, "125")
        self.assertFalse(watcher.tick())
        self.assertEqual(watcher.dtv_discovery_topics(), {BASE + "controls/+"})
        self.assertEqual(store.load_devices()["devices"], [])
        watcher.note(DISTANCE, "130")
        self.assertFalse(watcher.tick())
        self.assertEqual(len(probes), 2)
        watcher.note(PRESENCE, "1")
        self.assertTrue(watcher.tick())
        self.assertFalse(watcher.dtv_discovery_topics())
        props = store.load_devices()["devices"][0]["properties"]
        self.assertEqual([p["mqtt"] for p in props], [PRESENCE, DISTANCE])

    def test_first_control_after_idle_opens_a_new_settle_window(self):
        now = [0.0]
        store.save_devices(store.empty_devices())
        watcher = auto_provision.AutoProvisioner(yaml_ids=set, clock=lambda: now[0])
        watcher.note(META, "DTV")
        now[0] = 2.0
        self.assertFalse(watcher.tick())
        temperature = BASE + "controls/temp_bme280"
        watcher.note(temperature, "21")
        self.assertFalse(watcher.tick())
        now[0] = 2.3
        watcher.note(PRESENCE, "1")
        watcher.note(DISTANCE, "30")
        now[0] = 3.1
        self.assertTrue(watcher.tick())
        props = store.load_devices()["devices"][0]["properties"]
        self.assertEqual([p["mqtt"] for p in props], [temperature, PRESENCE, DISTANCE])

    def test_yaml_row_before_lone_distance_does_not_end_discovery(self):
        store.save_devices(store.empty_devices())
        now, ids = [0.0], set()
        watcher = auto_provision.AutoProvisioner(yaml_ids=lambda: ids, clock=lambda: now[0])
        watcher.note(META, "DTV")
        now[0] = 2.0
        self.assertFalse(watcher.tick())
        ids.add("dtv-COM4-3")
        watcher.note(DISTANCE, "125")
        now[0] = 3.1
        self.assertFalse(watcher.tick())
        self.assertEqual(store.load_devices()["devices"], [])
        self.assertEqual(watcher.dtv_discovery_topics(), {BASE + "controls/+"})
        watcher.note(PRESENCE, "1")
        now[0] = 4.2
        self.assertTrue(watcher.tick())
        props = store.load_devices()["devices"][0]["properties"]
        self.assertEqual([p["mqtt"] for p in props], [PRESENCE, DISTANCE])
        self.assertFalse(watcher.dtv_discovery_topics())

    def test_first_control_during_yaml_read_restarts_expired_window(self):
        store.save_devices(store.empty_devices())
        now, loads = [0.0], []
        temperature = BASE + "controls/temp_bme280"

        def yaml_ids():
            loads.append(now[0])
            if len(loads) == 1:
                # MQTT delivers the first control after tick selected this id.
                watcher.note(temperature, "21")
            return {"dtv-COM4-3"}

        watcher = auto_provision.AutoProvisioner(yaml_ids=yaml_ids, clock=lambda: now[0])
        watcher.note(META, "DTV")
        now[0] = 2.0
        self.assertFalse(watcher.tick())
        self.assertEqual(store.load_devices()["devices"], [])
        self.assertEqual(watcher.dtv_discovery_topics(), {BASE + "controls/+"})
        now[0] = 2.3
        watcher.note(PRESENCE, "1")
        watcher.note(DISTANCE, "130")
        self.assertFalse(watcher.tick())
        now[0] = 3.1
        self.assertTrue(watcher.tick())
        self.assertEqual(loads, [2.0, 3.1])
        props = store.load_devices()["devices"][0]["properties"]
        self.assertEqual([p["mqtt"] for p in props], [temperature, PRESENCE, DISTANCE])
        self.assertFalse(watcher.dtv_discovery_topics())

    def test_repeated_metadata_rechecks_yaml_but_test_name_still_vetoes(self):
        store.save_devices(store.empty_devices())
        ids = set()
        watcher = auto_provision.AutoProvisioner(yaml_ids=lambda: ids, settle_s=0)
        watcher.note(META, "DTV")
        self.assertFalse(watcher.tick())
        ids.add("dtv-COM4-3")
        watcher.note(META, "DTV")
        self.assertTrue(watcher.tick())
        self.assertEqual(len(store.load_devices()["devices"]), 1)

        store.save_devices(store.empty_devices())
        watcher = auto_provision.AutoProvisioner(yaml_ids=set, settle_s=0)
        watcher.note(META, "DTV")
        self.assertFalse(watcher.tick())
        watcher.note(META, "DTV test")
        watcher.note(PRESENCE, "1")
        self.assertFalse(watcher.tick())
        self.assertFalse(watcher.dtv_discovery_topics())
        self.assertEqual(store.load_devices()["devices"], [])

    def test_clean_session_between_presence_and_distance(self):
        delivered, snapshots = [], []

        def script(n, clock):
            client = self.paho()
            if n == 1:
                delivered.append(publish(client, META, "DTV"))
                delivered.append(publish(client, PRESENCE, "1"))
            elif n in (2, 4):
                snapshots.append(store.load_devices())
                reconnect(client)
                delivered.append(publish(client, META, "DTV"))
            elif n == 3:
                delivered.append(publish(client, DISTANCE, "130", retain=False))
            else:
                main._stop.set()

        self.run_discovery(script)
        self.assertEqual(delivered, [True] * 5)
        before, mapped = snapshots
        self.assertEqual(store.load_devices(), mapped)
        self.assertEqual([p["mqtt"] for p in before["devices"][0]["properties"]], [PRESENCE])
        distance = mapped["devices"][0]["properties"].pop()
        self.assertEqual(mapped, before)
        self.assertEqual(distance["parameters"]["instance"], "target_distance")
        self.assertEqual(distance["mqtt"], DISTANCE)
        self.assertIs(distance["cloud_only"], True)
        self.assertEqual(distance["scale"], 0.01)
        self.assertFalse(any(name in (DISTANCE, BASE + "controls/moving_distance", BASE + "controls/+")
                             for name, _ in self.paho().subscribed))

    def test_single_distance_during_first_save_survives_until_the_next_tick(self):
        store.save_devices(store.empty_devices())
        saves = []

        def save(doc):
            store.save_devices(doc)
            saves.append(doc)
            if len(saves) == 1:
                watcher.note(DISTANCE, "130")

        watcher = auto_provision.AutoProvisioner(save=save, yaml_ids=set, settle_s=0)
        watcher.note(META, "DTV")
        watcher.note(PRESENCE, "1")
        self.assertTrue(watcher.tick())
        self.assertTrue(watcher.tick())
        self.assertFalse(watcher.tick())
        self.assertEqual(len(saves), 2)
        props = store.load_devices()["devices"][0]["properties"]
        self.assertEqual([p["mqtt"] for p in props], [PRESENCE, DISTANCE])
