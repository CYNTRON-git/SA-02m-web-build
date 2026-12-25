# SA-02m · образы eMMC

## СА-02м 1ETH 1.0.8.13 TEST · полноразмерный Golden

Для новой установочной флешки используйте [сборщик полного образа](assemble-full-1eth.py). Он принимает только исходный Golden TEST 1.0.8.13 от 15 декабря 2026 года с проверенными контрольными суммами архива и его содержимого. Исходный архив нужен один раз на компьютере. Готовый результат — обычный файл `sdcard.img` из 7 818 182 656 байт. Новые полные снимки не требуют этого преобразования.

### Подготовка на компьютере

Потребуются Python 3.11 или новее с поддержкой LZMA, mtools, e2fsprogs, fsck_msdos на macOS либо fsck.fat на Linux. Все команды должны быть доступны через PATH. Подготовьте закрытый каталог со свободным местом минимум для двух полных образов и системным запасом. Каталог результата должен отсутствовать. Не указывайте устройство или смонтированную рабочую файловую систему в качестве файла образа.

```sh
umask 077
python3 -B tools/imaging/assemble-full-1eth.py "$OLD_GOLDEN_XZ" "$NEW_KIT"
(cd "$NEW_KIT/usb" && shasum -a 256 -c SHA256SUMS)
```

Сборщик сохраняет загрузчик и FAT, изменяет в MBR только число секторов второго раздела и увеличивает ext4 на компьютере. Сектор 512 байт, p2 начинается с LBA 133 120 и занимает 15 134 721 сектор. Размер ext4 составляет 1 891 840 блоков по 4096 байт. Резерв в 2047 секторов в конце eMMC входит в записываемый файл. В корневой системе отключён автоматический запуск sa02m-rootfs-expand и установлен штатный запрет расширения для СА-02м и Armbian. Старые отметки результата не используются.

Встроены [ускоренный запуск Ethernet](../../docs/audits/2026-12-25-1eth-early-link.md) с проверкой постоянного MAC и корректная доставка pre-start.sh при обновлении. Инициализация PCA9536, индикации, зуммера и часов сохранена. Проверки новой установки с верхней платой и на холодном питании проводятся отдельно.

### Перенос и запуск

1. Оставьте `manifest.json` на компьютере. Пять файлов из каталога `usb` должны находиться в корне раздела exFAT. Для обновления существующего комплекта сначала запишите новый образ под временным именем и проверьте SHA-256 обратным чтением. Перед сменой файлов отключите старый `autorun.sh`. Новый `autorun.sh` установите последним, затем синхронизируйте и проверьте содержимое носителя. Сохраните базы данных и журналы стенда.
2. Совместимая цель — однопортовая СА-02м с 15 269 888 секторами eMMC по 512 байт. Физическое исполнение проверьте до запуска. После ручного старта FEL запись начинается автоматически. Установщик заменяет всю пользовательскую область eMMC, включая настройки и локальные данные, без создания резервной копии. Разделы boot0, boot1 и RPMB в неё не входят.
3. Приёмник сверяет ёмкость и размер сектора eMMC, доступность диска для записи, размер файла, квитанцию и загрузочный скрипт. Он снимает экспорт eMMC на ПК, записывает 1864 блока по 4 МиБ за один проход и проверяет результат копирования, число переданных байт и сброс данных на носитель. Затем запрашивает обычную перезагрузку через BusyBox init.
4. Установщик в режиме `single-pass` пропускает подсчёт SHA-256 образа на плате и обратное чтение eMMC. Повреждение данных без изменения длины файла или ошибки ввода-вывода может остаться незамеченным. При подготовке флешки сверьте её содержимое по контрольным суммам с компьютера.
5. В последней секции `START` файла `SA02M-STATUS.TXT` ищите `WRITE`, затем `WRITTEN` (передано и синхронизировано 7 818 182 656 байт) и `REBOOT` (запрос перезагрузки). При `STOP`, `FAILED` или обрыве журнала проверьте причину. Окончание работы boot.bat и погасший индикатор USB не подтверждают завершение записи. Дождитесь загрузки ОС. На первом запуске проверьте версию, размеры p2 и ext4, неизменность разметки при следующей загрузке, свежие идентификаторы и SSH-ключи, сеть и службы.

## Архивные процедуры для компактных образов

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

### Прежний компактный образ USB для FEL-стенда СА-02м 1ETH

Ниже приведена прежняя процедура для воспроизведения компактной поставки. Полноразмерный комплект собирается по инструкции в начале документа. Перед сборкой проверьте статус допуска к тиражу в журнале испытаний выпуска. Исторический образ 1.0.8.3 снят с тиражирования. Поддержка его формата нужна только для проверки архива.

