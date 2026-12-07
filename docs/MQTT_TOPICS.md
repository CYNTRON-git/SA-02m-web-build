# MQTT Topics — СА-02м

## Конвенция

Используется **Wiren Board MQTT** — `/devices/<id>/controls/<name>`.

| Поле | Правило |
|------|---------|
| QoS | 1 для всех измерений |
| retain | true для всех `/controls/*` и `/meta/*` |
| Ошибка чтения | `/controls/{name}/meta/error` = `"r"` |
| Ошибка записи | `/controls/{name}/meta/error` = `"w"` |
| Восстановление | `/controls/{name}/meta/error` = `""` (cleared). При старте моста каждый опросчик после настройки один раз публикует `""` для всех своих контролов (тех, у кого есть meta), снимая `"r"`/`"w"`, оставленные прошлым процессом; контрол, который по-прежнему в ошибке, получает `"r"` снова первым же опросом |
| Запись значения | `/controls/{name}/on` ← write `0` / `1` / float; публикуют внешние клиенты **и веб-интерфейс** (`mqtt_set.cgi`, без retain — контракт `docs/contracts/mqtt-set-endpoint.md`). Тот же путь у агента: операция `mqtt.publish` (`docs/contracts/agent-api.md`) |
| Публикация meta | Один раз при старте (retained) — И отдельные субтопики `/meta/<key>`, И сводный `/meta` JSON-блоб (см. ниже) |
| **Устройство offline** | `/devices/{id}/meta/error` = `"r"` (device-level, retained) |
| **Устройство online** | `/devices/{id}/meta/error` = `""` (cleared) |

---

## `/meta` JSON-блоб (совместимость с современным WB)

Помимо отдельных retained-субтопиков `/meta/<key>` (`/meta/units`, `/meta/type`,
`/meta/precision`, …) мост **дополнительно** публикует сводный retained JSON-блоб
`/meta`, который читают современные инструменты WB (`wb-mqtt-serial` 2.x,
HA-автодискавери через WB). Это **аддитивно**: все прежние субтопики остаются
байт-в-байт, ничего не удалено и не переименовано. Блоб собирается из тех же
накопленных значений, что и субтопики (один источник — не могут разойтись), и
несёт тот же retain-флаг.

- **Контрол** — `/devices/{id}/controls/{name}/meta` (топик, отдельный от
  `…/meta/<key>` — в MQTT это разные топики, блоб не затирает субтопики):

  ```
  /devices/mr02m-COM1-5/controls/ao_1/meta
      {"type":"range","min":0,"max":1000,"order":1,"units":"V","precision":3,"title":{"ru":"AO1","en":"AO1"}}
  ```

  Типизация под JSON-схему WB: `readonly` → boolean, `order`/`min`/`max`/`precision`
  → число, `title`/`enum` → объект; `type`/`units` — строки как в субтопиках.

- **Устройство** — `/devices/{id}/meta` (WB device-meta shape):

  ```
  /devices/mr02m-COM1-5/meta         {"driver":"modbus-rtu","title":{"ru":"MR-02м 6DO8DI (COM1 addr=5)","en":"MR-02м 6DO8DI (COM1 addr=5)"}}
  ```

  Субтопики `/meta/name` и `/meta/driver` сохранены (аддитивно).

---

## Доступность (как в wb-mqtt-serial)

Мост повторяет ключевые надёжностные практики `wb-mqtt-serial`:

| Механизм | Поведение |
|----------|-----------|
| **Last Will (LWT)** | MQTT допускает один will на соединение. Будучи единым каналом ошибок, will публикует `/devices/sa02m-bridge/meta/error="r"` при падении/обрыве моста — монитор `/devices/+/meta/error` ловит крах моста так же, как offline отдельного устройства. `controls/connection` публикуется активно (`1` в работе, `0` при штатной остановке). |
| **Device-level error** | Когда устройство перестаёт отвечать (≥ `offline_after_fails` подряд), публикуется `/devices/{id}/meta/error="r"`; при восстановлении — `""`. Значения `controls/*` сохраняют последнее good-значение. |
| **Сброс retained после перезапуска** | «Залипший» retained `"r"` от прошлого процесса (shutdown/LWT) снимает **первое успешное чтение** устройства: мост публикует `/devices/{id}/meta/error=""` один раз при переходе из «ещё не отвечало» в online. До первого ответа устройство — «неизвестно»: ничего не публикуется, счётчик `devices_online` и реестр портов считают его offline. Молчащее устройство сохраняет retained `"r"` и получает его заново после `offline_after_fails` неудач. Здоровое устройство отвечает первым же опросом, поэтому старый `"r"` исчезает в пределах одного опроса после перезапуска (гарантия 1.0.5.63), а молчащее больше не выглядит online до своего первого опроса (1.0.7.12: сброс при регистрации показывал отключённые Carel/LED/MTD на COM3 как online 11 мин после перезапуска). |
| **Кэш панели `/run/sa02m-modbus-mqtt/<id>.json`** | Поле `ok` следует тому же правилу «неизвестно = не на связи» (1.0.7.17): `false`, пока устройство не ответило ни на одно отслеживаемое чтение после старта моста, `true` с первого успешного чтения, снова `false` при переходе в offline. Читатели: `mqtt_live.cgi`, демон `sa02m-devices` (`stand_devices.py`). |
| **Error back-off** | «Мёртвое» устройство не опрашивается на полной скорости: пауза растёт экспоненциально (`backoff_base_s` … `backoff_max_s`), чтобы не блокировать half-duplex RS-485 для живых устройств. |
| **Graceful offline** | При штатной остановке (`systemctl stop`) мост помечает все устройства и себя offline до отключения. |

### Устройство-статус моста — `sa02m-bridge`

```
/devices/sa02m-bridge/meta/name              "SA-02m Modbus→MQTT bridge"
/devices/sa02m-bridge/meta/driver            "sa02m-modbus-mqtt"
/devices/sa02m-bridge/meta/error             ""        (LWT → "r" при падении моста)
/devices/sa02m-bridge/controls/connection    type=switch  "1" online / "0" штатная остановка
/devices/sa02m-bridge/controls/devices_total  type=value  всего устройств в конфиге
/devices/sa02m-bridge/controls/devices_online type=value  отвечающих сейчас
/devices/sa02m-bridge/controls/poll_errors    type=value  накопленный счётчик отказов опроса
```

Настройки (в `mqtt:` и/или на устройство) — см. `sa02m-modbus-mqtt.yaml`:
`availability`, `bridge_device_id`, `offline_after_fails`, `backoff_base_s`, `backoff_max_s`.

> **`bridge_device_id` должен оставаться стабильным.** Каноническое значение —
> `sa02m-bridge`. Смена id **осиротит** весь старый retained-поддерево статуса
> моста (`devices_total`, `devices_online`, `poll_errors`, `connection`,
> `meta/error`) — эти топики останутся висеть под старым id и потребуют ручной
> очистки на брокере. И **никогда** не задавайте его равным телеметрийному id —
> имени платы (например `SA-02m`): это id живого устройства телеметрии
> (`sa02m_telemetry.py`, см. ниже), и совпадение смешает bridge-контролы с
> телеметрией в одном дереве.

---

## Схема Device ID

В конфигурации моста одному полному MQTT ID соответствует один опросчик.
Если две или более строки прошли проверку устройства и маршрута, но используют
один и тот же ID, мост отклоняет все эти строки с `duplicate_mqtt_device_id`
до регистрации опроса и подписок. Иначе их показания, состояние связи и команды
попали бы в общие топики. Остальные устройства продолжают работать. Сравнение
буквальное: число `17` и строка `"17"` обозначают один ID в MQTT, а `floor` и
`floor/kitchen` — два разных ID. Исправьте дубликат и перезапустите мост.

