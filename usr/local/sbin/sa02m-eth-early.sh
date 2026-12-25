#!/bin/sh
# One bounded boot pass, after udev naming and before either ifupdown path.
# The ordinary carrier waits and late recovery are still responsible on failure.
set -eu
umask 077
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin
dev=/sys/class/net/eth0
bus=/sys/bus/mdio_bus
dt=/sys/firmware/devicetree/base/soc
id=1c0b080.mdio-mii:00
phy=$bus/devices/$id
driver="$bus/drivers/ICPlus IP101A"
ready=/run/sa02m-eth0-mac-ready
once=/run/sa02m-eth-early
conf=/etc/network/interfaces.d/eth0.conf
netconf=/etc/sa02m_network.conf

note() { echo "early eth0: $*"; }
skip() { note "deferred: $*"; exit 0; }
exists() { [ -e "$1" ] || [ -L "$1" ]; }
profile() {
    awk -F= -v k="$1" '$1==k { n++; if ($0==k"=sa02m-1eth") good++ }
        END {exit !(n==1 && good==1)}' "$2" 2>/dev/null
}
mac_device() {
    [ "$(readlink -f "$dev/device/of_node")" = "$dt/ethernet@1c0b000" ] &&
    [ "$(readlink -f "$dev/device/driver")" = /sys/bus/platform/drivers/sun4i-emac ]
}
phy_device() {
    [ "$(readlink -f "$phy/of_node")" = "$dt/mdio@1c0b080/ethernet-phy@0" ] &&
    [ "$(cat "$phy/phy_id")" = 0x02430c54 ]
}
identity() {
    mac_device && phy_device &&
    [ "$(cat "$dev/ifindex")" = "$index" ] &&
    [ "$(cat "$dev/address")" = "$mac" ] &&
    ! exists "$dev/master"
}
admin_down() {
    flags=$(cat "$dev/flags") || return 1
    case "$flags" in 0x|0x*[!0-9a-fA-F]*|'') return 1 ;; 0x*) ;; *) return 1 ;; esac
    [ "$((flags & 1))" = 0 ]
}
idle() {
    identity && ! exists /run/sa02m-imaging.lock &&
    [ "$(cat "$dev/carrier_up_count")" = 0 ] &&
    ! exists "$phy/attached_dev" && ! exists "$dev/phydev" &&
    admin_down &&
    addresses=$(ip -o addr show dev eth0) && [ -z "$addresses" ]
}
unlinked() {
    identity && ! exists /run/sa02m-imaging.lock &&
    [ "$(readlink -f "$phy/attached_dev")" = "$(readlink -f "$dev")" ] &&
    [ "$(readlink -f "$dev/phydev")" = "$(readlink -f "$phy")" ] &&
    addresses=$(ip -o addr show dev eth0 scope global) && [ -z "$addresses" ] &&
    [ "$(cat "$dev/carrier")" = 0 ] && [ "$(cat "$dev/carrier_up_count")" = 0 ]
}
restore() {
    # Also called by ExecStartPost if timeout kills the main process.
    [ -f "$once/identity" ] || return 0
    read -r index mac <"$once/identity" || return 1
    if [ -f "$once/bind" ]; then
        # A concurrent MAC change forbids any more link changes. Still undo
        # our own unbind on the original MDIO device before yielding.
        phy_device || return 1
        if ! exists "$phy/driver"; then
            printf '%s' "$id" >"$driver/bind" || return 1
        fi
        actual=$(readlink -f "$phy/driver") || return 1
        [ "$actual" = "$driver" ] || [ "$actual" = "$bus/drivers/ICPlus IP101G" ] || return 1
        rm -f "$once/bind"
    fi
    if [ -f "$once/up" ]; then
        identity || return 1
        ip link set dev eth0 up || return 1
        rm -f "$once/up"
    fi
}
cleanup() {
    trap '' HUP INT TERM
    restore || note 'could not restore PHY state, leaving recovery to ifupdown'
}

case "$1" in
    restore) restore; exit 0 ;;
    start) ;;
    *) exit 64 ;;
esac
profile SA02M_HW_VARIANT /etc/sa02m_hw_variant.conf &&
    profile SA02M_SERIAL_PROFILE /etc/sa02m_serial_profile.conf || exit 0
if ! mac_device || ! phy_device; then skip 'not the primary IP101';fi
[ "$(readlink -f "$phy/driver")" = "$driver" ] || skip 'other driver'
if [ ! -f "$conf" ] || exists /run/sa02m-imaging.lock; then skip 'no eligible configuration'; fi
# Do not change an operator-selected carrier policy, including a zero wait.
if [ -f "$netconf" ]; then
    awk '/^[[:space:]]*IFUP_CARRIER_WAIT_SECS[[:space:]]*=/ {exit 1}' "$netconf" ||
        skip 'explicit or unreadable carrier policy'
