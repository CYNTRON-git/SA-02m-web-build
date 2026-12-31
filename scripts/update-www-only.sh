#!/bin/bash
# ═══════════════════════════════════════════════════════════════════════════
# Обновление только веб-файлов на устройстве (без сброса htpasswd и без
# полного scripts/03-webserver.sh). Запуск на СА-02м из корня репозитория:
#   sudo bash scripts/update-www-only.sh
# ═══════════════════════════════════════════════════════════════════════════
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ "${SA02M_INSTALL_GUARDED:-0}" != 1 ]; then
    exec python3 "$SCRIPT_DIR/install-maintenance.py" --require-coordinator "$SCRIPT_DIR/update-www-only.sh" "$@"
fi
source "$SCRIPT_DIR/lib.sh"
check_root
bash "$SCRIPT_DIR/../etc/sa02m-update-state-migrate.sh" || exit 1

: "${WEB_ROOT:=/var/www/network_config}"
WWW_DIR="$SCRIPT_DIR/../www/network_config"

if [ ! -d "$WWW_DIR" ]; then
    log ERR "Нет каталога $WWW_DIR (ожидается структура репозитория с www/network_config)"
    exit 1
fi

if [ -f "$SCRIPT_DIR/../etc/sa02m-pre-start.sh" ]; then
    sa02m_install_network_identity "$SCRIPT_DIR/.." || exit 1
fi

log INFO "Копирование $WWW_DIR → $WEB_ROOT"
sa02m_pause_runtime_epoch || exit 1
sa02m_install_web_control "$SCRIPT_DIR/.." || exit 1
sa02m_install_mqtt_web_deps "$SCRIPT_DIR/../opt/sa02m-modbus-mqtt" /opt/sa02m-modbus-mqtt
mkdir -p "$WEB_ROOT/cgi-bin" "$WEB_ROOT/static/css" "$WEB_ROOT/static/js"
sa02m_atomic_install -m 0644 -o root -g www-data "$WWW_DIR/cgi-bin/lib_mqtt_write_controls.sh" "$WEB_ROOT/cgi-bin/lib_mqtt_write_controls.sh"
cp -a "$WWW_DIR/." "$WEB_ROOT/"

REPO_ROOT="$SCRIPT_DIR/.."
STATEDIR=/var/lib/sa02m-web-build
if mkdir -p "$STATEDIR" 2>/dev/null; then
    if [ -d "$REPO_ROOT/.git" ] && command -v git >/dev/null 2>&1; then
        if c="$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null)"; then
            printf '%s\n' "$c" >"$STATEDIR/deployed_commit"
            date -u +%Y-%m-%dT%H:%M:%SZ >"$STATEDIR/deployed_at"
            chmod 644 "$STATEDIR/deployed_commit" "$STATEDIR/deployed_at" 2>/dev/null || true
        fi
    else
        log WARN "Нет git в $REPO_ROOT — в deployed_commit записана пометка по APP_VERSION или unknown"
        appver=""
        if [ -f "$WWW_DIR/static/js/app.js" ]; then
            appver=$(sed -n "s/^const APP_VERSION = '\\([^']*\\)'.*/\\1/p" "$WWW_DIR/static/js/app.js" | head -1) || true
        fi
        if [ -n "$appver" ]; then
            printf 'app-%s\n' "$appver" >"$STATEDIR/deployed_commit"
        else
            printf '%s\n' unknown >"$STATEDIR/deployed_commit"
        fi
        date -u +%Y-%m-%dT%H:%M:%SZ >"$STATEDIR/deployed_at"
        chmod 644 "$STATEDIR/deployed_commit" "$STATEDIR/deployed_at" 2>/dev/null || true
    fi
fi

if [ -f /usr/local/lib/sa02m-web-build-lib.sh ]; then
    # shellcheck disable=SC1091
    . /usr/local/lib/sa02m-web-build-lib.sh
    REPO_ROOT="$SCRIPT_DIR/.."
    if type sync_web_build_conf_from_deploy >/dev/null 2>&1; then
        sync_web_build_conf_from_deploy && log OK "sa02m_web_build.conf синхронизирован с веткой/версией"
    fi
fi

find "$WEB_ROOT/cgi-bin" -name '*.cgi' -exec chmod 755 {} \;
find "$WEB_ROOT/static" \( -name '*.css' -o -name '*.js' -o -name '*.svg' \) -exec chmod 644 {} \;
chmod 644 "$WEB_ROOT/index.html" "$WEB_ROOT/login.html" 2>/dev/null || true
chown -R www-data:www-data "$WEB_ROOT"

# Раздел "Дискретный выход, USB-питание и индикация": hw_set.cgi должен ходить
# в /dev/i2c-* (PCA9536). Без членства www-data в группе i2c CGI уходит на
# медленный sudo-fallback, а на устройствах со старым sa02m_hw.conf backend
# ещё и захардкожен в disabled → все кнопки в UI навсегда «Н/Д» + disabled.
if getent group i2c >/dev/null 2>&1; then
    if ! id -nG www-data 2>/dev/null | tr ' ' '\n' | grep -qx i2c; then
        usermod -aG i2c www-data 2>/dev/null \
            && log OK "www-data добавлен в группу i2c (PCA9536 hw_set.cgi)"
    fi
