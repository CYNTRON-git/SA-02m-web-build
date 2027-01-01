/* SA-02m — Умный дом (вкладка «Управление»): комнаты / устройства / привязки
   + «Управление из облака». Classic script loaded AFTER app/alice.js: it rides
   the Alice card's status poll through window.sa02mAliceOnData (one CGI poll
   for both cards) and calls the same CGI through window.sa02mAliceApi. The
   bindings modal (#sh-modal) moved here from the Alice card in 1.0.6.26. */

(function () {
'use strict';

function uiT(s) {
  return window.sa02mI18n ? window.sa02mI18n.t(String(s)) : String(s);
}

function $(id) { return document.getElementById(id); }

// The shared CGI + poll pipeline is alice.js's; read the handles lazily so a
// load-order slip degrades to "no data" rather than a TypeError at parse.
function shApi(body) {
  if (typeof window.sa02mAliceApi !== 'function') return Promise.reject(new Error('alice api missing'));
  return window.sa02mAliceApi(body);
}

function shRefresh() {
  if (typeof window.sa02mAliceRefresh !== 'function') return Promise.resolve(null);
  return window.sa02mAliceRefresh();
}

// The STRUCTURED inventory (1.0.6.38): the picker groups by COM port →
// module → DI/DO/AI/AO, which a flat topic list cannot express. The CGI still
// answers the flat shape without the parameter, so an older cached page keeps
// working against a new board.
// Bounded (audit C7): the CGI's own budget is 15 s under nginx's 20 s, and
// the modal can offer manual entry while a slow request finishes.
// Keep just one request in flight at a
// time: a poll landing while the modal opens must not fan out into a second
// CGI fork on the shared ARM target.
const SH_TOPICS_TIMEOUT_MS = 24000;
let _shTopicsInflight = null;
function shTopics() {
  if (_shTopicsInflight) return _shTopicsInflight;
  _shTopicsInflight = fetchWithTimeout('cgi-bin/sa02m_alice_topics.cgi?format=inventory', {
    method: 'GET',
    credentials: 'same-origin',
  }, SH_TOPICS_TIMEOUT_MS)
    .then(function (r) { return r.json(); })
    .finally(function () { _shTopicsInflight = null; });
  return _shTopicsInflight;
}

// Transient success notices auto-clear; errors stay until the state changes.
const SH_MSG_TTL_MS = 5000;
const _shMsgTimers = {};

function shSetMsgOn(id, text, ok) {
  const msg = $(id);
  if (!msg) return;
  if (_shMsgTimers[id]) { clearTimeout(_shMsgTimers[id]); _shMsgTimers[id] = null; }
  if (!text) {
    msg.hidden = true;
    msg.textContent = '';
    msg.className = 'cloud-msg';
    return;
  }
  msg.hidden = false;
  msg.textContent = text;
  // ok === null → neutral hint (neither success nor error tint).
  msg.className = 'cloud-msg' + (ok === null ? '' : (ok ? ' is-ok' : ' is-err'));
  if (ok === true) {
    _shMsgTimers[id] = setTimeout(function () {
      _shMsgTimers[id] = null;
      const el = $(id);
      // Only clear what is still this notice — a newer message owns itself.
      if (el && !el.hidden && el.textContent === text) shSetMsgOn(id, '', true);
    }, SH_MSG_TTL_MS);
  }
}

// Modal feedback (#sh-bind-msg). The card-level line moved to the «Облако»
// card with the cloud-control button (1.0.6.29).
function shSetBindMsg(text, ok) { shSetMsgOn('sh-bind-msg', text, ok); }

// ── Vocabulary ─────────────────────────────────────────────────────────────
// Device-type catalog (picker + labels). One home with
// opt/sa02m-alice/sa02m_alice/config/device_types.py — the unit test
// pins the key sets equal. The first ids are the Yandex set; the rest are
// extended types (capability tags and the Alice wire id live in that module).
// RU string (translated by uiT / DICT), falling back to the last dotted
// segment so a new type never renders its raw key.
const SH_DEV_TYPES = {
  'devices.types.sensor': 'Датчик',
  'devices.types.sensor.button': 'Умная кнопка',
  'devices.types.sensor.climate': 'Климат-датчик',
  'devices.types.sensor.gas': 'Датчик газа',
  'devices.types.sensor.illumination': 'Датчик освещённости',
  'devices.types.sensor.motion': 'Датчик движения',
  'devices.types.sensor.open': 'Датчик открытия двери',
  'devices.types.sensor.smoke': 'Датчик дыма',
  'devices.types.sensor.vibration': 'Датчик вибрации',
  'devices.types.sensor.water_leak': 'Датчик протечки воды',
  'devices.types.smart_meter': 'Счётчик',
  'devices.types.smart_meter.cold_water': 'Счётчик холодной воды',
  'devices.types.smart_meter.electricity': 'Счётчик электроэнергии',
  'devices.types.smart_meter.gas': 'Счётчик газа',
  'devices.types.smart_meter.heat': 'Счётчик тепла',
  'devices.types.smart_meter.hot_water': 'Счётчик горячей воды',
  'devices.types.camera': 'Видеокамера',
  'devices.types.media_device': 'Медиаустройство',
  'devices.types.media_device.receiver': 'Ресивер',
  'devices.types.media_device.tv': 'Телевизор',
  'devices.types.media_device.tv_box': 'ТВ-приставка',
  'devices.types.cooking': 'Кухонная техника',
  'devices.types.cooking.coffee_maker': 'Кофеварка',
  'devices.types.cooking.kettle': 'Чайник',
  'devices.types.cooking.multicooker': 'Мультиварка',
  'devices.types.dishwasher': 'Посудомоечная машина',
  'devices.types.iron': 'Утюг',
  'devices.types.vacuum_cleaner': 'Робот-пылесос',
  'devices.types.washing_machine': 'Стиральная машина',
  'devices.types.pet_drinking_fountain': 'Поилка',
  'devices.types.pet_feeder': 'Кормушка',
  'devices.types.humidifier': 'Увлажнитель воздуха',
  'devices.types.purifier': 'Очиститель воздуха',
  'devices.types.thermostat': 'Термостат',
  'devices.types.thermostat.ac': 'Кондиционер',
  'devices.types.ventilation': 'Вентустановка',
  'devices.types.ventilation.fan': 'Вентилятор',
  'devices.types.light': 'Освещение',
  'devices.types.light.ceiling': 'Люстра',
  'devices.types.light.dimmable': 'Диммер',
  'devices.types.light.garland': 'Гирлянда',
  'devices.types.light.lamp': 'Настольная лампа',
  'devices.types.light.sconce': 'Бра',
  'devices.types.light.strip': 'Диодная лента',
  'devices.types.light.torchere': 'Торшер',
  'devices.types.socket': 'Розетка',
  'devices.types.switch': 'Выключатель',
  'devices.types.switch.relay': 'Реле',
  'devices.types.openable': 'Открываемое',
  'devices.types.openable.curtain': 'Шторы',
  'devices.types.openable.valve': 'Шаровой кран',
  'devices.types.openable.door_lock': 'Замок',
  'devices.types.other': 'Другое',
  'devices.types.sensor.air_quality': 'Датчик качества воздуха',
  'devices.types.sensor.smoke_co': 'Датчик дыма и CO',
  'devices.types.sensor.occupancy': 'Датчик присутствия',
  'devices.types.sensor.rain': 'Датчик дождя',
  'devices.types.sensor.freeze': 'Датчик замерзания',
  'devices.types.sensor.soil': 'Датчик почвы',
  'devices.types.sensor.flow': 'Датчик расхода',
  'devices.types.sensor.window': 'Датчик окна',
  'devices.types.sensor.carbon_monoxide': 'Датчик угарного газа',
  'devices.types.sensor.pm25': 'Датчик PM2.5',
  'devices.types.sensor.voc': 'Датчик ЛОВ',
  'devices.types.weather': 'Погода',
  'devices.types.media_device.speaker': 'Колонка',
  'devices.types.remote': 'Пульт',
  'devices.types.cooking.oven': 'Духовой шкаф',
  'devices.types.cooking.microwave': 'Микроволновка',
  'devices.types.cooking.hood': 'Кухонная вытяжка',
  'devices.types.cooking.cooktop': 'Варочная панель',
  'devices.types.refrigerator': 'Холодильник',
  'devices.types.dryer': 'Сушильная машина',
  'devices.types.water_heater': 'Водонагреватель',
  'devices.types.heat_pump': 'Тепловой насос',
  'devices.types.pump': 'Насос',
  'devices.types.ev_charger': 'Зарядная станция',
  'devices.types.openable.blind': 'Жалюзи',
  'devices.types.openable.shutter': 'Рольставни',
  'devices.types.openable.garage': 'Гаражные ворота',
  'devices.types.openable.gate': 'Ворота',
  'devices.types.openable.damper': 'Заслонка',
  'devices.types.openable.door': 'Дверь',
  'devices.types.openable.window': 'Окно',
  'devices.types.openable.awning': 'Маркиза',
  'devices.types.irrigation': 'Полив',
  'devices.types.alarm_panel': 'Охранная панель',
  'devices.types.siren': 'Сирена',
  'devices.types.scene': 'Сцена',
};

// Official category groups for #sh-dev-type (same order as device_types.py).
const SH_DEV_TYPE_GROUPS = [
  {label: 'Датчики', types: [
    'devices.types.sensor', 'devices.types.sensor.button',
    'devices.types.sensor.climate', 'devices.types.sensor.gas',
    'devices.types.sensor.illumination', 'devices.types.sensor.motion',
    'devices.types.sensor.open', 'devices.types.sensor.smoke',
    'devices.types.sensor.vibration', 'devices.types.sensor.water_leak',
    'devices.types.sensor.air_quality', 'devices.types.sensor.smoke_co',
    'devices.types.sensor.occupancy', 'devices.types.sensor.rain',
    'devices.types.sensor.freeze', 'devices.types.sensor.soil',
    'devices.types.sensor.flow', 'devices.types.sensor.window',
    'devices.types.sensor.carbon_monoxide', 'devices.types.sensor.pm25',
    'devices.types.sensor.voc', 'devices.types.weather',
  ]},
  {label: 'Счётчики', types: [
    'devices.types.smart_meter', 'devices.types.smart_meter.cold_water',
    'devices.types.smart_meter.electricity', 'devices.types.smart_meter.gas',
    'devices.types.smart_meter.heat', 'devices.types.smart_meter.hot_water',
  ]},
  {label: 'Медиаустройства', types: [
    'devices.types.camera', 'devices.types.media_device',
    'devices.types.media_device.receiver', 'devices.types.media_device.tv',
    'devices.types.media_device.tv_box', 'devices.types.media_device.speaker',
    'devices.types.remote',
  ]},
  {label: 'Кухонная техника', types: [
    'devices.types.cooking', 'devices.types.cooking.coffee_maker',
    'devices.types.cooking.kettle', 'devices.types.cooking.multicooker',
    'devices.types.dishwasher', 'devices.types.cooking.oven',
    'devices.types.cooking.microwave', 'devices.types.cooking.hood',
    'devices.types.cooking.cooktop',
  ]},
  {label: 'Бытовая техника', types: [
    'devices.types.iron', 'devices.types.vacuum_cleaner',
    'devices.types.washing_machine', 'devices.types.refrigerator',
    'devices.types.dryer',
  ]},
  {label: 'Устройства для животных', types: [
    'devices.types.pet_drinking_fountain', 'devices.types.pet_feeder',
  ]},
  {label: 'Климатическая техника', types: [
    'devices.types.humidifier', 'devices.types.purifier',
    'devices.types.thermostat', 'devices.types.thermostat.ac',
    'devices.types.ventilation', 'devices.types.ventilation.fan',
    'devices.types.water_heater', 'devices.types.heat_pump',
  ]},
  {label: 'Электрооборудование', types: [
    'devices.types.light', 'devices.types.light.ceiling',
    'devices.types.light.dimmable', 'devices.types.light.garland',
    'devices.types.light.lamp', 'devices.types.light.sconce',
    'devices.types.light.strip', 'devices.types.light.torchere',
    'devices.types.socket', 'devices.types.switch',
    'devices.types.switch.relay', 'devices.types.pump',
    'devices.types.ev_charger',
  ]},
  {label: 'Открытие/закрытие', types: [
    'devices.types.openable', 'devices.types.openable.curtain',
    'devices.types.openable.valve', 'devices.types.openable.door_lock',
    'devices.types.openable.blind', 'devices.types.openable.shutter',
    'devices.types.openable.garage', 'devices.types.openable.gate',
    'devices.types.openable.damper', 'devices.types.openable.door',
    'devices.types.openable.window', 'devices.types.openable.awning',
    'devices.types.irrigation',
  ]},
  {label: 'Охрана', types: [
    'devices.types.alarm_panel', 'devices.types.siren',
  ]},
  {label: 'Остальные устройства', types: [
    'devices.types.other', 'devices.types.scene',
  ]},
];

// The on/off device types — the «Включить/выключить» optgroup in #sh-dev-type.
// Named explicitly (not derived from the icon map below) so a type added here
// without an icon is still seeded with a `switch` row and shows the icon
// field; it then falls back to the `generic` icon (shSyncTypeUi).
const SH_ONOFF_TYPES = [
  'devices.types.light',
  'devices.types.socket',
  'devices.types.ventilation.fan',
  'devices.types.switch',
  'devices.types.other',
  'devices.types.pump',
  'devices.types.ev_charger',
  'devices.types.cooking.hood',
  'devices.types.siren',
  'devices.types.scene',
];
// Default tile icon per on/off type (the cloud page draws it); the icon
// select is preselected from this until the operator picks one by hand.
const SH_ICON_BY_TYPE = {
  'devices.types.light': 'bulb',
  'devices.types.socket': 'socket',
  'devices.types.ventilation.fan': 'fan',
  'devices.types.switch': 'relay',
  'devices.types.other': 'generic',
  'devices.types.ventilation': 'fan',
  'devices.types.pump': 'pump',
  'devices.types.ev_charger': 'socket',
  'devices.types.cooking.hood': 'fan',
  'devices.types.siren': 'siren',
  'devices.types.irrigation': 'valve',
};
const SH_ICONS = ['bulb', 'fan', 'socket', 'relay', 'pump', 'valve', 'siren', 'generic'];

// A ventilation unit is neither a plain switch nor a plain sensor: it is
// switched on/off AND carries a setpoint and several readings, so it gets the
// icon picker (the cloud page draws a tile for it) without joining
// SH_ONOFF_TYPES, whose members seed a single «Переключатель» row.
const SH_COMPOSITE_TYPES = ['devices.types.ventilation'];

function shIsCompositeType(type) {
  return SH_COMPOSITE_TYPES.indexOf(type) !== -1;
}

function shIsOnOffType(type) {
  if (SH_ONOFF_TYPES.indexOf(type) !== -1) return true;
  // Light subtypes and the relay switch share the on/off seed + icon field.
  if (String(type).indexOf('devices.types.light.') === 0) return true;
  return type === 'devices.types.switch.relay';
}

function shIconForType(type) {
  if (SH_ICON_BY_TYPE[type]) return SH_ICON_BY_TYPE[type];
  if (String(type).indexOf('devices.types.light') === 0) return 'bulb';
  if (type === 'devices.types.switch.relay') return 'relay';
  return 'generic';
}

function shFillTypeSelect() {
  const sel = $('sh-dev-type');
  if (!sel) return;
  const keep = sel.value;
  sel.innerHTML = '';
  SH_DEV_TYPE_GROUPS.forEach(function (g) {
    const og = document.createElement('optgroup');
    og.dataset.label = g.label;
    og.label = uiT(g.label);
    g.types.forEach(function (type) {
      const opt = document.createElement('option');
      opt.value = type;
      opt.textContent = uiT(SH_DEV_TYPES[type] || type);
      if (type === 'devices.types.sensor') opt.selected = true;
      og.appendChild(opt);
    });
    sel.appendChild(og);
  });
  if (keep) shSetDtype(keep);
}

// Reading kind (row select value) → the Yandex pin
// (docs/contracts/alice-mqtt-mapping.md). `kindOf` picks the item shape:
// cap = on_off capability, float = float property (instance + unit + an
// optional unit conversion), event = event property (instance + events[]).
// `type` is the device type auto-suggested when this kind leads the card.
// `scale` converts what the Modbus→MQTT bridge publishes into the unit Yandex
// names; the conversion itself happens once, in the Python converter.
const SH_KINDS = {
  switch:      { kindOf: 'cap',   type: 'devices.types.switch' },
  temperature: { kindOf: 'float', instance: 'temperature', unit: 'unit.temperature.celsius', scale: 1,       type: 'devices.types.sensor.climate' },
  humidity:    { kindOf: 'float', instance: 'humidity',    unit: 'unit.percent',             scale: 1,       type: 'devices.types.sensor.climate' },
  illumination: { kindOf: 'float', instance: 'illumination', unit: 'unit.illumination.lux', type: 'devices.types.sensor.illumination' },
  pressure:    { kindOf: 'float', instance: 'pressure',    unit: 'unit.pressure.mmhg',       scale: 7.50062, type: 'devices.types.sensor.climate' },
  co2:         { kindOf: 'float', instance: 'co2_level',   unit: 'unit.ppm',                 scale: 1,       type: 'devices.types.sensor.climate' },
  tvoc:        { kindOf: 'float', instance: 'tvoc',        unit: 'unit.density.mcg_m3',      scale: 1000,    type: 'devices.types.sensor.climate' },
  voltage:     { kindOf: 'float', instance: 'voltage',     unit: 'unit.volt',                scale: 1,       type: 'devices.types.sensor' },
  amperage:    { kindOf: 'float', instance: 'amperage',    unit: 'unit.ampere',              scale: 1,       type: 'devices.types.sensor' },
  power:       { kindOf: 'float', instance: 'power',       unit: 'unit.watt',                scale: 1,       type: 'devices.types.sensor' },
  battery_level: { kindOf: 'float', instance: 'battery_level', unit: 'unit.percent', type: 'devices.types.sensor' },
  electricity_meter: { kindOf: 'float', instance: 'electricity_meter', unit: 'unit.kilowatt_hour', type: 'devices.types.smart_meter.electricity' },
  water_leak: { kindOf: 'event', instance: 'water_leak', events: ['dry', 'leak'], type: 'devices.types.sensor.water_leak' },
  smoke: { kindOf: 'event', instance: 'smoke', events: ['not_detected', 'detected'], type: 'devices.types.sensor.smoke' },
  motion:      { kindOf: 'event', instance: 'motion',      events: ['detected', 'not_detected'], type: 'devices.types.sensor.motion' },
  // A door/lid contact (a Home Connect `door_open`, a reed DI): the Yandex
  // open sensor, HomeKit ContactSensor (M12).
  open:        { kindOf: 'event', instance: 'open',        events: ['opened', 'closed'], type: 'devices.types.sensor.open' },
  // A report-only on/off (`writable: false`): Alice answers INVALID_ACTION and
  // publishes nothing, HomeKit shows a sensor (M06). The validator stamps it on
  // every Home Connect binding anyway (read-only source).
  state_ro:    { kindOf: 'cap', writable: false, type: 'devices.types.sensor' },
  // An MR-02m DI in «Кнопка» mode: HomeKit StatelessProgrammableSwitch (M16)
  // from the module's press counters beside the DI topic.
  button:      { kindOf: 'event', instance: 'button', events: ['click', 'double_click', 'long_press'], type: 'devices.types.sensor.button' },
  // Ventilation unit (Carel AHU). `range` is a writable setpoint, so its
  // bounds travel with it; `cloudOnly` marks a reading Yandex has no instance
  // for — it reaches the cloud control page and is dropped from everything
  // the Alice profile sends (docs/contracts/alice-mqtt-mapping.md).
  setpoint:    { kindOf: 'range', instance: 'temperature', unit: 'unit.temperature.celsius', range: { min: 0, max: 99, precision: 0.5 }, type: 'devices.types.ventilation' },
  // Thermostat setpoint (HomeKit Thermostat, M17: bounds 0–50 °C). A stored
  // range row still resolves to `setpoint` (listed first) and round-trips.
  thermostat_setpoint: { kindOf: 'range', instance: 'temperature', unit: 'unit.temperature.celsius', range: { min: 5, max: 35, precision: 0.5 }, type: 'devices.types.thermostat' },
  supply_temp: { kindOf: 'float', instance: 'temperature', unit: 'unit.temperature.celsius', scale: 1, type: 'devices.types.ventilation' },
  return_water: { kindOf: 'float', instance: 'return_water_temperature', unit: 'unit.temperature.celsius', scale: 1, cloudOnly: true, type: 'devices.types.ventilation' },
  room_temp:   { kindOf: 'float', instance: 'room_temperature', unit: 'unit.temperature.celsius', scale: 1, cloudOnly: true, type: 'devices.types.ventilation' },
  outdoor_temp: { kindOf: 'float', instance: 'outdoor_temperature', unit: 'unit.temperature.celsius', scale: 1, cloudOnly: true, type: 'devices.types.ventilation' },
  plant_state: { kindOf: 'event', instance: 'plant_state', events: ['run', 'stop', 'alarm'], cloudOnly: true, type: 'devices.types.ventilation' },
  unit_status: { kindOf: 'event', instance: 'unit_status', cloudOnly: true, type: 'devices.types.ventilation' },
  alarm:       { kindOf: 'event', instance: 'alarm', events: ['alarm', 'normal'], cloudOnly: true, type: 'devices.types.ventilation' },
  // Lamp card: brightness is the LED's 0…255 channel, not a percent. Colour
  // is rgb only — the strip's `white` is a separate PWM channel and its
  // `temperature` is an NTC in °C, so neither is a colour temperature.
  brightness:  { kindOf: 'range', instance: 'brightness', range: { min: 0, max: 255, precision: 1 }, type: 'devices.types.light' },
  wb_brightness: { kindOf: 'range', instance: 'brightness', unit: 'unit.percent', range: { min: 0, max: 100, precision: 1 }, type: 'devices.types.light' },
  triac_fan: { kindOf: 'range', instance: 'fan_speed', unit: 'unit.percent', range: { min: 40, max: 100, precision: 1 }, rangeScale: 0.1, cloudOnly: true, type: 'devices.types.ventilation.fan' },
  triac_brightness: { kindOf: 'range', instance: 'brightness', unit: 'unit.percent', range: { min: 0, max: 100, precision: 1 }, rangeScale: 0.1, type: 'devices.types.light' },
  color:       { kindOf: 'color', instance: 'rgb', type: 'devices.types.light' },
  // Curtain / valve position, «на 50 %». The on/off row is a separate kind
  // (`switch`) on one command topic; two reverse outputs are not one switch.
  open_pct:    { kindOf: 'range', instance: 'open', unit: 'unit.percent', range: { min: 0, max: 100, precision: 1 }, type: 'devices.types.openable.curtain' },
};

// Russian source labels — NOT passed through uiT() when a row is built: the
// i18n engine remembers a node's first text as its original, so an English
// label baked in at build time would stay English after a switch back to RU.
// Emitting the RU source lets the DICT observer own both directions.
const SH_KIND_LABELS = {
  switch: 'Переключатель',
  temperature: 'Температура',
  humidity: 'Влажность',
  illumination: 'Освещённость',
  pressure: 'Давление',
  co2: 'Углекислый газ',
  tvoc: 'Летучие вещества',
  voltage: 'Напряжение',
  amperage: 'Ток',
  power: 'Мощность',
  battery_level: 'Заряд батареи',
  electricity_meter: 'Электроэнергия',
  water_leak: 'Протечка',
  smoke: 'Дым',
  motion: 'Движение',
  open: 'Открытие',
  state_ro: 'Состояние (только чтение)',
  button: 'Кнопка',
  setpoint: 'Уставка температуры',
  thermostat_setpoint: 'Уставка термостата',
  supply_temp: 'Температура притока',
  return_water: 'Температура обратной воды',
  room_temp: 'Температура в помещении',
  outdoor_temp: 'Температура снаружи',
  plant_state: 'Состояние установки',
  unit_status: 'Статус установки (текст)',
  alarm: 'Авария',
  brightness: 'Яркость',
  wb_brightness: 'Яркость, %',
  triac_fan: 'Вытяжка 4TO6DI, %',
  triac_brightness: 'Яркость 4TO6DI, %',
  color: 'Цвет',
  open_pct: 'Положение, %',
};

// Sentinel option value for a hand-edited binding whose instance is outside
// SH_KINDS: the row's select is locked on it and save touches only the
// topic (instance/unit/scale preserved verbatim).
const SH_KIND_RAW = '__raw__';

// Item types the form can express; anything else on a device is preserved
// untouched through an edit.
const SH_MANAGED_TYPES = [
  'devices.capabilities.on_off',
  'devices.capabilities.range',
  'devices.properties.float',
  'devices.properties.event',
  'devices.capabilities.color_setting',
];

function shIsManagedItem(item) {
  return !!item && SH_MANAGED_TYPES.indexOf(item.type) !== -1;
}

function shItemInstance(item) {
  return (item && item.parameters && item.parameters.instance) || '';
}

// The kind key describing a stored item, or the raw sentinel when its instance
// is one we do not offer.
function shKindForItem(item) {
  if (!item) return SH_KIND_RAW;
  if (item.type === 'devices.capabilities.on_off') return item.writable === false ? 'state_ro' : 'switch';
  const inst = shItemInstance(item);
  const isRange = item.type === 'devices.capabilities.range';
  if (isRange && inst === 'brightness' && item.range_scale == null &&
      item.parameters.unit === 'unit.percent' && item.parameters.range?.min === 0 &&
      item.parameters.range.max === 100) return 'wb_brightness';
  const wantEvent = item.type === 'devices.properties.event';
  const keys = Object.keys(SH_KINDS);
  for (let i = 0; i < keys.length; i++) {
    const spec = SH_KINDS[keys[i]];
    const specRange = spec.kindOf === 'range';
    const isEvent = spec.kindOf === 'event';
    if (specRange !== isRange) continue;
    if (isRange && (spec.rangeScale || 1) !== (item.range_scale == null ? 1 : item.range_scale)) continue;
    if (spec.instance !== inst || isEvent !== wantEvent) continue;
    // temperature is claimed by two kinds — a plain climate sensor and the
    // unit's supply-air reading. They write the same item, so the first match
    // round-trips an edit unchanged either way.
    return keys[i];
  }
  return SH_KIND_RAW;
}

// Every managed binding of a device, in stored order (capabilities first) —
// one form row each.
function shDetectRows(dev) {
  const rows = [];
  const push = function (item) {
    if (!shIsManagedItem(item)) return;
    rows.push({
      kind: shKindForItem(item),
      topic: (item && item.mqtt) || '',
      inverted: !!(item && item.inverted),
      rawItem: item,
    });
  };
  ((dev && dev.capabilities) || []).forEach(push);
  ((dev && dev.properties) || []).forEach(push);
  return rows;
}

function shMakeManagedItem(kind, topic, inverted, meta = shTopicMeta[topic]) {
  const spec = SH_KINDS[kind];
  if (spec && spec.kindOf === 'range') {
    const parameters = {
      instance: spec.instance,
      range: { min: spec.range.min, max: spec.range.max, precision: spec.range.precision },
    };
    // Brightness is 0…255 with no unit. Every older range kind has one, and
    // omitting the key keeps those documents byte-identical.
    if (spec.unit) parameters.unit = spec.unit;
    if (kind === 'wb_brightness' && meta?.wbStep === 0.1) parameters.range.precision = 0.1;
    const item = {
      type: 'devices.capabilities.range',
      mqtt: topic,
      retrievable: true,
      reportable: true,
      parameters: parameters,
    };
    if (spec.rangeScale) item.range_scale = spec.rangeScale;
    if (spec.cloudOnly) item.cloud_only = true;
    return item;
  }
  if (!spec || spec.kindOf === 'cap') {
    const cap = {
      type: 'devices.capabilities.on_off',
      mqtt: topic,
      retrievable: true,
      reportable: true,
      parameters: { instance: 'on' },
    };
    // Emitted ONLY when true — an unchecked box writes the item a pre-1.0.6.29
    // version wrote (the `scale` rule; the validator drops a stored `false`).
    if (inverted) cap.inverted = true;
    if (spec && spec.writable === false) cap.writable = false;
    return cap;
  }
  if (spec.kindOf === 'color') {
    return {
      type: 'devices.capabilities.color_setting',
      mqtt: topic,
      retrievable: true,
      reportable: true,
      parameters: { instance: spec.instance },
    };
  }
  if (spec.kindOf === 'event') {
    const item = {
      type: 'devices.properties.event',
      mqtt: topic,
      retrievable: true,
      reportable: true,
      parameters: { instance: spec.instance },
    };
    // A free-text status line has no closed value set to declare.
    if (spec.events) {
      item.parameters.events = spec.events.map(function (v) { return { value: v }; });
    }
    if (spec.cloudOnly) item.cloud_only = true;
    return item;
  }
  const item = {
    type: 'devices.properties.float',
    mqtt: topic,
    retrievable: true,
    reportable: true,
    parameters: { instance: spec.instance, unit: spec.unit },
  };
  // Emitted ONLY when it converts something: every kind that existed before
  // this version writes a byte-identical item to the one it wrote yesterday.
  if (spec.scale && spec.scale !== 1) item.scale = spec.scale;
  if (spec.cloudOnly) item.cloud_only = true;
  return item;
}

// The (item type, instance) pair a row will write — the address Yandex uses,
// and therefore what may not repeat within one device.
function shRowPair(kind, rawItem) {
  if (kind === SH_KIND_RAW) {
    return (rawItem && rawItem.type ? rawItem.type : '') + '|' + shItemInstance(rawItem);
  }
  const item = shMakeManagedItem(kind, '');
  return item.type + '|' + shItemInstance(item);
}

// ── Reading rows («Показания») ──────────────────────────────────────────────
// #sh-rows is USER-owned: only the functions below touch it. The poll-driven
// render must never read or rebuild it, or a poll landing mid-edit would wipe
// half-filled rows (the renderer-owned-container trap).

// Picker inventory, cached once per modal open so a refresh never rebuilds an
// existing row or resets the value chosen in it.
let shTopicList = [];
// The inventory's devices, and `topic → {devTitle, devShort, chLabel}` for the
// row buttons. `shInvOk` false means the board could not answer: the picker
// then falls back to hand entry and keeps whatever is already bound
// (fail-closed — a picker outage may not silently blank a binding).
let shInvDevices = [];
let shInvOk = false;
let shTopicMeta = {};
// Remember aliases across a failed refresh so manual input cannot bypass a
// missing or disabled channel on a previously identified module.
const shWbIds = new Set();
// True once the operator picks a device type by hand — the first row's kind
// stops auto-filling it, so an edited device is never silently retyped.
let shDtypeTouched = false;
// True once the operator picks an icon by hand — a type change stops
// re-suggesting one.
let shIconTouched = false;

function shRowsHost() { return $('sh-rows'); }

function shRowKindOptions(selected) {
  return Object.keys(SH_KINDS).map(function (k) {
    return '<option value="' + escAttr(k) + '"' + (k === selected ? ' selected' : '') + '>' +
      escHtml(SH_KIND_LABELS[k] || k) + '</option>';
  }).join('');
}

// ── Binding target: the button and its label ────────────────────────────────
// The topic lives in a hidden input, so shCollectRows()/validation read the
// row exactly as they did when it was a <select>. Until 1.0.6.38 the row WAS
// a select of raw paths (`/devices/mr02m-COM3-10/controls/do_3`): every option
// shared the 25-character prefix, nothing said which module or channel that
// was, and a module whose yaml carried no `channels` block offered one option
// for its fourteen channels.

// A bound topic missing from the inventory keeps its own label: editing the
// name alone must never silently retarget — or lose — the binding.
function shBindLabel(topic) {
  if (!topic) return uiT('Выбрать канал…');
  const meta = shTopicMeta[topic];
  if (!meta) return topic + ' · ' + uiT('неизвестный топик');
  // Keep the channel number visible even when a long module name is clipped.
  if (meta.wb) return [meta.chLabel, meta.devShort, meta.devTitle].filter(Boolean).join(' · ');
  const parts = [meta.devTitle];
  if (meta.devShort) parts.push(meta.devShort);
  parts.push(meta.chLabel);
  return parts.join(' · ');
}

function shBindAriaLabel(topic) {
  return uiT('Выбрать канал') + (topic ? ' · ' + shBindLabel(topic) : '');
}

function shBindButtonHtml(topic) {
  const known = !topic || !!shTopicMeta[topic];
  return '<input type="hidden" class="sh-row-topic" value="' + escAttr(topic || '') + '">' +
    '<button type="button" class="btn btn-sm sh-row-bind' + (topic ? '' : ' is-empty') +
    (known ? '' : ' is-unknown') + '" data-act="pick"' +
    ' aria-label="' + escAttr(shBindAriaLabel(topic)) + '"' +
    ' title="' + escAttr(topic || uiT('Выбрать канал')) + '">' +
    escHtml(shBindLabel(topic)) + '</button>';
}

// Refresh a row's button after its hidden input changed (pick / inventory
// arriving after the row was built).
function shSyncBindButton(row) {
  if (!row) return;
  const input = row.querySelector('.sh-row-topic');
  const btn = row.querySelector('.sh-row-bind');
  if (!input || !btn) return;
  const topic = input.value || '';
  btn.textContent = shBindLabel(topic);
  btn.setAttribute('aria-label', shBindAriaLabel(topic));
  btn.title = topic || uiT('Выбрать канал');
  btn.classList.toggle('is-empty', !topic);
  btn.classList.toggle('is-unknown', !!topic && !shTopicMeta[topic]);
}

function shSyncAllBindButtons() {
  const host = shRowsHost();
  if (!host) return;
  host.querySelectorAll('.sh-bind-row').forEach(shSyncBindButton);
}

function shAddRow(kind, topic, rawItem) {
  const host = shRowsHost();
  if (!host) return;
  const locked = kind === SH_KIND_RAW;
  const k = locked ? SH_KIND_RAW : (SH_KINDS[kind] ? kind : 'temperature');
  const row = document.createElement('div');
  row.className = 'sh-bind-row';
  let kindHtml;
  if (locked) {
    // Unknown stored instance: show what is bound, refuse to retype it.
    const inst = shItemInstance(rawItem) || 'custom';
    kindHtml = '<option value="' + escAttr(SH_KIND_RAW) + '" selected>' + escHtml(inst) + '</option>';
  } else {
    kindHtml = shRowKindOptions(k);
  }
  row.innerHTML =
    '<select class="sh-row-kind" aria-label="Вид показания"' + (locked ? ' disabled' : '') + '>' +
    kindHtml + '</select>' +
    shBindButtonHtml(topic || '') +
    '<button type="button" class="btn btn-sm btn-danger sh-row-del" data-act="row-del"' +
    ' aria-label="Удалить показание" title="Удалить показание">✕</button>';
  // JS properties, never data-attributes: the stored item must not be
  // serialised into the markup.
  row._shRawItem = rawItem || null;
  row._shOrigKind = rawItem ? k : null;
  host.appendChild(row);
  shSyncRowFields();
  return row;
}

// «Инвертировать» is a DEVICE-level control (#sh-inv-field), shown only while
// the device has an on/off binding — a reading has no output to invert. It is
// device level, not row level, because a device can hold at most one on_off
// item (validate_device refuses a second one with the same type+instance), and
// on the row it squeezed the topic select below legibility.
function shSyncInvertedField() {
  const field = $('sh-inv-field');
  if (!field) return;
  field.hidden = !shHasOnOffRow();
}

// Every device-level control that depends on the rows, re-synced together.
function shSyncRowFields() {
  shSyncInvertedField();
  shSyncCo2Field();
  shSyncButtonHint();
  const preset = $('sh-preset-hint');
  if (preset) {
    let notice = $('sh-radio-notice');
    if (!notice) {
      notice = document.createElement('p');
      notice.id = 'sh-radio-notice';
      notice.className = 'field-hint text-sm';
      notice.textContent = 'После сохранения устройство станет доступно в облаке ЦИНТРОН, если включено облачное управление.';
      preset.after(notice);
    }
    notice.hidden = !shRowKinds().some(r => shTopicMeta[r.topic]?.zigbee);
  }
}

// The rows' current (kind, topic) pairs.
function shRowKinds() {
  const host = shRowsHost();
  const out = [];
  (host ? host.querySelectorAll('.sh-bind-row') : []).forEach(function (row) {
    const sel = row.querySelector('.sh-row-kind');
    const inp = row.querySelector('.sh-row-topic');
    const kind = (sel && sel.value) || '';
    const raw = row._shRawItem;
    // A locked raw row still names its instance (a hand-edited co2 item).
    const inst = kind === SH_KIND_RAW ? shItemInstance(raw) : ((SH_KINDS[kind] || {}).instance || '');
    out.push({ kind: kind, instance: inst, topic: (inp && inp.value) || '' });
  });
  return out;
}

// «Порог CO₂, ppm» — HomeKit's CarbonDioxideDetected threshold (M15), shown
// only while the device has a CO₂ reading and the HomeKit module is installed.
function shSyncCo2Field() {
  const field = $('sh-co2-field');
  if (!field) return;
  field.hidden = !shHomekitInstalled() || !shRowKinds().some(function (r) { return r.instance === 'co2_level'; });
}

// A «Кнопка» row fires in HomeKit only from the module's press counters, which
// the picker lists only while the DI is in «Кнопка» mode. Unknown inventory ⇒
// no hint (nothing is known either way).
function shButtonHasCounters(topic) {
  return /\/controls\/di_\d{1,2}$/.test(topic) && !!shTopicMeta[topic + '_short'];
}

function shSyncButtonHint() {
  const hint = $('sh-btn-hint');
  if (!hint) return;
  hint.hidden = !shInvOk || !shRowKinds().some(function (r) {
    return r.kind === 'button' && r.topic && !shButtonHasCounters(r.topic);
  });
}

// O5 (Operator 2026-09-28): a NEW device led by a «Кнопка» row starts hidden
// from Alice — Yandex gets no press reports yet. Only until the operator
// touches the toggle; an edited device keeps its stored flag.
let shExportTouched = false;

function shSyncButtonExport() {
  const exportEl = $('sh-dev-export');
  const hint = $('sh-export-hint');
  if (!exportEl || shEditId || shExportTouched) return;
  const first = shRowKinds()[0];
  const button = !!first && first.kind === 'button';
  exportEl.checked = !button && !shRowKinds().some(r => shTopicMeta[r.topic]?.zigbee);
  if (hint) hint.hidden = !button;
}

function shHasOnOffRow() {
  const host = shRowsHost();
  const sels = host ? host.querySelectorAll('.sh-bind-row .sh-row-kind') : [];
  for (let i = 0; i < sels.length; i++) {
    const spec = SH_KINDS[sels[i].value];
    if (spec && spec.kindOf === 'cap') return true;
  }
  return false;
}

function shClearRows() {
  const host = shRowsHost();
  if (host) host.innerHTML = '';
  shSyncRowFields();
}

// Add mode starts on one empty row; the device type follows it, so the form
// never opens showing «Датчик» beside a «Температура» row.
const SH_DEFAULT_KIND = 'temperature';

function shSeedDefaultRow() {
  shAddRow(SH_DEFAULT_KIND, '', null);
  if (!shDtypeTouched) shSetDtype(SH_KINDS[SH_DEFAULT_KIND].type);
  shSyncTypeUi();
}

// The rows are still the untouched seed (nothing bound, nothing chosen) — the
// only state in which a type change may replace them. "Touched" is a JS flag
// set on any change inside the row, NOT the topic select's value: a select
// with options always auto-picks the first one, so the value alone would
// make every fresh seed look chosen.
function shRowsUntouched() {
  const host = shRowsHost();
  const rows = host ? host.querySelectorAll('.sh-bind-row') : [];
  if (rows.length === 0) return true;
  if (rows.length > 1) return false;
  return !rows[0]._shRawItem && !rows[0]._shTouched;
}

// Choosing an on/off type seeds one `switch` row; choosing a sensor type over
// an untouched `switch` seed puts the default reading back. Bound rows are
// never replaced.
// The readings a ventilation unit publishes, in the order the cloud card
// draws them. Outdoor / room stay off the seed: those MQTT controls exist
// with retained 0.0 + meta/error=r when the analogue input is unfitted, and
// binding them paints «0,0 °C улица». Add the kind by hand when the control
// is live and in the Carel point list.
const SH_VENT_ROWS = ['switch', 'setpoint', 'supply_temp', 'return_water',
                      'plant_state', 'unit_status', 'alarm'];

function shSeedRowsForType(type) {
  if (!shRowsUntouched()) return;
  const host = shRowsHost();
  const first = host && host.querySelector('.sh-bind-row .sh-row-kind');
  const current = first ? first.value : '';
  if (shIsCompositeType(type)) {
    // shRowsUntouched() above already guarantees at most one untouched row
    // here, so this only ever replaces a seed, never a bound row.
    shClearRows();
    SH_VENT_ROWS.forEach(function (kind) { shAddRow(kind, '', null); });
    return;
  }
  if (shIsOnOffType(type)) {
    if (current !== 'switch') { shClearRows(); shAddRow('switch', '', null); }
  } else if (current === 'switch') {
    shClearRows();
    shAddRow(SH_DEFAULT_KIND, '', null);
  }
}

function shRowsClick(e) {
  const act = e.target && e.target.closest ? e.target.closest('button[data-act]') : null;
  if (act && act.getAttribute('data-act') === 'pick') {
    shPickOpen(act.closest('.sh-bind-row'));
    return;
  }
  const btn = act && act.getAttribute('data-act') === 'row-del' ? act : null;
  if (!btn) return;
  const host = shRowsHost();
  const row = btn.closest('.sh-bind-row');
  if (!host || !row) return;
  if (host.querySelectorAll('.sh-bind-row').length <= 1) {
    shSetBindMsg(uiT('Нужно хотя бы одно показание'), false);
    return;
  }
  row.parentNode.removeChild(row);
  // Deleting the on/off row takes the «Инвертировать» field with it.
  shSyncRowFields();
  shSetBindMsg('', true);
}

function shCarelControl(topic) {
  const m = /^\/devices\/carel-[^/]+\/controls\/([^/]+)$/.exec(String(topic || ''));
  return m ? m[1] : '';
}

function shLedControl(topic) {
  const m = /^\/devices\/led-[^/]+\/controls\/([^/]+)$/.exec(String(topic || ''));
  return m ? m[1] : '';
}

const SH_CAREL_KIND = {
  unit_on: 'switch',
  setpoint: 'setpoint',
  supply_temp: 'supply_temp',
  return_water_temp: 'return_water',
  room_temp: 'room_temp',
  outdoor_temp: 'outdoor_temp',
  plant_state: 'plant_state',
  unit_status: 'unit_status',
  unit_status_text: 'unit_status',
  alarm: 'alarm',
};

function shApplyCarelTopic(row, topic) {
  const ctrl = shCarelControl(topic);
  if (!ctrl) return;
  const kind = SH_CAREL_KIND[ctrl];
  const kindSel = row && row.querySelector('.sh-row-kind');
  if (kindSel && kind && SH_KINDS[kind] && !kindSel.disabled) kindSel.value = kind;
  if (!shDtypeTouched) {
    shSetDtype('devices.types.ventilation');
    shSyncTypeUi();
  }
}

function shApplyLedTopic(row, topic) {
  const ctrl = shLedControl(topic);
  if (!ctrl) return;
  const kindSel = row && row.querySelector('.sh-row-kind');
  const ledKind = { power: 'switch', brightness: 'brightness', color: 'color' }[ctrl];
  if (ledKind && kindSel && SH_KINDS[ledKind] && !kindSel.disabled) kindSel.value = ledKind;
  if (!shDtypeTouched && ledKind) {
    shSetDtype('devices.types.light');
    shSyncTypeUi();
  }
}

const SH_PRESETS = {
  triac_fan: { type: 'devices.types.ventilation.fan', rows: ['switch', 'triac_fan'], hint: '4TO6DI: включение — DO канала, скорость — AO того же канала. Рабочая скорость 40–100%; выключение отдельной кнопкой сохраняет уставку. Управление скоростью доступно в облаке.' },
  triac_light: { type: 'devices.types.light', rows: ['switch', 'triac_brightness'], hint: '4TO6DI: включение — DO канала, яркость — AO того же канала. Шкала 0–100% соответствует регистру 0–1000; выключение не меняет уставку яркости.' },
  light: { type: 'devices.types.light', rows: ['switch', 'brightness', 'color'], hint: '' },
  curtain: {
    type: 'devices.types.openable.curtain',
    rows: ['switch', 'open_pct'],
    hint: 'Два обратных выхода не склеиваются в одно включение. Сценарий публикует одну команду — её и привяжите. Клапан — тот же набор, тип «Клапан».',
  },
};

function shApplyPreset(name) {
  const preset = SH_PRESETS[name];
  if (!preset) return;
  shClearRows();
  preset.rows.forEach(function (kind) { shAddRow(kind, '', null); });
  shDtypeTouched = true;
  shSetDtype(preset.type);
  shSyncTypeUi();
  const hint = $('sh-preset-hint');
  if (hint) {
    hint.textContent = preset.hint ? uiT(preset.hint) : '';
    hint.hidden = !preset.hint;
  }
}

// A Home Connect control is read-only (the client publishes no `/on`): a
// writable «Переключатель» row picked onto one would be stamped read-only by
// the validator anyway, so the row says so up front — `door_open` as a door
// contact, any other switch control as a read-only state.
function shHcControl(topic) {
  const m = /^\/devices\/hc-[a-z0-9-]+\/controls\/([a-z_]+)$/.exec(String(topic || ''));
  return m ? m[1] : '';
}

function shApplyHcTopic(row, topic) {
  const ctrl = shHcControl(topic);
  const kindSel = row && row.querySelector('.sh-row-kind');
  if (!ctrl || !kindSel || kindSel.disabled) return;
  const spec = SH_KINDS[kindSel.value];
  if (!spec || spec.kindOf !== 'cap' || spec.writable === false) return;
  kindSel.value = ctrl === 'door_open' ? 'open' : 'state_ro';
  const host = shRowsHost();
  const first = host && host.querySelector('.sh-bind-row .sh-row-kind');
  if (!shDtypeTouched && first === kindSel) {
    shSetDtype(SH_KINDS[kindSel.value].type);
    shSyncTypeUi();
  }
}

function shRowsChange(e) {
  const sel = e.target;
  // Any change inside a row (kind or topic) marks it as the operator's: a
  // later type pick must not replace it (see shRowsUntouched).
  const row = sel && sel.closest ? sel.closest('.sh-bind-row') : null;
  if (row) row._shTouched = true;
  // A kind change may reveal or hide the «Инвертировать» field.
  if (sel && sel.classList && sel.classList.contains('sh-row-kind')) {
    shSyncRowFields();
    shSyncButtonExport();
  }
  if (!sel || !sel.classList || !sel.classList.contains('sh-row-kind')) return;
  if (shDtypeTouched) return;
  const host = shRowsHost();
  const first = host && host.querySelector('.sh-bind-row .sh-row-kind');
  if (!first || first !== sel) return;
  const spec = SH_KINDS[sel.value];
  const dtype = $('sh-dev-type');
  if (spec && dtype) { shSetDtype(spec.type); shSyncTypeUi(); }
}

// Read the rows back at save time — the DOM is the state, so there is no
// parallel array to fall out of sync with it.
function shCollectRows() {
  const host = shRowsHost();
  const out = [];
  const seen = {};
  const invEl = $('sh-dev-inverted');
  const inverted = !!(invEl && invEl.checked);
  const nodes = host ? host.querySelectorAll('.sh-bind-row') : [];
  for (let i = 0; i < nodes.length; i++) {
    const row = nodes[i];
    const kindSel = row.querySelector('.sh-row-kind');
    const topicSel = row.querySelector('.sh-row-topic');
    const kind = (kindSel && kindSel.value) || '';
    const topic = (topicSel && topicSel.value) || '';
    if (!topic) return { rows: [], error: uiT('Укажите MQTT-топик для каждого показания') };
    if (!shAcceptsChannel(row, topic, false)) return { rows: [], error: shChannelError(topic) + ' · ' + topic };
    const pair = shRowPair(kind, row._shRawItem);
    if (seen[pair]) {
      return { rows: [], error: uiT('Два показания одного вида в одном устройстве — выберите разные') };
    }
    seen[pair] = true;
    out.push({
      kind: kind,
      topic: topic,
      // Device-level flag, applied to the one on/off binding it can describe.
      inverted: inverted && !!(SH_KINDS[kind] && SH_KINDS[kind].kindOf === 'cap'),
      rawItem: row._shRawItem,
      origKind: row._shOrigKind,
      picked: row._shPickedTopic === topic,
      binding: row._shPickedBinding,
    });
  }
  if (!out.length) return { rows: [], error: uiT('Нужно хотя бы одно показание') };
  return { rows: out, error: null };
}

// The item a row writes: an untouched stored item keeps every field it had
// (instance, unit, scale, hand-added keys) and is only retargeted — the
// round-trip guarantee deployed bindings depend on.
function shRowItem(row) {
  if (row.rawItem && row.origKind === row.kind) {
    const item = JSON.parse(JSON.stringify(row.rawItem));
    if (row.kind === 'wb_brightness' && item.mqtt !== row.topic && shTopicMeta[row.topic]?.wb)
      item.parameters.range.precision = shTopicMeta[row.topic].wbStep;
    item.mqtt = row.topic;
    // The checkbox owns the flag on an on/off item: set it when ticked, drop it
    // when not, so unticking really clears it instead of keeping the old value.
    if (item.type === 'devices.capabilities.on_off') {
      if (row.inverted) item.inverted = true;
      else delete item.inverted;
    }
    return item;
  }
  return shMakeManagedItem(row.kind, row.topic, row.inverted);
}

// ── Channel picker (#sh-pick-modal) ─────────────────────────────────────────
// A dialog with a search field and a one-at-a-time device accordion (the MQTT
// tab's pattern), not a longer <select>: the operator picks a MODULE first and
// then a channel inside it, which is how the hardware is wired and labelled.

// Channel groups, in render order. `other` holds the named controls of the
// non-modular families (a DTV's sensors, a Carel unit's points) — real
// channels with no DI/DO/AI/AO number.
const SH_PICK_GROUPS = [
  { key: 'di', short: 'DI', label: 'Дискретные входы' },
  { key: 'do', short: 'DO', label: 'Дискретные выходы' },
  { key: 'ai', short: 'AI', label: 'Аналоговые входы' },
  { key: 'ao', short: 'AO', label: 'Аналоговые выходы' },
  { key: 'other', short: '', label: 'Показания и команды' },
  { key: 'diag', short: '', label: 'Диагностика' },
];
// Chips filter by group; «Все» is the default and stays the default even when
// a reading kind has a preference. A kind only ever HINTS: the operator
// legitimately binds an AI to «Температура» and a DI to «Движение», and one
// board has both, so a kind may not cut the list (contract §Bindings).
const SH_PICK_CHIPS = [
  { key: '', label: 'Все' },
  { key: 'do', label: 'DO' },
  { key: 'di', label: 'DI' },
  { key: 'ai', label: 'AI' },
  { key: 'ao', label: 'AO' },
];

// Which groups a reading kind is usually bound to — the groups shown first,
// with a «рекомендуется» note. Nothing is hidden.
function shPreferredGroups(kind) {
  const spec = SH_KINDS[kind];
  if (!spec) return [];
  if (spec.kindOf === 'cap') return spec.writable === false ? ['di', 'other'] : ['do', 'di'];
  if (spec.kindOf === 'range') return ['ao', 'other'];
  if (spec.kindOf === 'event') return ['di', 'other'];
  return ['ai', 'other'];
}

let shPickRow = null;      // the row being (re)bound
let shPickOpenDev = '';    // the one expanded device id
let shPickChip = '';
let shPickQuery = '';
let shPickSuggest = false;

const SH_WB_PREFIX = /^(?:config-)?wb(?:io|e2)?-/i;

function shIsWb(dev) {
  return dev.type === 'template' && SH_WB_PREFIX.test(dev.template || dev.wb_model || dev.id);
}

function shWbModel(dev) {
  const model = String(dev.wb_model || dev.model || dev.template || dev.id)
    .replace(/^config-/i, '').replace(/-(?:fw-.*|diag)$/i, '').toUpperCase().replace(/^WB(?=[A-Z])(?!IO-)/, 'WB-');
  return model === 'WB-DALI' && (/^wb-dali3/i.test(dev.template) || dev.wb_dali_gears === true) ? 'WB-DALI3' : model;
}

function shPickDevTitle(dev) {
  const stored = (dev.name && String(dev.name).trim()) || '';
  if (shIsWb(dev)) {
    const model = shWbModel(dev);
    const label = String(dev.model_ru || '').trim();
    const title = label.toUpperCase().includes(model) ? label : [model, label].filter(Boolean).join(' · ');
    return stored && stored !== dev.id && !title.includes(stored) ? stored + ' · ' + title : title;
  }
  if (dev.type === 'mr02m') {
    const sig = dev.model_ru || dev.model || '';
    return uiT('МР-02м') + (sig ? ' ' + sig : '');
  }
  if (dev.type === 'dtv') return uiT('ДТВ-RS-485');
  if (dev.type === 'ce02m3') return uiT('СЭ-02м-3');
  if (dev.type === 'carel') return stored || uiT('Вентустановка Carel');
  if (dev.type === 'controller') return uiT('Контроллер SA-02m');
  return stored || dev.id;
}

// «COM3:10» — the compact form for the row button.
function shPickDevShort(dev) {
  if (!dev.port) return '';
  return dev.port + (dev.address != null && dev.address !== '' ? ':' + dev.address : '');
}

// «COM3 · адрес 10» — the card's second line.
function shPickDevSub(dev) {
  const parts = [];
  if (dev.port) parts.push(dev.port);
  if (dev.address != null && dev.address !== '') parts.push(uiT('адрес') + ' ' + dev.address);
  if (dev.type === 'controller') parts.push(uiT('встроенные выходы'));
  if (shIsWb(dev)) {
    const stamped = Object.values(dev.channels || {}).flat().find(ch => ch?.wb_binding);
    if (stamped) parts.push('SN ' + stamped.wb_binding.serial);
    if (/^wb-dali|-diag$/i.test(dev.template) && dev.wb_dali_gears !== true) parts.push(uiT('Диагностика'));
    if (dev.wb_status !== undefined && dev.wb_status !== 'ready') {
      const status = {offline: 'не в сети', unbound: 'не привязан', read_only: 'Только чтение', no_channels: 'Нет данных'};
      parts.push(uiT(status[dev.wb_status] || 'Недоступно'));
    }
  }
  if (['zigbee','zwave','ble','matter'].includes(dev.type)) {
    if (dev.model) parts.push(dev.model);
    parts.push(dev.id);
    if (!dev.online) parts.push(uiT('не в сети'));
  }
  if (dev.type === 'homeconnect') parts.push(dev.brand ? 'Home Connect · ' + dev.brand : 'Home Connect');
  return parts.join(' · ');
}

function shPickChannels(dev, group) {
  return ((dev.channels || {})[group]) || [];
}

// Only these virtual channels are lamp commands. The gateway's own channels
// (including writable-looking buffer registers) remain diagnostic.
const SH_DALI_GEARS = Object.freeze({dali_da1_0: 'DA1.0', dali_da1_1: 'DA1.1', dali_da3_u: 'DA3'});

function shDaliSpec(dev, ch) {
  if (!ch || dev.template !== 'wb-dali' || dev.wb_dali_gears !== true ||
      ch.web_write !== true || ch.readonly !== false || ch.address != null || ch.hidden || ch.enabled === false)
    return null;
  const tag = ch.tag || ch.name;
  const gear = Object.keys(SH_DALI_GEARS).find(g => tag === g + '_power' || tag === g + '_level');
  if (!gear || (ch.name && ch.name !== tag)) return null;
  if (tag === gear + '_power' && ch.type === 'switch' && (ch.scale ?? 1) === 1)
    return {gear, type: 'switch', min: 0, max: 1, step: 1};
  if (tag === gear + '_level' && ch.type === 'range' && ch.scale === 0.1 &&
      ch.min === 0 && ch.max === 100 && ch.units === '%')
    return {gear, type: 'range', min: 0, max: 100, step: 0.1};
  return null;
}

function shDaliStamp(stamp, gear) {
  return stamp?.template === 'wb-dali' && stamp.serial === 486846 && stamp.gear === gear &&
    Object.keys(stamp).length === 3;
}

function shDaliPair(meta, id, gear) {
  const pair = [['_power', 'switch'], ['_level', 'wb_brightness']].map(([suffix, kind]) => {
    const topic = '/devices/' + id + '/controls/' + gear + suffix;
    return {kind, topic, ch: meta[topic]};
  });
  return pair.every(({kind, ch}) => ch?.wbKind === kind && shDaliStamp(ch.wbBinding, gear)) ? pair : null;
}

// Choose only mappings whose wire values match an existing Home item.
// In particular, a generic range (hue, raw PWM, etc.) is not brightness.
function shWbKind(dev, group, ch) {
  const tag = ch.tag || ch.name || String(ch.topic || '').split('/').pop();
  if (!tag || ch.topic !== '/devices/' + dev.id + '/controls/' + tag ||
      /[/+#]/.test(tag) || ch.enabled === false || dev.enabled === false || ch.hidden || ch.error) return '';
  const type = ch.wb_type || ch.type;
  const unit = ch.units || ch.unit || '';
  const write = (dev.wb_status === undefined || dev.wb_status === 'ready') &&
    ch.command_supported === true && ch.rw === 'rw' && !ch.readonly &&
    ch.wb_binding?.template === dev.template && Number.isInteger(ch.wb_binding?.serial) &&
    ch.wb_binding.serial > 0 && ch.wb_binding.serial < 0xffffffff &&
    /^wb(?:io|e2)?-/i.test(dev.template) && !/-diag$/i.test(dev.template) &&
    !dev.identity_error && /^[A-Za-z0-9._-]{1,64}$/.test(dev.id);
  if (/^wb-dali/i.test(dev.template) && /^dali_/.test(tag)) {
    const spec = shDaliSpec(dev, ch);
    if (!write || !spec || dev.wb_status !== 'ready' || dev.port !== 'COM1' || dev.address !== 146 ||
        !shDaliStamp(ch.wb_binding, spec.gear) || type !== spec.type) return '';
    if (type === 'switch' && group === 'do') return 'switch';
    return type === 'range' && group === 'ao' ? 'wb_brightness' : '';
  }
  const output = write && window.sa02mWbOutputs?.spec(dev.template, ch);
  if (type === 'switch') return group === 'do' && output ? 'switch' : 'state_ro';
  if (type === 'range') return group === 'ao' && output ? 'wb_brightness' : '';
  if (/^(?:deg C|°C)$/i.test(unit) || (!unit && type === 'temperature')) return 'temperature';
  if ((!unit && type === 'rel_humidity') ||
      (/^%(?:,?\s*RH)?$/.test(unit) && (type === 'rel_humidity' || /humidity/.test(tag)))) return 'humidity';
  if (unit === 'ppm' && /co2/.test(tag)) return 'co2';
  if (unit === 'lx' || unit === 'lux' || (!unit && type === 'lux')) return 'illumination';
  if (unit === 'kPa') return 'pressure';
  if (unit === 'mg/m³' && /tvoc/.test(tag)) return 'tvoc';
  if (unit === 'V') return 'voltage';
  if (unit === 'A') return 'amperage';
  if (unit === 'W') return 'power';
  return '';
}

function shWbLabel(ch, kind) {
  const raw = ch.units || ch.unit || '';
  const unit = kind === 'temperature' ? '°C' : kind === 'humidity' || kind === 'wb_brightness' ? '%' :
    raw || (kind === 'illumination' ? 'lx' : '');
  const title = String(ch.title || ch.tag || ch.name || '');
  return title + (unit && !title.endsWith(unit) ? ', ' + unit : '');
}

function shChannelError(topic) {
  const meta = shTopicMeta[topic];
  if (!meta) return uiT('неизвестный топик');
  if (meta.enabled === false) return uiT('отключён в MQTT');
  return meta.command_supported === false ? uiT('Только чтение') : uiT('Недопустимое значение');
}

function shAcceptsChannel(row, topic, picking) {
  if (!row) return false;
  const channel = shTopicMeta[topic];
  const kind = row.querySelector('.sh-row-kind')?.value;
  if (channel?.zigbee) {
    const suggested = channel.zigbee;
    return shInvOk && (kind === suggested || (picking && (shPickSuggest ||
      (kind === 'brightness' && suggested === 'wb_brightness'))));
  }
  if (channel && channel.wb) {
    const suggested = channel.wbKind;
    if (!suggested || !shInvOk) return false;
    if (channel.wbBinding?.gear) {
      const {deviceId, wbBinding} = channel;
      if (!shDaliPair(shTopicMeta, deviceId, wbBinding.gear)) return false;
      if (picking && !shEditId) {
        const link = shDaliLink(Object.values(shDevCache), deviceId, wbBinding.gear);
        if (link.id || link.conflict) return false;
      }
      return kind === suggested || (picking && (shPickSuggest ||
        (kind === 'brightness' && suggested === 'wb_brightness')));
    }
    // A relay may become writable after an offline binding was saved.
    // Reopening it must not require promoting that sensor to a command.
    if (suggested === 'switch' && kind === 'state_ro') return true;
    if (!picking && row._shOrigKind === kind && row._shRawItem?.mqtt === topic &&
        row._shRawItem.type.startsWith('devices.properties.')) return true;
    if (picking && (shPickSuggest || (kind === 'brightness' && suggested === 'wb_brightness'))) return true;
    if (suggested === 'state_ro' && channel.group === 'di' && (kind === 'open' || kind === 'motion')) return true;
    return kind === suggested;
  }
  if (!channel) {
    const match = /^\/devices\/(.+)\/controls\//.exec(topic);
    if (match && /^(?:zb|zw|ble|mt)_[0-9a-f]{16}_[0-9]+$/.test(match[1])) return false;
    if (match && (shWbIds.has(match[1]) || SH_WB_PREFIX.test(match[1]))) return false;
  }
  if (kind === 'wb_brightness') {
    if (picking && shLedControl(topic) === 'brightness') return channel?.command_supported !== false;
    // Keep a pre-existing custom percentage item on its original non-WB topic.
    if (row._shRawItem?.mqtt !== topic || row._shOrigKind !== kind) return false;
  }
  if (!channel || channel.command_supported !== false) return true;
  const item = row._shOrigKind === kind && row._shRawItem;
  if (item) return !item.type.startsWith('devices.capabilities.') || item.writable === false;
  const spec = SH_KINDS[kind];
  return !!spec && (spec.writable === false || spec.kindOf === 'float' || spec.kindOf === 'event');
}

// «6 DO · 8 DI» — what the module is, before it is expanded.
function shPickDevBadges(dev) {
  return SH_PICK_GROUPS.filter(function (g) { return g.short; }).map(function (g) {
    const n = shPickChannels(dev, g.key).length;
    return n ? n + ' ' + g.short : '';
  }).filter(Boolean);
}

// Every topic already bound, with the device names holding it. The same DO in
// two Alice devices is legitimate (a relay in two scenes), so this marks and
// never blocks.
function shOccupancy() {
  const map = {};
  const add = function (topic, name) {
    if (!topic) return;
    if (!map[topic]) map[topic] = [];
    if (map[topic].indexOf(name) === -1) map[topic].push(name);
  };
  Object.keys(shDevCache).forEach(function (id) {
    const dev = shDevCache[id];
    const name = (dev && dev.name) || id;
    shDetectRows(dev).forEach(function (r) { add(r.topic, name); });
  });
  return map;
}

function shPickChipsHtml() {
  return SH_PICK_CHIPS.map(function (c) {
    return '<button type="button" class="sh-pick-chip' +
      (c.key === shPickChip ? ' is-on' : '') + '" data-act="chip" data-chip="' +
      escAttr(c.key) + '">' + escHtml(uiT(c.label)) + '</button>';
  }).join('');
}

// `do_3` → «DO3». A named control (`alarm_led`, `supply_temp`) and a DI
// sub-counter (`di_2_short`) have no terminal number of their own — their
// title already names the channel they belong to.
function shChTagLabel(tag) {
  const m = /^(di|do|ai|ao)_(\d+)$/.exec(String(tag || ''));
  return m ? m[1].toUpperCase() + m[2] : '';
}

function shPickChannelHtml(dev, ch, occupied, prefer) {
  const busy = occupied[ch.topic];
  const cls = 'sh-pick-ch' + (busy ? ' is-busy' : '') + (prefer ? ' is-pref' : '');
  const children = (ch.sub || []).filter(function (s) { return shAcceptsChannel(shPickRow, s.topic, true); });
  const subs = children.length;
  const tag = shChTagLabel(ch.tag);
  const meta = shTopicMeta[ch.topic];
  const title = String(meta?.chLabel || ch.title || ch.tag || '');
  // The bridge's default title for a channel IS its tag («DO3»), so printing
  // both would read «DO3  DO3»; the title earns its column only when it says
  // something the tag column does not. A named control («power», «unit_on»,
  // a DI counter) has NO tag column — only `<kind>_<n>` gets one — so there
  // the title is the only label the row has, and dropping it left the operator
  // an anonymous row (bench 1.135: the LED driver's whole command group).
  const named = !!title && title !== tag && !(tag && title === ch.tag);
  return '<div class="sh-pick-ch-wrap"><div class="sh-pick-ch-line">' +
    '<button type="button" class="' + cls + '" data-act="ch" data-topic="' +
    escAttr(ch.topic) + '" title="' + escAttr(ch.topic) + '">' +
    (tag ? '<span class="sh-pick-ch-tag">' + escHtml(tag) + '</span>' : '') +
    '<span class="sh-pick-ch-title">' + (named ? escHtml(title) : '') + '</span>' +
    '<span class="sh-pick-ch-rw">' + escHtml(ch.rw === 'rw' && meta?.command_supported !== false ? uiT('чт/зп') : uiT('чтение')) + '</span>' +
    (ch.enabled === false ? '<span class="sh-pick-ch-off">' + escHtml(uiT('отключён в MQTT')) + '</span>' : '') +
    (busy ? '<span class="sh-pick-ch-busy">' + escHtml(uiT('занят') + ': ' + busy.join(', ')) + '</span>' : '') +
    '</button>' +
    (subs ? '<button type="button" class="sh-pick-subs-toggle" data-act="subs"' +
      ' aria-expanded="false">' + escHtml(uiT('счётчики')) + ' (' + subs + ')</button>' : '') +
    '</div>' +
    (subs ? '<div class="sh-pick-subs" hidden>' +
      children.map(function (s) {
        return shPickChannelHtml(dev, s, occupied, false);
      }).join('') + '</div>' : '') +
    '</div>';
}

// The group order is FIXED (DI → DO → AI → AO → named → diagnostics): it is
// the order of the module's own terminal block, so the operator reads the
// dialog the way the wires are numbered. The reading kind only marks its
// groups «рекомендуется» — it never reorders and never hides.
function shPickGroupsHtml(dev, occupied, prefer) {
  return SH_PICK_GROUPS.map(function (g) {
    if (shPickChip && g.key !== shPickChip) return '';
    const chans = shPickChannels(dev, g.key).filter(function (ch) { return shAcceptsChannel(shPickRow, ch.topic, true); });
    if (!chans.length) return '';
    const isPref = prefer.indexOf(g.key) !== -1;
    // Diagnostics are bindable but never what the operator came for.
    const collapsed = g.key === 'diag' && !shPickChip;
    return '<div class="sh-pick-group' + (collapsed ? ' is-collapsed' : '') + '">' +
      '<button type="button" class="sh-pick-group-head" data-act="group"' +
      ' aria-expanded="' + (collapsed ? 'false' : 'true') + '">' +
      '<span class="sh-pick-arrow">' + (collapsed ? '▸' : '▾') + '</span>' +
      escHtml(uiT(g.label)) +
      (isPref ? ' <span class="sh-pick-pref">' + escHtml(uiT('рекомендуется')) + '</span>' : '') +
      '</button>' +
      '<div class="sh-pick-group-body"' + (collapsed ? ' hidden' : '') + '>' +
      chans.map(function (ch) {
        return shPickChannelHtml(dev, ch, occupied, isPref);
      }).join('') + '</div></div>';
  }).join('');
}

// The yaml says one module, the module itself answered another (inventory
// `model_source: detected`). The picker follows the module — and says so,
// because the yaml is what the MQTT tab shows.
function shPickMismatchHtml(dev) {
  if (dev.model_source !== 'detected' || !dev.yaml_model || dev.yaml_model === dev.model) return '';
  return '<span class="sh-pick-mismatch" title="' +
    escAttr(uiT('Тип модуля определён по опросу; в YAML указан другой')) + '">' +
    escHtml('YAML: ' + dev.yaml_model + ' · ' + uiT('обнаружено') + ': ' + dev.model) + '</span>';
}

function shPickDevHtml(dev, occupied, prefer) {
  const open = dev.id === shPickOpenDev;
  const badges = shPickDevBadges(dev);
  const groups = open ? shPickGroupsHtml(dev, occupied, prefer) : '';
  return '<div class="sh-pick-dev' + (open ? ' is-open' : '') + '" data-id="' + escAttr(dev.id) + '">' +
    '<button type="button" class="sh-pick-dev-head" data-act="dev" aria-expanded="' +
    (open ? 'true' : 'false') + '">' +
    '<span class="sh-pick-arrow">' + (open ? '▾' : '▸') + '</span>' +
    '<span class="sh-pick-dev-title">' + escHtml(shPickDevTitle(dev)) + '</span>' +
    '<span class="sh-pick-dev-sub">' + escHtml(shPickDevSub(dev)) + '</span>' +
    badges.map(function (b) {
      return '<span class="badge sh-pick-badge">' + escHtml(b) + '</span>';
    }).join('') + shPickMismatchHtml(dev) + '</button>' +
    '<div class="sh-pick-dev-body"' + (open ? '' : ' hidden') + '>' +
    (groups || (open && shIsWb(dev) ? '<p class="field-hint">' + escHtml(uiT('Ничего не найдено')) + '</p>' : '')) +
    '</div></div>';
}

// Search matches the words on the card AND on the channel — module name,
// model, COM, address, channel tag, channel title (as in Home Assistant, a
// query flattens the tree into results).
function shPickMatches(dev, ch, query) {
  const hay = [
    dev.id, dev.name, dev.model, dev.model_ru, dev.wb_model, dev.template, dev.port,
    dev.address == null ? '' : String(dev.address),
    shPickDevTitle(dev), ch.tag, ch.title, shTopicMeta[ch.topic]?.chLabel,
  ].join(' ').toLowerCase();
  return query.split(/\s+/).every(function (word) {
    return !word || hay.indexOf(word) !== -1;
  });
}

function shPickSearchHtml(occupied, prefer) {
  const query = shPickQuery.toLowerCase();
  const out = [];
  shInvDevices.forEach(function (dev) {
    SH_PICK_GROUPS.forEach(function (g) {
      if (shPickChip && g.key !== shPickChip) return;
      shPickChannels(dev, g.key).forEach(function (ch) {
        const flat = [ch].concat(ch.sub || []);
        flat.forEach(function (item) {
          if (!shAcceptsChannel(shPickRow, item.topic, true) || !shPickMatches(dev, item, query)) return;
          const busy = occupied[item.topic];
          out.push('<button type="button" class="sh-pick-hit' + (busy ? ' is-busy' : '') +
            (prefer.indexOf(g.key) !== -1 ? ' is-pref' : '') +
            '" data-act="ch" data-topic="' + escAttr(item.topic) + '" title="' +
            escAttr(item.topic) + '">' +
            '<span class="sh-pick-hit-dev">' + escHtml(shPickDevTitle(dev)) +
            (shPickDevShort(dev) ? ' · ' + escHtml(shPickDevShort(dev)) : '') + '</span>' +
            '<span class="sh-pick-hit-ch">' + escHtml(shTopicMeta[item.topic]?.chLabel || item.title || item.tag) + '</span>' +
            (busy ? '<span class="sh-pick-ch-busy">' + escHtml(uiT('занят') + ': ' + busy.join(', ')) +
              '</span>' : '') + '</button>');
        });
      });
    });
  });
  if (!out.length) {
    return '<p class="field-hint">' + escHtml(uiT('Ничего не найдено')) + '</p>';
  }
  return out.join('');
}

function shPickRender() {
  const list = $('sh-pick-list');
  const chips = $('sh-pick-chips');
  if (chips) chips.innerHTML = shPickChipsHtml();
  if (!list) return;
  const manual = $('sh-pick-manual');
  if (!shInvOk) {
    // Fail-closed: the board could not answer, so the picker offers hand
    // entry and the bound topic stays exactly as it is.
    list.innerHTML = '<p class="field-hint">' +
      escHtml(uiT('Список каналов недоступен — введите топик вручную')) + '</p>';
    if (manual) manual.hidden = false;
    return;
  }
  if (manual) manual.hidden = true;
  if (!shInvDevices.length) {
    list.innerHTML = '<p class="field-hint">' +
      escHtml(uiT('Устройства не настроены — добавьте модуль во вкладке «Каналы MQTT»')) + '</p>';
    return;
  }
  const occupied = shOccupancy();
  const prefer = shPreferredGroups(shPickKind());
  list.innerHTML = shPickQuery.trim()
    ? shPickSearchHtml(occupied, prefer)
    : shInvDevices.map(function (dev) {
        return shPickDevHtml(dev, occupied, prefer);
      }).join('');
}

function shPickKind() {
  const sel = shPickRow && shPickRow.querySelector('.sh-row-kind');
  return (sel && sel.value) || '';
}

function shPickCurrentTopic() {
  const input = shPickRow && shPickRow.querySelector('.sh-row-topic');
  return (input && input.value) || '';
}

function shPickOpen(row) {
  if (!row) return;
  const m = $('sh-pick-modal');
  if (!m) return;
  shPickRow = row;
  shPickSuggest = !shEditId && !shDtypeTouched && shRowsUntouched() && shPickKind() === SH_DEFAULT_KIND;
  shPickQuery = '';
  shPickChip = '';
  const current = shPickCurrentTopic();
  const meta = shTopicMeta[current];
  // Open on the device the row is already bound to — the common case is
  // "same module, other channel".
  shPickOpenDev = meta ? meta.deviceId : (shInvDevices.length === 1 ? shInvDevices[0].id : '');
  const search = $('sh-pick-search');
  if (search) search.value = '';
  const manualIn = $('sh-pick-manual-in');
  if (manualIn) manualIn.value = current;
  m.removeAttribute('hidden');
  shPickRender();
  if (search) search.focus();
}

function shPickClose() {
  const m = $('sh-pick-modal');
  if (m) m.setAttribute('hidden', '');
  shPickRow = null;
}

function shPickIsOpen() {
  const m = $('sh-pick-modal');
  return !!m && !m.hasAttribute('hidden');
}

function shPickBackdrop(e) {
  if (e.target && e.target.id === 'sh-pick-modal') shPickClose();
}

// A fresh WB pick fills the draft only. The existing Add button is the
// confirmation, and manually chosen names and types stay in place.
function shApplyPickedTopic(row, topic) {
  const input = row && row.querySelector('.sh-row-topic');
  if (!input) return;
  const meta = shTopicMeta[topic];
  const gear = meta?.wbBinding?.gear;
  if (gear && !shEditId && shRowsUntouched() && (shPickSuggest || shCurrentDtype() === 'devices.types.light')) {
    const pair = shDaliPair(shTopicMeta, meta.deviceId, gear);
    if (!pair) return;
    shClearRows();
    for (const item of pair) {
      const next = shAddRow(item.kind, item.topic);
      next._shPickedTopic = item.topic;
      next._shPickedBinding = {...item.ch.wbBinding};
      next._shTouched = true;
    }
    shSetDtype('devices.types.light');
    shSyncTypeUi();
    const name = $('sh-dev-name');
    if (name && !name.value.trim()) name.value = uiT('Светильник') + ' ' + SH_DALI_GEARS[gear];
    const exportEl = $('sh-dev-export');
    if (exportEl && !shExportTouched) exportEl.checked = false;
    return;
  }
  input.value = topic;
  row._shTouched = true;
  row._shPickedTopic = topic;
  const binding = shTopicMeta[topic]?.wbBinding;
  row._shPickedBinding = binding && {serial: binding.serial, template: binding.template};
  if (binding?.gear) row._shPickedBinding.gear = binding.gear;
  shSyncBindButton(row);
  if (meta?.zigbee) {
    const sel = row.querySelector('.sh-row-kind');
    if (sel && !sel.disabled) sel.value = meta.zigbee;
    if (shPickSuggest) shRadioTitle(meta.devTitle, SH_KINDS[meta.zigbee].type);
    shSyncButtonExport();
  } else if (meta && meta.wb) {
    const sel = row.querySelector('.sh-row-kind');
    if (sel && (shPickSuggest || sel.value === 'brightness')) sel.value = meta.wbKind;
    if (shPickSuggest) {
      shSetDtype(SH_KINDS[meta.wbKind].type);
      shSyncTypeUi();
      const name = $('sh-dev-name');
      if (name && !name.value.trim()) {
        name.value = [meta.title, meta.devTitle, meta.devShort].join(' ')
          .replace(/[^\p{L}\p{N}_\-./+]+/gu, ' ').trim().slice(0, 64).trim();
      }
    }
  } else {
    shApplyCarelTopic(row, topic);
    shApplyLedTopic(row, topic);
    shApplyHcTopic(row, topic);
  }
  shSyncRowFields();
}

function shPickApply(topic) {
  if (!topic || !shPickRow) return;
  if (!shAcceptsChannel(shPickRow, topic, true)) {
    const input = $('sh-pick-manual-in');
    if (input) {
      input.setCustomValidity(shChannelError(topic));
      input.reportValidity();
      input.setCustomValidity('');
    }
    return;
  }
  shApplyPickedTopic(shPickRow, topic);
  shPickClose();
}

function shPickManualApply() {
  const input = $('sh-pick-manual-in');
  const topic = (input && input.value || '').trim();
  if (!topic) return;
  shPickApply(topic);
}

function shPickListClick(e) {
  const btn = e.target && e.target.closest ? e.target.closest('button[data-act]') : null;
  if (!btn) return;
  const act = btn.getAttribute('data-act');
  if (act === 'ch') {
    shPickApply(btn.getAttribute('data-topic') || '');
    return;
  }
  if (act === 'dev') {
    const card = btn.closest('.sh-pick-dev');
    const id = card && card.getAttribute('data-id');
    // One device at a time: on a phone that is "tapped it → only its
    // channels", and the way back is one tap, not a second screen.
    shPickOpenDev = (id === shPickOpenDev) ? '' : (id || '');
    shPickRender();
    return;
  }
  if (act === 'group' || act === 'subs') {
    const host = act === 'group'
      ? btn.closest('.sh-pick-group')
      : btn.closest('.sh-pick-ch-wrap');
    const body = host && host.querySelector(
      act === 'group' ? ':scope > .sh-pick-group-body' : ':scope > .sh-pick-subs');
    if (!body) return;
    const show = body.hidden;
    body.hidden = !show;
    btn.setAttribute('aria-expanded', show ? 'true' : 'false');
    if (act === 'group') {
      const arrow = btn.querySelector('.sh-pick-arrow');
      if (arrow) arrow.textContent = show ? '▾' : '▸';
      host.classList.toggle('is-collapsed', !show);
    }
  }
}

function shPickChipsClick(e) {
  const btn = e.target && e.target.closest ? e.target.closest('button[data-act="chip"]') : null;
  if (!btn) return;
  shPickChip = btn.getAttribute('data-chip') || '';
  shPickRender();
}

function shPickSearchInput() {
  const input = $('sh-pick-search');
  shPickQuery = (input && input.value) || '';
  shPickRender();
}

function shPickSearchKey(e) {
  if (e.key !== 'Enter') return;
  e.preventDefault();
  const first = document.querySelector('#sh-pick-list button[data-act="ch"]');
  if (first) shPickApply(first.getAttribute('data-topic') || '');
}

// ── Type / icon ─────────────────────────────────────────────────────────────
function shSetDtype(type) {
  const sel = $('sh-dev-type');
  if (!sel || !type) return;
  for (let i = 0; i < sel.options.length; i++) {
    if (sel.options[i].value === type) { sel.value = type; return; }
  }
  // An unusual stored type gets a locked-in option rather than being rewritten.
  // RU source text (not uiT) so the DICT observer owns both directions.
  const opt = document.createElement('option');
  opt.value = type;
  opt.textContent = SH_DEV_TYPES[type] || String(type);
  sel.appendChild(opt);
  sel.value = type;
}

function shCurrentDtype() {
  const sel = $('sh-dev-type');
  return (sel && sel.value) || 'devices.types.sensor';
}

function shSetIcon(icon) {
  const sel = $('sh-dev-icon');
  if (!sel) return;
  sel.value = SH_ICONS.indexOf(icon) !== -1 ? icon : 'generic';
  shRenderPreview();
}

function shRenderPreview() {
  const host = $('sh-type-preview');
  const sel = $('sh-dev-icon');
  if (!host || !sel) return;
  const icon = SH_ICONS.indexOf(sel.value) !== -1 ? sel.value : 'generic';
  const use = host.querySelector('use');
  if (use) use.setAttribute('href', '#i-' + icon);
}

// The icon field follows the type: shown for on/off types, preselected by
// type until the operator picks one by hand.
function shSyncTypeUi() {
  const type = shCurrentDtype();
  const field = $('sh-icon-field');
  const onOff = shIsOnOffType(type);
  const tiled = onOff || shIsCompositeType(type);
  if (field) field.hidden = !tiled;
  if (tiled && !shIconTouched) shSetIcon(shIconForType(type));
}

function shDtypeChanged() {
  shDtypeTouched = true;
  shSeedRowsForType(shCurrentDtype());
  shSyncTypeUi();
}

// « · 6 показаний» for a multi-reading card, nothing for a single binding —
// so a card carrying several values is legible in the list. Russian counts
// 2–4 differently from 5+; the list is rebuilt on every poll, so uiT() here
// cannot freeze a language (unlike the durable row labels above).
function shReadingCount(dev) {
  const n = (((dev && dev.capabilities) || []).length) + (((dev && dev.properties) || []).length);
  if (n < 2) return '';
  const mod10 = n % 10;
  const mod100 = n % 100;
  const few = mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14);
  return ' · ' + n + ' ' + uiT(few ? 'показания' : 'показаний');
}

function shDeviceTypeLabel(type) {
  if (!type) return '';
  const ru = SH_DEV_TYPES[type];
  if (ru) return uiT(ru);
  const seg = String(type).split('.').pop();
  return seg ? seg.charAt(0).toUpperCase() + seg.slice(1) : '';
}

function shDeviceIcon(dev) {
  if (dev && SH_ICONS.indexOf(dev.icon) !== -1) return dev.icon;
  return shIconForType(dev && dev.type);
}

function shVisibleInAlice(dev) {
  return !dev || dev.alice_visible !== false;
}

// HomeKit exposure is opt-in: only an explicit `true` exposes (absent ⇒
// hidden — the opposite default of alice_visible, docs/contracts/
// homekit-bridge.md), so a writer that drops the key can only hide.
function shVisibleInHomekit(dev) {
  return !!dev && dev.homekit_visible === true;
}

// app/homekit.js publishes whether the module is installed (null until its
// first answer). The HomeKit controls show only on a positive answer.
function shHomekitInstalled() {
  return window.sa02mHomekitInstalled === true;
}

function shSyncHomekitField() {
  const on = shHomekitInstalled();
  const field = $('sh-hk-field');
  if (field) field.hidden = !on;
  const all = $('sh-hk-all');
  if (all) {
    let pending = 0;
    Object.keys(shDevCache).forEach(function (id) { if (!shVisibleInHomekit(shDevCache[id])) pending++; });
    all.hidden = !on || pending === 0;
    all.disabled = _shHkTicking;
  }
  shSyncCo2Field();
}

// ── Render (poll-driven) ────────────────────────────────────────────────────
// Edit-mode state: id being edited + the last rendered device objects by id
// (source for prefill and id/room_id/type preservation).
let shEditId = null;
let shDevCache = {};
let _shHkTicking = false;
let shRoomCache = {};
let shRoomSig = '';

function shCountsText(rooms, devices, sceneDevices) {
  let inAlice = 0;
  devices.forEach(function (d) { if (shVisibleInAlice(d)) inAlice++; });
  let text = uiT('Комнат') + ': ' + rooms.length + ' · ' + uiT('Устройств') + ': ' + devices.length +
    ' · ' + uiT('в Алисе') + ': ' + inAlice;
  // Only when there is at least one: the counts line must stay on one line
  // at the card's width, and a «: 0» tells the operator nothing.
  const scenes = (sceneDevices || []).length;
  if (scenes) text += ' · ' + uiT('Сценариев в Алисе') + ': ' + scenes;
  return text;
}

function shRenderRooms(rooms) {
  shRoomCache = {};
  rooms.forEach(function (r) { if (r && r.id) shRoomCache[r.id] = r; });
  const list = $('sh-room-list');
  if (list) {
    if (!rooms.length) {
      list.innerHTML = '<p class="field-hint">' + escHtml(uiT('Комнаты ещё не добавлены')) + '</p>';
    } else {
      list.innerHTML = rooms.map(function (r) {
        return '<div class="sh-room-row" data-id="' + escAttr(r.id || '') + '">' +
          '<span class="sh-room-name text-sm">' + escHtml(r.name || r.id) + '</span>' +
          '<button type="button" class="btn btn-sm btn-danger" data-act="room-del" aria-label="' +
          escAttr(uiT('Удалить комнату')) + '" title="' + escAttr(uiT('Удалить комнату')) + '">✕</button>' +
          '</div>';
      }).join('');
    }
  }
  // The room select is user-owned while a device is being edited: rebuild its
  // options only when the room SET changed, and keep the chosen value.
  const sel = $('sh-dev-room');
  if (!sel) return;
  const sig = rooms.map(function (r) { return (r.id || '') + '' + (r.name || ''); }).join('');
  if (sig === shRoomSig) return;
  shRoomSig = sig;
  const keep = sel.value;
  // The «Без комнаты» option is static markup (DICT-translated) — keep it.
  while (sel.options.length > 1) sel.remove(1);
  rooms.forEach(function (r) {
    if (!r || !r.id) return;
    const opt = document.createElement('option');
    opt.value = r.id;
    opt.textContent = r.name || r.id;
    sel.appendChild(opt);
  });
  sel.value = shRoomCache[keep] ? keep : '';
}

// Read-only row for a scene the cloud editor marked «в Алису» (1.0.6.41).
// NOT entered into shDevCache and carrying no data-id: the edit/delete
// handlers resolve a row by that attribute, and a scene is owned by the
// cloud scenario editor, not by this card.
function shSceneRowHtml(scene) {
  const room = shRoomCache[scene.room_id];
  const meta = uiT('сценарий') + (room ? ' · ' + (room.name || room.id) : '');
  return '<div class="sh-dev-row sh-dev-scene">' +
    // Same icon the board's own type map gives `devices.types.switch` —
    // which is exactly what the scene is published to Alice as.
    '<svg class="sh-icon" aria-hidden="true"><use href="#i-' +
    escAttr(shIconForType('devices.types.switch')) + '"></use></svg>' +
    '<span class="mono text-sm">' + escHtml(scene.name || scene.scene_id || '') + '</span> ' +
    '<span class="text-sm text-sec">' + escHtml(meta) + '</span>' +
    ' <span class="badge badge-unk">' + escHtml(uiT('сценарий')) + '</span>' +
    '</div>';
}

function shRenderDevices(devices, rooms, sceneDevices) {
  const list = $('sh-device-list');
  if (!list) return;
  shDevCache = {};
  devices.forEach(function (dev) {
    if (dev && dev.id) shDevCache[dev.id] = dev;
  });
  // The device being edited disappeared (deleted elsewhere / re-poll) — drop
  // the stale edit mode instead of saving over a ghost id. This is the ONE
  // path on which the poll may reset #sh-rows, and only because the rows
  // describe a device that no longer exists.
  if (shEditId && !shDevCache[shEditId]) shCancelEdit();
  const scenes = sceneDevices || [];
  if (!devices.length && !scenes.length) {
    list.innerHTML = '<p class="field-hint">' + escHtml(uiT('Устройства ещё не добавлены')) + '</p>';
    return;
  }
  const sceneHtml = scenes.map(shSceneRowHtml).join('');
  list.innerHTML = devices.map(function (dev) {
    const room = shRoomCache[dev.room_id];
    const meta = shDeviceTypeLabel(dev.type) + shReadingCount(dev) +
      (room ? ' · ' + (room.name || room.id) : '');
    const hidden = (shVisibleInAlice(dev) ? '' :
      ' <span class="badge badge-unk">' + escHtml(uiT('скрыто из Алисы')) + '</span>') +
      (shHomekitInstalled() && shVisibleInHomekit(dev) ? ' <span class="badge badge-unk">HomeKit</span>' : '');
    const radio = [dev.capabilities, dev.properties].some(list => Array.isArray(list) &&
      list.some(item => /^\/devices\/(?:zb|zw|ble|mt)_[0-9a-f]{16}_[0-9]+\//.test(item?.mqtt)));
    return '<div class="sh-dev-row" ' + (radio ? 'data-radio ' : '') + 'data-id="' + escAttr(dev.id || '') + '">' +
      '<svg class="sh-icon" aria-hidden="true"><use href="#i-' + escAttr(shDeviceIcon(dev)) + '"></use></svg>' +
      '<span class="mono text-sm" translate="no">' + escHtml(dev.name || dev.id) + '</span> ' +
      '<span class="text-sm text-sec">' + escHtml(meta) + '</span>' + hidden +
      '<span class="sh-dev-actions">' +
      '<button type="button" class="btn btn-sm" data-act="edit">' + escHtml(uiT('Изменить')) + '</button> ' +
      '<button type="button" class="btn btn-sm btn-danger" data-act="del">' + escHtml(uiT('Удалить')) + '</button>' +
      '</span></div>';
  }).join('') + sceneHtml;
}

// «Сцены в HomeKit» (#sh-hk-scenes, Phase 3 C): one checkbox per scene row of
// the scenario store (`scene_catalog`), ticked = id ∈ the device document's
// `homekit_scenes`. Shown only while the HomeKit module is installed and the
// board read its store (no `scene_catalog` ⇒ hidden). The list is poll-owned
// — except while a toggle is in flight, when the poll leaves it alone so a
// stale answer cannot flip the box the operator just clicked.
const _shScenePending = {};

function shHkSceneRowHtml(scene, ticked) {
  const name = String(scene.name || scene.scene_id || '');
  return '<label class="sh-dev-row sh-hk-scene-row">' +
    '<input type="checkbox" class="toggle" data-scene="' + escAttr(scene.scene_id || '') + '"' +
    (ticked ? ' checked' : '') +
    ' aria-label="' + escAttr(uiT('Показывать в HomeKit') + ': ' + name) + '">' +
    '<span class="mono text-sm">' + escHtml(name) + '</span>' +
    (scene.enabled === false ? ' <span class="badge badge-unk">' + escHtml(uiT('выключена')) + '</span>' : '') +
    '</label>';
}

function shRenderHkScenes(d) {
  const box = $('sh-hk-scenes');
  const list = $('sh-hk-scene-list');
  if (!box || !list) return;
  const catalog = d && Array.isArray(d.scene_catalog) ? d.scene_catalog : null;
  box.hidden = !shHomekitInstalled() || !catalog;
  if (box.hidden || Object.keys(_shScenePending).length) return;
  const ticked = (d.devices && Array.isArray(d.devices.homekit_scenes)) ? d.devices.homekit_scenes : [];
  if (!catalog.length) {
    list.innerHTML = '<p class="field-hint">' + escHtml(uiT('Сцен нет')) + '</p>';
    return;
  }
  list.innerHTML = catalog.map(function (sc) {
    return shHkSceneRowHtml(sc, ticked.indexOf(sc.scene_id) !== -1);
  }).join('');
}

async function shSceneToggle(input) {
  const sid = input.getAttribute('data-scene') || '';
  if (!sid || _shScenePending[sid]) return;
  const want = !!input.checked;
  _shScenePending[sid] = true;
  input.disabled = true;
  let ok = false;
  try {
    const d = await shApi({ action: 'set_scene_homekit', scene_id: sid, visible: want });
    ok = !!(d && d.ok);
  } catch (e) {
    ok = false;
  }
  delete _shScenePending[sid];
  input.disabled = false;
  if (!ok) {
    input.checked = !want;
    if (typeof cardNotice === 'function') cardNotice(uiT('Не удалось сохранить'), false);
    else if (typeof toast === 'function') toast(uiT('Не удалось сохранить'), 'error', 5000);
  }
  await shRefresh();
}

function shSceneListChange(e) {
  const input = e.target;
  if (input && input.matches && input.matches('input[data-scene]')) shSceneToggle(input);
}

// Last poll payload, kept so a language switch can re-render the counts and
// rows in the new language without waiting for the next tick.
let _shLastData = null;

// Called by alice.js on every status poll (and once on registration with the
// last payload) — the only data path into this file.
function shOnData(d) {
  if (!d || !$('sh-card')) return;
  _shLastData = d;
  const devices = (d.devices && d.devices.devices) || [];
  const rooms = (d.devices && d.devices.rooms) || [];
  // Absent on an older CGI (or on a board with no scenario engine) — the
  // rows and the count then simply do not appear, never a throw.
  const sceneDevices = d.scene_devices || [];
  shRenderRooms(rooms);
  shRenderDevices(devices, rooms, sceneDevices);
  shSyncHomekitField();
  shRenderHkScenes(d);
  const counts = shCountsText(rooms, devices, sceneDevices);
  const card = $('sh-counts');
  if (card) card.textContent = counts;
  const modal = $('sh-modal-counts');
  if (modal) modal.textContent = counts;
}

// ── Actions ────────────────────────────────────────────────────────────────
// Fills the cached picker list ONLY — existing rows are never rebuilt, so a
// refresh cannot reset a topic the operator already chose.
function shBuildTopicMeta(devices) {
  const meta = Object.create(null);
  const ids = new Set();
  const duplicates = new Set();
  devices.forEach(function (dev) {
    if (ids.has(dev.id)) duplicates.add(dev.id);
    ids.add(dev.id);
    if (shIsWb(dev)) shWbIds.add(dev.id);
  });
  devices.forEach(function (dev) {
    const devTitle = shPickDevTitle(dev);
    const devShort = shPickDevShort(dev);
    const wb = shIsWb(dev);
    SH_PICK_GROUPS.forEach(function (g) {
      shPickChannels(dev, g.key).forEach(function (ch) {
        [ch].concat(ch.sub || []).forEach(function (item) {
          // A duplicate topic must not inherit permission from the last row.
          if (meta[item.topic] && (wb || meta[item.topic].wb)) {
            meta[item.topic].wb = true;
            meta[item.topic].wbKind = '';
            meta[item.topic].command_supported = false;
            return;
          }
          const wbKind = wb && !duplicates.has(dev.id) && ch.enabled !== false ? shWbKind(dev, g.key, item) : '';
          const zigbee = ['zigbee','zwave','ble','matter'].includes(dev.type) && !duplicates.has(dev.id) &&
            Object.prototype.hasOwnProperty.call(SH_KINDS, item.zigbee_kind) && item.zigbee_kind;
          const radioLabel = zigbee && uiT(SH_KIND_LABELS[zigbee]) +
            (item.units && zigbee !== 'wb_brightness' ? ', ' + item.units : '');
          meta[item.topic] = {
            zigbee,
            deviceId: dev.id,
            devTitle: devTitle,
            devShort: devShort,
            title: item.title || item.tag || item.name,
            chLabel: wb ? shWbLabel(item, wbKind) : radioLabel || item.title || item.tag,
            group: g.key,
            wb: wb,
            wbKind: wbKind,
            wbStep: wbKind === 'wb_brightness' ? item.scale ?? 1 : null,
            wbBinding: wb && item.wb_binding,
            enabled: item.enabled,
            command_supported: wb ? wbKind === 'switch' || wbKind === 'wb_brightness' : item.command_supported,
          };
        });
      });
    });
  });
  return meta;
}

// A partial assignment or a receiver saved under a different topic is a
// conflict, never permission to overwrite the existing Home device.
function shDaliLink(devices, id, gear) {
  const prefix = '/devices/' + id + '/controls/' + gear;
  const used = devices.filter(d => [...(d.capabilities || []), ...(d.properties || [])].some(item =>
    item.mqtt === prefix + '_power' || item.mqtt === prefix + '_level' || shDaliStamp(item.wb_binding, gear)));
  if (!used.length) return {};
  const lamp = used[0];
  const caps = lamp.capabilities || [];
  const matches = (suffix, kind) => caps.some(item =>
    item.mqtt === prefix + suffix && item.writable !== false && !item.inverted &&
    shDaliStamp(item.wb_binding, gear) && shKindForItem(item) === kind &&
    (kind === 'switch' ? item.parameters?.instance === 'on' : item.parameters.range.precision === 0.1));
  if (used.length !== 1 || !lamp.id || lamp.type !== 'devices.types.light' || lamp.properties?.length || caps.length !== 2 ||
      !matches('_power', 'switch') || !matches('_level', 'wb_brightness')) return {conflict: true};
  return {id: lamp.id, name: lamp.name};
}

// Resolve the pair from a fresh inventory without resetting any modal drafts.
async function shDaliDraft(id, gear, name) {
  const data = await shTopics();
  if (data?.ok !== true || !Array.isArray(data.devices) || !SH_NAME_RE.test(name)) throw new Error('inventory');
  const pair = shDaliPair(shBuildTopicMeta(data.devices), id, gear);
  if (!pair) throw new Error('binding');
  const capabilities = pair.map(({kind, topic, ch}) =>
    ({...shMakeManagedItem(kind, topic, false, ch), wb_binding: ch.wbBinding, wb_rebind: true}));
  return {name, type: 'devices.types.light', room_id: '', alice_visible: false, homekit_visible: false,
    capabilities, properties: []};
}

window.sa02mDaliLamps = Object.freeze({
  gears: SH_DALI_GEARS, spec: shDaliSpec, link: shDaliLink, draft: shDaliDraft,
});

let shInventoryEpoch = 0;
async function shLoadTopics(inventory, epoch) {
  shInvOk = false;
  shTopicMeta = {};
  shTopicList = [];
  shInvDevices = [];
  try {
    const d = inventory || await shTopics();
    if (epoch !== shInventoryEpoch) return;
    if (d && d.ok && Array.isArray(d.devices)) {
      shInvDevices = d.devices;
      // Sort the inventory once, before either the accordion or search uses it.
      const number = function (ch) { return Number(String(ch.tag || ch.name || ch.title || ch.topic).match(/\d+/)?.[0] || 0); };
      shInvDevices.filter(shIsWb).forEach(function (dev) {
        SH_PICK_GROUPS.forEach(function (g) {
          shPickChannels(dev, g.key).sort(function (a, b) { return number(a) - number(b); });
        });
      });
      shInvOk = true;
      shTopicMeta = shBuildTopicMeta(shInvDevices);
      shTopicList = Object.keys(shTopicMeta).sort();
    } else if (d && Array.isArray(d.topics)) {
      // A flat answer — a board whose CGI predates `?format=inventory`. There
      // is no structure to group by, so the picker offers hand entry with the
      // known topics as suggestions rather than an empty tree.
      shInvDevices = [];
      shInvOk = false;
      shTopicMeta = {};
      shTopicList = d.topics;
    } else {
      shInvOk = false;
      shInvDevices = [];
    }
  } catch (e) {
    if (epoch !== shInventoryEpoch) return;
    // Fail-closed: whatever is bound stays bound and stays visible.
    shInvOk = false;
    shInvDevices = [];
  }
  shSyncManualSuggestions();
  shSyncAllBindButtons();
  shSyncButtonHint();
}

// Hand-entry suggestions (fail-closed mode only) — a datalist, so the field
// stays free text.
function shSyncManualSuggestions() {
  const list = $('sh-pick-manual-list');
  if (!list) return;
  list.innerHTML = shTopicList.map(function (t) {
    return '<option value="' + escAttr(t) + '"></option>';
  }).join('');
}

async function shAddRoom() {
  const input = $('sh-room-name');
  const name = (input && input.value || '').trim();
  if (!name) {
    shSetBindMsg(uiT('Укажите название комнаты'), false);
    return;
  }
  try {
    const d = await shApi({ action: 'upsert_room', room: { name: name } });
    if (!d.ok) {
      shSetBindMsg(d.message || d.error || uiT('Ошибка'), false);
    } else {
      if (input) input.value = '';
      shSetBindMsg(uiT('Комната добавлена'), true);
    }
    await shRefresh();
  } catch (e) {
    shSetBindMsg(uiT('Ошибка запроса API Алисы'), false);
  }
}

async function shDeleteRoom(id) {
  const room = shRoomCache[id];
  const label = (room && room.name) || id;
  if (!window.confirm(uiT('Удалить комнату') + ' «' + label + '»?')) return;
  try {
    const d = await shApi({ action: 'delete_room', id: id });
    if (!d.ok) {
      shSetBindMsg(d.message || d.error || uiT('Ошибка'), false);
    } else {
      shSetBindMsg(uiT('Комната удалена'), true);
    }
    await shRefresh();
  } catch (e) {
    shSetBindMsg(uiT('Ошибка запроса API Алисы'), false);
  }
}

function shRoomListClick(e) {
  const btn = e.target && e.target.closest ? e.target.closest('button[data-act="room-del"]') : null;
  if (!btn) return;
  const row = btn.closest('.sh-room-row');
  const id = row && row.getAttribute('data-id');
  if (id) shDeleteRoom(id);
}

async function shAddDevice() {
  const save = $('sh-dev-save');
  if (save?.disabled) return;
  const name = ($('sh-dev-name') && $('sh-dev-name').value || '').trim();
  if (!name) {
    shSetBindMsg(uiT('Укажите имя и MQTT-топик'), false);
    return;
  }
  const collected = shCollectRows();
  if (collected.error) {
    shSetBindMsg(collected.error, false);
    return;
  }
  const dtype = shCurrentDtype();
  const caps = [];
  const props = [];
  const editing = shEditId && shDevCache[shEditId];
  let device;
  if (editing) {
    // Edit: keep id and every item the form cannot express, in stored order,
    // then re-emit one item per row.
    device = JSON.parse(JSON.stringify(shDevCache[shEditId]));
    (device.capabilities || []).forEach(function (it) {
      if (!shIsManagedItem(it)) caps.push(it);
    });
    (device.properties || []).forEach(function (it) {
      if (!shIsManagedItem(it)) props.push(it);
    });
  } else {
    device = { capabilities: [], properties: [] };
  }
  device.name = name;
  device.type = dtype;
  const roomSel = $('sh-dev-room');
  device.room_id = (roomSel && roomSel.value) || '';
  const exportEl = $('sh-dev-export');
  device.alice_visible = exportEl ? !!exportEl.checked : true;
  // The upsert replaces the whole row: while the toggle is shown it is the
  // truth; while hidden (module not installed / not yet known) an edited
  // device keeps its stored flag from the deep copy and a new one stays
  // without the key (hidden).
  const hkEl = $('sh-dev-homekit');
  if (hkEl && shHomekitInstalled()) device.homekit_visible = !!hkEl.checked;
  // The icon belongs to on/off tiles only; an empty value drops the key.
  const iconSel = $('sh-dev-icon');
  device.icon = shIsOnOffType(dtype) && iconSel ? iconSel.value : '';
  collected.rows.forEach(function (row) {
    const item = shRowItem(row);
    if (item.type.indexOf('devices.capabilities.') === 0) {
      // Only an explicit selection may rebind an actuator. A rename/edit
      // keeps the saved hardware stamp and cannot adopt a replacement.
      delete item.wb_rebind;
      if (row.picked && item.writable !== false &&
          (shTopicMeta[row.topic]?.wb || row.rawItem?.wb_binding)) {
        item.wb_rebind = true;
        if (row.binding) item.wb_binding = row.binding;
        else delete item.wb_binding;
      }
      caps.push(item);
    } else props.push(item);
  });
  device.capabilities = caps;
  device.properties = props;
  const co2Err = shApplyCo2Threshold(props);
  if (co2Err) {
    shSetBindMsg(co2Err, false);
    return;
  }
  if (save) save.disabled = true;
  try {
    const d = await shApi({ action: 'upsert_device', device: device });
    if (!d.ok) {
      shSetBindMsg(d.message || d.error || uiT('Ошибка'), false);
    } else {
      shSetBindMsg(uiT('Устройство сохранено. Список в приложении обновится по «Обновить список устройств».'), true);
      shCancelEdit();
    }
    await shRefresh();
  } catch (e) {
    shSetBindMsg(uiT('Ошибка запроса API Алисы'), false);
  } finally {
    if (save) save.disabled = false;
  }
}

// The CO₂ field owns `co2_alarm_ppm` on the device's one co2_level item while
// it is shown (item level, never inside `parameters`); hidden (module not
// installed) the stored key round-trips untouched. Empty ⇒ key dropped (the
// bridge default applies). The server validator is authoritative; this only
// mirrors its 400–5000 range. Returns an error text or ''.
function shApplyCo2Threshold(props) {
  const field = $('sh-co2-field');
  const input = $('sh-dev-co2-alarm');
  if (!field || field.hidden || !input) return '';
  const item = props.find(function (it) {
    return it && it.type === 'devices.properties.float' && shItemInstance(it) === 'co2_level';
  });
  if (!item) return '';
  const raw = String(input.value || '').trim();
  if (!raw) { delete item.co2_alarm_ppm; return ''; }
  const n = Number(raw);
  if (!/^\d{3,4}$/.test(raw) || n < 400 || n > 5000) return uiT('Порог CO₂: 400–5000 ppm');
  item.co2_alarm_ppm = n;
  return '';
}

function shStoredCo2Threshold(dev) {
  const item = ((dev && dev.properties) || []).find(function (it) {
    return it && it.type === 'devices.properties.float' && shItemInstance(it) === 'co2_level';
  });
  const v = item && item.co2_alarm_ppm;
  return typeof v === 'number' ? String(v) : '';
}

// Alice `_NAME_RE`: 1–64 letters/digits/spaces/-./+ (JS \w is ASCII, so \p{L}).
var SH_NAME_RE = /^[\p{L}\p{N}_ \-./+]{1,64}$/u;
var shTitleEditing = false;

function shTitleRow() { return document.querySelector('#sh-modal .sh-title-row'); }
function shPenEl() { return $('sh-title-pen'); }
function shNinEl() { return $('sh-title-in'); }

function shSyncPen() {
  var p = shPenEl();
  if (!p) return;
  var k = shTitleEditing ? 'Сохранить название' : 'Переименовать';
  p.setAttribute('aria-label', uiT(k));
  p.title = uiT(k);
}

function shSetModalTitle(name, editing) {
  var t = $('sh-modal-title');
  var pen = shPenEl();
  if (!t) return;
  if (editing && name) {
    t.removeAttribute('data-i18n');
    t.setAttribute('translate', 'no');
    t.textContent = name;
    if (pen) pen.hidden = false;
  } else {
    t.removeAttribute('translate');
    t.setAttribute('data-i18n', 'Комнаты и устройства');
    t.textContent = uiT('Комнаты и устройства');
    if (pen) pen.hidden = true;
    shCancelTitleEdit();
  }
  shSyncPen();
}

function shStartTitleEdit() {
  var nin = shNinEl(), row = shTitleRow(), t = $('sh-modal-title');
  if (!shEditId || !nin || !row || !t) return;
  shTitleEditing = true;
  nin.hidden = false;
  nin.value = t.textContent || '';
  nin.removeAttribute('aria-invalid');
  nin.setAttribute('tabindex', '0');
  row.setAttribute('data-edit', '');
  shSyncPen();
  nin.focus();
  nin.select();
}

function shCancelTitleEdit() {
  var nin = shNinEl(), row = shTitleRow();
  shTitleEditing = false;
  if (row) row.removeAttribute('data-edit');
  if (nin) {
    nin.hidden = true;
    nin.removeAttribute('aria-invalid');
    nin.setAttribute('tabindex', '-1');
  }
  shSyncPen();
}

async function shCommitTitleEdit() {
  var nin = shNinEl();
  if (!shEditId || !nin || !shTitleEditing) return;
  var name = (nin.value || '').replace(/^\s+|\s+$/g, '');
  if (!name || !SH_NAME_RE.test(name)) {
    nin.setAttribute('aria-invalid', 'true');
    shSetBindMsg(uiT('Недопустимое название'), false);
    nin.focus();
    return;
  }
  try {
    var d = await shApi({ action: 'rename_device', id: shEditId, name: name });
    if (!d.ok) {
      shSetBindMsg(d.message || d.error || uiT('Недопустимое название'), false);
      return;
    }
    if ($('sh-dev-name')) $('sh-dev-name').value = name;
    if (shDevCache[shEditId]) shDevCache[shEditId].name = name;
    shCancelTitleEdit();
    shSetModalTitle(name, true);
    shSetBindMsg('', true);
    await shRefresh();
  } catch (e) {
    shSetBindMsg(uiT('Ошибка запроса API Алисы'), false);
  }
}

// ── Edit / delete on the device rows (delegated from #sh-device-list) ───────
function shListClick(e) {
  const btn = e.target && e.target.closest ? e.target.closest('button[data-act]') : null;
  if (!btn) return;
  const row = btn.closest('.sh-dev-row');
  const id = row && row.getAttribute('data-id');
  if (!id) return;
  if (btn.getAttribute('data-act') === 'edit') shBeginEdit(id);
  else if (btn.getAttribute('data-act') === 'del') shDeleteDevice(id);
}

function shBeginEdit(id) {
  const dev = shDevCache[id];
  if (!dev) return;
  shEditId = id;
  if ($('sh-dev-name')) $('sh-dev-name').value = dev.name || '';
  // An existing device's type/icon are the operator's, never re-derived.
  shDtypeTouched = true;
  shIconTouched = true;
  shSetDtype(dev.type || 'devices.types.sensor');
  shSetIcon(shDeviceIcon(dev));
  shSyncTypeUi();
  const roomSel = $('sh-dev-room');
  if (roomSel) roomSel.value = shRoomCache[dev.room_id] ? dev.room_id : '';
  const exportEl = $('sh-dev-export');
  if (exportEl) exportEl.checked = shVisibleInAlice(dev);
  const hkEl = $('sh-dev-homekit');
  if (hkEl) hkEl.checked = shVisibleInHomekit(dev);
  shClearRows();
  const rows = shDetectRows(dev);
  if (!rows.length) shAddRow(SH_DEFAULT_KIND, '', null);
  else rows.forEach(function (r) { shAddRow(r.kind, r.topic, r.rawItem); });
  // The stored flag lives on the device's single on/off binding.
  const invEl = $('sh-dev-inverted');
  if (invEl) invEl.checked = rows.some(function (r) { return r.inverted; });
  const co2El = $('sh-dev-co2-alarm');
  if (co2El) co2El.value = shStoredCo2Threshold(dev);
  const exportHint = $('sh-export-hint');
  if (exportHint) exportHint.hidden = true;
  // A preset hint describes the form it was applied to, not this device.
  const presetHint = $('sh-preset-hint');
  if (presetHint) presetHint.hidden = true;
  shSyncRowFields();
  const save = $('sh-dev-save');
  if (save) save.textContent = uiT('Сохранить');
  const cancel = $('sh-dev-cancel');
  if (cancel) cancel.hidden = false;
  shSetBindMsg('', true);
  shSetModalTitle(dev.name || '', true);
}

function shCancelEdit() {
  shEditId = null;
  if ($('sh-dev-name')) $('sh-dev-name').value = '';
  const roomSel = $('sh-dev-room');
  if (roomSel) roomSel.value = '';
  const exportEl = $('sh-dev-export');
  if (exportEl) exportEl.checked = true;
  const hkEl = $('sh-dev-homekit');
  if (hkEl) hkEl.checked = false;
  const invEl = $('sh-dev-inverted');
  if (invEl) invEl.checked = false;
  const co2El = $('sh-dev-co2-alarm');
  if (co2El) co2El.value = '';
  shExportTouched = false;
  const exportHint = $('sh-export-hint');
  if (exportHint) exportHint.hidden = true;
  const presetHint = $('sh-preset-hint');
  if (presetHint) presetHint.hidden = true;
  shDtypeTouched = false;
  shIconTouched = false;
  shClearRows();
  shSeedDefaultRow();
  const save = $('sh-dev-save');
  if (save) save.textContent = uiT('Добавить');
  const cancel = $('sh-dev-cancel');
  if (cancel) cancel.hidden = true;
  shSetModalTitle('', false);
}

async function shDeleteDevice(id) {
  const dev = shDevCache[id];
  const label = (dev && dev.name) || id;
  if (!window.confirm(uiT('Удалить устройство') + ' «' + label + '»?')) return;
  try {
    const d = await shApi({ action: 'delete_device', id: id });
    if (!d.ok) {
      shSetBindMsg(d.message || d.error || uiT('Ошибка'), false);
    } else {
      shSetBindMsg(uiT('Устройство удалено'), true);
      if (shEditId === id) shCancelEdit();
    }
    await shRefresh();
  } catch (e) {
    shSetBindMsg(uiT('Ошибка запроса API Алисы'), false);
  }
}

// «Отметить все для HomeKit» (plan Q-D): ONE `set_homekit_visible` request
// for every not-yet-exposed device (config/api.py) — never one upsert per
// device, which timed out behind nginx on a loaded board (bench 1.135). A
// device edited in the form right now is skipped: saving it here would race
// the operator's unsaved edits.
async function shHomekitTickAll() {
  if (_shHkTicking || !shHomekitInstalled()) return;
  const ids = Object.keys(shDevCache).filter(function (id) {
    return id !== shEditId && !shVisibleInHomekit(shDevCache[id]);
  });
  if (!ids.length) return;
  if (!window.confirm(uiT('Показать в HomeKit все устройства') + ' (' + ids.length + ')?')) return;
  _shHkTicking = true;
  shSyncHomekitField();
  const visible = {};
  ids.forEach(function (id) { visible[id] = true; });
  let ok = false;
  try {
    const d = await shApi({ action: 'set_homekit_visible', visible: visible });
    ok = !!(d && d.ok);
  } catch (e) {
    ok = false;
  }
  _shHkTicking = false;
  if (ok) shSetBindMsg(uiT('Все устройства отмечены для HomeKit'), true);
  else shSetBindMsg(uiT('Не удалось отметить') + ': ' + ids.length, false);
  await shRefresh();
  shSyncHomekitField();
  if (typeof window.homekitRefresh === 'function') window.homekitRefresh();
}

// ── Modal («Комнаты и устройства») ──────────────────────────────────────────
// Reuses the shared mqtt-modal markup/behaviour, not a new one.
function shModalEsc(e) {
  if (e.key !== 'Escape') return;
  // Innermost layer first: the picker sits on top of #sh-modal, so Esc there
  // closes only the picker (checked here rather than in a second document
  // listener — listener order would decide it otherwise).
  if (shPickIsOpen()) { e.preventDefault(); e.stopPropagation(); shPickClose(); return; }
  if (shTitleEditing) { e.preventDefault(); e.stopPropagation(); shCancelTitleEdit(); return; }
  shCloseModal();
}

function shRadioTitle(label, type) {
  shSetDtype(type);
  shSyncTypeUi();
  const name = $('sh-dev-name');
  if (name && !name.value.trim()) {
    name.value = String(label).replace(/[^\p{L}\p{N}_\-./+]+/gu, ' ').trim().slice(0, 64).trim();
  }
}

// Only a confirmed Save creates a Home document. Do not replace another
// draft if the user opened the regular picker during the inventory request.
async function shOpenRadio(id) {
  const modal = $('sh-modal');
  if (!modal?.hidden) throw new Error('draft');
  const [inventory] = await Promise.all([shTopics(), shRefresh()]);
  if (!modal.hidden || inventory?.ok !== true || !Array.isArray(inventory.devices)) throw new Error('inventory');
  const rows = inventory.devices.filter(d => d.id === id);
  if (rows.length !== 1 || !['zigbee','zwave','ble','matter'].includes(rows[0].type)) throw new Error('radio');
  const dev = rows[0];
  const bindings = Object.entries(shBuildTopicMeta(rows)).filter(([, m]) => m.zigbee);
  if (!bindings.length) throw new Error('channels');
  await shOpenModal(inventory);
  if (modal.hidden || shEditId || !shRowsUntouched()) return;
  const existing = Object.values(shDevCache).filter(d => shDetectRows(d).some(
    r => r.topic.startsWith('/devices/' + id + '/controls/')));
  if (existing.length === 1) {
    shBeginEdit(existing[0].id);
    $('sh-dev-name').focus();
    return;
  }
  shClearRows();
  bindings.forEach(([topic, m]) => {
    const row = shAddRow(m.zigbee, topic, null);
    row._shTouched = true;
  });
  const bright = bindings.some(([, m]) => m.zigbee === 'wb_brightness');
  let type = bright ? 'devices.types.light' : SH_KINDS[bindings[0][1].zigbee].type;
  if (dev.type === 'matter') {
    // A single Matter endpoint may report several measurements. Pick its main
    // function even when the first channel happens to be a battery or voltage.
    const kinds = new Set(bindings.map(([, m]) => m.zigbee));
    const principal = ['smoke', 'water_leak', 'electricity_meter'].find(key => kinds.has(key));
    if (bright || kinds.has('switch')) type = 'devices.types.light';
    else if (principal) type = SH_KINDS[principal].type;
  }
  shRadioTitle(dev.name || id, type);
  shSyncButtonExport();
  $('sh-dev-name').focus();
}

window.sa02mZigbeeHome = Object.freeze({open: shOpenRadio});

async function shOpenModal(inventory) {
  const m = $('sh-modal');
  if (!m) return;
  shSetBindMsg('', true);
  m.removeAttribute('hidden');
  if (typeof window.sa02mAliceModalActive === 'function') window.sa02mAliceModalActive(true);
  document.addEventListener('keydown', shModalEsc);
  shRefresh();
  shSyncHomekitField();
  if (typeof window.homekitRefresh === 'function') window.homekitRefresh();
  // Keep the full fetch budget for busy controllers. After eight seconds
  // allow manual entry without replacing an edit when the inventory arrives.
  const epoch = ++shInventoryEpoch;
  const seed = function () {
    if (epoch !== shInventoryEpoch || m.hidden) return;
    const host = shRowsHost();
    if (host && !host.querySelector('.sh-bind-row')) shSeedDefaultRow();
  };
  const fallback = setTimeout(seed, 8000);
  try {
    await shLoadTopics(inventory, epoch);
  } finally {
    clearTimeout(fallback);
    seed();
  }
}

function shCloseModal() {
  shInventoryEpoch++;
  const m = $('sh-modal');
  if (m) m.setAttribute('hidden', '');
  if (typeof window.sa02mAliceModalActive === 'function') window.sa02mAliceModalActive(false);
  shPickClose();
  document.removeEventListener('keydown', shModalEsc);
  shCancelEdit();
}

// Close only on a click on the overlay backdrop itself, not its dialog contents.
function shModalBackdrop(e) {
  if (e.target && e.target.id === 'sh-modal') shCloseModal();
}

function shInit() {
  if (!$('sh-card')) return;
  const list = $('sh-device-list');
  if (list) list.addEventListener('click', shListClick);
  var pen = shPenEl();
  if (pen) pen.addEventListener('click', function (ev) {
    ev.preventDefault(); ev.stopPropagation();
    if (shTitleEditing) shCommitTitleEdit(); else shStartTitleEdit();
  });
  var nin = shNinEl();
  if (nin) nin.addEventListener('keydown', function (ev) {
    if (ev.key === 'Enter') { ev.preventDefault(); shCommitTitleEdit(); }
    else if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); shCancelTitleEdit(); }
  });
  const roomList = $('sh-room-list');
  if (roomList) roomList.addEventListener('click', shRoomListClick);
  // Delegated from the containers, which are static markup — a rebuilt row
  // keeps working without re-binding anything.
  const rows = shRowsHost();
  if (rows) {
    rows.addEventListener('click', shRowsClick);
    rows.addEventListener('change', shRowsChange);
  }
  const pickList = $('sh-pick-list');
  if (pickList) pickList.addEventListener('click', shPickListClick);
  const pickChips = $('sh-pick-chips');
  if (pickChips) pickChips.addEventListener('click', shPickChipsClick);
  const pickSearch = $('sh-pick-search');
  if (pickSearch) {
    pickSearch.addEventListener('input', shPickSearchInput);
    pickSearch.addEventListener('keydown', shPickSearchKey);
  }
  const dtype = $('sh-dev-type');
  if (dtype) {
    shFillTypeSelect();
    dtype.addEventListener('change', shDtypeChanged);
  }
  const icon = $('sh-dev-icon');
  if (icon) icon.addEventListener('change', function () { shIconTouched = true; shRenderPreview(); });
  const exportEl = $('sh-dev-export');
  if (exportEl) exportEl.addEventListener('change', function () {
    shExportTouched = true;
    const hint = $('sh-export-hint');
    if (hint) hint.hidden = true;
  });
  const sceneList = $('sh-hk-scene-list');
  if (sceneList) sceneList.addEventListener('change', shSceneListChange);
  const roomInput = $('sh-room-name');
  if (roomInput) {
    roomInput.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); shAddRoom(); }
    });
  }
  shRefreshI18n();
  if (typeof window.sa02mAliceOnData === 'function') window.sa02mAliceOnData(shOnData);
  // Installed/not-installed flips (app/homekit.js): the toggle and the row
  // badges follow at once, not on the next Alice poll.
  document.addEventListener('sa02m-homekit-status', function () {
    shSyncHomekitField();
    if (_shLastData) shOnData(_shLastData);
  });
}

