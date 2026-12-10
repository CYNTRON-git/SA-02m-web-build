#!/bin/bash
# comment-mutation-proof-exempt: runs the service script against simulated I/O outcomes and checks its exit status and backup action.
# Exercise the service entry point with each external RTC and backup outcome.
set -eu
repo=$(cd "$(dirname "$0")/../.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/bin" "$tmp/i2c-devices"
sed -e "s|/usr/local/lib/sa02m-lib-rtc.sh|$tmp/lib.sh|g" \
    -e "s|/var/www/network_config/cgi-bin/lib_rtc.sh|$tmp/missing.sh|g" \
    -e "s|/sys/bus/i2c/devices|$tmp/i2c-devices|g" \
    -e "s|/dev/rtc1|$tmp/rtc1|g" "$repo/etc/sa02m-rtc-sync.sh" > "$tmp/sync"
cat > "$tmp/lib.sh" <<'LIB'
sync_rtc_from_system() { test "$RTC" = ok; }
sa02m_rtc_find_i2c_chip() {
    test "$RTC" != absent && test "$1" = ds3231 || return 1
    SA02M_RTC_I2C_BUS=1
    SA02M_RTC_I2C_ADDR=0x68
}
sa02m_rtc_timeout_run() { shift; "$@"; }
LIB
cat > "$tmp/bin/i2ctransfer" <<'PROBE'
#!/bin/sh
case "$RTC" in
    nack) echo 'Error: Sending messages failed: No such device or address' >&2; exit 1 ;;
    timeout) echo 'Error: Sending messages failed: Connection timed out' >&2; exit 1 ;;
    responds) echo '0x12'; exit 0 ;;
    *) exit 99 ;;
esac
PROBE
cat > "$tmp/bin/fake-hwclock" <<'BACKUP'
#!/bin/sh
echo backup >> "$AUDIT"
test "$BACKUP" = ok
BACKUP
cat > "$tmp/bin/logger" <<'LOG'
#!/bin/sh
echo "$*" >> "$AUDIT"
LOG
cat > "$tmp/bin/chronyc" <<'CLOCK'
#!/bin/sh
echo 'Stratum : 3'
CLOCK
chmod +x "$tmp/bin/"*
export PATH="$tmp/bin:$PATH" AUDIT="$tmp/audit"
check() {
    local rtc=$1 backup=$2 wanted=$3 message=$4 rc=0
    : > "$AUDIT"
    RTC=$rtc BACKUP=$backup bash "$tmp/sync" || rc=$?
    if [ "$rc" != "$wanted" ] || ! grep -Fq "$message" "$AUDIT" || ! grep -qx backup "$AUDIT"; then
        cat "$AUDIT" >&2
        echo "FAIL rtc=$rtc backup=$backup exit=$rc expected=$wanted message=$message" >&2
        exit 1
    fi
    echo "ok  rtc=$rtc backup=$backup exit=$rc"
}
check timeout ok 1 "RTC update failed"
check responds ok 1 "RTC update failed"
check ok ok 0 "RTC updated"
check absent ok 0 "no external RTC"
check nack ok 0 "no external RTC"
check absent failed 1 "fake-hwclock save failed"
check ok failed 1 "fake-hwclock save failed"
rmdir "$tmp/i2c-devices"
check absent ok 1 "RTC update failed"
mv "$tmp/lib.sh" "$tmp/no-lib"
check absent ok 1 "library unavailable"
