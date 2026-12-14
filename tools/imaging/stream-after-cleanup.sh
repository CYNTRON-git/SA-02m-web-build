#!/bin/bash
# stream-after-cleanup.sh — одна ssh-сессия после cleanup-donor.sh (фазы 1–4).
# Порядок: zero-fill → сброс ID / ssh keys / firstrun → stop services → dd stdout.
# Логи только в stderr; stdout = бинарный образ /dev/mmcblk2.
#
# Аргументы:
#   --no-zerofill   пропустить zero-fill
#   --no-id-reset   не сбрасывать machine-id / ssh keys (только тестовые снимки)
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

DO_ZEROFILL=1
DO_ID_RESET=1
CAPTURE_SHA=""
RUNTIME_STATE=/var/lib/sa02m-runtime-transition

capture_mode() {
    local version mode=legacy marker
    version=$(sed -n -E 's/^[[:space:]]*([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+)[[:space:]]*$/\1/p' \
        /var/www/network_config/VERSION) || return 1
    [[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || return 1
    if [ "$(printf '%s\n' 1.0.8.3 "$version" | sort -V | sed -n '1p')" = 1.0.8.3 ]; then
        mode=managed
    fi
    for marker in /var/lib/sa02m-python-activation "$RUNTIME_STATE" /usr/local/libexec/sa02m-runtime-activate; do
        if [ -e "$marker" ] || [ -L "$marker" ]; then mode=managed; fi
    done
    printf '%s %s\n' "$mode" "$version"
}

check_offline_etc_backups() {
    local archive
    if [[ -e /var/lib/sa02m-config-archive || -L /var/lib/sa02m-config-archive ]]; then
        echo 'configuration archive state remains on donor, run cleanup first' >&2
        return 1
    fi
    [[ -r /root && -x /root ]] || { echo 'cannot inspect donor /root' >&2; return 1; }
    for archive in /root/etc-backup-????????-??????.tgz; do
        [[ ${archive##*/} =~ ^etc-backup-[0-9]{8}-[0-9]{6}\.tgz$ ]] || continue
        echo "offline update /etc backup remains: $archive" >&2
        return 1
    done
    return 0
}

mode_and_version=$(capture_mode) || { echo 'cannot determine donor runtime' >&2; exit 1; }
mode=${mode_and_version%% *}
case "${1:-}" in
    --probe-mode)
        [ "$#" = 1 ] || exit 2
        if [ "$mode" = managed ]; then check_offline_etc_backups || exit 1; fi
        printf '%s\n' "$mode_and_version"; exit ;;
    --legacy-only)
        [ "$#" = 1 ] || exit 2
        [ "$mode" = legacy ] || { echo 'managed runtime requires guarded make-image.sh' >&2; exit 1; }
        exit ;;
esac

while [ $# -gt 0 ]; do
    case "$1" in
        --no-zerofill) DO_ZEROFILL=0; shift ;;
        --no-id-reset) DO_ID_RESET=0; shift ;;
        --capture-receipt-sha256) CAPTURE_SHA="${2:?missing capture receipt SHA}"; shift 2 ;;
        *) echo "unknown arg: $1" >&2; exit 2 ;;
    esac
done

log() { printf '[stream %s] %s\n' "$(date +%H:%M:%S)" "$*" >&2; }

check_offline_etc_backups || exit 1
IMAGING_LOCK="${IMAGING_LOCK:-/run/sa02m-imaging.lock}"
if [ "$mode" = managed ]; then
    [[ "$EUID" -eq 0 && "$DO_ID_RESET" = 1 && "$CAPTURE_SHA" =~ ^[0-9a-f]{64}$ ]] || {
        echo 'managed runtime capture requires root, identity reset and a verified receipt' >&2
        exit 1
    }
    # Use the installed launcher lock order and the persistent raw acquisition lock.
    locks=(/run/sa02m-install.lock /var/lib/sa02m-update/update.lock
        /var/lib/sa02m-update/control.lock "$RUNTIME_STATE/acquisition.lock")
    for lock in "${locks[@]}"; do
        [ -f "$lock" ] && [ ! -L "$lock" ] && [ "$(stat -c '%u:%h' "$lock")" = '0:1' ] || exit 1
    done
    exec 5<"${locks[0]}" 6<"${locks[1]}" 7<"${locks[2]}" 8<"${locks[3]}"
    for fd in 5 6 7 8; do
        [ "${locks[fd-5]}" -ef "/proc/$$/fd/$fd" ] || exit 1
    done
    flock -x -n 5 && flock -x -n 6 && flock -x -n 7 && flock -s -n 8 || exit 1
    receipt="$RUNTIME_STATE/capture.json"
    [ -f "$receipt" ] && [ ! -L "$receipt" ] && [ "$(stat -c '%u:%h' "$receipt")" = '0:1' ] || exit 1
    [ "$(sha256sum -- "$receipt" | cut -d' ' -f1)" = "$CAPTURE_SHA" ] || exit 1
    IMAGING_LOCK=/run/sa02m-imaging.lock
    [ ! -e "$IMAGING_LOCK" ] && [ ! -L "$IMAGING_LOCK" ] || exit 1
    (umask 077; set -C; printf 'capture:%s\n' "$CAPTURE_SHA" > "$IMAGING_LOCK") || {
        echo 'cannot claim imaging lock' >&2; exit 1;
    }
    marker_inode=$(stat -c '%d:%i' -- "$IMAGING_LOCK")
