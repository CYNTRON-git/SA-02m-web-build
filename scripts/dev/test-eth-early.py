#!/usr/bin/env python3
# comment-mutation-proof-exempt: drives the shipped shell through a disposable sysfs and command traces.
"""Run with python3 scripts/dev/test-eth-early.py on Linux (Bash 4+, GNU coreutils)."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
HELPER = "usr/local/sbin/sa02m-eth-early.sh"
MAC = "02:53:aa:bb:cc:de"
PHY_ID = "1c0b080.mdio-mii:00"
QUERY = "address: 192.0.2.10\nnetmask: 255.255.255.0\ngateway: 192.0.2.1\n"
UP, DOWN = "ip link set dev eth0 up", "ip link set dev eth0 down"
AUTO, RESTART = "ethtool -s eth0 autoneg on", "ethtool -r eth0"

# sysfs writes normally take effect in the kernel. Apply them on the next
# sleep/readlink, checking the bus ID and recording each transition.
SHIM = r"""#!/bin/sh
set -eu
record() { echo "$*" >>calls; }
carrier() { echo 1 >"$DEV/carrier"; echo 1 >"$DEV/carrier_up_count"; }
cmd=${0##*/}
case "$cmd" in
    readlink)
        if [ -s "$DRIVER/bind" ]; then
            record "bind $(cat "$DRIVER/bind")"
            : >"$DRIVER/bind"
            [ "${FAULT:-}" != bind ] || exit 1
            ln -s "$DRIVER" "$PHY/driver"
        fi
        exec real-readlink "$@" ;;
esac
record "$cmd $*"
case "$cmd $*" in
    "timeout 3 ifquery --no-mappings eth0"|"timeout 2 ethtool "*|"timeout 1 mii-tool -v eth0")
        shift; exec "$@" ;;
    "ifquery --no-mappings eth0")
        [ "${FAULT:-}" != query ] || exit 1
        cat query ;;
    "ip -o addr show dev eth0"|"ip -o addr show dev eth0 scope global")
        cat addresses ;;
    "ip link set dev eth0 address "*)
        [ "${FAULT:-}" = mac ] || echo "$6" >"$DEV/address" ;;
    "ip link set dev eth0 up")
        if [ -e cycled ] && [ "${FAULT:-}" = up ]; then exit 1; fi
        echo 0x1003 >"$DEV/flags"
        ln -s "$DEV" "$PHY/attached_dev"
        ln -s "$PHY" "$DEV/phydev"
        case "${LINK:-}" in
            immediate) carrier ;;
            resumed) if [ -e cycled ]; then carrier; fi ;;
        esac ;;
    "ip link set dev eth0 down")
        echo 0x1002 >"$DEV/flags"
        rm "$PHY/attached_dev" "$DEV/phydev"
        : >cycled ;;
    "mii-tool -v eth0")
        case "${FAULT:-}" in
            mii) exit 1 ;;
            linked) echo 'eth0: negotiated 100baseTx-FD, link ok' ;;
            stale) if [ "$(cat ticks)" = 8 ]; then carrier; fi ;;
        esac ;;
    "ethtool eth0")
        echo "Supported link modes: 10baseT/Full"
        echo "                      100baseT/Full"
        echo "Supports auto-negotiation: Yes"
        echo "Auto-negotiation: ${AUTO:-off}" ;;
    "ethtool -s eth0 autoneg on"|"ethtool -r eth0") ;;
    "sleep 1")
        if [ -s "$DRIVER/unbind" ]; then
            record "unbind $(cat "$DRIVER/unbind")"
            : >"$DRIVER/unbind"
            rm "$PHY/driver"
            if [ "${FAULT:-}" = changed-mac ]; then echo 02:00:00:00:00:02 >"$DEV/address"; fi
        fi ;;
    "sleep 0.25") if [ -f pending ]; then mv pending "$READY"; fi ;;
    "sleep 0.5")
        tick=$(($(cat ticks) + 1)); echo "$tick" >ticks
        if [ "$tick" = 8 ]; then
            case "${LINK:-}" in
                late) carrier ;;
                transient) echo 1 >"$DEV/carrier_up_count" ;;
                addressed) echo "inet 192.0.2.10/24" >addresses ;;
            esac
        fi ;;
    *) record "UNEXPECTED $cmd $*"; exit 2 ;;
