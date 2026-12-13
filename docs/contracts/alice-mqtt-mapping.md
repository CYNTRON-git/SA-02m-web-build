# Contract: Alice ↔ MQTT mapping (SA-02m)

Machine-facing contract for `opt/sa02m-alice`. Human overview:
`docs/ALICE_INTEGRATION.md`.

## Topics

- State subscribe: `/devices/<id>/controls/<name>` (Wiren Board MQTT shape).
- Command publish: `/devices/<id>/controls/<name>/on` — payload `"0"` / `"1"` /
  numeric string; **no retain** on writes (same rule as `mqtt_set.cgi`).
- The retained burst on a NEW subscription is **cached but never reported**:
  retained values fill the state cache (the query fan-out answers from it, so a
  freshly started client has state immediately), and only the outbound
  `device_state` event is suppressed until that subscription's settle window
  elapses. Caching them was the 1.0.6.16 fix — dropping them left every sensor
  empty in the Alice app until the bridge happened to republish. The rule is
  **per subscription, not per connect**: it covers the burst after Socket.IO
  connect, the burst for a topic a reload newly subscribes (a bounded grace
  window per added topic, `RETAINED_GRACE_S`), and the burst after the client
  re-subscribes on a broker reconnect (§Broker reconnect).

### Optional public camera stream

In the board panel select **Видеокамера** and enter the address in **Публичный HLS-поток для Алисы**. An empty field keeps an existing motion-only camera working. Clearing the field removes the video capability after refreshing devices in Yandex. Existing motion bindings and the camera name are preserved. A camera without any bindings disappears from Yandex discovery. Turning off **Показывать в Алисе** also revokes stream access for an already discovered camera.

The operator supplies an already shareable, externally accessible HTTPS playlist. Use HLS with H.264 video up to 1920×1080 and AAC audio. The source must serve the playlist as `application/vnd.apple.mpegurl` and allow the player origin `https://yastatic.net` with CORS. The board does not fetch, record or relay the stream. The mapping stores a public address. Credentials, signed links and fragments are unsupported. Numeric cache versions such as `?v=2` and `?version=1.2` are accepted.