else
    [ -z "$CAPTURE_SHA" ] || exit 1
    date -Iseconds >"$IMAGING_LOCK" 2>/dev/null || echo 1 >"$IMAGING_LOCK"
fi
log "блокировка userspace watchdog ($IMAGING_LOCK)"
sync

# Страховка: make-image.sh маскирует watchdog до stream; повторяем на случай ручного запуска.
for _svc in sa02m-userspace-watchdog sa02m-failure-monitor net-watchdog sa02m-watchdog-feed; do
    systemctl stop "$_svc" 2>/dev/null || true
    if [ "$mode" = managed ]; then
        systemctl mask --runtime "$_svc" 2>/dev/null || true
        state=$(systemctl show "$_svc" -p ActiveState --value)
        [ "$state" = inactive ] || { log "watchdog $_svc: $state"; exit 1; }
    else
        systemctl mask "$_svc" 2>/dev/null || true
    fi
done
systemctl set-property --runtime Manager RuntimeWatchdogSec=0 2>/dev/null || \
    busctl set-property org.freedesktop.systemd1 /org/freedesktop/systemd1 \
        org.freedesktop.systemd1.Manager RuntimeWatchdogUSec t 0 2>/dev/null || true
if [ "$mode" = managed ]; then
    manager_wdt=$(busctl get-property org.freedesktop.systemd1 /org/freedesktop/systemd1 \
        org.freedesktop.systemd1.Manager RuntimeWatchdogUSec)
    [ "$manager_wdt" = "t 0" ] || { log "hardware watchdog still active: $manager_wdt"; exit 1; }
fi

install_regen_ssh_service() {
    cat > /etc/systemd/system/regen-ssh-host-keys.service <<'EOF'
[Unit]
Description=Regenerate SSH host keys on first boot (after image clone)
DefaultDependencies=no
After=local-fs.target
Before=ssh.service sshd.service
ConditionPathExists=!/etc/ssh/ssh_host_ed25519_key

[Service]
Type=oneshot
ExecStart=/usr/bin/ssh-keygen -A
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF
    systemctl daemon-reload 2>/dev/null || true
    systemctl enable regen-ssh-host-keys.service 2>/dev/null || true
}

prepare_firstboot_resize() {
    # Only sa02m-rootfs-expand — dual-enable with armbian-resize floods udev for
    # ~3 min (partprobe settle timeout), breaks ifupdown-pre, delays networking,
    # and leaves PHY/ARP needing a cable re-plug on first boot after flash.
    log "firstrun resize: enable sa02m-rootfs-expand; disable armbian-resize (no dual resize)"
    rm -f /var/lib/sa02m-rootfs-expand.done
    systemctl stop armbian-resize-filesystem.service 2>/dev/null || true
    systemctl disable armbian-resize-filesystem.service 2>/dev/null || true
    systemctl mask armbian-resize-filesystem.service 2>/dev/null || true
    systemctl enable sa02m-rootfs-expand.service 2>/dev/null || true
}

wipe_cloud_enrollment() {
    # Cloned images must not ship donor cloud identity (device_secret / frpc /
    # enrolled=true) — otherwise every new board pretends to be the donor in
    # cloud.cyntron.ru. Offline wipe only; cloud-side detach is operator task.
    log "сброс cloud enrollment (agent.conf / device_secret / frpc)"
    systemctl stop sa02m-cloud-frpc.service 2>/dev/null || true
    systemctl stop sa02m-cloud-agent.service 2>/dev/null || true
    rm -f /etc/sa02m-cloud/device_secret \
          /etc/sa02m-cloud/frpc.toml \
          /etc/sa02m-cloud/frpc.toml.bak* \
          /etc/sa02m-cloud/.frpc.toml.tmp.* \
          /etc/sa02m-cloud/pair_request \
          /etc/sa02m-cloud/activation_token \
          /run/sa02m-cloud-status.json
    mkdir -p /etc/sa02m-cloud
    chmod 750 /etc/sa02m-cloud
    cat > /etc/sa02m-cloud/agent.conf <<'EOF'
[cloud]
api_url = https://cloud.cyntron.ru/api/v1
server_host = cloud.cyntron.ru
enrolled = false
device_id =
heartbeat_interval = 30

[device]
serial =
web_port = 9999
EOF
    chmod 640 /etc/sa02m-cloud/agent.conf
}

