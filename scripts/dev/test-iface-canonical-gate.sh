#!/bin/bash
# ═══════════════════════════════════════════════════════════════════════════
# comment-mutation-proof-exempt: behavioural harness - every guarantee is asserted by RUNNING the shipped code in a sandbox (files written, shim invocations, exit codes), so a commented-out line changes the measured behaviour instead of hiding behind a needle grep; its source-text greps are extraction/retarget sanity guards on its own scratch copy, which abort the run when the shipped block moves.
# test-iface-canonical-gate.sh — regression test for the rename script's
# per-device udev-initialized gate
# (etc/sa02m-iface-canonical.sh canonicalize_pair; contract §1.0).
#
# Why this exists: the failure mode of this code is "the board comes up
# unreachable on an unconfigured end0" — the 8D 2026-07-29 boot-0 class — and
# the systemd/udev timing that provokes it cannot be enumerated by rebooting a
# bench board. This test drives the shipped wait/gate/fallback state machine
# against a sandboxed /sys/class/net + /run/udev/data pair, including the
# exact boot-0 sequence (kernel-named eth0 that udev later renames to end0)
# and the degraded orderings a healthy board cannot produce.
#
# Method: extract the SHIPPED functions (everything above the main marker) and
# retarget ONLY the two roots SYS_NET / UDEV_DB (the deliberate seam) into a
# scratch tree; `ip` is a PATH shim (rename = mv of the sysfs dir).
#
# Run: bash scripts/dev/test-iface-canonical-gate.sh  (stdlib bash only, no deps)
# ═══════════════════════════════════════════════════════════════════════════
set -u
cd "$(dirname "${BASH_SOURCE[0]}")/../.." || exit 1

SRC=etc/sa02m-iface-canonical.sh
T=$(mktemp -d) || exit 1
trap 'rm -rf "$T"' EXIT
ND="$T/net"; UD="$T/udev"; BIN="$T/bin"
mkdir -p "$ND" "$UD" "$BIN"

fails=0
ok()  { printf 'ok    %s\n' "$1"; }
bad() { printf 'FAIL  %s\n' "$1"; fails=$((fails + 1)); }

sed -e '/^# ── main/,$d' -e "s@/etc/sa02m_network.conf@$T/network.conf@g" "$SRC" > "$T/fn.sh"
if ! grep -q '^udev_initialized() {' "$T/fn.sh" \
   || ! grep -q '^canonicalize_pair() {' "$T/fn.sh"; then
    echo "FAIL  could not extract the gate functions from $SRC (did the main marker move?)"
    exit 1
fi
# shellcheck disable=SC1090
. "$T/fn.sh"

# The §5.1 seam — the ONLY retarget — plus test-local log/state homes.
SYS_NET="$ND"; UDEV_DB="$UD"; MAC_CONFIG="$T/mac.conf"; MAC_LOCK_DIR="$T"; SA02M_SID_NVMEM="$T/sid"
unset SA02M_MAC_ETH0 SA02M_MAC_ETH1 IF_HWADDRESS
printf '#!/bin/sh\ncat "%s" 2>/dev/null\n' "$T/ifquery.response" > "$BIN/ifquery"
chmod +x "$BIN/ifquery"
LOG_FILE="$T/gate.log"; RENAMED_STATE="$T/renamed"; LIVE_MODE=0

# `ip` PATH shim: rename moves the sysfs dir; link show reports no altnames;
# every call is journaled so ordering assertions (down before up-restore) hold.
cat > "$BIN/ip" <<SHIM
#!/bin/bash
printf '%s\n' "\$*" >> "$T/ip-calls.log"
case "\$*" in
    "-d link show"*)          exit 0 ;;
    "link property del"*)     exit 0 ;;
    "link set dev "*" down")  printf '0x1002\n' > "$ND/\$4/flags"; exit 0 ;;
    "link set dev "*" up")    printf '0x1003\n' > "$ND/\$4/flags"; exit 0 ;;
    "link set dev "*" address "*)
        [ "\${IP_SHIM_FAIL_MAC:-0}" = 0 ] || exit 2
        printf '%s\n' "\$6" > "$ND/\$4/address"; exit 0 ;;
    "link set dev "*" name "*)
        if [ "\${IP_SHIM_FAIL_RENAME:-0}" = "1" ]; then
            echo "RTNETLINK answers: Device or resource busy" >&2
            exit 2
        fi
        mv "$ND/\$4" "$ND/\$6" ;;
    *) exit 0 ;;
esac
SHIM
chmod +x "$BIN/ip"
PATH="$BIN:$PATH"

