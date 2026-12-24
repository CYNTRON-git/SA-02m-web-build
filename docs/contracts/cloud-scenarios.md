# Contract: cloud catalogue + on-board scenario channel (SA-02m)

Board-side contract for the cloud-profile Socket.IO catalogue
(rename / delete / rooms / groups / scenarios) and the on-board engine
`sa02m-rules` (`rules_engine=4`). Human overview of Alice/cloud
transport: `docs/ALICE_INTEGRATION.md`. MQTT mapping of field
devices: `docs/contracts/alice-mqtt-mapping.md`. Gateway event
names that live in the **cloud** repo (`docs/contracts/alice-gateway.md`)
are cited, not restated.

Landed 1.0.6.37. Validating tests: `opt/sa02m-alice/tests/test_scenario_events.py`,
`opt/sa02m-alice/tests/test_cloud_control_api.py` (row `py-unit-alice`) and
`opt/sa02m-rules/tests/` — `test_engine.py`, `test_engine_v2.py`,
`test_security.py`, `test_logic_templates.py`, `test_store_hardening.py`
(row `py-unit-rules`, since 1.0.6.39; before that no beat ran them).

---

## Channel (Socket.IO, profile `cloud`)

Events (constants in `sa02m_alice/common/constants.py`):

| Event | Who | Body → board | Success patch keys |
|---|---|---|---|
| `alice_devices_list` | both profiles | `{request_id}` | `payload.devices`; **cloud only** also `rooms`, `groups`, and the scenario snapshot below |
| `alice_devices_rename` | both | `{request_id, device\|id, name}` | `{ok, name}` — hub patches the catalogue name; bindings/type/icon stay |
| `alice_devices_delete` | **cloud only** | `{request_id, device}` | `{request_id, ok, error}`; удаляется одна запись каталога |
| `alice_devices_rooms` | both | upsert `{name, id?, devices?}` or `{id, delete:true}` | `{ok, room?, rooms?, devices?}` |
| `alice_devices_groups` | **cloud only** | upsert `{name, id?, device_ids?\|devices?, icon?}` or `{id, delete:true}` | `{ok, group?, groups?}` |
| `alice_devices_scenarios` | both (no-op without the rules stack) | store command, `request_id` stripped | store `_ok` payload + `rules_engine` |
| `controller_unlink` | **yandex only** | — | not registered on cloud (must not touch the Alice cert) |

Every mutating handler echoes `request_id`. Unknown / failed writes answer
`ok: false` plus `error` (and `message` where the local CGI already did).

### List snapshot — scenarios

`alice_devices_list` on the cloud profile **omits** the scenario keys when
the rules stack is absent or `/etc/sa02m-rules/scenarios.json` has never
been written. The hub treats a missing `scenarios` key as «controller
does not support scenarios» (UI: «контроллер не поддерживает сценарии»).
When present:

```json
{
  "scenarios": [],
  "scenario_runs": [],
  "scenario_notify": [],
  "scenario_library": "",
  "rules_engine": 4
}
```

`rules_engine` is `sa02m_rules.store.RULES_ENGINE` (currently **4**). It
also rides every successful `alice_devices_scenarios` response so the hub
cache does not wait for the next list. Маркеры: **3** — типизированная
запись через converter Алисы (§«Типизированная запись: движок 3»); **4** —
шаблон `air_quality_ventilation` (§«Room-air logic (engine 4)»). Значение
только растёт: облако включает новое по `>=`.

Кнопочный шаблон `away_home` передаёт направление смены режима через
`scenario_runs`. После сохранения режима в журнал попадает запись с полями
`id`, `name`, `ts`, `ok: true`, `error: ""`, `source: "home_mode"`,
`template_id: "away_home"` и `home_mode: "away"` при уходе либо
`home_mode: "home"` при возвращении. Идентификатор шаблона есть в самой
записи даже у старых сценариев без `template_id` в каталоге. Переход
фиксируется и при отключённом текстовом уведомлении. Если режим не изменился
или его не удалось сохранить, запись не создаётся. Она подтверждает только
смену режима. Состояние света и розеток проверяется по показаниям устройств.

### Удаление записи каталога

`alice_devices_delete` зарегистрирован только в профиле `cloud`; прямой
вызов обработчика в профиле `yandex` тоже ничего не меняет. `request_id`
должен быть непустой строкой и возвращается без изменения. Отсутствующий или
неверный `request_id`, как и тело не в виде объекта, не вызывает запись или
ответ. Поле `device` — строка длиной до 128 символов до удаления краевых
пробелов; после их удаления нужен непустой точный ID. Псевдонима `id` нет.
Неверный `device` при корректном `request_id` получает `ok: false`,
`error: "invalid_device"`.

Существующий `config.api.delete_device` под `devices_lock` удаляет ровно
один ID и ссылки на него из комнат и групп, затем сохраняет документ.
Это удаление из каталога: MQTT/Modbus-команд нет, YAML драйверов, привязка
контроллера и ключи доступа не меняются. Доступность физического устройства
для этого не требуется. После сохранения обработчик обновляет реестр и
только затем отвечает `{request_id, ok: true, error: null}`.

Ошибка записи или обновления реестра получает `error: "internal"` без
текста исключения. Если запись уже завершилась, а обновление реестра
не удалось, документ может быть изменён: отката и автоматического повтора
нет. При настоящем `not_found` реестр также обновляется; поэтому повтор
после такого сбоя согласует состояние в памяти с диском. Ошибка этого
обновления остаётся `internal`, а не `not_found`.

Шлюз убирает запись из своего кэша после успеха или настоящего `not_found`
(HTTP 404); при `internal` или тайм-ауте сохраняет её. Потеря ответа после
записи означает неизвестное подтверждение: обработчик не повторяет запись.
Проверки: `opt/sa02m-alice/tests/test_cloud_delete_events.py`; композиция
с согласованным checkout облака — `scripts/dev/test-cloud-rpc-composition.py`
с переменной `CLOUD_RPC_CLOUD_ROOT`. Она запускает временные HTTP/Socket.IO
серверы только на loopback; штатные службы и реальные устройства не нужны.

### Rooms

Atomic full-membership rebind. `devices: [...]` is the complete set for
that room: members get `room_id`, former members **drop** the key (empty
string must not serialise). Unknown device ids → `not_found`. Delete
clears `room_id` on remaining devices.

### Groups

Membership lives **only** on the group (`device_ids`). Delete drops the
group, never the devices. `icon` is one of `light` | `ahu` | `master` |
`floor` | `climate` | `cover` | `socket` when sent (one home:
`sa02m_alice.common.constants.GROUP_ICONS`; any other value is not stored);
omitted preserves the stored value. Unknown device ids → `not_found`. The
board stores the group and its icon only — what a group means for the home
(rooms of equipment, the control page) is the cloud's (`CYNTRON-git/cloud#172`).

### Rename

Patches only `name`. Success payload is exactly `{ok, name}` — the hub
cache patches from those keys.

---

## Store (`/etc/sa02m-rules/scenarios.json`)