wipe_alice_enrollment() {
    # The gateway identifies a controller by its mTLS DN alone, so two boards
    # holding one device.crt.pem are ONE controller to alice.cyntron.ru — a
    # customer's board would surface in the donor's «Дом с Алисой». The device
    # document goes too: its uuid4 ids identify BINDINGS, and the donor's bench
    # bindings must not clone at all. Wiped HERE, before dd, so the private key
    # never enters the raw stream or any intermediate artifact.
    # ca.crt.pem STAYS — it is the shared gateway CA, not board identity.
    # Capture is the OPPOSITE policy to factory reset, which deliberately
    # preserves a board's OWN certs. Clear-list home:
    # docs/contracts/image-identity-reset.md.
    log "сброс Alice identity (device.crt/key, pending_claim, привязки)"
    timeout 10 systemctl stop sa02m-alice-client.service 2>/dev/null || true
    timeout 10 systemctl disable sa02m-alice-client.service 2>/dev/null || true
    # The globs cover the ATOMIC-WRITE SIDECARS by shape, not by name: a crash
    # or ENOSPC mid-link strands device.key.pem.tmp (api.py writes <path>.tmp
    # then os.replace) or a mkstemp .alice-XXXXXX holding the donor's bindings.
    # Literal names alone would clone the private key one character off the
    # list. Same shape as the cloud twin's frpc.toml.bak* row above.
    # `*.tmp` cannot match ca.crt.pem, which must survive.
    rm -f /var/lib/sa02m-alice/device.crt.pem \
          /var/lib/sa02m-alice/device.key.pem \
          /var/lib/sa02m-alice/pending_claim.json \
          /var/lib/sa02m-alice/gateway_probe.json \
          /var/lib/sa02m-alice/gateway_probe.lock \
          /var/lib/sa02m-alice/*.tmp \
          /etc/sa02m-alice/.alice-* \
          /run/sa02m-alice/status.json \
          /run/sa02m-alice/*.tmp
    # Every file guarded: an absent file must be a no-op, never an abort under
    # `set -euo pipefail` — a donor that never linked has no client.conf, and
    # the legacy flat layout is absent on any modern board. Aborting here would
    # kill the capture BEFORE dd.
    local _f
    for _f in /etc/sa02m-alice/sa02m-alice-devices.conf \
              /etc/sa02m-alice-devices.conf; do
        [ -f "$_f" ] || continue
        printf '%s\n' '{' '  "rooms": [],' '  "devices": []' '}' > "$_f"
    done
    for _f in /etc/sa02m-alice/sa02m-alice-client.conf \
              /etc/sa02m-alice-client.conf; do
        [ -f "$_f" ] || continue
        # The stand-down marker is IDENTITY, not configuration (contract §2,
        # mirroring the cloud half's §6): left in place, a clone taken from a
        # donor that was ever unlinked boots with its card reading «отвязано в
        # облаке» instead of «нет сертификата». Dropped BEFORE the
        # client_enabled guard below, so a conf carrying only the marker is
        # still cleaned.
        sed -i '/^[[:space:]]*unlinked_at[[:space:]]*=/d;/^[[:space:]]*unlinked_reason[[:space:]]*=/d;/^[[:space:]]*unlinked_reason_text[[:space:]]*=/d' "$_f"
        grep -q 'client_enabled' "$_f" 2>/dev/null || continue
        sed -i 's/^[[:space:]]*client_enabled[[:space:]]*=.*/client_enabled = false/' "$_f"
    done
}

