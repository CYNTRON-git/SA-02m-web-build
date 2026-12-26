# Functions included in the 1ETH receiver. The authority lives in the
# private, per-unit initramfs. Never interpret old configuration as code.
session=/etc/sa02m-session
view=$lock/view
check_file() {
    [ -f "$1" ] && [ ! -L "$1" ] && [ "$(stat -c %s "$1")" = "$2" ] &&
        [ "$(digest "$1")" = "$3" ]
}
same_hardware() {
    sid=$(od -An -tx1 -N16 /sys/bus/nvmem/devices/sunxi-sid0/nvmem | tr -d ' \n') || return 1
    cid=$(cat "$sys/device/cid") || return 1
    [ "$sid" = "$saved_sid" ] && [ "$cid" = "$saved_cid" ]
}
read_record() {
    IFS=' ' read -r schema binding profile saved_sid saved_cid mode mac_size mac_hash key_size key_hash key_path extra || return 1
    [ "$schema" = SA02M-BOARD-2 ] && [ -z "$extra" ] && [ "$binding" = "$receipt_pin" ] &&
        [ "$profile" = sa02m-1eth ] && [ "$bond" = "$record_hash" ] || return 1
    # Mirror the snapshot's key_path grammar before inspecting the old root.
    [ "${#key_path}" -le 256 ] || return 1
    case "$key_path" in /opt/*/*.key|/etc/*/*.key|/var/lib/*/*.key) ;; *) return 1 ;; esac
    case "$key_path" in *[!a-zA-Z0-9_./-]*|*//*|*/.*) return 1 ;; esac
}
session_ok() {
    [ -d "$session" ] && [ ! -L "$session" ] &&
        [ "$(stat -c '%u:%g:%a' "$session")" = 0:0:700 ] || return 1
    check_file "$session/record" "$record_size" "$record_hash" || return 1
    read_record < "$session/record" || return 1
    case "$saved_sid:$saved_cid" in
        *[!0-9a-f:]*|00000000000000000000000000000000:*|*:00000000000000000000000000000000|ffffffffffffffffffffffffffffffff:*|*:ffffffffffffffffffffffffffffffff) return 1 ;;
    esac
    [ "${#saved_sid}" = 32 ] && [ "${#saved_cid}" = 32 ] || return 1
    same_hardware || return 1
    case "$mode" in
        active|pending)
            check_file "$session/mac" "$mac_size" "$mac_hash" || return 1
            [ "$mode" != active ] || [ "$key_size" != 0 ] || return 1 ;;
        new|blank)
            [ "$mac_size:$key_size" = 0:0 ] || return 1 ;;
        *) return 1 ;;
    esac
    if [ "$key_size" = 0 ]; then
        [ ! -e "$session/mplc.key" ] && [ ! -L "$session/mplc.key" ]
    else
        check_file "$session/mplc.key" "$key_size" "$key_hash"
    fi
}
board_admit() {
    [ -f "$session/record" ] && [ -f "$session/record.sha256" ] ||
        die 'private board snapshot or explicit factory enrollment required'
    record_hash=$(cat "$session/record.sha256") || die 'missing snapshot checksum'
    hex "$record_hash" || die 'bad snapshot checksum'
    bond=$record_hash
    record_size=$(stat -c %s "$session/record") || die 'missing board record'
    session_ok || die 'profile, SID, eMMC or backup mismatch'
    mkdir "$view" || die 'cannot create private mount point'
}
check_marker() {
    marker=$media/.sa02m-incomplete
    resume=0
    if [ -L "$marker" ] || [ -e "$marker" ]; then
        [ ! -L "$marker" ] && [ -f "$marker" ] && [ "$(stat -c %s "$marker")" = 65 ] &&
            [ "$(cat "$marker")" = "$bond" ] || return 1
        resume=1
    fi
}
stored_keys_ok() {
    # Never traverse a symlink in the old root, including a dangling parent.
    found=
    for candidate in "$key_path" /opt/mplc4/server/mplc.key /opt/mplc4/mplc.key /opt/mplc4/license.key; do
        [ "$found" != "$candidate" ] || continue
        old=$view
        remaining=${candidate#/}
        while :; do
            old=$old/${remaining%%/*}
            [ ! -L "$old" ] || return 1
            [ -e "$old" ] || break
            case "$remaining" in
                */*) [ -d "$old" ] || return 1; remaining=${remaining#*/} ;;
                *)
                    [ -z "$found" ] && [ "$key_size" != 0 ] &&
                        check_file "$old" "$key_size" "$key_hash" || return 1
                    found=$candidate
                    break ;;
            esac
        done
    done
    # A retry may see the newly written Golden, before or after restoration.
    if [ "$resume" = 1 ] && { [ -z "$found" ] || [ "$found" = /opt/mplc4/server/mplc.key ]; }; then
        return 0
    fi
    [ "$key_size" = 0 ] || [ "$found" = "$key_path" ]
}
board_recheck() {
    session_ok || die 'board identity or backup changed'
    check_marker || die 'different interrupted enrollment'
    # A previous new/awaiting snapshot must not erase a key issued later.
    # Never execute any of the files from the old system. A verified backup
    # remains usable on the same hardware after an interrupted installation.
    if [ -b "${target}p2" ] && mount -t ext4 -o ro,noload,nodev,nosuid,noexec "${target}p2" "$view"; then
        mounted=$view
        stored_keys_ok || die 'stored license differs from snapshot'
        umount "$view" || die 'cannot release old root'
        mounted=
    elif [ "$mode" != blank ] && [ "$resume" = 0 ]; then
        die 'unreadable old root without matching interrupted installation'
    fi
    if [ "$resume" = 1 ]; then return 0; fi
    if [ "$mode" = blank ]; then
        # The opaque token belongs to this ticket + medium. It is not a
        # backup, and cannot authorize enrollment without the private RAM disk.
        [ ! -b "${target}p1" ] && [ ! -b "${target}p2" ] ||
            die 'existing partitions: capture the board before installation'
        pattern=$(od -An -v -tx1 -N8192 "$target" | tr -d ' \n' | tr -s '0f') ||
            die 'cannot check blank device'
        case "$pattern" in 0|f) ;; *) die 'not a blank eMMC' ;; esac
    fi
    (set -C; printf '%s\n' "$bond" > "$marker") || die 'cannot retain initial write state'
    sync || die 'cannot sync initial write state'
    check_marker && [ "$resume" = 1 ] || die 'initial write state changed'
}
plain_parent() {
    [ -d "$1" ] && [ ! -L "$1" ]
}
copy_private() {
    src=$1
    dest=$2
    [ ! -L "$dest" ] || die 'unsafe link'
    if [ -e "$dest" ]; then [ -f "$dest" ] || die 'unsafe destination'; fi
    scratch=$(mktemp "$dest.XXXXXX") || die 'cannot stage private file'
    cp "$src" "$scratch" || die 'restore copy failed'
    chmod 600 "$scratch" || die 'restore permissions failed'
    chown 0:0 "$scratch" || die 'restore owner failed'
    check_file "$scratch" "$3" "$4" || die 'restore digest mismatch'
    mv -f "$scratch" "$dest" || die 'restore rename failed'
}
restore_layout() {
    for folder in etc opt opt/mplc4 opt/mplc4/server; do
        plain_parent "$view/$folder" || return 1
    done
    [ "$(cat "$view/etc/sa02m_hw_variant.conf")" = SA02M_HW_VARIANT=sa02m-1eth ] &&
        [ "$(cat "$view/etc/sa02m_serial_profile.conf")" = SA02M_SERIAL_PROFILE=sa02m-1eth ] &&
        [ "$(digest "$view/var/lib/sa02m-runtime-transition/image-epoch.json")" = "$seal" ] &&
        [ "$(digest "$view/var/lib/sa02m-python-activation/current.json")" = "$selector" ]
}
read_private() {
    check_file "$1" "$2" "$3" && [ "$(stat -c '%u:%g:%a' "$1")" = 0:0:600 ]
}
board_restore() {
    stage 'RESTORE: checking partitions and returning board data'
    session_ok || die 'lost verified backup after write'
    partprobe "$target" || die 'partition reload failed'
    tries=0
    while [ ! -b "${target}p1" ] || [ ! -b "${target}p2" ]; do
        [ "$tries" -lt 10 ] || die 'missing partition'
        sleep 1
        tries=$((tries+1))
    done
    mount -t vfat -o ro,nodev,nosuid,noexec "${target}p1" "$view" || die 'cannot read FAT'
    mounted=$view
    [ "$(digest "$view/boot.scr")" = "$boot" ] || die 'wrong boot script'
    umount "$view" || die 'cannot release FAT'
    mounted=
    mount -t ext4 -o rw,nodev,nosuid,noexec "${target}p2" "$view" || die 'cannot mount new root'
    mounted=$view
    restore_layout || die 'not the expected sealed 1ETH system'
    mac_dest=$view/etc/sa02m-mac.conf
    key_dest=$view/opt/mplc4/server/mplc.key
    [ ! -e "$key_dest" ] && [ ! -L "$key_dest" ] &&
        [ ! -L "$mac_dest" ] && [ ! -s "$mac_dest" ] || die 'Golden contains board data'
    if [ "$mac_size" != 0 ]; then copy_private "$session/mac" "$mac_dest" "$mac_size" "$mac_hash"; fi
    if [ "$key_size" != 0 ]; then copy_private "$session/mplc.key" "$key_dest" "$key_size" "$key_hash"; fi
    sync || die 'restore sync failed'
    umount "$view" || die 'cannot commit restored root'
    mounted=
    mount -t ext4 -o ro,noload,nodev,nosuid,noexec "${target}p2" "$view" || die 'cannot verify restored root'
    mounted=$view
    restore_layout || die 'restore layout changed'
    session_ok || die 'restore identity check failed'
    if [ "$mac_size" != 0 ]; then read_private "$mac_dest" "$mac_size" "$mac_hash" || die 'MAC restore failed'; fi
    if [ "$key_size" != 0 ]; then read_private "$key_dest" "$key_size" "$key_hash" || die 'license file restore failed'; fi
    umount "$view" || die 'cannot release restored root'
    mounted=
    rm "$marker" || die 'cannot close installation'
    sync || die 'cannot sync completed installation'
    stage 'RESTORED: file checks passed; confirm MPLC separately after boot'
}