Atomic JSON (`os.replace` + fsync, mode 0644). Default path overridable via
`SA02M_RULES_PATH`. Caps (`sa02m_rules.store`): `SCENARIOS_MAX=64` stored
scenarios on **every** write path — `replace` keeps the first 64, a batch
`upsert` (≤16 rows per call) or a single upsert that would grow the store
past 64 answers `too_many`; `MAX_WRITES=8` direct write actions
(`set`/`toggle`/`ramp`) per row — a row with more answers
`too_many_writes` (the engine's per-run cap is the **same constant**, so a
stored row can never half-apply; nested `scenario`/`scene` children count
toward the run's cap); `params` — size bound, normalisation and the
`too_large` answer: §«Проверка при сохранении» (one home); a `last_run` the
client sends is never stored or
echoed (it is the board's own record), so the store and every answer stay
strict JSON; a row saved again by `id` — single, `upsert` or `replace` — keeps
the board's `last_run` / `last_error`; `runs` 50; `notify_queue` 20.

**Two files, one view (1.0.6.41).** The document (`scenarios.json`) holds
scenarios, library and vars and is written only when that content changes
(a cloud command, a `mode` action / `Vars.home_mode`). Run state — `runs`,
`notify_queue`, per-scenario `last_run` / `last_error` — lives in the
sibling journal **`/etc/sa02m-rules/runs.json`** (`store.journal_path`; the
unit's `ReadWritePaths` tree is the only writable one under
`ProtectSystem=strict`, so the journal needs no second tree). The engine
buffers run state in memory (`store.Journal`) and flushes the journal
read-modify-write on whichever comes first — `RUNS_FLUSH_S=5` s after the
first unflushed record or `RUNS_FLUSH_MAX=32` pending records — plus
immediately after `run_now` (the cloud reads the store as soon as the
`.run` flag is consumed) and at shutdown (SIGTERM / `RulesApp.stop()`). A
scenario run therefore costs no document write, never bumps the document's
mtime and never triggers the service's reload. **What a crash can lose:** at
most the last `RUNS_FLUSH_S` seconds of run records / notify entries (a
`run_now` result is already on disk). A journal that is missing, corrupt or
unwritable never blocks scenarios: readers see empty `runs` /
`notify_queue`, the engine keeps its bounded buffer and retries at the next
cadence, the next successful flush rewrites the file. Readers (`load` →
`listed()` / `_ok()`) merge the journal into the document view, so the
cloud-facing shapes below are unchanged; the view lags the engine's buffer
by at most `RUNS_FLUSH_S`. `ack_notify` drains the journal's queue in place
and the engine's next flush re-reads the file, so drained entries do not
come back. A pre-1.0.6.41 document still carrying `runs` / `notify_queue` /
`last_*` inside is migrated once at engine boot (journal written first, then
the stripped document); until then a reader shows the legacy fields, and the
journal is truth once it exists.

Names that become MQTT topic segments are charset-validated at the store:
`device` matches `[A-Za-z0-9_.:-]{1,64}`, `cap` matches
`[A-Za-z0-9_.:-]{1,32}` (absent ⇒ `on_off`); a trigger, condition or
action failing either is dropped from the row and named in the answer
(§«Проверка при сохранении» below). The engine re-checks both
on every write, whatever the caller (block, scene, logic template, `end`,
`Hub.set`), and the service re-checks them once more where the topic is
actually built (`RulesApp.pub` — the last line before the wire, reached by
both the `block` and the `code` path): a failing pair is logged and
dropped, never published. A publish the broker refuses never escapes
`on_boot()`/`tick()` either (logged, not fatal).

`apply_command` verbs (the Socket.IO handler's single write path —
`sio_handlers._on_scenarios` → `config/api.py`; there is no CGI scenario
path):

| Body | Effect |
|---|---|
| `{library}` (no `name`/`id`) | replace the JS library string (≤16 KiB) |
| `{replace:true, scenarios:[…]}` | full replace; **all** rows validated first — one refused row refuses the call, nothing written |
| `{id, delete:true}` | delete one |
| `{id, get:true}` | full document of one scenario (list rows are summaries) |
| `{upsert:[…]}` | batch upsert, validate **all** first (never half-written) |
| `{ack_notify:true}` | drain `notify_queue` |
| `{id, run_now:true}` | flag file `<path>.run`; wait up to 2.5 s for the engine tick |
| other object with `name` | single upsert |
| `{id, …}` of an existing scenario, none of `trigger`/`condition`/`action`/`code`/`template`/`params` | partial update (§«Частичное обновление») |

Success payload always carries `ok`, `scenarios` (listed summaries),
`runs` (last 20), `notify_queue`, `library`.

Listed row: `id`, `name`, `enabled`, `type`, `order`, `last_run`,
`last_error`, `summary`, plus provenance when present (`template_id`,
`template_version`, `source`, `params`).

Types: `block` | `code` | `logic` | `scene`. `scene` is set-only (no
nested scenario/scene/delay that would recurse).

`alice_expose` (scene only) and `captured_from {room_id, group_id}` are
**consumed since 1.0.6.41**: an exposed, enabled scene becomes a virtual
switch in the Yandex account, placed in the room `captured_from.room_id`
names. The projection, the device shape and the lifecycle are the Alice
contract's (`alice-mqtt-mapping.md` §Scene devices) — one home; the store's
job is unchanged (validate, persist, one writer). `captured_from.group_id`
is still **stored and not read on the board**: it is cloud-side provenance of
a group capture. The hub **may** present a scene marked `alice_expose` as
exposed to Alice. HomeKit exposure is **not** a store field: its home is the
Alice device document's `homekit_scenes` list (`alice-mqtt-mapping.md`
§Device document id namespace, `homekit-bridge.md` §2), so a cloud `replace`
can never drop a board-written tick.

### Проверка при сохранении

Единственный источник правил, по которым плата принимает сценарий; проверка
редактора в облаке перед сохранением ссылается сюда и не ведёт своей копии.
Код — `sa02m_rules.store` (`validate_row`, `_checked_row`).

**Отказ сохранения.** Если в теле пришёл непустой список `trigger`, `action`
или условий (`condition.all` / `condition.any`), а после очистки в нём не
осталось ни одного элемента, сценарий не сохраняется — плата отвечает:

```json
{"ok": false, "error": "invalid_elements",
 "dropped": [{"part": "trigger", "index": 0, "reason": "bad_cap"}]}
```

Для пакетных `upsert` и `replace` отказ одной строки отменяет весь вызов
(ничего не записано), в ответе добавляется `"row": <позиция строки в
запросе>`. Значение `trigger`/`action`, которое не является списком, считается
непустым и выброшенным целиком (`index: null`, `reason: "not_list"`).

Условия — объект с одним списком, `all` или `any`; сохраняется ровно один из
них. Отказ (`part: "condition"`, `index: null`):

- `not_object` — `condition` непустое, но не объект (`[H]`, `"home"`, `1`);
- `not_list` — у объекта есть ключ, отличный от `all`/`any`, со значением не
  `null` (`{"mode": […]}`, `{"ALL": […]}`, `{"all": […], "note": "x"}`), или
  `all`/`any` — не список;
- `all_and_any` — оба списка непустые: движок проверяет один список, и
  какой из них имел в виду автор — догадка.

Пустой список рядом с непустым означает «нет условий» только со своей
стороны: сохраняется непустой (`{"all": [H], "any": []}` ⇒ `{"all": [H]}`).
Отсутствующие, `null`, пустые значения (`{}`, `[]`, `""`, `0`, `false`),
`{"all": null}` и пустые `all`/`any` — не отказ: у сценария нет условий.
Опустевший после очистки список условий отклоняется, потому что сохранённый
без условий сценарий срабатывал бы чаще, чем задумано.

**Частично годный список** сохраняется без выброшенных элементов, а
успешный ответ несёт `dropped` с тем же форматом; в ответе пакета у каждого
элемента есть `row`. Ответ без выброшенных элементов ключа
`dropped` не содержит.

Элемент `dropped`: `part` — `trigger` | `condition` | `action` | `params`;
`index` — позиция элемента в присланном списке (для условий — в списке
`all`/`any`; `null` для целого поля); `reason` — код из таблиц ниже.

`params` — объект; NaN, ±Infinity и числа вне диапазона `float` внутри него
сохраняются как `null` (шаблон берёт значение по умолчанию). `params` больше
4096 байт UTF-8 в компактном JSON после этой замены, а также вложенный глубже
предела рекурсии интерпретатора (порядка 1000 уровней — такой объект нельзя
обработать, даже если он укладывается в 4096 байт), не сохраняется, а ответ
называет это: `{"part": "params", "index": null, "reason": "too_large"}`.
Сохранение не отменяется — шаблон работает на значениях по умолчанию, и
редактор должен показать это автору.

Общие причины: `not_object` — элемент не объект; `unknown_kind` — неизвестный
`kind`; `over_limit` — первый элемент сверх лимита строки (триггеров 8,
условий 8, действий 20): одна запись на список, остаток списка не
просматривается, так что размер ответа ограничен при любом размере запроса.
Лимит записей `set`/`toggle`/`ramp` в строке — `MAX_WRITES=8`; превышение
отклоняет всё сохранение (`too_many_writes`, без `dropped`).

Числа: `NaN`, `±Infinity`, целые за пределами диапазона `float` (например,
литерал из 400 цифр — парсер JSON на плате принимает всё это) и логические
значения числом не считаются. Поле, для которого в таблице указано значение
по умолчанию («нет ⇒ …», «не число ⇒ …»), получает его; поле без такого
значения выбрасывает элемент с `bad_value`. Ни одно числовое поле не
приводит к ответу `error: "internal"`. Поля строки: `order` не число ⇒ 0,
`template_version` ⇒ 1, `end.after_s` вне 60..14400 или не число ⇒ `end` не
хранится.

Поля, общие для адресных элементов: `device` — `[A-Za-z0-9_.:-]{1,64}`
(`bad_device`); `cap` — `[A-Za-z0-9_.:-]{1,32}`, отсутствует ⇒ `on_off`
(`bad_cap`); `instance` — необязателен, тот же набор символов, что у `cap`
(`bad_instance`); смысл `instance` — §«Цель записи».

Триггеры:

| `kind` | Обязательно | Допустимо / как хранится | Причины |
|---|---|---|---|
| `state` | `device` | `cap`, `instance`; `op` ∈ `== != > < >= <= changed rises_above drops_below enters_range leaves_range motion_detected motion_cleared opened closed`, неизвестный ⇒ `==`; `value` для `enters_range`/`leaves_range` — `{min, max}` из чисел (обязательно); для `motion_*`/`opened`/`closed` не хранится; для остальных — как `value` у `set` (`null`, логическое, конечное число, строка до 256 символов, список/объект до 256 байт JSON), иначе `bad_value` | `bad_device`, `bad_cap`, `bad_instance`, `bad_value` |
| `time` | `at` — `HH:MM` | `days` — список 0..6 (пн = 0), прочие значения отбрасываются | `bad_value` |
| `sun` | — | `event` `sunrise` \| `sunset` (иное ⇒ `sunrise`); `offset` — минуты, обрезается до −180..180 (не число ⇒ 0); `lat` −90..90 и `lon` −180..180 — числа, необязательны; `days` — как у `time` | `bad_value` (`lat`/`lon` не число или вне диапазона) |
| `boot` | — | — | — |
| `every` | `minutes` 1..60 | — | `bad_value` |
| `button` | `device`, `gesture` ∈ `single double long long_release` | `input` `di_N` (неверный игнорируется) | `bad_device`, `bad_value` |
| `presence` | `event` `arrive` \| `leave` | — | `bad_value` |

Условия (`{"all": […]}` или `{"any": […]}`):

| `kind` | Обязательно | Допустимо / как хранится | Причины |
|---|---|---|---|
| `time_window` | `preset` `any`/`day`/`night` или `from` + `to` в `HH:MM` | — | `bad_value` |
| `weekday` | непустой `days` (0..6) или `preset` `workday`/`weekend` | — | `bad_value` |
| `mode` | `value` ∈ `home away night holiday` | — | `bad_value` |
| `state` | `device` | как триггер `state`, но без `changed` (⇒ `==`); `rises_above` ⇒ `>`, `drops_below` ⇒ `<`, `motion_detected`/`opened` ⇒ `== 1`, `motion_cleared`/`closed` ⇒ `== 0`; `for_s` ≥ 1 (до 86400) | `bad_device`, `bad_cap`, `bad_instance`, `bad_value` |

Действия (в `scene` допустим только `set`, остальные — `not_in_scene`):

| `kind` | Обязательно | Допустимо / как хранится | Причины |
|---|---|---|---|
| `set` | `device` | `cap`, `instance`; `value` — `null`, логическое, конечное число, строка до 256 символов или список/объект, чей JSON не длиннее 256 байт (иначе `bad_value`); `transition_s` > 0 ⇒ до 300 | `bad_device`, `bad_cap`, `bad_instance`, `bad_value`, `unknown_target`, `ambiguous_target`, `read_only` |
| `toggle` | `device` | `cap`, `instance` | как у `set` |
| `ramp` | `device`, `to` (число), `seconds` 1..300 | `cap`, `instance` | как у `set` + `bad_value` |
| `delay` | — | `seconds` — число, приводится к целому и обрезается до 1..300 (нет ⇒ 1) | `bad_value` |
| `scenario`, `scene` | `id` — `[A-Za-z0-9_.:-]{1,64}` | — | `bad_id` |
| `mode` | `value` ∈ `home away night holiday` | — | `bad_value` |
| `notify` | непустой `text` | обрезается до 240 символов | `bad_value` |
| `http` | `url` по политике §Outbound HTTP (статическая часть) | `method` `GET` \| `POST`; `body` до 2000 символов | `bad_url` |

### Цель записи: `device`, `cap`, `instance`

Действия `set`/`toggle`/`ramp` при сохранении сверяются с документом
устройств Алисы (`/etc/sa02m-alice/sa02m-alice-devices.conf`, переопределение
`SA02M_ALICE_DEVICES`; код — `sa02m_rules/device_index.py`). Цель записи —
только **умение** (`capabilities`) устройства; свойства (`properties`,
датчики) целью записи не бывают:

- `cap` без `instance` находит умение этого типа, если оно у устройства
  **одно**. Если умений типа несколько (у Carel `range` — скорость
  вентилятора и уставка), цель без `instance` неоднозначна —
  `ambiguous_target`;
- `cap` + `instance` находит умение этого типа с таким
  `parameters.instance` — тем самым, которое облако берёт из документа
  устройства при сборке сценария (`{"kind":"set","device":…,"cap":"range",
  "instance":<parameters.instance>,"value":…}`);
- не найдено — `unknown_target` (устройства нет в документе, у него нет
  такого умения или такого `instance`).

Привязка к диагностике LED и умение с `writable: false` возвращают
`read_only`. При раздельном обновлении Rules проверяет команды распознанного
LED по карте установленного драйвера. Если драйвер отсутствует, используется
карта установленной Алисы. Канал LED, которого нет в доступной карте,
возвращает `unknown_target`. Это относится и к прямой команде MQTT при
выполнении сценария. Перед публикацией Rules сверяет адрес с текущей картой
семейств MQTT. Состав и правила допуска описаны в
`alice-mqtt-mapping.md`. Отказ в допуске одного устройства сохраняет его
известный тип. Принятый LED на соседней строке получает защиту сразу.
При повреждении YAML сервис продолжает применять последнюю прочитанную карту.
Корректная смена типа или удаление устройства обновляет
карту. Отказ сохраняет последнее полученное значение в зеркале состояния.

Документ не читается (нет файла, битый JSON, не объект с `devices`) —
проверка целей пропускается, остальные правила действуют; предупреждение
пишется в журнал один раз, пока документ не станет читаемым. Читаемый
документ без устройств (`{"devices": []}`) — не «нечитаемый»: любая цель
записи в нём `unknown_target`.

**При выполнении** то же правило держит сервис (`RulesApp.pub`) на всех
путях записи — блочные действия, `Hub.set` в `type=code`, логические шаблоны,
событие `end`. Для устройства из документа неоднозначный тип без `instance`,
неизвестный `instance` и не перечисленный в документе `cap` **не
публикуются** — запуск получает `last_error` `"ambiguous target"` /
`"unknown target"`, никакого угадывания. Это верно для `set`, `toggle`,
`ramp` и `set` с `transition_s` (плавное изменение отклоняется до первого
шага); отказанная запись события `end` журналируется как
`"end write refused"` (§Engine v2); запись логического шаблона просто не
выполняется. `Hub.set` не принимает `instance`: запись в неоднозначный тип
из `type=code` — ошибка запуска. Сырой топик
`/devices/<device>/controls/<cap>/on` (без `instance`) остаётся только для
устройства, которого в документе нет совсем, и для любого устройства, пока
документ не читается.

### Типизированная запись: движок 3

`RulesApp.pub` для объявленного умения сохраняет исходную декларацию, `inverted`,
`carel_family` и `mode_map` из DeviceIndex. Перед MQTT использует общий
`sa02m_alice.client.converters.capability_yandex_to_mqtt`: режимы становятся
строками шины, RGB/HSV — hex, Kelvin — числом, toggle — `1`/`0`.
Неизвестный instance, read-only, неверный тип значения и выход за объявленные
границы не публикуются и дают ошибку запуска. Старый `on_off` 0/1 нормализуется
в boolean; конечные числовые строки старых range-сцен преобразуются в число
до проверки границ, decimal RGB/Kelvin и RGB `#RRGGBB` также сохраняются.
Сырые неописанные цели сохраняют прежний контракт выше.
У прямого Yandex/cloud dispatcher сохраняется прежнее ограничение range
до границ; сценарии проверяют абсолютное значение строго до converter.
Kelvin на шине целый: дробный шаг плавного перехода (`transition_s`,
`ramp` — движок округляет шаги до 0,01) адаптер округляет до целого Kelvin,
и уже это значение проходит строгую проверку окна. Действие `toggle` движка
на умение `devices.capabilities.toggle` пишет boolean (converter требует
строгий boolean); на любые другие цели — по-прежнему 0/1. Шаг плавного
перехода, который цель отклонила (вне границ, read-only, неизвестная цель),
пишется в журнал запуска (`last_error` = `ramp refused: <причина>`), и
оставшиеся шаги этого перехода не отправляются; переполненное окно записи
(8 за 10 с) по-прежнему только пропускает шаг. Если пакет `sa02m-alice` не
установлен или не импортируется (порванная установка), объявленная запись
отклоняется с причиной `converter unavailable`, а не `invalid capability value`.

**Совместимость сохранённых сценариев (1.0.7.28).** Новая семантика действует
для **всех** сценариев, в том числе сохранённых до обновления; режима
совместимости нет. Что меняется для цели, объявленной в документе устройств:

1. **Инверсия.** У привязки `inverted: true` запись сценария и зеркало
   состояния теперь проходят через инверсию, как у прямого управления Алисы.
   Сцена, которая раньше писала `1` в реле с активным низким уровнем и
   получала физическое «выкл», теперь получает физическое «вкл».
2. **Единицы порогов.** Объявленные `devices.properties.float` в зеркале —
   в единицах после `scale` (как видит Алиса и панель): давление ×7,50062
   (гПа → мм рт. ст.), TVOC ×1000 (мг/м³ → мкг/м³). Порог условия или
   триггера, записанный в «сырых» единицах шины, теперь сравнивается с
   преобразованным значением. Сырое имя контрола MQTT (`device`/`cap` = имя
   устройства и контрола шины) по-прежнему хранит исходные единицы.
3. **Запись вне границ не отправляется.** Абсолютное значение вне объявленных
   `range` / окна Kelvin / списка режимов отклоняется (ошибка запуска), а не
   публикуется как раньше.

Что проверить интегратору **до** обновления: сценарии, пишущие в реле с
`inverted: true` (развернуть значение действия); пороги по давлению и TVOC
(перевести в мм рт. ст. и мкг/м³); значения действий за пределами объявленных
границ (поправить действие или границы привязки). Сырые неописанные цели не
меняются.

Декларированные capability-ключи в зеркале хранят логические значения converter,
например `mode|thermostat: "cool"`, а сырой MQTT alias остаётся исходным.
События properties получают объявленные enum (`dry`/`leak`, `closed`/`opened`,
`not_detected`/`detected`). Числовые условия старых правил 0/1 продолжают
сопоставляться с clear/active состояниями по словарю общего converter.
Непригодный отчёт цвета, режима или toggle делает mapped значение неизвестным.
У `on_off` сохраняется прежняя интерпретация MQTT truthy/falsy; она не становится
строгой проверкой enum в этом обновлении. При совпадении raw alias и mapped
ключа владелец значения — mapped converter: один отчёт не создаёт два перехода.

Маркер 3 означает также точный выбор type + instance в прямых командах.
Для этого обновляются **оба пакета**, `sa02m-alice` и `sa02m-rules`, и затем
перезапускаются их сервисы. До установки companion облако оставляет повторные
типы capability и новые типизированные действия недоступными для записи.
Сама публикация облачной версии не обновляет контроллер и не подтверждает
работу конкретного физического MQTT-драйвера. Проверки на mock MQTT не заменяют
приёмку оборудования после отдельно разрешённого firmware rollout.

Логические шаблоны называют записываемое умение именем его `instance`.
Такое имя-псевдоним есть только у умений, которые шаблоны ЗАПИСЫВАЮТ, —
`brightness`, `temperature_k` и `fan_speed` (`device_index.WRITE_ALIASES`;
`fan_speed` пишет `air_quality_ventilation` в `range` с `parameters.instance:
fan_speed`, в том числе 4TO6DI с `range_scale`): имя указывает
на умение `<тип>|<instance>`, если этот `instance` носит ровно одно умение
устройства и у устройства нет умения-типа или свойства с тем же именем
(свойство всегда важнее). Так память яркости и диммирование `switch_light`
пишут в умение `range` с `parameters.instance: brightness`. Имена, которые
шаблоны ЧИТАЮТ как датчики (`temperature`, `humidity`, `co2`,
`illumination`, `contact`, `motion`), псевдонимом не бывают никогда:
уставка `range` `temperature` кондиционера не читается термостатом как
температура в комнате, а её изменения не считаются показаниями датчика.

**Чтение состояния.** Сообщение на топике из документа обновляет все ключи,
привязанные к нему: тип умения (если умение этого типа одно),
`<тип>|<instance>` для умения с `instance` и `instance` свойства
(`temperature`, `motion`, …). Триггер/условие `state` с `instance` реагирует
только на своё умение; неоднозначный тип без `instance` не срабатывает
никогда. Точная пара, объявленная дважды (`ambiguous_target`), не хранит и
значения: её отчёты в зеркало под этим ключом не попадают. Свойство адресуется `cap` = его `instance` (так облако и собирает
триггеры по датчикам). Топик, привязанный в документе только как свойство,
вдобавок доходит до сырого пути — `device`/`cap` = имя устройства и контрола
MQTT: на нём работают счётчики кнопок `di_N_*`, классификатор фронтов `di_N`
и триггеры по сырому имени. Топик умения обновляет сырое имя в зеркале
состояния без срабатываний.

### Частичное обновление

Одиночное сохранение с `id` существующего сценария, в котором нет ни одного
из `trigger`, `condition`, `action`, `code`, `template`, `params` (`null` —
то же, что «не прислан»), меняет только присланные ключи (`name`, `enabled`,
`order`, `type`, `end`, …) и сохраняет остальное тело сценария — так кнопка
«включить/выключить» облака (`{id, name, enabled, type}`) не трогает
триггеры и действия. `name` в частичном обновлении не обязателен. Тело, в
котором хотя бы один из этих ключей не `null`, — полная замена строки. Цели
записи при частичном обновлении повторно не сверяются (документ устройств
мог измениться — выключение сценария это не блокирует). Строки пакетных
`upsert` и `replace` — всегда полные тела: частичного обновления в пакете
нет.

### Сброс к заводским настройкам

Решение Оператора 2026-11-04. Сброс настроек
(`etc/sa02m-factory-reset-runner.sh`, этап стирания данных владельца; механизм
— `homekit-bridge.md` §14 «Статус исполнения») делит хранилище так:

- **остаётся** `scenarios.json` — сценарии, библиотека, переменные. Это
  настройка, как список устройств MQTT;
- `runs.json` **заменяется пустым журналом** (`store.empty_journal()`: ни
  запусков, ни очереди уведомлений, ни последнего запуска и ошибки у
  сценариев). Пустой журнал, а не удаление: без `runs.json` движок при старте
  перенёс бы в новый журнал запуски из документа старше 1.0.6.41, если тот их
  ещё несёт (§«Store», миграция); с пустым журналом переносить нечего, и
  движок только очищает документ;
- `logic_state.json` **удаляется** — шаблоны начинают с чистого состояния;
  последствия — §«Состояние шаблонов между перезапусками» (правило, включившее
  актор до сброса, больше не считает его своим — как после обновления на
  1.0.7.29);
- `http-allow.json` **удаляется** — это разрешение прежнего владельца обходить
  политику HTTP (loopback, link-local; §«Outbound HTTP»). Расширение политики
  принадлежит тому, кто его дал; адреса LAN работают и без списка. Сохранённый
  сценарий, обращающийся к такому хосту, получает отказ (`last_error`), пока
  новый владелец не разрешит хост снова.

Порядок. Служба `sa02m-rules` останавливается первой (при остановке она
записывает оба файла из памяти) и проверяется остановленной; не остановилась —
сброс отказывает (`E_APPLY`), ничего не стёрто, настройки откатываются. Потом
стирание и проверка результата (журнал равен пустому, оба файла отсутствуют);
несовпадение — ещё один проход (облачный `ack_notify` пишет журнал из другого
процесса), затем отказ. Служба запускается снова, только если работала до
сброса; запущенная вручную во время сброса — останавливается и стирается ещё
раз. Ничего из этих файлов не попадает в журнал отката сброса (он остаётся на
плате), в резервную копию перед сбросом и в журнал сброса.

Не стирается: флаг `scenarios.json.run`, временные `.rules-*` (их может
писать параллельный писатель), `last_run` / `last_error` внутри документа
старше 1.0.6.41, который движок ни разу не перенёс, — читатель видит их до
первого старта движка, при старте движок убирает их из документа. Сохранённые
сценарии несут HTTP-цели и тела прежнего владельца — их правит или удаляет
новый владелец.

Проверка: строка реестра `factory-reset-runner` (случаи R1–R9),
`opt/sa02m-rules/tests/test_factory_reset_state.py` (строка `py-unit-rules`).

---

## Engine v2

Linked from the cloud's own contract («State operators», cloud commit `5e26fff`,
cloud #125): renaming this heading or the «State operators» paragraph below
breaks that link — tell the cloud session first.

Non-blocking scheduler (heap of timers, cancel-by-key generations).
`RUN_S=30` counts **execution** only — scheduler waits are excluded. For
`type=code` it is a hard wall-clock deadline on the body itself
(`code_runner._Deadline`: `signal.setitimer`/SIGALRM on the daemon's main
thread, a `sys.monitoring` line clock elsewhere on CPython ≥ 3.12 — both
keep raising once expired, so a bare `except:` cannot ride them out; the
last-resort `sys.settrace` clock fires once, and `REARMING_MECHANISMS` in
`code_runner` is the one home of that boundary): an expired body aborts
with `last_error="timeout"` — journaled even when the body swallowed the
raise — and the engine keeps ticking. Memory:
`MemoryMax=32M`, bounded heap/rings/trackers (`HEAP_MAX=4096`).

Threading: the service applies MQTT messages on its main thread — paho's
network thread only enqueues (`INBOX_MAX=4096`; overflow is dropped and
logged) and `tick()` drains the queue in arrival order before timers.

Triggers (`kind`): `state`, `time`, `sun`, `boot`, `every` `{minutes}`,
`button` `{device, input?, gesture}`, `presence` arrive/leave on
`Vars.home_mode`. Fields and limits of each kind: §«Проверка при сохранении».

`sun` считается по собственным `lat`/`lon` триггера, если они есть, иначе по
координатам платы (`/etc/sa02m-alice/location.json`, затем
`/etc/sa02m/location.json`, затем `SA02M_LAT`/`SA02M_LON`); `days` (0..6,
пн = 0) ограничивает дни недели так же, как у `time`.

State operators: level `== != > < >= <=` (a level is judged on each new
value — a repeat of the current value is not re-judged, an unknown reading is
not judged at all — including the first value observed after the engine starts
or after an unknown reading); edge `changed` /
`rises_above` / `drops_below` / `enters_range` / `leaves_range` (fire once
per crossing). `changed`: the first value observed after an engine start (the
retained MQTT snapshot) is the baseline and never fires — only values arriving
on the state topics count as observed, never the engine's own writes (a `boot`
scenario that sets the device before its snapshot arrives does not make that
snapshot a change); the trigger fires on each later value that differs from the
previous one. So the echo of a `boot` write depends on arrival order at start:
boot write → snapshot → the bridge's echo of the write fires `changed` once
(snapshot → echo is a real observed change); snapshot → boot write → echo
fires nothing (the echo equals the engine's mirror and is dropped as a repeat).
Version-scoped: boards below 1.0.6.54 evaluate `changed` as a level that
always holds, so every engine start (service restart, update, reboot) fires
every `changed` scenario once. Events `motion_detected` / `motion_cleared` /
`opened` / `closed`.

Неизвестное значение. Показание, которое разбирается как число, но не
является конечным (значения из абзаца «Числа» §«Проверка при сохранении»,
кроме логических), означает «значение неизвестно»: зеркало состояния получает
`None`, и на этом переходе не срабатывает ни один триггер. Шаблоны
`type=logic` пропускают такое значение как отсутствующий датчик. Так ведёт
себя, например, неисправный датчик Carel, который публикует `"nan"`. Следующее
настоящее показание — первое наблюдение, как после старта движка: уровни его
оценивают, а `changed`, операторы фронта и удержание `for_s` берут его за
базу. Условие состояния судит неизвестное значение так же, как ещё не
увиденное после старта: `x != 5` при неизвестном `x` выполняется, `x > 5` —
нет (удержание `for_s`, заведённое при перезагрузке документа, — так же). В
журнал службы пишется не более одной строки на топик; память о топиках —
256 штук и не сбрасывается, так что 257-й и следующие новые топики строки
не получают. Тест:
`opt/sa02m-rules/tests/test_message_numeric.py`.

Отказ шага не останавливает службу. Исключение при разборе одного
MQTT-сообщения, в шаге `tick()` (перечитывание документа, таймеры, опрос
статуса шаблонов, запуск по `.run`) или в `on_boot()` записывается в журнал
службы и не завершает процесс: при первом отказе — с трассировкой, дальше —
выборочно. Строку сценария, которую нельзя взвести, движок выключает целиком
до изменения этой строки в документе: её не запускают ни таймеры, ни
часовые триггеры (`time`, `sun`), ни триггеры состояния, `boot`, кнопок и
присутствия, ни ручной запуск (`run_now`, команда сцены, вызов дочерним
сценарием), а `last_error="not armed: …"` остаётся видимым. Остальные строки
взводятся — и при горячей перезагрузке документа, и при старте. `SIGTERM`
по-прежнему останавливает службу. Тест:
`opt/sa02m-rules/tests/test_loop_guards.py`.

**Пробел деградации, названный:** служба остаётся `active`, даже когда шаг
отказывает постоянно (например, `engine.tick` на сохранённом триггере `sun` с
нечисловым `offset`). Тогда таймеры и часовые триггеры стоят, буфер прогонов
не сбрасывается в журнал, а снаружи отказ виден только в журнале службы.
Сигнал наружу — retained-флаг здоровья / `meta/error` через уже существующий
крючок (абзац «Availability gap, stated» в §MQTT mirror). Это отдельная
доработка, в текущую версию она не входит.

Button gestures: `single` / `long` / `double` from bridge counters
`di_N_short` / `di_N_long` / `di_N_double` (`docs/MQTT_TOPICS.md`) — a
gesture fires only on an observed **increment**; a decrease is a counter
reset (module reboot / firmware upgrade) and re-baselines silently; the
uint16 wrap 65535→small counts as one press. Edge-classifier fallback on
`di_N` fronts (long ≥ 500 ms, double ≤ 400 ms; classifier muted 10 s after
counters). `long_release` is classifier-only. No fire on service start.

Actions: `set` (optional `transition_s`), `toggle`, `ramp` (cancellable;
a direct write cancels), `delay`, `scenario`, `scene {id}`, `mode`
(sets persisted `Vars.home_mode`), `notify`, `http` (target policy below).

End: `{after_s, mode: "off"|"restore"}`. `off` turns off what the run
turned on; `restore` re-applies the pre-run snapshot; re-trigger resets.
End writes bypass the global write-rate window (8 writes / 10 s) so the
safety auto-off lands under unrelated traffic; a refused end write (bad
name) is journaled as `last_error="end write refused"`, never dropped
silently. The mirror control `end_after_s` carries `after_s` while the
timer is armed and `0` once it fired or a re-trigger reset it — it does
not count down (it was `remaining_s` in 1.0.6.37–38, a name that promised
a countdown the engine never published).

### Outbound HTTP (`http` action, sandbox `Http`)

One policy for both (`sa02m_rules/http_guard.py`), **aligned with the cloud
half** (decision 2026-09-09 — the two must refuse the same set, or a
scenario the cloud accepts dies silently on the board).

**Refused** — the request is never sent, `last_error="http err refused: …"`:
a scheme other than `http`/`https`; a URL longer than **500 characters**
(judged before any resolve); `user:pass@` (whatever the target, including an
allow-listed one); loopback, link-local (169.254.169.254 included),
multicast, reserved, unspecified and `0.0.0.0/8` addresses; the name
`localhost` and the whole `.localhost` tree. Addresses are recognised in
every spelling a resolver accepts, so `2130706433`, `0177.0.0.1`, `127.1`,
`[::1]` and `[::ffff:127.0.0.1]` are all caught as loopback. An IPv6 form
that CARRIES an IPv4 address — mapped, 6to4 (`2002::/16`) and Teredo
(`2001::/32`) — is judged on the address it carries, so `[2002:7f00:1::]`
is loopback while a wrapped LAN address stays allowed.

**Allowed:** the operator's own LAN — RFC1918 and IPv6 ULA targets (a NAS, a
panel, another board). Reaching an unintended LAN service is accepted risk;
the compensating fences are the ones below.