mk_dev()  { mkdir -p "$ND/$1"; printf '%s\n' "$2" > "$ND/$1/ifindex"; printf '%s\n' "${3:-0x1002}" > "$ND/$1/flags"; }
mk_init() { : > "$UD/n$1"; }
reset_tree() { rm -rf "$ND" "$UD"; mkdir -p "$ND" "$UD"; rm -f "$T/ip-calls.log"; : > "$LOG_FILE"; }
run_pair() { OUT=$(canonicalize_pair "$1" "$2"); RC=$?; }

echo "── 1. canonical present + initialized -> immediate settled no-op ──"
reset_tree; mk_dev eth0 2; mk_init 2
WAIT_SECS=2; start=$SECONDS
run_pair end0 eth0
elapsed=$(( SECONDS - start ))
[ "$RC" = 0 ] && ok "exit 0" || bad "exit $RC, expected 0"
printf '%s\n' "$OUT" | grep -q "already canonical (settled)" && ok "logged settled no-op" || bad "no settled-no-op log line"
[ "$elapsed" -le 1 ] && ok "no wait budget burned (${elapsed}s)" || bad "burned ${elapsed}s waiting on a settled device"

echo "── 2. legacy present + initialized -> renamed without burning the budget ──"
reset_tree; mk_dev end0 3; mk_init 3
WAIT_SECS=2; start=$SECONDS
run_pair end0 eth0
elapsed=$(( SECONDS - start ))
[ "$RC" = 0 ] && ok "exit 0" || bad "exit $RC, expected 0"
printf '%s\n' "$OUT" | grep -q "end0 -> eth0: renamed" && ok "renamed" || bad "no rename logged"
[ -d "$ND/eth0" ] && [ ! -d "$ND/end0" ] && ok "device now canonical" || bad "device tree wrong after rename"
[ "$elapsed" -le 1 ] && ok "no wait budget burned (${elapsed}s)" || bad "burned ${elapsed}s on an initialized legacy device"

echo "── 3. the boot-0 sequence: kernel-named eth0, udev renames it away mid-wait ──"
# eth0 exists but is NOT initialized — the old name-existence check no-op'd
# here and the board ended on an unconfigured end0. The gate must keep
# waiting; a helper plays udev (rename eth0->end0 + initialize) after ~1 s.
reset_tree; mk_dev eth0 7
( sleep 1; mv "$ND/eth0" "$ND/end0" 2>/dev/null; : > "$UD/n7" ) &
helper=$!
WAIT_SECS=5
run_pair end0 eth0
wait "$helper" 2>/dev/null
[ "$RC" = 0 ] && ok "exit 0" || bad "exit $RC, expected 0"
if printf '%s\n' "$OUT" | grep -q "already canonical"; then
    bad "uninitialized kernel-named eth0 was counted as canonical (the boot-0 regression)"
else
    ok "uninitialized eth0 not trusted"
fi
printf '%s\n' "$OUT" | grep -q "end0 -> eth0: renamed" && ok "renamed after udev's pass" || bad "no rename after udev's pass"
[ -d "$ND/eth0" ] && [ ! -d "$ND/end0" ] && ok "device ends canonical" || bad "device tree wrong after the race"

echo "── 4. neither name present -> budget burned, nothing to do, exit 0 ──"
reset_tree
WAIT_SECS=1
run_pair end0 eth0
[ "$RC" = 0 ] && ok "exit 0" || bad "exit $RC, expected 0"
printf '%s\n' "$OUT" | grep -q "absent after 1s — nothing to do" && ok "absent-pair log line" || bad "no absent-pair log line"

echo "── 5. degraded: udev db never appears ──"
reset_tree; mk_dev end0 5           # legacy present, never initialized
WAIT_SECS=1
run_pair end0 eth0
[ "$RC" = 0 ] && ok "legacy fallback: exit 0 on a successful rename" || bad "legacy fallback: exit $RC"
printf '%s\n' "$OUT" | grep -q "udev db entry absent" && ok "legacy fallback: honest WARN logged" || bad "legacy fallback: no WARN"
[ -d "$ND/eth0" ] && ok "legacy fallback: rename still attempted" || bad "legacy fallback: rename not attempted"
reset_tree; mk_dev eth0 6           # canonical present, never initialized
WAIT_SECS=1
run_pair end0 eth0
[ "$RC" = 0 ] && ok "canonical fallback: exit 0" || bad "canonical fallback: exit $RC"
printf '%s\n' "$OUT" | grep -q "\[WARN\] eth0: udev db entry absent after 1s — treating current name as settled" \
    && ok "canonical fallback: WARN (not INFO) distinguishes a wedged-udev boot" \
    || bad "canonical fallback: WARN line missing"