esac
"""


class EarlyEthernet(unittest.TestCase):
    def script(self, text, required):
        """Redirect board roots, reject leftover paths and restrict PATH to our bin."""
        text = re.sub(r"(?m)^\s*#.*$", "", text)
        text = text.replace(" PATH=/usr/sbin:/usr/bin:/sbin:/bin", "")
        self.assertNotRegex(text, r"\bPATH\s*=")
        for path in required:
            self.assertIn(path, text)
        text = re.sub(r"/(sys|run|etc|proc|dev)/", lambda m: f"{self.root}/fake-{m[1]}/", text)
        text = text.replace("/" + HELPER, str(self.helper))
        self.assertNotRegex(text.replace(str(self.root), ""),
                            r"/(?:sys|run|etc|proc|dev|var|usr|bin|sbin|opt|boot|tmp)(?:/|\b)")
        return text

    def board(self):
        tmp = tempfile.TemporaryDirectory(prefix="eth-early-")
        self.addCleanup(tmp.cleanup)
        root = self.root = Path(tmp.name).resolve()
        self.assertRegex(str(root), r"^/[a-zA-Z0-9._/-]+$")
        self.dev = root / "fake-sys/class/net/eth0"
        bus = root / "fake-sys/bus/mdio_bus"
        self.phy = bus / "devices" / PHY_ID
        self.driver = bus / "drivers/ICPlus IP101A"
        self.ready = root / "fake-run/sa02m-eth0-mac-ready"
        self.once = root / "fake-run/sa02m-eth-early"
        self.etc = root / "fake-etc"
        self.conf = self.etc / "network/interfaces.d/eth0.conf"
        self.bin = root / "tools"
        self.helper = root / "early.sh"
        self.uptime = root / "fake-proc/uptime"
        for directory in (self.dev / "device", self.phy, self.driver, self.ready.parent,
                          self.conf.parent, self.bin, self.uptime.parent, root / "fake-dev"):
            directory.mkdir(parents=True)
        for link, target in ((self.dev / "device/of_node", "firmware/devicetree/base/soc/ethernet@1c0b000"),
                             (self.dev / "device/driver", "bus/platform/drivers/sun4i-emac"),
                             (self.phy / "of_node", "firmware/devicetree/base/soc/mdio@1c0b080/ethernet-phy@0")):
            destination = root / "fake-sys" / target
            destination.mkdir(parents=True)
            link.symlink_to(destination)
        (self.phy / "driver").symlink_to(self.driver)
        (self.phy / "phy_id").write_text("0x02430c54\n")
        for name, value in dict(ifindex="2", address=MAC, flags="0x1002", carrier="0", carrier_up_count="0").items():
            (self.dev / name).write_text(value + "\n")
        for name in ("calls", "addresses"):
            (root / name).touch()
        (root / "ticks").write_text("0\n")
        (root / "query").write_text(QUERY)
        self.uptime.write_text("12.50 3.54\n")
        for profile in ("hw_variant", "serial_profile"):
            (self.etc / f"sa02m_{profile}.conf").write_text(f"SA02M_{profile.upper()}=sa02m-1eth\n")
        self.conf.write_text("auto eth0\niface eth0 inet static\n    address 192.0.2.10\n"
                             "    netmask 255.255.255.0\n    gateway 192.0.2.1\n")
        self.ready.write_text(f"2 {MAC}\n")
        self.env = dict(PATH=str(self.bin), DEV=str(self.dev), PHY=str(self.phy),
                        DRIVER=str(self.driver), READY=str(self.ready), LC_ALL="C")
        for cmd in ("awk", "cat", "grep", "mkdir", "rm", "ln", "mktemp", "mv", "readlink", "tr", "od"):
            executable = shutil.which("g" + cmd) or shutil.which(cmd)
            (self.bin / ("real-readlink" if cmd == "readlink" else cmd)).symlink_to(executable)
        for cmd in ("ip", "ethtool", "timeout", "ifquery", "sleep", "readlink"):
            path = self.bin / cmd
            path.write_text(SHIM)
            path.chmod(0o700)
        source = (ROOT / HELPER).read_text()
        self.helper.write_text(self.script(source, ("/sys/class/net", "/sys/bus/mdio_bus", "/proc/uptime",
                                                    "/run/sa02m-eth0-mac-ready", "/etc/sa02m_hw_variant.conf")))
        self.helper.chmod(0o700)

    def invoke(self, action="start", **kwargs):
        args = ["/bin/sh", self.helper, action]
        if action == "pre-start":
            # Execute only the MAC section. No GPIO, I2C, journal or RTC code.
            source = (ROOT / "etc/sa02m-pre-start.sh").read_text()
            begin = source.index("\nSA02M_SID_NVMEM=")
            end = source.index("\nsa02m_publish_boot_mac || true", begin)
            text = self.script(source[begin:source.index("\n", end + 1)],
                               ("/sys/class/net/", "/run/sa02m-eth0-mac-ready", "/" + HELPER))
            args = [shutil.which("bash"), "-c", "set -u\nlogp() { :; }\n" + text]
        result = subprocess.run(args, env={**self.env, **kwargs}, cwd=self.root, text=True,
                                capture_output=True, timeout=8)
        self.calls = (self.root / "calls").read_text().splitlines()
        self.assertEqual(result.returncode, 0, (result, self.calls))
        self.assertEqual(result.stderr, "")
        self.assertFalse(any(c.startswith("UNEXPECTED") for c in self.calls), self.calls)
        self.effects = [c for c in self.calls if c.startswith(("unbind ", "bind ", "ip link ", "ethtool "))]
        return result.stdout

    def untouched(self, **kwargs):
        self.invoke(**kwargs)
        self.assertEqual(self.effects, [], self.calls)
        for path in (self.driver / "bind", self.driver / "unbind"):
            self.assertFalse(path.exists(), path)

    def test_wiring(self):
        units = ROOT / "etc/systemd"
        name = "sa02m-eth-early.service"
        canon = (units / "sa02m-iface-canonical.service").read_text()
        wants = " ".join(line[6:] for line in canon.splitlines() if line.startswith("Wants=")).split()
        self.assertIn(name, wants)
        early = (units / name).read_text().splitlines()
        self.assertIn("After=sa02m-iface-canonical.service", early)
        before = " ".join(line[7:] for line in early if line.startswith("Before=")).split()
        for target in ("network-pre.target", "networking.service", "ifup@eth0.service"):
            self.assertIn(target, before)
        self.assertIn(f"ExecStart=-/usr/bin/timeout -k 3 32 /{HELPER} start", early)
        self.assertIn(f"ExecStartPost=-/{HELPER} restore", early)

    def test_mac_publication_requires_readback(self):
        self.board()
        self.ready.unlink()
        (self.dev / "address").write_text("02:00:00:00:00:02\n")
        (self.etc / "sa02m-mac.conf").write_text(f"SA02M_MAC_ETH0={MAC}\n")
        self.invoke("pre-start", FAULT="mac")
        self.assertFalse(self.ready.exists())
        self.invoke("pre-start")
        self.assertEqual(self.ready.read_text(), f"2 {MAC}\n")
        self.assertEqual(self.ready.stat().st_mode & 0o777, 0o600)
        self.ready.rename(self.root / "pending")
        self.invoke(LINK="immediate")
        self.assertEqual(self.calls.count("sleep 0.25"), 1)
        self.assertIn("ip link set dev eth0 address " + MAC, self.effects)
        self.assertIn(UP, self.effects)

    def test_both_profiles_must_identify_1eth(self):
        for profile in ("hw_variant", "serial_profile"):
            for value in ("missing", "2eth", "conflict"):
                with self.subTest(profile=profile, value=value):
                    self.board()
                    path = self.etc / f"sa02m_{profile}.conf"
                    if value == "missing":
                        path.unlink()
                    else:
                        prefix = path.read_text() if value == "conflict" else ""
                        path.write_text(prefix + f"SA02M_{profile.upper()}=sa02m-2eth\n")
                    self.untouched()
                    self.assertFalse(self.calls)

    def test_ineligible(self):
        for base, filename, value in (
            ("dev", "address", "02:00:00:00:00:02"),
            ("dev", "ifindex", "3"),
            ("ready", "", None),
            ("dev", "flags", "0x1003"),
            ("dev", "flags", ""),
            ("dev", "carrier_up_count", "1"),
            ("dev", "master", ""),
            ("root", "addresses", "inet 192.0.2.10/24"),
            ("phy", "attached_dev", ""),
            ("phy", "phy_id", "0x00000000"),
            ("root", "fake-run/sa02m-imaging.lock", ""),
            ("uptime", "", "45.00 12.00"),
            ("uptime", "", ""),
            ("etc", "sa02m_network.conf", "  IFUP_CARRIER_WAIT_SECS = 0"),
            ("etc", "sa02m_network.conf", "IFUP_CARRIER_WAIT_SECS=7"),
            ("conf", "", "auto eth0\niface eth0 inet dhcp"),
            ("conf", "", None),
        ):
            with self.subTest(base=base, filename=filename, value=value):
                self.board()
                path = getattr(self, base) / filename
                if value is None:
                    path.unlink()
                else:
                    path.write_text(value + "\n")
                self.untouched()
                self.assertEqual(self.calls.count("sleep 0.25"), 32 if base == "ready" else 0)

    def test_unsafe_effective_options(self):
        for response in (QUERY + "hwaddress: ether 02:00:00:00:00:02\n", QUERY + "up: touch injected\n",
                         QUERY + "gateway: 192.0.2.2\n", QUERY + "broken\n", "address: 192.0.2.10\n", None, ""):
            with self.subTest(response=response):
                self.board()
                (self.root / "query").write_text(QUERY if response is None else response)
                self.untouched(FAULT="query" if response is None else "")
                self.assertIn("timeout 3 ifquery --no-mappings eth0", self.calls)
                self.assertIn("ifquery --no-mappings eth0", self.calls)

    def test_stop_on_live_or_late_link(self):
        for link in ("immediate", "late", "transient", "addressed", "resumed"):
            with self.subTest(link=link):
                self.board()
                self.invoke(LINK=link)
                expected = ["unbind " + PHY_ID, "bind " + PHY_ID, UP, "ethtool eth0"]
                if link != "immediate":
                    expected.append(AUTO)
                if link == "resumed":
                    expected.extend((DOWN, UP))
                self.assertEqual(self.effects, expected)
                self.assertIn("timeout 2 ethtool eth0", self.calls)
                if link != "immediate":
                    self.assertIn("timeout 2 " + AUTO, self.calls)
                self.assertEqual((self.dev / "flags").read_text().strip(), "0x1003")

    def test_no_cable_bounded_once_even_if_port_goes_idle_again(self):
        self.board()
        self.invoke(AUTO="on")
        effects = ["unbind " + PHY_ID, "bind " + PHY_ID, UP, "ethtool eth0"] + [DOWN, UP] * 2
        self.assertEqual(self.effects, effects)
        self.assertEqual(self.calls.count("sleep 0.5"), 18)
        self.assertEqual((self.dev / "flags").read_text().strip(), "0x1003")
        self.assertEqual(self.calls.count("timeout 2 ethtool -r eth0"), 0)
        (self.dev / "flags").write_text("0x1002\n")
        (self.phy / "attached_dev").unlink()
        (self.dev / "phydev").unlink()
        self.invoke()
        self.invoke("restore")
        self.assertEqual(self.effects, effects)

    def test_mii_stops_cycle_before_carrier_is_reported(self):
        for fault, samples, cycles in [("", 5, 2), ("mii", 5, 2), ("linked", 1, 0), ("stale", 2, 0)]:
            with self.subTest(fault=fault):
                self.board()
                (self.bin / "mii-tool").symlink_to(self.bin / "ethtool")
                self.invoke(FAULT=fault)
                self.assertEqual(self.calls.count("mii-tool -v eth0"), samples)
                self.assertNotIn(RESTART, self.calls)
                self.assertEqual(self.calls.count(DOWN), cycles)

    def test_restore_driver_if_mac_changes_during_reprobe(self):
        self.board()
        self.invoke(FAULT="changed-mac")
        self.assertEqual((self.dev / "address").read_text().strip(), "02:00:00:00:00:02")
        self.assertEqual(self.effects, ["unbind " + PHY_ID, "bind " + PHY_ID])
        self.assertEqual((self.phy / "driver").resolve(), self.driver)
        self.assertFalse((self.once / "bind").exists())

    def test_post_start_recovers_failed_bind_or_resume(self):
        for fault in ("bind", "up"):
            with self.subTest(fault=fault):
                self.board()
                self.invoke(FAULT=fault)
                self.assertTrue((self.once / fault).exists())
                self.assertIn("unbind " + PHY_ID if fault == "bind" else DOWN, self.effects)
                self.invoke("restore")
                self.assertFalse((self.once / fault).exists())
                self.assertEqual(self.effects[-1], "bind " + PHY_ID if fault == "bind" else UP)
                self.assertEqual((self.phy / "driver").resolve(), self.driver)
                before = self.effects
                self.invoke("restore")
                self.assertEqual(self.effects, before)


if __name__ == "__main__":
    unittest.main()
