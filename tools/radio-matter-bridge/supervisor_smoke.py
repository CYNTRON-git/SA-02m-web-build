"""Run the actual Python supervisor and unprivileged Node in a private ARM lab."""
import asyncio
import functools
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys
import tempfile
import time
import math


def private_network():
    if set(os.listdir("/sys/class/net")) != {"lo", "eth0"}:
        raise SystemExit("Only loopback and the isolated test Ethernet are allowed")
    if not Path("/sys/class/net/eth0").resolve().as_posix().startswith("/sys/devices/virtual/"):
        raise SystemExit("No physical interfaces")
    if os.readlink("/proc/self/ns/net") == os.readlink("/proc/1/ns/net"):
        raise SystemExit("Private network namespace required")
    link, = json.loads(subprocess.check_output(["ip", "-j", "-d", "link", "show", "dev", "eth0"]))
    kind = link.get("linkinfo", {}).get("info_kind")
    if kind == "veth":
        # iproute2 prints a link_netnsid only for a peer in another namespace.
        peer_namespace = link.get("link_netnsid")
        if type(peer_namespace) is not int or peer_namespace < 0:
            raise SystemExit("The other end of veth must be in a separate network namespace")
    elif kind != "dummy":
        raise SystemExit("Expected dummy or isolated veth eth0")
    if "master" in link or "UP" not in link["flags"]:
        raise SystemExit("Expected standalone test link")
    interface, = json.loads(subprocess.check_output(["ip", "-j", "addr", "show", "dev", "eth0"]))
    allowed = {"192.0.2.1", "fd31:2019:4::1"}
    assigned = {a["local"] for a in interface["addr_info"] if not a["local"].startswith("fe80:")}
    if assigned != allowed:
        raise SystemExit("Only test addresses are allowed")
    for family in ("-4", "-6"):
        routes = json.loads(subprocess.check_output(["ip", "-j", family, "route", "show"]))
        for route in routes:
            if route.get("dev") not in {"lo", "eth0"} or "gateway" in route or route.get("dst") not in (
                    "192.0.2.0/24", "fd31:2019:4::/64", "fe80::/64", "::1", "::1/128"):
                raise SystemExit("Unexpected route in temporary lab")
    print("PASS isolated network", kind, flush=True)


