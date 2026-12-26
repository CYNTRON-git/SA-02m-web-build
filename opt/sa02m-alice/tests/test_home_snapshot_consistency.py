"""Deterministic MQTT interleavings at the cloud and local Home boundaries."""

import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sa02m_alice.client import auto_provision, converters, main
from sa02m_alice.client.device_registry import DeviceRegistry
from sa02m_alice.client.state_sender import StateSender
from sa02m_alice.common import config_store, constants as C
from sa02m_alice.home.dispatcher import Dispatcher
from tests.fake_paho import FakePahoClient
from tests.test_home_distance_reconnect import offline_catalogue
from tests.test_mqtt_reconnect_run import _RunHarness


A = "/devices/dtv-COM9-1/"
B = "/devices/dtv-COM9-2/"
ERROR = A + "meta/error"
MOTION = A + "controls/presence"
TEMPERATURE = B + "controls/temp_bme280"


def catalogue(distance="detect_distance"):
    return {"rooms": [], "devices": [
        dict(auto_provision.build_dtv("dtv-COM9-1", ["presence", distance]), id="a"),
        dict(auto_provision.build_dtv("dtv-COM9-2", ["temp_bme280"]), id="b"),
    ]}


def down(frames):
    return [dev["id"] for frame in frames for dev in frame["payload"]["devices"]
            if dev.get("error_code") == C.ERR_DEVICE_UNREACHABLE]


def readings(frames, origin):
    return [(dev["id"], p["state"]["instance"], p["state"]["value"])
            for frame in frames if frame["origin"] == origin
            for dev in frame["payload"]["devices"] for p in dev.get("properties", [])]


