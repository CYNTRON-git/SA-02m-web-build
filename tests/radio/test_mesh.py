"""Mesh owner identity and local device discovery, with no radio or system bus."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "opt/sa02m-radio"))
import mesh
from mesh_daemon import arguments, prerequisite
from network import Refusal

PROFILE = dict(id="0123456789abcdef", protocol="mesh", stack="mesh", port="hci3",
               variant="nordic", generation="42", issue="")


class Proof(unittest.TestCase):
    def test_kernel_prerequisite_uses_config_not_version(self):
        self.assertFalse(prerequisite(set()))
        self.assertFalse(prerequisite({"CONFIG_CRYPTO_USER_API_AEAD=y"}))
        enabled = {"CONFIG_CRYPTO_USER_API_AEAD=y", "CONFIG_CRYPTO_USER_API_HASH=m",
                   "CONFIG_CRYPTO_USER_API_SKCIPHER=y"}
        self.assertTrue(prerequisite(enabled))
        for item in ("HASH", "SKCIPHER", "AEAD"):
            self.assertFalse(prerequisite(enabled | {"# CONFIG_CRYPTO_USER_API_" + item + " is not set"}))

    def test_owner_requires_exact_profile_and_physical_hci(self):
        argv = arguments(PROFILE)
        self.assertIn("--io=generic:hci3", argv)
        self.assertNotIn("auto", str(argv))
        self.assertFalse(mesh.verify_binding(PROFILE, 1234567890))
        for altered in (dict(issue="ambiguous"), dict(port="hci3 --debug"), dict(protocol="ble"),
                        dict(id="../config"), dict(generation="")):
            with self.assertRaises(ValueError):
                arguments({**PROFILE, **altered})

    def test_pid_and_argv_proof_rejects_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proc = root / "proc" / "500"
            proc.mkdir(parents=True)
            proof = root / "binding.json"
            proof.write_text(json.dumps(dict(pid=500, adapter=PROFILE)))
            proof.chmod(0o644)
            (proc / "cgroup").write_text(f"0::/system.slice/sa02m-mesh@{PROFILE['id']}.service\n")
            cmd = proc / "cmdline"
            def write(args):
                cmd.write_bytes(("\x00".join(args) + "\x00").encode())
            write(arguments(PROFILE))
            # Build a virtual proc view. Real credentials and real /proc remain untouched.
            def owner(path):
                real = path.stat()
                return Mock(st_uid=0, st_mode=real.st_mode, st_size=real.st_size)
            mockproc, mockproof = Mock(), Mock()
            mockproc.stat.return_value = owner(proc)
            mockproof.lstat.return_value = owner(proof)
            mockproof.read_bytes.side_effect = proof.read_bytes
            from unittest.mock import MagicMock
            pid = MagicMock()
            pid.stat = mockproc.stat
            pid.__truediv__.side_effect = lambda name: proc / name
            roots = MagicMock()
            roots.__truediv__.return_value = pid
            with patch.object(mesh, "Path", return_value=roots), patch.object(mesh, "proof_file", return_value=mockproof), \
                    patch.object(mesh, "scan", return_value=[PROFILE]):
                self.assertTrue(mesh.verify_binding(PROFILE, 500))
                self.assertFalse(mesh.verify_binding(PROFILE, 501))
                self.assertFalse(mesh.verify_binding(dict(PROFILE, generation="43"), 500))
                write([arguments(PROFILE)[0], "--io=auto"])
                self.assertFalse(mesh.verify_binding(PROFILE, 500))
                write(arguments(dict(PROFILE, port="hci0")))
                self.assertFalse(mesh.verify_binding(PROFILE, 500))
                write(arguments(PROFILE) + ["--debug"])
                self.assertFalse(mesh.verify_binding(PROFILE, 500))


class Manager(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.scan = self.enterContext(patch.object(mesh, "scan", return_value=[PROFILE]))
        self.proof = self.enterContext(patch.object(mesh, "verify_binding", return_value=True))
        self.lost = Mock()
        self.driver = mesh.Driver(Mock(), self.lost)
        self.driver.pid = 500
        self.driver._connect = AsyncMock()
        self.driver._call = AsyncMock()
        self.addAsyncCleanup(self.driver.close)

    async def test_no_create_on_start_and_no_unbound_actions(self):
        await self.driver.open(PROFILE, self.root)
        self.assertFalse(self.driver.status()["created"])
        self.driver._call.assert_not_called()
        with self.assertRaisesRegex(Refusal, "not_formed"):
            await self.driver.command({"action": "scan"})
        with self.assertRaisesRegex(Refusal, "unsupported"):
            await self.driver.command({"action": "AddNode"})
        self.proof.return_value = False
        with self.assertRaisesRegex(Refusal, "identity"):
            await self.driver.command({"action": "create"})
        self.driver._call.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])

    async def test_create_and_recover_local_node_without_exposing_token(self):
        current = self.driver
        await current.open(PROFILE, self.root)
        async def invoke(path, iface, member, signature, body):
            if member == "CreateNetwork":
                self.assertEqual(len(body[1]), 16)
                self.assertEqual(uuid.UUID(bytes=body[1]).version, 4)
                current._store(1234567890123)
                current.pending.set_result(True)
            else:
                self.assertEqual(member, "Attach")
                self.assertEqual(signature, "ot")
                self.assertEqual(body, [mesh.BASE, 1234567890123])
                return mesh.ROOT + "/node" + current.identity.hex
        current._call.side_effect = invoke
        await current.command({"action": "create"})
        self.assertTrue(current.status()["created"])
        self.assertNotIn("1234567890123", json.dumps(current.status()))
        self.assertEqual(current.file.stat().st_mode & 0o777, 0o600)
        with self.assertRaisesRegex(Refusal, "mismatch"):
            await current.command({"action": "create"})
        await current.close()
        new = mesh.Driver(Mock(), Mock())
        new.pid, new._connect, new._call = 501, AsyncMock(), AsyncMock(side_effect=invoke)
        self.addAsyncCleanup(new.close)
        await new.open(PROFILE, self.root)
        self.assertTrue(new.status()["created"])
        self.assertEqual(new._call.await_count, 1)
        self.assertEqual(new._call.call_args.args[2], "Attach")

    async def test_interrupted_creation_is_not_replayed(self):
        await self.driver.open(PROFILE, self.root)
        self.driver._call.side_effect = Refusal("timeout")
        with self.assertRaisesRegex(Refusal, "timeout"):
            await self.driver.command({"action": "create"})
        self.lost.assert_called_once()
        new = mesh.Driver(Mock(), Mock())
        new._connect = AsyncMock()
        with self.assertRaisesRegex(Refusal, "mismatch"):
            await new.open(PROFILE, self.root)
        new._connect.assert_not_called()

    async def test_beacons_do_not_become_home_channels(self):
        await self.driver.open(PROFILE, self.root)
        key = uuid.uuid4().bytes
        self.driver._beacon(-31, key)
        self.assertEqual(self.driver.status()["devices"], [])
        self.driver.deadline = mesh.time.monotonic() + 60
        self.driver._beacon(-31, key[:15])
        self.driver._beacon(-31, key + b"\x00\x00")
        self.driver._beacon(-30, key)
        row, = self.driver.status()["devices"]
        self.assertEqual(row["rssi"], -30)
        self.assertFalse(row["saved"])
        self.assertFalse(row["controls"])
        self.driver.deadline = -1
        self.driver._beacon(-6, uuid.uuid4().bytes)
        self.assertFalse(self.driver.status()["devices"][0]["online"])
        self.assertEqual(len(self.driver.status()["devices"]), 1)