Only the Yandex discovery profile declares the non-retrievable, non-reportable `devices.capabilities.video_stream`. Only a `get_stream` action that requests `hls` returns the source URL. Camera URLs are omitted from the optional Home API catalogue and command receipts. Only the board panel edits the source. No MQTT topic is required for video. Motion is independent and retains its normal topic. [Yandex video_stream contract](https://yandex.ru/dev/dialogs/smart-home/doc/ru/concepts/video_stream)

## Binding inventory — what the picker may offer (1.0.6.38)

`www/network_config/cgi-bin/sa02m_alice_topics.cgi` answers two shapes off the
same builder, so they can not disagree about what is bindable:

- no query → the flat `{ok, source, topics[], count}` every pre-1.0.6.38
  caller expects (`sa02m_alice/config/topics.py: list_mqtt_topics`);
- `?format=inventory` → the structured device/channel tree the «Умный дом»
  channel picker groups by COM port → module → DI/DO/AI/AO
  (`sa02m_alice/config/inventory.py: build_mqtt_inventory`).

The flat list is a PROJECTION of the inventory (`inventory_topics`): every
enabled channel and sub-channel, sorted. Both are file reads only — the bridge
yaml plus the live records in `/run/sa02m-modbus-mqtt` and its `_roster.json` —
so the picker works with no gateway and no bus. The picker and AHU catalogue match
the full MQTT ID against the record's `device` field, including IDs such as
`carel-floor/unit`. Legacy flat records can supply the ID in their filename.

- an MR-02m's channel set comes from its **`module_type`**, never from whether
  the yaml author wrote a `channels` block (`MR02M_MODULE_TYPES`, a pinned copy
  of the bridge's table);
- a type the module itself reported **outranks** the yaml one, and the answer
  says which it used (`model_source: detected|yaml`, plus `yaml_model`). Never
  written back to the yaml — never-widen; the operator fixes the type;
- a yaml channel beyond the type's count is kept (a mistyped `module_type` must
  not hide a configured channel either);
- `enabled: false` is offered in the picker, marked «отключён в MQTT», and left
  OUT of the flat list (a flat consumer cannot show the mark);
- every DI carries its pulse counter as a sub-channel; the «Кнопка»-mode press
  counters are offered only while the live cache shows them;
- the named-control families come from frozen tables (`DTV_*`, `CAREL_*`,
  `CE02M3_*`, `CONTROLLER_*` in `topics.py`, `LED_*` in `inventory.py`, each
  pinned to its home by tests). A family with no table falls back to the
  controls its live cache carries — the bridge polls it, so what it publishes
  is the truth;
- the board's own four controls are always offered, so the picker is never
  empty on a fresh board;
- **Home Connect appliances** (1.0.7.0) come from
  `/run/sa02m-homeconnect/inventory.json` (`docs/contracts/home-connect.md`
  §6; env `SA02M_HOMECONNECT_INVENTORY`). The file belongs to another uid, so
  the reader is a boundary: size > 64 KiB (`HC_INVENTORY_MAX_BYTES`, read at
  most cap+1) or not JSON ⇒ no Home Connect entries, never an error; at most
  32 appliances (`HC_MAX_APPLIANCES`, pinned to `MAX_APPLIANCES` of that
  package); `device_id` must match `^hc-[a-z0-9-]{1,61}$`; the offered controls
  are the intersection with `HC_BINDABLE_CONTROLS` (yes/no controls only —
  `operation_state`, `active_program`, `last_event`, `last_event_ts` carry
  text or an epoch no Yandex/HAP type holds honestly; the numeric
  `remaining_s` / `progress_pct` wait for a numeric binding kind), all
  `rw: "r"`;
  topics are built from the validated id and a table name only. An appliance
  sorts after every COM device and before the audio recorder and the
  controller; a disconnected one is still offered (bindability is not
  liveness), one with nothing bindable is not. Validating:
  `tests/test_inventory_homeconnect.py`, case 8 of
  `scripts/dev/test-alice-topics-cgi.sh`.
- **The on-board audio recorder** (1.0.7.10; `docs/contracts/audio-recorder.md`
  §2, §22) is offered **only where `sa02m-audio` is installed**: the marker is
  a regular file `sa02m-audio.conf` in `/etc/sa02m-audio` (env
  `SA02M_AUDIO_ETC`), which `scripts/15-audio.sh` seeds on every install,
  enabled or not; presence only, the file is never opened. Absent ⇒ no entry
  (a topic no daemon serves would bind a switch that never answers). The entry
  is `id: sa02m-audio`, `type: "audio"`, name «Запись звука», with exactly
  **one** channel in the `other` group: `light_music`, title «Светомузыка»,
  `rw: "rw"`, topic `/devices/sa02m-audio/controls/light_music` (its command
  `…/light_music/on` takes `1`/`0`, its state is a retained `0`/`1` — an
  `on_off` binding carries it). No other recorder control is offered
  (`record` stays reachable from scenarios, not the picker). The id, the
  switch and the conf path are a copy of `sa02m_audio.constants` and the
  installer's seed call (`AUDIO_*` in `inventory.py`). It sorts after Home
  Connect and just before the controller. Like the controller, it does **not**
  count as a configured device: with no yaml device the flat list still falls
  back to `_roster.json` (`topics.py: list_mqtt_topics`). The LED strip's
  light-music stream controls (`music_level`, `music_color`, `fx_aux`) are
  never offered, even when the strip's live cache carries them — they are not
  in the `LED_*` table. Validating: `tests/test_inventory_audio.py` — absent
  marker, a directory in its place, and the marker read from the env dir offer
  nothing; installed offers exactly the one channel above and the flat list
  carries its topic; order Home Connect → recorder → controller; the roster
  fallback still runs with the recorder installed; the three stream controls
  stay out of `LED_*` and out of a live-cached strip's channels; the copied
  id, switch row (`switch`, writable, a command control) and conf path equal
  their homes in `opt/sa02m-audio/sa02m_audio/constants.py`, and
  `scripts/15-audio.sh` has exactly one seed call for the marker.

**Budget and shape (1.0.6.39).** The CGI wraps its python in `timeout` at
`TOPICS_CGI_TIMEOUT_S` (15 s, `constants.py`; shell default
`SA02M_ALICE_TOPICS_TIMEOUT`, the two homes pinned by
`tests/test_sio_connection.py TestTopicsCgiTimeout`) and emits **exactly one
JSON object** whatever python does: the body when it exits 0 with output, the
`topics_failed` fallback *in its place* on a non-zero exit, empty output or the
budget — never both (the bench 1.135 double-object body that dropped the tab
to manual entry). Harness: `scripts/dev/test-alice-topics-cgi.sh` (registry
row `alice-topics-cgi`).

Validating tests: `opt/sa02m-alice/tests/test_inventory.py`,
`test_topics_inventory.py`, `scripts/dev/sh-modal-layout-smoke.mjs`.

### Auto-provision (DTV / CE-02m-3 / Mercury SPODES / MTDx62-MB)

The Yandex-profile client watches `/devices/+/meta/name` and
`/devices/+/meta/driver`. A new MQTT id whose prefix is `dtv-`, `ce02m3-`, `spodes-` or `mtdx62-mb-`
and that **no existing binding already maps** is appended to the same
document (`save_devices`, atomic, mode/owner preserved) **only when**
the id is listed in `/etc/sa02m-modbus-mqtt.yaml` **or** at least one
live `/devices/<id>/controls/<name>` value has arrived (not `…/meta/*`).
A `meta/name` containing `test` is ignored. Meta-only (no yaml row, no
live control) is a no-op — it must not invent a tile from a stale
retained name. Implementation: `sa02m_alice/client/auto_provision.py`.
Validating tests: `opt/sa02m-alice/tests/test_auto_provision.py`.

- `dtv-` → one `devices.types.sensor.climate` (temperature, humidity,
  pressure, co2_level, tvoc, motion) using the first control that exists
  on that slave (BME680 then BME280 for T/RH/P, same set as live «ДТВ цех»).
- `spodes-` → the same three electricity phases as `ce02m3-` (scale 0.001,
  names «Меркурий …», ≤25 characters). `load_disconnect` is not a channel
  and is not auto-provisioned.
- `ce02m3-` → three `devices.types.smart_meter.electricity` (фаза A/B/C):
  voltage, amperage, power; `electricity_meter` from
  `energy_active_import_a|b|c` (`scale` 0.001 Wh→kWh) when those topics
  exist, else total `energy_active_import` on phase C only. A phase device
  MAY additionally carry `frequency` (`unit.hertz`) as a **`cloud_only`
  float** — Yandex has no Hz instance, so it never reaches Yandex and is
  shown on the cloud control page only; the validator admits it solely with
  `cloud_only: true` (`CLOUD_ONLY_FLOAT_INSTANCES`; the boards' documents
  carry it from the 1.0.6.36 auto-provision, 1.0.6.58). Validating:
  `tests/test_cloud_only_items.py TestCePhaseFrequency`.
- `mtdx62-mb-` (the MTDx62-MB presence sensor's template entry) → ONE
  `devices.types.sensor.motion`: `motion` event from `presence_status`,
  `illumination` (`unit.illumination.lux`, no scale — the bridge already
  publishes lux) from `illuminance` when that topic exists. No
  `presence_status` → no device. Name «Присутствие COMn a» from an RS-485 id,
  «Присутствие a» from any other id form (≤25 characters). Validating:
  `tests/test_auto_provision.py TestProvisionMtd`; sensor side:
  `docs/contracts/mtd-presence.md`.
- Для MTD живой топик `target_distance` добавляет свойство
  `devices.properties.float`, instance `target_distance`, unit
  `unit.length.meter`, `cloud_only: true`. Мост уже публикует метры:
  дополнительного масштаба нет, значение `0` допустимо. Свойство доступно
  облаку, исключено из discovery, query, подписок и callback Алисы.
  Единственная существующая привязка этого MQTT id типа
  `devices.types.sensor.motion` с событием `motion` на `presence_status`
  получает недостающее свойство под блокировкой документа и атомарной
  записью после валидации; id, имя, комната и остальные настройки сохранены.
  Привязки к нескольким MQTT id, несколько устройств с одним MQTT id и
  явно заданные instance или топик расстояния не изменяются. Метаданные
  канала и запись YAML без живого значения расстояния недостаточны.
  Сбор retained-топиков после запуска и позднее значение расстояния
  проходят тот же путь; ошибка сохранения оставляет работу для повтора.
  Проверка: `tests/test_mtd_distance.py`.
- A second pass is a no-op. Lights, Carel, sirens and other bindings stay.
- After persist the in-process registry reloads (same `apply_reload` path
  as a CGI edit). The hub catalog is the next `alice_devices_list`.

## Device document (`/etc/sa02m-alice/sa02m-alice-devices.conf`)

```json
{
  "rooms": [{"id": "r1", "name": "Lab", "devices": ["d1"]}],
  "devices": [{
    "id": "d1",
    "name": "Pump",
    "room_id": "r1",
    "type": "devices.types.switch",
    "capabilities": [{
      "type": "devices.capabilities.on_off",
      "mqtt": "/devices/SA-02m/controls/do",
      "retrievable": true,
      "reportable": true,
      "parameters": {"instance": "on"}
    }],
    "properties": []
  }]
}
```

`rooms` and `groups` are each capped at `COLLECTION_CAP` (64, `constants.py`,
one constant for both): a NEW row past the cap is refused with
`error: too_many` and nothing is saved; an update or a delete at the cap works.
Validating: `tests/test_collection_caps.py`.

Optional capability field `writable` (bool; **absent ⇒ `true`**).
`writable: false` is a latching discrete input: discovery still lists
`on_off` (`retrievable` / `reportable` stay), `apply_actions` returns
`INVALID_ACTION` and publishes no `/on`. Cloud POST is 400
`not controllable` (`docs/contracts/cloud-device-control.md` in the
cloud repo).

**Read-only sources.** A capability bound to `/devices/hc-…` (the Home
Connect client, which subscribes to nothing — `home-connect.md` «RO») is
normalised by `validate_device`: an `on_off` is stored with `writable: false`
(stamped, whatever the writer sent); any other capability type is refused
`read-only source`. So no consumer — Alice, the cloud page, HomeKit, the rules
service — can report a command to an appliance as done. Freshness: the client
republishes live values every `VALUE_HEARTBEAT_S` = 60 s while its stream is
alive and the registry ages a non-Modbus topic past `STATUS_STALE_S` = 90 s
(both pinned by `tests/test_inventory_homeconnect.py`). Residual: a consumer
that (re)subscribes 90–120 s after the stream died answers the retained value
until the client's retained `meta/error = "r"` lands at 120 s
(`home-connect.md` §5). Validating: `tests/test_models.py
TestHomeConnectReadOnly`.

For an LED driver, the picker marks channels declared read-only in
`sa02m_led.controls` with `command_supported: false`. A switch bound to
one of these readings is saved as report-only. The API rejects other
actuator types for the same source and accepts sensor properties. When the
registry loads a previously saved writable binding, it enforces read-only
access in memory for both Alice profiles and the HomeKit projection. A refused
command returns `INVALID_ACTION` before changing the cached measurement or
publishing MQTT. The bridge YAML identifies driver-owned MQTT ids, including
aliases. Without a configured owner the canonical `led-COM<n>-<address>` id
identifies the driver. Both the state address and its `/on` address are
protected when entered manually. HomeKit reads the revision-matched family
index described in `homekit-bridge.md`. While that index is unavailable for
an unreadable configuration, matching commands return `INVALID_ACTION`.
Once the new index is available, custom devices can use the same control names.

Changes to the device document, bridge YAML or family index rebuild the
catalogue on the next watchdog tick. An action on a matching control also
checks for a changed file before publication. The bridge and the family reader
use the same poller construction, initial Fast Modbus ranges and fleet transport
checks. Each admitted LED protects its own id even when another row fails.
With a 1.0.7.32 bridge the reader runs that release's own migration and
registration. A failed legacy composition or missing reader dependency can
add protection for a declared LED, while a successful registration can confirm
a reassignment to another driver.
A rejected identifiable replacement keeps its previous family. An ambiguous
entry without an id retains existing protection while identified LEDs can add
new protection. A valid empty device list or removal of the bridge
configuration releases custom ids. After a failed family lookup, a running
classifier retries on the next matching lookup even if file metadata is unchanged.
The retained and live alarm values, saved
bindings and ownership changes are covered by `tests/test_inventory.py` and
`tests/test_reload_watch.py`.

### Device document id namespace

Ids inside the stored document are the operator's (minted by the config API,
`models._ID_RE`). The catalogue the Alice profiles serve adds rows the
document does not carry, so the id space is shared and its two reserved
prefixes are named here:

| Prefix | Owner | Written to the document? |
|---|---|---|
| `scene-<board>-<sid>` | scene devices (below) | never — in memory per build |
| `scene-hk-<sid>` | HomeKit scene rows (profile `homekit`, below) — board-independent | never — in memory per build |
| everything else | the operator / auto-provision | yes |

The HomeKit bridge (`sa02m-homekit`, `docs/contracts/homekit-bridge.md`) reads
the same document through `DeviceRegistry` and never writes it.

**Top-level `homekit_scenes`** (1.0.7.0): the scenario ids ticked «Показывать в
HomeKit» on the «Умный дом» card — a list of `_ID_RE` strings, de-duplicated,
≤ 64 (`models.validate_homekit_scenes`, `HOMEKIT_SCENES_MAX` = the store's
`SCENARIOS_MAX`). Absent ⇒ no scene is in HomeKit. Its ONE writer is the
config API action `set_scene_homekit {scene_id, visible}` (under
`devices_lock`; ids that are no longer `type: scene` rows are pruned only when
the scenario store was read, and a tick needs a readable store —
`not_found` otherwise). Not a binding mutation: the Alice units are not
restarted and neither discovery profile reads the list (`alice_expose` and
`homekit_scenes` never open a scene in each other's ecosystem —
`homekit-bridge.md` §2). Every other document writer load→mutate→saves the
whole dict, so the key survives them. The card reads the scene list from
`full_config().scene_catalog` (`[{scene_id, name, enabled}]`, every
`type: scene` row, from the same single store read that feeds
`scene_devices`; absent when the store could not be read). "Could not be
read" has ONE home, `scene_devices.read_rules_doc`: no rules stack, or a
store file that exists but cannot be opened, decoded or parsed, or whose top
level is not an object (`sa02m_rules.store.load` itself answers an empty
document for such a file); an absent file reads as no scenes. Validating:
`tests/test_scene_homekit_api.py` (real corrupt store), `tests/test_scene_devices.py`
(`RealStoreReadabilityTests`, incl. a mode-0000 file read as a non-root uid),
`tests/test_discovery_phase3.py`.

A saved device that already owns a generated id **wins**: the stored
document is the operator's and an in-memory row never replaces it.

### Scene devices (1.0.6.41)

A scenario the cloud editor marked «в Алису» (`alice_expose: true` on an
enabled `type: scene` row — store contract: `cloud-scenarios.md`) appears in
the Yandex account as a switch. Projection home:
`sa02m_alice/config/scene_devices.py`; validating:
`tests/test_scene_devices.py`.

```json
{"id": "scene-<board>-<sid>", "name": "<scene name>",
 "type": "devices.types.switch", "room_id": "<captured_from.room_id>",
 "capabilities": [{"type": "devices.capabilities.on_off",
   "mqtt": "/devices/sa02m-rules-<sid>/controls/run",
   "retrievable": false, "reportable": false,
   "parameters": {"split": true}}],
 "properties": []}
```

- **In memory only.** Built on every catalogue build (`DeviceRegistry.__init__`
  / `reload`) over a COPY, exactly like the Carel AHU rows. `save_devices` is
  never called: the flag keeps its single writer, the cloud channel.
- **Yandex profile only.** The cloud profile lists scenarios first-class
  through its own channel; a second tile there would duplicate its own list.
- **`retrievable`/`reportable` false, `split` true.** The board cannot know
  whether a scene is currently «on» — it fired once and the room may have
  been changed by hand since. So the switch never claims a state: `query`
  answers `{id, capabilities: [], properties: []}` with **no `error_code`**
  while the engine is up, and no `device_state` is ever emitted for it — not
  even the unreachable stub (§Error codes): the switch never reports, so
  nothing would ever clear a pushed DOWN in the app. Alice renders
  «включить» / «выключить» rather than a toggle whose position we would have
  to invent.
- **Never `DEVICE_UNREACHABLE` for silence.** A command topic has no poller
  behind it and nothing republishes it, so the freshness rules that decide a
  Modbus coil is dead do not apply: neither the unreachable-transition sweep
  nor the action path may refuse a scene for a topic that was never seen or
  has aged past `STATUS_STALE_S`.
- **Down while the engine is down.** The executor of every scene command is
  `sa02m-rules`; its availability flag `/devices/sa02m-rules/meta/error`
  (`cloud-scenarios.md` §MQTT mirror) is subscribed whenever a scene is
  exposed. While it is non-empty every scene switch is down, answered on
  demand: an action answers `ERROR / DEVICE_UNREACHABLE` and publishes
  **nothing**, `query` answers `DEVICE_UNREACHABLE`; the transition sweep
  pushes nothing for it (above). The per-scene
  `/devices/sa02m-rules-<sid>/meta/error` is honoured the same way. No flag
  seen ⇒ up (the `/meta/error` semantics); the residuals of that are the
  engine contract's.
- **Board-keyed id.** `<board>` is the controller serial (else machine-id[:16],
  else `sa02m`), sanitised to the id charset and bounded to 24 chars: two
  SA-02m under ONE Yandex account both mint scenario `s1` and would otherwise
  collide on one device. A row whose id cannot be built inside `models._ID_RE`
  is NOT exposed rather than truncated — a truncated id could collide with
  another scene's.
- **Room.** `captured_from.room_id` places the switch when it still names a
  live room; a deleted room ⇒ no room. `captured_from.group_id` is not read.
- **Lifecycle.** Rename ⇒ the id is stable, only the name changes at the
  user's next «Обновить список устройств». Unmark / disable / delete ⇒ gone
  from the next discovery; an action on a removed one answers
  `DEVICE_UNREACHABLE` (the existing unknown-device branch) until the user
  refreshes the list. Nothing restarts: the Yandex unit polls the store's
  exposure projection (`RulesExposureWatcher`) and reloads the catalogue in
  place — a store write that does not change the projection (a run journal
  flush, a `vars` edit) costs no rebuild.
- **Action.** `on` / `off` publish `"1"` / `"0"` to
  `…/controls/run/on`, no retain, and answer `DONE` as any device does — unless
  the engine is down (above); what the engine then executes is
  `cloud-scenarios.md` §MQTT mirror. `DONE` means «handed to a listening
  engine», not «the scene ran»: there is no acknowledgement round-trip.

Validating, engine availability: `tests/test_scene_devices.py`
`EngineAvailabilityTests` (registry + the Socket.IO action handler, and the
topic's parity with the engine's constant); the publisher side is
`opt/sa02m-rules/tests/test_availability.py`.

### Device type (`type`)

`type` is a catalog id from `sa02m_alice/config/device_types.py` (one home:
the Yandex official set, plus extended types, Russian labels, capability
tags, and the Yandex id each extended type maps to). The picker and
`validate_device` accept the whole catalog. Unknown ids are rejected.
Yandex discovery sends `yandex_type_for(type)` — the id itself for an
official type — so an extended type still reaches Alice as a documented
Yandex type. The cloud profile keeps the stored id. A missing tile icon
falls back to `generic` and does not block save. Upstream licenses and
URLs live in that module, not here.

### Room membership (`room_id`)

Membership is stored on BOTH sides — the device's `room_id` and the room's
`devices` list — and every writer keeps the two in agreement:

- `upsert_device` writes both, on create AND on edit: a device moved to
  another room leaves its previous room's list; an empty or absent `room_id`
  drops the key (`validate_device`, like `icon` below — an empty string never
  serialises) and the device joins no room's list.
- `upsert_device` refuses a shape-valid `room_id` naming no existing room —
  `{"ok": false, "error": "invalid_room", "message": "room not found"}` —
  instead of storing a dangling reference whose room name the page cannot
  resolve. Existence is the API's check, never `validate_device`'s: only the
  loaded document knows which rooms exist.
- `delete_device` drops the id from every room's `devices` (and every group's
  `device_ids`); `delete_room` clears `room_id` on the devices it held. The
  atomic full-membership rebind is the rooms channel's
  (`docs/contracts/cloud-scenarios.md` §Rooms).
