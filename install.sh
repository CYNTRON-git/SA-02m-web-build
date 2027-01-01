#!/bin/bash
# ═══════════════════════════════════════════════════════════════════════════
# СА-02м  •  Installer  v1.0.3
# Дата: 2026
# Использование: sudo ./install.sh [--ip X.X.X.X] [--port 9999] [--pass cyntron]
#                                  [--canonical-iface-now] [--no-gw-repair]
#                                  [--refresh] [--with-optional]
#   --no-gw-repair (или SA02M_SKIP_GW_REPAIR=1) — не дописывать отсутствующие
#   gateway/dns-nameservers в существующий /etc/network/interfaces.d/ethN.conf.
#   Для сети, где шлюза нет намеренно (изолированный сегмент).
#   --refresh (или SA02M_INSTALL_MODE=refresh) — режим обновления: сторонние
#   стеки не ставятся/не включаются, состояние служб сохраняется
#   (docs/contracts/installer-refresh-policy.md).
#   --with-optional (или SA02M_WITH_OPTIONAL=1) — явно ставить/обновлять
#   сторонние стеки, в т.ч. отключённые оператором.
#   --with-homekit (или SA02M_WITH_HOMEKIT=1) — установить мост Apple HomeKit
#   (sa02m-homekit; опционально, не входит в заводской образ, служба выключена
#   до включения на карточке). Уже установленный мост обновляется и без флага;
#   SA02M_SKIP_HOMEKIT=1 — не трогать его вовсе.
#   --with-homeconnect (или SA02M_WITH_HOMECONNECT=1) — установить клиент
#   BSH Home Connect (sa02m-homeconnect; только чтение, опционально, не входит
#   в заводской образ, служба выключена до включения на карточке). Уже
#   установленный клиент обновляется и без флага; SA02M_SKIP_HOMECONNECT=1 —
#   не трогать его вовсе.
#   --skip-module <ID> / --keep-module <ID> (повторяемые) — профиль установки
#   платы /etc/sa02m_install_profile.conf: модуль с skip не ставится, не
#   обновляется ни установщиком, ни OTA, а уже стоящий удаляется (данные
#   остаются); keep возвращает его. ID: AGENT_API
#   (docs/contracts/install-profile.md).
# ═══════════════════════════════════════════════════════════════════════════
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ "${SA02M_INSTALL_GUARDED:-0}" != 1 ]; then
    exec python3 "$SCRIPT_DIR/scripts/install-maintenance.py" "$SCRIPT_DIR/install.sh" "$@"
fi
export LOG_FILE="/var/log/sa02m_install.log"

# ── Parse arguments ────────────────────────────────────────────────────────
export NETMASK="255.255.255.0"
export DNS_SERVERS="77.88.8.8 77.88.8.1"
export NET_IFACE="eth0"
# Panel port: set by --port only; its home is /etc/sa02m_web_port.conf
# (etc/sa02m-web-port-lib.sh). Resolved after lib.sh is sourced.
_ARG_PORT=""
export WEB_ROOT="/var/www/network_config"
export ADMIN_PASS="cyntron"
export SA02M_SERIAL_PROFILE=""
export SA02M_HW_VARIANT=""
# Opt-in: rename end0/end1 -> eth0/eth1 during THIS run instead of at the next
# boot. Renaming a live interface drops the management link (SSH), so a board
# without console access must always use the deferred default.
export SA02M_CANONICAL_IFACE_NOW="${SA02M_CANONICAL_IFACE_NOW:-0}"
# Opt-out: 02-network.sh дописывает ОТСУТСТВУЮЩИЕ gateway/dns-nameservers в уже
# существующий конфиг интерфейса. Оператору изолированного сегмента, где шлюза
# нет намеренно, нужен документированный выключатель, а не спор с установщиком
# на каждом обновлении.
export SA02M_SKIP_GW_REPAIR="${SA02M_SKIP_GW_REPAIR:-0}"
# IP_ADDRESS and GATEWAY are resolved after lib.sh is sourced (variant-aware defaults)
_ARG_IP=""
_ARG_GW=""
# --pass given on this run: the summary reports it as applied or ignored (it
# applies only when /etc/sa02m_web.env is absent — scripts/03-webserver.sh).
_ARG_PASS_SET=0
# Install profile flags, validated after lib.sh is sourced (sa02m_profile_apply_cli).
_PROFILE_SKIP=""
_PROFILE_KEEP=""

