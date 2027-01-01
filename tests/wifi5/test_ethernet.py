"""Two-port admission and recovery, using only disposable state and fake links."""
import copy
import fcntl
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "opt/sa02m-wifi5"))
import etherlink
import linux
import model
from model import Refusal
from service import Controller

PORT0 = dict(iface="eth0", cidr="192.168.21.0/24")
PORT1 = dict(iface="eth1", cidr="192.168.24.0/24")
BRIDGE = dict(iface="br-sa", cidr="192.168.21.0/24")
RADIO = dict(id="a" * 16, iface="wlan0", index=7, generation="51", issue="")
WAN = dict(mode="local", adapter=RADIO["id"], enabled=True, ssid="Lab",
           bssid="", passphrase="test-only", security="wpa2",
           probe_ip="1.1.1.1", probe_port=443)


class FakeEthernet:
    def __init__(self):
        self.current = "separate"
        self.available = True
        self.ops = []
        self.rollback_failures = 0
        self.snapshot = {
            "ports": {
                "eth0": dict(mac="02:11:22:33:44:00", address="192.168.21.1/24", mtu=1500),
                "eth1": dict(mac="02:11:22:33:44:01", address="192.168.24.1/24", mtu=1500)
            }, "gateway": None
        }

    def plan(self):
        self.ops.append("plan")
        if not self.available:
            raise Refusal("link")
        if self.current != "separate":
            raise Refusal("conflict")
        return copy.deepcopy(self.snapshot)

    def merge(self, plan):
        self.ops.append("merge")
        self.current = "bridge"

    def restore(self, plan):
        self.ops.append("restore")
        if self.rollback_failures:
            self.rollback_failures -= 1
            raise Refusal("rollback")
        self.current = "separate"

    def verify(self, plan):
        self.ops.append("verify")
        if self.current != "bridge":
            raise Refusal("link")