- `upsert_room` is the create/rename path and membership follows the BODY, not
  the validator's default: a body that OMITS `devices` **preserves** the stored
  list (a rename unbinds nothing), a body that CARRIES it rebinds both sides
  exactly like the atomic path — members get `room_id`, dropped members lose
  the key, other rooms lose the joined ids, an id naming no device answers
  `not_found` and stores nothing. Both writers rebind through the one helper
  (`_rebind_room_devices`), so they cannot drift.

A room stored before the list existed carries no `devices` key: joining it
creates the list, a room nobody joined keeps its shape, and renaming it does
not conjure one.
Validating: `tests/test_cloud_control_api.py::TestUpsertDeviceRooms`,
`::TestUpsertRoomMembership`, `tests/test_models.py::TestRoomId`.

### Tile fields (`alice_visible`, `icon`, `homekit_visible`) — 1.0.6.26 / 1.0.7.0

Two optional device-level keys beside `room_id`, validated by
`config/models.py::validate_device`:

- `alice_visible` (bool; **absent ⇒ `true`**, so every pre-existing document
  is unchanged). Read by the **Yandex-profile discovery list only**: a device
  with `alice_visible: false` is dropped from `alice_devices_list` on that
  profile and never reaches the Alice app. Query / action / state stay
  **unfiltered** on both profiles — a Yandex list that still names a hidden
  device is harmless (its query answers from the cache as before) and
  self-heals on «Обновить список устройств». A non-bool value is rejected.
- `icon` (string, allow-list `bulb | fan | socket | relay | pump | valve |
  siren | generic`; `""`/`null` drops the key). A tile icon for the cloud
  control page; the ids match that page's sprite and the board's own
  `#sh-icons`. Never forwarded to Yandex.
- `homekit_visible` (bool; **absent ⇒ hidden** — the opposite default of
  `alice_visible`, on purpose; 1.0.7.0). Read only by the HomeKit bridge:
  a device reaches Apple Home only while this is `true`
  (`docs/contracts/homekit-bridge.md` §2 — the exposure rule, its skip reason
  `hidden`, and what the bridge does with it live there). A non-bool value is
  rejected (`invalid homekit_visible`); an absent key stays absent (never
  written back as `false`). The config API's upsert replaces the whole device
  row, so a stale writer that saves a device without the key — an old cached
  «Умный дом» tab — can only HIDE it, never expose it; the current form
  round-trips the stored value on every save, also while the module is not
  installed. Neither discovery profile forwards it (Yandex, cloud page).
  Its bulk writer is the config API action `set_homekit_visible {visible:
  {<device id>: bool, …}}` (the «Apple HomeKit» card's device list and «Отметить
  все для HomeKit»): one write under `devices_lock`; the map is non-empty,
  ≤ `HOMEKIT_VISIBLE_MAX` = 256 entries, keys `_ID_RE`, values strict bools
  (`invalid_homekit_visible` / `too_many` otherwise); an id not in the
  document refuses the whole request (`not_found`, nothing written); only the
  named rows change and only this key — no other row is re-validated, so a
  stored row the current validator would refuse does not block its
  neighbours. Not a binding mutation: the CGI restarts no Alice unit after
  it. Answer: `{ok, changed, visible: [ids now true]}`.
  Validating: `tests/test_tile_fields.py` (`TestHomekitVisible`) and
  `tests/test_homekit_visible_api.py` (the bulk `set_homekit_visible` action).

Discovery per profile (`device_registry.discovery_devices(profile)`): the
Yandex profile carries only the Yandex fields; the **cloud profile lists every
device** and adds `alice_visible` + `icon` to each entry (additive — the cloud
page is its only consumer). An `on_off` capability's stored `parameters` may
carry `instance` (the window writes `{"instance": "on"}`); the Yandex profile
sends only a bool `split` and omits `parameters` when nothing is left, so
`instance` never reaches Yandex (1.0.6.51); the cloud profile sends the stored
`parameters` unchanged. Validating: `tests/test_discovery_on_off.py`.
A `color_setting` stored as `{"instance": "rgb"}` is sent to Yandex as
`{"color_model": "rgb"}` (no `instance`; an explicitly stored HSV instance uses `color_model: hsv`). A stored
`temperature_k` window is sent as `temperature_k` `{min, max}`. A brightness
range whose `max` is above 100 (the LED channel is 0…255, stored either with
`unit.percent` or with no unit) is sent as `unit.percent` with `range`
`{min: 0, max: 100, precision: 1}`. Yandex accepts brightness only in that
window: a percent range above 100 and a 0…255 range with the unit omitted are
both dropped, so a refresh after the user deletes the strip does not bring it
back. Query, state and action on the Yandex profile scale that 0…100 onto the
stored register; a 0…100 percent range is unchanged. The cloud profile still
sends and writes the stored `parameters`. Validating: `tests/test_alice_presets.py`.

### Carel AHU rows at catalogue build (1.0.6.39)

A Carel binding (`/devices/carel-…`) gains, **in memory at every catalogue
build** (`DeviceRegistry.__init__` / `reload` →
`config/ahu_status.prepare_catalogue_doc`), the cloud-only status events
(`plant_state`, `unit_status`, `alarm`, `pump`, `alarm_text`) and extra floats
(`return_water_temperature`, `heat_valve`, `fan_speed`, `fan_step`) it is
missing. The optional probes `outdoor_temperature` / `room_temperature` are
bound only when the bridge live cache (`/run/sa02m-modbus-mqtt/<id>.json`)
lists the control with no `errors[name]`, and a stored row for a probe the
cache marks dead or unconfigured is dropped from the catalogue — the same
input answers the same on the «Устройства» card (`docs/contracts/carel-ahu.md`
§5). No cache file for the device = unknown: nothing added, nothing dropped.
The stored document is never rewritten; the Yandex profile sees none of it
(`cloud_only`). Validating: `tests/test_ahu_status_wiring.py` (through the
registry), `tests/test_ahu_status.py` (the helper).

### Float properties (sensor devices)

A sensor binding is a device whose `properties` carry one
`devices.properties.float` item (topic names: `docs/MQTT_TOPICS.md`
§cyntron-dtv, §CE-02m-3 — never restated here):

```json
{
  "id": "s1",
  "name": "DTV temp",
  "type": "devices.types.sensor.climate",
  "capabilities": [],
  "properties": [{
    "type": "devices.properties.float",
    "mqtt": "/devices/dtv-COM3-1/controls/temp_bme680",
    "retrievable": true,
    "reportable": true,
    "parameters": {"instance": "temperature", "unit": "unit.temperature.celsius"}
  }]
}
```

- Float bindings require an instance and its unit. The universal cumulative
  `meter` takes the instance alone. The validator accepts `water_meter` and
  `gas_meter` in cubic metres, `heat_meter` in gigacalories and particulate
  mass concentrations `pm1_density`, `pm2.5_density`, `pm10_density` in
  µg/m³. `food_level` is a percentage. The full list and legacy unit syntax
  are in `config/models.py`.
