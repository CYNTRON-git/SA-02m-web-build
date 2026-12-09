# SA-02m — снятие компактного образа eMMC

Утилиты для **снятия**, **уменьшения** и **тиражирования** образа SA-02m (Armbian + web-проект).

| | |
|---|---|
| **Полное руководство** | [`docs/SA02M_IMAGING_GUIDE.md`](../../docs/SA02M_IMAGING_GUIDE.md) |
| **Заменяет** | `dd if=/dev/mmcblk2 of=/mnt/sdcard.img` (7.28 GiB) |
| **Результат** | `sa02m-*-shrunk.img.xz` ~**350–500 MiB** + `.sha256` + `.manifest.json` |

---

## Быстрый старт

### 1. Хост (один раз): WSL2 + сеть + PiShrink

**Локальная сеть:** один раз от администратора:

```powershell
powershell -ExecutionPolicy Bypass -File tools\imaging\setup-wsl-network.ps1
```

(зеркальная сеть WSL2 — см. [§7.4 в SA02M_IMAGING_GUIDE.md](../../docs/SA02M_IMAGING_GUIDE.md#74-доступ-wsl2-к-локальной-сети-обязательно-для-ssh-на-донор))

```bash
sudo apt update && sudo apt install -y kpartx parted util-linux e2fsprogs xz-utils wget openssh-client python3 u-boot-tools
sudo wget -O /usr/local/bin/pishrink.sh https://raw.githubusercontent.com/Drewsif/PiShrink/master/pishrink.sh
sudo chmod +x /usr/local/bin/pishrink.sh

mkdir -p ~/.ssh && chmod 700 ~/.ssh
cp /mnt/c/Users/admin/Downloads/SA-02m-web-build/private/.ssh/sa02m_sa02 ~/.ssh/
chmod 600 ~/.ssh/sa02m_sa02
```

### Учётки устройства (в репозитории)

Файл **[`tools/sa02m-device.env`](../sa02m-device.env)** — единый источник:

| | |
|---|---|
| SSH | `root` / `cyntron` @ `192.168.1.136` |
| Веб | `admin` / `cyntron` @ `:9999` |

Скрипты `capture-image.*`, `make-image.sh`, `sa02m_remote.py` читают этот файл (переопределение — переменные окружения `SA02M_*`).

### 2. Снять образ (полный цикл) → `.img`

Для донора версии 1.0.8.3 или новее и для донора с установленным runtime activation
используйте защищённый захват на Linux, описанный в
[контракте подтверждения runtime](../../docs/contracts/image-identity-reset.md#подтверждение-runtime-при-первом-запуске-клона).
Следующий быстрый старт относится к legacy-захвату.

**Windows (PowerShell):**

```powershell
cd C:\Users\admin\Downloads\SA-02m-web-build
.\tools\imaging\capture-image.ps1
# или: .\tools\imaging\capture-image.ps1 -Name SA-02m-lab -Ip 192.168.1.136
```

**WSL2 / Linux:**

```bash
cd /mnt/c/Users/admin/Downloads/SA-02m-web-build/tools/imaging
chmod +x *.sh
./capture-image.sh --ip 192.168.1.136 --name SA-02m-20260730
```

**Выход в `out/`:**

- `SA-02m-YYYYMMDD.img` ← для ImageUSB / переноса
- `SA-02m-YYYYMMDD.img.xz` + `.sha256` + `.manifest.json`

Релизный вариант (только xz, без сырого имени):

```bash
./make-image.sh --ip 192.168.1.136 --key ~/.ssh/sa02m_sa02 --out-dir ./out \
    --profile sa02m-1eth --version 1.0.0 --keep-raw-img
```

### 3. Подготовить носитель / образ для приёмника

**Вариант A — USB + flash-receiver (цех, устройство само пишет eMMC):**

```bash
./prepare-flash-media.sh \
    --image ./out/sa02m-1eth-v1.0.0-shrunk.img.xz \
    --dest /mnt/c/USB/SA02m
```

На носителе: `sa02m-shrunk.img.xz`, `.sha256`, `flash-receiver.sh`, `autorun.sh` → symlink.

На диске оператора каждый набор живёт в своём каталоге `golden-<YYYYMMDD>/`
(патченый `.img`, `.img.xz` + `.sha256`, `manifest.json`, `flash-media/` — то, что
копируется на носитель); один каталог = один проверенный набор (`docs/deployment.md` §11–12).

**Вариант B — ImageUSB (Windows, FEL/USB → запись .img на eMMC):**

```bash
./prepare-imageusb.sh \
    --image ./out/sa02m-1eth-v1.0.0-shrunk.img.xz \
    --dest /mnt/c/Users/admin/Downloads/SA02m-imageusb
```

На ПК: распакованный `.img` + `.sha256` + `IMAGEUSB.txt`. **xz распаковывается на хосте**, ImageUSB пишет `.img` напрямую.

**Вариант C — buildroot / USB-host + `sdcard.img` (ручной autorun):**

На флешке: `sdcard.img` (PiShrink `.img`, не `.xz`) + `boot.scr` + [`autorun.sh`](autorun.sh) (= [`autorun-fel.sh`](autorun-fel.sh)).

- BusyBox: **без** `status=progress`
- сам монтирует `/dev/sda1` → `/mnt`, пишет `dd` в `/dev/mmcblk2`
- после `dd` дополнительно пишет `boot.scr` на FAT p1 (с `threadirqs` для защиты
  от I2C/PCA9536 IRQ storm на рабочей плате)
- на новом rootfs включает только first-boot wiring: single resize, cloud wipe,
  watchdog units без permanent mask

С ПК (флешка вставлена в ПК):

```powershell
Copy-Item tools\imaging\autorun.sh E:\autorun.sh   # буква флешки
# рядом должны быть sdcard.img и boot.scr
```

На плате (buildroot, COM, root/root) — autorun **не** стартует сам:

```sh
mount /dev/sda1 /mnt
sh /mnt/autorun.sh
```

> ⚠ **Не** заливать только `.img` без first-boot patch. Патч обязан проверить
> rootfs resize wiring **и FAT `boot.scr` с `threadirqs`**. Без `threadirqs`
> рабочая плата с PCA9536 может зависнуть на I2C IRQ storm до `sa02m-pre-start`
> (нет пищалки, службы не стартуют).

> ⚠ Формат `boot.scr` (64 header + 8 size table + N скрипта, без padding),
> выбор payload (`--bootcmd <path>`) и процедура промоушена opt-in варианта —
> единственный дом: [`docs/contracts/uboot-boot-script.md`](../../docs/contracts/uboot-boot-script.md).
> `mkimage` (`u-boot-tools`) — жёсткое требование шага 0 `make-image.sh`.

### 4. Залить на новую плату

| Режим | Действие | Первая загрузка |
|---|---|---|
| **Стенд FEL+Ethernet** (§11.4) | `start-stand.ps1` → FEL → auto netinstall | rootfs expand + QA DONE |
| flash-receiver | USB → `flash-receiver.sh` → reboot | rootfs ~7G (sa02m-rootfs-expand) |
| ImageUSB | ImageUSB → Write `.img` на eMMC | то же |

Проверка: `df -h /` → **Size ≈ 7.0G**, не 1.8G.

### Стенд zero-touch (серийное производство)

```text
Раз за смену:  .\tools\imaging\stand\start-stand.ps1
На каждую плату:
  1) Ethernet + USB-OTG к стенду + питание
  2) Войти в FEL  (если нужно — вставить FEL-USB)
  3) Ждать статус DONE на http://localhost:8765
```

Перед сменой (WSL): `fetch-boot-artifacts.py` → `netinstall/build-netinstall.sh` → `publish-image.sh`.  
Подробности: [SA02M_IMAGING_GUIDE.md §11.4](../../docs/SA02M_IMAGING_GUIDE.md#114-вариант-d--стенд-fel--ethernet-netinstall-серийное-производство).

---

## Состав каталога

| Файл | Где | Назначение |
|---|---|---|
| [`cleanup-donor.sh`](cleanup-donor.sh) | донор (ssh) | фазы 1–4: мусор (`sa02m-deploy-*`, `.npm`, `*.deb`…), тулчейн, apt/logs; `--dry-run` / `--apply` (**без** сброса ssh keys). ТЗ: [`docs/TZ_PRE_PRODUCTION_DONOR_CLEANUP.md`](../../docs/TZ_PRE_PRODUCTION_DONOR_CLEANUP.md) |
| [`run-cleanup-donor.py`](run-cleanup-donor.py) | хост Windows/Linux | SSH-обёртка: `py -3 tools/imaging/run-cleanup-donor.py --dry-run|--apply --report` |
| [`stream-after-cleanup.sh`](stream-after-cleanup.sh) | донор (одна ssh-сессия) | zerofill → id reset → dd по **Ethernet/SSH** |
| [`serial-restore-ssh.py`](serial-restore-ssh.py) | хост (COM7 115200) | **только** восстановление sshd; образ по serial **не** передаётся |
| [`fix-donor-after-abort.sh`](fix-donor-after-abort.sh) | донор (ssh/serial) | после прерванного снятия: kill dd, machine-id, ssh keys, сервисы |
| [`restore-donor-ssh.sh`](restore-donor-ssh.sh) | донор | обёртка над `fix-donor-after-abort.sh` |
| [`make-image.sh`](make-image.sh) | хост WSL2 | cleanup → stream по ssh → PiShrink → manifest |
| [`capture-image-win.py`](capture-image-win.py) | хост Windows + WSL2 | снятие по SSH из Windows (paramiko), когда WSL не видит донора; финализация в WSL как у `make-image.sh`: проверка sha256 сырого снимка → PiShrink → [`patch-firstboot-image.sh`](patch-firstboot-image.sh) (безусловно, ошибка фатальна) → xz → manifest. Тесты — строка `py-unit-imaging` |
| [`prepare-flash-media.sh`](prepare-flash-media.sh) | хост | упаковка USB для flash-receiver |
| [`prepare-imageusb.sh`](prepare-imageusb.sh) | хост | распаковка .img.xz → .img для ImageUSB (Windows) |
| [`flash-receiver.sh`](flash-receiver.sh) | приёмник | проверка занятости диска и обязательной SHA → проверяемая запись через FIFO → reboot |
| [`autorun-fel.sh`](autorun-fel.sh) / [`autorun.sh`](autorun.sh) | USB + buildroot | `sdcard.img` → `dd` eMMC + watchdog mask до reboot |
| [`autorun-repair-rootfs.sh`](autorun-repair-rootfs.sh) | приёмник FEL (ручной запуск) | ремонт окирпиченного клона на месте: `e2fsck -fy` ×2 + улики, образ не пишет; процедура — `docs/deployment.md` «Первая загрузка клона» |
| [`stand/start-stand.ps1`](stand/start-stand.ps1) | хост Windows | запуск стенда (usbipd + WSL provisioner/FEL/QA) |
| [`stand/fel-agent.py`](stand/fel-agent.py) | WSL | детект FEL → `sunxi-fel uboot` |
| [`stand/postflash-monitor.py`](stand/postflash-monitor.py) | WSL | SSH/web QA → DONE/FAIL |
| [`stand/status-server.py`](stand/status-server.py) | WSL | UI/JSON `:8765` |
| [`netinstall/`](netinstall/) | сборка | initramfs + `boot.cmd` / `boot.scr` |
| [`net-provisioner/start-provisioner.sh`](net-provisioner/start-provisioner.sh) | WSL | dnsmasq DHCP/TFTP + HTTP образа |
| [`publish-image.sh`](publish-image.sh) | хост | `*.img.xz` → `stand-data/images/current.img.xz` |
| [`prepare-fel-usb.sh`](prepare-fel-usb.sh) | хост | опциональная USB без полного образа |
| [`boot/fetch-boot-artifacts.py`](boot/fetch-boot-artifacts.py) | хост | zImage/DTB с донора |
| [`out/sun8i-a40i-nano2e-none-sk.dts`](out/sun8i-a40i-nano2e-none-sk.dts) | справочно | исходный dts для сборки ядра («Способ 3» в корневом README): узел PHY eth0 с `ethernet-phy-id0243.0c54`, как в DTB плат после `sa02m-dtb-patch.sh`; никакой код его не читает |
| [`manifest.example.json`](manifest.example.json) | — | справочный шаблон (make-image пишет `.manifest.json`) |

---

## DTB: драйвер PHY eth0

На каждой плате PHY порта eth0 (IC+ IP101A) загружается под `Generic PHY`: ядро читает
его ID, пока микросхема ещё удерживается в сбросе, получает `0x00000000`, и драйвер
`icplus` не привязывается. Чинится **только** первой строкой `compatible` вида
`ethernet-phy-id0243.0c54` в узле `/soc/mdio@1c0b080/ethernet-phy@0` — строка
производителя (`icplus,ip101a`, как у eth1) не привязывает ничего: phylib выбирает
драйвер по ID. Подробности — `docs/bugs/BUGLOG.md` 2026-10-29, `CHANGELOG.md` 1.0.7.21.

- **На плате** (донор, стенд, любая развёрнутая): `apt install device-tree-compiler`, затем
  `sa02m-dtb-patch.sh check` (без root; показывает драйвер PHY eth0) и
  `sa02m-dtb-patch.sh apply` (root; для каждого имени DTB на FAT — бэкап в
  `/root/dtb-backup-<имя>-<дата>`, проверка `fdtget` до записи, атомарная замена,
  канонические копии), перезагрузка, `check` снова. Инструмент (`/usr/local/sbin/`) ставит
  `install.sh` / `--refresh`; сам он **никогда** не запускается автоматически. Образ несёт
  исправление, только если донор пропатчен **до** снятия (`docs/deployment.md`,
  «Подготовка золотого образа»).
- Справочный исходник для сборки ядра: `out/sun8i-a40i-nano2e-none-sk.dts` (узел `phy2`) —
  то же содержимое.
- **Стенд сетевой установки:** `boot/sun8i-a40i-sk.dtb` снят с донора **до** патча и пока
  прежний. После того как донор (1.136) пропатчен и проверен —
  `py -3 tools/imaging/boot/fetch-boot-artifacts.py` и закоммитить обновлённый blob; до этого
  платы, залитые со стенда, загружаются со старым DTB и получают исправление тем же
  `apply` руками.

---

## Очистка мусора донора (перед образом)

По умолчанию `cleanup-donor.sh` — **dry-run** (ничего не удаляет). Перед production-образом или из `make-image.sh` нужен `--apply`.

```powershell
py -3 tools/imaging/run-cleanup-donor.py --dry-run --report
py -3 tools/imaging/run-cleanup-donor.py --apply --report
```

```bash
# на доноре
bash tools/imaging/cleanup-donor.sh --dry-run --report
bash tools/imaging/cleanup-donor.sh --apply --report
```

## Параметры make-image.sh

```bash
./make-image.sh [--ip 192.168.1.136] [--key ~/.ssh/sa02m_sa02] \
                [--out-dir ./out] [--profile sa02m-1eth] [--version 1.0.0] \
                [--no-cleanup] [--no-zerofill] [--no-manifest] \
                [--xz-level 1] [--final-xz-level 9e]
```

---

## Документация

Для `flash-receiver.sh` нужна внешняя Linux-среда с POSIX `sh`, BusyBox/GNU
утилитами, `xz` и доступными proc/sysfs. Точный состав, границы защиты и
условия отказа: [контракт приёмника](../../docs/contracts/image-receiver-safety.md).

| Документ | Содержание |
|---|---|
| [**SA02M_IMAGING_GUIDE.md**](../../docs/SA02M_IMAGING_GUIDE.md) | полное руководство |
| [README §Способ 4](../../README.md#способ-4--тиражирование-компактного-образа-sa-02m-web) | краткая ссылка из основного README |

---

## Восстановление после сбоя

Если `make-image` прервался (ssh timeout, обрыв dd):

```bash
# WSL — полное восстановление донора
ssh -i ~/.ssh/sa02m_sa02 root@192.168.1.136 'bash -s' < fix-donor-after-abort.sh

# Windows serial (COM7) — то же через консоль
py -3 serial-restore-ssh.py COM7
```

IP донора по умолчанию **192.168.1.136** (не путать с IP хоста). Переопределение: `DEVICE_IP=192.168.1.136 ./capture-SA-02m_210526.sh`.

---

## Версия

**1.2** (2026-05-20) — `prepare-flash-media.sh`, auto manifest, `--profile` / `--version`.

### Серийный FEL-носитель с запечатанным образом 1.0.8.3, СА-02м 1ETH

На macOS с Python 3.11+, XZ, mtools и `debugfs` из e2fsprogs в PATH выполните из корня проекта следующую команду. В каталоге захвата нужны исходный XZ, его файл `.sha256` и итоговый `.manifest.json` с SHA распакованного образа после очистки свободных блоков. Выходной каталог должен быть новым.

```sh
python3 tools/imaging/assemble-sealed-fel.py golden.img.xz out/serial-usb \
  --boot-reference tools/imaging/sa02m-1eth-1.0.8.3-boot.json
```

Сборщик читает ext4 через debugfs и сверяет байты состояния и активного селектора с паспортом захвата до сборки USB. Он проверяет FAT внутри образа по [штатной команде U-Boot](../../etc/boot.cmd.sa02m.min) и хешам загрузочных файлов выпуска. В выходном каталоге создаются файл всего USB-носителя с одной партицией MBR/exFAT, его SHA-256, результаты проверки файловой системы и манифест с хешами повторного чтения. На томе находятся `sdcard.img`, `boot.scr`, `autorun.sh`, `SEALED-FEL` и `SHA256SUMS`.

Производственный FEL-стенд загружает recovery в RAM по OTG. Его штатное правило mdev монтирует отдельный USB-носитель в `/mnt` и вызывает `/bin/sh /mnt/autorun.sh`. [Приёмник запечатанного образа](autorun-sealed.sh) сверяет источник, вместимость eMMC и SHA-256 записанного диапазона прямым чтением. После этого он открывает FAT только для чтения и проверяет boot.scr. На ext4 он использует `ro,noload` и сверяет запечатанное состояние и активный селектор. При отказе recovery останавливает автоматическую прошивку и сообщает причину в консоль. Обычная перезагрузка приёмника следует за успешными проверками. Имена и байтовая сериализация seal определены в [производителе состояния](../../opt/sa02m-runtime-transition/image_epoch.py). Ранее выпущенные флешки с [обычным autorun](autorun.sh) используют свой сценарий.

Для закрытой репетиции 1ETH 1.0.8.4 сборщик принимает manifest версии 1.0.8.4
и соответствующий эталон `sa02m-1eth-1.0.8.4-boot.json`. На этой ревизии проверены
те же байты SMP, RT и DTB, что и на R4. Версия на смонтированном логическом
уровне ext4 должна совпасть с manifest. Выходной файл для этой версии —
`SA-02m-1eth-1.0.8.4-USB.img`, метка exFAT — `SA02M1084`. Его серийное
применение требует решения по допуску именно этой версии.

### Временные каталоги комиссионирования

При подготовке образа `patch-firstboot-image.sh` проверяет контрольные суммы
каталогов из `bench-staging-sha256.json`. Перечень охватывает стендовые
загрузки, результаты HIL и откаты поставки в `/var/tmp`, `/root` и `/opt`.
Отдельно проверяется узнаваемая пустая структура PrivateTmp четырёх служб.
Для нового каталога нужен разбор происхождения и контрольная сумма дерева.
Если содержимое каталога по известному пути изменилось, подготовка
останавливается до удаления любого кандидата.

Проверка выполняется на корне ext4, привязанном к выбранному файлу образа.
Порядок учитывает имена, типы, права и SHA-256 содержимого или текста ссылки.
При обходе каталога ссылки остаются ссылками. Вложенные монтирования прерывают
обработку. Путь и результаты не сохраняются на контроллере. В управляемой
сборке за очисткой идут запечатывание runtime и зануление свободных блоков.

### Персональное состояние CodeMeter и CODESYS в заводской копии

При подготовке отдельной заводской копии `patch-firstboot-image.sh` сверяет
второй раздел ext4 с выбранным файлом образа. Из копии удаляются приватные
контейнеры CmAct и файл их оглавления в `/var/lib/CodeMeter/CmAct`, резервное
состояние в `/var/spool/ctmp`, собственные ключи и сертификаты PLC в
`/var/opt/codesys/.pki/own` и журналы донора. Приёмник создаёт собственную
криптографическую идентичность при штатном запуске CODESYS. Для переноса
лицензии применяется процедура производителя. [Контейнеры лицензий CODESYS](https://content.helpme-codesys.com/en/Lizenzierung/_license_container.html).

Пакетные шаблоны CODESYS и плагин CmReady проверяются по владельцу и
контрольным суммам dpkg. Сертификаты доверия PLC допускаются по исходному
пакету CODESYS или системному пакету корневых сертификатов. Объектная
политика PLC проходит отдельную проверку
содержимого. Из конфигурации `CODESYSControl_User.cfg` убираются две ссылки
на удаляемую индивидуальную пару: `CmpUserMgr.AsymmetricAuthKey` и
`CmpSecureChannel.CertificateHash`. Эта форма соответствует исходному пакету
CODESYS Control 4.20. Остальные настройки, включая безопасность соединения и
управление пользователями, сохраняются побайтно. Операторские базы доступа, неизвестные записи в проверяемых
хранилищах, посторонние копии индивидуальных данных и вложенные монтирования
прерывают подготовку. Следующий запуск инструмента в режиме `--check` заново
обходит файловую систему перед запечатыванием и очисткой свободных блоков.

Для независимой проверки окончательного носителя задайте перед запуском
`SA02M_FACTORY_VENDOR_FINGERPRINTS` — абсолютный путь к новому файлу в
закрытом каталоге сборочного Linux-хоста (владелец root, режим 0700).
Подготовитель атомарно записывает туда размеры и SHA-256 исходных
индивидуальных файлов, а также хеши идентификаторов собственных ключей и
сертификатов PLC. Файл остаётся вне образа. Для повторной проверки
укажите его параметром `--fingerprints` утилите `sanitize-codesys-state.py`
вместе с `--check`, файлом проверяемого образа, его разделом и точкой
монтирования. По умолчанию оба прохода внутри `patch-firstboot-image.sh`
используют временный закрытый файл, который удаляется после обработки.
