"""Real Matter.js controller + dimmer loopback, only inside the disposable namespace."""
import asyncio
import json
import os
from pathlib import Path
import sys


def setup():
    from pyroute2 import IPRoute

    with IPRoute() as ip:
        assert [link.get_attr("IFLA_IFNAME") for link in ip.get_links()] == ["lo"]
        ip.link("add", ifname="fixture0", kind="dummy")
        idx, = ip.link_lookup(ifname="fixture0")
        ip.link("set", index=idx, state="up")
        ip.addr("add", index=idx, address="fd31:2019:4::1", prefixlen=64)
        ip.addr("add", index=idx, address="192.0.2.1", prefixlen=24)
    print("PASS isolated virtual interface")


async def main():
    from matter import Link, profile
    from hub import Hub

    link = Link(lambda *_: None, lambda: None)
    try:
        await link.open(None)
        assert link.schema == 15
        assert not await link.call("start_listening")
        devices = await link.call("discover", timeout=40)
        assert len(devices) == 1
        print("PASS discovery")
        added = await link.call("commission_with_code", {
            "code": Path("fixture-code").read_text(), "network_only": True, "discovery_timeout_s": 15,
        }, timeout=55)
        await asyncio.sleep(2)
        data, = await link.call("get_nodes")
        assert added["node_id"] == data["node_id"] and data["available"]
        print("PASS on-network commissioning")
        rule = dict(node=str(data["node_id"]), endpoint=1, commissioned=data["date_commissioned"], write=True)
        with Path("/etc/sa02m-matter.json").open("x") as config:
            json.dump(dict(compressed_fabric_id=str(link.fabric), endpoints=[rule]), config)
    finally:
        await link.close()
    hub = Hub(Path("/lab"), Path("/lab"), discover=lambda: [])
    candidate = profile()
    await hub.maintain()
    assert hub.presence()["present"]
    request = dict(action="start", protocol="matter", adapter=candidate["id"],
                   confirmed=True, generation=candidate["generation"])
    assert (await hub.dispatch(request))["ok"]
    try:
        await asyncio.wait_for(hub.slots["matter"].opening, timeout=15)
        await hub.maintain()
        assert hub.slots["matter"].online

        def current():
            row, = hub.status()["protocols"]["matter"]["devices"]
            return row

        async with asyncio.timeout(12):
            while not current()["online"]:
                await asyncio.sleep(.05)
        assert current()["values"]["power"] == 0
        for name, value in (("power", 1), ("brightness", 50), ("brightness", 0),
                            ("brightness", 80), ("power", 0)):
            result = await hub.mqtt_dispatch(dict(action="set", id=current()["id"], control=name, value=value))
            assert result["ok"], result["error"]
            assert current()["values"][name] == value
            saved, = json.loads(hub.home.read_bytes())["devices"]
            assert saved["values"][name] == value
            print(f"PASS Hub mqtt_dispatch → {name} = {value} confirmed by new read in Home")
    finally:
        await hub.shutdown()


if __name__ == "__main__":
    if not (os.geteuid() == 0 and Path("/.dockerenv").is_file() and Path.cwd() == Path("/lab")):
        raise SystemExit("Disposable lab required")
    if sys.argv[1:] == ["setup"]:
        setup()
    elif sys.argv[1:] == ["run"]:
        asyncio.run(main())
    else:
        raise SystemExit(2)