fi
if [ -f /etc/sa02m_hw.conf ] && \
   grep -qE '^[[:space:]]*SA02M_HW_BACKEND=disabled([[:space:]]|$)' /etc/sa02m_hw.conf; then
    cp -a /etc/sa02m_hw.conf "/etc/sa02m_hw.conf.bak.$(date +%s)" 2>/dev/null || true
    sed -i 's/^\([[:space:]]*SA02M_HW_BACKEND=\)disabled\([[:space:]]*\)$/\1i2c_expander\2/' \
        /etc/sa02m_hw.conf
    log OK "sa02m_hw.conf: SA02M_HW_BACKEND disabled → i2c_expander (PCA9536)"
fi
# Session store (login.cgi / auth_check.cgi / flasher): www-data cannot mkdir
# under /run. Full install creates it via 03-webserver.sh tmpfiles (2750
# setgid); update-www-only skips that script — ensure the dir on older images.
SA02M_TMPFILES=/etc/tmpfiles.d/sa02m.conf
if [ -f "$SA02M_TMPFILES" ]; then
    if ! grep -q 'sa02m-web-sessions' "$SA02M_TMPFILES" 2>/dev/null; then
        printf '%s\n' 'd /run/sa02m-web-sessions 2750 www-data www-data -' >>"$SA02M_TMPFILES"
        log OK "tmpfiles: добавлена /run/sa02m-web-sessions"
    else
        sed -i 's|^d /run/sa02m-web-sessions .*|d /run/sa02m-web-sessions 2750 www-data www-data -|' \
            "$SA02M_TMPFILES"
    fi
    if ! grep -q 'sa02m-hw-override' "$SA02M_TMPFILES" 2>/dev/null; then
        printf '%s\n' 'd /run/sa02m-hw-override 0775 www-data www-data -' >>"$SA02M_TMPFILES"
        log OK "tmpfiles: добавлена /run/sa02m-hw-override"
    fi
    if command -v systemd-tmpfiles >/dev/null 2>&1; then
        systemd-tmpfiles --create "$SA02M_TMPFILES" 2>/dev/null || true
    fi
elif [ ! -d /run/sa02m-web-sessions ]; then
    install -d -m 2750 -o www-data -g www-data /run/sa02m-web-sessions 2>/dev/null \
        && log OK "создан /run/sa02m-web-sessions"
fi
if [ -d /run/sa02m-web-sessions ]; then
    chmod 2750 /run/sa02m-web-sessions 2>/dev/null || true
    chown www-data:www-data /run/sa02m-web-sessions 2>/dev/null || true
fi
# Login-throttle state dir (/run/sa02m-web-login). Same reason as the session
# store above: the CGI is www-data and cannot mkdir under root-owned /run, so
# without this the lockout in lib_web_auth.sh fails OPEN. Committed conf, so the
# one home is etc/tmpfiles.d/sa02m-web-login.conf — install it, don't restate it.
if [ -f "$SCRIPT_DIR/../etc/tmpfiles.d/sa02m-web-login.conf" ]; then
    install -m 644 "$SCRIPT_DIR/../etc/tmpfiles.d/sa02m-web-login.conf" \
        /etc/tmpfiles.d/sa02m-web-login.conf
    sed -i 's/\r$//' /etc/tmpfiles.d/sa02m-web-login.conf
    if command -v systemd-tmpfiles >/dev/null 2>&1; then
        systemd-tmpfiles --create /etc/tmpfiles.d/sa02m-web-login.conf 2>/dev/null || true
    fi
    log OK "tmpfiles sa02m-web-login.conf (/run/sa02m-web-login)"
fi
# Shared PCA9536 flock. Same delivery rule as the login dir above: the one
# home is etc/tmpfiles.d/sa02m-i2c-lock.conf.
if [ -f "$SCRIPT_DIR/../etc/tmpfiles.d/sa02m-i2c-lock.conf" ]; then
    install -m 644 "$SCRIPT_DIR/../etc/tmpfiles.d/sa02m-i2c-lock.conf" \
        /etc/tmpfiles.d/sa02m-i2c-lock.conf
    sed -i 's/\r$//' /etc/tmpfiles.d/sa02m-i2c-lock.conf
    if command -v systemd-tmpfiles >/dev/null 2>&1; then
        systemd-tmpfiles --create /etc/tmpfiles.d/sa02m-i2c-lock.conf 2>/dev/null || true
    fi
    log OK "tmpfiles sa02m-i2c-lock.conf (/run/lock/sa02m-pca9536.lock)"
fi

if systemctl is-active --quiet fcgiwrap 2>/dev/null; then
    systemctl restart fcgiwrap 2>/dev/null || true
fi