async def probe(runtime, opt):
    sys.path.insert(0, str(opt / "sa02m-export"))
    import control

    # Do not touch the real Home service or the normal service's state,
    # advisory lock or administrator-selected catalogue.
    control.ENGINE = runtime
    control.ENGINE_USER = "nobody"
    uid = pwd.getpwnam(control.ENGINE_USER).pw_uid
    assert uid > 0 and pwd.getpwnam(control.ENGINE_USER).pw_gid > 0
    rows = [dict(key="a"*24, name="Fixture", kind="light", online=True, values={"power": False})]

    def fixture(body):
        assert body == {"op": "snapshot"}
        return dict(ok=True, revision="b"*64, devices=rows)

    def no_write(*_args, **_kwargs):
        raise control.Denied("forbidden")

    control.home = fixture
    control.command = no_write
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="sa-bridge-smoke-") as work:
        path = Path(work)
        path.chmod(0o711)
        private = path / "private"
        private.mkdir(mode=0o700)
        lock = private / "guard"
        lock.touch(mode=0o600)
        control.guard = functools.partial(control.guard, path=lock)
        # Match the board's physical-device predicate only for this isolated
        # virtual interface. The kernel address validation still reads /proc/net/if_inet6.
        sys_net = private / "network"
        (sys_net / "eth0/device").mkdir(parents=True)
        control.validate_lan = functools.partial(control.validate_lan, sys_net=sys_net)
        control.validate_lan("eth0")
        # Never pass the board's installed manufacturing record to a simulator.
        control.identity.CONFIG = private / 'identity'
        control.identity.STATE = path
        control.identity.ACTIVE = private / 'active'
        assert control.identity.status()=='test'
        assert control.ready()
        c = control.Controller(path, private)
        print('ARM launch budget MiB',control.room(),flush=True)
        try:
            start = time.monotonic()
            snap = await c.submit({"action": "catalog"})
            assert len(snap["devices"]) == 1
            key = rows[0]["key"]
            result = await c.submit(dict(action="save",enabled=True,keys=[key],lan="eth0",
                                         revision=snap["revision"]))
            await c.tick()
            assert c.state == "online", c.error
            assert c.report()["endpoints"] == {key: 2}
            print("PASS supervisor start, elapsed seconds", round(time.monotonic()-start, 2))
            info = Path(f"/proc/{c.engine.proc.pid}/status").read_text().splitlines()
            gid = pwd.getpwnam(control.ENGINE_USER).pw_gid
            for field, expected in (("Uid:", uid), ("Gid:", gid)):
                assert next(item for item in info if item.startswith(field)).split()[1:] == [str(expected)] * 4
            assert next(item for item in info if item.startswith("Groups:")).strip() == "Groups:"
            assert int(next(item for item in info if item.startswith("CapEff:")).split()[1], 16) == 0
            print("PASS dropped privileges", next(item for item in info if item.startswith("VmRSS:")))
            response = await c.submit(dict(action="open",revision=result["revision"]))
            assert response["window"] and len(response["code"]) >= 11
            assert response["attestation"]=="test" and response["qr"] and "privateKey" not in response
            assert "code" not in c.report() and "qr" not in c.report()
            assert not (await c.submit(dict(action="close",revision=result["revision"])))["window"]
            print("PASS private pairing window and close, no secrets in status")
            rows[0].update(online=False,values={})
            await c.tick()
            assert c.state == "online" and c.report()["count"] == 1
            # Keep all inputs on the synthetic Home dispatcher and require a
            # complete 32-point projection with no hardware commands.
            variants = {"light":{"power":False},"dimmer":{"brightness":66,"power":True},
                        "outlet":{"power":True},"contact":{"value":True},"leak":{"value":False},
                        "motion":{"value":True},"humidity":{"value":42.2},
                        "temperature":{"value":19.75},"illuminance":{"value":150}}
            for i in range(1,32):
                kind=list(variants)[i%len(variants)]
                rows.append(dict(key=f"{i:024x}", name=f"Fixture {i}",kind=kind,online=True,values=variants[kind].copy()))
            result=await c.submit(dict(action="save",enabled=True,keys=[r["key"] for r in rows],
                                       lan="eth0",revision=result["revision"]))
            before=time.monotonic()
            await c.tick()
            assert c.state=="online" and c.report()["count"]==32, c.error
            print('32 endpoints registered',round(time.monotonic()-before,2),'s')
            endpoints=c.report()["endpoints"]
            assert len(set(endpoints.values()))==32 and endpoints[key]==2
            elapsed=[]
            for n in range(128):
                rows.reverse()
                for i,point in enumerate(rows):
                    if point["kind"]=="temperature":
                        point["values"]["value"]=15+((n+i)%125)*0.1
                    if point["kind"]=="humidity":
                        point["online"]=((n+i)%8)!=0
                        point["values"]["value"]=30+((n+i)%60)
                before=time.monotonic()
                await c.tick()
                elapsed.append(round((time.monotonic()-before)*1000,2))
                assert c.state=="online" and c.report()["endpoints"]==endpoints
            print('ARM_4096_UPDATES milliseconds p50 p95 max', *(sorted(elapsed)[math.ceil(len(elapsed)*i)-1]
                  for i in (.50,.95,1)))
            print('32 endpoints',next(l for l in Path(f"/proc/{c.engine.proc.pid}/status").read_text().splitlines() if l.startswith("VmRSS:")))
            active=c.engine.proc.pid
            control.home=lambda *_: (_ for _ in ()).throw(OSError("offline"))
            await c.tick()
            assert c.state=="error" and c.engine.proc.pid==active
            control.home=fixture
            c.retry=0
            await c.tick()
            assert c.state=="online" and c.engine.proc.pid==active and c.report()["endpoints"]==endpoints
            print('PASS transient Home loss, same bridge process')
            off = await c.submit(dict(action="save",enabled=False,keys=[],lan="eth0",
                                      revision=result["revision"]))
            assert off["state"] == "off" and not c.active.exists() and c.storage.is_dir()
            print("PASS sync, disable, retained identity")
            await c.submit(dict(action="reset",revision=off["revision"]))
            assert not c.storage.exists()
            print("ARM_SUPERVISOR_PASS")
        finally:
            await c.stop()


if __name__ == "__main__":
    if not __debug__ or os.getuid() or os.geteuid() or len(sys.argv) != 3:
        raise SystemExit("Run without -O as root in a private network. Supply bridge directory and opt directory.")
    os.umask(0o077)
    os.environ.clear()
    os.environ.update(PATH="/usr/sbin:/usr/bin:/sbin:/bin", LC_ALL="C.UTF-8", HOME="/tmp")
    private_network()
    asyncio.run(probe(*(Path(p).resolve(strict=True) for p in sys.argv[1:])))