while [[ $# -gt 0 ]]; do
    case $1 in
        --ip)      _ARG_IP="$2";             shift 2 ;;
        --mask)    NETMASK="$2";             shift 2 ;;
        --gw)      _ARG_GW="$2";             shift 2 ;;
        --port)    _ARG_PORT="$2";           shift 2 ;;
        --pass)    ADMIN_PASS="$2"; _ARG_PASS_SET=1; shift 2 ;;
        --serial-profile) SA02M_SERIAL_PROFILE="$2"; shift 2 ;;
        --variant) SA02M_HW_VARIANT="$2";   shift 2 ;;
        --canonical-iface-now) SA02M_CANONICAL_IFACE_NOW="1"; shift ;;
        --no-gw-repair) SA02M_SKIP_GW_REPAIR="1"; shift ;;
        --refresh) SA02M_INSTALL_MODE="refresh"; shift ;;
        --with-optional) SA02M_WITH_OPTIONAL="1"; shift ;;
        --with-homekit) SA02M_WITH_HOMEKIT="1"; shift ;;
        --with-homeconnect) SA02M_WITH_HOMECONNECT="1"; shift ;;
        --skip-module) _PROFILE_SKIP="$_PROFILE_SKIP ${2:--}"; shift $(( $# > 1 ? 2 : 1 )) ;;
        --keep-module) _PROFILE_KEEP="$_PROFILE_KEEP ${2:--}"; shift $(( $# > 1 ? 2 : 1 )) ;;
        *)         shift ;;
    esac
done

# ── Install mode (docs/contracts/installer-refresh-policy.md) ──────────────
# full (default) — the fresh-board install, byte-for-byte today's behaviour.
# refresh — update-in-place: third-party stacks are never installed/enabled,
# application service state is preserved. Env form (SA02M_INSTALL_MODE=refresh)
# serves the offline wrapper and the self-upgrade bridge. Validated (fail
# closed) after lib.sh is sourced, where `log` exists. Exported: the modules
# are child processes.
SA02M_INSTALL_MODE="${SA02M_INSTALL_MODE:-full}"
SA02M_WITH_OPTIONAL="${SA02M_WITH_OPTIONAL:-0}"
export SA02M_INSTALL_MODE SA02M_WITH_OPTIONAL
export SA02M_INSTALL_PASS_GIVEN="$_ARG_PASS_SET"

# ── Init log ───────────────────────────────────────────────────────────────
mkdir -p "$(dirname "$LOG_FILE")"
echo "──────────────────────────────────────────" >> "$LOG_FILE"
echo "$(date '+%Y-%m-%d %H:%M:%S') Установка СА-02м начата" >> "$LOG_FILE"

source "$SCRIPT_DIR/scripts/lib.sh"
check_root

case "$SA02M_INSTALL_MODE" in
    full|refresh) ;;
    *)
        log ERR "SA02M_INSTALL_MODE=$SA02M_INSTALL_MODE: допустимо full|refresh"
        exit 2
        ;;
esac

