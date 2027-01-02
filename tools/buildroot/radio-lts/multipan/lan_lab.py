"""Isolated Linux integration lab. No hardware fds, host profiles or live radio."""
import ipaddress
import grp
import stat
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import etherlink as eth
import matter_lan as lan
import multipan as mp
import multipan_host as host


def must(ok, msg="lab expectation failed"):
    if not ok:
        raise RuntimeError(msg)


def isolated(running=False):
    must(os.geteuid()==0 and sys.platform=="linux" and HERE==Path("/mnt"))
    net=Path("/sys/class/net")
    cmdline=Path("/proc/cmdline").read_text().split()
    current={p.name for p in net.iterdir()}
    base={"lo","phy0","phy1"}
    lab_ports={"eth0","eth1","br-sa"}
    if "sa_ot_lan_qa=1" in cmdline:
        must((running or os.getppid()==1) and current <= (base | lab_ports if running else base))
    else:
        for kind in ("mnt","net"):
            must(os.readlink(f"/proc/self/ns/{kind}")!=os.readlink(f"/proc/1/ns/{kind}"))
        must(current==({"lo"}|lab_ports if running else {"lo"}))
        must(not Path("/dev/mmcblk2").exists() and not Path("/dev/ttyS0").exists())
        must(not any(Path("/dev").glob("ttyUSB*")) and not any(Path("/dev").glob("ttyACM*")))
    mounts=Path("/proc/self/mountinfo").read_text().splitlines()
    for directory in ("/run","/var/lib","/etc/network/interfaces.d"):
        must(any(s.split()[4]==directory and " - tmpfs " in s for s in mounts), "missing private mount")
    if running:
        must(lab_ports<=current)
        must(lan.topology("br-sa")=="available" and lan.status()["state"]=="ready")
        for port in ("eth0","eth1"):
            must(json.loads(ip("-j","-d","link","show",port))[0]["linkinfo"]["info_kind"]=="veth")
        return
    must(not command(lan.NFT,"list","tables").strip(), "nonempty firewall")
    must(not Path("/run/sa02m-pmg24.lock").exists())


def command(*args):
    return subprocess.check_output(args,text=True,timeout=15)


def ip(*args):
    return command("/usr/sbin/ip",*args)


def peer(i,*args):
    return ip("netns","exec",f"p{i}",*args)


def link(i,up):
    peer(i,"/usr/sbin/ip","link","set",f"p{i}","up" if up else "down")


def wait_for(predicate, name, limit=16):
    until=time.monotonic()+limit
    while time.monotonic()<until:
        if predicate():
            return
        time.sleep(.3)
    raise TimeoutError(name)


def flags(*ports):
    return {p:(lan.CONF/p/"disable_ipv6").read_text() for p in ports}


def peer_ready(i):
    detail=json.loads(peer(i,"/usr/sbin/ip","-j","-6","address","show","dev",f"p{i}"))
    return any(row["scope"]=="link" and not row.get("tentative") and not row.get("dadfailed")
               for dev in detail for row in dev["addr_info"])


def reachable(i,target,port,expect):
    wait_for(lambda:peer_ready(i),f"p{i} DAD")
    with socket.socket(socket.AF_INET6,socket.SOCK_DGRAM) as receiver:
        receiver.bind(("::",port))
        receiver.settimeout(1.2 if expect else .35)
        sender=("import socket,sys; s=socket.socket(socket.AF_INET6,socket.SOCK_DGRAM);"
                "s.sendto(b'lan-qa',(sys.argv[1],int(sys.argv[2]),0,socket.if_nametoindex(sys.argv[3])))")
        peer(i,sys.executable,"-IB","-c",sender,target,str(port),f"p{i}")
        try:
            received=receiver.recv(12)==b"lan-qa"
        except TimeoutError:
            received=False
        must(received==expect, f"unexpected UDP result {i}/{port}")


def ready():
    return lan.status()["state"]=="ready"


def activate(name):
    must(lan.command(dict(action="enable",lan=name))["ok"])
    wait_for(ready,name+" DAD")
    state=lan.status()
    must(state["lan"]==name and ipaddress.IPv6Address(state["address"]).is_link_local)
    return state["address"]


def disable(name):
    must(lan.command(dict(action="disable",lan=name))["state"]=="off")
    must(lan.inspect(None) is None and not lan.JOURNAL.exists())