**Fences the cloud half does not have:** the host is RESOLVED and the answer
judged (a public name aimed at loopback is refused), and every redirect hop
is re-checked — at most 3 hops. **At most 8 requests per engine run**
(`store.HTTP_PER_RUN_MAX`), shared by the `http` action and the sandbox
`Http` and spanning nested `scenario`/`scene` children: the 9th is refused
with `last_error="http cap"` / `"http err http cap"`. Stated exactly: the
cap counts *calls*, a policy-refused call spends the budget like any other
(so a run cannot probe by looping over refused targets), and each call may
still follow up to 3 redirect hops — 32 network requests is the arithmetic
ceiling of one run. Response bodies are read up to 64 KiB and never
returned to a scenario (only the status); 5 s timeout.

The operator allow-list `/etc/sa02m-rules/http-allow.json`
(`{"hosts": ["127.0.0.1", "hooks.example"]}`; absent/malformed ⇒ empty,
override path `SA02M_RULES_HTTP_ALLOW`) is now the way to **permit** a
refused target — a loopback or link-local host named deliberately.

The store applies the static half (no DNS: literal addresses in any
spelling, the loopback names, userinfo, length, scheme) at validation and
drops such actions from the row; the engine re-checks with resolution at
request time. Known limit: the name is resolved once for the check and again
by the connect — a DNS answer that changes between the two is not defended.