echo "── 6. failed rename -> admin state restored, exit non-zero ──"
reset_tree; mk_dev end0 8 0x1003; mk_init 8   # admin-UP device, rename will fail
WAIT_SECS=2
export IP_SHIM_FAIL_RENAME=1
run_pair end0 eth0
unset IP_SHIM_FAIL_RENAME
[ "$RC" != 0 ] && ok "non-zero exit (visible in systemctl --failed)" || bad "exit 0 despite a failed rename"
printf '%s\n' "$OUT" | grep -q "rename FAILED" && ok "failure logged" || bad "no failure log line"
printf '%s\n' "$OUT" | grep -q "previous admin state (up) restored" && ok "admin state restored" || bad "admin state not restored"
grep -q "link set dev end0 down" "$T/ip-calls.log" && grep -q "link set dev end0 up" "$T/ip-calls.log" \
    && ok "down before rename, up after failure (call journal)" || bad "down/up call sequence missing"
[ -d "$ND/end0" ] && ok "board keeps its legacy name (still reachable)" || bad "legacy device gone after a failed rename"

echo "── Persistent addresses across naming, pre-up and MPLC identity checks ──"
for variant in one two; do
    reset_tree; printf 'SA02M_MAC_ETH0=02:53:00:11:22:31\nSA02M_MAC_ETH1=02:53:00:11:22:32\n' > "$MAC_CONFIG"
    mk_dev end0 13; mk_init 13; echo '02:00:00:00:00:ab' > "$ND/end0/address"
    if [[ $variant == two ]]; then mk_dev eth1 14; mk_init 14; echo '02:00:00:00:00:ac' > "$ND/eth1/address"; fi
    run_pair end0 eth0
    if [[ $RC == 0 && $(cat "$ND/eth0/address") == 02:53:00:11:22:31 ]] &&
        awk '/dev end0 address/ {set=NR} /dev end0 name eth0/ {ren=NR} END {exit !(set>0 && set<ren)}' "$T/ip-calls.log"; then
        ok "$variant: persistent primary address precedes the hotplug rename"
    else bad "$variant: random primary address escaped during rename"; fi
    if [[ $variant == two ]]; then
        run_pair end1 eth1
        [[ $RC == 0 && $(cat "$ND/eth1/address") == 02:53:00:11:22:32 ]] && ok 'settled secondary uses its own override' || bad 'secondary MAC not assigned'
    else [[ ! -e $ND/eth1 ]] || bad 'created an absent port'; fi
    : > "$T/ip-calls.log"; sa02m_mac_apply eth0 eth0 verify && sa02m_mac_apply eth0 eth0 pre-up &&
      [[ ! -s "$T/ip-calls.log" ]] && ok "$variant: pre-up and license checks leave a correct link unchanged" || bad 'repeated identity check mutated the link'
done
reset_tree; rm -f "$MAC_CONFIG"; printf '\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x20\x30\x40\xff' > "$SA02M_SID_NVMEM"
for n in 0 1; do mk_dev "eth$n" "$((20+n))"; mk_init "$((20+n))"; echo '02:00:00:00:00:99' > "$ND/eth$n/address"; done
! sa02m_mac_apply eth0 eth0 verify && ok 'MPLC refuses a random MAC without modifying it' || bad 'MPLC accepted a random MAC'
sa02m_mac_apply eth0 eth0 pre-up && sa02m_mac_apply eth1 eth1 pre-up &&
    [[ $(cat "$ND/eth0/address") == 02:53:20:30:40:fe && $(cat "$ND/eth1/address") == 02:53:20:30:40:ff ]] &&
    ok 'late canonical hotplug: SID pair applied before network configuration' || bad 'SID-derived pair is wrong'
printf 'hwaddress: ether 02:53:10:20:30:41\n' > "$T/ifquery.response"
run_pair end0 eth0
[[ $RC == 0 && $(cat "$ND/eth0/address") == 02:53:10:20:30:41 ]] &&
    ok 'existing ifupdown-only license MAC retained' || bad 'lost existing ifupdown MAC'
echo 'SA02M_MAC_ETH0=02:53:10:22:33:44' > "$MAC_CONFIG"
: > "$T/ip-calls.log"
! IF_HWADDRESS='ether 02:53:10:20:30:41' sa02m_mac_apply eth0 eth0 pre-up && [[ ! -s "$T/ip-calls.log" ]] &&
    ok 'conflicting explicit addresses refuse DHCP before a mutation' || bad 'conflicting MACs went unnoticed'
