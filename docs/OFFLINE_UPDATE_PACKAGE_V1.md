# Офлайн-пакет обновления SA-02m (`.sa02m` v1)

Единственный дом формата контейнера и процедуры упаковки на release-машине.
На устройстве runtime-allowlist — только `manifest.deploy[]` (файл
`scripts/offline-update-deploy-map.json` на плате **не читается**).

Machine-facing имена (footer, ключи JSON, команды) — на английском; пояснения —
по `docLanguage` (ru).

---

## Совместимость доставки

Текущий упаковщик выставляет `min_updater=1.0.7.5`: старые установки сначала
проходят `install.sh --refresh` из проверенной версии. Контроллер, блокировки,
асинхронное применение, отмена и безопасная миграция state имеют единственный
контракт в [contracts/web-update.md](contracts/web-update.md). Наличие файла
пакета или HTTP 202 не означает успешного обновления.

## Что это

Подписанный файл полной поставки веб-интерфейса и сопутствующих overlay-путей
(`www/`, `opt/sa02m-*`, helpers в `/usr/local`, юниты `sa02m-*`, ключи updater).

**Не** является:

- прошивкой модулей MR-02m / DTV / CE;
- образом eMMC / self-flash rootfs;
- запуском `install.sh` / `apt-get` на устройстве.

---

## Байтовый layout

```
[0 .. tar_size)                POSIX ustar (outer), tar_size % 512 == 0
[tar_size .. tar_size+21)      FOOTER = b"SA02M_UPDATE_END_V1" (19) + b"\0\0" (2) = 21
file_size = tar_size + 21      # file_size % 512 == 21 — это нормально
```

(В черновике плана фигурировало «+20» — это опечатка длины magic; на проводе
всегда `len(FOOTER) == 21`.)

Outer members (по **имени**, порядок в tar не важен для verify):

| Name | Content |
|---|---|
| `manifest.json` | schema v1 (UTF-8 JSON) |
| `manifest.sig` | base64(Ed25519 sig of domain-separated canonical JSON) + `\\n` |
| `payload.tar.gz` | gzip(ustar overlay) |
| `payload.sha256` | `{hex64}  payload.tar.gz\\n` |

Sidecar на ПК: `SA-02m-update-<version>.sa02m.sha256` →
`{hex64}  SA-02m-update-<version>.sa02m\\n`.

---

## Подпись (domain-separated Ed25519)

```
SIG_MESSAGE = b"SA02M-MANIFEST-V1\0" + canonical_utf8_json
canonical   = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
```

Ключ: `signing_key_id` (по умолчанию `release-2026-12`).

- Private (только build-host): `private/sa02m-update-keys/<id>.ed25519`
  или env `SA02M_UPDATE_SIGNING_KEY`.
- Public (в git / на устройстве): `etc/sa02m-update/trusted-keys/<id>.pem`.

---

## Упаковка (как собрать пакет)

Предусловия:

1. Чистая git-ветка версии `M.M.P.S` (имя ветки = версия).
2. Версии согласованы: `py -3 scripts/sync-app-version.py --check`.
3. Есть ключ подписи (один раз на key-id):

```powershell
# Windows: openssl из Git for Windows должен быть в PATH
$env:PATH = "C:\Program Files\Git\usr\bin;" + $env:PATH
$keyId = Read-Host 'New key ID'
py -3 scripts/gen-update-signing-key.py --key-id $keyId
git add "etc/sa02m-update/trusted-keys/$keyId.pem"
git commit -m "chore: add offline-update trusted public key"
```

Сборка:

```powershell
py -3 scripts/sync-app-version.py --check
git status --porcelain   # must be empty
py -3 scripts/pack-offline-update.py --key-id $keyId
# → out/SA-02m-update-<version>.sa02m
# → out/SA-02m-update-<version>.sa02m.sha256
```

Опции:

| Flag / env | Meaning |
|---|---|
| `--out-dir DIR` | Output directory (default `out/`) |
| `--key-id ID` | Manifest `signing_key_id` (default `release-2026-12`) |
| `--signing-key PATH` | Private key PEM |
| `SA02M_UPDATE_SIGNING_KEY` | Same as `--signing-key` |
| `--skip-validate` | Skip import of `opt/sa02m-update/lib/validate_package.py` |
| `--min-updater X.Y.Z[.W]` | Advertised `min_updater` instead of `MIN_UPDATER` (1.0.7.5): not below it, not above the tree `VERSION` — otherwise the packer refuses. Turns the tiered destinations on (below) |

Жёсткие отказы packer:

| Condition | Exit |
|---|---|
| `sync-app-version.py --check` fails | 1 |
| Dirty git worktree | **2** |
| Missing private key | 1 (печатает команду gen-update-signing-key) |

Allowlist путей overlay: `scripts/offline-update-allowlist.txt`.
Таблица src→dst (CI/review + packer): `scripts/offline-update-deploy-map.json`.

### Допустимые назначения (`deploy[].dst`) и ярусный путь

Установщик Node-RED 1.0.8.2 поставляется целиком: helper
`/usr/local/lib/sa02m-vendor-install.py`, manifest
`/usr/local/share/sa02m/vendor-payloads.json` и неизменяемый шаблон
`/usr/local/share/sa02m/nodered.service`. С этими входами требуется явный
`--min-updater 1.0.8.2`; прежнее значение по умолчанию не делает такой пакет
совместимым. Сборщик отказывает при меньшем floor или неполном наборе.
Допустимы только эти два exact назначения в `share/sa02m`, не произвольный
каталог. Перед первым переходом используется полный `install.sh --refresh`;
последующие пакеты проверяются уже новым runner.