if [ -f "$SCRIPT_DIR/../etc/sa02m-web-update-check.sh" ]; then
    sa02m_atomic_install -m 755 "$SCRIPT_DIR/../etc/sa02m-web-update-check.sh" /usr/local/sbin/sa02m-web-update-check
    sed -i 's/\r$//' /usr/local/sbin/sa02m-web-update-check
fi
if [ -f "$SCRIPT_DIR/../etc/sa02m-web-build-lib.sh" ]; then
    sa02m_atomic_install -m 644 "$SCRIPT_DIR/../etc/sa02m-web-build-lib.sh" /usr/local/lib/sa02m-web-build-lib.sh
    sed -i 's/\r$//' /usr/local/lib/sa02m-web-build-lib.sh
fi
if [ -f "$SCRIPT_DIR/../etc/sa02m-web-update-apply.sh" ]; then
    sa02m_atomic_install -m 755 "$SCRIPT_DIR/../etc/sa02m-web-update-apply.sh" /usr/local/sbin/sa02m-web-update-apply
    sed -i 's/\r$//' /usr/local/sbin/sa02m-web-update-apply
fi

# Offline / shared updater bootstrap (same destinations as 03-webserver.sh; [ -f ] guards)
REPO_ETC="$SCRIPT_DIR/../etc"
REPO_OPT_UPDATE="$REPO_ROOT/opt/sa02m-update"
REPO_SBIN_TREE="$REPO_ROOT/usr/local/sbin"
SYSTEMD_SRC="$REPO_ETC/systemd"
if [ -d "$REPO_OPT_UPDATE/lib" ]; then
    install -d -m 0755 /opt/sa02m-update
    if command -v rsync >/dev/null 2>&1; then
        rsync -a --delete --exclude '__pycache__' --exclude '*.pyc' \
            "$REPO_OPT_UPDATE/" /opt/sa02m-update/ >/dev/null 2>&1 \
            && log OK "/opt/sa02m-update обновлён" \
            || log WARN "rsync /opt/sa02m-update не удался"
    else
        cp -a "$REPO_OPT_UPDATE/." /opt/sa02m-update/ >/dev/null 2>&1 || true
    fi
fi
install -d -m 0755 /usr/local/libexec
if [ -f "$REPO_ETC/sa02m-update-runner.sh" ]; then
    sa02m_atomic_install -m 755 "$REPO_ETC/sa02m-update-runner.sh" /usr/local/libexec/sa02m-update-runner
    sed -i 's/\r$//' /usr/local/libexec/sa02m-update-runner
    log OK "sa02m-update-runner установлен"
    sa02m_stamp_runner_version "$REPO_ROOT/www/network_config/VERSION" || true
fi
# The runner reads the saved panel port through this lib (health probe, offline
# pack site file); same destination as 03-webserver.sh.
if [ -f "$REPO_ETC/sa02m-web-port-lib.sh" ]; then
    sa02m_atomic_install -m 644 "$REPO_ETC/sa02m-web-port-lib.sh" /usr/local/lib/sa02m-web-port-lib.sh
    sed -i 's/\r$//' /usr/local/lib/sa02m-web-port-lib.sh
fi
# The runner scrubs legacy password lines from served logs through this lib;
# same destination as 03-webserver.sh.
if [ -f "$REPO_ETC/sa02m-web-log-scrub-lib.sh" ]; then
    sa02m_atomic_install -m 644 "$REPO_ETC/sa02m-web-log-scrub-lib.sh" /usr/local/lib/sa02m-web-log-scrub-lib.sh
    sed -i 's/\r$//' /usr/local/lib/sa02m-web-log-scrub-lib.sh
fi
if [ -f "$REPO_ETC/sa02m-update-control.sh" ]; then
    sa02m_atomic_install -m 755 "$REPO_ETC/sa02m-update-control.sh" /usr/local/libexec/sa02m-update-control
fi
if [ -f "$REPO_ETC/sa02m-stacks-policy.sh" ]; then
    sa02m_atomic_install -m 644 "$REPO_ETC/sa02m-stacks-policy.sh" /usr/local/lib/sa02m-stacks-policy.sh
fi
if [ -f "$REPO_ETC/sa02m-update-inspect.sh" ]; then
    sa02m_atomic_install -m 755 "$REPO_ETC/sa02m-update-inspect.sh" /usr/local/libexec/sa02m-update-inspect
    sed -i 's/\r$//' /usr/local/libexec/sa02m-update-inspect
    log OK "sa02m-update-inspect установлен"
fi
if [ -f "$REPO_ETC/sa02m-factory-reset-runner.sh" ]; then
    sa02m_atomic_install -m 755 "$REPO_ETC/sa02m-factory-reset-runner.sh" /usr/local/libexec/sa02m-factory-reset-runner
    sed -i 's/\r$//' /usr/local/libexec/sa02m-factory-reset-runner
fi
if [ -f "$REPO_SBIN_TREE/sa02m-web-backup.sh" ]; then
    sa02m_atomic_install -m 755 "$REPO_SBIN_TREE/sa02m-web-backup.sh" /usr/local/sbin/sa02m-web-backup.sh
    sed -i 's/\r$//' /usr/local/sbin/sa02m-web-backup.sh
