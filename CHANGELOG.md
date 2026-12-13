# СА-02м Web Interface — Журнал изменений

Платформа: Armbian Linux (ARM) · nginx + fcgiwrap · Bash CGI + Python-демон `sa02m-flasher`  
Актуальная версия — в первом разделе ниже.

---

## 1.0.8.6 - Recovery and measurement validity (December 2026, bench candidate)

- **Alice and cloud control**. Retire disconnected sessions before retrying. Ignore delayed commands, names and unlink replies from previous sessions or enrollments. Keep the cleanup failure visible until recovery and restore the prior enrollment on an isolated write failure. Publish the local configuration socket only when it is listening.
- **CE-02m-3**. Check firmware and renew subscriptions after a line handover. Discard old acknowledgements, malformed subscription replies and measurements outside confirmed ranges.
- **Update**. Fail the health check if the transaction delivered the version file and it disappeared before commit. Test a normal update from the 1.0.8.2 runner and rollback on a stale application version.
- **Cloud**. Measure report intervals, pairing lifetime and watchdog checks with a monotonic clock. Preserve the last acknowledged report on transport failures and publish status atomically. Reload the current catalogue before the gateway can request it during reconnection.
- **Panel**. Resume polling after a lost response. Protect the COM configuration and service state from late reads, avoid duplicate submissions, and distinguish a stopped agent from a working connection.
- **Measurements**. Confirm Carel availability on a complete poll, flag non-finite readings, and keep the operating state separate from the alarm indication. Read the MP02 alarm reaction where available. Exclude failed DTV, CE and MTD readings from live values and history. Keep energy stale until its own read succeeds.
- **HomeKit**. Mark a sensor unavailable when it loses all mapped measurement properties. A zero reading remains valid.
- **OPC UA**. Separate client writes from MQTT readings in both gateways. Restore typed controls after broker restarts and refuse commands while the broker is disconnected.
- **Installation**. Publish complete logrotate rules, back up damaged rules under unique names and preserve valid files with names resembling temporary files.
- **Board**. Include the reviewed RTC result and shared-bus retry changes. See [qualification and remaining device tests](docs/audits/2026-12-13-sa02m-1086.md) before any deployment.

## 1.0.8.5 - Mixed device discovery (December 2026, previous test build)

- The 1ETH trial included mixed WB and MR identification. The assembly baseline for the next candidate is the audited application tree at `8fd7ac8d`. The [R2 board record](docs/audits/2026-12-10-sa136-postflash-r2.md) describes a specific installed image.

## 1.0.8.4 - Показания выходов и управление службами (декабрь 2026)

- При загрузке СА-02м применяет постоянный MAC каждого Ethernet-порта до DHCP. MPLC проверяет адрес основного порта перед запуском, в том числе после позднего переименования интерфейса.
- Панель передаёт включение и выключение HomeKit и Home Connect диспетчеру служб. Итог виден после фактического переключения. При отказе сохраняются сопряжения и привязки.
- После возврата телеметрии датчик снова появляется в сети в Яндексе. Облачный клиент сохраняет TLS-соединение во время ожидания сообщений.
- При подготовке заводской копии очищаются Ethernet-адреса донора. Обычное обновление установленного контроллера сохраняет назначенные ему адреса.
- OPC UA и HomeKit получили cryptography 51.0.1 с OpenSSL 4.1.1. Штатное автономное обновление проверяет происхождение библиотек и сохраняет выбранные службы.
- В окне привязок появились показания счётчиков воды, газа и тепла, концентрация частиц, контакты дыма и газа. Концентрация CO, расход и осадки доступны в локальном API и облаке ЦИНТРОН.
- Для камеры можно привязать готовый публичный HTTPS/HLS-поток. Алиса получает адрес при запросе видео. Датчик движения работает независимо.
- Вкладка «Система» при открытии считывает действующую политику автоформатирования exFAT с платы и после сохранения показывает принятое значение.
- В карточке выходов актуальные включённые и выключенные каналы показаны цветом, недоступные и устаревшие показания — серым. Актуальность питания USB проверяется отдельно.
- Кнопка «Прочитать GPIO» видна только на платах с чтением через GPIO sysfs. На платах с расширителем I²C панель показывает данные штатной телеметрии.
- В автономной поставке Node-RED и npm обновлена библиотека `tar`. В Node-RED также исправлена зависимость `ws` ветки 7. Штатное обновление проверяет ранее установленные копии Node-RED и npm, сохраняя потоки, их учётные данные и состояние службы.
- Для OPC UA и опционального моста Apple HomeKit обновлена библиотека `cryptography` до 51.0.1 со встроенным OpenSSL 4.1.1. Полный автономный комплект может доставить десять проверенных пакетов HomeKit для последующей установки по выбору оператора.
- Изменение политики автоформатирования exFAT возвращает одно сообщение JSON. Диагностика сканера больше не нарушает обмен с панелью.
- После удаления CODESYS панель проверяет наличие установленного пакета или исполняемого файла. Сохранившаяся оболочка systemd больше не скрывает кнопку установки.
- Home API читает события через службу архива устройств, которая выбирает носитель и управляет блокировкой журнала.
- При временно занятой операции службы активация runtime сохраняет данные ранее проверенной версии и повторяет проверку перед открытием управления.
- Штатное обновление сохраняет существующий список пользователей и паролей nginx. Явный параметр `--pass` по-прежнему задаёт пароль nginx при установке.

## 1.0.8.3 - Runtime activation, service controls and polling status (November 2026)

- Give each isolated Python dependency check up to 120 seconds within the 540-second verification limit. Runtime activation can wait up to five seconds for the current RS-485 roster job to finish. On the physical R4 donor, activation finished without a restart under both RT and SMP. Both kernels passed all 15 installed-release checks.
- Verify the R4 capture against the physical donor. All 437 installed product paths matched. After restoration, all 13 managed service states and eight additional service policies matched their pre-capture values. COM4 returned 20 valid Modbus replies from each of two modules, and the installed Node-RED JSONata filter returned 18 for the three-record fixture.
- The R4 FEL receiver wrote and read back all 4,442,739,200 bytes in ARM QEMU. On the first ordinary SMP boot of that receiver, systemd created a new machine ID and the runtime consumed its seal automatically. All five groups verified on the first attempt at 219.341 seconds after boot. Physical seal consumption also passed on the running A40i donor. A first installation on a separate physical receiver remains open.
- Preserve rc.local when shrinking images that use the SA-02m first-boot eMMC expander.
- Verify the full FEL write, its readback, the FAT boot script and the ext4 runtime seal before reboot. R2 passed this test on an 8 GiB virtual receiver and was withdrawn after its ordinary first boot exposed a runtime verification timeout. The R3 FEL receiver wrote and verified all 4,532,896,256 bytes. On the first ordinary cold boot of that receiver in ARM QEMU, both attempts at runtime verification timed out and the seal was retained. R3 was rejected for serial use and was never published.
- Install root-owned product code with safe permissions even when the transfer archive grants group write access. On the physical 1ETH donor the first refresh passed 12 of 13 checks and warned that the devices journal could not be prepared. Repacking the same files with modes 0755/0644 restored all 13 checks. The count of unsafe product paths fell from 20 to zero.
- Remove verified commissioning directories from the offline image during first-boot preparation. A separate R2 image copy contained 37 such directories. The cleanup removed all 37, and its second pass found zero. R3 also removed 37 directories and its second pass found zero. The 437 installed product paths checked in the captured image matched the physical donor.
- Include 14 signed Noble package upgrades and Ubuntu wireguard-go in the serial image. The standard Ubuntu and Starterkit kernel security admission remains open. Production authorization covers this 1.0.8.3 batch under the recorded exception.
- Retry a complete runtime verification once after an actual subprocess timeout during first boot. Retain the sealed state when the second verification times out or validation finds altered bytes.
- Bind offline npm advisory replay to the original acquisition time and exact request, response and artifact digests.
- Retry Ethernet PHY negotiation once during early boot if the first two cycles leave a configured port without carrier. When a cycle restores the link, restore routes in the same pass. DHCP option 121 remains available for site networks.
- Build both vendor kernel profiles with the Netfilter and OverlayFS fixes for CVE-2024-1086 and CVE-2023-0386. Security coverage of the full vendor kernel remains open.
- Refresh an existing installation with a missing MPLC timeout drop-in directory. Install the factory fstab with root ownership and mode 0644. Restore the hardware watchdog and retry deferred runtime activation when an OTA rollback is interrupted.
- Pin the HomeKit ARM cryptography wheel with OpenSSL 4.0.3 and check the entire wheel set. Check the exact Node binary and all numbered upstream Node advisories. For unavailable Ubuntu advisory pages, check the official Ubuntu Security Tracker Git record against the package and severity evidence. Keep inconclusive results open. Verified provider data can be replayed offline.
- Bind a managed image to the donor runtime receipt, verify the private acquisition and its derivative, and publish only after sealing succeeds. Reject a donor that still holds a dated full-system configuration backup. Limit cleanup of update state to the intended files.

- Verify standard Ubuntu network hooks and systemd template instances during image preparation. Zero and read back free ext4 blocks on the sealed distribution copy before compression.
- Supply a reproducible opt-in TUN build for the two shipped kernel profiles. The donor passed repeated IPv4 data transfers with OpenVPN and Ubuntu wireguard-go. During R3 preparation the physical donor passed all 15 installed-release checks under each kernel. Ethernet carrier appeared 58.898 s after RT boot and 58.958 s after SMP boot. On SMP, MII confirmed 100BASE-TX full duplex and the interface reported zero RX and TX errors.

- Show the outcome and freshness of actual device polling. Derive COM membership from the current saved poll configuration and preserve device history when a binding moves.
- Separate orderly reboot and web restart admission from completion. Track privileged service operations through their PID1 workers, guard cached service lists by boot and operation lifetime, and bound MPLC start and stop.
- Limit root-console password failures at the privileged verifier. Preserve genuine command exit codes and display authentication and throttle outcomes separately.
- Stage isolated Python environments before switching consumers. Verify the selected interpreters and service processes, preserve administrative unit policy, and restore the previous selection on a failed switch.
- Bind release admission to the exact dependency locks, distributed payloads and installed target inventory. Record applicable advisories and incomplete coverage before release or image capture.
- Preserve Node-RED process identity checks when the runtime changes its process title.
- Migrate the optional MQTT to OPC UA service through its managed entry point. MQTT telemetry refreshes values without echoing a write command. Accepted OPC UA value changes publish in order to the existing MQTT control topic.
- Run MQTT to SNMP with its pinned Python dependencies after verified activation. Both optional protocol services preserve their installed enablement and run state.
- Complete journal readiness in an independent PID1 worker and verify required readers and writers. Preserve archive history and recognize an absent optional stand.
- Set the ext4 commit interval to 60 seconds, retain unrelated filesystem defaults, and verify ordered data mode at the next mount. Bind a clone's runtime epoch to the verified capture and its own first boot.
- Distinguish a Modbus diagnostic timeout from an unsupported diagnostic register in Flasher messages. The historical COM4 interruption still lacks a confirmed cause.

## 1.0.8.2 - Journal, device controls and image preparation (November 2026)

- Keep cleared journal events excluded when previously disconnected storage returns, and coordinate clear operations across archive readers and writers. Validate stored generations through a partial index so normal journal reads do not scan the full archive.
- Preserve DTV automatic and all-measurement selection in the MQTT panel, including the complete supported measurement catalogue.
- Keep optional-service policy consistent across online and full updates; preserve navigation access during scrolling and viewport changes.
- Report Home API backend failures without exposing private exception details, and include the complete runtime dependency set in the Home API pilot.
- Bound boot carrier waits by monotonic time and leave configured MAC assignment to ifupdown before the interface is raised.
- Sanitize donor network overrides only during explicit image preparation and reject active vendor paths that could restore a shared MAC.
- Require image checksums, reject mounted receiver targets, and propagate decompression and write failures when flashing an image.
- Update the locked Node-RED payload and route installation through one pinned archive verifier with compatibility, health and rollback checks. Critical/High findings in the exact artifact block release; lower findings remain reported.
- Parse native systemd unit properties and quoted relations correctly during journal preparation; preserve private CI fixture isolation. This transition requires a full refresh before golden-image preparation. Logger-only first OTA can still refuse its graph budget and is explicitly deferred.
- Preserve the remaining Linux, dependency-isolation, throttle and flashing audit findings in the release audit handoff; this release does not claim completion of the whole-project audit.
## 1.0.8.1 - MasterPLC project upload and recovery (November 2026)

- Accept controller ZIP uploads through the panel and report the running project identity and version from MasterPLC.
- Restore the previous configuration if verification fails. The panel reports a separate error when the restored runtime cannot confirm the previous project.

## 1.0.8.0 - Release version alignment (November 2026)

- Advance release metadata and served asset cache keys to 1.0.8.0. MQTT bridge command status and dashboard CPU sampling behavior remain unchanged from 1.0.7.40.

## 1.0.7.40 - Reliable MQTT bridge command status (November 2026)

- Wait for the correlated bridge command result and confirmed service state before reporting completion on the MQTT page. Keep controls pending while the action runs.
- Prevent delayed status responses from restoring an obsolete bridge state, reject commands while status is unknown, and show command failures beside the bridge control.
- Cover delayed completion, stale polls, operation identity, failures, deadlines and tab changes with actual-function and browser regressions.

## 1.0.7.39 - Consistent dashboard CPU sampling (November 2026)

- Measure CPU usage across one local 50 ms interval before calculating a result, avoiding single-tick spikes from adjacent reads while retaining genuine idle and full-load readings and the existing aggregate formula.
- Remove the nonfunctional private CPU baseline cache and its clock/file operations. Preserve trusted dashboard values when a current sample is invalid; snapshot caching and collection cadence stay unchanged.
- Cover the shipped sampler and direct consumers with deterministic sample-order, invalid-input, ignored-cache and independent concurrent-call regressions.

## 1.0.7.38 - Cloud device deletion and scenario readiness (November 2026)

- Handle correlated cloud device deletion through the existing locked catalog update, membership cleanup and registry reload. Reject malformed or foreign-profile requests, and report persistence or reload failures explicitly.
- Preserve `rules_engine` in successful scenario replies so the gateway receives the engine readiness reported by the controller.
- Keep Information free of top banners and popups: freshness stays on its cards, hardware errors stay beside their controls, and successful commands update actual button states. Other tabs retain their notices; no polling or command behavior changes.
- Cover actual event registration and dispatch, plus isolated fleet HTTP-to-gateway-to-controller composition, including correlation, timeouts and persistence failures.

## 1.0.7.37 - Demand-driven dashboard, unified Home API and phase energy (November 2026)

### Delivery

- Use the full installer, including `--refresh`, for the matching dashboard collector, Home API, nginx route and optional phase-energy adapter. The web/offline update package intentionally excludes the collector and phase-energy bootstrap; copying only the panel is not a complete installation of this release. Existing disabled and persistent/runtime-masked application service choices are preserved. New Home API and phase-energy services start off; their first activation is explicit.
- Updates conditionally restart an already active Home API. The newly installed network-update runner governs subsequent network updates, not the transaction that delivered it. Full installation runs the new installer directly. The narrow cache pilot rejects panel changes outside its fixed eight-file runtime set.

### Dashboard and panel

- Warm a bounded RAM status snapshot once at startup. Thereafter, collect metrics only while an authenticated visible dashboard renews the shared activity lease. Closing or hiding all readers lets the collector sleep; reopening shows saved values immediately and refreshes them without fabricating their age. Ordinary read-only requests do not activate collection. Snapshot files are not periodically written to flash.
- Keep one completion-scheduled request per consumer, retire obsolete responses and preserve command/readback barriers. Canceled navigation no longer stops a still-visible dashboard. The heartbeat path avoids loading the full collector, and RS-485 telemetry batches process inspection instead of repeating it for each port; uncertain inspection retains the prior fallback.
- Show saved hardware readings and unknown age when automatic hardware polling is disabled. Missing fresh coordinator evidence is distinguished from a current unavailable response. Storage auto-format stays unavailable until its installed state and current setting are known.
- Keep the Smart Home modal as an explicit consumer of the shared Alice catalog. Hidden or closed consumers stop unnecessary reads without canceling sent commands or stopping another visible consumer. Short layouts no longer oscillate the header when its own resize clamps the scroll position.
- USB pending-state barriers use a monotonic clock with compatibility for previously cached consumers. Failed inventory ownership reads are retried even when file size and timestamps did not change.

### Unified Home API

- Add the versioned local Home API with the shared cloud wire contract, authenticated panel access and guarded root/Unix operations. Catalog, status, command receipts and scenario revisions share the existing device registry and ownership rules. The runtime keeps request identity and uncertainty explicit instead of reporting a transport acknowledgment as physical confirmation.
- Pin pending commands to their original capability binding. A replacement binding cannot confirm an earlier command; retries and conflicts preserve the command ledger. Snapshot availability uses one request-local producer index instead of rescanning every capability for each device. Existing receipts are retained across updates and must not be rolled back as configuration.

### Phase energy

- Add an optional software-only MQTT adapter for independent phase energy offsets, with exact Decimal arithmetic, durable atomic state and fresh source/error checks. It does not write Modbus energy, CT coefficients or calibration. The default device list is empty and the service is off.
- Preserve all three decimal places in absolute kWh commands, including large readings. Reject invalid precision, bounds, relative commands and stale/retained/DUP inputs. A successful setter acknowledgment follows durable state persistence; the existing MQTT publisher trust boundary and retry limitations remain explicit in the contract.

## 1.0.7.36 - Audit fixes: MQTT commands, Fast Modbus events, watchdog, time and privileges (November 2026)

### Delivery

- **Full installation only** (`install.sh`, including `--refresh`): automatic nginx restart (new drop-in `nginx.service.d/sa02m-restart.conf`) and the new restart limits of `fcgiwrap.service`; the `sa02m-bootscr-apply.sh` tool with its `boot.scr` source (see the last section).
- **Network update (OTA, offline package) and full installation**, not www-only: the Modbus-to-MQTT bridge and telemetry, the device archive, the scenario engine, Alice, the flasher, the cloud agent, the port coordinator, the helpers in `/usr/local/sbin` (service control, kernel switch, bridge configuration writer), the nginx site (checked with `nginx -t`) and `sa02m-rs485-roster.service`. Telemetry, the device logger, scenarios and a running bridge are restarted by the update; the cloud agent applies the new behaviour after its service or the board restarts.
- **The userspace watchdog** (`sa02m-userspace-watchdog`) is carried by the GitHub network update and by full installation, **not** by the offline package; a full installation or `--refresh` restarts it (and the failure monitor, `net-watchdog` and the eth0 LED poll) when it still runs an older script than the installed one, including a board whose disk already holds the new file (the rule and its limits: `docs/contracts/installer-refresh-policy.md` §2); the GitHub network update and the offline package restart the watchdog and the failure monitor when they are already running (every update, not only when they changed), but only from the update after the one that delivers this release's update runner (the running runner is the installed one).
- **Every path, www-only included**: CGI endpoints, panel pages and scripts, the login library, the clock helper `sa02m-clock-set.sh` with its new `sudoers` grant, and the network file writer.

### Modbus and MQTT

- **Retained `/on` commands replayed by the broker are no longer executed**: neither the board's `do`/`beeper`/`alarm_led` nor a scenario's `run/on`. Such a command used to fire again on every broker reconnect; the replay by the broker is dropped (a live publish is executed once, as before). The journal logs `retained /on is never replayed`.
- **A scenario's `run/on` accepts explicit values only**: `1`/`on`/`true` runs it, `0`/`off`/`false` switches it off (case and surrounding spaces ignored). An empty payload and any other value are ignored with a warning; previously anything other than "on" switched the scenario's outputs off. Alice (`1`/`0`) and HomeKit (`1`) are unaffected.
- The DTV buzzer and LEDs accept only `0`/`1`/`false`/`true`; `off`, an empty payload or other values no longer switch the output.
- DTV `temp_ext`: an open NTC sensor and the first 10 s after a DTV reboot or an HR6 change publish `…/temp_ext/meta/error = r` instead of −55.0 °C or 0.0 °C. Pt1000 is unchanged.
- With DTV firmware 1.0.2.17, Input 6 values −9999 and +9999 are published as a read error of `temp_ext`, not as a temperature; an open or shorted sensor is logged by the bridge.
- Fast Modbus events: an all-zero reply mask to a subscription is a final refusal by the device (one INFO line instead of `config failed` on every pass), and the MR insurance poll is armed when events cover the outputs. Subscriptions are set again after a line lease ends (`port-ownership.md` updated). A replayed DTV/CE batch no longer overwrites a newer reading. A reply arriving at the 0.25 s deadline is read to its end. DTV from 1.0.2.7 is subscribed with one INPUT 1..28 record (23/24 disabled) and read less often over FC04. The shared-core "no events" frame (MR ≥ 1.0.12.28, DTV 1.0.2.16, CE 1.0.7.22) ends the MR output and AI waits; the wait is capped at 10 s and the periodic `quarantine` warning is gone. Topics and formats are unchanged.
- **MQTT tab: the `mqtt_status.cgi` response no longer carries the external broker password** (the `mqtt_password` field is removed from the poll). The password is shown on click through a separate POST with session and CSRF checks, not cached. A tab opened before the update shows "—" until the page is reloaded.
- The bridge configuration `/etc/sa02m-modbus-mqtt.yaml` is written atomically; a power cut during a save no longer leaves an empty file.
- Alice: in a group command only the capability whose publish failed is marked as an error; relays that did switch are reported as done.

### Devices

- **The reading archive is written to disk in batches every 30 s**, in one transaction on one connection instead of opening and closing the database several times per tick, to reduce wear of the built-in eMMC. The interval is `STAND_DEVICES_FLUSH_EVERY_S`.
- The right edge of charts, exports and the event journal appears up to ~35 s late. Live card values are unaffected.
- A power cut loses up to 30 s of archive; a normal service stop writes what is buffered.
- The legacy Carel table `carel_samples_v1` is dropped on the first start of the new logger; rolling back to 1.0.6.40 with it is no longer possible.
- Measured on the bench board (192.168.1.135, bridge running, 20 minutes): the root partition's write rate fell from 366 MB/h to 80.4 MB/h (about -78 %), and journal commits from 1.06 to 0.05 per second. The remaining 35-45 MB/h is not attributed to a writer yet (backlog).
- `sa02m_devices` Python API: `insert_sample`, `insert_mr_sample`, `insert_carel_sample`, `insert_mtd_sample`, `purge_old`, `detect_ce_events`, `detect_carel_events` and `purge_events` take a new optional `conn` keyword; existing calls work as before.

### Flasher

- A module that answers on a line other than 115200 is now flashed on that line. The tab passes the line the scan found the device on (the bench's 14DI at 19200 was flashed at 115200, read register 270 into a timeout and nothing was written); the daemon tries the target's line, then the scan's, then 115200 N1, and sends no write before the serial number has been read. After reg 129 the bootloader is looked for on that same application line (baud, parity and stop bits) and then on 115200 8N1, with read-only probes and before any block is written, so a bootloader that keeps the line speed (a final MR-02m bootloader from 0.0.0.35) and one on the fixed 115200 are both found; the rule is homed in the MR-02m repo (`doc/05_BOOTLOADER.md` §5). A different module answering at 247 on the application line does not end the search (the target's serial number and signature are confirmed on the line itself, before any block). If the target's bootloader is confirmed on neither line, the job error says the module may have been left in its bootloader and returns to the application by itself after about 120 s without requests (nothing is written or retried). The first version of this fix entered the bootloader on the scan line but looked for it on 115200 only (bench 2026-11-12).
- A failed flash is no longer reported as success: the job ends `error` and the tab shows "Not flashed: addr N SN 0x...: <reason>" (the target's address and serial number, no internal error class) in Russian and in English, instead of the green «Flashing complete». This holds for a single target, for a batch started from the tab (it stops at the first failed target and does not flash the neighbours) and for an explicit continue-on-error batch (API option `skip_on_error`), which names every failed target. A reason without a translation stays Russian in the English interface.
- A read timeout is reported as «No answer from the device …» with the lines tried, not as a serial number mismatch; the job log's `sig=` is the firmware file's signature, never the target's.

### System and watchdog

- The userspace watchdog probes the panel on its actual port (`/etc/sa02m_web_port.conf`, installation with `--port N`) instead of 9999, so a board on another port is no longer treated as "web down". The failure monitor does the same on boards that do not already carry an `/etc/sa02m_failure_monitor.conf` (new installations and images): an existing conf keeps its pinned `:9999` probe URLs, which only affects the monitor's diagnostics, never a reboot.
- The watchdog also checks the CGI layer (`auth_check.cgi`). The four web-only checks (CGI layer, `nginx` process missing, panel port not listening, login page not served) only heal: after 6 failed passes the watchdog restarts `fcgiwrap` (CGI) or `nginx` (the others), again after 12, then every 60 passes (once per pass when several fail together), and a persistent web fault never reboots the board, so the PLC runtimes, the bridge, MQTT and SSH keep running without the panel. A probe that times out (a busy `fcgiwrap` pool) restarts nothing until 90 consecutive timeouts (about 21 minutes), so an upload or backup in progress is not cut. Faults of the whole board (a missing `sshd` or other required process, the SSH port, load, memory, the network interface) keep the unchanged 10-minute reboot threshold.
- The failure monitor writes its state snapshot only on a change or every 60 s instead of every 5 s.
- `interfaces.d` network files, the kernel configuration and `frpc.toml` are written atomically; a power cut no longer leaves an empty `eth0.conf`.
- Kernel switch: selecting the running kernel after a cancelled switch puts its image back on the boot partition (the board used to boot the cancelled kernel). The image is checked against the `manifest.json` checksum; a damaged one is refused with "Kernel image is damaged: checksum mismatch".
- The kernel card shows "The helper did not answer in time" when the helper does not answer, instead of a raw code.
- init.d calls for CODESYS, CodeMeter and MPLC4 are time-bounded; a hung vendor script yields a logged error instead of a permanent "busy".
- The `sa02m-rs485-roster` timer no longer fills the journal with informational lines (`LogLevelMax=notice`).

### Time and clock

- **The "Date and time" field is empty when the tab opens**: saving only the time zone no longer sets the clock back or turns NTP off. A typed time is read in the zone in force before the save; the same zone is not applied again. The RTC is written again after a manual time set (the write used to fail silently).
- The clock is changed through the pinned helper `sa02m-clock-set.sh`, which validates its arguments; the web server's root grants for `date`, `hwclock` and `timedatectl` are revoked. Boards imaged from the very first installer also carry a legacy `/etc/sudoers.d/time-sync` (`www-data … NOPASSWD: /bin/date, /sbin/hwclock`) that no committed file replaces, so the old grant survived 1.0.7.36 on them. A full installation, `--refresh` and `update-www-only.sh` now remove it, and so does the GitHub network update's runner (again only from the update after the one that delivers this runner); only when every line of the file is a `www-data` grant of `date`, `hwclock` or `timedatectl`, and only after the new helper and grant are in place. Any other content is left and named in a warning. A board updated only through the network update to this release keeps the file until that next update, a full installation or `update-www-only.sh`.

### Security and panel

- The password is no longer passed on the `openssl` command line (visible in `/proc`); passwords starting with `-` now verify.
- Console: after 10 wrong root passwords in 5 minutes, root mode refuses for 5 minutes (`root_locked`); panel login is not locked.
- A cloud profile with invalid characters in its tunnel fields is refused as a whole (a tunnel outside the allowed ports can no longer be set); `frpc` no longer exits on a failed login (new enrollments get the setting in `frpc.toml`; the cloud agent adds it to an existing `frpc.toml` on start and restarts `frpc` once; a `frpc.toml` that is not valid UTF-8 is left alone). The agent also deletes stale `.frpc.toml.tmp.*` files of its own writer on start, and the image clear scripts remove them, so a crash during a save cannot carry the tunnel token into a cloned image.
- Requests to `/cgi-bin/` are limited to 6 concurrent per session (answer 429); the MQTT monitor stream to one per session and 60 s.
- Polled CGI endpoints (status, services, gateway, cloud, kernel, CPU profile, MPLC project) are time-bounded: a hung systemd yields an error answer instead of a busy worker.
- Dashboard: "Services" and RS-485 answer from cache at once while the cache refreshes in the background (data may be one poll period older); the frame/parity/overrun error counters on the RS-485 card count real errors again; with the bridge stopped, the "MQTT bridge" row shows inactive instead of the telemetry uptime.
- Flasher: the port list runs one `fuser` per port; a port whose occupancy could not be checked is no longer reported free.

### Verification

- New registry checks: `mqtt-config-apply-atomic`, `mqtt-status-secret`, `userspace-watchdog-probe`, `kernel-select`, `initd-bounded`, `apply-time`, `js-unit-forms-time-prefill`, `no-timeout-on-shell-function`, `clock-set-helper`, `status-cache`, `json-escape-equiv`, `cgi-timeouts`, `daemon-restart-on-change`, `js-unit-flasher-flash-failure`; extended `iface-conf-write`, `sudoers-pin-contract` (now also a legacy `time-sync` drop-in left on a board), `rs485-roster-consumer`, `web-auth-behaviour` and the unit suites of the bridge, scenarios, Alice, the flasher, the cloud agent, the port coordinator and the device archive.

### Boot script: reboot watchdog parameter

The `boot.scr` source (`etc/boot.cmd.sa02m.min`) carries the kernel parameter `watchdog.stop_on_reboot=0`; without it the kernel disarms the hardware watchdog itself before a hanging reboot. **On an installed board the parameter takes effect only after the hand-run tool is applied**: `sa02m-bootscr-apply.sh check` → `apply` → reboot → `check`. Neither installation nor updates rewrite `boot.scr`; new images carry the parameter. The restorer `sa02m-restore-dtb.sh` replaces boot partition files atomically. `watchdog-cap` requires the parameter in the source; `bootscr-apply` checks the tool and the restorer.

## 1.0.7.35 - Select Fast Modbus channels for serial templates (November 2026)

### Modbus and MQTT

- Starting the devices API or history logger preserves the operator's disabled Modbus poller. If MQTT starts alongside the gateway, the gateway retries the affected port when the poller's pause interface is ready.
- A failed MQTT pause releases its ungranted UART reservation, allowing the gateway to recover while the original poller remains active. Existing client locks and service restoration obligations remain protected.
- MR-02m analog modules can confirm their Fast Modbus subscription with the exact bitmap of their six or twelve physical inputs. Missing channels and mixed bitmaps still trigger ordinary polling.
- Serial template devices can subscribe to individual channels. The bridge publishes accepted events on the same MQTT controls, in the same units as a register read. Existing configurations continue polling until channels are selected.
- A notification on a writable control schedules an addressed read so a queued event cannot undo a confirmed write on screen. Subscription attempts are spread across polling cycles and addresses so unsupported devices can continue answering ordinary reads.
- The web panel and MQTT monitor show accepted input events and read errors before the next scheduled register read. The panel also refreshes devices with numeric ID zero.
- The bridge validates MQTT device paths and template control names before polling or registering write commands. Nested device IDs such as `room/strip` retain their existing topics. Unsafe declarations cannot issue relay commands or overwrite another control's metadata.
- The MQTT panel lists channels supported by the template parser, including registers with hexadecimal addresses. The serial device configuration stores the operator's event selection. Modbus TCP templates continue using ordinary reads.
- The Fast Modbus receiver accepts an addressed reboot record with a zero unacknowledged-event count, acknowledges the device and reconfigures its subscriptions. The broadcast end-of-events frame keeps its existing handling.
- Event requests share the classic poller's serial settings and port handle on 8N1 and 8N2 lines. A port configured with conflicting stop bits reports the conflict and skips event polling.
- Full installs, web refreshes and signed offline updates include the template parser and web write-control list. The offline packer now includes tracked files under declared `opt/sa02m-*/` directories.
- The installer uses the GPIO library selected by the board distribution's `gpiod` package.

## 1.0.7.34 - Fast Modbus power events for CE-02m-3 (November 2026)

### Fast Modbus and MQTT

- With CE-02m-3 firmware 1.0.7.19, the bridge publishes active, reactive and apparent power from signed 32-bit events on even input registers 518 through 540. The published values use the same units and channels as ordinary Modbus polling. Earlier firmware continues to obtain power readings through FC04.
- A regression test for DTV firmware 1.0.2.11 checks delivery of a light reading from a partial event batch, its addressed acknowledgement and the canonical end-of-events reply.

### Web console tests

- The inherited-output test now uses the console's 18-second capture deadline. It checks the parent's output and exit code while a background process holds the pipe open.

## 1.0.7.33 - Restore active serial gateway lines after refresh (November 2026)

- Require positive device-family identification for firmware selection and flashing. A standalone meter-driver alias or inferred serial range cannot authorize an image. Bind bootloader recovery to the verified unit.
- Read explicit application version markers for MR, DTV, LED and CE images. Reject conflicting firmware identities and avoid displaying arbitrary binary words as release versions.
- Validate the target family and reset vector before starting a native firmware transfer. Keep a working local release available when a replacement upload fails validation.
- The service list uses fewer processes to format its response. On the ARM test controller the median helper time fell from 2.854 to 2.163 seconds across four alternating samples per version, with identical response bytes.
- Full installation refresh can pause a verified serial gateway and restores its previously open COM lines before reopening the panel. Other UART operations and pending service restoration still block installation.
- The serial gateway detects lost idle TCP peers. A healthy transparent client can stay idle, and a stalled reader no longer interrupts serial data delivery to other clients.
- Release the coordinator maintenance lock before restarting consumers on success, failure and explicit recovery. Preserve the recovery journals if a previously working gateway line fails to reopen.
- The on-board release verifier can confirm a deliberately stopped MQTT bridge from the matching successful offline installation. Use `--preserve-mqtt-state` to check its saved state.
- Read MR analog channels, I/O counters, relay schedules and configuration banks in FIFO-sized groups on fast built-in serial lines. Bound long reads at low baud rates and reserve each import verification exchange before writing.
- Request smaller Fast Modbus event batches on fast built-in serial lines, leaving room for arbitration and the response header.
- Acknowledge Wiren Board event batches when only part of the queue fits, including count-only replies and flag zero. Keep wide register values out of single-register controls while delivering supported records in the same packet.
- Subscribe identified RGBW modules to digital inputs, overcurrent flags and board temperature. The web panel now reports channel protection status. Firmware 1.0.3.1 and later identifies the temperature source and distinguishes a missing sensor from a measurement of zero degrees. Alice, HomeKit and Rules keep LED diagnostics read-only when loading saved bindings or reloading the bridge configuration.
- Publish DTV environmental events on their sensor topics, decode ZMOD readings by firmware version and verify ambiguous zero measurements during classic polling.
- Alternate full-line Fast Modbus polls with rotating address thresholds so sustained traffic from one module also gives equal-priority peers a turn.
- Correct the 4TO6DI dimmer labels. Both register values delay triac turn-on after the zero crossing.

## 1.0.7.32 - Verify MR controls and bound device operations (November 2026)

### MR modules and configuration

- Support the 6AI2AO channel layout and firmware-qualified filters. Display 4TO6DI dimmer levels as percentages while retaining raw MQTT command values.
- Keep failed live reads distinct from OFF or zero, retain drafts during poll failures, and mark unavailable diagnostics and settings explicitly.
- Export and preview typed configuration files before applying them under one bounded port lease. Validate the complete file and fresh module capabilities before writes; report partial or unverified outcomes without replaying live outputs, resets or network identity.
- Verify completion of AI type changes before restoring filters and limits on modules that expose the completion registers. Older firmware reports type commands as accepted but unconfirmed and blocks automatic restoration of dependent settings.
- Validate shared RTD limits across both channels and order limit writes so the module can reach the requested range.
- Receive both holding-register and coil events for MR digital outputs. Respect disabled channels and let each output module confirm an empty queue after a write on a shared bus.
- Retry unconfirmed event ranges after backoff and retain full-rate polling until all requested ranges have been confirmed.
- After an AI sensor type change, publish values from a fresh read while draining events encoded with the previous scale. Paired sensors share the primary channel reading for both enabled controls.
- Cancel the first pending configuration poll when the module dialog stops polling, preserving write errors and dependent-field locks.
- Let configuration reads and scans reserve the selected UART for the operation. A factory process on another UART can continue using its port.
- Expose relay, drive, fan and dimmer controls according to the identified module and observed mode. Verify legacy manual-mode transitions, preserve explicit drive/fan modes, and qualify advanced settings by observed firmware support.
- Remove the obsolete DI frequency-mode editor, preserve frequency telemetry, and document uptime-based schedules and settings without a persistence guarantee.

### MQTT output state

- Correlate standard Modbus responses with their requests across UART, RTU-over-TCP and Modbus TCP; validate Fast Modbus configuration acknowledgements.
- Write each MR output command once, read back its actual coil state or AO setpoint, and preserve forced same-value confirmations without inventing target state from an acknowledgement.
- Prevent older queued Fast Modbus output events from replacing a newer command readback. Preserve ordinary polling while waiting for a validated per-device empty-queue boundary.
- Keep MR controls visibly pending until actual observations resolve them and report an unobserved target without automatically repeating the command.
- Select WB event subscriptions for DTV firmware from 1.0.1.49, verify the returned mask, and keep reading the input registers that drive event generation. Read LED and buzzer state through their coils.

### Firmware transport and catalog

- Match complete firmware acknowledgements to the requested device, function and write range. Handle fragmented request echoes consistently over UART and TCP, bound receive buffers, and preserve cancellation after blocking reads.
- Recognise complete FastModbus exceptions immediately instead of waiting for the full response timeout. Preserve existing retries, UART timing and port ownership.
- Classify known local MR, RTU-Sensor and CE firmware filenames consistently, including versioned bootloader images. Preserve explicit manifest metadata, recognised header families and legacy filename compatibility.

### Service control and status

- Bound service requests through complete JSON-body reading and share one deadline across admission, result and independent state verification. Remove the extra initial wait before the final state check, without automatically repeating actions.
- Batch read-only systemd unit resolution while preserving alias selection and incomplete-output fallbacks.
- Return an explicit error when status cache construction fails without usable cached data, preserve original fallback freshness, and keep later CGI diagnostics visible after opening the cache lock.

### Verification

- Add protocol, real PTY/TCP, firmware catalog, service-list differential and streamed-response browser regressions. Document the factory-reset fixture's forwarded child exit status without changing its execution or assertions.
- Keep measured performance, target acceptance and unverified physical scenarios in the dated audit; separately packaged vPLC changes are not part of the web overlay.

## 1.0.7.31 - Repair port recovery, service control and hardware state (November 2026)

### Ports and services

- Preserve partial manual COM reservations and pending poll restoration across refreshes. Identify gateway/vPLC owners and report restoration failures until the coordinator confirms recovery.
- Correlate service commands with their own atomic results and keep action buttons disabled while the current operation is pending. Remove the arrow beside the vPLC navigation link.
- Treat intentional scan holds as polling pauses, preserving device availability and already acknowledged configuration ranges.

### Hardware and data

- Make hardware status reads passive. Verify output direction after explicit commands, reject unavailable DO channels using the current board variant, and invalidate incompatible cached/retained state.
- Accept only valid binary MQTT output commands, including strict UTF-8 handling.
- Isolate Agent API job events by owner and job, with an atomic initial snapshot/subscription. Add the MR history window index and classify immediate TCP resets consistently.

### Reliability

- Reject trailing newlines in audio identifiers and credentials. Give recordings of at least 20 seconds a 15-second upload socket timeout and schedule sequential retries from monotonic queue-admission deadlines.
- Bound factory-reset service/watchdog operations. Bound console capture memory, temporary output and pipe waits; apply command kill grace and show incomplete capture separately from the command exit status.
- Add behavioral regressions and browser state matrices. The dated audit records verification evidence and hardware acceptance limits; the separately packaged vPLC runtime fix is not included in the web overlay.

## 1.0.7.30 - Сброс настроек стирает историю сценариев и токен отправки записей (ноябрь 2026)

### Сброс настроек

- **История сценариев прежнего владельца стирается.** Журнал запусков `/etc/sa02m-rules/runs.json` (запуски, очередь уведомлений, последний запуск и ошибка каждого сценария) становится пустым, состояние шаблонов `logic_state.json` удаляется. **Сами сценарии сохраняются** (`scenarios.json`: сценарии, библиотека, переменные) — это настройка, как список устройств MQTT. Список хостов HTTP, которым прежний владелец разрешил обход политики (`http-allow.json`), тоже удаляется: сценарий, обращающийся к такому хосту, получит отказ, пока новый владелец не разрешит хост снова; адреса LAN работают и без списка. Движок сценариев на время очистки останавливается и запускается снова, если работал; не остановился — сброс отказывает и ничего не стирает. **Последствие:** шаблоны начинают с чистого состояния — актор, включённый правилом до сброса, правило больше не считает своим (как после обновления на 1.0.7.29). Сохранённые сценарии несут HTTP-адреса и тела запросов прежнего владельца — их правит или удаляет новый владелец.
- **Запись звука: токен и адрес отправки стираются.** Без адреса записи никуда не отправляются; остальные настройки рекордера сохраняются, записи на плате остаются. Сначала стирается адрес, потом токен: если удалить только токен, записи нового владельца уходили бы на адрес прежнего без авторизации. Адрес очищается во всех написаниях, которые читает рекордер, вместе с подложенными строками продолжения под ключом (отступ строки ключа сохраняется), и после этого раннер перечитывает конфиг так же, как рекордер: если адрес всё ещё читается (например, карточку сохранили с панели между перезаписью и этим чтением) или конфиг не читается, сброс отказывает с причиной в журнале, токен остаётся; сохранение после этого чтения — уже новая настройка, вне окна сброса.
- **Сброс снова работает на плате после полной установки.** Установщик кладёт комплект заводских настроек и в `current/`, и на верхний уровень `/usr/share/sa02m-factory-defaults` рядом с `1.0.5.66/`; раннер брал каталог `templates` вместо комплекта и останавливался с ошибкой (`E_INTERNAL`) — подтверждено на стенде 1.135. Теперь берётся первый из каталогов, в котором есть шаблоны: каталог текущей версии, старший каталог с номером версии (имя вроде `templates` старшим больше не считается), `current`, сам `/usr/share/sa02m-factory-defaults`, затем `/etc/sa02m-factory-defaults`; если шаблонов нет ни в одном — сброс отказывает с ошибкой «factory defaults not installed» и записывает её в журнал операции.
- Без доверенного шаблона конфига HomeKit или Home Connect принудительное `enabled = false` теперь срабатывает и при пробеле Unicode перед `=` (раньше такой ключ оставался «включён»), а строки продолжения под ключом удаляются.
- В окне сброса — строка о том, что удаляется (сопряжения HomeKit, вход Home Connect, журнал запусков сценариев, адрес отправки записей звука) и что сценарии сохраняются.
- Контракты: `docs/contracts/cloud-scenarios.md` («Сброс к заводским настройкам»), `docs/contracts/audio-recorder.md` §19, `docs/contracts/homekit-bridge.md` §14 («Статус исполнения»); модель угроз, строка о краже токена отправки.

### Качество (для разработчиков)

- Гейт `factory-reset-runner`: случаи D0/D1 (раскладка комплекта после полной установки; ни одного каталога с шаблонами), R1–R9 (сценарии), M1–M11 (запись звука, в том числе строки продолжения, отступы, пробел Unicode у ключа и адрес, сохранённый между перезаписью и повторным чтением) и H7c/H7d, C7c/C7d (то же для `enabled`); пути и пустой журнал раннера сверяются с кодом `sa02m_rules` и `sa02m_audio` (R6).
- `opt/sa02m-rules/tests/test_factory_reset_state.py`: движок стартует на хранилище после сброса со всеми сценариями и чистыми шаблонами; пустой журнал не даёт старому документу вернуть запуски.
- `comment-mutation-proof`: новые случаи для раннера сброса; вызовы стирания HomeKit и Home Connect записаны одной строкой — закомментированная многострочная форма давала синтаксическую ошибку, и эти два случая краснели не по той причине.
- «Обновление веб»: версия 1.0.7.30.

---

## 1.0.7.29 - Сценарии: состояние шаблонов привязано к плате; золотой образ очищает сценарии (ноябрь 2026)

### Сценарии (`sa02m-rules`)

- **Состояние шаблонов привязано к плате.** `/etc/sa02m-rules/logic_state.json` теперь несёт отметку платы, которая его записала (sha256 от `/etc/machine-id`, сам идентификатор в файл не копируется). Файл с отметкой другой платы или без неё игнорируется с записью в журнал службы, файл с пустой отметкой — тоже, на любой плате, у которой есть machine-id. Клон, при съёмке которого machine-id сброшен (обычный путь золотого образа), снимок донора («свет включён», «нагреватель включён этим правилом») не подхватит. Снимок, снятый с `--no-id-reset` (`tools/imaging/make-image.sh`, только для тестовых снимков), сохраняет machine-id донора — такой клон снимок подхватит; этот путь закрывает только ручной шаг 2d золотого образа. **Последствие обновления:** файл 1.0.7.28 отметки не имеет, поэтому после обновления с 1.0.7.28 шаблоны один раз начинают с чистого состояния (то же, что при перезапуске службы в версиях до 1.0.7.28).
- **Ручная блокировка «Света по движению» переживает правку и перезапуск.** Если свет взяли под ручное управление (настенный выключатель или изменение света вручную), правка параметров правила или перезапуск службы во время блокировки больше не выключают этот свет по таймеру; блокировка заканчивается в свой срок.
- **Немедленная запись включения — не чаще раза в 5 с.** Включение актора пороговым правилом по-прежнему пишется на диск сразу, но следующее включение в течение 5 с ждёт обычной каденции — правило, которое быстро включает и выключает, не пишет на eMMC при каждом включении. Выключение, как и раньше, пишется с обычной каденцией.
- Контракт: `docs/contracts/cloud-scenarios.md` («Состояние шаблонов между перезапусками»).

### Золотой образ

- В процедуру «Подготовка золотого образа» (`docs/deployment.md`) добавлен шаг **2d «Сценарии»**: документ сценариев опустошается, журнал запусков `runs.json`, состояние шаблонов `logic_state.json` и список разрешённых хостов HTTP `http-allow.json` удаляются, служба `sa02m-rules` остаётся включённой; строка в проверочном чек-листе.

### Документация

- Модель угроз: строка о записи сетевого конфига описывает настоящий путь записи (закреплённый помощник `sa02m-iface-conf-write.sh` вместо давно убранного `sudo tee`, перенос уже существующих строк маршрутов); добавлены строки о root-помощниках `sa02m-routes-ensure.sh`, `sa02m-link-monitor.sh` и `sa02m-dtb-patch.sh`.
- `docs/vendor-integrations.md`: отпечаток host-ключа стендовой платы больше не закреплён в документе — ключ создаётся заново при каждом переливе образа и подтверждается при первом подключении.
- «Обновление веб»: версия 1.0.7.29.

### Качество (для разработчиков)

- `test_logic_persistence.py`: новые тесты привязки к плате, ручной блокировки и ограничения немедленной записи; классы и описания тестов названы по тому, что они проверяют.
- Реестр гейтов: 16 строк, которые ссылаются в описании на контракт (19 пар «строка — контракт»), теперь перезапускаются и при правке этого контракта (`covers`); гейт `status-reliability` — и при правке `status.cgi`, чьи сроки кэша он копирует.

---

## 1.0.7.28 - Сценарии: типизированные команды и качество воздуха (движок 4) (ноябрь 2026)

### Сценарии (`sa02m-rules`) и Алиса

- **Сценарии пишут в оборудование теми же преобразователями, что и прямое управление Алисы.** Числовые диапазоны, режимы HVAC, RGB/HSV/Kelvin, `toggle`, инверсия и выбор capability по `type + instance`; некорректная или недоступная команда отклоняется до публикации в MQTT. Контракты: `docs/contracts/alice-mqtt-mapping.md` («Типизированные команды оборудования»), `docs/contracts/cloud-scenarios.md`.
- **Движок 4: управление качеством воздуха.** Шаблон `air_quality_ventilation` — с гистерезисом, задержкой, проверкой свежести показаний, ручным приоритетом, блокировками и возвратом прежнего режима. Вентилятор только с реле (без скорости) форсируется включением; статус `boost` показывает 1, только когда вентилятор действительно включён правилом. Неизменившиеся показания обновляют свежесть, но не повторяют срабатывание по фронту. Исправлена обработка событий движения и открытия окна. Контракт: `docs/contracts/cloud-scenarios.md` («Room-air logic (engine 4)»).
- **Состояние шаблонов переживает перезапуск службы.** Снимок вентиляторов для возврата прежнего режима, «свет включён по движению», список выключенного режимом «не дома» и флаг «включено этим правилом» у термостата, вентиляции по влажности и по CO₂ и увлажнителя хранятся в `/etc/sa02m-rules/logic_state.json` (атомарная запись раз в несколько секунд и при остановке службы, включение актора пороговым правилом — сразу) и читаются при старте и при правке параметров того же шаблона. Без этого после перезапуска — а «Обновление веб» перезапускает `sa02m-rules` — форсированный вентилятор не возвращался к прежнему режиму, свет по движению не выключался, «Я дома» ничего не включал обратно, а нагреватель или вентилятор, включённые термостатом или пороговым правилом, этим правилом больше не выключались, и у термостата не работали блокировки по окну и по устаревшему датчику (так было и в прежних версиях). Флаг сверяется с первым отчётом актора после старта: «выключено» от всех акторов — флаг снимается. Актор без отчёта о состоянии держит флаг «включено» до решения правила. Свет, включённый по движению, выключается через `off_s` после старта и без повторного отчёта датчика, если датчик не показывает движение; правка параметров при движении в комнате свет не гасит. Выключение или удаление правила акторы не возвращает. Повреждённый файл игнорируется с записью в журнал службы. Контракт: `docs/contracts/cloud-scenarios.md` («Состояние шаблонов между перезапусками»).
- **Группы: облако может задавать группе одну из семи иконок** (`light`, `ahu`, `master`, `floor`, `climate`, `cover`, `socket`; раньше — две). Остальное о группах оборудования дома — в облаке (`CYNTRON-git/cloud#172`).
- **Плавный переход цветовой температуры** больше не отклоняется на дробных шагах (шаги округляются до целого Kelvin); отклонённый шаг перехода пишется в журнал запуска. Действие «переключить» работает на умениях `toggle`. Без установленного пакета Алисы запись называет причину (`converter unavailable`).
- **Каналы 4TO6DI в логических единицах.** Новый необязательный `range_scale` у привязки: вытяжка — скорость 40–100 % с отдельным питанием по DO, лампа накаливания — яркость 0–100 %. Выключение пишет только DO=0 и сохраняет уставку AO; существующие «сырые» привязки AO и LED не меняются.
- **Облачная часть** — отдельный PR `CYNTRON-git/cloud#172`.
- **На физических платах не проверено:** команды на реальные модули не отправлялись; проверка — тесты и CI.

### Что проверить в сохранённых сценариях перед обновлением

Новая запись действует для **всех** сценариев, в том числе сохранённых раньше; режима совместимости нет. Касается целей, объявленных в документе устройств Алисы (сырые неописанные цели не меняются):

- **Реле с `inverted: true` теперь переключаются физически наоборот** для записей и состояния сценариев — так же, как прямое управление Алисы. Сцена, которая писала `1` в реле с активным низким уровнем, теперь его включает. Проверить: значения действий на такие реле.
- **Пороги по объявленным датчикам сравниваются в преобразованных единицах:** давление ×7,5 (гПа → мм рт. ст.), TVOC ×1000 (мг/м³ → мкг/м³). Порог, записанный в «сырых» единицах шины, меняет смысл. Проверить: условия и триггеры по давлению и TVOC.
- **Запись вне объявленных границ не отправляется** (диапазон, окно Kelvin, список режимов) — раньше публиковалась. Проверить: значения действий у границ привязки.

Подробно — `docs/contracts/cloud-scenarios.md` («Совместимость сохранённых сценариев»).

### Веб-интерфейс

- Форма привязок «Умного дома»: пресеты «Вытяжка 4TO6DI» и «Свет 4TO6DI» (переводы в `i18n.js`). `&r=typed4to2` у `i18n.js` и `smarthome.js`.
- «Обновление веб»: версия 1.0.7.28.

### Качество (для разработчиков)

- Новые тесты: `test_typed_equipment.py`, `test_air_quality.py`, `test_logic_event_integration.py`, `test_logic_persistence.py` (`sa02m-rules`), `test_typed_capabilities.py`, `test_range_scale.py`, `test_group_profiles.py` (`sa02m-alice`); смоук формы привязок `scripts/dev/sh-modal-layout-smoke.mjs` знает новые пресеты.
- Гейт `py-unit-rules` запускается и при изменении файлов Алисы, которые импортирует движок сценариев (`converters.py`, `capability_values.py`, `common/constants.py`, `common/carel_import.py`, весь пакет `opt/sa02m-carel/sa02m_carel/`).

---

## 1.0.7.27 - Подъём линка Ethernet запускает восстановление за секунды, по netlink (ноябрь 2026)

### Сеть / системные скрипты

- **Новая служба `sa02m-link-monitor` реагирует на подъём линка сразу, а не через 30 с.** На смену линка eth0 ядро не шлёт событий udev (1.0.7.25), поэтому после подключения кабеля или после цикла линка вне собственной перепроверки `fix-eth` маршруты, DNS и маршрут по умолчанию ждали следующего прохода сторожа: до 30 с, на загрузке — до 60 + 30 с. Netlink же подъём линка сообщает: на стенде 1.135 (02.11.2026) `ip monitor link` показал `LOWER_UP` через 2,2 с после `ip link set eth0 up`. Служба слушает `ip -o monitor link` и на подъёме линка (появился `LOWER_UP`, прежде его не было) запускает `fix-eth@<интерфейс>` — для eth0/eth1, у которых есть `/etc/network/interfaces.d/<if>.conf`. Повторные строки «линк есть», пропажа линка (только запись в журнал) и чужие интерфейсы (`docker0`, `lo`, `veth…`) ничего не запускают. Если линк поднялся, пока проход `fix-eth@` ещё идёт, служба ждёт его конца (до 60 с) и запускает новый проход — событие не теряется (закрывает остаточное окно 1.0.7.22); сколько бы раз линк ни мигнул за это время, ждёт один запуск, а не очередь. Рекомендация 5 из `docs/decisions/network-recovery-standard-linux.md`; контракт — `docs/contracts/boot-network-routes.md` §1.
- **`net-watchdog` не изменён и остаётся страховкой** (проход раз в 30 с, переключение маршрута на модем, индикатор eth0). Если монитор не работает или пропустил событие (перезапуск службы, дребезг линка сверх лимита запусков `fix-eth@`), всё как раньше: до 30 с. Журнал: `journalctl -t sa02m-link-monitor`. Новых пакетов не нужно — `ip` из iproute2 есть на каждой плате, в том числе офлайн.
- **Монитор запускает `fix-eth@` для интерфейса не чаще раза в 60 с.** Неудачное восстановление в `fix-eth` (`ifdown`/`ifup`, например при неверном статическом адресе) само опускает и поднимает линк, и монитор увидел бы это как новый подъём. Пауза между восстановлениями в `fix-eth.sh` такую петлю не останавливает — она снимается после каждого завершённого прохода. Поэтому подъём линка в течение 60 с после прошлого запуска монитор только записывает в журнал («пропуск (интервал 60с)»), а подхватывает его сторож — не позже чем через 30 с. Интервал считается по времени с загрузки (`/proc/uptime`), так что перевод часов (форма «Время», NTP) его не сдвигает.
- **Лимит запусков `fix-eth@` поднят с 3 до 10 за минуту — как последний рубеж.** Монитор добавляет запуски: собственный цикл линка `fix-eth` сам поднимает линк посреди прохода, и монитор ставит ещё один проход — если идущий проход не был запущен самим монитором в последние 60 с. На холодной загрузке с медленным PHY прежний лимит мог оставить `fix-eth@eth0` в списке упавших юнитов. Частоту ограничивают сам `fix-eth.sh` (не больше пяти циклов линка без кабеля; при найденном адресе линк не трогается) и 60-секундный интервал монитора. Юнит `fix-eth@` ставят установщик и образ, «Обновление веб» его не доставляет (там и монитор выключен).
- **Повторный `--refresh` перезапускает работающий монитор**, чтобы новая версия скрипта вступила в силу сразу.
- **Во время обновления и сброса к заводским настройкам монитор остановлен** — вместе с `net-watchdog`, на время блокировки образа: запуск `fix-eth@` посреди обновления не нужен. После обновления (и в `sa02m-update-remedy.sh`) монитор запускается снова, **только если служба включена** — на плате, обновлённой только «Обновлением веб», он так и остаётся выключенным.
- **Как попадает на платы.** `install.sh` / `--refresh` (без `--ip`) ставят скрипт и юнит и включают службу; новый образ — тоже (оверлей первой загрузки и `patch-firstboot-image.sh` несут обе копии и включают службу). «Обновление веб» и офлайн-пакет `.sa02m` **доставляют оба файла, но службу не включают и не запускают** — её нет в списке включаемых юнитов обновления, этот список здесь не расширялся. На плате, обновлённой только «Обновлением веб», монитор выключен до `--refresh`, поведение — как в 1.0.7.26.
- **Проверено на стендах.** 1.135 (02.11.2026): после `ip link set eth0 down; up` маршруты вернулись через секунды после линка, а не через 30 с; перезагрузка без упавших юнитов. 1.136 (03.11.2026, FR-CABLE ×3): на загрузке упавших юнитов нет, DNS работает. Цифры и источники — `docs/contracts/boot-network-routes.md` §8 (строка «монитор линка на реальном железе»). Не измерены число запусков `fix-eth@eth0` на холодной загрузке и петля с неверным статическим конфигом.
- «Обновление веб»: версия 1.0.7.27 (`?v=1.0.7.27` на всех статических ресурсах, `&r=` без изменений — служебные файлы панели не менялись).

### Качество (для разработчиков)

- Новый гейт `link-monitor` (`scripts/dev/test-link-monitor.sh`): настоящий скрипт в песочнице с подставными `ip`/`systemctl`/`sleep` — подъём линка запускает `fix-eth@eth0` один раз; повторные строки — не запускают; вверх-вниз-вверх — два запуска; интерфейс без конфига, `docker0`, `lo`, `veth@`, мусорная строка — ничего; eth1 с конфигом — `fix-eth@eth1`; занятый экземпляр — запуск только после того, как он закончился; линк уже был при старте — не запускает; экземпляр занят дольше 60 с — отказ без запуска; пять подъёмов линка за один проход — один ожидающий запуск и один старт; второй подъём через 10 с — пропуск, через 61 с — второй запуск; перевод часов на час назад между подъёмами интервал не продлевает; конец `ip monitor` — выход с ненулевым кодом. Плюс статическая проверка установщика и юнита. На дереве 1.0.7.26 (скрипта нет) — RED. Закомментированные строки (запуск `fix-eth@`, защита «один ожидающий запуск», предел ожидания, интервал запусков, включение службы в `02-network.sh`, `TimeoutStopSec`, `StartLimitBurst`) дают RED — девять случаев в `comment-mutation-proof`.
- Гейт `update-recover-boot`: новые случаи N1–N3 (блокировка образа останавливает монитор; снятие возвращает его, только если служба включена), R6, Mb, Mf (загрузочный recover и `sa02m-update-remedy.sh` возвращают монитор только включённым). На раннере 1.0.7.26 — 5 FAIL. Остановка и возврат в раннере сброса закреплены статически в `link-monitor` (L8): собственный гейт раннера сброса на Windows пропускается. Три случая в `comment-mutation-proof` (две строки раннера сброса входят в девять выше).
- Гейт `firstboot-overlay-parity`: 17 пар (было 15) — скрипт и юнит монитора в оверлее первой загрузки побайтно совпадают с домашними копиями.

---

## 1.0.7.26 - Инструмент DTB правит blob через fdtput, без разбора текста (октябрь 2026)

### Сеть / системные скрипты

- **`sa02m-dtb-patch.sh apply` правит загрузочный DTB штатными `fdtget`/`fdtput`, а не через текст.** Раньше инструмент разбирал blob в текст (`dtc`), правил текст отдельным патчером `sa02m-dtb-patch.py` и собирал обратно. Дефект 1.0.7.21 (дубли `icplus,ip101a` у eth1, потерянный `ethernet-phy-ieee802.3-c22` у eth0) появился именно при разборе текста. Теперь те же восемь свойств ставятся прямо в копию blob, каждое целиком, с теми же условиями, что у прежнего патчера (рекомендация 4 из `docs/decisions/network-recovery-standard-linux.md`). Дубли и потеря строки так возникнуть не могут.
- **Для оператора команды те же:** `sa02m-dtb-patch.sh check`, `apply`, `apply --dry-run`, те же коды выхода (0 / 3 / 4 / 5), те же строки о правках, резервная копия в `/root/dtb-backup-<имя>-<дата>`, проверка через `fdtget` до записи, атомарная замена на FAT, канонические копии. `apply` нужны только `fdtget` и `fdtput` — они в том же пакете `device-tree-compiler` (`apt install device-tree-compiler`, как и раньше); `python3` и `dtc` для `apply` больше не нужны. Текстового патчера на плате нет: `install.sh` / `--refresh` больше его не ставит и удаляет `/usr/local/sbin/sa02m-dtb-patch.py`, если он остался от прежней версии.
- **Результат тот же.** Дерево DTB после `apply` совпадает с тем, что давал прежний патчер. Это сверено на стенде 1.135 (31.10, на копиях, FAT не трогали) на трёх входах: исходный blob, испорченные списки PHY, все восемь правок отменены. Повторный `apply` ничего не пишет («уже исправлен»). Расположение байтов в файле может отличаться: `fdtput` дописывает новое свойство в конец узла. Поэтому md5 нового файла может не совпасть с файлом, который дал 1.0.7.23, хотя содержимое то же.
- Как попадает на платы, не изменилось: инструмент ставят `install.sh` / `--refresh` или образ, запускают его только руками (`docs/deployment.md`, строка «boot DTB»).
- «Обновление веб»: версия 1.0.7.26 (`?v=1.0.7.26` на всех статических ресурсах, `&r=` без изменений — служебные файлы панели не менялись).

### Качество (для разработчиков)

- Новый гейт `dtb-fdtput-real` (вместо `dtb-patch-unit`, который проверял удалённый текстовый патчер): правку прогоняют настоящие `fdtget`/`fdtput`/`dtc` на blob `tools/imaging/boot/sun8i-a40i-sk.dtb` (тот же, что исходный blob стенда). Три входа собираются теми же командами `fdtput`, что на стенде. Результат, расшифрованный с сортировкой, сравнивается с эталонами `scripts/dev/fixtures/dtb-patch/golden-*.sorted.dts`: это вывод прежнего патчера на стенде на тех же входах. Ещё проверяются строки о правках, побайтовая неизменность при втором проходе и пустое свойство `regulator-always-on`. Гейт работает только там, где установлен `device-tree-compiler`: в CI (там пропуск — ошибка) и на стенде. На Windows вся строка пропускается (SKIP), это не PASS.
- Гейт `dtb-patch-tool` (песочница) переведён на подставные `fdtget`/`fdtput` поверх простого файла состояния. Python ему больше не нужен, работает везде. Добавлены случаи: все восемь правок со строками прежнего патчера, испорченные списки, отказ `fdtput`, нет узла GMAC / PHY eth0, строка с обратной косой чертой и `0`. Удалены вместе с текстовым путём: подставные `dtc`/`python3`, случаи отказа `dtc` и проверка формы `\0`.
- Строка с обратной косой чертой и `0` внутри (`acme,phy\0x`): прежний патчер делил её надвое и выдавал неверный текст dts — это наблюдалось на копии патчера 1.0.7.23; что `dtc` такой текст не собрал бы (выход 5, FAT не тронут) — вывод, а не наблюдение: `dtc` на машине сборки нет. Новый путь сохраняет её одной строкой (T17 в песочнице, F2 на настоящих инструментах в CI).

---

## 1.0.7.25 - Из правил udev убраны мёртвые правила на линк eth0 (октябрь 2026)

### Сеть / системные скрипты

- **Убраны два правила udev для eth0, которые никогда не срабатывали.** В `99-lan-recovery.rules` были правила «линк появился → запустить `fix-eth@eth0`» и «любое изменение → обновить светодиод». На стенде 1.135 (текущий образ с ядром 6.1, 30.10.2026) `udevadm monitor` показал: при смене линка eth0 ядро не шлёт ни одного события udev. Правила не работали, но создавали впечатление, что на подключение кабеля плата реагирует мгновенно.
- **Как на самом деле.** На смену линка eth0 ядро не шлёт событий udev, поэтому для eth0 правила udev запускают `fix-eth@` только при появлении интерфейса (add/bind) — эти правила остались. Линк eth0, поднявшийся позже, подхватывает сторож сети (`net-watchdog`, раз в 30 с), а на загрузке — перепроверка после link cycle из 1.0.7.22. Светодиоды линка синхронизирует опрос `sa02m-eth0-led-poll` (за 1–2 с), а также сторож на каждом проходе.
- **Поведение плат не меняется**: удалённые строки на eth0 не выполнялись. Строки для eth1 (только SA-02m-2) оставлены с пометкой «не проверено»: второго Ethernet на стенде нет. Остаточный риск: измерена одна плата; если на какой-то плате eth0 всё же шлёт такие события, она потеряет мгновенный запуск и будет ждать сторожа (до 30 с).
- **Как попадает на платы.** Файл правил ставит установщик: `install.sh` / `--refresh` (без `--ip`) и образ — только снятый с платы-донора, установленной этой версией (в оверлее первой загрузки файла нет). «Обновление веб» и офлайн-пакет его не привозят — на таких платах остаются старые, по-прежнему не срабатывающие строки.

### Качество (для разработчиков)

- Гейт `iface-naming-contract`: в `99-lan-recovery.rules` не должно быть живого правила, у которого `ACTION` содержит `change` (в том числе `change|add`), а `KERNEL` может совпасть с eth0 (`eth0`, `eth*`, `eth?`, `eth[01]`) — на файле до удаления RED, а правила add/bind для eth0 должны остаться (без них проверка отсутствия пуста). Два случая в `comment-mutation-proof`: закомментированное правило add или bind для eth0 делает гейт красным.

---

## 1.0.7.24 - Пароль панели больше не проходит через общий /tmp; сохранение сети не ломается из-за добавленного вручную маршрута (октябрь 2026)

### Безопасность

- **Смена пароля панели закрыта от подмены через `/tmp` (аудит 2026-10-30 F1).** Раньше `web_creds.cgi` писал новый файл учётных данных в постоянный путь `/tmp/sa02m_web.env.new`, а root-помощник `sa02m-commit-web-env` ставил всё, что лежало по этому пути. Любая служебная учётная запись платы могла заранее создать этот файл, и при следующей смене пароля root ставил её учётные данные. Теперь CGI передаёт файл помощнику только через stdin (`timeout 10 sudo -n …`), помощник работает в своём закрытом каталоге, ограничивает размер и на `/tmp/sa02m_web.env.new` не смотрит вовсе. Сохранение считается успешным, только если обе половины конвейера завершились без ошибки.
- **Помощник доставляют все пути обновления панели**, включая `scripts/update-www-only.sh`: раньше он ставил новый CGI без помощника. Плата, на которой остался старый помощник, остаётся уязвимой, пока не получит новый (`docs/threat-model.md`).

### Сеть

- **Сохранение сети из панели работает на плате с добавленным вручную маршрутом** (стенд 1.135: `post-up ip route add 192.168.10.0/24 via 192.168.1.100 dev eth0 || true`). Root-помощник записи конфига переносит такую строку, только если она уже есть в файле дословно и записана в строгой форме (`docs/contracts/ethernet-iface-naming.md` §5.4). Добавить новый маршрут через панель нельзя.
- **Отказ записи конфига больше не выдаётся за успех.** Если основной конфиг интерфейса не записан, ничего не применяется и панель показывает ошибку «Сетевые настройки не сохранены…». Если в окне миграции end0 → eth0 (до перезагрузки с переименованием) не записалась старая копия конфига, интерфейс не перезапускается и панель предупреждает, что настройки применятся после перезагрузки. Агент API получает те же ответы в JSON (`ok:false` / `applied:false`).
- Ответ сервера «неверный ввод» панель теперь тоже показывает как отказ, а не как «сохранено».

### Интерфейс

- **Жёлтые предупреждения панели читаются в светлой теме.** У типа уведомления «предупреждение» не было стиля: белый текст на светлом фоне (около 1,2:1). Теперь контраст 11,6:1 в тёмной теме и 4,74:1 в светлой. Касается всех предупреждений панели.

### Качество (для разработчиков)

- Новые гейты `web-creds-commit`, `iface-conf-write`, `js-unit-apply-save-result`; `sudoers-pin-contract` проверяет доставку помощников из `etc/` строгим совпадением строки установки. Каждый гейт записан красным на коде 1.0.7.20 и зелёным после.
- **Не проверено на плате:** смена пароля через настоящий sudo, сохранение сети с маршрутом на 1.135, вид уведомлений в браузере.

---

## 1.0.7.23 - Инструмент DTB не пишет на FAT список PHY с дублями или без c22 (октябрь 2026)

### Сеть / системные скрипты

- **`sa02m-dtb-patch.sh apply` отказывается записывать DTB, в котором список `compatible` узла PHY не канонический.** Перед резервной копией и записью на FAT инструмент сам проверяет собранный файл через `fdtget`. До сих пор он смотрел только первую строку списка eth0, задержку сброса и наличие `icplus,ip101a` у eth1, поэтому файл, какой ранняя версия патчера оставила на стенде 1.135 (у eth1 `icplus,ip101a` четыре раза, у eth0 потерян `ethernet-phy-ieee802.3-c22`), проверку проходил бы и попал на FAT. Теперь в каждом узле PHY (eth0 всегда, eth1, если узел есть) строка не может встречаться дважды и обязательно есть `ethernet-phy-ieee802.3-c22`. Иначе имя DTB получает `failed: verify: … повторён` или `failed: verify: … нет ethernet-phy-ieee802.3-c22`, код выхода 5, резервная копия не делается, файл на FAT не трогается. Исправленный патчер 1.0.7.21 такой список не выдаёт; проверка — независимая страховка на случай, если он когда-нибудь ошибётся снова.
- **`sa02m-dtb-patch.sh check` предупреждает о таком списке на работающей плате.** Если в `/proc/device-tree` у eth0 или eth1 список не канонический, печатается строка `ВНИМАНИЕ: список compatible не канонический: …` с советом `apply` и перезагрузки. Код выхода прежний: 0 под драйвером `icplus`, 1 под `Generic PHY`, 2 при недоступном узле. Так видно плату, на которой остался DTB от ранней версии инструмента.
- **Поправка к 1.0.7.21: привязка драйвера подтверждена, линк без перезапуска интерфейса — нет.** В 1.0.7.21 предполагалось, что под своим драйвером PHY eth0 сам начнёт согласование и DTB закроет «структурную половину» проблемы платы, включённой без кабеля. Стенд 1.135, 30.10, канонический DTB, драйвер `ICPlus IP101A`, кабель вставлен, `fix-eth@eth0`, `net-watchdog` и `sa02m-eth-coldboot` выключены: после холодной загрузки линка нет всё время от загрузки до записи на 272,9 с; один `mii-tool -r eth0` на 94,5 с от загрузки линк не поднимает и за следующие 30 с (одна плата, один прогон на опыт); поднимает только перезапуск интерфейса (`ip link set down/up`) из лестницы сторожа. Значит, сторож `fix-eth` остаётся лекарством, а не страховкой; исправление DTB даёт штатный драйвер, но не линк. Следующий рычаг — тайминги и место сброса PHY в DTB (`reset-gpios`, `reset-assert-us`, `reset-deassert-us`), пока это гипотеза (`docs/bugs/BUGLOG.md` 30.10). Поздний кабель проверен отдельно (30.10, вариант опыта FR-CABLE: кабель вставлен после исчерпания бюджета сторожа): под `icplus` линк появился без перезапуска интерфейса и без перезагрузки, при работающем стороже; что именно его подняло — очередной перезапуск автосогласования или сам PHY — этот прогон не различает (один прогон; подробности — `docs/contracts/boot-network-routes.md` §8). На время проверки применение DTB-патча было придержано; по итогам опыта оператор 30.10 запрет снял — `apply` на рабочих платах и на мастере образа выполняется как описано в `docs/deployment.md` (строка «boot DTB»).
- Как попадает на платы, не изменилось: инструмент ставят `install.sh` / `--refresh` или образ, а запускают его только руками (CHANGELOG 1.0.7.21).
- «Обновление веб»: версия 1.0.7.23 (`?v=1.0.7.23` на всех статических ресурсах, `&r=` без изменений — служебные файлы панели не менялись).

### Качество (для разработчиков)

- Гейт `dtb-patch-tool`: новые случаи T14/T15 (подставной патчер, который нарочно пишет список с дублем у eth1 / без `…c22` у eth0 → код 5, FAT не тронут, резервной копии нет; его канонический режим — контроль, `patched`) и T16 (`check` на списках из `/proc`, разделённых нулями: предупреждение есть, код выхода прежний; на каноническом списке предупреждения нет). На инструменте до изменения T14/T15/T16 RED (`patched` с резервной копией, предупреждения нет), после — GREEN; T1/T13 (канонический результат настоящего патчера) по-прежнему `patched` / «уже исправлен». В `comment-mutation-proof` зарегистрированы строки проверки дубля и `…c22`.

---

## 1.0.7.22 - Маршруты возвращаются сразу, если линк поднялся во время link cycle (октябрь 2026)

### Сеть / системные скрипты

- **Маршрут по умолчанию и статические маршруты из конфига больше не ждут сторожа ~65 с, если линк поднялся во время link cycle.** На стенде 192.168.1.135 (30.10.2026, холодная загрузка 1.0.7.19, медленное автосогласование eth0) маршрута `192.168.10.0/24` и маршрута по умолчанию не было 65 с после появления линка — контракт `docs/contracts/boot-network-routes.md` (§9, шаг 5) обещает не дольше 60 с.
- **Причина.** На загрузке при медленном PHY `fix-eth@eth0` делает link cycle (~6 с); его `ip link set down` сбрасывает все маршруты порта. Линк может подняться как раз внутри цикла (так было на загрузке стенда 30.10.2026). На смену carrier ядро не шлёт событие udev, поэтому правило «carrier=1 → `fix-eth@`» не срабатывает (проверено на стенде `udevadm monitor`), и между проходами сторожа на появление линка не реагирует ничто. Сам скрипт после цикла carrier не перечитывал и выходил, поэтому маршруты вернул только первый проход `net-watchdog` (он стартует через 60 с после загрузки).
- **Что изменилось.** После link cycle `fix-eth.sh` перечитывает carrier; если линк появился, в журнале строка «линк появился после link cycle N», и в том же проходе выполняется обычная ветка «линк есть»: сброс счётчика циклов, маршрут по умолчанию, DNS, маршруты из конфига, проверка связи, gratuitous ARP, светодиод. Если линка по-прежнему нет — поведение прежнее. Ветка с исчерпанным бюджетом циклов и порт, выключенный администратором, не изменились. Новых опросов нет, интервалы сторожа, правила udev и юниты не менялись. Сторожа (до 30 с, на загрузке — плюс 60 с задержки старта) маршрут по-прежнему ждёт в трёх случаях: линк появился вне цикла — после перепроверки, после выхода юнита или без цикла (например, кабель подключили позже); ещё работает `networking.service` или `ifup@<порт>` (тогда скрипт выходит до восстановления маршрутов); загрузочный проход пропущен по той же причине. Подробности — `docs/contracts/boot-network-routes.md` §1. Панель, CGI и форматы конфигов не меняются.
- **Как попадает на платы.** Тем же путём, что и в 1.0.7.19: `install.sh`/`--refresh` (без `--ip`), образ (копия в `tools/imaging/firstboot-overlay/`), «Обновление веб» и офлайн-пакет — по правилам доставки `fix-eth.sh` из 1.0.7.19.
- **Проверено на стенде 1.135.** Установка `install.sh --refresh`, две холодные перезагрузки, 30.10.2026. Оба раза линк поднялся во время link cycle 2/5, и в журнале есть строка «линк появился после link cycle 2». Маршрут по умолчанию и `192.168.10.0/24` вернул тот же проход: через 3,4 с и 3,0 с после линка (до исправления — 65 с). Поздний кабель (один прогон, кабель после исчерпания бюджета циклов): линк на 274.19 с без перезапуска интерфейса (последний перезапуск автосогласования — на 254.4 с; что поднял линк — он или сам PHY при появлении кабеля — этот прогон не различает), маршруты вернул следующий проход сторожа через 12 с после линка. Не проверялись шаги 2–4 приёмки и шаг 5 в исходном виде — кабель на ~40 с после включения (`docs/contracts/boot-network-routes.md` §9).

### Качество (для разработчиков)

- Гейт `fix-eth-link-cycle`: новый случай C6 — линк поднимается во время link cycle (подставной `ip` переводит carrier в 1 на `ip link set eth0 up`), адрес есть, маршрута по умолчанию нет; тот же проход обязан записать «линк появился после link cycle 1», удалить счётчик и выполнить `ip route add default via 192.168.1.1 dev eth0`. На скрипте 1.0.7.19 RED (маршрут не добавлен, счётчик 1, строки нет), после исправления GREEN; C1–C5 без изменений.
- Случай в `comment-mutation-proof`: закомментированная перепроверка carrier после link cycle делает C6 красным.

---

## 1.0.7.21 - Штатный драйвер PHY для eth0 через DTB (октябрь 2026)

### Сеть / системные скрипты

- **Сетевой PHY порта eth0 теперь может работать под своим драйвером (icplus), а не под «универсальным» драйвером ядра.** На каждой SA-02m и SA-02m-2 ядро при загрузке привязывает PHY eth0 (IC+ IP101A) к `Generic PHY`: идентификатор микросхемы читается, пока она ещё удерживается в сбросе, и ядро получает `0x00000000` — ни один драйвер не подходит (журнал ошибок 28.10.2026: `phy_id=0x00000000`). Под универсальным драйвером PHY не получает собственной инициализации, и именно он не начинает согласование с партнёром, появившимся после загрузки без кабеля, — структурная половина проблемы «плата, включённая без кабеля». Сторож из 1.0.7.12 (`fix-eth.sh`, перезапуск автосогласования) остаётся как есть: это ремень, новое исправление — подтяжки.
- **Что именно меняется в DTB и почему не «как у eth1».** Задача ставилась как «скопировать строку `icplus,ip101a` из узла eth1». Такая строка ничего не привязывает: драйвер PHY в Linux выбирается по идентификатору, прочитанному по MDIO, а не по строке производителя. Единственный механизм DTB, который заменяет неудачное чтение идентификатора, — первая строка `compatible` вида `ethernet-phy-id0243.0c54` (идентификатор IP101A rev 4 — тот же, что показывает `mii-tool -v`). Узел eth1 не получает принудительного идентификатора (его список `compatible` лишь приводится к каноническому виду): там чтение идентификатора проходит, а на плате без установленного второго PHY принудительный идентификатор создал бы несуществующее устройство. Драйвер может назваться `ICPlus IP101A` или `ICPlus IP101G` (он различает ревизии при привязке) — и то и другое означает успех.
- **Как попадает на платы — только руками, ничего автоматически.** Загрузочный DTB лежит на FAT-разделе eMMC, и ни «Обновление веб», ни офлайн-пакет `.sa02m`, ни `update-www-only.sh` его не несут; `install.sh` / `--refresh` ставит инструмент `/usr/local/sbin/sa02m-dtb-patch.sh` (и патчер `sa02m-dtb-patch.py`), но **не запускает** его. На плате: `apt install device-tree-compiler`, затем `sa02m-dtb-patch.sh check` (без root: показывает драйвер PHY eth0 — `Generic PHY` или `ICPlus …`), `sa02m-dtb-patch.sh apply` (root; для каждого имени DTB на FAT — резервная копия в `/root/dtb-backup-<имя>-<дата>`, проверка собранного файла через `fdtget` до записи, атомарная замена, обновление канонических копий, если они есть) и перезагрузка. Повторный `apply` ничего не пишет («уже исправлен») — и это доказано на тексте, который отдаёт настоящий `dtc`, а не только на рукописной фикстуре: на стенде 1.135 (29.10, до слияния) первая версия инструмента при каждом `apply` писала файл заново — `dtc` 1.7 отдаёт список строк одним литералом с `\0` (`"icplus,ip101a\0ethernet-phy-ieee802.3-c22"`), патчер делил его только по кавычкам, с каждым проходом добавлял ещё один `icplus,ip101a` узлу eth1 и на втором проходе терял `ethernet-phy-ieee802.3-c22` у eth0. Патчер исправлен (список приводится к каноническому виду, верный узел не переписывается, потерянный `…c22` дописывается), повторяемость закреплена на расшифровках со стенда — исходный blob и состояние после трёх прогонов старого инструмента — и в CI на настоящем `dtc` (`docs/bugs/BUGLOG.md` 30.10). Откат — скопировать резервную копию обратно на FAT (консоль или стенд FEL — `docs/deployment.md`). Подробно: `docs/deployment.md` «Пути деплоя», `tools/imaging/README.md`.
- **Что проверено на плате и что нет.** Стенд 192.168.1.135, 29.10: после перезагрузки на DTB с `ethernet-phy-id0243.0c54` в узле eth0 (blob, испорченный первой версией инструмента — дубли в списке eth1, без `…c22` у eth0) `check` → 0, драйвер `ICPlus IP101A`, линк есть — привязка подтверждена. Исправленный инструмент прогнан на том же стенде 30.10 (копией из `/root`, живые файлы не тронуты): с повреждённого blob `apply` → `patched` (две правки: `icplus,ip101a` один раз у eth1, `…c22` дописан у eth0), второй `apply` → «уже исправлен» без нового бэкапа; с восстановленной исходной копии `apply` → `patched`, второй и третий — «уже исправлен»; оба пути дают один и тот же файл байт-в-байт, `fdtget` — оба узла в каноне, после перезагрузки `check` → 0, драйвер `ICPlus IP101A`, линк есть, упавших служб нет; плата оставлена на каноническом DTB. Загрузка без кабеля при остановленном `net-watchdog` и кабель через 6 минут — не прогонялась; если линк без сторожа не появится, сторож остаётся лекарством, следующий рычаг — тайминги сброса (отдельная задача). Открытое наблюдение: под `icplus` `ethtool eth0` показывает `Speed/Duplex: Unknown` при рабочем линке (`mii-tool`: 100baseTx-FD), сравнения с `Generic PHY` нет (`docs/bugs/BUGLOG.md` 30.10). DTB стенда сетевой установки (`tools/imaging/boot/sun8i-a40i-sk.dtb`) пока прежний: его обновляют с донора после того, как донор пропатчен и проверен (`fetch-boot-artifacts.py`); платы, залитые со стенда до этого, загружаются со старым DTB. Золотой образ несёт исправление, только если мастер пропатчен до снятия (новый шаг в `docs/deployment.md`).
- `fix-eth1-internet.sh` (SA-02m-2): шаг «DTB» больше не держит свою копию патча — он зовёт `sa02m-dtb-patch.sh apply` (прежняя копия отставала от патчера, не правила узел PHY eth0 и писала на FAT не атомарно). Исходный `sun8i-a40i-nano2e-none-sk.dts` для сборки ядра приведён к тому же содержимому; ничейный бинарник `tools/imaging/out/sun8i-a40i-sk-fixed.dtb` удалён.
- «Обновление веб»: версия 1.0.7.21 (`?v=1.0.7.21` на всех статических ресурсах, `&r=` без изменений — служебные файлы панели не менялись).

### Качество (для разработчиков)

- Патчер переехал из `tools/imaging/out/patch_dtb_all.py` в `usr/local/sbin/sa02m-dtb-patch.py` (один дом; поиск узлов с учётом вложенных скобок, `--in/--out`, идемпотентность). Два новых гейта: `dtb-patch-unit` (unittest на рукописной dts-фикстуре; на старом патчере RED — узел eth0 не тронут, `grep -c ethernet-phy-id0243` = 0; на новом GREEN; случай с реальным blob через `dtc`/`fdtget` выполняется только там, где они есть — в CI теперь ставится `device-tree-compiler`, без них случай пропускается и строка отмечается PARTIAL, не PASS) и `dtb-patch-tool` (инструмент прогоняется в песочнице с подставными `dtc`/`fdtget`/`mount`/`id` и настоящим патчером: бэкап, проверка до записи, атомарная замена, идемпотентность, все коды отказа; работает и в git-bash на Windows). Стенд 1.135 показал, что обе проверки идемпотентности были пустыми: рукописная фикстура и подставной `dtc` (копия в обе стороны) никогда не отдавали патчеру форму `"a\0b"`, в которой `dtc` 1.7 возвращает список строк, — повторный `apply` проходил «как no-op» по неверной причине. Добавлены фикстуры-расшифровки со стенда (`sun8i-a40i-sk.real.dts` — исходный blob, `sun8i-a40i-sk.damaged.dts` — после трёх прогонов старого патчера), случаи U9/U10 (три прогона подряд байт-в-байт, `…c22` в обоих узлах PHY, повреждённый список → канон) и T13 (подставной `dtc` отдаёт форму `\0`: `patched`, затем дважды «уже исправлен», один бэкап); U8 в CI дополнительно гоняет исправленный патчер по кругу через настоящий `dtc` на blob `tools/imaging/boot/sun8i-a40i-sk.dtb` (байт-в-байт равен исходному blob стенда) и на повреждённой фикстуре. На старом патчере U9/U10/T13 RED, на новом GREEN. Закомментированные строки — проверка первого токена `fdtget` и вызов патча узла eth0 — зарегистрированы в `comment-mutation-proof`; `py-syntax` теперь компилирует и `usr/`.

---

## 1.0.7.20 - Home Connect: код входа не переживает своё состояние (октябрь 2026)

### Умный дом → Home Connect

- **Файл с кодом входа (`link.json`) теперь удаляется до того, как демон объявит новое состояние, а не после.** Раньше демон сначала записывал `status.json` с новым состоянием («код истёк», «не привязан», «подключение»…) и только затем удалял `link.json`; между двумя записями есть окно, в которое читатель статуса — карточка панели или тест — видит уже не «ждём пользователя», а рядом ещё лежит устаревший код входа. Контракт (`docs/contracts/home-connect.md`, «`link.json` только в `awaiting_user`») обещал обратное. Порядок переставлен в одном месте — писателе статуса, поэтому он действует на любой переход. Набор файлов в покое не изменился; в карточке и MQTT ничего нового не появляется. Новое окно при сбое демона между двумя записями — «ждём пользователя» без кода до следующего цикла демона — безопаснее прежнего: устаревший код входа никогда не переживает своё состояние.
- «Обновление веб»: версия 1.0.7.20 (`?v=1.0.7.20` на всех статических ресурсах, `&r=` без изменений — служебные файлы панели не менялись).

### Качество (для разработчиков)

- Новый тест `test_link_gone_before_status_leaves_awaiting_user` в `test_status_contract.py`: подменяет атомарную запись и фиксирует, существует ли `link.json` в момент записи `status.json`; на прежнем коде RED (`link.json still present at the moment status.json left awaiting_user`), после правки GREEN. Без задержек и таймингов. Три теста, ловившие это окно гонкой (`test_daemon.py::test_link_expired` — провал CI 40929196076 на 1.0.7.13, `test_daemon.py:243`, `test_unresponsive_cloud.py:183`), теперь держатся по построению; существующие тесты не правились. На Windows-хосте модуль демона не импортируется (`grp`/`pwd`), авторитет — Linux CI.

---

## 1.0.7.19 - Исправление сторожа сети доставляется обновлениями (октябрь 2026)

### Обновление веб / офлайн-пакет

- **Исправление 1.0.7.12 (линк после позднего подключения кабеля) теперь приходит обновлением, а не только полной установкой.** В 1.0.7.12 сторож `fix-eth.sh` живёт в `/usr/local/bin`, которого не знала ни карта назначений «Обновления веб», ни офлайн-пакет `.sa02m`, ни `update-www-only.sh` — исправление доходило до платы только через `install.sh`/`--refresh` или образ. Теперь `etc/fix-eth.sh` входит в оба пути обновления и в `update-www-only.sh`; файл кладётся на место атомарно (временный файл рядом → `fsync` → переименование), поэтому сторож, который вызывает его каждые 30 с, в любой момент видит либо старый, либо новый скрипт — никогда обрезанный. Перезапуск служб не нужен: скрипт ничем долгоживущим не удерживается.
- **Что именно открыто.** В списке разрешённых назначений обновления (четыре копии: runner дважды, упаковщик, валидатор — гейт `ota-dst-allowlist-parity`) добавлен **один точный путь** `/usr/local/bin/fix-eth.sh`, а не каталог `/usr/local/bin/` целиком: любой другой файл там (`fix-eth.sh.bak`, подкаталоги, соседние хелперы `net-watchdog.sh`, `storage-mount.sh` и т. п.) обновление по-прежнему не пишет. Соседи, если их понадобится доставлять обновлением, добавляются каждый своим точным путём отдельным решением.
- **Когда файл окажется на плате — по путям.**
  - «Обновление веб» (GitHub): обновление выполняет runner, уже стоящий на плате, и runner ≤ 1.0.7.18 этот файл просто пропускает (без отказа). Поэтому само обновление до 1.0.7.19 ставит новый runner, а `fix-eth.sh` приходит **следующим** обновлением после него (как библиотека стирания пароля в 1.0.7.11).
  - Офлайн-пакет `.sa02m`: пакет применяет старый runner, и одно незнакомое ему назначение отклоняет весь пакет. Поэтому упаковщик кладёт `etc/fix-eth.sh` в пакет **только** при объявленном `min_updater` ≥ 1.0.7.19 — новый флаг `scripts/pack-offline-update.py --min-updater 1.0.7.19` (значение не ниже 1.0.7.5 и не выше версии дерева). Пакет без флага собирается как раньше и ставится на любую плату ≥ 1.0.7.5, но сторожа не несёт (упаковщик пишет об этом в stderr). Пакет с флагом плата с runner ≤ 1.0.7.18 отклоняет сразу, до раскладки, с понятным `E_COMPAT updater < min_updater`.
  - Полная установка, `install.sh --refresh`, образ — как раньше, сразу.
- `scripts/update-www-only.sh` ставит `fix-eth.sh` в `/usr/local/bin` (атомарно; без изменений — пропуск по `cmp`).
- «Обновление веб»: версия 1.0.7.19 (`?v=1.0.7.19` на всех статических ресурсах, `&r=` без изменений — служебные файлы панели не менялись).

### Качество (для разработчиков)

- Новый гейт `fix-eth-ota-delivery`: allow-list и карта назначений офлайн-пакета называют `etc/fix-eth.sh` → `/usr/local/bin/fix-eth.sh` 0755; `map_dst` и оба `DST_RE` runner'а (исполняются, не grep'аются) принимают этот путь и по-прежнему отвергают `/usr/local/bin/anything`; упаковщик (импортируется) выбрасывает файл ниже порога `FIX_ETH_OTA_SINCE` с заметкой и держит на пороге; `02-network.sh` и `update-www-only.sh` ставят файл через `sa02m_atomic_install`, голый `install -m` на этот путь — отказ. На дереве 1.0.7.12 RED (10 отказов), после изменений GREEN. `ota-dst-allowlist-parity`: `/usr/local/bin/fix-eth.sh` в принимаемых, `.bak` и подкаталог — в отвергаемых (RED на 1.0.7.12: все четыре копии отказывали). `py-unit-update`: валидатор принимает точный путь и отвергает соседей; ярусное правило упаковщика; проверка `--min-updater` (форма, нижняя и верхняя границы) и его попадание в манифест. Шесть новых случаев в `comment-mutation-proof`.

---

## 1.0.7.18 - Статические маршруты из конфига интерфейса восстанавливаются после неполного ifup (октябрь 2026)

### Сеть / системные скрипты

- **Маршрут, прописанный в конфиге интерфейса, больше не пропадает после перезагрузки или переподключения кабеля.** На стенде 192.168.1.135 (29.10.2026) после перезагрузки исчез маршрут `192.168.10.0/24 via 192.168.1.100`, заданный строкой `post-up ip route add …` в `eth0.conf`: клиенты из сети 192.168.10.x сутки не видели MQTT-брокер, хотя плата пинговалась и отдавала панель.
- **Причина.** Такие строки выполняет только успешный `ifup`. При позднем линке `ifup` обрывается раньше стадии `post-up` (та же цепочка, что лечилась для DNS, — `docs/contracts/boot-network-dns.md`), а переподнятие порта сторожем сети (кабель выдернули и вернули) сбрасывает все маршруты. Сторож восстанавливал только маршрут по умолчанию и DNS — объявленный маршрут не возвращался до следующей перезагрузки.
- **Что изменилось.** Новый помощник `sa02m-routes-ensure.sh` на каждом проходе сторожа (раз в 30 с) и при загрузке читает строки `post-up`/`up` вида `ip route add|replace <сеть> via <шлюз> [dev …] [metric …] [onlink]` (также сокращения `ip r`/`ip ro` и `ip -f inet route`) из конфига интерфейса, **не выполняя их как команды**, проверяет каждое значение и добавляет маршрут, только если его сейчас нет. Существующий маршрут к той же сети (даже с другим шлюзом) не трогается; маршрут по умолчанию не трогается — им по-прежнему управляют сторож и переключатель интернета. Строки маршрутов, которые помощник не понимает, — IPv6 (`ip -6 route`), `table`/`src`, синтаксис `route add` из net-tools, `ip` с другими опциями перед `route`, операторы оболочки внутри строки маршрута (`;`, `&&`, `$(…)`, обратные кавычки), команда маршрута, обёрнутая в другую (`sleep 5 && ip route add …`, `sh -c "ip route add …"`), — не применяются и пропускаются с одной записью в журнал за загрузку (только номера строк). Остальные хуки `post-up`, в тексте которых нет команды маршрута (например, KLogic, `ip addr`, `ip link`), помощник не трогает и в журнал не пишет. Маршрут, который добавляет вызываемый строкой скрипт, помощник не видит — читается только текст конфига. Описание поддерживаемой формы: `docs/contracts/boot-network-routes.md`.
- **Чего ждать.** Маршрут возвращается сам в пределах ~30 с после того, как у порта есть линк и адрес; в журнале (`journalctl -t sa02m-routes-ensure`) — строка `added`. Маршрут, удалённый вручную, вернётся, пока его строка остаётся в конфиге: чтобы убрать маршрут насовсем, удалите строку из конфига. Панель, MQTT, CGI и формат конфигов не меняются.
- **Как попадает на платы.** «Обновление веб» и офлайн-пакет `.sa02m` привозят помощник и загрузочный скрипт `sa02m-eth-coldboot.sh` — маршрут восстанавливается при загрузке. Восстановление раз в 30 с живёт в `fix-eth.sh`, который приходит только полной установкой или `install.sh --refresh` (шаг `scripts/02-network.sh`) и в образ. **`--refresh` запускать без `--ip`**, иначе установщик перепишет `eth0.conf` и сотрёт ручную строку маршрута.

### Качество (для разработчиков)

- Новый гейт `iface-routes-ensure` (`scripts/dev/test-iface-routes-ensure.sh`): помощник прогоняется в песочнице с подставным `ip`, хранящим таблицу маршрутов, — случай с 1.135, существующий маршрут не трогается, идемпотентность, молчание по маршрутам по умолчанию, допустимые варианты строк (включая CRLF и сокращения `ip r`/`ip ro`), 26 неподдерживаемых и враждебных строк, включая обёрнутые в другую команду (ничего не применяется, одна запись в журнале без текста конфига), запись раз за загрузку (и при сбое `cksum`), ошибка добавления, гонка `EEXIST`, границы стансы, лимиты длины и числа маршрутов, проверка аргументов, отсутствие `ip`, недоступный каталог состояния; R1/R7/R16 повторяются под dash, R1/R6/R7 — под mawk (где он есть); загрузочный проход не добавляет маршрут, пока `ifup@` ещё поднимает интерфейс (проверка на подставном `systemctl`); статические проверки четырёх точек вызова и установщика. Доказан красным на испорченных копиях помощника и загрузочного скрипта.
- Случай в `comment-mutation-proof`: закомментированный вызов `routes_ensure` в `fix-eth.sh` делает гейт красным.
- Статическая проверка диалекта в `iface-dns-ensure` теперь охватывает четыре `#!/bin/sh`-скрипта, включая новый помощник.

---

## 1.0.7.17 - ДТВ без датчиков не держит порт при старте моста; «неизвестное» устройство не выглядит ok в кэше панели (октябрь 2026)

### Мост MQTT / опрос устройств

- **Определение датчиков ДТВ больше не блокирует поток порта при старте моста.** Два остатка исправления 1.0.7.12 («отключённое устройство не выглядит на связи 11 минут»), вынесенные ревью за его границы. Инициализация ДТВ без явного списка каналов (`sensors_present` — его всегда пишет панель, поэтому автоопределение работает только у ДТВ, прописанного в YAML вручную) делала до пяти попыток чтения регистров датчиков с паузой 3 с между ними, **не выпуская поток порта**: пока ДТВ отвечал «датчиков нет» (загружается вместе с мостом или без датчиков), остальные устройства этой линии ждали первого опроса до ~15 с после перезапуска. Молчащий ДТВ порт не держал (одна попытка и «считаем, что все датчики есть»), но из-за этого получал мету всех 28 каналов датчиков, и отсутствующие висели с ошибкой `r` до следующего перезапуска моста.
- **Что изменилось.** При старте — одна попытка определения без ожидания; дальше попытки идут из обычного цикла опроса раз в 3 с под обычной паузой устройства (как инициализация MR-02m с 1.0.7.12). Граница «пять ответов без датчиков → считаем, что есть все» сохранена с тем же временем (~15 с), только без блокировки порта. ДТВ, молчавший при старте, получает мету **только реально обнаруженных** датчиков своим первым ответом; до него во вкладке MQTT у такого ДТВ видны только коилы (зуммер, светодиоды) и системные каналы, а команда записи в коил из «Умного дома» подписана сразу, как и раньше. ДТВ с явным списком каналов (все добавленные из панели) не затронуты. В журнале: `Detected sensors: […]` при обнаружении, `no sensors reported 5 times — assuming all present` на границе, неудачные попытки — как у любого опроса (`autodetect: …`, WARNING до перехода в offline, DEBUG после).
- **Кэш панели («Устройства», вкладка MQTT): устройство, ни разу не ответившее после старта моста, пишется в `/run/sa02m-modbus-mqtt/<id>.json` с `"ok": false`, а не `true`.** Раньше поле по умолчанию было `true` до третьего неудачного чтения (окно в несколько секунд; карточка «Устройств» без значений и так не считалась живой, во вкладке MQTT такой файл подхватывался как живой). Теперь `ok` становится `true` первым успешным отслеживаемым чтением и `false` при переходе в offline — то же правило «неизвестно = не на связи», что у счётчиков моста и реестра RS-485 с 1.0.7.12. Значение, пришедшее до первого отслеживаемого чтения (эхо записи, событие Fast Modbus), лежит в кэше с `ok:false` до ближайшего опроса — секунды. Читатели (демон устройств, `mqtt_live.cgi`, реестр) не менялись.
- **Проверка на стенде** (не выполнена): перезапуск `sa02m-modbus-mqtt` на 192.168.1.135 с отключённым ДТВ на линии — остальные устройства линии опрашиваются через секунды; `cat /run/sa02m-modbus-mqtt/<id>.json` молчащего — `"ok": false` с первой записи; карточка красная сразу; после подключения ДТВ в журнале `Detected sensors`.

### Качество (для разработчиков)

- `py-unit` (`tests/test_device_availability.py`): `TestDtvSetupNeverBlocksThePort` — одна попытка без `sleep` (на старом коде `sleep(3)` ×5), молчащий ДТВ откладывает определение вместо «все 28 каналов», определение из цикла публикует мету ровно один раз и снимает залипшие ошибки по этим каналам, пять пустых ответов → «все», на уровне порта: ДТВ без датчиков первым, другое устройство вторым — его первый опрос раньше 5 смоделированных секунд (на старом коде 15,8 с); `TestLiveCacheUnknownIsNotOk` — файл кэша `ok:false` у не ответившего устройства и на пути эха записи (на старом коде `true`), `true` после первого успешного чтения, `false` после перехода в offline. Фикстура `TestDtvFmbInsurance` в `test_ce_power_poll.py` получила явный `sensors_present` (её проверки частоты страховочного опроса не зависят от определения датчиков; утверждения не менялись). Семь из восьми новых тестов красные на коде до исправления, зелёные после; `test_first_successful_read_turns_ok_true_and_offline_false_again` зелёный и до исправления по замыслу — он пинит сохранённое поведение (`ok:true` после первого успешного чтения). Отдельный тест пинит, что явный пустой список `sensors_present: []` (панель пишет его, когда сняты все флажки датчиков) по-прежнему означает «все датчики» — поведение старого кода сохранено. Набор моста — 950 тестов.

---

## 1.0.7.12 - Сеть поднимается после позднего подключения кабеля; мост не заливает журнал по молчащим устройствам (октябрь 2026)

### Сеть / системные скрипты

- **Плата, включённая без сетевого кабеля, теперь выходит в сеть, когда кабель подключают позже.** Раньше после такой загрузки плата оставалась недоступной до перезагрузки: светодиод линка на RJ45 не загорался даже с воткнутым кабелем (стенд 192.168.1.135, 28.10.2026 — линк появился только через 2 с после принудительного перезапуска автосогласования, кабель к тому моменту был подключён давно).
- **Причина.** Сетевой PHY платы после загрузки без кабеля сам не начинает согласование скорости с партнёром, который появился позже; ему нужен принудительный перезапуск. Сторож сети (`fix-eth.sh`) делал такие перезапуски только в первые пять попыток — все они уходили за ~4,5 мин после включения, — а дальше каждые 30 с писал в журнал «нет физического линка … cycles=5, пропуск» и ничего не делал.
- **Что изменилось.** После пятой попытки сторож на каждом проходе (раз в 30 с) перезапускает только автосогласование порта — без опускания/подъёма интерфейса, без пауз, без смены адреса и маршрутов. Как только линк появился, счётчик попыток сбрасывается и перезапуски прекращаются; порт, опущенный вручную, по-прежнему не трогается. В журнале вместо «пропуск» — «перезапуск автосогласования».
- **Чего ждать.** После подключения кабеля линк должен появиться в пределах одного прохода сторожа — около 35 с (до 30 с ожидания прохода плюс ~2 с на согласование), а доступ к плате — на следующем проходе, когда восстанавливается маршрут по умолчанию (прежние циклы опускали интерфейс и сбрасывали маршруты), то есть в пределах примерно минуты. Это ожидание по коду и по единственному наблюдению на стенде (линк через 2 с после перезапуска, доступ через 41 с после линка); проверка на плате по сценарию «загрузка без кабеля → кабель через 6 мин» ещё не выполнена. Загрузка с подключённым кабелем не меняется.
- **Как попадает на платы.** `fix-eth.sh` живёт в `/usr/local/bin`, которого нет в карте назначений «Обновления веб» и офлайн-пакета `.sa02m` (`DST_RE` в `etc/sa02m-update-runner.sh`, `scripts/offline-update-deploy-map.json`), и `update-www-only.sh` его не ставит: исправление приходит полной установкой или `install.sh --refresh` (шаг `scripts/02-network.sh`) и в образ (оверлей первой загрузки).

### Мост MQTT / опрос устройств

- **Молчащее устройство RS-485 больше не заливает журнал и не грузит процессор.** На стенде 192.168.1.135 (29.10.2026) после отключения устройств на COM2/COM3 мост `sa02m-modbus-mqtt` писал `int too large to convert to float` по каждому из семи молчащих устройств — 22 946 строк за 2 ч (~3 строки/с), ~23 % CPU, журнал (20 МБ) вытеснялся до двух последних часов.
- **Причина.** Задержка повторного опроса считалась как `2^N` от числа неудачных чтений без ограничения; примерно через 1024 неудачи подряд (~8,5 ч на верхнем пределе 30 с) число переставало помещаться в float, ошибка возникала ДО того, как мост запоминал паузу, — и устройство снова опрашивалось на каждом проходе порта, а каждая попытка писала предупреждение в журнал.
- **Что изменилось.** Показатель степени ограничен (как уже было в обработчике событий Fast Modbus): сколько бы устройство ни молчало, пауза держится на верхнем пределе (`backoff_max_s`, по умолчанию 30 с), `meta/error = "r"` на устройстве остаётся выставленным, повторное подключение подхватывается в пределах одной паузы. В журнале — одно предупреждение «device offline after N failed reads» при переходе в offline (и «device back online» при возврате); неудачные попытки уже отключённого устройства пишутся на уровне DEBUG, а не WARNING — для ДТВ/СЭ, всех типов MR-02m (блоки DO/DI/счётчиков/режимов DI, AI и AO), Carel, LED-ленты и счётчиков Меркурий (СПОДЭС). Снижение нагрузки и частоты записей в журнал на стенде ещё не измерено — проверка на плате (журнал, CPU, возврат устройства в пределах 30 с) ожидается после установки.
- **Отключённое устройство больше не выглядит «на связи» 11 минут после перезапуска моста.** На стенде 192.168.1.135 (29.10.2026, COM3 физически отключён) после перезапуска `sa02m-modbus-mqtt` в 13:45 приточки Carel («Карел c.pCOmini», «Карел uAria») показывались включёнными и доступными — в облаке, в Telegram-боте и на панели — до 13:56; только тогда появился признак «нет связи». Теперь молчащее устройство помечается «нет связи» в пределах ~30 с после перезапуска (после `offline_after_fails` неудачных опросов; оценка по модели цикла порта для линии стенда — два молчащих MR-02m перед Carel, таймаут чтения 1,3 с: ≈24 с; замер на стенде ожидается после установки).
- **Причина, две половины.** (1) При старте мост очищал признак ошибки `meta/error` у **каждого** устройства из конфига (так с 1.0.5.63 — чтобы здоровое устройство не несло «залипший» признак от прошлого процесса), то есть объявлял online и те, что не отвечали. (2) Опросчик MR-02m при инициализации ждал ответа модуля до 60 раз по ~6 с, и поток порта не опрашивал остальные устройства линии, пока ждал: два молчащих MR-02m на COM3 задержали первый опрос Carel — и его признак «нет связи» — на 11 минут.
- **Что изменилось.** Признак ошибки снимается **первым успешным чтением** устройства, а не при регистрации: здоровое устройство отвечает первым же опросом, и гарантия 1.0.5.63 сохраняется (старый признак исчезает в пределах одного опроса после перезапуска), а молчащее сохраняет retained `"r"` и получает его заново после порога неудач. До первого ответа устройство считается «неизвестным»: счётчик `devices_online` моста и реестр портов RS-485 считают его offline. Инициализация MR-02m делает одну попытку без ожидания; не ответивший модуль инициализируется из обычного цикла опроса с обычной паузой между попытками — цикл порта теперь пропускает «медленные» чтения (диагностика, uptime, поздняя инициализация) у устройства в паузе, как уже делал цикл HDLC-порта. Подписка на запись каналов — по-прежнему сразу (из YAML, пока модуль молчит), а при поздней инициализации добавляются только те каналы оборудования, которых в YAML-раскладке не было (например, AO у модуля 6DO5DI2AO, объявленного как DO6DI8). Правило — `docs/MQTT_TOPICS.md` («Сброс retained после перезапуска»).

### Панель: «Устройства»

- **Карточка больше не выглядит «живой», когда панель не может получить данные.** Раньше при недоступности `api/devices` (нет сети до платы, ошибка 5xx, перезапуск сервиса) карточки хранили последние значения с зелёным `online` неограниченно долго. Теперь через 30 с без успешного ответа карточки перерисовываются с учётом прошедшего времени: статус `stale`, красная рамка — те же обозначения, что и для устаревших данных от самого демона. Управляющие элементы Carel при этом становятся неактивными вместе с карточкой; первый успешный ответ возвращает всё как было.

### Облачный клиент / Алиса

- **Облако и Алиса узнают об отключённом устройстве заново после каждого переподключения.** Клиент `sa02m-cloud-control` / `sa02m-alice` сообщал о потере связи с устройством один раз за время работы процесса и не повторял этого ни в снимке состояния при подключении к шлюзу, ни в периодическом снимке (30 с в облако, 60 с в Яндекс). Хаб (репозиторий cloud, `state_cache.py` / `hub.py`, проверено 29.10.2026) хранит признак «недоступно» в памяти между нашими переподключениями, но теряет его при своём перезапуске, через 24 ч без контакта или при перепривязке — такое устройство навсегда оставалось «Нет данных», — и снимает его по любому реальному значению для устройства, в том числе по ответу платы на опрос хаба с кэшированными значениями отключённого устройства (это окно закрывает исправление моста выше). Хуже того, если устройство уже было отключено при старте клиента, сообщение терялось вовсе — признак приходил с retained-сообщениями до того, как отправитель был запущен. Теперь снимок при каждом подключении и каждый периодический снимок несут признак «недоступно» по каждому устройству, которое в этот момент без связи (один раз на устройство за снимок, ничего — как только оно ответило); при каждом подключении список уже объявленных потерь сбрасывается. Правило — `docs/contracts/alice-mqtt-mapping.md` («Reconnect snapshot», «History snapshot»).

### Качество (для разработчиков)

- `py-unit` (`tests/test_device_availability.py`): 1200 неудач подряд не поднимают исключение, пауза на пределе, `"r"` публикуется один раз; помощник `log_poll_fail` — WARNING до перехода в offline, DEBUG после, снова WARNING после восстановления — прогоняется через реальные опросчики ДТВ/СЭ/Carel/LED/MR-02m (включая инициализированный DO6DI8 и AO6AI6 с отказавшими блочными чтениями) и СПОДЭС.
- Новая строка `js-unit-devices-stale` (`scripts/dev/test-devices-stale-on-fetch-fail.mjs`): реальный Chromium поверх заглушки `api/devices` с подменой часов страницы — обрыв соединения, HTTP 500 и восстановление; доказано красным на коде до исправления.
- Новый гейт `fix-eth-link-cycle`: сценарий сторожа прогоняется по проходам в песочнице (подставные `ip`, `mii-tool`, `ethtool`, `ping`, `systemctl`, `sleep`; без root и без платы) — пять полных циклов, затем только перезапуск автосогласования на каждом проходе, сброс счётчика при появлении линка, порт admin DOWN не трогается, при отсутствии `mii-tool` — `ethtool -r`. На скрипте 1.0.7.11 RED (проходы 6 и 7 — «пропуск», ни одного перезапуска), после исправления GREEN; закомментированная строка перезапуска зарегистрирована в `comment-mutation-proof`. Работает и в git-bash на Windows.
- `py-unit` (`tests/test_device_availability.py`): регистрация ничего не публикует, первый успешный ответ снимает `"r"` ровно один раз, молчащее устройство его не теряет, «неизвестное» считается offline в счётчиках и в снимке для реестра; `TestSetupNeverBlocksThePort` — одна попытка инициализации MR-02m без `sleep`, инициализация из цикла опроса подписывает запись один раз и добавляет HW-каналы вне YAML-раскладки (тип 1 → тип 11: `ao_1`, `ao_2`), у молчащего модуля в паузе ≤2 чтений инициализации за 20 проходов порта (было 21), и на уровне порта: молчащий MR-02m перед Carel — первый опрос Carel раньше 5 смоделированных секунд (на коде до исправления — 300,8 с). `py-unit-alice`: `reset_announced_down()` и `unreachable_stubs()` в реестре, `_emit_cache_snapshot` несёт заглушку на каждом снимке, пока устройство без связи, и через `run()` — снимок второй сессии Socket.IO повторяет заглушку (на коде до исправления её не было даже в первой). `test_port_cycle.py`: ветка медленного опроса пропускает устройство в паузе. Все красные до исправления, зелёные после.

---

## 1.0.7.11 - Пароль панели не пишется в журнал установки (октябрь 2026)

### Установка и безопасность

- **Итог установки больше не печатает пароль `admin`.** Строка «Логин: admin / <пароль>» попадала в `/var/log/sa02m_install.log`, а этот журнал панель отдаёт любой вошедшей сессии (вкладка журнала и его выгрузка): пароль, заданный через `--pass`, лежал там открытым текстом, а при каждом `--refresh` строка показывала заводской `cyntron`, даже если на плате давно другой пароль. Теперь в итоге только факт: пароль не менялся, задан из `--pass` или заводской (с напоминанием сменить во вкладке «Управление»), и где он хранится — `/etc/sa02m_web.env`. Если `--pass` передан, а учётная запись на плате уже есть, итог предупреждает, что пароль не применён (так было и раньше, но без предупреждения).
- Строки с паролем, оставленные прежними установками, стираются: значение после «Логин: admin / » заменяется звёздочками той же длины в `/var/log/sa02m_install.log`, его несжатых ротированных копиях и в журнале обновления `/var/lib/sa02m-web-build/update.log`; остальные строки, владелец и права файлов не меняются, повторный запуск ничего не трогает. Маска записывается на месте без замены или усечения файла: параллельные записи журнала и уже открытые дескрипторы сохраняются. Символические ссылки и сжатые ротации пропускаются. Ошибки чтения, записи или синхронизации отмечаются предупреждением с путём и номером ошибки, без пароля; установку они не прерывают. При полной установке и офлайн-обновлении (`install.sh`) — сразу; при «Обновлении веб» — начиная со следующего обновления после 1.0.7.11: обновление выполняет программа, уже стоящая на плате, а новая появляется вместе с этим выпуском.
- Если на плате остался опубликованный заводской пароль `cyntron`, смените его во вкладке «Управление». Пароль, заданный через `--pass`, до этого выпуска был виден в журнале любой вошедшей сессии — его тоже стоит сменить.
- При первой установке учётная запись готовится во временном файле `mktemp` (0600, `umask 077`, удаляется и при прерванном запуске) вместо постоянного `/tmp/sa02m_web.env.bootstrap`: тот создавался с обычной маской и до копирования был доступен на чтение всем пользователям платы. Если `/etc/sa02m_web.env` создать не удалось, в журнале теперь `[ERR]` (вход в панель в этом случае невозможен) вместо тишины.

### Устройства

- **TVOC отображается в мкг/м³:** значение 0,16 мг/м³ теперь показано как 160 мкг/м³ в карточке DTV, графике, подсказке и легенде. Английский интерфейс использует µg/m³. История, API и MQTT сохраняют прежние значения в мг/м³; облако уже переводит их в мкг/м³.
- **Расстояние до цели датчика присутствия MTD доступно облаку в метрах.** Уже добавленные датчики получают этот показатель без изменения идентификаторов и настроек; в Яндекс расстояние не передаётся.

### Качество (для разработчиков)

- Новый гейт `web-install-secret`: каждая строка установщика (`install.sh`, `scripts/*.sh`), где упоминается пароль панели, должна совпадать с одной из семи разрешённых; запрещены трассировка `set -x` и выгрузка окружения; закреплён приватный временный файл; итоговая строка проверяется на поведении — подставленный пароль не должен попасть ни в журнал, ни в вывод. Отдельно проверяется стирание старых строк: оба места вызова (установщик и программа обновления), доставка библиотеки на плату и поведение на подставных журналах. RED на дереве 1.0.7.10, мутации — в коммите.

### Сопровождение

- В выпуск также входят доработки после 1.0.7.10: бэклог (итоги ревью, CI и стендовых проверок, находки аудита 2026-10-24) и обновлённые заметки о CI и окружении проверок.

---

## 1.0.7.10 - Светомузыка на LED-ленте, усиление USB-микрофона (октябрь 2026)

Версии 1.0.7.8 и 1.0.7.9 отдельно не выпускались: номер 1.0.7.8 был зарезервирован под усиление микрофона и не использован, светомузыка (1.0.7.9) и усиление (1.0.7.10) входят в этот выпуск. История веток 1.0.7.9 и 1.0.7.10 утеряна вместе с диском рабочей станции 22.10.2026, до отправки на GitHub; код восстановлен побайтно с платы стенда 192.168.1.136, где 1.0.7.10 был установлен 22.10. Ветка собрана поверх 1.0.7.7 и последних коммитов ветки 1.0.7.5.

### Запись звука / светомузыка (новое)

- **Светомузыка**: служба `sa02m-audio` анализирует звук с USB-микрофона (три полосы: низкие < 250 Гц, средние, высокие > 2 кГц; шумовой порог, автоматическая регулировка уровня) и ведёт выбранную LED-ленту. Микрофонный поток один (16 кГц): запись по команде и голосовые команды работают во время светомузыки без паузы — клип подключается к уже идущему потоку.
- **Три картинки**: «Уровень» (эффект ленты 75, по умолчанию), «Эквалайзер» (эффект 43) и «Цвет» (цвет ленты из трёх полос). Частота обновления — 1…10 в секунду (по умолчанию 8); не реже раза в 2 с значение повторяется, чтобы лента не начинала сохранять настройки во флеш посреди потока.
- **Состояние ленты возвращается**: перед первым переключением служба запоминает питание, эффект, скорость, цвет, яркость, источник картинки и слово FxAux ленты и после выключения пишет их обратно; каждое значение считается восстановленным только по эхо моста. Снимок хранится рядом с журналом событий: после сбоя или перезагрузки лента восстанавливается, как только мост сообщит, что она на связи. Сеанс не начинается, пока состояние ленты неизвестно.
- **Команда** — MQTT `/devices/sa02m-audio/controls/light_music/on` (`1` — включить, `0` — выключить); состояние — retained `light_music` и `light_music_state` (`off`, `running`, `no_mic`, `strip_offline`, `disabled`). Подписка на команду есть, только пока в настройках выбрана лента. После старта службы светомузыка выключена — включается только командой. Запусков не больше 60 в час (каждый перезаписывает сохраняемый эффект ленты).
- **Голосом**: белый список по умолчанию (`voice-allow.default.json`) дополнен записью `sa02m-audio.light_music` 0…1. Существующий `/etc/sa02m-audio/voice-allow.json` установщик не перезаписывает — на плате, где он уже есть, запись добавляется вручную.
- Новые ключи `[recorder]`: `light_music_target` (лента; панель предлагает и принимает только устройства `type: led` из `/etc/sa02m-modbus-mqtt.yaml`, собственный id рекордера отвергается), `light_music_style`, `light_music_rate_hz`. Новые события журнала — `light_music` и `gain`.

### Запись звука / усиление микрофона (новое)

- **Ключ `capture_gain`** в `[recorder]` (единицы регулятора, пусто — не управлять). `alsa-restore` срабатывает до появления USB-карты, поэтому после перезагрузки или переподключения микрофона возвращался уровень ядра; теперь служба сама задаёт усиление при каждом появлении микрофона и сразу при изменении настройки (в том числе во время записи и светомузыки). Регулятор ищется по типу (первый с громкостью захвата), диапазон читается с устройства; значение вне диапазона не применяется. Если `alsactl restore` из udev перезаписал значение, оно задаётся повторно один раз. Итог — `mic_gain` в статусе. Управления усилением по MQTT нет.

### Панель: карточка «Запись звука»

- Строка «Светомузыка» с состоянием и переключателем (только при работающей службе и выбранной ленте); в настройках — «Лента светомузыки» (список лент моста), «Картинка», «Обновлений в секунду». Эти три поля показываются и отправляются при сохранении, только если служба знает все три ключа светомузыки: после выкладки одного веба поверх службы старше 1.0.7.9 сохранение остальных настроек записи больше не отвергается целиком (`unknown_field`).
- «Задавать усиление» и поле «Усиление микрофона» с диапазоном устройства и итогом применения. Строка показывается, только если служба уже знает этот ключ, — служба старой версии не получит незнакомого поля.
- `sa02m_audio_api.cgi` принимает `{"action":"light_music","on":true|false}` и публикует только в третий фиксированный топик `light_music/on` локального брокера; без выбранной ленты — `no_target`. Новые строки переведены на английский.

### LED-лента и мост MQTT

- Мост принимает поток светомузыки: `music_level` (уровень в FxAux 455) и `music_color` (цвет, регистр 434) — одна запись FC06 на кадр, без эха и без перезаписи кэша. `fx_aux` возвращает слово FxAux целиком при восстановлении ленты; для панели и Алисы контрол остаётся только для чтения. `sa02m_led`: проверка, что слово FxAux укладывается в 16 бит.

### Алиса

- В списке топиков MQTT для привязки появился рекордер «Запись звука» с одним переключателем «Светомузыка» (`light_music`) — только на плате, где `sa02m-audio` установлен. Рекордер, как и контроллер, не считается настроенным устройством моста: запасной список из реестра шины работает как прежде.

### Устройства

- На стенде 1.135 вкладка «Устройства» после загрузки была пустой: gunicorn открывал сокет `/run/sa02m-devices/api.sock` примерно через 19 с, а смена группы ждала 10 с. Сокет оставался `root:root`, nginx отвечал 502. Группу `www-data` теперь ставит сам gunicorn сразу после bind (`stand_socket_group.py`). Полевых плат это не касается: там сокет держит `sa02m-devices-api`.

### Обновление и установка

- Журнал обновления больше не сообщает об исправлении прав sudoers, которого не было: после `chmod 0440` скрипт обновления читает права и владельца файла обратно и пишет «→ 0440 root:root» только при `440 root:root`, иначе — WARN с тем, что прочитано (или «not verified», если `chmod` или чтение не удались). Так работала сборка 1.0.7.10 на стенде 192.168.1.136; изменение восстановлено с платы.
- Штатная перезагрузка больше не записывается в журнал загрузки как аварийная («REBOOT REASON: unexpected — no clean-shutdown marker»): служба `sa02m-shutdown-marker` теперь останавливается при выключении и пишет маркер чистого выключения с читаемым временем. Раньше маркер не записывало ни одно выключение. Службу теперь ставит установщик (`install.sh`, в том числе `--refresh`); на платы, которые обновляются только через OTA, исправление придёт позже (отдельная задача в бэклоге).

### Проверка и качество (для разработчиков)

- Координатор портов (`sa02m_ports.locks`) и состояние обновления (`opt/sa02m-update/lib/state_security.py`) получили `OWNER_UID`/`OWNER_GID` (на плате — root, как и раньше), брокер — список `admin_uids` для root-операций (по умолчанию только root) и область сканирования владельцев UART для тестов. Тесты подставляют собственный uid и ограничивают сканирование своим деревом процессов, поэтому `port-coordinator` и `update-control-boundaries` проходят полностью и без root, без пропусков; отдельные тесты закрепляют, что на плате владелец — root и чужой владелец отвергается.
- Строка `py-unit-alice` перезапускается и при изменении `opt/sa02m-audio/sa02m_audio/constants.py` и `scripts/15-audio.sh`: тест инвентаря Алисы сверяет с ними свою копию id рекордера, переключателя и пути конфига.
- Исправлены падения проверки в CI (Linux, без root, строгий режим). `port-coordinator` и `py-unit-gateway`: сканирование владельцев UART в тестах ограничено своим деревом процессов, а не сессией — в сессии CI есть процесс root, чьи дескрипторы не читаются, и брокер справедливо отказывал в каждой аренде; на плате сканирование прежнее. `install-maintenance`: владелец каталога журнала вынесен в константу (на плате — root), тест подставляет свой uid и не вызывает настоящий `install -o root`; новые проверки — каталог журнала с чужим владельцем, с доступом группы или символьной ссылкой отвергается до любых действий. `sudoers-pin-contract` 8c проверяет и владельца (без root смена владельца на root моделируется), новый 8d — что неудавшаяся смена владельца в журнале обновления — WARN, а не «исправлено». `alice-conf-homes` 10.9 запускает цикл прав sudoers из скрипта обновления в песочнице. Пропуски в строгом режиме закрыты: root-тесты `py-unit` перезапускаются через `sudo -n`, `py-unit-homekit` проверяет отсутствие `segno` в самом процессе, CI ставит `paho-mqtt` и `python-socketio`, и тесты `py-unit-alice` с настоящими библиотеками выполняются; `alice-conf-homes` выполняет проверки владельца (7a/7b/7b2/7h) через `sudo -n`, а без root и sudo записывает пропуск, а не «пройдено». CI ставит и `openpyxl`: проверка выгрузки xlsx в `py-unit-devices` раньше молча пропускалась. `telemetry-device-id-contract` при пустом списке файлов (вне git) больше не зависает, ожидая ввода, а падает на проверке «файлов слишком мало».

### Обновление веб

- Номер версии панели — **1.0.7.10**; кэш страницы сбрасывается новым `?v=1.0.7.10`.

## 1.0.7.7 - Голосовое управление LED-лентой: цвет, эффект, скорость (октябрь 2026)

### Запись звука / голосовые команды

- **Цвет голосом.** В белом списке `voice-allow.json` появилась запись `{"type":"rgb"}`: значение — `R;G;B` (каждая составляющая 0…255, вид Wiren Board `rgb`), публикуется как пришло в `/devices/<лента>/controls/color/on`. Цвет на диапазонном контроле, число на цветовом и искажённые строки (`256;0;0`, ведущий ноль, пробел, `#FF0000`) отвергаются, остальные команды документа применяются. Запись с другим `type` делает недействительным весь файл (отказ закрытым, как прежде); файлы только с диапазонами читаются без изменений.
- **Перевод строки в конце поля больше не проходит.** `device`, `control` и `value` команды (и ключи белого списка, и топик команды) с хвостовым `\n` раньше принимались — например, `"40\n"` публиковался вместе с переводом строки; теперь такая команда пропускается. То же для имени ALSA-устройства в конфиге записи (`device`): с хвостовым переводом строки оно больше не сохраняется (панель это поле не задаёт и раньше).
- **Белый список по умолчанию** — `/opt/sa02m-audio/voice-allow.default.json` (лента `led-COM3-13`: питание, яркость, эффект 0…81, скорость, цвет). `15-audio.sh` кладёт его в `/etc/sa02m-audio/voice-allow.json` (`www-data:sa02m-audio` 0640), **только если файла нет**: существующий список не перезаписывается — на плате, где он уже есть (стенд 1.135), эффект, скорость и цвет добавляются в него вручную. Голосовые команды по-прежнему выключены по умолчанию (`voice_commands = false`).
- **Права белого списка восстанавливаются** при каждом старте службы и в конце установки, как у токена отправки: `www-data:sa02m-audio` 0640, чтение демоном проверяется от его имени. Список, который демон не может прочитать, называется в журнале и в итоге установки; файл `root:root` под этим именем не присваивается (ошибка установки — проверьте, откуда он). Нет файла — не ошибка.
- Команды документа публикуются в порядке списка; `power` 1 ставит эффект и яркость из конфига моста, поэтому в документе идёт первой. Контракт — `docs/contracts/audio-recorder.md` §12.

### LED-лента

- **Каталог эффектов** для голоса и интеграций — `docs/contracts/led-effects.json`: 82 эффекта с русскими названиями и 10 групп; тест сверяет его с картой ленты и окном прошивальщика. Режима, реагирующего на звук, в карте прошивки нет; «Эквалайзер» (43) — единственный «музыкальный» эффект, высота его столбцов в голосовой список не входит.

### Обновление веб

- Изменений в панели нет; номер версии панели — **1.0.7.7**, кэш страницы сбрасывается новым `?v=1.0.7.7`.

## 1.0.7.5 - Координатор портов RS-485, root-контроллер обновления, честные статусы (октябрь 2026)

Исправления по независимому аудиту 20.10.2026 (`docs/audits/2026-10-20-independent-audit.md`: UPD-01…03, G1…G6, S1…S6) и по трём обзорам кода этой ветки. Что подтверждено на стендах 1.136 и 1.135 — в разделе «Проверка на плате» ниже; остальное подтверждено тестами реестра.

### Владение портами RS-485 (новое)

- **Служба `sa02m-port-coordinator`** (root, Unix-сокет `/run/sa02m-port-coordinator/control.sock`, доступ только root и пользователю флашера) выдаёт одну исключительную операцию на физический UART и переживает падение любого участника: намерение остановить службу записывается с `fsync` **до** остановки, восстановление идёт после последней зависимой операции, исходно неактивная служба не запускается, автозапуск и маскирование не меняются (G1–G3). Неизвестный владелец порта блокирует выдачу, а не завершается. Готовность объявляется systemd (`Type=notify`) только после открытия сокета; шлюз и пауза моста ждут брокер ограниченное время.
- **Флашер, поиск по шине, шлюз и HDLC (СПОДЭС)** берут аренду через координатор; мост MQTT приостанавливается **только на выбранном COM** (другие порты опрашиваются). Остановка целой службы (MPLC/CODESYS/vPLC/стенд) происходит только по явной записи в `/etc/sa02m/port-coordinator.json` (по умолчанию пять пустых списков; имя вне допустимого списка или неустановленная служба — брокер отказывается стартовать). Формат и проверка — `docs/contracts/port-ownership.md`; прежняя политика `MPLC_STOP_SERVICES` не действует.
- **Управление → Службы**: запуск MPLC/моста/vPLC проходит через координатор; при занятом порте — «порт RS-485 занят», при недоступном координаторе — «координатор портов недоступен» (код `coordinator_unavailable`, рецепт восстановления — `docs/deployment.md`). Быстрая проверка «флашер занят» сохранена.
- **Шлюз RS-485**: ошибка `bind` больше не оставляет ложное «работает» (G5); RTU-over-TCP собирает запрос по длине и CRC — склеенные и порезанные TCP-фрагменты, обёртки 261/262 байт, отказ FC08 и неизвестных функций (G6); остановка дожидается текущего обмена до закрытия UART и снятия аренды. Контракт `docs/contracts/gateway-transport.md`. Замаскированный или выключенный шлюз установщик не включает.
- Обновление, установщик и refresh держат `maintenance.lock` координатора: обновление отказывается, пока идёт операция или не завершено восстановление службы.

### Обновление и установка

- **Офлайн-пакет и интернет-обновление идут через root-контроллер** `sa02m-update-control` (одна строка sudoers, аргументы проверяются в контроллере): настоящее multipart-тело попадает в root-процесс, а не читается CGI (UPD-01/02); загрузка в `sa02m-update-download.service`, транзакции идемпотентны, отмена кооперативная (проверяется после резервной копии и перед остановкой служб), ошибка загрузки/запуска никогда не помечает успех. `incoming` и состояние обновления — только root; прежнее состояние, доступное `www-data`, при установке переносится в закрытый карантин `sa02m-update.untrusted-*` (загруженный ранее пакет нужно загрузить заново).
- **Старые платы: двухшаговый переход.** Текущий пакет требует раннер ≥ 1.0.7.5 и координатор; плата без них получает `E_BOOTSTRAP_REQUIRED` **до** записи файлов и обновляется полным `install.sh --refresh` (UPD-03). Небезопасная rsync-доставка удалена; матрица совместимости — `docs/contracts/web-update.md`.
- **`install.sh` / `--refresh` работают через обёртку** `scripts/install-maintenance.py`: сохраняет активность, автозапуск и маски веб-служб и всех потребителей UART, останавливает их на время установки (временные drop-in запрещают повторный запуск), после установки восстанавливает и проверяет nginx/fcgiwrap, `nginx -t`, страницу входа и JSON-отказ status CGI. Активная операция флашера (`poll_locked` из `/health`), незавершённое обновление или неизвестный владелец COM прерывают установку. После SIGKILL/перезагрузки — `python3 scripts/install-maintenance.py --recover`. Сброс к заводским использует тот же root-контроллер (подтверждение, авторизация и CSRF сохранены).
- Права всех `sudoers.d/sa02m-*` приводятся к 0440 root:root и при установке (`install.sh`, `--refresh`, `update-www-only.sh`), и при OTA — по префиксу имени, а не по списку: плата, обновлённая старым раннером (GitHub OTA 1.0.7.3), держала `sa02m-homekit` и `sa02m-homeconnect` с правами 0644, теряла права HomeKit/Home Connect и проваливала `visudo -c` в пост-проверках установщика (стенд 1.136).
- Раскладка одинакова для OTA, офлайн-пакета и установщика (`sa02m-update-control` в `/usr/local/libexec`, `sa02m-stacks-policy.sh` в `/usr/local/lib`, модуль и юнит координатора вместе); лишний `/usr/local/sbin/sa02m-stacks-policy` убирается. Проверка запуска из `sa02m-update-download.service` учитывается при расчёте «раннер жив» — перезагрузка посреди онлайн-обновления больше не разрешается по ложному `E_RUNNER_LOST`.
- **Аппаратный сторожевой таймер взведён на время перезагрузки** (`RebootWatchdogSec=16s` вместо `0`, `etc/systemd/sa02m-watchdog.conf` и все её копии в образе и установщике): перезагрузка, зависшая после остановки служб, теперь сама сбрасывает плату, а не висит до ручного сброса питания (стенд 1.136). systemd взводит таймер только на последнем шаге, когда все службы уже остановлены, поэтому медленная остановка служб его не задевает; 16 с — предел драйвера `sunxi-wdt`. Плата получает новое значение при следующей установке или прошивке образа; веб-панель не меняется.

### Сведения (панель состояния)

- Незавершённое тело ответа больше не останавливает очередь опроса: таймаут покрывает чтение тела, слоты очереди привязаны к поколению запроса (S1); у каждой части — возраст источника и TTL из CGI, устаревшие данные помечаются баннером с именами виджетов (S2); «активируется» не считается «работает», а автозапуск показывается отдельной строкой бейджа (S3/S6); ответ облака принимается только последний (S4); GET с `unauthorized` переводит на вход только после повторной проверки `auth_check.cgi` (S5). Контракт `docs/contracts/status-polling.md`.
- Порог «Данные устарели» для каждой части выводится из таблиц планировщика (период + ожидание очереди + собственный таймаут), а не из общей константы: на плате баннер больше не мигает при исправном опросе (найдено на стенде 1.136). Таймаут запроса `services` и `main` — 20 с (холодная сборка на A40i занимает до 14 с); баннер перерисовывается только при смене текста.
- Подпись службы «Логгер устройств» в «Управлении» сокращена до «Логгер» (не умещалась в строку).
- Проекция координатора в части `services` собирается чистым bash (без запуска Python на каждом опросе): две внешних программы на выдачу из кэша вместо семи (включая интерпретатор).
- Карточка датчика MTD вернулась в проверку вёрстки «Устройства»; подписи плиток не обрезаются при 1101 px.

### Проверка на плате и качество (для разработчиков)

- `scripts/dev/verify-release-on-board.sh` больше не может удалить сценарий оператора: проверка 9 работает в изолированном хранилище (`scripts/dev/test-board-verifier-safety.py`, строка реестра `board-verifier-safety`).
- Новые строки реестра: `port-coordinator`, `install-maintenance`, `update-control-boundaries`, `status-reliability`, `status-cache-metadata`, `status-coordinator-projection`, `status-reliability-browser`, `board-verifier-safety`; `covers` строк проверяется самотестом раннера; раннер читает итоги `unittest` и не засчитывает нечитаемое свидетельство. Строки, которым нужны `fcntl`/`flock`/AF_UNIX/Playwright, на Windows сообщают SKIP, а не FAIL (`.ai-dev/notes/quality-gate-environment.md`). Ленты `cgi-csrf-policy`, `install-atomic`, `web-auth-behaviour` переанкерены на новый путь обновления осознанно (причины — в заголовках проверок).

### Обновление веб

- Номер версии панели — **1.0.7.5**; кэш страницы сбрасывается новым `?v=1.0.7.5`.

## 1.0.7.4 - Запись звука с USB-микрофона по команде (октябрь 2026)

### Запись звука (новое)

- **Служба `sa02m-audio`** записывает по команде один ограниченный клип с USB-микрофона: WAV, 16 кГц, моно, по умолчанию 10 с, не больше 30 с. Команда — MQTT `/devices/sa02m-audio/controls/record/on` (`1` — длительность по умолчанию, `2`…`30` — секунды, `stop` — остановить); ответ — retained `last_status`, `last_file`, длительность, размер, пиковый уровень. Длительность больше максимума отвергается (`bad_command`), а не обрезается. Retained-команда не выполняется и очищается; одна запись за раз; не больше 60 записей в час.
- **Сценарии** записывают обычным действием `set sa02m-audio/record` (блок или `Hub.set`) — движок не менялся; реакция — триггер на `last_status` или `last_file`.
- **Носитель на выбор:** внутренняя память (по умолчанию, защищена правами) или USB/SD. Выбор съёмного носителя требует «Понимаю»: записи на нём может прочитать любой, у кого носитель в руках. Нет выбранного носителя, он только для чтения или полон — отказ с понятной причиной, без тихой записи в другое место; фантомный каталог `/media/usb` на внутренней памяти носителем не считается. Лимиты хранения (50 записей, 32 МБ, 24 ч) — на каждом носителе.
- **Отправка на ваш URL** (необязательно): каждый новый клип уходит HTTP POST (заголовки id, длительность, пик; токен Bearer — по желанию), три попытки за минуту; при неудаче файл остаётся. Адреса loopback и служебные запрещены (та же политика, что у сценариев). После успешной отправки запись по умолчанию удаляется.
- **Карточка «Запись звука»** в «Управление → Система»: включение, «Записать N с», список записей с прослушиванием, скачиванием, удалением, пиком и состоянием отправки, настройки носителя, лимитов, URL и токена (токен только записывается — панель его не показывает), последние события.
- **Аренда микрофона** `/run/lock/sa02m-mic.lock`: будущие потребители микрофона (светомузыка, распознавание) обязаны её брать.
- Ставится на **каждую** плату `install.sh` (`scripts/15-audio.sh`) и **выключена** по умолчанию; плата, обновлённая только через OTA, показывает «не установлено» до `install.sh --refresh`. Служба — от собственного непривилегированного пользователя (группа `audio`, не `www-data`), `ProtectSystem=strict`, доступ к своим файлам проверяется при установке и перед каждым стартом.
- Контракт `docs/contracts/audio-recorder.md`; модель угроз — новый актив S5 «звук помещения» и принятый Оператором риск съёмного носителя.

### MQTT

- **Порт 1884 (`mqttuser`) больше не может командовать рекордером:** в ACL добавлен `topic deny /devices/sa02m-audio/controls/+/on` внутри блока `mqttuser` (на mosquitto 2.0.18 `pattern deny` для такого пользователя не действует — проверено на стенде). Существующий ACL дополняется при установке, брокер перечитывает его без перезапуска. Сцена, собранная Оператором с записью, по-прежнему запускается своими триггерами.

### Ядро и драйвер микрофона

- **USB-микрофоны работают на обоих ядрах (SMP и RT):** в сборку добавлен драйвер класса USB Audio (`snd-usb-audio`); сборка падает, если опции или модули не на месте. Модуль загружается сам через udev при подключении — `sa02m-kernel-deploy.sh` теперь выполняет `depmod` после распаковки модулей. Проверено на стенде 1.135 после пересборки: микрофон Fifine определяется и пишет на обоих ядрах.
- `tools/buildroot/README.md`: исправлен порядок сборки двух ядер (RT-образ сохраняется до того, как сборка SMP его перезапишет).

### Обновление и резервная копия

- Конфиг, токен и записи рекордера — в списках «не разворачивать» OTA и офлайн-пакета; работающий рекордер перезапускается на новый код, выключенный не включается. Резервная копия панели ничего из рекордера не несёт.

### Решения

- `docs/decisions/speech-recognition.md`: распознавание речи на самой плате слишком медленно (в 2,7–3,3 раза медленнее реального времени); выбор между облаком и RK3588 остаётся за Оператором, запись по команде — общий первый шаг.

### Обновление веб

- Номер версии панели — **1.0.7.4**; кэш страницы сбрасывается новым `?v=1.0.7.4`.

### Качество (для разработчиков)

- Новые строки реестра: `py-unit-audio`, `audio-cgi`, `audio-trigger`, `js-unit-audio-card`, `mqtt-acl-audio`; расширены `py-unit-rules` (шов сценария), `daemon-least-privilege`, `daemon-access-effect`, `sudoers-pin-contract`, `cgi-csrf-policy`, `installer-order`, `update-conditional-restart`, `ui-layout`, `telemetry-device-id-contract`.

## 1.0.7.3 - Окно настроек датчика присутствия MTD (октябрь 2026)

### Устройства RS-485 (прошивальщик)

- **Датчик присутствия MTDx62-MB получил окно настроек** на шаблонном устройстве (дизайн 1.0.7.0 сохранён): вкладки «Настройки» (HR0–6 с диапазонами из шаблона, HR11), «Сеть» и «Сведения» (версии прошивки и радара, признак активной отправки; HR12/HR13 только чтение).
- Скан прошивальщика распознаёт датчик как `MTDx62-MB` (раньше — строка загрузчика МР-02м без подписи, с предложением прошивки).
- **Смена линии датчика** (адрес, скорость): только на чётность «N» — «O/E» отклоняются до любой записи (мост опрашивает без контроля чётности); скорость окно меняет, только если все остальные устройства моста на этом порту уже на этой скорости (правило проверяет окно, демон прошивальщика — нет). Запись идёт под арендой порта прошивальщиком, после записи датчик ищется на новой линии. Пока операция идёт, окно не закрывается, F5 спрашивает подтверждение.
- **Запись моста следует за датчиком**: после смены линии окно само правит одну подходящую запись в настройках моста (без перезапуска моста; несколько совпадений — отказ). Если правка не удалась — сообщение об ошибке с новым адресом и подсказка исправить запись на вкладке MQTT. Если регистр применится только после перезагрузки питания, баннер говорит, какая линия сейчас и какая будет после.
- Неожиданная ошибка проверки MTD при скане пишется в журнал прошивальщика, а не теряется молча.

### Яндекс Алиса

- Датчик MTDx62-MB автоматически появляется как датчик движения (`sensor.motion`): присутствие и освещённость. Устройства ДТВ не затронуты.

### Документация и контракты

- Новый контракт `docs/contracts/mtd-presence.md`; в шаблоне `config-mtdx62-mb.json` — диапазоны записи HR0–6; строка модели угроз о смене линии. Не проверено на оборудовании: прогулка по стенду 1.135 (COM3 @19200, адрес 20) не выполнялась.

### Обновление веб

- Номер версии панели — **1.0.7.3**; кэш страницы сбрасывается новым `?v=1.0.7.3`.

### Качество (для разработчиков)

- Новые гейты: `js-unit-flasher-mtd-window` (окно, перепривязка моста, наличие и порядок тегов скриптов — с учётом HTML-комментариев), тесты бэкенда MTD и паритет распознавания с мостом.

## 1.0.7.2 - Профиль установки без API, аудит 14.10, переигранные ветки (октябрь 2026)

### Установка и обновление

- **Плата без API для ИИ-агентов.** `install.sh --skip-module AGENT_API` записывает выбор в `/etc/sa02m_install_profile.conf` (root, только чтение другими); каждый следующий `install.sh --refresh` его соблюдает и снимает модуль с платы (код, службы, правила sudo для `www-data`; токены, записи root-доступа, программы в `/opt/sa02m-user`, журналы и учётная запись остаются — `--keep-module AGENT_API` возвращает всё обратно). Разовые флаги `SA02M_SKIP_*` работают как прежде. Контракт: `docs/contracts/install-profile.md`; рецепт — `docs/deployment.md` «Неполная установка».
- **Обновление уважает профиль.** Раннер OTA (GitHub и офлайн-пакет) не кладёт на плату файлы пропущенного модуля — включая правила sudo; счётчики «файлов всего/сделано» считают только то, что ставится. Профиль есть, а его обработчика нет — обновление отказывается применяться (`E_COMPAT`). Честное ограничение: обновление **до** 1.0.7.2 ставит старый раннер, поэтому фильтр впервые виден на следующем после 1.0.7.2 обновлении. `scripts/update-www-only.sh` и старый путь `sa02m-web-update-apply.sh` тоже пропускают файлы модуля.
- Карточка «API для ИИ-агентов» на плате без модуля пишет «Не установлен на этой плате» и скрывает форму.
- Профиль входит в резервную копию панели: восстановление возвращает файл, фильтр OTA действует сразу, снятие модуля — при следующем `install.sh --refresh`.

### Сведения (панель состояния)

- Проверка сервера страницы vPLC в части `services` больше не запускает внешних процессов на плате без vPLC: только «файл юнита установлен» и «сокет есть» (systemd удаляет каталог сокета при остановке юнита). Раньше — четыре процесса и обращение к dbus каждые ~45 с при открытой панели на каждой плате.

### Мост MQTT

- **СЭ-02м-3 / МР-02м на встроенных портах ≥ 57600:** чтение Modbus ограничено 24 регистрами (ответ помещается в 64-байтный буфер UART платы), длинные блоки читаются несколькими запросами под одной блокировкой порта; неудавшаяся часть — ошибка целиком, а не укороченный список. USB-адаптеры, Modbus TCP и линии ниже 57600 без изменений; ответы Fast Modbus и FC17 не ограничены (отдельная задача). Цена: линия COM4 занята примерно на 5 % дольше (оценка). Нераспознанный `/dev/COMx` ограничивается сразу (безопасно по умолчанию).
- **МР-02м, тип датчика AI** публикуется по регистру модуля, а не по YAML: 32 из 43 кодов читались как «устаревшие» (например, ±2 В показывались как °C). Вкладка MQTT показывает регистр тоже. Прошивка МР-02м ниже 1.0.9.1 не поддерживается (мост и раньше писал в неё новые коды).
- `counter: false` у DI МР-02м соблюдается: `di_N_count` и его meta не публикуются, блок счётчиков не читается, если все выключены.
- Подпись системного канала МР-02м с вкладки доходит до `meta/title`; у устройств, сохранённых с вкладки, `fw_updates` называется «Обновлений прошивки».
- **Шаблонные устройства:** ошибка чтения канала ставит `meta/error = r`; блочное чтение (включается в шаблоне; поставляемые шаблоны его не включают), проход останавливается только на молчащем устройстве, точка возобновления сохраняется при разбиении блока. Контракт `docs/contracts/template-device.md` §3/§5.

### MQTT (вкладка)

- Сканирование шины не подставляет «МР-02м» нераспознанному устройству: строка показывает «— тип —», «+ Добавить» выключена до выбора типа; «Добавить все» берёт только типизированные строки. Строка шлюза предлагает только типы, которые мост принимает через шлюз (Carel — нет). EN: «+ Add», «+ Add all (N)», «Device N».

### Устройства

- Длинные значения в плитках карточек («12.34 mg/m³», «780.5 mmHg», кВт·ч) подгоняются под плитку вместо обрезки; заголовки карточек в одну строку; EN «Energy» / «kWh». Гейт вёрстки получил поверхность «Устройства» (36 ячеек).

### Сценарии

- Нечисловые показания (NaN/Inf) из MQTT отбрасываются, ключ становится «неизвестен», ложного срабатывания на следующем числе нет; шаги движка защищены от падений; таймеры отменяются по владельцу (переживают переименование сценария); `Vars` строго числовые. Сценарий, переопределяющий `Vars`, больше не валит остальные сценарии того же события. Память предупреждений — 256 топиков (контракт `docs/contracts/cloud-scenarios.md`).

### Документация и контракты

- Стык страницы vPLC получил свой контракт `docs/contracts/vplc-page-seam.md` (был только черновик плана); модель угроз, гейт и реестр ссылаются на него. Копия плана в репозитории vPLC должна указывать на контракт.
- Модель угроз: строка о заводских паролях (опубликованы; сменить при вводе в эксплуатацию — README).
- Формулировка 1.0.7.1 про `nginx -t`: проверка выполняется на плате при установке **и при OTA**.

### Обновление веб

- Номер версии панели — **1.0.7.2**; кэш страницы сбрасывается новым `?v=1.0.7.2`.

### Качество (для разработчиков)

- Новые гейты: `status-vplc-probe`, `js-unit-vplc-nav`, `devices-tables-drift` (две сгенерированные копии таблиц устройств), `install-profile`, `js-unit-mqtt-scan-type`, `js-unit-mqtt-ai-type`, `path-mask-lib`; гейт `ui-layout` измеряет «Устройства». Тестовые стенды не трогают хост (маска PATH без CDPATH, песочницы для conf-merge и лаунчера). Защита ветки `main` распространена на администраторов, ветка перед слиянием должна быть актуальна.

## 1.0.7.1 - Цвет ленты в Алисе, страница vPLC, энергия СЭ-02м-3 (октябрь 2026)

### Меркурий (СПОДЭС)

- Свой клиент СПОДЭС в `opt/sa02m-spodes`: HDLC на отдельном COM (9600 8N1), тот же HDLC через шлюз в прозрачном режиме (порт 4001…4005 или 9502…9506) или TCP IEC 62056-47, порт 4059. Публичный клиент читает паспорт и мгновенные величины без ключей. Чтение и настройка — AES-GCM, набор 0. Отключение нагрузки — только роль «конфигуратор», с подтверждением на карточке. На одном COM со счётчиком Modbus быть не может. Контракт: `docs/contracts/spodes-mercury.md`.

### Яндекс Алиса

- Алиса видит цвет ленты: в discovery у `color_setting` уходит `color_model: rgb`. Цвет пишет регистр 434 (заливка «Статичный»), длина 4×16×16 ставится только после снижения яркости.
- Встроенная сирена платы не помечается недоступной, если телеметрия замолчала дольше 90 с: значение `beeper` держится, пока нет `/meta/error`. На 192.168.1.135 «Сирена стенд» — выключатель на `/devices/SA-02m/controls/beeper`.

### Обновление веб

- Номер версии панели — **1.0.7.1**. «Обновление веб» предлагает пакет только когда номер на сервере выше уже установленного.
- Кэш страницы сбрасывается новым `?v=1.0.7.1` у уже подключённых скриптов и стилей. У затронутых ассетов карточки API суффикс `&r=agentapi2`.

### API для ИИ-агентов

- Демон `sa02m-agent-api` (выключен, пока его не включат на карточке): REST `/api/v1`, OpenAPI, MCP `/mcp`. Токен в `X-SA02M-Token`, scope `read` / `control` / `config` / `admin`. Root — отдельный флажок после пароля root.
- Карточка «API для ИИ-агентов» выпускает токен и копирует конфиг MCP. Если в nginx нет маршрута `/api/v1`, карточка пишет об этом. Руководство: `docs/AI_AGENT_INTEGRATION.md`. Контракт: `docs/contracts/agent-api.md`.
- Чтение можно спросить GET с query (`/api/v1/rules/get?id=…`). Долгая операция сразу отдаёт `job_id`; результат — `GET /api/v1/jobs/<id>`. Неверные аргументы (нет `port` у `mqtt.scan`, пустая команда) отвечают ошибкой сразу, без задания. `"wait": true` и вызов через MCP отвечают синхронно.
- Сценарии (`rules.run` / `upsert` / `replace` / `delete` / `library`) доходят до движка. `mqtt.scan` требует `port`. Архив `backup.download` приходит в `body_b64`. Прошивальщик и история устройств ходят через служебную сессию демона.
- Программа в `/opt/sa02m-user/<имя>/start.sh` после `user.units.install` запускается (хелпер ставит группу и `+x`). Пароль root для флажка сверяется с `/etc/shadow` через `libcrypt`. На плате, обновлённой только по сети, `enable` сам создаёт пользователя `sa02m-user` и каталоги.
- GitHub-OTA рендерит site-файл nginx (порт и корень — из уже стоящего файла) и перезагружает nginx после `nginx -t`. Файл приезжает обновлением после раннера, который это умеет.
- Чтение RTC больше не начинает с `sudo -n i2cget`: прямой вызов от группы `i2c` идёт первым, поэтому отказ sudo не шлёт почту на каждый `config.cgi`.
- `sa02m-cloud-control`, `sa02m-alice-client` и `sa02m-alice-config` не крутятся в рестарте, если каталога `/opt/sa02m-alice` нет.
- `devices.history` принимает грамматику демона (`device_id`, `kind`, `metric`, `group`, `range`, `window_s`, `channel`; `device` — устаревший синоним), тело отдаётся целиком; новая операция `devices.summary` (scope `read`). Ответ больше 1 МиБ — явная ошибка `response_too_large`, не обрезанная строка.

### vPLC (стык со страницей установок)

- Страница vPLC открывается из панели по адресу `/vplc/` под той же авторизацией: nginx проверяет сессию на каждый запрос, cookie панели в сервер vPLC не уходит, `Set-Cookie` из него не принимается, префикс `/vplc` срезается, передаётся `X-Forwarded-Prefix: /vplc`. Сервер vPLC слушает unix-сокет `/run/vplc-plant-ui/ui.sock` (root:www-data 0660 в каталоге 0750) — порт 8088 панель не использует. Изменяющий запрос (не GET/HEAD) без заголовка `X-SA02M-CSRF` получает 403. Контракт блока закреплён гейтом `vplc-route-contract`; `nginx -t` выполняется на плате (установка и OTA).
- В меню панели появилась ссылка «vPLC ↗» (новая вкладка). Она видна, пока юнит `vplc-plant-ui.service` активен и сокет существует (поле `svc_vplc_ui` части `services` статуса).
- Раздел §9 плана `docs/plans/vplc-integration.md` фиксирует стык: один путь пуска/останова Carel (`unit_on/on`), признаки `meta/error`, список устройств, история и сводка через `/api/devices/history`, маркер единицы энергии, правило зеркала.

### Carel

- Новый контрол `alarm_reset` (тип `pushbutton`, только запись): публикация `/devices/<id>/controls/alarm_reset/on = 1` даёт импульс катушки сброса тревог (66 у c.pCOmini, 37 у uAria) длительностью 5 с; мост не держит линию между записями, значение не публикуется, «0» ничего не делает. Доступен и через `mqtt_set.cgi` (значение ровно `1`). Отпускание при остановке моста — по возможности (контракт §4).
- Пауза 0,8 с при пуске делается только после Ma18 c.pCOmini, как в окне прошивальщика; у uAria пуск стал быстрее.
- Ступень вентилятора uAria читается из младшего байта HR197 (как в окне); в окне прошивальщика «Сезон» uAria показывается по катушке 17 (ЗИМА/ЛЕТО), а режим HR34 — отдельной строкой «Режим сезона».
- На вкладке MQTT нижний предел `fan_supply`/`fan_exhaust` — 20 % (мост всё равно зажимал к 20). Шкала вентилятора и пределы уставки в карточке «Устройств» закреплены гейтом `js-unit-carel-card-ladder` против пакета карты.
- Контракт `docs/contracts/carel-ahu.md` сверен с кодом: правило FC17 для скана на вкладке MQTT, четыре потребителя пакета карты, `room_temp` только у c.pCOmini, карточка «Устройств» пишет (пуск, уставка, вентилятор), `sys_mode` по MQTT пишет только HR49.

### СЭ-02м-3

- Энергия в MQTT, на карточке и в архиве «Устройств», в Алисе и в сводке ₽ — в настоящих Вт·ч первичной цепи: мост пересчитывает единицы счётчика (1/320 Вт·ч на прошивке ≥ 1.0.7.4; старее — с коэффициентом ТТ из прибора) и после первой публикации всех групп энергии в Вт·ч ставит маркер `/devices/<id>/meta/energy_unit = Wh`. До этого значения были в 320 раз больше. Прошивка СЭ-02м-3 с 1.0.7.11 сама выдаёт 580–647 в целых Вт·ч — мост их не пересчитывает; **порядок внедрения на плате: сначала веб ≥ 1.0.7.1, потом прошивка СЭ 1.0.7.11** (старый мост отдал бы Вт·ч без маркера, и клиент по правилу «нет маркера — делить на 320» занизил бы энергию). Архив, накопленный до обновления, остаётся как был (разрыв ряда); сводка за период считает сумму шагов через разрыв. Контракт: `docs/contracts/ce-energy-mqtt.md`.
- Ток выше 32,767 А больше не публикуется отрицательным; выше 65,5 А мост и окно прошивальщика читают регистры 514–517 (прошивка ≥ 1.0.7.5).
- Полные meta у всех контролов: `power_total` получил `units` и `readonly` (лишний `total` больше не публикуется; старые retained-топики `controls/total/meta/*` на брокере удаляются вручную), `readonly` у всех датчиков, единицы у линейных напряжений, тока нейтрали и аптайма; meta не публикуется для выключенных каналов.
- При потере связи с измерительным чипом (нули по всему блоку, счётчик циклов 686 стоит) измерительные контролы получают `meta/error = r`, нули не публикуются; при восстановлении флаг снимается.
- Мост при старте снимает устаревшие `meta/error`, оставленные прошлым процессом, у всех своих устройств (и у МР-02м с поздней инициализацией).
- Архив энергии хранит шаг 1 Вт·ч (три знака кВт·ч) — часовые столбцы при малой нагрузке больше не нулевые; то же для Меркурия.
- Окно прибора: запись коэффициентов ТТ отклоняется на прошивке ниже 1.0.7.5 (там она перезагружала счётчик); после записи проверяется сохранение в EEPROM (регистр 65519); запасное значение 4000, а не 1000. На вкладке MQTT исправлена подсказка о коэффициенте ТТ (4000 = ТТ 80 А, справочно), переключатель линейных напряжений теперь управляет `line_voltages`, период опроса мощности по умолчанию 5 с.

### Устройства (история)

- Контракт API истории `docs/contracts/devices-history-api.md`: маршруты, группы `climate|energy|ahu|mtd`, `kind=carel` без префикса, сводка, экспорт (`format=`), авторизация — закреплён тестом. Тариф `kwh_rub` — конечное число 0…1 000 000 (значение из окружения с той же проверкой, иначе 10,50), иначе 400; экспорт без `metric`/`group` — 400; в JSON не уходят NaN; заголовок группы `mtd` в экспорте.

### Панель и гейты

- Гейт вёрстки `ui-layout` измеряет все подстраницы «Управления» (раньше — только «Система»); контраст активного пункта подменю в светлой теме 2,90 → 5,68:1; форма «Умный дом» снова помещается в панель с запасом; чекбоксы в формах прошивальщика не растягиваются на всю строку.
- Смоук-тесты карточек «Облако», «Умный дом», Home Connect снова рабочие (с 1.0.7.0 они не выбирали подвкладку).

### Документация

- `docs/MQTT_TOPICS.md`: P/Q/S СЭ-02м-3 — целые Вт/вар/ВА; какие meta публикуются; смысл `ct_ratio_x1000`; период опроса; Carel: id `carel-tcp-…`, опрос 2 с (10 с — такт архива). `docs/MPLC4_MQTT.md`: у суммарной мощности СЭ-02м-3 30524 — младшее слово, 30525 — старшее, масштаб ×1 Вт. README: предупреждение о двух портах СЭ-02м-3 — только для прошивки ниже 1.0.7.6; Carel опрашивается и по Modbus TCP. `docs/threat-model.md`: страница vPLC.

## 1.0.7.0 - События СЭ-02м-3 по Fast Modbus, защита сценариев, иконки карточек (сентябрь 2026)

- На «Управление → Службы» список служб виден сразу: имена и последний статус, либо «…», если статуса ещё не было. Ответ платы подставляет «Активен», «Неактивен» или «не отвечает» в ту же строку. Сбой опроса список не стирает. Опрос HomeKit, Home Connect и остальных подвкладок по-прежнему не стартует вместе со службами.

- В карточке порта шлюза (COM1–COM5) из списка режима убран «Отключён»: порт выключается тумблером «Включить порт». Если в конфиге режим был disabled, тумблер остаётся выключенным, в списке показывается Modbus TCP, на плату это не пишется до «Сохранить». Смена режима подставляет TCP-порт: Modbus TCP — 502…506, прозрачный и RTU over TCP — 4001…4005.

- Вкладка «Управление» открывается подвкладками, как шлюз: «Система», «Облако», «Умный дом», «Службы», «Обновление». Опрос HomeKit, Home Connect и Алисы запускается только на своей подвкладке. Если ответ карточки не пришёл, уже показанный статус остаётся; служба не подменяется фразой «Нет ответа от платы».

- На карточке Carel число уставки того же размера, что «Обратка» и остальные показания. Знак °C, сезон и кнопки «+» и «−» без изменений.

- В карточке порта шлюза RS-485 (COM1–COM5) подпись стоит у своего поля, подсказка — сразу под ним. Скрытые TCP-порт, Fast Modbus и предупреждение о доступе больше не оставляют пустую полосу. Три колонки стоят в один ряд. Значения полей не менялись.

- В полях настроек значения стоят по центру: часовой пояс и дата/время (включая подсказку «Оставьте пустым, чтобы не менять время»), IP, маска, шлюз и DNS у Ethernet № 1 и № 2, а также такие же поля на «Управлении», шлюзе RS-485 и в параметрах поиска. Кнопки не сдвинуты.

- На вкладке «Устройства RS-485» в блоке «Прошивка выбранных устройств» убрана подсказка «Выберите файл прошивки из списка или загрузите .fw вручную». Список прошивок и кнопки «Скачать» и «Выбрать» на месте.

- На вкладке «Устройства» подпись «Архив: eMMC» (или USB, SD, файл — куда пишется архив) стоит справа от заголовка «Устройства», в одной с ним строке.

- В «Журнале событий» ответ на «Очистить» пишется в той же строке, в свободном месте слева от кнопки. Кнопка остаётся справа в шапке журнала. Остальные всплывающие сообщения по-прежнему справа сверху окна.

- На карточке Carel видна только уставка активного сезона: зимой зимняя, летом летняя. У c.pCO сезон — катушка 67, у uAria — катушка 17 (0 «ЗИМА» голубым, 1 «ЛЕТО» жёлтым). Снежинка и солнце у числа убраны. Кнопки «+» и «−» круглые, знак по центру. Слово «Сезон» на месте.

- В окне входа подписи «Логин» и «Пароль» и текст в этих полях (подсказка и введённое значение) выровнены по центру.

- На вкладке «Сведения» виджет «Службы» показывает до шести работающих служб: mosquitto, MQTT мост, MPLC4, Яндекс Алиса, Стенд API и логгер устройств. Строка появляется только если процесс службы запущен; пустых строк нет.

- На карточке MTD262-MB правка задержки выключения и остальных уставок больше не сбрасывается сразу на прежнее число. Запись уходит при выходе из поля и по Enter, браузер эту фиксацию не отменяет. Пока регистр не ответил тем же числом, опрос старый снимок в поле не ставит. Десятичная запятая («6,00», «0,60», «0,10») принимается.

- На карточке MTD262-MB уставка, записанная с поля, остаётся на экране, пока опрос не подтвердит то же значение с регистра. Старый снимок MQTT больше не затирает только что введённое число.

- У Carel uAria параметр «Сезон» берёт катушку 17 «Нагрев/охлаждение»: 0 — «ЗИМА», 1 — «ЛЕТО». У c.pCO по-прежнему катушка 67.

- Параметр «Сезон» на карточке Carel показывает слово: «ЗИМА» голубым или «ЛЕТО» жёлтым. Снежинки и солнца в этом параметре нет.

- На вкладке MQTT у Carel (c.pCOmini и uAria) в каналах видны параметры, которые публикует мост: пуск, состояние, температуры, уставки, сезон c.pCO, вентилятор, насос и тревоги. Пуск, уставки и скорость вентилятора пишутся сразу, без «Сохранить и применить».

- На карточке Carel параметр «Сезон» стоит так же, как «Приток» и «Клапан»: значение — снежинка или солнце. У c.pCO это катушка 67 (0 зима / 1 лето), которую мост уже читал. У uAria такого флага нет, там прочерк. Иконки в уставках без окраски и без нажатия. Метки слева от «Приток» больше нет.

- На «Устройствах» карточки Carel стоят в одной строке с СЭ-02м и тянутся на общую высоту. Если счётчика нет, свободные места строки занимают самые наполненные виджеты. Снежинка и солнце у уставок только показывают зиму и лето и на нажатие не отвечают. Текущий сезон — такая же метка слева от «Приток».

- На вкладке MQTT бейдж брокера следует за процессом: запущенный mosquitto показывает «Работает», даже если unit не в автозапуске. «Отключен» — только когда брокер не запущен. Если не слушает один из портов, бейдж пишет «1883 не слушает» или «1884 не слушает».

- Подключение с ПК (хост, порт 1884, логин, пароль, топик `/devices/#`) стоит в верхнем блоке статуса брокера. Отдельной карточки «Подключение MQTT с ПК» ниже нет.

- В блоке «Журнал событий» на «Устройствах» справа вверху кнопка «Очистить». Она удаляет записи журнала. Графики мощности, энергии и показаний датчиков не затрагиваются.

- На карточке Carel уставки зимы и лета стоят в шестой плитке сетки. Сезон — снежинка (голубая обводка, когда выбран) и солнце (жёлтая обводка); без выбора обводки нет. В одной строке слева «График», справа узкая кнопка «ВКЛЮЧЕНА» / «ВЫКЛЮЧЕНА»: подсветка только у включённой.

- На карточке MTD262-MB сразу видны шесть параметров: присутствие («да»/«нет»), освещённость, дистанция до цели, дальность обнаружения, задержка выключения и зона экранирования. Остальные уставки открываются нажатием на карточку и скрываются повторным. «Состояние» не показывается. График открывает кнопка «График».

- На карточке Carel во «Устройствах» управление как в умном доме: вкл/выкл, уставка и летняя уставка шагом 0,5 °C, скорость вентилятора четырьмя ступенями. Команда уходит сразу, без отдельного сохранения. График открывается кнопкой «График» и по умолчанию закрыт. У MTD262-MB график тоже за этой кнопкой; показания и уставки на карточке остаются.

- С карточки MTD262-MB и из списка каналов MQTT убрано «Состояние» (код самопроверки input 3). Присутствие на карточке и в строке MQTT пишется «да» или «нет». Опрос регистра для опознания датчика не снят.

- График мощности и энергии СЭ за 7 и 30 дней читает готовые сутки (за 24 ч — часы), а не сырую серию из тысячи точек. Мощность — среднее ватт за корзину, энергия — прирост счётчика кВт·ч.

- Карточка MTD262-MB на «Устройствах» показывает все 11 каналов шаблона. Освещённость, дистанция и присутствие пишутся в историю линиями. Состояние — код самопроверки 0…6 текстом «самопроверка N» (отдельных имён кодов в шаблоне нет). Задержка выключения видна в секундах и пишется с карточки.

- На телефоне в портрете кнопки диапазона «с нач. мес.» и «за месяц» скрыты: подписи не помещались и шли в две строки. Остальные диапазоны на месте; альбом и рабочий стол без изменений.

- Датчик присутствия MTD262-MB (COM3, адрес 20): во вкладке MQTT шаблон показывает каналы, на «Устройствах» есть карточка с живыми присутствием, освещённостью, дистанцией и дальностью обнаружения.

- В группе «Системные» подпись, имя топика и значение помещаются в карточку целиком, без горизонтальной полосы прокрутки.

### MQTT — топик в строке статуса

- В строке статуса брокера, рядом с состоянием, показан топик `/devices/#`. Кнопка «Сохранить и применить» больше не получает звёздочку при несохранённых правках.

### MQTT — монитор топиков

- Заголовок «Монитор топиков», список устройств и кнопки стоят в одной строке над окном лога, у правого края этой строки. Карточка по ширине содержимого, лог не выше 240px и прокручивается.

### MQTT — тип датчика на аналоговом входе

- Тип датчика на аналоговом входе меняется сразу в списке. «Сохранить и применить» для этого не нужно, мост не перезапускается. Код, включая «Выключен», пишется в тот же регистр, что и при старте; для термопары и трёхпроводного термосопротивления вторая нога меняется вместе с первой. Выбор остаётся в конфигурации.
- Смена типа датчика на входе МР-02м записывается в модуль. Раньше мост оставлял код, который уже лежал в регистре, и показание не переходило на новую шкалу.

### MQTT — датчик присутствия MTD262-MB

- Во вкладке MQTT появился шаблон **MTD262-MB / MTD062-MB** и сканер узнаёт его: адрес в регистре 7 совпадает с адресом на шине, в регистре 8 — скорость из списка датчика, регистр 9 — чётность. Датчик на уже занятом порту берёт скорость этого порта и остаётся на 8N1. На стенде это COM3, адрес 20, 19200.

### Устройства — графики СЭ-02м-3

- **Мощность и энергия СЭ-02м-3 на графике истории рисуются столбцами.** Мощность — среднее за интервал, энергия — расход за тот же интервал (5 мин на 1 ч, 15 мин на 6 ч, 1 ч на 24 ч, сутки на 7/30 дней и месячные диапазоны). Остальные метрики остаются линиями. Имя ряда в легенде скрывает и показывает его; последний видимый ряд не скрывается.

### MQTT — датчик движения ДТВ

- Во вкладке MQTT у ДТВ появились каналы **Дистанция покоя** и **Дистанция обнаружения** (регистры LD2412, которые мост уже публикует). Новый ДТВ, добавленный из панели, включает их в опрос; раньше явный список каналов их отбрасывал и автоопределение моста не запускалось.

### Яндекс Алиса — светильник и штора

- В форме «Умный дом» появились заготовки **Светильник** (включение, яркость 0…255, цвет RGB) и **Штора** (включение и положение 0…100 %). Белый канал ленты и датчик температуры в заготовку не входят: это не цветовая температура. Два обратных выхода шторы в одно включение не склеиваются — привязывается одна команда сценария. Клапан берёт те же строки, тип меняется на «Клапан».
- Команда цвета уходит в MQTT как `#RRGGBB`. Раньше уходило десятичное число, и лента такую запись не принимала. Цветовая температура принимается только целым числом от 2700 до 6500 К.
- По «Обновить список устройств» шлюз по-прежнему отвечает из кеша и дополнительно шлёт один снимок уже известных значений. Сохранённые при подписке сообщения по-прежнему не считаются живым изменением. «Отвязать» не стирает список устройств и не выключает клиент.

Пакетный выпуск: три доработки, каждая прошла свою проверку и стенд, плюс одна общая проверка пакета.

### Мост MQTT — имена модулей из библиотеки `devices`

- Рядом с мостом и ростером RS-485 лежит копия сгенерированной таблицы
  `devices_tables.py` из библиотеки драйверов `CYNTRON-git/devices`
  (`scripts/14-cyntron-devices.sh`, только копирование). Используются её
  алиасы: устаревшее буквенное написание типа (`AO6AI6`, `DO4DI6`) в имени
  устройства из YAML или в сигнатуре EEPROM при скане приводится к
  принятому `6AI6AO`/`4DO6DI`. Имена на брокере (`module_type`, `meta/name`)
  и поле `model` ростера для существующих устройств не меняются; без копии
  поведение прежнее. План интеграции vPLC: `docs/plans/vplc-integration.md`.

### Мост MQTT — события СЭ-02м-3 по Fast Modbus

- **События СЭ-02м-3 (напряжения, токи) снова приходят мгновенно, а не раз в
  опрос.** Мост читает версию прошивки счётчика и выбирает провод событий по
  ней: с прошивки 1.0.6.12 — контракт Wiren Board с проверкой ответной маски
  (ответ без нужных битов не считается принятым), старее — прежний; при
  неизвестной версии команда не шлётся вовсе (раньше это клинило счётчик).
- **Помеха двух портов исправлена с прошивки СЭ-02м-3 1.0.7.6**; для неё мост
  сразу выключает события мощности (518..546), которые та прошивка включает по
  умолчанию, — иначе они засоряли линию.
- Контракт: `docs/contracts/fmb-event-wire.md`.

### Сценарии («Умный дом», облако)

- **Сценарий больше не сохраняется «выпотрошенным».** Если после проверки от
  триггеров или действий не осталось ничего, сохранение отклоняется с
  перечнем, что и почему отброшено (`invalid_elements`); частично верный
  список сохраняется, а отброшенное перечисляется в ответе, чтобы облако
  могло предупредить. Действие на устройство или свойство, которого нет в
  документе устройств, отбрасывается как `unknown_target` — сценарий не может
  «управлять» датчиком.
- **Яркость и уставка больше не путаются.** У устройства с двумя параметрами
  одного вида (у Carel — скорость вентилятора и уставка) действие хранит
  `instance` и попадает точно в свой параметр; неоднозначная команда без
  `instance` не публикуется и пишется в `last_error` — никогда не угадывается.
- **Кнопка «включить/выключить» в облаке не стирает сценарий.** Частичное
  сохранение (только имя/включён/порядок) сохраняет остальное — причина пустого
  сценария после переключения.
- **Условия хранятся ровно одним списком.** Пустой соседний список не
  превращает условие в «всегда»; лишний ключ или оба заполненных списка
  («все» и «любое») — отказ с причиной (`not_list`, `all_and_any`).
- **Числа и параметры.** «Истина» в числовом поле не считается единицей;
  огромные числа и «не-число» не попадают в хранилище и в ответ; параметры
  сценария ограничены 4096 байтами — превышение больше не молчит, а
  отмечается в ответе (`too_large`); время последнего запуска хранит только
  плата, присланное клиентом игнорируется.
- **Свет-выключатель**: фиксируемый выключатель (тумблер) ставит свет в своё
  положение (1 → включить с прежней яркостью, 0 → выключить), кнопка
  по-прежнему переключает.
- Триггер «солнце» хранит свои широту/долготу/дни; свойства датчиков (float/
  event) есть в индексе, и триггеры по ним больше не падают на «сырые» топики.
- Контракт: `docs/contracts/cloud-scenarios.md` (§«Проверка при сохранении»).

### Устройства — карточки

- **Иконки карточек говорят, что за прибор:** установка Carel — вентилятор
  (тот же, что в «Умном доме»), ДТВ — термометр, датчик присутствия — человек
  с волнами радара; СЭ (молния) и МР (аналоговый сигнал) без изменений.

### Apple HomeKit

- **Плата может появиться в приложении Apple «Дом».** Необязательная служба
  `sa02m-homekit` (не в заводском образе) показывает в локальной сети
  устройства «Умного дома», которые вы сами отметили: реле, розетки, лампы,
  датчики, кнопки, термостат (уставка) и отмеченные сцены. По умолчанию в
  «Дом» не попадает ничего. Мост не сертифицирован Apple — при добавлении
  iPhone предупредит «Несертифицированный аксессуар».
- Карточка «Apple HomeKit»: включение, выбор порта Ethernet и номера порта,
  код сопряжения, список устройств. На карточке устройства — «Показывать в
  HomeKit»; в «Умном доме» — «Сцены в HomeKit».
- Установка: `install.sh --refresh --with-homekit`. Уже установленный мост
  обновляется обычным `--refresh`. Обновление только через «Обновление веб»
  модуль не ставит.
- Руководство: `docs/HOMEKIT_INTEGRATION.md`.

### BSH Home Connect

- **Состояние приборов Bosch, Siemens, Neff и Gaggenau на локальном MQTT.**
  Необязательная служба `sa02m-homeconnect` читает облако Home Connect и
  публикует приборы как `hc-…`. Только чтение: плата программы не запускает
  и не останавливает.
- Нужны интернет и свой Client ID. С российского IP облако BSH на стенде
  2026-09-28 не ответило — это записано в руководстве, не как «работает».
- Установка: `install.sh --refresh --with-homeconnect`. Уже установленный
  клиент обновляется обычным `--refresh`.
- Руководство: `docs/HOME_CONNECT_INTEGRATION.md`.

### Телеметрия

- **Общий файл блокировки шины PCA9536 создаётся при загрузке** из
  `etc/tmpfiles.d/sa02m-i2c-lock.conf` (0666, root:www-data) и доезжает
  обновлением, а не только полной установкой. Права 0666 оставлены: и root,
  и панель должны брать эту блокировку.
- Если сузить файл «одна копия службы» не удалось, в журнале одна строка
  предупреждения, и служба продолжает работу. 

## 1.0.6.68 - Телеметрия платы: одна копия, подтверждённые команды (сентябрь 2026)

### MQTT и телеметрия

- **Безопасность: файл блокировки шины расширителя.** Служба телеметрии (работает от root) больше не
  проходит по символьной ссылке, подложенной в `/run/lock` вместо файла блокировки шины: с 1.0.6.42
  такая ссылка позволяла другому пользователю платы заставить службу создать файл с правами на запись
  для всех по выбранному им пути. Новая блокировка «одна копия службы» тоже использует только
  собственный обычный файл службы.
- **Телеметрия больше не выбивает сама себя с брокера.** На плате теперь
  может работать только одна копия службы телеметрии: вторая (например,
  запущенная вручную) сразу завершается с понятной строкой в журнале, а
  служба сама поднимется в течение 10 с, как только лишняя копия исчезнет.
  Если имя клиента `SA-02m-telemetry` занял посторонний клиент, после трёх
  коротких подключений подряд в журнале появляется предупреждение с этим
  именем, а повторные подключения идут раз в 10 с вместо раза в секунду.
  Перезапуск брокера по-прежнему стоит одного переподключения.
- **Команда на выход, пищалку и светодиод считается выполненной только после
  контрольного чтения регистра**, как в веб-панели. Если бит не сдвинулся,
  в журнале — отказ, и состояние не публикуется; измеренное значение
  появится при ближайшем опросе (до 30 с).
- **Тайм-аут обращения к I2C берётся из `/etc/sa02m_hw.conf`**
  (`SA02M_I2C_TIMEOUT_SEC`), как в веб-панели, а не зашит в код; значение
  видно в журнале при старте службы. Неразбираемое или нулевое значение —
  отказ с записью в журнал, а не ожидание без ограничения.
- **Облачный «бип» больше не ломает кнопку «Бипер» в панели.** Если на
  плате нет каталога `/run/sa02m-hw-override`, служба телеметрии больше не
  создаёт его от root (из-за этого панель не могла записать в него своё
  перекрытие), а пишет отказ в журнал. Касается плат, полностью
  установленных до 1.0.5.64 и с тех пор не переустановленных: первый бип из
  панели создаёт каталог правильно, после этого облачный бип тоже работает.

## 1.0.6.67 - «Проверить связь» при добавлении устройства по Modbus TCP (сентябрь 2026)

### Панель

- **Кнопка «Проверить связь» в окне «Добавить устройство»** (подключение
  «Ethernet (Modbus TCP)»). Плата за пару секунд подключается к указанному
  адресу и порту, посылает один запрос только на чтение и сразу пишет
  результат: устройство отвечает; хост отвечает, но устройство с этим
  адресом Modbus молчит; порт открыт, но это не Modbus TCP; соединение
  отклонено; нет ответа; нет маршрута; это адрес самой платы. Раньше
  ошибка в IP, порте или номере устройства обнаруживалась только после
  «Сохранить и применить» и чтения журнала. Проверка ничего не пишет в
  устройство, не проверяет шаблон и карту регистров и не мешает добавить
  выключенное устройство.
- Проба ходит только туда, куда пошёл бы мост при сохранении (те же
  запреты адресов), одна одновременно на плату, только с входом в панель
  и защитным токеном.

### Мост MQTT

- Если несколько устройств на одном адресе `host:порт` заданы с разными
  таймаутами, мост пишет в журнал одно предупреждение: используется
  таймаут первого устройства.

## 1.0.6.66 - Алиса и облако не глохнут после перезапуска брокера MQTT (сентябрь 2026)

### Умный дом (Яндекс Алиса, облако)

- **Клиенты Алисы и облака переподписываются после перезапуска брокера.**
  Раньше перезапуск mosquitto (обновление, перезагрузка брокера, сбой)
  оставлял клиент «глухим»: команды из приложения ещё уходили, но новые
  состояния устройств больше не приходили, а статус оставался
  «подключено». Теперь после восстановления связи клиент заново
  подписывается на все свои темы, обновляет кэш из сохранённых значений
  без ложных «изменений» и один раз отправляет в облако свежий снимок —
  после собственной паузы, а не сразу.
- **Пока брокер недоступен, команда не подтверждается ложно.** Команда из
  приложения, которую не удалось опубликовать, получает ответ
  «устройство недоступно», а не «выполнено».
- **Статус подключения честный.** В файле статуса клиента появились
  `mqtt_connected` и `mqtt_reconnects`; состояние связи с облаком не
  подменяется связью с брокером.

Проверено на стенде 1.135: после `systemctl restart mosquitto` оба клиента
переподписались примерно за секунду (77 и 115 тем); в приложении «Дом с
Алисой» переключение из приложения и из панели доходит в обе стороны.

## 1.0.6.65 - Защита от подделки запросов у прошивальщика и «Устройств», API «Устройств» только через сокет (сентябрь 2026)

### Безопасность

- **Прошивальщик и «Устройства» проверяют защитный токен сессии.** Раньше
  эти две службы платы принимали изменяющие запросы (прошивка, освобождение
  портов RS-485, добавление и удаление карточек) по одной cookie сессии —
  страница с другого сайта или с того же адреса на другом порту могла
  отправить их от имени открытой сессии. Теперь каждый такой запрос несёт
  токен `X-SA02M-CSRF`, как CGI панели; без него служба отвечает той же
  ошибкой «защиты сессии», на которую панель уже умеет реагировать.
- **API «Устройств» больше не слушает сетевой порт.** Служба
  `sa02m-devices-api` отвечает только через локальный сокет
  `/run/sa02m-devices/api.sock`, доступный веб-серверу; порт 127.0.0.1:8765,
  к которому мог обратиться любой процесс на плате в обход входа в панель,
  закрыт. Плата, обновлённая только через OTA без нового файла nginx,
  сохраняет старый путь до полной установки.

### Стенд

- На стенде с собственным API «Устройств» (HardPy) его gunicorn переводится
  на тот же сокет по инструкции `docs/bench-board-target-state.md` §10 —
  сразу после установки этой версии, иначе вкладка «Устройства» ответит 502.

## 1.0.6.63 - Загрузка файлов переживает обновление защиты сессии (сентябрь 2026)

### Панель

- **Загрузка пакета обновления и проекта MPLC больше не обрывается на
  «ошибке защиты сессии».** Если сервер отклонил загрузку из-за устаревшего
  защитного токена, панель теперь, как и остальные запросы, один раз
  обновляет токен и повторяет загрузку. Раньше загрузка файла
  заканчивалась ошибкой, и её приходилось запускать заново.
- **Одно сообщение вместо двух.** Если прокси перед панелью срезает токен,
  появляется одно сообщение о прокси, без второго «Ошибка развёртывания
  проекта». Остальные ошибки развёртывания MPLC показывают своё сообщение,
  как раньше.

## 1.0.6.62 - Второе «Применить» не перезаписывает идущее обновление (сентябрь 2026)

### Обновление веб

- **Идущее обновление больше нельзя перебить повторным «Применить».**
  Раньше второе нажатие во время установки (или из второй вкладки)
  запускало ещё одну установку поверх первой, если первая была на одной из
  стадий, которые проверка не знала, или ещё скачивала пакет. Вторая
  установка заменяла описание первой, и при сбое питания откат мог не
  вернуть уже разложенные файлы. Теперь, пока идёт обновление, повторный
  запуск отклоняется на любой его стадии — и до скачивания пакета, и ещё
  раз перед записью. Если прежняя установка оборвалась и больше не
  выполняется, повторный запуск по-прежнему разрешён: это способ её
  восстановить.

### Подключение

- **Оба порта RS-485 одного СЭ-02м-3 работают на одной скорости**
  (регистры 110–112). Подключать их к линиям с разной скоростью нельзя;
  добавлено в README рядом с предупреждением из 1.0.6.61.

## 1.0.6.61 - Режим вентилятора MP-02, найдена причина помех на линии COM3 (сентябрь 2026)

### Мост Modbus → MQTT

- **Шаблон ПЛК MP-02 (`mp02-ahu`): режим вентилятора.** Новый канал
  `fan_mode` (регистр 193 окна оператора): 0 — авто, 1 — ручной. Нужна
  прошивка MP-02 от 2026-09-28 или новее; на старой прошивке канал читается
  как 0, а запись отвергается (`/meta/error` = w). Всего 24 канала.

### Подключение

- **Не подключайте оба порта RS-485 одного СЭ-02м-3 к линиям одной платы.**
  На стенде 1.135 выяснилось: пока счётчик отвечает по одному порту, второй
  порт даёт помехи на свою линию, и у всех устройств на ней теряется до
  половины ответов. Это и было причиной «обрывов ответов» Carel и модулей на
  COM3 с сентября; после отключения второго порта ошибок на линии нет.
  Предупреждение добавлено в README, дефект передан команде прошивки
  СЭ-02м-3.

## 1.0.6.60 - Атомарная установка Node-RED, честный откат обновления после сбоя питания (сентябрь 2026)

### Обновление веб

- **Откат по архиву больше не ставит обрезанный файл.** Если после сбоя
  питания откат идёт по резервному архиву, каждый файл возвращается целиком
  (временный файл → сброс на диск → замена), с правами и владельцем из
  архива. Если архив не читается до конца, из него не восстанавливается
  ничего: без проверенной контрольной суммы ни одному извлечённому файлу
  нельзя верить. Такой откат, как и отсутствие архива, заканчивается ошибкой
  «rollback incomplete (…)», а не «откачено». Раньше один неудачный файл
  обрывал откат целиком, а повреждённый архив мог положить поверх рабочего
  файла его обрезанную копию.
- **Резервный архив записывается на диск до начала обновления.** Если
  записать его не удаётся, обновление останавливается до того, как тронут
  хоть один файл.
- Если питание пропадёт во время установки самой 1.0.6.60, откатом займётся
  ещё прежняя программа обновления — оговорка записана в
  `docs/deployment.md`.

### Службы

- **Node-RED из панели ставится атомарно.** Файл службы
  `nodered.service` записывается целиком или не записывается вовсе. Раньше
  обрыв питания во время записи мог оставить пустой файл, и система считала
  бы службу выключенной навсегда.

### Разработка

- `scripts/sync-app-version.py` больше не пишет переводы строк Windows (CRLF)
  при запуске на Windows.

## 1.0.6.58 - Алиса без мигания «Шлюз недоступен», фазы счётчика сохраняются, доработки по аудиту (сентябрь 2026)

### Яндекс Алиса

- **«Шлюз недоступен» больше не мигает.** Карточка «Яндекс Алиса» считает
  шлюз доступным, пока клиент на плате держит соединение с ним; иначе шлюз
  проверяется в фоне — после успеха раз в минуту, после неудачи каждые
  15 с, — и после успешной проверки одна случайная неудача не переключает
  значок: нужны две подряд. Пока свежей проверки нет, значок показывает
  «Проверяется». Раньше каждый опрос состояния заново
  проверял шлюз, и одна медленная проверка на пару секунд давала
  «недоступен».
- **Ссылка «Умный дом»** — без стрелки после названия.
- **Фазы анализатора сети сохраняются.** Устройства «Фаза А/В/С»
  (CE-02m-3) с частотой сети больше не отвергаются при повторном
  сохранении («invalid float property instance»): частота принимается как
  значение только для облака — в Яндекс она не передаётся, на странице
  облака видна.

### Прошивка модулей (flasher)

- Загрузка файла прошивки разбирается без устаревшего модуля Python `cgi`
  (удалён в Python 3.13) — поведение то же; два файла в одном запросе
  теперь дают понятную ошибку вместо ошибки сервера.

### Обновление веб

- Обновление через GitHub принимает на плату только два модуля MPLC в
  `/opt/mplc4/` — все четыре списка разрешённых путей теперь совпадают и
  сверяются проверкой.

### Документация и проверки

- Результат проверки MP-02 на оборудовании записан в контракт Modbus TCP
  (§9) и в раздел 1.0.6.56.
- Проверки качества: пропуск строки показывается как пропуск, а не как
  успех; правка контрактов обновления веб и облачного прокси перезапускает
  все проверки, которые на них ссылаются; политика журнала на диске
  проверяется в репозитории.
- Разбор сбоя стенда 1.136 переведён на русский и перенесён в `docs/bugs/`.

## 1.0.6.56 - Modbus TCP в мосте: MP-02 и Carel по Ethernet (сентябрь 2026)

### Мост Modbus → MQTT

- **Устройства по сети.** Устройство по шаблону (например, ПЛК MP-02 с
  шаблоном `mp02-ahu`) и контроллер Carel теперь можно опрашивать не только
  по RS-485, но и по Modbus TCP через Ethernet: в настройке устройства —
  `transport: tcp`, IP-адрес, порт (502) и адрес устройства (1…255). Топики
  MQTT, признак «не в сети» и его снятие — те же, что по RS-485; сетевое
  устройство не занимает COM-порт и не появляется в списке портов. Запись
  без `transport` работает как раньше.
- **Защита адреса.** Принимается только IPv4-адрес цифрами. Loopback,
  0.0.0.0, групповые адреса и 255.255.255.255 отвергаются с причиной и при
  сохранении в панели, и при загрузке моста — неверная запись никогда молча
  не превращается в RS-485. Адрес самой платы отсекается при подключении:
  мост закрывает соединение, пишет ошибку в журнал, устройство остаётся
  «нет связи» — плата не может опросить сама себя и свой шлюз RS-485 на
  портах 502–506.
- **Связь.** Одно соединение на адрес:порт, записи идут впереди опроса;
  недоступное устройство не тормозит остальные (пауза переподключения
  1→10 с), связь восстанавливается сама.
- **Carel по сети** — с явным указанием семейства (c.pCOmini или uAria):
  по сети семейство не определяется автоматически. Для c.pCOmini без
  указанной версии прошивки — предупреждение (таблица состояний зависит от
  версии). Проверено на эмуляции с настоящими регистрами стендовых Carel;
  собственный Ethernet контроллера Carel на оборудовании не проверялся.
- **Проверено на оборудовании (2026-09-28).** ПЛК MP-02 (192.168.1.20) со
  стенда 1.135: опрос по шаблону, уставки и ограничение ПЛК, обрыв и
  восстановление связи, защита от подключения к самой плате — по шагам в
  `docs/contracts/bridge-modbus-tcp.md` §9.

### Панель

- В окне «Добавить устройство» (MQTT) — «Способ подключения»: RS-485 или
  Ethernet; для Ethernet — IP, порт, адрес, для Carel — семейство. Панель
  показывает причину, если плата отвергла запись.
- Исправлено: в окне добавления всегда показывалась пустая строка «Шаблон»
  (с 1.0.5.76).
- Вкладка «Устройства»: карточка сетевого Carel подписана IP-адресом
  вместо номера порта.

Контракт: `docs/contracts/bridge-modbus-tcp.md`. Модель угроз: новая строка
про исходящий неаутентифицированный Modbus в локальной сети.

## 1.0.6.55 - Шаблон ПЛК MP-02 (ПВУ) для моста, запись вне диапазона отвергается (сентябрь 2026)

### Мост Modbus → MQTT

- **Новый шаблон `mp02-ahu`** — ПЛК CYNTRON MP-02 с программой приточно-вытяжной
  установки подключается по RS-485 как устройство по шаблону (19200 8N1,
  адрес 1): 23 канала — температуры, влажность, клапан, вентиляторы,
  состояние и аварии; на запись — «Работа», режим, уставки температуры,
  влажности и скорости вентилятора (окно HR 190…192, значение ×10),
  квитирование и сброс аварий. В окне «Добавить по шаблону» — «MP-02 AHU».
  Шаблон подготовлен командой прошивки MP-02 по их карте регистров; для
  записи уставок и «Работы» нужна прошивка MP-02 с «операторским окном»
  (от 27.09.2026). Канал «Работа» показывает пуск оператором: установка,
  запущенная по расписанию, читается как 0. Живая проверка по RS-485 —
  после подключения линии на стенде.
- **Запись вне диапазона больше не «переворачивается».** Уставка, которая
  после масштабирования не помещается в 16-битный регистр (например, 4000
  вместо 22.5), раньше уходила на устройство отрицательным числом, и ПЛК
  ставил нижнюю границу. Теперь такая запись отвергается: на шину ничего не
  пишется, в `/meta/error` — `w`, в журнале — предупреждение с устройством,
  каналом и допустимым диапазоном. Касается всех устройств по шаблону.

### Документы

- Контракты облака: прокси панели привязан к коммиту облака `7bb4625`
  (0.18.4); у раздела «Engine v2» контракта сценариев — пометка, что на него
  ссылается облачный контракт.
- Уточнены две фразы раздела 1.0.6.54 (время старого раннера, чтение
  манифеста до раскладки).

## 1.0.6.54 - Быстрое обновление веб, раннер не молчит об ошибках, «изменилось» в сценариях без ложного срабатывания (сентябрь 2026)

### Обновление веб (OTA)

- **Обновление веб — минуты, а не полчаса.** Раннер запускал `python3`
  на каждый файл (~2 100 запусков на 505 файлов; раскладка на стенде
  заняла 33 мин в замере 23.09 и 16 мин в замере 24.09); теперь
  цикл раскладки идёт без интерпретатора на файл, `log()` — без порождения
  процессов, копия дерева не тащит `.git`. **Обновление, доставляющее
  1.0.6.54, — последнее медленное:** его ещё выполняет раннер, уже стоящий на
  плате. Замер на стенде 1.135 (2026-09-24, 514 файлов, загрузка ~8): это
  доставляющее обновление 1.0.6.53 → 1.0.6.54 — 17 мин 51 с от «Применить»
  до «Готово» (раскладка 16 мин); следующее, уже новым раннером (411
  изменённых файлов из 514), — **4 мин 15 с**, из них раскладка 2 мин 30 с
  (повтор: 4 мин 18 с / 2 мин 31 с). Следующая ступень (раскладка одним
  процессом) — в бэклоге.
- **Ошибка раскладки больше не выдаётся за успех.** Сбой `install`/`mv`,
  резервной копии, записи журнала или недочитанный список файлов теперь
  останавливают обновление с ошибкой и откатом, а не проходят молча дальше;
  сбой чтения манифеста до раскладки обрывает обновление без изменения
  файлов (на этапах проверки пакета и архива отката транзакцию доводит
  загрузка платы, а нечитаемый список служб для остановки завершает
  обновление ошибкой сразу); поле с символом NUL отвергается.
- **Откат переживает сбой питания.** Резервная копия каждого файла
  записывается на диск до того, как на неё сошлётся журнал (раньше после
  выключения питания копия могла вернуться пустой, и откат ставил пустые
  файлы); последняя недописанная строка журнала пропускается (файл по ней
  ещё не был заменён); каждый файл восстанавливается атомарно; если откат не удался целиком,
  обновление заканчивается ошибкой `rollback incomplete` (что не
  восстановлено — в `update.log`), а не ложным «откачено».
- **Правила `sudoers` проверяются до установки** (`visudo -cf`): битый файл
  не ложится в `/etc/sudoers.d/` и не ломает `sudo` на плате. Новый гейт
  `sudoers-visudo` проверяет поставляемые файлы в репозитории.

Контракт: `docs/contracts/web-update.md`; пути деплоя: `docs/deployment.md`.

### Сценарии

- **Условие «изменилось» срабатывает только на настоящем изменении.**
  Сценарии с условием «изменилось» (в том числе созданные в облачном
  редакторе) больше не срабатывают при каждом перезапуске службы сценариев,
  обновлении или перезагрузке платы — только при настоящем изменении
  значения: первое значение, пришедшее от устройства после старта, служит
  точкой отсчёта (собственная запись движка ею не считается).
  (На стенде такой сценарий включал пищалку после каждого обновления.)
  Семантика операторов — `docs/contracts/cloud-scenarios.md` «Engine v2».

### Проверка платы

- `verify-release-on-board.sh`: проверка 7 (журнал запусков сценариев)
  больше не падает ложно на заполненном журнале, проверка 13 читает
  настоящий лог офлайн-установки вместо файла, который никто не пишет.

## 1.0.6.53 - Облачный путь: панель не разлогинивается на срезанном заголовке, «Управление» в одну колонку на телефоне, честный ответ на «Применить» (сентябрь 2026)

Три дефекта, о которых сообщил Оператор 2026-09-23 (Сколково, панель через
`cloud.cyntron.ru/devcfg/<id>/` с телефона; стенд 1.135 по LAN). Разбор —
`docs/bugs/BUGLOG.md` (2026-09-23); требования к прокси перед панелью — новый
контракт `docs/contracts/cloud-panel-proxy.md`. Сам прокси чинит облачная
команда (пересылка семейства заголовков `X-SA02M-`) — это их выпуск, не наш.
Пока их фикс не вышел, **ни одна** плата через облако не выполнит ни одного
мутирующего действия, включая «Применить»: заголовок до платы не доходит.
Разница между версиями — только в реакции: плата ниже 1.0.6.53 выбрасывает на
страницу входа, 1.0.6.53 сохраняет сессию и называет причину (тост о прокси).
Путь обновления до их фикса — LAN / SSH / офлайн-пакет.

### Облако / защита сессии (CSRF)

- **«Применить» и «Проверить» через облако больше не выбрасывают на страницу
  входа.** Токен CSRF ходит в одном заголовке `X-SA02M-CSRF`, прокси облака
  пересылал cookie, но заголовок срезал, а панель читала любой отказ `E_CSRF`
  как потерю сессии. Теперь отказ **называет причину** (`reason`:
  `no_header | mismatch | no_token_file | no_session`, поле аддитивное — старый
  бандл его игнорирует; из 16 CGI 14 печатают тело общим помощником
  `web_csrf_error_body` (у `web_update_apply.cgi` таких сайтов два); `mqtt_scan.cgi` (формат с `devices:[]`) и
  `web_factory_reset.cgi` (свой `error_message`) сохраняют свои форматы и
  добавляют поле сами), а панель реагирует честно: заголовок отправлен, но
  плата его не видит → тост «Прокси не пропускает заголовок X-SA02M-CSRF…»,
  сессия сохраняется, повтора нет; иначе — один `GET csrf_token.cgi`, один
  повтор запроса с новым заголовком; выход только когда сессии действительно
  нет. Виджет «Обновление веб» на `E_CSRF` показывает свою строку «Ошибка
  защиты сессии — повторите действие» без перепроверки и второго тоста.
  Решение: `docs/decisions/selective-csrf-policy.md` «Реакция панели».
  file: `cgi-bin/lib_web_auth.sh`, `static/js/app.js`, `static/js/app/init.js`,
  `static/js/app/status.js`, `static/js/i18n.js`, 16 `cgi-bin/*.cgi`.
- **Новый `GET cgi-bin/csrf_token.cgi`** — токен только живой сессии
  (`unauthorized` без неё, `method_not_allowed` на POST), `Cache-Control:
  no-store`, `nosniff`; создаёт недостающий файл токена для сессии старше зеркальной cookie
  (окно апгрейда закрывается без повторного входа — при загрузке страницы без
  cookie токен запрашивается один раз). file: `cgi-bin/csrf_token.cgi`.
- **Доверительный заголовок демона flasher срезается на edge.** `X-SA02M-Auth`
  (секрет `INTERNAL_TOKEN`, «общий nginx↔демон») nginx ни ставил, ни срезал —
  клиентское значение доходило до демона (латентно: токен пуст по умолчанию,
  локации за `auth_request`). Теперь обе flasher-локации перезаписывают его
  пустым; документация демона говорит правду — секрет для локального
  вызывающего на сокете. Найдено ревью облачной команды.
  **На плату это попадает только вместе с site-файлом nginx** — какие пути
  деплоя его несут (полная установка, www-only из полного чекаута, офлайн-пакет,
  образ), перечислено один раз в `docs/deployment.md` «Чего OTA/офлайн-пакет
  не делает никогда»; **GitHub-OTA через «Обновление веб» конфигурацию nginx
  не несёт**: плата, поднятая 1.0.6.52 → 1.0.6.53 из панели, среза не
  получает (стенд 1.135, 2026-09-24: `grep -r X-SA02M-Auth /etc/nginx/`
  пуст) — гейт `flasher-auth-header-strip` зелёный в репозитории, а не на
  ней. Расширение карты OTA на `etc/nginx/` — решение Оператора (бэклог).
  file: `etc/nginx/network_config.conf`, комментарии в `opt/sa02m-flasher`,
  `etc/sa02m_flasher.conf`.
- Гейты: `web-auth-behaviour` 30a–f, `cgi-csrf-behaviour` 11–14, новые
  `app-csrf-recovery` и `flasher-auth-header-strip`; модель угроз §4 — две
  строки.

### Интерфейс

- **«Управление» на телефоне — одна колонка.** На 360–414 px карточки стояли
  по две в ряд (~60/35 %), подписи и кнопки обрезались: `span 2` карточки
  «Службы» на auto-fill-сетке с одним треком создавал **неявную** вторую
  колонку. Теперь при ≤560 px сетка — один явный трек, «Службы» — `1 / -1`;
  комментарий в CSS, утверждавший обратное, исправлен. Гейт `ui-layout`
  получил два измерения: обрезка **внутри** карточки (`overflow-x:hidden`,
  `scrollWidth > clientWidth`) и одна колонка ≤560 px — RED на 1.0.6.52
  (52 нарушения), GREEN после; проверено headless на 360/375/393/414 × обе
  темы × оба варианта. file: `static/css/main.css`,
  `.ai-dev/quality/checks/ui-layout.mjs`.
- **`devices.js` ходит к API относительными путями** (`api/devices…` вместо
  `/api/devices…`, 8 сайтов) — через `/devcfg/<id>/` без Referer-307 облака;
  новый гейт `no-absolute-api-paths` держит всё семейство `/api /cgi-bin
  /static` в served JS. file: `static/js/devices.js`.

### Обновление веб

- **Нет ложной «Ошибка обновления. См. Журнал событий.» после «Применить».**
  При быстром клоне (локальный git-сервер, стенд) хелпер снимал лок и делал
  `exec` раннера меньше чем за секунду, а `kill -0` на дочернем `sudo`→root
  из-под `www-data` всегда отвечал EPERM — CGI объявлял `error` и записывал его
  в `update_status` (файл хелпера), панель верила сразу. Теперь вердикт POST —
  из дома живости (`lib_web_update.sh`: pid лока хелпера/раннера + `cmdline`,
  юниты) или свежая транзакция на стадии «идёт»; CGI `update_status` не пишет;
  ветка «уже выполняется» судит по `cmdline`, не по `kill -0`. Панель на
  `error` без кода и на таймаут POST делает один GET через 1,5 с: занято →
  опрос, иначе — ошибка. Контракт: `docs/contracts/web-update.md` «POST — ответ
  после запуска»; гейты `web-update-apply-guard` секция H,
  `test-web-update-semver` раздел G. file: `cgi-bin/web_update_apply.cgi`,
  `static/js/app/status.js`.

---

## 1.0.6.52 - Обновление веб: раннер переживает перезапуск fcgiwrap, recover не откатывает целое дерево (сентябрь 2026)

Полевой инцидент (Сколково, шесть плат с образа 1.0.6.49, OTA → 1.0.6.50 из
панели): прогресс-бар замирал на «Проверка сервисов…» 85 %, ошибки не было,
после «Перезагрузки» плата ≈3–4 мин не отвечала и возвращалась на 1.0.6.49.
Разбор — `docs/bugs/BUGLOG.md` (2026-09-23); гарантии, которые даёт этот выпуск
(G1–G5), — `docs/contracts/web-update.md` «Жизненный цикл apply».

### Обновление веб / раннер

- **Раннер, запущенный из панели, больше не гибнет от собственного health-gate.**
  `sudo -n sa02m-web-update-apply` из CGI оставался в cgroup `fcgiwrap.service`
  (в PAM-стеке sudo на плате нет `pam_systemd`; измерено на стенде 1.135), а
  первый шаг проверки после `stage=verifying` — `systemctl restart fcgiwrap`
  при `KillMode=mixed`: вся cgroup, включая раннер, получала SIGKILL — без
  EXIT-trap, `transaction.json` оставался на `verifying/85`, imaging-lock и
  снятый сторож висели, nginx отдавал уже новое дерево с диска. Теперь раннер
  на входе `cmd_apply` читает `/proc/self/cgroup` и из `fcgiwrap.service`
  перезапускает себя transient-юнитом `sa02m-update-apply-<txn8>`
  (`systemd-run`, `KillMode=process`), передаёт лок и выходит. Офлайн-путь
  (`sa02m-update.service`) и запуск по SSH не затрагиваются. Если `systemd-run`
  недоступен — продолжает на месте (в журнале WARN), обновление не отказывает.
  Действует со следующего после доставляющего обновления (см. ниже).
  file: `etc/sa02m-update-runner.sh`.
- **Перезагрузка на `verifying` завершает обновление, а не откатывает его.**
  `sa02m-update-recover.service` упорядочен `Before=nginx fcgiwrap`, и на целом
  дереве он вызывал весь путь restart+health: задания на nginx/fcgiwrap могли
  только выйти по таймауту, `units_active` находил nginx неактивным — и
  исправное обновление откатывалось (замысел 1.0.6.8 при загрузке невыполним
  по построению). Теперь recover целое дерево (`files_done == files_total`,
  `VERSION` = целевая) не трогает: ставит `boot_verify_pending=true` и запускает
  новый `sa02m-update-verify.service` (static, `After=nginx fcgiwrap
  sa02m-devices-api`) → `runner verify`: только `enable[]` + tmpfiles +
  health-gate, без restart-наборов (всё уже стартовало с задеплоенного дерева);
  откат — только по реальному отказу, с причиной. Если юнита нет — transient-юнит
  с теми же `After=` (ставится в очередь без ожидания: его старт ждёт nginx,
  а nginx ждёт сам recover); если и его не запустить — транзакция остаётся на
  `verifying` (следующая загрузка повторит, панель покажет «прервано»), но
  никогда не откатывается. Неполное дерево откатывается как раньше, но откат
  из recover **ничего не перезапускает** (только `daemon-reload`): на стенде
  1.135 набор перезапусков загнал recover в его же `TimeoutStartSec=300`, и
  откат остался на `rolling_back` с локом и выключенным аппаратным сторожем —
  теперь такой остаток сходится за одну загрузку, а SIGTERM от таймаута
  возвращает сторож сразу (EXIT-trap).
  file: `etc/sa02m-update-runner.sh`, `etc/systemd/sa02m-update-verify.service`.
- **Застрявшее обновление лечится без перезагрузки.** `sa02m-update-runner
  reclaim` — тот же recover во время работы для транзакции, чей раннер исчез
  (лок занят живым раннером — ничего не делает, код 3); откат дозавершается
  с перезапусками, целое дерево получает сначала наборы перезапусков, до
  которых погибший apply не дошёл, затем проверку через
  `sa02m-update-verify`. Полевой рецепт — `scripts/sa02m-update-remedy.sh`
  (на 1.135 проверена только ветка старого раннера: откат дозавершён за 24 с,
  сторож 15 с, лок снят, службы подняты; ветка `reclaim` на плате ещё не
  выполнялась) — `docs/deployment.md` «Ремонт застрявшего обновления без
  перезагрузки». Автоматического вызова по таймеру нет — это отдельное решение.
  file: `etc/sa02m-update-runner.sh`, `scripts/sa02m-update-remedy.sh`.
- **Health-gate ждёт, пока служба поднимется, и называет причину отказа.** Одна
  проба `is-active` сразу после `restart` читала ещё-`activating` юнит как
  упавший (образец 1.135 от 2026-08-20 откатил исправное обновление на
  `sa02m-devices-api`). Теперь юнит считается живым после двух подряд `active`
  в окне 30 с (шаг 2 с) — crash-loop на одном сэмпле не проходит; юнит,
  выключенный собственным `Condition*=` (`ConditionResult=no` при реально
  проверенном условии, `ConditionTimestampMonotonic != 0` — стендовый
  drop-in), пропускается так же, как `masked`/`disabled`; юнит, старт которого
  в эту загрузку не пытались выполнить, по-прежнему валит проверку; при отказе в журнал
  идут последнее состояние и выдержка `systemctl status`, HTTP-проба делает три
  попытки. Причина отката (`unit not active: …`, `http failed: …`) попадает в
  транзакцию: `error_code` теперь `E_HEALTH`/`E_POWER`/`E_APPLY` по месту, а не
  `E_APPLY` на всё, `error_message` заполнен.
  file: `etc/sa02m-update-runner.sh`.
- **Аппаратный сторож возвращается после каждого успешного обновления.**
  Значение `RuntimeWatchdogUSec`, снятое на окно apply, было shell-переменной и
  терялось при `exec` в копию раннера — каждый успешный apply оставлял сторож
  на 0 до перезагрузки. Теперь значение хранится в транзакции
  (`runtime_wdt_prev_usec`) и перечитывается каждым процессом, унаследовавшим
  imaging-lock (копия после `exec`, transient-юнит, recover, verify); транзакция
  старого хелпера без поля при живом 0 восстанавливает политику из
  `sa02m-watchdog.conf` (15 с), без политики — ничего не выдумывает (WARN);
  новое обновление поверх менеджера, уже стоящего на 0 под политикой (остаток
  убитого recover), запоминает значение политики, а не 0.
  file: `etc/sa02m-update-runner.sh`.
- **Второе «Применить» не перезаписывает живую транзакцию.** Хелпер до
  клонирования отказывает, если транзакция стоит на
  `applying|verifying|committing|rolling_back` и раннер жив («обновление уже
  выполняется» в журнале, `update_status=error`); мёртвый раннер не
  защищается — повторный запуск и есть путь восстановления. Действует со
  следующего после доставляющего обновления (первым бежит старый хелпер).
  file: `etc/sa02m-web-update-apply.sh`.
- Лок раннера открывается на дозапись, pid пишется после захвата: претендент
  больше не затирает pid держателя (его читает тест живости ниже).
  file: `etc/sa02m-update-runner.sh`.

### Управление / карточка «Обновление веб»

- **Мёртвый раннер виден в панели.** `GET web_update_apply.cgi` отдаёт
  `runner_alive` и `stale`: транзакция на «идущей» стадии без живого раннера
  (основной детектор — pid из `update.lock` с cmdline раннера; дополнительно
  легаси-лок хелпера, `ActiveState` oneshot-юнитов `sa02m-update*`,
  transient-юнит) дольше 120 с после `updated_at` —
  `status:"error"`, `error_code:"E_RUNNER_LOST"` (записанный раннером код
  сохраняется). CGI транзакцию не пишет — починка только recover/verify при
  загрузке. Тест живости — одно место `cgi-bin/lib_web_update.sh`.
  file: `www/network_config/cgi-bin/web_update_apply.cgi`,
  `www/network_config/cgi-bin/lib_web_update.sh`.
- Что видит пользователь: вместо вечного «Проверка сервисов… 85 %» — красная
  строка «Обновление прервано на этапе «…». Перезагрузите плату — при загрузке
  проверка завершится сама», прогресс-бар скрыт, опрос остановлен; после
  отката — «Выполнен откат: <причина>» вместо просто «Выполнен откат». Старый
  кэшированный бандл видит `status:"error"` и останавливается по своему пути
  («Ошибка обновления. См. Журнал событий.») — а в журнале событий читает ту
  же строку «Обновление прервано на этапе …: перезагрузите плату», которую
  CGI теперь ставит первой в поле `log`.
  file: `www/network_config/static/js/app/status.js`,
  `www/network_config/static/js/i18n.js`.
- **«Перезагрузка» не рвёт живое обновление:** на `applying|verifying|
  committing|rolling_back` с живым раннером `reboot.cgi` отвечает
  `E_UPDATE_RUNNING`, панель показывает тост «Идёт обновление — перезагрузка
  отложена». Транзакция с мёртвым раннером остаётся перезагружаемой —
  перезагрузка и есть её восстановление. CSRF проверяется, как и раньше,
  первым.
  file: `www/network_config/cgi-bin/reboot.cgi`,
  `www/network_config/static/js/app/services.js`.

### Установщик / пакет

- `sa02m-update-verify.service` ставится рядом с `sa02m-update-recover.service`
  полной установкой, www-only и офлайн-пакетом; в OTA он уезжает по
  существующей карте `etc/systemd/*sa02m-*` и становится живым со следующей
  загрузки.
  file: `scripts/03-webserver.sh`, `scripts/update-www-only.sh`,
  `scripts/pack-offline-update.py`.

### Что действует уже в доставляющем OTA (плата на ≤ 1.0.6.51)

**На плате ≤ 1.0.6.51 первое обновление через GitHub замирает на «Проверка
сервисов… 85 %»; после перезагрузки проверка завершается сама (юнит
верификации), обновления ПОСЛЕ этого идут целиком.** Старый раннер `exec`'ит
копию самого себя, а не нового, — весь доставляющий apply идёт под старым
кодом и гибнет на `restart fcgiwrap`, как раньше. Что уже работает: новый CGI
через 120 с показывает `stale` и пишет в журнал событий человеческую строку
«Обновление прервано на этапе …: перезагрузите плату» (её видит и старый
кэшированный бандл); новый раннер и verify-юнит лежат на диске; после
перезагрузки — `done`, сторож 15 с по политике, лок снят; без перезагрузки —
`scripts/sa02m-update-remedy.sh`. Альтернатива для платы под рукой —
офлайн-полное обновление или пакет `.sa02m` (офлайн-путь не гибнет). Таблица —
`docs/deployment.md` «Пути деплоя».

### Проверки

- Новые ряды: `update-cgroup-escape` (выход из cgroup, argv `systemd-run`,
  отказ и пропуск), `update-recover-boot` (recover на целом/неполном дереве,
  `runner verify`, fallback-и, сохранение сторожа, юнит и списки установщика),
  `web-update-launcher-guard` (хелпер против живой/мёртвой транзакции).
- Расширены: `update-conditional-restart` run 6 (окно ожидания, crash-loop,
  `disabled`/`ConditionResult=no` — закрыт бэклог 2026-08-20),
  `web-update-apply-guard` секции G (`runner_alive`/`stale`) и R (`reboot.cgi`),
  `test-web-update-semver` раздел F (панель), `health-gate-operator-disabled`
  (перенацелен на `health_check`, новый пин `ConditionResult`);
  `comment-mutation-proof` пинит verify-юнит и списки установщика/пакера.
  Для каждого RED на 6ba943d (1.0.6.50) записан в заголовке харнесса.
- Что харнессы не докажут: приём `systemd-run -p After=` и убийство cgroup —
  только на плате.

### Что остаётся проверить на стенде и в поле

Рецепт RED (старый код: откат исправного обновления после перезагрузки) →
GREEN (1.0.6.52) на стенде 1.135 с локальным репозиторием —
`docs/OFFLINE_UPDATE_HW_TEST.md` §3.5.1: transient-юнит переживает
`restart fcgiwrap`, `DONE`, сторож 15 с, затем ручной `verifying` → `stale` в
панели → перезагрузка → `done` без отката; один прогон с переименованным
verify-юнитом проверяет fallback `systemd-run -p After=` на systemd 255. В
поле: сначала одна плата Сколково, её `update.log` сверить с ожидаемой
подписью, потом остальные пять.

---

## 1.0.6.51 - Журнал на диске, тише шина COM2, доработки 1.0.6.50 (сентябрь 2026)

### Система / журнал

- **Журнал systemd снова живёт на eMMC, а не в ОЗУ до полуночи.** На платах
  оставались крючки RAM-журналирования Armbian, хотя сам tmpfs не монтировался:
  каждые 15 мин cron уводил журнал в `/run` (`journalctl --relinquish-var`),
  в полночь `logrotate` копировал весь `/var/log` в `/var/log.hdd` на ту же
  eMMC (82 МБ за ночь на стенде 1.135) и после ротации возвращал старые файлы
  поверх новых — ротация не работала ни для одного лога. Теперь репозиторий
  владеет `/etc/default/armbian-ramlog` с `ENABLED=false`, юнит
  `armbian-ramlog` выключен, а установщик после рестарта journald сразу
  переводит журнал на диск (`journalctl --flush`).
  file: `etc/default/armbian-ramlog`, `scripts/01-system.sh`.
- **journald сбрасывает журнал на диск раз в минуту** (`SyncIntervalSec=1m`,
  было 5 мин по умолчанию). По замыслу снятие питания теряет не больше
  последней минуты журнала; проверка на стенде (тест E-A) ещё впереди.
  Заголовок политики переписан честно: `Compress=` жмёт только поля длиннее
  512 байт, а 20 МБ — это часы, а не дни, на шумной шине.
  file: `etc/systemd/sa02m-journald.conf`.
- Исправление журнала доходит до платы только полной установкой (`install.sh`:
  refresh или офлайн-полное обновление) и со следующим золотым образом. OTA его
  не несёт: на плате, обновлённой только через OTA, журнал остаётся как до
  1.0.6.51. `/var/log.hdd` установщик не трогает; что из него можно удалить
  вручную, а что нельзя (каталог `journal`) — `docs/deployment.md` §12.
- Проверка релиза на плате получила пункт 14 «журнал на диске»; на плате без
  полной установки ≥ 1.0.6.51 он красный, полная установка это исправляет.
  file: `scripts/dev/verify-release-on-board.sh`.

### RS-485 / мост Modbus→MQTT

- **СЭ-02м-3, который не подтверждает события Fast Modbus, больше не забивает
  COM2.** Мост повторял настройку событий каждые 15 с — ~3,4 с шины из каждых
  15 с и ~1 700 строк журнала в час на стенде 1.135. Теперь повтор удваивается
  от 15 с до 15 мин; событие перезагрузки устройства и успешная настройка
  сбрасывают паузу.
  file: `opt/sa02m-modbus-mqtt/bridge_fmb.py`.
- **Опознание Carel (FC17) получает обещанный таймаут 0,7 с.** Раньше таймаут
  поднимался у порта, но чтение кадра шло по своему дедлайну 0,3 с, и длинный
  ответ c.pCOmini не успевал прийти.
  file: `opt/sa02m-modbus-mqtt/bridge_serial.py`.
- **Ошибки обмена на линии теперь несут улики:** строка ошибки «Short
  response» / «CRC mismatch» / «Slave id mismatch» дополняется временем
  первого и последнего байта, самой длинной паузой внутри ответа и первыми и
  последними байтами кадра, а ежеминутная строка порта — приростом счётчиков
  UART (`fe`/`brk`/`oe`). Этого хватает, чтобы по журналу отличить помеху на
  линии от паузы контроллера посреди ответа (помехи на COM3 разбираются в
  1.0.6.52).
  file: `opt/sa02m-modbus-mqtt/bridge_serial.py`,
  `opt/sa02m-modbus-mqtt/bridge_device.py`.

### Умный дом / Алиса

- Клиент Алисы пишет в журнал одну строку о собранном каталоге: профиль,
  число устройств и типы управлений каждого (`catalogue built (yandex): …`).
  file: `opt/sa02m-alice/sa02m_alice/client/device_registry.py`.
- В Яндекс уходят только документированные параметры `on_off` (`split`);
  служебный `instance`, который пишет окно «Умный дом», больше не
  отправляется. Облачный профиль не изменился.
  file: `opt/sa02m-alice/sa02m_alice/client/device_registry.py`.
- **Уставка uAria в Алисе и в облаке — 0..50 °C, как у самого контроллера**
  (у c.pCOmini по-прежнему 0..99). Документ на плате не переписывается:
  границы семейства применяются при сборке каталога. Что заметит пользователь:
  - **облако, по словам облачной команды, отказывает в уставке выше 50 на
    uAria** (их шов управления судит по объявленной границе): команда «60»,
    которую раньше принимали и мост молча зажимал до 50, теперь возвращается
    ошибкой — честнее, но оператор, привыкший вводить больше 50, увидит отказ.
    Наш клиент по-прежнему зажимает, а не отказывает (`converters.py`) — отказ
    живёт на стороне облака, этот репозиторий его не видит;
  - шаг ползунка uAria остаётся 0,5, как и раньше (окно пишет `precision: 0.5`
    с 1.0.6.39; выпуск лишь сохраняет его при сужении).
  Подробно — `docs/contracts/carel-ahu.md` §6.
  file: `opt/sa02m-alice/sa02m_alice/config/ahu_status.py`,
  `opt/sa02m-alice/sa02m_alice/common/carel_import.py`.

### Установщик

- **Программный сторож (`sa02m-userspace-watchdog`) ставится при каждой
  установке**, а не только в золотом образе: платы, обновлённые через refresh,
  работали без него. Скрипт и юнит пишутся атомарно, файл настроек — только
  если его ещё нет.
  file: `scripts/01-system.sh`.
- **Установка не может быть прервана перезагрузкой от программного сторожа:**
  `install.sh` держит `/run/sa02m-imaging.lock` на время прогона (берёт, только
  если файла нет, и снимает, только если брал сам).
  file: `install.sh`.
- Отсутствующий необязательный юнит на systemd 250+ (`is-enabled` отвечает
  `not-found`) больше не даёт WARN «не удалось включить автозапуск» на каждом
  refresh, а новый прикладной юнит на таком systemd получает дефолт первой
  установки.
  file: `scripts/lib.sh`.
- Drop-in журнала и сторожа systemd пишутся атомарно.
  file: `scripts/01-system.sh`.

### Устройства

- **Логгер вкладки «Устройства» больше не падает на собственной паузе:**
  между двумя чтениями часов время могло перейти через границу, и `sleep`
  получал отрицательное значение (78 перезапусков на стенде 1.135).
  file: `opt/sa02m-devices/sa02m_devices_logger.py`.

### Проверки

- `install-atomic` видит и drop-in'ы менеджера и journald
  (`/etc/systemd/system.conf.d/`, `/etc/systemd/journald.conf.d/`).
- `ui-layout` поднимает свой сервер на свободном порту: занятый 8902 больше
  не даёт ложный красный; ошибка привязки — код 3 («инфраструктура, не
  вёрстка»).
- `comment-mutation-proof` проверяет вызов установки пакета Carel и в
  `04-flasher.sh`, а также новые строки удержания сторожа в `install.sh`.
- `installer-svc-helpers` и `watchdog-hold` покрывают форму `not-found` и
  блокировку установки.

---

## 1.0.6.50 - Вентилятор Carel в «Умном доме»: одна шкала на оба семейства (сентябрь 2026)

### Умный дом / Алиса

- **У приточной установки Carel появилось управление скоростью вентилятора** —
  четыре положения: низкая, средняя, высокая, турбо. Одна и та же шкала на
  обоих семействах: у c.pCOmini это 20/40/70/100 %, у uAria — ступени
  2/4/7/10. Положения «авто» нет: у c.pCOmini для него нет регистра.
  Позиции записаны один раз, проценты выводятся из максимумов самой карты
  регистров — копия этих пределов где-либо ещё роняет сборку.
  file: `opt/sa02m-carel/sa02m_carel/carel_fan.py`,
  `opt/sa02m-alice/sa02m_alice/config/ahu_status.py`,
  `opt/sa02m-alice/sa02m_alice/client/converters.py`.
- **Выбор режима, в котором устройство УЖЕ показано, всё равно записывает
  значение этого режима.** На промежуточном значении (установка стоит на 75 %,
  показана «высокая») это сдвинет вентилятор на 70 %. Так задумано: показание
  округляется к ближайшему названию, а нажатие всегда пишет значение названия.
  Сырое значение при этом не теряется — строка-показание отдаёт его как есть.
  Полное описание: `docs/contracts/carel-ahu.md` §6.
- **Каждое устройство Carel теперь объявляет только СВОЙ датчик вентилятора:**
  процент у c.pCOmini, ступень у uAria. **Для пользователя это ничего не
  меняет** — отсутствующая строка и строка с признаком «нет значения»
  выглядят одинаково; ценность в том, что объявление стало правдивым и на нём
  можно было безопасно построить управление выше. Пока семейство неизвестно
  (мост ещё не поднялся после загрузки) объявляются обе строки, как и раньше,
  а управление не добавляется.
- **Плата без пакета `sa02m-carel` не теряет Алису.** Клиент пишет одно
  предупреждение в журнал, не объявляет управление вентилятором и продолжает
  работать; всё чинится само на следующей сборке каталога после установки
  пакета. Пакет теперь ставит и модуль `06-alice`.
  file: `scripts/06-alice.sh`, `opt/sa02m-alice/sa02m_alice/common/carel_import.py`.

### Мост Modbus→MQTT

- **Каждая запись в контроллер Carel теперь попадает в журнал:** какой контрол,
  что запросили, что записали после ограничения и в какой регистр или катушку;
  повтор после сбоя шины тоже отмечается. До этого запись не оставляла следа —
  на линии с потерей кадров «вентилятор сдвинулся, и мы не знаем почему» и «не
  сдвинулся, и мы не знаем почему» были одинаково неразрешимы. Журналируется
  только путь записи: в цикл опроса шума не добавлено.
  file: `opt/sa02m-modbus-mqtt/bridge_carel.py`, `bridge_device.py`.

### Проверки

- **Новые гейты:** объявление строки вентилятора по семейству и определение
  семейства по СЫРОМУ набору контролов; отображение шкалы в обе стороны на
  обоих семействах (округление на равном расстоянии, выход за диапазон,
  безусловная запись) и доказательство, что шкала выведена из карты, а не
  совпадает с ней; схема нового элемента управления при записи документа;
  доставка семейства во все три места вызова конвертеров; журнал записи;
  единство правила определения семейства между деревом Алисы и API устройств;
  работа без пакета `sa02m-carel`.
- **`carel-shared-home` стережёт и пределы вентилятора**, и — это отдельная
  починка — его свёртка «один дом» больше не слепа к комментарию: раньше
  закомментированная константа в собственном доме оставляла проверку зелёной
  (то есть половина, которая должна ловить «свёртка перестала что-либо
  видеть», не могла покраснеть), а закомментированная копия в другом файле
  считалась живым вторым домом.

## 1.0.6.49 - Аудит 2026-09-16: CSRF на всех root-CGI, паритет overlay первого старта, браузер в CI (сентябрь 2026)

### Безопасность

- **Скан шины и проверка обновлений — только POST с токеном.** `mqtt_scan.cgi`
  запускал root-хелпер скана и по GET, и по POST без `X-SA02M-CSRF`;
  `web_update_check.cgi` запускал root-проверку по `POST` и по `GET ?force=1`
  без токена — класс «мутация по GET», который решение
  `docs/decisions/selective-csrf-policy.md` объявляло закрытым. Теперь
  `mqtt_scan.cgi` отвечает `{"ok":false,"error":"method_not_allowed"}` на GET,
  а `web_update_check.cgi` по GET отдаёт только кэш (`check.json`, ничего не
  запускает — панель так и опрашивает его); запуск root-проверки — только
  `POST ?force=1`. POST без токена у обоих → `{"ok":false,"error":"csrf"}`
  (HTTP 200, идиома CGI-слоя).
  Панель менять не пришлось: она с 1.0.5.72 ходит POST-ом с токеном. Внешних
  клиентов у этих CGI нет (SCADA и скрипты пишут в MQTT/Modbus напрямую);
  ручной GET-скан из адресной строки больше не работает. Запись:
  `docs/bugs/BUGLOG.md` 2026-09-17.
  file: `www/network_config/cgi-bin/mqtt_scan.cgi`, `web_update_check.cgi`.
- **Гейт на весь набор CGI, а не на один endpoint.** Ряд `cgi-csrf-policy`:
  перечень 25 мутирующих CGI с якорем мутации на файл плюс 6 записанных
  исключений (read-only с `sudo`, `logout`), open-world-свип по всем 42 CGI
  (новый CGI с `sudo` без записи в перечне — красный), RED на дереве 1.0.6.48
  ровно двумя файлами. Ряд `cgi-csrf-behaviour`: настоящие CGI в песочнице,
  10 случаев (GET, POST без токена, POST с токеном, кэш проверки обновлений),
  8 из 10 красных до исправления. `docs/threat-model.md` §4 — честная строка
  CSRF вместо «держится (1.0.5.72)».

### Образ и первый старт

- **Overlay первого старта побайтно совпадает с домами скриптов.** Две
  устаревшие копии (`sa02m-eth-coldboot.sh` без пояса DNS и OTA-шима,
  `fix-eth.sh` без `dns_ensure`) синхронизированы — клон, залитый через
  `tools/imaging/autorun.sh`, снова получает гарантию `boot-network-dns`.
  Ряд `firstboot-overlay-parity` сравнивает все 15 файлов overlay с домами
  и краснеет на файле без объявленного дома.
  file: `tools/imaging/firstboot-overlay/…`.
- **`sa02m-rootfs-expand.sh`:** осиротевший `.result.tmp` (снятие питания
  между записью и переименованием) удаляется на старте; §12 `deployment.md`
  описывает все слова вердикта (`OK|BAD|NOCSUM|ERR`); заголовки скрипта и
  харнесса сведены к одной фразе с указателем на BUGLOG. **Не выполнено:**
  прогон «заливка → снятие питания → холодный старт» с чтением файла-вердикта
  на наборе golden-20260916 отложен до следующего стендового слота (сам
  механизм проверен на плате из дерева: вердикт записан, `sync` прошёл).

### Качество и CI

- **CI ставит Playwright и Chromium до бит-ов качества** — ряды `ui-layout`,
  `cloud-card-smoke`, `sh-modal-layout-smoke` перестают краснеть в CI
  (латентно с 1.0.6.28, скрыто блокировкой биллинга Actions с 1.0.6.24; первый
  реальный прогон и будет доказательством, локально строки прогнаны с
  настоящим Chromium). Кэш браузера по lock-файлу (`actions/cache@v4`).
- Новый ряд `transient-hygiene` (осиротевшие планы/штампы); семь контрактов
  добавлены в `covers` своих рядов — правка контракта снова перезапускает его
  гейт под `--touched`; заметка об окружении гейтов дополнена двумя
  smoke-рядами; `ci-budget.md` честно описывает состояние защиты ветки
  (`enforce_admins=false` — включение после разблокировки биллинга).

### Документация

- Модель угроз: облако — работающая поверхность, а не «латентная»; новая
  строка LAN → 1883 → `/devices/<id>/controls/{do,beeper,alarm_led}/on`;
  ссылка на удалённый транзиент заменена. Бриф продукта: облако, «Умный дом»,
  сценарии, «Устройства». Гайд по образам: этап MVP (§21) отмечен
  выполненным. `deployment.md`: состояние
  стенда после снятия образа, состав комплекта на носителе. Бэклог: снятые
  «RESOLVED», закрыты давно отгруженные пункты, решение по проверке
  уязвимостей зависимостей — за Оператором.

## 1.0.6.48 - Улика первого старта переживает снятие питания (сентябрь 2026)

### Образ и первый старт

- **Вердикт проверки суперблока сохраняется в `/var/lib/sa02m-rootfs-expand.result`
  и сбрасывается на eMMC.** На стенде (перезалитый клон, 2026-09-16) гарантия
  1.0.6.47 сработала, но после снятия питания `/var/log/sa02m-rootfs-expand.log`,
  `/var/log/sa02m-reboot-reason.log` и persistent-журнал systemd оказались
  файлами нулевой длины: корень смонтирован `commit=600` с
  `journal_data_writeback`, и всё, что не сброшено `fsync` за последние ≤10 мин,
  теряется при снятии питания — включая строку `primary superblock checksum OK`,
  по которой оператору предлагалось судить о гарантии. Теперь скрипт пишет
  вердикт последней попытки одной строкой (`<ISO-время> OK|BAD stored=…
  computed=… attempts=N`) через временный файл + `sync FILE` + rename (никогда
  не 0 байт) и последним действием сбрасывает `sync FILE`-ом вердикт, `DONE`,
  свой лог и их каталог (fallback на голый `sync`). Ветка «root may still be
  frozen» пишет в stderr, а не через `tee` на тот самый корень. Обе копии
  скрипта идентичны; гейт `firstboot-sb-csum` расширен пинами и поведенческими
  случаями (вердикт, атомарная запись, fallback, порядок последнего `sync`;
  RED-first в заголовке harness). Запись: `docs/bugs/BUGLOG.md` 2026-09-16 16:40.
  Смена политики монтирования — отдельное решение Оператора (бэклог [HIGH]).
  file: `etc/sa02m-rootfs-expand.sh`,
  `tools/imaging/firstboot-overlay/usr/local/sbin/sa02m-rootfs-expand.sh`.
- **Инструмент восстановления копирует вердикт в улики.**
  `autorun-repair-rootfs.sh` добавляет `var/lib/sa02m-rootfs-expand.result` в
  `repair-N/files/`; `tail -1` заменён на `tail -n 1` (busybox без `FANCY_TAIL`
  короткую форму не принимает). file: `tools/imaging/autorun-repair-rootfs.sh`.

### Документация

- `docs/deployment.md` §12: оператор проверяет вердикт, а не лог; ждать «после
  строки `done:`» (resize2fs 1–3 мин), а не «≈T+30 с»; честно о том, что
  `/var/log` и журнал снятие питания не переживают; маркер `csum-bad` описан по
  реальным потребителям (инструмент восстановления, аудит, человек — не монитор
  отказов). `docs/SA02M_IMAGING_GUIDE.md` §12: схема первого старта показывает
  `sa02m-rootfs-expand.service` (armbian-resize маскируется), указатель на
  deployment.md §12, `cat …result` в чек-листе.

---

## 1.0.6.47 - Первый старт клона больше не оставляет «кирпич» после снятия питания (сентябрь 2026)

### Образ и первый старт

- **Первичный суперблок корня проверяется на носителе до конца первого старта.**
  Две платы, залитые золотым образом 20260915, загрузились один раз, были
  обесточены через несколько минут и больше не поднялись: ядро платы
  (`6.1.0-rc6`) после `resize2fs` на смонтированном корне оставляет первичный
  суперблок ext4 с устаревшей контрольной суммой до следующей чистой
  перезагрузки (ошибка ядра, upstream-патч «ext4: fix bad checksum after online
  resize»). Теперь `sa02m-rootfs-expand` до выставления `DONE` заставляет ядро
  переписать суперблок (`fsfreeze -f /` + `-u /` под `timeout`) и проверяет
  crc32c прямо с eMMC в обход кеша; при неудаче — один повтор, затем громкий
  `ERROR`, маркер `/var/lib/sa02m-rootfs-expand.csum-bad` и `failed` у юнита
  (первый старт при этом не повторяется). В логе первого старта появляется
  строка `primary superblock checksum OK`. Обе копии скрипта (`etc/` и
  `firstboot-overlay`) идентичны; гейт `firstboot-sb-csum` гоняет проверку на
  блоках, снятых с «кирпича». Запись: `docs/bugs/BUGLOG.md` 2026-09-16.
  file: `etc/sa02m-rootfs-expand.sh`,
  `tools/imaging/firstboot-overlay/usr/local/sbin/sa02m-rootfs-expand.sh`.
- **Восстановление окирпиченной платы без перезаливки.** Новый инструмент
  `tools/imaging/autorun-repair-rootfs.sh` для приёмника FEL: два прохода
  `e2fsck -fy`, улики «до/после», журнал systemd с раздела только для чтения;
  образ не пишет. Процедура — `docs/deployment.md`, раздел «Первая загрузка
  клона». Платы, пережившие хотя бы одну чистую перезагрузку, не затронуты.

---

## 1.0.6.46 - Освещение из облака: writeback и тип модуля (сентябрь 2026)

### MQTT · МР-02м

- **Writeback подписывается даже если init модуля не прошёл.** Раньше
  `_setup_writeback` смотрел только на `self._do` после 60 попыток init;
  при `_do=0` топики `/controls/do_N/on` никто не слушал — облако и Алиса
  публиковали команду, реле не переключалось. Счёт каналов берётся из
  железа после init, иначе из YAML (как у Fast Modbus). Поздний успешный
  init в медленном полле доподписывает writeback.
  file: `bridge_mr02m.py`.
- **Fast Modbus после setup берёт тип модуля с железа, не из YAML.**
  Регистрация FMB раньше замораживала YAML (стенд 1.135 `mr02m-COM3-10`:
  в YAML 16ДО, модуль отвечает 6DO8DI — в шину уходили 16 coil-событий).
  `configure_all` перечитывает диапазоны у поллера.
  file: `bridge_fmb.py`, `bridge_mr02m.py`.
  Стенд: `/etc/sa02m-modbus-mqtt.yaml` у `mr02m-COM3-10` выставлен
  `module_type: 1` (состояние платы, не git).

---

## 1.0.6.43 - Зуммер из облака звучит, даже когда шину держит ПЛК (сентябрь 2026)

### MQTT и телеметрия

- **Команда `beeper` из облака, Алисы или сценария больше не отклоняется при занятой шине.**
  Демон пишет тот же файл-перекрытие на 7 с и запускает того же работника, что и кнопка
  «Бипер» в веб-панели, — зуммер звучит, а MPLC4 шину не отдаёт. До этого релиза такая
  команда возвращала отказ: панель умела обходить занятую шину, а облако нет.
  Решение Оператора; поведение описано в `docs/MQTT_TOPICS.md` §«Занятая шина».
- **Расширение ровно на один канал.** `do` и `alarm_led` при занятой шине по-прежнему
  отклоняются — панель отклоняет их так же, и дискретный выход коммутирует реальное
  оборудование, а не подаёт импульс на семь секунд. Это закреплено проверкой, которая
  краснеет, если обход когда-нибудь распространят на другие каналы.
- **Видимое изменение для тех, кто читает ответы.** Клиент, трактовавший прежний отказ
  как «плата занята», такого отказа на `beeper` больше не увидит. И у файла-перекрытия
  теперь два писателя — веб-интерфейс и демон; запись осталась атомарной, последний
  пишущий выигрывает со своим сроком, демон не читает своё значение обратно как
  доказательство и не удаляет файл.

---

## 1.0.6.42 - Команды управления железом попадают в те выводы, что есть на плате (сентябрь 2026)

Релиз состоит из одной правки и её последствий. Она нашлась разбором того, почему
стендовая плата 1.136 трижды сбрасывалась посреди установки.

### Управление аппаратной частью

- **Команда «пикнуть» переключала дискретный выход.** Демон `sa02m-modbus-mqtt`, который
  обслуживает топики `/devices/<id>/controls/{do,beeper,alarm_led}/on` — а это путь, по
  которому ходят облако, Яндекс Алиса и карточка «Умный дом», — держал карту выводов
  **зашитой в коде** и не открывал `/etc/sa02m_hw.conf` вовсе. Карта была сдвинута: `do`
  писал в бит аварийного светодиода, `beeper` — **в бит дискретного выхода**, `alarm_led` —
  в бит зуммера. На объекте этот выход коммутирует настоящее оборудование.
- **И полярность была обратной.** Выходы расширителя активны низким уровнем — так их
  понимают и веб-интерфейс, и скрипт раннего старта, и обработчик зуммера. Демон выставлял
  вывод в единицу для включения, то есть выключал его. Сдвиг вместе с инверсией означает,
  что исправление одной только карты оставило бы все команды перевёрнутыми.
- Теперь карта, полярность, шина, адрес и режим работы читаются из
  `/etc/sa02m_hw.conf` — того же единственного дома, что читает веб-интерфейс. Канал,
  для которого настройки нет или она не разбирается, **отклоняется с записью в журнал**, а
  не пишется в угаданный вывод. `SA02M_HW_BACKEND=disabled` теперь действительно означает,
  что демон не трогает шину; `gpio_sysfs` отклоняется с указанием слоя, который его умеет.
- **Демон берёт блокировку шины**, которую до сих пор честно брал только веб-интерфейс, и
  соблюдает те же признаки занятости (`SA02M_I2C_OWNER_*`). Без неё он мог вклиниться между
  чтением и записью соседа по регистру — MPLC4, CGI или обработчика зуммера. Ожидание
  ограничено настройкой, по истечении команда отклоняется, а не ждёт дольше: эти обработчики
  живут на единственном сетевом потоке MQTT, и команда, уснувшая на блокировке, усыпляет
  вместе с собой keepalive.
- **Два места записывали симптом как правду о железе** и исправлены: и код преобразователя
  Алисы, и контракт утверждали, что «выход `alarm_led` у СА-02м включает зуммер при нуле» —
  ровно то, что производит сдвиг вместе с инверсией. Если вы вручную ставили `inverted: true`
  на эти каналы, чтобы обойти дефект, снимите флаг: теперь он даст обратное чтение.

### Что это значит для работающих плат

Кнопки в веб-интерфейсе работали правильно всегда — CGI читает карту из конфигурации. Неверен
был только путь через MQTT. Если сценарий, облако или Алиса подавали у вас «бипер», а
срабатывал дискретный выход — это оно.

---

## 1.0.6.41 - Песочница сценариев, сцены в Алисе, комнаты, широкий архив Carel, установщик переживает сброс (сентябрь 2026)

Релиз собран из рекомендаций аудита 1.0.6.34→1.0.6.38, разбора инцидента на стенде
1.136 (8D) и встречного ТЗ облачной сессии по песочнице сценариев.

### Сценарии (sa02m-rules)

- **Песочница: политика исходящего HTTP выровнена с облаком.** Цели в собственной сети
  (RFC1918/ULA) РАЗРЕШЕНЫ — вебхук на свой NAS или панель законен; отказ остаётся по
  loopback во всех написаниях (`2130706433`, `0177.0.0.1`, `127.1`, `[::1]`,
  `[::ffff:127.0.0.1]`), link-local и `169.254.169.254`, multicast/reserved,
  `0.0.0.0/8`, именам `localhost` и `*.localhost`, `user:pass@`, не-http(s) и URL
  длиннее 500 символов. Allow-list `/etc/sa02m-rules/http-allow.json` теперь служит для
  явного РАЗРЕШЕНИЯ loopback-цели, а не запрета частной сети. Адрес IPv4, вложенный в
  IPv6-обёртку (mapped, 6to4 `2002::/16`, Teredo `2001::/32`), судится по вложенному
  адресу: `http://[2002:7f00:1::]` — это 127.0.0.1 (найдено облачной сессией на 55
  формах URL сразу после того, как разрешение локальной сети открыло эту щель).
  file: `http_guard.py`, `docs/contracts/cloud-scenarios.md`, `docs/threat-model.md`.
- **Предел 8 исходящих запросов на один прогон сценария** (действие `http` и `Http` в
  песочнице делят счётчик, вложенные сцены включены; отклонённый вызов тоже тратит
  бюджет). Замер до правки: один прогон отправил 50 из 50 запросов на loopback-сервер,
  блочное действие — 19 из 19, единственной границей был `MAX_ACTIONS`.
  file: `store.py`, `engine.py`, `code_runner.py`.
- **Публикация в MQTT проверяет `device`/`cap` там, где собирается топик** — последний
  забор перед проводом, общий для путей `code` и `block`: раньше шесть кривых пар имён
  доходили до провода (`/devices/x/controls/y/on/#/controls/on_off/on`).
  file: `service.py`.
- **Функции из общей библиотеки снова видят `Hub`/`Notify` и друг друга** — раньше
  `name 'Notify' is not defined`: тело и библиотека исполнялись в разных пространствах
  имён. Все запреты песочницы перепроверены и внутри библиотечного кода.
  file: `code_runner.py`.
- **Юнит `sa02m-rules.service`: `CPUQuota=50%` и `TasksMax=32`** сверх ограничений
  памяти и изоляции 1.0.6.39. file: `etc/systemd/system/sa02m-rules.service`.
- **Журнал запусков вынесен из документа сценариев** в `/etc/sa02m-rules/runs.json` и
  пишется пакетно — раз в 5 с или каждые 32 записи, сразу после «запустить сейчас» и при
  остановке службы. Запуск сценария больше не переписывает и не fsync-ает весь документ
  (правило «движение → свет» на 1 Гц давало одну полную запись на eMMC в секунду) и не
  заставляет службу перечитывать документ. Старый документ переносится один раз при
  старте; формат ответов облаку не изменился. При сбое теряется не более 5 с записей.
  file: `store.py`, `engine.py`, `service.py`.

### Умный дом · Алиса

- **Сценарий, помеченный «в Алису», становится устройством.** Виртуальный выключатель
  `devices.types.switch` с идентификатором, привязанным к плате (`scene-<sn>-<sid>` —
  две платы на одном аккаунте не сталкиваются), в комнате из `captured_from.room_id`;
  «включи» запускает сценарий, «выключи» гасит выходы, которые он включил, и снимает
  отложенное завершение. Снятие метки, выключение или удаление убирают устройство при
  следующем обновлении списка; перезапуск служб не требуется. Поля `alice_expose` и
  `captured_from` перестали быть мёртвыми. Вкладка «Умный дом» показывает такие сцены
  отдельными строками со значком «сценарий» и счётчиком.
  file: `scene_devices.py`, `device_registry.py`, `reload_watch.py`, `smarthome.js`,
  `i18n.js`, `index.html`, `docs/contracts/alice-mqtt-mapping.md`.
- **Команда запуска сценария по MQTT** (`/devices/sa02m-rules-<sid>/controls/run/on`)
  принимается только для ЖИВОЙ сцены: из локальной сети нельзя запустить `block`-сценарий.
  file: `engine.py`, `service.py`, `docs/contracts/cloud-scenarios.md`.
- **Комнаты: четыре дефекта членства.** Правка комнаты у существующего устройства
  обновляла `room_id`, но список `room.devices` продолжал называть старую комнату;
  `room_id` несуществующей комнаты сохранялся висячей ссылкой, а «без комнаты» писалось
  пустой строкой; переименование комнаты СТИРАЛО её список устройств. Теперь членство
  синхронно с обеих сторон одним общим блоком перепривязки, неизвестная комната
  отклоняется (`invalid_room`), «без комнаты» удаляет ключ, а тело без `devices`
  сохраняет список. Первые два дефекта нашла и починила облачная сессия, правка
  портирована на текущую линию. file: `config/api.py`, `config/models.py`,
  `docs/contracts/alice-mqtt-mapping.md`.

### Устройства

- **Архив Carel — широкая таблица:** одна строка на такт вместо одной на метрику.
  Замерено на стенде 1.135 при обновлении: 504 903 длинных строки → 84 390 широких,
  сжатие 6,0:1 — то есть в среднем шесть значений на такт. Схема держит 13 метрик
  (`CAREL_COLUMNS`), в архиве стенда встретились 11 из них, и записываются не все
  сразу: пустая ячейка такта остаётся `NULL`, а не занимает строку.
  Переход выполняется один раз автоматически при
  первом открытии базы новой версией; старая таблица сохраняется как
  `carel_samples_v1` (путь отката) и будет удалена в 1.0.6.42. Обрыв питания посреди
  переноса откатывает его целиком.
  **Цена перехода растёт линейно — около 23 мкс на строку** (замер на 1.135:
  125 тыс. → 2,8 с, 250 тыс. → 6,9 с, 505 тыс. → 11,5 с). На время переноса база
  заблокирована, поэтому логгер ждёт на своём 30-секундном таймауте: до ~1,3 млн строк
  он дожидается и пишет уже в широкую таблицу, а на архиве в несколько миллионов строк
  таймаут истекает и часть тактов теряется, пока идёт перенос. Данные при этом целы —
  теряются отдельные 10-секундные отсчёты, а не архив. Разбить перенос на порции —
  `.ai-dev/backlog.md`.
- **График и Excel Carel считает общий движок метрик**, а не отдельная ветка кода:
  появилась обычная группа `group=ahu`, ответ `kind=carel` сохранил форму. Два видимых
  отличия: значения округляются до точности метрики (как у ДТВ и СЭ), а неизвестная
  метрика отвечает ошибкой вместо пустого графика.
- **Перенос архива с eMMC на USB/SD** приводит источник к новой схеме до слияния —
  иначе строки Carel переносились бы без значений.
- `device_history_db.py` (2226 строк) разделён на восемь модулей по ответственности за
  постоянным фасадом: поведение не изменилось (доказано сравнением AST и одинаковым
  набором тестов). file: `sa02m_devices/history_*.py`, `docs/contracts/carel-ahu.md`.

### Установщик и обновление

- **Модуль устройств больше не обрывается на каждой полевой плате.** Помощник
  «перезапустить службу, если она работает» спрашивал `systemctl is-active` о службе,
  которой на плате нет; та отвечает кодом 4, и под `set -euo pipefail` это убивало весь
  модуль. Последствие: `11-devices.sh` молча заканчивался раньше времени и не обновлял
  проксирование nginx на `/api/devices*` — на любой плате без стендовой службы
  `sa02m-stand-api`, то есть на всех полевых, начиная с 1.0.6.39. Найдено на стенде
  1.136 при проверке этого релиза (`bash -x` показал `rc=4`), закрыто на месте общего
  помощника; тот же скрытый капкан снят с модулей облачного агента и сценариев.
- **Путь самообновления платы тоже пишет атомарно.** Семь мест в
  `sa02m-web-update-apply.sh` — том самом скрипте, который плата запускает, чтобы
  обновить себя, — ставили файлы обычным `install -m`, а следом правили их `sed -i` на
  месте: два окна вместо одного. Среди целей
  `/usr/local/lib/sa02m-web-auth-lib.sh`, который подключает каждый CGI: порванная
  запись туда убирает веб-интерфейс целиком. Теперь файл собирается во временном имени
  рядом, там же нормализуются переводы строк, и только переименование трогает живой
  путь. Попутно закрылась отдельная опасность: один из семи файлов —
  `/usr/local/sbin/sa02m-web-update-apply`, то есть скрипт перезаписывал собственный
  работающий образ, а bash читает файл по мере выполнения; переименование даёт новый
  inode и оставляет запущенный процесс со своим.
- **Файлы юнитов и helper-скриптов ставятся атомарно** (131 место): аппаратный сброс
  посреди установки больше не оставляет пустой файл, который systemd читает как
  «замаскирован» — так на стенде 1.136 пропал прошивальщик.
- **Общие пакеты Carel/LED ставятся перед мостами, которые их импортируют**; после
  каждого модуля установщик делает `sync` — обрыв теряет один модуль, а не пять минут
  записей (на 1.136 мост 119 раз падал на импорте из недописанного пакета).
- **Пустой файл юнита — обрыв установки, а не решение оператора:** служба
  переустанавливается вместо того, чтобы «сохранить маску».
- **Пост-проверки офлайн-обновления:** замаскированная или пустая core-служба — FAIL,
  даже если до обновления она не работала (на 1.136 отчёт написал «состояние
  сохранено» над мёртвой службой).
- **`install.sh` запускается в отдельной сессии** (`setsid`, stdin из `/dev/null`) —
  закрытая SSH-сессия больше не может убить установку.
- **На время установки снимается PID1-watchdog systemd**, причём значение читается
  обратно и возвращается на выходе: менеджер, который принял запись и ничего не
  изменил, теперь виден. Тот же общий код заменил недействующую гарантию в OTA-runner'е
  и в скрипте заводского сброса (там же появилась ловушка сигналов: SIGTERM оставлял
  watchdog выключенным без хозяина). file: `scripts/lib.sh`, `install.sh`,
  `etc/sa02m-update-runner.sh`, `etc/sa02m-factory-reset-runner.sh`,
  `docs/agent-rules/web-code-rigor.md`, `docs/contracts/installer-refresh-policy.md`.

### Веб-интерфейс

- **16 ссылок на необъявленные CSS-токены** (`--accent`, `--font-mono`, `--muted`,
  `--panel`, `--text-muted`) больше не наследуют случайное значение: `--font-mono`
  объявлен, остальные переведены на существующие токены обеих тем. Видимо: значения
  MQTT моноширинные, рамка фокуса и головка спиннера — цвета акцента, служебный текст
  приглушён, у карточки опроса появился фон, кольцо спиннера стало видимым. Контраст
  проверен в обеих темах (6,33:1 тёмная / 5,99:1 светлая на карточке и выше).
  file: `main.css`, `index.html`, `login.html`.

### Качество

- Новые строки реестра: `install-atomic`, `installer-order`, `offline-update-wrapper`,
  `watchdog-hold`, а `css-token-fallback` из отчётного режима переведён в отказ.
  Два из новых харнессов сами оказались «полыми» и были найдены мутацией: один читал код
  возврата с конвейера, второй пропускал повторно внесённое `=15s`.
- `covers` расширены там, где строка проверяет чужой файл: `py-unit-alice` →
  `opt/sa02m-rules/`, `py-unit-devices` → `docs/contracts/carel-ahu.md`, `py-unit-rules`
  → `docs/contracts/cloud-scenarios.md`, `watchdog-hold` → скрипт заводского сброса.
- `comment-mutation-proof`: 45 мутаций, каждая роняет свой гейт.

## 1.0.6.40 - Окно ленты во вкладке прошивальщика, рекомендации аудита, штамп версии runner'а (сентябрь 2026)

### Устройства RS-485 (flasher)
- **Светодиодная лента (RGBW_WS2812, тип 120) — окно настройки «как во флешере».**
  Строка `LED` в результатах сканирования открывается двойным кликом; вкладки
  Сведения · Сеть · RGBW каналы · Входы DI · Адресная лента · Сцена повторяют страницы
  десктопного прошивальщика: режим и уровни ШИМ с цветовым кругом и телеметрией (ток,
  NTC, VLED); режим и антидребезг входов DI; тип ленты, формат, порядок цветов, число
  светодиодов, гамма, тип матрицы, развёртка, число матриц и режим эффекта на матрицах
  (+ блок канала 2 в двухканальном режиме) одной кнопкой «Применить»; сцена — источник,
  82 эффекта по 10 группам, скорость, яркость, плотность и параметры эффекта (рег. 455)
  по раскладке карты, слот Flash и цикл, Пуск/Стоп/Обновить/Загрузить Flash; карточки
  бегущей строки, цветов текста, часов («Время с ПК», «Сбросить»), метеостанции и
  индикатора линии (4 слота + прослушка полей) появляются только для эффектов, которые
  их читают. Каждая запись идёт через `POST /device_config/led_write` под арендой порта;
  браузер карту регистров не хранит — списки, группы эффектов и раскладка 455 приходят
  в снимке. Фоновый опрос сцены читает только базовый блок 400×20. Не рисуется:
  загрузка EXFX, safe-state ШИМ 503..506, Scale 460 (прошивка его не читает).
  Контракт: `docs/contracts/led-mb2ws.md` §3 «Окно фронтенда».
- **Демон.** Снимок ленты несёт списки выбора, группы эффектов, раскладку 455 текущего
  эффекта, подсказки по стилям текста, цвета в `#RRGGBB`, NTC/VLED в °C/В и биты
  развёртки 418 именованными полями; `pwm {color}` пишет тройку R/G/B, `scene`/`play`
  принимают `fx_aux`/`fx_density` незапираемой второй операцией. Скан предлагает ленте
  окно настройки (`scanner.py`; `test_led_scan.py::TestConfigWindowEligibility`
  переписан на противоположное утверждение — сознательно).
- **Гейты.** Новая строка `js-unit-led-window` (паритет алиасов/вкладок/действий с
  демоном, id-контракт, hide-don't-grey, живой патч, i18n в обе стороны);
  `py-unit-flasher` 519 → 533.

### Обновление
- Runner сообщает свою версию из штампа `/var/lib/sa02m-update/runner.version` — «какой релиз установил runner» — вместо развёрнутого `VERSION`. Штамп пишут все точки установки runner'а: `03-webserver.sh`, `update-www-only.sh` (при наличии `etc/`) и сам runner при OTA/оффлайн-пакете — через журнал транзакции, так что откат возвращает старый штамп вместе со старым бинарём. Доставка `www/` без `etc/` больше не завышает версию runner'а на плате со штампом (пункт 6 ревью 1.0.6.39); плата без штампа читает `VERSION`, как раньше. Гейты: `runner-version-stamp` (новый), `py-unit-update` (штамп → VERSION → пол), `update-deploy-skip` (случай 4b/5b: штамп через журнал + откат).
### MQTT
- Значения каналов, кольцо наведения `±` и разделители строк (таблица устройств, строки каналов, монитор топиков) — темовые токены вместо несуществующих `--err`/`--accent`/`--border-faint`/`--bg-code`: жёсткие фолбэки светились одинаково в обеих темах (в светлой значение 3.04:1, разделители невидимы). Теперь ошибка `--red` (4.55:1 тёмная / 5.84:1 светлая), значение `--cyan` 8.57:1 / `--cyan-hover` 5.36:1, новый токен `--border-faint` в обеих темах. Гейт `css-token-fallback` (новый): фолбэк `var(--x, …)` обязан называть токен из `:root`.
### Устройства
- Подписи графиков Carel (Приток, Обратка, Помещение, Улица, Уставка, Приток вент., Вытяжка, Ступень вент., Тревог, Установка вкл.) переводятся в EN-интерфейсе — записи DICT + тест `test_carel_labels_i18n.py` (читает `CAREL_METRIC_META` и словарь).
- Логгер: детекторы событий Carel и СЭ открывают SQLite один раз за тик вместо двух (проверка `sqlite_master` на уже открытом соединении вместо безусловного `ensure_schema()`; тик 1 Гц — 3 открытия вместо 5); `test_sqlite_opens_per_tick.py`.
### Качество
- `cache-bust-r` (новый): изменённый статический ресурс обязан нести новую пару `?v=`+`&r=` относительно опубликованного состояния ветки (`origin/<версия>`), иначе предыдущего релиза; проверяются `index.html`, `login.html` и `?v=` в ES-импортах.
- `web-bus-mode-bacnet` (новый): путь записи рег. 122 (`write_bus_mode` флешер-демона) проверяется поведенчески с подменой транспорта (отказ до открытия порта на мусор, отказ семействам без селектора, ровно одна FC06 в 122, ошибка транспорта → RuntimeError/409) плюс привязка маршрута `/bus_mode`.
- Контракты `module-config-ai`, `template-device`, `fmb-event-wire`, `cloud-enrollment`, `devices-mr-history` перечислены в `covers` строк, чьи тесты их проверяют; честные пределы (прошивочные швы, веб-триггер облака без поведенческого теста) записаны в самих контрактах.

## 1.0.6.39 - Аудит линии 1.0.6.34→1.0.6.38: безопасность движка сценариев, XSS в пикере, архив Carel, честные гейты (сентябрь 2026)

Еженедельный аудит 24 коммитов 1.0.6.34→1.0.6.38 (Cursor + ручные), ушедших без
плана и ревью по протоколу: 6 срезов, 110 находок, 15 блокеров/HIGH закрыто
здесь; отложенное — в `.ai-dev/backlog.md` с причинами. Полный гейт на 1.0.6.38
был красным (build 61/66, review 5/8); на 1.0.6.39 — зелёный.

### Сценарии (sa02m-rules) — по аудиту 1.0.6.34→1.0.6.38, срез A
- **Безопасность движка.** `type=code` исполняется под жёстким лимитом времени `RUN_S`
  (SIGALRM-таймер в основном потоке демона, `sys.monitoring`-часы вне его — оба
  поднимают исключение повторно; резервный `sys.settrace`-хук срабатывает один раз,
  но проглоченный тайм-аут всё равно журналируется): бесконечный цикл,
  присланный из облака, больше не вешает движок вместе с аварийными авто-выключениями —
  сценарий завершается с `last_error="timeout"`. Закрыта утечка состояния через
  `'{…}'.format(Hub)` (`.format`/`.format_map` запрещены в песочнице, `%`-форматирование
  остаётся). Действие `http` и `Http` в песочнице больше не ходят на loopback / LAN /
  link-local и не принимают `user:pass@`: хост резолвится, ≤3 редиректов, ≤64 КиБ
  ответа, allow-list Оператора `/etc/sa02m-rules/http-allow.json`. `cap` валидируется
  по charset как `device` (wildcard из облака ронял `publish` из `on_boot` в
  бесконечный restart-loop); сбой publish больше не выходит из `on_boot`/`tick`.
- **Юнит.** `sa02m-rules.service` получил блок паритета с `sa02m-cloud-control` /
  `sa02m-alice-client` (`User=root`, `NoNewPrivileges`, `ProtectHome`, `PrivateTmp`) и
  сверх него `ProtectSystem=strict` с `ReadWritePaths=/etc/sa02m-rules`; отсутствие
  `paho-mqtt` (optional-tier) — штатный standby (exit 0), а не restart-storm каждые 5 с.
  `WatchdogSec` сознательно не добавлен: демон не линкует systemd.
- **Поведение.** Событие `end` (авто-выключение) пишет мимо окна 8 записей / 10 с —
  под посторонним трафиком оно молча терялось при опубликованном «таймер завершён»;
  отказ записи журналируется (`end write refused`). Контрол зеркала `remaining_s`
  переименован в `end_after_s` (значение никогда не отсчитывалось вниз — публикуется
  `after_s` при взводе и `0` при срабатывании/сбросе). Счётчики кнопок MR-02m срабатывают
  только на инкремент: сброс счётчика (перезагрузка модуля, обновление прошивки) больше
  не включает выход, переполнение uint16 65535→0 — одно нажатие. Лимит 64 сценариев
  действует и на одиночный upsert (основной путь), и на итог batch-upsert (`too_many`);
  ряд с более чем 8 записями отклоняется на валидации (`too_many_writes`) вместо
  половинного применения при исполнении (`MAX_WRITES` — одна константа для store и
  движка). В batch-upsert и replace сгенерированный id никогда не совпадает с явным id
  той же пачки (раньше строка без id молча перезаписывалась соседней с тем же id — по
  ревью 1.0.6.39, N2). MQTT-сообщения применяются на главном потоке по тику (сетевой поток paho
  только ставит в очередь, `INBOX_MAX=4096`). Файл хранилища сохраняется с правами 0644,
  как ставит инсталлятор.
- **Контракт / модель угроз.** `docs/contracts/cloud-scenarios.md`: разделы «Outbound
  HTTP» и «Restricted Python», единая константа `MAX_WRITES`, charset имён, «единственный
  путь записи — обработчик Socket.IO» (CGI-пути нет), `alice_expose`/`captured_from`
  помечены «принимаются, пока не используются» (решение Оператора A14 открыто).
  `docs/threat-model.md`: граница «облако → сценарный движок» (§3) и четыре abuse-case
  (§4) с честным остатком (root-процесс, C-вызов вне дедлайна, DNS-rebinding).

### Качество
- Новая строка `py-unit-rules` (`opt/sa02m-rules/tests`, 103 теста): до этого ни один
  beat не запускал тесты движка — не было `tests/__init__.py`, стандартная форма
  `discover` не импортировалась, а контракт называл их «валидирующими».
- Гейт `telemetry-device-id-contract`: единственный фильтр `sa02m-bridge` заменён
  именованным списком санкционированных префиксов подсистем (`sa02m-bridge`,
  `sa02m-rules-`) с проверкой на пустое исключение (запись, ничего не исключающая,
  роняет гейт); виртуальные устройства сценариев `sa02m-rules-{id}` — канон
  `docs/MQTT_TOPICS.md`, retained на платах с 1.0.6.37 — больше не читаются как
  ретировавшийся id телеметрии.

### Умный дом · Алиса

- Привязка вентустановки Carel теперь действительно получает облачные показания состояния (состояние установки, статус, тревога, насос, текст тревоги, обратная вода, клапан, вентилятор) при сборке каталога, а датчики улицы/помещения привязываются только пока мост видит их живыми (кэш `/run/sa02m-modbus-mqtt`): модуль `ahu_status` из 1.0.6.36 не имел вызывающего кода — заявленное там поведение не поставлялось. Документ привязок при этом не переписывается.
- Запись документа привязок сериализована: CGI, оба клиента (переименование/комнаты/группы из облака) и автодобавление ДТВ/СЭ держат один советующий `flock` — параллельная правка больше не теряется молча.
- Медленное рукопожатие Socket.IO различается по типу исключения, а не по строке библиотеки; текст библиотеки закреплён тестом (пропуск с причиной, если python-socketio не установлен).
- Обход каталога при каждом MQTT-сообщении убран: проверка «устройство недоступно» выполняется только по топикам `/meta/error`, автодобавление читает `/etc` не чаще смены файла.
- `sa02m_alice_topics.cgi`: бюджет 15 с вынесен в константу `TOPICS_CGI_TIMEOUT_S` (переопределение `SA02M_ALICE_TOPICS_TIMEOUT`), новый тест-стенд `alice-topics-cgi` гарантирует ровно один JSON-объект в ответе (класс дефекта 1.0.6.38 «два объекта подряд»).
- Ограничение: не более 64 комнат и 64 групп (`too_many`), чтобы облако не могло бесконечно расширять документ на флеш-памяти платы.
- Отвязка по ответу шлюза «404 controller not linked» принимается только по `https` и только из JSON-поля `detail`.
- Контракт `alice-mqtt-mapping.md`: возвращён лимит Callback-ленты шлюза (30 POST / SN / 60 с) и описано, как под него укладывается минутный снимок.

### Веб-интерфейс

- **Безопасность.** Окно «Комнаты и устройства»: выбор канала подставлял названия из инвентаря в HTML-атрибуты без экранирования кавычек — строка с `"` из живого кэша моста (его наполняет брокер в локальной сети) закрывала атрибут и добавляла свой обработчик (аудит C4). Введён `escAttr()` для атрибутов, все места в `smarthome.js`/`rs485.js` переведены; новая проверка `no-eschtml-in-attr`; `sh-modal-layout-smoke` проверяет топик с кавычкой по разобранному DOM.
- Карточки «Яндекс Алиса» и «Облако»: постоянные пояснения — строка «Причина» при отвязке, «Сначала привяжите устройство к облаку», ошибка блока «Управление из облака» — снова живут на карточке, а не в 5-секундном уведомлении, которое в 1.0.6.38 показывалось один раз за сессию (C1/C2). Уведомлениями остаются только результаты действий («Сохранено», ошибка запроса).
- «Обновление веб»: `web_update_apply.cgi` отказывает в запуске, если сведения проверки нечитаемы, без метки времени или старше 24 ч (`E_CHECK_STALE` — «нажмите «Проверить»»), и по-прежнему при «нет новее» (`E_NO_UPDATE`); раньше любая ошибка чтения РАЗРЕШАЛА запуск root-обновления (C10). Фронтенд различает оба кода своей строкой статуса; признак «нет обновлений» берётся из данных проверки, а не из текста на экране (C9). Контракт `docs/contracts/web-update.md`; тесты `test-web-update-semver` и `web-update-apply-guard` в реестре (C6). Выключенная кнопка «Применить» учтена в `ui-layout` как неактивный элемент (C3).
- Устройства: пилюля «авария» у карточки Carel — токены обеих тем (4.91:1 тёмная / 4.99:1 светлая) вместо несуществующего `--danger` (C5).
- Окно «Комнаты и устройства»: загрузка инвентаря ограничена 8 с и не дублируется; если CGI завис, строка привязки всё равно появляется, канал вводится вручную (C7). Заголовки групп выбора канала и чип «Все» переведены; проверка i18n теперь видит строки таблиц `label:` в `app/*.js` (C8).
- Документация: параметр `&r=` описан в `sa02m-domain.md ## Version discipline` (C11); правило экранирования по контексту в `web-code-rigor.md`.

### Обновление · offline-пакет и runner

- **Runner сообщает свою настоящую версию.** `UPDATER_VERSION` выводится из
  развёрнутого `www/network_config/VERSION`, а не из штампа `1.0.5.66`, который
  каждая плата сообщала с 1.0.5.69. Без этого порог `MIN_UPDATER` пакера нельзя
  было поднять (любое поднятие отвергало пакет на **каждой** плате с
  `E_COMPAT`), и уровень «опциональных ключей» манифеста был декоративным.
  Поднимать порог — только когда весь обновляемый парк на ≥ 1.0.6.39.
  file: `etc/sa02m-update-runner.sh`, `opt/sa02m-update/tests/test_validate_package.py`.
- **Откат после провала health-гейта снова перезапускает службы.** Раньше
  `rollback_from_journal` восстанавливал только файлы: юниты, которые apply
  перезапустил (с 1.0.6.37 их 8), продолжали держать в памяти НОВЫЙ код поверх
  СТАРЫХ файлов до перезагрузки. Теперь после восстановления — `daemon-reload`
  и те же наборы `restart[]` / `restart_if_active[]` / `restart_if_changed{}`
  с той же дисциплиной never-widen; без манифеста — запись в лог, ничего не
  трогается. file: `etc/sa02m-update-runner.sh`.
- **Пакер честно говорит, чего в пакете нет.** При замороженном v1 в stderr
  печатается одна строка: какие ключи опущены и что пакет не включает ни
  одного юнита (`sa02m-dns-ensure.service` на такой плате включает
  bootstrap-шим `sa02m-eth-coldboot.sh`). Окно валидаторов, отвергающих
  опциональные ключи, во всех трёх домах названо верно: **1.0.5.69–1.0.6.36**
  (не 1.0.5.66 — у runner'а < 1.0.5.69 валидатора нет). Гейт
  `iface-dns-ensure`, красный с 1.0.6.37, снова зелёный честно: офлайновая
  половина проверяет запись в блоке уровня пакера, сам уровневый гейт и вызов
  шима, а не запись, которой пакер пока не пишет.
  file: `scripts/pack-offline-update.py`, `usr/local/sbin/sa02m-eth-coldboot.sh`,
  `scripts/dev/test-iface-dns-ensure.sh`, `docs/OFFLINE_UPDATE_PACKAGE_V1.md`,
  `docs/deployment.md`, `docs/contracts/boot-network-dns.md`.
- **Гейт `update-conditional-restart` зелёный и на Windows.** Два класса
  окружения git-bash (CRLF из stdout Windows-CPython и MSYS-преобразование
  аргумента `/opt/…`) нормализуются в самом харнессе, runner не тронут; рецепт
  drive-to-failure приколочен к `1295837~1`, а не к `main`; добавлен прогон 5
  (откат перезапускает службы). file: `scripts/dev/test-update-conditional-restart.sh`,
  `.ai-dev/notes/quality-gate-environment.md`.

### Установщик

- **Docker действительно выключен после первой установки.** Состояние юнита
  снимается ДО установки пакета `docker.io`: postinst пакета кладёт unit-файл и
  включает службу, а «первую установку» apply видит только по отсутствию файла
  — при захвате после пакета автозапуск сохранялся как «решение оператора».
  Заявлено с 1.0.6.37, верно с 1.0.6.39; приколочено случаем 13 харнесса
  `installer-svc-helpers`. file: `scripts/12-docker.sh`,
  `scripts/dev/test-installer-svc-helpers.sh`, `docs/contracts/installer-refresh-policy.md`.
- `/etc/default/sa02m-devices` в заголовке говорит, что принадлежит репозиторию
  (установщик и обновление переписывают его; переопределение — через
  systemd drop-in); у перезапуска стендового `sa02m-stand-api` в `11-devices.sh`
  назван его единственный дом. file: `etc/default/sa02m-devices`, `scripts/11-devices.sh`.

### Алиса / Облако

- **Статус `disabled` не затирает свежую запись клиента и не молчит об ошибке.**
  `sa02m-alice-web-trigger.sh` пишет запасной `status.json` только если файла
  нет или он старше вызова (клиент, перезапущенный с выключенным флагом, пишет
  свой — богаче), а провал записи уходит в `logger`. Харнесс handshake
  прогоняет обе ветки (Яндекс и облако) и проверяет ключ флага, который читает
  карточка. file: `usr/local/sbin/sa02m-alice-web-trigger.sh`,
  `scripts/dev/test-alice-reload-handshake.sh`.

### Документация и процесс

- `docs/contracts/bench-board-target-state.md` → `docs/bench-board-target-state.md`:
  это runbook стенда (ни гарантии, ни проверяющего теста, refresh к нему не
  сходится), а не контракт. Ссылки обновлены.
- Cursor получает те же правила, что и остальные агенты: новый
  `.cursor/rules/sa02m_project_rules.mdc` указывает на `docs/agent-rules/` и
  `CLAUDE.md`; из `sa02m_agent_ssh.mdc` убраны продублированные IP, учётные
  записи и отпечаток host-key (единственный дом —
  `docs/AGENTS_SSH_AND_DEVICE_ACCESS.md`); строка `.cursor/rules/` в карте
  инструментов.

### Устройства

- **Архив Carel хранит состояние установки и общую аварию.** В `carel_samples`
  добавлены `alarm`, `alarm_count`, `unit_on`, `plant_state` (код 0 стоп / 1
  работа / 2 авария); в корзине графика для них берётся максимум, так что интервал
  с аварией красится аварией, а не средним. Момент неисправности пишется в журнал
  событий на каждом такте логгера: `carel_alarm_on` / `carel_alarm_off` и
  `carel_plant_state` («было → стало»); `history?kind=carel` отдаёт их вместе с
  сериями (`events[]`), `events` принимает `t0`/`t1`/`kinds`.
- **Перенос архива eMMC → USB/SD нёс только ДТВ и СЭ.** Строки MR-02m, Carel и
  журнал событий терялись при каждом переносе; один список таблиц
  (`HISTORY_TABLES`) теперь общий для проверки «пусто?» и слияния.
- **Карточки Carel — первыми в сетке и не снимаются** (решения F2/F5 от
  2026-09-03 восстановлены): архив ведётся всегда; устаревшая пометка «снято» из
  конфига 1.0.6.35–38 игнорируется.
- Тик логгера вынесен в `logger_tick()` и покрыт тестом: выпавшая запись любой
  таблицы — красный тест.
- **Журнал событий хранится 365 дней** (решение F3 от 2026-09-03 восстановлено):
  строки `device_events` больше не удаляются вместе с 30-дневными выборками —
  авария полугодовой давности остаётся в журнале и на графике. Свой порог
  `STAND_DEVICES_EVENT_RETENTION_S`; сбой очистки журнала пишется в лог, а не
  скрывается за нулём.

### MQTT

- **Сбой блочного чтения счётчиков нажатий больше не красит все `di_N_*` в
  `r`** — событие шины, не канала (как DO/DI/AO с 1.0.6.36); счётчик сбоев и
  отключение до перечитывания режимов сохранены. Цена опроса кнопок описана в
  `MQTT_TOPICS.md` (3×FC04 за проход + 1×FC03 / 60 с).
- **Скан: сигнатура важнее Input-регистра 0** и для кода 120 — чужой ответ на
  общей линии не превращает модуль МР-02м в ленту (правило прошивальщика).
- `signature_is_led` в скане запасную копию списка сигнатур использует только без
  пакета `sa02m-led`; ошибка в общем доме больше не маскируется. Скан добавлен в
  сверку `led-shared-home`.

### Лента

- **Восстановление YAML-регистров ограничено тремя попытками**: при стойкой ошибке
  записи батч под скобкой 410 больше не выдаётся каждые 2 с. Docstring называет все
  четыре регистра (418, 494, FX id, яркость). Пример YAML — одна форма на факт, с
  комментарием о приоритете.
- Контракт `led-mb2ws.md` описывает реальную форму `POST /device_config/led_write`
  (тело, параметры действий, ответ, коды ошибок).

### Аудит · сквозное
- Бэклог: две записи, уже закрытые деревом (`run.mjs --touched`, полуночный флейк),
  помечены RESOLVED; семь новых записей (контракты без проверяющей строки, гейт
  `&r=`, решение по `alice_expose`, цена опроса кнопок, форма таблицы Carel,
  батчинг журнала сценариев); запись о принятом риске учётных данных стенда
  называет все свои дома. Исправлены записи прошлых релизов: 1.0.6.33 (модуль ленты
  был на стенде), 1.0.6.36 (что именно восстанавливает поллер; заголовок и
  подраздел переведены на русский), 1.0.6.38 (уведомления о действиях ≠
  постоянные пояснения).
- Не сделано здесь, отдано Оператору: `alice_expose`/`captured_from` (реализовать
  или убрать), окно ленты во вкладке прошивальщика (L4 — железо на 1.135 есть),
  локальная ветка `1.0.6.27` с дублями коммитов 1.0.6.37 (сбросить на origin).

## 1.0.6.38 - Пикер канала в «Умном доме»: привязка по устройствам, а не по строке топика (сентябрь 2026)

### Умный дом · привязка

- **Вместо плоского `<select>` с топиками — кнопка и модалка «Выбор канала».**
  Дерево COM-порт → модуль (модель и адрес) → ДИ / ДО / АИ / АО / показания /
  диагностика, поиск по модулю, модели, COM, адресу и каналу, чипы DO/DI/AI/AO,
  бейдж «занят: <устройство>» на уже привязанном канале (кликать можно —
  один выход разрешено привязать к нескольким устройствам), «отключён в MQTT»
  на выключенном канале, счётчики импульсов у каждого ДИ в подсписке.
  Сохранённый топик вне инвентаря не теряется — остаётся со своей подписью
  («неизвестный топик»). Если инвентарь не пришёл — fail-closed: ручной ввод с
  сохранённой привязкой, а не пустой пикер.
  file: `smarthome.js`, `index.html`, `main.css`, `i18n.js`.
- **Список каналов больше не зависит от прилежания автора YAML.** Новый
  `sa02m_alice/config/inventory.py`: набор каналов МР-02м берётся из
  `module_type`, тип, о котором сообщил сам модуль, **старше** записанного в
  YAML, и ответ говорит, какой применён (`model_source`, `yaml_model`).
  Обратной записи в YAML нет (never-widen) — тип правит оператор.
  Стенд 1.135, `mr02m-COM3-10`: в YAML `module_type: 2` (16ДО) и никакого
  блока `channels`, модуль отвечает 6DO8DI — раньше предлагался ОДИН топик
  (`mcu_temp`), теперь 6 ДО + 8 ДИ + счётчики + диагностика.
  Плоский `list_mqtt_topics()` стал проекцией того же инвентаря, так что список
  и пикер не могут разойтись. Контракт:
  `docs/contracts/alice-mqtt-mapping.md` § Binding inventory.
  file: `inventory.py`, `topics.py`, `api.py` (действие `mqtt_inventory`),
  `sa02m_alice_topics.cgi` (`?format=inventory`, плоский ответ сохранён).
- **Драйвер ленты `type: led` снова привязываем.** В YAML у него нет блока
  `controls`, и устройство целиком выпадало из инвентаря — на 1.135 это 21
  живой control, включая 4 сухих контакта. Таблица `LED_CONTROLS` (копия
  `sa02m_led.controls`, приколочена pin-тестом) плюс общий fallback: семейство
  без офлайн-таблицы берёт каналы из своего live-кеша. 248 → 269 топиков.
  file: `inventory.py`, `test_inventory.py`.
- **Вкладка MQTT: плашка о расхождении типа модуля.** YAML против опроса
  («Тип модуля в YAML: 16ДО (16DO); модуль ответил: 6ДО 8ДИ (6DO8DI). Каналы
  ниже нарисованы по YAML»), без автозаписи. Таблица типов МР-02м в
  `docs/MQTT_TOPICS.md` синхронизирована с `bridge_mr02m_map.py`.
  file: `mqtt.js`, `docs/MQTT_TOPICS.md`.
- **`sa02m_alice_topics.cgi` больше не дописывает fallback к готовому ответу.**
  Ответ собирается и печатается один раз, бюджет 15 с (инвентарь на плате
  1.1–2.4 с). Подробности: `docs/bugs/BUGLOG.md`.
  file: `sa02m_alice_topics.cgi`.

### Облако · Алиса

- **Уведомления о действиях на карточках «Яндекс Алиса» и «Облако»** («Сохранено»,
  код сопряжения, ошибка запроса) показываются 5-секундным уведомлением, чтобы
  карточка не меняла высоту; ссылка привязки Алисы переехала в строку «Статус».
  Постоянные пояснения — строка «Причина» при отвязке, подсказка «Сначала
  привяжите устройство к облаку», ошибка блока управления — на карточке
  (в 1.0.6.38 они тоже ушли в уведомление; возвращены в 1.0.6.39).
  file: `app.js`, `alice.js`, `cloud.js`, `main.css`, `index.html`.
- **Полоска-«обломок кнопки» под «Выключить» на карточке «Облако».**
  `.ctrl-card-main { overflow-y: auto }` включал и горизонтальный скролл
  (CSS: `visible`+`auto` → оба `auto`). Thumb `::-webkit-scrollbar`
  (6 px, `#48484a`) садился между «Выключить» и «Отключить агент».
  `overflow-x: hidden`, `min-width: 0`, `.cloud-ctrl-row` с `flex-wrap`.
  Кнопки не прятали. file: `main.css`, `index.html`. cache-bust `&r=cloudslv1`.
- **Карточка Алисы: «python dispatch failed or timed out» на живом шлюзе.** CGI `timeout 8` был уже уже, чем честный путь: GET `full_config` = import ~1 с + probe до 5 с + JSON 15 устройств; unlink = probe 5 с + `/controller/unlink` 5 с (HEAD 405 — ещё 5 с). Стенд 1.135 (`16554153d32a50ed`), нагрузка ~7: три GET 200 с телом 99 байт (17:45 / 19:02 / 20:15 MSK). Живой GET 3.3–3.7 с. Бюджет CGI `CGI_DISPATCH_TIMEOUT_S=18` (ниже nginx `/cgi-bin/` 20 с), JSON `alice_api_failed` по-прежнему при срыве.

## 1.0.6.37 - Сценарии на плате, облачный каталог, рестарт /opt после OTA (сентябрь 2026)

### Сценарии

- **Движок `sa02m-rules` на плате** (v2, `rules_engine=2`). Store
  `/etc/sa02m-rules/scenarios.json`, unit с `MemoryMax=32M`, установка
  `scripts/06b-rules.sh` (`SA02M_SKIP_RULES=1`). Триггеры: state / time / sun /
  boot / every / button / presence; действия: set / toggle / ramp / delay /
  scenario / scene / mode / notify / http; end `{after_s, mode off|restore}`.
  Планировщик неблокирующий: бюджет `RUN_S=30` считает только исполнение, не
  ожидание таймера. Контракт: `docs/contracts/cloud-scenarios.md`.
- **Старт с непустым store больше не падает.** `RulesApp` создавал `Engine`
  до `self.state`; adopt публиковал `rule_enabled` через `pub_state` и ловил
  `AttributeError` на любой плате, где уже были сценарии (стенд 1.135).

### Облако · Алиса

- **Канал каталога на профиле `cloud`:** события `alice_devices_rename` /
  `alice_devices_rooms` / `alice_devices_groups` / `alice_devices_scenarios`.
  `alice_devices_list` несёт `rooms` / `groups` / `scenarios` / `scenario_runs`
  / `scenario_notify` / `scenario_library` / `rules_engine`. Ключ `scenarios`
  отсутствует, если store не установлен — хаб показывает «контроллер не
  поддерживает сценарии». Группы регистрируются только на cloud-профиле;
  `controller_unlink` — только на yandex.

### MQTT

- **Счётчики нажатий DI в режиме «Кнопка»** (holding 630+ch−1 = 1):
  `di_N_short` / `di_N_long` / `di_N_double` (input 695/711/727+ch−1).
  Движок сценариев читает фронт счётчика как жест; без регистров прошивки
  опрос отключается до следующего refresh режима.

### Обновление

- **«Применить» из интернета было кликабельно при «Обновлений нет».**
  `.btn { display:inline-flex }` перекрывал UA `[hidden]`, кнопка оставалась
  видимой и активной при текущей 1.0.6.37 > GitHub `origin/main` 1.0.6.29.
  Сравнение — dotted integers (`compareSemver`); Apply disabled, POST не
  уходит; CGI `E_NO_UPDATE` если check.json уже current ≥ available.
  Офлайн-пакет — отдельная кнопка. file: `status.js`, `index.html`,
  `main.css`, `web_update_apply.cgi`. Тест: `scripts/dev/test-web-update-semver.mjs`.
- **Отвязка Алисы, когда шлюз уже не знает контроллер.** Живой
  `POST /controller/unlink` отвечает HTTP 404 `controller not linked` (запись
  в облаке уже снята). urllib поднимает `HTTP Error 404: Not Found`, плата
  отказывалась стирать mTLS и карточка оставалась «привязан». 404 с этой
  формулировкой — подтверждённая отвязка: локальные сертификаты стираются.
  Прочие 4xx/5xx по-прежнему не трогают файлы; в `message` уходит `detail`
  шлюза, не строка urllib.
- **Docker по умолчанию выключен.** Первая установка ставит пакет, юнит
  `app off` (как семейство Алисы). Refresh состояние оператора не расширяет.

- **OTA и офлайн-пакет рестартуют службы, которые держат `/opt/sa02m-*` в
  памяти.** Иначе свежий движок подхватывался только после reboot (приёмка:
  push сценария молча терял `trigger`/`end`). Манифест: `sa02m-rules` в
  `restart[]`; Alice-семейство в `restart_if_active[]` (остановленный не
  стартуем); мост в `restart_if_changed` (port-lease RS-485).
- **Честный предел:** обновление применяет runner предыдущего релиза —
  условные `restart_if_*` срабатывают со *следующего* после 1.0.6.37
  обновления. Офлайн-пакет 1.0.6.37 с замороженным v1 принимается платой
  ≥ 1.0.5.60 / runner ≥ 1.0.5.66 (`sa02m-rules` в обязательном `restart[]`).
- Валидатор `services` разделён на обязательные и опциональные ключи —
  пакеты 1.0.5.69–1.0.6.36 больше не отклоняются с `E_MANIFEST unknown keys
  ['enable']`.
- Regex dest пакера/валидатора догнал карту: `/etc/default/sa02m-*` и
  dhcp-hook eth1 (иначе сборка `.sa02m` падала).
- **Пакер пишет замороженный v1 `services{}`**, пока `MIN_UPDATER` = 1.0.5.66
  (`enable` / `restart_if_*` не кладутся в `.sa02m`). Плата на 1.0.5.66
  принимает пакет; `sa02m-rules` рестартует через обязательный `restart[]`.
  Условные рестарты Alice/моста — со следующего обновления после 1.0.6.37
  (apply = предыдущий runner).
- `06b-rules.sh` рестартует активный `sa02m-cloud-control` после деплоя
  `/opt` (www-only / ручной путь).
- **Refresh `06b-rules.sh` больше не падает** на уже установленном
  `sa02m-rules`: сырой `systemctl enable`/`restart` заменён на
  `sa02m_svc_capture` + `sa02m_svc_apply app on` (never-widen, rc 0).
- Карточка Алисы после «Отключить» на никогда не привязанной плате пишет
  `status.json` `state=disabled` (хелпер + первая установка, если файла нет).
- `libgpiod2` отсутствует (Ubuntu 24.04 / gpiod 2.x) — fallback `libgpiod3`,
  модуль не падает.
- CODESYS DEMO WARN только если `codesyscontrol` реально active (не stale log).

### Тесты

- `test-web-update-semver.mjs`: 1.0.6.37 > 1.0.6.29 → Apply не предлагать;
  `update_available:true` не перекрывает semver.
- `TestApplyReload`: ожидание подписки догнало контракт `uptime_s` из 1.0.6.36.
- Socket.IO: `wait_timeout` берёт `SIO_CONNECT_TIMEOUT_S`; один wait_timeout не пишет `gateway_unreachable`.
- Пакер: `test_packer_frozen_v1_for_min_updater_1_0_5_66` (с 1.0.6.39 — `test_packer_services_tier_rule`) — манифест для 1.0.5.66 без опциональных ключей.
- Alice trigger: часть C `test-alice-reload-handshake.sh` — disable пишет `status.json`.

## 1.0.6.36 - Лента type-120 в скане MQTT, плитка света в Алисе (сентябрь 2026)

### Умный дом · устройства
- **Карандаш справа от имени раскрытого виджета.** Редактор устройства Алисы
  (`#sh-modal` в режиме правки) и окно истории «Дом» (`#dev-modal`): клик —
  переименовать. Имена Алисы хранятся в `sa02m-alice-devices.conf` через
  `rename_device` / `alice_devices_rename`. Карандаш с cloud.cyntron.ru идёт
  по **облачной** сессии Socket.IO — одного Яндекс-клиента `sa02m-alice-client`
  недостаточно. Подписи виджетов «Дом» остаются в `localStorage`
  (`dev-custom-names`). Свёрнутые компактные плитки без изменений.

### Лента

- **Метеостанция 4×16×16: время/дата читались задом наперёд.** Регистры не
  переставлялись (453=часы, 454=минуты, 457=`(день<<8)|месяц`). MIRROR_X
  (418 bit 2) выключен. Поворот 90° CW — SWAP_XY (bit 3): 418 `0x0400` /
  `0x0404` → `0x0408`. Две строки: reg **494 = 2**. YAML/поллер
  восстанавливают layout `0x0408`; значения 494 и FX берутся из YAML (на
  стенде — `text_lines: 1`, `effect: 0` STATIC), FX 64 и 494=2 поллер не
  навязывает. `rgbw_matrix_layout_4tiles_90cw`, `rgbw_wx_date_pack`.

### MQTT

- **Скан опознаёт ленту LED (type 120 / сигнатура LED).** На стенде модуль
  отвечает на COM3 **19200 addr 13** (та же линия, что Carel). YAML
  `type: led`, id `led-COM3-13`, опрос 2 с. Смешанный baud на одном COM по-
  прежнему не поддерживается.
- **Алиса: привязка `/devices/led-…` с типом other становится
  `devices.types.light` / иконка bulb**, чтобы плитка света не откатывалась
  в «другое» при следующем сохранении.

### Известное ограничение

- Окно ленты во вкладке прошивальщика по-прежнему не рисуется; путь MQTT +
  облачная плитка — рабочий.

## 1.0.6.35 - Carel на «Устройствах», wipe в ssh-flash-safe (сентябрь 2026)

### Устройства

- **Карточки Carel на вкладке «Устройства».** c.pCOmini и uAria из кэша MQTT
  (`carel-COM…`) рисуются как виджеты, а не как ДТВ. Архив `kind=carel`, та же
  10 с каденция, что у MR. Пробы с ошибкой опроса («r») на карточку не идут.
  `supply_temp` без переноса.
- **Тип Алисы для Carel — вентустановка.** Привязки `/devices/carel-…` с типом
  `other`/`generic` при сохранении становятся `devices.types.ventilation` / `fan`,
  чтобы деплой не откатил живые плитки `carel-pcomini` / `carel-uaria`.

### Образы

- **`ssh-flash-safe.sh` стирает облачную и Alice-идентичность** на смонтированном
  после `dd` rootfs — пятая площадка контракта `image-identity-reset`. Без этого
  плата, прошитая по SSH, уносила enrollment исходного образа.

### Известное ограничение

- **Окно ленты во вкладке прошивальщика не рисуется.** На стенде нет type-120;
  UI без железа не проверить. Backend (`led_write`) уже есть.

## 1.0.6.34 - Сборка линии 1.0.6.31+: отвязка, лента MQTT, стенд :8765 (сентябрь 2026)

### Облако · Алиса

- **Сброс привязки одним ядром на обе двери** (из 1.0.6.32): отвязка в кабинете
  Алисы стирает сертификат тем же кодом, что отзыв облака ЦИНТРОН. Кнопка
  «Отвязать» больше не прячет «Привязать заново».

### MQTT

- **Тип `led` для адресной ленты** (из 1.0.6.33): опрос и запись через скобку
  lock 410. Смешанный baud на одном COM не поддерживается.

### Устройства (стенд 1.135)

- **`11-devices.sh` перезапускает активный `sa02m-stand-api`.** На стенде :8765
  держит gunicorn, а не `sa02m-devices-api`; без этого после обновления пакета
  график 12АИ оставался пустым при живой карточке.

## 1.0.6.33 - Адресная лента MR-02m LED (RGBW_WS2812) на линии RS-485 (сентябрь 2026)

### Устройства RS-485 (прошивальщик)

- **Скан узнаёт ленту type 120.** Сигнатура побеждает Input-регистр 0; короткого
  префикса «LED» нет — он крал бы Wiren Board `ledGe`. В пакетную прошивку лента
  не предлагается, с понятной русской причиной.
- **Backend окна настройки.** Демон читает настройки по вкладкам и принимает
  двенадцать действий (`POST /device_config/led_write`): каналы ШИМ, входы DI,
  параметры ленты, сцена, текст, часы, погода, spy, пуск, стоп, обновление,
  загрузка из flash. Скобка lock 410 вокруг блока 400..419 берётся из карты,
  а не из списка вызывающего — иначе Stop (416) уходил бы мимо замка и лента
  продолжала играть. Само окно во вкладке прошивальщика ещё не рисуется.

### MQTT-мост

- **Новый тип устройства `led`.** Публикуются пуск/стоп (это PlayCtrl, не реле),
  яркость, эффект, скорость, цвет `#RRGGBB`, белый канал, бегущая строка и
  обратные чтения. Запись в 400..419 всегда через unlock→порядок→lock.
  Смешанный baud на одном COM не поддерживается: лента с завода 115200, а Carel
  на стенде сидит на 19200 — ленту ставят на свой порт либо меняют её скорость.

### Известное ограничение этого выпуска

- **Прогон на железе — в 1.0.6.36.** На момент 1.0.6.33 всё выше — unit-тесты
  против карты и поддельной шины. Запись «на стенде модуля нет» была неверна
  уже при написании: модуль отвечает на COM3 19200 addr 13 (скан 1.0.6.31
  его видел), проверено на 1.135 2026-09-04 (`docs/contracts/led-mb2ws.md`);
  исправлено аудитом 2026-09-08.

## 1.0.6.32 - Сброс привязки: один дом на обе двери, Алиса и облако (сентябрь 2026)

### Умный дом · Яндекс Алиса

- **Плата замечает отвязку в облаке Алисы и сбрасывает привязку — тем же кодом,
  что и для облака ЦИНТРОН.** Раньше это поведение существовало только для
  облачного агента; для Алисы его не было вовсе. Вместо переноса отдельной
  реализации обе двери теперь ведёт ОДНО ядро: счётчик отказов, направление
  отказа «при сомнении не отвязываться», запись состояния и повтор неудачного
  стирания написаны один раз. Дверь задаёт только своё: как читается отказ, что
  считать личностью, какой туннель останавливать.
- **Пороги у дверей разные, и это осознанно.** Облако читает улики и ждёт трёх
  отказов подряд одного класса; Алиса получает готовый вердикт (событие отвязки)
  и срабатывает с первого — ждать трёх там значило бы не сработать никогда,
  потому что шлюз разрывает связь сразу после события.
- **Новое состояние «Ошибка отвязки» для двери Алисы.** Прежде неудачное
  стирание файлов молча проглатывалось, и карточка говорила «привязан» на уже
  отвязанной плате; теперь состояние явное, с причиной, и попытка повторяется.
- **Кнопка «Отвязать» больше не выключает клиента.** Видимая перемена: раньше
  отвязка заодно снимала флаг клиента, из-за чего строка привязки скрывалась и
  «Привязать заново» была недоступна без входа по SSH. Теперь цикл «отвязать →
  привязать заново» работает с самой карточки.
- **Метка отвязки — это личность, а не настройка.** Её очищают все пять мест
  подготовки образа: иначе плата, снятая с образа-донора, который когда-либо
  отвязывали, загружалась бы с чужим «Отвязано в облаке».

### Инструменты разработки

- **Новая проверка `binding-reset-parity` (build beat).** Общее ядро физически
  не может быть одним файлом: агент облака ставится всегда и владеет туннелем, а
  пакет Алисы ставится по условию и его сбой установщик прощает, поэтому агент не
  вправе зависеть от того, чего может не быть. Значит один источник, одна
  побайтово равная копия и проверка, которая падает не только на различии файлов,
  но и на любом сравнении «если это дверь Алисы» внутри ядра — потому что
  настоящее расхождение выглядит как один файл с двумя реализациями.

## 1.0.6.31 - Контроллеры Carel на линии RS-485: скан, окно настройки, MQTT, «Умный дом» (сентябрь 2026)

### Неподключённый датчик не притворяется показанием

- **Установка без уличного или комнатного датчика больше не сообщает «0,0 °C».**
  Неиспользуемый аналоговый вход у этих контроллеров отвечает успешным чтением и
  ровно нулём, тревогу при этом не поднимая: на стенде из 18 аналоговых входов
  ровно нулём читаются 16, а ненулевых ровно два — те самые два датчика, что
  физически подключены. Ноль в помещении не публиковался и раньше, а вот ноль на
  улице уходил наружу как настоящее измерение — и это опаснее, потому что на
  улице ноль правдоподобен по сезону. Теперь оба судятся одинаково, и судятся по
  тому, пожалуется ли сам контроллер: отсутствие уличного и комнатного датчиков
  он тревогой не объявляет, поэтому ровный ноль от них не публикуется, а приток и
  обратная вода так не судятся — их отсутствие ПЛК объявляет тревогами E04 и E05,
  значит ноль без тревоги там настоящий. Цена: исправный уличный датчик,
  стоящий ровно на нуле, всё это время показаний не даёт и
  помечается как неисправный — не один такт, а пока значение равно ровно
  нулю; отпускает сразу, как только оно сойдёт с нуля. Мы посчитали это меньшим злом, чем постоянная
  выдумка «0,0 °C» на каждой установке без датчика. Окно настройки и MQTT отвечают про один
  датчик одинаково — правило у них общее.

### Известное ограничение этого выпуска

- **Опрос Carel теряет около 1,5 % кадров и повторяет их.** На стенде это
  примерно девять записей «Short response» в минуту на два ПЛК: чтение выходит
  по первой тихой паузе на линии, а контроллеры Carel умеют паузу в середине
  ответа. Показания от этого верные и свежие — повтор восстанавливает кадр, в
  offline устройство не уходит, метка ошибки пуста. Причина найдена и измерена,
  но исправление трогает общий слой шины (ранний выход по паузе существует ради
  МР-02м), поэтому делается отдельно, со своим замером до и после.

### Устройства RS-485 (прошивальщик)

- **Приточные установки Carel больше не выглядят модулем в бутлоадере.**
  c.pCOmini и uAria не отвечают ни на регистр сигнатуры 290, ни на серийный
  270–271, но оба отвечают на holding 0 значением `[0, 0]` — ровно та строка, по
  которой скан делал вывод «МР-02м в бутлоадере» и предлагал прошивку. Теперь
  такие строки опрашиваются функцией 17 «Report Slave ID», и в таблице видно
  `CRSTDrAHAQ` / `CRSTDm_AHU`, модель, версию программы и исполнение платы.
  Ответ c.pCOmini — 206 байт, это дольше, чем окно быстрого профиля скана, поэтому
  у этой функции свой пол таймаута и одна повторная попытка. Своим модулям
  функция 17 не отправляется: МР-02м, ДТВ, СЭ-02м-3 и лента сохранили прежний
  путь опознания, а событийный кадр Wiren Board не читается как ответ.
  Carel не предлагается для пакетной прошивки — отказ с понятной строкой.
- **Окно настройки установки** (двойной клик по строке): «Сведения», «Сеть»
  (только чтение — параметры линии меняют с клавиатуры контроллера), «Установка»,
  «Входы/выходы», «Тревоги». На вкладке установки — состояние с цветом (авария
  важнее работы, работа важнее остановки), текст состояния из таблицы своего
  семейства, живые температуры притока, обратной воды, помещения и улицы (две
  последние — только там, где датчик подключён), клапан, насос,
  уставки зима и лето, для c.pCOmini режим работы, разрешение сетевого пуска и
  скорости вентиляторов, для uAria ступень вентилятора и Gs04. Кнопки «Пуск» и
  «Стоп» подтверждаются диалогом, который называет записываемые катушки.
  «Тревоги» — расшифрованный список и сброс. Значения обновляются раз в секунду
  точечно: поле, которое вы редактируете, не затирается, таблицы не прыгают.
- **Пуск — это последовательность, а не запись катушки.** У c.pCOmini сначала
  разрешение сетевого управления, выдержка 0,8 с (ПЛК защёлкивает его
  асинхронно), при необходимости режим, и только потом команда BMS; у uAria
  сначала Gs04, потом пуск. Голая запись катушки читалась бы как «команда
  принята», пока установка стоит.
- **Катушка местного управления uAria не пишется ниоткуда** — ни из окна, ни из
  моста, ни из планов. Это команда включения с терминала у самой установки.

### MQTT-мост

- **Новый тип устройства `carel`.** Публикуются состояние и его текст, приток,
  обратная вода, клапан, уставки, тревоги и признак аварии, а помещение и улица —
  только при подключённом датчике (см. ниже, почему);
  пишутся пуск/стоп, уставки, разрешение сети, режим и вентиляторы. Опрос раз в
  2 с. Уставка uAria — вещественное число в двух словах, поэтому мост научился
  многословной записи: раньше ПЛК получил бы половину числа.
- **Отсутствующий датчик в помещении не превращается в «0 °C».** c.pCOmini без
  датчика отвечает ровно нулём и без тревоги; на плитке умного дома это выглядит
  как правдоподобное показание. Контрол получает признак ошибки чтения.

### Управление → Умный дом

- **Новый тип устройства «Вентустановка».** Одна карточка: включение,
  уставка температуры, температура притока (её видит Алиса) и показания, которые
  показывает только облако — обратная вода, помещение и улица при подключённых
  датчиках, состояние
  установки, текстовый статус и авария. У Яндекса нет для них instance, а
  раскладывать одну установку по пяти плиткам-датчикам неправильно, поэтому они
  едут на её же устройстве с пометкой «только облако» и отбрасываются на профиле
  Алисы везде, включая подписку MQTT. Выбор типа сразу заводит все восемь
  привязок. Документы без этой пометки не изменились ни на байт.

### Инструменты разработки

- **Общий дом карты регистров Carel** — пакет `/opt/sa02m-carel`, который
  импортируют и прошивальщик, и мост: они живут в разных деревьях под разными
  пользователями, а `update-www-only.sh` обновляет мост и никогда не трогает
  дерево прошивальщика. Гейт `carel-shared-home` требует, чтобы пакет ставили все
  три пути установки и чтобы второй копии карты в дереве не было.
- **Ядро автоподбора ПИД перенесено на плату** (`sa02m_flasher/pid/`) вместе со
  своим защитным слоем и 138 тестами. В этом релизе оно ничего не делает: ни
  ручки, ни задачи, ни кнопки — включение будет следующим релизом.
- Новые строки реестра: `py-unit-carel`, `carel-shared-home`,
  `js-unit-carel-window`; два случая добавлены в `comment-mutation-proof`.
- Контракт: `docs/contracts/carel-ahu.md`.
## 1.0.6.29 - «Умный дом»: широкое окно в две колонки, инверсия выходов, кнопка облака на своей карточке (сентябрь 2026)

### Умный дом

- **Окно «Комнаты и устройства» больше не обрезалось и теперь работает в две
  колонки.** Раньше окно не прокручивалось вовсе: ни один его слой не имел
  ограничения высоты по экрану и ни один не был прокручиваемым, поэтому диалог
  высотой 1368 px центрировался в окне 720 px — шапка уходила на 324 px выше
  экрана, подвал настолько же ниже, и добраться до низа списка было нельзя
  (стенд 1.135, каталог из 11 устройств). Теперь диалог ограничен высотой экрана,
  слева каталог комнат и устройств со своей прокруткой, справа действия —
  новая комната, имя, комната, тип, значок, показания, сохранение. Ниже 900 px
  колонки складываются, каталог первым. Исправление легло в ОБЩИЕ правила окон,
  поэтому ограничение высоты и прокрутка появились разом и у окон MQTT и
  заводского сброса.
- **Инверсия выхода у привязки «включить/выключить».** У устройства появился
  флажок «Инвертировать» с пояснением «выход активен нулём»: для выхода,
  активного нулём, плитка показывала «Вкл» при выключенной нагрузке, а нажатие
  «Выкл» её включало (стенд: пищалка платы на `alarm_led`). Инверсия живёт в
  ОДНОМ месте слоя преобразования и работает в обе стороны — и в показании
  наверх, и в команде вниз; сторона MQTT держит электрическое значение шины,
  сторона Яндекса и облака — логическое («нагрузка включена?»). Привязки без
  флажка ведут себя ровно как прежде.
- **Кнопка «Управление из облака» переехала на карточку «Облако».** Там уже
  живут привязка к облаку, её состояние и действия; карточка «Умный дом»
  оставила себе комнаты, устройства и счётчики. Поведение сохранено полностью:
  блокировка с подсказкой, пока устройство не привязано к облаку, тексты
  ошибок по-русски, метки «Включить» / «Выключить». Обработчики на стороне
  сервера не менялись.

### Управление

- **Окна «Поиск устройств» и «Добавить устройство» на вкладке MQTT больше не
  вылезают за экран.** Они лежали внутри вкладки, а у активной вкладки на время
  анимации появления (около 200 мс) остаётся преобразование — из-за этого
  окно позиционировалось относительно вкладки, а не экрана: подложка съезжала
  и становилась на 51 px выше экрана, то есть переставала совпадать с ним.
  Окна
  перенесены в корень страницы и закрываются при уходе с вкладки.

### Инструменты разработки

- **Новый гейт `sh-modal-layout-smoke` (review beat).** Открывает окно «Комнаты
  и устройства» с каталогом из 11 устройств на четырёх размерах экрана в обеих
  темах и проверяет геометрией: диалог помещается в экран, две колонки стоят
  рядом выше 900 px и складываются ниже, последний элемент каталога достижим
  настоящей прокруткой колесом и не перекрыт подвалом, правая колонка не
  требует прокрутки. Он же проверяет, что окна MQTT привязаны к экрану даже
  когда предок намеренно преобразован. Гейт `cloud-card-smoke` дополнен
  проверкой, что кнопка облака есть на карточке «Облако» и её нет на карточке
  «Умный дом». Обе проверки показаны красными на нарочно сломанном коде.
- **Исправлено ложное измерение в `ui-layout`.** Проверка контраста мерила
  текст внутри закрытого блока `<details>`: браузер отдаёт для него
  геометрию, хотя элемент не отрисован, и подложка бралась от того, что
  нарисовано в тех координатах. Теперь измеряются только реально отрисованные
  элементы (`checkVisibility`).

## 1.0.6.28 - Гейт cloud-card-smoke: состояния карточки «Облако» рендерятся в headless Chromium (сентябрь 2026)

### Инструменты разработки

- **Новый гейт `cloud-card-smoke` (review beat).** Карточка «Облако» после
  1.0.6.26 умеет показывать «Доступ отозван», «Отвязано в облаке», «Ошибка
  отвязки» и «Уже привязано» с причиной, но ни один гейт эти состояния не
  рисовал: `ui-layout` водит только дашборд и «Управление», `cloudRenderStatus`
  не вызывает, а все CGI глушит `{}` — правила рендера, закрывшие дефект стенда
  («Туннель: Работает» на плате без привязки), держались только на
  некоммитнутом скрипте — и тот проверял атрибут `hidden`, а не вычисленную
  геометрию, то есть удалённое CSS-правило `div[hidden]` он бы не заметил;
  формулировка 1.0.6.26 «строки реально скрываются» верна, но впервые
  доказана только этим гейтом. Теперь `scripts/dev/cloud-card-smoke.mjs` отдаёт
  `www/network_config` как есть, подменяет только `cloud.cgi` по состоянию,
  рисует `active`, переключает состояние внутри той же страницы (переход со
  стенда) и проверяет по каждому состоянию контракта
  `docs/contracts/cloud-agent-status.md` в обеих темах: состояние достигнуто,
  строки «Туннель»/«Последний отчёт» видны только в `active` (по вычисленной
  геометрии) и очищены вне его, строка «Причина» есть в четырёх состояниях
  stand-down/409, сырой `Errno` на карточку не попадает, кнопка привязки
  заблокирована только в `unlink_failed`. Список состояний читается из
  контракта: состояние без фикстуры и фикстура без состояния — провал.
  Без chromium/playwright гейт **намеренно красный** (exit 2 с текстом
  `cloud-card-smoke: chromium/playwright missing — run: npm run ui-layout:install`),
  а не «пропущен»: раннер не отличает пропуск от успеха, и зелёный без
  рендера был бы ложью. Запуск вручную: `npm run cloud-card-smoke`. На плату
  ничего не поставляется.

## 1.0.6.26 - Управление из облака: карточка «Умный дом», второй профиль клиента (сентябрь 2026)

### Управление → Умный дом (новая карточка)

- **Комнаты, устройства и привязки переехали из карточки «Яндекс Алиса» в
  новую карточку «Умный дом».** Кнопка «Комнаты и устройства» открывает окно
  (бывшее «Управление привязками»): список комнат с добавлением/удалением,
  комната у каждого устройства («Без комнаты» по умолчанию), тип устройства
  в двух группах — «Включить/выключить» (Освещение, Розетка, Вентилятор,
  Выключатель, Другое; идентификаторы сверены с актуальным справочником типов
  Яндекса) и «Датчики» (без изменений). Для типов «включить/выключить» выбор
  типа сразу подставляет одно показание «Переключатель» и открывает выбор
  значка плитки (лампа, вентилятор, розетка, реле, насос, клапан, сирена,
  другое) с предпросмотром — этим значком устройство рисуется на странице
  управления в облаке.
- **Тумблер «Показывать в Алисе».** Выключенное устройство помечается в
  списке «скрыто из Алисы», не попадает в список устройств Алисы (после
  «Обновить список устройств» в приложении), но остаётся управляемым из
  облака. Карточка «Яндекс Алиса» показывает счётчик «Устройств в Алисе» и
  ссылку «Умный дом ›».
- **«Управление из облака».** Кнопка включает/выключает вторую службу
  `sa02m-cloud-control` — тот же клиент, профиль `cloud`: подключается к
  входу управления на `cloud.cyntron.ru` по облачной идентичности платы
  (`device_id` + секрет агента облака, короткоживущий токен на каждое
  подключение, без mTLS-сертификата Алисы). Состояние — бейдж рядом
  (Подключено / Подключение / Нет идентификации / Ошибка …); пока плата не
  привязана к облаку, кнопка недоступна с подсказкой «Сначала привяжите
  устройство к облаку». Алиса — один из потребителей: без неё всё работает.
- Обе карточки читают один и тот же опрос CGI (второго опроса нет); все
  новые элементы управления — на карточках и в окне — с зоной нажатия
  ≥ 44 px (проверено драйвером `ui-layout`), обе темы, RU/EN.

### Клиент умного дома (`opt/sa02m-alice`)

- **Профили `--profile {yandex,cloud}`** (env `SA02M_ALICE_PROFILE`): один
  пакет, два unit'а (`sa02m-alice-client`, `sa02m-cloud-control`), общие
  переподключение, watchdog, перечитывание документа на лету, 30-секундный
  снимок кэша. Профиль `cloud`: флаг `cloud_control_enabled` в
  `sa02m-alice-client.conf` (по умолчанию `false`), статус в
  `/run/sa02m-alice/status-cloud.json`, состояние `missing_identity`
  (standby, exit 0), пока агент облака не выдал идентичность;
  `controller_unlink` на этом профиле не регистрируется и сертификат Алисы
  не трогает. Все машинные имена пакета сохранены.
- **`device_state.origin`** (`live` / `snapshot`) — аддитивное поле в
  событии состояния, на обоих профилях; живые изменения и снимки кэша
  уходят отдельными пакетами (снимок первым — страховка для старого
  облака; текущее облако подтверждает плитку по метке времени последнего
  `live`, и порядок пакетов для подтверждения не важен — правило живёт в
  контракте облака `cloud-device-control.md`).
- **Эхо команды больше не теряется в окне лимита.** Снимок кэша ставит
  отметку лимита, и живое изменение выхода в течение 0,75 с после снимка
  раньше отбрасывалось — облако ждало `live` и показывало «Нет подтверждения»
  на реально сработавшей команде. Теперь изменившееся значение
  включить/выключить уходит независимо от окна (повтор того же значения
  по-прежнему подавляется). Потолок держится конструкцией: такой отчёт
  уходит только с обычным сбросом раз в 1 с и никогда — с быстрым (0,1 с),
  который включают события датчиков; те остаются быстрыми. Цена — во время
  шквала событий изменение выхода уходит на ≤ 1 с позже, что для окна
  подтверждения в 8 с несущественно.
- Документ устройств: поля `alice_visible` (нет ⇒ `true`; фильтрует только
  список Алисы) и `icon` (allow-list значков); список устройств для облака
  — все устройства с этими полями.
- CGI `sa02m_alice_api.cgi`: действия `cloud_control_enable` /
  `cloud_control_disable`, блок `cloud_control` в статусе
  (`cloud_enrolled` — трёхзначный, как `mtls.cert_present`); правка
  привязок перезапускает/перечитывает обе включённые службы. Привилегированный
  триггер получил глаголы `cloud-enable` / `cloud-disable` (sudoers-пин
  расширен до пяти глаголов); `scripts/06-alice.sh` ставит новый unit
  выключенным по умолчанию.
- Контракт: `docs/contracts/alice-mqtt-mapping.md` §Profiles, §Tile fields.

### Управление → Облако

- **Плата замечает отзыв доступа и отвязку в облаке.** После «Отозвать
  доступ» в облаке агент получал на каждый heartbeat `403 device revoked`, но
  карточка продолжала показывать «Подключено / Туннель работает», а отвязанная
  плата (frps отвергал прокси строкой `subdomain not enrolled`, которой не было
  в списке маркеров) вообще не считалась отказавшей. Теперь три подряд отказа
  одного вида — по heartbeat (`device revoked`, `unknown device`, `invalid
  credential`, `device identity required`) или по журналу frpc (те же плюс
  `subdomain not enrolled`; журнал читается на каждом такте сторожа по
  курсору — только НОВЫЕ строки, каждая строка отказа считается один раз, такт
  без новых строк отказа сбрасывает счётчик; если курсор не получен или не
  сохранился, такт тоже считается чистым — ошибка курсора никогда не ведёт к
  стиранию) — переводят агент в stand-down: туннель
  останавливается, heartbeat прекращаются, облачная привязка стирается
  (`device_secret`, `frpc.toml`, `device_id`, `enrolled = false`; адреса
  сервера остаются — тот же набор шагов, что ручное «Облако — отвязать» в
  `docs/deployment.md` §3), в `agent.conf` остаётся `unlinked_at` с причиной —
  после перезагрузки агент восстанавливает по ней состояние карточки.
  Сетевые ошибки, таймауты, 5xx и DNS никогда не считаются отказом; счётчик
  сбрасывается любым успехом. Если привязку стереть не удалось, карточка
  показывает «Ошибка отвязки» с причиной, а агент повторяет попытку; кнопка
  привязки в этом состоянии заблокирована с подсказкой — пока привязка не
  стёрта, новая не начнётся.
- **Карточка «Облако»**: состояния «Доступ отозван» и «Отвязано в облаке» с
  причиной и временем; строки «Соединение/Туннель» в них не показывают
  «Подключено/Работает»; кнопка «Привязать заново» доступна сразу — агент стоит
  в режиме ожидания и опрашивает запрос привязки из веб-интерфейса (раньше этот
  опрос жил только внутри недостижимого stand-down). Пока владелец не отвязал
  устройство в облаке, запрос кода отвечает 409 — карточка объясняет это
  словами (строка «Причина: в облаке доступ отозван или устройство числится
  за владельцем; нажмите «Отвязать» в облаке»), а не сырым состоянием.
- **Строки «Туннель» и «Последний отчёт» показываются только при живой
  привязке (`active`).** В любом другом состоянии (`already_claimed`, `standby`,
  `pairing`, `revoked`, `unlinked`, …) карточка показывала последнее значение
  из прежнего состояния — «Туннель: Работает», «Последний отчёт: 19 сек.
  назад» на плате без привязки (стенд 1.135): строки `dl` — `display: grid`,
  и атрибут `hidden` их не прятал, а текст бейджа не сбрасывался. Теперь строки
  реально скрываются и очищаются, а сам агент не переносит ключи `tunnel` /
  `last_heartbeat` / `identity` ни в одно состояние, кроме `active`.
  Состояние «Уже привязано» получило строку «Причина: в облаке доступ отозван
  или устройство числится за владельцем; нажмите «Отвязать» в облаке» со
  временем последней попытки.
- Heartbeat остаётся send-only (threat-model F1): агент использует из ответа
  только причину отказа (`status` + `error` НЕ-200 ответа); тело `200` хоть и
  разбирается общим JSON-кодом `api_post`, до логики агента не доходит —
  закреплено тестами.

## 1.0.6.24 - Автоформатирование накопителя без файловой системы снова работает (август 2026)

### Управление → Службы

- **Полуудалённая установка MPLC4 больше не выглядит установленной.** После
  удаления стека старым установщиком на плате оставались обёртки
  (`/etc/init.d/mplc4`, `mplc4.service`) без самого рантайма `/opt/mplc4` —
  панель показывала службу с кнопкой «Пуск», нажатие честно падало
  («не удалось запустить службу»), а дашборд рисовал фантомную строку
  «MPLC4 — Неактивен» (стенд 1.135). Теперь все три дома признака
  «установлен» (`service_present` в ctl-скрипте, live-проба политики стеков,
  `mplc_installed` в `status.cgi`) читают сам рантайм-payload
  (`/opt/mplc4/start_mplc4.sh`) или живой процесс — на такой плате панель
  предлагает «Установить», и установка из веб восстанавливает службу.

### Накопители (USB / microSD)

- **Раздел без распознанной файловой системы теперь форматируется в exFAT,
  если автоформатирование включено.** Условие пропуска в `storage-mount.sh`
  дополнительно проверяло «файловая система не определена» и поэтому
  отбрасывало ровно тот случай, ради которого функция и существует: при
  `STORAGE_AUTO_FORMAT=1` переписывался только NTFS, а чистая флешка или карта
  молча оставалась несмонтированной. Настройка `/etc/sa02m_storage.conf` всё
  это время обещала обратное.
- **Карта microSD теперь действительно форматируется в exFAT — раньше это не
  срабатывало ни разу.** Даже когда решение «форматировать» принималось верно,
  сам формат для карты падал всегда: метка тома `SDCARD_EXFAT` — 12 символов,
  а exFAT допускает не больше 11, поэтому `mkfs.exfat` отвечал «input string is
  too long», файловая система не создавалась, в журнале появлялось «exFAT
  format fail!», и карта оставалась несмонтированной. Ошибка жила в коде с
  самого появления функции (1.0.3): автоформатирование microSD не работало ни
  разу за всё это время. На USB метка `USB_EXFAT` (9 символов) укладывается в
  предел — поэтому там проблема не проявлялась и оставалась незамеченной.
  Метка карты теперь `SD_EXFAT` (её и видно в картридере), а длина метки
  проверяется ДО начала форматирования: недопустимая метка — это отказ
  форматировать с понятной строкой в журнале, а не молчаливое форматирование
  без метки.
- **Уточнена формулировка в самой настройке.** Комментарий в
  `/etc/sa02m_storage.conf` говорил про «пустой» раздел — это у́же реального
  условия. Форматируется раздел, у которого не распозналась файловая система
  (не только полностью пустой), либо NTFS, который не удалось смонтировать ни
  `ntfs3`, ни `ntfs-3g`. Теперь так и написано, с явным «ДАННЫЕ ТЕРЯЮТСЯ».
- **Сообщение в журнале больше не врёт про настройку.** В строке пропуска
  значение `STORAGE_AUTO_FORMAT=0` было вписано текстом и печаталось даже при
  включённом автоформатировании — из-за этого поиск причины уходил в настройку
  вместо кода. Теперь строка называет реальное значение флага и реальную
  причину пропуска (раздел без ФС либо NTFS, который не смонтировали ни
  `ntfs3`, ни `ntfs-3g`).
- **Поведение, которое сознательно не менялось:** значение по умолчанию
  осталось `0` (выключено) — включение остаётся осознанным действием оператора;
  накопитель, который удалось смонтировать, никогда не форматируется; «нечего
  монтировать» по-прежнему не считается ошибкой службы.
- **Переключатель в панели больше не показывает «включено», когда
  форматирование выключено.** Если файл настройки отсутствует или не читается,
  панель считала автоформатирование включённым, а служба монтирования —
  выключенным: индикатор горел, но ни один накопитель не форматировался.
  Теперь панель отвечает ровно то, что сделает служба (при отсутствии
  настройки — «выключено», безопасное значение).
- **Включение автоформатирования больше не сбрасывает автозапуск `autorun.sh`
  с USB.** Кнопка в панели переписывала файл настроек целиком и молча удаляла
  ключ `STORAGE_ALLOW_AUTORUN`, который она не трогает. Теперь чужие ключи
  сохраняются. Отдельно: значение в непонятном формате не переносится, то есть
  автозапуск в такой ситуации остаётся ВЫКЛЮЧЕННЫМ, а сам файл настроек после
  записи гарантированно состоит только из присваиваний.
- **Ожидание готовности накопителя действительно ~5 секунд.** Перед решением
  «форматировать или нет» служба до пяти раз опрашивает тип файловой системы;
  паузы между попытками считались так, что вторая пауза выходила короче первой
  (0.5 → 0.1 с), а всё ожидание — 1.2 с вместо заявленных ~5 с. Теперь паузы
  растут монотонно (0.5, 1, 1.5, 2 с). Это ровно тот случай, где ошибиться
  дороже всего: не распознанная вовремя файловая система при включённом
  автоформатировании ведёт к перезаписи раздела.
- **Защита от повторения.** Новая проверка `storage-automount-decision`
  (`scripts/dev/test-storage-automount.sh`) прогоняет решение «форматировать
  или нет» по всем сочетаниям «тип ФС × флаг × результат монтирования» на
  подменных командах — без устройства и без реального `mkfs`. Возврат дефекта,
  пропажа попытки монтирования `ntfs3`/`ntfs-3g`, неверное сообщение в журнале
  или небезопасное значение по умолчанию роняют сборку. Та же проверка следит,
  чтобы служба и панель одинаково понимали настройку (включая появление
  третьего места, которое её читает) и чтобы кнопка автоформатирования не
  затирала чужие ключи. Отдельно проверяется и сама метка тома: любая метка,
  которую служба способна передать `mkfs.exfat`, обязана укладываться в 11
  символов, а слишком длинная или пустая — приводить к отказу форматировать,
  а не к форматированию без метки. Проверка написана как ограничение, а не как
  сверка с текущей строкой, поэтому 12-символьная метка в любом другом
  написании тоже уронит сборку.

### Безопасность — панель и службы

Аудит 28.08.2026 нашёл несколько путей средней тяжести. Все закрыты, кроме
одного осознанно оставленного (последний пункт), у которого теперь есть
описанное решение.

- **Пароль внешнего MQTT-брокера больше не пишется в журнал установки.**
  Сгенерированный при установке пароль `mqttuser` выводился в
  `/var/log/sa02m_install.log`, а этот журнал панель отдаёт одной кнопкой любой
  вошедшей сессии — то есть секрет внешнего брокера (порт 1884, доступ к
  `/devices/#`) лежал открытым текстом. Теперь в журнал пишется только факт
  создания пользователя; сам пароль остаётся, как и раньше, только в
  `/etc/sa02m_mqtt.env` с правами `0600`. **Что сделать оператору:** на уже
  работающих платах пароль мог попасть в журнал ДО обновления — код правит
  только новые установки, но не стирает уже записанное. Если внешний
  MQTT-доступ используется, пароль стоит сменить (перегенерировать
  `/etc/mosquitto/passwd/default.conf` и `/etc/sa02m_mqtt.env`) и при желании
  почистить старый `/var/log/sa02m_install.log`.
- **Запасной пароль MQTT больше не предсказуем.** Если при установке не удавалось
  получить случайные данные, пароль собирался из времени установки
  (`cyntron_mqtt_<время>`) — такой подбирается офлайн. Теперь при сбое источника
  случайности пользователь `mqttuser` просто не создаётся (внешний MQTT-доступ
  останется ненастроенным до повторной установки), а не заводится со слабым
  паролем.
- **Локальный root-интерфейс настройки «Алисы» закрыт.** Служебный API «Алисы»
  (`sa02m-alice-config`) слушал TCP-порт `127.0.0.1:8012` без какой-либо
  проверки доступа и с правами root — то есть любой локальный процесс на плате
  (в том числе веб-сервер в обход входа в панель, mosquitto, node-red, CODESYS)
  мог включать/выключать интеграцию, править и удалять устройства. Теперь это
  сокет в файловой системе с правами `0600` (только root), которым веб-панель и
  не пользуется — она работает с настройкой напрямую за сессией. Служба
  по-прежнему ставится выключенной и включается вручную.
- **Обновление панели из GitHub теперь тоже защищено от подделки запроса.**
  «Легаси»-путь запуска обновления из GitHub был единственным изменяющим
  запросом без токена защиты от CSRF, хотя запускает установку от root.
  Добавлена та же проверка, что и на остальных изменяющих запросах. Панель уже
  слала нужный токен, так что для пользователя ничего не меняется; на всякий
  случай: если после обновления кнопка обновления один раз ответит ошибкой —
  обновите страницу (перезагрузка подхватит новый скрипт панели).
- **Защита от перебора пароля на входе в панель.** У входа не было ни счётчика
  попыток, ни задержки — при едином общем пароле и без шифрования канала это
  давало неограниченный перебор. Теперь после серии неудачных попыток с одного
  адреса (10 за 5 минут) вход с него временно блокируется на несколько минут, с
  понятным сообщением; блокировка сама снимается по истечении окна (насовсем
  оператора не запирает) и не мешает входу с другого адреса. Плюс небольшая
  задержка на каждую неудачную попытку. Это тормозит перебор, но НЕ заменяет
  смену пароля на сильный и уникальный.
- **Экспорт из «Устройств» нельзя использовать для подмены заголовков ответа.**
  Имя скачиваемого файла бралось из параметров запроса и попадало в заголовок
  ответа без очистки — специально составленное значение могло вставить перевод
  строки и подменить заголовок. Теперь управляющие символы и кавычки из имени
  файла отбрасываются. Затрагивает только вошедшего пользователя, поэтому риск
  низкий, но исправлено начисто.
- **Обновление из GitHub ставит неподписанный код — компромисс теперь описан.**
  Канал обновления из GitHub не проверяет цифровую подпись артефакта (в отличие
  от загрузки файла), полагаясь только на HTTPS и список разрешённых
  репозиториев. Поведение НЕ менялось — это осознанный компромисс; но раньше он
  нигде не был взвешен. Теперь он описан в модели угроз и в отдельном решении
  (`docs/decisions/github-ota-unsigned.md`), где названо и то, при каких
  условиях канал стоит перевести на подпись.
- **Cookie сессии остаётся без флага HttpOnly — по решению оператора.** Аудит
  предложил закрыть это; оператор осознанно отказался (риск разлогинить всех на
  всех платах перевешивает выгоду, пока держится защита от CSRF). Причина
  зафиксирована в `docs/decisions/session-cookie-not-httponly.md`.
- **Защита от повторения.** Каждое исправление закрыто проверкой, которая
  сначала краснеет на самом дефекте: `mqtt-install-secret` (пароль в журнале и
  слабый запасной), `web-update-csrf-contract` (root-обновление без токена),
  расширенная `web-auth-behaviour` (блокировка перебора), плюс новые тесты
  «Алисы» (root-сокет вместо открытого TCP) и «Устройств» (очистка имени файла в
  заголовке).

### Доступ по сети к шлюзу RS-485 и OPC UA

- **У каждого порта шлюза RS-485 появились «Адрес прослушивания» и
  «Разрешённые адреса».** Включённый порт отдаёт управление подключённым
  оборудованием любому компьютеру в сети без пароля — у Modbus TCP,
  RTU over TCP и прозрачного режима аутентификации нет по протоколу, а
  device-side способа сузить доступ до сих пор не было вообще. Теперь в карточке
  порта («Шлюз RS-485» → COM1…COM5) можно задать адрес, на котором порт
  слушает, и список адресов/диапазонов, которым разрешено подключаться
  (например `192.168.1.10, 192.168.2.0/24`). Подключение с другого адреса
  закрывается сразу, счётчик отказов виден в состоянии шлюза.
- **Предупреждение видно в момент включения порта.** Пока порт включён и
  доступ реально не ограничен, в карточке горит жёлтая строка о том, что порт
  примет подключение с любого компьютера в сети без пароля, и указывает, каким
  полем это сузить. «Реально не ограничен» — это и пустой список, и список,
  который ничего не сужает: запись вида `0.0.0.0/0` или `::/0` разрешает всех,
  и предупреждение в таком случае остаётся на месте, а не гаснет, создавая
  ложное ощущение защищённости.
- **Умолчание НЕ изменилось — намеренно.** Пустая настройка означает ровно то же
  поведение, что и во всех предыдущих версиях: порт слушает все сетевые
  интерфейсы и никого не фильтрует. Уже работающий SCADA-клиент не потеряет
  связь после обновления. Сузить доступ — осознанное действие оператора.
- **Ошибка в настройке не превращается в «как будто ограничено».** Неверный
  адрес или диапазон не отбрасывается молча и не откатывается к открытому
  умолчанию: порт не поднимается, а причина видна в карточке порта и в журнале.
  Панель в этом случае отказывает в сохранении целиком — в
  `/etc/sa02m-gateway.yaml` ничего не пишется.
- **То же самое для шлюза OPC UA (`sa02m-mqtt-opcua`, служба ставится вручную и
  по умолчанию выключена).** В `/etc/sa02m-mqtt-opcua.conf` теперь есть
  `opcua.host` (документирован и проверяется) и новый `opcua.allow_from`.
  Умолчание тоже не менялось. Если список задан, но применить его не удаётся,
  служба не стартует — вместо того чтобы слушать без ограничения, которое
  оператор считает включённым. Из кода убран импорт `UserManager`, который
  ничего не включал: соединение идёт без шифрования (NoSecurity), поэтому логин
  с паролем ушёл бы по сети открытым текстом — это была бы вторая ложная
  гарантия, а не защита. Веб-панель этой службой не управляет, поэтому
  предупреждение пишется в журнал при старте.
- **Что стоит сделать оператору:** если шлюз RS-485 или OPC UA включён на плате,
  доступной из общей сети, заполните список разрешённых адресов. Ограничение по
  IP не заменяет отсутствующую в этих протоколах аутентификацию — в той же
  сети адрес можно подделать, — но убирает случайный и сканирующий доступ.
- **Защита от повторения.** Поведение закрыто проверками, которые сначала
  краснеют на самом дефекте: `py-unit-gateway` и `py-unit-opcua` (умолчание не
  сдвинулось, отказ закрытый, отклонённый клиент не доходит до шины) и новая
  `gateway-acl-contract` (панель не стирает настройку при сохранении и отказывает
  целиком на неверном значении).

### Внутренние проверки качества (на устройствах ничего не меняется)

- **Проверка изменений перед сдачей работы больше не пропускает саму работу.**
  Команда `run.mjs build --touched` определяла список затронутых файлов только
  по УЖЕ зафиксированным коммитам, а рабочие правки смотрела лишь тогда, когда
  коммитов на ветке не было вовсе. На любой рабочей ветке это означало: правки
  есть, проверок под них не выбрано ни одной, а команда рапортует «всё
  зелено». Так на этой же ветке молча не проверился изменённый `status.cgi`.
  Теперь список — объединение зафиксированного изменения и рабочего каталога
  (в индексе, вне индекса и новые файлы). Направление правки безопасное: она
  может только ДОБАВИТЬ проверок.
- **Проверку нельзя обойти, закомментировав строку.** Аудит 28.08.2026 нашёл
  класс «пустых» проверок: удаление защитной строки роняло сборку, а тот же
  самый символ `#` перед ней — нет. Так проходили мимо: пропажа плагина MPLC
  из офлайн-пакета, снятая защита CSRF на запросе, который запускает
  обновление с правами root, возврат 17-секундной задержки загрузки и откат
  обновления на устройстве с намеренно отключённой службой. Исправлено в
  одиннадцати проверках; ещё в семи изменения не требовались, и причина
  записана прямо в их заголовке.
- **Защита от повторения — проверка проверок.** Новая строка реестра
  `comment-mutation-proof` на каждом прогоне берёт чистую копию дерева,
  комментирует по одной защитной строке (четырнадцать случаев) и требует,
  чтобы соответствующая проверка стала красной. До правки двенадцать из
  четырнадцати случаев оставались зелёными, после — ни одного. Общая для всех
  проверок логика вынесена в `lib_check.sh` и сама покрыта тестом
  (`check-lib`): ошибка в одном общем файле иначе сломала бы все проверки
  разом и молча.

### Что теперь под автоматической проверкой (на устройствах ничего не меняется)

Аудит 28.08.2026 нашёл участки, где заявленная защита существовала только на
словах. Ни одна из перечисленных ниже гарантий на устройстве не изменилась —
изменилось то, что их поломку теперь ловит сборка, а не оператор.

- **Запись выходов из панели.** `mqtt_set.cgi` — единственный веб-запрос,
  который переключает реальное реле (выходы МР-02м, аналоговые уставки, реле
  ДТВ). До сих пор его проверял только контроль синтаксиса, а комментарий в
  самом файле утверждал, что за ним следит «проверка контракта», которой не
  существовало. Теперь такая проверка есть (`mqtt-set-contract`): она поднимает
  настоящий обработчик в песочнице с настоящей сессией и подменным брокером и
  требует, чтобы запрос без входа, без CSRF-заголовка, с чужим устройством,
  неизвестным выходом или недопустимым значением НЕ публиковал ничего, а
  разрешённый — ровно одну публикацию с правильным адресом и значением.
  Отдельно закреплён самый опасный случай: флаг «сохранять сообщение»
  (`retain`) не должен появиться никогда — иначе после перезапуска моста брокер
  переиграет запись и выходы включатся сами. Ложный комментарий в коде заменён
  на ссылку на реальную проверку.
- **Вход в панель и защита от подделки запросов.** Общий модуль авторизации
  (сессии, CSRF-токены, хранение и починка файла с учётными данными) не имел
  ни одного функционального теста, хотя его подключает каждый изменяющий
  запрос. Новая проверка `web-auth-behaviour` прогоняет его целиком: поддельный,
  просроченный, обрезанный и неизвестный токен обязаны получать отказ,
  просроченная сессия — удаляться, CSRF-токен одной сессии не должен подходить
  к другой, выход из панели — отзывать доступ, а файл с паролем — читаться, а
  не исполняться, и после починки сохранять прежние права доступа.
- **Список модулей RS-485 на «Сведениях».** Проверка была только на стороне
  сборщика данных; сторона, которая отдаёт список в панель, не проверялась
  ничем, кроме синтаксиса — то есть список мог пропасть с дашборда, а сборка
  оставалась зелёной. Новая проверка `rs485-roster-consumer` гоняет всю цепочку
  на подставных данных и требует, в частности, чтобы данные последнего
  сканирования никогда не выдавались за «живые».
- **Шлюзы OPC UA и SNMP.** Две службы (в том числе сетевая, слушающая порт
  4841) не имели ни одного теста, в отличие от всех остальных. Добавлены
  (`py-unit-opcua`, `py-unit-snmp`): проверяются права на запись из OPC UA
  (выход, помеченный «только чтение», не должен становиться записываемым),
  отсутствие флага `retain` на записи выхода, признак «только чтение» у всех
  величин SNMP, пересчёт единиц и коэффициентов, и то, что неудачное чтение
  публикует ошибку, а не старое значение.
- **Переводы интерфейса и подписи элементов.** Два правила, которые проект
  давно объявил обязательными, не были реализованы ни одной проверкой: «у
  каждой видимой русской строки есть английский перевод» и «каждый элемент,
  который ищет скрипт, существует в разметке». Теперь есть
  `i18n-dict-contract` (спрашивает у настоящего словаря интерфейса, а не у его
  копии) и `html-id-contract` (пропажа или переименование элемента роняет
  сборку — раньше это молча превращалось в виджет, который перестал
  обновляться). Обе работают без браузера, то есть и в CI. Уже накопленные
  36 непереведённых строк — почти все единицы измерения и названия изделий —
  занесены в явный список с причинами: новая непереведённая строка роняет
  сборку, а строка из списка, у которой перевод появился, требует убрать её
  из списка.
- **Убрана проверка, которая ничего не проверяла.** Строка `headless-smoke`
  требовала браузера и подключённого устройства, поэтому пропускалась ВЕЗДЕ,
  включая CI, но отчитывалась как пройденная; её эталон разметки устарел на
  шесть недель. Строка снята, а её эталон больше не хранится в репозитории —
  он снимается заново перед каждой переработкой интерфейса. Сам инструмент
  остался как ручной, с описанием в `scripts/dev/README.md`.
- **Проверка проверок стала шире.** `comment-mutation-proof` теперь берёт не
  только зафиксированные файлы, но и текущие правки, комментирует строку тем
  символом, который принят в этом типе файла (в том числе в JavaScript и в
  разметке), и умеет запускать проверки на Node. Все новые проверки в него
  занесены: случаев в таблице стало 29, и все 29 краснеют, как и должны.
- **Теперь нельзя забыть занести новую проверку в «проверку проверок».**
  Раньше «занести свой случай в `comment-mutation-proof`» было дисциплиной:
  новая статическая проверка, добавленная без такого случая, просто не
  измерялась — и класс «пустых» проверок вернулся бы через следующую
  добавленную. Теперь `comment-mutation-proof` сам перечисляет ВСЕ 65 строк
  реестра — независимо от того, в каком каталоге лежит проверка, — и краснеет,
  если у какой-то нет НИ случая в `CASES`, НИ записанного исключения. У
  исключения ровно один дом, и его выбирает не автор: проверка-скрипт из
  `.ai-dev/quality/` или `scripts/dev/` несёт пометку
  `comment-mutation-proof-exempt: <причина>` в собственном заголовке, ВЫШЕ
  первой исполняемой строки; строка реестра без такого скрипта (встроенная
  команда `bash -n` / `compileall` / `unittest`) несёт непустую причину в поле
  `mutationExempt` самой строки. И то и другое умирает вместе с тем, что
  описывает, поэтому устаревшее исключение для удалённой проверки невозможно в
  принципе; проверка, у которой есть и случай, и пометка, роняет сборку
  (пометка устарела), как и пометка без причины, как и сбой чтения реестра. Это
  механическая половина требования оператора «сделать так, чтобы это не
  повторялось».

### По итогам ревью качества (на устройствах ничего не меняется)

- **Ветка воспроизвела ровно тот дефект, ради которого была написана — и он
  закрыт по-настоящему.** Новая проверка `rs485-roster-consumer` в двух местах
  утверждала, что её случай занесён в `comment-mutation-proof`, а случая не
  было: перечисление охватывало только `.ai-dev/quality/checks/`, поэтому 20
  строк реестра из `scripts/dev/` вообще не измерялись, и никто этого не видел.
  Теперь перечисляются все строки реестра, а проверку запускает её собственная
  команда из реестра — значит проверка из `scripts/dev/` заносится в таблицу
  так же, как любая другая. Случай для `rs485-roster-consumer` заведён и
  проверен: закомментированный `modules_frag` в `status.cgi` роняет её в RED.
- **Найдены и закрыты две «пустые» проверки, которые в эту дыру и попадали.**
  `nodered-ctl-install` и `iface-dns-ensure` искали текст в штатных скриптах
  обычным `grep`: закомментированный вызов оставался в файле, проверка его
  считала живым и оставалась зелёной. Обе теперь читают текст без комментариев
  (общая библиотека `lib_check.sh`), и обе занесены в «проверку проверок».
- **Ещё семь проверок получили механическое доказательство вместо обещания:**
  `web-auth-behaviour`, `version-consistency`, `mqtt-install-secret`,
  `rtc-utc-convention`, `uboot-bootscr-format`, `storage-automount-decision` и
  упомянутые выше. У двух из них в заголовке была записана НЕВЕРНАЯ причина
  исключения («здесь все проверки — на отсутствие»), хотя комментирование
  штатной строки роняет их в RED; причина удалена, случай заведён.
- **Пароль брокера MQTT: проверка теперь охраняет то, что обещает.** Она
  утверждала, что пароль «никогда не попадает» в журнал установки, который
  панель отдаёт целиком, но следила только за одной командой записи —
  прямая дописка `echo "$MQTT_PASS" >> …install.log` её не роняла. Теперь
  разрешён белый список из четырёх мест, где секрет вообще может появляться,
  а любая другая строка с ним роняет сборку и печатается целиком.
- **Отбор проверок по изменённым файлам больше не теряет файлы с не-ASCII
  именами.** Половина, читающая закоммиченные изменения, разбирала вывод git
  без `-z`, и путь с кириллицей возвращался в кавычках — такая строка не
  совпадала ни с одним `covers`, и проверка молча пропускалась. В репозитории
  таких путей сегодня нет; направление ошибки — «проверок запускается меньше»,
  поэтому исправлено до, а не после.
- **Пропуск больше не выдаётся за успех.** В `web-auth-behaviour` три
  утверждения о том, что защита от перебора пароля действительно подключена к
  `login.cgi`, печатали `ok`, если вспомогательная библиотека не читалась;
  теперь это отказ. Условие, которое не может не выполниться (счётчик «>= 0»),
  заменено настоящим: хранилище сессий обязано было реально содержать файлы.
- **Сообщения об ошибках больше не отправляют читателя не туда.** Проверка
  MQTT-эндпоинта при пропавшем `timeout` писала «публикация не выполнялась»,
  хотя публикация была; проверка переводов при удалении одной строки словаря
  жаловалась на «словарь пуст или недоступен» вместо того, чтобы назвать
  удалённую строку. Проверка сетевого доступа к шлюзу считала пять своих
  отказов одним.
- **Контракт `rs485-roster` называет обе половины проверки.** Раздел «Проверка
  контракта» знал только тест производителя; теперь в нём есть и строка
  потребителя, и это закреплено механически — если ссылка исчезнет, проверка
  упадёт (как уже сделано для контракта `mqtt-set`).

## 1.0.6.23 - Найдена причина самосброса выходов модуля MR-02m (август 2026)

### Диагностика — RS-485

- **Выход модуля, который сам возвращался в ноль, — это настройка модуля, а
  не поломка.** Регистр Holding 134 «время без опроса, с»: если он не нулевой,
  модуль гасит ВСЕ свои выходы, не получив за это время ни одного кадра,
  сбрасывающего его счётчик неактивности. На стендовом 16DO по адресу 11 стояла
  1 секунда — меньше реального промежутка между такими кадрами на линии, где мост
  опрашивает по кругу несколько устройств, поэтому выход падал сам собой через
  10–25 секунд.
  Значение хранится в EEPROM и переживает перепрошивку приложения, из-за чего
  обновление прошивки выглядело безрезультатным. Причина доказана на стенде
  переключением туда-обратно: 0 — держит 60 с, 1 — падает через 20 с, 0 — держит.
  Модуль исправлен, вся линия COM4 проверена: у остальных модулей 0.
- **Изменений в веб-интерфейсе и на устройствах нет** — версия несёт только
  запись найденной причины (`.ai-dev/notes/mr02m-inactivity-timeout.md`) и
  задачу в бэклоге: предупреждать в окне настройки модуля о значении короче
  круга опроса.

## 1.0.6.22 - Имя устройства телеметрии = имя платы (август 2026)

### Телеметрия

- **Пищалка, дискретные выходы и аварийный светодиод платы снова управляются.**
  Идентификатор телеметрии собирался склейкой префикса с именем хоста
  (`sa02m-SA-02m`), а остальные подсистемы использовали `sa02m-SA-02`. Служба
  была подписана на топик, в который никто не пишет: команды не доходили, журнал
  молчал, а залежавшееся retained-сообщение показывало в приложении Яндекса
  состояние, обратное реальному железу. Теперь идентификатор — это имя платы без
  склеек: явная настройка, затем `/etc/sa02m_telemetry.conf`, затем имя хоста.
- **Внимание интеграторам: дерево топиков переименовано.** Внешние клиенты
  (SCADA, скрипты, сторонние интеграции), подписанные на прежнее имя, нужно
  перенаправить на новое. Устаревшие retained-сообщения снимаются — но только
  при двух доказательствах владения (локальный брокер и собственная метка
  драйвера), чтобы не стереть данные соседней платы на общем брокере.
- **После обновления служба берёт новое имя только при перезапуске.** Юнит
  `sa02m-telemetry` добавлен в манифесты перезапуска; путь обновления, который службу не перезапускает,
  оставит прежнее имя до перезагрузки платы.

## 1.0.6.20 - Образ больше не уносит привязку Алисы с платы-донора (август 2026)

### Безопасность — снятие образа

- **Клон больше не «становится» донором в облаке Алисы.** Шлюз опознаёт
  контроллер только по сертификату, поэтому образ, снятый с **привязанной**
  платы, делал все платы из этого образа ОДНИМ контроллером: устройства платы
  покупателя показались бы в чужом «Доме с Алисой». Теперь при снятии образа
  идентичность платы (сертификат, приватный ключ, claim-токен) стирается **до**
  начала копирования, поэтому она не попадает ни в поток, ни в промежуточные
  файлы, ни в опубликованный образ. Стираются и «недописанные» копии этих
  файлов, которые остаются на плате, если привязку прервали сбоем или
  отключением питания: это тот же ключ под другим именем.
- **Привязки устройств тоже не клонируются.** Список комнат и устройств донора
  приводится к пустому: иначе на каждой новой плате появлялись бы чужие
  «устройства-призраки». В образе на диске такой остаток уже был найден
  (тестовая привязка «Lab Switch»), как и включённый клиент Алисы.
- **Клиент Алисы в образе выключен и не в автозапуске** — новая плата стартует
  с карточкой «Алиса: не привязано» и подключается под своей идентичностью.
  Привязка из веб-интерфейса включает службу как раньше.
- **Очистку нельзя пропустить.** Проверка образа — безусловная и фатальная:
  если в каталоге идентичности осталось хоть что-то, кроме общего сертификата
  шлюза, сборка образа останавливается с ошибкой, а не выпускает такой образ.
  Проверка устроена «разрешено только это», а не «запрещено вот это», поэтому
  её не обойти файлом с новым именем. Флаг тестовых снимков на неё не влияет.
- **Общий сертификат шлюза (`ca.crt.pem`) и адреса шлюза сохраняются** — это
  конфигурация, а не идентичность платы; их удаление тихо сломало бы Алису на
  всех клонах сразу.
- **Флешка со старым образом тоже безопасна:** приёмники записи
  (`autorun.sh`, `autorun-fel.sh`) чистят идентичность на уже записанном
  разделе — это защита для образов, снятых до этой правки.
- **Сброс привязки Алисы вручную** — `tools/imaging/reset-alice-enrollment.sh`
  (близнец такого же скрипта для облака): отвязать донора перед снятием образа
  или «раз-клонировать» плату, прошитую старым образом.
- **Factory reset не изменился.** Плата, у которой делают сброс к заводским
  настройкам, свою привязку к Алисе СОХРАНЯЕТ — это противоположная политика, и
  смешение двух политик как раз и было причиной дефекта. Правка, которая
  попыталась бы их объединить, теперь не проходит проверку сборки.

### Документация и проверки

- Новый контракт `docs/contracts/image-identity-reset.md` — единственный дом
  списка очистки, четырёх площадок и разделения «снятие образа ≠ factory reset».
- Ручная процедура снятия образа (`docs/deployment.md` §2 и чек-лист §10)
  дополнена привязками и `client_enabled` — раньше в ней был тот же пробел.
- Новая проверка сборки `alice-image-identity` (17 мутаций подтверждают, что
  она действительно краснеет): сверяет списки очистки во всех четырёх копиях,
  ловит и недо-очистку, и пере-очистку, и попытку спрятать очистку за флагом,
  и случай, когда очистка описана, но не вызывается.

## 1.0.6.19 - Алиса: привязки применяются без перезапуска (август 2026)

### Алиса — правка привязки больше не «гасит» дом

- **Сохранение привязки не перезапускает клиента.** Раньше любая правка
  (добавить устройство, переименовать, удалить комнату) перезапускала службу
  вместе с соединением с облаком — и на стенде аккаунт на 60–150 секунд
  показывал НОЛЬ устройств: если в это окно Алиса запрашивала список, человек
  видел пустой дом. Теперь клиент сам перечитывает список привязок за ~1 с
  после сохранения, связь при этом не рвётся. Правка, сделанная в момент
  обрыва связи, применяется при следующем подключении.
- **Подписки на топики пересчитываются на лету:** новые добавляются, снятые
  снимаются, нетронутые не трогаются. Первое (сохранённое брокером) значение
  нового топика по-прежнему попадает в кэш, но не отправляется как «изменение»
  — правило 1.0.6.16 сохранено и теперь закреплено тестом.
- **Испорченный файл привязок больше не опасен:** клиент продолжает работать
  на прошлом списке и пишет ошибку в журнал.
- **Перезапуск остался там, где он действительно нужен** — включение,
  выключение и привязка к аккаунту (сертификат и признак включения читаются
  при старте). Перезапуск пропускается только тогда, когда служба прямо сейчас
  на связи и действительно перечитывает список; во всех остальных состояниях
  она перезапускается как раньше — поэтому свежий сертификат после «Привязать»
  подхватывается сразу. На плате со старой версией службы всё работает как
  раньше: помощник видит, что клиент не умеет перечитывать список, и
  перезапускает его — без промежуточных состояний.
- **Новое устройство по-прежнему появляется в приложении после «Обновить
  список устройств»** — прислать список первыми технически нельзя, обновление
  всегда запрашивает Алиса.

### Алиса — восстановление связи после перезапуска

- **Пауза перед повторным подключением стала лестницей вместо фиксированной
  минуты.** Любая ошибка связи стоила ровно 60 секунд, и первая же случайная
  осечка растягивала возврат в сеть до ~2,5 минут (замер на стенде 1.135).
  Теперь ожидание растёт постепенно (~2 · 4 · 8 · 16 · 32 · 60 с) со случайным
  разбросом ±25 % — при массовом обновлении платы не ломятся в облако разом.
  Счётчик сбрасывается только после устойчивого сеанса, чтобы обрыв через
  несколько секунд не превратился в непрерывный долбёж.
- **Каждый завершённый сеанс пишется в журнал одной строкой** — идентификатор
  сеанса, время подключения и отключения, длительность и причина обрыва (наш
  собственный останов, причина от библиотеки или честное «неизвестно»). Это
  данные для разбора обрывов на стороне облака; догадки не подставляются.

---

## 1.0.6.18 - Алиса: все показания ДТВ и анализатора сети (август 2026)

### Алиса — одна карточка на устройство

- **Привязка теперь может нести несколько показаний.** В «Управлении
  привязками» у устройства появился список показаний: выбираете вид
  (температура, влажность, давление, углекислый газ, летучие вещества,
  присутствие, напряжение, ток, мощность, освещённость) и топик — и так
  столько строк, сколько нужно. В приложении Яндекса это ОДНА карточка со
  всеми показаниями.
- **ДТВ — одной карточкой:** температура, влажность, давление, CO₂, летучие
  вещества и присутствие. Проверено на стенде: 23,5 °C · 36,7 % · 755,4 мм
  рт. ст. · 513 ppm · 0,27 · «не обнаружено».
- **Анализатор сети — четыре карточки:** фазы A/B/C (напряжение, ток,
  мощность каждой) и «сумма». Так пришлось разложить потому, что Алиса
  различает показания по виду, а не по номеру: три «напряжения» на одной
  карточке она считает одним. Проверено на стенде: 220,1 В · 0,004 А · 0 Вт.
- **Давление — в мм рт. ст.** (датчик отдаёт кПа, пересчёт делает плата).
- **Расстояние до объекта показать нельзя** — в схеме умного дома Яндекса
  нет такого показания; выдумывать подмену не стали.

### Алиса — исправления, без которых карточки с несколькими показаниями не работали

- **Обновлялось только одно показание из всех.** Ограничитель частоты
  считал бюджет на весь вид показаний устройства, а не на каждое: карточка
  из пяти показаний обновляла бы по одному раз в ~25 минут.
- **Два показания в одной отправке слипались в одно** (та же причина в
  сборке пакета).
- **Единица измерения летучих веществ не принималась** проверкой конфигурации.
- **Присутствие всегда читалось как «нет»**: мост публикует «1.0»/«0.0», а
  разбор ожидал целое.

---

## 1.0.6.17 - Проверка качества видит весь Python репозитория (август 2026)

### Внутреннее (на устройстве ничего не меняется)

- **Гейт синтаксиса Python проверял только `opt/`.** Скрипты, которые едут на
  плату из `etc/` (`sa02m-grat-arp.py` — systemd-юнит и cron,
  `sa02m-mqtt-external-info.py` — ставится `05-mqtt.sh`), и вся сборочная
  оснастка (`scripts/`, `tools/`: образы, SSH, обновление, синхронизация
  версий) не проверялись вовсе — сломанный файл проходил полную проверку и
  падал уже на устройстве при старте службы. Найдено аудитом 2026-08-26.
- **Как исправлено.** Гейт `py-syntax` покрывает `etc opt scripts tools`.
  Проверено намеренно сломанным файлом: до правки проверка была зелёной,
  после — падает и снова зеленеет, когда файл убран.

---

## 1.0.6.16 - Алиса: привязка доводится до конца сама (август 2026)

### Алиса — привязка

- **После «Завершить привязку» карточка возвращалась к «Привязать»** и
  показывала «Нет сертификата», хотя сертификат был выпущен: работающий
  клиент оставался в режиме ожидания и перечитывает сертификаты только при
  старте. Теперь после успешного выпуска клиент перезапускается сам.
- **Статус обновляется сразу**: после привязки и включения/выключения панель
  опрашивает состояние раз в секунду (до 20 с или пока состояние не
  устоялось), а не раз в 5 с — «подключение» больше не выглядит зависшим.
- **Сообщения**: вместо служебной английской строки шлюза показывается
  «Сертификат установлен, подключаем…»; успешные сообщения сами исчезают
  через 5 с (ошибки и ссылка привязки остаются).
- **«Статус: значение»** выровнено по правому краю — как остальные строки
  плитки.

### Алиса — показания датчиков доходят до приложения

- **Устройства появлялись в «Доме с Алисой», но значения оставались пустыми.**
  При старте клиент отбрасывал retained-сообщения MQTT целиком — а это
  единственное состояние, которое есть у только что запущенного клиента.
  Кэш оставался пустым до следующей публикации моста: у стабильного
  показания она может не наступить вовсе. Теперь retained складывается в
  кэш (из него отвечает опрос Алисы), но по-прежнему не рассылается как
  событие изменения — шторма в шлюз нет. Проверено на стенде: опрос отдаёт
  живые 21.9 °C (ДТВ) и 21.7 °C (12АИ канал 7).

### Алиса — датчики модулей МР-02м

- **В списке топиков появились каналы модулей МР-02м** (аналоговые входы/
  выходы, дискретные, температура МК). Раньше пикер видел только плату, ДТВ и
  СЭ, поэтому датчики температуры на модуле 12АИ нельзя было привязать.
  Проверено на стенде: канал ai_7 модуля 12АИ отдаёт живую температуру.

---

## 1.0.6.15 - Алиса: датчики ДТВ и СЭ в умном доме (август 2026)

### Алиса — датчики

- **В «Управлении привязками» появился выбор типа устройства**:
  Переключатель / Температура / Влажность / Напряжение / Ток / Мощность.
  Датчики отдаются Алисе как показания (`devices.properties.float`):
  температура и влажность — климат-карточкой, электрические величины СЭ —
  обычным датчиком. Одна привязка — одно устройство в Алисе.
- **Пикер MQTT-топиков теперь видит устройства ДТВ и СЭ** моста
  (`type: dtv` / `type: ce02m3` в конфиге) — раньше в списке были только
  контролы самой платы, и привязать датчик было не к чему.
- **Честная недоступность**: нечитаемое показание датчика больше не
  превращается в «0» — свойство опускается, Алиса показывает «недоступно».
- Правка привязки сохраняет id и комнату при смене типа; Алиса видит
  изменения после «Обновить список устройств» (заметка в справке, обновление
  значений — при опросе, до ~60 с).

---

## 1.0.6.14 - OTA: режим 0755 для хелперов без .sh в /usr/local/sbin (август 2026)

### Обновление

- **Web OTA ставила extension-less хелперы как 0644** — после каждого OTA
  `sa02m-set-storage-auto-format` и `sa02m-set-cpu-profile` теряли +x:
  кнопка «Автоформат exFAT» — «НЕ УСТАНОВЛЕНО», переключение CPU-профиля —
  тихий отказ.
- **Как исправлено.** `deploy_mode(rel, dst)` в `sa02m-update-runner.sh`:
  режим по **назначению** (`/usr/local/sbin`, `libexec`, `bin`, dhclient-hooks
  → 0755), не по расширению исходника. Gate `ota-deploy-mode-contract`.

### Алиса

- **«Привязать» падала с `enrollment_failed / Permission denied:
  /var/lib/sa02m-alice`** на свежих платах. Каталог состояния вычищается при
  подготовке образа (`cleanup-donor.sh`) и не воссоздавался; после полного
  install он был `root:root 0750` — а enroll (запись `device.key.pem` /
  `device.crt.pem`) выполняется CGI от **www-data**, которому писать было
  некуда.
- **Как исправлено.** Каталог теперь `www-data:www-data 0700`
  (граница доверия не меняется — ключ и сегодня пишет www-data):
  `etc/tmpfiles.d/sa02m-alice.conf` (создание на каждом буте + идемпотентная
  миграция прав на живых платах) едет через installer (`06-alice.sh`),
  www-only деплой и web OTA (runner применяет tmpfiles сразу, без перезагрузки).

### Алиса — правка и удаление привязок

- **В «Управлении привязками» появились «Изменить» и «Удалить»** у каждого
  устройства (раньше — только добавление; каждое сохранение создавало новую
  запись). «Изменить» подставляет имя и MQTT-топик в форму (кнопка становится
  «Сохранить», появляется «Отмена»), id и комната сохраняются — дубликат не
  создаётся. «Удалить» — с подтверждением; счётчики и список обновляются.
- **Клиент подхватывает правки сам**: после успешного изменения привязок CGI
  перезапускает `sa02m-alice-client` (новый verb `restart` в
  `sa02m-alice-web-trigger.sh`), если клиент включён — реестр устройств и
  MQTT-подписки строятся при старте.
- Ограничение (подсказка в модалке): Алиса увидит изменения после
  «Обновить список устройств» в приложении «Дом с Алисой» — шлюз не пушит
  discovery-инвалидацию.
- **Зависшее «ожидание завершения» разблокируется само.** Признак ожидания
  теперь приходит от бэкенда (`link.pending`): протухшая или брошенная
  заявка возвращает карточку к «Привязать» — раньше session-флаг браузера
  держал «Завершить привязку» навсегда, а шлюз отвечал «HTTP 400». К ошибке
  завершения добавлена подсказка «если ссылка устарела, нажмите „Привязать“
  заново».
- **Статусы плиток выровнены по правому краю** (Клиент/Шлюз/Соединение/
  Сертификат у Алисы, Агент/Туннель/… у Облака — одно правило для всех
  плиток «Управления»), «Последний отчёт» — «N сек. назад» вместо «Nс назад»
  (также «мин.»/«ч.»).
- **Ссылка привязки теперь видна на карточке.** Раньше после «Привязать»
  страница OAuth открывалась только через `window.open` — блокировщик
  всплывающих окон молча съедал её, и текст «Откройте ссылку привязки»
  оставался без самой ссылки; после F5 или случайного закрытия вкладки
  вернуться к привязке было нельзя. Теперь ссылка «Открыть ссылку привязки»
  рисуется прямо в сообщении карточки и живёт всё окно ожидания (URL
  отдаётся статусом из pending-заявки — переживает F5 и другой браузер).

### Алиса / Управление

- **«Не удалось запустить службу» при запуске Яндекс Алисы из панели** —
  обоими путями. «Пуск» в списке служб делал голый `systemctl start`: при
  `client_enabled=false` клиент штатно выходит в standby, и проверка
  runtime-active честно отдавала отказ. «Включить» в карточке падало:
  atomic-записи конфига нужен WRITE на каталоге, а `/etc/sa02m-alice` был
  `0750` — www-data не мог создать temp-файл.
- **Как исправлено.** «Пуск»/«Стоп» Алисы синхронизируют `client_enabled`
  через тот же код, что и карточка; каталог конфигов → `0770 root:www-data`
  (installer + tmpfiles); atomic-запись сохраняет режим/владельца файла
  (запись от root больше не отбирает конфиг у www-data); триггер карточки
  делает защитный `unmask` перед запуском. Юнит-тесты добавлены.

### Установщик

- **Первая установка опционального стека на живой плате молча обрывалась**
  посреди модуля (на 1.135 `06-alice.sh` не доходил до юнитов/CGI — Алиса
  оставалась «полуустановленной»). Причина: захват rc идиомой
  `var=$(cmd); rc=$?` в `lib.sh` — под `set -e` упавший `systemctl
  is-active`/`is-enabled` (юнита ещё нет) убивал скрипт до `rc=$?`. На
  образах скрыто путём `SA02M_ROOTFS_BUILD`, на переустановках юниты уже
  есть — всплывало только на первой установке. Исправлено `set -e`-безопасным
  захватом (`rc=0; var=$(cmd) || rc=$?`); проверено на 1.135.

---

## 1.0.6.13 - Сеть: Ethernet № 2 — DHCP как у Ethernet № 1 (август 2026)

### Сеть / веб-панель

- **Тумблер «Статический IP» на Ethernet № 2 при OFF отключал порт**
  (`lan_conf_retire`), а не включал DHCP — в отличие от Ethernet № 1. Заводской
  дефолт 2-eth плат — `inet dhcp`, панель уничтожала его при первом сохранении.
- **Как исправлено.** OFF = `allow-hotplug eth1` + `iface eth1 inet dhcp` +
  `metric 100` (как installer); ON = static. Хук `eth1-default-route` ставится
  через pinned helper `sa02m-ensure-eth1-dhcp-hook.sh` (www-data не пишет в
  `/etc/dhcp` напрямую) и доезжает OTA/`update-www-only`.

---

## 1.0.6.12 - OTA: плагины MPLC (лицензия в веб) и правки sudoers (август 2026)

### Обновление / MPLC

- **Web OTA не обновлял `mplc_cyntron.so` / `mplc_protocol_fast_modbus.so`.**
  Плагины ставились только при полной установке (`09-mplc.sh`). После OTA на
  полевых платах оставался старый vendor `.so` (без публикации
  `/run/sa02m-mplc-license.json`) — карточка «Лицензия» в веб не получала
  актуальные данные от драйвера.
- **Как исправлено.**
  - `etc/sa02m-update-runner.sh`: closed-set `firmware/mplc4/*.so` → `/opt/mplc4/`,
    restart `mplc4` после apply.
  - Offline allowlist + deploy-map + `validate_package` / packer — те же пути.
  - `scripts/update-www-only.sh`: установка плагинов + restart mplc4 при изменении.
  - Gate `mplc-ota-deploy-contract`.
- **Дополнительно:** после OTA `chmod 0440` для `sa02m-*` sudoers (иначе
  `visudo -c` WARN при 0644).

---

## 1.0.6.11 - Безопасность: B1 deploy-gap — legacy sudoers и OTA-хелперы (август 2026)

### Безопасность (аудит B1, deploy-слой)

- **1.0.6.10 не закрывал эскалацию на OTA/обновлённых платах.** Старый
  `/etc/sudoers.d/www-data` (сырой `tee`/`ifup`/`reboot`) и `sa02m-www.fragment`
  не удалялись; OTA клала B1-хелперы без `.sh`, тогда как sudoers/CGI ссылаются
  на пути с `.sh`.
- **Как исправлено.**
  - `scripts/lib.sh`: `sa02m_cleanup_b1_deploy_artifacts()` — allow-list удаление
    `www-data`, `sa02m-www.fragment` + extension-less twins хелперов.
  - `scripts/03-webserver.sh`, `scripts/update-www-only.sh`: вызов cleanup после
    установки `sa02m-www`.
  - `etc/sa02m-update-runner.sh`: `map_dst` сохраняет `.sh` для B1-хелперов;
    cleanup после deploy.
  - `scripts/offline-update-deploy-map.json`: явные пути `/usr/local/sbin/*.sh`.
  - `.ai-dev/quality/checks/sudoers-pin-contract.sh`: секция 8 (deploy-gap gate).

---

## 1.0.6.10 - Безопасность: закрыта возможность стать root через веб-панель без пароля root (август 2026)

### Безопасность (аудит B1)

- **Закрыта эскалация «веб-сессия → root без пароля root».** Строка sudoers для
  `www-data` давала непиннованный `/usr/bin/tee` (произвольная запись любого файла
  от root), а также непиннованные `ifup`/`ifdown` (исполнение команды root через
  `pre-up`-станцу), `kill` (любой PID) и `i2cset` (произвольная запись I2C). Через
  командную строку «Управление» (`cmd_exec.cgi`) украденная сессия одним вызовом
  `echo '…NOPASSWD: ALL' | sudo -n tee /etc/sudoers.d/zz` получала полный root в обход
  парольного гейта. Теперь `www-data` держит ТОЛЬКО пиннованные хелперы и фиксированные
  аргументные векторы.
- **Как исправлено.**
  - `tee` для сетевых конфигов → новый хелпер `sa02m-iface-conf-write.sh`
    (`case`-allow-list из 4 имён LAN-конфигов и их `.sa02m-bak`, отказ по symlink)
    **с валидацией СОДЕРЖИМОГО**: построчный allow-list строк ifupdown, где
    exec-директивы (`pre-up`/`up`/`post-up`/`*-down`/`source`/`mapping`) разрешены
    ТОЛЬКО в перечисленных безопасных формах (klogic-hook `/home/klogic/adjust-<if>`,
    install-hook `ip route replace default via <ip> dev <if> metric <n>`), любой
    другой хук/ключевое слово — отказ без записи. Без этого пиновка лишь ПЕРЕНОСИТ
    эскалацию: `www-data` вызвал бы хелпер напрямую и записал `pre-up /bin/sh …`
    в `eth0.conf`, а `ifup eth0` выполнил бы это от root. Бэкапы `.sa02m-bak`
    инертны (не сорсятся) — им валидация содержимого не нужна.
  - `tee` в sysfs GPIO + `gpioset`/`gpioget` + `kill` + запись pid/state → один хелпер
    `sa02m-usb-power.sh` (закрытый набор глаголов, проверка chip/line/pin по конфигу
    платы, внутренний kill только по совпадению `/proc/<pid>/cmdline` с нашим gpioset).
  - `i2cset`/`i2cget` — грант **убран целиком**: `www-data` уже в группе `i2c`, а
    `/dev/i2c-*` group-rw, поэтому I2C идёт напрямую (мёртвая sudo-ветка удалена).
    Установщик сохраняет `usermod -aG i2c www-data` и udev-правило — без группы бипер
    бы сломался.
  - `ifup`/`ifdown` — аргументно пиннованы к 4 именам `{eth0,eth1,end0,end1}`.
- **Одна строка sudoers на всё.** `etc/sudoers.d/sa02m-www` — единый коммитнутый файл,
  ставится ЦЕЛИКОМ во всех трёх путях установки (`03-webserver.sh`, `update-www-only.sh`,
  офлайн через `install.sh`). Переустановка ПЕРЕЗАПИСЫВАЕТ старый файл и убирает опасную
  строку по построению (раньше `update-www-only` дописывал недостающее и никогда не
  удалял устаревший грант). Убраны heredoc, дописывание и `.fragment`.
- **Для веб-пользователя и устройств поведение не меняется.** Применение сети,
  управление службами, бипер, индикация, сброс USB-питания, установка времени —
  всё работает как прежде, но через пиннованные замены.
- **Гейты.** Новый `sudoers-pin-contract` (RED против дерева до фикса, GREEN после):
  доказывает отсутствие raw `tee`/`ifup`/`ifdown`/`kill`/`i2cset`/`gpioset` в гранте,
  0 `sudo tee` в `apply.cgi`, наличие и валидацию хелперов, i2c-предусловие в том же
  изменении, единый путь установки; плюс песочница хелпера записи (allow/refuse/symlink).
  `visudo -cf` прогоняется при каждой установке (`sa02m_harden_sudoers`). Обновлены
  `iface-naming-contract` и `mplc-project-deploy-contract` под новый дом гранта.
  Исправлена модель угроз (`docs/threat-model.md`): три строки, ошибочно утверждавшие,
  что пиновка sudo эскалации не даёт.

## 1.0.6.9 - Обновление: не переустанавливает неизменённые файлы (август 2026)

### Обновление веб / раннер

- **Исправлено: обновление ставит все 300+ файлов заново, даже если изменились
  единицы.** Раньше раннер при каждом обновлении для КАЖДОГО файла делал
  резервную копию (`cp -a`), запись в журнал и установку во временный файл с
  двойным `fsync` — на маломощном ARM это и есть многоминутное «висит на
  установке пакетов», хотя patch-релиз меняет считанные файлы.
- **Что сделано.** В `apply_deploy_items()` добавлен предикат `is_unchanged`:
  файл пропускается (без копии, без журнала, без установки), только если он уже
  установлен идентично по ВСЕМ трём осям — содержимое (`cmp`), права (0644 и 644
  сравниваются как восьмеричные, а не строкой) и владелец (когда он задан в
  манифесте). Любое сомнение — ставим файл как прежде (fail-safe к установке,
  не к молча устаревшему файлу). Файл с верным содержимым, но неверными правами
  (класс 0644-против-0755) переустанавливается, права исправляются.
- **Совместимость сохранена.** Формат манифеста не изменён; пропущенный файл
  считается выполненным, поэтому `files_done == files_total` и обновление с
  нулём изменений завершается успехом; журнал/откат для реально изменённых
  файлов работают как раньше (гарантия восстановления 1.0.6.2 сохранена).
- **Регрессия зафиксирована** тестом `scripts/dev/test-update-deploy-skip.sh`
  (строка качества `update-deploy-skip`): пропуск, деплой изменённого файла,
  переустановка при неверных правах, счётчик прогресса и откач через журнал.

---

## 1.0.6.8 - Обновление: без зависания на проверке сервисов (август 2026)

### Обновление веб / раннер

- **Исправлено: обновление больше не зависает на «Проверка сервисов».** После
  долгого копирования файлов раннер мог остановиться на
  `systemctl restart fcgiwrap` (UI продолжает поллить CGI) — транзакция
  оставалась в `verifying`, сервисы не поднимались.
- **Что сделано.** Таймауты на `systemctl` (`_systemctl_bounded`), явные логи
  шагов health; прогресс apply в журнале каждые 10 файлов; `recover` при
  полном deploy на `verifying` завершает обновление, а не откатывает дерево.

### Управление / UI «Обновление»

- **Этап прогресса больше не дублируется** над и под полосой: сверху текст
  этапа, под баром только процент.
- **«Текущая версия» / «Доступная версия»** — подпись и значение в одну строку
  (колонка dt по ширине текста, без переноса).

---

## 1.0.6.7 - Лог обновления в Журнале событий (август 2026)

### Управление / Обновление

- **Исправлено: отладочный вывод обновления больше не ломает узкую плитку.**
  Сообщения процесса («Обновление веб» / из файла) раньше писались в
  `<pre>` внутри карточки «Обновление» — длинные строки не помещались.
- **Что сделано.** Блок `#web-upd-log` убран. Весь лог обновления выводится
  в общий **Журнал событий**. В карточке остаются только краткий статус и
  прогресс; при ошибке — подсказка «См. Журнал событий».

---

## 1.0.6.6 - Плата больше не загружается без DNS (август 2026)

### Сеть / системные скрипты

- **Исправлено: плата могла загрузиться без DNS, и обновление веба падало с
  «Could not resolve host».** Снаружи всё выглядело исправным — плата
  пингуется, панель открывается, адрес и шлюз на месте, — но
  `/etc/resolv.conf` был пуст, и любая операция по имени (обновление веба,
  привязка к облаку, синхронизация времени по имени сервера) не работала.
  Отказ был молчаливым: до первой попытки разрешить имя его ничто не выдавало.
- **Почему так получалось.** На холодном старте установка сети иногда
  запускается раньше, чем физический линк успел согласоваться. Тогда шаг
  «прописать шлюз» падает, а вместе с ним обрывается вся установка интерфейса —
  до того места, где система обновляет список DNS-серверов. В результате DNS
  не настраивался вообще. Отдельно от этого в журнале оставались две «упавшие»
  службы сети — теперь их нет.
- **Что особенно обидно:** на плате уже лежал рабочий запасной список
  DNS-серверов, но применить его было некому — этим занимался ровно тот шаг,
  который не выполнялся.
- **Что сделано.** Во-первых, перед установкой сети плата теперь **ждёт
  появления линка** — по умолчанию до 10 секунд. Ожидание можно изменить или
  отключить: `IFUP_CARRIER_WAIT_SECS` в `/etc/sa02m_network.conf` (`0` —
  выключить). Ждём только на порту, где кабеля ещё нет; на плате с
  подключённым кабелем загрузка не замедляется.
  Во-вторых, добавлена независимая **подстраховка**: отдельная служба при
  каждой загрузке проверяет, что DNS настроен, и если нет — настраивает его
  сама, из настроек интерфейса или из запасного списка. Она срабатывает даже
  тогда, когда установка сети не удалась совсем.
- **Безопасно для работающих плат.** Подстраховка трогает только список
  DNS-серверов: она никогда не переподнимает интерфейс, не меняет адрес и не
  трогает маршруты, поэтому не может выбить из сети плату, на которой вы прямо
  сейчас работаете. Уже настроенный DNS она не переписывает. Настройки сети в
  панели, формат файлов конфигурации и все поля, которые читают внешние
  системы, не изменились.
- **Что видно в журнале.** Служба пишет строку только когда действительно
  что-то починила — то есть регулярные записи означают, что установка сети всё
  ещё падает и стоит разобраться. Длительность ожидания линка пишется каждую
  загрузку.
- **Приезжает по обновлению веба — работать начнёт со следующей загрузки.**
  Подстраховка DNS доедет до плат в поле обычным обновлением, но её задача —
  именно загрузка, поэтому до перезагрузки на плате ничего не изменится. На
  первой же загрузке после обновления подстраховка отрабатывает (её вызывает
  служба холодного старта, включённая на каждой плате) и заодно включает
  собственную службу подстраховки, которая со второй загрузки работает уже
  независимо от всего остального. Ни одна загрузка без подстраховки при этом не
  остаётся. Ожидание линка обычным обновлением **не** доставляется — для него
  нужна полная переустановка или новый образ (подробности —
  `docs/contracts/boot-network-dns.md`).
- **Проверено пока только на стенде разработчика.** Исправление собрано и
  покрыто автотестами, но на реальной плате ещё не наблюдалось: приёмочные
  прогоны с отключением кабеля описаны в
  `docs/contracts/boot-network-dns.md` и должны быть выполнены до снятия
  золотого образа.

## 1.0.6.5 - Драйвер MPLC с публикацией лицензии едет в поставке (август 2026)

### MPLC

- **`firmware/mplc4/mplc_cyntron.so` обновлён** — это та сборка, что публикует
  лицензию рантайма в `/run/sa02m-mplc-license.json`, откуда её берёт карточка
  «Обновление проекта MPLC» (1.0.6.4). Без этого шага фича жила только до
  первой переустановки: `scripts/09-mplc.sh` считает `firmware/mplc4/`
  авторитетным источником и вернул бы на устройство прежний драйвер, а карточка
  снова показала бы прочерк.
- Файл публикуется атомарно и с правами 0644 — рантайм работает с нулевым
  umask, поэтому без явной установки режима файл оказывался доступен на запись
  всем. На плате без ключа драйвер сообщает «не активирована», а не
  демонстрационные лимиты (иначе панель показала бы безлимитную лицензию).
- Добавлен `firmware/mplc4/README.md`: что это за плагины, почему каталог
  авторитетный, откуда берутся исходники и как пересобрать под ARM.

## 1.0.6.4 - Лицензия MPLC: карточка снова показывает номер, точки и клиентов (август 2026)

### Обновление проекта MPLC

- **Исправлено: на лицензированной плате карточка показывала «Лицензия —».**
  Панель читала лицензию только из журналов рантайма MPLC4, а этот рантайм
  (1.3.10.34421) запускается с выключенной записью журналов на хост — читать
  было нечего. Теперь панель сначала берёт лицензию из служебного файла,
  который модуль ЦИНТРОН публикует при старте рантайма (журналы не нужны), и
  только затем — из журнала, как раньше. Сам модуль поставляется отдельно, с
  прошивкой драйвера; до его установки карточка ведёт себя ровно как сейчас.
- **Исправлено: число точек было взято не из того поля.** Панель показывала
  количество экземпляров вместо количества точек — на стенде это «Точки: 1»
  вместо реальных 100. Соответствие полей приведено к документации MasterSCADA.
- **Строка лицензии стала информативнее:** вместо «Точки: 100 · Клиенты: 1»
  выводится **«№ 413850 · 100 / 1»** — номер лицензии виден сразу, без захода в
  IDE, а строка по-прежнему помещается в одну строку на узкой карточке.
  **При наведении курсора** всплывающая подсказка расшифровывает числа:
  «Лицензия № 413850 · точек: 100 · клиентов: 1», и только в ней показываются
  экземпляры, если их больше одного. Состояния «не активирована» и «—»
  сохранены без изменений.

### Документация

- Добавлено руководство по API рантайма MPLC4 для сопровождения
  (`docs/agent-rules/mplc4-api.md`): как обращаться к методам рантайма, где
  живёт лицензия, что даёт включение журналов на хост и какой путь был
  проверен и отвергнут. Всё — по результатам замеров на реальной плате.

---

## 1.0.6.3 - Облако: проба связи больше не врёт «нет интернета» (август 2026)

### Облако

- **Проба доступности облака больше не срывается на медленном DNS.** Лимит
  `--max-time` поднят с 4 до 5 секунд. На стенде исправная сеть с медленным
  резолвером укладывалась в 4,24 с и читалась как «нет интернета»: вердикт
  «моргал» между «подключено» и «нет интернета» от опроса к опросу, а кнопка
  запроса кода сопряжения при этом блокировалась. Запас в 5 секунд убирает
  ложный отказ, оставаясь жёсткой границей — опрос по-прежнему не может
  зависнуть на неотвечающем WAN.

## 1.0.6.2 - Свежепрошитая плата больше не «умирает после перезагрузки» (август 2026)

### Обновление ПО (восстановление после сбоя питания)

- **Исправлено: плата пингуется сразу после заливки, но не поднимается после
  первой перезагрузки.** Причина — в «золотой» образ попадало незавершённое
  обновление, а механизм восстановления (`sa02m-update-recover`) не мог его
  доиграть и падал на каждой загрузке. Две ошибки в аварийном откате:
  - Откат искал временную папку внутри рабочего каталога обновления, который
    после потери питания уже удалён, — и падал с ошибкой «нет такого файла»
    именно в том сценарии, ради которого существует. Теперь временная папка
    создаётся в гарантированно существующем каталоге.
  - При восстановлении файлов из резервной копии всем файлам жёстко ставились
    права `644`, из-за чего у восстановленных скриптов пропадал признак
    «исполняемый» (~37 системных служб не запускались, ошибка `203/EXEC`), а у
    защищённых файлов ослаблялись права. Теперь каждый файл восстанавливается со
    своими реальными правами и владельцем.

### Образ / заливка плат

- **Санитайзер донора (`cleanup-donor.sh`) теперь вычищает незавершённое
  обновление** из «золотого» образа: `transaction.json`, `update.lock`,
  `update.log`, каталоги `runner/` и `rollback/`. Так свежепрошитая плата больше
  не наследует чужую застрявшую транзакцию обновления. Учтённые метки
  установленной версии (`state/deployed_*`) и доверенные ключи обновления
  сохраняются; повторный запуск на уже чистом доноре ничего не ломает.

---

## 1.0.6.1 - Устройства ДТВ: датчики по-отдельности, внешний NTC/Pt1000, плавный зум графика (август 2026)

### Устройства (ДТВ / СЭ-02м-3)

- **Карточка ДТВ показывает каждый датчик метрики отдельно** с подписью типа снизу
  (температура: HDC1080 / MCP9808 / BME280 / DS18B20 / BME680; влажность: HDC1080 /
  BME280 / BME680; eCO₂: ZMOD4410 / BME680; давление: BME280 / BME680), синхронно
  прокручивая их раз в 5 с. TVOC — статичная подпись «ZMOD4410»; освещённость и
  присутствие (LD2412) не изменены.
- **Внешний датчик температуры** (аналоговый вход, рег. 6): в прокрутку добавлен
  `temp_ext` с подписью **NTC10k** (режимы 1–4) или **Pt1000** (5–7) по выбранному
  типу; показывается только когда датчик подключён (не в обрыве). NTC-обрыв
  отсекается по сентинелу прошивки; у Pt1000 обрыв = 0 °C и неотличим от реального
  0 (ограничение прошивки — отсекается только по диапазону).
- **Все датчики пишутся в архив** (по-сенсорные колонки в `dtv_samples`, миграция
  без потери данных) и рисуются на графике **отдельными сериями** (как фазы у СЭ).
- **График — плавный зум колёсиком мыши:** окно масштабируется непрерывно от ~1 мин
  до 30 дней (кнопки-пресеты 1ч…30д — быстрые шаблоны); история-API принимает
  произвольное окно (`window_s`) и сам подбирает шаг агрегации. При суб-минутном
  окне ось X показывает время **с секундами**; карточки измерения разницы между
  точками раскладываются **без наложения** друг на друга.

---

## 1.0.6.0 - Шлюз RS-485: прошивка по серийному номеру через режим Modbus TCP (август 2026)

### Устройства RS-485 (шлюз, флешер)

- **Прошивка модулей по серийному номеру (Fast Modbus 0xFD 0x46) через шлюз в
  режиме `modbus_tcp` теперь работает.** Флешер MR-02m (1.0.9.43+) сканирует и
  прошивает модули через шлюз SA-02m по TCP во всех трёх режимах, включая прошивку
  по серийному. Для этого в `opt/sa02m-serial-gateway/serial_gateway.py` три правки,
  проверенные полной железной матрицей на стенде (3 режима × быстрый/обычный поиск ×
  прошивка по адресу и по серийному, в т.ч. два устройства с одинаковым адресом):
  - **Кэп длины MBAP 253 → 260.** Кадр блока данных прошивки по серийному
    (`FD 46 08` + серийник, внутри FC16 на 123 регистра) приходит как MBAP-тело
    259 байт; при кэпе 253 соединение рвалось на каждом блоке. Стандартные Modbus
    PDU остаются ≤253.
  - **Адаптивный таймаут обмена.** Длинные FC16-кадры загрузчика могут отвечать
    дольше 1 с (нужно 2.5 с), но фиксированные 2.5 с ломали сканирование пустых
    адресов (молчащий адрес держал очередь порта). Обмен теперь берёт 2.5 с только
    для длинных кадров (>200 байт), иначе 1.0 с; клиентский дедлайн 3.0→3.5 с.
  - **Детерминированное кадрирование Fast-Modbus-ответов.** Новый хелпер
    `_fast_modbus_frame_len` кадрирует ответы `FD 46` по структуре (а не по тишине):
    прежняя эвристика «по паузе» резала двухвсплесковые ответы (0xFF-арбитраж, затем
    кадр) под нагрузкой 601-блочной прошивки. Стандартный RTU-путь (адреса 1..247)
    не затронут.
- Юнит-тесты: длины FD46-кадров (scan-cmd/reply, by-serial ACK/exception, partial,
  не-FD), граница MBAP-кэпа (259 принимается, 261 отклоняется), детерминированное
  кадрирование FD46 против неизменного FC03-пути. Покрыто рядом `py-unit-gateway`.

## 1.0.5.88 - Установщик: режим обновления (--refresh) без переустановки сторонних стеков (август 2026)

### Установщик / обновление

- **Повторная установка на настроенной плате больше не «расширяет» то, что решил
  оператор.** Появился режим `install.sh --refresh` (офлайн-обёртка обновления
  использует его по умолчанию): остановленные/выключенные/замаскированные оператором
  службы остаются такими; работавшая перезапускается на свежем коде один раз (свидетель
  `ActiveEnterTimestampMonotonic` не даёт двойного рестарта). Раньше повторный прогон
  поднимал заново node-red и другие удалённые/остановленные службы — теперь нет.
- **Сторонние стеки (Node-RED, CODESYS, MPLC, Docker, KLogic) в refresh не ставятся,
  не переустанавливаются, не обновляются и не включаются**, если только уже не
  установлены и не отключены оператором; тогда обновляется лишь sa02m-надстройка
  (drop-in'ы, наш override юнита, плагины) — без apt/pip/npm, без vendor-инсталлятора.
  Стеки sa02m (веб, прошивальщик, облако, MQTT-мост и т.д.) по-прежнему ставятся, если
  отсутствуют (зависимости — при наличии сети, оффлайн ⇒ WARN и деградация, не жёсткий
  выход).
- **Решение оператора запоминается** между перезагрузками и всеми путями установки в
  `/etc/sa02m_stacks.conf` (`present|absent|disabled`): «Удалить» в панели пишет
  `disabled` — такой стек не вернёт ни один путь. Дорога назад: кнопка «Установить» в
  панели или `install.sh --with-optional`.
- **Свежая установка на новой плате — байт-в-байт прежнее поведение** (режим по
  умолчанию — полная установка): новых состояний служб и пропусков не появляется.
- Внутреннее: все «расширяющие» вызовы systemd в установщике проходят через единый
  хелпер never-widen в `scripts/lib.sh` (статический гейт `installer-svc-policy-gate`);
  Docker-блок вынесен в `scripts/12-docker.sh`; починены две давние утечки (mplc4 из
  01-system, повторный вызов 11-devices из 03-webserver). Контракт и таблица вердиктов:
  `docs/contracts/installer-refresh-policy.md`. Для веб-пользователя и обычного OTA-
  обновления видимых изменений нет.

## 1.0.5.87 - Облако: frpc ставится автоматически при установке агента (август 2026)

### Облако (туннель frpc)

- **frpc теперь устанавливается сам, а не только предупреждает.** Раньше
  `05-cloud-agent.sh` лишь ставил юнит и писал WARN, если бинарника
  `/usr/local/bin/frpc` нет — плата, обновлённая со старой версии без frpc,
  оставалась «в сети» (heartbeat), но облачное управление не работало (туннель не
  поднимался). Теперь §6 ставит frpc идемпотентно, по порядку: (1) уже есть и
  рабочий → пропустить; (2) vendor-payload `/opt/vendor-installers/frpc/` → поставить
  (новые клоны, офлайн); (3) есть интернет → скачать закреплённый релиз frp 0.61.1
  (linux_arm) с **проверкой sha256 до установки** (неверный хэш — не ставим);
  (4) иначе WARN + указание на ручной комплект. Для старых плат без сети остаётся
  ручной комплект. Источник истины: `docs/vendor-integrations.md` → frpc.

## 1.0.5.86 - Флешер: скан через шлюз (rtu_over_tcp) и прошивка по семейству устройства (август 2026)

### Устройства RS-485 (флешер, шлюз)

- **Скан устройств через шлюз RS-485 снова находит устройства в `transparent` и
  `rtu_over_tcp`.** WB/fast-modbus-устройства (в т.ч. ДТВ) префиксуют ответ байтами
  арбитража `0xFF`; шлюз принимал их за Modbus-исключение и обрезал ответ до 5 байт —
  быстрый и обычный скан не находили устройство (в `transparent` работало, т.к. это
  сырой проброс). Теперь ведущие `0xFF` срезаются перед разбором кадра. Проверено на
  стенде (ДТВ + 5 МР-модулей на COM4, СЭ-02м-3 на COM2): и быстрый, и обычный скан
  находят все устройства в `transparent` и `rtu_over_tcp`. `modbus_tcp` для флешера
  (сырой RTU по serial-over-TCP) не подходит — ему нужен MBAP-клиент.
- **Прошивку через шлюз выполнять в режиме `transparent`.** Проверено вживую (реальный
  `FlasherProtocol`): полный протокол загрузчика (вход по reg 129 → чтение инфо
  reg 290/330 → блоки данных → возврат в приложение) проходит только в `transparent`
  (сырой проброс, тайминги контролирует клиент). В `rtu_over_tcp` скан работает, но
  прошивка ненадёжна — медленные операции загрузчика (стирание ~2.8 с) превышают
  внутренний таймаут `exchange()` шлюза (1 с); `modbus_tcp` не несёт кадры загрузчика.
  Итог: скан — любой из `transparent`/`rtu_over_tcp`, прошивка — только `transparent`.
- **Прошивка подбирается по семейству устройства.** Номер «свежей прошивки» теперь
  берётся из ветки манифеста для семейства отсканированного устройства, а не из
  глобального максимума версии. Раньше ДТВ и СЭ-02м-3 показывалась версия МР-02м
  (у них разные прошивки). Теперь ДТВ → RTU-Sensor (1.0.1.53), МР → MR-02m
  (1.0.12.15), СЭ-02м-3 → CE-02m-3 (1.0.7.3); для устройства без прошивки своего
  семейства — «нет прошивки для этого устройства».

## 1.0.5.85 - Устройства: графики и экспорт истории AI-каналов MR-02m (август 2026)

### Устройства (аналоговые модули MR-02m)

- **Графики по клику на карточку.** Клик по карточке AI-модуля (12AI / 6AI6AO /
  6AI2AO) открывает то же окно графиков, что у ДТВ: чипы по каналам «AI 1…AI 12»
  (отключённые входы скрыты), нормализованный обзор «Общее», выбор окна времени.
  Ось и легенда — с точностью по единице величины (°C — 1 знак, В — 3, мА — 2).
- **Экспорт истории** в Excel / текст для AI-модулей — тем же экспортёром, что у
  ДТВ/СЭ.
- **Архив AI-каналов.** Значения включённых каналов пишутся в историю каждые
  10 с (независимо от 1-секундной записи ДТВ/СЭ), хранятся 30 дней; для каждого
  отсчёта хранится единица измерения — при смене типа датчика график показывает
  честный разрыв, а не «сшитую» линию. Существующая история ДТВ/СЭ не
  затрагивается (обновление поверх рабочей базы неразрушающее).
- Контракт: `docs/contracts/devices-mr-history.md`.

## 1.0.5.84 - Устройства: MR-02m AI — стабильные значения и точность отображения (август 2026)

### Устройства (аналоговые модули MR-02m)

- **Значения больше не мигают.** При кратковременном сбое чтения по RS-485
  (12AI делит шину с другими модулями) значение канала больше не пропадает на
  один опрос — карточка удерживает последнее полученное значение, как это уже
  делают карточки ДТВ/СЭ. Пропадание («—») остаётся только для отключённого
  входа и при устаревании данных всего устройства.
- **Точность отображения по типу величины.** Каждое значение выводится с числом
  знаков после запятой по конвенции Wiren Board (°C — 1, В — 3, мА — 2 и т.д.),
  с сохранением хвостовых нулей: температура показывается как «28.0», а не «28».

## 1.0.5.83 - Устройства: карточка аналоговых модулей MR-02m (6AI6AO / 12AI) (август 2026)

### Устройства (аналоговые модули MR-02m)

- **Новая карточка для аналоговых модулей MR-02m** на вкладке «Устройства»:
  показывает значение каждого входа AI с подписью типа датчика под ним.
  **12AI** — сетка 4×3 (12 каналов), **6AI6AO / 6AI2AO** — 3×2 (6 каналов AI;
  выходы AO не отображаются). Над значением — метка канала «AI1…», под
  значением — короткий тип датчика («NTC 10k», «Pt100», «Pt1000», «ТХА»,
  «Ток 4–20 мА», …); полный тип доступен по наведению.
- Карточка **только для чтения**: без журнала/удаления; переименование виджета
  «✎» сохранено. Отключённый вход (тип «Выключен») и ошибка чтения → «—».
- Данные берутся из уже публикуемого мостом MQTT-кэша (значения, единицы, коды
  типов датчиков) — **прошивка и мост не менялись**. Карточка появляется только
  для модулей с AI-входами; DI/DO/AO-модули не показываются.

### Внутреннее

- Карта «код → тип датчика» вынесена в общий ES-модуль
  `static/js/ai-sensors.js` (одна точка правды для вкладок MQTT и «Устройства»),
  `devices.js` подключается как ES-модуль. devices-API (`sa02m-devices`)
  дополнен разбором MR-модулей — поля добавлены аддитивно, ДТВ/СЭ не затронуты.

## 1.0.5.82 - ДТВ: индикатор присутствия LD2412 + переименование виджетов (август 2026)

### Устройства (ДТВ)

- **Индикатор присутствия LD2412 на карточке ДТВ** — при обнаружении объекта в
  шапке карточки появляется бейдж «Присутствие» с расстоянием до объекта
  («· 2.4 м» / «· 80 см»). Расстояние берётся из регистров 25–30, которые и так
  читаются в одном FMB-кадре, — **дополнительного трафика по шине нет**. Бейдж
  скрывается, когда присутствия нет или данные устарели.
- **Мост ДТВ** дополнительно публикует `still_distance` (до неподвижной цели) и
  `detect_distance` (дистанция обнаружения); devices-API отдаёт
  `moving/still/detect_distance_cm` + вычисляемое `distance_cm` (живое
  moving → detect → still). Поля добавлены аддитивно — старый кэшированный
  фронтенд совместим.

### Устройства (все карточки)

- **Переименование виджета «✎»** — своё название карточки на устройство,
  хранится в браузере (localStorage), пустое поле возвращает стандартное имя.
- **Мобильная вёрстка** карточек: гибкие плитки 3-в-ряд (≤400 px → 2),
  компактный бейдж присутствия, альбомная ориентация — одна карточка на ряд,
  чтобы значения помещались. Проверено на 320/375/667/844 px.
- Английские подписи для новых всплывающих подсказок («Переименовать виджет»,
  «Датчик присутствия LD2412») добавлены в словарь i18n.

## 1.0.5.81 - mqtt.js загружается как ES-модуль (шаг 0 декомпозиции) (август 2026)

### Веб-интерфейс / MQTT (внутреннее, поведение не меняется)

- **`mqtt.js` подключается как нативный ES-модуль** (`<script type="module">`
  вместо IIFE-обёртки) — шаг 0 декомпозиции вкладки MQTT на модули
  (`docs/decisions/es-modules.md`). Тело файла не тронуто: удалены только
  строки обёртки `(function(){ 'use strict'; … })();`, все 18 публичных
  функций `window.mqtt*` (обработчики `onclick`, `mqttTabInit`/`mqttTabDestroy`
  из `app.js`, `mqttRefreshI18n` из `i18n.js`) остались на месте.
  Для пользователя ничего не меняется: вкладка MQTT, модальное окно
  добавления устройства, монитор топиков работают как раньше.
- **Проверка «ничего не изменилось»:** оракул характеризации
  (`scripts/dev/characterize-ui.mjs`, свежая базовая линия на этой же ревизии)
  — инвентарь глобальных имён, консольные ошибки и DOM-скелет всех вкладок ×
  тем × вариантов совпадают до и после; вкладка MQTT прогнана headless в обеих
  темах. Обновлён `?v=` кеш-баст на теге `mqtt.js` (единственный нужный на
  этом шаге — импортов ещё нет).

## 1.0.5.80 - Карточка Алисы: честный статус сертификата и привязки (август 2026)

### Веб-интерфейс / Алиса

- **Исправлен ложный «Сертификат: Нет / Статус: не привязан» при подключённом
  клиенте.** Веб-API Алисы выполняется от `www-data` и проверял наличие
  сертификата прямым `isfile()` в закрытом каталоге `/var/lib/sa02m-alice`
  (только root) — проверка молча давала «нет», хотя устройство было привязано и
  подключено по mTLS. Права каталога и ключа НЕ ослаблены (ключ остаётся 0600
  root): истину теперь публикует сам клиент (root, реальный пользователь
  сертификата) — поле `cert_present` в общедоступном файле статуса
  `/run/sa02m-alice/status.json`, при каждой записи статуса.
- **API `sa02m_alice_api.cgi` — `mtls.cert_present` берётся из статуса клиента**;
  собственная проверка файлов — только когда процесс реально может войти в
  каталог; иначе честное «неизвестно» (`null`) + `mtls.cert_check:
  "client"|"local"|"unreadable"`. Ложное `false` больше не выдаётся.
  Поле `link.linked` не блокируется неизвестным сертификатом, если клиент
  подключён.
- **Карточка:** «Сертификат» показывает «Есть» / «Нет» / «н/д» (неизвестно —
  никогда «Нет» без проверки); «Статус: привязан» — при живом mTLS-соединении
  ИЛИ подтверждённом сертификате. Старый закешированный `alice.js` против нового
  бэкенда и новый `alice.js` против старого — совместимы (bump `?v=`).
- **`pending_claim.json` после привязки сохраняется намеренно** — шлюз требует
  `claim_token` для отвязки; на статус/привязку в карточке файл не влияет
  (проверено тестом).

## 1.0.5.79 - «Время с RTC» в местном времени, дрейф снова виден (август 2026)

### Веб-интерфейс / Сведения · Время

- **«Время с RTC» теперь показывается в местном времени устройства** и
  напрямую сравнимо с «Текущее время». Раньше строка показывала «сырое»
  значение чипа (UTC): на МСК (+3) RTC выглядел «отстающим» на 3 часа —
  это принимали за неисправность, а заодно ЭТО СКРЫВАЛО реальный дрейф RTC
  (исправные часы всегда «отставали» ровно на часовой пояс). Конвертация
  делается на backend, где известен часовой пояс устройства; исправный RTC
  теперь совпадает с системным временем, а настоящий дрейф даёт видимую
  разницу — полезный сигнал.
- **Сырое UTC-значение чипа сохранено** — во всплывающей подсказке значения
  («UTC: …») и в прежнем поле JSON `rtc_datetime` (совместимость с внешними
  клиентами). Добавлено новое поле `rtc_datetime_local` в `status.cgi` и
  `config.cgi`; старый фронтенд/старый бэкенд продолжают работать (fallback на
  UTC).
- **Исправлен скрытый источник двойного смещения**: путь чтения RTC через
  `hwclock --show` отдавал МЕСТНОЕ время (в отличие от sysfs/i2c, отдающих
  UTC); теперь этот путь нормализуется к UTC, поэтому конвертация в местное
  никогда не применяет часовой пояс дважды.

## 1.0.5.78 - Честность 8N1 для устройств по шаблону (август 2026)

### Устройства / шаблоны

- **Исправлен вводящий в заблуждение комментарий и задокументировано ограничение
  8N1.** Мост опрашивает шаблонные устройства **только по 8N1** (parity/stopbits
  не настраиваются); комментарий в веб-пикере ошибочно говорил «9600 8N2».
  Ограничение теперь описано в контракте `template-device.md §8`, в
  `templates/README.md` и в примере YAML: устройство Wiren Board на заводской
  линии 9600 8N2 в v1 не ответит (настраиваемые parity/stopbits — отложенный
  follow-up). Поведение не менялось — только честность формулировок/документации.

## 1.0.5.77 - Управление службой Алисы + скрытие блоков Алисы/МПЛС (август 2026)

### Веб-интерфейс / Управление

- **Служба «Яндекс Алиса» в разделе «Службы».** Добавлено управление службой
  `sa02m-alice-client` (Пуск/Стоп), как у остальных служб — обычный systemd-юнит,
  без COM-лиза.
- **Блоки Алисы и МПЛС скрываются, когда их служба выключена.** При остановке/
  отключении службы Алисы её блок-виджет «Яндекс Алиса» скрывается; при остановке
  МПЛС4 скрывается блок «Обновление проекта MPLC»; при запуске службы блок снова
  отображается. Управляется реальным состоянием из опроса «Служб»; служба,
  отсутствующая в списке, оставляет свой блок видимым (fail-safe).

## 1.0.5.76 - Устройства по шаблону в мосте Modbus→MQTT (механизм) (август 2026)

### MQTT / мост Modbus→MQTT

- **Новый тип устройства `type: template`: data-driven опрос по JSON-шаблону в
  WB-формате.** Мост читает файл-шаблон из каталога
  `/opt/sa02m-modbus-mqtt/templates/` (`config-<name>.json`), разворачивает его
  каналы в список опроса, читает их штатными обёртками FC01–06 на общей шине
  RS-485 и публикует по тем же конвенциям Wiren Board MQTT, что и семейства
  МР-02м/ДТВ/СЭ — без ручной карты регистров и без новой семейной Python-логики.
  Новый модуль `bridge_template.py` (`TemplatePoller`), тип зарегистрирован в
  `POLLER_CLASSES["template"]`. Аренда порта и машина доступности унаследованы
  без изменений. Контракт: `docs/contracts/template-device.md`.
- **Поддерживаемое подмножество v1:** `reg_type` coil/discrete/input/holding;
  формат u16/s16/u32/s32/float (для 32-бит учитывается `word_order`); поля
  `scale`/`offset`/`units`/`type`/`readonly`/`enabled`; инициализирующие записи
  `device.setup`; writeback для каналов `holding`/`coil` с `readonly:false`.
- **Громкий пропуск (WARN + пропуск канала), никогда не мис-опрос:** битовые
  адреса-поля (`reg:shift:width`), форматы bcd/string/u64/s64/u8/s8, `byte_order`,
  `consists_of`, `condition`, под-устройства и Jinja-шаблоны. Если пропущены ВСЕ
  каналы — ERROR и ни одного control (мис-импорт виден, а не «полуработает»).
- **Резолвер пути fail-closed:** значение `template:` из YAML считается
  недоверенным — допускается только имя `[A-Za-z0-9._-]+`, путь строго внутри
  каталога шаблонов; плохое имя → устройство пропускается с ERROR, остальной флот
  опрашивается дальше.

### MQTT (веб-интерфейс)

- **Добавление устройства по шаблону.** В диалоге «Добавить устройство» тип
  «Шаблон устройства» показывает выпадающий список доступных шаблонов (эндпойнт
  `mqtt_templates.cgi`, GET, только чтение), запись `template:` пишется в YAML.
  Каждый шаблон помечен «не проверено на оборудовании» (карты регистров нельзя
  подтвердить без реального прибора).

### Важно: только механизм — файлы-шаблоны WB не поставляются

- В репозиторий **не вкладывается ни один файл-шаблон Wiren Board**: их LICENSE
  ограничивает использование оборудованием WB, а SA-02m — Allwinner A40i. Шаблоны
  реальных устройств поставляет интегратор в каталог `templates/`
  (`opt/sa02m-modbus-mqtt/templates/README.md`). Поставляется один
  самостоятельно написанный пример `config-example.json` (документирует схему,
  используется тестами и веб-пикером). Пакетный импорт карт WB-MAP отложен до
  прояснения лицензии.

## 1.0.5.75 - Починка проверки обновлений веб + лицензия MPLC (август 2026)

### Обновление веб / установщик

- **«Обновление веб» больше не показывает ложную ошибку `network_or_git_failed`
  при рабочем интернете.** Проверка обновлений сравнивала задеплоенную версию с
  веткой origin, названной этой версией (например `1.0.5.73`), — но версионные
  ветки удаляются с origin после слияния PR в `main`, поэтому оба обращения к
  GitHub (`git ls-remote` и `api.github.com`) возвращали 404, и проверка падала в
  «нет сети / ошибка git». Теперь релизы ищутся на **main**: `resolve_web_build_
  branch` по умолчанию отдаёт `main`, чист от версии-как-ветки, и игнорирует
  ветку-версию в конфиге (в т.ч. устаревший `/etc/sa02m_web_build.conf` на уже
  установленных устройствах). Явная не-main dev-ветка (escape hatch) сохранена.
  `sync_web_build_conf_from_deploy` и `sa02m-web-update-apply.sh` больше не пишут
  версию как ветку.

### Управление / MPLC

- **В блоке «Обновление проекта MPLC» показывается лицензия рантайма MPLC4.**
  Активирована → «Точки: N · Клиенты: M» (из `<Protect>`-блока новейшего лога
  `/var/log/mplc4/0/<дата>.txt`: `InstancesLimit`→точки, `SessionsLimit`→клиенты);
  демо-режим → «не активирована». Чтение лога — потоковый проход вперёд с
  ограничением, при любой ошибке
  чтения/разбора строка показывает «—» (GET-эндпоинт никогда не падает).

## 1.0.5.74 - Уборка мёртвого кода в карточке Алисы (август 2026)

### Внутреннее / без изменений для пользователя

- **Удалены неиспользуемые глобальные экспорты** в `app/alice.js`
  (`aliceStartLink`, `aliceCompleteLink`, `aliceUnlink`, `aliceRefresh`). Эти
  функции вызываются только внутри модуля (через `aliceLinkAction` и таймер
  опроса), внешнего вызова через `window.*` у них нет. Оставлены лишь шесть
  экспортов, реально используемых обработчиками `onclick`. Поведение
  веб-интерфейса не меняется.

## 1.0.5.73 - Карточка Алисы (блок + окно привязок) и надёжность установщика (август 2026)

### Веб-интерфейс / Алиса

- **Карточка «Яндекс Алиса» переработана.** Раньше в теле блока выводились сырые
  ошибки шлюза (`urlopen … name resolution`, `SSL: CERTIFICATE_VERIFY_FAILED`) и
  вся форма привязки устройств. Теперь блок показывает статусы
  (Клиент/Шлюз/Соединение/Сертификат), строку «Статус» (офлайн — «нет интернета»
  прямо в ней), кнопки «Привязать» и «Управление привязками» во всю ширину; а
  привязка устройств/команд (комнаты/устройства, список, имя, MQTT-топик,
  «Добавить») вынесена во всплывающее окно.
- **Сырые ошибки заменены понятными статусами** — «Шлюз недоступен»,
  «сертификат шлюза не доверенный»; трейсбеки в интерфейсе больше не показываются.
- **Исправлен перевод типа устройства** (`devices.types.*` → человекочитаемая метка).
- **Блоки «Обновление» и «Обновление проекта MPLC» поменяны местами** в разделе
  «Системное управление».

### Установщик

- **Установка без интернета больше не тормозит.** apt получил ограниченные
  таймауты и офлайн-пропуск (без штурма недоступных зеркал); пакеты разделены на
  обязательные (`nginx fcgiwrap openssl`) и опциональные (WARN-and-continue).
- **MPLC-драйвер ставится из `firmware/mplc4/`** (правильный ABI `libmpsc++`), а не
  из устаревшей vendor-папки; `mplc_protocol_fast_modbus.so` теперь тоже
  устанавливается; рантайм-пакет выбирается по самой новой версии (`version.txt`).
- **Служба Алисы выключена по умолчанию** (как KLogic/Node-RED/CODESYS) —
  включается через веб; ручное включение оператора сохраняется при переустановке.
- **Мешающие установке службы запоминаются и восстанавливаются** — работавший
  MQTT-мост перезапускается на свежем коде и никогда не остаётся выключенным
  (уважается port-lease RS-485).
- **sudoers**: единая проверка дроп-инов + агрегатный `visudo -c` в конце
  установки (устраняет поломку sudo из-за CRLF).

---

## 1.0.5.72 - Единый CSRF + POST-only для мутирующих CGI (август 2026)

### Безопасность / CSRF

- **CSRF-токен `X-SA02M-CSRF` распространён на ВСЕ session-authed мутирующие
  CGI.** До этого явная защита токеном применялась обратно риску: её несли ~7
  эндпоинтов, а самые опасные (`cmd_exec` — произвольный shell, `mqtt_set` —
  выход в поле, семейство `*_ctrl`, конфиг-записи, `reboot`/`restart`) — только
  сессию без токена. Теперь правило единое: **каждый** мутирующий эндпоинт
  требует POST + валидный `X-SA02M-CSRF` до мутации (defense-in-depth поверх
  baseline `SameSite=Lax`). Затронуты: `cmd_exec`, `mqtt_set`, `services_ctrl`,
  `kernel_ctrl`, `cpu_profile`, `reboot`, `restart`, `mqtt_ctrl`, `gateway_ctrl`,
  `hw_set`, `storage_format_set`, `web_creds`, `variant`, `mqtt_config`,
  `gateway_config`, `apply`. `logout` остаётся SameSite-only как
  документированное self-scoped исключение.
- **Закрыт GET-вектор reboot/restart.** `reboot.cgi` и `restart.cgi` мутировали
  на любом методе, включая GET, — а `SameSite=Lax` шлёт сессионную cookie на
  top-level GET-навигацию (кликнутая кросс-сайт-ссылка). Это был реальный обход
  Lax. Добавлен обязательный POST-only гейт (первичная защита) плюс CSRF-токен
  сверху.
- **Мягкая деградация при `E_CSRF`.** Сессия, залогиненная до появления cookie
  `sa02m_csrf` (обновлённое устройство), не имеет токена в браузере → первый
  мутирующий POST вернул бы `E_CSRF`. Фронтенд теперь трактует `E_CSRF` как
  потерю сессии — тот же путь «сессия истекла → повторный вход», что и для 401;
  после релогина cookie минтится и проблема исчезает.
- **Влияние на устройства:** при обновлении веб-интерфейса устройство
  перезапрашивает новые бандлы (bump `?v=`) — старый закешированный бандл без
  `withCsrfHeaders`, бьющий по уже защищённому CGI, получил бы `E_CSRF`, поэтому
  подъём версии обязателен (фронтенд + бэкенд + `?v=` едут вместе). Машинные
  клиенты (SCADA) не затронуты — у них нет пути через эти CGI (пишут напрямую в
  MQTT/Modbus). Политика и перечень — `docs/decisions/selective-csrf-policy.md`.

---

## 1.0.5.71 - CSRF-защита API Алисы (август 2026)

### Облако / Алиса

- **CSRF-защита для `sa02m_alice_api.cgi`.** Мутирующий, требующий сессии
  эндпоинт Алисы (enable/disable/link/unlink/upsert/delete → диспетчер Python
  + привилегированный sudo-триггер) теперь проверяет CSRF-токен на
  POST/PUT/DELETE — как это было сделано для `cloud.cgi` в 1.0.5.69. Закрыт
  разрыв в едином для проекта правиле выборочного CSRF (деструктивные эндпоинты
  получают CSRF; для остальных остаётся SameSite=Lax). Клиент (`alice.js`)
  теперь отправляет заголовок `X-SA02M-CSRF` на каждый POST.
- **Влияние на устройства:** при обновлении веб-интерфейса устройство
  перезапрашивает новый `alice.js` (bump `?v=`) — старый закешированный бандл без
  CSRF-заголовка получал бы `E_CSRF` на действиях Алисы, поэтому обязателен
  подъём версии (зеркалит поставку CSRF для `cloud.cgi` внутри 1.0.5.69).

---

## 1.0.5.69 - Окна модулей, драйверы MPLC, шлюз, MQTT-AO, облако/Алиса, устройства (август 2026)

### Устройства RS-485 (флешер)

- **Окна настройки модулей расширения — визуальное соответствие эталону.** Для
  активных датчиков (0–10В / 4–20мА) на 12АИ и 6АИ6АО добавлены редактируемые
  поля нижнего/верхнего предела шкалы (Holding `base+5`/`base+6`), калибровка
  активных датчиков, панель аварий (Input 107/108), подсказки diff-режима,
  формат масштабированного значения. Панели Relay и AO приведены к эталону.
  Контракт: `docs/contracts/module-config-ai.md`.
- **Схемы подключения** для всех типов модулей (28 SVG из эталона) — внизу окна
  настройки, по семейству и режиму.
- **Предупреждение о занятом порте при поиске.** Если MPLC4 / мост / другой
  опросчик держит COM-порт, показывается подсказка и кнопка «Остановить опрос и
  повторить поиск» (аренда порта, `flasher_busy`).

### Шлюз RS-485

- **Режим шлюза находит оба устройства.** Полудуплексное эхо снималось только
  при точном совпадении 8 байт — длинный ответ второго устройства фрагментировался
  и отбрасывался по CRC. Снятие эха теперь по длине, а не эвристике.

### Управление (MPLC 4D)

- **Загрузка и деплой проекта MasterSCADA из веба.** Экспорт проекта (`.zip`)
  загружается через веб и разворачивается на устройстве (стоп mplc4 → бэкап →
  замена → старт → проверка загрузки). Контракт: `docs/contracts/mplc-project-deploy.md`.
- **Распознавание SysV-установленного MPLC4** как «установлен» (кнопка Пуск/Стоп
  без ручного unit'а).
- **Драйвер `mplc_cyntron.so` — устранён крэш RT.** Стейджившийся в изделии
  драйвер (кнопка «Установить MPLC» + образ) ронял MasterPLC4 (SIGSEGV на
  загрузке ФБ): собран не тем тулчейном (generic → libstdc++ вместо вендорного
  libmpsc++) и под старое поколение SDK-API. Пересобран из исходника 4D
  правильным тулчейном против совпадающего SDK, с сохранением проектных правок
  (i2c-лок разделяемой шины, нативный веб-оверрайд беззера, горячее
  восстановление i2c, фолт-репорт). Проверено на стенде: MPLC4 стабилен, беззер
  из веба управляет выходом. Раньше на устройство ставился крашащийся бинарь.
- **Драйвер `mplc_protocol_fast_modbus.so` — корректная сборка + багфикс.**
  Собран правильным тулчейном против нового SDK (порт со старого API), исправлены
  2 бага исходника (игнор Scale/Offset/Deadband из-за return-discard; переполнение
  `INT BaudRate` на скоростях ≥38400 → `DINT`). Разложен в изделии готовым к
  деплою. Опрос НЕ протестирован на железе — нет проекта MasterSCADA с FastModbus
  (загружается по требованию, инертен пока не задействован). Детали: `docs/mplc-driver-build.md`.

### MQTT

- **Задание аналогового выхода (AO 0–1000) для 6АИ6АО.** Поле задания значения,
  запись по Enter/blur; кнопки ±50 с дебаунсом (значение блокируется от чтения на
  ~2 с и применяется один раз после паузы, стрелки не накладываются на значение).

### Облако / Яндекс Алиса

- **Оффлайн-гейт.** При отсутствии доступа к серверу кнопки привязки к облаку и
  Алисе скрываются/деактивируются, показывается «нет интернета» (кэшированная
  проба, TTL). Ранее операции висели/падали без сети.
- **Карточка Алисы — соответствие WirenBoard:** одна контекстная кнопка
  привязки/отвязки + строка статуса; лишний ряд скрывается, когда клиент выключен.

### Сеть

- **Статическое имя хоста `SA-02m`** и его анонс по DHCP (option 12) — устройство
  распознаётся роутерами по проводной сети.

### Веб-инструменты

- **Командная строка переживает не-JSON ответ** (таймаут/500): корректный разбор
  вместо «Unexpected token '<'».

### Устройства (ДТВ / СЭ-02м-3)

- **Вкладка «Устройства»** на `:9999`: виджеты ДТВ-RS-485 и СЭ-02м-3 из MQTT-кэша
  (автосоздание при появлении `dtv-COM*-*` / `ce02m3-COM*-*`), клик → графики
  (1ч…30д / Общее), сводка СЭ (Pср, ΔE, тариф ₽/кВт·ч), Excel-экспорт, журнал
  пиковых нагрузок, add/remove виджетов. Порт из hardpy_tests (архив + API).
- **Бэкенд в изделии:** `opt/sa02m-devices` — `sa02m-devices-api` (`127.0.0.1:8765`,
  stdlib HTTP), `sa02m-devices-logger` (SQLite USB→SD→eMMC, 30 суток).
  nginx `/api/devices*` → API; установка: `scripts/11-devices.sh`
  (`update-www-only` / `install.sh`).
- **OTA:** манифест включает `enable`/`restart` для `sa02m-devices-api` и
  `sa02m-devices-logger`; runner делает `systemctl enable` перед restart.
  В allowlist — `etc/tmpfiles.d/sa02m-devices.conf`, `etc/default/sa02m-devices`.
- **i18n** строк вкладки; CSS badge пиков / кнопки Excel; убран мёртвый код
  overview-вкладки (`ov-*`), не используемой в UI.

---

## 1.0.5.66 - Постоянный MAC из SID, RTC как UTC, осадка батч-прошивки (август 2026)

### Сеть

- **MAC больше не меняется при перезагрузке.** У платы нет аппаратного MAC:
  u-boot подставлял в `local-mac-address` случайный адрес при каждой загрузке.
  Последствия тяжёлые: MPLC Protect выводит Request key прямо из MAC
  (`000C0000` + байты адреса), поэтому выданная лицензия становилась
  недействительной после первого же перезапуска, а стенд не мог опознать плату.
  Теперь `sa02m-pre-start.sh` (до старта сети) вычисляет адрес из SID —
  eFUSE процессора, уникальный для каждого кристалла:
  `eth0 = 02:53:<SID[12]>:<SID[13]>:<SID[14]>:<SID[15] & 0xFE>`,
  `eth1 = eth0 + 1`. Пары адресов соседних плат не пересекаются (последний
  байт eth0 всегда чётный), для партии 200+ плат коллизий нет.
  Переопределение — `SA02M_MAC_ETH0` / `SA02M_MAC_ETH1` в `/etc/sa02m-mac.conf`.
  Проверено на изделии реальным снятием питания: MAC и Request key неизменны.
  Путь через DT-ячейки `nvmem` нерабочий по сути — в SID нет поля MAC
  (offset 0 → бит multicast, offset 4 → чужой OUI), и свойства DT приоритетнее
  nvmem; подробности — в комментарии к `&emac` в DTS платы.

### Устройства RS-485 (флешер)

- **Пауза-осадка между устройствами при пакетной прошивке.** Прошивка
  нескольких MR-модулей подряд по одному COM давала каскадный сбой: только что
  прошитый модуль перезагружается в новое приложение (~2 с) и кратко висит на
  фиксированном адресе загрузчика 247, коллизясь с кадрами `enter_bootloader`
  следующего устройства (на стенде: addr 13 падал на 620/701, addr 14 — каскадом;
  восстановление по серийнику по одному помогало). `run_flash_batch_job` теперь
  выжидает ограниченную отменяемую осадку (по умолчанию 2.5 с) перед каждым
  устройством, кроме первого, — модуль успевает освободить линию. Одиночная
  прошивка, port-lease и сессия прошивки не затронуты.

### Часы реального времени

- **DS3231 теперь виден ядру как `/dev/rtc1`.** Драйвер отсутствовал из-за
  опечатки в рецепте сборки: включался несуществующий символ Kconfig
  `RTC_DRV_DS3231` (DS3231 обслуживается драйвером `ds1307`), поэтому опция
  молча терялась при каждом `olddefconfig`. Теперь `CONFIG_RTC_DRV_DS1307=m`
  и `CONFIG_RTC_DRV_DS3232=m`; штатный `hwclock` и systemd работают с
  батарейными часами напрямую, а raw-I2C остаётся запасным путём.
- **Единый формат времени — UTC.** Чип хранил местное время при
  `/etc/adjtime`=UTC: путь `hwclock` и запасной `i2cget` расходились на
  величину часового пояса (3 ч). Чип приведён к UTC, запасной путь в
  `sa02m-pre-start.sh` исправлен на `date -u -s`.
- Проверено на изделии реальным снятием питания: `/dev/rtc1` поднимается
  автоматически, время из батарейного чипа совпадает с системным (1 с), OSF=0.

### Важно при правках на изделии

- **Корень смонтирован с `commit=600`** — журнал ext4 сбрасывается раз в
  10 минут. Любая запись (модуль, конфиг, ключ лицензии) перед снятием
  питания должна завершаться `sync`, иначе теряется. Проверено: установленные
  файлы исчезли после обесточивания через ~3 минуты.

---

## 1.0.5.65 - BACnet MS/TP: выбор шины, проверка и возврат в Modbus (Фаза 1) (август 2026)

### Устройства RS-485 (флешер)

- **Выбор полевой шины модуля (регистр 122).** В конфигурации модуля появился
  3-позиционный переключатель: классический Modbus / Fast Modbus / BACnet MS/TP.
  Показывается только для семейств MR-02m и DTV (у которых прошивка умеет BACnet);
  скрыт для CE-02m-3, WB и загрузчика. Перед переключением в BACnet — диалог
  подтверждения, называющий путь возврата ДО записи (дисциплина контракта
  флешера). Запись идёт через существующую арендованную сессию конфигурации
  (порт-lease, остановка MPLC/моста, `flasher_busy`).
- **Проверка BACnet.** Новое задание демона: пассивное прослушивание MS/TP на
  арендованном порту (MR — фиксированные 38400 8N1, DTV — на своей скорости),
  только чтение, N секунд. Отчёт «шина жива / тишина» с числом кадров; тишина и
  ошибки порта сообщаются, а не скрываются.
- **Честность к прошивке без BACnet.** После записи `122=2` UI держит окно ~6 с
  как «применение», затем перепроверяет: тишина ⇒ применилось; модуль всё ещё
  отвечает по Modbus и регистр == 2 ⇒ «прошивка без поддержки BACnet или
  переключение не применилось» вместо ложного успеха.
- **Возврат в Modbus.** Новое задание: если модуль ещё в окне применения —
  прямая запись FC06; если уже «защёлкнулся» в BACnet — присоединение к кольцу
  MS/TP и WriteProperty (MR: MSV:1; DTV: AV:122), затем подтверждение, что модуль
  снова отвечает по Modbus. Требует второго явного подтверждения; идёт под
  арендой порта.
- **Диагностика «пропавшего» модуля.** Когда скан порта ничего не нашёл —
  предложение одной кнопкой «Проверить BACnet-активность» (пассивный сниф), чтобы
  защёлкнутый в BACnet модуль был диагностирован, а не потерян.

### Прошивка модулей (флешер)

- **Исправлены сбои прошивки на последних блоках.** Флешер писал каждый блок в
  фиксированный регистр `0x2000`; при потере ответа и повторе блока загрузчик
  писал и продвигал `flash_offset` заново → накопление сдвига → отказ на
  последних ~4 блоках (на стенде — падение на 596–598/600 каждый раз). Переход
  на **индексированное окно** загрузчика: блоки приложения → `0x2100+индекс`
  (BL ≥ 0.0.0.11), блоки обновления загрузчика → `0x2600+индекс` (BL ≥ 0.0.0.21);
  легаси `0x2000` остаётся запасным путём для старых/неизвестных версий
  загрузчика. Повтор блока теперь идемпотентен (загрузчик подтверждает без
  сдвига). Регистры и версии сверены с контрактом загрузчика MR-02m; 19 новых
  юнит-тестов. **Проверено на железе:** застрявший в загрузчике модуль
  восстановлен прошивкой 600/600 (та же прошивка падала 3 раза до фикса).

### Контракты / документация

- Новый `docs/contracts/web-bus-mode-bacnet.md` — веб-контракт селектора/проверки/
  возврата; ссылается (не копирует) на прошивочные контракты MR-02m/DTV и контракт
  standalone-флешера. Кодек MS/TP и семантика регистра 122 портированы из
  проверенного `MR-02m-flasher` (чистый Python, транспорт инъектируется,
  host-тестируется — 50 новых юнит-тестов).

**Ограничение Фазы 1 (проверяется на стенде):** on-wire тайминг MS/TP-мастера на
A40i и точное декодирование DTV AV:122 (REAL) прошивкой — не подтверждены на
железе; закрываются HIL-сценарием на стенде с прошивкой `WITH_BACNET`.

**файлы:** `opt/sa02m-flasher/sa02m_flasher/{bus_mode,bacnet_mstp,device_config,jobs,runner,service,flash_protocol}.py`,
`opt/sa02m-flasher/tests/{test_bus_mode,test_bacnet_mstp,test_indexed_block_window}.py`,
`www/network_config/static/js/{flasher,i18n}.js`, `www/network_config/index.html`,
`www/network_config/static/css/main.css`, `docs/contracts/web-bus-mode-bacnet.md`.

---

## 1.0.5.64 - First-boot образ, KLogic-совместимость, командная строка, KPI-дашборд (август 2026)

### Web UI

- **Командная строка в «Управление».** Перед «Журнал событий» добавлен
  терминальный блок для выполнения команд на устройстве через авторизованный
  `cmd_exec.cgi`: POST-only, session auth, timeout 20 секунд, лимит команды
  1000 символов и вывода 32 KiB. По умолчанию команды запускаются от
  пользователя web-интерфейса (`www-data`); режим `root` включается командой
  `su root` в самой командной строке и выключается через `exit` / `su web`.
  Команды с префиксом `sudo ...` также маршрутизируются через root-режим, чтобы
  не вызывать интерактивный `sudo` из `www-data`. Root-команды требуют пароль
  root и выполняются через sudo-helper
  `sa02m-web-root-cmd.sh`, который проверяет пароль root по `/etc/shadow`.

### Imaging / first-boot

- **Expand rootfs больше не держит Ethernet на минуты.** Unit
  `sa02m-rootfs-expand` не ставит `Before=networking` / `ifupdown-pre` /
  `basic.target` — только userspace-watchdogs; `WantedBy=multi-user.target`.
  Раньше `resize2fs` блокировал линк/SSH на 2–6 мин (выглядело как «плата не
  загрузилась»).
- **Убран deadlock expand ↔ net-watchdog.** В `finish_firstboot` больше нет
  `systemctl start/restart` единиц, от которых expand стоит `Before=`.
- **Нельзя `systemctl stop` watchdogs из expand.** При `Before=net-watchdog…`
  stop отменяет уже поставленный в очередь start на всю загрузку — после
  first-boot `net-watchdog` оставался мёртвым (нет recovery линка). Hot path
  только resize + файловый mask armbian / DONE; watchdogs стартуют сами по
  ordering.
- **`boot.scr` снова фиксируется в образе.** Offline patch пересобирает FAT
  `boot.scr` из `etc/boot.cmd.sa02m` и кладёт canonical copy в
  `/usr/local/share/sa02m/boot.scr`; USB autorun дополнительно копирует
  `boot.scr` с флешки после `dd`. Это сохраняет `threadirqs`, без которого на
  рабочей плате с PCA9536 возможен I2C IRQ storm до `sa02m-pre-start`: нет
  пищалки, службы не доходят до запуска.
- **Нет dual-resize.** При снятии/патче образа включается только
  `sa02m-rootfs-expand`, `armbian-resize-filesystem` маскируется (иначе шторм
  udev и срыв `ifupdown-pre`).
- **Watchdogs не маскируются и не останавливаются** в expand / installer;
  `systemctl mask` больше не уничтожает unit-файлы под `/etc`.
- **Cold-boot PHY:** `sa02m-eth-coldboot` для eth0/eth1; `fix-eth.sh` делает
  link-cycle при `operstate=down|dormant|unknown` (не только `down`).
- **Инструменты:** `tools/imaging/patch-firstboot-image.sh`, `autorun-fel.sh` /
  `autorun.sh`, `firstboot-overlay/`, `capture-image.*`, обновлены
  `stream-after-cleanup.sh`, `make-image.sh`, `wait-donor.sh`, README.

### Cloud agent

- **Клон образа не уносит enrollment донора.** Wipe
  `/etc/sa02m-cloud` (`device_secret`, `frpc.toml`, `enrolled=false`) в
  `stream-after-cleanup`, offline-патче и autorun; скрипт
  `tools/imaging/reset-cloud-enrollment.sh`.

### Hardware

- **Диагностический режим без I2C/PCA9536:** только при явно заданном
  `SA02M_HW_BACKEND=disabled` `sa02m-pre-start` не пытается recovery/boot
  indication через `i2c-2`. Для серийной платы и платы перед установкой в
  рабочее устройство остаётся продуктовый backend `i2c_expander`.
- **Web override пищалки без остановки KLogic.** При web-записи `beeper`
  создаётся `/run/sa02m-hw-override/beeper.env` с TTL
  `SA02M_BEEPER_WEB_OVERRIDE_SEC=7`. KLogic-side драйвер PCA9536 читает этот
  override и применяет bit2 с приоритетом, не меняя остальные биты. Для текущего
  live-бинаря без пересборки установлен worker
  `/usr/local/sbin/sa02m-beeper-override.sh`: он не останавливает KLogic и
  удерживает bit2 до истечения TTL.
- **Stop/start KLogic для web-пищалки убран.** Алгоритмы KLogic продолжают
  выполняться: на `.136` при `beeper=1` KLogic остаётся `active`, output
  `0xf3/0xfb`; при `beeper=0` output `0xf7/0xff`; failed units = 0.
- **MPLC4 корректно считается владельцем PCA9536.** Owner detection теперь
  учитывает active units из `SA02M_I2C_OWNER_UNITS`, а не только имена процессов:
  на `.136` после `klogic=inactive` / `mplc4=active` web beeper идёт через
  override и не пишет PCA9536 напрямую.
- **Синий LED KLogic сохранён как reserved output.** Bit3 PCA9536 не управляется
  web UI, но остаётся output через `SA02M_I2C_EXTRA_OUTPUT_MASK=0x08`; helper
  больше не пишет config `0x08` и не обнуляет верхний nibble output/config.
  На `.136` восстановлен config `0xF0`, мигание bit3 снова видно по samples
  `0xff/0xf7`.

### Интерфейс

- **Виджет служб:** установленный KLogic показывается отдельной строкой
  (`optional_services`), а не подменяется строкой fcgiwrap.
- **Равные KPI-плитки «Сведений».** Малые виджеты (CPU, температура, ОЗУ,
  eMMC, Uptime, USB, microSD, Нагрузка) приведены к единой сетке 200 px:
  заголовок / значение по центру / полоса или футер у низа (паритет с
  board-portal RK3588). Убраны подпись «Загрузка ядер» и строка R/W eMMC;
  «Нагрузка» перенесена первой; счётчик процессов всегда в короткой форме
  «Проц.:». На мобильном (≤700 px) сохранены квадратные плитки без полос.
- **RT-подпись у версии ядра.** «Сведения → Система» показывает
  «Ядро: <версия> · RT / без RT» по флагу `kernel_is_rt` из `status.cgi`;
  обе строки добавлены в i18n DICT.
- **Кнопка «Сканировать» RS-485 снова активна после завершения задания
  прошивки** — флаг занятости флешера сбрасывается по окончании job.
- **Точка активности RS-485 горит только при открытом порте** (`open=1`),
  а не при любом сконфигурированном канале.

### Деплой / система

- **Самопочинка NUL-повреждённых конфигов logrotate после клонирования
  образа.** В репо добавлен эталон `etc/logrotate.d/wtmp`; `scripts/01-system.sh`
  при деплое удаляет осиротевшие sed-темпфайлы в `/etc/logrotate.d/`,
  восстанавливает обнулённые конфиги из эталона (или уносит в `/var/backups`)
  и прогоняет контрольный `logrotate -d`.

### Документация / агенты

- BUGLOG: first-boot сеть, expand deadlock, Before=networking, cloud clone,
  потерянный `threadirqs`.
- `docs/AGENTS_SSH_AND_DEVICE_ACCESS.md`, `tools/ssh/sa02m_remote.py` —
  уточнения batch-доступа к плате.

**файлы:** `etc/sa02m-rootfs-expand.sh`, `etc/systemd/sa02m-rootfs-expand.service`,
`etc/fix-eth.sh`, `etc/systemd/sa02m-eth-coldboot.service`,
`usr/local/sbin/sa02m-eth-coldboot.sh`, `etc/logrotate.d/wtmp`,
`scripts/01-system.sh`, `scripts/02-network.sh`, `tools/imaging/*`,
`www/network_config/index.html`, `www/network_config/static/css/main.css`,
`www/network_config/static/js/{app,i18n,flasher}.js`,
`www/network_config/static/js/app/{status,rs485}.js`,
`www/network_config/cgi-bin/cmd_exec.cgi`, `etc/sa02m-web-root-cmd.sh`,
`docs/bugs/BUGLOG.md`, `docs/AGENTS_SSH_AND_DEVICE_ACCESS.md`,
`tools/ssh/sa02m_remote.py`.

---

## 1.0.5.63 - Сброс «залипшей» retained-ошибки устройства при старте моста (июл 2026)

### MQTT

- **Здоровое устройство больше не остаётся «offline» после перезапуска моста.**
  При старте `sa02m-modbus-mqtt` теперь чистит device-level
  `/devices/{id}/meta/error=""` для каждого устройства из конфига, снимая
  retained `"r"`, оставшийся от прошлого процесса (штатная остановка/LWT).
  Раньше устройства по умолчанию считаются online, поэтому оставшееся здоровым
  через перезапуск устройство не меняло состояние и никогда не сбрасывало
  старый `"r"`: мост рапортовал `devices_online == всего`, а retained-дерево
  продолжало «лгать» об offline — облачный watchdog флудил ложными инцидентами
  в Telegram. Устройство несёт `"r"` только если отказывает **сейчас** —
  back-off снова выставит его после `offline_after_fails` неуспешных чтений.
  Единственный прежний сброс (только для CE-02m-3, в `setup()`) убран —
  теперь один дом у логики (регистрация устройства). Автомат доступности
  (`mark_ok`/`mark_fail`) не тронут.

### Документация

- `docs/MQTT_TOPICS.md` и `sa02m-modbus-mqtt.yaml`: описан сброс retained при
  старте и правило стабильности `bridge_device_id` (канон `sa02m-bridge`;
  смена id осиротит старое retained-поддерево, совпадение с телеметрийным
  `sa02m-{hostname}` вызывает коллизию с живым устройством телеметрии).

---

## 1.0.5.62 - Проверка шлюза на принадлежность подсети адреса (июл 2026)

### Сеть

- **Шлюз вне подсети адреса больше не принимается.** При сохранении вкладки
  «Сеть» и клиент (панель), и сервер (`apply.cgi`) проверяют, что шлюз по
  умолчанию лежит в подсети `адрес/маска` соответствующего интерфейса. Прежде
  панель молча записывала недостижимый маршрут по умолчанию
  (`default via <чужой-шлюз>`), из-за чего плата отвечала «в никуда» и
  становилась недоступна извне — реальный случай: адрес 192.168.1.x/24 при
  шлюзе 192.168.10.1. Проверка охватывает оба интерфейса (Ethernet № 1 и № 2);
  пустой шлюз (интерфейс без маршрута по умолчанию) по-прежнему допускается.
  Клиент показывает понятное сообщение до отправки; сервер отклоняет запрос как
  рубеж защиты (маска с разрывами также отвергается).

### Интерфейс

- Неактивная (disabled) кнопка «Обновить загрузочное ядро» учтена в реестре
  исключений контраста проверки вёрстки — как соседняя кнопка «Применить»
  (исключение WCAG 1.4.3 для неактивных элементов). На читаемость активной
  кнопки не влияет (тёмная тема ≈ 12:1); правок цвета/вёрстки нет.

---

## 1.0.5.61 - Документация: управление ядром, политика служб по ядру, сборка docker+modem (июл 2026)

### Документация

- **README дополнен под изменения 1.0.5.52–60** (поведение устройства не
  меняется — только документация):
  - вкладка «Управление» — переключение профиля ядра **SMP ↔ RT**
    (`sa02m-kernel-select.sh set smp|rt`) и кнопка **«Обновить загрузочное
    ядро»** (действие `refresh`, 1.0.5.59);
  - **политика служб по ядру** (1.0.5.57): CODESYS/CodeMeter не автозапускаются,
    docker стартует только на пригодном ядре — дом
    `docs/contracts/kernel-conditional-services.md`;
  - **сборка ядра** (1.0.5.58): `tools/buildroot/prepare-rt-docker-kernel.sh`
    собирает SMP и RT с docker-набором netfilter (`NFT_COMPAT`) и семейством
    USB-модемов (`qmi_wwan`/`cdc_*`/`option`);
  - гарантия канонических имён `eth0`/`eth1` со ссылкой на
    `docs/contracts/ethernet-iface-naming.md`.
  **файлы:** `README.md`.

## 1.0.5.60 - Быстрее загрузка: OPC UA-шлюз больше не держит multi-user (июл 2026)

### Ядро / загрузка

- **`multi-user.target` больше не ждёт OPC UA-шлюз.** Шлюз `Type=notify`
  раньше сигналил systemd о готовности только после построения всего адресного
  пространства OPC UA (vendored python-opcua на A40i) — и `multi-user.target`
  держался на нём. Теперь шлюз шлёт systemd-`READY=1` в самом начале `main()`,
  **до** создания объекта OPC UA-сервера, а привязка сокета `4841` и наполнение
  узлов уходят целиком в фон (состояние RUNNING) — уже после завершения
  загрузки. Замерено на стенде (192.168.1.136, перезагрузка): шлюз ушёл из
  критической цепочки `multi-user` (`systemd-analyze critical-chain` — ноль
  строк opcua; цепочку теперь держит docker/containerd/network, не наш шлюз);
  `multi-user` достигается на **~30 с** против ~39 с до фикса. OPC UA-сервер
  привязывается и наполняет 104 узла в фоне после загрузки. Юнит не изменён
  (`Type=notify`, `WatchdogSec=60`, `TimeoutStartSec=60` сохранены): watchdog
  по-прежнему ловит зависший цикл (timestamp растёт), реальный сбой инициализации
  по-прежнему приводит к `Restart=on-failure`; ноль failed-юнитов. Честная
  граница: ~20 с после того, как systemd показал шлюз `active`, сокет `4841` ещё
  не привязан — окно самоустраняется, SCADA/OPC UA-клиент в этот момент получает
  connection-refused и повторяет попытку (штатно). Контракт §5.1, гейт-пин 7.
- **Диагностика: «udev queue busy at boot» (6.1-стенд) закрыта.** Таймаут
  очереди udev на 120 с больше не воспроизводится после пересборки ядра
  1.0.5.58 — 5 чистых загрузок на стенде, `ifupdown-pre` теперь 5.2 с, без
  «Timed out for waiting the udev queue being empty».

## 1.0.5.59 - Активация свежего ядра того же профиля на загрузочный раздел одной кнопкой (июл 2026)

### Ядро / загрузка

- **Новое действие `refresh` в `sa02m-kernel-select.sh` — активирует
  свежесобранный zImage запущенного профиля на загрузочный FAT-раздел.** Раньше
  свежий same-profile kernel не доходил до загрузчика: `set <profile>` при
  совпадении с запущенным профилем делал ранний no-op и никогда не копировал
  канонический `zImage.<профиль>` на активный `/mnt/fat/zImage`. Обходной манёвр
  rt→smp→rt больше не нужен. `refresh` работает только с запущенным профилем
  (`running_profile()`), под тем же `flock`, что и `set` (взаимоисключение),
  через `cmp` пропускает запись при идентичном образе (`refreshed:0`,
  перезагрузка не требуется) и предлагает перезагрузку только при реальном
  изменении байт (`refreshed:1`). Отсутствующий/битый активный zImage считается
  «нужен refresh» — восстанавливает повреждённый загрузочный файл.
- **Атомарная запись загрузочного zImage (`write_fat_zimage`).** Запись идёт во
  временный файл на том же FAT-каталоге, `sync`, проверка размера **до** подмены,
  затем `mv -f` (атомарная замена dir-entry на vfat) и `sync` — активный
  загрузочный zImage никогда не остаётся усечённым при сбое/полном носителе.
  Обе `cp`-строки существующего `set` переведены на этот же хелпер
  (behaviour-preserving hardening); новый код ошибки `fat_write_failed`.

### Веб-интерфейс

- **Кнопка «Обновить загрузочное ядро»** в карточке «Ядро и частота CPU»
  (вкладка «Управление»), рядом с «Применить и перезагрузить». Доступна, когда
  артефакт запущенного профиля валиден; после успеха предлагает перезагрузку
  (`refreshed:1`) или сообщает «уже актуально» (`refreshed:0`).
- **CGI `kernel_ctrl.cgi`: аддитивная форма запроса `POST {"action":"refresh"}`.**
  Старая форма `POST {"profile":"smp"|"rt"}` (переключение профиля) не изменена.
  `action` — allow-list только на `refresh` (fail-closed: любое другое непустое
  значение → `bad_action`); `refresh` не принимает пользовательский профиль/путь.
  Проверка авторизации по-прежнему выполняется до любой мутации. Форма
  ответа: `{"ok":true,"refreshed":0|1,"target":"<профиль>","reboot_required":0|1,"warnings":""}`.

### Установщик

- **`scripts/03-webserver.sh`:** точная sudoers-строка
  `/usr/local/sbin/sa02m-kernel-select.sh refresh` в NOPASSWD-блоке (без
  аргумента — точный матч, как `status --json`).

**файлы:** `etc/sa02m-kernel-select.sh`, `www/network_config/cgi-bin/kernel_ctrl.cgi`,
`scripts/03-webserver.sh`, `www/network_config/index.html`,
`www/network_config/static/js/app/services.js`,
`www/network_config/static/js/app/init.js`,
`www/network_config/static/js/i18n.js`, `www/network_config/static/css/main.css`.

---

## 1.0.5.58 - Загрузка без модема: multi-user 98,3 с → 45,3 с; исправлен скрипт сборки ядра (июл 2026)

### Системные скрипты / загрузка

- **`multi-user.target` больше не ждёт ~90 с отсутствующий USB-модем.**
  Диагноз (два живых захвата `systemctl list-jobs` на загрузке, стенд
  2026-07-30): статически включённый инстанс
  `sa02m-modem-dhcp@enx….service` (разовое ручное включение; установщик
  инстансы не включал) через `BindsTo` затягивал device-job модема в
  загрузочную транзакцию — при отсутствующем модеме загрузка ждала полный
  90-секундный JobTimeout. Подозрение на `sa02m-rs485-roster` как держателя
  загрузки тем же захватом **опровергнуто**. Исправление: юнит теперь
  **только событийный** (секция `[Install]` удалена; активация — udev
  `99-modem.rules` на add/remove интерфейса, как и было), установщик
  идемпотентно удаляет устаревшие enable-симлинки. Правило и пины —
  `docs/contracts/kernel-conditional-services.md §5` + гейт
  `kernel-policy-contract`. Итог **измерен** (стенд 2026-07-30, перезагрузка
  после деплоя фикса): multi-user 98,3 с → 45,3 с; полная загрузка
  (`systemd-analyze`) ~1:40 → 46,1 с; ноль failed-юнитов,
  docker/networking/opcua активны.
  **файлы:** `etc/systemd/sa02m-modem-dhcp@.service`, `scripts/01-system.sh`.

### Инструменты сборки ядра

- **`tools/buildroot/prepare-rt-docker-kernel.sh` — закрыт ложно-зелёный
  verify июньской rt4-сборки:** `NFT_COMPAT` добавлен и в apply-, и в
  verify-список docker-набора netfilter (без него iptables-nft не может
  использовать ни одно xt_*-расширение — включая addrtype; ровно поэтому
  июньская сборка «проходила verify», а docker на стенде падал).
- **USB-модемный набор вынесен в `apply_usb_modem_kconfig` и переприменяется
  после каждого olddefconfig/syncconfig** (раньше применялся один раз до
  первого olddefconfig — реальная сборка теряла `USB_NET_QMI_WWAN`); добавлены
  родительские ворота `USB_NET_DRIVERS` + `MII` (без них `=m`-строки семейства
  usbnet молча выбрасывались: в modules.tgz не было usbnet.ko/qmi_wwan.ko/
  cdc_*.ko) и `verify_usb_modem_kconfig` в обоих профилях; финализация
  завершается дополнительным olddefconfig, чтобы verify читал **разрешённый
  по зависимостям** конфиг, а не только что записанные строки.
- Оба стендовых ядра (SMP и RT) пересобраны и **проверены на железе**: docker
  запускается на обоих профилях, полное модемное семейство модулей на месте.
  **файлы:** `tools/buildroot/prepare-rt-docker-kernel.sh`.

## 1.0.5.57 - Бесконфликтная загрузка: OPC UA-шлюз на 4841, kernel-политика CODESYS/CodeMeter/docker (июл 2026)

### ⚠ OPC UA — изменение контракта: порт шлюза 4840 → 4841

- **SCADA/OPC UA-клиенты, подключавшиеся к шлюзу `sa02m-mqtt-opcua`, должны
  перенастроиться на порт `4841/TCP`.** Порт `4840` (IANA-порт OPC UA) занимает
  собственный OPC UA-сервер CODESYS (vendor-фиксировано — переносить его не в
  нашей власти), из-за чего шлюз на 4840 при работающем CODESYS падал в
  постоянный crash-loop (EADDRINUSE). Дефолт порта синхронно изменён в конфиге
  и обоих дефолтах кода; миграция существующего `/etc/sa02m-mqtt-opcua.conf`
  выполняется установщиком **безусловно** (4840 → 4841, остальные ключи —
  включая пользовательские `groups` — сохраняются): конфиг, сознательно
  оставленный на 4840, — ровно тот класс конфликта, который выпуск устраняет.
  Новый контракт: `docs/contracts/kernel-conditional-services.md`; статический
  гейт `kernel-policy-contract` закрепляет lock-step порта.
  **файлы:** `etc/sa02m-mqtt-opcua.conf`,
  `opt/sa02m-mqtt-opcua/sa02m-mqtt-opcua.py`, `install.sh`.

### Системные скрипты

- **Новая kernel-политика служб** (`sa02m-kernel-service-guard.sh` →
  `/usr/local/sbin/`, контракт `docs/contracts/kernel-conditional-services.md`):
  CODESYS + CodeMeter **не автозапускаются ни на каком ядре** (`apply-policy`
  снимает SysV rc-links; идемпотентно, повторный запуск установщика безопасен);
  на non-RT ядре boot-guard (`sa02m-kernel-service-guard.service`) дополнительно
  **останавливает** их на загрузке, если остатки SysV всё же запустили. Ручной
  запуск (веб-панель / systemctl) разрешён на любом ядре — guard работает только
  на загрузке и никогда не борется с ручным запуском. Политика ставится
  установщиком **fleet-wide**: полевому устройству, которому нужен автозапуск
  CODESYS, потребуется включить его вручную один раз.
  **файлы:** `etc/sa02m-kernel-service-guard.sh`,
  `etc/systemd/system/sa02m-kernel-service-guard.service`, `scripts/01-system.sh`.
- **Запуск CODESYS из веб-панели больше не включает автозапуск** (start =
  только runtime; прежде кнопка «Запустить» побочным эффектом возвращала
  SysV-автозапуск и сводила политику на нет). Вместе с CODESYS автоматически
  поднимается демон CodeMeter (runtime-only, без enable) — иначе runtime молча
  уходил бы в demo-режим. «Остановить» по-прежнему снимает автозапуск.
  **файлы:** `etc/sa02m-web-service-ctl.sh`.
- **`08-codesys.sh` — только установка** (deb + apt-hold + drop-in): не включает
  и не запускает runtime (проверка — по статусу dpkg); rootfs-ветка тоже
  disabled-by-default. **файлы:** `scripts/08-codesys.sh`.
- **`sa02m-grat-arp@.service` больше не задерживает загрузку (~29 с):**
  `Type=oneshot` → `Type=simple` — start-job завершается сразу, ARP-burst
  продолжается в фоне и штатно завершается (~15 с, без Restart=,
  `systemctl --failed` чист). Юнит теперь ставится установщиком (обновление
  содержимого; включение инстансов не меняется). Ежеминутный
  `cron.d/sa02m-arp` сохранён. **файлы:**
  `etc/systemd/system/sa02m-grat-arp@.service`, `scripts/02-network.sh`.

### Сеть

- **Закрыт четвёртый механизм отказа канонизации имён (мс-гонка внутри
  ворот 1.0.5.56):** udev записывает свою db-метку за миллисекунды **до**
  применения переименования — ворота честно видели «eth0 settled», через
  15 мс udev забирал имя, `networking` падал (`Cannot find device eth0`), и
  плата провела ночь на ненастроенном `end0` (стенд, покадровые журнальные
  доказательства 2026-07-29 20:52). Теперь каждое появление/переименование
  устройства `end*` **событийно** перезапускает сходящийся скрипт
  канонизации: udev-правило `98-sa02m-iface-canonical.rules` →
  `sa02m-iface-canonical-retry.service` (только по событию, без автозапуска;
  параллельный запуск с boot-юнитом безопасен — исход «legacy исчез, канон
  есть» логируется INFO и завершается успехом). Остаточное окно
  (переименование ровно во время `ifup -a`) честно названо в контракте;
  сдерживание — событийная лестница `fix-eth@`. Событийный перезапуск
  **проверен на стенде** (2026-07-30, две перезагрузки: retry-юнит сработал
  на 15,01 с, «already canonical» ×2; ноль failed-юнитов в обоих прогонах).
  **файлы:** `etc/98-sa02m-iface-canonical.rules`,
  `etc/systemd/system/sa02m-iface-canonical-retry.service`,
  `etc/sa02m-iface-canonical.sh`, `scripts/02-network.sh`,
  `docs/contracts/ethernet-iface-naming.md`.
- **`fix-eth` снова восстанавливает линк после исчерпания бюджета попыток:**
  пер-boot счётчик link-cycle (5 попыток холодного PHY) не сбрасывался после
  успешного подъёма линка — исчерпанный бюджет («cycles=5, пропуск» часами,
  стенд 2026-07-29/30) блокировал восстановление до перезагрузки. Теперь
  живой carrier сбрасывает счётчик, и следующий сбой получает свежий бюджет.
  **файлы:** `etc/fix-eth.sh`.

### Docker

- **`docker.service` стартует только на ядре, чей netfilter-набор его
  поддерживает** — drop-in `ExecCondition` с пробой возможностей
  (`modprobe -qn nft_compat`; модуль или builtin), а не сопоставление имени
  ядра: будущее docker-capable SMP-ядро пройдёт без изменения кода. На
  непригодном ядре юнит **чисто пропускается** (inactive, не `failed`, без
  3× restart-burst). На текущем non-RT ядре `6.1.0-rc6` docker штатно не
  запускается до пересборки SMP-ядра с docker-набором netfilter (отдельный
  пункт backlog). RT-ядро `6.1.0-rc6-rt4` собрано с нужным набором — проба
  *ожидаемо* проходит и docker стартует, но **это не проверено на стенде до
  загрузки RT-ядра** (проверка отложена сознательно). Предикат в `install.sh`
  оставлен для старых 5.10-ядер с поясняющим комментарием — runtime-гейт
  теперь drop-in. **файлы:**
  `etc/systemd/system/docker.service.d/sa02m-kernel-guard.conf`, `install.sh`.

## 1.0.5.56 - Сеть: устранён отказ networking.service на загрузке при канонизации имён (июл 2026)

### Сеть / системные скрипты

- **`networking.service` больше не падает на загрузке плат, где ядро само
  регистрирует `eth0`/`eth1`, а udev асинхронно переименовывает их в
  `end0`/`end1`** (ядра класса 6.1; воспроизведено на стенде, журнальные
  доказательства). Юнит канонизации, стартовав до udev, принимал kernel-native
  `eth0` за каноническое имя и ничего не делал — udev затем забирал имя,
  `ifup eth0` падал с `Cannot find device`, и плата оставалась **недоступной**
  на ненастроенном `end0`. (Парная гонка `fix-eth@eth0` ↔ `ifup -a` /
  `RTNETLINK answers: File exists` закрыта упорядочиванием ещё в 1.0.5.54;
  этот выпуск оставляет его без изменений.)
- **Скрипт канонизации теперь ждёт не «имя существует», а «устройство
  обработано udev»** (пер-устройственный признак `/run/udev/data/n<ifindex>`):
  переименование выполняется строго после прохода политики именования udev по
  этому устройству, и ворота не зависят от занятости всей очереди. Если
  udev-db так и не появилась за бюджет ожидания, скрипт честно (WARN в
  журнале) действует по текущему имени — поведение деградирует ровно до
  прежнего, не хуже. Дисциплина кодов выхода и список допустимых имён не
  изменились.
- **Юнит `sa02m-iface-canonical.service` упорядочен после
  `systemd-udevd.service` и `systemd-udev-trigger.service`** (`After=` +
  `Wants=`) — при `DefaultDependencies=no` ничто иное не гарантирует запуск
  udevd до юнита, и ограниченное ожидание одно (без ворот) не спасало: юнит
  успевал отработать до переименования. (Отказ от `Wants=systemd-udev-settle`
  состоялся в 1.0.5.54; этот выпуск заменяет ожидание всей очереди
  пер-устройственными воротами по существу.)
- **Бэкапы сетевых конфигов больше не поднимаются как живая конфигурация.**
  Установщик писал в `/etc/network/interfaces` строку
  `source /etc/network/interfaces.d/*` без фильтра — резервные файлы
  `*.sa02m-bak` (их создают панель и миграция) сорсились как настоящий
  конфиг: дублирующая станса `auto eth0` заставляла `ifup -a` настраивать
  интерфейс дважды, второй `ip addr add` падал с `RTNETLINK answers: File
  exists`, и `networking.service` оказывался failed (подтверждено стендовой
  перезагрузкой № 1: сами ворота отработали, переименования на 10,3 с).
  Теперь сорсятся только `*.conf`; перезапись `/etc/network/interfaces`
  установщиком безусловна, так что это же и полевая миграция.
  **файлы:** `scripts/02-network.sh`.
- **Честное ограничение:** на загрузках с занятой очередью udev плата может
  грузиться медленно по-прежнему (Debian `ifupdown-pre` ждёт очередь до
  120 с) — теперь это только задержка, а не отказ; причина занятости очереди
  не установлена и записана отдельным пунктом backlog.
- Новый регрессионный тест `scripts/dev/test-iface-canonical-gate.sh` (шесть
  сценариев ворот, включая точную boot-последовательность отказа) и
  расширенный статический гейт контракта
  (`.ai-dev/quality/checks/iface-naming-contract.sh`) закрепляют исправление.
  **файлы:** `etc/sa02m-iface-canonical.sh`,
  `etc/systemd/sa02m-iface-canonical.service`, `etc/fix-eth@.service`,
  `docs/contracts/ethernet-iface-naming.md`.

## 1.0.5.54 - Панель удаляет сетевой конфиг через закреплённый хелпер; быстрее загрузка (июл 2026)

### Сеть / система

- **Удаление LAN-конфига из панели снова реально** — новый закреплённый хелпер
  `sa02m-conf-rm.sh`: единственная rm-способность `www-data` в sudoers,
  allow-list из четырёх имён (`eth0/eth1/end0/end1.conf`), отказ по symlink,
  резервная копия перед удалением. Панель пробует хелпер, на деплоях без него —
  прежний вывод конфига в комментарии. Прежний `sudo rm` из CGI был молчаливой
  пустышкой (у `www-data` не было `rm`).
- **Загрузка быстрее примерно на 2 минуты** на платах, где очередь udev занята
  на старте: юнит канонизации имён больше не втягивает устаревший
  `systemd-udev-settle` (его 120-с таймаут падал каждую загрузку); собственное
  ограниченное ожидание скрипта — основной механизм, как и было спроектировано.
- **`fix-eth@` упорядочен после `networking.service`** — событие udev от
  переименования запускало восстановление одновременно с первичным подъёмом
  интерфейса (гонка «File exists»). Известный остаток (разбор по 8D отдельно):
  на стендовой плате `networking` всё ещё помечается failed на загрузке, сеть
  при этом самовосстанавливается полностью.

### Документация / модель угроз

- Модель угроз дополнена поверхностями 1.0.5.52/54 (merge-запись конфигов,
  rm-хелпер, root-юнит переименования); контракт `ethernet-iface-naming.md`
  §5.4 переписан под хелпер.

---

---

## 1.0.5.53 - Прошивальщик: старые формы сигнатур DO6DI8/DO4DI6 (июл 2026)

### Прошивальщик RS-485 (модули MR/MP-02m)

- **Модуль со старой формой сигнатуры больше не определяется как «тип 0» без
  каналов.** Таблица подсказок на стороне Python знала только канонические
  формы `6DO8DI`/`4DO6DI`, тогда как веб-интерфейс (`flasher.js`) давно понимал
  и «буквы-первыми» `DO6DI8`/`DO4DI6` — одна и та же строка сигнатуры давала в
  браузере верные каналы, а на сервере пустой модуль. Расхождение устранено на
  отстающей стороне.
  Затрагивает путь, где тип модуля не опознан по регистру (неизвестный код типа
  либо код с нулевыми возможностями): окно настройки модуля теперь показывает
  реальные каналы, а проверки допустимости записи перестают отклонять запись в
  DO и в регистры настроек (безопасное состояние DO, таймеры DO, режим/подавление
  дребезга/долгое нажатие/двойной клик DI, сброс счётчиков).
  На железе не проверялось — покрыто модульными тестами.
  **файлы:** `opt/sa02m-flasher/sa02m_flasher/module_profiles.py`,
  `opt/sa02m-flasher/tests/test_module_profiles_policy.py`

## 1.0.5.52 - Канонические имена Ethernet-интерфейсов; настройки сети не стирают сторонние строки (июл 2026)

### Сеть / система

- **Канонические имена Ethernet-интерфейсов `eth0`/`eth1` на всех платах.**
  Новый юнит `sa02m-iface-canonical.service` переименовывает `end0`/`end1` →
  `eth0`/`eth1` **до** `networking.service`, при **каждой** загрузке; на плате,
  где имена уже канонические (все текущие образы SA-02m), — чистый no-op.
  Драйвер изменения: SCADA-рантайм KLogic обращается к интерфейсу по
  вкомпилированному имени `eth0` (изменить нельзя — двоичный файл без исходников,
  вендорский `pre-start` восстанавливает его при каждом обновлении), плюс девять
  собственных потребителей репозитория, молча неработающих на `end0`-плате.
  Поддержка самого KLogic этим не обещается. **Почему это не возврат к
  1.0.3.38/39:** `.link`-файлы по-прежнему не используются — юнит зовёт
  `ip link set … name` через стабильный netlink ABI, от политики именования
  udev/systemd не зависит и сам чинит имя следующей загрузкой после
  `apt upgrade`; переименование только legacy → канон, обратного пути нет.
  Отказ юнита не блокирует сеть (`Before=` — только порядок): плата остаётся на
  старом имени, а отказ виден в `systemctl --failed`.
- **Миграция состояния на диске** (установщик, идемпотентно): `interfaces.d/end*.conf`
  → `eth*.conf` (адрес **не меняется**), `.link`-файлы удаляются безусловно,
  к `WATCHDOG_PING_END*` в `/etc/sa02m_network.conf` дописывается `ETH*`-аналог
  (строка оператора сохраняется), dhclient-hook переводится на новые имена.
  Перенос конфига связан с **подтверждённым** переименованием; в отложенном
  случае пишутся оба файла (legacy — как `allow-hotplug`), так что плата
  остаётся доступной даже при отказе переименования. **Живая плата применяет
  переименование при следующей перезагрузке** (по умолчанию; немедленно — только
  `install.sh --canonical-iface-now`, роняет SSH).
- **Проверено на живой legacy-плате** (стенд `192.168.1.136` оказался на
  `end0`/`end1`): переименование `end0`→`eth0` + `end1`→`eth1` на загрузке,
  миграция конфигов, вывод legacy-конфига в комментарии при сохранении из
  панели, выживание сторонних `post-up`-строк, ключ `klogic`, порядок запуска
  юнита. **Не воспроизводились**: срабатывание altname-защиты (нет платы с
  altname), загрузка по ветке отказа DUAL-CONF, реальный KLogic (проверка
  постановочная). Детали: `docs/contracts/ethernet-iface-naming.md`.

### Интерфейс / Сеть

- **Настройки сети больше не стирают сторонние строки конфигурации.** Ранее
  сохранение вкладки «Сеть» полностью перегенерировало
  `/etc/network/interfaces.d/<iface>.conf` и молча удаляло строки, добавленные
  оператором или вендорским рантаймом (`post-up`/`pre-up`/`hwaddress`/комментарии) —
  в частности, hook `post-up /home/klogic/adjust-eth0`, единственный механизм
  применения IP у KLogic. Теперь панель заменяет только свои строки
  (`address`/`netmask`/`gateway`/`dns-nameservers`/`metric` и заголовок стансы),
  остальное переносится дословно; повторное сохранение даёт побайтово тот же
  файл. Перед каждой перезаписью — резервная копия `<conf>.sa02m-bak`
  (одно поколение); битый конфиг не сливается, а сохраняется в бэкап и
  перегенерируется начисто. Отключение Ethernet № 2 выводит конфиг из работы
  (файл остаётся в виде комментариев + бэкап; прежний `sudo rm` из CGI был
  молчаливой пустышкой — у `www-data` нет права `rm`, конфиг фактически
  не удалялся).
- **Подпись на карточке Ethernet, когда интерфейсом также управляет KLogic**
  («IP-адрес этого интерфейса также задаёт KLogic» / предупреждение «KLogic
  установлен, но не управляет этим интерфейсом»). Определение — новый аддитивный
  ключ `klogic` в `config.cgi` (один запрос на загрузку страницы; в опрашиваемый
  `status.cgi` ничего не добавлено; старый закешированный бандл ключ просто
  игнорирует).

### Сеть / система (исправления)

- **Периодическая 30-секундная страховка восстановления IP не работала на
  текущих платах**: циклы `net-watchdog.sh` и `fix-eth.sh` перебирали только
  `end*.conf`, которых на `eth0`-платах (все с 1.0.3.39) нет. Событийное
  восстановление через udev (`fix-eth@ethN`) работало — страховка была
  ослаблена, не мертва. Теперь перебираются оба именования.
- Устаревшие имена `WATCHDOG_PING_END0/END1` в шаблоне
  `/etc/sa02m_network.conf` заменены на `ETH0/ETH1` (имя переменной выводится из
  живого имени интерфейса).

**файлы:** `etc/sa02m-iface-canonical.sh`, `etc/systemd/sa02m-iface-canonical.service`,
`scripts/02-network.sh`, `install.sh`, `etc/net-watchdog.sh`, `etc/fix-eth.sh`,
`etc/sa02m_network.conf`, `www/network_config/cgi-bin/{apply,config}.cgi`,
`www/network_config/cgi-bin/lib_net_iface.sh`, `www/network_config/index.html`,
`www/network_config/static/js/app/forms.js`, `www/network_config/static/js/i18n.js`,
`docs/contracts/ethernet-iface-naming.md`, `docs/AGENTS_SSH_AND_DEVICE_ACCESS.md`,
`scripts/dev/test-iface-conf-merge.sh`, `scripts/dev/test-iface-migration.sh`,
`.ai-dev/quality/checks/iface-naming-contract.sh`

---

## 1.0.5.50 - MQTT: WB-формат событий Fast Modbus; чанк чтения AI — ключ устройства (июл 2026)

### MQTT / мост (Fast Modbus события)

- **Две формы кадра `configure_events` (0x18) вместо одной.** Новые прошивки
  MR-02m принимают только WB-форму (запись
  `[тип wire][рег][кол-во][настройка на каждый регистр]`, эталон
  `wb-mqtt-serial`); релизы ≤ 1.0.10.4x — только прежнюю, одноранговую.
  Мост пробует WB-кадр и при отсутствии подтверждения откатывается на прежний,
  поэтому модули обоих поколений остаются на событиях без ручной настройки.
  Подтверждённая рукопожатием форма запоминается по адресу и в дальнейшем
  пробуется первой — лишний обмен платится не чаще одного раза на модуль.
- **WB-проба уходит только модулям `mr02m`** (или по явному
  `fmb_event_wire: wb`). СЭ-02м-3 и ДТВ получают прежний кадр: новую прошивку
  MR-02m они не получают никогда, а неожиданный `0x18` уже заклинивал СЭ на
  COM2 с восстановлением только по питанию (1.0.5.46).
- **Разбор записей событий понимает обе грамматики** и опирается на форму,
  подтверждённую рукопожатием, а не на догадку по содержимому кадра.
  Отдельно закрыт случай перезагрузки: запись «перезагрузка» в WB-форме
  читается решающе, где бы в кадре она ни стояла — иначе перезагрузка
  перепрошитого модуля могла быть молча съедена устаревшим кешем поколения,
  и события по этому модулю умирали до перезапуска службы.
- **Неразбираемый кадр больше не заливает журнал** — одна строка на модуль
  раз в 10 с с числом подавленных (цикл событий работает на 20 Гц).
- Шов с прошивкой MR-02m описан отдельным контрактом
  `docs/contracts/fmb-event-wire.md` (обе грамматики, порядок попыток,
  источник истины, инвариант и что сломается при его нарушении). Сторона
  прошивки помечена как непроверяемая из этого репозитория.
  **файлы:** `opt/sa02m-modbus-mqtt/modbus_mqtt_bridge.py`,
  `docs/contracts/fmb-event-wire.md`, `docs/MQTT_TOPICS.md`,
  `opt/sa02m-modbus-mqtt/tests/test_fmb_event_parsers.py`,
  `opt/sa02m-modbus-mqtt/tests/test_fmb_wire_wb.py`

### MQTT / МР-02м

- **Размер чанка чтения AI стал настройкой устройства** — ключ
  `ai_read_chunk_regs` (либо переменная окружения
  `SA02M_MR02M_AI_CHUNK_REGS`), умолчание прежнее — 42 регистра (6 каналов).
  На загруженной линии длинный ответ может обрываться, и тогда меньший чанк
  лечит чтение ценой лишних транзакций (+26…73 % времени на блок AI) — теперь
  это плата одного стенда, а не всех устройств.
  **файлы:** `opt/sa02m-modbus-mqtt/modbus_mqtt_bridge.py`,
  `opt/sa02m-modbus-mqtt/sa02m-modbus-mqtt.yaml`,
  `opt/sa02m-modbus-mqtt/tests/test_mr02m_ai_chunk.py`

## 1.0.5.48 - Флешер: восстановлен алиас сигнатуры «10DI» (июл 2026)

### Флешер RS-485 (модули MR/MP-02m)

- **Исправлена регрессия определения каналов для короткого алиаса «10DI»** —
  предыдущее исправление подстрочного затенения ключей подсказки сигнатуры
  (1.0.5.47) убрало нестрогий разбор по 4-буквенному префиксу, на который
  опирался алиас «10DI» (короткая форма записи модуля «10DICON», уже
  используемая в таблицах алиасов моста MQTT). В результате
  `caps_from_signature("10DI")` стал возвращать «не определено» вместо
  количества каналов DI, что исключало такие устройства из целей пакетной
  прошивки и могло направить их по ошибочному маршруту прошивки (как для
  стороннего Wiren Board). Алиас «10DI» добавлен явным ключом в таблицу
  подсказок (Python и JS), без возврата к нестрогому разбору.
  **файлы:** `opt/sa02m-flasher/sa02m_flasher/module_profiles.py`,
  `www/network_config/static/js/flasher.js`

---

## 1.0.5.47 - Флешер: канонические сигнатуры модулей MR-02m (июл 2026)

### Флешер / RS-485

- **Флешер распознаёт каноническую и легаси-форму сигнатуры модуля MR-02m
  6AI6AO+6AO.** Прошивка MR-02m ≥1.0.10.29 (сейчас 1.0.12.4) отдаёт в рег. 290
  каноническую форму «6AI6AO» — флешер знал только старую «6AO6AI» и
  ошибочно принимал такой модуль за стороннее устройство Wiren Board,
  отклоняя прошивку по Modbus в режиме загрузчика («сигнатура не
  поддерживается») или выбирая неверный профиль линии RS-485. Добавлены
  «6AI6AO»/«AO6AI6» в таблицы распознавания (бэкенд и фронтенд); исправлен
  независимый баг сопоставления по префиксу (короткий ключ «6DO» мог
  перехватывать более длинную сигнатуру «6DO5DI2AO» раньше самой себя).
  **файлы:** `opt/sa02m-flasher/sa02m_flasher/module_profiles.py`,
  `www/network_config/static/js/flasher.js`
- **Канонические (счётчик-впереди) имена семейств модулей** приведены в двух
  инженерных документах и в комментариях примера `sa02m-modbus-mqtt.yaml`.

### Интерфейс

- **Заголовок виджетов Ethernet № 1/№ 2 — по левому краю**, как у остальных
  виджетов дашборда (был растянут вправо в рабочих состояниях линка).
  **файлы:** `static/css/main.css`

---

## 1.0.5.46 - MQTT: планировщик FMB-событий как в wb-mqtt-serial; быстрая вкладка MQTT (июл 2026)

### MQTT / мост (Fast Modbus события)

- **Один поток на порт по образцу wb-mqtt-serial** (`TSerialClientRegisterAndEventsReader`
  / TimeBalancer): `PortCycleScheduler` — EVENTS (burst `poll_events` до 0x12 или
  100 мс; период 50 мс @115200) + POLLING (classic срезами ≤100 мс), страхующий
  classic-опрос ≥500 мс для каналов под событиями, Force classic при накоплении
  событий ≥500 мс.
  **файлы:** `opt/sa02m-modbus-mqtt/modbus_mqtt_bridge.py`, `docs/MQTT_TOPICS.md`
- **FMB-события для СЭ-02м-3** (Input 500–502 Uph, 510–513 Iph+N — как в прошивке
  CE EN_METER), но только по явному `fast_modbus: true` и после classic-прогрева
  (`classic_ready_for_fmb`) — ранний 0x18 на COM2 клинил СЭ (восстановление —
  только power-cycle). Для `mr02m`/`dtv` FMB по умолчанию включён.
- **Защита от шторма переконфигурации** (аудит A1): повторный `configure_events`
  молчащего устройства — не чаще раза в 15 с (событие «перезагрузка» сбрасывает
  паузу); порт не занимается на время паузы. Закреплено юнит-тестами.
- **Страхующий опрос ДТВ под событиями** (аудит A2): рег. 25–30 + coils
  перечитываются classic-опросом раз в `poll_insurance_s` (30 с по умолчанию,
  кламп ≥0.5 с — защита от CRC-шторма COM1); горячий путь читает только 1–24.
  Payload/топики байт-в-байт как при classic. Закреплено юнит-тестами.
  **файлы:** `opt/sa02m-modbus-mqtt/modbus_mqtt_bridge.py`,
  `opt/sa02m-modbus-mqtt/sa02m-modbus-mqtt.yaml`,
  `opt/sa02m-modbus-mqtt/tests/test_ce_power_poll.py`

### MQTT / вкладка (веб)

- **Быстрая реакция вкладки MQTT:** confirm «Запустить/Остановить» — мгновенно
  (из кэша статуса, не ждёт полного `mqtt_status.cgi`); «Сохранить и применить»
  и start/stop возвращают ответ сразу, перезапуск моста уходит в фон (`pending`).
  `mqtt_status.cgi` отвечает через `pgrep`/`systemctl is-active|is-enabled`
  (с `timeout 2`) без полного svcctl-list.
- Статус юнита: `disabled` (не только `masked`) снова считается «отключено
  пользователем» — паритет со вкладкой «Управление» (аудит A6); confirm-метки
  распознаются и в английской локали (A4); новые тосты переведены (A3).
  **файлы:** `www/network_config/static/js/mqtt.js`,
  `www/network_config/static/js/i18n.js`,
  `www/network_config/cgi-bin/mqtt_status.cgi`,
  `www/network_config/cgi-bin/mqtt_ctrl.cgi`,
  `www/network_config/cgi-bin/mqtt_config.cgi`

## 1.0.5.45 - СЭ-02м-3: offline на COM2; имена МР 6AI6AO/4DO6DI (июл 2026)

### MQTT / СЭ-02м-3

- **СЭ-02м-3 больше не уходит в offline из‑за лавины FC04.** `CE02M3Poller.poll_io()`
  игнорировал `poll_power_s` и в непрерывном планировщике порта долбил чтение
  48 input-регистров (~101 B) ~17 Гц → переполнение RX UART, Short response /
  CRC → `meta/error=r`. Теперь учитывается `poll_power_s`; блок 500–547 читается
  двумя чанками по 24 с ретраями; sticky retained `meta/error` сбрасывается в
  `setup()`.
  **файлы:** `opt/sa02m-modbus-mqtt/modbus_mqtt_bridge.py`,
  `opt/sa02m-modbus-mqtt/tests/test_ce_power_poll.py`

### MQTT / МР-02м

- **Имена модулей — count-first, как в прошивке MR-02m** (`6AI6AO`, `4DO6DI`,
  не letter-first `AO6AI6` / `DO4DI6`). UI переписывает legacy YAML; bus_scan и
  meta моста канонизируют; roster/тесты приведены к тем же токенам.
  **файлы:** `www/network_config/static/js/mqtt.js`,
  `opt/sa02m-modbus-mqtt/mqtt_bus_scan.py`,
  `opt/sa02m-modbus-mqtt/modbus_mqtt_bridge.py`,
  `opt/sa02m-rs485-roster/*`

### Установка / обновление

- **`update-www-only.sh` обновляет код MQTT-моста** (`modbus_mqtt_bridge.py`,
  `mqtt_bus_scan.py`) и перезапускает сервис — фикс CE больше не остаётся только
  на ручном деплое.
  **файлы:** `scripts/update-www-only.sh`

## 1.0.5.44 - СЭ-02м-3: температура МК ×0.1, единица полной энергии, CT (июл 2026)

### MQTT / СЭ-02м-3

- **Температура МК — ×0.1 °C.** Мост публиковал сырой регистр 124 (349 вместо
  34.9). Как у MR/ДТВ: `mcu_temp = s16(reg)×0.1`.
- **«Полная энергия» — единица VAh** в каналах (раньше пусто); счётчики энергии
  в UI согласованы с мостом: Wh / varh / VAh.
- **Параметры CT:** коэффициент справа от подписи «Коэффициент CT (K×1000):»
  (не столбец из трёх строк из‑за column-flex у `.mqtt-form-row`).
  **файлы:** `opt/sa02m-modbus-mqtt/modbus_mqtt_bridge.py`,
  `www/network_config/static/js/mqtt.js`, `static/css/main.css`,
  `docs/MQTT_TOPICS.md`

## 1.0.5.43 - Устройство открывается через облако · версия прошивки в heartbeat (июл 2026)

### Интерфейс / Службы

- **CODESYS и MPLC4 больше не показывают ложный Active и «&lt;1м».** Юниты
  `codesyscontrol` / `mplc4` с `RemainAfterExit=yes` остаются `active (exited)`
  в systemd после выхода start-скрипта, хотя процесса уже нет. CTL `list` и
  дашборд брали этот ActiveState → аптайм 0 → UI рисовал «&lt;1м». Теперь
  активность = наличие процесса; без процесса — inactive / «—».
  **файлы:** `etc/sa02m-web-service-ctl.sh`, `www/network_config/cgi-bin/status.cgi`

### Облако / Интерфейс

- **Относительные пути ресурсов и API — устройство нормально открывается через
  облако.** Раньше пути в UI были корне-абсолютными (`/static/…`, `/cgi-bin/…`,
  `/api/flasher`), поэтому под облачным префиксом `/devcfg/<id>/` браузер
  запрашивал `cloud.cyntron.ru/static/…` → 404 (страница ломалась), а «спасал»
  лишь хрупкий 307-редирект по `Referer` со стороны облака (лишний round-trip на
  каждый ресурс, а любой запрос без `Referer` — 404). Убран ведущий `/` у
  `src`/`href`/`action`/`meta refresh` в `index.html`/`login.html`/`cloud.html` и
  у клиентских запросов в JS (`fetch`/`apiGet`/`apiPost`/`statusFetchJson`/
  `location`, база `api/flasher`) — путь резолвится относительно страницы. Все
  страницы отдаются с корневой глубины (`/index.html`, `/login.html`,
  `/cloud.html`, без под-маршрутов), поэтому относительный путь одинаково верен
  и в LAN (`/`), и через облако (`/devcfg/<id>/`). Корневой переход
  `location.replace('/')` → `('./')` (текущая директория). `Location:`-заголовки
  CGI НЕ трогаем — их переписывает сам облачный прокси. Устаревшие прошивки в
  поле по-прежнему опираются на облачный 307-fallback — он остаётся.

### Облако

- **Версия прошивки в heartbeat — облако видит актуальную версию.** Раньше облако
  показывало `fw_version`, снятую в момент привязки, навсегда: агент слал в
  heartbeat только `device_id`/`uptime_s`/`telemetry`, без версии. Теперь в
  payload heartbeat добавлены `fw_version` (из `get_fw_version()`) и `hw_variant`
  — те же значения, что уже уходили в enroll/claim. Облако обновляет их, если поля
  присутствуют; половины независимы (облако принимает payload и без этих полей).

## 1.0.5.42 - Шапка — версия подтягивается автоматически с сервера (июл 2026)

### Интерфейс

- **Версия в шапке — автоматически с сервера, не из «запечённой» константы.**
  Раньше номер версии рядом с «СА-02м» брался из JS-константы `APP_VERSION`,
  вкомпилированной в бандл; через облако со старым закэшированным бандлом версия
  могла не показываться вовсе (её добавили в шапку лишь в 1.0.5.34) или быть
  устаревшей. Теперь `app/init.js` при загрузке читает `/VERSION` (`fetch`,
  `cache: no-store`) и подставляет РЕАЛЬНО развёрнутую версию — единый источник
  правды (файл `VERSION`), шапка самокорректируется даже поверх устаревшей
  константы. Мгновенный fallback на `APP_VERSION` до ответа и при любой ошибке
  fetch, так что пустой шапки не бывает. Проверено на мобильной вёрстке (393px,
  обе темы): «СА-02м v1.0.5.42» видна, не обрезается.

### Облако

- **JS-логаут чистит cookie на РЕАЛЬНОМ пути** — авто-логаут по 401 больше не
  зацикливается через облако. Через облачный прокси cookie сессии живёт по
  `Path=/devcfg/<id>` (прокси пере-скоупит `Set-Cookie` в маршрут устройства),
  а не по `Path=/`, поэтому прежняя одиночная очистка `Path=/` не удаляла cookie
  → login.html отбрасывал обратно на дашборд → redirect-loop. Новый помощник
  `clearSessionCookie()` (`app.js`) удаляет `session_token` на КАЖДОМ префиксе
  текущего пути (`/`, затем каждый накопительный сегмент) — один из них реальный,
  очистка пустого пути — no-op. В LAN путь не менялся (cookie там на `Path=/`).
  Маршрут `/devcfg/<id>` НЕ захардкожен: устройство не знает своего облачного id.
- **Агент рендерит `transport.poolCount` из профиля** — ускорение проксируемых
  запросов через облако. Профиль enroll/claim теперь может нести `pool_count`;
  агент эмитит `transport.poolCount = <n>` в `frpc.toml` ТОЛЬКО когда ключ
  присутствует И валиден (целое 0..16, проверка как враждебного входа — по
  образцу allow-list портов), иначе — предупреждение и никакой строки (откат на
  дефолт frpc). Замер стенда: медиана отклика ~1.38 с → 0.431 с при `poolCount=4`
  (пул work-соединений устраняет свежий handshake через ~555 мс облачный линк).
  Легаси-рендер (без ключа) байт-в-байт прежний.

## 1.0.5.40 - Адаптивность — авто-скрытие топбара на ландшафт-телефоне (июл 2026)

- На телефоне в ГОРИЗОНТАЛЬНОМ виде (короткая высота: `orientation:landscape` +
  `max-height:500px`) верхняя панель теперь скрывается при прокрутке страницы
  вниз и возвращается при прокрутке вверх — освобождает дефицитную вертикальную
  высоту. В портрете и на десктопе поведение не меняется. `initTopbarAutoHide`
  (`app/nav.js`, слушатель скролла `.main`) + сворачивание топбара по `max-height`.

## 1.0.5.39 - Слой B (HIG), B3 — контраст WCAG AA закреплён как гейт (июл 2026)

Направление B3 (цвет): проверка контраста в драйвере `ui-layout` переведена из
режима «только отчёт» в **ГЕЙТ** — новая пара текст/фон ниже AA (4.5:1), не
внесённая в whitelist, теперь роняет прогон (ненулевой код возврата). Заодно
починена сама методика замера, из-за которой часть кнопок выглядела провальной.

- **Замер фона починен.** Драйвер гасил текст перед снимком фона правилом
  `body *{color:transparent!important}`, но правило приложения `.hw-io-btn{color:…
  !important}` перебивало его по специфичности — подпись не гасилась и портила
  собственный «фон», занижая контраст (мелкие кнопки читались как ~3.8:1 при
  реальных ~7:1). Теперь гашение — инлайн `!important` поэлементно, оно перебивает
  любое правило таблицы стилей.
- **Реальные AA-провалы кнопок исправлены** (обе темы, только цвет подписи):
  - «Стоп» (`--hw-io-off-fg`): тёмная тема 3.81 → **5.12:1** (`#ff7a71`), светлая
    4.48 → **5.30:1** (`#b01a34`).
  - «Установить»/«Пуск» (`--hw-io-on-fg`), светлая тема: 3.50 → **5.49:1**
    (`#15682c`); тёмная уже проходила (5.62:1) — не тронута.
  - Бейдж «Активен» (`--badge-ok-fg`), светлая тема: 4.17 → **5.15:1** (`#177a33`).
- **Принятый долг (whitelist драйвера, намеренно приглушённые/disabled состояния,
  исключение WCAG 1.4.3):** «н/д» недоступного HW-канала, скелет-значение «0»
  неактивной линии RS-485, «НЕ УСТАНОВЛЕНО» (нет storage-mount, кнопка disabled),
  «Применить и перезагрузить» при неготовом ядре (кнопка disabled). Каждая запись
  несёт `floor`-ратчет и причину; пустая/устаревшая запись сама роняет прогон.
- Порог шрифта (11px) остаётся «только отчёт» — компактная desktop/tablet-шкала
  по-прежнему аннотируется в `FONT_WHITELIST`, гейт по размеру не вводится.

Провалы контраста по драйверу: все оставшиеся пары ниже AA — только принятый долг
из whitelist; новых незакрытых нет. Токены заданы в обеих темах, отношения —
в комментариях `main.css` (`web-code-rigor.md ## CSS / UI floors`).

## 1.0.5.38 - Слой B (HIG) — контраст кнопок/навигации + «Проц.» на планшете (июл 2026)

Первый инкремент Слоя B (Apple-HIG), направление B3 (цвет): починка реальных
AA-провалов контраста, которые выявил обновлённый ui-layout драйвер (#49).

- **Главные кнопки `.btn-primary`** («Применить», «Сохранить», «Подключить к
  облаку», «Включить агент»): белый текст на циане `#0891b2` давал 3.68:1 (ниже
  AA). Фон затемнён до нового токена `--btn-primary-bg #0e7490` (обе темы) —
  белый текст 5.36:1. Ховер — `--btn-primary-hover #0b5f76`.
- **Активный пункт навигации** в светлой теме: `--cyan #0891b2` на светлой
  cyan-заливке давал 2.90:1 — затемнён до `--btn-primary-hover` (проходит AA).
- **«Процессов: N / M» → «Проц.: N / M»** на планшете/телефоне (≤1024px): длинная
  форма не помещалась в одну строку рядом с «… МГц» в узкой плитке «Нагрузка»;
  десктоп сохраняет «Процессов:».

Провалы контраста по драйверу: 41 → 31 (остаток — намеренно приглушённые/
disabled состояния: «н/д», неактивный «0», «НЕ УСТАНОВЛЕНО», выцветшие disabled-
кнопки — кандидаты в whitelist драйвера, не дефекты).

## 1.0.5.37 - Адаптивность — RAM/диск в %, планшет-портрет, touch-окантовка (июл 2026)

- **RAM/диск на мобиле — процент + размер.** Крупное значение теперь ПРОЦЕНТ
  заполнения (`46%`), подпись — «занято из всего» одной строкой («3.1 ГБ из
  6.6 ГБ»). Десктоп сохраняет размер как значение. `setStorageKpi` (mobile-детект,
  ≤560).
- **Планшет-портрет — выдвижное меню.** В книжном режиме (701–1024px, portrait)
  сайдбар прячется в drawer + гамбургер, как на телефоне (иначе плашки мелкие и
  не влазят). Ландшафт-планшет сохраняет сайдбар.
- **Убрана голубая окантовка блоков на ВСЕХ touch-устройствах** (телефон +
  планшет, любой ширины): `@media (hover: none)` нейтрализует циановую
  hover-рамку/свечение; десктоп (мышь) сохраняет hover.

## 1.0.5.36 - Адаптивность — цвет значений KPI (как в облаке) + фон Ethernet (июл 2026)

- **Цвет значений KPI — как в облачных плитках:** значения ГОЛУБЫЕ (`--cyan`) по
  умолчанию; CPU (по нагрузке) и температура (по температуре) — по порогу:
  циан (норма) → жёлтый (`--yellow`, warn) → красный (`--red`, crit). ОЗУ/диск
  тоже пороговые (паритет с облаком), аптайм / USB «НЕТ» / microSD — голубые.
  (`--yellow`/`--red` тематизированы, читаемы в обеих темах; крупный текст 32px.)
- **Фон заголовка Ethernet симметричный.** Раньше цветной фон был выше снизу:
  скрытый pill «Линк» (`visibility:hidden`, но `display:inline-block`) занимал
  место и переносился на 2-ю строку flex. Теперь у цветного заголовка pill —
  `display:none`, `flex-wrap:nowrap`, `min-height:0` → фон облегает иконку+текст
  ровно (сверху=снизу).

## 1.0.5.35 - Адаптивность — USB по центру, фон Ethernet, окантовка блоков (июл 2026)

- **USB «НЕТ» по центру** (как аптайм): у `.widget-val-removable-empty` убран
  легаси `padding-top: 1.85em`, шрифт приведён к 32px — значение центрируется
  как у остальных плиток.
- **Фон заголовка Ethernet ниже:** вертикальный padding `.eth-hdr-title.eth-link-*`
  уменьшен (5px→2px) — цветной фон компактнее.
- **Убрана голубая окантовка всех блоков на мобиле.** На touch тап = hover, и
  циановая рамка + свечение (`.widget:hover`, `.widget-rs485:hover`, `.hw-block`,
  `.ctrl-card`) залипали; на ≤700px они нейтрализованы +
  `-webkit-tap-highlight-color: transparent`.

## 1.0.5.34 - Адаптивность — центр значений, версия в шапке, тап HW (июл 2026)

- **Значения ровно по центру плитки.** Grid-строки плитки сделаны симметричными
  (`40px 1fr 40px`) — значение в средней строке стоит по ИСТИННОМУ центру (50%)
  у всех плиток одинаково. Дополнительно у аптайма убран легаси `padding-top:
  0.9em`, который сдвигал ТЕКСТ вниз внутри бокса (аптайм казался ниже остальных).
  Проверено по тексту (Range): cpu/ram/uptime = 0.499.
- **Версия веб в шапке** выводится СПРАВА от короткого имени модели на мобиле:
  «СА-02м  v1.0.5.34» (`#app-version` показан на ≤700px).
- **Убрано голубое выделение HW-блоков на тапе.** На мобиле тап по кнопке
  оставлял залипшую циановую рамку + свечение (`:hover` на touch); на ≤700px
  hover-подсветка hw-блока/элементов нейтрализована + `-webkit-tap-highlight-color: transparent`.

## 1.0.5.33 - Адаптивность — выравнивание значений KPI и кнопки HW (июл 2026)

- **KPI-плитки на grid.** Плитка стала 3-строчным grid (`auto 1fr 1.4em`:
  заголовок / значение в центральной строке / зарезервированная строка подписи).
  Теперь значение стоит в ОДНОЙ центральной позиции у всех плиток — UPTIME и
  USB «НЕТ» (без подписи) больше не съезжают ниже, чем плитки с подписью.
- **HW-блок без всплывающих сообщений на мобиле.** `.hw-block-status` (исчезающее
  сообщение при нажатии кнопок) скрыт на ≤700px.
- **OFF-кнопки HW заметнее.** Состояние ВЫКЛ получило отличимый фон (`--bg-card`)
  + рамку, чтобы читалось как кнопка, а не сливалось с фоном карточки (обе темы).

## 1.0.5.32 - Адаптивность — доводка блоков Сведений (июл 2026)

Пакет доводок дашборда (одна ветка, отдельные коммиты):

- **Нагрузка:** «Процессов: N / M» и «… МГц (%)» теперь в одной строке
  (`.load-meta-row`, space-between) — блок ниже на одну строку.
- **KPI-плитки:** основное значение выведено по ЦЕНТРУ блока (одинаковое
  положение у всех плиток) и КРУПНЕЕ (32px); заголовки остаются наверху. Длинные
  значения («216 МБ», «Не установлен») переносятся по центру.
- **Ethernet-виджеты исключены** из KPI-правил (`.dash-eth`): не квадратятся и
  не центрируются. Индикатор «Линк / Нет линка» убран — состояние линка теперь
  показано ФОНОМ заголовка блока: зелёный прозрачный с обводкой при линке, серый
  при его отсутствии (`.eth-hdr-title.eth-link-up/-down`, обе темы).
- **USB/SD без носителя:** значение «НЕ УСТАНОВЛЕН» заменено коротким «НЕТ» —
  влезает в одну строку по центру, из-за чего KPI-плитки остаются квадратными
  (длинный текст раньше переносился в 3 строки и вытягивал плитку вверх).
- **Значение крупнее, размерность мельче:** KPI-значения выводятся как крупное
  число (32px) + мелкая размерность (`.v-unit`, `setValUnit` в `app/status.js`)
  для CPU/температуры/ОЗУ/диска. Температуре возвращена размерность «°C».
- **UPTIME на мобиле — два значения:** показываются только две старшие единицы
  (дни+часы / часы+минуты) вместо трёх (`fmtUptime2`), размер как у остальных
  значений. Десктоп сохраняет полный аптайм.

## 1.0.5.31 - Адаптивность — доводка KPI-плиток и блоков Сведений (июл 2026)

Пакет доводок мобильного дашборда по замечаниям оператора (одна ветка,
отдельные коммиты):

- **KPI-плитки: центрирование и выравнивание.** Заголовок и значение
  выровнены по центру (по горизонтали); заголовки всех маленьких блоков — на
  одном уровне (топ-выравнивание, `justify-content: flex-start`).
- **Длинные значения помещаются.** Значение переносится и уменьшено (24px, uptime
  17px, USB 17px), чтобы «2 д 21 ч 12 м» и «Не установлен» влезали в квадрат, а не
  обрезались.
- **Цветовая индикация значений** (порог): на мобиле, где прогресс-бар скрыт,
  значение CPU/температуры/ОЗУ/диска красится по порогу (`val-warn`/`val-crit` →
  жёлтый/красный) — возвращает индикацию, которую раньше давал бар. Десктоп без
  изменений (там бары).
- **Карточки RS-485 (Интерфейсы) на мобиле:** TX и RX выводятся на отдельных
  строках (метка слева / значение справа) вместо одной строки — при узких
  2-колоночных карточках так читаемее; пустые резерв-строки (`.rs485-err-reserved`
  и пр.) скрыты, чтобы не оставлять пустую строку после TX/RX.
- **Цветовая индикация кнопок HW-блока** (DO, Пищалка, LED): ВКЛ — зелёная,
  ВЫКЛ — серая (нейтральная), «н/д» — приглушённая (было: цианом при ВКЛ). Классы
  `hw-on`/`hw-off` в `app/hw.js` + токенные chip-зелёный/серый в обеих темах, без
  `color-mix` (старый WebKit). Кнопка «Сброс» USB и MQTT-тумблеры не изменены.

## 1.0.5.30 - Адаптивность — Сведения: порядок и вид KPI-плиток на мобиле (июл 2026)

Доводка мобильного дашборда по замечаниям оператора:

- **Порядок блоков на мобиле** (CSS `order`, только ≤560; десктоп-порядок не
  меняется): «Система» → «Нагрузка» → маленькие KPI-плитки → «Службы» в конце.
  Убирает «сироту» (одиночную плитку в ряду между двумя широкими блоками).
- **KPI-плитки без прогресс-бара** (как в облаке): в квадратных плитках скрыт весь
  ряд индикатора (`.bar-row`) — остаётся только крупное значение и подпись.

## 1.0.5.29 - Адаптивность — Сведения: 2 блока в ряд на мобиле (июл 2026)

По просьбе оператора вкладка «Сведения» на телефоне-портрете (≤560px) выводит
блоки компактно, по два в ряд:

- **Сетка дашборда** `.dash-grid` → `repeat(2, 1fr)` (было 1 колонка на 390px);
  HW-блок (`.dash-span-top4`) растягивается на всю ширину.
- **KPI-плитки квадратные** (как виджеты устройства в облаке): все виджеты, кроме
  широких, получают `aspect-ratio: 1/1`, центрирование, крупное значение (30px);
  лишние строки (шкала 0%/100% `.bar-meta`, swap-блок, строка R/W диска) скрыты,
  чтобы не переполнять квадрат.
- **Широкие блоки на всю ширину** (`.dash-wide`): «Система», «Нагрузка», «Службы»
  — их многострочное содержимое не сжимается в квадрат (по требованию оператора).
- **Блоки внутри HW-карточки** (`.hw-grid`: DO, Пищалка, LED, Питание USB) →
  `repeat(2, 1fr)` на ≤700px (было 1 колонка).
- Проверено на 393px: KPI-плитки 178×178 квадратные, широкие блоки во всю ширину,
  без горизонтального переполнения, заголовки помещаются. Десктоп без изменений.

## 1.0.5.28 - Адаптивность — короткий заголовок HW-блока на мобиле (июл 2026)

- Заголовок блока «Дискретный выход, USB-питание и индикация» не помещался в
  карточку на мобиле — на ≤700px он заменяется коротким «DO, USB-питание и
  индикация» (десктоп сохраняет полный). Реализовано парой span
  (`.hw-title-full` / `.hw-title-short`) со свопом в RESPONSIVE-секции; добавлена
  i18n-запись «DO, USB-питание и индикация» → «DO, USB Power, and Indication».

## 1.0.5.27 - Адаптивность (фаза 6) — мобильная шапка (июл 2026)

Мобильная шапка переработана по образцу облачного UI и замечаниям оператора на
реальном рендере. Десктоп не изменён (полный заголовок, вордмарк-лого,
«Выход» кнопкой-пилюлей).

### Раскладка мобильной шапки (≤700) — две колонки, по образцу облачного флот-UI

- **Слева (колонка бренда):** гамбургер + ПОЛНЫЙ вордмарк-логотип «ЦИНТРОН», под
  ним короткое имя модели «СА-02м» / «СА-02м-2».
- **Справа (колонка контролов, зеркало бренда):** пилюли языка/темы на линии
  логотипа (ряд 1); «Выход» — голубая ТЕКСТОВАЯ ССЫЛКА на линии «СА-02м» (ряд 2),
  другой стиль, чем пилюли. Правая группа обёрнута в `.topbar-right` (на десктопе
  — обычная строка, вид не изменился).
- Проверено на 393 px (iPhone 14 Pro): тумблеры на линии логотипа, «Выход» на
  одной строке с «СА-02м», без горизонтального переполнения; десктоп без изменений.
- **Короткий заголовок** переводится (EN-режим показывает «SA-02m», как полный
  заголовок). На мобиле — «СА-02м» / «СА-02м-2» (по варианту,
  `deviceTitleShort` в `app/status.js`) вместо длинного «Сервер автоматизации …».
  Десктоп сохраняет полный заголовок.
- **Кнопки языка/темы** — компактные «призрачные» пилюли (иконка + подпись
  «English»/«Светлая»), размер облачного `.tbtn` (снят форс 44px с этих кнопок
  шапки — гамбургер держит тач-цель 44px).
- **«Выход»** — текстовая ссылка без рамки/фона, цвет `--cyan-hover` (WCAG AA в
  обеих темах: светлая #0e7490 ≈5.4:1, тёмная #06b6d4). Иконка и имя пользователя
  на мобиле скрыты; кнопка выхода остаётся.
- Проверено драйвером + скриншотами: без горизонтального переполнения на
  360/390 px, «Выход» на 2-м ряду и виден, содержится в шапке без наложения на
  контент, обе темы; десктоп без изменений.

## 1.0.5.26 - Адаптивность (фаза 5) — контролы шапки (июл 2026)

Пятая фаза: кнопки шапки в стиле облачного флот-интерфейса + возврат полного
логотипа-вордмарка на мобиле (поместился). Только структура и вёрстка — без
изменения поведения; HIG-перекраска цветов остаётся на слой B (позже).

### Кнопки шапки — стиль облачного UI

- **Компактные «призрачные» контролы.** Кнопки языка/темы/выхода
  (`.topbar-lang-btn`) приведены к стилю облачного `.tbtn`: `padding: 4px 11px`,
  `font-size: 12px`, обычная насыщенность, тонкая рамка `--border`, фон
  `--bg-panel`, цвет `--text-sec`, `white-space: nowrap`; **тень убрана**;
  ховер поднимает только рамку (`--text-sec`) и цвет текста (`--text`).
  Облачные токены отображены на наши (glass2→--bg-panel, glassbd→--border,
  ts→--text-sec, tx→--text, rctl→--radius-sm). Обе темы читаемы; на мобиле
  (≤700) сохранён минимум касания 44px.

### Перенос контролов и возврат логотипа на мобиле

- **Перенос контролов на 2-ю строку (≤700).** Шапка получает `flex-wrap: wrap`,
  правые контролы обёрнуты в `.topbar-controls` и на мобиле занимают отдельную
  полную строку (модель облачного `.navr`), выровнены вправо. Высота шапки на
  мобиле — авто с `min-height: var(--topbar-h)`, чтобы 2-я строка не обрезалась.
- **Возвращён полный логотип-вордмарк на мобиле.** С компактными контролами на
  2-й строке первая строка освобождается: полный вордмарк (120px) помещается
  рядом с гамбургером (замер драйвером `ui-layout` на 360/414 — переполнения по
  ширине нет). Свап на чип из фазы 4 снят; ассет `logo-chip_cyntron.svg` остаётся
  в дереве, но скрыт.
- **Версия скрыта на мобиле.** При ≤700 фрагмент версии `#app-version` скрыт
  (убирает «хвост» «0.5» из фазы 4). На десктопе версия остаётся.

## 1.0.5.25 - Адаптивность (фаза 4) — шапка (июл 2026)

Четвёртая фаза: реструктуризация шапки по образцу облачного UI + устранение
горизонтального переполнения (свайп) на телефоне. Только структура и вёрстка —
без изменения поведения; HIG-перекраска цветов остаётся на слой B (позже).

### Реструктуризация шапки

- **Десктоп: заголовок теперь под лого (по требованию оператора).** Блок бренда
  стал вертикальным стеком: логотип сверху, заголовок «Сервер автоматизации
  СА-02м» под ним слева, кнопки (язык/тема/IP/пользователь/выход) справа —
  как в облачном флот-интерфейсе. Заголовок уменьшен, чтобы двухстрочный блок
  помещался; высота шапки `--topbar-h` 52→60px (всё, что зависит от высоты бара —
  смещения тостов — читает эту переменную). Полный текст заголовка — в атрибуте
  `title` (обрезка с многоточием без потери подсказки).
- **Мобильное лого-микросхема.** Новый ассет `static/logo-chip_cyntron.svg` —
  только элемент-микросхема бренда (прямоугольники исходного лого, без букв
  «ЦИНТРОН»). При ≤700px вордмарк-лого скрывается, показывается чип (~28px) —
  так гамбургер помещается слева.
- **Язык/тема — иконки на мобиле.** При ≤700px подписи `English`/`Светлая`
  скрыты, остаются только SVG-иконки (плюс aria-label и title) — закрывает
  замечание A2 из фазы 3.

### Горизонтальное переполнение (свайп) на iPhone

- Структурная причина устранена: 28px-заголовок `#device-title` задавал жёсткий
  минимум ширины шапки — вертикальный стек с уменьшенным заголовком его снимает;
  текстовые подписи кнопок языка/темы на мобиле убраны (иконки).
- Явный барьер: `overflow-x: hidden` на оболочке (`html, body` и `.app`) —
  чтобы случайный широкий потомок в будущем не вызывал резиновый свайп вьюпорта.
  Гео-драйвер `ui-layout` подтверждает отсутствие переполнения по ширине на
  360/768/800/1440px в обеих темах и обоих вариантах.

## 1.0.5.24 - Адаптивность (фаза 3) — мобильная навигация (июл 2026)

Третья фаза адаптивной + Apple-HIG переработки: структурная мобильная навигация.
Гамбургер + выдвижное меню (drawer) при ≤700px, сжатие топбара, тач-цели ≥44px.
**Десктоп без изменений** — все правила ограничены брейкпоинтами ≤700 / ≤560.

### Выдвижное меню — drawer (A1)

- До этого при ≤700px боковое меню было `display:none` — с телефона пользователь
  был заперт на одной вкладке. Теперь `.sidebar` выезжает слева как drawer.
- Открытие — кнопкой-гамбургером `#nav-burger` в топбаре; закрытие — тапом по
  подложке (`.nav-backdrop`), клавишей Esc или выбором пункта меню.
- Новый модуль `www/network_config/static/js/app/nav.js` (~65 строк, ES5):
  переключает класс-обёртку `.app.nav-open`; существующие обработчики `data-tab`
  (`app.js initNav`) не тронуты — закрытие навешано отдельным делегированным
  слушателем на `.sidebar` (пункт-родитель шлюза не закрывает — он раскрывает
  подменю). Инициализация из `app/init.js`.

### Сжатие топбара (A2)

- При ≤700px появляется гамбургер; вордмарк-логотип 120px скрывается; заголовок
  `#device-title` сжимается (~17px) с `nowrap/ellipsis`, полный текст — в атрибуте
  `title` (проставляется `applyDeviceTitle`, синхронно с вариантом и языком, чтобы
  избежать обрезки без подсказки); IP-адрес уходит из бара (он есть на «Сведениях»);
  имя пользователя скрывается (кнопка «Выход» остаётся). Кнопки языка/темы не
  тронуты (по плану A2).
- При ≤560px заголовок ещё короче (~15px).

### Тач-цели ≥44px (A5)

- При ≤700px `min-height:44px` для `.btn`, `.btn-sm`, `.nav-item`, `.nav-sub-item`;
  `min-height:44px; min-width:44px` для `.topbar-lang-btn`, `.topbar-burger`.
  Отступами, без роста шрифта. Десктопные размеры не изменены.

### i18n

- Новая запись DICT: «Меню» → "Menu" (aria-label гамбургера).

---

## 1.0.5.23 - Адаптивность (фаза 2): overflow-полы + 100dvh (июл 2026)

Вторая фаза адаптивной + Apple-HIG переработки. Только
`www/network_config/static/css/main.css` — CSS-полы, которые включаются лишь на
узких ширинах / в мобильных браузерах. **Десктоп без изменений** (паритет 1280).

### Overflow-полы (A3)

- **Карточка входа** `.login-card`: ширина `min(420px, calc(100vw - 32px))` —
  на широком та же 420px, на узком не выходит за вьюпорт.
- **Панель портов шлюза** `.gw-port-panel`: жёсткий `min-width:680px` снят при
  ≤900 (M) — правило перенесено в единый раздел `/* ═══ RESPONSIVE ═══ */`.
- **Сетка каналов MQTT** `minmax(440px, 1fr)` → одна колонка при ≤900 (M).
- **Поле scan-результатов MQTT**: `width:100%; max-width:170px; min-width:0` —
  на десктопе те же 170px (кэп через max-width), на узком сжимается без overflow.
- **Таблица портов шлюза** `.gw-ports-table`: при ≤900 (M) ограничена
  `display:block; overflow-x:auto` (в разметке нет обёртки — bare `<table>`;
  обёртка отложена в фазу политики таблиц A6/T3).
- **Тосты** `.toast-area` / `.mqtt-toast`: ширина ограничена
  `min(360px, calc(100vw - 40px))`; верхний отступ теперь считается от высоты
  топбара `calc(var(--topbar-h) + 12px)` вместо зашитых 64px.

### 100vh → 100dvh (A4)

- Оболочки `.app`, `.login-page` и диалог флэшера `.flasher-config-dialog`
  получили `100dvh` сразу после строки `100vh` (fallback: старый WebKit
  игнорирует `dvh`, остаётся `vh`) — чинит недостижимую последнюю строку в
  мобильных браузерах с динамической адресной строкой.

## 1.0.5.22 - Переработка интерфейса — фаза 1: токены HIG + один дом брейкпоинтов (июл 2026)

Первая (фундаментная) фаза адаптивной + Apple-HIG переработки веб-интерфейса.
Только `www/network_config/static/css/main.css` — общий фундамент, на который
опираются последующие фазы. Поведение, разметка и тексты не менялись.

### Брейкпоинты — один дом (рефакторинг, без изменения поведения)

- Все медиазапросы стиля собраны в единый раздел `/* ═══ RESPONSIVE ═══ */` в
  конце `main.css`, ровно на ЧЕТЫРЁх ширинах по убыванию: L ≤1024, M ≤900,
  S ≤700, XS ≤560. Правило зафиксировано в заголовке раздела: ни один компонент
  не объявляет свой `@media` вне этого раздела; новая ширина требует решения по
  плану; CSS-переменные нельзя использовать в условии `@media` — «один дом» это
  соглашение + один раздел, а не переменная.
- Прежние 8 разрозненных медиазапросов на 6 ширинах (960/900/760/760/700/680/600)
  поглощены четырьмя со сдвигом поведения ≤60px. Намеренные сдвиги ширины:
  `.network-eth-grid` теперь схлопывается при ≤900 (было ≤960, Δ60px);
  `.flasher-config-di-split` и `.ai-settings-3col` — при ≤700 (было ≤760, Δ60px);
  `.cfg-info-tiles` — при ≤700 (было ≤680, Δ20px); компакт `.gw-port-tabs` — при
  ≤560 (было ≤600, Δ40px). Каскад сохранён (правила ≤700 по-прежнему перекрывают
  ≤900). Паритет на десктопе 1280 подтверждён драйвером `ui-layout`.

### Система токенов HIG (введена; применение по компонентам — в следующих фазах)

- **Типографика:** rem-токены `--fs-*` под текстовые стили HIG (Large Title /
  Title 1–3 / Headline / Body / Callout / Subhead / Footnote / Caption) плюс
  высоты строк `--lh-*` (~1.2–1.45). Без фиксированных px на тексте (dynamic type).
  Прописные заголовки виджетов 13px сохранены (роль Caption/Headline).
- **Сетка отступов 8-pt:** `--sp-1..--sp-8` (4/8/12/16/24/32/40/48).
- **Радиусы и тени:** существующие шкалы `--radius-*` и `--shadow-*` уже
  соответствуют HIG — задокументированы их роли (без дублирования; уточнение
  теней — в фазе B4).
- **Семантический цветовой слой HIG (обе темы):** `--label/-secondary/-tertiary`,
  `--bg-system/-secondary/-tertiary`, `--separator`, `--tint`, статусные
  `--status-red/-green/-orange/-blue`. Существующие `--cyan/--text/--bg/…`
  отображены на эти роли 1:1 (без визуальных изменений). Новое значение —
  `--status-blue` (systemBlue), с подтверждённым контрастом WCAG AA в обеих темах.

### Контраст (WCAG 2.1 AA, обе темы)

- Исправлен предсуществующий суб-AA `.btn-danger` в тёмной теме: фон `--red-dim`
  затемнён `#4a1515 → #3a0f0f`, контраст текста `#ff453a` поднят с 4.37:1 до
  4.91:1 (норма ≥4.5:1); в светлой теме пара не менялась (4.99:1).
- Новые пары `--status-blue`: тёмная `#4da2ff` — 6.82/5.85/5.26:1 на
  фоне/карточке/панели; светлая `#0064e0` — 4.58/5.39/4.83:1. Все ≥4.5:1.

### Проверка

- `node .ai-dev/quality/run.mjs build` (7/7) и `review` (4/4) — зелёные;
  `version-consistency` = 1.0.5.22.
- Драйвер `ui-layout` — PASS (геометрия, обе темы × оба варианта): переполнений
  нет, выравнивание колонок служб сохранено, десктоп 1280 попиксельно неизменен,
  кроме намеренного затемнения фона `.btn-danger` (тёмная тема) и строки версии.

---

## 1.0.5.21 - Инструментарий разработки: драйвер геометрии вёрстки (июл 2026)

### Инструменты (только разработка — на устройство не поставляется)

- **Драйвер измерения вёрстки `ui-layout`** — новый инструмент для разработчика
  (`.ai-dev/quality/checks/ui-layout.mjs`, строка реестра качества `ui-layout`,
  бит `review`). Рендерит страницы в реальном Chromium (Playwright) на наборе
  вьюпортов (телефон-портрет/ландшафт, планшет, десктоп) × обе темы × оба
  аппаратных варианта, сохраняет полностраничные скриншоты для просмотра
  вёрстки (в игнорируемую git папку `.ai-dev/quality/screenshots/`) и
  ПРОВЕРЯЕТ реальную геометрию (`getBoundingClientRect`, не строки CSS):
  - выравнивание колонок блока управления службами (сетка из 1.0.5.19: кнопки
    «Установить/Удалить», колонка «Пуск/Стоп» и бейджи — каждая ровно в одну
    вертикаль по всем строкам) — это основная проверка;
  - отсутствие горизонтального переполнения на поддерживаемых ширинах;
  - размеры интерактивных элементов относительно печатаемого журнала
    отклонений (touch-target);
  - отсутствие перекрытия карточек дашборда.
- **Запуск:** `npm run ui-layout:install` (один раз), затем `npm run ui-layout`.
  Инструмент переиспользует установку Playwright из `scripts/dev`; при отсутствии
  Chromium строка реестра штатно пропускается (exit 0), чтобы не ломать CI без
  браузера.
- **Для устройств и веб-пользователей изменений нет** — правок в `www/`
  (runtime) не вносилось; это только инструмент разработчика.
- **Выявленное ограничение вёрстки (в бэклог, не исправлено здесь):** на
  ширине телефон-портрет (360px) верхняя панель и часть элементов вкладки
  «Управление» выходят за пределы экрана — UI рассчитан на планшет/десктоп.
  Драйвер фиксирует это в отчёте, но не гейтит на 360px.

---

## 1.0.5.19 - Управление: установка/удаление служб CODESYS/MPLC4/Node-RED (июл 2026)

### Управление (службы)

- **Отдельные кнопки «Установить» / «Удалить» для служб CODESYS, MPLC4 и
  Node-RED** на вкладке «Управление». У каждой службы своя кнопка; после
  действия статус и подпись переключаются (не установлена → установлена и
  запущена; удаление возвращает в «не установлена»). Повторная установка
  идемпотентна — переустановка поверх уже установленной службы не ломает
  состояние.
  - **CODESYS и MPLC4 — только локальная установка** из заранее подготовленного
    payload в `/opt/vendor-installers` (без обращения в сеть).
  - **Node-RED — онлайн и офлайн**: онлайн через официальный установщик
    node-red, офлайн — из локального payload (`/opt/vendor-installers/nodered`),
    если интернет недоступен.
- **Строгая колоночная сетка кнопок управления** — «Установить» встаёт ровно
  под «Удалить» в фиксированных колонках: ячейка переключателя
  (Пуск/Стоп) всегда зарезервирована, поэтому кнопки колонки-в-колонку не
  разъезжаются между строками служб. Чтобы вместить сетку, плитка списка служб
  расширена на две колонки дашборда (`grid-column: span 2`).
- **Исправление онлайн-установки Node-RED на armhf/armv7l (Node 20)** — на
  этой архитектуре Node-RED v4/v5 не запускается (требует Node v22.9+), и
  сервис уходил в crash-loop («Node-RED requires Node.js v22.9 or later»).
  Официальный установщик ставит последнюю версию (сегодня v5); прежняя защита
  понижала версию только при удачном разборе установленной версии и глушила
  ошибку через `|| true`, из-за чего понижение на стенде не срабатывало. Теперь
  на armhf/armv7l при Node < 22 версия **всегда** пиннится на node-red@3
  (удаление текущей → установка `node-red@3`, при отказе — с `--force`) с
  **проверкой** установленного мажора по `package.json`; если после этого мажор
  всё ещё ≥ 4, служба не запускается, а действие возвращает ошибку
  `install_failed` вместо оставленного crash-loop. Офлайн-путь и не-armhf путь
  не тронуты (рабочая связка — node-red@3.1.15 на Node 20).
  - **файлы:** `etc/sa02m-web-service-ctl.sh` (ctl-скрипт),
    `www/network_config/cgi-bin/services_ctrl.cgi`,
    `www/network_config/static/js/app/services.js`,
    `www/network_config/static/js/i18n.js`,
    `www/network_config/static/css/main.css`,
    `scripts/03-webserver.sh` (sudoers), `tools/debian-rootfs/create-sa02m-rootfs.sh`,
    `docs/vendor-integrations.md`.
- **Развёртывание требует ПОЛНОГО `install.sh`**, а не только `www/`: нужны
  `etc/` (ctl-скрипт), правила sudo из `scripts/` и staging в `/opt`.
  Офлайн-установка Node-RED дополнительно требует заранее выложенного payload
  node-red@3 в `/opt/vendor-installers/nodered`.
- Замещает устаревший PR #27 (пересобран поверх актуального `main` после
  флешер-фиксов 1.0.5.17/1.0.5.18).

## 1.0.5.18 - Флешер: сигнатура из рег. 290 для .fw info-блока (все пути) (июл 2026)

### Флешер (RS-485)
- **Прошивка `.fw`-образов теперь переопределяет `NONE`/пустую сигнатуру во
  встроенном info-блоке реальной сигнатурой платы из рег. 290** — на всех
  четырёх путях отправки: приложение по адресу и по серийному, загрузчик по
  адресу и по серийному. Раньше `.fw` уходил с сырым info-блоком, а файлы
  CYNTRON часто несут `NONE`/пустую сигнатуру (BUGLOG 2005); загрузчик модуля
  сверяет её с рег. 290, из-за чего прошивка `.fw` была ненадёжной. Дополняет
  1.0.5.17, который закрыл только `.bin`-загрузчик по адресу.
  - **правится только 12-байтовое поле сигнатуры**, размер и CRC (CRC2 +
    crc32 полезной нагрузки) не трогаются — CRC считается по payload, а не по
    info-блоку, поэтому патч сигнатуры остаётся валидным.
  - **fail-safe:** реальная сигнатура из файла остаётся как есть (совместимость
    с WB-прошивками); замена происходит только при валидном и поддерживаемом
    чтении рег. 290 (та же проверка, что у `.bin`-путей). Ошибка чтения,
    `NONE`/пустое или неподдерживаемое значение — исходный блок уходит без
    изменений: регресса к `NONE` нет, прошивка не прерывается.
  - Путь `.wbfw` (`run_flash_sequence_wb`) не затронут — это отдельный формат
    WB, несущий собственную сигнатуру.
  - **файлы:** `opt/sa02m-flasher/sa02m_flasher/flash_protocol.py`
- **Тест** `test_fw_info_reg290_signature.py` (ряд `py-unit-flasher`) — патч из
  рег. 290, сохранение реальной сигнатуры и fail-safe-откат при ошибке чтения,
  для пути приложения и загрузчика.
  - Для веб-пользователей поведение UI не менялось.

## 1.0.5.17 - Флешер: сигнатура из рег. 290 при прошивке загрузчика по адресу (июл 2026)

### Флешер (RS-485)
- **Прошивка загрузчика (.bin) по Modbus-адресу теперь берёт сигнатуру платы
  из рег. 290** — симметрично ветке «по серийному». Раньше по адресу info-блок
  собирался из сигнатуры скана (`NONE`, когда модуль уже в загрузчике) или из
  запасной сигнатуры файла, и мог уйти с неверной/`NONE`-сигнатурой. Теперь
  перед записью выполняется предчтение рег. 290 на адресе загрузчика (247) и
  `info_sig` переопределяется реальной сигнатурой платы.
  - **fail-safe:** сигнатура заменяется, только если чтение прошло и значение
    валидно и поддерживается (та же проверка, что у app/.bin- и «по серийному»-
    путей). При ошибке чтения или `NONE`/пустом значении прежняя сигнатура
    сохраняется — регресса к `NONE` нет, прошивка не ломается.
  - Поведение для `.fw`-образов (обе ветки шлют встроенный info-блок raw) и для
    ветки «по серийному» не изменилось.
  - **файлы:** `opt/sa02m-flasher/sa02m_flasher/runner.py`
- **Ряд качества `py-unit-flasher`** в реестре — юнит-тесты флешера
  (`opt/sa02m-flasher/tests`, stdlib unittest) теперь гоняются на beat `build`;
  добавлен тест `test_runner_bootloader_by_address_reg290.py` (переопределение
  сигнатуры и fail-safe-откат).
  - Для веб-пользователей поведение UI не менялось.

## 1.0.5.15 - Облако: ужесточение безопасности агента (июл 2026)

### Безопасность
- **Allow-list локальных портов туннеля на устройстве** (главное). Агент
  пробрасывает в frpc-туннель только порты из фиксированного набора
  {80, 9999}; любой другой `local_port`, пришедший от облака, отбрасывается с
  предупреждением, при отбрасывании всех прокси — конфиг без туннелей (fail
  closed). Защита от скомпрометированного/враждебного облака (актор A5 модели
  угроз), которое могло бы попросить пробросить :22 (SSH) или :1883 (MQTT) —
  дополняет серверный authz frps (тот защищает парк от чужого устройства, а
  это — устройство от чужого облака).
  - **файлы:** `opt/sa02m-cloud-agent/sa02m-cloud-agent.py`
- **Транспорт туннеля с TLS явно** (`transport.tls.enable = true` в frpc.toml) —
  раньше полагались на дефолт frpc.
  - **файлы:** `opt/sa02m-cloud-agent/sa02m-cloud-agent.py`
- **Ужесточение юнита агента:** `NoNewPrivileges=true`, `ProtectHome=true`.
  - **файлы:** `opt/sa02m-cloud-agent/sa02m-cloud-agent.service`

### Документация / инфраструктура
- Контракт `docs/contracts/cloud-enrollment.md` — зеркало шва устройство↔облако
  (авторитет — репозиторий `CYNTRON-git/cloud`); валидирующие тесты
  `opt/sa02m-cloud-agent/tests/test_render_frpc.py` (allow-list, TLS, fail
  closed) + ряд `py-unit-cloud` в реестре качества.
  Для веб-пользователей и устройств поведение UI не менялось.

## 1.0.5.14 - Модель угроз: облачный контур удалённого доступа (июл 2026)

### Документация
- **`docs/threat-model.md`: секция облачного удалённого доступа.** Модель
  (от 2026-07-14) не покрывала облако/frpc-туннель, отгруженный позже, —
  ровно тот «внешний контур», который модель называла сильнейшим разрывом.
  Добавлены: актор A5 (скомпрометированное/враждебное облако или MITM на
  исходящем туннеле), инверсия границы доверия (устройство само звонит
  наружу — «только-VPN, без входящих» превращается из компенсации в
  продуктовую фичу, открывающую эквивалент входящего пути), abuse-cases
  A5→S1/S2/S4, подраздел заключения. Честно зафиксировано: путь ЛАТЕНТЕН,
  пока облачного бэкенда нет в дереве, но становится доминирующим при
  активации; прежний root-канал команд агента (F1 плана) **удалён в коде**
  (агент send-only, юнит-тесты стерегут) — записан как закрытый, не как
  живая угроза. Для веб-пользователей и устройств изменений нет.
  - **файлы:** `docs/threat-model.md`

## 1.0.5.13 - Инфраструктура: юнит-тесты моста в гейте, доки деплоя (июл 2026)

### Инфраструктура
- Реестр качества: ряд `py-unit` — 22 юнит-теста моста (менеджер FMB-событий,
  диспатч МР-02м/ДТВ) теперь запускаются в build-гейте и CI (находка аудита:
  тесты существовали, но их не запускал ни один гейт).
  - **файлы:** `.ai-dev/quality/tools.json`
- `docs/deployment.md`: записаны практикуемые пути — транспорт архивом из git
  (LF-чистый) + SFTP и доставка только моста (`opt/sa02m-modbus-mqtt`) с
  рестартом службы.
- CI-workflow: комментарии больше не перечисляют ряды реестра (одно место
  истины — сам реестр); правка строки про auth-ответ CGI в
  `web-code-rigor.md` (транспорт HTTP 200 + `ok:false` — идиома проекта).
  Веб-поведение не менялось.

## 1.0.5.12 - Мост: FMB-события ДТВ, менеджер событий обобщён (июл 2026)

### Новое
- **Fast Modbus события для ДТВ** (`fast_modbus: true` у dtv-записи в yaml,
  выключено по умолчанию — поведение без флага прежнее): эхо зуммера и
  светодиодов (coil 1–2) и изменения быстрых каналов — освещённость, кнопка
  PB2, присутствие и дистанции радара (регистры 25–30) — публикуются в MQTT
  мгновенно, вместо ожидания опроса (2–10 с). Классический опрос остаётся
  страховкой; payload событий побайтно равен полловому. Предусловие:
  режим FMB на устройстве (holding 122 = 1). Раздел «Fast Modbus события»
  в `docs/MQTT_TOPICS.md`.
  - **файлы:** `opt/sa02m-modbus-mqtt/modbus_mqtt_bridge.py`,
    `opt/sa02m-modbus-mqtt/sa02m-modbus-mqtt.yaml`, `docs/MQTT_TOPICS.md`

### Изменено
- **Менеджер FMB-событий обобщён**: каждый поллер сам отдаёт свои диапазоны
  и обработчик (карта МР-02м переехала в его поллер — чистый перенос,
  закреплён тестами). Отказ прошивки по одному диапазону больше не отключает
  события целиком — остальные диапазоны продолжают работать (ретраи только
  по неподтверждённым).
  - **файлы:** `opt/sa02m-modbus-mqtt/modbus_mqtt_bridge.py`
- Первые юнит-тесты моста: `opt/sa02m-modbus-mqtt/tests/` (22 шт., только
  для разработки — на устройство не ставятся).

## 1.0.5.11 - MQTT: скан опознаёт ДТВ по сигнатуре, Fast Modbus скан, mcu_temp ДТВ (июл 2026)

### Исправления
- **Скан шины не опознавал ДТВ** (в UI — прочерк сигнатуры и ручной выбор
  типа): у прошивок ДТВ с нулевым регистром типа опознание возможно только
  по EEPROM-сигнатуре «Sens.» (holding 290). Сканер получил сигнатурный
  фолбэк (как в приёмочных тестах стенда): Sens*/DTV/RTU → ДТВ,
  CE02*/SE02* → СЭ-02м-3.
  - **файлы:** `opt/sa02m-modbus-mqtt/mqtt_bus_scan.py`
- **Fast Modbus скан не видел устройства**: ответ answer_scan предваряется
  0xFF-паддингом арбитража, сканер читал жёстко 10 байт и не срезал его.
  Теперь паддинг срезается — скан ДТВ на COM1 идёт методом fast
  (проверено на стенде: addr 15, серийник по FMB).
  - **файлы:** `opt/sa02m-modbus-mqtt/mqtt_bus_scan.py`
- **ДТВ: mcu_temp публиковался без масштаба** (373 вместо 37,3 °C) —
  регистр 124 хранит десятые доли °C (как у МР-02м); масштаб 0.1.
  - **файлы:** `opt/sa02m-modbus-mqtt/modbus_mqtt_bridge.py`

## 1.0.5.10 - MQTT: управление DO из карточек, быстрый writeback моста (июл 2026)

### Новое
- **Управление дискретными выходами из вкладки MQTT.** В карточках всех типов
  МР-02м с ДО (6ДО8ДИ, 16ДО, 6ДО, 4ДО6ДИ, 6ДО5ДИ2АО, 4ТО6ДИ) у каждого DO —
  кнопка-тумблер ВКЛ/ВЫКЛ (стиль блока DO главной страницы). Кнопка
  переключается сразу по команде (оптимистично), эхо модуля с шины — сверка:
  при таймауте (5 с), отказе модуля или недоступном брокере — понятный toast
  и возврат реального состояния. Для ДТВ — зуммер и светодиоды.
  - **файлы:** `static/js/mqtt.js`, `static/js/i18n.js`, `static/css/main.css`
- **Новый эндпоинт `mqtt_set.cgi`** — публикация команды канала в локальный
  брокер: сессия проверяется до всего, device/control/value через жёсткие
  allow-list, `timeout 5`, публикация без retain. Контракт:
  `docs/contracts/mqtt-set-endpoint.md`.
  - **файлы:** `cgi-bin/mqtt_set.cgi`, `docs/MQTT_TOPICS.md`

### Исправления
- **Карточка ДТВ во вкладке MQTT падала с ReferenceError** (ошибка области
  видимости с первого коммита вкладки) — тело карточки не отрисовывалось.
  - **файлы:** `static/js/mqtt.js`
- **Мост: защита от повтора retained-команд `/on`** — сохранённая брокером
  команда больше не переисполняет запись в реле при рестарте моста.
  - **файлы:** `opt/sa02m-modbus-mqtt/modbus_mqtt_bridge.py`

### Мост MQTT (влито ранее без версии, PR #18–#20)
- **Асинхронный writeback**: очередь + поток на порт, коалесценция команд;
  echo и сброс кэша сразу после записи; полл не затирает свежую запись;
  пропуск записей на offline-модуль. Корень медленного echo — распознавание
  кадров FC05/06 (была ожидание полного таймаута 0,3 с на каждую запись).
  Тайминги в стиле wb-mqtt-serial (зазор 50→8 мс), публикация on-change
  + повтор раз в 60 с. События Fast Modbus, AI events (INPUT 403..480).
  На стенде: echo DO16 0,5 → 0,05–0,12 с; цикл питания DUT 10/10 ~2,5 с.
  - **файлы:** `opt/sa02m-modbus-mqtt/modbus_mqtt_bridge.py`
- **`update-www-only.sh` создаёт каталог сессий** `/run/sa02m-web-sessions`
  на старых образах (логин падал после www-only обновления).
  - **файлы:** `scripts/update-www-only.sh`

### Инфраструктура
- Реестр качества: ряд `py-syntax` — компиляция всех Python-демонов `opt/`
  в гейте сборки.
  - **файлы:** `.ai-dev/quality/tools.json`

## 1.0.5.8 - MQTT 12АИ: типы датчиков, опрос AI, UI каналов (июл 2026)

### Исправления
- **12АИ: выбор Pt100 3-провода / ТХА дублирует тип на чётный (N) канал.**
  Пары P/N раньше работали только для 6АИ6АО; расширены на 12АИ и 6АИ2АО
  (UI + мост). N-канал блокируется, пока у P зеркальный тип.
  - **файлы:** `static/js/mqtt.js`, `opt/sa02m-modbus-mqtt/modbus_mqtt_bridge.py`
- **Красный ⚠ на всех AI 12АИ из‑за Short response.** Один FC03 на 84 регистра
  часто обрывался на busy RS-485; чтение чанками по 6 каналов с ретраями,
  ошибка только у непрочитанных каналов.
  - **файлы:** `opt/sa02m-modbus-mqtt/modbus_mqtt_bridge.py`

### Интерфейс
- **AI: фиксированная ширина label/select (эталон «Выключен»), строка без
  переноса; select ×2 (14.5rem).** Аккордеон устройств: `+` свёрнуто / `-`
  развёрнуто.
  - **файлы:** `static/css/main.css`, `static/js/mqtt.js`, `index.html`

## 1.0.5.7 - Сеть: IP применяется сразу без рестарта служб (июл 2026)

### Исправления
- **Смена IP на вкладке «Сеть» применяет адрес сразу.** Раньше «Применить»
  только писал `/etc/network/interfaces.d/*.conf`, а интерфейс оставался со
  старым адресом до «Перезапуск служб» или reboot. Теперь после записи —
  фоновый `ifdown`/`ifup` (при сбое — `systemctl restart networking`); ответ
  браузеру уходит до смены адреса (`nohup`, как у reboot/restart CGI).
  - **файлы:** `cgi-bin/apply.cgi`, `static/js/app/forms.js`
- **Убрана ложная «Ошибка сервера: 0» при смене IP.** Обрыв TCP при bounce
  интерфейса давал `fetch` status 0 — UI показывал ошибку. Для форм Ethernet
  status 0 / network error считаются успешным применением; toast подсказывает
  открыть новый адрес через 2–3 с.
  - **файлы:** `static/js/app/forms.js`

## 1.0.5.6 - Единый стиль карточек + Сеть читает end0/end1 (июл 2026)

### Исправления
- **Вкладка «Сеть»: пустые поля Ethernet на платах с `end0`/`end1`.**
  `config.cgi`/`apply.cgi` смотрели только `eth0.conf`/`eth1.conf`, а на
  стенде конфиг лежит в `end0.conf`/`end1.conf` — форма не заполнялась.
  Добавлен `lib_net_iface.sh` (резолвер как в `status.cgi`); apply пишет
  в реальный conf и убирает sibling.
  - **файлы:** `cgi-bin/lib_net_iface.sh`, `cgi-bin/config.cgi`,
    `cgi-bin/apply.cgi`

### Интерфейс
- **Единый стиль блоков вне «Сведения».** Карточки: padding `16px 18px`,
  заголовок 13px uppercase по центру; вкладки Время / hw-variant → `.widget`;
  шлюз без inline-стилей; плитки «Управление» — кнопки снизу, «Проверить» /
  «Применить» в одну строку.
  - **файлы:** `index.html`, `static/css/main.css`, `static/js/gateway.js`,
    `static/js/i18n.js`, `static/js/app/status.js`

## 1.0.5.5 - Облачный агент: frpc и код сопряжения, без root-канала (июл 2026)

### Новое
- **Блок «Облако» на вкладке «Управление».** Сопряжение по коду, статус агента
  и туннеля, токен для наладчиков — в едином SPA (раньше только отдельная
  `cloud.html`). Старая страница перенаправляет на `/#cloud`.
  - **файлы:** `www/network_config/index.html`, `static/js/cloud.js`,
    `static/css/main.css`, `cloud.html`
- **Подключение к облаку по коду сопряжения.** Вкладка «Облако»: одна кнопка
  «Подключить к облаку» — устройство само запрашивает код у cloud.cyntron.ru,
  показывает его крупно (клик — копирование с подтверждением «Скопирован»),
  после ввода кода в личном кабинете туннель поднимается автоматически.
  Токен-активация оставлена как fallback для наладчиков (свёрнута).
  - **файлы:** `www/network_config/cloud.html`, `www/network_config/cgi-bin/cloud.cgi`
- **Агент облака переработан: frpc вместо WireGuard.** Агент пишет
  `/etc/sa02m-cloud/frpc.toml` (оба прокси: `:80` SCADA и `:9999` настройки)
  и управляет юнитом туннеля `sa02m-cloud-frpc` со сторожем; heartbeat
  раз в 30 с несёт телеметрию (CPU/температура/RAM/накопители) и модули
  RS-485 из bus-free кэша ростера (порт не открывается).
  - **файлы:** `opt/sa02m-cloud-agent/sa02m-cloud-agent.py`,
    `opt/sa02m-cloud-agent/sa02m-cloud-frpc.service`,
    `opt/sa02m-cloud-agent/sa02m-cloud-activate.py`, `scripts/05-cloud-agent.sh`

### Безопасность
- **Удалён root-командный канал (F1 из threat-model).** У агента больше нет
  `handle_command` (reboot/restart/get_log) и опроса команд — heartbeat строго
  send-only, ни один ответ облака не исполняется; закреплено тестами-стражами.
- **WireGuard полностью удалён** (код, конфиги, установка wireguard-tools);
  установщик отключает ручные стендовые юниты `sa02m-frpc` и
  `sa02m-cloud-heartbeat` и сносит `wg-cloud`.
  - **файлы:** `opt/sa02m-cloud-agent/*`, `scripts/05-cloud-agent.sh`,
    `opt/sa02m-cloud-agent/tests/test_agent.py` (18 тестов)

### Исправления
- **cloud.cgi: pair/token через sudo-helper.** Каталог `/etc/sa02m-cloud`
  (`750 root:root`) недоступен для записи `www-data` — CGI возвращал
  `ok:true`, но `pair_request` не создавался. Добавлены
  `sa02m-cloud-web-trigger.sh` + `sudoers.d/sa02m-cloud`; GET status
  стабильно отдаёт `service_active`.
  - **файлы:** `cgi-bin/cloud.cgi`, `usr/local/sbin/sa02m-cloud-web-trigger.sh`,
    `etc/sudoers.d/sa02m-cloud`, `scripts/05-cloud-agent.sh`,
    `scripts/update-www-only.sh`
- **Блок «Облако»: короткие подписи + вкл/выкл агента.** Соединение при
  pairing — «Ожидание»; «Серийный №» вместо длинного; ID устройства убран;
  кнопки «Отключить/Включить агент» останавливают frpc+agent и
  `disable` юнит (без запросов в интернет).
  - **файлы:** `index.html`, `static/js/cloud.js`, `cgi-bin/cloud.cgi`,
    `usr/local/sbin/sa02m-cloud-web-trigger.sh`
- **SPA deep-link для кнопки «настройки» из облака** — `#system`/`#network`
  (или `?tab=`) выбирают вкладку при загрузке; фрагмент не уходит на сервер
  и переживает облачный прокси.
  - **файлы:** `www/network_config/static/js/app.js`, `static/js/app/init.js`

## 1.0.5.4 - Канонические сигнатуры модулей MR-02m (счётчик-впереди) везде (июл 2026)

### Исправления
- **Правильное отображение сигнатур модулей MR-02m.** Раньше в блоке «Интерфейсы
  RS-485», на странице MQTT и в шаблонах имена показывались в форме буквы-впереди
  (`AO6AI6`, `DO4DI6`), рассинхронно между мостом и флешером. Теперь везде —
  **каноническая форма счётчик-впереди** (`6AI6AO`, `4DO6DI`, `16DO`, `12AO`,
  `6AI2AO`, `4TO6DI` …), как в самой прошивке MR-02m (`Core/Inc/main.h` + её
  error-строки — авторитетный источник). Приведены к единому виду: мост
  `MR02M_TYPE_NAMES`, флешер `MP02_TYPE_NAMES`, таблица `mqtt.js`, 9 шаблонов
  устройств, документация.
- **Логика распознавания устройств не изменена** — толерантные матчеры сигнатур
  (`SIGNATURE_HINTS`, `inferModuleTypeFromName`, `code_from_signature`)
  по-прежнему принимают и старые (буквы-впереди), и новые формы, поэтому уже
  развёрнутые устройства опознаются как раньше. Изменены только отображаемые
  строки; коды-константы (`MP02_AO6AI6` и т.п.) — без изменений.

## 1.0.5.3 - Модули RS-485 в блоке «активность» без помех мастеру опроса (июл 2026)

### Дашборд
- **Блок «Интерфейсы RS-485 — активность»: TX и RX в одну строку**, а ниже —
  **опрашиваемые модули по каждому COM-порту**. Наши модули (MR-02m) показываются
  моделью-чипом (`AO6AI6`, `DO4DI6`, …): онлайн — cyan, оффлайн — красный. Модули с
  чужой сигнатурой (частотники, сторонний Modbus) — счётчиком «сторонних: N, онлайн M».
- **Честный статус источника.** Если данные из живого источника (MQTT-мост) — цвет
  живой; если из **последнего скана** (когда порт держит CODESYS/MPLC4) — чип **серый**
  с пометкой «по последнему сканированию», без ложного зелёного/красного. Контраст
  всех новых пар — WCAG AA (5.4–6.3:1, обе темы).

### Как это получено — не мешая мастеру опроса
- Линии RS-485 постоянно держит мастер (CODESYS / MPLC4 / MQTT-мост), поэтому UI
  **никогда не открывает порт**. Введён **bus-free конвейер провайдеров ростера**:
  - **MQTT-мост** (`sa02m-modbus-mqtt`) пишет `/run/sa02m-modbus-mqtt/_roster.json` с
    реальным online/offline из своей машины состояний — живой источник.
  - **Флешер** сохраняет результат последнего скана в `/var/lib/sa02m-flasher/last_scan/`
    (наши сигнатуры через `module_profiles`) — универсальный ростер для CODESYS/MPLC4.
  - **Агрегатор** (`sa02m-rs485-roster`, systemd-таймер 8 с) сливает источники
    (живой приоритетнее скана) в `/run/sa02m-rs485-roster.json`; `status.cgi?part=rs485`
    добавляет поле `modules` (аддитивно, читает только кэш).
- Живой online/offline для CODESYS/MPLC4 (через SNMP/OPC-UA) — отдельный follow-up.
- Проверено на устройстве: мост→агрегатор→status.cgi отдают реальные модули COM4
  (`AO6AI6` addr6, `DO4DI6` addr8), шину никто не открывает.

## 1.0.5.2 - Ускорение CTL-list, аудит-правки, защита main, shellcheck/headless в реестре (июл 2026)

### Производительность
- **`sa02m-web-service-ctl.sh list` — батч `systemctl` вместо по-юнитных вызовов.**
  `cmd_list` опрашивал каждую службу несколькими вызовами `systemctl`
  (`ActiveState`/`LoadState` через `show`, отдельный `is-enabled`) — для 7 служб
  ~28 форков `systemctl`. Теперь после резолва юнитов состояние собирается двумя
  батч-вызовами (`systemctl show -p Id,ActiveState,LoadState <все юниты>` и
  `systemctl is-enabled <все юниты>`) — ~9 форков. На стенде: **~3.9 → ~3.0 с**,
  вывод JSON **побайтово идентичен** прежнему (проверено на устройстве по всем
  состояниям: enabled/disabled/masked/static/enabled-runtime/codesys-init.d).
  При пустом ответе батча — откат на прежний по-юнитный путь. Это удешевляет
  ПОЛНЫЙ путь блока «Службы» (быстрый `fast=1` этот вызов и так пропускает).

### Инструменты и качество (dev-only, на устройство не влияет)
- **Ветка `main` защищена** — обязательный status-check на CI-job `quality`
  плюс `enforce_admins`: PR с красным CI или без прогона больше нельзя влить,
  независимо от модели/ревьюера (устранён разрыв «рецепт есть, но не применён»).
- **`shellcheck` (severity=error) в quality-реестре** — над всеми Bash CGI,
  общими библиотеками, device-скриптами и установщиком (quoting/инъекции —
  топ-класс дефектов). Стиль/предупреждения намеренно не гейтятся. Если
  `shellcheck` не установлен (Windows-разработка) — строка пропускается; в
  Linux/CI выполняется. Логика вынесена в `.ai-dev/quality/checks/shellcheck.sh`.
- **`headless-smoke` в реестре** — заведён существующий характеризационный
  харнесс (`scripts/dev/characterize-ui.mjs --compare baseline`) как строка
  реестра; без playwright/пароля пропускается (on-demand real-layer проверка).
- **Общий `json_escape`** — вынесен в `www/network_config/cgi-bin/lib_web_json.sh`
  и подключён в `status.cgi` и `mqtt_config.cgi` (устранён дубль; копия в
  `etc/sa02m-web-service-ctl.sh` помечена как обязанная синхронизироваться —
  она деплоится в другой каталог).
- **Защита от рассинхрона версии в README** — бейдж версии теперь синкается и
  проверяется `scripts/sync-app-version.py`; шапка CHANGELOG сделана
  версия-независимой (версия живёт только в заголовках разделов — один дом).

## 1.0.5.1 - Быстрая загрузка блоков «Службы» и «RS-485», корректная ОС Armbian (июл 2026)

### Производительность
- **«Службы» показывают список сразу, статусы уточняются следом.** Главный
  тормоз блока — единственный вызов `sudo sa02m-web-service-ctl.sh list` в
  `status.cgi` (замерено на устройстве: **~3.5 с**). Добавлен опциональный
  режим `status.cgi?part=services&fast=1`, который пропускает этот вызов:
  список служб появляется раньше, а полный опрос (фаза 6.5 с) заполняет
  статусы. Службы, чей статус этот CTL list уточняет (CODESYS, mosquitto,
  MQTT-мост, MPLC4, Node-RED и др.), в быстром ответе показываются со значком
  «загрузка» (…), а не возможным неверным статусом — например, CODESYS работает
  как `codesyscontrol.bin`, которого дешёвая проверка `pgrep` не видит и без
  CTL посчитала бы «неактивным». Полный опрос заменяет «…» реальным состоянием
  через ~2 с. При тёплом кэше быстрый ответ — доли секунды; на «холодном» первом
  заходе он всё равно короче полного (без 3.5-с CTL list). Форма JSON не
  изменилась; у быстрого варианта отдельный кэш (`services_fast.json`, TTL 10 с)
  — 45-секундный полный кэш не портится. Старый закэшированный бандл `fast=1` не
  шлёт и получает прежний полный ответ.
- **Сборка «Служб» больше не устраивает «шторм» из `pgrep`.** Проверки
  состояния и аптайма служб форкали `pgrep` 30+ раз за один запрос (одни и те
  же процессы по нескольку паттернов) — замерено **32 форка ≈ 7 с** на
  загруженном ARM. Теперь в начале сборки снимается **один** снимок `ps`, а
  паттерны сопоставляются внутри shell. Результат на устройстве: **32 форка
  `pgrep` → 0** (один `ps`), холодная сборка **fast ~7 → ~3.4 с, full ~12 →
  ~7.9 с**; статусы и аптаймы всех служб идентичны прежним (проверено сравнением
  с базлайном). Если `ps` недоступен — откат на прежний `pgrep` (без изменения
  поведения).
- **«Интерфейсы RS-485 — активность» появляются раньше «Служб», не задерживая
  «Сеть».** Фаза первого опроса RS-485 сдвинута с 10.5 с на 3.6 с (одноразовый
  быстрый запрос списка служб — на 4 с). Порог 3.6 с ≥ фазы «Сети» (3.5 с), так
  что «Сеть» по-прежнему рисуется первой, и < 4 с, так что RS-485 — раньше
  списка служб. Зазор тяжёлой очереди 2.2 с сохранён; период опроса RS-485 —
  прежние 12 с.

### Исправления
- **Блок «Система» показывает Armbian, а не Debian.** `gather_system_metrics`
  читал `/etc/debian_version` первым — на Armbian там устаревший маркер базы
  (`trixie/sid`), из-за чего в UI отображалось «Debian trixie/sid». Теперь
  сначала читается `/etc/armbian-release` (поле `VERSION`) → «Armbian 26.5.1»;
  прежняя цепочка (`debian_version`, `os-release`) осталась запасной. Файл
  разбирается, а не `source`-ится (безопасность).

## 1.0.5.0 - Стабильность авторизации RS-485, ускорение HW-блока, portable-python gate (июл 2026)

### Безопасность и авторизация
- **Исправлена авторизация демона RS-485 (тост «Порты: HTTP 401»).** Успешный
  вход выдаёт случайный per-session токен; CGI-слой (`lib_web_auth.sh`) кладёт
  файл сессии с именем `sha256(token)`, содержимым `<expiry> <user>`, в
  setgid-каталоге `/run/sa02m-web-sessions` (файлы 640, группа www-data). Демон
  `sa02m-flasher` (`auth.py`) оставался на старой схеме — сравнивал cookie с
  константой `session_token=cyntron_session` (`check_session`) — и отклонял
  любую валидную веб-сессию → `/api/flasher/*` всегда 401. Теперь работают обе
  половины: демон читает то же серверное хранилище через
  `auth.py::check_session_store` (`sha256(token)` → файл → срок из содержимого,
  read-only), с новым ключом `SESSION_DIR` в `/etc/sa02m_flasher.conf` и
  tmpfiles-каталогом сессий. Токен не виден как имя файла (security).
- **Истёкшая сессия → страница входа.** Вместо тостов «HTTP 401: unauthorized»
  от отдельных виджетов (напр. «Порты») при 401 пользователя перекидывает на
  форму авторизации (централизованно, обёртка `fetch`). Одиночные транзиентные
  401 (краткая гонка в хранилище сессий) не разлогинивают: 401 перепроверяется
  лёгким запросом к `auth_check.cgi` (не к кэшированному `status.cgi`) — редирект
  только при подтверждённой пропаже сессии, иначе исходный GET тихо повторяется.
- **Обновление сессии — троттлинг и атомарность.** Продление срока веб-сессии
  выполняется атомарно и с троттлингом — устранены редкие ложные 401 от
  смешанного/гоночного доступа к хранилищу сессий при обновлении страницы.

### Производительность
- **HW-блок «Дискретный выход, USB-питание и индикация» грузится рано.**
  `status.cgi?part=hardware` перенесён из тяжёлой очереди опроса в лёгкую
  (ранняя фаза 500 мс): дешёвое чтение (~0.4 с, TTL-кэш, без живого I2C)
  больше не ждёт 2.2-с интервал тяжёлой очереди. Блок заполняется за ~3 с
  вместо ~18 с; период опроса 6 с (был 12 с) — нагрузка на I2C не растёт.
  Проверено на устройстве.

### Инструменты и качество (dev-only)
- **version-consistency gate выбирает рабочий python.** Строка реестра качества
  (`.ai-dev/quality/tools.json`) пробует `python3` → `python` → `py` и запускает
  первый рабочий интерпретатор. На Linux/CI поведение не меняется (`python3`);
  на Windows-машине разработчика, где `python3` — нерабочая заглушка Microsoft
  Store, гейт больше не падает ложно. Fail-closed: без рабочего интерпретатора
  гейт ПАДАЕТ. На веб-интерфейс и развёрнутые устройства не влияет.

### Установщик
- **Поддержка имён интерфейсов `end0`/`end1`.** `scripts/02-network.sh` больше
  не завязан жёстко на `eth0`/`eth1`: он определяет фактическое имя интерфейса
  (`first_existing_iface`, как в веб-UI), пишет конфиг под него
  (`interfaces.d/<iface>.conf`) и на плате с предсказуемыми именами не удаляет
  её `.link`-файлы. Повторный прогон установщика без `--ip` НЕ трогает живой
  интерфейс (не делает flush) — установка/обновление на плате с `end0` больше
  не рвёт связь. На платах с `eth0` поведение не изменилось.
- **Права каталога сессий — прошивальщик не отдаёт 401 после установки.**
  Установщик создавал `/run/sa02m-web-sessions` с правами `0700`, из-за чего
  демон `sa02m-flasher` (в группе www-data) не мог войти в каталог и прочитать
  сессию → `/api/flasher/*` отвечал 401. Установщик теперь создаёт каталог с
  `2750` (setgid, группа www-data — демону доступно), а `lib_web_auth.sh`
  доводит права на каждом входе (самолечение существующего каталога).

## 1.0.4.1 - UI/UX: KPI-сводка, иконки карточек, контраст WCAG AA (июл 2026)

### Дашборд «Сведения»
- **KPI-ряд** над сеткой виджетов: 4 плитки-сводки — «Службы активны X/Y», «Ethernet-линки X/Y», «Линии RS-485 активны X/Y», «Предупреждения N» (CPU ≥80 %, t° ≥80 °C, ОЗУ ≥90 %, диск ≥90 %). Значения окрашиваются по состоянию (зелёный/жёлтый/красный), плитка предупреждений подсвечивается при N>0, tooltip перечисляет причины. **По требованию оператора ряд позже скрыт** (`display:none`, малоинформативен) — разметка и JS сохранены, включается одним атрибутом.
- **Иконки-чипы** в заголовках карточек (Система, CPU, Нагрузка, Температура, Uptime, ОЗУ, Диск, Службы, USB, microSD, RS-485) — цветные скруглённые контейнеры в стиле референса.
- **Точки-индикаторы** в pill «Линк / Нет линка» и бейджах служб («• Активен»).

### Читаемость и контраст (проверено по WCAG 2.1)
- Тёмная тема: вторичный текст `#8e8e93` → `#a5a5ac` — контраст на карточке 4.7:1 → 6.3:1 (AA).
- Все новые пары «иконка/фон чипа» и «значение/фон» ≥4.6:1 (AA), большинство ≥6.6:1 (AAA); проверены обе темы.

### Навигация
- Активный пункт меню — заливка акцентным градиентом с тёмным текстом (контраст 8.9:1/5.0:1 на краях градиента), как в референсном дашборде.

### Файлы
- **index.html:** KPI-ряд, иконки-чипы карточек.
- **main.css:** токены `--chip-*`, `--nav-active-*`, стили `.kpi-*`, `.w-ico*`, точки состояния.
- **app.js:** `kpiSet*()`, `kpiWarningsFromPriority()`; хуки в `renderServicesDynamic`, `applyNetworkStatus`, `renderRs485`, `applyPriorityStatus`.
- **i18n.js:** переводы новых подписей.

### Дашборд — исправления и HW-управление
- **Виджет «Ethernet № 1»** снова показывает актуальный IP. `status.cgi` жёстко
  читал `eth0`/`eth1`; на платах с предсказуемыми именами `end0`/`end1`
  (не перепрошитых на 1.0.4.x-образ) `eth0_ip` приходил пустым и в виджете был
  «—». Добавлен `first_existing_iface()` — статистика/IP/режим берутся с того
  из `eth0`/`end0` (и `eth1`/`end1`), что существует; ключи JSON не изменились.
- **Блок «Дискретный выход, USB-питание и индикация»:** пары кнопок Выкл/Вкл
  (Тихо/Звук) для DO, пищалки и аварийного LED заменены на **одиночные
  toggle-кнопки** — нажатие включает канал (кнопка заливается голубым, как
  активный пункт меню слева), повторное нажатие выключает. Кнопка «Сброс»
  питания USB на время сброса (10 с) горит тем же голубым.
- **Иконки виджетов** дашборда приведены к единой голубой (cyan) гамме, как у
  «Системы» (были оранжевые/зелёные у температуры, ОЗУ, диска, USB, microSD,
  RS-485).
- **Убраны точки-кругляшки перед статусами** (бейджи «Сервис активен/остановлен»,
  «Работает», «Остановлен», pill «Линк/Нет линка», бейджи служб) — статус читается
  без ведущей точки. Отдельные индикаторы (статусная колонка портов, точки COM в
  сайдбаре, точка активности RS-485) не тронуты.
- **Таблица «Устройства на шине» (MQTT):** заголовки были по центру, значения —
  слева; заголовки выровнены влево, колонки совпадают со значениями.

### Рефакторинг (F10 — декомпозиция god-файла `app.js`)
- **`app.js` (3326 стр.) разбит на ядро (389 стр.) + 7 модулей `static/js/app/*.js`**
  по ответственностям (`status`, `hw`, `rs485`, `forms`, `services`, `misc`,
  `init`). Обычные классические скрипты в общей глобальной области (ES-модули не
  вводятся), порядок загрузки в `index.html` = исходный порядок исполнения.
  Поведение-сохраняюще: подтверждено побайтовой полнотой (объединение файлов
  идентично исходному `app.js`) и характеризационным оракулом. `flasher.js`
  **не тронут** — единый связный IIFE вокруг общего `state`, безопасно не
  разбивается на глобальные скрипты (отложено, см. `.ai-dev/backlog.md`).
- **Характеризационный харнесс `scripts/dev/`** (dev-only, не деплоится):
  headless-обход всех вкладок×тем×вариантов с гейтом по инвентарю глобалей,
  ошибкам страницы и структуре DOM; режим `--target device` — проверка на
  реальной плате. Раскол проверен локально и на устройстве.
- **Quality:** `js-syntax` (`.ai-dev/quality/tools.json`) расширен на
  `static/js/app/*.js`.

## 1.0.4.0 - Debian 11 / WB-ядро, MQTT paho, виджеты и питание USB (июл 2026)

### Платформа
- **Debian 11 + ядро Wiren Board** `5.10.35-sa02m+`: миграция базового образа, обновление зависимостей.
- **paho-mqtt**: установка python-библиотеки в образ; guard'ы от «тихого» падения MQTT-мостов при отсутствии зависимости.
- Совместимость с **Python 3.9** (устранение PEP-604 `X | Y`-аннотаций в скриптах устройства).

### Исправления
- **codesyscontrol.service**: устранён uptime <1 мин (demo-mode + отсутствие отслеживания PID).
- **Веб-виджеты**: корректный вывод IP «Ethernet № 1», состояния USB-модема и формата виджета «Система».
- **Питание USB (VBUS)**: включение по умолчанию через выделенный `sa02m-usb-vbus.service`.
- Бэкенд: правки `status.cgi`, `apply.cgi`, `config.cgi`, `lib_rtc.sh`, `variant.cgi`, `ssh_debug.cgi`, `mqtt_status.cgi`.

## 1.0.3.35 - Kernel switch (RT/SMP), CPU profiles, flasher hardening (июн 2026)

### Прошивка MR-02m — защита от прерывания
- **sa02m-flasher:** `GET /status`, `any_active_job()`, `irreversible` на job; блок `/ports/release|restore` и `/cancel` после необратимой записи; callback `on_irreversible` в `FlashCancelGate`.
- **flasher.js:** reconnect к активной задаче после F5 (`sessionStorage` + `/status`); `beforeunload`; блок release/конфигурации при busy.
- **sa02m-web-service-ctl.sh:** `flasher_busy` через `GET /status` демона (не flock на lock-файлах) — блок Start MPLC4/MQTT мост только при реальной scan/flash.
- **app.js:** кнопка «Пуск» MPLC4/MQTT мост disabled при `flasher_busy`.

### Службы — единый статус и async Stop/Start
- **services_ctrl.cgi:** POST start/stop — немедленный `pending`, ctl в фоне; GET `?result=1`.
- **sa02m-web-service-ctl.sh:** `sc_run_slow` (45s) для SysV (mplc4, codesys); init.d/update-rc.d; CODESYS runtime в list; `flasher_busy` guard.
- **status.cgi:** статусы служб из `sa02m-web-service-ctl.sh list` (dashboard = Управление).
- **nginx:** `fastcgi_read_timeout 120s` для `services_ctrl.cgi`.
- **app.js:** poll до смены состояния; исправлен `!== wantStart`; подписи mqtt-bridge → «MQTT мост», mqtt-telemetry → «MQTT телеметрия».

### MQTT / обновления / UI
- **mqtt_status.cgi:** статус моста с учётом ctl `user_disabled` (как dashboard).
- **sa02m-web-update-check.sh + app.js:** semver — «Доступно обновление» только если remote > deployed.
- **index.html / main.css:** блок «Ядро и частота CPU»; тип устройства — select fit-content + Apply в одной строке; Ethernet Static/DHCP.

### Переключение ядра RT ↔ SMP (веб)
- **etc/sa02m-kernel-select.sh:** status/set/init; swap `zImage` на FAT `/dev/mmcblk2p1` из `/usr/local/share/sa02m/kernel/zImage.{smp,rt}`; `/etc/sa02m_kernel.conf`.
- **tools/buildroot/sa02m-kernel-deploy.sh:** деплой эталонных zImage и modules; `manifest.json`.
- **tools/buildroot/prepare-rt-docker-kernel.sh:** команда `build-kernel-smp` (SMP + Docker netfilter, без PREEMPT_RT) — сборка SMP-образа отложена на VM.
- **kernel_ctrl.cgi** + плитка «Ядро Linux» в Управление; reboot через `doReboot()`.
- **sa02m-pre-start.sh:** log mismatch desired vs running после reboot.

### Частота CPU (только SMP, не RT)
- **etc/sa02m-cpu-profile.sh:** профили performance/high/medium/low/adaptive; persist `/etc/sa02m_cpu.conf`; **sa02m-cpu-profile.service** на boot.
- **cpu_profile.cgi** + плитка «Частота CPU» (скрыта на RT-ядре).
- **status.cgi:** `kernel_is_rt`, `cpu_profile_ui_available`, `cpu_profile`, `cpu_governor`.

### Эталонные образы ядра (локально)
- **tools/buildroot/output/images/manifest.json:** MD5/size для `zImage.smp` и `zImage.rt` (6.1.0-rc6 SMP / 6.1.0-rc6-rt4), скопированы с устройства `/usr/local/share/sa02m/kernel/`.
- **prepare-rt-docker-kernel.sh:** fix `build-kernel-smp` (non-interactive Kconfig, без RT-патча, verify по `$LINUX_DIR/.config`).

### Настройка модулей MR-02m — AI sensor / port lease (июн 2026)
- **sa02m-flasher/service.py:** `device_config/*` через `port_lease` (освобождение COM от MQTT/MPLC на время Modbus-сессии, как scan/flash).
- **mplc_lease.py:** stop MQTT-моста — `systemctl stop` + `pkill modbus_mqtt_bridge`; детект процесса через `pgrep`.
- **flasher.js:** pending/inflight guard для типа AI-датчика (`_aiSensorPending`, `mergeAiChannelFromPoll`) — фоновый panel-опрос не откатывает выбор; compare-before-write для sensor/cal/filters; cache-bust `flasher.js?v=1.0.3.35.5`.
- **mqtt_config.cgi:** restart моста через `sa02m-web-service-ctl.sh start mqtt-bridge` (не только `systemctl restart` disabled unit).

### Окно настройки модуля — фоновый опрос 1 Гц (июн 2026)
- **flasher.js:** `setInterval` panel-опрос каждую 1 с (`startConfigPolling`/`configPollTick`); кнопка «Закрыть» всегда активна; `patchConfigLiveReadouts` при редактировании полей; исправлен deadlock (`_bgPollPromise`/`awaitConfigPortIdle` в `configApi`); освобождение MQTT до первого snapshot; cache-bust `flasher.js?v=1.0.3.35.9`.
- **mplc_lease.py:** `wait_port_poll_free()` после stop опросчиков; `port_lease(preserve_released=True)` — MQTT не перезапускается в сессии настройки.
- **service.py:** `ports/release` → `ok:true` при успешном release MQTT без busy PID; `device_config` с `preserve_released=True`.

> Подробности: docs/bugs/BUGLOG.md (записи 2026-06-25 09:42–10:30).

> Подробности AI sensor: docs/bugs/BUGLOG.md (записи 2026-06-24 14:36, 14:48).

## 1.0.3.34 - RT kernel, Docker, web services UI (июн 2026)

### RT-ядро и Docker на устройстве
- **tools/buildroot/prepare-rt-docker-kernel.sh:** patch-first RT (`patch-6.1-rc6-rt4`), `apply_sa02m_boot_kconfig` (sunxi/eMMC/eth), `apply_docker_netfilter_kconfig` (NAT/conntrack/BPF/raw), verify-хуки; fix `pipefail` на `olddefconfig`.
- **tools/buildroot/README.md:** сборка на VM, деплой zImage/modules, откат SMP.
- На SA-02m: ядро `6.1.0-rc6-rt4` PREEMPT_RT, `docker.io`, `hello-world` OK; `iptables-legacy`, `/etc/docker/daemon.json` (ipv6 off).

### Web UI — Docker в «Службы»
- **status.cgi:** Docker в `optional_services`; `fast_service_state` по `dockerd` (не `docker`).
- **sa02m-web-service-ctl.sh:** start/stop `docker.service` из «Управление → Службы» (как MPLC4).
- **app.js:** label Docker в управлении службами.

> Подробности инцидентов: docs/bugs/BUGLOG.md (записи 2026-06-23, ветка 1.0.3.34).

## 1.0.3.32 - CPU load, dashboard polling, MQTT AI types (июн 2026)

### Reset reason (MR-02m diag, июн 2026)
- **modbus_mqtt_bridge.py / device_config.py:** таблицы причин сброса приведены к `decode_reset_csr` (Input 65508); код **5** → POR/PDR, не WWDG.
- Декодирование reset reason: младший байт регистра (`& 0xFF`).

### MQTT system vars / uptime (июн 2026)
- **modbus_mqtt_bridge.py:** отдельный `_poll_uptime` каждые 5 с; `poll_slow_if_due` выполняется при IO backoff.
- **mqtt.js:** якорь uptime, 1 с tick и экстраполяция в live-ячейке; ingest monitor topics при batch poll.

### Web version (июн 2026)
- **VERSION**, `APP_VERSION`, все `?v=` в `index.html` / `login.html` — ровно **1.0.3.32** (без `.4` / `-1` суффиксов); `scripts/sync-app-version.py` синхронизирует все cache-bust в HTML.

> После деплоя исправлений смотрите docs/bugs/BUGLOG.md с кратким описанием багов.

### Dashboard / status.cgi (снижение нагрузки CPU)
- **Rolling scheduler:** очередь serial fetch (max 1 CGI in-flight), split LIGHT (6 s) / HEAVY (12 s), min gap 350 ms / heavy gap 2200 ms; priority 6 s, rs485 phase 10500 ms; bootstrap/login без burst prefetch.
- **RS-485 cache:** server-side TTL для part=rs485; routine poll без 
o_cache=1; интервал опроса 8-12 s.
- **cpu_usage sample cache:** Option C - delta по /tmp без sleep 100 ms на каждый priority tick.
- **Исправления UI:** пустые виджеты (progressive part=*), blocks config (
ull до загрузки), poll alert (per-part failures, benign abort), status.cgi chmod 755 / HTTP 403.
- **Hardware widgets:** GPIO/HW fetch даже при hardware=0 (TTL cache backend).

### MQTT / Modbus bridge
- **Миграция legacy AI sensor codes** в YAML и modbus_mqtt_bridge.py (i_sensor_schema: 2, 0..42); mqtt.js нормализует legacy при load/live poll.

### Flasher
- **AI type race fix:** сериализация device_config vs panel poll, edit-guard, per-port lock, refresh после apply.

### Версия web UI
- VERSION, cache-bust query strings синхронизированы с веткой **1.0.3.32**.

---

## 1.0.3.31 — Dashboard, RS-485, MQTT, HW (июнь 2026)

> После каждого исправления бага — запись в `docs/bugs/BUGLOG.md` и краткое описание здесь.

### Dashboard (вкладка «Сведения»)
- **Прогрессивная загрузка:** накопители, система, Ethernet, load avg, службы и HW опрашиваются параллельно (`part=storage|system|network|…`); каждый виджет обновляется по приходу своего ответа, без ожидания монолитного `part=main`.
- **Стабильная вёрстка:** skeleton/плейсхолдеры для Ethernet, RS-485, служб, load avg, swap, disk I/O — без «подпрыгивания» виджетов после загрузки данных.
- **Опрос status.cgi:** единый координатор (`initStatusPolling` / `teardownStatusPolling`), отмена in-flight fetch, rate-limit, перезапуск после BFCache; баннер при серии таймаутов.
- **Ethernet № 1/2:** префикс «Статический» / «Static» или «DHCP:» перед IP; RX/TX с двумя знаками в МБ (`fmtTrafficBytes`), обновление без «замирания».
- **Диск eMMC:** I/O read/write через findmnt → `mmcblk*` (не `/dev/root`); накопленные байты с загрузки.
- **Uptime:** скрыты нулевые дни («18ч 20м» вместо «0д 18ч 20м»).
- **Кнопка «Выход»:** hover как у переключателей языка/темы.

### RS-485
- Включён блок `SA02M_STATUS_ENABLE_RS485=1`; helper `sa02m-rs485-stats.sh` (sudo) для чтения `/proc/tty/driver/serial`.
- Подписи `RS-485-N (COMN+1)`, порядок 0-based; индикатор по TX/RX и delta FE/PE/OE (не lifetime OE).
- Убран stale JSON-кэш `rs485.json` — прямой `build_rs485_json`, опрос каждые 4 с.
- Modbus-мост: exclusive open порта, flush RX/TX при старте.
- Убрана flash-подсветка карточек и cyan TX/RX при изменении счётчиков; hover границ карточек сохранён.

### HW (дискретные выходы / USB)
- При `SA02M_STATUS_ENABLE_HARDWARE=0` — TTL-кэш метрик I2C/GPIO (`hw_metrics.snapshot`), без ложного «каналы не заданы».
- Кнопка **«Сброс» USB-питания** (async, ~10 с), блокировка повторного сброса; i18n для сообщений.
- **Исправлен сброс USB-питания:** gpioset держит линию 10 с в OFF и восстанавливает ON; статус UI совпадает с реальным состоянием (`lib_hw.sh`, `app.js`).

### MQTT (Modbus→MQTT)
- **Исправлено сохранение конфига:** `mqtt_config.cgi` снова исполняемый (755); при 403/CGI-сбое UI показывает понятную ошибку вместо «неизвестная»; toast при неудачной загрузке конфига.
- Таблица устройств: колонки **«Вх./вых.»** (физические каналы) и **«Каналы»** (число контролов с активным опросом, включая sys).
- Исправлен подсчёт каналов MR-02m (без sys в I/O); типы AI: fallback 0, edit-guard/pending при save и live-poll; live «Системные» после раскрытия аккордеона.
- Смена языка — мгновенный refresh динамических подписей (`refreshPriorityStatusI18n`, `refreshRs485I18n`, `mqttRefreshI18n`).

### i18n
- Динамические строки дашборда и MQTT через `uiT()`; обновление без ожидания следующего опроса CGI.

### Установка / деплой
- `scripts/03-webserver.sh`, `scripts/update-www-only.sh`: установка `sa02m-rs485-stats.sh`, sudoers для www-data.


### Веб UI: MQTT и прошивка (дополнение)
- **MQTT:** убраны маркеры «●» у подписей статуса (подключение, мост, устройства).
- **MQTT — таблица устройств:** колонка **«Топик»** (`/devices/{id}/#`), клик — копирование в буфер; toast «Топик скопирован».
- **MQTT — таблица устройств:** выбор строки кликом (toggle), подсветка выбранной строки (`mqtt.js`, `main.css`).
- **MQTT — таблица устройств:** заголовки колонок выровнены по центру.
- **MQTT — DI счётчики:** опрос di_N_count каждый цикл poll (Input Reg 77+2×(N−1), uint32 lo-hi); meta/title в мосте; nsureMr02mChannels() перед сохранением и отрисовкой MR-02m.
- **Toast MQTT:** уведомления перенесены в **правый верхний** угол (`main.css`).
- **Обновление прошивки (flasher):** понятные сообщения об ошибках сети/манифеста; вместо «Манифест 502» — **«Нет доступа к интернету»** (`firmware_repo.py`, `flasher.js`, i18n).


### Прошивки RS-485 и настройка модулей (дополнение, июнь 2026)

- **Кнопки прошивок:** «Скачать» / «Выбрать» / «Очистить»; POST /firmware/clear и FirmwareRepo.clear_cache() — удаление локальных образов, манифест сохраняется.
- **Очистить (backend/UI):** POST `/firmware/clear` возвращает полный status и entries; `list_entries()` синхронизирует `downloaded` с диском; UI сбрасывает выбор и корректно убирает строки «скачано» после очистки.
- **Загрузка .fw:** перезапись файла с тем же именем вместо filename.2.fw; UI поднимает обновлённую запись вверх списка; авто-выбор после скачивания/загрузки.
- **Список прошивок:** в таблице «Доступные прошивки» только скачанные в кеш образы (manifest + upload); записи манифеста без файла скрыты; «Скачать» — refresh манифеста и загрузка latest stable в кеш, затем обновление списка.
- **i18n:** описания прошивок в списке через `t()`; `flasherRerenderFirmware` при смене языка; убрана пометка «stable» из текстов каналов.
- **Окно настройки модуля:** вкладки сразу из сигнатуры сканирования (buildConfigSnapshotStubFromDevice); на «Сведения» плитки МК обновляются из panel-опроса (merge mcu).

### MR-02m: типы AI и Modbus-коды 0–42 (прошивка ≥1.0.9.1)
- Синхронизация кодов типа датчика в прошивальщике, MQTT-мосте и вкладке MQTT с `MR-02m/README.md` / `module_profiles.py` `AI_SENSOR_CHOICES` (0–42, не enum `ai_sensor_t`).
- **50П** (Pt50 α=0.00391, R₀=50 Ω): код **12** (2-пров.), **25** (3-пров.); **50М** (α=0.00428): **15** / **28** — по аналогии с 100П/100М (RTD bucket, 3-wire множества 21–33, масштаб °C ×0.1).
- Справочные пределы калибровки: 50П/100П/1000П −200…850 °C; 50М/100М/1000М −180…200 °C (из `table_rtd_alpha.h`); Pt50/Pt100 α385 −200…300 °C.
- **Миграция:** после обновления MR-02m ≥1.0.9.1 перепроверьте коды в SCADA/конфиге каналов — порядок NTC/RTD/U/I/TXA изменён; старые значения enum не совпадают с новыми Modbus selection codes.

---

## 1.0.3.29 — i18n RU/EN, время/RTC, сеть и прошиватель (июнь 2026)

### Локализация и интерфейс
- **RU/EN:** модуль `i18n.js`, атрибуты `data-i18n` в навигации и контенте; кнопка смены языка в шапке; подписи темы и пользователя локализуются.
- **Тема:** переключатель светлая/тёмная — кнопка в topbar (вместо внешнего SVG-object).
- Заголовок **«Сервер автоматизации СА-02м»** и отображение версии: выравнивание и интервал между названием и `v…`.
- Тосты, сервисы, заголовки вкладок Gateway и общие строки UI переведены через i18n.

### Вкладка «Время»
- Заголовок блока часового пояса уточнён; убрана подсказка про Москву.
- **Синхронизация RTC:** запись системного времени в DS3231/PCF8563 по I2C (`sync_rtc_from_system`); `apply.cgi`, `sa02m-rtc-sync`, загрузка времени в `sa02m-pre-start`; установка `sa02m-lib-rtc.sh` через `01-system.sh`.
- **«Время с RTC»:** общий `lib_rtc.sh` для `config.cgi` / `status.cgi` — чтение DS3231/PCF8563 по I2C при отсутствии `/dev/rtc1` в ядре; исправлено отображение «—».

### Сеть
- Блоки **Ethernet (eth0/eth1)** шире на десктопе; кнопка **«Применить»** выровнена вправо в форме интерфейса.

### Устройства RS-485 (прошиватель)
- Таблица после скана сортируется по **Modbus-адресу** по возрастанию.
- Описания прошивок и единицы (kB); адаптивная вёрстка кнопок прошивки на узких экранах.

### Инструменты
- `tools/www/check_i18n_missing.py` — проверка пропущенных ключей i18n.


## 1.0.3.28 — Dashboard, шлюз RS-485, прошиватель MR-02m (июнь 2026)

### Веб-интерфейс (Dashboard и навигация)
- Блок **HW outputs** перенесён выше **RS-485**; оба виджета занимают верхний ряд сетки (dash-span-top4, 4 колонки).
- Убраны подписи «Состояние:» у каналов HW; на виджетах дашборда — синяя подсветка при наведении.
- Шапка: единая строка «Сервер автоматизации СА-02м» + версия; клик по логотипу — «Общая информация»; убраны заголовки секций в боковом меню; иконка «Шлюз RS-485» обновлена.
- Синхронизация версии UI: www/network_config/VERSION, scripts/sync-app-version.py, cache-bust query-параметры.

### RS-485 на Dashboard
- Убран текст «○ свободен» / «● активен»; статус — **4 состояния** индикатора (серый / зелёный / оранжевый / красный) с подсказкой в 	itle.

### Шлюз RS-485 (Gateway)
- Панели COM одинаковой ширины (gw-device-stack); убраны пояснения режимов (gw-mode-hint); таблица портов с классом gw-ports-table и zebra-строками.
- Повторный клик по пункту «Шлюз RS-485» при открытой вкладке **сворачивает** подменю COM (gatewayNavClick).
- Убран лишний текст/упоминание COM5 в UI (профиль 1-eth: 4 порта).

### Прошиватель MR-02m (sa02m-flasher + UI)
- Маршрут прошивки по сигнатуре устройства (MR/MP .fw 115200 N1 vs WB .wbfw 19200 N2); multi-select и пакетная прошивка; UX манифеста («Скачать прошивки», список файлов, сообщения при DNS/offline).
- Быстрый prep→scan: пропуск stop/restart MPLC, если порт свободен по `fuser` (mplc_lease.is_port_poll_free).
- Политика кеша репозитория: «Проверить» скачивает stable/current; консолидация по channel/kind.
- Line profiles по сигнатуре (reg 129 / app line); исправления SSE reconnect после restart сервиса.
- Тесты: 	est_flash_route, 	est_module_line_profiles, 	est_runner_app_line, расширения firmware_repo/mplc_lease.

### Система и агенты
- sa02m-web-update-check: ручной режим (--manual / CGI 
orce=1) без спама 
etwork_or_git_failed в install.log; timer не пишет в journal.
- scripts/01-system.sh: DNS через шлюз (resolvconf head); документация SSH для агентов: docs/AGENTS_SSH_AND_DEVICE_ACCESS.md, 	ools/ssh/sa02m_remote.py.

---

## 1.0.3.17 — MQTT: доступность и надёжность в стиле wb-mqtt-serial

Применимо к Modbus→MQTT мосту (`opt/sa02m-modbus-mqtt/modbus_mqtt_bridge.py`) и
системной телеметрии (`sa02m_telemetry.py`) — для всех модулей: **MR-02м**, **ДТВ**,
**СЭ-02м-3**.

- **Last Will (LWT):** при падении/обрыве моста брокер сам публикует
  `/devices/sa02m-bridge/meta/error="r"` (единый канал ошибок). Телеметрия — то же
  для `/devices/sa02m-<host>/meta/error`. Клиенты не доверяют устаревшим retained.
- **Доступность устройства (device-level):** после `offline_after_fails` подряд
  неответов мост публикует `/devices/<id>/meta/error="r"`, при восстановлении — `""`.
  Значения `controls/*` сохраняют последнее достоверное значение.
- **Экспоненциальный back-off опроса** «мёртвого» устройства (`backoff_base_s` …
  `backoff_max_s`) — не блокирует half-duplex RS-485 для живых устройств на шине.
- **Устройство-статус моста** `/devices/sa02m-bridge`: `connection` (switch),
  `devices_total`, `devices_online`, `poll_errors`.
- **Корректный graceful offline** при `systemctl stop` (мост и устройства помечаются
  offline до отключения от брокера).
- **Совместимость paho-mqtt 2.x:** телеметрия переведена на callback API v1
  (как мост) — фикс несовпадения сигнатур колбэков.
- Новые ключи конфигурации (`/etc/sa02m-modbus-mqtt.yaml`): `mqtt.availability`,
  `mqtt.bridge_device_id`, `mqtt.username`/`password`, и на устройство —
  `offline_after_fails`, `backoff_base_s`, `backoff_max_s`. Топики описаны в
  [docs/MQTT_TOPICS.md](docs/MQTT_TOPICS.md#доступность-как-в-wb-mqtt-serial).

---

## 1.0.3 — Устройства MR-02м (RS-485 / Modbus RTU / прошивка)

### Совместимость с репозиторием MR-02m (имена `.fw`, 2026-04)

- Сборка **MR-02m** (`make` / `full_build`) теперь сразу кладёт в `build/AppBoot/` канонические **`MR-02m_<M.N.P.S>.fw`** и **`MR-02m_bootloader_<версия_BL>.fw`** (см. корневой `Makefile` проекта MR-02m). Скрипт `opt/sa02m-flasher/scripts/prepare_firmware_for_site.py` при скане каталога по-прежнему в первую очередь выбирает `MR-02m*.fw`; комментарий в скрипте обновлён под новое поведение Makefile.

### Что нового

- Новая вкладка «Устройства MR-02м» в веб-интерфейсе: выбор RS-485 (COM1–COM5),
  запуск сканирования в двух режимах (стандартный адресный и быстрый Modbus
  `0xFD 0x46 0x01`), таблица найденных устройств (адрес, S/N, сигнатура, версии
  приложения и бутлоадера, скорость), массовая прошивка выбранных устройств.
- Поддержка прошивки MR-02m по адресу (reg `0x1000` + `0x2000`) и по серийному
  номеру через быстрый Modbus (`0xFD 0x46 0x08/0x09`), автоматический перевод в
  бутлоадер (reg `129`) и переход в приложение (reg `1004`) после прошивки.
- Репозиторий прошивок:
  - основной источник — манифест `https://cyntron.ru/upload/medialibrary/cyntron/firmware/index.json`
    (схема описана ниже), с локальным кешем в `/var/lib/sa02m-flasher/firmware/`;
  - резервный путь — ручная загрузка `.fw/.bin/.elf` через веб-UI (сигнатура и
    версия извлекаются из info-блока `.fw`).
  - **Один образ на всю линейку MR-02м:** подсказка «есть обновление» в таблице
    устройств показывается только для сигнатур из whitelist MR/MP-02м (как у
    пакетной прошивки) и только если на сайте в манифесте новее **приложение**
    (`latest_stable_version`, записи `kind: app`) и/или **бутлоадер**
    (`latest_bootloader_version`, записи `kind: bootloader` или имя файла
    `MR-02m_bootloader_*.fw`); прошивка по-прежнему только для этих сигнатур
    (либо с флагом обхода whitelist в UI для отладки).
- Координация с опросом RS-485: на время сканирования/прошивки демон
  останавливает службу `mplc.service` (список настраивается в
  `/etc/sa02m_flasher.conf`, ключ `MPLC_STOP_SERVICES`) и гарантированно
  запускает её обратно (в том числе `ExecStopPost`).
- Выгрузка прошивок на хостинг: хост SSH, пользователь, каталог на сервере и
  путь к `.ppk` не захардкожены в скриптах — задаются в локальном
  `firmware-site-export/site-deploy.config.json` (копия с
  `site-deploy.config.example.json`) или через переменные окружения
  `FW_UPLOAD_*` / `FW_PACK_SCAN_DIR`.
- Эксклюзивный захват порта через `flock` на `/var/lock/sa02m-flasher-<port>.lock`
  и предварительная проверка `fuser` — исключает конфликт двух операций.
- Post-mortem: каждое событие, уходящее в SSE (`jobs.py`), дублируется строкой
  JSON в `/var/log/sa02m-flasher/events.log` (ротация через тот же шаблон
  `*.log` в `logrotate.d/sa02m-flasher`).
- Unit-тесты (`unittest`): `opt/sa02m-flasher/tests/` — разбор манифеста и
  проверка `sha256` при скачивании (`test_firmware_repo.py`), cookie-сессия и
  internal token (`test_auth.py`), запись `events.log` (`test_jobs_events_log.py`).
  Запуск из каталога `opt/sa02m-flasher`:  
  `PYTHONPATH=. python -m unittest discover -s tests -p "test_*.py" -v`
- Скрипт подготовки файлов для сайта: `opt/sa02m-flasher/scripts/prepare_firmware_for_site.py`
  — канонические имена `MR-02m_<X.Y.Z.W>.fw` / `MR-02m_bootloader_<X.Y.Z.W>.fw` /
  `MR-02m_<slug>_<X.Y.Z.W>.fw` и `index.json` из каталога с `.fw`; опция
  `--bundle-dir` копирует переименованные `.fw` и пишет манифест в один каталог
  для выгрузки на сайт. Каталог `firmware-site-export/`: в git — скрипты `pack_*` /
  `upload_*`, шаблоны **`site-deploy.config.example.json`** и
  **`SITE_AND_FIRMWARE_UPLOAD.md.example`**; не в git — **`site-deploy.config.json`**
  (хост, пользователь, пути, путь к `.ppk`), манифест **`index.json`**, бинарники
  **`*.fw`**, приватная памятка **`SITE_AND_FIRMWARE_UPLOAD.md`** (см. **`.gitignore`**).

### Архитектура

- **Backend:** Python 3 демон `sa02m-flasher` (systemd unit
  `/etc/systemd/system/sa02m-flasher.service`). HTTP-API на stdlib
  `http.server.ThreadingHTTPServer` поверх unix-сокета
  `/run/sa02m-flasher/flasher.sock`. События (прогресс, лог, найденные устройства)
  стримятся в UI через Server-Sent Events.
- **Библиотека Modbus/flash:** перенос из референсного проекта
  `MR-02m-flasher/flasher_windows` (модули `modbus_rtu.py`, `modbus_io.py`,
  `serial_port.py`, `scanner.py`, `flash_protocol.py`, `firmware.py`,
  `serial_ranges.py`, `module_profiles.py`, `flasher_log.py`,
  `modbus_tcp.py`). Копируются как есть, без GUI-кода.
- **Nginx:** новые location-блоки `/_auth_check` (внутренняя авторизация
  через cookie `session_token`) и `/api/flasher/*` → `proxy_pass`
  `http://unix:/run/sa02m-flasher/flasher.sock`. SSE-эндпоинт выделен отдельно с
  `proxy_buffering off` и `proxy_read_timeout 3600s`.
- **Frontend:** новая страница `Устройства MR-02м` (`index.html`),
  модуль `www/network_config/static/js/flasher.js`, стили в
  `static/css/main.css`.

### Безопасность

- Отдельный системный пользователь `sa02m-flasher` (не `www-data`):
  в группах `dialout` (для `/dev/ttyS*`) и `www-data` (для доступа к сокету).
- `sudoers.d/sa02m-flasher` разрешает только конкретные команды
  (`systemctl {start,stop,is-active} mplc.service` и `fuser /dev/COM{1..5}`,
  `fuser /dev/ttyS{0,3,4,5,7}`).
- Systemd unit с усиленными параметрами (`ProtectSystem=strict`,
  `PrivateTmp`, `NoNewPrivileges=no` — иначе недоступен `sudo` для
  `mplc_lease`, `ReadWritePaths`).
- Авторизация API — по cookie `session_token=cyntron_session` через
  `auth_request /_auth_check` (CGI `auth_check.cgi`). При необходимости —
  дополнительный общий секрет `INTERNAL_TOKEN` (заголовок `X-SA02M-Auth`).

### Схема `index.json` на cyntron.ru

```json
{
  "schema": 1,
  "updated": "2026-04-20",
  "channels": {
    "stable": [
      {
        "file": "MR-02m_1.2.3.0.fw",
        "version": "1.2.3.0",
        "signatures": ["mp02m"],
        "device": "MR-02m",
        "size": 34816,
        "sha256": "…",
        "released": "2026-03-15",
        "notes": "исправление опроса ADS1220"
      }
    ],
    "beta": []
  }
}
```

Поля: `schema` (версия формата, сейчас `1`), `updated` (дата обновления
манифеста), `channels.<name>[]` (каналы `stable`/`beta`). Для каждой прошивки:
`file` (имя в каталоге `firmware/`), `version` (обязательно X.Y.Z.W — видно в
UI), `signatures[]` (допустимые сигнатуры устройств — демон подбирает
совместимые прошивки по сигнатуре из Modbus-регистра `290`), `size`, `sha256`
(для контроля целостности при скачивании), `released`, `notes`.

### Файлы

| Назначение | Путь в репозитории | На устройстве |
|-----------|--------------------|---------------|
| Python-демон | `opt/sa02m-flasher/sa02m_flasher/` | `/opt/sa02m-flasher/` |
| Конфигурация демона | `etc/sa02m_flasher.conf` | `/etc/sa02m_flasher.conf` |
| systemd unit | `etc/sa02m-flasher.service` | `/etc/systemd/system/sa02m-flasher.service` |
| sudoers | `etc/sudoers.d/sa02m-flasher` | `/etc/sudoers.d/sa02m-flasher` |
| logrotate | `etc/logrotate.d/sa02m-flasher` | `/etc/logrotate.d/sa02m-flasher` |
| CGI auth для nginx | `www/network_config/cgi-bin/auth_check.cgi` | `/var/www/network_config/cgi-bin/auth_check.cgi` |
| UI вкладка | `www/network_config/index.html` + `static/js/flasher.js` + `static/css/main.css` | `/var/www/network_config/…` |
| Скрипт установки | `scripts/04-flasher.sh` (+ правки `install.sh`, `03-webserver.sh` — nginx) | — |

### HTTP API (короткая справка)

Все эндпоинты — под префиксом `/api/flasher/`.

| Метод | Путь | Описание |
|-------|------|----------|
| GET  | `/health` | Проверка живости (открыт без авторизации). |
| GET  | `/ports` | Список COM1..COM5 (device_path, занятость, активная задача, статус mplc). |
| GET  | `/firmware` | Статус репозитория + список прошивок. |
| POST | `/firmware/refresh` | Перечитать `index.json`. Тело `{"download": bool}`. |
| POST | `/firmware/upload` | multipart/form-data `file=<.fw/.bin/.elf>`. |
| POST | `/scan` | Старт сканирования (JSON: `port`, `mode`, `baudrates[]`, `addr_min/max`, `parity`, `stopbits`). |
| POST | `/flash` / `/flash_batch` | Прошивка одного/нескольких устройств. |
| POST | `/cancel` | `{"job_id": "..."}` — отмена задачи. |
| GET  | `/jobs` | Список последних задач (snapshot). |
| GET  | `/jobs/<id>` | Снэпшот задачи (state, progress, events, devices). |
| GET  | `/jobs/<id>/events` | SSE-стрим (Content-Type: text/event-stream). |

---

## Содержание

1. [Реструктуризация проекта](#1-реструктуризация-проекта)
2. [Дизайн-система и UI](#2-дизайн-система-и-ui)
3. [Статические страницы (SPA)](#3-статические-страницы-spa)
4. [Страница входа — анимация огня](#4-страница-входа--анимация-огня)
5. [JavaScript — логика приложения](#5-javascript--логика-приложения)
6. [CGI API — новые и обновлённые эндпоинты](#6-cgi-api--новые-и-обновлённые-эндпоинты)
7. [status.cgi — расширение метрик](#7-statuscgi--расширение-метрик)
8. [Dashboard — новые виджеты](#8-dashboard--новые-виджеты)
9. [Сетевой watchdog — полная переработка](#9-сетевой-watchdog--полная-переработка)
10. [Модульный установщик](#10-модульный-установщик)
11. [Структура файлов](#11-структура-файлов)

---

## 1. Реструктуризация проекта

### Проблема (было)
Весь HTML/CSS/JS был встроен в один bash-скрипт `web/web` в виде heredoc-ов. Это делало невозможным:
- редактирование файлов в IDE без сложных правок установщика;
- версионирование отдельных компонентов;
- деплой без повторного запуска всего монолитного скрипта.

### Решение (стало)
Проект разделён на независимые файлы. Установщик **копирует** готовые файлы, а не генерирует их.

```
install.sh                        ← точка входа: sudo ./install.sh [--ip X] [--port Y]
scripts/
  lib.sh                          ← общие функции: log(), pkg_install(), svc_enable()
  01-system.sh                    ← ОС: пакеты, пользователи, udev-симлинки RS-485/COM
  02-network.sh                   ← сеть: eth0 static IP, watchdog, udev правила
  03-webserver.sh                 ← nginx + fcgiwrap + sudoers + деплой www/
etc/
  nginx/network_config.conf       ← шаблон nginx (токены __PORT__, __WEB_ROOT__)
  sa02m_hw.conf                   ← шаблон GPIO (DO, beeper, alarm LED)
  sa02m_network.conf              ← шаблон настроек watchdog (WATCHDOG_PING_*)
  fix-eth.sh                      ← скрипт восстановления сети
  fix-eth.service                 ← systemd unit (oneshot, triggered by udev)
  net-watchdog.sh                 ← постоянный демон мониторинга
  net-watchdog.service            ← systemd unit (simple, Restart=always)
  99-lan-recovery.rules           ← udev правила
www/network_config/               ← готовые файлы для деплоя в /var/www/network_config/
  index.html
  login.html
  static/css/main.css
  static/js/app.js
  static/logo.svg
  cgi-bin/                        ← API-скрипты (без HTML внутри)
    config.cgi  status.cgi  hw_set.cgi
    apply.cgi   login.cgi   logout.cgi
    restart.cgi reboot.cgi  log.cgi
```

---

## 2. Дизайн-система и UI

### Файл: `www/network_config/static/css/main.css` *(новый)*

Полноценная дизайн-система на CSS custom properties, вдохновлённая [mongoose.ws](https://mongoose.ws).

#### Цветовые токены
```css
--bg:          #1a1a1a   /* основной фон */
--bg-nav:      #1f1f1f   /* боковая панель */
--bg-card:     #252525   /* карточки виджетов */
--bg-toolbar:  #353535   /* верхняя панель */
--cyan:        #22d3ee   /* акцент — ссылки, иконки */
--cyan-btn:    #0891b2   /* кнопки */
--cyan-hover:  #06b6d4   /* hover кнопок */
--green:       #3fb950   /* успех, активный */
--yellow:      #e3b341   /* предупреждение */
--red:         #f85149   /* ошибка, опасность */
```

#### Компоненты
| Компонент | Описание |
|-----------|----------|
| `.btn`, `.btn-primary`, `.btn-danger` | Кнопки с `transform: scale(0.95)` при `:active` |
| `.toggle` | Переключатель (mongoose-точный) — анимация `cubic-bezier(.34,1.56,.64,1)` (bounce-эффект) |
| `.toggle:hover` | Свечение `box-shadow: 0 0 0 2px var(--cyan-dim)` |
| `.widget` | Карточка дашборда |
| `.badge-ok.pulse` | Пульсирующий badge активного сервиса (`@keyframes badge-pulse`) |
| `.rs485-port.act` | Подсветка активного RS-485 порта |
| `.gauge-arc` | SVG дуга с `transition: stroke-dasharray .4s ease` |
| `.bar-fill` | Прогресс-бар с `transition: width .4s ease` |

#### Анимации
```css
@keyframes fadeIn      /* появление вкладок (opacity + translateY) */
@keyframes badge-pulse /* пульс сервисных badge */
@keyframes spin        /* индикатор загрузки */
@keyframes pulse       /* свечение (как в mongoose) */
@keyframes blink       /* мигание */
@keyframes toastIn     /* появление уведомлений */
```

---

## 3. Статические страницы (SPA)

### `www/network_config/index.html` *(новый)*

Полноценный статический SPA-шаблон. **Не содержит PHP/CGI** — только HTML-разметка.

#### Структура
```
<header class="topbar">   IP-адрес, кнопка Выход
<nav class="sidebar">     навигация: Dashboard / Сеть / Время / Управление
<main class="main">
  #tab-dashboard           виджеты (CPU, RAM, Temp, Disk, Uptime, Net, RS-485, HW)
  #tab-network             формы eth0 / eth1
  #tab-time                форма timezone + datetime
  #tab-system              управление службами, лог
```

#### Авторизация
JavaScript проверяет cookie `session_token=cyntron_session` при загрузке.
Если cookie нет — немедленный редирект на `/login.html`.

### `www/network_config/login.html` *(новый)*

Статическая страница входа. Форма `POST → /cgi-bin/login.cgi`.
Если пользователь уже авторизован — автоматический редирект на `/`.

---

## 4. Страница входа — анимация огня

### Файл: `www/network_config/login.html`

Добавлена полноэкранная анимация огня на `<canvas>` за карточкой входа.

#### Алгоритм (Doom-style fire, 1993)
```
1. Canvas W×H пикселей (SCALE=3 → рендер в 3× меньшем буфере для ARM)
2. Нижняя строка постоянно = 255 (источник тепла)
3. Каждый кадр: pixel[y][x] = avg(4 соседей снизу) − random_decay
4. Палитра 256 цветов: чёрный → тёмно-красный → оранжевый → жёлтый → белый
5. requestAnimationFrame() — синхронизация с vsync браузера
```

#### Параметры
| Параметр | Значение | Описание |
|----------|----------|----------|
| `SCALE` | 3 | Масштаб пикселя (производительность на ARM) |
| `DECAY` | 1 | Скорость охлаждения |
| Палитра | 256 цветов | black→red→orange→yellow→white |

#### Тумблер управления
- Расположен: фиксированный, правый верхний угол (`position: fixed; top:18px; right:22px`)
- Иконка пламени мерцает (`@keyframes flicker`)
- Состояние сохраняется в `localStorage` (ключ `sa02m_fire`)
- По умолчанию: **включено**
- При выключении: плавное затухание (`transition: opacity .6s`)

#### Эффект карточки поверх огня
```css
background: rgba(30, 30, 30, 0.82);
backdrop-filter: blur(14px) saturate(1.4);
```

---

## 5. JavaScript — логика приложения

### Файл: `www/network_config/static/js/app.js` *(новый)*

Полная логика SPA (~500 строк), без зависимостей (vanilla JS).

#### Модули

| Функция | Описание |
|---------|----------|
| Auth guard | Проверка cookie при загрузке, редирект на `login.html` |
| `initNav()` | Переключение вкладок, ленивая загрузка конфига и лога |
| `fetchStatus()` | Polling `status.cgi` каждые 4 секунды, `fetchBusy` guard |
| `applyStatus(d)` | Рендер всех виджетов из JSON (CPU, RAM, Temp, Disk, RS-485 и др.) |
| `loadConfig()` | Загрузка текущих настроек из `config.cgi` в формы (один раз) |
| `renderRs485(ports)` | Рендер 5 карточек RS-485 с flash-анимацией при изменении TX/RX |
| `setHw(channel, val)` | POST в `hw_set.cgi`, toast-уведомление |
| `toast(msg, type)` | Временные уведомления (success/error/info) |
| `initForms()` | Обработчики форм eth0, eth1, time → `apply.cgi` |
| `validateNetForm()` | Валидация IP по regex `pattern` |
| `doRestart()`, `doReboot()` | Системные действия с подтверждением |
| `loadLog()` | Загрузка и подсветка журнала из `log.cgi` |
| `handleUrlStatus()` | Обработка `?status=applied/error_tz/...` после редиректа |

#### RS-485 активность
```javascript
// Сравниваем TX/RX с предыдущим опросом
const actNow = (p.tx !== prev.tx || p.rx !== prev.rx);
// Добавляем CSS-класс .act (синяя подсветка) на 1.8 секунды
card.classList.add('act');
card._actTimer = setTimeout(() => card.classList.remove('act'), 1800);
```

---

## 6. CGI API — новые и обновлённые эндпоинты

### `config.cgi` *(новый)*

Возвращает текущую конфигурацию системы в JSON.

**Запрос:** `GET /cgi-bin/config.cgi`

**Ответ:**
```json
{
  "eth0":     { "enabled": true,  "ip": "192.168.1.136", "netmask": "255.255.255.0", "gateway": "192.168.1.1", "dns": "77.88.8.8" },
  "eth1":     { "enabled": false, "ip": "",              "netmask": "",              "gateway": "",             "dns": "" },
  "timezone": "Europe/Moscow",
  "datetime": "2025-04-16 12:00:00"
}
```

Читает данные из `/etc/network/interfaces.d/eth{0,1}.conf` и `timedatectl`.

### `restart.cgi` *(новый, заменяет `restart_services.cgi`)*

`POST /cgi-bin/restart.cgi` → перезапуск nginx, fcgiwrap, networking, fix-eth.  
Ответ: `{"ok": true}` (JSON вместо HTML-редиректа).

### Обновлённые редиректы

| Файл | Было | Стало |
|------|------|-------|
| `login.cgi` | `Location: /cgi-bin/index.cgi` | `Location: /` |
| `logout.cgi` | `Location: /cgi-bin/index.cgi` | `Location: /login.html` |
| `apply.cgi` | `Location: index.cgi?status=…` | `Location: /?status=…` |
| `reboot.cgi` | HTML-редирект | JSON `{"ok":true}` + `sudo reboot &` |

### Очистка CGI от HTML

Все CGI теперь — **чистые API**: возвращают JSON или HTTP-редиректы.  
HTML-разметка полностью вынесена в статические файлы.

---

## 7. status.cgi — расширение метрик

### Файл: `cgi-bin/status.cgi` (полная переработка)

#### Новые поля JSON

| Поле | Источник | Описание |
|------|----------|----------|
| `load_1/5/15` | `/proc/loadavg` | Средняя нагрузка 1/5/15 мин |
| `proc_running` | `/proc/loadavg` | Процессов в состоянии R |
| `proc_total` | `/proc/loadavg` | Всего процессов |
| `cpu_freq_mhz` | `/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq` | Текущая частота CPU |
| `cpu_max_mhz` | `cpuinfo_max_freq` | Максимальная частота |
| `cpu_throttle` | `freq/max * 100` | Throttle % |
| `cpu_model` | `/proc/cpuinfo` | Модель процессора |
| `swap_total/used/pct` | `/proc/meminfo` | Статистика swap |
| `temp_zones[]` | `/sys/class/thermal/thermal_zone*/` | Температуры по зонам |
| `disk_io_read/write_b` | `/sys/block/*/stat` | I/O диска (байт с загрузки) |
| `kernel` | `uname -r` | Версия ядра |
| `board` | `/proc/device-tree/model` | Модель платы (Armbian) |
| `mplc_status` | `pgrep -x mplc` | Статус процесса mplc |
| `mplc_uptime_s` | `/proc/<pid>/stat` | Время работы mplc |
| `rs485[]` | `/proc/tty/driver/*` + `/dev/RS-485-*` | Статистика RS-485 |

#### Структура RS-485 (массив 5 элементов)
```json
{
  "n": 0,
  "dev": "ttyS0",
  "st": "present",
  "open": 1,
  "tx": 12345,
  "rx": 67890,
  "fe": 0,
  "pe": 0,
  "oe": 0
}
```

**Поля ошибок:**
- `fe` — frame errors (ошибки фрейма)
- `pe` — parity errors (ошибки чётности)
- `oe` — overrun errors (переполнение буфера)

#### Определение in-use (без ethtool)
```bash
fuser "$real" >/dev/null 2>&1 && inuse=1
# Fallback: lsof если fuser недоступен
```

---

## 8. Dashboard — новые виджеты

### Виджет «Нагрузка (load avg)»
Три плитки: 1 мин / 5 мин / 15 мин + число процессов + текущая частота CPU.

### Виджет «Система»
Модель платы, CPU, версия ядра. Читается из `/proc/device-tree/model` (Armbian/Orange Pi).

### Виджет «Службы» — расширен
Добавлен mplc с временем работы (`fmtUptime(mplc_uptime_s)`).

### Виджет SWAP
Отображается в карточке RAM при `swap_total_kb > 0`.  
Прогресс-бар с градацией: оранжевый → красный при > 80%.

### Виджет «RS-485 (5 портов)»
Карточки RS-485-0..4 (ttyS0, ttyS3, ttyS4, ttyS5, ttyS7).

| Элемент | Описание |
|---------|----------|
| Цветная точка | Зелёная (открыт) / Серая (свободен) / Красная (не найден) |
| TX / RX | Накопленные байты с загрузки ОС, `fmtNum()` (К / М) |
| Активность | При изменении TX/RX — синяя подсветка границы на 1.8с |
| Ошибки | FE/PE/OE красным, только если > 0 |

### Виджет «Ethernet 1 (eth1)»
Статус линка (`up`/`down`/`absent`) + накопленные RX/TX байты.

---

## 9. Сетевой watchdog — полная переработка

### Критические ошибки в старом коде

| # | Файл | Проблема |
|---|------|----------|
| 1 | `99-lan-recovery.rules` | **Перенос строки внутри `RUN+=`** — правило никогда не срабатывало |
| 2 | `99-lan-recovery.rules` | `systemctl restart` без `--no-block` → **дедлок udev** |
| 3 | `fix-eth.sh` | Вся DHCP-логика (`dhclient`, `dhcpcd`) — **бесполезна** на устройстве со статическим IP |
| 4 | `fix-eth.sh` | `ethtool` для определения линка — пакет может не быть установлен |
| 5 | `fix-eth.service` | `TimeoutSec=10` — скрипт убивался до завершения (реальное время > 30с) |
| 6 | Весь стек | Нет постоянного watchdog — реакция только на физическое подключение кабеля |

### `fix-eth.sh` — новая логика

#### Трёхуровневая проверка здоровья
```
carrier_up()         → /sys/class/net/ethX/carrier (всегда есть, без ethtool)
has_ip()             → ip -4 addr show
check_connectivity() → пинг (см. приоритет ниже)
```

#### Приоритет выбора цели пинга
```
1. WATCHDOG_PING_ETH0=<IP>  в /etc/sa02m_network.conf  (явная настройка)
2. gateway в /etc/network/interfaces.d/eth0.conf        (стандартный шлюз)
3. Ни то, ни другое → пинг пропускается                 (LAN без маршрутизации)
4. WATCHDOG_PING_ETH1=skip  → пинг принудительно отключён
```

> **Важно:** отсутствие шлюза — нормальная ситуация для eth1 как локального интерфейса.
> В этом случае считаем интерфейс здоровым если есть carrier + IP.

#### Восстановление
```bash
ifdown "$iface"      # читает /etc/network/interfaces.d/*.conf
sleep 1
ifup "$iface"        # применяет статический IP правильно
```
Fallback если `ifdown/ifup` нет: `ip link set down/up` + ручная установка IP из конфига.

#### Защиты
- **Lock-файл** `/run/fix-eth/<iface>.lock` — предотвращает параллельный запуск
- **Cooldown 60с** — между попытками восстановления одного интерфейса
- **Ротация лога** — автоматически при > 512 КБ (сохраняет последние 200 строк)
- **Поддержка eth1** — автоматически обходит все `eth*.conf`

### `net-watchdog.sh` + `net-watchdog.service` *(новые)*

Постоянный фоновый демон.

```bash
# Каждые CHECK_INTERVAL=30 секунд:
for conf in /etc/network/interfaces.d/eth*.conf; do
    fix-eth.sh "<iface>"
done
```

```ini
[Service]
Type=simple
Restart=always        # перезапускается при падении
RestartSec=10
```

Покрывает сценарии, которые udev **не покрывает**:
- потеря IP без физического события
- зависание сетевого стека
- программный сбой после загрузки

### `fix-eth.service` — исправления

| Параметр | Было | Стало |
|----------|------|-------|
| `TimeoutSec` | `10` | `45` |
| `StartLimitBurst` | `2` | `3` |
| `StartLimitIntervalSec` | `5` | `60` |
| `RemainAfterExit` | `yes` | `no` |
| `StandardOutput` | *(нет)* | `journal` |

### `99-lan-recovery.rules` — исправления

```ini
# БЫЛО (СЛОМАНО — перенос строки в RUN+="..."):
ACTION=="add", SUBSYSTEM=="net", KERNEL=="eth0", RUN+="/usr/bin/systemctl restart 
fix-eth.service"

# СТАЛО (исправлено):
ACTION=="add", SUBSYSTEM=="net", KERNEL=="eth0", RUN+="/usr/bin/systemctl --no-block start fix-eth.service"
ACTION=="add", SUBSYSTEM=="net", KERNEL=="eth1", RUN+="/usr/bin/systemctl --no-block start fix-eth.service"
ACTION=="bind", SUBSYSTEM=="net", KERNEL=="eth0", RUN+="/usr/bin/systemctl --no-block start fix-eth.service"
ACTION=="bind", SUBSYSTEM=="net", KERNEL=="eth1", RUN+="/usr/bin/systemctl --no-block start fix-eth.service"
```

Добавлен `ACTION=="bind"` — срабатывает при привязке драйвера (например после `modprobe`), а не только при физическом подключении кабеля.

### `/etc/sa02m_network.conf` *(новый)*

Конфиг watchdog — без правки скриптов.
```bash
WATCHDOG_PING_ETH0=192.168.1.1  # переопределяет шлюз
WATCHDOG_PING_ETH1=10.0.0.2     # для eth1 без шлюза
WATCHDOG_PING_ETH1=skip         # отключить пинг для интерфейса
RECOVER_COOLDOWN=90             # изменить cooldown
```

---

## 10. Модульный установщик

### `install.sh` *(новый, заменяет `web/web`)*

```bash
sudo ./install.sh [--ip 192.168.1.136] [--port 9999] [--pass cyntron]
```

Вызывает модули последовательно:

| Модуль | Содержимое |
|--------|-----------|
| `scripts/lib.sh` | `log()`, `pkg_install()`, `svc_enable()`, `svc_restart()`, `check_root()` |
| `scripts/01-system.sh` | apt-update, пакеты, locale, timezone, пользователь hmi, serial getty off, udev RS-485/COM симлинки, mask apt timers |
| `scripts/02-network.sh` | `/etc/network/interfaces`, `eth0.conf`, деплой watchdog-скриптов и сервисов, `udevadm reload`, `net-watchdog enable` |
| `scripts/03-webserver.sh` | htpasswd, nginx конфиг, деплой `www/` → `/var/www/network_config/`, GPIO `sa02m_hw.conf`, sudoers, запуск служб |

### Параметры командной строки
```
--ip <addr>    IP-адрес eth0 (по умолчанию: 192.168.1.136)
--mask <mask>  маска подсети  (по умолчанию: 255.255.255.0)
--gw <gw>      шлюз           (по умолчанию: 192.168.1.1)
--port <port>  порт nginx     (по умолчанию: 9999)
--pass <pass>  пароль admin   (по умолчанию: cyntron)
```

---

## 11. Структура файлов

### Итоговое дерево проекта

```
СА-02м Web Interface v13.0/
│
├── install.sh                         ← sudo ./install.sh [опции]
│
├── scripts/
│   ├── lib.sh                         ← общие функции
│   ├── 01-system.sh                   ← ОС и система
│   ├── 02-network.sh                  ← сеть и watchdog
│   └── 03-webserver.sh                ← веб-сервер и деплой
│
├── etc/
│   ├── nginx/
│   │   └── network_config.conf        ← шаблон nginx
│   ├── fix-eth.sh                     ← восстановление сети (one-shot)
│   ├── fix-eth.service                ← systemd unit для udev
│   ├── net-watchdog.sh                ← постоянный мониторинг
│   ├── net-watchdog.service           ← systemd unit (daemon)
│   ├── 99-lan-recovery.rules          ← udev правила
│   ├── sa02m_hw.conf                  ← шаблон GPIO
│   └── sa02m_network.conf             ← шаблон настроек watchdog
│
└── www/
    └── network_config/
        ├── index.html                 ← SPA главная страница
        ├── login.html                 ← страница входа + анимация огня
        ├── static/
        │   ├── css/
        │   │   └── main.css           ← полная дизайн-система
        │   ├── js/
        │   │   └── app.js             ← вся логика SPA
        │   └── logo.svg
        └── cgi-bin/
            ├── status.cgi             ← метрики системы (JSON)
            ├── config.cgi             ← текущие настройки (JSON) [новый]
            ├── hw_set.cgi             ← управление GPIO (JSON)
            ├── apply.cgi              ← применить настройки сети/времени
            ├── login.cgi              ← аутентификация
            ├── logout.cgi             ← выход
            ├── restart.cgi            ← перезапуск служб (JSON) [новый]
            ├── reboot.cgi             ← перезагрузка (JSON)
            └── log.cgi                ← журнал установки (text)
```

### Деплой на устройстве

После `sudo ./install.sh` файлы размещаются:

| Исходник | Место на устройстве |
|----------|---------------------|
| `www/network_config/` | `/var/www/network_config/` |
| `etc/fix-eth.sh` | `/usr/local/bin/fix-eth.sh` |
| `etc/net-watchdog.sh` | `/usr/local/bin/net-watchdog.sh` |
| `etc/fix-eth.service` | `/etc/systemd/system/fix-eth.service` |
| `etc/net-watchdog.service` | `/etc/systemd/system/net-watchdog.service` |
| `etc/99-lan-recovery.rules` | `/etc/udev/rules.d/99-lan-recovery.rules` |
| `etc/nginx/network_config.conf` | `/etc/nginx/sites-available/network_config` |
| `etc/sa02m_hw.conf` | `/etc/sa02m_hw.conf` (если не существует) |
| `etc/sa02m_network.conf` | `/etc/sa02m_network.conf` (если не существует) |

---

*Документация сгенерирована автоматически по итогам сессии разработки. Версия 13.0, апрель 2025.*