class Lifecycle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.intent = self.base / "intent.json"
        self.supported = True
        self.reserved = False
        self.eth = FakeEthernet()
        self.now = 1
        self.b = self.start()

    def start(self):
        instance = etherlink.Bridge(self.eth, lambda: self.now, self.base / "run",
                                     self.intent, lambda: self.supported, lambda: self.reserved)
        self.addCleanup(self.release, instance)
        return instance

    @staticmethod
    def release(instance):
        if instance.lock:
            instance.lock.close()
            instance.lock = None

    def request_bridge(self):
        self.assertEqual(self.b.submit({"bridge": "apply"}), {"ok": True})
        self.assertEqual(self.b.state, "applying")
        self.assertTrue(self.b.journal.exists())
        self.assertFalse(self.intent.exists())
        self.assertNotIn("merge", self.eth.ops)

    def apply(self):
        self.request_bridge()
        self.now += 1
        self.b.tick()
        self.assertEqual("bridge", self.b.state)
        self.assertEqual(json.loads(self.intent.read_text()), self.b.plan)

    def test_crash_before_first_tick_reverts(self):
        self.request_bridge()
        self.release(self.b)
        self.assertEqual(self.start().state, "separate")
        self.assertEqual(self.eth.current, "separate")
        self.assertNotIn("merge", self.eth.ops)

    def test_bridge_survives_process_restart(self):
        self.apply()
        self.release(self.b)
        self.assertEqual(self.start().state, "bridge")
        self.assertEqual(1, self.eth.ops.count("merge"))

    def test_contended_lock_cannot_remove_owner_files(self):
        self.apply()
        other = self.start()
        with self.assertRaises(Refusal):
            other.submit({"bridge": "separate"})
        self.assertTrue(self.intent.exists() and self.b.journal.exists() and self.b.lockfile.exists())

    def test_marker_write_failure_releases_lock_for_retry(self):
        with patch.object(Path, "touch", side_effect=OSError("full")), self.assertRaises(OSError):
            self.b.submit({"bridge": "apply"})
        self.assertIsNone(self.b.lock)
        self.assertEqual(self.eth.ops, [])
        self.assertFalse(self.b.journal.exists())
        self.apply()

    def test_save_follows_successful_link_check(self):
        self.request_bridge()
        original = self.eth.verify
        def observe(plan):
            self.assertEqual(self.eth.current, "bridge")
            self.assertFalse(self.intent.exists())
            original(plan)
        with patch.object(self.eth, "verify", side_effect=observe):
            self.now += 1
            self.b.tick()
        self.assertEqual(self.eth.ops, ["plan", "merge", "verify"])
        self.assertEqual(self.b.state, "bridge")
        self.assertEqual(json.loads(self.intent.read_text()), self.b.plan)
        self.now += 86400
        self.b.tick()
        self.assertEqual(self.b.state, "bridge")
        self.assertEqual(set(self.b.status()), {"ok", "state", "error", "ip",
                                               "supported", "ports", "allowed"})

    def test_changed_variant_preserves_recovery(self):
        self.apply()
        self.release(self.b)
        self.supported = False
        other = self.start()
        self.assertTrue(self.intent.exists())
        self.assertNotEqual(other.state, "bridge")

    def test_failed_verification_reverts_without_recording_intent(self):
        self.request_bridge()
        with patch.object(self.eth, "verify", side_effect=Refusal("link")):
            self.now += 1
            self.b.tick()
        self.assertEqual(self.b.state, "separate")
        self.assertEqual(self.b.error, "rollback")
        self.assertEqual(self.eth.current, "separate")
        self.assertFalse(self.intent.exists())

    def test_interrupted_commit_reverts_after_crash(self):
        self.request_bridge()
        with patch("os.fsync", side_effect=OSError("fixture")):
            self.now += 1
            self.b.tick()
        self.release(self.b)
        restart = self.start()
        self.assertNotEqual(restart.state, "bridge")
        self.assertFalse(self.intent.exists())
        self.assertEqual(self.eth.current, "separate")

    def test_directory_sync_failure_after_rename_and_failed_first_restore(self):
        self.request_bridge()
        self.eth.rollback_failures = 1
        def fail_after_rename(fd):
            if self.intent.exists():
                self.assertEqual(json.loads(self.intent.read_text()), self.b.plan)
                raise OSError("directory sync")
        with patch("os.fsync", side_effect=fail_after_rename):
            self.now += 1
            self.b.tick()
        self.assertEqual(self.b.state, "restoring")
        self.assertFalse(self.intent.exists())
        self.assertTrue(self.b.journal.exists())
        self.release(self.b)
        self.assertEqual(self.start().state, "separate")
        self.assertEqual(self.eth.current, "separate")
        self.assertFalse(self.b.journal.exists())

    def test_crash_after_merge_before_save_restores_original(self):
        self.request_bridge()
        self.eth.merge(self.b.plan)
        self.release(self.b)
        restart = self.start()
        self.assertEqual(restart.state, "separate")
        self.assertFalse(self.intent.exists())
        self.assertEqual(self.eth.current, "separate")

    def test_owner_changed_before_mutation(self):
        self.b.submit(dict(bridge="apply"))
        self.reserved = True
        self.now += 1
        self.b.tick()
        self.assertNotIn("merge", self.eth.ops)

    def test_retries_transient_restore_failure(self):
        self.apply()
        self.eth.rollback_failures = 1
        self.b.submit({'bridge':'separate'})
        self.now += 1
        self.b.tick()
        self.assertTrue(self.b.journal.exists())
        self.now += 15
        self.b.tick()
        self.assertEqual("separate", self.eth.current)
        self.assertFalse(self.b.journal.exists())

    def test_early_boot_preserves_saved_configuration(self):
        self.apply()
        self.release(self.b)
        self.b.journal.unlink()
        self.eth.current = "separate"
        self.eth.available = False
        rebooted = self.start()
        self.assertTrue(self.intent.exists())
        self.eth.available = True
        self.now += 12
        rebooted.tick()
        self.assertEqual(rebooted.state, "bridge")

    def test_separation_rejected_during_transition(self):
        self.request_bridge()
        for op in ("apply", "separate"):
            with self.assertRaises(Refusal):
                self.b.submit({"bridge": op})
        self.now += 1
        self.b.tick()
        self.assertEqual(self.b.state, "bridge")

    def prepare_boot(self):
        self.apply()
        self.release(self.b)
        self.b.journal.unlink()
        self.eth.current = "separate"

    def test_network_edit_lock_delays_cold_start_without_losing_intent(self):
        self.prepare_boot()
        with (self.b.folder / "change.lock").open("rb") as locked:
            fcntl.flock(locked, fcntl.LOCK_EX)
            other = self.start()
            self.assertFalse(other.status()["allowed"])
            self.assertTrue(self.intent.exists())
            self.assertEqual(self.eth.current, "separate")
        self.now += 30
        other.tick()
        self.assertTrue(other.status()["allowed"])
        self.assertEqual((other.state, self.eth.current), ("bridge", "bridge"))

    def test_variant_available_late_preserves_intent(self):
        self.prepare_boot()
        self.supported = False
        rebooted = self.start()
        self.assertFalse(rebooted.status()["allowed"])
        self.assertTrue(self.intent.exists())
        self.supported = True
        self.now += 19
        rebooted.tick()
        self.assertTrue(rebooted.status()["allowed"])
        self.assertEqual(self.eth.current, "bridge")

    def test_bad_journal_holds_lock_until_repair(self):
        self.apply()
        self.release(self.b)
        self.b.journal.write_text("{")
        other = self.start()
        self.assertEqual(other.state, "error")
        self.assertFalse(other.status()["allowed"])
        self.assertEqual(self.eth.current, "bridge")
        self.assertTrue(other.lockfile.exists())
        with self.assertRaises(Refusal):
            other.submit({"bridge": "separate"})
        self.assertEqual(other.journal.read_text(), "{")
        self.assertNotIn("restore", self.eth.ops)

    def test_interrupted_separation_finishes_after_restart(self):
        self.apply()
        self.b.submit({"bridge": "separate"})
        self.assertTrue(self.b.lockfile.exists())
        self.assertFalse(self.intent.exists())
        self.release(self.b)
        other = self.start()
        self.assertEqual(other.state, "separate")
        self.assertFalse(other.lockfile.exists())
        self.assertEqual(self.eth.current, "separate")

    def test_bad_intent_reverts_using_known_snapshot(self):
        self.apply()
        self.release(self.b)
        self.intent.write_text("{")
        other = self.start()
        self.assertEqual(self.eth.current, "separate")
        self.assertEqual(other.state, "separate")
        self.assertFalse(other.lockfile.exists())

    def test_no_mutation_with_extra_fields_or_busy_radio(self):
        for payload in ({"port": "eth0"}, {"allow": True}, {"state": "bridge"}):
            with self.subTest(keys=list(payload)), self.assertRaises(Refusal):
                self.b.submit(dict(payload, bridge="apply"))
        with self.assertRaises(Refusal):
            self.b.submit({"bridge": "apply"}, wireless_busy=True)
        self.supported = False
        with self.assertRaises(Refusal):
            self.b.submit({"bridge": "apply"})
        self.assertFalse(self.eth.ops)
        self.assertFalse(self.b.lockfile.exists())

    def test_roundtrip_separation_restores_ip_and_lock(self):
        self.apply()
        self.reserved = True
        with self.assertRaises(Refusal):
            self.b.submit({"bridge": "separate"})
        self.reserved = False
        self.b.submit({"bridge": "separate"})
        self.now += 2
        self.b.tick()
        self.assertEqual(self.eth.current, "separate")
        self.assertIsNone(self.b.lock)
        for path in (self.intent, self.b.journal, self.b.lockfile):
            self.assertFalse(path.exists())


