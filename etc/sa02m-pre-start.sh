#!/bin/bash
# Ранний запуск (PRE-START): i2c-2/PCA9536 (бипер+LED), RTC, eth_link индикация.
# Питание USB VBUS теперь держится отдельным юнитом sa02m-usb-vbus.service
# (Type=simple, gpioset -m signal 0 268=1). Так `gpioset` не убивается вместе
# с oneshot-скриптом (KillMode=control-group), как это было раньше в
# `sa02m_boot_usb_vbus_on`, и линия 268 удерживается на всём boot pipeline.
# Не использует set -e: сбой опциональных шагов не должен ломать загрузку.
set -u

logp() {
  logger -t sa02m-pre-start -- "$*" 2>/dev/null || true
}

# The canonical service invokes these modes only after the rename pass. GPIO,
# RTC and reboot logging belong only to the normal pre-start invocation.
if [[ ${1:-} == --mac-only || ${1:-} == --late-mac ]]; then
SA02M_MAC_MODE=$1
SA02M_SID_NVMEM=/sys/bus/nvmem/devices/sunxi-sid0/nvmem

sa02m_mac_from_sid() {
  local sid_hex b2 b3 b4 b5
  [ -r "$SA02M_SID_NVMEM" ] || return 1
  sid_hex=$(od -An -tx1 -N16 "$SA02M_SID_NVMEM" 2>/dev/null | tr -d ' \n')
  [[ "$sid_hex" =~ ^[0-9a-f]{32}$ ]] || return 1
  b2=${sid_hex:24:2}; b3=${sid_hex:26:2}; b4=${sid_hex:28:2}; b5=${sid_hex:30:2}
  case "$b2$b3$b4$b5" in 00000000|ffffffff) return 1 ;; esac
  # Preserve the historical even address for previously unbound boards only.
  b5=$(printf '%02x' $(( 0x$b5 & 0xfe )))
  printf '02:53:%s:%s:%s:%s\n' "$b2" "$b3" "$b4" "$b5"
}