elif [ -f "$REPO_ETC/sa02m-web-backup.sh" ]; then
    sa02m_atomic_install -m 755 "$REPO_ETC/sa02m-web-backup.sh" /usr/local/sbin/sa02m-web-backup.sh
    sed -i 's/\r$//' /usr/local/sbin/sa02m-web-backup.sh
fi
if [ -f "$REPO_SBIN_TREE/sa02m-restore-backup.sh" ]; then
    sa02m_atomic_install -m 755 "$REPO_SBIN_TREE/sa02m-restore-backup.sh" /usr/local/sbin/sa02m-restore-backup.sh
    sed -i 's/\r$//' /usr/local/sbin/sa02m-restore-backup.sh
elif [ -f "$REPO_ETC/sa02m-restore-backup.sh" ]; then
    sa02m_atomic_install -m 755 "$REPO_ETC/sa02m-restore-backup.sh" /usr/local/sbin/sa02m-restore-backup.sh
    sed -i 's/\r$//' /usr/local/sbin/sa02m-restore-backup.sh
fi
if [ -d "$REPO_ETC/sa02m-update/trusted-keys" ]; then
    install -d -m 0755 /etc/sa02m-update /etc/sa02m-update/trusted-keys
    for _pem in "$REPO_ETC/sa02m-update/trusted-keys/"*.pem; do
        [ -f "$_pem" ] || continue
        install -m 644 "$_pem" "/etc/sa02m-update/trusted-keys/$(basename "$_pem")"
    done
fi
if [ -d "$REPO_ETC/sa02m-factory-defaults" ]; then
    install -d -m 0755 /usr/share/sa02m-factory-defaults
    cp -a "$REPO_ETC/sa02m-factory-defaults/." /usr/share/sa02m-factory-defaults/ 2>/dev/null || true
fi
if [ -f "$REPO_ETC/tmpfiles.d/sa02m-update.conf" ]; then
    install -m 644 "$REPO_ETC/tmpfiles.d/sa02m-update.conf" /etc/tmpfiles.d/sa02m-update.conf
    sed -i 's/\r$//' /etc/tmpfiles.d/sa02m-update.conf
    if command -v systemd-tmpfiles >/dev/null 2>&1; then
        systemd-tmpfiles --create /etc/tmpfiles.d/sa02m-update.conf 2>/dev/null || true
    fi
fi
# Alice state dir must be www-data-writable (enroll runs as www-data in the
# CGI) and must exist on boards flashed from a cleaned donor image.
if [ -f "$REPO_ETC/tmpfiles.d/sa02m-alice.conf" ]; then
    install -m 644 "$REPO_ETC/tmpfiles.d/sa02m-alice.conf" /etc/tmpfiles.d/sa02m-alice.conf
    sed -i 's/\r$//' /etc/tmpfiles.d/sa02m-alice.conf
    if command -v systemd-tmpfiles >/dev/null 2>&1; then
        systemd-tmpfiles --create /etc/tmpfiles.d/sa02m-alice.conf 2>/dev/null || true
    fi
fi
_upd_daemon_reload=0
for _upd_unit in sa02m-update.service sa02m-update-download.service sa02m-update-recover.service sa02m-update-verify.service sa02m-factory-reset.service; do
    if [ -f "$SYSTEMD_SRC/$_upd_unit" ]; then
        sa02m_atomic_install -m 644 "$SYSTEMD_SRC/$_upd_unit" "/etc/systemd/system/$_upd_unit"
        sed -i 's/\r$//' "/etc/systemd/system/$_upd_unit"
        _upd_daemon_reload=1
    fi
done
if [ "$_upd_daemon_reload" = 1 ] && command -v systemctl >/dev/null 2>&1; then
    systemctl daemon-reload 2>/dev/null || true
fi
if [ -f /etc/systemd/system/sa02m-update-recover.service ]; then
    systemctl enable sa02m-update-recover.service 2>/dev/null || true
fi

if [ -f "$SCRIPT_DIR/../etc/sa02m-web-auth-lib.sh" ]; then
    sa02m_atomic_install -m 644 "$SCRIPT_DIR/../etc/sa02m-web-auth-lib.sh" /usr/local/lib/sa02m-web-auth-lib.sh
    sed -i 's/\r$//' /usr/local/lib/sa02m-web-auth-lib.sh
fi
# The install-profile reader the OTA runner needs (docs/contracts/install-profile.md).
if [ -f "$SCRIPT_DIR/../etc/sa02m-install-profile-lib.sh" ]; then
    sa02m_atomic_install -m 644 "$SCRIPT_DIR/../etc/sa02m-install-profile-lib.sh" /usr/local/lib/sa02m-install-profile-lib.sh
    sed -i 's/\r$//' /usr/local/lib/sa02m-install-profile-lib.sh