- A combined smoke/CO detector can bind its independent smoke and gas alarm
  contacts. CO concentration in ppm, instantaneous volumetric flow in m³/h,
  rain contact and rainfall depth in mm are local/cloud-only bindings. Select
  the actual MQTT channel for each. A local-only card is omitted from Yandex
  Discovery unless it has a supported binding. A camera may bind motion and
  independently offer an [optional public HLS stream](#optional-public-camera-stream).
  [Official float instances](https://yandex.ru/dev/dialogs/smart-home/doc/ru/concepts/float-instance),
  [event instances](https://yandex.ru/dev/dialogs/smart-home/doc/ru/concepts/event-instance),
  [video stream contract](https://yandex.ru/dev/dialogs/smart-home/doc/ru/concepts/video_stream).
- `devices.capabilities.mode` (since 1.0.6.50, the Carel fan speed) is the
  fifth capability type the converters handle and the validator checks:
  `parameters.instance` ∈ `MODE_INSTANCES` (`fan_speed` today) and
  `parameters.modes` a non-empty list of `{"value": …}` drawn from that
  instance's set, without duplicates. Vocabulary and the read/write
  asymmetry: `docs/contracts/carel-ahu.md` §6. The item carries the local
  field `carel_family` beside `mqtt` — never inside `parameters`, which
  discovery copies to Yandex verbatim (the `scale` / `inverted` rule).
- UI kinds (`app/alice.js` `ALICE_KINDS`): temperature/humidity/pressure/
  co2/tvoc → `devices.types.sensor.climate`; voltage/amperage/power →
  `devices.types.sensor`; motion → `devices.types.sensor.motion`. The
  allowlist is deliberately wider than the UI — the rest is hand-edit surface.
- The bridge publishes engineering units — `float(raw) × scale` is the whole
  conversion; negative values (CE power export) parse as-is.
- An unparseable MQTT payload converts to NO reading (the property is omitted
  from query/state) — never a fabricated `0.0`. The same rule holds for a
  `devices.capabilities.range` value (brightness, a setpoint): a garbled
  payload yields no block, never `0` (`converters.mqtt_to_range`,
  `tests/test_converters.py TestRange`).
- **A real `power: 0` IS sent, and that is a deliberate deviation from Yandex's
  stated range** (their float table says power «должно быть больше 0»).
  Operator decision, 2026-08-27: an idle line genuinely draws 0 W, and a
  provider inventing a non-zero floor would misreport the customer's own
  installation. The alternative — omitting the property while the reading is 0
  — was rejected because the app then shows "no data", which is a different
  fact from "no load". Recorded here so a moderator's question during the
  skill video test is answered from a decision, not improvised. A measured 0
  and an absent reading stay distinguishable: the unparseable case above still
  omits the property.
- Properties are read-only: they never enter `apply_actions`, so a sensor
  topic gets no `/on` command publish.

### One property per `(type, instance)` per device

A Yandex property is addressed by `(type, instance)` and nothing else — the
state wire format (`{"type":…,"state":{"instance":…,"value":…}}`) carries no
per-property identifier. **Honesty label: derived, not quoted.** The platform
docs do not state that an instance must be unique per device; they provide no
discriminator, which forces it.

`validate_device` therefore rejects a repeated `(type, instance)` within
`capabilities` or within `properties`
(`duplicate property instance: <instance>`). Consequences:

- A DTV maps to ONE device: temperature · humidity · pressure · co2_level ·
  tvoc · motion are six distinct instances.
- A CE-02m-3 does NOT: `voltage_a/b/c/ab/bc/ca` are all instance `voltage`,
  every current is `amperage`, every power is `power`. It needs one device per
  phase plus a totals device.
- The load path is unaffected — `config_store.load_devices` does not validate,
  so a pre-existing hand-edited document keeps loading; only writes are gated.
- **`config/models.py` is the only guard before Yandex**: the gateway forwards
  the payload verbatim and validates nothing (checked against the sibling
  `cloud` repo, 2026-08-27). Widen a pattern there deliberately — nothing
  downstream re-checks it.

### Scale (item level, never sent to Yandex)

An optional `scale` sits beside `mqtt`, NOT inside `parameters`: discovery
copies `parameters` verbatim into the Yandex payload, so a key there would
leak a non-Yandex field to the platform.

```json
{"type":"devices.properties.float","mqtt":"/devices/dtv-COM4-3/controls/pressure_bme680_kpa",
 "parameters":{"instance":"pressure","unit":"unit.pressure.mmhg"},"scale":7.50062}
```

- Absent ⇒ `1.0`, so every pre-existing item is byte-identical and unaffected.
- Validated as a finite number, `0 < |scale| ≤ 1e6`.
- Applied ONCE, in `converters.mqtt_to_float_property`, and rounded to 3
  decimals. No other code multiplies a reading.
- In use: kPa → mmHg `7.50062` (DTV pressure), mg/m³ → µg/m³ `1000` (TVOC),
  Wh → kWh `0.001` (CE `electricity_meter`).

### CO₂ threshold (`co2_alarm_ppm`, item level, never sent to Yandex) — 1.0.7.0

The HomeKit bridge's `CarbonDioxideDetected` threshold (`homekit-bridge.md`
§3, row M15) sits beside `mqtt` on the `devices.properties.float`
`co2_level` item — the `scale` rule: never inside `parameters`. Validated
(`models._validate_co2_alarm`): strict int (not bool), `400 ≤ v ≤ 5000`; on
any other item `co2_alarm_ppm is only valid on a co2_level property`; absent
stays absent (the bridge default applies). Discovery copies only
type/retrievable/reportable/parameters, so neither profile ever forwards it
(`tests/test_discovery_phase3.py`). The «Умный дом» card writes it from the
«Порог CO₂, ppm» field while the HomeKit module is installed.

### Inverted (`on_off`, item level, never sent to Yandex) — 1.0.6.29

An optional `inverted` sits beside `mqtt` on an **`on_off` capability**, for an
**active-low output** — one where the bus value 0 energises the load. Typical
case: a relay module whose coil input is active-low, or an MR-02m discrete
output wired through an inverting driver.

```json
{"type":"devices.capabilities.on_off","mqtt":"/devices/mr02m-COM1-5/controls/do_1",
 "parameters":{"instance":"on"},"inverted":true}
```

> **Not the SA-02m controller channels.** This section used to give
> `/devices/SA-02m/controls/alarm_led` as the example, on the observation that
> «bus 0 sounds the buzzer». That observation was real but it was recording a
> **defect**, not the wiring: until 1.0.6.42 the telemetry daemon mapped
> `alarm_led` onto the buzzer's pin and drove it at the wrong polarity. The
> daemon now takes the pin map from `/etc/sa02m_hw.conf` and publishes the
> LOGICAL level, so `do`, `beeper` and `alarm_led` need **no** `inverted` flag.
> A profile that carries `inverted: true` on one of those three from before
> 1.0.6.42 was compensating for the defect and now reads backwards — clear the
> flag. See `docs/MQTT_TOPICS.md` § «Дискретный выход, пищалка и светодиод».

**Which side holds which value — the direction, stated so it cannot be read
backwards: the MQTT side of the seam holds the BUS (electrical) value, the
Yandex / cloud side holds the LOGICAL value ("is the load on?"), and
`inverted: true` declares that those two are opposites.** So with the flag set:
bus `0` is reported upward as `on: true`, bus `1` as `on: false`; and a command
`on: true` writes `0` to the bus, `on: false` writes `1`. Without the flag both
sides carry the same value, exactly as before.

- Absent ⇒ `false`, and the validator drops a stored `false`, so every
  pre-existing item stays byte-identical and behaves as it did.
- Validated as a strict bool, and **only on an `on_off` capability**: on a
  property or any other capability it is refused (`inverted is only valid on an
  on_off capability`) rather than silently ignored. Readings are never
  inverted — a sensor reports what it measures.
- Applied ONCE, in `converters.apply_on_off_inversion`, which is **self-inverse**
  (`not` twice is identity), so the same function serves both directions:
  `mqtt_to_on_off` (report) and `yandex_to_on_off` (command) both call it, and
  no other code path converts an on_off value across the seam. The flag reaches
  them through `device_registry._item_inverted(item)`, the same route
  `_item_scale` takes.
- The MQTT cache always holds the **bus** value — an action stores what it
  published, and the read path inverts it back — so a tile cannot flip state
  right after a command.
- Never forwarded to Yandex: like `scale`, it lives beside `mqtt` because
  discovery copies `parameters` verbatim into the platform payload.
- UI: the «Инвертировать» checkbox in the «Умный дом» modal, beside «Показывать
  в Алисе», shown only while the device has an on/off binding and saved through
  the ordinary `upsert_device` action. It is a **device-level** control because
  a device carries a single `on_off` item in practice. What each layer really
  enforces: `validate_device` refuses a **repeated** `(type, instance)` (the
  duplicate rule above); Yandex's `on_off` has only the `on` instance, and
  `yandex_to_on_off` refuses any other; the web form hashes every on/off row to
  `…on_off|on` and will not save a second one. A hand-edited document naming
  two `on_off` items under **different** instances therefore passes the
  validator — the command path refuses the second instance rather than
  half-inverting the device. On the binding row the checkbox left the topic
  select too narrow to tell two `/devices/SA-02m/controls/…` topics apart.

### Event properties

```json
{"type":"devices.properties.event","mqtt":"/devices/dtv-COM4-3/controls/presence",
 "retrievable":true,"reportable":true,
 "parameters":{"instance":"motion","events":[{"value":"detected"},{"value":"not_detected"}]}}
```

- `parameters.events` is REQUIRED by Yandex for discovery: a non-empty list of
  `{"value": …}`, each value in the instance's closed set, no duplicates.
  `instance` ∈ `EVENT_INSTANCES` (`models.py`) = `motion | open | button |
  vibration | smoke | gas | water_leak | battery_level | food_level |
  water_level`.
- State shape: `{"type":"devices.properties.event","state":{"instance":"motion","value":"detected"}}`.
- **Payload mapping** (`converters.BOOL_EVENT_VALUES`): a payload already
  equal to an allowed value passes through unchanged; otherwise it is read as
  boolean-ish (numeric first, then `on/off/true/false/yes/no`) and mapped to
  the instance's (false, true) pair. The numeric branch is what the real bus
  needs — the bridge publishes DTV presence as `"1.0"` / `"0.0"` (a scaled
  register), which Yandex refuses verbatim.
- An unmappable payload, an unknown instance, or a pair slot with no event
  yields NO block — the same "omit rather than fabricate" rule as floats.
- Yandex has **no `presence` instance**; `motion` is the platform's home for
  presence detection. There is **no distance/length instance at all**, so a
  radar distance reading cannot be represented — nothing is substituted.

Validating tests: `opt/sa02m-alice/tests/test_models.py`,
`test_converters.py`, `test_device_registry.py`, `test_reload_watch.py`,
`test_state_sender.py`, `test_topics_inventory.py`.

### Типизированные команды оборудования (движок 3)

Прямой dispatcher выбирает декларацию по **type + instance**; неизвестная или
повторённая точная пара не публикуется. Поэтому две `range` одного устройства
(например, температура и влажность) используют собственные MQTT-топики.
Режимы, RGB/HSV, Kelvin и toggle доступны только через явные декларации;
`writable: false` запрещает команду.

`color_setting` принимает `parameters.instance: hsv` наряду с `rgb` и
`temperature_k`. HSV — объект ровно `{h,s,v}`: конечные числа, h 0…360,
s/v 0…100, логические значения запрещены. На RGB-шину передаётся `#RRGGBB`,
обратный RGB-отчёт преобразуется в HSV. Это альтернативное представление
существующего RGB-канала, а не новый физический драйвер. Kelvin остаётся
целым числом 2700…6500; преобразование физического CCT-канала остаётся в LED
bridge. `toggle` требует стандартный instance (`backlight`, `controls_locked`,
`ionization`, `keep_warm`, `mute`, `oscillation`, `pause`), строго boolean на
входе, MQTT `1`/`0` на выходе; другие значения телеметрии пропускаются как
неизвестные.

Режим Carel использует существующий `carel_family` и его каноническую карту.
Для другого оборудования интегратор задаёт **item-level** `mode_map`, рядом
с `mqtt`, не внутри публичного `parameters`:

```json
{"type":"devices.capabilities.mode",
 "mqtt":"/devices/hvac/controls/mode",
 "parameters":{"instance":"thermostat","modes":[{"value":"heat"},{"value":"cool"}]},
 "mode_map":{"heat":"1","cool":"2"}}
```

Числа в примере условные: реальные строки берутся из документации конкретного
MQTT-драйвера. Ключи карты в точности совпадают с объявленными modes; значения —
различные непустые строки до 128 символов без управляющих символов. Карта
работает в обе стороны, не отправляется Яндексу и не совмещается с
`carel_family`. Без карты и без поддерживаемого семейства режим отклоняется.
Поддержанные instance режима: `fan_speed`, `thermostat`, `swing`, `program`;
разрешённые значения задаёт `config.models.MODE_INSTANCES`, ограниченный
[словарём функций Яндекса](https://yandex.ru/dev/dialogs/smart-home/doc/ru/concepts/mode-instance).

Сценарии используют этот же converter; условия rollout и совместимость
описаны в [контракте сценариев](cloud-scenarios.md#типизированная-запись-движок-3).

### Процентные каналы 4TO6DI

Модуль объявляет отдельные DO1–DO4 для включения и AO1–AO4 с сырым
регистром 0…1000 для уровня (`bridge_mr02m.py`). Значение AO не становится
скоростью вентилятора автоматически: назначение задаётся для конкретного канала.

Форма привязок предлагает «Вытяжка 4TO6DI» и «Свет 4TO6DI». Оба шаблона
создают отдельный on_off на DO и range на AO **того же канала**; каналы выбирает
интегратор. Вытяжка: fan_speed 40…100%, cloud_only. Лампа накаливания:
brightness 0…100%. Выключение пишет только DO=0, не обнуляет AO; включение
DO=1 сохраняет ранее заданный уровень. Первую рабочую уставку вентилятора
необходимо задать перед включением при пусконаладке: шаблон сам на шину не пишет.

Необязательный item-level `range_scale` хранится рядом с `mqtt`:

```json
{"type":"devices.capabilities.range","mqtt":"/devices/triac/controls/ao_1",
 "range_scale":0.1,"cloud_only":true,
 "parameters":{"instance":"fan_speed","unit":"unit.percent",
 "range":{"min":40,"max":100,"precision":1}}}
```

Формула чтения: logical = raw × range_scale. Запись: raw = logical /
range_scale, после проверки логических границ. 40% → `400`, 100% → `1000`.
Коэффициент конечный, 1e-6…1e6, положительный; допускается только для range
и не совмещается с carel_family. Отсутствие означает `1`, старые LED 0…255 и
обычные AO сохраняют формат. Скалирование общее для query, событий, прямой
команды и типизированных сценариев движка 3; относительная команда считает
приращение в логических единицах. Discovery не раскрывает range_scale.
Прочитанное значение очищается от шума двоичной арифметики (до 12 значащих
цифр): raw `333` при 0,1 — это `33.3`, а не `33.300000000000004`. Запись на шаг
`precision` не округляется: значение между шагами проходит как есть
(25,5 % при `precision: 1` — raw `255`, 33,33 % — raw `333.3`). Для целочисленных
регистров интегратор выбирает шаг, дающий целое raw; шаблоны используют 1 %,
то есть 10 отсчётов регистра.

Это программная поддержка будущего обновления контроллера; физическое
оборудование данным изменением не перепрошивается и не проверяется.

### Binding edits apply without a restart (1.0.6.19)

A mutation of the device document (`upsert_device` / `delete_device` /
`upsert_room` / `delete_room`) made **while the client is connected** is applied
in place, without restarting it and without dropping the Socket.IO session:

- The client polls the document's `(inode, mtime, size)` on its existing
  one-second watchdog tick and re-reads it within ~1 s of the atomic write.
  Every writer is covered — the CGI, a hand edit, an offline restore.
- **That poll lives in the watchdog loop, which runs only while the Socket.IO
  session is up.** In the reconnect backoff, the error state and the
  missing-cert wait the document is not polled at all; an edit made then is
  picked up at the next connect, which re-reads before subscribing.
- Subscriptions are **diffed**: added topics are subscribed at QoS 1 (their
  retained burst under the grace window above), removed topics unsubscribed,
  unchanged topics left alone. A document that fails to parse is logged and the
  previous device set keeps serving.
- **No discovery push exists** (the event table below is gateway→controller
  pull only), so a NEW device reaches Alice when the user runs «Обновить список
  устройств» — unchanged from before.
- **The restart is skipped only for a client proven to be watching.** The
  privileged trigger's `restart` verb is sent by two CGI call sites — the
  binding mutation and the `complete_link` cert nudge — so it requires
  `state == connected` on top of the capability flag and the heartbeat. Outside
  a live session the client is not polling anything, and the restart happens as
  it always did: `enable` / `disable` use their own verbs and always restart,
  and `complete_link` on a client in missing-cert standby (the only state the
  panel offers it in — «Завершить привязку» appears only while NOT linked)
  restarts too, so a freshly enrolled cert is picked up at once.
  Residual, stated rather than hidden: a `complete_link` issued straight at the
  API while a session is already live is not restarted, and that session keeps
  its previous cert until it drops — the SSL context is built in
  `sio_connection.connect()`.
- **Writers serialise (1.0.6.39).** Every writer of the document — the CGI
  dispatch (www-data), both units' Socket.IO rename / rooms / groups handlers,
  the Yandex unit's auto-provisioner — holds one advisory `flock`
  (`config_store.devices_lock`, taken on the conf directory so root and
  www-data share it) around its load→modify→save; a concurrent edit waits
  instead of being lost. Validating: `tests/test_devices_lock.py` (the real
  contention case needs Linux; it skips loudly elsewhere).

### Gateway reconnect (1.0.8.6)

For both profiles, re-arm document tracking and reload the catalogue before
the Socket.IO handshake. The gateway may request its device list before
the connection call returns. An edit made while disconnected must be visible
in that first response. Before MQTT subscription, check the watched files
again to account for edits made during the handshake. Preserve the previous
valid document if a read fails. The deterministic client test is in
`tests/test_mqtt_reconnect_run.py`. The cross-repository test in
`scripts/dev/test-cloud-rpc-composition.py` disconnects the running client
twice and requires a new device ID in each automatically refreshed catalogue.

### Broker reconnect (1.0.6.66)

A restart of the local broker — whenever it lands, including before the
link's first CONNACK — does not leave the client deaf or lying (the one
unguarded residual is named at the end of this list). paho brings the
**socket** back by itself (its reconnect thread, delay 1 → 30 s); the client
owns what the library does not — both profiles, one code path
(`sa02m_alice/client/mqtt_link.py`):

- **A subscribe pass counts only if it ran whole inside one live session**
  (connected throughout, every topic accepted by the library). The CURRENT
  topic set — catalogue + availability `/meta/error` + `uptime_s` + the
  Yandex unit's auto-provision watch topics — is re-subscribed at QoS 1 from
  paho's `on_connect` on **every CONNACK past the first**, and on a first
  CONNACK that follows a pass made before it (the broker closed the fresh
  socket before accepting it; the pass got `NO_CONN`, or was taken by the
  library into a socket already dying). A pass that overlaps a CONNACK is
  re-run once. On a normal start the first CONNACK precedes any pass and
  subscribes nothing: the main thread's connect pass owns the initial
  subscribe (after Socket.IO connect + document re-read, under the global
  retained window — 1.0.6.16 / 1.0.6.19 unchanged). A subscription diff
  `apply_reload` lost to a down socket is healed by the next full re-subscribe.
- **The retained burst after a re-subscribe is cached, never reported**: the
  per-subscription grace (§Topics) is armed for the whole set BEFORE the first
  SUBSCRIBE goes out. One `origin=snapshot` frame follows each re-subscribe
  once `RETAINED_GRACE_S` has elapsed and the link is still up (the
  «Reconnect snapshot» path, §Rate limits) — a link that drops again inside
  the grace sends nothing until the next session's own grace; the history
  cadence is held while that push is pending.
- **While the broker link is down** an action answers `ERROR /
  DEVICE_UNREACHABLE` for the capability and **nothing is handed to paho** — a
  QoS 1 publish on a disconnected client is kept by the library and re-sent
  after the next CONNACK, i.e. a delayed actuation; the history snapshot is not
  sent (a frozen cache is not current state); `query` still answers from the
  cache (unchanged). Residual, named: a drop landing between the connected
  check and paho's own socket test can still queue one message — milliseconds
  wide on the loopback broker.
- **Observable**: one INFO journal line per re-subscribe from `on_connect` —
  `MQTT reconnected (#n, session_present=…): resubscribed K topics` — and two
  additive status-file keys, `mqtt_connected: bool` / `mqtt_reconnects: int`
  (§Client status file), written within one watchdog tick of the change;
  `state` stays `connected` while the gateway session is up.
- Not changed, on purpose: `clean_session` stays `true` (a persistent session
  depends on broker persistence and a fixed id, and the image-prep step erases
  `mosquitto.db`); the client id is `sa02m-alice-<profile>-<pid>` — unique per
  process, greppable in the broker log. A broker refused at cold start is still
  labelled `gateway_unreachable` on the card; the journal and `status.message`
  now name the broker (`MqttUnavailable`).
- Residual, named: the client counts a SUBSCRIBE the library accepted inside a
  live session as done and does not read the broker's SUBACK return codes. A
  broker that refused a topic (`0x80`) would leave that topic deaf with
  `mqtt_connected: true`; the local listener this client uses (`127.0.0.1:1883`,
  anonymous by design) carries no ACL that could — `etc/mosquitto/10listeners.conf`
  sets `per_listener_settings true` and puts the `acl_file` on the 1884
  listener only.

Validating: `tests/test_mqtt_reconnect_run.py` (through `run()`, **both
profiles**: the re-subscribe, the re-subscribe after a drop before the first
CONNACK, one snapshot after the grace and none while deaf — including a drop
inside the grace — the refused command, the status keys),
`tests/test_mqtt_link.py` (the link in isolation, including a CONNACK landing
mid-pass, a topic the library refuses inside one live session — the pass is
re-run — and the lock discipline: two real threads forced into the
interleaving where a `connected.set()` moved below the lock would leave the
link up and unsubscribed),
`tests/test_mqtt_link_broker.py` (the real paho against a mini broker — the
library's callback arity, its own re-dial, retained re-delivery, a broker that
closes every socket before CONNACK while the initial pass runs, the wire; it
skips loudly where paho is absent, so CI reports a skip and the dev box / the
board run it).

## Socket.IO events (controller ↔ gateway, both profiles)

The package is the smart-home transport; `alice` is a historical name. A
second unit runs the cloud profile (§Profiles below) against the fleet cloud's
control entry with the **identical** event set.

| Direction | Event | Body |
|---|---|---|
| G→C | `alice_devices_list` | `{request_id}` |
| C→G | `alice_devices_response` | `{request_id, payload:{devices:[]}}` |
| G→C | `alice_devices_query` | `{request_id, devices:[{id}]}` |
| G→C | `alice_devices_action` | `{request_id, payload:{devices:[…]}}` |
| C→G | `device_state` | `{ts, origin, payload:{devices:[]}}` |
| G→C | `controller_unlink` | необязательное тело (`{"reason":"unlinked"}` сегодня, `{}` до 0.6.0) — только профиль `yandex`; **на облачном профиле не зарегистрировано** (он не должен трогать mTLS-сертификат) |

**`controller_unlink` — получение авторитетно независимо от формы тела.** Ветка
обработчика стоит **выше** проверки «тело — словарь»: подлинность даёт
проверенная mTLS-сессия, а не поле в теле (контракт доставки — соседний
репозиторий `cloud`, `docs/contracts/alice-gateway.md`, «controller_unlink
delivery semantics» — делает тело необязательным). Ниже этой проверки пустое
тело молча отбрасывалось бы, и плата продолжала бы считать себя привязанной —
исходный дефект 1.0.6.27.

Что получение делает: это одна из двух **дверей** в общее ядро сброса привязки
(`opt/sa02m-cloud-agent/binding_core.py`, побайтовая копия
`sa02m_alice/common/binding_core.py`; строка реестра `binding-reset-parity`), с
`threshold = 1` — здесь приходит **вердикт**, а не улика: шлюз рвёт соединение
сразу после события, второго в той же сессии не будет. Список стираемого,
долговечный маркер, состояния статуса и правило «никогда по сомнению» — ядра;
здесь они **названы ссылкой, а не пересказаны**, потому что облачная дверь
пользуется теми же. Решение и отвергнутая альтернатива:
`docs/decisions/binding-reset-one-home.md`.

`device_state.origin` (additive, 1.0.6.26; an older gateway ignores it):
`"live"` = an MQTT-driven report through `StateSender.offer`, `"snapshot"` =
`offer_snapshot` (reconnect / the 30 s cadence / an in-place reload). Live and
snapshot batches are flushed as **separate** payloads, snapshot first, live
last. What the cloud does with the tag is the cloud contract's, one home:
`docs/contracts/cloud-device-control.md` §Подтверждение in the sibling repo (a
`live` frame confirms a tap when all three hold: its per-capability `live`
timestamp is newer than the command, its live value equals the commanded
value, and the current value equals the commanded value; snapshots and
queries never confirm and never cancel a `live` that already happened — push
order does not matter there). The snapshot-first order is
kept as defence in depth for a hub older than 0.8.1, which kept only the last
`origin` per device. Both profiles send it.

## Error codes (Yandex)

`DEVICE_UNREACHABLE` | `INVALID_ACTION` | `INVALID_VALUE` | `INTERNAL_ERROR`

Action capability result: `{status:"DONE"|"ERROR", error_code?}`.

`query` returns `DEVICE_UNREACHABLE` when the Modbus **slave** is down
(`/devices/<id>/meta/error` = `r`) or when a control's `/meta/error` = `r`
**and** that slave has had no live poll (`uptime_s` or any coil) this
session. A sticky per-channel `r` while `uptime_s` still advances is a busy
bus (write + Carel on the same COM), not offline — query keeps the last
successful coil. The MR-02m poller does **not** stamp sibling `do_N` /
`di_N` / `ao_N` with `r` on a failed block read; only the channel that
actually failed (AI hole, that channel's write = `w`) gets a per-control
flag. Device-level `r` after `offline_after_fails` still kills every
channel of a dead slave. A retained or unchanged coil on a Modbus slave
(`/devices/<driver>-COM<n>-<addr>/…`) is **not** unreachable. GPIO and board
telemetry (no `-COM` in the device id) still age a **live** cache entry past
`STATUS_STALE_S` (90 s) and still answer from retained. `action` writes a
Modbus coil unless the **slave** is down; a per-channel `r` does not refuse
the command (Yandex scenario: switch + socket on one module in one burst).
A **scene device** (`/devices/sa02m-rules-…`) is outside all of this: it
carries no readable state and its silence is never `DEVICE_UNREACHABLE`
(§Scene devices) — only a device-level flag can take one down: its own
`/devices/sa02m-rules-<sid>/meta/error`, or the engine's
`/devices/sa02m-rules/meta/error`; and it is never sent the unreachable stub
below — it answers down on action and query only. A command the **broker** cannot take — the client's MQTT link is down
or the library refuses the publish — is `ERROR / DEVICE_UNREACHABLE` for that
capability and is never queued for later (§Broker reconnect).

**Unreachable transition (one `device_state`).** When a catalog device
crosses from reachable to `DEVICE_UNREACHABLE`, the client emits one
`device_state` stub (`error_code` only) on the MQTT `/meta/error` down-edge —
once per edge and per Socket.IO session (the edge map is reset at every
connect). The snapshot path repeats the stub of every device still down on
its own cadence (§Reconnect snapshot, §History snapshot — 1.0.7.12). Why a
repeat (cloud repo `alice-gateway/cyntron_alice_gateway/controller/state_cache.py:330-453`,
`hub.py:485-498, 855-882`, cloud repo commit `764f80b`, verified
2026-10-29): the hub keeps
`DEVICE_UNREACHABLE` in memory per device across our reconnects, but loses
it on a hub restart, after 24 h without contact or on a re-binding — a
device down through such an eviction read «Нет данных» forever, since the
board never repeated the stub; and ANY real value for the device, from any
origin — a snapshot or the board's answer to the hub's `alice_devices_query`
poll (on demand, at most every `state_max_age_s` = 8 s) carrying cached
values of a down device — clears the
flag (the window F1/F2 of 1.0.7.12 close on the bridge side). A repeated
stub is idempotent on the hub (`state_cache.py:413, 455-461` — a repeat is
not a transition). GPIO retained is unchanged. No extra `callback_state`
flood. **The sweep is gated (1.0.6.39):** from the MQTT path
the transition sweep (a full `query_devices()`) runs only for an availability
topic (`/devices/<id>/meta/error`, `<control>/meta/error`) — a value message,
the retained storm included, never pays it; the snapshot / reload path always
sweeps. The auto-provisioner reads the document once per new id (an
mtime-keyed cache), not per `/meta/*` message. Validating:
`tests/test_mqtt_message_cost.py`.

## Rate limits (`event_rates.json`)

- capabilities (on_off/range/…): 0.75 s, last_value
- properties.float: 300 s
- properties.event: 0.01 s + fast batch 0.1 s
- batch flush: 1.0 s normal / 0.1 s fast

The budget is **per `(device, type, instance)`**, not per device — a
multi-reading device's readings each hold their own window, and the outbound
batch keeps one row per instance. Keyed by type alone (through 1.0.6.17) all
float readings of one device shared a single 300 s slot AND collapsed into a
single batch row, so a six-reading card refreshed one value per window. The
limit is a floor between reports of the SAME reading, not a refresh period;
`query` answers from the MQTT cache and is unrated, so a card is never stale
on open.

**Capability change-bypass (1.0.6.26).** A live capability report whose
normalised `state` differs from the value last sent for that key goes out
even inside the window (a repeat of the same value inside the window stays
suppressed; the snapshot path still stamps the budget) — otherwise a cadence
snapshot at T silenced the MQTT echo of a tap landing before T + 0.75 s and
no `live` frame ever left the board. Properties keep their windows unchanged.

**Ceiling, by construction.** A report admitted by the bypass alone is
scheduled on the **normal 1.0 s flush only** — it never rides the 0.1 s fast
cadence an event property latches (events keep that cadence untouched) — so
per key it is at most one bypass report per second plus at most one
window-elapsed report; a manual full flush (the ≤ 1-per-30 s snapshot
cadence, a reload, a reconnect) may deliver a held report earlier, never
more often. That holds the send rate at or below the pre-1.0.6.26 rate on
both profiles; the 0.75 s floor is a budget between *ingests*, and a burst
edge can still place two reports closer together — unchanged from 1.0.6.25.
Cost: during an event burst an on/off change leaves up to 1 s
later, irrelevant for the cloud's 8 s confirm window. Validating tests:
`test_state_origin.py` `TestReportCeiling`.

**Reconnect snapshot.** After the retained-settle sleep the client offers
`registry.query_devices()` through `StateSender.offer_snapshot` (same merge as
`offer`, rate-bypass, still stamps `_last_sent`) and `flush_now()`, so the
first post-reconnect report leaves the board. Live MQTT still uses `offer`.
Retained bursts stay cached-not-reported. A `query_devices()` entry with
neither capabilities nor properties does not emit unless it is a
`DEVICE_UNREACHABLE` stub — and the snapshot carries one for **every device
down at that moment** (`unreachable_stubs`, from the same query), not only
the edges this process once announced: a hub that restarted, evicted the
device or had its flag cleared by a value (§Unreachable transition) is told
every current outage again, and the connect snapshot is where a device
already down at client start is first announced at all (1.0.7.12 — before,
a stub went out once per process, and the retained `/meta/error=r` of the
subscribe burst marked it announced before the sender was even started, so
it never left). No `callback/discovery`. The same push runs once after a
broker reconnect, `RETAINED_GRACE_S` after the re-subscribe (§Broker
reconnect).

**History snapshot.** While Socket.IO is connected **and the broker link is
up** (§Broker reconnect — not from a frozen cache), the same
`offer_snapshot` + `flush_now` runs from the MQTT cache — the live entries
plus the stub of every device down at that tick (one per device per cadence,
nothing once it answers): every
`STATE_SNAPSHOT_S` (30 s) on the **cloud** profile (hub stale bound — do not
lengthen), and every `STATE_SNAPSHOT_YANDEX_S` (60 s) on the **Yandex**
profile so Station graphs get about one point per minute even when the
broker does not republish a steady reading. In-place document reload with
added/removed topics also snapshots once. This is a cadence, not a replacement
for live capability reports (0.75 s). The float `time_rate_s` of 300 s remains
the floor between consecutive live MQTT reports of one float instance. Cached
snapshots neither consume nor postpone that budget. After a transport reconnect
or an explicit device loss, its next genuine MQTT float can establish availability
immediately. A RETAIN-marked broker delivery remains cached even if it arrives
after the subscription grace window. Queued live observations, including short events, precede the loss. Validating tests (the stub on every snapshot):
`opt/sa02m-alice/tests/test_mqtt_reconnect_run.py` `TestUnreachableAcrossSessions`
(both sessions' connect snapshots through `run()`), `test_state_sender.py`
`test_emit_cache_snapshot_carries_the_stub_of_every_device_down` (connect +
two cadences, none once the device answers), `test_device_registry.py`
`test_unreachable_stubs_names_every_device_down_now` and
`test_reset_announced_down_re_emits_the_stub`.

**Gateway Callback belt.** The gateway throttles its Callback/state POSTs to
Yandex at **30 POSTs per controller SN per 60 s** (gateway side,
`alice.cyntron.ru`; the belt's home is the `cloud` repo's
`docs/contracts/alice-gateway.md` — nothing on the board changes it). The 60 s
snapshot fits under it by construction on the board side: one `device_state`
frame per cadence carrying every device (`state_sender._flush_unlocked` merges
the devices into a single emit), so the cadence adds at most one frame per
minute per SN; live reports stay bounded by the per-key windows above. What
the gateway forwards from that frame is the gateway's: Yandex-visible
float/event properties from `origin=snapshot` about once per 60 s (not on_off,
not `cloud_only`) — how it splits one frame into Callback POSTs, and what it
holds back when a controller's property count would exceed the belt, is
decided there, not here. Honesty label: the 30 / SN / 60 s figure is the one
this contract carried through 1.0.6.35 (dropped by mistake in 1.0.6.36), not
re-measured on this branch.

## Offline / Phase 0

- `client_enabled=false` → client process exits 0.
- Gateway probe failure → API returns `gateway_unavailable`; UI must not show
  linked/paired success.
- Config CRUD and MQTT topic inventory work without the gateway.

## Общий опрос карточек в браузере

Alice, управление облаком, «Умный дом» и HomeKit получают одну принятую выдачу
через `sa02mAliceOnData`. Reader нужен выбранному подразделу «Облако»/«Умный дом»
или открытому модальному окну `shOpenModal()`, включая открытие из dashboard.
Эти два потребителя разделяют один запрос и таймер: закрытие окна не останавливает
опрос выбранного подраздела, уход из подраздела не останавливает открытое окно.
При отсутствии обоих потребителей reader останавливается. Скрытый документ и подтверждённый
`pagehide` отменяют устаревшее чтение; возврат видимой выбранной панели и bfcache
восстанавливает один немедленный GET. Попытка отменяемого ухода не останавливает
опрос. Это политика браузерной диагностики, а не остановка служб и автоматизации.

Общий GET — single-flight с восьмисекундным пределом на ответ вместе с JSON-телом.
Ручные refresh разделяют текущий запрос. Следующий обычный цикл назначается через
5 с после завершения; после enable/disable или завершения привязки — через 1 с
в ограниченном 20-секундном монотонном окне, которое заканчивается раньше при
устоявшемся состоянии. Обе цепочки используют один слот, без догоняющих запросов.
Timeout показывает прежнюю ошибку API и допускает следующий ограниченный цикл.

Любой POST через общий `sa02mAliceApi` инвалидирует более старые GET и задерживает
новые чтения до завершения ожидания всех выполняющихся изменений. Панель ждёт
ответ на каждую команду вместе с телом JSON не дольше 25 с. Если ответ потерян,
карточка сообщает об ошибке запроса и возобновляет чтение текущего состояния.
Поздний ответ уже не используется для подтверждения команды. Последующее чтение
общее для действия и его вызывающей карточки. Отменяются только устаревшие GET:
уже отправленный POST не отменяется и не повторяется автоматически. Ответ из
старого поколения не меняет DOM, кнопки или подписчиков; локальная отмена не
выдаётся за сетевую ошибку. Последнее принятое значение остаётся доступно новым
подписчикам как кэш, не как новое измерение. Поведение проверяет
`scripts/dev/test-alice-lifecycle.mjs` на полном shipped IIFE и отложенном transport.

## Gateway reachability — поле `gateway` в опросе статуса (1.0.6.58)

Карточка опрашивает `sa02m_alice_api.cgi` GET (`full_config`) каждые 5 с. Опрос
**не ходит в сеть**: до 1.0.6.58 каждый GET пинговал
`https://alice.cyntron.ru/v1.0/ping` с тайм-аутом 5 с, и один медленный пинг
переключал карточку в «Шлюз недоступен» при живом подключении (стенд 1.135,
2026-09-28: 8 из 22 опросов за 3 мин, каждый GET 4–12 с).

- **Живая сессия клиента — сама доказательство.** `status.state == connected` и
  `ts` не старше `STATUS_STALE_S` (или `ts` нет — клиент без heartbeat) ⇒
  `available: true`, `source: "client"`; проба не выполняется.
- **Иначе — кеш пробы** `/var/lib/sa02m-alice/gateway_probe.json`
  (`{ts, probe, ok_ts, fail_count}`; не идентичность платы). На работающей
  плате он лежит в каталоге идентичности, но в образ не уходит: белый список
  площадки 3 пускает туда только `ca.crt.pem`, поэтому снятие образа стирает
  и этот файл, и `gateway_probe.lock`
  (`docs/contracts/image-identity-reset.md` §2). Клон без кеша отвечает
  `checking`, а не чужим вердиктом донора. Обновляется не чаще
  `GATEWAY_PROBE_TTL_S` (60 с) после успеха и `GATEWAY_PROBE_RETRY_S` (15 с)
  после неудачи. Под CGI (`SA02M_ALICE_PROBE_REFRESH=spawn`) обновление идёт
  отсоединённым процессом, ответ опроса его не ждёт; вне CGI (служба
  `sa02m-alice-config`, тесты) — в запросе, но так же не чаще TTL. Каталог
  кеша создаёт tmpfiles.d, не веб-слой: без него ответ просто не кешируется.
- **Одна неудача не переключает.** После успеха `available` остаётся `true`,
  пока подряд не наберётся `GATEWAY_PROBE_FAIL_THRESHOLD` (2) неудачных проб;
  без успеха в истории первая же неудача — `false`.
- **Нет данных — не отрицательный ответ.** Кеша нет или он старше
  `GATEWAY_PROBE_MAX_AGE_S` (180 с) ⇒ `state: "checking"`, `available: false`;
  карточка показывает нейтральное «Проверяется», а не «Недоступен».
- Поля: `gateway.available` (bool, как раньше), `gateway.state ∈ reachable |
  unreachable | checking`, `gateway.source ∈ client | probe`,
  `gateway.checked_at` (время пробы, для `source: probe`), `gateway.probe`
  (последний результат пробы; для `source: client` — `{available: true,
  source: "client"}`). Старый закешированный бандл читает только `available`
  и на время `checking` покажет «Шлюз недоступен» — секунды, не ложное
  «доступен».
- **Действия, которым нужен свежий ответ** — `link` / `complete_link` /
  `unlink` и POST `available` — по-прежнему пробуют шлюз сами, мимо кеша.
- Проверка: `opt/sa02m-alice/tests/test_gateway_reachability.py` (строка
  `py-unit-alice`) и `scripts/dev/test-alice-gateway-status.mjs` (строка
  `js-unit-alice-gateway`, карточка).

## Client status file → web API cert / link truth (1.0.5.80)

The cert dir `/var/lib/sa02m-alice` is `www-data:www-data 0700` (key 0600,
owner www-data) — the enroll write runs as `www-data` inside
`sa02m_alice_api.cgi`, and the client that uses the cert runs as root; no other
user can enter it (home of the mode: `etc/tmpfiles.d/sa02m-alice.conf`,
re-asserted by `scripts/06-alice.sh`; why: `docs/bugs/BUGLOG.md` 2026-08-26
13:30, 1.0.6.14). A reader that cannot enter the dir MUST NOT probe it with
`isfile()` — that is permission-blind and returns a false "absent" — so the
status file below is the first source of cert truth, and a local check runs
only where the caller can actually traverse the dir
(`sa02m_alice/config/api.py::cert_presence`).

- **Status file** `/run/sa02m-alice/status.json` (client, root, mode 0644,
  rewritten on every state change): `{state, ts, version, cert_present:
  bool, config_watch: bool, …}` — `cert_present` is evaluated by the client on
  EVERY write (`sa02m_alice/client/main.py::_write_status`), so the file is the
  source of cert truth for unprivileged readers. Additive: older keys unchanged.
  In the `connected` state the file also carries `mqtt_connected: bool` and
  `mqtt_reconnects: int` (1.0.6.66, §Broker reconnect) — the broker link
  underneath the gateway session, and the CONNACKs past the first on that
  link (the client opens a new link, and the count restarts at 0, each time
  it re-dials the gateway).
- Перечень состояний — одна строка, один дом в этом документе (её читает
  валидирующий тест; дом в коде — константы `STATE_*` в
  `sa02m_alice/common/constants.py`):

  `state ∈ disabled | offline | connecting | connected | error | missing_deps | missing_cert | missing_identity | unlinked | unlink_failed`

  `missing_identity` пишет только облачный профиль (в свой файл), остальные —
  оба. Подписи для карточек: `ALICE_STATE_MAP` (`app/alice.js`) и
  `CLOUD_CTRL_STATE_MAP` (`cloud.js`); `unknown` есть только в картах — это
  запасная подпись, клиент такого состояния не пишет.
- **`unlinked` / `unlink_failed` (1.0.6.32)** — плата отвязана в облаке: привязка
  стёрта локально, плата готова к новой привязке (`unlink_failed` — отвязка
  подтверждена, но стереть файлы не удалось; клиент повторяет попытку). Форма
  ключей `reason` / `reason_class` / `unlinked_at` / `restored` — **общий словарь
  обеих дверей, его дом `docs/contracts/cloud-agent-status.md` §Поля stand-down**
  (здесь не пересказывается). Долговечный маркер — три ключа `unlinked_at` /
  `unlinked_reason` / `unlinked_reason_text` в `[client]`
  `sa02m-alice-client.conf`; это **идентичность, а не конфигурация** — кто и
  когда их стирает, `docs/contracts/image-identity-reset.md` §2/§6.
  `client_enabled` при отвязке **остаётся включённым**: карточка прячет всю
  строку привязки при выключенном клиенте, а именно её кнопка «Привязать» нужна
  следующему владельцу; цикл и без флага замолкает — без сертификата клиент
  уходит в мягкое ожидание на любом транспорте.
  Если файлы ещё на диске из-за ошибки удаления, клиент также прекращает
  подключение. Карточка показывает причину и блокирует привязку до успешной
  очистки. Во время ожидания новой привязки остаются видны время и причина
  отвязки в файле состояния. При новом запросе на привязку ссылка на вход
  становится доступна даже до обновления состояния клиента.
  События предыдущего соединения не выполняют команды и не меняют каталог.
  Запоздалый ответ от старой привязки не меняет файлы новой. При смене
  привязки во время запроса API возвращает `enrollment_changed`, а при
  незаконченной очистке — `wipe_failed`. Проверки охватывают также событие
  без аргументов и смену владельца во время запроса в `test_binding_reset.py`.
  Перед заменой файлов клиент готовит сертификат, ключ, CA и подтверждение
  заявки. При ошибке публикации API возвращает `issue_failed` и восстанавливает
  старые файлы из временных ссылок. Эта проверка воспроизводит единичный
  отказ записи. Восстановление после потери питания требует испытаний на плате.
  Осторожно, два разных пространства имён на одно слово: `unlink_failed` здесь —
  **состояние статуса** (стереть не удалось), а в ответе API
  `sa02m_alice_api.cgi` — **токен ошибки** отказа шлюза.
- `config_watch` is `true` when the running client re-reads the device document
  without a restart. The privileged web trigger
  (`usr/local/sbin/sa02m-alice-web-trigger.sh`) reads it — together with unit
  liveness and `ts` freshness (`STATUS_STALE_S`, 3× the 30 s heartbeat) — to
  decide whether a binding edit still needs a restart. **Absent, false, or
  stale ⇒ restart**, the pre-1.0.6.19 behaviour: the client and the helper ship
  together in one `06-alice.sh` run, while the CGI arrives by web update, so a
  newer CGI against an older client is normal and must not change anything.
- **API** (`sa02m_alice_api.cgi` GET / `full_config`) `mtls.cert_present` is
  tri-state — `true` / `false` when known, `null` when this process cannot tell —
  with `mtls.cert_check` naming the source: `"client"` (status file),
  `"local"` (own `isfile()`, only when the process can traverse the dir; a
  missing dir is a definite `false`), `"unreadable"` (dir present, not
  traversable → `null`). Never a false `false`.
- `link.linked` = enabled ∧ `gateway.available` (§Gateway reachability) ∧ `status.state == connected` ∧
  `cert_present is not false` — a live mTLS session is itself proof of the cert;
  only an explicit `false` vetoes.
- В карточке Алисы значение `cert_present` отображается как «Есть», «Нет»
  или «н/д». Состояние `unlink_failed` имеет приоритет над наличием
  сертификата. В остальных случаях подключение или наличие сертификата
  подтверждает привязку. Проверка видимости причины в браузере находится
  в `scripts/dev/integration-recovery-browser.mjs`.
- `pending_claim.json` is KEPT after a successful issue (`issued: true`) — the
  gateway requires `claim_token` for `/controller/unlink`; the status/link view
  never reads it.
- Успешную отвязку подтверждает HTTP 200 с `ok: true`. Если шлюз передаёт
  `controller_sn`, он должен совпадать с серийным номером запроса.
  Для совместимости принимается и пустой объект `{}`. Отказ внутри HTTP 200,
  незавершённое действие, разрыв ответа или подмена HTML сохраняют файлы.
- A gateway **404 whose JSON `detail` says `controller not linked`,
  `controller already unlinked` or `already unlinked`** in answer to the operator's unlink is a confirmed unlink
  and erases the local binding — honoured **only over `https`** (urlopen's
  verifying TLS context is what makes that answer the gateway's;
  `[gateway] http_url` is operator-settable, and over plain http a LAN peer
  could answer the POST) and **only on the parsed JSON `detail`**, never on a
  raw body (1.0.6.39). Validating: `test_binding_reset.py`
  `TestN3LocalUnlinkRefusals` / `TestLocalUnlinkSuccess`.

Validating tests: `opt/sa02m-alice/tests/test_cert_status.py`,
`test_reload_watch.py`; перечень состояний, константы, места записи и подписи
обеих карточек сверяет как множества
`opt/sa02m-alice/tests/test_status_contract.py::test_status_state_enum_matches_contract_and_cards`,
а поведение сброса привязки — `test_binding_reset.py`; со стороны рендера то же
состояние проверяет `scripts/dev/cloud-card-smoke.mjs` (строка реестра
`cloud-card-smoke`). Cross-language handshake — строка `alice-reload-handshake`.

## Profiles (1.0.6.26) — one package, two units

`sa02m_alice.client.main --profile {yandex,cloud}` (env `SA02M_ALICE_PROFILE`
too; default `yandex`). Every machine name stays (`opt/sa02m-alice`,
`/etc/sa02m-alice/*`, `SA02M_ALICE_*`); only the UI names it «Умный дом».
Reconnect backoff, watchdog, in-place document reload, retained grace, the
30 s snapshot cadence and the event table above are shared unchanged.

| | `yandex` — `sa02m-alice-client.service` | `cloud` — `sa02m-cloud-control.service` |
|---|---|---|
| Enable flag (`sa02m-alice-client.conf`) | `client_enabled` | `cloud_control_enabled` (default `false`) |
| Endpoint | `[gateway] wss_url` (`wss://alice.cyntron.ru/controller/socket.io`) | `[gateway] cloud_control_url` (`wss://cloud.cyntron.ru/control/socket.io`; nginx rewrites to the hub's `/controller/socket.io`) |
| Identity | mTLS device cert (`/var/lib/sa02m-alice`) | the cloud agent's `device_id` (`/etc/sa02m-cloud/agent.conf`) + `device_secret` (0600 root); **never** `_controller_sn()` |
| Auth on connect | client cert | (1) `POST <api_url>/control/token` `{device_id, device_secret}` → `{ok, token, expires_in_s:600}` (`api_url` from `agent.conf`, override `[gateway] cloud_token_url`); (2) header `X-Control-Token: <jwt>` + the existing `X-Client-Version` / `X-FW-Version` / `X-HW-Variant`. No `X-Controller-SN`, no device id/secret headers, no client cert (plain TLS, system roots). A **fresh token on every (re)connect**, never persisted or logged. |
| Token refusal | — | `ok:false` / 403 ⇒ state `error` with the fleet's reason (`revoked`, `invalid credential`); 429 (the fleet's per-IP / per-device throttle) ⇒ `error` with reason `too many requests` — reachable only under an abnormal reconnect rate, the ladder resets only after a ≥ 60 s session; 503 ⇒ `offline` (cloud control not enabled on the host); normal reconnect backoff in every case |
| Missing prerequisite | `missing_cert` standby (exit 0 on disable) | `missing_identity` standby — `agent.conf` has no `device_id`/`serial` or the secret file is absent |
| Status file | `/run/sa02m-alice/status.json` | `/run/sa02m-alice/status-cloud.json`, same shape + `profile` + `identity_present` (the root client's answer — the www-data API reads it first, exactly like `cert_present`); states `disabled, connecting, connected, offline, error, missing_deps, missing_identity` |
| Discovery | filtered on `alice_visible` | all devices + tile fields |
| `controller_unlink` | handled | not registered, ignored |
| Сброс привязки (stand-down) | да — общее ядро, `threshold = 1` | **нет, и это названный не-цель** (D4): профиль не несёт своей идентичности — он аутентифицируется `device_id` + `device_secret` облачного агента, и их стирает собственный stand-down агента. Второй писатель на одну привязку — это возвращённый класс «пересчёта», два процесса наперегонки стирают одну идентичность. Поведение при отказе не меняется: `error` с причиной флота и обычная лестница отступа |
| Hub session key | controller serial | `cloud:<device_id>` — nothing on the board depends on it |

The web API (`sa02m_alice_api.cgi`, one CGI for both cards) adds a
`cloud_control` block to `status`/`full_config`: `{enabled, state, ts, error,
cloud_enrolled, cloud_check}` — `cloud_enrolled` is tri-state like
`mtls.cert_present` (`true`/`false`/`null` = unknowable, `cloud_check` names
the source). Actions `cloud_control_enable` / `cloud_control_disable` flip the
flag and nudge the unit through the privileged trigger's `cloud-enable` /
`cloud-disable` verbs (sudoers-pinned). A binding mutation restarts/reloads
**both** enabled units (`restart` verb: the in-place reload check runs per
unit against its own status file; a disabled cloud unit is left alone).

Validating tests: `opt/sa02m-alice/tests/test_cloud_profile.py`,
`test_state_origin.py`, `test_tile_fields.py`, `test_cloud_control_api.py`;
the trigger verbs by `scripts/dev/test-alice-reload-handshake.sh` and the
sudoers pin by `.ai-dev/quality/checks/sudoers-pin-contract.sh`.

### Catalogue profiles other than `yandex` / `cloud` (1.0.7.0)

A `DeviceRegistry` built with any other profile — today only `homekit`
(`constants.PROFILE_HOMEKIT`), the HomeKit bridge's
(`docs/contracts/homekit-bridge.md` §1) — reads the catalogue through the same
`_items` filter as every other path: `cloud_only` items are dropped (as on
`yandex`). The Alice-exposed scene rows are never attached there. The
`homekit` profile attaches instead the scenes ticked in `homekit_scenes` that
are enabled `type: scene` rows, as `scene-hk-<sid>` (the scene row shape
above plus `scene_id` and `homekit_visible: true`;
`scene_devices.homekit_scene_projection`); any other profile attaches none. `catalogue_items()` returns that view — deep
copies in document order, with no `alice_visible` filtering and nothing
stripped (that is Yandex policy). Validating:
`opt/sa02m-homekit/tests/test_registry_profile.py`,
`opt/sa02m-alice/tests/test_device_registry.py` (`TestCatalogueItems`).

## Non-goals

- Copying `wb-mqtt-alice` source (MIT-WB).
- Storing Yandex OAuth tokens on the controller.
- On-device Home Assistant.
