"""Standalone private D-Bus smoke. Run directly on isolated Linux with dbus-daemon."""
import asyncio
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import Mock, patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "opt/sa02m-radio"))
import mesh
from network import Refusal


async def exercise(address, scratch):
    from dbus_next import Message, MessageType, Variant
    from dbus_next.aio import MessageBus

    profile = dict(id="1234567890abcdef", protocol="mesh", stack="mesh",
                   port="hci3", generation="42", variant="nordic", issue="")
    fake = await MessageBus(bus_address=address).connect()
    await fake.request_name(mesh.MESH)
    rogue = await MessageBus(bus_address=address).connect()
    events, tasks = [], []
    identities = {}
    lost = asyncio.Event()

    async def invoke(dest, path, iface, member, sig="", args=None, *, client=fake):
        message = Message(destination=dest, path=path, interface=iface, member=member,
                          signature=sig, body=args or [])
        return await asyncio.wait_for(client.call(message), 2)

    async def process(req):
        events.append(req.member)
        if req.member in ("CreateNetwork", "Attach"):
            response = await invoke(req.sender, mesh.BASE, mesh.OBJECTS, "GetManagedObjects")
            managed = response.body[0]
            assert managed[mesh.BASE + "/ele00"][mesh.ELEMENT]["Index"].value == 0
            assert mesh.PROVISIONER in managed[mesh.APPLICATION]
            assert mesh.AGENT in managed[mesh.BASE + "/agent"]
        if req.member == "CreateNetwork":
            assert req.path == mesh.ROOT and req.signature == "oay"
            identities[271828182845] = uuid.UUID(bytes=req.body[1]).hex
            await fake.send(Message.new_method_return(req))
            response = await invoke(req.sender, mesh.APPLICATION, mesh.APP, "JoinComplete", "t", [271828182845])
            assert response.message_type == MessageType.METHOD_RETURN
        elif req.member == "Attach":
            assert req.path == mesh.ROOT and req.signature == "ot"
            node = mesh.ROOT + "/node" + identities[req.body[1]]
            await fake.send(Message.new_method_return(req, "oa(ya(qa{sv}))", [node, []]))
        elif req.member == "UnprovisionedScan":
            assert req.path.startswith(mesh.ROOT + "/node")
            assert req.body[0]["Seconds"].value == 60 and "Server" not in req.body[0]
            await fake.send(Message.new_method_return(req))
        elif req.member == "UnprovisionedScanCancel":
            await fake.send(Message.new_method_return(req))
        else:
            raise AssertionError(req.member)

    def handler(req):
        if req.message_type == MessageType.METHOD_CALL:
            tasks.append(asyncio.create_task(process(req)))
            return True

    fake.add_message_handler(handler)
    driver = mesh.Driver(Mock(), lost.set)
    with patch.dict(os.environ, DBUS_SYSTEM_BUS_ADDRESS=address), \
            patch.object(mesh, "scan", return_value=[profile]), patch.object(mesh, "verify_binding", return_value=True):
        try:
            await driver.open(profile, scratch)
            await driver.command({"action": "create"})
            assert driver.status()["created"] and events == ["CreateNetwork", "Attach"]
            await driver.command({"action": "scan"})
            signature = "naya{sv}"
            beacon = uuid.uuid4()
            def args(server):
                return [-63, beacon.bytes + bytes(2), {"Server": Variant("q", server)}]
            await invoke(driver.bus.unique_name, mesh.APPLICATION, mesh.PROVISIONER, "ScanResult", signature,
                         args(1), client=rogue)
            await invoke(driver.bus.unique_name, mesh.APPLICATION, mesh.PROVISIONER, "ScanResult", signature, args(99))
            assert not driver.status()["devices"]
            await invoke(driver.bus.unique_name, mesh.APPLICATION, mesh.PROVISIONER, "ScanResult", signature, args(1))
            row, = driver.status()["devices"]
            assert row["uuid"] == str(beacon) and not row["saved"]
            assert "271828182845" not in str(driver.status())
            await driver.command({"action": "cancel"})
            await driver.close()
            driver = mesh.Driver(Mock(), lost.set)
            await driver.open(profile, scratch)
            assert driver.status()["created"]
            assert events == ["CreateNetwork", "Attach", "UnprovisionedScan", "UnprovisionedScanCancel", "Attach"]
            await fake.release_name(mesh.MESH)
            await asyncio.wait_for(lost.wait(), 2)
            try:
                await driver.command({"action": "scan"})
            except Refusal:
                pass
            else:
                raise AssertionError("stale owner accepted")
            await asyncio.gather(*tasks)
            print("PASS private D-Bus: simulated Mesh CreateNetwork, JoinComplete, Attach, owner, local scan, cancel, reconnect")
        finally:
            await driver.close()
            rogue.disconnect()
            fake.disconnect()


def main():
    # The real unit is root-owned. Run this isolated fixture as root only in a
    # temporary test container with no radio devices or host bus mounted.
    if os.geteuid() != 0:
        raise SystemExit("Run inside a disposable test container as uid 0")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        address = "unix:path=" + str(root / "bus")
        conf = root / "private.conf"
        conf.write_text(f"""<busconfig><type>session</type><listen>{address}</listen>
        <auth>EXTERNAL</auth><policy context="default">
        <allow send_destination="*"/><allow receive_sender="*"/><allow own="*"/>
        </policy></busconfig>""")
        proc = subprocess.Popen(["dbus-daemon", "--nofork", "--config-file=" + str(conf), "--print-address=1"],
                                stdout=subprocess.PIPE, text=True)
        try:
            assert proc.stdout.readline().startswith(address)
            asyncio.run(exercise(address, root))
        finally:
            proc.terminate()
            proc.wait(timeout=5)


if __name__ == "__main__":
    main()