fi
if [ -f "$SCRIPT_DIR/../etc/sa02m-repair-web-env.sh" ]; then
    sa02m_atomic_install -m 755 "$SCRIPT_DIR/../etc/sa02m-repair-web-env.sh" /usr/local/sbin/sa02m-repair-web-env
    sed -i 's/\r$//' /usr/local/sbin/sa02m-repair-web-env
    /usr/local/sbin/sa02m-repair-web-env 2>/dev/null || true
fi
# web_creds.cgi pipes the new credentials to this helper on stdin; an older
# helper reads the retired /tmp staging file instead (audit 2026-10-30 F1), so
# it ships with the panel (docs/deployment.md, privileged helpers).
if [ -f "$SCRIPT_DIR/../etc/sa02m-commit-web-env.sh" ]; then
    sa02m_atomic_install -m 755 "$SCRIPT_DIR/../etc/sa02m-commit-web-env.sh" /usr/local/sbin/sa02m-commit-web-env
    sed -i 's/\r$//' /usr/local/sbin/sa02m-commit-web-env
fi
if [ -f "$SCRIPT_DIR/../etc/sa02m-pre-start.sh" ]; then
    sa02m_atomic_install -m 755 "$SCRIPT_DIR/../etc/sa02m-pre-start.sh" /usr/local/sbin/sa02m-pre-start.sh
    sa02m_atomic_install -m 755 "$REPO_SBIN_TREE/sa02m-eth-early.sh" /usr/local/sbin/sa02m-eth-early.sh
    sa02m_atomic_install -m 644 "$REPO_ETC/systemd/sa02m-eth-early.service" /etc/systemd/system/sa02m-eth-early.service
    sa02m_atomic_install -m 644 "$REPO_ETC/systemd/system/sa02m-iface-canonical-retry.service" /etc/systemd/system/sa02m-iface-canonical-retry.service
    sa02m_atomic_install -m 644 "$REPO_ETC/systemd/sa02m-iface-canonical.service" /etc/systemd/system/sa02m-iface-canonical.service
    # Never restart an Ethernet naming unit during a web update.
    systemctl daemon-reload
fi
if [ -f "$SCRIPT_DIR/../etc/sa02m-beeper-override.sh" ]; then
    sa02m_atomic_install -m 755 "$SCRIPT_DIR/../etc/sa02m-beeper-override.sh" /usr/local/sbin/sa02m-beeper-override.sh
fi

# Static-IP watchdog (as in scripts/02-network.sh): the 1.0.7.12 late-cable fix
# lives here and a www-only deploy must converge it too (gate fix-eth-ota-delivery).
# Rename-over only — net-watchdog execs this path every 30 s, a truncating
# install would hand it a 0-byte script.
ETC_REPO="$SCRIPT_DIR/../etc"
if [ -f "$ETC_REPO/fix-eth.sh" ]; then
    if [ -f /usr/local/bin/fix-eth.sh ] && cmp -s "$ETC_REPO/fix-eth.sh" /usr/local/bin/fix-eth.sh; then
        log INFO "fix-eth.sh без изменений (/usr/local/bin/fix-eth.sh)"
    else
        sa02m_atomic_install -m 755 "$ETC_REPO/fix-eth.sh" /usr/local/bin/fix-eth.sh \
            && log OK "fix-eth.sh обновлён (/usr/local/bin/fix-eth.sh)" \
            || log WARN "не удалось установить /usr/local/bin/fix-eth.sh"
    fi
fi

# USB / microSD: storage-mount (как в scripts/01-system.sh), чтобы веб «Автоформат» работал без полного install.sh
if [ -f "$ETC_REPO/storage-mount.sh" ] && [ -f "$ETC_REPO/sa02m-set-storage-auto-format" ]; then
    log INFO "Синхронизация storage-mount из $ETC_REPO"
    sa02m_atomic_install -m 755 "$ETC_REPO/storage-mount.sh" /usr/local/bin/storage-mount.sh
    sa02m_atomic_install -m 755 "$ETC_REPO/sa02m-set-storage-auto-format" /usr/local/sbin/sa02m-set-storage-auto-format
    # Репозиторий часто синхронизируется с Windows: удаляем CRLF у shebang helper-скрипта.
    sed -i 's/\r$//' /usr/local/sbin/sa02m-set-storage-auto-format
    if [ -f "$ETC_REPO/systemd/storage-mount@.service" ]; then
        sa02m_atomic_install -m 644 "$ETC_REPO/systemd/storage-mount@.service" /etc/systemd/system/storage-mount@.service
    fi
    if [ -f "$ETC_REPO/udev/99-storage.rules" ]; then
        install -m 644 "$ETC_REPO/udev/99-storage.rules" /etc/udev/rules.d/99-storage.rules
    fi
    mkdir -p /media/usb /media/sdcard
    chmod 777 /media/usb /media/sdcard 2>/dev/null || true
    if [ ! -f /etc/sa02m_storage.conf ] && [ -f "$ETC_REPO/sa02m_storage.conf" ]; then
        install -m 644 "$ETC_REPO/sa02m_storage.conf" /etc/sa02m_storage.conf
    fi
    udevadm control --reload-rules 2>/dev/null || true
    if command -v systemctl >/dev/null 2>&1; then
        systemctl daemon-reload 2>/dev/null || true
    fi
    rm -f /tmp/sa02m_status_cache/storage.json /tmp/sa02m_status_cache/system.json \
        /tmp/sa02m_status_cache/storage.json.lock /tmp/sa02m_status_cache/system.json.lock 2>/dev/null || true
    log OK "storage-mount обновлён (/usr/local/bin/storage-mount.sh)"
