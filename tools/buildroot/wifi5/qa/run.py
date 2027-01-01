#!/usr/bin/env python3
"""Run a disconnected Ubuntu ARMv7 Wi-Fi and IPv4 forwarding test under QEMU."""
import argparse
import io
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile

QA = Path(__file__).resolve().parent
sys.path[:0] = [str(QA.parent),str(QA.parents[3]/"opt/sa02m-wifi5")]
import linux
from build import IMAGE, QA_DTB, VOLUME, verify_kernel
from install import HERE, RELEASES, check_profile, manifest, require, sha

RUNTIME_IMAGE = "sha256:24e9690dde33d5c6284f949af8cf24050d623bae949fad84d1add1d6f981c324"


def runtime(folder, kind):
    pins = "debs.sha256" if kind == "deb" else kind+".sha256"
    name = "runtime.tar" if kind == "deb" else kind+".tar"
    path = folder/name
    if not path.exists():
        with tempfile.NamedTemporaryFile(dir=folder) as tmp:
            subprocess.run(["docker","run","--rm","--user","0","--hostname","localhost",
                            "--platform","linux/arm64","--cpus=1","--memory=950m",
                            "--tmpfs","/result:size=320m","--tmpfs","/var/lib/apt/lists:size=460m",
                            "-v", str(QA)+":/inputs:ro",RUNTIME_IMAGE, "bash",
                            "/inputs/runtime.sh", kind, pins],stdout=tmp,check=True)
            os.link(tmp.name,path)
    require(sha(path)==manifest(QA/"runtime.sha256")[name],"untrusted or stale ARM fixture archive")
    with tarfile.open(path,mode="r:") as tf:
        require(tf.extractfile(kind+".sha256").read()==(QA/pins).read_bytes(), "wrong ARM fixture lock")
    return path


def stage(stream, simulation, archives, security):
    # Generated test credentials exist only in this disposable initramfs.
    # No current WLAN is read. No dynamic USB passthrough or host networking.
    with tarfile.open(fileobj=stream,mode="w") as t:
        for f in [*archives,QA/"modes",QA/"dual",QA/"bridge",QA/"netprobe.c",simulation,QA/"init"]:
            t.add(f,arcname=f.name)
        def write(name,text):
            data=text.encode() if isinstance(text,str) else text
            info=tarfile.TarInfo(name)
            info.mode=0o600
            info.size=len(data)
            t.addfile(info,io.BytesIO(data))
        phrase=secrets.token_hex(18)
        ssid="SA-test-5"
        profile=linux.config(dict(adapter="a"*16,ssid=ssid,bssid="",security=security,
                                passphrase=phrase,target_ip="10.91.2.4",target_port=8883,
                                enabled=True),[5180,5200])
        write("station.conf",profile)
        device={"id":"a"*16,"iface":"wlan0"}
        write("client.nft",linux.fence(device,"10.91.2.4",8883))
        write("local.nft",linux.internet_fence(device))
        write("gateway.nft",linux.internet_fence(device,lan="eth1",cidr="192.168.57.0/24"))
        first=dict(iface="eth0",cidr="192.168.56.0/24")
        second=dict(iface="eth1",cidr="192.168.57.0/24")
        write("eth0.nft",linux.internet_fence(device,selected=[first]))
        write("eth1.nft",linux.internet_fence(device,selected=[second]))
        write("both.nft",linux.internet_fence(device,selected=[first,second]))
        bridge=dict(iface="br-sa",cidr="192.168.57.0/24")
        write("bridge.nft",linux.internet_fence(device,selected=[bridge]))
        write("table",linux.table(device)+"\n")
        for slot,band,channel in [(1,"a",36),(2,"g",1)]:
            mode="WPA-PSK" if security=="wpa2" else "SAE"
            pmf=1 if security=="wpa2" else 2
            write(f"ap{slot}.conf",
                  f"interface=wlan{slot}\ndriver=nl80211\nctrl_interface=/run/ap{slot}\n"
                  f"ssid={ssid}\ncountry_code=RU\nhw_mode={band}\nchannel={channel}\n"
                  f"wpa=2\nwpa_key_mgmt={mode}\nrsn_pairwise=CCMP\nieee80211w={pmf}\n"
                  f"sae_pwe=2\nwpa_passphrase={phrase}\n")


