#!/bin/bash
# sa02m-rtc-sync.sh — sync system clock → DS3231 (rtc1) + fake-hwclock.
#
# Called by:
#   sa02m-rtc-sync.timer  — every 30 min (first at 5 min after boot)
#   sa02m-pre-start.service ExecStop — at shutdown/reboot
#
# Algorithm:
#   1. Write current system time to external RTC via hwclock (/dev/rtc1) or
#      I2C fallback (DS3231/PCF8563) when kernel driver is absent.
#   2. Save fake-hwclock as secondary backup.
#   3. Log NTP sync status (stratum) for diagnostics.
set -u

log() { logger -t sa02m-rtc-sync -- "$*" 2>/dev/null || true; }

sa02m_rtc_load_lib() {
    local f
    for f in /usr/local/lib/sa02m-lib-rtc.sh /var/www/network_config/cgi-bin/lib_rtc.sh; do
        if [ -f "$f" ]; then
            # shellcheck source=/dev/null
            . "$f"
            return $?
        fi
    done
    return 1
}

# Early boot registers a possible DS3231 even on boards without the chip.
# After a failed write, distinguish an unpopulated I2C address (ENXIO)
# from a device which answered, a timeout, or an unavailable diagnostic.
sa02m_rtc_optional_absent() {
    local chip probe
    [ ! -c /dev/rtc1 ] || return 1
    [ -d /sys/bus/i2c/devices ] && [ -r /sys/bus/i2c/devices ] && [ -x /sys/bus/i2c/devices ] || return 1
    for chip in ds3231 pcf8563; do
        sa02m_rtc_find_i2c_chip "$chip" || continue
        probe=$(LC_ALL=C sa02m_rtc_timeout_run 3 i2ctransfer -y \
            "$SA02M_RTC_I2C_BUS" "r1@$SA02M_RTC_I2C_ADDR" 2>&1) && return 1
        [ "$probe" = 'Error: Sending messages failed: No such device or address' ] || return 1
    done
    return 0
}

# ── NTP sync status ───────────────────────────────────────────────────────
STRATUM=$(chronyc tracking 2>/dev/null | awk '/^Stratum[[:space:]]*:/{print $3; exit}')
if [ -n "$STRATUM" ] && [ "$STRATUM" -gt 0 ] && [ "$STRATUM" -lt 15 ] 2>/dev/null; then
    SYNC_INFO="NTP synced stratum=${STRATUM}"
else
    SYNC_INFO="NTP not synced"
fi

# ── Write system time → external RTC ─────────────────────────────────────
result=0
if ! sa02m_rtc_load_lib; then
    log "RTC synchronization library unavailable (${SYNC_INFO})"
    result=1
elif sync_rtc_from_system; then
    log "RTC updated via I2C/hwclock (${SYNC_INFO}) — $(date '+%Y-%m-%d %H:%M:%S %Z')"
elif sa02m_rtc_optional_absent; then
    log "RTC update skipped: no external RTC (${SYNC_INFO})"
else
    log "RTC update failed (${SYNC_INFO})"
    result=1
fi

# ── fake-hwclock backup ───────────────────────────────────────────────────
if fake-hwclock save 2>/dev/null; then
    log "fake-hwclock saved"
else
    log "fake-hwclock save failed"
    result=1
fi
exit "$result"