### Restricted Python (`type=code`)

Denylist sandbox on the AST: no import/class/lambda/async/yield/global,
no `_`-prefixed name or attribute, no `open`/`exec`/`eval`/`getattr`
family, and no `.format`/`.format_map` on any receiver (a format string
walks attributes the AST cannot see — `'{0._state}'.format(Hub)` reached
the whole object graph in 1.0.6.37–38; `%` formatting stays). Env:
`Hub` (`get`/`set` — names charset-checked, `MAX_WRITES` per run), `Cron`,
`Notify`, `Http` (policy above, `HTTP_PER_RUN_MAX` per run), `Vars`, `math`
and a few builtins. Bound by the `RUN_S` deadline above. Empty
`__builtins__`.

`Vars` хранит только конечные числа. `Vars.set` со значением, в котором есть
`NaN` или `±Infinity` (на любой глубине), отказывает исключением — не
пойманное телом, оно становится ошибкой прогона — и ничего не сохраняет.
Такое значение, попавшее в `Vars` изменением уже сохранённого объекта
(например, `Vars.get('l').append(math.nan)`), хранится как `None`, а прогон
завершается ошибкой; документ с `Vars` на диске остаётся строгим JSON, в том
числе при сохранении посреди прогона (`Vars.home_mode`). Размер значения
ограничен `VARS_NODE_MAX` узлами (`code_runner.py`): большее `Vars.set`
отклоняет, а проверка при сохранении отбрасывает (хранится `None`) с ошибкой
прогона. Проверка — один линейный проход; дедлайн `RUN_S` её не покрывает
(она идёт после тела и на пути сохранения движка), поэтому её стоимость
ограничена размером значения, а не временем. Тест:
`opt/sa02m-rules/tests/test_non_finite_consumers.py`.

