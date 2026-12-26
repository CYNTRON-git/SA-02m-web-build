#!/bin/bash
# ═══════════════════════════════════════════════════════════════════════════
# fix-eth.sh  —  Static-IP interface recovery
# Called by: udev (ACTION==add/bind) or net-watchdog.service
#
# Логика: проверяет carrier → IP → ping-target.
# Если что-то не так — делает ifdown/ifup (читает /etc/network/interfaces.d/).
# Поддерживает eth0 и eth1 (если существует eth1.conf).
# ═══════════════════════════════════════════════════════════════════════════

LOG_FILE="/var/log/fix-eth.log"
LOG_MAX_BYTES=524288          # 512 KB — ротация лога
LOCK_DIR="/run/fix-eth"       # lock-файлы для предотвращения параллельных запусков
STATE_DIR="/run/fix-eth-state"
RECOVER_COOLDOWN=60           # секунд между восстановлениями одного интерфейса
MAX_LINK_CYCLES=5             # макс. попыток link cycle при cold-boot PHY (5 × 30с = 2.5 мин)
PING_COUNT=2
PING_TIMEOUT=3

# Подгружаем пользовательские настройки (опционально).
# Там можно задать:
#   WATCHDOG_PING_ETH0=192.168.1.1     — хост для пинга на eth0 (переопределяет шлюз)
#   WATCHDOG_PING_ETH1=10.0.0.2        — хост для пинга на eth1 (когда шлюза нет)
#   WATCHDOG_PING_ETH0=skip            — не пинговать, считать рабочим по carrier+IP
#   RECOVER_COOLDOWN=90                — изменить cooldown
[ -f /etc/sa02m_network.conf ] && source /etc/sa02m_network.conf

# ── Logging ────────────────────────────────────────────────────────────────
log() {
    local level=$1; shift
    local msg="$*"
    local ts; ts=$(date '+%Y-%m-%d %H:%M:%S')
    echo "[${ts}] [${level}] ${msg}" >> "$LOG_FILE" 2>/dev/null || true
    # stdout → journald когда вызван из сервиса
    echo "[${ts}] [${level}] ${msg}"
}

# ── Резолвер ───────────────────────────────────────────────────────────────
# Пересобрать /etc/resolv.conf независимо от того, дошёл ли ifup до if-up.d.
# Guard на -x: частичный деплой (fix-eth.sh обновлён, хелпер ещё нет)
# деградирует до сегодняшнего поведения, а не ломается.
# Одна точка правды по механизму: docs/contracts/boot-network-dns.md.
DNS_ENSURE_BIN=/usr/local/sbin/sa02m-dns-ensure.sh
dns_ensure() {
    [ -x "$DNS_ENSURE_BIN" ] || return 0
    "$DNS_ENSURE_BIN" "$1" >/dev/null 2>&1 || true
}

# ── Статические маршруты из конфига ────────────────────────────────────────
# Строки `post-up ip route add …` выполняет только успешный ifup; упавший ifup
# и link cycle ниже оставляют плату без них. Хелпер возвращает недостающие,
# не выполняя строк конфига. Guard на -x: частичный деплой деградирует до
# сегодняшнего поведения; timeout — хелпер синхронен внутри прохода сторожа.
# Контракт: docs/contracts/boot-network-routes.md
ROUTES_ENSURE_BIN=/usr/local/sbin/sa02m-routes-ensure.sh
routes_ensure() {
    [ -x "$ROUTES_ENSURE_BIN" ] || return 0
    timeout 10 "$ROUTES_ENSURE_BIN" "$1" >/dev/null 2>&1 || true
}

rotate_log() {
    [ -f "$LOG_FILE" ] || return
    local size; size=$(stat -c%s "$LOG_FILE" 2>/dev/null || echo 0)
    if (( size > LOG_MAX_BYTES )); then
        tail -n 200 "$LOG_FILE" > "${LOG_FILE}.tmp" && mv "${LOG_FILE}.tmp" "$LOG_FILE"
        log INFO "Лог ротирован (>${LOG_MAX_BYTES} байт)"
    fi
}