def try_rejected(fn, errors, code):
    try:
        fn()
    except errors as exc:
        must(str(exc)==code,"unexpected failure class")
    else:
        raise RuntimeError("missing refusal")


def test_ports():
    # Only substitute the hardware device link absent on veth. Carrier,
    # interface index, sysctls, routing, nftables and traffic are real Linux.
    real=lan.SYS
    facade=Path("/run/identity")
    for name in ("eth0","eth1"):
        base=facade/name
        base.mkdir(parents=True)
        info=json.loads(ip("-j","-d","link","show",name))[0]
        must(info["linkinfo"]["info_kind"]=="veth")
        for field in ("carrier","ifindex"):
            (base/field).symlink_to(real/name/field)
        (base/"device").symlink_to(real/name)
    lan.SYS=facade
    try:
        for i in (0,1):
            name=f"eth{i}"
            old=flags("all","default","eth0","eth1")
            address=activate(name)
            mp.validate_lan(name,facade)
            reachable(i,address,5540,True)
            reachable(i,address,9999,False)
            must(lan.number(lan.CONF/f"eth{1-i}"/"disable_ipv6")==1)
            try_rejected(lambda:activate(f"eth{1-i}"),ValueError,"conflict")
            before=lan.JOURNAL.read_bytes()
            link(i,False)
            wait_for(lambda:lan.status()["state"]=="waiting",name+" link loss",6)
            must(lan.reconcile() and before==lan.JOURNAL.read_bytes())
            link(i,True)
            wait_for(ready,name+" reconnect")
            must(before==lan.JOURNAL.read_bytes())
            reachable(i,lan.status()["address"],5353,True)
            disable(name)
            must(old==flags(*old))
            print("DIRECT_LINK_RECOVERY_OK",name,flush=True)
    finally:
        lan.SYS=real


def bridge():
    return eth.Bridge(eth=eth.Ethernet(),supported=lambda:True,reserved=lambda:False)


def apply(owner,action):
    must(owner.submit({"bridge":action})["ok"])
    try:
        with mp.guard():
            raise RuntimeError("topology lock unexpectedly available")
    except BlockingIOError:
        pass
    time.sleep(.6)
    owner.tick()
    must(owner.state==("bridge" if action=="apply" else "separate"),"bridge transition")


def forwarding():
    for i in (0,1):
        path=Path(f"/sys/class/net/eth{i}/brport/state")
        if not path.is_file() or lan.number(path)!=3:
            return False
    return True


def ctl(i,request):
    # Synthetic datasets stay in private RAM. Never include their value in
    # argv, a log or a subprocess error.
    response=b""
    with socket.socket(socket.AF_UNIX) as c:
        c.settimeout(14)
        c.connect(f"/run/openthread-wpan{i}.sock")
        c.sendall(request.encode("ascii")+b"\n")
        while True:
            block=c.recv(4096)
            must(block and len(response)<65536,"OpenThread CLI response")
            response+=block
            lines=[line.strip().removeprefix("> ").strip() for line in response.decode("ascii","replace").splitlines()]
            must(not any(line.startswith("Error ") for line in lines),"CLI refused")
            if "Done" in lines:
                return [line for line in lines if line not in ("",request,">","Done")]


