"""Unit tests for two-stage rate-limited StateSender."""

from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from sa02m_alice.client.state_sender import StateSender  # noqa: E402
from sa02m_alice.common import constants as C  # noqa: E402


class TestStateSender(unittest.TestCase):
    def test_rate_limit_drops_burst(self):
        emitted = []
        clock = {"t": 1000.0}

        def now():
            return clock["t"]

        rates = {
            "capabilities": {"on_off": {"time_rate_s": 1.0}},
            "properties": {},
            "batch": {"flush_normal_s": 1.0, "flush_fast_s": 0.1},
        }
        sender = StateSender(lambda p: emitted.append(p), rates=rates, clock=now)
        # Do not start background thread — drive flush manually
        sender._stopped = False
        block = {
            "id": "d1",
            "capabilities": [
                {
                    "type": "devices.capabilities.on_off",
                    "state": {"instance": "on", "value": True},
                }
            ],
            "properties": [],
        }
        sender.offer([block])
        sender.offer([block])  # within rate window — dropped
        sender.flush_now()
        self.assertEqual(len(emitted), 1)
        clock["t"] = 1002.0
        sender.offer([block])
        sender.flush_now()
        self.assertEqual(len(emitted), 2)

    def test_unreachable_stub_is_emitted(self):
        emitted = []
        sender = StateSender(lambda p: emitted.append(p))
        sender._stopped = False
        sender.offer_snapshot(
            [
                {
                    "id": "uaria",
                    "capabilities": [],
                    "properties": [],
                    "error_code": C.ERR_DEVICE_UNREACHABLE,
                }
            ]
        )
        sender.flush_now()
        self.assertEqual(len(emitted), 1)
        dev = emitted[0]["payload"]["devices"][0]
        self.assertEqual(dev["id"], "uaria")
        self.assertEqual(dev["error_code"], C.ERR_DEVICE_UNREACHABLE)
        self.assertEqual(dev["capabilities"], [])
        self.assertEqual(dev["properties"], [])


def _float_prop(instance, value, unit="unit.percent"):
    return {
        "type": "devices.properties.float",
        "state": {"instance": instance, "value": value},
        "parameters": {"instance": instance, "unit": unit},
    }