sa02m_pause_runtime_epoch || exit 1
# Install profile (docs/contracts/install-profile.md): persist --skip-module /
# --keep-module, then export SA02M_SKIP_<ID>=1 for every module the board does
# not carry. An unknown ID writes nothing and stops the run. One home:
# etc/sa02m-install-profile-lib.sh.
sa02m_profile_apply_cli "$_PROFILE_SKIP" "$_PROFILE_KEEP" || exit 2
# Panel port: --port is saved (validated — garbage exits 2 before anything is
# touched) so every later re-render keeps it; without --port the saved port is
# used (a board installed with --port before it was saved is carried over once
# from its live site), else the default 9999. The modules render nginx from the
# file, not from this variable (scripts/lib.sh sa02m_render_nginx_site).
if [ -n "$_ARG_PORT" ]; then
    sa02m_web_port_persist "$_ARG_PORT" || exit 2
else
    sa02m_web_port_migrate
fi
export PORT
PORT=$(sa02m_web_port_effective)

# Migration: create /etc/sa02m_stacks.conf from live state ONLY if absent (an
# operator decision is never overwritten; never under a rootfs build — the
# image must not bake a policy). One home: etc/sa02m-stacks-policy.sh.
if [ -z "${SA02M_ROOTFS_BUILD:-}" ]; then
    _stacks_mig=$(sa02m_stack_policy_derive --write) || \
        log WARN "Не удалось создать /etc/sa02m_stacks.conf — политика стеков читается как «absent»"
    if [ -n "${_stacks_mig:-}" ]; then
        log OK "$_stacks_mig"
    fi
fi

# Erase the web password from summary lines earlier installers wrote into the
# panel-served logs (audit 2026-10-24 F1; etc/sa02m-web-log-scrub-lib.sh, the
# home shared with the update runner). Before any module, so a failed run
# still scrubs; idempotent, never fatal, logs the file — never its lines.
while IFS= read -r _scrubbed; do
    case "$_scrubbed" in
        'scrub error:'*) log WARN "$_scrubbed" ;;
        *) log INFO "Журнал: из старой строки итога установки удалён пароль панели ($_scrubbed)" ;;
    esac
done < <(sa02m_scrub_cred_banner_logs 2>&1)

# Persist variant if explicitly provided, then resolve IP/GW defaults
if [ -n "$SA02M_HW_VARIANT" ]; then
    printf 'SA02M_HW_VARIANT=%s\n' "$SA02M_HW_VARIANT" > /etc/sa02m_hw_variant.conf
    chmod 644 /etc/sa02m_hw_variant.conf
fi
export IP_ADDRESS="${_ARG_IP:-$(sa02m_default_ip)}"
export GATEWAY="${_ARG_GW:-$(sa02m_default_gw)}"
# Whether the operator passed --ip explicitly. 02-network.sh only rewrites an
# EXISTING eth0.conf when this is set — otherwise a re-run (the upgrade path)
# would reset a device the operator gave a static IP via the web UI back to the
# factory default and make it unreachable.
export IP_EXPLICIT=$([ -n "$_ARG_IP" ] && echo 1 || echo 0)
HW_VARIANT=$(sa02m_hw_variant)
# Whether the panel credential pre-dates this run, read before 03-webserver.sh
# may create it: the summary reports «kept» or «set» from this and the --pass
# flag, never from the value (audit 2026-10-24 F1; scripts/lib.sh
# sa02m_web_cred_summary).
_WEB_ENV_EXISTED=$([ -f /etc/sa02m_web.env ] && echo 1 || echo 0)

echo ""
# Derive the banner version from the shipped web VERSION file (single source),
# so it never drifts stale like the former hardcoded v1.0.3.
_WEB_VER=$(grep -vE '^\s*#' "$SCRIPT_DIR/www/network_config/VERSION" 2>/dev/null | grep -m1 -oE '[0-9]+(\.[0-9]+){2,3}')
echo "  ╔══════════════════════════════════════╗"
printf "  ║   СА-02м  Installer  v%-16s ║\n" "${_WEB_VER:-?}"
echo "  ╚══════════════════════════════════════╝"
echo ""
echo "  Вариант: $HW_VARIANT"
if [ "$SA02M_INSTALL_MODE" = refresh ]; then
    echo "  Режим : обновление (refresh)"
else
    echo "  Режим : полная установка"