# ── Link / IP / ping-target detection (без ethtool) ───────────────────────
carrier_up() {
    # /sys/class/net/ethX/carrier = 1 если физический линк есть
    local iface=$1
    [ -f "/sys/class/net/${iface}/carrier" ] || return 1
    [ "$(cat "/sys/class/net/${iface}/carrier" 2>/dev/null)" = "1" ]
}

has_ip() {
    local iface=$1
    ip -4 addr show dev "$iface" 2>/dev/null | grep -q 'inet '
}

debug_iface_state() {
    local iface=$1 addr route carrier oper
    carrier=$(cat "/sys/class/net/${iface}/carrier" 2>/dev/null || echo "?")
    oper=$(cat "/sys/class/net/${iface}/operstate" 2>/dev/null || echo "unknown")
    addr=$(ip -4 addr show dev "$iface" 2>/dev/null | awk '/inet /{print $2}' | tr '\n' ' ')
    route=$(ip route show dev "$iface" 2>/dev/null | tr '\n' ';')
    log INFO "$iface: debug carrier=${carrier} operstate=${oper} addr='${addr:-none}' routes='${route:-none}'"
}

iface_bootstrap_in_progress() {
    local iface=$1
    local unit state substate

    # Во время boot/restart networking.service и ifup@ethX могут поднимать
    # интерфейс параллельно. В этот момент нельзя запускать своё ifdown/ifup:
    # это приводит к гонке за ifupdown lock и откладывает восстановление.
    for unit in networking.service "ifup@${iface}.service"; do
        state=$(systemctl show -p ActiveState --value "$unit" 2>/dev/null)
        substate=$(systemctl show -p SubState --value "$unit" 2>/dev/null)
        case "${state}:${substate}" in
            activating:*|active:running|active:start*|deactivating:*)
                return 0
                ;;
        esac
    done

    return 1
}

get_gateway() {
    # Читаем шлюз из interfaces.d (не из routing table — она может быть пустой).
    # Возвращает пустую строку если шлюз не задан — это нормально для LAN-only интерфейсов.
    local iface=$1
    local conf="/etc/network/interfaces.d/${iface}.conf"
    [ -f "$conf" ] && awk '/^[[:space:]]*gateway/{print $2; exit}' "$conf"
}

state_file_for_iface() {
    local iface=$1
    echo "${STATE_DIR}/${iface}.last_ok_target"
}

remember_target_success() {
    local iface=$1
    local target=$2
    mkdir -p "$STATE_DIR"
    printf '%s\n' "$target" > "$(state_file_for_iface "$iface")"
}

target_was_reachable_before() {
    local iface=$1
    local target=$2
    local state_file

    state_file=$(state_file_for_iface "$iface")
    [ -f "$state_file" ] || return 1
    [ "$(cat "$state_file" 2>/dev/null)" = "$target" ]
}

# Состояние «шлюз заведомо недоступен, но интерфейс считаем рабочим»
# пишем в файл, чтобы не повторять один и тот же INFO каждые 30 секунд.
# Сообщение появится только при изменении состояния (ok→fail или новый boot).
gateway_warned_state_file() {
    local iface=$1
    echo "${STATE_DIR}/${iface}.gw_unreachable_warned"
}