fi

# ── sudoers: install the single committed file WHOLESALE (audit B1) ─────────
# This path used to APPEND-if-missing, which NEVER removed a stale grant — a
# device installed with the old 03-webserver.sh kept the raw `tee`/`ifup`/`kill`
# line forever, and a www-only update could never converge it. Installing the
# one-home committed file wholesale (install -m 0440 + CRLF strip + visudo -cf,
# via sa02m_install_sudoers) OVERWRITES the old file and removes the dangerous
# grant by construction. Same file, same helpers, as 03-webserver.sh.
# The clock helper the grant below names (A8-01) lands first: the new apply.cgi
# calls it, and a grant without its helper fails every time save.
if [ -f "$SCRIPT_DIR/../usr/local/sbin/sa02m-clock-set.sh" ]; then
    sa02m_atomic_install -m 755 -o root -g root "$SCRIPT_DIR/../usr/local/sbin/sa02m-clock-set.sh" /usr/local/sbin/sa02m-clock-set.sh
    sed -i 's/\r$//' /usr/local/sbin/sa02m-clock-set.sh
fi
log INFO "Синхронизация sudoers (установка единого файла sa02m-www)"
sa02m_install_sudoers "$REPO_ETC/sudoers.d/sa02m-www" /etc/sudoers.d/sa02m-www
# Pinned helpers referenced by that grant (the two new B1 helpers + the existing
# rm/root-cmd pins).
for _h in sa02m-iface-conf-write.sh sa02m-ensure-eth1-dhcp-hook.sh sa02m-usb-power.sh sa02m-conf-rm.sh; do
    if [ -f "$REPO_ETC/$_h" ]; then
        sa02m_atomic_install -m 755 "$REPO_ETC/$_h" "/usr/local/sbin/$_h"
        sed -i 's/\r$//' "/usr/local/sbin/$_h"
    fi
done
# eth1 DHCP default-route hook (installer also writes this; OTA/www-only boards
# need the file on disk even before the first panel DHCP save).
if [ -f "$REPO_ETC/dhcp/dhclient-exit-hooks.d/eth1-default-route" ]; then
    mkdir -p /etc/dhcp/dhclient-exit-hooks.d
    install -m 755 "$REPO_ETC/dhcp/dhclient-exit-hooks.d/eth1-default-route" \
        /etc/dhcp/dhclient-exit-hooks.d/eth1-default-route
    sed -i 's/\r$//' /etc/dhcp/dhclient-exit-hooks.d/eth1-default-route
fi
sa02m_cleanup_b1_deploy_artifacts
if [ -f "$SCRIPT_DIR/sa02m-rs485-stats.sh" ]; then
    sa02m_atomic_install -m 755 "$SCRIPT_DIR/sa02m-rs485-stats.sh" /usr/local/sbin/sa02m-rs485-stats.sh
fi

# MPLC RT plugins from firmware/mplc4 (authoritative ABI). Web OTA also maps
# these via sa02m-update-runner; www-only must converge the same paths so a
# field board updated only via update-www-only still gets the licence publisher.
MPLC_PLUGIN_SRC="$REPO_ROOT/firmware/mplc4"
if [ -d /opt/mplc4 ] && [ -d "$MPLC_PLUGIN_SRC" ]; then
    _mplc_changed=0
    for _so in mplc_cyntron.so mplc_protocol_fast_modbus.so; do
        if [ -f "$MPLC_PLUGIN_SRC/$_so" ]; then
            if [ ! -f "/opt/mplc4/$_so" ] || ! cmp -s "$MPLC_PLUGIN_SRC/$_so" "/opt/mplc4/$_so"; then
                install -m 755 "$MPLC_PLUGIN_SRC/$_so" "/opt/mplc4/$_so" \
                    && log OK "MPLC плагин $_so обновлён в /opt/mplc4/" \
                    && _mplc_changed=1 \
                    || log WARN "не удалось установить $_so в /opt/mplc4/"
            fi
        fi
    done
    if [ "$_mplc_changed" = 1 ] && command -v systemctl >/dev/null 2>&1; then
        if systemctl is-active --quiet mplc4 2>/dev/null; then
            systemctl restart mplc4 2>/dev/null \
                && log OK "mplc4 перезапущен после обновления плагинов" \
                || log WARN "mplc4 restart после плагинов не удался"
        fi
    fi
fi