def prepare_dtb(dtb,guest):
    # QEMU bpim2u has no hardware randomness. Supply a fresh boot seed in a
    # private, throwaway DTB. Keep the seed out of command lines and logs.
    require(sha(dtb)==QA_DTB, "invalid guest DTB")
    shutil.copyfile(dtb,guest)
    marker=bytes(range(64))
    subprocess.run(["fdtput","-p","-t","bx",str(guest),"/chosen","rng-seed",
                    *(f"{v:02x}" for v in marker)], check=True)
    data=guest.read_bytes()
    require(data.count(marker)==1,"ambiguous boot placeholder")
    guest.write_bytes(data.replace(marker,os.urandom(len(marker))))


def check_log(lines,key,security):
    require(not any("WIFI_GUEST_FAILED" in line or "Kernel panic" in line for line in lines),
            "guest boot or runtime failed")
    for value in ("KERNEL "+RELEASES[key], "WIFI_GUEST_OK", "THREE_SIM_RADIOS",
                  "GENERATED_CLIENT_FENCE_OK", "SAME_SSID_2412_VISIBLE",
                  "NO_IPV4_MULTIPLE_TABLES", "PING_5GHZ_OK", "RECONNECT_5GHZ_OK",
                  "SELF_ONLY_PASS", "SELECTED_LAN_NAT_PASS", "OTHER_LAN_DENIED",
                  "UPLINK_TCP_INPUT_DENIED", "ARP_OK", "DHCP_PORTS_OK",
                  "ONLINK_32_OK", "GATEWAY_DEFAULT_ACTIVE", "ETHERNET_PREFERRED", "PRIVATE_WAN_DENIED",
                  "UNSOLICITED_DENIED", "CLOSED_AFTER_LOSS", "EXPLICIT_REENABLE_OK",
                  "ETHERNET_DEFAULT_INTACT","FLUSH_PASSIVE_OK","PASSIVE_SCAN_5180_OK"):
        require(lines.count(value)==1, value)
    for name in ("BRIDGE_L2_OK local", "BRIDGE_L2_OK gateway", "BRIDGE_NAT_PASS",
                 "BRIDGE_L2_OK restored", "BRIDGE_ALL_OK"):
        require(lines.count(name)==1, "missing bridge check: " + name)
    require(lines.count("NO_24_FALLBACK")==2, "fallback")
    require(lines.count("freq=5180")==2 and lines.count("pairwise_cipher=CCMP")==2, "frequency or cipher")
    require(lines.count("key_mgmt="+("SAE" if security=="sae" else "WPA2-PSK"))==2, "mode mismatch")
    require(lines.count("TCP_OK")==4, "missing TCP result")
    require(lines.count("DUAL_MATRIX_OK")==1 and lines.count("LISTENER_CONFIRMED")==2,
            "two isolated Ethernet client fixtures")
    for a,b in ((0,0),(1,0),(0,1),(1,1)):
        require(lines.count(f"DUAL_TCP_OK eth0={a} eth1={b} between=blocked")==1,
                f"expected isolated LAN state {a}/{b}")
    for name in ("eth0","eth1"):
        require(lines.count("DUAL_STREAM_SURVIVED "+name)==1, "lost stream on "+name)
    require(sum(s.startswith("TCP_BURST_OK count=32 bytes=262144 guest_ms=")
                for s in lines)==1,"missing TCP stress")
    require(sum("3 packets transmitted, 3 packets received, 0% packet loss" in line
                for line in lines)==2,"missing ICMP exchange")
    require(any("masquerade" in x and "counter packets " in x for x in lines), "no source NAT")
    frequencies=linux.channels("\n".join(lines))
    require(frequencies==[5180,5200],"real iw phy syntax")
    start,stop=lines.index("BEGIN_BSS"),lines.index("END_BSS")
    networks=linux.networks("\n".join(lines[start+1:stop]),frequencies)
    require(len(networks)==1 and networks[0]["freq"]==5180 and
            networks[0]["ssid"]=="SA-test-5" and networks[0]["security"]==security,
            "real iw BSS syntax or mixed-band cache")