wipe_homekit_identity() {
    # HomeKit bridge identity (docs/contracts/image-identity-reset.md §7): the
    # pairing store holds the accessory's long-term key and the paired iPhones,
    # so a board carrying it IS the donor's accessory to the donor's family.
    # Stop the daemon FIRST — it holds the keys in memory and persists them
    # again. The unit, the dirs (tmpfiles.d owns them), interface/port and the
    # software stay: a clone boots with the bridge off, as on a first install.
    log "сброс HomeKit identity (хранилище пар, мост выключен)"
    timeout 10 systemctl stop sa02m-homekit.service 2>/dev/null || true
    timeout 10 systemctl disable sa02m-homekit.service 2>/dev/null || true
    # Contents, never the dir. `.hk-*` is the atomic-write sidecar shape
    # (fsutil.atomic_write) — a torn write of the pairing store is the same key
    # under another name, and `*` does not expand to dot-files. /run holds the
    # live setup code (setup.json) and the status.
    # A symlink AT the store is dropped, never descended (the glob would empty
    # whatever it points at); tmpfiles.d re-creates the real dir at boot.
    if [ -L /var/lib/sa02m-homekit ]; then
        rm -f /var/lib/sa02m-homekit
    else
        rm -f /var/lib/sa02m-homekit/* \
              /var/lib/sa02m-homekit/.hk-*
    fi
    rm -f /run/sa02m-homekit/*
    # /etc/sa02m-homekit is www-data-writable: a symlink at the conf is never
    # the installer's, and sed -i would read through it as root — drop it
    # instead (an absent conf reads as disabled). Absent file: nothing to do.
    if [ -L /etc/sa02m-homekit/sa02m-homekit.conf ]; then
        rm -f /etc/sa02m-homekit/sa02m-homekit.conf
    elif [ -f /etc/sa02m-homekit/sa02m-homekit.conf ]; then
        # configparser reads the key case-insensitively and accepts `:` too.
        sed -i 's/^[[:space:]]*[Ee][Nn][Aa][Bb][Ll][Ee][Dd][[:space:]]*[=:].*/enabled = false/' \
            /etc/sa02m-homekit/sa02m-homekit.conf
    fi
}