# Cloud agent web trigger (pair/token) — needed for Management → Облако
REPO_ETC="$SCRIPT_DIR/../etc"
REPO_SBIN="$SCRIPT_DIR/../usr/local/sbin"
if [ -f "$REPO_SBIN/sa02m-cloud-web-trigger.sh" ]; then
    sa02m_atomic_install -m 755 "$REPO_SBIN/sa02m-cloud-web-trigger.sh" /usr/local/sbin/sa02m-cloud-web-trigger.sh
    sed -i 's/\r$//' /usr/local/sbin/sa02m-cloud-web-trigger.sh
    log OK "sa02m-cloud-web-trigger.sh обновлён"
fi
# Privileged config-apply helpers. The sudoers loop below converges the pins
# sa02m-gateway / sa02m-mqtt, and a pin without its helper is a board that
# reports the new version while still running the OLD trust-the-caller helper —
# the in-helper argv validation IS the H1/H2 fix, the pin is only defence in
# depth (security review 1.0.6.24, F4). Deliver the two together, always.
for _h in sa02m-gateway-config-apply.sh sa02m-mqtt-config-apply.sh \
         sa02m-agent-api-ctl.sh sa02m-agent-token-store.sh sa02m-agent-root-cap.sh \
         sa02m-agent-root-exec.sh sa02m-rules-store-apply.sh sa02m-user-unit.sh \
         sa02m-agent-journal.sh; do
    # A module the board's install profile skips gets none of its helpers
    # (docs/contracts/install-profile.md §4).
    if sa02m_profile_path_excluded "/usr/local/sbin/$_h"; then
        log INFO "/usr/local/sbin/$_h: модуль пропущен профилем установки"
        continue
    fi
    if [ -f "$REPO_SBIN/$_h" ]; then
        sa02m_atomic_install -m 755 -o root -g root "$REPO_SBIN/$_h" "/usr/local/sbin/$_h"
        sed -i 's/\r$//' "/usr/local/sbin/$_h"
        log OK "$_h обновлён"
    fi
done
# Reinstall + CRLF-strip + visudo-validate ALL sa02m-* sudoers we ship, not just
# cloud: a CRLF in ANY sudoers.d file is a visudo syntax error that breaks sudo
# globally (cloud enrollment, flasher, mqtt all fail). A www-only deploy that
# fixed only sa02m-cloud left a broken sa02m-mqtt/-flasher and sudo stayed dead.
# sa02m-gateway / sa02m-alice joined the list in 1.0.6.24: both were written by
# an installer heredoc and are now committed files, so this path can converge
# them too. Safe on a board whose helpers are older — the pins name the exact
# argument vectors the shipped CGIs already send, so no order of arrival breaks
# gateway config save or the Alice enable/disable/restart buttons.
for _sud in sa02m-cloud sa02m-flasher sa02m-mqtt sa02m-gateway sa02m-alice sa02m-agent-api; do
    if sa02m_profile_path_excluded "/etc/sudoers.d/$_sud"; then
        log INFO "/etc/sudoers.d/$_sud: модуль пропущен профилем установки"
        continue
    fi
    if [ -f "$REPO_ETC/sudoers.d/$_sud" ]; then
        install -m 0440 -o root -g root "$REPO_ETC/sudoers.d/$_sud" "/etc/sudoers.d/$_sud"
        sed -i 's/\r$//' "/etc/sudoers.d/$_sud"
        visudo -cf "/etc/sudoers.d/$_sud" >/dev/null 2>&1 \
            && log OK "sudoers $_sud OK" \
            || log WARN "visudo отклонил sudoers.d/$_sud"
    fi
done
# Final aggregate check so a broken sudoers set is surfaced by the deploy.
visudo -c >/dev/null 2>&1 || log WARN "visudo -c: sudoers set has an error — проверьте /etc/sudoers.d"

# Bus-free RS-485 roster aggregator — fleet card «Опрос модулей RS-485» and the
# cloud heartbeat both read /run/sa02m-rs485-roster.json. Full install.sh runs
# scripts/10-rs485-roster.sh; www-only updates used to skip it, so an older
# image can have a live MQTT bridge roster under /run/sa02m-modbus-mqtt/ while
# the cloud card shows no modules at all.
if [ -f "$SCRIPT_DIR/10-rs485-roster.sh" ]; then
    bash "$SCRIPT_DIR/10-rs485-roster.sh" \
        && log OK "sa02m-rs485-roster установлен/обновлён" \
        || { log ERR "10-rs485-roster.sh завершился с ошибкой"; exit 1; }
fi