# check_connectivity iface
# Уровни проверки (применяется первый подходящий):
#   1. WATCHDOG_PING_<IFACE> задан явно → пинг этого хоста
#   2. Шлюз задан в interfaces.d → пинг шлюза
#   3. Ни шлюза, ни custom-пинга → пропускаем проверку (carrier+IP достаточно)
# Возвращает: 0 — OK/пропущено, 1 — хост недоступен
check_connectivity() {
    local iface=$1
    local iface_upper target_source custom_ping_var target warn_file
    iface_upper=$(echo "$iface" | tr '[:lower:]' '[:upper:]' | tr '-' '_')
    target_source="gateway"

    # Явно заданная цель пинга для интерфейса (переопределяет шлюз)
    # Пример: WATCHDOG_PING_ETH1=10.0.0.2 в /etc/sa02m_network.conf
    custom_ping_var="WATCHDOG_PING_${iface_upper}"
    target="${!custom_ping_var:-}"

    if [ -n "$target" ]; then
        target_source="custom"
    else
        target=$(get_gateway "$iface")
    fi

    # "skip" — явный отказ от пинга для этого интерфейса
    [ "$target" = "skip" ] && return 0

    if [ -z "$target" ]; then
        # Нет ни шлюза, ни custom-цели — пропускаем ping.
        # Интерфейс считается здоровым при наличии carrier + IP.
        return 0
    fi

    warn_file=$(gateway_warned_state_file "$iface")

    # Если шлюз уже помечен как «никогда не отвечал» — используем короткий ping
    # (1 пакет, 1 сек) чтобы проверить, не появился ли он, без 6-секундной задержки.
    local _pc="$PING_COUNT" _pt="$PING_TIMEOUT"
    if [ "$target_source" = "gateway" ] \
       && ! target_was_reachable_before "$iface" "$target" \
       && [ -f "$warn_file" ]; then
        _pc=1; _pt=1
    fi

    if ping -c "$_pc" -W "$_pt" -q "$target" >/dev/null 2>&1; then
        remember_target_success "$iface" "$target"
        # Восстановились — лог только если ранее писали WARN.
        if [ -f "$warn_file" ]; then
            log INFO "$iface: связь со шлюзом ${target} восстановлена"
            rm -f "$warn_file"
        fi
        return 0
    fi

    # Если используем fallback на gateway и он ни разу не отвечал после запуска,
    # не считаем это аварией: на isolated-LAN шлюз может быть указан формально.
    # Лог пишем ОДИН раз, потом молчим.
    if [ "$target_source" = "gateway" ] && ! target_was_reachable_before "$iface" "$target"; then
        if [ ! -f "$warn_file" ]; then
            log INFO "$iface: шлюз ${target} недоступен с момента старта; интерфейс считаем рабочим по carrier+IP"
            mkdir -p "$STATE_DIR"
            : > "$warn_file"
        fi
        return 0
    fi

    # Шлюз ранее был доступен — пишем WARN один раз.
    if [ ! -f "$warn_file" ]; then
        log WARN "$iface: хост ${target} недоступен"
        mkdir -p "$STATE_DIR"
        : > "$warn_file"
    fi
    return 1
}

# ── Lock: предотвращает параллельный запуск для одного интерфейса ──────────
acquire_lock() {
    local iface=$1
    mkdir -p "$LOCK_DIR"
    local lock="${LOCK_DIR}/${iface}.lock"
    # Проверяем cooldown: если последнее восстановление было < RECOVER_COOLDOWN сек назад
    if [ -f "$lock" ]; then
        local last_ts; last_ts=$(cat "$lock" 2>/dev/null || echo 0)
        local now; now=$(date +%s)
        if (( now - last_ts < RECOVER_COOLDOWN )); then
            log INFO "$iface: cooldown активен, пропуск ($(( RECOVER_COOLDOWN - (now - last_ts) ))с осталось)"
            return 1
        fi
    fi
    date +%s > "$lock"
    return 0
}

release_lock() {
    local iface=$1
    rm -f "${LOCK_DIR}/${iface}.lock"
}