fi
echo "  Профиль: ${SA02M_PROFILE_SUMMARY:-все модули}"
echo "  IP    : $IP_ADDRESS"
echo "  Шлюз  : $GATEWAY"
echo "  PORT  : $PORT"
echo "  LOG   : $LOG_FILE"
echo ""
if [ "$SA02M_INSTALL_MODE" = refresh ]; then
    log INFO "Режим refresh: сторонние стеки не ставятся и не включаются; состояние служб сохраняется; пакеты — только зависимости sa02m (при наличии сети)"
fi

# ── Hold the systemd runtime watchdog off for this run ─────────────────────
# The board's PID 1 pings /dev/watchdog every ~8 s under a 15 s hardware
# timeout (etc/systemd/sa02m-watchdog.conf). An installer that starves PID 1
# — I/O bursts on eMMC with the update tree in tmpfs — is then a HARD RESET,
# which is what left bench 1.136 with a 0-byte unit file and five minutes of
# unwritten log (docs/bugs/bench-136-reset.md D4). Steps A/B make the tree
# survive such a reset; this makes the reset itself less likely.
# Never fatal, always honest: the helper READS THE PROPERTY BACK, so a manager
# that ignores the write (systemd < 250) is reported, not assumed.
SA02M_WDT_PREV=""
sa02m_restore_runtime_watchdog() {
    local now=""
    [ -n "$SA02M_WDT_PREV" ] || return 0
    if now=$(sa02m_runtime_watchdog_set "$SA02M_WDT_PREV"); then
        log INFO "Аппаратный watchdog systemd возвращён: ${now} мкс"
    else
        log WARN "Не удалось вернуть watchdog в ${SA02M_WDT_PREV} мкс (в силе: ${now:-неизвестно}) — перезагрузка восстановит политику"
    fi
    SA02M_WDT_PREV=""
}
# The userspace watchdog (etc/sa02m-userspace-watchdog.sh) reboots the board
# after 10 min of a whole-board fault (sshd, the SSH port, interface, load,
# memory) and only restarts the web services for a web-only fault (nginx, the
# panel port, the login page, the CGI layer) — which is what a long install
# restarting them looks like. It pauses only while this lock exists (the update
# and factory-reset runners take it too), so the lock still keeps its heals from
# restarting nginx mid-install. Taken below only when absent, released only when
# owned.
SA02M_IMAGING_LOCK=/run/sa02m-imaging.lock
SA02M_OWN_IMAGING_LOCK=0
# One EXIT handler for both holds; `|| true` so a failed restore under set -e
# cannot skip the lock release.
sa02m_install_exit() {
    sa02m_restore_runtime_watchdog || true
    if [ "$SA02M_OWN_IMAGING_LOCK" = 1 ]; then
        rm -f "$SA02M_IMAGING_LOCK"
        SA02M_OWN_IMAGING_LOCK=0
    fi
}
trap sa02m_install_exit EXIT
if [ -z "${SA02M_ROOTFS_BUILD:-}" ]; then
    SA02M_WDT_PREV=$(sa02m_runtime_watchdog_usec) || SA02M_WDT_PREV=""
    if [ -n "$SA02M_WDT_PREV" ] && [ "$SA02M_WDT_PREV" != 0 ]; then
        if _wdt_now=$(sa02m_runtime_watchdog_set 0); then
            log INFO "Аппаратный watchdog systemd снят на время установки (был ${SA02M_WDT_PREV} мкс)"
        else
            log WARN "Watchdog остался ${_wdt_now:-неизвестно} мкс — менеджер не принял изменение; установка продолжается со взведённым watchdog"
            SA02M_WDT_PREV=""
        fi
    else
        SA02M_WDT_PREV=""
    fi
fi