На macOS нужны Python 3.11+, XZ, mtools и `debugfs` из e2fsprogs в PATH. Рядом с исходным XZ необходимы `.img.xz.sha256` и `.manifest.json` с контрольной суммой распакованного диска и подтверждением управляемого захвата. Выходной каталог должен быть новым. По умолчанию его родительский том должен вмещать одновременно распакованную eMMC и USB. Для распаковки на отдельном томе добавьте `--scratch /путь/к/рабочему/каталогу`. Передавайте существующий каталог с ограниченным доступом.

```sh
python3 tools/imaging/assemble-sealed-fel.py \
  sa02m-1eth-v1.0.8.13-shrunk.img.xz out/usb-1eth-1.0.8.13 \
  --boot-reference tools/imaging/sa02m-1eth-1.0.8.13-boot.json
```

Сборщик сверяет версию в ext4, профили оборудования и последовательных портов, запечатанное состояние и активный селектор Python. В FAT исходного диска проверяются [команда загрузки](../../etc/boot.cmd.sa02m.min), контрольные суммы ядра и дерева устройств. На выходе получается `SA-02m-1eth-1.0.8.13-USB.img`, файл контрольной суммы, протокол `fsck_exfat` и манифест обратного чтения. Это образ всего USB-носителя с MBR и одним разделом exFAT. В него входят `sdcard.img`, `boot.scr`, `autorun.sh`, `SEALED-FEL` и `SHA256SUMS`.

Перед записью в каталоге результата выполните `shasum -a 256 -c SA-02m-1eth-1.0.8.13-USB.img.sha256`. Выберите целевую флешку по размеру и серийному номеру. Запись образа на диск заменяет её разделы и файлы. После записи проверьте содержимое обратным чтением.

Стенд загружает recovery в ОЗУ платы по OTG. Правило mdev монтирует флешку в `/mnt` и запускает `/bin/sh /mnt/autorun.sh`. **Установка начинается автоматически и перезаписывает системную область eMMC, даже если там уже есть данные.** Установщик не создаёт резерв. До запуска сохраните нужные данные и убедитесь, что подключена только целевая плата 1ETH. Флешку exFAT с разрешённой записью подключите к USB Host платы. На ПК используйте штатный комплект FEL, в котором recovery включает питание USB Host. Если ПК обнаружит накопитель eMMC, отклоните его инициализацию и форматирование.

Сборщик записывает SHA-256 квитанции `SEALED-FEL` в `autorun.sh`. Переносите именно собранный файл. Если заменить квитанцию, установщик откажет до записи. Скрипт также проверяет, что во время чтения образа не изменилось монтирование USB. При потере журнала после начала записи приёмник продолжает проверять данные. После успешного чтения и синхронизации он запрашивает перезагрузку даже при недоступном журнале.

[Приёмник](autorun-sealed.sh) отслеживает завершение запуска recovery с самого начала. До длительной проверки SHA-256 он ждёт появления eMMC и прекращает её экспорт по USB. Перед самой записью повторно проверяет состояние накопителей и отсутствие экспорта. После записи он проверяет весь записанный диапазон прямым чтением, `boot.scr` на FAT и состояние Python на ext4 с параметрами `ro,noload`. С момента начала записи блокировка сохраняется до сброса. Формат квитанции определён в [модуле состояния образа](../../opt/sa02m-runtime-transition/image_epoch.py).

#### Проверка установки 1ETH

Дождитесь загрузки платы или посмотрите вывод UART. Не отключайте флешку и питание по таймеру или при закрытии `boot.bat`. Завершение команды на ПК подтверждает только передачу recovery. После безопасного извлечения флешки проверьте в корне `SA02M-STATUS.TXT`. Журнал дополняется при каждом запуске. Читайте последнюю секцию с `START`.

| Запись | Значение |
|---|---|
| `START`, `RELEASE`, `CHECK` | Ожидание запуска recovery, отключение экспорта eMMC и проверка образа |
| `WRITE`, `READBACK`, `PARTITIONS` | Запись, обратное чтение и проверка установленных файлов |
| `STOP` | Отказ до начала записи eMMC. Причина указана в той же строке |
| `FAILED` | Ошибка после начала записи. Сохраните журнал. Для повторной попытки после устранения причины нужна новая загрузка recovery |
| `VERIFIED` | Проверки записанного диапазона и файлов прошли |
| `REBOOT` | Приёмник запускает синхронизацию и запрашивает штатную перезагрузку через BusyBox init. Скрипт не перемонтирует флешку, её отключает init. Сам перезапуск проверьте по UART или по загрузке системы с eMMC |

Без новой секции или при оборванном журнале результат неизвестен. Проверьте питание USB Host, наличие запущенного recovery и вызов `auto_mount` по UART. Чужой файл с именем журнала или журнал крупнее 64 КиБ приёмник сохраняет и прекращает работу. Перенесите такой файл на ПК перед новой попыткой.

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