Назначение принимается по префиксу (`/var/www/network_config/`,
`/usr/local/{sbin,lib,libexec}/`, `/opt/sa02m-*/`, `/etc/systemd/system/sa02m-`,
`/etc/nginx/`, `/etc/tmpfiles.d/`, `/etc/sudoers.d/`, `/etc/default/sa02m-`,
`/etc/sa02m-update/trusted-keys/`), по закрытому списку плагинов
`/opt/mplc4/*.so` и по **точному пути** `/usr/local/bin/fix-eth.sh` (с 1.0.7.19 —
сторож статического IP; каталог `/usr/local/bin/` целиком не открыт, соседи
сторожа пакетом не доставляются). Список один и тот же в четырёх местах
(runner ×2, packer, валидатор) — гейт `ota-dst-allowlist-parity`.

Пакет применяет runner, **уже стоящий на плате**, и одно назначение, которого его
список не знает, отклоняет весь пакет (`E_COMPAT dst not allowlisted`). Поэтому
`/usr/local/bin/fix-eth.sh` — **ярусное** назначение (`TIERED_DSTS` в
`scripts/pack-offline-update.py`, порог `FIX_ETH_OTA_SINCE = 1.0.7.19`): packer
кладёт `etc/fix-eth.sh` в `deploy[]` только когда объявленный `min_updater` ≥
порога; при `min_updater` по умолчанию (1.0.7.5) файл из пакета выбрасывается с
заметкой в stderr (`note: etc/fix-eth.sh -> /usr/local/bin/fix-eth.sh dropped: …`),
и такой пакет ставится на любую плату ≥ 1.0.7.5 как раньше — без сторожа.
Пакет с `--min-updater 1.0.7.19` (или новее) несёт сторож, а плата с runner
≤ 1.0.7.18 отклоняет его **до** раскладки с честным `E_COMPAT updater <
min_updater` — не с вводящим в заблуждение «dst not allowlisted». Гейт
`fix-eth-ota-delivery`.

---

## Manifest v1 (кратко)

Обязательные поля: `schema_version=1`, `product=SA-02m`, `model=A40i`,
`arch=armv7l`, `version`, `repo_commit` (40 hex), `built_at`, `signing_key_id`,
`min_updater`, `min_version`, `payload{size,sha256,uncompressed_size_max}`,
`preflight`, `deploy[]`, `services`, `delete[]`, `migrations[]`.

`deploy[].dst` обязан совпадать с runtime regex (§2.2 плана). `preserve[]` в
manifest **нет** — константа runner `PRESERVE_PATHS`.

`services` — действия над службами после деплоя (исполнитель —
`restart_services_and_health` в `etc/sa02m-update-runner.sh`; тот же набор
ключей пишет онлайн-генератор манифеста в том же файле):

| Key | Обязательный | Семантика |
|---|---|---|
| `daemon_reload` | да | `systemctl daemon-reload` перед рестартами |
| `stop_before_apply[]` | да | остановить ДО деплоя (`sa02m-flasher`) |
| `restart[]` | да | безусловный bounded `restart \|\| start` — core-службы (nginx/fcgiwrap, `sa02m-devices-*`, `mplc4`, `sa02m-telemetry`, `sa02m-rules`) |
| `health{http_url,units_active,version_file}` | да | гейт после рестартов; провал ⇒ rollback |
| `enable[]` | нет | включить автозапуск (пережить перезагрузку), без start |
| `restart_if_active[]` | нет | рестарт **только активного** юнита, остановленный никогда не стартуется (never-widen; opt-in Alice-семейство: `sa02m-alice-client`, `sa02m-alice-config`, `sa02m-cloud-control` — держат в памяти код `/opt/sa02m-rules`/`sa02m_alice`) |
| `restart_if_changed{unit: prefix}` | нет | то же + только когда журнал apply записал изменённый `dst` под `prefix` (`sa02m-modbus-mqtt` → `/opt/sa02m-modbus-mqtt/`: port-lease RS-485 — не бить активный мост, когда пакет моста не менялся; журнал отсутствует ⇒ считается изменённым) |

Совместимость ключей: неизвестный ключ старый валидатор отклоняет
(`additionalProperties: false` — осознанная позиция forward-compat).
Текущий пакер требует `min_updater=1.0.7.5` и пишет полный набор
`enable` / `restart_if_*`. Обновление применяет установленный runner;
поэтому старым установкам сначала требуется полный `install.sh --refresh`
из проверенного checkout. Матрица перехода и capability gate находятся в
[контракте обновления](contracts/web-update.md). Генератор сохраняет ветвь
замороженного v1 для явно старого порога в тестах совместимости; этот режим
не является поддерживаемым способом доставки текущего релиза старым платам.

Gates на устройстве до backup: версия payload `VERSION` == `manifest.version`;
semver installed ≥ `min_version`, runner ≥ `min_updater`, target > installed;
подпись + три совпадения hash/size payload.

---

## Связанные пути

| Path | Role |
|---|---|
| `scripts/pack-offline-update.py` | Packer |
| `scripts/offline-update-allowlist.txt` | git-archive allowlist |
| `scripts/offline-update-deploy-map.json` | src→dst (not on device) |
| `scripts/gen-update-signing-key.py` | Keygen |
| `opt/sa02m-update/lib/validate_package.py` | Device/host validator |
| `etc/sa02m-update/trusted-keys/*.pem` | Trusted public keys |