rm -f "$T/ifquery.response"
! IP_SHIM_FAIL_MAC=1 sa02m_mac_apply eth0 eth0 pre-up && ok 'failed assignment refuses pre-up' || bad 'DHCP could run under the wrong address'
! sa02m_mac_apply eth0 eth0 verify && ok 'license remains guarded after failed assignment' || bad 'wrong license identity accepted'
# Exercise each installed entry point, including the actual hook and unit command.
# Only fixture paths change. Neither ifup nor the host's sysfs/network is touched.
sed -e "s|/sys/class/net|$ND|g;s|/run/udev/data|$UD|g;s|/etc/sa02m_network.conf|$T/network.conf|g" \
    -e "s|/etc/sa02m-mac.conf|$MAC_CONFIG|g;s|MAC_LOCK_DIR=/run|MAC_LOCK_DIR=$T|;s|/var/log/sa02m-iface-canonical.log|$T/gate.log|g" \
    -e "s|/run/sa02m-iface-canonical.renamed|$T/entry-renamed|g;s|/sys/bus/nvmem/devices/sunxi-sid0/nvmem|$SA02M_SID_NVMEM|g" "$SRC" > "$T/canonical"
chmod +x "$T/canonical"
mkdir "$T/if-pre-up.d"
sed "s|/usr/local/sbin/sa02m-iface-canonical.sh|$T/canonical|" etc/network/if-pre-up.d/sa02m-ethernet-mac > "$T/if-pre-up.d/sa02m-ethernet-mac"
chmod +x "$T/if-pre-up.d/sa02m-ethernet-mac"
guard=$(sed -n 's@^ExecStartPre=/usr/local/sbin/sa02m-iface-canonical.sh @@p' etc/systemd/system/mplc4.service.d/sa02m-ethernet-identity.conf)
[[ "$guard" == --verify-primary ]] || bad 'MPLC lacks the primary identity pre-start verification'
printf '0x1002\n' > "$ND/eth0/flags"
if "$T/canonical" "$guard"; then bad 'wrong primary MAC passed installed license guard'; fi
IFACE=lo run-parts "$T/if-pre-up.d" && [[ ! -e "$T/entry-renamed" ]] || bad 'unrelated pre-up invoked global boot canonicalization'
if IFACE=eth0 run-parts "$T/if-pre-up.d" && "$T/canonical" "$guard" &&
   [[ $(cat "$ND/eth0/address") == 02:53:10:22:33:44 ]]; then
    ok 'real ifupdown hook and unit pre-start command use the same verified address'
else bad 'installed paths failed to protect a late primary interface'; fi

# A USB NIC or two physical ifindices cannot inherit the primary identity.
mk_dev end0 50; mk_init 50; echo 02:00:00:00:00:88 > "$ND/end0/address"
: > "$T/ip-calls.log"
run_pair end0 eth0
if [[ $RC != 0 ]] && ! IFACE=eth0 run-parts "$T/if-pre-up.d" && ! IFACE=end0 run-parts "$T/if-pre-up.d" &&
    ! "$T/canonical" "$guard" && [[ ! -s "$T/ip-calls.log" && $(cat "$ND/end0/address") == 02:00:00:00:00:88 ]]; then
    ok 'two distinct live ifindices refuse canonical, pre-up and license entries'
else bad 'ambiguous names modified an interface or admitted an invalid license'; fi
rm -rf "$ND/eth0"; : > "$T/ip-calls.log"
IFACE=end0 run-parts "$T/if-pre-up.d" && [[ $(cat "$ND/end0/address") == 02:53:10:22:33:44 ]] &&
    ok 'a lone late legacy port has the expected MAC before its own ifup' || bad 'legacy pre-up skipped the port'
rm -rf "$ND/end0"; mk_dev eth0 51; mk_init 51
echo 02:00:00:00:00:99 > "$ND/eth0/address"; mkdir -p "$T/devices/platform/usb1/1-1"; ln -s "$T/devices/platform/usb1/1-1" "$ND/eth0/device"
: > "$T/ip-calls.log"
if ! IFACE=eth0 run-parts "$T/if-pre-up.d" && ! "$T/canonical" "$guard" && [[ ! -s "$T/ip-calls.log" ]]; then
    ok 'single external USB adapter cannot inherit the embedded primary identity'
else bad 'external adapter inherited the licensed address'; fi
echo "---"
if [ "$fails" = 0 ]; then echo "iface-canonical-gate: all checks passed"; else echo "iface-canonical-gate: $fails check(s) FAILED"; fi
exit $(( fails > 0 ))  # never the count: 77 reads SKIP, 256 reads PASS (run.mjs SKIP_EXIT)