| Тип | Device ID | Пример |
|-----|-----------|--------|
| СА-02м контроллер | имя платы (`{hostname}`) | `SA-02m` |
| MR-02м модуль | `mr02m-{port}-{addr}` | `mr02m-COM1-5` |
| cyntron-dtv | `dtv-{port}-{addr}` | `dtv-COM3-1` |
| CE-02m-3 счётчик | `ce02m3-{port}-{addr}` | `ce02m3-COM2-14` |
| Меркурий (СПОДЭС) | `spodes-COM{n}-{addr}` или `spodes-tcp-{a_b_c_d}-{addr}` | `spodes-COM2-17` |
| Carel AHU | `carel-{port}-{addr}` или `carel-tcp-{a_b_c_d}-{addr}` (Modbus TCP) | `carel-COM3-1`, `carel-tcp-192_168_1_50-1` |
| LED type 120 | `led-{port}-{addr}` | `led-COM3-13` |
| Сценарий (виртуальный) | `sa02m-rules-{id}` | `sa02m-rules-s1` |
| Прибор Home Connect (облако BSH) | `hc-{haId}` | `hc-siemens-sn53es02ce-68a40e2c5a2e` |
| Рекордер звука (виртуальный) | `sa02m-audio` — постоянный, как `sa02m-bridge`, не имя платы | `sa02m-audio` |

Карты Carel / LED — `docs/contracts/carel-ahu.md`, `docs/contracts/led-mb2ws.md`.
Счётчик Меркурий (не Modbus) — `docs/contracts/spodes-mercury.md`. Имена
живых контролов те же, что у СЭ (`voltage_a`, `power_total`,
`energy_active_import` в Вт·ч), `meta/driver` = `spodes`.

Виртуальное устройство сценария `sa02m-rules-{id}` — не опрашиваемый прибор,
а зеркало движка `sa02m-rules`: под ним живут retained-контролы состояния
(`rule_enabled`, `end_after_s`, …), которые публикует только сам движок, без
`/on`. Единственная команда — `run` (с 1.0.6.41):

```bash
# запустить сцену / выключить её выходы (без retain)
mosquitto_pub -t /devices/sa02m-rules-s1/controls/run/on -m 1
mosquitto_pub -t /devices/sa02m-rules-s1/controls/run/on -m 0
```

Этим же топиком командует выключатель сцены в Алисе. Полная семантика обоих
глаголов и что движок принимает — `docs/contracts/cloud-scenarios.md`
§MQTT mirror; проекция сцены в устройство Алисы —
`docs/contracts/alice-mqtt-mapping.md` §Scene devices; поверхность из LAN —
`docs/threat-model.md` §3.

Доступность самого движка — один retained-флаг `/devices/sa02m-rules/meta/error`
(без дефиса после `sa02m-rules`, поэтому это не устройство сценария): `""` —
движок подписан и слушает команды, `"r"` — остановлен или упал (LWT). Пока флаг
выставлен, выключатель сцены в Алисе отвечает «устройство недоступно» и ничего
не публикует. Семантика и остаточные случаи — `docs/contracts/cloud-scenarios.md`
§MQTT mirror.

---

## СА-02м — системная телеметрия

Device ID: **имя платы** (`hostname`, пример: `SA-02m`) — без префикса.
Порядок разрешения id, побеждает первое **корректное** значение:
`$SA02M_TELEMETRY_DEVICE_ID` → `/etc/sa02m_telemetry.conf` → `hostname` →
`SA-02m`. Допустимый набор символов `^[A-Za-z0-9_.:-]{1,64}$` — значение
становится сегментом топика, поэтому `/`, `+`, `#` отклоняются с WARN в журнале
и разрешение идёт дальше. Живой id всегда печатается в журнал при старте
службы: `journalctl -u sa02m-telemetry | grep 'telemetry device id'`.

На плате работает **одна** копия демона (1.0.6.68): до подключения к брокеру
он берёт блокировку `/run/lock/sa02m-telemetry.lock`, а вторая копия сразу
завершается с кодом `75` и строкой `another sa02m-telemetry instance holds …`
в журнале — две копии с одним client id выбивали бы друг друга с брокера раз в
секунду; если тот же client id занял чужой клиент, после трёх коротких сессий
подряд в журнале появляется WARN `another client is using client id …`, а
пауза переподключения растёт с 1 до 10 с.

```
/devices/SA-02m/meta/name          "СА-02м (SA-02m)"
/devices/SA-02m/meta/driver        "sa02m-telemetry"
/devices/SA-02m/meta/error         ""    (LWT → "r" при падении телеметрии)

# Доступность контроллера (connection — активная публикация; offline через LWT meta/error)
/devices/SA-02m/controls/connection  type=switch  "1" online / "0" штатная остановка

# Системные показатели (интервал 30 с)
/devices/SA-02m/controls/cpu_pct           type=value      %
/devices/SA-02m/controls/temp_c            type=temperature °C
/devices/SA-02m/controls/ram_pct           type=value      %
/devices/SA-02m/controls/uptime_s          type=value      (д/ч/м, без ед.)

# Управляемые выходы PCA9536 (R/W) — соответствие битам см. ниже
/devices/SA-02m/controls/do                type=switch
/devices/SA-02m/controls/do/on             ← write 0/1
/devices/SA-02m/controls/beeper            type=switch
/devices/SA-02m/controls/beeper/on         ← write 0/1
/devices/SA-02m/controls/alarm_led         type=switch
/devices/SA-02m/controls/alarm_led/on      ← write 0/1

# RS-485 статистика (5 портов: com1..com5)
/devices/SA-02m/controls/rs485_com1_tx     type=value
/devices/SA-02m/controls/rs485_com1_rx     type=value
/devices/SA-02m/controls/rs485_com1_errors type=value
# ... rs485_com2_* ... rs485_com5_*
```

### Дискретный выход, пищалка и светодиод — соответствие битам (1.0.6.42)

Доступность ДО по варианту платы, пассивное чтение и очистка retained-значений
описаны в [контракте аппаратных выходов](contracts/hardware-outputs.md).

Три канала `do` / `beeper` / `alarm_led` управляют расширителем **PCA9536**
(шина I2C 2, адрес `0x41`, регистр вывода `0x01`). Соответствие «канал → бит»
и полярность задаются **только** в `/etc/sa02m_hw.conf` — это единственный дом
этих значений. Их читают и веб-интерфейс (`cgi-bin/lib_hw.sh`), и демон
телеметрии (`sa02m_telemetry.py`); в коде они не продублированы.

Команды `do/on`, `beeper/on` и `alarm_led/on` принимают только UTF-8 текст
`0` или `1` после удаления окружающих пробельных символов. Иной текст
(включая пустой, `false` и `2`) или повреждённый UTF-8 отклоняется: демон
пишет в журнал канал и причину, не обращается к выходу и не публикует
подтверждение состояния. Исходный payload в журнал не попадает.
Команда с флагом retain, отданная брокером из хранилища (повтор при подключении),
не исполняется никогда (с 1.0.7.36): брокер отдаёт её при каждом подключении демона, и выход переключался бы заново без запроса.
Демон пишет в журнал `retained /on is never replayed` и выход не трогает.

| Канал | Ключ конфигурации | Бит на плате | Что коммутирует |
|---|---|---|---|
| `alarm_led` | `SA02M_I2C_BIT_ALARM_LED` | 0 | светодиод «Авария» |
| `do` | `SA02M_I2C_BIT_DO` | 1 | **дискретный выход** |
| `beeper` | `SA02M_I2C_BIT_BEEPER` | 2 | зуммер |
| — | `SA02M_I2C_EXTRA_OUTPUT_MASK` | 3 | синий светодиод KLogic (веб не управляет) |

