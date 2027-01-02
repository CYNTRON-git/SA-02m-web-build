#!/bin/bash
# Exercise the exact systemd tunable exception on a daemon-owned private tun.
# Run alongside the staged probe sources. No actuation of the hardware.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
cd "$(dirname "$0")"
stage=$(pwd -P)
test "$(id -u)" = 0
[[ "$stage" =~ ^/var/tmp/sa-[A-Za-z0-9_./-]+$ ]]
test "$(stat -c %u "$stage")" = 0
test -z "$(find "$stage" -maxdepth 1 \( ! -user root -o -type l -o -perm /022 \) -print -quit)"
sha256sum --quiet --strict -c LAB.sha256
test -c /dev/net/tun && test "$(stat -c '%t:%T' /dev/net/tun)" = a:c8 || exit 1
# The service itself has no CAP_SYS_PTRACE. Authenticate both source
# namespaces here before PID 1 starts the private test process.
host_net=$(readlink /proc/1/ns/net)
host_mnt=$(readlink /proc/1/ns/mnt)
test -n "$host_net"
test -n "$host_mnt"
test "$host_net" = "$(readlink /proc/self/ns/net)"
test "$host_mnt" = "$(readlink /proc/self/ns/mnt)"
systemd-run --setenv="SA_QA_NET=$host_net" --setenv="SA_QA_MNT=$host_mnt" --unit="sa-tun-sandbox-qa-$$" --wait --collect --pipe --quiet \
  -p PrivateNetwork=yes -p PrivateDevices=yes -p PrivateTmp=yes -p PrivateMounts=yes \
  -p ProtectHome=yes -p ProtectControlGroups=yes -p ProtectKernelModules=yes \
  -p ProtectSystem=strict -p ProtectKernelTunables=yes -p NoNewPrivileges=yes \
  -p 'ReadWritePaths=/run /proc/sys/net/ipv6/conf' \
  -p 'ReadOnlyPaths=/proc/sys/net/ipv6/conf/all /proc/sys/net/ipv6/conf/default /proc/sys/net/ipv6/conf/lo -/proc/sys/net/ipv6/conf/eth0 -/proc/sys/net/ipv6/conf/eth1 -/proc/sys/net/ipv6/conf/br-sa' \
  -p 'CapabilityBoundingSet=CAP_NET_ADMIN CAP_NET_RAW CAP_DAC_OVERRIDE' \
  -p 'RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK AF_PACKET' \
  -p LimitCORE=0 -p MemorySwapMax=0 -p MemoryMax=48M -p CPUQuota=70% \
  -p TasksMax=12 -p Nice=12 -p RuntimeMaxSec=30 -p KillMode=control-group \
  -p "BindReadOnlyPaths=$stage:/mnt" -p BindPaths=/dev/net/tun -p 'DeviceAllow=/dev/net/tun rw' \
  /usr/bin/python3.12 -IBu - <<'PY'
import os,fcntl,struct,socket,sys,re
from pathlib import Path
assert __debug__ and os.geteuid()==0
assert set(os.listdir("/sys/class/net"))=={"lo"}
for kind in ("net","mnt"):
    host=os.environ["SA_QA_"+kind.upper()]
    assert re.fullmatch(kind+r":\[[1-9][0-9]*\]",host)
    current=os.readlink("/proc/self/ns/"+kind)
    assert re.fullmatch(kind+r":\[[1-9][0-9]*\]",current) and current!=host
assert not os.path.exists("/dev/mmcblk2") and not os.path.exists("/dev/ttyS0")
sys.path.insert(0,"/mnt")
from multipan_host import tunnel_ipv6
class Owner:
    pid=os.getpid()
    @staticmethod
    def poll():
        return None
base=Path("/proc/sys/net/ipv6/conf")
def read():
    return [(base/k/"disable_ipv6").read_text() for k in ("all","default","lo")]
previous=read()
for fixed in ("all","default","lo"):
    assert os.statvfs(base/fixed).f_flag & os.ST_RDONLY
with open("/dev/net/tun","r+b",buffering=0) as dev:
    fcntl.ioctl(dev,0x400454ca,struct.pack("16sH",b"wpan0",0x1001))
    index=socket.if_nametoindex("wpan0")
    flag=base/"wpan0"/"disable_ipv6"
    assert not os.statvfs(flag).f_flag & os.ST_RDONLY
    if flag.read_text().strip()=="0":
        flag.write_text("1\n")
    assert tunnel_ipv6(Owner())==index
    assert flag.read_text().strip()=="0"
assert read()==previous and not (base/"wpan0").exists()
print("TUN_OWNER_WRITABLE_OTHERS_READ_ONLY")
PY
