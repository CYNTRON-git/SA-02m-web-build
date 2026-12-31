#!/bin/bash
# Boot an exact zImage with only a software TAP. Never attach a host interface.
set -euo pipefail
kernel=${1:?zImage}
tree=${2:?bpim2u dtb}
initrd=${3:?test cpio.gz}
log=${4:?new log}
mode=${5:-smoke}
ram=${6:-512}
case "$ram" in 512|1024) ;; *) exit 2 ;; esac
case "$mode" in smoke) extra="" ;; lamp) extra="sa_lab_fixture=1" ;; *) exit 2 ;; esac
test ! -e "$log" && test ! -L "$log" || exit 1
ulimit -c 0
timer="timeout"
if command -v gtimeout >/dev/null; then timer="gtimeout"; fi
"$timer" 440 qemu-system-arm -machine bpim2u -smp 4 -m 1024M -nic none -display none \
    -monitor none -serial stdio -no-reboot -kernel "$kernel" -dtb "$tree" -initrd "$initrd" \
    -append "console=ttyS0,115200 earlyprintk earlycon=uart8250,mmio32,0x01c28000 panic=1 rdinit=/init loglevel=4 cma=8M mem=${ram}M sa_lab_epoch=$(date -u +%s) $extra" \
    >"$log" 2>&1
for check in 'IPv4, IPv6 multicast interface PASS' 'OHF API 15 listening' 'Matter Server start_listening PASS' 'Node exit status 0' 'MATTER_QEMU_OK'; do
    grep -F "$check" "$log"
done
if [[ "$mode" == lamp ]]; then
    for check in 'Isolated mDNS discovery PASS' 'Virtual commissioning PASS' 'Real Matter On readback PASS'; do
        grep -F "$check" "$log"
    done
fi