# ── Hold the userspace watchdog off for this run (8D step F) ───────────────
# noclobber makes the create atomic: a lock another process already holds is
# never overwritten, and then never removed by us. /run is tmpfs, so a run
# killed with SIGKILL leaves a stale lock until the next reboot — the failure
# direction is a PAUSED watchdog (fewer reboots), never a missing pause.
if [ -z "${SA02M_ROOTFS_BUILD:-}" ]; then
    if ( set -C; date -Iseconds > "$SA02M_IMAGING_LOCK" ) 2>/dev/null; then
        SA02M_OWN_IMAGING_LOCK=1
        log INFO "Программный watchdog приостановлен на время установки ($SA02M_IMAGING_LOCK)"
    elif [ -e "$SA02M_IMAGING_LOCK" ]; then
        log WARN "$SA02M_IMAGING_LOCK уже держит другой процесс — не беру и не снимаю"
    else
        log WARN "Не удалось создать $SA02M_IMAGING_LOCK — программный watchdog не приостановлен"
    fi
fi

# ── Run modules ────────────────────────────────────────────────────────────
# One runner for every module, with a `sync` after each: a hard reset mid-run
# then tears at most ONE module's writes. Bench 1.136 (ext4 commit=600) lost
# the last five minutes of installer writes to the page cache — the durable log
# stopped at 22:14:43 while the run went on to 22:20
# (docs/bugs/bench-136-reset.md; order pinned by scripts/dev/test-installer-order.sh).
# The module's exit code is returned unchanged: a mandatory module aborts the
# installer under set -e, an optional one is `|| log WARN` at its call site.
sa02m_run_module() {
    local rc=0
    bash "$SCRIPT_DIR/scripts/$1" || rc=$?
    sync
    return "$rc"
}
if [ -e "$SCRIPT_DIR/vendor/homekit" ] || [ -L "$SCRIPT_DIR/vendor/homekit" ]; then
    /usr/bin/python3 -I "$SCRIPT_DIR/scripts/stage-homekit-wheels.py"
fi
sa02m_run_module 01-system.sh
sa02m_run_module 02-network.sh
sa02m_run_module 03-webserver.sh
sa02m_run_module 03a-port-coordinator.sh
sa02m_run_module 04-flasher.sh
sa02m_run_module 05-cloud-agent.sh
# Bus-free RS-485 module-roster aggregator (reads flasher scan cache + MQTT bridge).
sa02m_run_module 10-rs485-roster.sh

# ── Optional stacks (MQTT / Gateway / Node-RED / CODESYS / MPLC / Docker) ─
# Skipping a module (one-shot SA02M_SKIP_<ID>=1, the board profile, the stacks
# policy): docs/deployment.md «Неполная установка».
# По умолчанию — устанавливаем всё, чтобы после первой прошивки был полный стек.
# CODESYS/MPLC ставятся только если найден vendor-payload (см. docs/vendor-integrations.md);
# отсутствие payload'а не считается ошибкой — шаг просто пропускается.

if [ "${SA02M_SKIP_MQTT:-0}" != "1" ] && [ -f "$SCRIPT_DIR/scripts/05-mqtt.sh" ]; then
    log INFO "──── Опциональный стек: MQTT (mosquitto + мосты) ────"
    sa02m_run_module 05-mqtt.sh || log WARN "05-mqtt.sh завершился с ошибкой"
fi

# USB radios ship with a verified offline ARM bundle.
if [ -d "$SCRIPT_DIR/opt/sa02m-radio/vendor/zigpy" ] && [ "${SA02M_SKIP_RADIO:-0}" != 1 ]; then
    sa02m_run_module 16-radio.sh || exit 1
fi

# A separate installer owns the restricted network service and device rules.
if [ "${SA02M_WIFI5:-0}" = 1 ]; then
    sa02m_run_module 17-wifi5.sh || exit 1
fi

# Built-in USB device port. Preserve opt-outs on upgrade.
if [ "${SA02M_USB_SSH:-1}" = 1 ] && [ -f "$SCRIPT_DIR/scripts/18-usb-ssh.sh" ]; then
    sa02m_run_module 18-usb-ssh.sh || exit 1
fi

