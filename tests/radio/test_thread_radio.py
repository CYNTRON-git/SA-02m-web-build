"""Exercise the OT CLI/OTBR boundary with no USB or IPv6 traffic."""
import asyncio
import os
from pathlib import Path
import pty
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "opt/sa02m-radio"))

import thread_radio as ot
from network import Refusal

ADAPTER = dict(id="0011223344556677", port="ttyACM7", stack="otcli", protocol="thread",
               name="nRF52840", variant="nordic", issue="")
DISCOVERY = """| J | Network Name     | Extended PAN     | PAN  | MAC Address      | Ch | dBm | LQI |
+---+------------------+------------------+------+------------------+----+-----+-----+
| 0 | Kitchen          | dead00beef00cafe | ffff | f1d92a82c8d8fe43 | 11 | -20 |  86 |
| 1 | Kitchen          | dead00beef00cafe | ffff | 0102030405060708 | 11 | -10 |  90 |
| 1 | Guest            | dead00beef00fa11 | 2356 | 0102030405060701 | 25 | -55 | 111 |"""
NEIGHBORS = """| Role | RLOC16 | Age | Avg RSSI | Last RSSI | LQ In |R|D|N| Extended MAC     | Version |
+------+--------+-----+----------+-----------+-------+-+-+-+------------------+---------+
|   R  | 0x2000 |   4 |      -68 |       -65 |     3 |1|1|1| fa97259e4eb574e4 |       5 |
|   C  | 0x2034 |   0 |      -96 |       -97 |     1 |1|1|1| ba9fd148fba30fbd |       5 |"""


class Sim:
    def __init__(self):
        self.calls = []
        self.state = "disabled"
        self.link = "down"
        self.commissioned = True
        self.responses = {}

    def reply(self, command):
        self.calls.append(command)
        if command in self.responses:
            return self.responses[command]
        if command == "ifconfig up":
            self.link = "up"
        elif command == "ifconfig down":
            self.link = "down"
        elif command == "thread start":
            self.state = "child"
        elif command == "thread stop":
            self.state = "disabled"
        elif command == "discover":
            assert self.link == "up"
        elif command == "dataset active -ns" and not self.commissioned:
            return "Error 23: NotFound\r\n"
        payload = {"version": "OPENTHREAD/1.4.0; NR52840", "channel": "15", "state": self.state,
                   "panid": "0x1234", "networkname": "Kitchen", "ifconfig": self.link,
                   "neighbor table": NEIGHBORS, "discover": DISCOVERY,
                   "dataset active -ns": "Active Timestamp: 1\nChannel: 15\nPAN ID: 0x1234\nNetwork Key: <redacted>\nPSKc: private-fixture"}.get(command, "")
        return (payload + "\r\n" if payload else "") + "Done\r\n"