class TestMultiPropertyDevice(unittest.TestCase):
    """A device carrying several float readings (one Alice card, N values).

    Both tests here lock defects that made a multi-reading card useless: the
    rate key and the merge key were both blind to the instance, so all float
    properties of one device shared a single 300 s slot and a single batch row.
    """

    def setUp(self):
        self.emitted = []
        self.clock = {"t": 1000.0}
        rates = {
            "capabilities": {"on_off": {"time_rate_s": 0.75}},
            "properties": {"float": {"time_rate_s": 300.0}},
            "batch": {"flush_normal_s": 1.0, "flush_fast_s": 0.1},
        }
        self.sender = StateSender(
            lambda p: self.emitted.append(p), rates=rates, clock=lambda: self.clock["t"]
        )
        self.sender._stopped = False

    def _props_of(self, payload):
        devices = payload["payload"]["devices"]
        self.assertEqual(len(devices), 1)
        return devices[0]["properties"]

    def _instances(self, payload):
        return sorted(p["state"]["instance"] for p in self._props_of(payload))

    def test_two_instances_same_device_both_emitted(self):
        self.sender.offer(
            [
                {
                    "id": "d1",
                    "capabilities": [],
                    "properties": [
                        _float_prop("temperature", 21.5, "unit.temperature.celsius"),
                        _float_prop("humidity", 45.0),
                    ],
                }
            ]
        )
        self.sender.flush_now()
        self.assertEqual(len(self.emitted), 1)
        self.assertEqual(self._instances(self.emitted[0]), ["humidity", "temperature"])

    def test_instance_has_its_own_rate_budget(self):
        self.sender.offer(
            [{"id": "d1", "capabilities": [], "properties": [_float_prop("temperature", 21.5)]}]
        )
        self.sender.flush_now()
        self.clock["t"] = 1010.0  # well inside the 300 s float window
        self.sender.offer(
            [{"id": "d1", "capabilities": [], "properties": [_float_prop("humidity", 45.0)]}]
        )
        self.sender.flush_now()
        self.assertEqual(len(self.emitted), 2)
        self.assertEqual(self._instances(self.emitted[1]), ["humidity"])

    def test_same_instance_still_rate_limited(self):
        """The per-instance key must not disable rate limiting itself."""
        self.sender.offer(
            [{"id": "d1", "capabilities": [], "properties": [_float_prop("temperature", 21.5)]}]
        )
        self.sender.flush_now()
        self.clock["t"] = 1010.0
        self.sender.offer(
            [{"id": "d1", "capabilities": [], "properties": [_float_prop("temperature", 22.0)]}]
        )
        self.sender.flush_now()
        self.assertEqual(len(self.emitted), 1)
        self.clock["t"] = 1400.0  # past the 300 s window
        self.sender.offer(
            [{"id": "d1", "capabilities": [], "properties": [_float_prop("temperature", 22.5)]}]
        )
        self.sender.flush_now()
        self.assertEqual(len(self.emitted), 2)

    def test_last_value_wins_within_one_instance(self):
        """Merging still coalesces repeats of the SAME instance in one batch."""
        self.sender.offer(
            [
                {
                    "id": "d1",
                    "capabilities": [],
                    "properties": [_float_prop("temperature", 21.5)],
                },
                {
                    "id": "d1",
                    "capabilities": [],
                    "properties": [_float_prop("temperature", 22.5)],
                },
            ]
        )
        self.sender.flush_now()
        props = self._props_of(self.emitted[0])
        self.assertEqual(len(props), 1)
        # The second offer is inside the rate window, so the first value stands.
        self.assertEqual(props[0]["state"]["value"], 21.5)