wipe_agent_api_identity() {
    local root="${1:-}"
    rm -f "$root/etc/sa02m-agent-api/tokens.json"
    if [ -L "$root/etc/sa02m-agent-api/root-cap" ]; then
        rm -f "$root/etc/sa02m-agent-api/root-cap"
    else
        rm -f "$root/etc/sa02m-agent-api/root-cap"/*
    fi
    rm -f "$root/etc/systemd/system/multi-user.target.wants/sa02m-agent-api.service"
}

wipe_homeconnect_identity() {
    log "сброс Home Connect (вход в аккаунт BSH, клиент выключен)"
    # Home Connect sign-in (docs/contracts/image-identity-reset.md §8): the
    # state dir holds the OAuth refresh token of the owner's BSH account, so a
    # board carrying it reads the donor household's appliances. Order: the conf
    # to `enabled = false` FIRST — the daemon, stopping with its conf disabled
    # (or seeing it within 2 s), removes its retained appliance topics instead
    # of leaving them on the broker — then stop + disable (the daemon holds the
    # token in memory and a refresh would write it back), then the contents.
    # The unit, the dirs (tmpfiles.d owns them), the Client ID and the software
    # stay: a clone boots with the client off, as on a first install.
    # /etc/sa02m-homeconnect is www-data-writable: a symlink at the conf is
    # never the installer's, and sed -i would read through it as root — drop it
    # instead (an absent conf reads as disabled). Absent file: nothing to do.
    if [ -L /etc/sa02m-homeconnect/sa02m-homeconnect.conf ]; then
        rm -f /etc/sa02m-homeconnect/sa02m-homeconnect.conf
    elif [ -f /etc/sa02m-homeconnect/sa02m-homeconnect.conf ]; then
        # configparser reads the key case-insensitively and accepts `:` too.
        sed -i 's/^[[:space:]]*[Ee][Nn][Aa][Bb][Ll][Ee][Dd][[:space:]]*[=:].*/enabled = false/' \
            /etc/sa02m-homeconnect/sa02m-homeconnect.conf
    fi
    timeout 10 systemctl stop sa02m-homeconnect.service 2>/dev/null || true
    timeout 10 systemctl disable sa02m-homeconnect.service 2>/dev/null || true
    # Contents, never the dir. `.hc-*` is the atomic-write sidecar shape
    # (fsutil.atomic_write) — a torn write of the token file is the same secret
    # under another name, and `*` does not expand to dot-files. /run holds the
    # live sign-in code (link.json), the status and the appliance inventory.
    # A symlink AT the state dir is dropped, never descended (the glob would
    # empty whatever it points at); tmpfiles.d re-creates the real dir at boot.
    if [ -L /var/lib/sa02m-homeconnect ]; then
        rm -f /var/lib/sa02m-homeconnect
    else
        rm -f /var/lib/sa02m-homeconnect/* \
              /var/lib/sa02m-homeconnect/.hc-*
    fi
    rm -f /run/sa02m-homeconnect/*
}

prepare_clone_ids() {
    log "сброс machine-id (ssh keys — непосредственно перед dd)"
    truncate -s 0 /etc/machine-id
    rm -f /var/lib/dbus/machine-id
    ln -sf /etc/machine-id /var/lib/dbus/machine-id
    install_regen_ssh_service
    wipe_cloud_enrollment
    wipe_alice_enrollment
    wipe_homekit_identity
    wipe_homeconnect_identity
    wipe_agent_api_identity
    prepare_firstboot_resize
    touch /root/.not_logged_in_yet
    sync
}

drop_ssh_host_keys() {
    rm -f /etc/ssh/ssh_host_*
    sync
}

if [ "$DO_ZEROFILL" = "1" ]; then
    log "zero-fill свободного места"
    dd if=/dev/zero of=/zero.fill bs=4M status=none 2>/dev/null || true
    sync
    rm -f /zero.fill
    sync
    df -hT / >&2
fi

if [ "$DO_ID_RESET" = "1" ]; then
    log "rc.local: ssh-keygen при boot если keys отсутствуют (страховка донора)"
    cat > /etc/rc.local <<'EOF'
#!/bin/bash
if [ ! -f /etc/ssh/ssh_host_ed25519_key ]; then
    /usr/bin/ssh-keygen -A
    systemctl restart ssh 2>/dev/null || systemctl restart sshd 2>/dev/null || true
fi
exit 0
EOF
    chmod +x /etc/rc.local
    systemctl enable rc-local.service 2>/dev/null || true
    prepare_clone_ids
fi

log "остановка сервисов перед dd"
systemctl stop nginx fcgiwrap sa02m-flasher mplc mplc4 php8.3-fpm 2>/dev/null || true
rmmod -f g_mass_storage 2>/dev/null || true

# Disable NIC offloads that cause out-of-order packet delivery under eMMC DMA load.
# TSO/GSO batching on Allwinner GMAC creates packet reordering, which triggers
# massive duplicate ACKs and TCP congestion collapse during sustained dd transfer.
ethtool -K eth0 gso off gro off tso off 2>/dev/null || true
log "eth0 offloads: GSO/GRO/TSO отключены (предотвращение out-of-order TCP)"

# Prevent CPU from entering deep sleep (schedutil/ondemand drops freq → slow SSH).
# Set performance governor for all CPUs; restore on script exit.
_PREV_GOV=""
_cpu_governor_restore() {
    [ -n "$_PREV_GOV" ] || return 0
    for cpu in /sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_governor; do
        echo "$_PREV_GOV" > "$cpu" 2>/dev/null || true
    done
}
trap _cpu_governor_restore EXIT
_gov_file="/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor"
if [ -f "$_gov_file" ]; then
    _PREV_GOV=$(cat "$_gov_file" 2>/dev/null || true)
    for cpu in /sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_governor; do
        echo performance > "$cpu" 2>/dev/null || true
    done
    log "cpu governor: ${_PREV_GOV} → performance (для dd)"
fi

sync
sync

if [ "$DO_ID_RESET" = "1" ]; then
    log "удаление ssh host keys (сразу перед dd, текущая сессия не рвётся)"
    drop_ssh_host_keys
fi

check_offline_etc_backups || exit 1
log "dd /dev/mmcblk2 -> stdout (не закрывайте ssh до конца передачи)"
if [ "$mode" = legacy ]; then
    exec dd if=/dev/mmcblk2 bs=1M status=none
fi
# dd inherits the acquisition exclusion, even if the SSH parent is interrupted.
# Keep the marker and receipt on any read failure. After a complete stream,
# release through the installed launcher on this same SSH connection.
dd if=/dev/mmcblk2 bs=1M status=none
flock -x -n 8 || { log 'another raw reader still holds the acquisition lock'; exit 1; }
if ! { [ -f "$IMAGING_LOCK" ] && [ ! -L "$IMAGING_LOCK" ] \
    && [ "$(stat -c '%u:%h:%d:%i' -- "$IMAGING_LOCK")" = "0:1:$marker_inode" ] \
    && cmp -s -- "$IMAGING_LOCK" <(printf 'capture:%s\n' "$CAPTURE_SHA"); }; then
    log 'imaging marker ownership changed; recovery required'
    exit 1
fi
rm -- "$IMAGING_LOCK"
exec 8<&- 7<&- 6<&- 5<&-
/usr/local/libexec/sa02m-runtime-activate release-capture "$CAPTURE_SHA" >&2