**Полярность — активный НОЛЬ.** При `SA02M_I2C_ACTIVE_LOW_MASK=auto` (значение
по умолчанию) все объявленные выходы считаются активными по нулю: логическая
`1` в топике **сбрасывает** бит в регистре, `0` — устанавливает. Поэтому
«всё выключено» читается из регистра как `0x0F`.

В топиках `/devices/SA-02m/controls/*` всегда публикуется **логический**
уровень (`1` = включено), а не сырой бит. Флаг `inverted` в профиле Яндекс
Алисы для этих трёх каналов **не нужен**
(`docs/contracts/alice-mqtt-mapping.md` § Inverted).

Перед каждой прямой командой демон под общей блокировкой проверяет регистр
направления `0x03`: при отличии от настроенного набора выходов восстанавливает
его и проверяет контрольным чтением. Ошибка чтения, записи или подтверждения
направления отклоняет команду до записи выходного регистра. Периодическое
чтение состояния направление не меняет.

Команда считается выполненной только после контрольного чтения регистра
`0x01` (как в `lib_hw.sh`): если бит канала не принял заданное значение или
расширитель не ответил на чтение, демон пишет отказ в журнал и **ничего не
публикует** — измеренное состояние опубликует ближайший опрос (≤30 с).
Каждый вызов `i2cget`/`i2cset` демона ограничен тем же
`SA02M_I2C_TIMEOUT_SEC` из `/etc/sa02m_hw.conf`, что и в веб-интерфейсе;
неразбираемое, нулевое или отрицательное значение отклоняет все обращения к
шине с записью в журнал, называющей ключ (1.0.6.68).

`SA02M_HW_BACKEND` демон соблюдает: при `disabled` он не обращается к шине
вовсе, при `gpio_sysfs` — отказывается управлять выходами (этот бэкенд
реализован только в веб-интерфейсе) и пишет об этом в журнал. Канал, для
которого бит в конфигурации отсутствует или не разбирается, **отклоняется с
записью в журнал** и никогда не управляется по угаданному биту.

### Занятая шина: `beeper` проходит, `do` и `alarm_led` — нет (1.0.6.43)

Расширитель делят четыре владельца: демон телеметрии, веб-интерфейс, воркер
пищалки и MPLC4/KLogic. Пока шину держит владелец из `SA02M_I2C_OWNER_UNITS` /
`SA02M_I2C_OWNER_PROCS`, демон **не пишет** в неё — команда отклоняется с
записью в журнал (с 1.0.6.42). С 1.0.6.43 из этого правила ровно одно
исключение, и оно повторяет поведение кнопки в веб-панели:

| Команда при занятой шине | Что происходит |
|---|---|
| `beeper/on` | **принимается**: демон пишет файл-перекрытие `SA02M_BEEPER_OVERRIDE_FILE` (`value=<0\|1>`, `expires_at=<сейчас + SA02M_BEEPER_WEB_OVERRIDE_SEC>`, по умолчанию 7 с) и запускает `SA02M_BEEPER_OVERRIDE_WORKER`. Воркер применяет значение к биту зуммера под тем же flock. В топик публикуется заданное значение, в журнале — строка со словом `override` и именем владельца шины |
| `do/on` | отклоняется (как и было): дискретный выход коммутирует реальное оборудование |
| `alarm_led/on` | отклоняется (как и было): это постоянный индикатор, а не импульс на 7 с |

**Что здесь изменилось для внешнего клиента.** Команда `beeper` на занятой
шине раньше возвращалась отказом в журнале и ничего не публиковала — теперь
она успешна: зуммер звучит, а в топик уходит заданное значение. Клиент,
который считал такой отказ признаком «плата занята», больше его не увидит.
`do` и `alarm_led` не изменились.

Файл-перекрытие с 1.0.6.43 пишут **двое** — веб-интерфейс и демон. Запись
всегда атомарна (временное имя + переименование), поэтому воркер никогда не
прочитает половину файла; побеждает последний писавший, со своим сроком
`expires_at`. Демон не перечитывает собственную запись и **не удаляет** файл:
срок жизни перекрытия определяет только `expires_at`, который проверяет воркер.
Если воркер не установлен, файл всё равно записан и команда считается принятой
— это поведение веб-панели, повторённое дословно.

Одно отличие от веб-панели, намеренно в сторону строгости: канал без
разобранного бита в `/etc/sa02m_hw.conf` демон отклоняет и здесь, тогда как
веб-панель ушла бы в перекрытие и воркер применил бы его к своему запасному
биту 2. Управлять угаданным битом — это и есть дефект 1.0.6.42.

> **История.** До 1.0.6.42 демон телеметрии хранил своё соответствие каналов
> битам в коде (`do`→0, `beeper`→1, `alarm_led`→2) и не читал
> `/etc/sa02m_hw.conf`. Соответствие было сдвинуто относительно платы, а запись
> велась без учёта активного нуля, поэтому команда `beeper` переключала
> **дискретный выход**, а опубликованное состояние было обратным реальному.
> Профили, где на эти каналы был выставлен `inverted: true` в обход дефекта,
> нужно поправить — флаг снять.

### Закрепление id (`/etc/sa02m_telemetry.conf`)

Файл **никем не создаётся** — он существует, только если интегратор сам его
написал. Смысл: после закрепления последующая смена `hostname` уже не осиротит
ни одну привязку.

```
SA02M_TELEMETRY_DEVICE_ID=boiler-room-1
```

Второе применение — **общий внешний брокер**: с 1.0.5.69 все платы носят имя
`SA-02m`, поэтому на одном внешнем брокере они сталкиваются на одном id (так
было и раньше, с прежней схемой). Закрепление разных id — штатный выход.

### Смена id телеметрии (1.0.6.22)

| Было | Стало |
|---|---|
| `/devices/sa02m-{hostname}/…` (`sa02m-SA-02`, `sa02m-SA-02m`) | `/devices/{hostname}/…` (`SA-02m`) |

Затронуты только топики самого контроллера. Модули (`mr02m-*`, `dtv-*`,
`ce02m3-*`) и статус моста (`sa02m-bridge`) — **без изменений**.

- **Внешние клиенты** (SCADA, скрипты, интеграции), подписанные на старое
  поддерево контроллера, должны переподписаться на новое имя.
- **`sa02m-mqtt-opcua` / `sa02m-mqtt-snmp`** подписаны по wildcard, поэтому узел
  появится под новым именем сам, но **поканальное включение** в
  `/etc/sa02m-mqtt-opcua.conf` задано ключом `<device_id>/<control>` — каналы,
  включённые под старым id, перестанут экспортироваться, пока ключи не
  переписаны. Путь узла у OPC UA-клиентов тоже меняется.
- **Старое поддерево** (retained, без публикатора) плата очищает сама один раз
  при первом старте новой версии — но **только** если брокер локальный
  (`127.0.0.1`/`localhost`/`::1`) **и** в поддереве лежит retained
  `meta/driver` = `sa02m-telemetry`. Оба условия — доказательство «это моё»:
  все платы носят одно имя, и на общем брокере очистка стёрла бы живое
  поддерево соседа. Если доказательства нет, плата **ничего не удаляет** и
  пишет WARN с причиной.

Ручной эквивалент (единственный путь для внешнего брокера или платы с
переименованным вручную `hostname` — подставьте свой старый id):

```sh
# Посмотреть, что осталось под старым id
mosquitto_sub -h 127.0.0.1 -v -t '/devices/sa02m-SA-02m/#' --retained-only -W 3
# Очистить (пустой retained-payload на каждый топик)
mosquitto_sub -h 127.0.0.1 -t '/devices/sa02m-SA-02m/#' --retained-only -W 3 -F '%t' \
  | while read -r t; do mosquitto_pub -h 127.0.0.1 -t "$t" -r -n; done
```

