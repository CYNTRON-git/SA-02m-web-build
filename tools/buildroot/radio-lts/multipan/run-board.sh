#!/bin/bash
# Run in a trusted copy made by prepare_lab.py. No service or network reconfiguration on the host.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
cd "$(dirname "$0")"
kit=$(pwd -P)
test "$(id -u)" = 0
[[ "$kit" =~ ^/var/tmp/sa-[A-Za-z0-9_./-]+$ ]]
test "$(stat -c %u "$kit")" = 0
test -z "$(find "$kit" -maxdepth 1 \( ! -user root -o -type l -o -perm /022 \) -print -quit)"
test "$(uname -m)" = armv7l
case "$(uname -r)" in 6.1.193-rt72-sa02m-radio2|6.1.193-sa02m-radio2-smp) ;; *) exit 1;;esac
sha256sum --quiet --strict -c LAB.sha256
test "$(awk '/MemAvailable:/{print $2}' /proc/meminfo)" -ge 110000
test -d /etc/network/interfaces.d
check_state() {
  { sha256sum /etc/network/interfaces.d/{eth0,eth1}.conf /etc/sa02m_hw_variant.conf /etc/sa02m_serial_profile.conf
    ip -4 route show |LC_ALL=C sort
    for name in default all eth0 eth1; do
      for key in disable_ipv6 accept_ra autoconf router_solicitations accept_redirects; do
        cat "/proc/sys/net/ipv6/conf/$name/$key"
      done
    done
  } |sha256sum
}
before=$(check_state)
tun=()
if [ -x ot-daemon ];then
  test -c /dev/net/tun && test "$(stat -c '%t:%T' /dev/net/tun)" = a:c8 || exit 1
  tun=(-p BindPaths=/dev/net/tun -p 'DeviceAllow=/dev/net/tun rw')
fi
check_after() {
  local rc=$?
  trap - EXIT
  if [ "$(check_state)" != "$before" ]; then echo "LAB_HOST_CHANGED" >&2; exit 1;fi
  echo "LAB_HOST_UNCHANGED"
  exit "$rc"
}
trap check_after EXIT
systemd-run --unit="sa-lan-private-qa-$$" --wait --collect --pipe --quiet \
  -p PrivateNetwork=yes -p PrivateDevices=yes -p PrivateTmp=yes -p PrivateMounts=yes \
  -p ProtectHome=yes -p ProtectControlGroups=yes -p ProtectKernelModules=yes \
  -p NoNewPrivileges=yes -p LimitCORE=0 -p MemorySwapMax=0 -p MemoryMax=84M -p CPUQuota=80% \
  -p TasksMax=32 -p Nice=12 -p RuntimeMaxSec=360 -p KillMode=control-group \
  -p "BindReadOnlyPaths=$kit:/mnt" "${tun[@]}" /bin/bash /mnt/private.sh
