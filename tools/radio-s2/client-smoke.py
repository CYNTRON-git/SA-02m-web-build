"""Networkless smoke test. Only the USB adapter and radio replies are simulated."""
import asyncio
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path[:0] = ["/src/opt/sa02m-radio", "/src/tests/radio"]
from hub import Hub
from test_zwave_js import ADAPTER, TTY


async def settle(hub):
    slot = hub.slots["zwave"]
    await hub.maintain()
    if slot.opening is not None:
        await asyncio.wait({slot.opening}, timeout=8)
    await hub.maintain()
    assert slot.online, slot.error
    assert slot.status()["backend"] == "zwave-js"


async def verify(work):
    adapter = dict(ADAPTER, unit="sample", resource="B", interface=0)
    with patch("zwave_js.stable_port", return_value=TTY):
        hub = Hub(work, work, lambda: [adapter])
        hub.refresh()
        slot = hub.slots["zwave"]
        try:
            cmd = dict(protocol="zwave", action="start", adapter=adapter["id"],
                       confirmed=True, generation=adapter["generation"])
            assert (await hub.dispatch(cmd))["ok"] is False
            assert (await hub.dispatch(dict(cmd, backend="zwave-js")))["ok"]
            await settle(hub)
            assert hub.status()["radios"][0]["backend"] == "zwave-js"
            assert not slot.status()["can_include"]
            assert not (await hub.dispatch(dict(action="include", adapter=adapter["id"],
                                                 protocol="zwave", confirmed=True)))["ok"]
        finally:
            await hub.shutdown()

        # On restart the recorded backend must win even before the first browser request.
        hub = Hub(work, work, lambda: [adapter])
        slot = hub.slots["zwave"]
        try:
            await settle(hub)
            def inventory():
                return {row["node"]: row for row in slot.status()["devices"]}

            assert not inventory()[3]["online"]
            assert (await hub.dispatch(dict(action="scan", adapter=adapter["id"],protocol="zwave")))["ok"]
            await asyncio.wait_for(slot.owner.task, 8)
            assert slot.status()["result"] == "done"
            assert inventory()[3]["values"] == {"brightness": 56, "power": 1}
            assert inventory()[4]["values"] == {"temperature": 21.5}
            assert inventory()[5]["secure"] and not inventory()[5]["controls"]
            assert {d["id"] for d in slot.home()} == {inventory()[3]["id"], inventory()[4]["id"]}
            assert (await hub.mqtt_dispatch(dict(id=inventory()[3]["id"], action="set",
                                                 control="brightness", value=50)))["ok"]
            assert inventory()[3]["values"]["brightness"] == 51
            assert not (await hub.mqtt_dispatch(dict(id=inventory()[5]["id"], action="set",
                                                     control="brightness", value=90)))["ok"]
            print("PASS schema 53: peer, controller, S2 CC, sensor, 50 -> 51, S0 refused, Hub, Slot, Home, cold start")
        finally:
            await hub.shutdown()


with tempfile.TemporaryDirectory() as folder:
    asyncio.run(verify(Path(folder)))