class Sharing(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.now = 0
        self.profiles = []
        self.present = [RADIO.copy()]
        self.rows = [PORT0, PORT1]
        self.enterContext(patch.object(linux, "lans", side_effect=lambda: self.rows))
        self.read_variant = etherlink.dual
        self.enterContext(patch.object(etherlink, "dual", return_value=True))
        def create_link(device):
            class Link:
                def connect(link, profile):
                    link.profile = profile
                    return link.health()
                def health(link):
                    return dict(ip="10.20.30.40", adapter=device["id"])
                def reconfigure(link, profile):
                    link.profile = profile
                def close(link):
                    raise AssertionError("a hot filter update closed the uplink")
            return Link()
        self.controller = Controller(driver=create_link, inspect=lambda: self.present,
                                     clock=lambda: self.now, fetch=lambda: dict(WAN),
                                     store=self.profiles.append, settle=lambda _: None)
        self.controller.bridge = etherlink.Bridge(
            FakeEthernet(), lambda: self.now, Path(root.name) / "runtime", Path(root.name) / "intent",
            lambda: True, lambda: (self.controller.saved or {}).get("mode") == "gateway")
        self.controller.step()
        self.initial = self.controller.link
        self.assertEqual("online", self.controller.info["state"])

    def request(self, entries):
        if not entries:
            return {"action": "sharing", "mode": "local"}
        return dict(action="sharing", mode="gateway", lans=entries, confirm_gateway=True)

    def test_hot_pairs_never_restart_the_uplink(self):
        for selection in ([PORT0], [PORT1], [PORT0, PORT1], [], [PORT1], []):
            request = self.request(selection)
            self.controller.submit(request)
            self.controller.step()
            self.assertIs(self.initial, self.controller.link)
            current = self.controller.info["active"]
            self.assertEqual(current["shared"], bool(selection))
            self.assertEqual(current["shared_lans"], [item["iface"] for item in selection])
            self.assertEqual(model.selected_lans(self.controller.saved), selection)
            self.assertEqual((self.controller.bridge.folder / "shared").exists(), bool(selection))

    def test_lan_switch_requires_fresh_confirmation_and_valid_scope(self):
        for choice in ([PORT1, PORT1], [BRIDGE, PORT1], [dict(PORT1, iface="wlan0")],
                       [dict(PORT1, cidr=PORT0["cidr"])], [BRIDGE]):
            with self.assertRaises(Refusal):
                self.controller.submit(self.request(choice))
        with self.assertRaises(Refusal):
            self.controller.submit(dict(self.request([PORT0]), confirm_gateway=False))
        self.assertEqual(self.profiles, [])

    def test_hot_change_rolls_back_after_write_failure(self):
        self.controller.submit(self.request([PORT0]))
        self.controller.step()
        old = self.controller.saved
        with patch.object(self.controller, "store", side_effect=OSError("fixture")), \
             patch.object(self.controller, "fetch", return_value=old):
            self.controller.submit(self.request([PORT1]))
            self.controller.step()
        self.assertIs(self.initial, self.controller.link)
        self.assertEqual(old, self.controller.saved)
        self.assertEqual(old, self.controller.link.profile)
        self.assertEqual(self.controller.info["active"]["shared_lans"], ["eth0"])

    def test_usb_change_invalidates_queued_request(self):
        self.controller.submit(self.request([PORT0]))
        self.present[0] = dict(RADIO, index=19, generation="57")
        self.controller.step()
        self.assertEqual(self.controller.saved["mode"], "local")
        self.assertEqual(self.controller.info["error"], "identity")
        self.assertEqual(self.profiles, [])

    def test_single_mode_excludes_eth1_and_bridge(self):
        self.assertEqual(etherlink.current_lans([PORT0, PORT1, BRIDGE], False, False), [PORT0])
        self.assertEqual(etherlink.current_lans([PORT0, PORT1, BRIDGE], True, False), [PORT0, PORT1])
        self.assertEqual(etherlink.current_lans([PORT0, PORT1, BRIDGE], True, True), [BRIDGE])

    def test_foreign_lan_does_not_receive_a_masquerade_rule(self):
        for selected in ([PORT0], [PORT1], [BRIDGE], [PORT0, PORT1]):
            rules = linux.internet_fence(RADIO, selected=selected).decode()
            self.assertEqual(rules.count("counter masquerade"), len(selected))
            for port in (PORT0, PORT1, BRIDGE):
                rule = f'iifname "{port["iface"]}" oifname "wlan0" ip saddr {port["cidr"]}'
                self.assertEqual(rule in rules, port in selected)

    def test_gateway_can_be_forgotten_after_recovery_conflict(self):
        bridge = self.controller.bridge
        bridge.own()
        self.addCleanup(Lifecycle.release, bridge)
        bridge.state = "error"
        bridge.error = "conflict"
        bridge.durable(bridge.eth.plan())
        self.controller.link = None
        self.controller.saved = dict(WAN, enabled=False, mode="gateway", lans=[BRIDGE])
        self.controller.mark_ports()
        self.assertTrue((bridge.folder / "shared").exists())
        self.assertFalse(bridge.status()["allowed"])
        with self.assertRaises(Refusal):
            self.controller.submit({"bridge": "separate"})
        self.controller.submit({"action": "forget"})
        self.controller.step()
        self.assertIsNone(self.controller.saved)
        self.assertFalse((bridge.folder / "shared").exists())
        self.assertTrue(bridge.status()["allowed"])
        self.controller.submit({"bridge": "separate"})
        self.now += 2
        self.controller.step()
        self.assertFalse(bridge.intent.exists())
        self.assertFalse(bridge.lockfile.exists())

    def test_bridge_separation_selection_and_recovery(self):
        self.controller.bridge.state = "bridge"
        self.rows = [BRIDGE]
        self.controller.submit(self.request([BRIDGE]))
        self.controller.step()
        self.assertEqual(self.controller.info["active"]["shared_lans"], ["br-sa"])
        with self.assertRaises(Refusal):
            self.controller.submit(self.request([PORT0]))
        self.controller.submit(self.request([]))
        self.controller.step()
        self.assertEqual(self.controller.saved["mode"], "local")
        self.assertFalse(self.controller.info["active"]["shared"])
        self.assertIs(self.controller.link, self.initial)

    def test_applying_bridge_blocks_filter_update(self):
        self.controller.submit(dict(bridge="apply"))
        self.addCleanup(Lifecycle.release, self.controller.bridge)
        self.assertEqual(self.controller.bridge.state, "applying")
        with self.assertRaises(Refusal):
            self.controller.submit(self.request([PORT1]))
        self.now += 1
        self.controller.step()
        self.assertEqual(self.controller.bridge.state, "bridge")
        self.controller.submit({"bridge": "separate"})
        self.now += 1
        self.controller.step()
        self.assertFalse(self.profiles)
        self.assertIs(self.controller.link, self.initial)

    def test_variant_parser_rejects_ambiguous_identity(self):
        path = self.controller.bridge.folder / "variant.conf"
        with patch.object(etherlink, "VARIANT", path), patch.object(Path, "exists", return_value=True):
            for data in (b"SA02M_HW_VARIANT=sa02m-1eth", b"SA02M_HW_VARIANT=sa02m-2eth\0",
                         b"SA02M_HW_VARIANT=sa02m-2eth\nSA02M_HW_VARIANT=sa02m-1eth",
                         b"SA02M_HW_VARIANT=sa02m-2eth\n\xff"):
                path.write_bytes(data)
                # Use the implementation instead of the two-port fixture.
                self.assertFalse(self.read_variant())
            path.write_text("# Режим\n SA02M_HW_VARIANT = 'sa02m-2eth'\r\n")
            self.assertTrue(self.read_variant())


class StaticPorts(unittest.TestCase):
    """Emulate the exact empty address list returned by iproute2 after enslaving."""

    def setUp(self):
        self.net = etherlink.Ethernet(runner=self.run_ip)
        self.net.static = lambda _: True
        self.devices = copy.deepcopy(FakeEthernet().snapshot["ports"])
        self.initial = self.net.plan()

    def run_ip(self, ip, *args, **kwargs):
        self.assertEqual(ip, linux.IP)
        if "-j" in args:
            if "link" in args:
                return json.dumps([dict(ifname=name, address=d["mac"], flags=["UP"],
                                        link_type="ether", mtu=d["mtu"])
                                   for name, d in self.devices.items()])
            if "route" in args:
                return "[]"
            address = self.devices[args[-1]]["address"]
            if not address:
                return "[]"
            local, prefix = address.split("/")
            return json.dumps([dict(addr_info=[dict(family="inet", local=local, prefixlen=int(prefix))])])
        if args[:3] == ("-4", "addr", "add"):
            self.devices[args[-1]]["address"] = args[3]
        else:
            self.assertEqual(args[:3], ("link", "set", "dev"))
            self.assertEqual(args[-1], "up")
        return ""

    def test_partial_rollback_empty_iproute2_reply(self):
        for missing in (["eth0"], ["eth1"], ["eth0", "eth1"]):
            for name in missing:
                self.devices[name]["address"] = ""
            self.net.restore(self.initial)
            self.assertEqual(self.net.plan(), self.initial)

    def test_refuse_mtu_and_subnet_conflicts(self):
        self.devices["eth1"]["mtu"] = 1400
        with self.assertRaises(Refusal):
            self.net.plan()
        self.devices["eth1"]["mtu"] = 1500
        self.devices["eth1"]["address"] = "192.168.21.2/24"
        with self.assertRaises(Refusal):
            self.net.plan()