class TestReconnectSnapshot(unittest.TestCase):
    """Cached snapshots and live float measurements have separate provenance."""

    def setUp(self):
        self.emitted = []
        self.clock = {"t": 1000.0}
        rates = {
            "capabilities": {"on_off": {"time_rate_s": 0.75}},
            "properties": {"float": {"time_rate_s": 300.0}},
            "batch": {"flush_normal_s": 1.0, "flush_fast_s": 0.1},
        }
        self.sender = StateSender(
            lambda p: self.emitted.append(p), rates=rates, clock=lambda: self.clock["t"]
        )
        self.sender._stopped = False

    def _float_dev(self, value):
        return {
            "id": "d1",
            "capabilities": [],
            "properties": [_float_prop("temperature", value)],
        }

    def test_snapshot_emits_inside_float_window(self):
        self.sender.offer([self._float_dev(21.5)])
        self.sender.flush_now()
        self.assertEqual(len(self.emitted), 1)
        self.clock["t"] = 1010.0
        self.sender.offer_snapshot([self._float_dev(21.5)])
        self.sender.flush_now()
        self.assertEqual(len(self.emitted), 2)

    def test_ordinary_offer_still_rate_limited_after_snapshot_window(self):
        self.sender.offer([self._float_dev(21.5)])
        self.sender.flush_now()
        self.clock["t"] = 1010.0
        self.sender.offer([self._float_dev(22.0)])
        self.sender.flush_now()
        self.assertEqual(len(self.emitted), 1)

    def test_snapshots_never_postpone_fresh_float_deadlines_in_either_profile(self):
        for cadence in (C.STATE_SNAPSHOT_S, C.STATE_SNAPSHOT_YANDEX_S):
            with self.subTest(cadence=cadence):
                self.setUp()
                live = []
                for offset in range(617):
                    self.clock["t"] = 1000.0 + offset
                    if offset % cadence == 0:
                        self.sender.offer_snapshot([self._float_dev(-1)])
                    if offset % 8 == 0:
                        self.sender.offer([self._float_dev(offset)])
                    self.sender.flush_now()
                    for frame in self.emitted:
                        value = frame["payload"]["devices"][0]["properties"][0]["state"]["value"]
                        if frame["origin"] == C.ORIGIN_LIVE:
                            live.append((offset, value))
                        else:
                            self.assertEqual(value, -1)
                    self.emitted.clear()
                self.assertEqual(live, [(0, 0), (304, 304), (608, 608)])

    def test_pending_reading_precedes_down_and_first_new_measurement_recovers_only_its_device(self):
        other = dict(self._float_dev(22), id="d2")
        self.sender.offer([self._float_dev(21), other])
        self.sender.offer_snapshot([{"id": "d1", "error_code": C.ERR_DEVICE_UNREACHABLE}])
        self.sender.flush_now()
        self.assertEqual([p["origin"] for p in self.emitted], [C.ORIGIN_LIVE, C.ORIGIN_SNAPSHOT, C.ORIGIN_LIVE])
        self.assertEqual([[d["id"] for d in p["payload"]["devices"]] for p in self.emitted], [["d1"], ["d1"], ["d2"]])
        self.assertEqual(self.emitted[1]["payload"]["devices"][0]["error_code"], C.ERR_DEVICE_UNREACHABLE)
        self.emitted.clear()
        self.clock["t"] += 1
        self.sender.offer_snapshot([self._float_dev(21)])
        self.sender.flush_now()
        self.assertEqual([p["origin"] for p in self.emitted], [C.ORIGIN_SNAPSHOT])
        self.sender.offer([other, self._float_dev(21)])
        self.sender.flush_now()
        self.assertEqual(self.emitted[-1]["origin"], C.ORIGIN_LIVE)
        self.assertEqual([d["id"] for d in self.emitted[-1]["payload"]["devices"]], ["d1"])

    def test_new_session_needs_a_new_live_measurement_after_its_connect_snapshot(self):
        self.sender.offer([self._float_dev(21)])
        self.sender.flush_now()
        self.sender.stop()
        self.sender._stopped = False
        self.clock["t"] += 2
        self.emitted.clear()
        self.sender.offer_snapshot([self._float_dev(21)])
        self.sender.flush_now()
        self.assertEqual([p["origin"] for p in self.emitted], [C.ORIGIN_SNAPSHOT])
        self.sender.offer([self._float_dev(21)])
        self.sender.flush_now()
        self.assertEqual([p["origin"] for p in self.emitted], [C.ORIGIN_SNAPSHOT, C.ORIGIN_LIVE])

    def test_snapshot_while_stopped_does_not_emit(self):
        self.sender._stopped = True
        self.sender.offer_snapshot([self._float_dev(21.5)])
        self.sender.flush_now()
        self.assertEqual(self.emitted, [])

    def test_empty_query_devices_shaped_list_does_not_emit(self):
        self.sender.offer_snapshot([])
        self.sender.flush_now()
        self.assertEqual(self.emitted, [])
        self.sender.offer_snapshot(
            [{"id": "d1", "capabilities": [], "properties": []}]
        )
        self.sender.flush_now()
        self.assertEqual(self.emitted, [])