class SnapshotOrder(unittest.TestCase):
    def setUp(self):
        with offline_catalogue():
            self.reg = DeviceRegistry(catalogue(), profile=C.PROFILE_CLOUD)
        self.frames = []
        self.sender = StateSender(self.frames.append, cloud=True, clock=lambda: 500.)
        self.sender._stopped = False

    def publish(self, topic, value):
        if self.reg.note_mqtt(topic, value):
            self.sender.offer(self.reg.state_blocks_for_topic(topic))
        stubs = self.reg.take_unreachable_transitions(topic)
        if stubs:
            self.sender.offer_snapshot(stubs)
            self.sender.flush_now()

    def during_snapshot(self, callback):
        query = self.reg.query_devices

        def read():
            entries = query()
            # Advance the MQTT callback once the read is complete and before
            # the sender can see its result. No scheduler or sleeps required.
            with patch.object(self.reg, "query_devices", query):
                callback()
            return entries

        with patch.object(self.reg, "query_devices", read):
            main._emit_cache_snapshot(self.sender, self.reg)

    def test_recovery_after_read_preserves_both_live_edges_and_rearms_outage(self):
        self.reg.note_mqtt(TEMPERATURE, "21", retained=True)
        self.reg.note_mqtt(MOTION, "0", retained=True)
        self.publish(ERROR, "r")
        self.assertEqual(down(self.frames), ["a"])
        self.frames.clear()

        def recover():
            self.publish(ERROR, "")
            self.publish(MOTION, "1")
            self.publish(MOTION, "0")

        self.during_snapshot(recover)
        self.assertEqual(readings(self.frames, "live"),
                         [("a", "motion", "detected"), ("a", "motion", "not_detected")])
        self.assertIn(("b", "temperature", 21), readings(self.frames, "snapshot"))
        self.assertEqual(down(self.frames), [])
        self.publish(ERROR, "r")
        self.publish(ERROR, "r")
        self.assertEqual(down(self.frames), ["a"])

    def test_completed_live_flush_cannot_be_overwritten_by_stale_outage(self):
        self.reg.note_mqtt(ERROR, "r", retained=True)

        def recover():
            self.publish(ERROR, "")
            self.publish(MOTION, "1")
            self.sender.flush_now()

        self.during_snapshot(recover)
        self.assertEqual(readings(self.frames, "live"), [("a", "motion", "detected")])
        self.assertEqual(down(self.frames), ["b"])

    def test_outage_after_read_cannot_be_undone_by_stale_values(self):
        self.reg.note_mqtt(TEMPERATURE, "21", retained=True)
        self.publish(MOTION, "1")
        self.during_snapshot(lambda: self.publish(ERROR, "r"))
        self.assertEqual(down(self.frames), ["a"])
        self.assertEqual(readings(self.frames, "live"), [])
        self.assertEqual(readings(self.frames, "snapshot"), [("b", "temperature", 21)])

    def test_rate_limited_repeat_cannot_starve_history_on_same_card(self):
        self.reg.note_mqtt(A + "controls/detect_distance", "137", retained=True)
        self.publish(MOTION, "1")
        self.sender.flush_now()
        self.frames.clear()
        self.during_snapshot(lambda: self.publish(MOTION, "1"))
        self.assertEqual(readings(self.frames, "live"), [])
        self.assertEqual(readings(self.frames, "snapshot"),
                         [("a", "motion", "detected"), ("a", "target_distance", 1.37)])

    def test_fresh_edge_supersedes_only_its_own_snapshot_value(self):
        self.reg.note_mqtt(A + "controls/detect_distance", "137", retained=True)
        self.reg.note_mqtt(MOTION, "0", retained=True)

        def detect():
            self.publish(MOTION, "1")
            self.sender.flush_now()

        self.during_snapshot(detect)
        self.assertEqual(readings(self.frames, "live"), [("a", "motion", "detected")])
        self.assertEqual(readings(self.frames, "snapshot"), [("a", "target_distance", 1.37)])

    def test_recovery_after_stub_collection_and_failed_snapshot_emit(self):
        self.reg.note_mqtt(ERROR, "r", retained=True)
        self.reg.note_mqtt(TEMPERATURE, "18", retained=True)
        collect = self.reg.unreachable_stubs

        def collect_then_recover(entries):
            stubs = collect(entries)
            self.publish(ERROR, "")
            self.publish(MOTION, "1")
            return stubs

        attempts = []

        def emit(frame):
            attempts.append(frame["origin"])
            if frame["origin"] == "snapshot":
                raise ConnectionError("fixture")
            self.frames.append(frame)

        with patch.object(self.reg, "unreachable_stubs", collect_then_recover), \
                patch.object(self.sender, "_emit", emit), self.assertLogs("sa02m_alice.sender", "ERROR"):
            main._emit_cache_snapshot(self.sender, self.reg)
        self.assertEqual(attempts, ["snapshot", "live"])
        self.assertEqual(readings(self.frames, "live"), [("a", "motion", "detected")])
        self.publish(ERROR, "r")
        self.assertEqual(down(self.frames), ["a"])

    def test_clear_before_first_sample_rearms_a_second_outage(self):
        self.reg.note_mqtt(TEMPERATURE, "18", retained=True)
        self.publish(ERROR, "r")
        self.publish(ERROR, "")
        self.publish(MOTION, "1")
        self.sender.flush_now()
        self.publish(ERROR, "r")
        self.assertEqual(down(self.frames), ["a", "a"])
        self.assertEqual(readings(self.frames, "live"), [("a", "motion", "detected")])

    def test_live_block_prepared_before_snapshot_commit_rearms_next_outage(self):
        self.reg.note_mqtt(TEMPERATURE, "18", retained=True)
        self.reg.note_mqtt(ERROR, "r", retained=True)
        prepared = []

        def prepare_motion():
            self.publish(ERROR, "")
            self.assertTrue(self.reg.note_mqtt(MOTION, "1"))
            prepared.extend(self.reg.state_blocks_for_topic(MOTION))
            # Pause before sender.offer: the registry has already seen recovery.

        self.during_snapshot(prepare_motion)
        self.sender.offer(prepared)
        self.sender.flush_now()
        self.assertEqual(readings(self.frames, "live"), [("a", "motion", "detected")])
        self.frames.clear()
        self.publish(ERROR, "r")
        self.publish(ERROR, "r")
        self.assertEqual(self.reg.query_devices(["a"])[0]["error_code"], C.ERR_DEVICE_UNREACHABLE)
        self.assertEqual(down(self.frames), ["a"])

    def test_prepared_outage_cannot_be_rearmed_by_older_healthy_snapshot(self):
        self.reg.note_mqtt(TEMPERATURE, "18", retained=True)
        self.reg.note_mqtt(MOTION, "1", retained=True)
        prepared = []

        def prepare_outage():
            self.reg.note_mqtt(ERROR, "r")
            prepared.extend(self.reg.take_unreachable_transitions(ERROR))

        self.during_snapshot(prepare_outage)
        self.sender.offer_snapshot(prepared)
        self.sender.flush_now()
        self.publish(ERROR, "r")
        self.assertEqual(down(self.frames), ["a"])
        self.assertEqual(readings(self.frames, "snapshot"), [("b", "temperature", 18)])

    def test_error_edge_does_not_announce_an_unrelated_empty_cache(self):
        for topic in (ERROR, MOTION + "/meta/error"):
            with self.subTest(topic=topic):
                with offline_catalogue():
                    reg = DeviceRegistry(catalogue(), profile=C.PROFILE_CLOUD)
                reg.note_mqtt(topic, "r", retained=True)
                self.assertEqual([d["id"] for d in reg.take_unreachable_transitions(topic)], ["a"])
                self.assertEqual(reg.take_unreachable_transitions(topic), [])
                reg.note_mqtt(TEMPERATURE, "16", retained=True)
                self.assertEqual([d["id"] for d in reg.unreachable_stubs()], ["a"])