The shared `library` and the scenario body execute in **one** namespace, so
a function defined in the library sees the env (`Hub`, `Notify`, …) and the
library's other functions — as does a comprehension in the body. Before
1.0.6.41 they were separate globals/locals and any such call raised
`name 'Notify' is not defined`.

Conditions: `time_window` presets `day`/`night` (sun), weekday
`days`/`workday`/`weekend`, `mode` via `Vars.home_mode`, `state` `for_s`.

Unknown `logic` template names are **stored** (the cloud catalog may be
newer) and rejected at run time with `last_error="unknown template"`.

### Logic templates (this engine)

`switch_light`, `motion_light`, `circadian`, `thermostat`,
`humidity_fan`, `co2_ventilation`, `air_quality_ventilation`, `humidifier`, `away_home`
(`sa02m_rules/logic_templates.py`). Cloud catalog ids that are not in
this tuple stay in the store and do not run.

`switch_light` и фиксируемый выключатель: при `switch_type` `latching` или
`auto` изменение `on_off` выключателя **ставит группу света в положение
выключателя** — 1 включает (яркость по `memory`: последняя яркость диммера,
`memory: false` — без записи яркости; яркость пишется, если у светильника
есть умение яркости — §«Цель записи»), 0 выключает. Светильник, который уже
в нужном положении, не трогается: свет, включённый из приложения, остаётся
включённым, когда выключатель переходит в 1. Первое значение после старта
(снимок MQTT) и повтор того же значения ничего не делают. Кнопочный
выключатель (жесты `di_N`, в том числе при `auto`): одиночное
нажатие переключает группу, двойное выключает, долгое — диммирование.