class TestHistorySnapshotCadence(unittest.TestCase):
    """Periodic cache snapshot for Yandex Station graphs (STATE_SNAPSHOT_S)."""

    def setUp(self):
        self.emitted = []
        self.clock = {"t": 1000.0}
        rates = {
            "capabilities": {"on_off": {"time_rate_s": 0.75}},
            "properties": {"float": {"time_rate_s": 300.0}},
            "batch": {"flush_normal_s": 1.0, "flush_fast_s": 0.1},
        }
        self.sender = StateSender(
            lambda p: self.emitted.append(p), rates=rates, clock=lambda: self.clock["t"]
        )
        self.sender._stopped = False

    def test_cadence_constant_is_30s(self):
        self.assertEqual(C.STATE_SNAPSHOT_S, 30.0)

    def test_yandex_cadence_constant_is_60s(self):
        self.assertEqual(C.STATE_SNAPSHOT_YANDEX_S, 60.0)

    def test_snapshots_a_cadence_apart_each_emit(self):
        dev = {
            "id": "d1",
            "capabilities": [],
            "properties": [_float_prop("temperature", 21.5)],
        }
        self.sender.offer_snapshot([dev])
        self.sender.flush_now()
        self.clock["t"] = 1000.0 + C.STATE_SNAPSHOT_S
        self.sender.offer_snapshot([dev])
        self.sender.flush_now()
        self.assertEqual(len(self.emitted), 2)

    def test_emit_cache_snapshot_none_sender_is_noop(self):
        from sa02m_alice.client.main import _emit_cache_snapshot

        class _Reg:
            def query_devices(self):
                raise AssertionError("must not query when sender is unset")

        _emit_cache_snapshot(None, _Reg())

    def test_emit_cache_snapshot_offers_then_flushes(self):
        from sa02m_alice.client.main import _emit_cache_snapshot

        class _Sender:
            def __init__(self):
                self.order = []

            def offer_snapshot(self, devices):
                self.order.append(("offer", devices))

            def flush_now(self):
                self.order.append(("flush", None))

        class _Reg:
            def query_devices(self):
                return [{"id": "d1"}]

            def unreachable_stubs(self, entries=None):
                return []

        sender = _Sender()
        _emit_cache_snapshot(sender, _Reg())
        self.assertEqual(
            sender.order, [("offer", [{"id": "d1"}]), ("flush", None)]
        )

    def test_emit_cache_snapshot_carries_the_stub_of_every_device_down(self):
        """Every snapshot (connect, reload, the 30/60 s cadence) carries a
        DEVICE_UNREACHABLE stub for each device down at that tick — not
        only the first one after the down-edge — so a hub that learned
        nothing across our reconnect (or dropped it) is told again; the
        stubs stop with the first answered poll (1.0.7.12)."""
        from sa02m_alice.client.device_registry import DeviceRegistry
        from sa02m_alice.client.main import _emit_cache_snapshot

        on_topic = "/devices/carel-COM3-2/controls/on"
        doc = {
            "rooms": [],
            "devices": [{
                "id": "uaria", "name": "Carel uAria",
                "type": "devices.types.ventilation",
                "capabilities": [{
                    "type": "devices.capabilities.on_off", "mqtt": on_topic,
                    "parameters": {"instance": "on"},
                }],
                "properties": [],
            }],
        }
        reg = DeviceRegistry(doc)
        reg.note_mqtt(on_topic, "1")
        reg.note_mqtt("/devices/carel-COM3-2/meta/error", "r")
        emitted = []
        clock = {"t": 1000.0}
        sender = StateSender(emitted.append, clock=lambda: clock["t"])
        sender._stopped = False

        def stubs_of(frame):
            return [d["id"] for d in frame["payload"]["devices"]
                    if d.get("error_code") == C.ERR_DEVICE_UNREACHABLE]

        for tick in range(3):                      # connect + two cadences
            clock["t"] += C.STATE_SNAPSHOT_S
            _emit_cache_snapshot(sender, reg)
            self.assertEqual(len(emitted), tick + 1, emitted)
            self.assertEqual(emitted[-1]["origin"], C.ORIGIN_SNAPSHOT)
            self.assertEqual(stubs_of(emitted[-1]), ["uaria"], "tick %d" % tick)
        reg.note_mqtt("/devices/carel-COM3-2/meta/error", "")
        clock["t"] += C.STATE_SNAPSHOT_S
        _emit_cache_snapshot(sender, reg)
        self.assertEqual(len(emitted), 4)
        self.assertEqual(stubs_of(emitted[-1]), [])
        self.assertEqual([d["id"] for d in emitted[-1]["payload"]["devices"]], ["uaria"])


if __name__ == "__main__":
    unittest.main()