# The boot unit may advance one already-budgeted PHY cycle after two failures.
# Recheck after the settle delay; daemon restarts later in the boot stay on
# their normal schedule. Only enabled ifupdown stanzas may trigger this pass.
boot_retry_due() {
    local iface=$1 conf=$2 uptime
    case "$iface" in eth[01]|end[01]) ;; *) return 1 ;; esac
    read -r uptime _ < /proc/uptime || return 1
    [[ ${uptime%%.*} =~ ^[0-9]+$ ]] && (( ${uptime%%.*} < 90 )) || return 1
    [ ! -e /run/sa02m-imaging.lock ] && [ ! -e "$LOCK_DIR/$iface.lock" ] &&
        [ ! -e "$LOCK_DIR/$iface.boot_retry_used" ] &&
        [ "$(cat "$LOCK_DIR/$iface.link_cycle_count" 2>/dev/null)" = 2 ] &&
        [ "${MAX_LINK_CYCLES:-5}" -gt 2 ] &&
        [ "$(cat "/sys/class/net/${iface}/carrier" 2>/dev/null)" = 0 ] || return 1
    awk -v dev="$iface" '
        { sub(/#.*/, "") }
        $1 == "auto" || $1 == "allow-auto" || $1 == "allow-hotplug" {
            for (i = 2; i <= NF; i++) if ($i == dev) enabled = 1
        }
        $1 == "iface" && $2 == dev && $3 == "inet" && ($4 == "static" || $4 == "dhcp") { ipv4 = 1 }
        END { exit !(enabled && ipv4) }
    ' "$conf"
}

# ── Основное восстановление интерфейса ────────────────────────────────────
recover_iface() (
    local iface=$1 mode=${2:-normal} needs_carrier=0
    local conf="/etc/network/interfaces.d/${iface}.conf"

    # Интерфейс не сконфигурирован — пропускаем
    [ -f "$conf" ] || return 0
    # Нет физического устройства
    [ -d "/sys/class/net/${iface}" ] || return 0

    if [ "$mode" = boot-retry ]; then
        boot_retry_due "$iface" "$conf" || return 0
        sleep 4
    fi

    # udev/monitor use one systemd instance, the watchdog invokes this script
    # directly. Serialize their carrier cycles and re-read sysfs under the lock.
    if ! carrier_up "$iface"; then
        if command -v flock >/dev/null 2>&1; then
            exec 8>"$LOCK_DIR/$iface.phy.flock" || return 0
            flock -n 8 || return 0
        elif [ "$mode" = boot-retry ]; then
            return 0
        fi
        if [ "$mode" = boot-retry ]; then
            boot_retry_due "$iface" "$conf" && ! iface_bootstrap_in_progress "$iface" || return 0
        fi
        carrier_up "$iface" || needs_carrier=1
    fi

    # 1. Нет физического линка — повторять link cycle до MAX_LINK_CYCLES раз.
    #    IP101A / EMAC на cold boot может требовать нескольких попыток autoneg.
    #    Stuck PHY with cable often shows operstate=dormant|unknown (admin UP),
    #    not only "down" — gating on down alone skipped recovery until re-plug.
    if [ "$needs_carrier" = 1 ]; then
        local oper flags admin_up=0 _link_after_cycle=0
        oper=$(cat "/sys/class/net/${iface}/operstate" 2>/dev/null || echo unknown)
        flags=$(cat "/sys/class/net/${iface}/flags" 2>/dev/null || echo 0)
        # IFF_UP = 0x1
        [ "$((flags & 1))" -eq 1 ] && admin_up=1
        local _cycle_count_file="${LOCK_DIR}/${iface}.link_cycle_count"
        local _cycle_count; _cycle_count=$(cat "$_cycle_count_file" 2>/dev/null || echo 0)
        local _do_cycle=0
        if [ "$_cycle_count" -lt "${MAX_LINK_CYCLES:-5}" ] && [ "$admin_up" = "1" ]; then
            case "$oper" in
                down|dormant|unknown|"") _do_cycle=1 ;;
            esac
        fi
        if [ "$mode" = boot-retry ]; then
            [ "$_do_cycle" = 1 ] && [ ! -e /run/sa02m-imaging.lock ] &&
                [ "$(cat "/sys/class/net/${iface}/carrier" 2>/dev/null)" = 0 ] &&
                mkdir "$LOCK_DIR/$iface.boot_retry_used" 2>/dev/null || return 0
            log INFO "$iface: дополнительная попытка PHY при загрузке"
        fi
        if [ "$_do_cycle" = "1" ]; then
            _cycle_count=$(( _cycle_count + 1 ))
            mkdir -p "$LOCK_DIR"
            printf '%s\n' "$_cycle_count" > "$_cycle_count_file"
            log INFO "$iface: carrier=0 operstate=${oper}, link cycle ${_cycle_count}/${MAX_LINK_CYCLES:-5} (cold-boot PHY renegotiate)"
            ip link set "$iface" down 2>/dev/null || true
            sleep 1
            ip link set "$iface" up   2>/dev/null || true
            sleep 1
            # mii-tool -r перезапускает autoneg через MDIO напрямую (независимо от ядра)
            mii-tool -r "$iface" 2>/dev/null || ethtool -r "$iface" 2>/dev/null || true
            sleep 3
            # A slow PHY can come up inside this ~6 s cycle (it did on the
            # bench 1.135 cold boot of 2026-10-30, docs/bugs/BUGLOG.md). A
            # carrier change emits no uevent (udevadm monitor on 1.135; the
            # eth0 carrier=1 rule that never fired is gone from
            # 99-lan-recovery.rules), so nothing reacts to link-up between
            # net-watchdog passes — the routes the `ip link set down` above
            # flushed came back 65 s later. Re-read carrier and continue into
            # the carrier-up path in this same pass.
            carrier_up "$iface" && _link_after_cycle=1
        elif [ "$admin_up" = "1" ]; then
            # Admin UP and no full cycle due — the budget is spent (or, in
            # theory, operstate is outside the cycle set with budget left:
            # unreachable on a physical port, harmless): the IP101A under the
            # generic PHY driver does not restart autoneg by itself when a
            # partner appears after a cable-less boot, so a cable plugged after
            # cycle 5 left the board off the LAN until reboot (bench 1.135
            # 2026-10-28, docs/bugs/BUGLOG.md). One MDIO autoneg restart per
            # pass, no down/up, no sleeps; the next carrier=1 pass resets the
            # counter. mii-tool's stdout («restarting autonegotiation...») is
            # silenced — it would be a third journal line every 30 s.
            mii-tool -r "$iface" >/dev/null 2>&1 || ethtool -r "$iface" >/dev/null 2>&1 || true
            log INFO "$iface: нет физического линка (carrier=0 operstate=${oper} cycles=${_cycle_count}), перезапуск автосогласования"
            debug_iface_state "$iface"
        else
            # Admin DOWN (ifup never ran, or the operator took the port down): leave it alone.
            log INFO "$iface: нет физического линка (carrier=0 operstate=${oper} cycles=${_cycle_count}), пропуск"
            debug_iface_state "$iface"
        fi
        if [ "$_link_after_cycle" = "1" ]; then
            # This cycle flushed routes. Finish the ordinary guarded IP pass
            # even when the link monitor misses or coalesces our own edge.
            mode=normal
            log INFO "$iface: линк появился после link cycle ${_cycle_count}"
        else
            [ "$mode" = boot-retry ] && return 0
            [ -x /usr/local/bin/sa02m-eth0-led.sh ] && /usr/local/bin/sa02m-eth0-led.sh || true
            return 0
        fi
    fi

    exec 8>&-
    [ "$mode" = boot-retry ] && return 0

    # Carrier есть — перевзводим бюджет link cycle. Счётчик ограничивает только
    # ПОДРЯД идущие неудачные попытки; без сброса исчерпанный бюджет блокировал
    # восстановление до перезагрузки: стенд 2026-07-29/30, eth1 часами писал
    # «cycles=5, пропуск», и recovery больше не запускался. Живой линк = новый
    # отказ в будущем получает свежие MAX_LINK_CYCLES попыток.
    rm -f "${LOCK_DIR}/${iface}.link_cycle_count" 2>/dev/null || true

    # 2. Если networking.service ещё назначает IP — не мешаем.
    if iface_bootstrap_in_progress "$iface"; then
        log INFO "$iface: ifupdown в процессе, IP-recovery пропущен"
        # LED: PHY сбросит trigger после link-up; ставим с задержкой 5с в фоне —
        # к этому моменту PHY уже стабилен и networking назначил IP.
        ( sleep 5; [ -x /usr/local/bin/sa02m-eth0-led.sh ] && /usr/local/bin/sa02m-eth0-led.sh ) &
        disown 2>/dev/null || true
        return 0
    fi

    # 3. Нет IP-адреса — единственная причина для ifdown/ifup.
    #    Недоступность шлюза/интернета НЕ является поводом для сброса интерфейса.
    if ! has_ip "$iface"; then
        log WARN "$iface: нет IP-адреса"
    else  # carrier up, IP assigned
        # IP есть — только логируем состояние шлюза, восстановление не нужно.
        # Проверяем наличие default route (может пропасть после link bounce / boot
        # когда PHY поднялся позже ifup) и восстанавливаем из конфига или lease-файла.
        local iface_type
        iface_type=$(awk '/^[[:space:]]*iface[[:space:]]/{print $4; exit}' "$conf" 2>/dev/null)
        if ! ip route show default dev "$iface" | grep -q .; then
            local gw metric
            metric=$(awk '/^[[:space:]]*metric/{print $2; exit}' "$conf" 2>/dev/null)
            if [ "$iface_type" = "dhcp" ]; then
                gw=$(awk '/option routers/{gsub(/;/,"",$3); print $3; exit}' \
                     "/var/lib/dhcp/dhclient.${iface}.leases" 2>/dev/null)
            else
                gw=$(awk '/^[[:space:]]*gateway/{print $2; exit}' "$conf" 2>/dev/null)
            fi
            if [ -n "$gw" ]; then
                log INFO "$iface: маршрут по умолчанию отсутствует, восстанавливаем via ${gw}"
                ip route add default via "$gw" dev "$iface" ${metric:+metric $metric} 2>/dev/null || true
            fi
        fi
        # Тот же класс отказа, что и у маршрута выше: если ifup упал на шаге
        # gateway (поздний carrier), его хуки if-up.d не выполнились и
        # /etc/resolv.conf остался пустым. Маршрут здесь восстанавливался с
        # 1.0.3.27, резолвер — нет. Хелпер идемпотентен и почти бесплатен:
        # при уже поданной записи выходит после одного [ -e ].
        # Контракт: docs/contracts/boot-network-dns.md
        dns_ensure "$iface"
        routes_ensure "$iface"
        check_connectivity "$iface"
        # Gratuitous ARP burst: каждую секунду 15с — перекрывает окно когда
        # Windows выходит из ARP FAILED (~15-20с от device offline).
        # Один раз за загрузку (маркер в /run/).
        local grat_marker="${STATE_DIR}/${iface}.grat_arp_done"
        if [ ! -f "$grat_marker" ] && command -v python3 >/dev/null 2>&1 \
           && [ -f /usr/local/bin/sa02m-grat-arp.py ]; then
            touch "$grat_marker"
            python3 /usr/local/bin/sa02m-grat-arp.py "$iface" 2>/dev/null || true
            (
                for _rep in 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
                    sleep 1
                    python3 /usr/local/bin/sa02m-grat-arp.py "$iface" 2>/dev/null || true
                done
            ) &
            disown 2>/dev/null || true
        fi
        # LED eth0_link: устанавливаем здесь — PHY уже стабилен (после bounce),
        # нет race condition с PHY driver который сбрасывает trigger при link-up.
        [ -x /usr/local/bin/sa02m-eth0-led.sh ] && /usr/local/bin/sa02m-eth0-led.sh || true
        return 0
    fi

    # ── Восстановление IP ─────────────────────────────────────────────────
    acquire_lock "$iface" || return 0

    log INFO "$iface: начало процедуры восстановления"
    debug_iface_state "$iface"

    # ifdown/ifup — применяет статику из interfaces.d правильно
    if command -v ifdown >/dev/null 2>&1; then
        ifdown "$iface" 2>/dev/null || true
        sleep 1
        ifup  "$iface" 2>/dev/null
    else
        # fallback: ip link + ручная установка адреса из конфига
        ip link set "$iface" down 2>/dev/null || true
        sleep 1
        ip link set "$iface" up   2>/dev/null || true
        sleep 2
        local ip nm gw2
        ip=$(awk '/^[[:space:]]*address/{print $2; exit}' "$conf")
        nm=$(awk '/^[[:space:]]*netmask/{print $2; exit}' "$conf")
        gw2=$(awk '/^[[:space:]]*gateway/{print $2; exit}' "$conf")
        [ -n "$ip" ] && ip addr add "${ip}/${nm:-24}" dev "$iface" 2>/dev/null || true
        [ -n "$gw2" ] && ip route add default via "$gw2" dev "$iface" 2>/dev/null || true
    fi

    sleep 2

    if has_ip "$iface"; then
        log INFO "$iface: восстановлен, IP=$(ip -4 addr show dev "$iface" | awk '/inet /{print $2}')"
        debug_iface_state "$iface"
        release_lock "$iface"
        # «Кабель пришёл позже»: восстановление прошло, резолвер тоже должен
        # быть подтверждён — ifdown/ifup выше мог снова не дойти до if-up.d.
        dns_ensure "$iface"
        routes_ensure "$iface"
        # Grat-ARP burst после восстановления IP (тот же механизм что и при has_ip)
        local grat_marker="${STATE_DIR}/${iface}.grat_arp_done"
        if [ ! -f "$grat_marker" ] && command -v python3 >/dev/null 2>&1 \
           && [ -f /usr/local/bin/sa02m-grat-arp.py ]; then
            touch "$grat_marker"
            python3 /usr/local/bin/sa02m-grat-arp.py "$iface" 2>/dev/null || true
            (
                for _rep in 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
                    sleep 1
                    python3 /usr/local/bin/sa02m-grat-arp.py "$iface" 2>/dev/null || true
                done
            ) &
            disown 2>/dev/null || true
        fi
        [ -x /usr/local/bin/sa02m-eth0-led.sh ] && /usr/local/bin/sa02m-eth0-led.sh || true
    else
        log ERROR "$iface: восстановление не удалось"
        debug_iface_state "$iface"
        release_lock "$iface"
    fi
)