### Room-air logic (engine 4)

`air_quality_ventilation` requires engine 4; typed per-instance actions retain
minimum engine 3. Its catalog and parameter contract live in cloud
`docs/contracts/scenario-templates.md`. Sensor slots read logical `co2`,
`humidity`, `tvoc`; DTV TVOC is converted from mg/m³ to µg/m³ by its existing
property `scale: 1000`, never treated as an IAQ index. Fan writes use logical
`fan_speed` percentages through the capability binding (including explicit
4TO6DI `range_scale: 0.1`), and separate `on_off` power.

Float properties use the same declared scale as the Alice/UI converter;
raw MQTT aliases keep their original units. A finite payload that becomes
non-finite after scaling is unknown. Receipt callbacks refresh sensor age
even when its value is unchanged, without manufacturing a state edge.

The engine tracks fresh reports per configured sensor/property. Any high
reading sustained for boost_delay_s starts boost; every configured reading
must be fresh and below its lower threshold for settle_s before the original
fan power and speed are restored — also after a service restart or a
same-template edit (§«Состояние шаблонов между перезапусками»). Missing, non-finite and stale readings pause
transitions instead of being interpreted as clean air. Manual actor changes
pause that fan and discard its old restore snapshot. Optional smoke sensors
or a fan fault inhibit comfort writes and discard saved restores. Status
controls are boost, sensor_stale, inhibited and invalid_params. The engine
also checks bounds before this template writes, including direct board-side
configuration that did not pass the cloud wizard.