# Devices tab (DTV / CE-02m-3 widgets + history) — after MQTT so cache path exists
if [ "${SA02M_SKIP_DEVICES:-0}" != "1" ] && [ -f "$SCRIPT_DIR/scripts/11-devices.sh" ]; then
    log INFO "──── Устройства ДТВ/СЭ: API + logger ────"
    sa02m_run_module 11-devices.sh || log WARN "11-devices.sh завершился с ошибкой"
fi

if [ "${SA02M_SKIP_GATEWAY:-0}" != "1" ] && [ -f "$SCRIPT_DIR/scripts/06-gateway.sh" ]; then
    log INFO "──── Опциональный стек: sa02m-serial-gateway ────"
    sa02m_run_module 06-gateway.sh || log WARN "06-gateway.sh завершился с ошибкой"
fi

if [ "${SA02M_SKIP_ALICE:-0}" != "1" ] && [ -f "$SCRIPT_DIR/scripts/06-alice.sh" ]; then
    log INFO "──── Опциональный стек: Яндекс Алиса (sa02m-alice) ────"
    sa02m_run_module 06-alice.sh || log WARN "06-alice.sh завершился с ошибкой"
fi
if [ "${SA02M_SKIP_RULES:-0}" != "1" ] && [ -f "$SCRIPT_DIR/scripts/06b-rules.sh" ]; then
    log INFO "──── Опциональный стек: сценарии (sa02m-rules) ────"
    sa02m_run_module 06b-rules.sh || log WARN "06b-rules.sh завершился с ошибкой"
fi
# On-command audio recorder — on EVERY board, shipped off (Operator decision
# F6; docs/contracts/audio-recorder.md). After 06b-rules.sh: its upload path
# imports sa02m_rules.http_guard (shared dependency before its consumer).
if [ "${SA02M_SKIP_AUDIO:-0}" != "1" ] && [ -f "$SCRIPT_DIR/scripts/15-audio.sh" ]; then
    log INFO "──── Запись звука по команде (sa02m-audio, служба выключена) ────"
    sa02m_run_module 15-audio.sh || log WARN "15-audio.sh завершился с ошибкой"
fi
if [ "${SA02M_SKIP_AGENT_API:-0}" != "1" ] && [ -f "$SCRIPT_DIR/scripts/13-agent-api.sh" ]; then
    log INFO "──── API для ИИ-агентов (sa02m-agent-api, служба выключена) ────"
    sa02m_run_module 13-agent-api.sh || log WARN "13-agent-api.sh завершился с ошибкой"
fi
# The board's install profile says skip ⇒ remove an installed module (code,
# units, sudoers; data kept). A no-op otherwise and on a clean lean board.
sa02m_profile_enforce AGENT_API || log WARN "Профиль установки: удаление AGENT_API не завершено — см. журнал выше; повторите install.sh --refresh"
sync
# Apple HomeKit bridge — OPT-IN (Operator decision Q-A: an optional install,
# never in the factory image). Runs when asked for, or when the bridge is
# already installed, so `install.sh --refresh` keeps an installed bridge
# current instead of leaving an old daemon under a new CGI. "Installed" = the
# system user 06c-homekit.sh creates — not the unit file, which OTA delivers
# to every board, and not the venv, which a first run without network may not
# have built yet.
# After 06-alice.sh: the bridge imports the Alice package (shared dependency
# before its consumer).
if [ "${SA02M_SKIP_HOMEKIT:-0}" != "1" ] && [ -f "$SCRIPT_DIR/scripts/06c-homekit.sh" ] \
   && { [ "${SA02M_WITH_HOMEKIT:-0}" = "1" ] || id -u sa02m-homekit >/dev/null 2>&1; }; then
    log INFO "──── Опциональный модуль: Apple HomeKit (sa02m-homekit) ────"
    hk_existing=0
    [ ! -x /opt/sa02m-homekit-venv/bin/python ] || hk_existing=1
    hk_rc=0
    sa02m_run_module 06c-homekit.sh || hk_rc=$?
    if [ "$hk_rc" -ne 0 ]; then
        if [ "$hk_existing" = 1 ]; then
            log ERR "Обновление ранее установленного HomeKit прервано"
            exit "$hk_rc"
        fi
        log WARN "06c-homekit.sh завершился с ошибкой"
    fi