# ── Точка входа ────────────────────────────────────────────────────────────
rotate_log
mkdir -p "$LOCK_DIR"
mkdir -p "$STATE_DIR"

# The udev add/bind event can precede a profile or IP assignment. Apply the
# hardware pair even on 1ETH, without bringing up an unconfigured second LAN.
if [[ ${1:-} == eth1 && -e /sys/class/net/eth1/address &&
      -f /run/sa02m-eth0-mac-ready && -x /usr/local/sbin/sa02m-net-identity.py ]]; then
    timeout 12 /usr/bin/python3 -I -B /usr/local/sbin/sa02m-net-identity.py late ||
        log WARN "eth1: адрес Ethernet не подтверждён"
fi

# Если передан конкретный интерфейс (из udev: KERNEL==ethX) — работаем только с ним
# Иначе — проверяем все сконфигурированные интерфейсы
if [ "$1" = --boot-carrier-retry ]; then
    recover_iface "$2" boot-retry
elif [ -n "$1" ]; then
    recover_iface "$1"
else
    # Оба именования: eth*.conf (канонические имена) и end*.conf (legacy).
    for conf in /etc/network/interfaces.d/eth*.conf /etc/network/interfaces.d/end*.conf; do
        [ -f "$conf" ] || continue
        iface=$(basename "$conf" .conf)
        recover_iface "$iface"
    done
fi