Вентилятор без умения скорости (только реле `on_off`) или со скоростью, о
которой ещё не было отчёта, форсируется одним включением: снимок хранит
питание, а скорость — когда она известна; скорость, пришедшая позже, и есть
исходная (шаблон её не писал), с этого момента пишется и форсированная
скорость. Восстановление пишет только то, что было в снимке. Вентилятор, чьё
питание неизвестно, не трогается. `boost` = 1, только пока хотя бы один
вентилятор этим правилом действительно включён (запись принята или значение
уже на месте); активное правило без единой принятой записи — `boost` = 0.

Motion-light timing starts after all sensor inputs clear. Repeated unchanged
clear reports do not extend the timer; fresh motion cancels it. Night fixtures
receive the configured brightness before power. A daytime-only rejection
never arms a timer against an unrelated manually lit fixture. Direct manual
power/brightness changes pause automation just like the configured wall switch.
Logic templates consume the converter's shared event vocabulary, including
motion `detected` / `not_detected`. Thermostat window interlocks accept the
declared `open` property (`opened` / `closed`) and retain legacy `contact` input.

### Состояние шаблонов между перезапусками

`sa02m-rules` перезапускается при каждом обновлении (`etc/sa02m-update-runner.sh`).
Состояние, которое нужно шаблону, чтобы потом отменить собственное действие,
хранится на диске: `/etc/sa02m-rules/logic_state.json` рядом со store
(`store.logic_state_path`; дерево `ReadWritePaths` единственное доступное на
запись). Что хранится:

- `air_quality_ventilation` — активность форсирования, снимок
  питания/скорости каждого вентилятора и паузы ручного приоритета;
- `motion_light` — «свет включён этим правилом». При создании экземпляра
  со светом «включён» таймер выключения взводится заново (`off_s` от старта),
  **только если ни один датчик в зеркале не показывает движение** — то же
  условие, что у отчёта «движения нет»: источник, который после перезапуска
  своё состояние не присылает, свет выключит, а правка параметров при уже
  известном «движение есть» свет в занятой комнате не гасит (таймер начнётся,
  когда движение пропадёт). Отчёт «движение есть» таймер снимает, как обычно.
  Ещё хранится ручная блокировка (настенный выключатель или ручное изменение
  света) с её сроком: после правки или перезапуска во время блокировки
  взведённый заново таймер свет не выключает, блокировка кончается в свой срок;
- `away_home` — список выключенного уходом («Я дома» включает его обратно);
- `thermostat`, `humidity_fan`, `co2_ventilation`, `humidifier` — флаг
  «включено этим правилом» (у `humidity_fan` ещё момент включения, от которого
  считается `max_run_min`, и пауза после него). Эти шаблоны переключают актор
  только на пересечении порога, поэтому без флага актор, включённый до
  перезапуска, ими не выключался, а у термостата не действовали блокировки по
  окну и по устаревшему датчику.

**Сверка флага с актором.** Восстановленный флаг «включено» сверяется с первым
отчётом каждого актора после старта (`on_off`): хотя бы один отчёт «включено» —
флаг остаётся, и правило выключит актор, когда сработает условие выключения
или блокировка; «выключено» от всех акторов — флаг снимается (актор
выключили, пока служба стояла), и следующее пересечение порога включит его
снова. Пока сверка не закончена, флаг остаётся «включено». Последствие: актор
без отчёта о состоянии (нет топика состояния) держит флаг «включено» до
решения самого правила: если такой актор на деле выключен, правило не включит
его, пока не выполнится условие выключения (термостат — пока в комнате не
станет теплее уставки с гистерезисом). Любое
переключение самим правилом сверку заканчивает. При правке параметров того же
шаблона сверка берёт уже известные значения из зеркала. Правка, меняющая
акторы термостата (`heaters`/`coolers` или режим `heat`↔`cool`), переносит флаг
на новый набор акторов; убранные правкой акторы остаются как есть. Термостат,
восстановленный «включённым», у которого первый отчёт температуры приходит
позже первой оценки (5 с после старта), выключает актор по устаревшему датчику
(`safe_off`) и включает снова после отчёта и `min_off_s` — один лишний цикл
реле на перезапуск при медленном брокере, в безопасную сторону.

Свежесть показаний и часы задержек `air_quality_ventilation` не хранятся:
после старта каждое показание снова должно стать свежим, прежде чем шаблон
что-то переключит. Сроки пауз ручного приоритета (`air_quality_ventilation`,
блокировка `motion_light`) и момент включения
`humidity_fan` — время по часам платы (`time.time`): плата, чьи часы после
загрузки отстают до синхронизации NTP, держит такую паузу дольше, пока часы
не догонят.