class CloudStartup(_RunHarness):
    PROFILE = C.PROFILE_CLOUD

    def run_offline(self, script, doc=None):
        config_store.save_devices(doc if doc is not None else catalogue(), C.DEVICES_CONF)
        with offline_catalogue(), patch.object(main, "get_fw_version", return_value="fixture"), \
                patch.object(C, "CLOUD_AGENT_CONF", str(Path(self.tmp.name) / "agent.conf")), \
                patch.object(main.threading.Thread, "start"):
            self.assertEqual(self.run_client(script), 0)
        return [d for e, d in self.sio().emits if e == C.EVT_DEVICE_STATE]

    def distance_run(self, steps, source="detect_distance", *, during_read=None, doc=None):
        self._reset_globals()
        senders = []
        query = DeviceRegistry.query_devices
        after_read = list(during_read or [])
        distance = A + "controls/" + source

        def build_sender(emit, **kwargs):
            sender = StateSender(emit, clock=lambda: 500., **kwargs)
            senders.append(sender)
            return sender

        def deliver(messages):
            for step in messages:
                if step == "flush":
                    senders[0].flush_now()
                    continue
                topic, value, *retained = step
                self.paho().deliver(distance if topic == "distance" else topic,
                                    value, retain=bool(retained and retained[0]))

        def read(reg, device_ids=None):
            rows = query(reg, device_ids)
            if device_ids is None and after_read:
                messages = after_read.copy()
                after_read.clear()
                deliver(messages)
            return rows

        def script(n, clock):
            if n == 1:
                deliver(steps)
            else:
                main._stop.set()

        with patch.object(main, "StateSender", build_sender), patch.object(DeviceRegistry, "query_devices", read):
            frames = self.run_offline(script, doc if doc is not None else catalogue(source))
        self.assertFalse(after_read)
        return frames

    def test_bad_distance_does_not_attach_to_later_motion(self):
        for source in ("detect_distance", "moving_distance"):
            for bad in ("NaN", "-1", "Infinity", "bad"):
                with self.subTest(source=source, bad=bad):
                    frames = self.distance_run([("distance", "137"), (TEMPERATURE, "23"),
                                                ("distance", bad), (MOTION, "1")], source)
                    self.assertCountEqual(readings(frames, "live"),
                                          [("a", "motion", "detected"), ("b", "temperature", 23)])
                    self.assertEqual(down(frames), [])

    def test_bad_distance_preserves_earlier_motion_and_its_evidence(self):
        for tail in ([], [(MOTION, "0")], [(MOTION, "0"), ("distance", "137")]):
            with self.subTest(tail=tail):
                frames = self.distance_run([("distance", "137"), (MOTION, "1"), ("distance", "-1")] + tail)
                live = [f for f in frames if f["origin"] == "live"]
                self.assertCountEqual(readings(live[:1], "live"),
                                      [("a", "motion", "detected"), ("a", "target_distance", 1.37)])
                expected = [("a", "motion", "not_detected")] if tail else []
                if len(tail) > 1:
                    expected.append(("a", "target_distance", 1.37))
                self.assertEqual(readings(live[1:], "live"), expected)

    def test_same_distance_after_error_does_not_wait_for_old_budget(self):
        frames = self.distance_run([("distance", "137"), "flush", ("distance", "NaN"),
                                    ("distance", "137"), (MOTION, "1")])
        self.assertEqual(readings(frames, "live"), [("a", "target_distance", 1.37),
                                                      ("a", "target_distance", 1.37),
                                                      ("a", "motion", "detected")])

    def test_bad_distance_cannot_be_restored_by_a_snapshot_already_read(self):
        frames = self.distance_run([("distance", "137", True), (TEMPERATURE, "21", True)],
                                   during_read=[("distance", "-1"), (MOTION, "1")])
        self.assertEqual(readings(frames, "snapshot"), [("b", "temperature", 21)])
        self.assertEqual(readings(frames, "live"), [("a", "motion", "detected")])

    def test_bad_distance_after_snapshot_queueing_leaves_other_measurements(self):
        flush = StateSender.flush_now
        injected = []

        def bad_before_flush(sender):
            if not injected:
                injected.append(True)
                self.paho().deliver(A + "controls/detect_distance", "NaN")
                self.paho().deliver(MOTION, "1")
            flush(sender)

        doc = catalogue()
        doc["devices"][0] = dict(auto_provision.build_dtv(
            "dtv-COM9-1", ["presence", "detect_distance", "temp_bme280"]), id="a")
        with patch.object(StateSender, "flush_now", bad_before_flush):
            frames = self.distance_run([("distance", "137", True), (A + "controls/temp_bme280", "20", True),
                                        (TEMPERATURE, "21", True)], doc=doc)
        self.assertEqual(readings(frames, "snapshot"), [("a", "temperature", 20), ("b", "temperature", 21)])
        self.assertEqual(readings(frames, "live"), [("a", "motion", "detected")])

    def test_prior_motion_can_flush_without_a_current_row(self):
        frames = self.distance_run([("distance", "137"), (MOTION, "1"), ("distance", "-1"), "flush"])
        self.assertCountEqual(readings(frames[:1], "live"),
                              [("a", "motion", "detected"), ("a", "target_distance", 1.37)])
        self.assertEqual(readings(frames[1:], "live"), [])

    def test_only_the_bound_distance_is_invalidated(self):
        doc = catalogue()
        doc["devices"][1] = dict(auto_provision.build_dtv(
            "dtv-COM9-2", ["presence", "moving_distance"]), id="b")
        frames = self.distance_run([("distance", "137"), (B + "controls/moving_distance", "245"),
                                    (B + "controls/detect_distance", "-1"), ("distance", "NaN"),
                                    (MOTION, "1"), (B + "controls/presence", "1")], doc=doc)
        self.assertCountEqual(readings(frames, "live"), [("a", "motion", "detected"),
                              ("b", "target_distance", 2.45), ("b", "motion", "detected")])

    def test_motion_inside_subscribe_survives_other_device_error(self):
        subscribe = FakePahoClient.subscribe

        def subscribe_with_motion(client, topic, *args, **kwargs):
            if topic == MOTION:
                client.deliver(MOTION, "1", retain=False)
            return subscribe(client, topic, *args, **kwargs)

        def script(n, clock):
            if n == 1:
                self.paho().deliver(B + "meta/error", "r", retain=True)
            else:
                main._stop.set()

        with patch.object(FakePahoClient, "subscribe", subscribe_with_motion):
            frames = self.run_offline(script)
        self.assertEqual(down(frames), ["b"])
        self.assertEqual(readings(frames, "live"), [("a", "motion", "detected")])

    def test_first_flag_waits_for_retained_cache_but_live_motion_survives(self):
        early = []

        def script(n, clock):
            if n == 1:
                self.paho().deliver(B + "meta/error", "r", retain=True)
                early.extend(self.snapshots())
                self.paho().deliver(MOTION, "0", retain=True)
                self.paho().deliver(MOTION, "1", retain=False)
            else:
                main._stop.set()

        frames = self.run_offline(script)
        self.assertEqual(early, [])
        self.assertEqual(down(frames), ["b"])
        self.assertEqual(readings(frames, "live"), [("a", "motion", "detected")])