**Привязки Алисы**, указывающие на старое имя, надо выбрать заново: сравните
сегмент `/devices/<id>/…` каждой привязки в `/etc/sa02m-alice/sa02m-alice-devices.conf` с
живым id из журнала телеметрии и с id устройств моста — привязка, не совпавшая
ни с одним, мертва.

---

## MR-02м / MP-02м — модули расширения

Device ID: `mr02m-{port}-{addr}` (пример: `mr02m-COM1-5`)

Тип модуля определяется из Input reg 0. Каждый тип имеет фиксированное количество каналов.

Дом таблицы — `MR02M_MODULE_TYPES` / `MR02M_TYPE_NAMES` в
`opt/sa02m-modbus-mqtt/bridge_mr02m_map.py`; копии в
`opt/sa02m-alice/sa02m_alice/config/inventory.py` (инвентарь пикера привязок) и
`www/network_config/static/js/mqtt.js` (`MR02M_TYPES`) сверяются тестом
`opt/sa02m-alice/tests/test_inventory.py`. Строки ниже — те же значения; кодов
13 и 14 не существует, а тип 15 (`4TO6DI`, триак-диммеры) отдаёт 4 канала и как
DO, и как AO.

| Код | Имя | DO | DI | AO | AI |
|-----|-----|----|----|----|----|
| 1 | 6DO8DI | 6 | 8 | 0 | 0 |
| 2 | 16DO | 16 | 0 | 0 | 0 |
| 3 | 12AO | 0 | 0 | 12 | 0 |
| 4 | 6DO | 6 | 0 | 0 | 0 |
| 5 | 14DI | 0 | 14 | 0 | 0 |
| 6 | 6AI6AO | 0 | 0 | 6 | 6 |
| 7 | 12AI | 0 | 0 | 0 | 12 |
| 8 | 4DO6DI | 4 | 6 | 0 | 0 |
| 9 | TENZO2 | 0 | 0 | 0 | 0 |
| 10 | 10DIcon | 0 | 10 | 0 | 0 |
| 11 | 6DO5DI2AO | 6 | 5 | 2 | 0 |
| 12 | 6AI2AO | 0 | 0 | 2 | 6 |
| 15 | 4TO6DI | 4 | 6 | 4 | 0 |

### Мета-информация
```
/devices/mr02m-COM1-5/meta/name         "MR-02м 6DO8DI (COM1 addr=5)"
/devices/mr02m-COM1-5/meta/driver       "modbus-rtu"
/devices/mr02m-COM1-5/controls/module_type   type=text
/devices/mr02m-COM1-5/controls/uptime_s     type=value  (д/ч/м, без ед.)
/devices/mr02m-COM1-5/controls/serial        type=text
/devices/mr02m-COM1-5/controls/mcu_temp      type=temperature  °C  (Holding 124, ×0.1)
/devices/mr02m-COM1-5/controls/mcu_vdd       type=voltage  V  (Holding 123, ×0.01)
/devices/mr02m-COM1-5/controls/op_days       type=value  дн  (Holding 114)
/devices/mr02m-COM1-5/controls/mcu_ram_free  type=value  B  (Input 65505)
/devices/mr02m-COM1-5/controls/mcu_ram_used  type=value  B  (Input 65506)
/devices/mr02m-COM1-5/controls/reset_reason  type=text  (Input 65508)
/devices/mr02m-COM1-5/controls/fw_updates    type=value  (Input 65509–65510, uint32)
```
`meta/title` системного показателя — подпись из группы «Системные» вкладки MQTT
(`channels.sys[].label`); пустая подпись оставляет встроенное название.

### DO (дискретные выходы — coils 1..N, R/W)
```
/devices/mr02m-COM1-5/controls/do_1     type=switch  "0"|"1"
/devices/mr02m-COM1-5/controls/do_1/on ← write "0"|"1"
# ... до do_16
```

### DI (дискретные входы — input registers 18..17+N, FC04, R)
```
/devices/mr02m-COM1-5/controls/di_1    type=switch  readonly
# ... до di_14
/devices/mr02m-COM1-5/controls/di_1_count  type=value  (uint32, счётчик)
/devices/mr02m-COM1-5/controls/di_1_freq   type=value  Hz
```
`di_N_count` (значение и мета) публикуется только для канала, у которого в
YAML нет `counter: false` — галочка «счётчик» во вкладке MQTT; без ключа
счётчик включён.

