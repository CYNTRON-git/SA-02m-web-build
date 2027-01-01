"""Guest-only production controller check with two namespace-isolated LANs."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

if (__name__ != "__main__" or os.getppid()!=1 or not __debug__ or
        "sa_wifi_lab=1" not in Path("/proc/cmdline").read_text().split()):
    raise SystemExit("isolated QEMU PID1 child required")

sys.path.insert(0,"/opt/sa02m-wifi5")
from etherlink import Bridge, PORTS
from service import Controller


def ns(name,*args):
    subprocess.run(["/usr/sbin/ip","netns","exec",name,*args],check=True,
                   timeout=6,stdout=subprocess.DEVNULL)


def ping(name,dst):
    ns(name,"/bin/ping","-c","1","-W","2",dst)


def move_peer(old,new):
    ns("lan1","ip","address","del",old+"/24","dev","peer")
    ns("lan1","ip","address","add",new+"/24","dev","peer")


def command(op,interim,final):
    start=time.monotonic()
    assert ctrl.submit({"bridge":op})=={"ok":True}
    assert state()==interim
    time.sleep(.6)
    ctrl.step()
    assert state()==final,bridge.status()
    return time.monotonic()-start


def state():
    return ctrl.submit({"bridge":"status"})["state"]


def check_separate(plan):
    assert state()=="separate" and bridge.eth.plan()==plan
    assert not any(path.exists() for path in (bridge.intent,bridge.journal,bridge.lockfile))
    ping("lan0","192.168.56.1")
    ping("lan1","192.168.57.1")


def check_merged(plan):
    assert state()=="bridge" and not bridge.status()["error"]
    assert json.loads(bridge.intent.read_text())==plan
    bridge.eth.verify(plan)
    for p in PORTS:
        assert not bridge.eth.records("-4","addr","show","dev",p)


phase=sys.argv[1]
ctrl=Controller()
# The veths have no physical /sys/class/net/ethN/device. Exercise all other checks.
bridge=ctrl.bridge=Bridge(supported=lambda:True)
baseline=Path("/tmp/baseline.json")
if phase=="apply":
    plan=bridge.eth.plan()
    assert plan["gateway"]=={"ip":"192.168.56.2","metric":50}
    baseline.write_text(json.dumps(plan))
    check_separate(plan)
    started=time.monotonic()
    duration=command("apply","applying","bridge")
    check_merged(plan)
    move_peer("192.168.57.2","192.168.56.3")
    while not all((Path("/sys/class/net")/p/"brport/state").read_text().strip()=="3"
                  for p in PORTS):
        assert time.monotonic()-started<30
        time.sleep(.05)
    ping("lan0","192.168.56.3")
    first=time.monotonic()-started
    ping("lan1","192.168.56.2")
    print(f"APPLY_SECONDS={duration:.3f} FIRST_PING_SECONDS={first:.3f}")
    print("SINGLE_APPLY_OK")
elif phase=="restart":
    plan=json.loads(baseline.read_text())
    check_merged(plan)
    # Advancing the controller clock does not tear down a saved bridge.
    bridge.now=lambda:time.monotonic()+300
    ctrl.step()
    check_merged(plan)
    ping("lan1","192.168.56.2")
    print("PROCESS_RESTART_OK")
    duration=command("separate","restoring","separate")
    move_peer("192.168.56.3","192.168.57.2")
    check_separate(plan)
    print(f"SEPARATE_SECONDS={duration:.3f}")
    print("SEPARATE_OK")
elif phase=="rollback":
    plan=json.loads(baseline.read_text())
    check_separate(plan)
    # Fail once after durable state was written, simulating a late sync error.
    save=bridge.durable
    def interrupted(value):
        save(value)
        if value is not None:
            raise OSError("simulated sync failure")
    bridge.durable=interrupted
    command("apply","applying","separate")
    assert bridge.status()["error"]=="rollback"
    check_separate(plan)
    print("ROLLBACK_OK")
else:
    raise RuntimeError("unknown phase")