def real_ot():
    # Use the exact ot-daemon build with upstream RCP simulation over PTYs.
    uid="0"*15+"1"
    profile=dict(id=uid,serial="/dev/serial/by-id/usb-lab",lan="br-sa",flow=False,baud=115200)
    record=Path("/run/ot-profile.json")
    lan.private(record,profile)
    active=Path("/run/qa-generation")
    active.write_text("1")
    def argv(i):
        state=Path(f"/run/ot{i}")
        state.mkdir(mode=0o700,exist_ok=True)
        return ["/mnt/ot-daemon","-I",f"wpan{i}","-B","br-sa","--data-path",str(state),
                f"spinel+hdlc+forkpty:///mnt/ot-rcp?forkpty-arg={i+1}"]
    def start_owner():
        proc=subprocess.Popen([sys.executable,"-IBu",str(HERE/"lan_lab.py"),"--radio-fixture"],
                              stdin=subprocess.DEVNULL)
        return proc
    def wait_agent(i,proc):
        def exists():
            must(proc.poll() is None,"daemon ended early")
            return Path(f"/run/openthread-wpan{i}.sock").is_socket() and Path(f"/sys/class/net/wpan{i}").is_dir()
        wait_for(exists,f"wpan{i} socket")
        if i==0:
            marker=mp.RUNTIME/"tunnel-ready"
            wait_for(marker.is_file,"verified tunnel",8)
            state=marker.lstat()
            must(stat.S_ISREG(state.st_mode) and state.st_uid==0 and
                 state.st_gid==grp.getgrnam("sa02m-radio").gr_gid and
                 stat.S_IMODE(state.st_mode)==0o640 and
                 marker.read_text()==str(socket.if_nametoindex("wpan0")),"bad tunnel marker")
        must(any("OPENTHREAD/48b630210ceb; POSIX;" in l for l in ctl(i,"version")),"wrong host version")
        must(any("OPENTHREAD/48b630210ceb; SIMULATION;" in l for l in ctl(i,"rcp version")),"wrong RCP version")
    if sys.argv[1:]==["--radio-fixture"]:
        raise RuntimeError("internal fixture called as top-level")
    leader=argv(0)
    (Path("/run")/"leader.json").write_text(json.dumps(leader))
    first=start_owner()
    second=None
    try:
        wait_agent(0,first)
        for cmd in ("dataset init new","dataset channel 15","dataset networkname SA-IP6-QA",
                    "dataset commit active","ifconfig up","thread start"):
            ctl(0,cmd)
        wait_for(lambda:"leader" in ctl(0,"state"),"Thread leader",28)
        print("THREAD_REAL_LEADER br-sa SIM_RCP",flush=True)
        second=subprocess.Popen(argv(1),stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        wait_agent(1,second)
        host.tunnel_ipv6(second,"wpan1")
        ctl(1,"ifconfig up")
        must(any(any("SA-IP6-QA" in line for line in ctl(1,"discover")) for _ in range(4)),"no thread discovery")
        dataset,=ctl(0,"dataset active -x")
        must(re.fullmatch(r"[a-fA-F0-9]{32,508}",dataset),"bad synthetic dataset")
        ctl(1,"dataset set active "+dataset)
        del dataset
        ctl(1,"thread start")
        wait_for(lambda: bool({"child","router"}.intersection(ctl(1,"state"))),"Thread attach",36)
        for i in (0,1):
            print("THREAD_ATTACHMENT",i,ctl(i,"state"),flags(f"wpan{i}"),len(ctl(i,"neighbor table")),flush=True)
        time.sleep(2)
        for i in (1,0):
            print("TUN_ADDRS",i,[(a.is_link_local,fl) for a,fl in lan.ip6(f"wpan{i}")],flush=True)
            addr,=ctl(1-i,"ipaddr linklocal")
            must(ipaddress.IPv6Address(addr).is_link_local)
            for attempt in range(3):
                reply=ctl(i,"ping "+addr)
                counts=[s[:70] for s in reply if "packets transmitted" in s]
                print("THREAD_PING",i,attempt,counts,flush=True)
                if any("1 packets received" in line for line in counts):break
                time.sleep(.5)
            else:raise RuntimeError("Thread ping failed")
        print("THREAD_REAL_ATTACH_PING_BOTH_DIRECTIONS",flush=True)
        ctl(1,"thread stop")
        host.terminate(second)
        second=None
        active.write_text("2")
        must(first.wait(timeout=15)==0,"USB generation loss not detected")
        wait_for(lambda:not Path("/sys/class/net/wpan0").exists(),"wpan0 held")
        must(not host.OT_SOCKET.exists(),"stale socket")
        active.write_text("1")
        first=start_owner()
        wait_agent(0,first)
        must("SA-IP6-QA" in ctl(0,"networkname"),"lost Thread dataset")
        print("THREAD_HOTPLUG_PRESERVED_DATASET",flush=True)
    finally:
        for proc in (first,second):
            if proc is not None:host.terminate(proc)


def run_fixture():
    # The supervisor sees fixture USB descriptors only. It can start just the
    # verified binaries bundled with this lab, never a configurable executable.
    import network
    root=Path("/run")
    profile=mp.document(root/"ot-profile.json")
    mp.RUNTIME.mkdir(mode=0o750,exist_ok=True)
    args=json.loads((root/"leader.json").read_text())
    must(args==["/mnt/ot-daemon","-I","wpan0","-B","br-sa","--data-path","/run/ot0",
                "spinel+hdlc+forkpty:///mnt/ot-rcp?forkpty-arg=1"])
    def scan():
        return [dict(id=profile["id"],generation=(root/"qa-generation").read_text())]
    network.stable_port=lambda _:profile["serial"]
    host.PROFILE=root/"ot-profile.json"
    try:
        host.supervise(profile,dict(id=profile["id"],generation="1"),args,scan)
    except ValueError as exc:
        must(str(exc)=="identity" and scan()[0]["generation"]=="2","unexpected stop")


def run():
    isolated()
    os.umask(0o077)
    lan.monitor=lambda:None  # this lab has no access to the system bus
    Path("/run/sa02m-pmg24.lock").touch(mode=0o644)
    Path("/var/lib/sa02m-wifi5").mkdir(mode=0o700)
    ip("link","set","lo","up")
    initial=flags("all","default")
    for key in ("all","default"):
        (lan.CONF/key/"disable_ipv6").write_text("1")
    for i in (0,1):
        nic=f"eth{i}"
        other=f"p{i}"
        ip("netns","add",other)
        ip("link","add",nic,"type","veth","peer","name",other)
        ip("link","set",other,"netns",other)
        ip("link","set",nic,"up")
        ip("addr","add",f"192.168.{57+i}.1/24","dev",nic)
        (Path("/etc/network/interfaces.d")/(nic+".conf")).write_text(f"auto {nic}\niface {nic} inet static\n")
        link(i,True)
        peer(i,"/bin/sh","-c",f"echo 0 >/proc/sys/net/ipv6/conf/{other}/disable_ipv6")
    ip("route","add","default","via","192.168.57.254","dev","eth0","metric","123")
    reference=ip("-4","route","show")
    owner=bridge()
    with mp.guard():
        try_rejected(lambda:owner.submit({"bridge":"apply"}),eth.Refusal,"busy")
    test_ports()
    apply(owner,"apply")
    wait_for(forwarding,"STP")
    before=flags("all","default","eth0","eth1")
    address=activate("br-sa")
    mp.validate_lan("br-sa")
    try_rejected(lambda:owner.submit({"bridge":"separate"}),eth.Refusal,"busy")
    for i in (0,1):
        for p in (5540,5353,9999,22):
            reachable(i,address,p,p in (5540,5353))
    print("BRIDGE_DUAL_FIREWALL_OK",flush=True)
    # Simulate the volatile-state loss of a cold boot. Preserve both exact
    # persisted plans while restoring the original simulated NICs from scratch.
    saved=owner.intent.read_bytes(),lan.PROFILE.read_bytes()
    disable("br-sa")
    apply(owner,"separate")
    must(ip("-4","route","show")==reference)
    owner.intent.write_bytes(saved[0])
    lan.PROFILE.write_bytes(saved[1])
    must(lan.reconcile() and not lan.JOURNAL.exists())
    must(lan.status()["state"]=="waiting")
    owner=bridge()
    must(owner.state=="bridge")
    wait_for(forwarding,"STP cold")
    lan.reconcile()
    wait_for(ready,"IPv6 cold")
    must(saved==(owner.intent.read_bytes(),lan.PROFILE.read_bytes()))
    print("COLD_INTENT_RESTORED",flush=True)
    for i in (0,1):link(i,False)
    wait_for(lambda:lan.status()["state"]=="waiting","no-carrier bridge",8)
    must(lan.reconcile())
    for i in (0,1):link(i,True)
    wait_for(forwarding,"STP reopen")
    wait_for(ready,"IPv6 restored")
    for i in (0,1):reachable(i,lan.status()["address"],5540,True)
    print("BRIDGE_LINK_RECOVERY_OK",flush=True)
    lan.nft("delete","table","ip6",lan.TABLE)
    must(lan.reconcile())
    wait_for(ready,"firewall recovery")
    reachable(0,lan.status()["address"],9999,False)
    print("FILTER_RECREATED_OK",flush=True)
    if (HERE/"ot-daemon").exists():
        must(Path("/dev/net/tun").is_char_device() and Path("/dev/ptmx").is_char_device())
        real_ot()
    else:
        print("LAN_ONLY_NO_RCP",flush=True)
    disable("br-sa")
    must(before==flags(*before))
    apply(owner,"separate")
    must(ip("-4","route","show")==reference)
    must(not command(lan.NFT,"list","tables").strip())
    for key,value in initial.items():
        (lan.CONF/key/"disable_ipv6").write_text(value)
    print("ARM_LAN_INTEGRATION_OK",flush=True)


if __name__=="__main__":
    if sys.argv[1:]==["--radio-fixture"]:
        isolated(running=True)
        run_fixture()
    else:
        must(len(sys.argv)==1)
        run()