class RadioCLI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.master, self.slave = pty.openpty()
        self.addCleanup(os.close, self.master)
        self.addCleanup(os.close, self.slave)
        os.set_blocking(self.master, False)
        self.port = os.ttyname(self.slave)
        self.enterContext(patch.object(ot, "stable_port", return_value=self.port))
        self.sim = Sim()
        self.alerts = []
        self.driver = ot.Driver(lambda: None, lambda: self.alerts.append("lost"))
        asyncio.get_running_loop().add_reader(self.master, self.respond)
        self.addAsyncCleanup(self.driver.close)
        self.addCleanup(asyncio.get_running_loop().remove_reader, self.master)
        self.rx = b""

    def respond(self):
        try:
            self.rx += os.read(self.master, 4096)
        except BlockingIOError:
            return
        self.rx = self.rx.replace(b"\r", b"\n")
        while b"\n" in self.rx:
            line, self.rx = self.rx.split(b"\n", 1)
            if not line:
                continue
            response = self.sim.reply(line.decode())
            if response is None:
                continue
            os.write(self.master, b"> " + line + b"\r\n")
            os.write(self.master, response.encode())

    async def test_discover_and_restore(self):
        await self.driver.open(ADAPTER, self.root)
        await self.driver.command({"action": "scan"})
        data = self.driver.status()
        self.assertEqual(self.sim.link, "down")
        self.assertEqual(len(data["devices"]), 2)
        rows = {d["name"]: d for d in data["devices"]}
        self.assertEqual(rows["Kitchen"]["rssi"], -10)
        self.assertEqual(rows["Guest"]["channel"], 25)
        self.assertNotIn("thread start", self.sim.calls)
        self.assertNotIn("dataset active", self.sim.calls)

    async def test_attach_and_detach(self):
        await self.driver.open(ADAPTER, self.root)
        await self.driver.command({"action": "attach"})
        self.assertEqual(self.sim.state, "child")
        self.assertEqual(len(self.driver.status()["devices"]), 2)
        self.assertNotIn("private-fixture", str(self.driver.status()))
        await self.driver.command({"action": "detach"})
        self.assertEqual(self.sim.state, "disabled")
        self.assertEqual(self.driver.status()["devices"], [])
        self.assertFalse(list(self.root.iterdir()))

    async def test_no_dataset(self):
        self.sim.commissioned = False
        await self.driver.open(ADAPTER, self.root)
        with self.assertRaisesRegex(Refusal, "not_formed"):
            await self.driver.command({"action": "attach"})
        self.assertNotIn("thread start", self.sim.calls)
        self.assertNotIn("ifconfig up", self.sim.calls)
        self.assertFalse(any(c.startswith("dataset init") for c in self.sim.calls))

    async def test_preserve_preexisting_network(self):
        self.sim.link, self.sim.state = "up", "leader"
        await self.driver.open(ADAPTER, self.root)
        await self.driver.command({"action": "scan"})
        self.assertEqual(len(self.driver.status()["devices"]), 4)
        await self.driver.close()
        self.assertNotIn("thread stop", self.sim.calls)
        self.assertNotIn("ifconfig down", self.sim.calls)

    async def test_reject_unbounded_actions(self):
        await self.driver.open(ADAPTER, self.root)
        for req in ({"action": "factoryreset"}, {"action": "refresh", "param": "networkkey"}):
            with self.assertRaises(Refusal):
                await self.driver.command(req)
        self.assertNotIn("factoryreset", self.sim.calls)
        self.assertNotIn("networkkey", self.sim.calls)

    async def test_reject_foreign_device(self):
        self.sim.responses["version"] = "UART console\nDone\n"
        with self.assertRaisesRegex(Refusal, "mismatch"):
            await self.driver.open(ADAPTER, self.root)
        self.assertEqual(self.sim.calls, ["version"])

    async def test_discovery_error_closes_own_link(self):
        self.sim.responses["discover"] = "Error 5: Busy\n"
        await self.driver.open(ADAPTER, self.root)
        with self.assertRaisesRegex(Refusal, "busy"):
            await self.driver.command({"action": "scan"})
        self.assertEqual(self.sim.link, "down")