sa02m_mac_valid() {
  [[ $1 =~ ^([0-9a-f]{2}:){5}[0-9a-f]{2}$ && $1 != 00:00:00:00:00:00 ]] &&
    (( (16#${1:0:2} & 1) == 0 ))
}

sa02m_mac_next() {
  local -a octets
  local mac=${1,,} i value
  sa02m_mac_valid "$mac" || return 1
  IFS=: read -r -a octets <<< "$mac"
  for ((i=5; i>=0; i--)); do
    value=$((16#${octets[i]} + 1))
    printf -v 'octets[i]' '%02x' "$((value & 255))"
    (( value == 256 )) || break
  done
  (( i >= 0 )) || return 1
  local IFS=:
  mac=${octets[*]}
  sa02m_mac_valid "$mac" || return 1
  printf '%s\n' "$mac"
}

sa02m_select_mac() {
  local conf=/etc/sa02m-mac.conf line key value next
  local seen0="" seen1="" pattern="^[[:blank:]]*SA02M_MAC_ETH([01])[[:blank:]]*=[[:blank:]]*(['\"]?)([0-9a-fA-F:]*)(['\"]?)([[:blank:]]+#.*)?[[:blank:]]*$"
  SA02M_MAC_ETH0="" SA02M_MAC_ETH1=""
  if [[ -e $conf || -L $conf ]]; then
    [[ -f $conf && ! -L $conf && -r $conf ]] || return 1
    # Bash read normally discards NUL bytes. Reject them and oversized input.
    if IFS= read -r -d '' -n 4097 line < "$conf"; then return 1; fi
    while IFS= read -r line || [[ -n $line ]]; do
      line=${line%$'\r'}
      [[ $line =~ ^[[:blank:]]*(#.*)?$ ]] && continue
      [[ $line =~ $pattern && ${BASH_REMATCH[2]} == "${BASH_REMATCH[4]}" ]] || return 1
      key=${BASH_REMATCH[1]}
      value=${BASH_REMATCH[3],,}
      if [[ $key == 0 ]]; then
        [[ -z $seen0 ]] || return 1
        seen0=1; SA02M_MAC_ETH0=$value
      else
        [[ -z $seen1 ]] || return 1
        seen1=1; SA02M_MAC_ETH1=$value
      fi
    done < "$conf"
  fi
  if [[ -z $SA02M_MAC_ETH0 ]]; then
    [[ -z $SA02M_MAC_ETH1 ]] || return 1
    SA02M_MAC_ETH0=$(sa02m_mac_from_sid) || return 1
  fi
  next=$(sa02m_mac_next "$SA02M_MAC_ETH0") || return 1
  [[ -z $SA02M_MAC_ETH1 || $SA02M_MAC_ETH1 == "$next" ]] || return 1
  SA02M_MAC_ETH1=$next
}

sa02m_mac_apply() {
  local iface want cur flags was_up failed=0
  for iface in eth0 eth1; do
    if [[ $iface == eth0 ]]; then
      [[ ${1:-} != --late-mac ]] || continue
      want=$SA02M_MAC_ETH0
    else
      [[ -e /sys/class/net/eth1/address ]] || continue
      want=$SA02M_MAC_ETH1
    fi
    cur=$(cat "/sys/class/net/$iface/address" 2>/dev/null) || return 1
    [[ $cur == "$want" ]] && continue
    if ! IFS= read -r flags 2>/dev/null < "/sys/class/net/$iface/flags" \
      || [[ ! "$flags" =~ ^0x[0-9a-fA-F]{1,8}$ ]]; then
      logp "MAC: не удалось определить административное состояние $iface, адрес сохраняется"
      return 1
    fi
    was_up=$((flags & 1))
    if (( was_up )) && ! ip link set dev "$iface" down 2>/dev/null; then
      logp "MAC: не удалось опустить $iface для смены адреса"
      return 1
    fi
    if ! ip link set dev "$iface" address "$want" 2>/dev/null; then
      logp "MAC: не удалось задать адрес $iface"
      failed=1
    fi
    if (( was_up )) && ! ip link set dev "$iface" up 2>/dev/null; then
      logp "MAC: не удалось восстановить состояние UP на $iface"
      return 1
    fi
    (( failed == 0 )) && [[ $(cat "/sys/class/net/$iface/address") == "$want" ]] || return 1
  done
  return 0
}

sa02m_publish_boot_mac() {
  SA02M_MAC_CONFIRMED=no
  local net=/sys/class/net ready=/run/sa02m-eth0-mac-ready index other address tmp late=0
  [[ ${SA02M_MAC_MODE:-} != --late-mac ]] || late=1
  if (( !late )); then rm -f "$ready" || return 1; fi
  sa02m_select_mac || return 1
  index=$(cat "$net/eth0/ifindex" 2>/dev/null) || return 1
  [[ $index =~ ^[1-9][0-9]*$ ]] || return 1
  if (( late )); then
    [[ -f $ready && ! -L $ready && $(cat "$ready") == "$index $SA02M_MAC_ETH0" &&
        $(cat "$net/eth0/address") == "$SA02M_MAC_ETH0" ]] || return 1
  fi
  for other in "$net"/*/address; do
    [[ $other == "$net/eth0/address" || $other == "$net/eth1/address" ]] && continue
    address=$(cat "$other" 2>/dev/null) || continue
    [[ $address != "$SA02M_MAC_ETH0" && $address != "$SA02M_MAC_ETH1" ]] || return 1
  done
  sa02m_mac_apply "${SA02M_MAC_MODE:-}" || return 1
  [[ $(cat "$net/eth0/address") == "$SA02M_MAC_ETH0" &&
      $(cat "$net/eth0/ifindex") == "$index" ]] || return 1
  if [[ -d "$net/eth1" ]]; then
    [[ $(cat "$net/eth1/address") == "$SA02M_MAC_ETH1" ]] || return 1
  fi
  if (( late )); then SA02M_MAC_CONFIRMED=yes; return 0; fi
  [[ -x /usr/local/sbin/sa02m-eth-early.sh ]] || return 1
  umask 077
  tmp=$(mktemp "$ready.XXXXXX") || return 1
  if ! printf '%s %s\n' "$index" "$SA02M_MAC_ETH0" > "$tmp" || ! mv -T "$tmp" "$ready"; then
    rm -f "$tmp"
    return 1
  fi
  SA02M_MAC_CONFIRMED=yes
}
sa02m_publish_boot_mac || true
if [[ $SA02M_MAC_CONFIRMED != yes ]]; then
  logp "MAC: не удалось подтвердить адреса Ethernet"
  exit 1
fi
exit 0
fi

# ── i2c-2 (PCA9536): recovery + boot indication (сразу после USB, до journal/RTC) ──
# Раньше бипер/LED давал ca_02m.service (After=network.target ≈ 50+ с). Теперь здесь.
#
# PCA9536 active-LOW, reg 0x01: bit2=0 → buzzer, bit3=0 → blue OK (как ca_02m.sh / i2cset).
I2C2_PDEV="1c2b800.i2c"
I2C2_SCL_LINE=256
I2C2_SDA_LINE=257
PCA9536_OFF=0x0f

sa02m_hw_backend_disabled() {
  local backend=""
  if [ -f /etc/sa02m_hw.conf ]; then
    # shellcheck source=/dev/null
    . /etc/sa02m_hw.conf 2>/dev/null || true
    backend="${SA02M_HW_BACKEND:-}"
  fi
  [ "$backend" = "disabled" ]
}

sa02m_pca9536_boot_indication() {
  local i
  [ -c /dev/i2c-2 ] || return 1

  i2cset -y 2 0x41 0x03 0x00 2>/dev/null \
    || i2cset -y 2 0x41 0x03 0xf0 2>/dev/null \
    || return 1

  i2cset -y 2 0x41 0x01 0x0B 2>/dev/null || true
  sleep 0.2
  i2cset -y 2 0x41 0x01 "$PCA9536_OFF" 2>/dev/null || true

  for i in 1 2 3; do
    i2cset -y 2 0x41 0x01 0x07 2>/dev/null || true
    sleep 0.5
    i2cset -y 2 0x41 0x01 "$PCA9536_OFF" 2>/dev/null || true
    sleep 0.5
  done

  i2cset -y 2 0x41 0x01 0xff 2>/dev/null || true
  logp "i2c-2: PCA9536 boot indication (beep + 3x blue blink)"
}

# I2C bus clear (NXP UM10204 §3.1.16), run with the controller unbound: a slave
# cut off mid-byte by an unclean reset keeps SDA low and every later transfer
# times out («mv64xxx: I2C bus locked»). Clock SCL until the slave lets SDA go
# (at most 9 pulses), then generate a STOP. HIGH is never driven: it is the
# line RELEASED — `gpioget` requests it as an input and the pull-up raises it,
# which is the open-drain behaviour the bus expects and cannot fight a slave.
# Until 2026-09-30 this loop called `gpioset …=0` nine times and never let SCL
# rise, so no clock reached the slave and the bus stayed dead for the whole
# boot (1.136: every PCA9536 read failed for hours). Tested by
# scripts/dev/test-i2c2-recovery.sh with a simulated slave.
sa02m_i2c2_gpio_recover() {
  # Scope helpers and failure exits to this recovery attempt.
  (
    local clocks=0 started=0 sample
    fail_clear() {
      if (( started )); then
        # A failed command may still have changed the pin direction.
        gpioget 0 "$I2C2_SDA_LINE" >/dev/null 2>&1 || true
        gpioget 0 "$I2C2_SCL_LINE" >/dev/null 2>&1 || true
      fi
      logp "i2c-2: $1 (confirmed clocks=$clocks)"
      exit 1
    }
    read_line() {
      if ! sample=$(gpioget 0 "$2" 2>/dev/null) || [[ "$sample" != [01] ]]; then
        fail_clear "$1 read failed"
      fi
    }
    require_scl_high() {
      read_line SCL "$I2C2_SCL_LINE"
      [ "$sample" = 1 ] || fail_clear "SCL held low"
    }
    pull_scl_low() {
      gpioset 0 "${I2C2_SCL_LINE}=0" 2>/dev/null || fail_clear "SCL drive low failed"
    }

    read_line SDA "$I2C2_SDA_LINE"
    if [ "$sample" = 1 ]; then
      require_scl_high
      exit 0
    fi
    logp "i2c-2: SDA stuck low — GPIO bus clear"
    started=1
    while (( clocks < 9 )); do
      pull_scl_low
      require_scl_high
      clocks=$((clocks + 1))
      read_line SDA "$I2C2_SDA_LINE"
      [ "$sample" = 1 ] && break
    done
    [ "$sample" = 1 ] || fail_clear "SDA still low"

    # Bracket SDA release with SCL samples. gpioset may not hold a line
    # after exit, so these checks cannot prove the physical STOP waveform.
    pull_scl_low
    gpioset 0 "${I2C2_SDA_LINE}=0" 2>/dev/null || fail_clear "SDA drive low failed"
    require_scl_high
    read_line SDA "$I2C2_SDA_LINE"
    [ "$sample" = 1 ] || fail_clear "SDA still low on release"
    require_scl_high
    logp "i2c-2: SDA released after $clocks SCL pulse(s) — STOP requested, both lines sampled high"
  )
}

sa02m_i2c2_recover_and_init() {
  local drv try

  for drv in /sys/bus/platform/drivers/mv64xxx_i2c \
             /sys/bus/platform/drivers/i2c-sunxi; do
    [ -d "${drv}/${I2C2_PDEV}" ] || continue
    logp "i2c-2: unbinding ${I2C2_PDEV} to stop IRQ storm"
    printf '%s' "$I2C2_PDEV" > "${drv}/unbind" 2>/dev/null || true
    break
  done
  sleep 0.15

  if command -v gpioset >/dev/null 2>&1 && command -v gpioget >/dev/null 2>&1; then
    sa02m_i2c2_gpio_recover || true
  fi

  touch /run/sa02m-i2c2-recovered

  for drv in /sys/bus/platform/drivers/mv64xxx_i2c \
             /sys/bus/platform/drivers/i2c-sunxi; do
    [ -f "${drv}/bind" ] || continue
    printf '%s' "$I2C2_PDEV" > "${drv}/bind" 2>/dev/null && \
      logp "i2c-2: driver rebound via $(basename "$drv")" && break
  done

  for try in 1 2 3 4 5; do
    [ -c /dev/i2c-2 ] && break
    sleep 0.3
  done
  [ -c /dev/i2c-2 ] || { logp "i2c-2: /dev/i2c-2 not available"; return 1; }

  sa02m_pca9536_boot_indication || logp "i2c-2: PCA9536 boot indication failed"
}

if sa02m_hw_backend_disabled; then
  logp "i2c-2: skipped (SA02M_HW_BACKEND=disabled)"
elif [ -e "/sys/bus/platform/devices/${I2C2_PDEV}" ]; then
  sa02m_i2c2_recover_and_init || true
fi

# ── Reboot reason logger (фон — journalctl -b -1 тормозит ранний старт) ─────
SA02M_REBOOT_LOG=/var/log/sa02m-reboot-reason.log
SA02M_CLEAN_MARKER=/var/lib/sa02m-clean-shutdown

(
  {
    echo ""
    echo "════════════════════════════════════════════════════════"
    echo "  Boot: $(date '+%Y-%m-%d %H:%M:%S')"

    if [ -f "$SA02M_CLEAN_MARKER" ]; then
      prev_reason=$(cat "$SA02M_CLEAN_MARKER" 2>/dev/null)
      echo "  prev shutdown: CLEAN ($prev_reason)"
      logp "prev shutdown: CLEAN ($prev_reason)"
    else
      echo "  prev shutdown: UNEXPECTED (watchdog / power loss / kernel panic)"
      logp "REBOOT REASON: unexpected — no clean-shutdown marker"
    fi
    rm -f "$SA02M_CLEAN_MARKER" 2>/dev/null || true

    for wd_bs in /sys/class/watchdog/watchdog*/bootstatus; do
      [ -r "$wd_bs" ] || continue
      val=$(cat "$wd_bs" 2>/dev/null)
      if [ "$val" = "0" ]; then
        echo "  watchdog bootstatus: 0 (normal)"
      else
        echo "  watchdog bootstatus: $val  ← WATCHDOG HW RESET"
        logp "REBOOT REASON: hardware watchdog fired (bootstatus=$val)"
      fi
    done

    if ls /sys/fs/pstore/*.txt 2>/dev/null | grep -q .; then
      echo "  pstore: CRASH DUMP FOUND"
      logp "REBOOT REASON: kernel crash dump in pstore"
    fi

    i2c_buses=$(ls /sys/bus/i2c/devices/ 2>/dev/null | grep '^i2c-' | tr '\n' ' ')
    echo "  i2c buses: $i2c_buses"

    echo "  --- prev boot last 80 lines ---"
    journalctl -b -1 --no-pager -n 80 -o short-monotonic 2>/dev/null \
      || echo "  (no previous boot journal available)"
    echo "  --- end ---"
    echo "════════════════════════════════════════════════════════"
  } >> "$SA02M_REBOOT_LOG" 2>/dev/null || true

  sz=$(stat -c%s "$SA02M_REBOOT_LOG" 2>/dev/null || echo 0)
  if [ "$sz" -gt 1048576 ]; then
    tmp="${SA02M_REBOOT_LOG}.tmp"
    tail -c 524288 "$SA02M_REBOOT_LOG" > "$tmp" 2>/dev/null && mv "$tmp" "$SA02M_REBOOT_LOG" 2>/dev/null || true
  fi
) &

# ── RTC: DS3231 на i2c-1 ───────────────────────────────────────────────────
HCTOSYS_DEVICE=rtc0
HWC=/sbin/hwclock
[ -x "$HWC" ] || HWC=/usr/sbin/hwclock
[ -x "$HWC" ] || HWC=$(command -v hwclock 2>/dev/null || true)
[ -n "${HWC:-}" ] || HWC=""

if [ ! -e /dev/rtc1 ] && [ -w /sys/class/i2c-adapter/i2c-1/new_device ]; then
  if [ ! -d /sys/bus/i2c/devices/1-0068 ]; then
    echo ds3231 0x68 > /sys/class/i2c-adapter/i2c-1/new_device 2>/dev/null \
      || logp "ds3231 new_device failed"
  fi
  for try in 1 2 3; do
    [ -c /dev/rtc1 ] && break
    sleep 0.5
  done
fi
# Load DS3231 → system clock only if the year is plausible (2020–2035).
# fake-hwclock.service already loaded fake-hwclock.data earlier; DS3231
# overrides it when its time is valid and ≥ the fake-hwclock timestamp.
# --utc is spelled on both calls: with no frame flag hwclock takes the format
# from /etc/adjtime, a file this repo never writes (UTC rationale below).
if [ -n "$HWC" ] && [ -c /dev/rtc1 ]; then
  DS3231_STR=$("$HWC" --show --utc --rtc /dev/rtc1 2>/dev/null | head -1)
  DS3231_YEAR=$(echo "$DS3231_STR" | awk '{print substr($1,1,4); exit}')
  if [ -n "$DS3231_YEAR" ] && [ "$DS3231_YEAR" -ge 2020 ] && \
     [ "$DS3231_YEAR" -le 2035 ] 2>/dev/null; then
    if "$HWC" -s --utc -f /dev/rtc1 >/dev/null 2>&1; then
      HCTOSYS_DEVICE=rtc1
      logp "RTC: DS3231 loaded — $(date '+%Y-%m-%d %H:%M:%S') (year=${DS3231_YEAR})"
    fi
  else
    logp "RTC: DS3231 year=${DS3231_YEAR:-?} invalid — keeping fake-hwclock time"
  fi
elif [ -f /usr/local/lib/sa02m-lib-rtc.sh ]; then
  # shellcheck source=/dev/null
  . /usr/local/lib/sa02m-lib-rtc.sh
  if DS3231_STR=$(read_rtc_datetime 2>/dev/null); then
    DS3231_YEAR=${DS3231_STR%%-*}
    if [ -n "$DS3231_YEAR" ] && [ "$DS3231_YEAR" -ge 2020 ] && \
       [ "$DS3231_YEAR" -le 2035 ] 2>/dev/null; then
      # Чип держит UTC (как и /etc/adjtime): раньше здесь был `date -s`,
      # то есть значение трактовалось как местное время — при TZ=MSK это
      # давало расхождение в 3 часа между путём hwclock (/dev/rtc1) и
      # запасным путём i2cget. Единый формат — UTC.
      if date -u -s "$DS3231_STR" >/dev/null 2>&1; then
        logp "RTC: DS3231 loaded via I2C (UTC) — $(date '+%Y-%m-%d %H:%M:%S %Z') (year=${DS3231_YEAR})"
      fi
    else
      logp "RTC: DS3231 I2C year=${DS3231_YEAR:-?} invalid — keeping fake-hwclock time"
    fi
  fi
fi
# Point /dev/rtc symlink at the authoritative source (DS3231 when present).
if [ -c "/dev/${HCTOSYS_DEVICE}" ]; then
  rm -f /dev/rtc
  ln -sf "/dev/${HCTOSYS_DEVICE}" /dev/rtc 2>/dev/null || true
fi
# Write-back at boot is intentionally omitted: writing DS3231 with the just-
# loaded DS3231 time is a no-op. sa02m-rtc-sync.timer will write the
# NTP-corrected time 5 min after boot and then every 30 min.

# ── Link LEDs (platform gpio-led) — 3 моргания основного, затем sync по variant ─
# sa02m-1eth: eth0_link←eth0; sa02m-2eth: eth0_link←eth1, eth1_link←eth0.
LED_LIB=/usr/local/lib/sa02m-eth-led-lib.sh
if [ -f "$LED_LIB" ]; then
  # shellcheck disable=SC1090
  . "$LED_LIB"
  led=/sys/class/leds/eth0_link
  if [ -d "$led" ]; then
    echo none > "$led/trigger" 2>/dev/null || true
    for i in 1 2 3; do
      echo 1 > "$led/brightness" 2>/dev/null || true
      sleep 0.5
      echo 0 > "$led/brightness" 2>/dev/null || true
      sleep 0.5
    done
    sa02m_led_sync_all
  fi
fi

# ── Kernel desired vs running (diagnostic after reboot) ─────────────────────
if [ -f /etc/sa02m_kernel.conf ]; then
  # shellcheck disable=SC1091
  . /etc/sa02m_kernel.conf 2>/dev/null || true
  _kr=$(uname -r 2>/dev/null || true)
  _run=smp
  case "$_kr" in *-rt*|*rt[0-9]*) _run=rt ;; esac
  if [ -n "${SA02M_KERNEL_DESIRED:-}" ] && [ "$SA02M_KERNEL_DESIRED" != "$_run" ]; then
    logp "kernel mismatch: running=$_run desired=$SA02M_KERNEL_DESIRED (reboot pending or switch failed?)"
  fi
fi

exit 0