// Language switch (called by i18n.js updateControl, and once at init). The
// type picker's <optgroup> labels are attributes the DICT walker never visits
// — and a data-i18n on an optgroup would let applyDataI18n() textContent-wipe
// its options — so they are translated here from their RU source
// (data-label). The counts/rows are rebuilt from the last payload so the
// card reads in the new language at once, not on the next 5 s poll.
function shRefreshI18n() {
  const sel = $('sh-dev-type');
  if (sel) {
    sel.querySelectorAll('optgroup[data-label]').forEach(function (og) {
      og.label = uiT(og.dataset.label);
    });
    sel.querySelectorAll('option').forEach(function (opt) {
      const ru = SH_DEV_TYPES[opt.value];
      if (ru) opt.textContent = uiT(ru);
    });
  }
  // The picker's device titles are composed (uiT at build time), so they are
  // rebuilt here rather than walked by the DICT observer.
  if (shInvOk) shTopicMeta = shBuildTopicMeta(shInvDevices);
  shSyncAllBindButtons();
  if (shPickIsOpen()) shPickRender();
  if (_shLastData) shOnData(_shLastData);
  if (shEditId && shDevCache[shEditId]) shSetModalTitle(shDevCache[shEditId].name || '', true);
  else shSetModalTitle('', false);
}

// Only functions invoked from HTML onclick handlers need a global handle.
window.refreshSmartHomeI18n = shRefreshI18n;
window.shOpenModal = shOpenModal;
window.shCloseModal = shCloseModal;
window.shModalBackdrop = shModalBackdrop;
window.shPickClose = shPickClose;
window.shPickBackdrop = shPickBackdrop;
window.shPickManualApply = shPickManualApply;
window.shAddRow = shAddRow;
window.shAddDevice = shAddDevice;
window.shCancelEdit = shCancelEdit;
window.shAddRoom = shAddRoom;
window.shHomekitTickAll = shHomekitTickAll;
window.shApplyPreset = shApplyPreset;

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', shInit);
} else {
  shInit();
}

})();
