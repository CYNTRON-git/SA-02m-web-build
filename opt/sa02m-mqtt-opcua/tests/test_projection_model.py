"""One owner/epoch, typed metadata, and current MQTT 5 physical receipt."""
import unittest

from . import stubs
stubs.load_gateway()
from opcua_projection import Model

KEY = "device", "switch"
TOPIC = "/devices/device/controls/switch"
OWNER = "/devices/local-bridge/meta/session"
EPOCH = "a" * 32


class ModelTest(unittest.TestCase):
    def setUp(self):
        self.now = 1
        self.m = Model("local-bridge", clock=lambda: self.now)
        self.m.reset(True)
        self.m.approved = True
        self.feed(OWNER, EPOCH, retained=True)
        self.feed(TOPIC + "/meta", '{"type":"switch", "readonly":false}')

    def feed(self, topic, raw, tag=None, retained=False):
        self.m.ingest(topic, raw, lambda *_: True, tag=tag, retained=retained)

    def value(self, seq=1, tag=None, retained=False):
        obs = tag or f"{EPOCH}.{seq:x}"
        self.feed(TOPIC, "1", obs, retained)
        return obs

    def receipt(self, tag, value="1", topic=TOPIC, retained=False):
        self.feed(topic + "/meta/error", "", self.m.contract[2](tag, value), retained)

    def good(self):
        return self.m.current(KEY)[2]

    def test_raw_retained_and_missing_or_unapproved_subscription_are_not_live(self):
        seen = self.value(retained=True)
        self.receipt(seen)
        self.assertFalse(self.good())
        self.feed(TOPIC, "1")
        self.receipt(seen)
        self.assertFalse(self.good())
        self.m.approved = False
        self.receipt(self.value(2))
        self.assertFalse(self.good())

    def test_wrong_payload_wrong_control_old_sequence_owner_and_epoch(self):
        seen = self.value()
        self.receipt(seen, "0")
        self.assertFalse(self.good())
        seen = self.value(2)
        self.receipt(seen, topic=TOPIC + "neighbor")
        self.assertFalse(self.good())
        self.receipt(seen)
        self.assertTrue(self.good())
        self.receipt(self.value(1))
        self.assertFalse(self.good())
        self.receipt(self.value(tag="b" * 32 + ".a"))
        self.assertFalse(self.good())
        self.receipt(self.value(3), retained=True)
        self.assertFalse(self.good())
        self.feed(OWNER, "c" * 32)
        self.receipt(self.value(4))
        self.assertFalse(self.good())

    def test_errors_expiry_disconnect_and_catalog_conflict_revoke_right(self):
        self.receipt(self.value())
        self.assertTrue(self.m.current(KEY)[4])
        self.feed("/devices/device/meta/error", "r")
        self.feed("/devices/device/meta/error", "")
        self.assertFalse(self.good())
        self.receipt(self.value(2))
        self.assertTrue(self.good())
        self.now += 96_000_000_000
        self.assertFalse(self.good())
        self.receipt(self.value(3))
        self.assertTrue(self.good())
        self.feed(TOPIC + "/meta/readonly", "1")
        self.assertFalse(self.good())
        self.m.reset(False)
        self.assertFalse(self.good())