class ThreadBoundary(unittest.IsolatedAsyncioTestCase):
    def test_waits_for_the_same_locally_owned_tunnel(self):
        owner=os.getuid()
        adapter={'id':'a'*16}
        with tempfile.TemporaryDirectory() as directory, patch.object(ot.socket,'if_nametoindex',return_value=12):
            root=Path(directory)
            with patch.object(ot,'TUNNEL',root):
                self.assertIsNone(ot._tunnel_ready(adapter,owner))
                (root/'claim').write_text(adapter['id'])
                (root/'claim').chmod(0o640)
                with self.assertRaisesRegex(Refusal,'dependencies'):
                    ot._tunnel_ready(adapter,owner)
                with self.assertRaisesRegex(Refusal,'busy'):
                    ot._tunnel_ready({'id':'b'*16},owner)
                ticket=root/'tunnel-ready'
                ticket.write_text('12')
                ticket.chmod(0o640)
                self.assertEqual(ot._tunnel_ready(adapter,owner),12)
                ticket.write_text('29')
                with self.assertRaisesRegex(Refusal,'dependencies'):
                    ot._tunnel_ready(adapter,owner)
                ticket.write_text('0')
                with self.assertRaisesRegex(Refusal,'identity'):
                    ot._tunnel_ready(adapter,owner)
                ticket.unlink()
                ticket.symlink_to(root/'claim')
                with self.assertRaisesRegex(Refusal,'denied'):
                    ot._tunnel_ready(adapter,owner)

    def test_daemon_bound_to_one_radio(self):
        path = "/dev/serial/by-id/usb-Z-Station-if01-port0"
        url = "spinel+hdlc+uart://" + path + "?uart-baudrate=115200"
        ot._verify_agent(["/usr/sbin/otbr-agent", "-I", "wpan0", url], path)
        with self.assertRaisesRegex(Refusal, "mismatch"):
            ot._verify_agent(["ot-daemon", url], path, True)
        ot._verify_agent(["ot-daemon", url + "&uart-exclusive"], path, True)
        for args in (["otbr-agent", url.replace("if01", "if00")],
                     ["otbr-agent", url, url], ["unrelated", url], ["otbr-agent", path]):
            with self.assertRaisesRegex(Refusal, "mismatch"):
                ot._verify_agent(args, path)

    def test_posix_discover_without_legacy_join_column(self):
        line = "| SA-QA            | dead00beef00cafe | ffff | f1d92a82c8d8fe43 | 15 | -20 |  86 |"
        current = ot._rows([line], True)
        self.assertEqual([d["name"] for d in current], ["SA-QA"])
        self.assertEqual(current, ot._rows(["| 0 " + line], True))
        self.assertEqual([], ot._rows(["| 2 " + line], True))

    def test_malformed_and_duplicates(self):
        self.assertFalse(ot._rows(["| 1 | house | ABC | 9999 | aaaaaaaa | 14 | -65 | 45 |"], True))
        self.assertFalse(ot._rows(DISCOVERY.replace("Kitchen", "x\x1b").replace(
            "Guest", "01234567890123456").splitlines(), True))
        self.assertEqual(len(ot._rows(NEIGHBORS.splitlines() * 3, False)), 2)

    async def test_rcp_needs_specific_daemon_not_terminal(self):
        driver = ot.Driver(lambda: None, lambda: None)
        adapter = dict(ADAPTER, stack="otrcp", variant="station")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "wpan0.sock"
            with patch.object(ot, "stable_port", return_value="/dev/serial/by-id/a"), \
                    patch.object(ot, "DAEMON_SOCKET", path), patch("os.open") as tty_open:
                with self.assertRaisesRegex(Refusal, "dependencies"):
                    await driver.open(adapter, Path(temp))
                tty_open.assert_not_called()

    async def test_local_daemon(self):
        calls = []
        sim = Sim()

        async def handle(reader, writer):
            try:
                while line := await reader.readline():
                    command = line.decode().strip()
                    calls.append(command)
                    writer.write(sim.reply(command).encode())
                    await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        with tempfile.TemporaryDirectory() as temp:
            socket_path = Path(temp) / "wpan0.sock"
            server = await asyncio.start_unix_server(handle, socket_path)
            driver = ot.Driver(lambda: None, lambda: None)
            with patch.object(ot, "stable_port", return_value="/dev/serial/by-id/fake"), \
                    patch.object(ot, "DAEMON_SOCKET", socket_path), \
                    patch.object(ot, "_peer") as peer, \
                    patch.object(Path, "lstat", return_value=type("Sock", (), dict(st_uid=0,
                                 st_mode=0o140660))()):
                async with server:
                    try:
                        await driver.open(dict(ADAPTER, stack="otrcp", variant="station"), Path(temp))
                        await driver.command({"action": "scan"})
                        self.assertIn("discover", calls)
                        self.assertEqual(peer.call_count, 1)
                        self.assertEqual(len(driver.status()["devices"]), 2)
                    finally:
                        await driver.close()

    async def test_bounded_no_credential_interface(self):
        channel = ot.Channel()
        for action in ("networkkey", "dataset active", "dataset active -x", "reset",
                       "factoryreset", "ifconfig up\nthread stop"):
            with self.assertRaisesRegex(Refusal, "denied"):
                await channel.query(action)


class Dropout(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_closes_transport_and_never_retries(self):
        alerts = []
        driver = ot.Driver(lambda: None, lambda: alerts.append(1))
        driver.ready = True

        async def timeout(command):
            raise TimeoutError

        with patch.object(driver.link, "query", side_effect=timeout):
            with self.assertRaisesRegex(Refusal, "timeout"):
                await driver.command({"action": "refresh"})
            with self.assertRaisesRegex(Refusal, "offline"):
                await driver.command({"action": "detach"})
        self.assertEqual(alerts, [1])

    async def test_busy(self):
        driver = ot.Driver(lambda: None, lambda: None)
        driver.ready = True
        async with driver.lock:
            with self.assertRaisesRegex(Refusal, "busy"):
                await driver.command({"action": "refresh"})