fi
# BSH Home Connect client — OPT-IN, read-only (Operator decisions Q-E/Q-G;
# docs/contracts/home-connect.md), never in the factory image. Same gate shape
# as HomeKit: runs when asked for, or when the client is already installed
# ("installed" = the system user 06d-homeconnect.sh creates — not the unit
# file, which OTA delivers to every board). After 05-mqtt.sh: the daemon's
# only non-stdlib import (paho) and its broker come from there.
if [ "${SA02M_SKIP_HOMECONNECT:-0}" != "1" ] && [ -f "$SCRIPT_DIR/scripts/06d-homeconnect.sh" ] \
   && { [ "${SA02M_WITH_HOMECONNECT:-0}" = "1" ] || id -u sa02m-homeconnect >/dev/null 2>&1; }; then
    log INFO "──── Опциональный модуль: BSH Home Connect (sa02m-homeconnect) ────"
    sa02m_run_module 06d-homeconnect.sh || log WARN "06d-homeconnect.sh завершился с ошибкой"
fi

if [ "${SA02M_SKIP_NODERED:-0}" != "1" ] && [ -f "$SCRIPT_DIR/scripts/07-nodered.sh" ]; then
    log INFO "──── Опциональный стек: Node-RED ────"
    sa02m_run_module 07-nodered.sh || log WARN "07-nodered.sh завершился с ошибкой"
fi

if [ "${SA02M_SKIP_CODESYS:-0}" != "1" ] && [ -f "$SCRIPT_DIR/scripts/08-codesys.sh" ]; then
    log INFO "──── Опциональный стек: CODESYS Control (SL, armhf) ────"
    sa02m_run_module 08-codesys.sh || log WARN "08-codesys.sh завершился с ошибкой"
fi

if [ "${SA02M_SKIP_MPLC:-0}" != "1" ] && [ -f "$SCRIPT_DIR/scripts/09-mplc.sh" ]; then
    log INFO "──── Опциональный стек: MasterSCADA MPLC 4D Runtime ────"
    sa02m_run_module 09-mplc.sh || log WARN "09-mplc.sh завершился с ошибкой"
fi

if [ "${SA02M_SKIP_DOCKER:-0}" != "1" ] && [ -f "$SCRIPT_DIR/scripts/12-docker.sh" ]; then
    log INFO "──── Опциональный стек: Docker CE (docker.io) ────"
    sa02m_run_module 12-docker.sh || log WARN "12-docker.sh завершился с ошибкой"
fi