Запись атомарная (tmp + fsync + rename; временный файл удаляется и при
прерывании, в том числе по SIGTERM). Изменения копятся и пишутся с той же
каденцией, что журнал запусков: через `RUNS_FLUSH_S` после первого
несохранённого изменения, при каждом принятии документа и при остановке
службы (`RulesApp.stop()`, SIGTERM). Исключение — включение актора пороговым
шаблоном (флаг «включено этим правилом» становится истинным): оно пишется
сразу, но не чаще раза в `RUNS_FLUSH_S` — следующее включение внутри этого
окна (правило, которое быстро включает и выключает) ждёт обычной каденции;
выключение (флаг снимается) всегда ждёт каденции. Шаблон без состояния, которое стоит помнить (свежий экземпляр), записи
не имеет. **Что может потерять сбой** (аварийное завершение, не штатная
остановка): прочие изменения последних `RUNS_FLUSH_S` секунд, в том числе
включение, отложенное ограничением выше. Последствия:
снятие флага «включено» (актор выключен правилом) теряется — после старта
правило снова считает актор своим и сверяет его с отчётом; снимок
`air_quality_ventilation`, взятый в эти секунды, теряется — после старта
форсирование начнётся заново и снимет уже форсированное состояние как
исходное; свет по движению, включённый в эти секунды, правилом не выключится
до следующего движения; список «не дома» теряется. Чтение — при создании экземпляра: после перезапуска службы
и после правки сценария, если у того же `id` тот же `template` (правка
параметров). Другой шаблон под тем же `id`, выключение (`enabled: false`) и
удаление сценария удаляют его запись: новое создание начинает с чистого
состояния. Сброс к заводским настройкам удаляет весь файл (§«Сброс к заводским
настройкам»). Выключение или удаление правила **не возвращает** акторы: форсированный
вентилятор, включённый свет или нагреватель остаются как есть (так было и
до 1.0.7.28). Вентилятор (`air_quality_ventilation`) или свет/розетка
(`away_home`), убранные правкой из параметров, из снимка выпадают.
**Отказ безопасен:** нечитаемый, повреждённый или чужой по формату файл
игнорируется целиком, неверная запись одного сценария — только она; в обоих
случаях предупреждение в журнале службы (`journalctl -u sa02m-rules`), шаблон
стартует с чистого состояния, служба не падает. **Привязка к плате:** в файле
`machine` — sha256 от `/etc/machine-id` (сам идентификатор не копируется);
файл с отметкой другой платы или без отметки игнорируется целиком с тем же
предупреждением; файл с пустой отметкой (донор, у которого machine-id уже
обнулён для съёмки образа) — тоже, на плате, у которой есть machine-id (плата
с пустым или нечитаемым machine-id свою пустую отметку принимает). Клон, при
съёмке которого machine-id сброшен, снимок донора не подхватывает. Съёмка с
`--no-id-reset` (`tools/imaging/stream-after-cleanup.sh`, `make-image.sh`;
только тестовые снимки) сохраняет machine-id донора: отметка совпадает, и такой
клон снимок подхватит — этот путь закрывает только ручной шаг 2d процедуры
золотого образа (`docs/deployment.md`); то же ограничение у привязки HomeKit
(`tools/imaging/patch-firstboot-image.sh`). Файл 1.0.7.28 отметки не имеет: после обновления с
1.0.7.28 шаблоны один раз стартуют с чистого состояния. Неудачная запись (диск
только для чтения, нет места) оставляет состояние в памяти и повторяется
раз в `RUNS_FLUSH_S`.
Проверка: `opt/sa02m-rules/tests/test_logic_persistence.py` (строка реестра
`py-unit-rules`).

---

## MQTT mirror

Virtual device `/devices/sa02m-rules-<id>/controls/*`: retained STATE the
engine publishes — `rule_enabled`, `end_after_s`, `blocked_by_switch`, plus
template-specific fields — never written by anyone else. Writes from the
engine to field devices go to `<topic>/on` with **no retain**, same
rule as `mqtt_set.cgi`. Capabilities marked `writable: false` on the
Alice document are not written.

**`run` — the ONE command control (1.0.6.41).** `…/controls/run/on` (no
retain) is the single inbound topic under this prefix and the seam the Alice
scene switch commands through (`alice-mqtt-mapping.md` §Scene devices):

| Payload | Effect |
|---|---|
| `1` / `on` / `true` | run the scene — `run_now`, `source="external"` |
| `0` / `off` / `false` | switch off every `on_off` output the scene's definition sets to a truthy value, and cancel a pending `end` (`end_after_s` → 0) |
| any other value, the empty payload included | ignored — nothing runs, nothing is switched off; one journal WARN per topic, then sampled |

Payloads are compared after trimming surrounding whitespace, case-insensitively.
A retained `run/on` replayed by the broker is never executed (1.0.7.36): the broker replays it on
every reconnect of the engine, so it is dropped with a journal WARN. The
retained state mirror (`…/controls/<name>` without `/on`) is still consumed.

The HomeKit bridge sends only `1` (a momentary switch, `homekit-bridge.md`
§7); the off verb is never sent from HomeKit.

Both verbs answer **only for a row that exists, is `scene`-typed and
enabled** — a `block`/`logic`/`code` id, an unknown id or a disabled scene is
a no-op, so the LAN reach of this topic is narrower than the cloud's
type-agnostic `run_now`. Both spend the same `MAX_WRITES` / rate window as
any run, and journal a record (`source="external"`; the off verb carries
`reason: "off"`). Off does NOT replay a `restore`-mode scene's pre-run
snapshot: that snapshot lives in the end timer this cancels, and «выключи»
means off. `RulesApp.pub` **refuses** to publish any `/on` under
`sa02m-rules-*`, so a stored action naming a scenario device cannot command
the engine through the broker.

**Availability — `/devices/sa02m-rules/meta/error`.** With the engine down a
`run/on` publish lands on the broker and nobody consumes it (no retain), so the
engine publishes ONE retained device-level flag, the bridge/telemetry pattern
(`docs/MQTT_TOPICS.md` «Last Will»): one flag for the whole engine, not one per
scene, because MQTT allows one will per connection. `sa02m-rules` carries no
dash, so it is never a scenario device.

| When | Payload (retained, QoS 1) |
|---|---|
| crash, kill, lost socket — the will, armed before `connect()` | `r` |
| every accepted CONNACK, **after** the command subscription went out | `""` |
| graceful stop (SIGTERM), before the network loop stops | `r` |

The reader is the Alice registry: while the flag is non-empty a scene switch
answers `ERROR / DEVICE_UNREACHABLE` and publishes nothing
(`alice-mqtt-mapping.md` §Scene devices). Validating:
`tests/test_availability.py` (through `main()`: will before connect, online
after the subscribe and only on CONNACK rc 0, offline on SIGTERM; arming and
marks fail-soft — the flag is advisory, running scenarios is the job).
Residuals, named — each leaves the flag reading «up» while no command runs:

- **No flag at all** reads as up. An engine that has not connected since the
  broker lost its retained store (the image-prep step erases `mosquitto.db`)
  leaves none.
- **Engine died while the broker was down**: the will has no broker to fire
  on, and the restarted broker serves the last retained `""`.
- **Session, not execution**: the flag says the engine's MQTT session is
  alive. An engine whose main loop is stuck (one long C call inside a `code`
  scenario) still reads as up; the command waits in its bounded inbox
  (`INBOX_MAX`) and runs late, or is dropped when that is full.

---

## Deploy / restart

Unit (`etc/systemd/system/sa02m-rules.service`): `User=root`,
`NoNewPrivileges`, `ProtectHome`, `PrivateTmp`, `ProtectSystem=strict` with
`ReadWritePaths=/etc/sa02m-rules` (the store — document, journal and logic-template state — is the
only writable tree),
`MemoryMax=32M`; pinned by `test_security.py::UnitHardeningTests`. No
`WatchdogSec=` — the daemon does not link systemd, the time bound on
scenario code is in-process (above). A missing `paho-mqtt` (optional
install tier) is an intentional standby: `exit 0`, no restart storm.

`sa02m-rules` holds `/opt/sa02m-rules` in memory; `sa02m-cloud-control`
and `sa02m-alice-client` import `sa02m_rules.store`. After a `/opt`
refresh, restart the whole set — otherwise a cloud push silently drops
`trigger`/`end` (bench 1.0.6.37). Runbook: `docs/deployment.md`.
OTA/offline from **this** release emit the restart set; the **next**
update after 1.0.6.37 is the first one that actually consumes it
(previous runner applies the pack).