class DistanceValidation(unittest.TestCase):
    def test_distance_underflow_distinguishes_a_negative_sample_from_signed_zero(self):
        for raw in ("-1e-999", "  -5.2E-500  ", "-1e-999999999999999999999999"):
            with self.subTest(raw=raw):
                self.assertIsNone(converters.mqtt_float_value(raw, "target_distance", 0.01))
        for raw in ("0", "-0", "-0.0e-999", "+0.0", "1e-999"):
            with self.subTest(raw=raw):
                self.assertEqual(converters.mqtt_float_value(raw, "target_distance", 0.01), 0)
        self.assertEqual(converters.mqtt_float_value("-1e-999", "temperature"), 0)

    def test_bad_distance_is_unknown_in_home_and_absent_from_both_reports(self):
        for source in ("moving_distance", "detect_distance"):
            with offline_catalogue():
                reg = DeviceRegistry(catalogue(source), profile=C.PROFILE_CLOUD)
            adapter = SimpleNamespace(features=dict, revision=lambda: "fixture", scenarios=lambda: None)
            api = Dispatcher("fixture", reg, None, None, adapter)
            topic = A + "controls/" + source
            api.note_mqtt(MOTION, "1")
            api.note_mqtt(TEMPERATURE, "-4")
            for raw, expected in (("137", 1.37), ("-1", None), ("-0.01", None), ("NaN", None),
                                  ("Infinity", None), ("-Infinity", None), ("1e999", None),
                                  ("bad", None), ("0", 0), ("208", 2.08)):
                with self.subTest(source=source, raw=raw):
                    api.note_mqtt(topic, raw)
                    status, response = api.request("GET", "/snapshot")
                    self.assertEqual(status, 200)
                    json.dumps(response, allow_nan=False)
                    values = {p["instance"]: p for d in response["devices"] for p in d["properties"]}
                    self.assertEqual(values["temperature"]["value"], -4)
                    self.assertEqual(values["motion"]["value"], "detected")
                    distance = values["target_distance"]
                    self.assertEqual(distance["value"], expected)
                    self.assertEqual(distance["quality"], "unknown" if expected is None else "live")
                    for devices in (reg.query_devices(), reg.state_blocks_for_topic(topic)):
                        self.assertEqual([p["state"]["value"] for d in devices for p in d["properties"]
                                          if p["state"]["instance"] == "target_distance"],
                                         [] if expected is None else [expected])

    def test_float_overflow_after_scaling_is_omitted(self):
        self.assertIsNone(converters.mqtt_to_float_property("1e308", {"instance": "tvoc"}, 1000))
        self.assertIsNone(converters.mqtt_to_float_property("NaN", {"instance": "temperature"}))