def stage_switch(stream, archives):
    app=QA.parents[3]/"opt/sa02m-wifi5"
    with tarfile.open(fileobj=stream,mode="w") as t:
        for f in [*archives, QA/"switch.py", QA/"switch-init",
                  *(app/file for file in ("linux.py","model.py","etherlink.py","service.py"))]:
            t.add(f,arcname=f.name)


def check_switch(lines,key):
    for marker in ("KERNEL "+RELEASES[key], "SINGLE_APPLY_OK", "PROCESS_RESTART_OK",
                   "SEPARATE_OK", "ROLLBACK_OK", "SWITCH_GUEST_OK"):
        require(lines.count(marker)==1, "missing guest marker: "+marker)
    require(not any("GUEST_FAILED" in line or "Kernel panic" in line or "Traceback" in line
                    for line in lines), "guest failed")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("key",choices=tuple(RELEASES))
    parser.add_argument("kernel",type=Path)
    parser.add_argument("modules",type=Path)
    parser.add_argument("dtb",type=Path)
    parser.add_argument("cache",type=Path)
    parser.add_argument("result",type=Path)
    parser.add_argument("--security",choices=("wpa2","sae"),default="wpa2")
    parser.add_argument("--switch", action="store_true",
                        help="Test the production 2ETH bridge controller in a separate ARM guest")
    args=parser.parse_args()
    verify_kernel(args.kernel,args.key)
    check_profile(args.modules,args.key,HERE)
    sim=args.modules/"qa/mac80211_hwsim.ko"
    require(sha(sim)==manifest(HERE/(args.key+".qa.sha256"))["qa/mac80211_hwsim.ko"],"simulator hash")
    require(not args.result.exists() and not args.result.is_symlink(), "new log required")
    args.cache.mkdir(parents=True,exist_ok=True)
    deps=[runtime(args.cache,item) for item in ("deb","nft")]
    if args.switch:
        deps.append(runtime(args.cache,"dhcp"))
    with tempfile.TemporaryDirectory(dir=args.result.parent) as tmp:
        dtb=Path(tmp)/"guest.dtb"
        init=Path(tmp)/"guest.cpio.gz"
        prepare_dtb(args.dtb,dtb)
        with tempfile.TemporaryFile(dir=tmp) as src,init.open('wb') as out:
            if args.switch:
                stage_switch(src,deps)
            else:
                stage(src,sim,deps,args.security)
            src.seek(0)
            subprocess.run(["docker","run","--rm","-i","--network","none","--platform","linux/amd64",
                            "--memory=510m" if args.switch else "--memory=290m","--tmpfs",
                            "/trial:size=342m,exec" if args.switch else "/trial:size=160m,exec","--cpus=1.4",
                            "-v",VOLUME+":/work:ro","-v",str(QA)+":/inputs:ro",IMAGE,
                            "bash","/inputs/build.sh"],stdin=src,stdout=out,check=True)
        with args.result.open('xb') as log:
            subprocess.run(["qemu-system-arm","-machine","bpim2u","-smp","4","-m","1024M",
                            "-nic","none","-display","none","-monitor","none","-serial","stdio",
                            "-no-reboot","-kernel",str(args.kernel/"zImage"),"-dtb",str(dtb),
                            "-initrd",str(init),"-append",
                            "console=ttyS0,115200 earlyprintk panic=1 rdinit=/init loglevel=3 "
                            "mem=512M maxcpus=1 cma=8M "
                            "initcall_blacklist=sunxi_sid_driver_init,sun8i_ce_driver_init sa_wifi_lab=1"],
                           timeout=180,stdout=log,stderr=subprocess.STDOUT,check=True)
    lines=args.result.read_text(errors="replace").splitlines()
    if args.switch:
        check_switch(lines,args.key)
        print("PASS",args.key,"2ETH apply, STP, restart, separate, rollback")
        return
    check_log(lines,args.key,args.security)
    print("PASS",args.key,args.security,"5180 MHz, TCP/ICMP, NAT policy, reconnect")


if __name__=="__main__":
    main()