fi
# Only the stock, single, automatic static LAN with a gateway. Reject custom
# address ownership, hooks and extra stanzas, including sourced ifupdown options.
awk '
    /^[[:space:]]*(#|$)/ {next}
    $1=="auto" && $2=="eth0" && NF==2 {a++; next}
    $1=="iface" && $2=="eth0" && $3=="inet" && $4=="static" && NF==4 {i++; next}
    $1=="no-auto-down" && $2=="eth0" && NF==2 {next}
    $1~/^(address|netmask|gateway|broadcast|dns-nameservers)$/ {next}
    {bad=1}
    END {exit !(a==1 && i==1 && !bad)}' "$conf" || skip 'nonstandard stanza'
options=$(timeout 3 ifquery --no-mappings eth0) || skip 'ifquery unavailable'
printf '%s\n' "$options" | awk -F: '
    /^[[:space:]]*$/ {next}
    $1!~/^(address|netmask|gateway|broadcast|dns-nameservers)$/ || ++seen[$1]>1 || $2!~/[^[:space:]]/ {bad=1}
    END {exit !(seen["address"] && seen["gateway"] && !bad)}' || skip 'custom ifupdown policy'
for cmd in ip ethtool timeout; do command -v "$cmd" >/dev/null || skip "missing $cmd"; done
# Never run on a live restart or after a late cable connection.
awk 'NR==1 && $1~/^[0-9]+([.][0-9]+)?$/ && $1<45 {ok=1} END {exit !ok}' /proc/uptime || skip 'outside initial boot'
mkdir "$once" 2>/dev/null || skip 'already attempted'
n=0
while [ ! -f "$ready" ] && [ "$n" -lt 32 ]; do
    sleep 0.25
    n=$((n+1))
done
[ -f "$ready" ] || skip 'MAC not confirmed'
read -r index mac <"$ready" || skip 'MAC not confirmed'
idle || skip 'interface active, changed or previously linked'
printf '%s %s\n' "$index" "$mac" >"$once/identity"
# IP101A can be probed before the MAC has enabled the MDIO clock, leaving
# the kernel without the supported modes. Reprobe this idle PHY only once.
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
idle && [ "$(readlink -f "$phy/driver")" = "$driver" ] || skip 'PHY in use'
: >"$once/bind"
printf '%s' "$id" >"$driver/unbind" || skip 'unbind failed'
sleep 1
restore || skip 'bind failed'
idle || skip 'ownership changed after probe'
ip link set dev eth0 up || skip 'cannot bring up port'
note 'primary PHY reprobed, interface up'
status=$(timeout 2 ethtool eth0) || skip 'link settings unavailable'
if printf '%s\n' "$status" | grep -q 'Supports auto-negotiation: Yes' &&
    printf '%s\n' "$status" | grep -q 'Auto-negotiation: off' &&
    printf '%s\n' "$status" | awk '
      /Supported link modes:/ {m=1}
      m && /:/ && !/Supported link modes:/ {m=0}
      m && /100baseT\/Full/ {ok=1}
      END {exit !ok}' && unlinked; then
    timeout 2 ethtool -s eth0 autoneg on || skip 'cannot enable autonegotiation'
    note 'autonegotiation enabled'
fi
# Some MAC drivers report carrier a poll later than the PHY. Sample it
# directly too, but never restart negotiation on a link that is coming up.
sample_mii() {
    command -v mii-tool >/dev/null || return 0
    if report=$(timeout 1 mii-tool -v eth0 2>/dev/null); then
        case "$report" in
            *'link ok'*) note 'link confirmed via MII'; exit 0 ;;
            *) note 'MII responsive, waiting for carrier' ;;
        esac
    else
        note 'MII not ready'
    fi
}
sample_mii
for attempt in 1 2; do
    for _ in 1 2 3 4 5 6 7 8; do
        if [ "$(cat "$dev/carrier")" = 1 ]; then note 'link ready'; exit 0; fi
        sleep 0.5
    done
    unlinked || skip 'port in use or link already seen'
    sample_mii
    unlinked || skip 'state changed during PHY check'
    : >"$once/up"
    ip link set dev eth0 down || skip 'cycle failed'
    sleep 0.5
    restore || skip 'cannot resume port'
    note "early cycle $attempt complete"
    sample_mii
done