DI в режиме «Кнопка» (holding 630+ch-1 = 1; настраивается flasher'ом) —
счётчики нажатий из input regs 695/711/727+ch-1 (uint16, FC04, R):
```
/devices/mr02m-COM1-5/controls/di_1_short   type=value  readonly  (короткие нажатия)
/devices/mr02m-COM1-5/controls/di_1_long    type=value  readonly  (длинные нажатия)
/devices/mr02m-COM1-5/controls/di_1_double  type=value  readonly  (двойные нажатия)
```
Публикуются только для каналов в режиме «Кнопка» (режим перечитывается раз в
poll_diag_s). Сценарный движок (sa02m-rules) использует фронт счётчика как
событие жеста single/long/double; long_release прошивка не считает — его
распознаёт классификатор движка по фронтам di_N.

**Цена на шине.** Модуль хотя бы с одним DI в режиме «Кнопка» платит
**3 транзакции FC04 за каждый проход** устройства в цикле (695 / 711 / 727,
каждая на `max_ch` регистров — до старшего канала-кнопки) плюс **1 FC03 на
`N_di` регистров раз в `poll_diag_s`** (60 с — перечитывание режимов 630+).
Для 6DO8DI это 3 → 6 транзакций за проход, то есть вдвое, на линии, которую
делят Carel (опрос 2 с) и MPLC4. Сбой блочного чтения счётчиков — событие
шины, не канала: per-channel `error=r` не ставится (как у DO/DI/AO), после
трёх сбоев подряд опрос счётчиков выключается до следующего перечитывания
режимов. Слияние трёх блоков в один FC04 (695..727+max_ch−1, ≤ 46 регистров)
отложено до стендового замера: обрыв длинного ответа на загруженной линии
уже зафиксирован на 42 регистрах (`bridge_mr02m_map.py`).

### AO (аналоговые выходы — holding regs 33..32+N, сырое ×0,01 В, R/W)
```
/devices/mr02m-COM1-5/controls/ao_1    type=range  min=0 max=1000  meta/units=V
/devices/mr02m-COM1-5/controls/ao_1/on ← write 0–1000
# ... до ao_12
```

### AI (аналоговые входы — holding regs 400+7*n, R)
Значение регистра +3 (signed int16) масштабируется по типу датчика.
Полный список кодов — `opt/sa02m-flasher/sa02m_flasher/module_profiles.py` `AI_SENSOR_CHOICES`.
Коды **0–42** — Modbus selection codes (регистр «тип датчика», MR-02m ≥1.0.9.1), см. `MR-02m/README.md`. Прошивка МР-02м ниже 1.0.9.1 не поддерживается: мост при старте и при записи пишет в модуль новые коды, а старый регистр читается как есть.

| Код | Тип | Единицы | Масштаб reg+3 |
|-----|-----|---------|---------------|
| 0 | Выключен | — | — |
| 3 | NTC 10k (B3950) | °C | ×0.1 |
| 9 | Pt100 (α385), 2-пров. | °C | ×0.1 |
| 11 | Pt1000 (α385), 2-пров. | °C | ×0.1 |
| 12 | Pt50 (α391), 50П | °C | ×0.1 |
| 15 | Pt50 (α428), 50М | °C | ×0.1 |
| 22 | Pt100 (α385), 3-пров. | °C | ×0.1 |
| 25 | Pt50 (α391), 50П, 3-пров. | °C | ×0.1 |
| 28 | Pt50 (α428), 50М, 3-пров. | °C | ×0.1 |
| 34 | Напряжение 0–10 В | V | ×0.001 |
| 35 | Напряжение 0–30 В | V | ×0.01 |
| 38–40 | Ток 0–5 / 0–20 / 4–20 мА | mA | ×0.01 |
| 41 | Термопара K (ТХА) | °C | ×0.1 |
| 42 | Сухой контакт | — | ×1 (0/1) |

Коды 1–2, 4–8, 10, 13–14, 16–21, 23–24, 26–27, 29–33, 36–37 — другие NTC/RTD/Ni, шкала °C ×0.1 (если температурный тип).

`meta/type`, `meta/units` и масштаб значения берутся из регистра «тип датчика»
модуля — код 0..42 как есть, 0 = «Выключен», — а не из `sensor_type` в YAML:
тип, который модуль не принял, не публикуется как принятый после первого опроса (до него meta приходит из YAML; значения при этом масштабируются только по регистру). Исключение — N-нога
пары ТХА / 3-проводного RTD с пустым регистром: она берёт тип и значение P-ноги.

```
/devices/mr02m-COM1-5/controls/ai_1               "23.5"
/devices/mr02m-COM1-5/controls/ai_1/meta/type     "temperature"
/devices/mr02m-COM1-5/controls/ai_1/meta/units    "°C"
/devices/mr02m-COM1-5/controls/ai_1/meta/error    ""
# ... до ai_12
```

---

## cyntron-dtv (RTU-Sensor)

Device ID: `dtv-{port}-{addr}` (пример: `dtv-COM3-1`)
Baudrate: 19200 (по умолчанию). Адрес: 1 (по умолчанию).
Все аналоговые значения — ×0.1 (кроме указанных).

```
/devices/dtv-COM3-1/meta/name           "DTV-RS-485 (COM3 addr=1)"
/devices/dtv-COM3-1/meta/driver         "modbus-rtu"
/devices/dtv-COM3-1/controls/uptime_s   type=value  (д/ч/м, без ед.)
/devices/dtv-COM3-1/controls/fw_version type=text

# Температуры (reg→channel)
# reg=1  temp_ds18b20    DS18B20         °C  ×0.1
# reg=2  temp_mcp9808    MCP9808         °C  ×0.1
# reg=3  temp_hdc1080    HDC1080         °C  ×0.1
# reg=4  temp_bme280     BME280          °C  ×0.1
# reg=5  temp_bme680     BME680          °C  ×0.1
# reg=6  temp_ext        NTC/Pt внешний  °C  ×0.1
/devices/dtv-COM3-1/controls/temp_bme680    type=temperature  units=°C

# Влажность
# reg=7  humidity_hdc1080  %RH  ×0.1
# reg=8  humidity_bme280   %RH  ×0.1
# reg=9  humidity_bme680   %RH  ×0.1
/devices/dtv-COM3-1/controls/humidity_bme680 type=rel_humidity units=%

# Давление
# reg=10 pressure_bme280_mmhg  mmHg  ×1.0
# reg=11 pressure_bme680_mmhg  mmHg  ×1.0
# reg=12 pressure_bme280_kpa   kPa   ×0.01
# reg=13 pressure_bme680_kpa   kPa   ×0.01
/devices/dtv-COM3-1/controls/pressure_bme680_kpa  type=pressure units=kPa

# Качество воздуха
# reg=16 gas_resist_bme680  kΩ     ×1.0
# reg=17 iaq_bme680         IAQ    ×1.0  (0-500)
# reg=18 eco2_bme680        ppm    ×1.0
# reg=19 tvoc_zmod          mg/m³  (масштаб зависит от версии ДТВ)
# reg=20 iaq_zmod           IAQ    (шкала зависит от версии ДТВ)
# reg=21 eco2_zmod          ppm    ×1.0
/devices/dtv-COM3-1/controls/iaq_bme680    type=value units=IAQ
/devices/dtv-COM3-1/controls/tvoc_zmod     type=value units=mg/m³

# LD2412 присутствие и освещённость
# reg=25 light_pct        %    ×1.0
# reg=27 presence         0/1  (input register)
# reg=28 moving_distance  cm   ×1.0
# reg=29 still_distance   cm   ×1.0
# reg=30 detect_distance  cm   ×1.0
/devices/dtv-COM3-1/controls/presence      type=switch  readonly
/devices/dtv-COM3-1/controls/moving_distance type=value units=cm
/devices/dtv-COM3-1/controls/still_distance  type=value units=cm
/devices/dtv-COM3-1/controls/detect_distance type=value units=cm

# Управляемые выходы
/devices/dtv-COM3-1/controls/buzzer        type=switch
/devices/dtv-COM3-1/controls/buzzer/on    ← write "0"|"1"
/devices/dtv-COM3-1/controls/leds          type=switch
/devices/dtv-COM3-1/controls/leds/on      ← write "0"|"1"

# MCU диагностика
# reg=123 mcu_vdd   V  ×0.01
# reg=124 mcu_temp  °C ×0.1
/devices/dtv-COM3-1/controls/mcu_vdd      type=voltage     units=V
/devices/dtv-COM3-1/controls/mcu_temp     type=temperature units=°C
```

Масштабы ZMOD, смысл `0x8000` и проверка нулевых значений при публикации
по FC04 и событиям описаны в [контракте Fast Modbus, §3](contracts/fmb-event-wire.md#3-какую-форму-получает-каждый-тип-при-auto).

`temp_ext` (с 1.0.7.36): при типе NTC10k (HR6 = 1…4) и оборванном датчике
прошивка отдаёт −55,0 °C — мост публикует не значение, а ошибку канала
`…/temp_ext/meta/error = r`. Так же ведут себя первые 10 с после перезагрузки
ДТВ или смены HR6, пока вход выдаёт 0 (длительность окна не задокументирована
прошивкой и не проверена на приборе). Значение при этом не обновляется
(остаётся прежнее retained), первое верное значение снимает ошибку пустой
строкой — как у отсутствующего датчика. У Pt1000 (HR6 = 5…7) признака обрыва
нет: оборванный датчик читается как 0,0 °C (до прошивки ДТВ 1.0.2.17).
Маркеры неисправности внешнего датчика (прошивка ДТВ 1.0.2.17, NTC и Pt1000):
обрыв −9999 (`0xD8F1`), короткое замыкание +9999 (`0x270F`) — мост при любой
версии прошивки публикует `…/temp_ext/meta/error = r` без значения, причину пишет
в свой журнал (WARNING при смене причины, INFO при возврате к измерению).

### Выбор датчиков ДТВ во вкладке MQTT

`sensors_present` задаёт политику опроса, а не отчёт о физически установленных
датчиках. Просмотр каналов и сохранение без правок сохраняют исходную запись:

| Значение `sensors_present` | Политика | I/O в таблице | Опрос при трёх включённых системных каналах |
| --- | --- | --- | --- |
| Ключ отсутствует или значение не список | Автоматическое определение | `Авто` | `Авто` |
| `[]` | Все поддерживаемые измерения | `30/30` | `33` |
| Непустой список | Явный выбор | Выбранные известные измерения + 2 выхода, из 30 | Выбранные известные измерения + 2 выхода + 3 системных канала |

Текущий каталог содержит 28 измерений и два постоянно опрашиваемых выхода.
Неизвестные и повторяющиеся ключи не увеличивают счётчик. Эти числа описывают
настройку контролов, а не число топиков брокера или найденных датчиков.
Системные настройки и команды выходов описаны в соседних разделах.

Каталог — `opt/sa02m-modbus-mqtt/bridge_dtv_catalog.py`, общий для моста и
аутентифицированного `GET /cgi-bin/mqtt_config.cgi`. Добавочное поле
`capabilities.dtv_channels` содержит `sensor_keys`, `always_polled_keys` и
`poll_defaults` (`poll_sensors_s=10`, `poll_presence_s=2`, `poll_diag_s=60`,
`poll_uptime_s=5`). GET не обращается к устройству. При недоступном каталоге
причина пишется в stderr; остальные capabilities сохраняются. POST исключает
capabilities из YAML, в том числе при их возврате старым клиентом.

Флажки AUTO обозначают разрешённые каналы, не подтверждённое наличие датчиков.
Первое изменение флажка в AUTO или ALL создаёт явный список всех поддерживаемых
измерений с выбранным исключением. В существующем явном списке сохраняются
неизвестные ключи и порядок остальных записей. Снятие последнего известного
датчика отклоняется: пустой список включил бы все измерения. Полного отключения
датчиков этой настройкой нет. Катушки не добавляются в новый список измерений;
старые ключи катушек сохраняются как совместимые данные и не влияют на их опрос.

Просмотр не добавляет `channels.sys`, интервалы или `fast_modbus`. Поле системного
канала создаётся только при его правке. Отсутствующие интервалы показываются
по каталогу, заданные сохраняются. Если capability отсутствует или невалидна,
выбор датчиков недоступен, числовые счётчики показывают `—`; AUTO остаётся AUTO.
Панель предлагает обновить компоненты и перезагрузить страницу, сохраняя
возможность сохранять остальные настройки.

Проверки: `tests/test_dtv_catalog.py` в каталоге моста,
`scripts/dev/test-mqtt-config-transport.sh`,
`scripts/dev/test-mqtt-dtv-channels.mjs` и
`scripts/dev/mqtt-dtv-channels-browser.mjs`. Браузерные проверки используют
локальные HTTP-заглушки и не подтверждают наличие датчиков на оборудовании.

### «Системные» ДТВ и СЭ-02м-3 (`channels.sys`)

`uptime_s`, `serial`, `mcu_temp`, `mcu_vdd` настраиваются в блоке «Системные» вкладки MQTT
так же, как у MR-02м: запись `channels.sys: [{key, label, enabled}]` в
`/etc/sa02m-modbus-mqtt.yaml`. Мост (`bridge_dtv_ce.py`) читает её при старте:

- `enabled: false` — значение и meta канала не публикуются. Регистр не
  опрашивается, кроме `uptime_s` у СЭ: внутреннее чтение обнаруживает
  перезагрузку прибора и сбрасывает кеш версии прошивки и коэффициентов. Уже лежащие на брокере retained-значения мост **не стирает**
  (как у MR-02м): они остаются до ручной очистки пустым retained-payload;
- `label` — уходит в `meta/title` канала; пустая или отсутствующая —
  заголовок по умолчанию («Время работы», «Температура МК», «Питание МК»);
- нет записи для ключа (старый YAML) — канал опрашивается, как раньше.

---

## CE-02m-3 — трёхфазный анализатор электроэнергии

Device ID: `ce02m3-{port}-{addr}` (пример: `ce02m3-COM2-14`)
Baudrate: 115200. Адрес: 14 (по умолчанию).

### Адресная карта

Все регистры — Input (FC04), кроме 557–559 (Holding). `int32` и `uint64` —
младшее слово по меньшему адресу. Токи и мощности прошивка уже отдаёт в
**первичной** цепи (с учётом коэффициентов ТТ счётчика), мост их повторно не
масштабирует.

| Регистры | Данные | Формат | Масштаб |
|----------|--------|--------|---------|
| 500–502 | Напряжения фазные A/B/C | uint16 | ×0.1 В |
| 506–508 | Напряжения линейные AB/BC/CA | uint16 | ×0.1 В |
| 510–513 | Токи A/B/C/N | uint16 (без знака) | ×0.001 А; потолок 65534 = 65.534 А |
| 514–517 | Токи A/B/C/N | uint16 | ×0.1 А; мост берёт их, когда 510–513 стоит на потолке (без потолка — с прошивки 1.0.7.5) |
| 518–525 | Мощность активная A/B/C/Total | int32×4 | ×1 Вт |
| 526–533 | Мощность реактивная A/B/C/Total | int32×4 | ×1 вар |
| 534–541 | Мощность полная A/B/C/Total | int32×4 | ×1 ВА |
| 542 | Частота | uint16 | ×0.01 Гц |
| 543–546 | cos φ A/B/C/Total | int16×4 | ×0.001 |
| 547 | Температура ASIC | int16 | ×1 °C |
| 557–559 | Коэффициенты ТТ A/B/C (Holding) | uint16 | K×1000, заводское 4000 (ТТ на 80 А); мост в них не пишет |
| 580–599 | Энергия итого: активная импорт/экспорт, реактивная импорт/экспорт, полная | uint64×5 | целые Вт·ч (вар·ч, ВА·ч) на прошивке ≥ 1.0.7.11; на 1.0.7.4…1.0.7.10 — единица счётчика 1/320 Вт·ч; в MQTT мост публикует Вт·ч на любой прошивке (см. «Энергия» ниже) |
| 600–611 | Активная энергия импорт по фазам A/B/C | uint64×3 | как 580–599 |

### Топики

`meta/type` у контролов СЭ мост **не публикует**. У каждого контрола ниже есть
`meta/readonly = 1` и `meta/units` (с вычисляемым по нему `meta/precision`), кроме
безразмерных `pf_*` и `ct_ratio_x1000` — у них `meta/units` нет. Meta публикуется
только для контрола, который получает значение при этом конфиге: выключенный в
`channels_enabled` канал и фаза вне `phases` (`voltage_*` и `power_*`) не имеют ни
значения, ни meta.

При потере связи прибора с измерительным чипом (500–679 отдают 0) мост нули не
публикует, а ставит `meta/error = "r"` у всех контролов измерений (блок мощности и
`energy_*`) и снимает при восстановлении; правило — `docs/contracts/ce-energy-mqtt.md`
«Потеря связи с измерительным чипом».

```
/devices/ce02m3-COM2-14/meta/name         "CE-02m-3 (COM2 addr=14)"
/devices/ce02m3-COM2-14/meta/driver       "modbus-rtu"
/devices/ce02m3-COM2-14/meta/energy_unit  "Wh"   (энергия уже пересчитана мостом в Вт·ч)
/devices/ce02m3-COM2-14/controls/uptime_s     units=s  (Input 105–106)

# Напряжения (В)
/devices/ce02m3-COM2-14/controls/voltage_a    units=V
/devices/ce02m3-COM2-14/controls/voltage_b    units=V
/devices/ce02m3-COM2-14/controls/voltage_c    units=V
/devices/ce02m3-COM2-14/controls/voltage_ab   units=V
/devices/ce02m3-COM2-14/controls/voltage_bc   units=V
/devices/ce02m3-COM2-14/controls/voltage_ca   units=V

# Токи (А) — без знака; выше 65.534 А мост берёт 514–517 (шаг 0.1 А)
/devices/ce02m3-COM2-14/controls/current_a    units=A
/devices/ce02m3-COM2-14/controls/current_b    units=A
/devices/ce02m3-COM2-14/controls/current_c    units=A
/devices/ce02m3-COM2-14/controls/current_n    units=A

# Активная мощность (целые Вт)
/devices/ce02m3-COM2-14/controls/power_a      units=W
/devices/ce02m3-COM2-14/controls/power_b      units=W
/devices/ce02m3-COM2-14/controls/power_c      units=W
/devices/ce02m3-COM2-14/controls/power_total  units=W

# Реактивная мощность (целые вар)
/devices/ce02m3-COM2-14/controls/reactive_a      units=var
/devices/ce02m3-COM2-14/controls/reactive_b      units=var
/devices/ce02m3-COM2-14/controls/reactive_c      units=var
/devices/ce02m3-COM2-14/controls/reactive_total  units=var

# Полная мощность (целые ВА) — значения и meta только при
# channels_enabled.power_apparent: true (по умолчанию выключено)
/devices/ce02m3-COM2-14/controls/apparent_a      units=VA
# ... apparent_b, apparent_c
/devices/ce02m3-COM2-14/controls/apparent_total  units=VA

# cos φ (безразмерный, −1…1) — readonly, meta/units нет
/devices/ce02m3-COM2-14/controls/pf_a
/devices/ce02m3-COM2-14/controls/pf_b
/devices/ce02m3-COM2-14/controls/pf_c
/devices/ce02m3-COM2-14/controls/pf_total

# Частота, температура
/devices/ce02m3-COM2-14/controls/frequency       units=Hz
/devices/ce02m3-COM2-14/controls/asic_temp       units=°C
# Диагностика МК (Input 123–124, как у MR/ДТВ): VDD ×0.01 В, temp ×0.1 °C
/devices/ce02m3-COM2-14/controls/mcu_vdd         units=V
/devices/ce02m3-COM2-14/controls/mcu_temp        units=°C

# Коэффициент ТТ из конфига моста — только для сведения (см. ниже)
/devices/ce02m3-COM2-14/controls/ct_ratio_x1000  readonly  (ключ ct_ratio, по умолчанию 4000)

# Счётчики энергии — Вт·ч / вар·ч / ВА·ч первичной цепи после пересчёта мостом
/devices/ce02m3-COM2-14/controls/energy_active_import    units=Wh
/devices/ce02m3-COM2-14/controls/energy_active_export    units=Wh
/devices/ce02m3-COM2-14/controls/energy_reactive_import  units=varh
/devices/ce02m3-COM2-14/controls/energy_reactive_export  units=varh
/devices/ce02m3-COM2-14/controls/energy_apparent         units=VAh

# По фазам (опционально, publish_per_phase_energy: true)
/devices/ce02m3-COM2-14/controls/energy_active_import_a  units=Wh
/devices/ce02m3-COM2-14/controls/energy_active_import_b  units=Wh
/devices/ce02m3-COM2-14/controls/energy_active_import_c  units=Wh
```

**Энергия.** Значения `energy_*` — Вт·ч (вар·ч, ВА·ч) первичной цепи после
пересчёта мостом; маркер — retained `/devices/<id>/meta/energy_unit = Wh`. Правило
пересчёта по версиям прошивки и поведение при неизвестной версии — контракт
`docs/contracts/ce-energy-mqtt.md`. На мосте до этого релиза (маркера
`meta/energy_unit` нет) в тех же топиках под `units=Wh` шли единицы счётчика —
1/320 Вт·ч на прошивке 1.0.7.4…1.0.7.10, то есть в 320 раз больше настоящих Вт·ч
(с прошивки 1.0.7.11 прибор сам публикует целые Вт·ч).

**`ct_ratio_x1000`** — эхо ключа `ct_ratio` из конфига устройства в
`/etc/sa02m-modbus-mqtt.yaml`, только для сведения. Мост его в счётчик не пишет, из
счётчика не читает и к токам и мощностям не применяет — их прошивка уже отдаёт в
первичной цепи. Действующие коэффициенты счётчик хранит сам, по одному на фазу
(Holding 557–559, K×1000; заводское 4000 соответствует ТТ на 80 А), поэтому значение
`ct_ratio_x1000` может с ними не совпадать. Меняются коэффициенты в окне прибора (раздел
«ТТ и фазы») на вкладке «Устройства RS-485» — запись принимает прошивка СЭ-02м-3 не ниже 1.0.7.5.
### Группы каналов (`channels_enabled`)

Галочка канала СЭ во вкладке MQTT пишет ключ `channels_enabled` его группы в
`/etc/sa02m-modbus-mqtt.yaml`; отсутствующий ключ — группа включена (кроме
`power_apparent`, по умолчанию выключенной). Выключенная группа не публикуется;
retained-значения на брокере остаются, как у «Системных» (раздел ДТВ выше).

- `voltages` (блок «Напряжения (В)») — все шесть: фазные `voltage_a/b/c` **и**
  линейные `voltage_ab/bc/ca`.
- `line_voltages` — только в YAML, во вкладке его нет: `false` выключает одни
  линейные напряжения. При `voltages: false` линейные не публикуются при любом
  его значении.
- `currents`, `power_active`, `power_reactive`, `power_factor`, `frequency`,
  `energy` — соответствующие блоки топиков выше; `power_apparent` — только в
  YAML.

«Системные» СЭ (`uptime_s`, `serial`, `mcu_temp`, `mcu_vdd`) — как у ДТВ, раздел выше.

---

## Fast Modbus события

`fast_modbus` у устройства в `/etc/sa02m-modbus-mqtt.yaml` включает событийную
доставку быстрых каналов (Wiren Board Fast Modbus, FC 0x46). По умолчанию
**включено** для `mr02m` и `dtv`; для `ce02m3` — только явный
`fast_modbus: true`, а получит ли СЭ `configure_events` и в какой форме, решает
версия её прошивки.
Configure_events шлётся после classic warmup (`classic_ready_for_fmb`).
По событиям передаются DO/DI/AO/AI модулей `mr02m`, доступные датчики `dtv`,
фазные напряжения и токи `ce02m3`. С версии СЭ 1.0.7.19 после подтверждения
подписки по событиям также передаются активная, реактивная и полная мощность,
частота и коэффициент мощности. На прежних версиях и до подтверждения подписки
мост получает эти значения через FC04. Энергия и диагностика СЭ остаются
на обычном опросе. [Регистры и версии прошивок, §3](contracts/fmb-event-wire.md#3-какую-форму-получает-каждый-тип-при-auto).

- **Топики и форматы не меняются** — событийная публикация байт-в-байт
  совпадает с полловой. Один поток на порт — как
  [wb-mqtt-serial](https://github.com/wirenboard/wb-mqtt-serial)
  `TSerialClientRegisterAndEventsReader` / TimeBalancer:
  - **EVENTS** (High): burst `poll_events` до 0x12 или 100 мс; период 50 мс
    @115200 (100 мс @≥38400, 200 мс ниже);
  - **POLLING** (Low): classic `poll_io` / diag в срезе ≤100 мс;
  - insurance ≥500 мс для каналов под событиями; при накоплении времени
    событий ≥500 мс — Force classic poll (`BALANCING_THRESHOLD`).
- **ДТВ, предусловие:** режим FMB в прошивке — Holding 122 = 1. При 0
  configure_events не подтверждается — мост логирует отказ и остаётся на
  классическом опросе.
- **Деградация по диапазонам:** каждый диапазон configure_events
  настраивается независимо; отклонённый диапазон покрывается классическим
  опросом (журнал: `configure_events … rejected — classic polling covers
  this range`), остальные получают события.
- **Два поколения формата.** Кадр `configure_events` (0x18) и записи событий
  бывают в WB- и в legacy-форме; мост поддерживает обе. Какую форму получает
  каждый тип устройства и версия прошивки (и когда `0x18` не шлётся вовсе),
  грамматики, порядок попыток, проверка ответа и инварианты — **одно место:**
  [`docs/contracts/fmb-event-wire.md`](contracts/fmb-event-wire.md) (§3 —
  таблица по типам), здесь не пересказывается.
  Топики и форматы значений от поколения не зависят.
- **Ключ `fmb_event_wire: auto | wb | legacy`** (на устройство, умолчание
  `auto`) перекрывает этот выбор; смысл каждого значения —
  [`fmb-event-wire.md` §2](contracts/fmb-event-wire.md).
- **Ключ `ai_read_chunk_regs`** (на устройство, `mr02m`): размер чанка FC03
  при чтении AI в регистрах, кратен 7 (1 канал = 7 рег.), умолчание 42;
  глобально — переменная окружения `SA02M_MR02M_AI_CHUNK_REGS`. Потолок
  задаёт порт: на встроенном COM (`ttyS*`) при ≥57600 бод ответ на чтение
  регистров (FC03/FC04)
  должен помещаться в 64-байтный приёмный буфер UART, поэтому AI читается
  по 21 регистру (3 канала), и больший ключ там не действует — меньший
  действует. Остальные чтения регистров длиннее 24 на такой линии делятся
  по 24 регистра подряд, под одной блокировкой порта: запись из MQTT ждёт
  всё разбитое чтение целиком. Ответы Fast Modbus `poll_events` (до 128 Б
  данных) и FC17 `report_slave_id` этим потолком не ограничены. USB-адаптер,
  Modbus TCP и линии ниже 57600 потолка не имеют.

---

## Home Connect — бытовые приборы BSH (`hc-*`)

Приборы Bosch/Siemens/Neff/Gaggenau из аккаунта Home Connect интегратора
публикует клиент `sa02m-homeconnect` (необязательный модуль, `install.sh
--with-homeconnect`). **Только чтение**: топиков `/on` нет, клиент ни на что не
подписан. Всё retained, QoS 1, `meta.driver = "sa02m-homeconnect"`.

Единственный дом всего остального — `docs/contracts/home-connect.md`: как
строится `hc-{haId}` (§3: нижний регистр, всё вне `[a-z0-9-]` → `-`, ≤ 64),
таблица контролов и правила значений (§4 — `connected`, `power_on`,
`door_open`, `running`, `finished`, `operation_state`, `active_program`,
`remaining_s`, `progress_pct`, `last_event`, …), когда ставится
`meta/error = "r"` и когда топики удаляются (§5). Здесь они не повторяются.

```bash
# все приборы Home Connect и их доступность
mosquitto_sub -h 127.0.0.1 -v -t '/devices/+/meta/error' | grep '/hc-'
mosquitto_sub -h 127.0.0.1 -v -t '/devices/hc-+/controls/#'
```

---

## Запись звука — `sa02m-audio`

Рекордер звука с USB-микрофона (`sa02m-audio`, на каждой плате, по умолчанию
выключен). Три командных топика `…/controls/{record,delete,light_music}/on`
(запись, удаление клипов, светомузыка на LED-ленте), **без retain**
(retained-команда отвергается и очищается); `light_music/on` подписан, только
пока в конфиге выбрана лента. Состояние — retained-контролы рекордера, в том
числе `light_music` и `light_music_state`; LWT `meta/error = "r"`. Во время
светомузыки демон сам пишет в `/devices/<лента>/controls/<control>/on`
выбранной ленты (поток кадров и возврат её состояния). Байты звука в MQTT не
идут. С внешнего слушателя 1884 команды рекордеру запрещены ACL.

Единственный дом топиков, грамматики, значений и правил —
`docs/contracts/audio-recorder.md`: таблицы топиков и контролов — §2, исходы —
§3, сценарии — §4, ACL 1884 — §20, светомузыка и записи в ленту — §22. Здесь
они не повторяются.

```bash
mosquitto_sub -h 127.0.0.1 -v -t '/devices/sa02m-audio/#'
mosquitto_pub -h 127.0.0.1 -t /devices/sa02m-audio/controls/record/on -m 5
```

---

## Интервалы опроса (рекомендуемые)

Мост опрашивает **всю линию RS-485** (`/dev/COMn` + baud) **одним потоком**: после обхода всех адресов сразу следующий круг, **без паузы** (скорость = Modbus/RS-485). Отдельный поток на каждое устройство не используется.

| Параметр | Значение |
|----------|----------|
| Цикл порта | непрерывный round-robin |
| MR-02m DO/DI/AO/AI | каждый проход устройства в цикле |
| MR-02m диагностика | 60 с |
| DTV | Датчики + присутствие | каждый проход устройства |
| DTV | Диагностика | 60 с |
| CE-02m-3 | Мощность/Напряжения/Токи | `poll_power_s` из конфига устройства; по умолчанию 5 с (мост и шаблон `ce02m3.json`), вкладка MQTT записывает своё значение при добавлении счётчика |
| CE-02m-3 | Счётчики энергии | `poll_energy_s`, по умолчанию 60 с |
| CE-02m-3 | Диагностика | `poll_diag_s`, по умолчанию 120 с |
| Carel AHU | опрос (пробы с ошибкой «r» на карточку не идут) | `poll_s`, по умолчанию 2 с; 10 с — такт архива «Устройств», не опроса |
| LED type 120 | PlayCtrl / цвет / эффект | 2 с |
| СА-02м | Системная телеметрия | 30 с |

---

## Верификация

```bash
# Все устройства
mosquitto_sub -h 127.0.0.1 -v -t '/devices/#'

# SA-02m телеметрия (id = имя платы; проверить живой id — в журнале службы)
mosquitto_sub -h 127.0.0.1 -v -t '/devices/SA-02m/#' -C 20
mosquitto_pub -h 127.0.0.1 -t '/devices/SA-02m/controls/beeper/on' -m '1'

# MR-02m
mosquitto_sub -h 127.0.0.1 -v -t '/devices/mr02m-COM1-5/#' -C 30
mosquitto_pub -h 127.0.0.1 -t '/devices/mr02m-COM1-5/controls/do_1/on' -m '1'

# DTV
mosquitto_sub -h 127.0.0.1 -v -t '/devices/dtv-COM3-1/controls/+' -C 20
mosquitto_pub -h 127.0.0.1 -t '/devices/dtv-COM3-1/controls/buzzer/on' -m '1'

# CE-02m-3
mosquitto_sub -h 127.0.0.1 -v -t '/devices/ce02m3-COM2-14/controls/+' -C 30

# Ошибки опроса (по каналам)
mosquitto_sub -h 127.0.0.1 -v -t '/devices/+/controls/+/meta/error'

# Доступность устройств (device-level) и статус моста
mosquitto_sub -h 127.0.0.1 -v -t '/devices/+/meta/error'
mosquitto_sub -h 127.0.0.1 -v -t '/devices/sa02m-bridge/#'

# Внешний доступ (порт 1884)
mosquitto_sub -h 192.168.1.136 -p 1884 -u mqttuser -P <pass> -v -t '/devices/#'
```

## Программная энергия фаз

Независимые показания и setters виртуального `sa02m-phase-energy` описаны в
[контракте программной коррекции](contracts/phase-energy-correction.md).

### MQTT: наблюдаемый серийный номер модуля

Для нативных типов МР-02м, ДТВ, СЭ-02м-3 и МР-02м LED контроль `serial` читается
из FC04 IR270–271: младшее слово, затем старшее; внутри слов порядок
стандартный Modbus. Мост публикует десятичный uint32 как строку без
изменения MQTT-контракта МР. Веб показывает десятичное значение и
восьмизначный HEX. Ошибка чтения/нулевое или пустое значение не заменяет
последнее показание и помечается ошибкой, пока не придёт исправный ответ.
Это наблюдение устройства, а не идентификатор облака контроллера.
LED читает SN в медленном цикле; канал можно отключить. В мониторинге
`serial/meta/error` выделяется как устаревшее показание, а новый валидный
снимок снимает метку даже при неизменном SN.
Для внешнего шаблона применяются его явные `reg_type` и `word_order`
(включая FC03 high-word-first, если заявлено в конкретной карте); общий
опрос не пытается угадать профиль или повторить чтение в другой таблице.