# Modbus→MQTT bridge — full install.sh runs 05-mqtt.sh; www-only used to skip
# it, so CE poll_power_s / name fixes never reached field devices on web update.
MQTT_OPT="$REPO_ROOT/opt/sa02m-modbus-mqtt"
BRIDGE_DIR=/opt/sa02m-modbus-mqtt
if [ -d "$BRIDGE_DIR" ] && [ -f "$MQTT_OPT/modbus_mqtt_bridge.py" ]; then
    # Install dependencies before their consumers and the entry point last.
    # Strip CRLF per file (sources may transit with CRLF). Keep the list in sync with
    # tests/test_entry_surface.py EXPECTED_MODULES and scripts/05-mqtt.sh.
    # Generated device-library table first (bridge_mr02m_map reads it lazily;
    # optional — identity without it), same as 05-mqtt.sh.
    if [ -f "$MQTT_OPT/devices_tables.py" ]; then
        install -m 0644 -o root -g root "$MQTT_OPT/devices_tables.py" "$BRIDGE_DIR/devices_tables.py"
        sed -i 's/\r$//' "$BRIDGE_DIR/devices_tables.py" 2>/dev/null || true
    fi
    sa02m_atomic_install -m 0644 -o root -g root "$MQTT_OPT/wb_profiles.json" "$BRIDGE_DIR/wb_profiles.json" || exit 1
    sa02m_atomic_install -m 0755 -o root -g root "$MQTT_OPT/wb_profile.py" "$BRIDGE_DIR/wb_profile.py" || exit 1
    for f in bridge_meta.py bridge_uart.py bridge_serial.py bridge_bus.py bridge_probe.py bridge_tcp.py bridge_rtu_tcp.py bridge_scan_lease.py \
             bridge_mqtt.py bridge_fmb.py bridge_mr02m_map.py \
             bridge_device.py bridge_mr02m.py bridge_dtv_catalog.py bridge_dtv_ce.py bridge_template_channels.py bridge_wb_dali.py bridge_template.py \
             bridge_carel.py bridge_led.py bridge_spodes.py bridge_admission.py bridge_roster.py; do
        sa02m_atomic_install -m 0755 -o root -g root "$MQTT_OPT/$f" "$BRIDGE_DIR/$f" || exit 1
        sed -i 's/\r$//' "$BRIDGE_DIR/$f" 2>/dev/null || true
    done
    # Shared Carel register map — the bridge imports it, so it has to travel
    # with a bridge refresh (this script never touches the flasher tree).
    sa02m_install_carel_pkg "$REPO_ROOT"
    sa02m_install_spodes_pkg "$REPO_ROOT"
    # Same for the shared LED map.
    sa02m_install_led_pkg "$REPO_ROOT"
    sa02m_atomic_install -m 0755 -o root -g root \
        "$MQTT_OPT/modbus_mqtt_bridge.py" "$BRIDGE_DIR/modbus_mqtt_bridge.py"
    sed -i 's/\r$//' "$BRIDGE_DIR/modbus_mqtt_bridge.py" 2>/dev/null || true
    # Device-template drop-in dir (type: template devices) — refresh shipped files.
    if [ -d "$MQTT_OPT/templates" ]; then
        install -d -m 0755 -o root -g root "$BRIDGE_DIR/templates"
        for f in "$MQTT_OPT/templates/"*.json "$MQTT_OPT/templates/README.md"; do
            [ -f "$f" ] && install -m 0644 -o root -g root \
                "$f" "$BRIDGE_DIR/templates/$(basename "$f")"
        done
    fi
    if [ -f "$MQTT_OPT/mqtt_bus_scan.py" ]; then
        install -m 0755 -o root -g root \
            "$MQTT_OPT/mqtt_bus_scan.py" "$BRIDGE_DIR/mqtt_bus_scan.py"
        sed -i 's/\r$//' "$BRIDGE_DIR/mqtt_bus_scan.py" 2>/dev/null || true
    fi
    for f in mqtt_live_snapshot.py mqtt_monitor_poll.py mqtt_monitor_stream.py; do
        install -m 0755 -o root -g root "$MQTT_OPT/$f" "$BRIDGE_DIR/$f" || exit 1
        sed -i 's/\r$//' "$BRIDGE_DIR/$f" || exit 1
    done
    if systemctl is-active --quiet sa02m-modbus-mqtt.service 2>/dev/null; then
        systemctl restart sa02m-modbus-mqtt.service \
            && log OK "sa02m-modbus-mqtt: код обновлён, сервис перезапущен" \
            || log WARN "sa02m-modbus-mqtt: код обновлён, restart не удался"
    else
        log OK "sa02m-modbus-mqtt: код обновлён (сервис не активен — без restart)"
    fi
fi

# Devices tab (DTV / CE-02m-3): API on /run/sa02m-devices/api.sock + SQLite logger + nginx /api/devices*
if [ -f "$SCRIPT_DIR/11-devices.sh" ] && [ -d "$REPO_ROOT/opt/sa02m-devices/sa02m_devices" ]; then
    bash "$SCRIPT_DIR/11-devices.sh" \
        && log OK "sa02m-devices (API+logger) установлен/обновлён" \
        || log WARN "11-devices.sh завершился с ошибкой"
fi

# The matching status.cgi is already deployed; the optional payload guard keeps
# historical www-only packages without system files usable.
if [ -f "$SCRIPT_DIR/install-status-cache.sh" ]; then
    bash "$SCRIPT_DIR/install-status-cache.sh" || exit 1
fi

sa02m_queue_runtime_activation || exit 1
log OK "Веб-интерфейс обновлён: $WEB_ROOT"