# ── Migration: sa02m-mqtt-opcua northbound gateway port 4840 → 4841 ────────
# CODESYS's own OPC UA server owns the IANA port 4840 (vendor-fixed); our
# gateway moves to 4841 (docs/contracts/kernel-conditional-services.md).
# Deliberately UNCONDITIONAL for port==4840: a conf still on 4840 is exactly
# the EADDRINUSE conflict class this release removes (CHANGELOG 1.0.5.57).
# Idempotent (port != 4840 → untouched); every other key (user `groups`
# config) is preserved via a json round-trip + atomic replace; a failed
# migration leaves the conf as-is and is logged — the gateway then keeps
# crash-looping on 4840, visible in the services UI, never silent.
OPCUA_CONF=/etc/sa02m-mqtt-opcua.conf
if [ -f "$OPCUA_CONF" ] && command -v python3 >/dev/null 2>&1; then
    _mig=$(python3 - "$OPCUA_CONF" 2>>"$LOG_FILE" <<'PYMIG'
import json, os, sys
path = sys.argv[1]
try:
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
except Exception as e:
    sys.stderr.write("opcua conf parse failed: %s\n" % e)
    sys.exit(1)
opcua = cfg.get("opcua")
# Also match a hand-edited string "4840" — the driver would still int() it.
if isinstance(opcua, dict) and opcua.get("port") in (4840, "4840"):
    opcua["port"] = 4841
    tmp = path + ".sa02m-mig.tmp"
    st = os.stat(path)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
        f.write("\n")
    # The conf carries mqtt.password: preserve the original mode/owner across
    # the atomic replace (a tightened 0600 must not widen to umask 0644).
    os.chmod(tmp, st.st_mode & 0o7777)
    if hasattr(os, "chown"):
        os.chown(tmp, st.st_uid, st.st_gid)
    os.replace(tmp, path)
    print("changed")
else:
    print("unchanged")
PYMIG
) || _mig="error"
    case "$_mig" in
        changed)
            log OK "sa02m-mqtt-opcua: порт 4840 → 4841 в $OPCUA_CONF (4840 занят OPC UA-сервером CODESYS)"
            systemctl try-restart sa02m-mqtt-opcua >> "$LOG_FILE" 2>&1 || true
            ;;
        unchanged)
            : ;;
        *)
            log WARN "sa02m-mqtt-opcua: не удалось мигрировать порт в $OPCUA_CONF — конфиг не изменён, см. $LOG_FILE"
            ;;
    esac
fi

# ── Aggregate sudoers validation ───────────────────────────────────────────
# Each drop-in installer validates its own file (visudo -cf via
# sa02m_install_sudoers/sa02m_harden_sudoers), but only the www-only deploy path
# ran the AGGREGATE `visudo -c`. A CRLF/syntax defect in ANY sudoers.d file
# breaks sudo globally yet slips the per-file checks; mirror
# update-www-only.sh so both deploy paths share the same final gate. Fail
# direction: WARN + keep (never auto-rm — could widen a different failure); the
# operator sees it in the log and the per-file OK/WARN lines above localise it.
if [ -z "${SA02M_ROOTFS_BUILD:-}" ]; then
    if visudo -c >/dev/null 2>&1; then
        log OK "sudoers: агрегатная проверка visudo -c пройдена"
    else
        log WARN "visudo -c: в наборе sudoers есть ошибка — проверьте /etc/sudoers.d"
    fi
fi

# ── Summary ────────────────────────────────────────────────────────────────
sa02m_queue_runtime_activation || exit 1
echo ""
log OK "════════════════════════════════════════"
log OK " Установка завершена!"
log OK " URL  : http://${IP_ADDRESS}:${PORT}"
sa02m_web_cred_summary "$_WEB_ENV_EXISTED" "$_ARG_PASS_SET"
log OK "════════════════════════════════════════"
echo ""

# ── Check services ─────────────────────────────────────────────────────────
if [ -z "${SA02M_ROOTFS_BUILD:-}" ]; then
    # Базовые сервисы всегда обязательные. «Установлен» = unit-файл есть;
    # состояние печатается как факт: операторски остановленный флэшер — это
    # НЕ «не установлен» (прежний is-active||is-enabled тест читал его так).
    for svc in nginx fcgiwrap sa02m-flasher sa02m-cloud-agent sa02m-pre-start; do
        if sa02m_unit_exists "$svc"; then
            log OK " ✓ $svc установлен: $(systemctl is-active "$svc" 2>/dev/null || echo inactive)"
        else
            log WARN " ✗ $svc не установлен!"
        fi
    done
    # Опциональные — только если не пропущены
    for svc in mosquitto sa02m-serial-gateway nodered codesyscontrol mplc4 docker; do
        if systemctl list-unit-files "${svc}.service" 2>/dev/null | grep -q "^${svc}.service"; then
            state=$(systemctl is-active "$svc" 2>/dev/null || echo "inactive")
            log INFO "   $svc: $state"
        fi
    done
    echo ""
fi
