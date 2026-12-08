#!/bin/bash
# sa02m-rtc-sync.sh — persist chrony-synchronised system time to RTC and backup.
#
# Shared automatic path: sa02m-rtc-sync.service (timer) and sa02m-pre-start
# ExecStop. An offline/unsynchronised host keeps these copies intact. The
# operator's manual time form uses lib_rtc.sh directly, without NTP.
set -u

log() {
    logger -t sa02m-rtc-sync -- "$*" 2>/dev/null \
        || printf 'sa02m-rtc-sync: %s\n' "$*" >&2
}

sa02m_rtc_load_lib() {
    local f
    for f in /usr/local/lib/sa02m-lib-rtc.sh /var/www/network_config/cgi-bin/lib_rtc.sh; do
        if [ -f "$f" ]; then
            # shellcheck source=/dev/null
            . "$f" || return 1
            declare -F sync_rtc_from_system >/dev/null
            return $?
        fi
    done
    return 1
}

chrony_synced_stratum() {
    # "Normal" alone is insufficient: chrony's local reference can masquerade
    # as a synchronized server (7F7F0101). Unknown/malformed tracking output
    # must not authorize writes. Leap announcements still mean synchronized.
    LC_ALL=C awk '
        function value(line) {
            sub(/^[^:]*:[[:space:]]*/, "", line)
            sub(/[[:space:]]*$/, "", line)
            return line
        }
        /^[[:space:]]*Reference ID[[:space:]]*:/ { refs++; ref = value($0) }
        /^[[:space:]]*Stratum[[:space:]]*:/ { strata++; stratum = value($0) }
        /^[[:space:]]*Leap status[[:space:]]*:/ { leaps++; leap = value($0) }
        END {
            split(ref, fields, /[[:space:]]+/)
            id = toupper(fields[1])
            if (refs != 1 || strata != 1 || leaps != 1 ||
                length(id) != 8 || id !~ /^[[:xdigit:]]+$/ ||
                id == "00000000" || id == "7F7F0101" ||
                ref !~ /^[[:xdigit:]]+([[:space:]]+\([^()]*\))?$/ ||
                stratum !~ /^([1-9]|1[0-5])$/ ||
                (leap != "Normal" && leap != "Insert second" && leap != "Delete second"))
                exit 1
            print stratum
        }
    '
}

# Do not hide a failed or timed-out chronyc behind the parser's exit status.
# -n suppresses name lookup. No clock-saving commands before the decision.
if TRACKING=$(LC_ALL=C timeout -k 1s 3s chronyc -n tracking 2>/dev/null); then
    if ! STRATUM=$(chrony_synced_stratum <<< "$TRACKING"); then
        log "status=skipped reason=chrony-not-synchronised-or-unrecognised no_clock_write=1"
        exit 0
    fi
else
    log "status=skipped reason=chrony-tracking-failed rc=$? no_clock_write=1"
    exit 0
fi

# An external RTC is optional; still try the backup if that write (or loading
# the RTC library) fails. One completed write is degraded, neither is failure.
RTC_RC=0
FAKE_RC=0
if sa02m_rtc_load_lib; then
    sync_rtc_from_system || RTC_RC=$?
else
    RTC_RC=127
fi
timeout -k 1s 5s fake-hwclock save 2>/dev/null || FAKE_RC=$?

if [ "$RTC_RC" -eq 0 ] && [ "$FAKE_RC" -eq 0 ]; then
    STATUS=saved
elif [ "$RTC_RC" -eq 0 ] || [ "$FAKE_RC" -eq 0 ]; then
    STATUS=degraded
else
    STATUS=failed
fi
log "status=$STATUS stratum=$STRATUM rtc_rc=$RTC_RC fake_hwclock_rc=$FAKE_RC"
[ "$STATUS" != failed ]
