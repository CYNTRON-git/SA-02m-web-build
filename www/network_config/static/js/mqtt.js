/* SA-02m MQTT tab — v1.0 */

import { AI_SENSOR_LABELS } from './ai-sensors.js?v=1.0.8.11';

// The add-device dialog's Modbus TCP rules and wording (pure, unit-tested).
import {
  makeTcpDeviceId as tcpDeviceId, typeOptionAllowed, dialogRows, addrMax,
  buildTcpEntry, saveRefusalText, probeResultView,
} from './mqtt/tcp-dialog.js?v=1.0.8.11&r=spodes1';

function uiT(s) {
  return window.sa02mI18n ? window.sa02mI18n.t(String(s)) : String(s);
}

// ── Module types map ──────────────────────────────────────────────────────────
// Must match MR02M_MODULE_TYPES in modbus_mqtt_bridge.py exactly
const MR02M_TYPES = {
  1:  {name:'6DO8DI',    do:6,  di:8,  ao:0,  ai:0},
  2:  {name:'16DO',      do:16, di:0,  ao:0,  ai:0},
  3:  {name:'12AO',      do:0,  di:0,  ao:12, ai:0},
  4:  {name:'6DO',       do:6,  di:0,  ao:0,  ai:0},
  5:  {name:'14DI',      do:0,  di:14, ao:0,  ai:0},
  6:  {name:'6AI6AO',    do:0,  di:0,  ao:6,  ai:6},
  7:  {name:'12AI',      do:0,  di:0,  ao:0,  ai:12},
  8:  {name:'4DO6DI',    do:4,  di:6,  ao:0,  ai:0},
  9:  {name:'TENZO2',    do:0,  di:0,  ao:0,  ai:0},
  10: {name:'10DIcon',   do:0,  di:10, ao:0,  ai:0},
  11: {name:'6DO5DI2AO', do:6,  di:5,  ao:2,  ai:0},
  12: {name:'6AI2AO',    do:0,  di:0,  ao:2,  ai:6},
  15: {name:'4TO6DI',    do:4,  di:6,  ao:4,  ai:0},
};

/** Русские подписи типов МР-02м (как в интерфейсе: МР-02м 6АИ 6АО). */
const MR02M_TYPE_LABELS_RU = {
  1:  '6ДО 8ДИ',
  2:  '16ДО',
  3:  '12АО',
  4:  '6ДО',
  5:  '14ДИ',
  6:  '6АИ 6АО',
  7:  '12АИ',
  8:  '4ДО 6ДИ',
  9:  'Тензо 2',
  10: '10ДИ',
  11: '6ДО 5ДИ 2АО',
  12: '6АИ 2АО',
  15: '4ТО 6ДИ',
};

function mr02mTypeLabelRu(mtCode) {
  const c = Number(mtCode);
  if (MR02M_TYPE_LABELS_RU[c]) return MR02M_TYPE_LABELS_RU[c];
  const mt = MR02M_TYPES[c];
  return mt ? mt.name : String(mtCode);
}

/** `host:tcp_port` of a network device. Modbus TCP defaults to 502; a
 *  transparent gateway (`rtu_tcp`) defaults to 4001, the flasher's RTU/TCP port. */
function deviceEndpointLabel(dev) {
  const fallback = dev && dev.transport === 'rtu_tcp' ? 4001 : dev?.template === 'pi02m' ? 9999 : 502;
  return `${(dev && dev.host) || '—'}:${(dev && dev.tcp_port) || fallback}`;
}

// The template key belongs to saved configurations and MQTT topics.
// Recognize only the old stock captions. Keep operator labels verbatim.
const AHU_PLC_NAME = 'ПЛК ПВУ';
function templateCaption(template, value) {
  if (template === 'mp02-ahu' &&
      (!value || value === template || value === AHU_PLC_NAME || /^(?:MP|МП)-02 (?:AHU|ПВУ)$/.test(value))) {
    return uiT(AHU_PLC_NAME);
  }
  return value;
}

function formatDeviceDisplayName(dev) {
  const comName = (dev.port || '').replace('/dev/', '');
  const addr = dev.address != null ? dev.address : (dev.addr != null ? dev.addr : '—');
  const stored = (dev.name && String(dev.name).trim()) ? String(dev.name).trim() : '';
  if (dev.transport === 'tcp' || dev.transport === 'rtu_tcp') {
    if (stored && /\([^)]*addr=\d+/i.test(stored)) return stored;
    const caption = dev.type === 'template'
      ? templateCaption(dev.template, stored === dev.id ? '' : stored) : stored;
    return `${caption || dev.id} (${deviceEndpointLabel(dev)} addr=${addr})`;
  }
  if (dev.type === 'mr02m') {
    // Count-first product names (6AI6AO / 4DO6DI), matching MR-02m main.h /
    // MR02M_TYPE_NAMES. Rewrite legacy letter-first YAML (AO6AI6, DO4DI6, …).
    const mt = getModuleTypeCode(dev);
    const auto = `МР-02м ${mr02mTypeLabelRu(mt)} (${comName} addr=${addr})`;
    if (!stored) return auto;
    if (/MR-?02m|МР-?02м/i.test(stored) || inferModuleTypeFromName(stored) != null) {
      return auto;
    }
    if (/\([^)]*addr=\d+/i.test(stored)) return stored;
    return `${stored} (${comName} addr=${addr})`;
  }
  if (dev.type === 'dtv' || dev.type === 'ce02m3') {
    const portNum = String(comName || '').replace(/^COM/i, '') || '—';
    const sku = dev.type === 'dtv' ? 'ДТВ-RS-485' : 'СЭ-02м-3';
    const auto = `${sku} № ${addr} порт ${portNum}`;
    if (!stored || /№\s*\d+\s+порт\s+\d+/i.test(stored) || /\([^)]*addr=\d+/i.test(stored)) {
      return auto;
    }
    return `${stored} · ${auto}`;
  }
  if (stored && /\([^)]*addr=\d+/i.test(stored)) return stored;
  return `${dev.name || dev.id} (${comName} addr=${addr})`;
}

function normalizeSigKey(s) {
  return String(s || '').toUpperCase().replace(/[\s_.\-]/g, '');
}

/** Латиница + кириллица А/О/И/Д/Т → DO/AI/AO/DI для сравнения с EEPROM. */
function latinizeMr02mStr(s) {
  return String(s || '').toUpperCase()
    .replace(/\u0410/g, 'A')
    .replace(/\u0412/g, 'V')
    .replace(/\u041e/g, 'O')
    .replace(/\u0418/g, 'I')
    .replace(/\u0414/g, 'D')
    .replace(/\u0422/g, 'T')
    .replace(/[\s_.\-]/g, '');
}

function mr02mSigDescribesType(signature, moduleType) {
  const mt = Number(moduleType);
  if (!mt || !MR02M_TYPES[mt]) return false;
  const sig = (signature || '').trim();
  if (!sig) return true;
  const sk = latinizeMr02mStr(sig);
  const labelK = latinizeMr02mStr(MR02M_TYPE_LABELS_RU[mt] || '');
  const codeK = latinizeMr02mStr(MR02M_TYPES[mt].name || '');
  if (sk === labelK || sk === codeK) return true;
  return inferModuleTypeFromName(sig) === mt;
}

function mr02mScanDisplayLabel(dev) {
  const label = mr02mTypeLabelRu(dev.module_type);
  const sig = (dev.signature || '').trim();
  if (!sig || mr02mSigDescribesType(sig, dev.module_type)) return label;
  return `${label} · ${sig}`;
}

function scanShortName(scanDev, type) {
  const addr = scanDev.addr;
  if (type === 'mr02m' && scanDev.module_type && MR02M_TYPES[scanDev.module_type]) {
    const sig = (scanDev.signature || '').trim();
    if (sig && !mr02mSigDescribesType(sig, scanDev.module_type)) return sig;
    return `МР-02м ${mr02mTypeLabelRu(scanDev.module_type)}`;
  }
  if (type === 'dtv') return 'ДТВ-RS-485';
  if (type === 'ce02m3') return 'СЭ-02м-3';
  if (type === 'led') return 'LED';
  if (type === 'template') return inspectWbScan(scanDev)?.model ||
    (scanDev.template === 'mtdx62-mb' || !scanDev.template ? 'MTD262-MB' : scanDev.template);
  if (type === 'carel') {
    return scanDev.family === 'uaria' ? 'Carel uAria' : 'Carel c.pCOmini';
  }
  if (scanDev.signature) return String(scanDev.signature).trim();
  return uiT('Устройство') + ' ' + addr;
}

function stripComAddrSuffix(name) {
  return String(name || '').replace(/\s*\([^)]*addr=\d+[^)]*\)\s*$/i, '').trim();
}

function findListedDevice(port, addr) {
  const a = Number(addr);
  return (_config.devices || []).find((d) => {
    const da = Number(d.address != null ? d.address : d.addr);
    return d.port === port && da === a;
  }) || null;
}

function findListedGatewayDevice(host, tcp, addr) {
  const a = Number(addr);
  const h = String(host || '').trim();
  const p = Number(tcp);
  return (_config.devices || []).find((d) => {
    if (d.transport !== 'rtu_tcp') return false;
    const da = Number(d.address != null ? d.address : d.addr);
    return String(d.host || '').trim() === h && Number(d.tcp_port) === p && da === a;
  }) || null;
}

function buildDeviceConfigName(shortName, port, addr) {
  const comName = (port || '').replace('/dev/', '');
  const portNum = String(comName || '').replace(/^COM/i, '') || '—';
  const base = (shortName || '').trim();
  if (base === 'ДТВ-RS-485' || base === 'СЭ-02м-3') {
    return `${base} № ${addr} порт ${portNum}`;
  }
  if (!base) return `Устройство № ${addr} порт ${portNum}`;
  return `${base} (${comName} addr=${addr})`;
}

function scanTypeHint(dev) {
  if (dev.type === 'mr02m' && dev.module_type && MR02M_TYPES[dev.module_type]) {
    return mr02mScanDisplayLabel(dev);
  }
  if (dev.type === 'dtv') return 'ДТВ-RS-485';
  if (dev.type === 'ce02m3') return 'СЭ-02м-3';
  if (dev.type === 'led') return 'LED';
  const tn = (dev.type_name || '').trim();
  const sig = (dev.signature || '').trim();
  if (tn && tn !== 'unknown' && sig && normalizeSigKey(tn) !== normalizeSigKey(sig)) {
    return `${tn} · ${sig}`;
  }
  if (tn && tn !== 'unknown') return tn;
  if (sig) return sig;
  return '—';
}

function scanListedCheck() {
  return h('span', {'class': 'mqtt-scan-check', 'title': 'Уже в списке'}, '✓');
}

// AI_SENSOR_LABELS (codes 0..42) is imported from ./ai-sensors.js — the one home
// shared with the Устройства MR-02m card (docs/decisions/es-modules.md).

// Legacy ai_sensor_t enum (0x00..0x26, MR-02m <1.0.9.1) → Modbus selection codes 0..42.
const AI_SENSOR_LEGACY_ENUM_MIGRATION = {
  0x00: 0, 0x01: 3, 0x02: 11, 0x03: 9, 0x04: 34, 0x05: 40, 0x06: 41, 0x07: 42,
  0x08: 8, 0x09: 10, 0x0A: 7, 0x0B: 4, 0x0C: 5, 0x0D: 6, 0x0E: 13, 0x0F: 14,
  0x10: 16, 0x11: 17, 0x12: 18, 0x13: 19, 0x14: 20, 0x15: 38, 0x16: 39, 0x17: 36,
  0x18: 37, 0x19: 2, 0x1A: 1, 0x1B: 21, 0x1C: 22, 0x1D: 23, 0x1E: 24, 0x1F: 26,
  0x20: 27, 0x21: 29, 0x22: 30, 0x23: 31, 0x24: 32, 0x25: 33, 0x26: 35,
};
const AI_SENSOR_SCHEMA_MODBUS = 2;

function migrateLegacyAiSensorCode(code) {
  const c = Number(code) & 0xffff;
  if (Object.prototype.hasOwnProperty.call(AI_SENSOR_LEGACY_ENUM_MIGRATION, c)) {
    return AI_SENSOR_LEGACY_ENUM_MIGRATION[c];
  }
  return (c >= 0 && c <= 42) ? c : 0;
}

function migrateDeviceLegacyAiSensorTypes(dev) {
  if (!dev || dev.type !== 'mr02m') return;
  const schema = Number(dev.ai_sensor_schema || 1);
  if (schema >= AI_SENSOR_SCHEMA_MODBUS) return;
  const aiList = dev.channels && dev.channels.ai;
  if (!Array.isArray(aiList)) return;
  for (const entry of aiList) {
    if (!entry || entry.sensor_type == null) continue;
    entry.sensor_type = migrateLegacyAiSensorCode(entry.sensor_type);
  }
  dev.ai_sensor_schema = AI_SENSOR_SCHEMA_MODBUS;
}

const DTV_SENSOR_UNITS = {
  temp_ds18b20: '°C', temp_mcp9808: '°C', temp_hdc1080: '°C', temp_bme280: '°C',
  temp_bme680: '°C', temp_ext: '°C', humidity_hdc1080: '%', humidity_bme280: '%',
  humidity_bme680: '%', pressure_bme280_mmhg: 'mmHg', pressure_bme680_mmhg: 'mmHg',
  pressure_bme280_kpa: 'kPa', pressure_bme680_kpa: 'kPa', iaq_bme680: 'IAQ',
  altitude_bme280: 'm', altitude_bme680: 'm', etoh_zmod: 'ppm',
  gas_resist_bme680: 'kΩ', eco2_bme680: 'ppm', tvoc_zmod: 'mg/m³',
  iaq_zmod: 'IAQ', eco2_zmod: 'ppm', light_pct: '%',
  moving_distance: 'cm', still_distance: 'cm', detect_distance: 'cm',
};

const DTV_SENSORS = [
  {key:'temp_ds18b20',  label:'Темп. DS18B20',    group:'temperature'},
  {key:'temp_mcp9808',  label:'Темп. MCP9808',    group:'temperature'},
  {key:'temp_hdc1080',  label:'Темп. HDC1080',    group:'temperature'},
  {key:'temp_bme280',   label:'Темп. BME280',     group:'temperature'},
  {key:'temp_bme680',   label:'Темп. BME680',     group:'temperature'},
  {key:'temp_ext',      label:'Темп. внешний',    group:'temperature'},
  {key:'humidity_hdc1080',label:'Влажность HDC1080',group:'humidity'},
  {key:'humidity_bme280', label:'Влажность BME280',  group:'humidity'},
  {key:'humidity_bme680', label:'Влажность BME680',  group:'humidity'},
  {key:'pressure_bme280_kpa',label:'Давление BME280',group:'pressure'},
  {key:'pressure_bme680_kpa',label:'Давление BME680',group:'pressure'},
  {key:'iaq_bme680',    label:'IAQ BME680',       group:'iaq'},
  {key:'eco2_bme680',   label:'eCO2 BME680',      group:'iaq'},
  {key:'gas_resist_bme680',label:'Газ. сопр. BME680',group:'iaq'},
  {key:'tvoc_zmod',     label:'TVOC ZMOD4410',    group:'iaq'},
  {key:'iaq_zmod',      label:'IAQ ZMOD',         group:'iaq'},
  {key:'eco2_zmod',     label:'eCO2 ZMOD',        group:'iaq'},
  {key:'presence',      label:'Присутствие',      group:'presence'},
  {key:'moving_distance',label:'Дистанция движения',group:'presence'},
  {key:'still_distance', label:'Дистанция покоя',  group:'presence'},
  {key:'detect_distance',label:'Дистанция обнаружения',group:'presence'},
  {key:'light_pct',     label:'Освещённость',     group:'presence'},
  {key:'buzzer',        label:'Зуммер',           group:'outputs'},
  {key:'leds',          label:'Светодиоды',       group:'outputs'},
];

// Presentation only. Membership comes from the bridge capability; retain the
// legacy list above for existing add-device defaults.
const DTV_PRESENTATION = Object.fromEntries([...DTV_SENSORS,
  {key:'pressure_bme280_mmhg', label:'Давление BME280 (мм рт. ст.)', group:'pressure'},
  {key:'pressure_bme680_mmhg', label:'Давление BME680 (мм рт. ст.)', group:'pressure'},
  {key:'altitude_bme280', label:'Высота BME280', group:'pressure'},
  {key:'altitude_bme680', label:'Высота BME680', group:'pressure'},
  {key:'etoh_zmod', label:'Этанол ZMOD', group:'iaq'},
  {key:'input_pb2', label:'Вход PB2', group:'inputs'},
].map(s => [s.key, s]));

function dtvCapability(value) {
  const keysValid = list => Array.isArray(list) && list.length > 0 && list.length <= 64 &&
    list.every(k => typeof k === 'string' && /^[a-zA-Z0-9_]{1,64}$/.test(k)) &&
    new Set(list).size === list.length;
  if (!value || !keysValid(value.sensor_keys) || !keysValid(value.always_polled_keys) ||
      value.sensor_keys.some(k => value.always_polled_keys.includes(k))) return null;
  const defaults = value.poll_defaults;
  if (!defaults || !['poll_sensors_s', 'poll_presence_s', 'poll_diag_s', 'poll_uptime_s']
    .every(k => typeof defaults[k] === 'number' && Number.isFinite(defaults[k]) && defaults[k] > 0)) return null;
  return value;
}

function dtvAutomatic(dev) { return !Array.isArray(dev.sensors_present); }

function dtvSelectedSensors(dev) {
  if (!_dtvCaps) return [];
  const selected = dev.sensors_present;
  return _dtvCaps.sensor_keys.filter(k => !Array.isArray(selected) || !selected.length || selected.includes(k));
}

function dtvSelectionChange(dev, key, checked) {
  if (!_dtvCaps || !_dtvCaps.sensor_keys.includes(key)) return false;
  const old = dev.sensors_present;
  const selected = Array.isArray(old) && old.length ? old : _dtvCaps.sensor_keys;
  const next = checked ? [...selected] : selected.filter(k => k !== key);
  if (checked && !next.includes(key)) next.push(key);
  if (!_dtvCaps.sensor_keys.some(k => next.includes(k))) {
    showToast(uiT('Нужно оставить хотя бы один датчик. Полное отключение этой настройкой не поддерживается.'), 'err');
    return false;
  }
  dev.sensors_present = next;
  onPollConfigChanged(dev.id);
  return true;
}

function dtvPolicyHint(dev) {
  if (!_dtvCaps) return uiT('Настройки датчиков недоступны. Обновите компоненты панели и перезагрузите страницу.');
  if (dtvAutomatic(dev)) return uiT('Автоматическое определение датчиков. Поддерживается: {count}. Выходы и включённые системные каналы опрашиваются отдельно.')
    .replace('{count}', String(_dtvCaps.sensor_keys.length));
  return uiT('Количество выбранных поддерживаемых каналов, включая постоянно опрашиваемые выходы.');
}

function deviceIoCountText(dev) {
  if (dev.type === 'dtv' && dtvAutomatic(dev)) return uiT('Авто');
  const enabled = countChannelsEnabled(dev), total = countChannelsTotal(dev);
  return enabled == null || total == null ? '—' : `${enabled}/${total}`;
}

function devicePollCountText(dev) {
  if (dev.type === 'dtv' && dtvAutomatic(dev)) return uiT('Авто');
  const count = countPollEnabled(dev);
  return count == null ? '—' : String(count);
}

// Mirror CE02M3Poller._power_controls and _energy_controls. Only phase
// voltage and active power use the optional phases list in this contract.
const CE02M3_CHANNELS = [
  {key:'voltage_a', label:'Ua', group:'voltages', unit:'V', phase:'A'},
  {key:'voltage_b', label:'Ub', group:'voltages', unit:'V', phase:'B'},
  {key:'voltage_c', label:'Uc', group:'voltages', unit:'V', phase:'C'},
  {key:'voltage_ab', label:'Uab', group:'voltages', unit:'V', en:'line_voltages'},
  {key:'voltage_bc', label:'Ubc', group:'voltages', unit:'V', en:'line_voltages'},
  {key:'voltage_ca', label:'Uca', group:'voltages', unit:'V', en:'line_voltages'},
  {key:'current_a', label:'Ia', group:'currents', unit:'A'},
  {key:'current_b', label:'Ib', group:'currents', unit:'A'},
  {key:'current_c', label:'Ic', group:'currents', unit:'A'},
  {key:'current_n', label:'In', group:'currents', unit:'A'},
  {key:'power_a', label:'Pa', group:'power_active', unit:'W', phase:'A'},
  {key:'power_b', label:'Pb', group:'power_active', unit:'W', phase:'B'},
  {key:'power_c', label:'Pc', group:'power_active', unit:'W', phase:'C'},
  {key:'power_total', label:'P суммарная', group:'power_active', unit:'W'},
  {key:'reactive_a', label:'Qa', group:'power_reactive', unit:'var'},
  {key:'reactive_b', label:'Qb', group:'power_reactive', unit:'var'},
  {key:'reactive_c', label:'Qc', group:'power_reactive', unit:'var'},
  {key:'reactive_total', label:'Q суммарная', group:'power_reactive', unit:'var'},
  {key:'apparent_a', label:'Sa', group:'power_apparent', unit:'VA'},
  {key:'apparent_b', label:'Sb', group:'power_apparent', unit:'VA'},
  {key:'apparent_c', label:'Sc', group:'power_apparent', unit:'VA'},
  {key:'apparent_total', label:'S суммарная', group:'power_apparent', unit:'VA'},
  {key:'pf_a', label:'cosφ A', group:'power_factor'},
  {key:'pf_b', label:'cosφ B', group:'power_factor'},
  {key:'pf_c', label:'cosφ C', group:'power_factor'},
  {key:'pf_total', label:'cosφ суммарный', group:'power_factor'},
  {key:'frequency', label:'Частота', group:'power_factor', unit:'Hz', en:'frequency'},
  {key:'asic_temp', label:'Температура ASIC', group:'power_factor', unit:'°C', fixed:true},
  {key:'energy_active_import', label:'Энергия акт. импорт', group:'energy', unit:'Wh'},
  {key:'energy_active_export', label:'Энергия акт. экспорт', group:'energy', unit:'Wh'},
  {key:'energy_reactive_import', label:'Энергия реакт. импорт', group:'energy', unit:'varh'},
  {key:'energy_reactive_export', label:'Энергия реакт. экспорт', group:'energy', unit:'varh'},
  {key:'energy_apparent', label:'Полная энергия', group:'energy', unit:'VAh'},
  {key:'energy_active_import_a', label:'Импорт фазы A', group:'energy', unit:'Wh', perPhase:true},
  {key:'energy_active_import_b', label:'Импорт фазы B', group:'energy', unit:'Wh', perPhase:true},
  {key:'energy_active_import_c', label:'Импорт фазы C', group:'energy', unit:'Wh', perPhase:true},
];

function ceChannelAvailable(dev, ch) {
  const en = dev.channels_enabled || {};
  if (ch.phase && Array.isArray(dev.phases) && !dev.phases.includes(ch.phase)) return false;
  if (ch.en === 'line_voltages') return en.voltages !== false;
  if (ch.perPhase) return en.energy !== false;
  return true;
}

function ceChannelEnabled(dev, ch) {
  if (!ceChannelAvailable(dev, ch)) return false;
  if (ch.fixed) return true;
  if (ch.perPhase) return Boolean(dev.publish_per_phase_energy);
  const flag = (dev.channels_enabled || {})[ch.en || ch.group];
  return flag === undefined ? ch.group !== 'power_apparent' : Boolean(flag);
}

// ── State ─────────────────────────────────────────────────────────────────────
let _config = {mqtt:{broker:'127.0.0.1',port:1883,qos:1,retain:true}, devices:[]};
// True after a successful mqtt_config.cgi GET. Re-entering the tab paints the
// bus list from this object before any network wait.
let _mqttConfigLoaded = false;
let _configRead = null;
let _configReadFailed = false;
let _draftRevision = 0;
// Loading and opening an MR editor materialize defaults. Keep a separate
// wire snapshot so adding a scan result cannot rewrite an untouched module.
const _mrSnapshots = new WeakMap();
const _scanAdditions = new WeakSet();
// Bumped on tab enter and leave so a late config GET cannot start the broker
// status poll after the operator has left the tab.
let _mqttTabSeq = 0;
// mqtt_config.cgi GET `capabilities` (Modbus TCP types, Carel families, default
// port) — null until loaded, or when the board cannot validate TCP entries.
let _tcpCaps = null;
let _dtvCaps = null;
// capabilities.rtu_tcp_types — what a gateway scan row may add (bridge_bus
// RTU_TCP_TYPES). null = an older CGI without the key: offer the full list.
let _rtuTcpTypes = null;
let _monitorPollTimer = null;
let _monitorPaused = false;
let _monitorLastVal = Object.create(null);
let _monitorPrimed = false;
let _channelPollTimer = null;
let _channelPollDevId = null;
let _accordionBuilt = new Set();
let _liveDomScheduled = false;
let _liveDirtyDevices = new Set();
/** Типы AI с шины (Modbus), ключ ai_N — приоритет над YAML при отображении. */
const _liveSensorTypes = Object.create(null);
/** Каналы AI под редактированием — live-poll не затирает (как _mc_entry_edit_guard). */
const _aiTypeEditGuard = new Set();
const _aiTypeEditGuardTimers = Object.create(null);
/** Ожидаемый тип после выбора до подтверждения с шины (как _ai_sensor_pending). */
const _aiTypePending = Object.create(null);
const _aiTypePendingDeadline = Object.create(null);
const _aiTypeReceipts = Object.create(null);
const _aiTypeBeforeReceipt = Object.create(null);
const _aiTypeReadSeq = Object.create(null);
const _AI_TYPE_EDIT_GUARD_MS = 450;
const _AI_TYPE_CONFIRM_MS = 16000;
let _unsaved = false;
/** Выделенные строки таблицы «Устройства на шине» (id устройств). */
let _selectedDeviceIds = new Set();

function toggleDeviceListSelection(devId) {
  if (devId == null) return;
  if (_selectedDeviceIds.has(devId)) _selectedDeviceIds.delete(devId);
  else _selectedDeviceIds.add(devId);
}

function pruneDeviceListSelection() {
  const ids = new Set((_config.devices || []).map(d => d.id));
  for (const id of _selectedDeviceIds) {
    if (!ids.has(id)) _selectedDeviceIds.delete(id);
  }
}

// ── Helpers ───────────────────────────────────────────────────────────────────
function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    // Presence alone enables checked, hidden and disabled in HTML.
    if (v == null) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v);
  }
  for (const c of children) {
    if (c == null) continue;
    el.appendChild(typeof c === 'string' ? document.createTextNode(c) : c);
  }
  return el;
}

function showToast(msg, type = 'ok') {
  const t = document.getElementById('mqtt-toast');
  if (!t) return;
  t.textContent = uiT(msg);
  t.className = `mqtt-toast mqtt-toast-${type} mqtt-toast-show`;
  clearTimeout(t._timeout);
  t._timeout = setTimeout(() => t.classList.remove('mqtt-toast-show'), 3500);
}

/** Id prefix of a template device: the picked template's name (reads like the family). */
function templateIdPrefix() {
  const tEl = document.getElementById('mqtt-add-template');
  const tName = (tEl && tEl.value) ? String(tEl.value) : '';
  const slot = (_templateCatalog || []).find(item => item.name === tName)?.wb_slot_stride
    ? '-s' + (document.getElementById('mqtt-add-slot')?.value || '1') : '';
  return (tName.replace(/[^A-Za-z0-9._-]/g, '') || 'tmpl') + slot;
}

function makeRtuTcpDeviceId(type, host, tcp, addr, templateStem) {
  const host_ = String(host || '').trim().replace(/\./g, '_');
  let prefix = 'mr02m';
  if (type === 'dtv') prefix = 'dtv';
  else if (type === 'ce02m3') prefix = 'ce02m3';
  else if (type === 'led') prefix = 'led';
  else if (type === 'template') {
    prefix = templateStem;
  }
  return prefix + '-rtu-' + host_ + '-' + tcp + '-' + addr;
}

function makeDeviceId(type, port, addr) {
  const comName = port.replace('/dev/', '');
  let prefix;
  if (type === 'dtv') prefix = 'dtv';
  else if (type === 'ce02m3') prefix = 'ce02m3';
  else if (type === 'led') prefix = 'led';
  else if (type === 'template') prefix = templateIdPrefix();
  else if (type === 'spodes') prefix = 'spodes';
  else if (type === 'carel') prefix = 'carel';
  else prefix = 'mr02m';
  return `${prefix}-${comName}-${addr}`;
}

/** Modbus TCP id — the rule lives in mqtt/tcp-dialog.js; this resolves the
 *  picked template's prefix from the DOM. */
function makeTcpDeviceId(type, host, addr) {
  return tcpDeviceId(type, templateIdPrefix(), host, addr);
}

/** Уже в конфиге на этом COM и Modbus-адресе. */
function scanDeviceAlreadyListed(port, addr) {
  return !!findListedDevice(port, addr);
}

/** Если module_type не сохранён в YAML — угадать по legacy-имени (AO6AI6, DO4DI6, …). */
function inferModuleTypeFromName(name) {
  const n = latinizeMr02mStr(name);
  const tokens = [
    ['AO6AI6', 6], ['6AO6AI', 6], ['6AI6AO', 6], ['AI6AO6', 6],
    ['AI6AO2', 12], ['6AI2AO', 12], ['6AO2AI', 12], ['AO6AI2', 12],
    ['DO6DI8', 1], ['6DO8DI', 1], ['8DI6DO', 1],
    ['DO4DI6', 8], ['4DO6DI', 8], ['6DI4DO', 8],
    ['6DO5DI2AO', 11],
    ['4TO6DI', 15], ['TO4DI6', 15], ['4TO6DI', 15],
    ['10DICON', 10], ['10DI', 10],
    ['DO16', 2], ['16DO', 2],
    ['AO12', 3], ['12AO', 3],
    ['AI12', 7], ['12AI', 7],
    ['DI14', 5], ['14DI', 5],
    ['DO6', 4], ['6DO', 4],
    ['TENZO2', 9],
  ];
  for (const [tok, code] of tokens) {
    if (n.includes(tok)) return code;
  }
  return null;
}

function getModuleTypeCode(dev) {
  const mt = dev.module_type ?? dev._module_type_code;
  if (mt != null && mt !== '') return Number(mt);
  const inferred = inferModuleTypeFromName(dev.name);
  if (inferred != null) return inferred;
  return 1;
}

/** Модули с P/N-парами AI (ТХА / 3-проводный RTD): 6AI6AO, 12AI, 6AI2AO. */
const MR02M_AI_PAIR_TYPES = new Set([6, 7, 12]);

function mr02mAiSupportsPairs(mt) {
  return MR02M_AI_PAIR_TYPES.has(Number(mt));
}

/** Чётный AI — N-нога пары (P = ch − 1), как в прошивке MR-02m. */
function mr02mAiPairParent(ch) {
  const c = Number(ch);
  return (c >= 2 && c % 2 === 0) ? c - 1 : null;
}

function mr02mAiIsNLeg(mt, ch) {
  if (!mr02mAiSupportsPairs(mt)) return false;
  const aiCount = (MR02M_TYPES[Number(mt)] || {}).ai || 0;
  const c = Number(ch);
  return c >= 2 && c % 2 === 0 && c <= aiCount && mr02mAiPairParent(c) != null;
}

const _AI_NTC_CODES = new Set([1, 2, 3, 4, 5, 6, 7]);
const _AI_RTD_CODES = new Set([
  8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20,
  21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33,
]);
const _AI_TC_K_CODES = new Set([41]);
/** Трёхпроводные RTD (Modbus codes 21–33). */
const _AI_RTD_3WIRE = new Set([
  21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33,
]);
const _AI_VOLT_CODES = new Set([34, 35, 36, 37]);
const _AI_CURR_CODES = new Set([38, 39, 40]);
const _AI_DRY_CODES = new Set([42]);

function mr02mAiMirrorTypeToN(code) {
  const c = Number(code) & 0xffff;
  return _AI_TC_K_CODES.has(c) || _AI_RTD_3WIRE.has(c);
}

function aiSensorBucketJs(code) {
  const c = Number(code) & 0xffff;
  if (c === 0) return 'off';
  if (_AI_NTC_CODES.has(c)) return 'ntc';
  if (_AI_RTD_CODES.has(c)) return 'rtd';
  if (_AI_TC_K_CODES.has(c)) return 'tc_k';
  return 'other';
}

function aiTypeControlKey(devId, ch) {
  return `${devId}:ai_${ch}`;
}

function aiTypeEditGuardAdd(devId, ch) {
  const key = aiTypeControlKey(devId, ch);
  _aiTypeEditGuard.add(key);
  if (_aiTypeEditGuardTimers[key]) {
    clearTimeout(_aiTypeEditGuardTimers[key]);
    delete _aiTypeEditGuardTimers[key];
  }
}

function aiTypeEditGuardReleaseLater(devId, ch) {
  const key = aiTypeControlKey(devId, ch);
  if (_aiTypeEditGuardTimers[key]) clearTimeout(_aiTypeEditGuardTimers[key]);
  _aiTypeEditGuardTimers[key] = setTimeout(() => {
    _aiTypeEditGuard.delete(key);
    delete _aiTypeEditGuardTimers[key];
  }, _AI_TYPE_EDIT_GUARD_MS);
}

function aiTypeSetPending(devId, ch, code, opts) {
  const key = aiTypeControlKey(devId, ch);
  _aiTypePending[key] = Number(code) & 0xffff;
  const previous = _aiTypeReceipts[devId];
  _aiTypeBeforeReceipt[key] = previous ? {
    receipt: previous.receipts[`ai_${ch}`]?.receipt || '',
    seq: _aiTypeReadSeq[devId] || 0,
  } : null;
  if (opts && opts.confirmMs) _aiTypePendingDeadline[key] = Date.now() + opts.confirmMs;
}

function aiTypeDropPending(devId, ch) {
  const key = aiTypeControlKey(devId, ch);
  delete _aiTypePending[key];
  delete _aiTypePendingDeadline[key];
  delete _aiTypeBeforeReceipt[key];
}

function aiTypeReconcilePending(dev, receipts, seq) {
  if (!dev || !receipts || typeof receipts !== 'object') return;
  if (seq <= (_aiTypeReceipts[dev.id]?.seq || 0)) return;
  _aiTypeReceipts[dev.id] = {receipts, seq};
  const rows = Object.entries(receipts).filter(([ctrl, result]) =>
    /^ai_(?:[1-9]|1[0-2])$/.test(ctrl) && result && typeof result.receipt === 'string' &&
    result.receipt && Number.isInteger(result.code) && result.code >= 0 && result.code <= 42);
  const confirmed = new Set();
  for (const [ctrl, result] of rows) {
    const ch = Number(ctrl.slice(3));
    const key = aiTypeControlKey(dev.id, ch);
    const before = _aiTypeBeforeReceipt[key];
    if (_aiTypePending[key] !== result.code || !before ||
        seq <= before.seq || before.receipt === result.receipt) continue;
    confirmed.add(result.receipt);
    aiTypeDropPending(dev.id, ch);
  }
  for (const [ctrl, result] of rows) {
    if (confirmed.has(result.receipt)) {
      getOrCreateChannel(dev.channels, 'ai', Number(ctrl.slice(3))).sensor_type = result.code;
    }
  }
}

function aiTypeSweepPending(devId) {
  const prefix = `${devId}:ai_`;
  let expired = false;
  for (const [key, deadline] of Object.entries(_aiTypePendingDeadline)) {
    if (key.startsWith(prefix) && Date.now() > deadline) {
      aiTypeDropPending(devId, Number(key.slice(prefix.length)));
      expired = true;
    }
  }
  if (!expired) return;
  const dev = (_config.devices || []).find(d => d.id === devId);
  if (dev) refreshAiTypeSelects(dev);
  showToast('Применение типа датчика не подтверждено', 'warn');
}

function aiTypeIsEditBlocked(devId, ch, sel) {
  const key = aiTypeControlKey(devId, ch);
  if (_aiTypeEditGuard.has(key)) return true;
  return !!(sel && document.activeElement === sel);
}

function normalizeMr02mAiPairsAll(dev) {
  if (dev.type !== 'mr02m') return;
  const mt = getModuleTypeCode(dev);
  if (!mr02mAiSupportsPairs(mt)) return;
  if (!dev.channels) dev.channels = {};
  const aiCount = (MR02M_TYPES[mt] || {}).ai || 0;
  for (let nCh = 2; nCh <= aiCount; nCh += 2) {
    const pCh = mr02mAiPairParent(nCh);
    if (!pCh) continue;
    const pCfg = getOrCreateChannel(dev.channels, 'ai', pCh);
    const st = pCfg.sensor_type != null ? Number(pCfg.sensor_type) : 0;
    if (!mr02mAiMirrorTypeToN(st)) continue;
    const nCfg = getOrCreateChannel(dev.channels, 'ai', nCh);
    nCfg.sensor_type = st;
  }
}

function topicPath(deviceId, chName) {
  return `/devices/${deviceId}/controls/${chName}`;
}

/** MQTT wildcard filter for a device (subscribe to all its controls/meta). */
function deviceTopicFilter(deviceId) {
  return `/devices/${deviceId}/#`;
}

/** Системные показатели модуля MR-02m (публикует мост в _poll_diag). */
const MR02M_SYS_VARS = [
  {key: 'uptime_s', label: 'Время работы', unit: ''},
  {key: 'serial', label: 'Серийный номер', unit: ''},
  {key: 'mcu_temp', label: 'Температура МК', unit: '°C'},
  {key: 'mcu_vdd', label: 'Питание МК', unit: 'В'},
  {key: 'op_days', label: 'Наработка', unit: 'дн'},
  {key: 'mcu_ram_free', label: 'ОЗУ свободно', unit: 'байт'},
  {key: 'mcu_ram_used', label: 'ОЗУ занято', unit: 'байт'},
  {key: 'reset_reason', label: 'Причина перезагрузки', unit: ''},
  {key: 'fw_updates', label: 'Обновлений прошивки', unit: ''},
];

const DTV_SYS_VARS = [
  {key: 'uptime_s', label: 'Время работы', unit: ''},
  {key: 'mcu_temp', label: 'Температура МК', unit: '°C'},
  {key: 'mcu_vdd', label: 'Питание МК', unit: 'В'},
];

const CE02M3_SYS_VARS = [
  {key: 'uptime_s', label: 'Время работы', unit: ''},
  {key: 'mcu_temp', label: 'Температура МК', unit: '°C'},
  {key: 'mcu_vdd', label: 'Питание МК', unit: 'В'},
];

const _liveByDevice = Object.create(null);
// Bind evidence to the loaded YAML row, never just to a reusable MQTT ID.
const _wbSamples = new WeakMap();
const _wbClock = new WeakMap();
const _wbWriteChecks = new WeakSet();
const _liveUnits = Object.create(null);
const _liveUptimeAnchor = Object.create(null);
let _uptimeTickTimer = null;
/** Output-write reconciliation: devId:ctrl → {target, prev, deadline}.
    The button renders the target OPTIMISTICALLY on click (Operator rule:
    the relay clicks instantly — the button must not sit gray); the bus echo
    only reconciles: match → silently confirmed, deadline/error → revert to
    the live state. `prev` = pre-click live value, so a stale pre-write poll
    reading (== prev) is not mistaken for a contradicting echo. */
const _doPending = Object.create(null);
const _DO_CONFIRM_DEADLINE_MS = 5000;

/** AO setpoint write reconciliation (numeric sibling of _doPending): devId:ctrl
    → {target, prev, deadline}. Same optimistic-then-echo model as the DO path;
    `prev` = pre-write live raw (-1 when unknown) so a stale pre-write poll is not
    mistaken for a confirming echo. */
const _aoPending = Object.create(null);
/** AO input edit-guard (mirrors the AI-type select guard): while the operator
    is typing a setpoint, the 1.5 s live poll must not overwrite the field. */
const _aoEditGuard = new Set();
const _aoEditGuardTimers = Object.create(null);
const _AO_EDIT_GUARD_MS = 450;

function aiUnitsForCode(code) {
  const c = Number(code) & 0xffff;
  if (c === 0) return '';
  if (c === 34 || c === 35 || c === 37) return 'В';
  if (c === 36) return 'мВ';
  if (c === 38 || c === 39 || c === 40) return 'мА';
  if (c === 42) return '';
  return '°C';
}

/** Единицы MQTT meta (WB) → подпись как в MR-02m-flasher. */
function formatUnitLabel(u) {
  if (!u) return '';
  switch (String(u)) {
    case 'V': return 'В';
    case 'mA': return 'мА';
    case 'mV': return 'мВ';
    case 'A': return 'А';
    case 'kV': return 'кВ';
    case 'Hz': return 'Гц';
    case 'B':
    case 'byte':
    case 'bytes':
      return 'байт';
    default: return String(u);
  }
}

function mr02mAiEffectiveSensorType(dev, ch, channels) {
  const key = aiTypeControlKey(dev.id, ch);
  const pending = _aiTypePending[key];
  if (pending != null) return pending;
  const chCfg = getOrCreateChannel(channels, 'ai', ch);
  const cfgType = chCfg.sensor_type != null ? Number(chCfg.sensor_type) : null;
  const live = _liveSensorTypes[dev.id]?.[`ai_${ch}`];
  if (_aiTypeEditGuard.has(key) && cfgType != null) return cfgType & 0xffff;
  // The bridge reports the module's type register as is (bridge_mr02m_map.py
  // _resolve_ai_sensor_type): codes 1..38 overlap the pre-1.0.9.1 enum, so a
  // «legacy» reading would show the YAML type the module is not using, and a
  // live 0 means the module has the channel off.
  if (live != null && live !== '') return Number(live) & 0xffff;
  const mt = getModuleTypeCode(dev);
  const parent = mr02mAiPairParent(ch);
  if (mr02mAiIsNLeg(mt, ch) && parent) {
    const pCfg = getOrCreateChannel(channels, 'ai', parent);
    const pst = pCfg.sensor_type != null ? Number(pCfg.sensor_type) : 0;
    if (mr02mAiMirrorTypeToN(pst)) return pst;
  }
  return cfgType != null ? cfgType & 0xffff : 0;
}

function liveUnitFor(devId, controlName, fallback) {
  if (controlName === 'uptime_s') return '';
  if (/^ao_\d+$/.test(controlName) && mrAoIsDimmer(devId)) return '%';
  const ai = /^ai_(\d+)$/.exec(controlName);
  if (ai) {
    if (_liveUnits[devId]?.[controlName] === 'raw') return uiT('ед. шкалы');
    const observed = _liveSensorTypes[devId]?.[controlName];
    if (observed != null && observed !== '') return aiUnitsForCode(Number(observed));
    return formatUnitLabel(_liveUnits[devId]?.[controlName] || '');
  }
  const u = _liveUnits[devId] && _liveUnits[devId][controlName];
  const raw = u != null && u !== '' ? u : (fallback || '');
  return formatUnitLabel(raw);
}

function formatUptimeSeconds(s) {
  s = parseInt(s, 10);
  if (Number.isNaN(s) || s < 0) return '—';
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d > 0) return `${d}д ${h}ч ${m}м`;
  if (h > 0) return `${h}ч ${m}м`;
  return `${m}м ${s % 60}с`;
}

function setLiveUptimeAnchor(devId, sec) {
  const s = parseInt(sec, 10);
  if (Number.isNaN(s) || s < 0) return;
  _liveUptimeAnchor[devId] = { sec: s, at: Date.now() };
}

function effectiveUptimeSec(devId) {
  const anchor = _liveUptimeAnchor[devId];
  if (anchor) {
    return anchor.sec + Math.floor((Date.now() - anchor.at) / 1000);
  }
  const rec = _liveByDevice[devId] && _liveByDevice[devId].uptime_s;
  if (!rec || rec.isError) return null;
  const s = parseInt(rec.value, 10);
  return Number.isNaN(s) ? null : s;
}

function mrAoIsDimmer(devOrId) {
  const dev = typeof devOrId === 'object' ? devOrId : (_config.devices || []).find(d => d.id === devOrId);
  return !!dev && dev.type === 'mr02m' && (detectedModuleTypeCode(dev.id) ?? getModuleTypeCode(dev)) === 15;
}

function formatLiveDisplay(controlName, rec, devId) {
  if (!rec) return '—';
  if (rec.isError) return '⚠';
  const v = rec.value;
  if (v === '' || v == null) return '—';
  if (controlName === 'uptime_s') {
    return formatUptimeSeconds(v);
  }
  if (/^do_\d+$/.test(controlName) || /^di_\d+$/.test(controlName)
      || controlName === 'unit_on' || controlName === 'net_enable'
      || controlName === 'pump' || controlName === 'alarm') {
    if (v === '1' || v === '1.0') return 'вкл';
    if (v === '0' || v === '0.0') return 'выкл';
  }
  if (controlName === 'plant_state') {
    if (v === 'run') return 'Работает';
    if (v === 'stop') return 'Остановлена';
    if (v === 'alarm') return 'Авария';
  }
  if (controlName === 'season') {
    if (v === '0' || v === '0.0') return 'ЗИМА';
    if (v === '1' || v === '1.0') return 'ЛЕТО';
  }
  if (controlName === 'sys_mode') {
    const modes = ['Выключено', 'Включено', 'Расписание', 'Цифровой вход',
      'Расписание и цифровой вход', 'th-Tune'];
    const n = Number(v);
    if (Number.isInteger(n) && n >= 0 && n < modes.length) return modes[n];
  }
  if (controlName === 'presence_status') {
    const n = Number(v);
    if (n === 1) return 'да';
    if (n === 0) return 'нет';
  }
  if (/^ao_\d+$/.test(controlName)) {
    const raw = parseInt(v, 10);
    if (!Number.isNaN(raw)) return mrAoIsDimmer(devId) ? (raw / 10).toFixed(1) : (raw / 100).toFixed(2);
  }
  return String(v);
}

function isAccordionOpen(devId) {
  const body = document.getElementById(`acc-body-${devId}`);
  return body && !body.hasAttribute('hidden');
}

function scheduleLiveDomRefresh(devId) {
  if (devId == null || !isAccordionOpen(devId)) return;
  _liveDirtyDevices.add(devId);
  if (_liveDomScheduled) return;
  _liveDomScheduled = true;
  requestAnimationFrame(() => {
    _liveDomScheduled = false;
    for (const id of _liveDirtyDevices) refreshLiveCellsForDevice(id);
    _liveDirtyDevices.clear();
  });
}

function setLiveValue(devId, controlName, value, isError, opts) {
  if (!_liveByDevice[devId]) _liveByDevice[devId] = Object.create(null);
  _liveByDevice[devId][controlName] = {
    value: value == null ? '' : String(value),
    isError: !!isError,
  };
  if (controlName === 'uptime_s' && !isError && value != null && value !== '') {
    setLiveUptimeAnchor(devId, value);
  }
  if (opts && opts.skipDom) return;
  if (isAccordionOpen(devId)) scheduleLiveDomRefresh(devId);
}

function updateLiveCell(devId, controlName, cell) {
  const el = cell || document.querySelector(`[data-live="${CSS.escape(devId + ':' + controlName)}"]`);
  if (!el) return;
  const rec = _liveByDevice[devId] && _liveByDevice[devId][controlName];
  if (controlName === 'uptime_s') {
    const s = effectiveUptimeSec(devId);
    el.textContent = s == null ? '—' : formatUptimeSeconds(s);
    el.className = 'mqtt-ch-live' + (rec && rec.isError ? ' mqtt-ch-live-err' : rec ? ' mqtt-ch-live-ok' : '');
  } else {
    el.textContent = formatLiveDisplay(controlName, rec, devId);
    el.className = 'mqtt-ch-live' + (rec && rec.isError ? ' mqtt-ch-live-err' : rec ? ' mqtt-ch-live-ok' : '');
  }
  const conditional = el.closest?.('[data-wb-conditional]');
  if (conditional) {
    const output = conditional.querySelector('.mqtt-ao-input');
    if (output) {
      const dev = _config.devices.find(d => d.id === devId);
      output.disabled = !dev || !wbCurrentChannel(dev, controlName);
    }
  }
  const unitEl = el.parentElement.querySelector('[data-unit]');
  if (unitEl) {
    const u = liveUnitFor(devId, controlName, unitEl.getAttribute('data-unit-default') || '');
    unitEl.textContent = u;
    unitEl.hidden = !u;
  }
}

function refreshLiveCellsForDevice(devId) {
  if (devId == null || !_accordionBuilt.has(devId)) return;
  const body = document.getElementById('acc-body-' + devId);
  if (!body) return;
  const prefix = `${devId}:`;
  body.querySelectorAll('[data-live]').forEach(el => {
    const key = el.getAttribute('data-live');
    if (!key || key.indexOf(':') < 1) return;
    updateLiveCell(devId, key.slice(prefix.length), el);
  });
  body.querySelector('details[data-mr-counters][open]')?.dispatchEvent(new Event('mr-refresh'));
  refreshDoTogglesForDevice(devId);
  refreshAoInputsForDevice(devId);
}

function refreshAllLiveCells() {
  for (const devId of _accordionBuilt) refreshLiveCellsForDevice(devId);
}

// ── DO / coil write controls (toggle per output row) ─────────────────────────
// Dashboard HW-block idiom (hw.js updateHwToggleBtn/toggleHw): one button,
// blue when ON, "н/д" when the live value is unknown. Write path: POST
// mqtt_set.cgi → mosquitto → bridge → Modbus → echo; only the echo confirms.

function doToggleKey(devId, ctrl) {
  return `${devId}:${ctrl}`;
}

function doToggleBtnEl(devId, ctrl) {
  return document.querySelector(`[data-do-toggle="${CSS.escape(devId + ':' + ctrl)}"]`);
}

/** Logical output value from the bus: 1 / 0; error or unknown → -1. */
function doLiveLogical(devId, ctrl) {
  const rec = _liveByDevice[devId] && _liveByDevice[devId][ctrl];
  if (!rec || rec.isError) return -1;
  if (rec.value === '1') return 1;
  if (rec.value === '0') return 0;
  return -1;
}

/** Reflect the output state on its button (like updateHwToggleBtn in hw.js). */
function updateDoToggleBtn(devId, ctrl, btnOpt) {
  const btn = btnOpt || doToggleBtnEl(devId, ctrl);
  if (!btn) return;
  const pending = _doPending[doToggleKey(devId, ctrl)];
  btn.classList.remove('hw-active-blue', 'na', 'is-pending');
  btn.removeAttribute('aria-busy');
  btn.removeAttribute('aria-disabled');
  if (btn.dataset.chDisabled === '1') {
    btn.disabled = true;
    btn.textContent = uiT('н/д');
    btn.classList.add('na');
    btn.title = uiT('Канал отключён');
    return;
  }
  if (pending) {
    btn.disabled = false;
    btn.classList.add('is-pending');
    if (pending.isMr) {
      const actual = doLiveLogical(devId, ctrl);
      btn.textContent = uiT('Ждём…');
      if (actual === 1) btn.classList.add('hw-active-blue');
      if (actual === -1) btn.classList.add('na');
      btn.setAttribute('aria-busy', 'true');
      btn.setAttribute('aria-disabled', 'true');
      btn.title = uiT('Ожидание подтверждения с шины');
      return;
    }
    btn.textContent = uiT(pending.target ? 'ВКЛ' : 'ВЫКЛ');
    if (pending.target) btn.classList.add('hw-active-blue');
    btn.title = uiT('Ожидание подтверждения с шины');
    return;
  }
  btn.disabled = false;
  const nv = doLiveLogical(devId, ctrl);
  if (nv === -1) {
    btn.textContent = uiT('н/д');
    btn.classList.add('na');
    btn.title = uiT('Включить выход');
    return;
  }
  btn.textContent = uiT(nv ? 'ВКЛ' : 'ВЫКЛ');
  if (nv) btn.classList.add('hw-active-blue');
  btn.title = uiT(nv ? 'Выключить выход' : 'Включить выход');
}

function refreshDoTogglesForDevice(devId) {
  const prefix = `${devId}:`;
  document.querySelectorAll(`[data-do-toggle^="${CSS.escape(prefix)}"]`).forEach(btn => {
    const key = btn.getAttribute('data-do-toggle');
    if (!key || key.indexOf(':') < 1) return;
    updateDoToggleBtn(devId, key.slice(prefix.length), btn);
  });
}

/** Reconcile pending with observed state; unchanged pre-command state waits
    for the existing deadline. A value topic carries no command identifier. */
function sweepDoPending(devId) {
  const prefix = `${devId}:`;
  const now = Date.now();
  for (const key of Object.keys(_doPending)) {
    if (!key.startsWith(prefix)) continue;
    const ctrl = key.slice(prefix.length);
    const p = _doPending[key];
    const live = doLiveLogical(devId, ctrl);
    if (live === p.target) {
      delete _doPending[key];
      updateDoToggleBtn(devId, ctrl);
    } else if (live !== -1 && live !== p.prev) {
      delete _doPending[key]; // contradicting echo — show the bus truth
      updateDoToggleBtn(devId, ctrl);
    } else if (now > p.deadline) {
      delete _doPending[key];
      updateDoToggleBtn(devId, ctrl);
      showToast(p.isMr ? 'Заданное состояние не наблюдается. Проверьте режим/задержку модуля и связь.' :
        'Нет подтверждения от моста (мост остановлен или модуль не отвечает)', 'warn');
    }
  }
}

/** Toggle click: unknown value counts as OFF → a click turns it ON (toggleHw idiom). */
function setDoOutput(dev, ctrl) {
  const devId = dev.id;
  const key = doToggleKey(devId, ctrl);
  if (_doPending[key]) return; // double-click guard
  const btn = doToggleBtnEl(devId, ctrl);
  if (!btn || btn.disabled) return;
  const prev = doLiveLogical(devId, ctrl);
  const target = prev === 1 ? 0 : 1;
  _doPending[key] = {target, prev, isMr: dev.type === 'mr02m', deadline: Date.now() + _DO_CONFIRM_DEADLINE_MS};
  updateDoToggleBtn(devId, ctrl);
  fetch('cgi-bin/mqtt_set.cgi', {
    method: 'POST',
    headers: withCsrfHeaders({'Content-Type': 'application/x-www-form-urlencoded'}),
    body: `device=${encodeURIComponent(devId)}&control=${encodeURIComponent(ctrl)}&value=${target}`,
    credentials: 'same-origin',
  })
    .then(r => r.json())
    .then(j => {
      if (j && j.ok) return; // "ok" = published; only the bus echo confirms (sweepDoPending)
      delete _doPending[key];
      updateDoToggleBtn(devId, ctrl);
      if (j && j.error === 'unauthorized') showToast('Нет доступа', 'err');
      else if (j && j.error === 'publish_failed') showToast('Брокер MQTT недоступен', 'err');
      else showToast('Ошибка: ' + ((j && j.error) || 'unknown'), 'err');
    })
    .catch(() => {
      delete _doPending[key];
      updateDoToggleBtn(devId, ctrl);
      showToast('Нет связи с сервером', 'err');
    });
}

/** Toggle button for a DO / DTV-coil channel row. */
function buildDoToggleBtn(dev, ctrl, enabled) {
  const btn = h('button', {
    'type': 'button',
    'class': 'btn btn-sm mqtt-do-toggle',
    'data-do-toggle': `${dev.id}:${ctrl}`,
    'onclick': () => setDoOutput(dev, ctrl),
  });
  btn.dataset.chDisabled = enabled ? '0' : '1';
  updateDoToggleBtn(dev.id, ctrl, btn);
  return btn;
}

/** A disabled channel is excluded from polling — no echo can come, so the button goes inert. */
function setDoToggleChannelEnabled(devId, ctrl, enabled) {
  const btn = doToggleBtnEl(devId, ctrl);
  if (!btn) return;
  btn.dataset.chDisabled = enabled ? '0' : '1';
  updateDoToggleBtn(devId, ctrl, btn);
}

// ── AO setpoint write controls (numeric input per output row) ────────────────
// Numeric sibling of the DO toggle: an input holding the 0..1000 raw setpoint
// (= 0..10.00 V), written on Enter / blur (Operator decision F=B, no button).
// Write path: POST mqtt_set.cgi → mosquitto → bridge → Modbus holding 33+ch-1 →
// echo; only the bus echo confirms. The separate live span keeps showing volts.

function aoInputKey(devId, ctrl) {
  return `${devId}:${ctrl}`;
}

function aoInputEl(devId, ctrl) {
  return document.querySelector(`[data-ao-input="${CSS.escape(devId + ':' + ctrl)}"]`);
}

/** Raw integer setpoint from the bus: 0..1000; error or unknown → -1. */
function aoLiveRaw(devId, ctrl) {
  const rec = _liveByDevice[devId] && _liveByDevice[devId][ctrl];
  if (!rec || rec.isError) return -1;
  const n = parseInt(rec.value, 10);
  return Number.isNaN(n) ? -1 : n;
}

/** Clamp any typed value to an integer 0..1000; empty/non-numeric → -1. */
function aoClampSetpoint(v) {
  if (v == null || String(v).trim() === '') return -1;
  let n = Math.round(Number(v));
  if (!Number.isFinite(n)) return -1;
  if (n < 0) n = 0;
  if (n > 1000) n = 1000;
  return n;
}

function aoEditGuardAdd(devId, ctrl) {
  const key = aoInputKey(devId, ctrl);
  _aoEditGuard.add(key);
  if (_aoEditGuardTimers[key]) {
    clearTimeout(_aoEditGuardTimers[key]);
    delete _aoEditGuardTimers[key];
  }
}

function aoEditGuardReleaseLater(devId, ctrl) {
  const key = aoInputKey(devId, ctrl);
  if (_aoEditGuardTimers[key]) clearTimeout(_aoEditGuardTimers[key]);
  _aoEditGuardTimers[key] = setTimeout(() => {
    _aoEditGuard.delete(key);
    delete _aoEditGuardTimers[key];
  }, _AO_EDIT_GUARD_MS);
}

function aoInputIsEditBlocked(devId, ctrl, inp) {
  if (_aoEditGuard.has(aoInputKey(devId, ctrl))) return true;
  return !!(inp && document.activeElement === inp);
}

/** Reflect bus/pending state on the setpoint input. While the operator is
    editing (focused / guard) or a write is pending, the field is never
    clobbered by the poll — mirrors updateDoToggleBtn's optimistic rule. */
function updateAoInput(devId, ctrl, inpOpt) {
  const inp = inpOpt || aoInputEl(devId, ctrl);
  if (!inp) return;
  if (inp.dataset.chDisabled === '1') {
    inp.disabled = true;
    inp.classList.remove('is-pending');
    inp.title = uiT('Канал отключён');
    return;
  }
  inp.disabled = false;
  if (_aoPending[aoInputKey(devId, ctrl)]) {
    inp.classList.add('is-pending');
    inp.title = uiT('Ожидание подтверждения с шины');
    return; // keep the optimistically-shown target
  }
  inp.classList.remove('is-pending');
  inp.title = uiT(mrAoIsDimmer(devId) ? 'Задание, 0–1000 (1000 = 100%)' : 'Задание, 0–1000 (1000 = 10.00 В)');
  if (aoInputIsEditBlocked(devId, ctrl, inp)) return; // operator typing — do not overwrite
  const live = aoLiveRaw(devId, ctrl);
  inp.value = live < 0 ? '' : String(live);
}

function refreshAoInputsForDevice(devId) {
  const prefix = `${devId}:`;
  document.querySelectorAll(`[data-ao-input^="${CSS.escape(prefix)}"]`).forEach(inp => {
    const key = inp.getAttribute('data-ao-input');
    if (!key || key.indexOf(':') < 1) return;
    updateAoInput(devId, key.slice(prefix.length), inp);
  });
}

/** Reconcile pending AO writes with the bus (numeric sibling of sweepDoPending):
    exact echo → confirmed; any new echo differing from the pre-write value →
    show the bus truth (tolerates module quantisation and a contradicting write);
    deadline → revert to live + timeout toast. */
function sweepAoPending(devId) {
  const prefix = `${devId}:`;
  const now = Date.now();
  for (const key of Object.keys(_aoPending)) {
    if (!key.startsWith(prefix)) continue;
    const ctrl = key.slice(prefix.length);
    const p = _aoPending[key];
    const live = aoLiveRaw(devId, ctrl);
    if (live >= 0 && live === p.target) {
      delete _aoPending[key]; // confirmed
      updateAoInput(devId, ctrl);
    } else if (live >= 0 && live !== p.prev) {
      delete _aoPending[key]; // new echo (quantised or contradicting) — show bus truth
      updateAoInput(devId, ctrl);
    } else if (now > p.deadline) {
      delete _aoPending[key];
      updateAoInput(devId, ctrl);
      showToast(p.isMr ? 'Заданное состояние не наблюдается. Проверьте режим/задержку модуля и связь.' :
        'Нет подтверждения от моста (мост остановлен или модуль не отвечает)', 'warn');
    }
  }
}

/** Commit the setpoint currently in the input (Enter / blur). Clamps to
    0..1000, skips a no-op or an in-flight write, then POSTs like setDoOutput. */
function setAoOutput(dev, ctrl) {
  const devId = dev.id;
  const key = aoInputKey(devId, ctrl);
  const inp = aoInputEl(devId, ctrl);
  if (!inp || inp.disabled) return;
  const target = aoClampSetpoint(inp.value);
  if (target < 0) { // empty / non-numeric → restore the bus value, no write
    updateAoInput(devId, ctrl, inp);
    return;
  }
  inp.value = String(target); // reflect the clamp immediately
  if (_aoPending[key]) return; // a write is already in flight — ignore re-submit
  const prev = aoLiveRaw(devId, ctrl);
  if (prev === target) return; // already at target — no redundant analog re-drive
  _aoPending[key] = {target, prev, isMr: dev.type === 'mr02m', deadline: Date.now() + _DO_CONFIRM_DEADLINE_MS};
  updateAoInput(devId, ctrl, inp); // optimistic pending
  fetch('cgi-bin/mqtt_set.cgi', {
    method: 'POST',
    headers: withCsrfHeaders({'Content-Type': 'application/x-www-form-urlencoded'}),
    body: `device=${encodeURIComponent(devId)}&control=${encodeURIComponent(ctrl)}&value=${target}`,
    credentials: 'same-origin',
  })
    .then(r => r.json())
    .then(j => {
      if (j && j.ok) return; // "ok" = published; only the bus echo confirms (sweepAoPending)
      delete _aoPending[key];
      updateAoInput(devId, ctrl);
      if (j && j.error === 'unauthorized') showToast('Нет доступа', 'err');
      else if (j && j.error === 'publish_failed') showToast('Брокер MQTT недоступен', 'err');
      else showToast('Ошибка: ' + ((j && j.error) || 'unknown'), 'err');
    })
    .catch(() => {
      delete _aoPending[key];
      updateAoInput(devId, ctrl);
      showToast('Нет связи с сервером', 'err');
    });
}

const _aoStepTimers = {};
const _AO_STEP_DELAY_MS = 2000;
/** Nudge an AO setpoint by ±step (clamped 0..1000). Rapid presses only move the
 *  DISPLAYED value + hold the edit-guard (poll can't read/clobber); the actual
 *  write fires ONCE, 2 s after the last press — avoids the per-press write race
 *  where several quick clicks landed the wrong value on the bus. */
function stepAo(dev, ctrl, delta) {
  const inp = aoInputEl(dev.id, ctrl);
  if (!inp || inp.disabled) return;
  const base = aoClampSetpoint(inp.value);
  const cur = base < 0 ? (aoLiveRaw(dev.id, ctrl) || 0) : base;
  inp.value = String(aoClampSetpoint(String(cur + delta)));
  const key = aoInputKey(dev.id, ctrl);
  aoEditGuardAdd(dev.id, ctrl);                 // block the live poll while stepping
  if (_aoStepTimers[key]) clearTimeout(_aoStepTimers[key]);
  _aoStepTimers[key] = setTimeout(() => {
    delete _aoStepTimers[key];
    setAoOutput(dev, ctrl);                     // one write of the settled value
    aoEditGuardReleaseLater(dev.id, ctrl);
  }, _AO_STEP_DELAY_MS);
}

/** AO setpoint: −50 button · numeric field (write on Enter/blur) · +50 button.
 *  Native spinners are hidden in CSS (they overlapped the value); the ± buttons
 *  step by 50. The field keeps data-ao-input so aoInputEl/updateAoInput find it. */
function buildAoSetpointInput(dev, ctrl, enabled) {
  const inp = h('input', {
    'type': 'number',
    'class': 'mqtt-ao-input',
    'min': '0',
    'max': '1000',
    'step': '50',
    'inputmode': 'numeric',
    'data-ao-input': `${dev.id}:${ctrl}`,
    'onfocus': () => aoEditGuardAdd(dev.id, ctrl),
    'onblur': () => { aoEditGuardReleaseLater(dev.id, ctrl); setAoOutput(dev, ctrl); },
    'onkeydown': e => {
      if (e.key === 'Enter') {
        e.preventDefault();
        setAoOutput(dev, ctrl);
        if (e.target && typeof e.target.blur === 'function') e.target.blur();
      }
    },
  });
  inp.dataset.chDisabled = enabled ? '0' : '1';
  updateAoInput(dev.id, ctrl, inp);
  const dec = h('button', { 'type': 'button', 'class': 'mqtt-ao-step', 'title': '−50',
    'onmousedown': e => e.preventDefault(),   // don't steal focus → no premature onblur write
    'onclick': () => stepAo(dev, ctrl, -50) });
  dec.textContent = '−';
  dec.disabled = !enabled;
  const inc = h('button', { 'type': 'button', 'class': 'mqtt-ao-step', 'title': '+50',
    'onmousedown': e => e.preventDefault(),
    'onclick': () => stepAo(dev, ctrl, 50) });
  inc.textContent = '+';
  inc.disabled = !enabled;
  const wrap = h('div', { 'class': 'mqtt-ao-set' });
  wrap.appendChild(dec);
  wrap.appendChild(inp);
  wrap.appendChild(inc);
  return wrap;
}

/** A disabled channel is excluded from polling — no echo can come, so the input goes inert. */
function setAoInputChannelEnabled(devId, ctrl, enabled) {
  const inp = aoInputEl(devId, ctrl);
  if (!inp) return;
  inp.dataset.chDisabled = enabled ? '0' : '1';
  updateAoInput(devId, ctrl, inp);
  if (inp.parentElement) {
    inp.parentElement.querySelectorAll('.mqtt-ao-step').forEach(b => { b.disabled = !enabled; });
  }
}

function mr02mAiNMirrorActive(dev, ch, channels, mtCode) {
  if (!mr02mAiIsNLeg(mtCode, ch)) return false;
  const parent = mr02mAiPairParent(ch);
  if (!parent) return false;
  const pEff = mr02mAiEffectiveSensorType(dev, parent, channels);
  return mr02mAiMirrorTypeToN(pEff);
}

function refreshAiTypeSelects(dev) {
  if (!dev || dev.type !== 'mr02m') return;
  const body = document.getElementById(`acc-body-${dev.id}`);
  if (!body) return;
  const mtCode = getModuleTypeCode(dev);
  const channels = dev.channels || {};
  const aiCount = (MR02M_TYPES[mtCode] || {}).ai || 0;
  for (let i = 1; i <= aiCount; i++) {
    const effType = mr02mAiEffectiveSensorType(dev, i, channels);
    const row = body.querySelector(`.mqtt-ch-row[data-ai-ch="${i}"]`);
    if (!row) continue;
    const sel = row.querySelector('select.mqtt-select-small');
    if (!sel) continue;
    if (aiTypeIsEditBlocked(dev.id, i, sel)) continue;
    sel.value = String(effType);
    const nMirror = mr02mAiNMirrorActive(dev, i, channels, mtCode);
    sel.disabled = !!nMirror || !mr02mPhysicalChannelEnabled(channels, 'ai', i);
    sel.title = nMirror
      ? 'Тип наследуется с P-канала (ТХА / 3-проводный RTD)'
      : '';
    const ctrl = `ai_${i}`;
    const unitEl = row.querySelector(`[data-unit="${CSS.escape(dev.id + ':' + ctrl)}"]`);
    if (unitEl) {
      const u = liveUnitFor(dev.id, ctrl, '');
      unitEl.setAttribute('data-unit-default', u);
      unitEl.textContent = u;
      unitEl.hidden = !u;
    }
  }
}

async function prefetchDeviceLive(devId) {
  const seq = (_aiTypeReadSeq[devId] || 0) + 1;
  _aiTypeReadSeq[devId] = seq;
  const data = await apiGet(
    `cgi-bin/mqtt_live.cgi?device=${encodeURIComponent(devId)}`).catch(() => null);
  const dev = (_config.devices || []).find(d => d.id === devId);
  if (dev?.type === 'template' && /^wb-/.test(dev.template)) {
    if (seq !== _aiTypeReadSeq[devId]) return null;
    _wbSamples.set(dev, data);
    // A changed mode can remove an output entirely. Neither retained values
    // nor a broker-only sample establish that the channel still exists.
    _liveByDevice[devId] = Object.create(null);
    if (!data?.ok) refreshLiveCellsForDevice(devId);
  }
  if (!data || !data.ok) {
    aiTypeSweepPending(devId);
    return null;
  }
  if (data.sensor_types && typeof data.sensor_types === 'object') {
    _liveSensorTypes[devId] = Object.assign(Object.create(null), data.sensor_types);
  }
  for (const [ctrl, val] of Object.entries(data.controls || {})) {
    if (ctrl === 'uptime_s') setLiveUptimeAnchor(devId, val);
    setLiveValue(devId, ctrl, val, false, {skipDom: true});
  }
  // A switch or disabled sensor clears its old unit from the bridge cache.
  if (data.sensor_types && data.units && _liveUnits[devId]) {
    for (const key of Object.keys(data.sensor_types)) {
      if (!Object.prototype.hasOwnProperty.call(data.units, key)) delete _liveUnits[devId][key];
    }
  }
  for (const [ctrl, u] of Object.entries(data.units || {})) {
    if (!_liveUnits[devId]) _liveUnits[devId] = Object.create(null);
    _liveUnits[devId][ctrl] = String(u);
  }
  for (const [ctrl, err] of Object.entries(data.errors || {})) {
    setLiveValue(devId, ctrl, err, true, {skipDom: true});
  }
  aiTypeReconcilePending(dev, data.sensor_type_confirmations, seq);
  if (dev) refreshAiTypeSelects(dev);
  refreshLiveCellsForDevice(devId);
  if (dev) renderModuleTypeMismatch(dev);
  sweepDoPending(devId);
  sweepAoPending(devId);
  aiTypeSweepPending(devId);
  return data;
}

/** Тип модуля, о котором сообщил сам модуль: мост публикует control
    `module_type` сигнатурой («6DO8DI») после автодетекта по input-регистру 0. */
function detectedModuleTypeCode(devId) {
  const rec = _liveByDevice[devId] && _liveByDevice[devId].module_type;
  const raw = rec && !rec.isError ? rec.value : '';
  if (!raw) return null;
  const n = Number(raw);
  if (n && MR02M_TYPES[n]) return n;
  return inferModuleTypeFromName(raw);
}

/** Плашка о расхождении YAML и опроса — случай mr02m-COM3-10 на стенде 1.135
    (YAML 16ДО, модуль ответил 6ДО 8ДИ): каналы вкладки рисуются по YAML, и без
    этой строки расхождение выглядит как «у модуля нет ДО». Автозаписи нет
    (never-widen): тип правит оператор. Текст сравнивается перед вставкой —
    live-опрос идёт каждые 1,5 с и не должен перерисовывать плашку. */
function renderModuleTypeMismatch(dev) {
  const body = document.getElementById(`acc-body-${dev.id}`);
  if (!body) return;
  const existing = body.querySelector('.mqtt-mt-warn');
  const detected = dev.type === 'mr02m' ? detectedModuleTypeCode(dev.id) : null;
  const yamlCode = getModuleTypeCode(dev);
  if (!detected || detected === yamlCode || !MR02M_TYPES[detected]) {
    if (existing) existing.remove();
    return;
  }
  const name = (code) => (MR02M_TYPES[code] ? MR02M_TYPES[code].name : String(code));
  const text = `${uiT('Тип модуля в YAML')}: ${mr02mTypeLabelRu(yamlCode)} (${name(yamlCode)}); ` +
    `${uiT('модуль ответил')}: ${mr02mTypeLabelRu(detected)} (${name(detected)}). ` +
    uiT('Каналы ниже нарисованы по YAML — исправьте тип модуля и сохраните.');
  if (existing) {
    if (existing.textContent !== text) existing.textContent = text;
    return;
  }
  body.insertBefore(h('div', {'class': 'mqtt-mt-warn', 'role': 'status'}, text), body.firstChild);
}

function stopUptimeTick() {
  if (_uptimeTickTimer) {
    clearInterval(_uptimeTickTimer);
    _uptimeTickTimer = null;
  }
}

function startUptimeTick() {
  stopUptimeTick();
  _uptimeTickTimer = setInterval(() => {
    const devId = _channelPollDevId;
    if (devId == null || !isAccordionOpen(devId)) return;
    updateLiveCell(devId, 'uptime_s');
    // Pending expiry must not depend on a successful poll (mqtt_live may be failing).
    sweepDoPending(devId);
    sweepAoPending(devId);
  }, 1000);
}

function stopChannelPoll() {
  if (_channelPollTimer) {
    clearInterval(_channelPollTimer);
    _channelPollTimer = null;
  }
  _channelPollDevId = null;
  stopUptimeTick();
}

function startChannelPoll(devId) {
  stopChannelPoll();
  if (devId == null) return;
  _channelPollDevId = devId;
  _channelPollTimer = setInterval(() => {
    if (_channelPollDevId === devId && isAccordionOpen(devId)) {
      prefetchDeviceLive(devId);
    }
  }, 1500);
  startUptimeTick();
}

function liveSpan(devId, controlName, unit) {
  const rec = _liveByDevice[devId] && _liveByDevice[devId][controlName];
  const u = liveUnitFor(devId, controlName, unit || '');
  let display;
  if (controlName === 'uptime_s') {
    const s = effectiveUptimeSec(devId);
    display = s == null ? formatLiveDisplay(controlName, rec, devId) : formatUptimeSeconds(s);
  } else {
    display = formatLiveDisplay(controlName, rec, devId);
  }
  const wrap = h('span', {'class': 'mqtt-ch-live-wrap'});
  wrap.appendChild(h('span', {
    'class': 'mqtt-ch-live' + (rec && rec.isError ? ' mqtt-ch-live-err' : rec ? ' mqtt-ch-live-ok' : ''),
    'data-live': `${devId}:${controlName}`,
    'title': 'Текущее значение с шины (MQTT)',
  }, display));
  wrap.appendChild(h('span', {
    'class': 'mqtt-ch-unit',
    'data-unit': `${devId}:${controlName}`,
    'data-unit-default': unit || '',
    hidden: !u ? '' : undefined,
  }, u));
  return wrap;
}

function ingestMonitorTopic(topic, value) {
  if (!topic.startsWith('/devices/')) return;
  const path = topic.slice('/devices/'.length);
  const boundary = path.indexOf('/controls/');
  if (boundary < 1) return;
  const topicId = path.slice(0, boundary);
  const tail = /^([^/]+)(?:\/meta\/(units|error))?$/.exec(path.slice(boundary + '/controls/'.length));
  if (!tail) return;
  // Topics carry text while configured device IDs can also be YAML integers.
  const deviceId = (_config.devices || []).find(dev => String(dev.id) === topicId)?.id ?? topicId;
  const [, name, meta] = tail;
  if (meta === 'units') {
    if (!_liveUnits[deviceId]) _liveUnits[deviceId] = Object.create(null);
    _liveUnits[deviceId][name] = String(value);
    scheduleLiveDomRefresh(deviceId);
    return;
  }
  if (meta === 'error') {
    setLiveValue(deviceId, name, value, value !== '' && value != null);
    return;
  }
  if (name === 'module_type' || name === 'connection') return;
  setLiveValue(deviceId, name, value, false);
}

function getOrCreateSysChannel(dev, item) {
  if (!dev.channels) dev.channels = {};
  if (!dev.channels.sys) dev.channels.sys = [];
  let ch = dev.channels.sys.find(c => c.key === item.key);
  if (!ch) {
    ch = {key: item.key, label: item.label, enabled: true};
    dev.channels.sys.push(ch);
  }
  return ch;
}

function buildChannelWidget(title) {
  const widget = h('div', {'class': 'widget mqtt-ch-widget'});
  widget.appendChild(h('div', {'class': 'widget-title'}, title));
  const body = h('div', {'class': 'mqtt-ch-widget-body'});
  widget.appendChild(body);
  return {widget, body};
}

function buildSysChannelGroup(dev, title, vars, lazy = false) {
  const pack = buildChannelWidget(title);
  pack.widget.classList.add('mqtt-ch-widget-sys');
  for (const item of vars) {
    const chCfg = lazy ? ((dev.channels?.sys || []).find(c => c.key === item.key) || {})
      : getOrCreateSysChannel(dev, item);
    const writable = () => {
      if (!lazy) return chCfg;
      if (!dev.channels) dev.channels = {};
      if (!dev.channels.sys) dev.channels.sys = [];
      let record = dev.channels.sys.find(c => c.key === item.key);
      if (!record) { record = {key: item.key}; dev.channels.sys.push(record); }
      return record;
    };
    const topic = topicPath(dev.id, item.key);
    pack.body.appendChild(h('div', {'class': 'mqtt-ch-row'},
      h('label', {'class': 'mqtt-ch-toggle'},
        h('input', {
          'type': 'checkbox',
          ...(lazy ? {'aria-label': uiT(item.label)} : {}),
          ...(lazy ? (chCfg.enabled !== false ? {checked: ''} : {})
            : {checked: chCfg.enabled !== false ? '' : undefined}),
          'onchange': e => {
            writable().enabled = e.target.checked;
            onPollConfigChanged(dev.id);
          },
        }),
      ),
      h('input', {
        'type': 'text',
        'class': 'mqtt-ch-label-input',
        'placeholder': lazy ? uiT(item.label) : item.label,
        'value': chCfg.label || (lazy ? uiT(item.label) : item.label),
        'oninput': e => {
          writable().label = e.target.value;
          markUnsaved();
        },
      }),
      h('span', {'class': 'topic-preview mono', 'title': topic}, item.key),
      liveSpan(dev.id, item.key, item.unit || ''),
    ));
  }
  return pack.widget;
}

function mqttChannelWidgetsRow() {
  return h('div', {'class': 'mqtt-ch-widgets dash-grid'});
}

// ── API calls ─────────────────────────────────────────────────────────────────
async function apiGet(url, signal) {
  const r = await fetch(url, { credentials: 'include', cache: 'no-store', signal });
  const offset = Date.parse(r.headers?.get?.('Date')) / 1000 - Date.now() / 1000;
  const data = await r.json().catch(() => null);
  if (data && typeof data === 'object' && Math.abs(offset) > 2) _wbClock.set(data, offset);
  if (!r.ok || !data) return null;
  if (data.error) return data;
  return data;
}

async function apiPost(url, data) {
  const r = await fetch(url, {
    method:'POST', credentials:'include',
    headers: withCsrfHeaders({'Content-Type':'application/json'}),
    body: typeof data === 'string' ? data : JSON.stringify(data),
  });
  const text = await r.text();
  let parsed = null;
  try { parsed = JSON.parse(text); } catch (_) { /* non-JSON (nginx 403 page) */ }
  if (!r.ok) {
    const err = (parsed && parsed.error) ? parsed.error : ('HTTP ' + r.status);
    return { ok: false, error: err };
  }
  return parsed || { ok: false, error: 'invalid_response' };
}

// ── External MQTT credentials (tab UI) ───────────────────────────────────────
const MQTT_PASS_MASK = '******';
let _mqttClientInfoBound = false;

async function copyTextToClipboard(text) {
  if (!text) return false;
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (_) {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.left = '-9999px';
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch (_e) { ok = false; }
    document.body.removeChild(ta);
    return ok;
  }
}

function renderMqttClientInfo(st) {
  const hostEl = document.getElementById('mqtt-ext-host');
  const portEl = document.getElementById('mqtt-ext-port');
  const userEl = document.getElementById('mqtt-ext-user');
  const passEl = document.getElementById('mqtt-ext-pass');
  const host = (st.host || '').trim() || window.location.hostname || '—';
  const port = String(st.port_external != null ? st.port_external : 1884);
  const user = (st.mqtt_user || 'mqttuser').trim();

  if (hostEl) {
    hostEl.textContent = host;
    hostEl.dataset.copyText = host === '—' ? '' : host;
  }
  if (portEl) {
    portEl.textContent = port;
    portEl.dataset.copyText = port;
  }
  if (userEl) {
    userEl.textContent = user;
    userEl.dataset.copyText = user;
  }
  if (passEl) {
    // The polled status no longer carries the password (audit 2026-11-11
    // A5-05): the cell shows the mask, and a click fetches the secret with an
    // explicit POST (resolveMqttPassword). A secret already fetched on this
    // page is kept, so a poll does not cost another request.
    passEl.dataset.revealed = '0';
    passEl.classList.remove('mqtt-secret-revealed');
    passEl.textContent = MQTT_PASS_MASK;
    passEl.title = 'Нажмите, чтобы показать и скопировать';
  }
}

async function resolveMqttPassword(passEl) {
  let secret = (passEl.dataset.secret || '').trim();
  if (secret) return secret;
  const st = await apiPost('cgi-bin/mqtt_status.cgi', { reveal: 'password' }).catch(() => null);
  if (!st || st.ok !== true) return '';
  secret = (st.mqtt_password || '').trim();
  if (secret) {
    passEl.dataset.secret = secret;
    if (passEl.dataset.revealed !== '1') {
      passEl.textContent = MQTT_PASS_MASK;
      passEl.title = 'Нажмите, чтобы показать и скопировать';
    }
  }
  return secret;
}

function bindMqttClientInfoCells() {
  if (_mqttClientInfoBound) return;
  _mqttClientInfoBound = true;

  document.addEventListener('click', async (e) => {
    const el = e.target.closest('.mqtt-copy-cell');
    if (!el) return;
    const text = el.dataset.copyText || el.textContent || '';
    if (!text || text === '—') {
      showToast('Нечего копировать', 'warn');
      return;
    }
    if (await copyTextToClipboard(text)) {
      if (el.dataset.copyToast === 'topic') showToast('Топик скопирован', 'ok');
      else showToast('Скопировано: ' + text, 'ok');
    } else {
      showToast('Не удалось скопировать', 'err');
    }
  });

  const passEl = document.getElementById('mqtt-ext-pass');
  if (passEl) {
    passEl.addEventListener('click', async () => {
      const secret = await resolveMqttPassword(passEl);
      if (!secret) {
        showToast(
          'Пароль MQTT не найден. На устройстве проверьте /etc/sa02m_mqtt.env (MQTT_PASS=…) или выполните scripts/05-mqtt.sh.',
          'warn'
        );
        return;
      }
      passEl.textContent = secret;
      passEl.dataset.revealed = '1';
      passEl.classList.add('mqtt-secret-revealed');
      if (await copyTextToClipboard(secret)) showToast('Пароль скопирован', 'ok');
      else showToast('Не удалось скопировать пароль', 'err');
    });
    passEl.addEventListener('blur', () => {
      if (passEl.dataset.revealed === '1') {
        passEl.textContent = MQTT_PASS_MASK;
        passEl.dataset.revealed = '0';
        passEl.classList.remove('mqtt-secret-revealed');
      }
    });
  }
}

// ── Broker status ─────────────────────────────────────────────────────────────
let _lastMqttBrokerStatus = null;
let _mqttStatusSeq = 0;
let _mqttBridgePending = null;
let _mqttBridgeError = '';
let _mqttBridgeErrorPrefix = '';
let _mqttBridgeNeedsStatus = false;

function mqttBridgeUiState(st) {
  if (!st || st.error) return 'unknown';
  const flag = v => v === 0 || v === 1 || v === false || v === true;
  if (!flag(st.bridge_active) || !flag(st.bridge_disabled)) return 'unknown';
  if (st.bridge_active && st.bridge_disabled) return 'unknown';
  if (st.bridge_disabled) return 'disabled';
  return st.bridge_active ? 'active' : 'inactive';
}

function applyMqttBridgeControlUI(st) {
  const pending = _mqttBridgePending ? _mqttBridgePending.action : _svcCtlPending['mqtt-bridge'];
  const state = _mqttBridgeNeedsStatus ? 'unknown' : mqttBridgeUiState(st);
  const badge = document.getElementById('mqtt-bridge-badge');
  if (badge) {
    badge.className = 'badge ' + (pending ? 'badge-unk' : state === 'active' ? 'badge-ok' : state === 'disabled' ? 'badge-err' : 'badge-unk');
    badge.textContent = uiT(pending ? (pending === 'apply' ? 'Применение настроек' : pending === 'stop' ? 'Остановка моста' : 'Запуск моста')
      : state === 'active' ? 'Мост активен' : state === 'disabled' ? 'Отключен'
        : state === 'inactive' ? 'Мост остановлен' : 'Мост —');
  }
  const button = document.getElementById('mqtt-bridge-toggle-btn');
  if (button) {
    const on = pending ? pending === 'stop' : state === 'active';
    button.disabled = !!pending || state === 'unknown';
    button.setAttribute('aria-busy', pending ? 'true' : 'false');
    button.textContent = uiT(on ? 'Остановить' : 'Запустить');
    button.className = on ? 'btn btn-sm hw-io-btn hw-io-to-off' : 'btn btn-sm hw-io-btn hw-io-to-on';
    button.title = uiT(on ? 'Остановить мост Modbus→MQTT (не запустится после перезагрузки)' : 'Запустить мост Modbus→MQTT');
  }
  const save = document.getElementById('mqtt-save-btn');
  if (save) {
    save.disabled = !!pending;
    save.setAttribute('aria-busy', pending === 'apply' ? 'true' : 'false');
    save.textContent = uiT(pending === 'apply' ? 'Применение настроек' : 'Сохранить и применить');
  }
  const hint = document.getElementById('mqtt-bridge-control-status');
  if (hint) {
    hint.textContent = _mqttBridgeError ? (_mqttBridgeErrorPrefix ? uiT(_mqttBridgeErrorPrefix) + ': ' : '') + uiT(svcCtlErrorMessage(_mqttBridgeError))
      : !pending && state === 'unknown' ? uiT('Состояние моста неизвестно') : '';
    hint.hidden = !hint.textContent;
  }
}

function applyBrokerStatusUI(st) {
  const badge = document.getElementById('mqtt-broker-badge');
  const clients = document.getElementById('mqtt-broker-clients');
  applyMqttBridgeControlUI(st);

  if (!st || st.error) {
    if (badge) {
      badge.className = 'badge badge-err';
      badge.textContent = st && st.error === 'unauthorized' ? uiT('Нет доступа') : uiT('Нет данных');
    }
    if (clients) clients.textContent = uiT('Клиентов: —');
    return;
  }

  if (badge) {
    const localKnown = st.listen_local != null;
    const extKnown = st.listen_external != null;
    const localUp = Number(st.listen_local) === 1;
    const extUp = Number(st.listen_external) === 1;
    if (st.mosquitto_active) {
      if (localKnown && extKnown && localUp && !extUp) {
        badge.className = 'badge badge-warn';
        badge.textContent = uiT('1884 не слушает');
      } else if (localKnown && extKnown && !localUp && extUp) {
        badge.className = 'badge badge-warn';
        badge.textContent = uiT('1883 не слушает');
      } else {
        badge.className = 'badge badge-ok';
        badge.textContent = uiT('Работает');
      }
    } else if (st.mosquitto_disabled) {
      badge.className = 'badge badge-err';
      badge.textContent = uiT('Отключен');
    } else {
      badge.className = 'badge badge-err';
      badge.textContent = uiT('Остановлен');
    }
  }
  if (clients) clients.textContent = uiT(`Клиентов: ${st.clients_connected}`);
  renderMqttClientInfo(st);
  bindMqttClientInfoCells();
}

async function refreshBrokerStatus(deadline) {
  const seq = ++_mqttStatusSeq;
  const tab = _mqttTabSeq;
  try {
    const {response, data} = await svcCtlFetchJson('cgi-bin/mqtt_status.cgi', {
      credentials: 'same-origin', cache: 'no-store',
    }, deadline);
    if (!response.ok || !data || data.error) throw new Error((data && data.error) || 'invalid_result');
    if (seq !== _mqttStatusSeq || tab !== _mqttTabSeq) return null;
    _lastMqttBrokerStatus = data;
    _mqttBridgeNeedsStatus = mqttBridgeUiState(data) === 'unknown';
    applyBrokerStatusUI(data);
    return data;
  } catch (error) {
    if (seq === _mqttStatusSeq && tab === _mqttTabSeq) {
      _lastMqttBrokerStatus = null;
      _mqttBridgeNeedsStatus = true;
      applyBrokerStatusUI(null);
    }
    // The command caller owns failure reporting; ordinary polling stays quiet.
    if (deadline != null) throw error;
    return null;
  }
}

window.mqttRefreshI18n = function () {
  applyBrokerStatusUI(_lastMqttBrokerStatus);
};

// ── Load config ───────────────────────────────────────────────────────────────
function paintMqttDevices() {
  renderDeviceList();
  renderAccordion();
}

// Template I/O counts need the catalog. Channel bodies are built on open;
// drop one that was built while the catalog was still missing.
function refreshTemplateBodiesAfterCatalog() {
  renderDeviceList();
  for (const dev of _config.devices || []) {
    if (!dev || dev.type !== 'template' || !_accordionBuilt.has(dev.id)) continue;
    _accordionBuilt.delete(dev.id);
    const body = document.getElementById('acc-body-' + dev.id);
    if (!body) continue;
    const wasOpen = !body.hasAttribute('hidden');
    body.innerHTML = '';
    if (wasOpen) ensureAccordionBody(dev);
  }
}

async function loadConfig() {
  // A scan from the RS-485 tab and a tab switch can share one GET. Neither
  // a late response nor returning to MQTT may discard an operator's draft.
  if (_unsaved || _mqttBridgePending) return _mqttConfigLoaded;
  if (_configRead) return _configRead;
  _configRead = readMqttConfig().finally(() => { _configRead = null; });
  return _configRead;
}

async function readMqttConfig() {
  const seq = _mqttTabSeq;
  const revision = _draftRevision;
  const data = await apiGet('cgi-bin/mqtt_config.cgi').catch(() => null);
  if (_unsaved || revision !== _draftRevision || _mqttBridgePending) return false;
  _configReadFailed = !data || !!data.error || data.ok === false || !Array.isArray(data.devices);
  if (!_configReadFailed) {
    // What the add-device modal may offer over Modbus TCP — server-owned, never
    // saved back. Absent (an older CGI, or the validator missing on the board)
    // = the modal stays RS-485 only.
    const caps = data.capabilities;
    _dtvCaps = dtvCapability(caps && caps.dtv_channels);
    _tcpCaps = (caps && Array.isArray(caps.tcp_types) && caps.tcp_types.length) ? caps : null;
    _rtuTcpTypes = (caps && Array.isArray(caps.rtu_tcp_types) && caps.rtu_tcp_types.length)
      ? caps.rtu_tcp_types.map(String) : null;
    delete data.capabilities;
    _config = data;
    for (const dev of _config.devices || []) {
      const original = dev.type === 'mr02m' ? JSON.stringify(dev) : null;
      migrateDeviceLegacyAiSensorTypes(dev);
      normalizeMr02mAiPairsAll(dev);
      if (original) _mrSnapshots.set(dev, {original, editor: JSON.stringify(dev)});
    }
    _mqttConfigLoaded = true;
    // Bus list before the template-catalog CGI. That catalog only fills
    // template I/O counts; it must not hold the table or the accordion.
    paintMqttDevices();
    if (seq !== _mqttTabSeq) return true;
    const needsCatalog = (_config.devices || []).some(d => d && d.type === 'template');
    if (needsCatalog) {
      void fetchTemplateCatalog(false).then(() => {
        if (seq !== _mqttTabSeq) return;
        refreshTemplateBodiesAfterCatalog();
      });
    }
    return true;
  }
  const msg = (data && data.error) ? data.error : 'не удалось загрузить конфигурацию (CGI недоступен)';
  showToast('Ошибка загрузки MQTT: ' + msg, 'err');
  return false;
}

// ── Device list table ─────────────────────────────────────────────────────────
function refreshMonitorFilterOptions() {
  const sel = document.getElementById('mqtt-monitor-filter');
  if (!sel) return;
  const prev = sel.value;
  sel.innerHTML = '';
  sel.appendChild(h('option', {value: ''}, '— выберите устройство —'));
  for (const dev of _config.devices || []) {
    sel.appendChild(h('option', {value: dev.id}, formatDeviceDisplayName(dev)));
  }
  if (prev && [...sel.options].some(o => o.value === prev)) sel.value = prev;
}

function renderDeviceList() {
  const tbody = document.getElementById('mqtt-device-tbody');
  if (!tbody) return;
  pruneDeviceListSelection();
  tbody.innerHTML = '';
  refreshMonitorFilterOptions();
  for (const dev of _config.devices || []) {
    const comName = (dev.transport === 'tcp' || dev.transport === 'rtu_tcp')
      ? deviceEndpointLabel(dev)
      : (dev.port || '').replace('/dev/', '');
    const topic = deviceTopicFilter(dev.id);
    const rowClass = 'is-selectable' + (_selectedDeviceIds.has(dev.id) ? ' is-selected' : '');
    const tr = h('tr', {'data-device-id': dev.id, 'class': rowClass},
      h('td', {}, deviceTypeBadge(dev.type)),
      h('td', {}, formatDeviceDisplayName(dev)),
      h('td', {'class':'mono'}, comName),
      h('td', {'class':'mono'}, String(dev.address || '—')),
      h('td', {'class': 'mqtt-io-count', title: dev.type === 'dtv' ? dtvPolicyHint(dev) : ''}, deviceIoCountText(dev)),
      h('td', {'class': 'mqtt-poll-count', title: dev.type === 'dtv' ? dtvPolicyHint(dev) : ''}, devicePollCountText(dev)),
      h('td', {},
        h('span', {
          'class': 'mono mqtt-copy-cell mqtt-device-topic',
          'data-copy-text': topic,
          'data-copy-toast': 'topic',
          'title': uiT('Нажмите, чтобы скопировать'),
        }, topic)
      ),
      h('td', {},
        h('button', {'class':'btn btn-sm', 'onclick': () => removeDevice(dev.id)}, 'Удалить')
      )
    );
    tr.addEventListener('click', (ev) => {
      if (ev.target && ev.target.closest && ev.target.closest('button, input, select, label, a')) return;
      toggleDeviceListSelection(dev.id);
      renderDeviceList();
    });
    tbody.appendChild(tr);
  }
}

function refreshDeviceListCounts(devId) {
  const dev = (_config.devices || []).find(d => d.id === devId);
  if (!dev) return;
  const tr = document.querySelector(`#mqtt-device-tbody tr[data-device-id="${CSS.escape(devId)}"]`);
  if (!tr) return;
  const ioTd = tr.querySelector('.mqtt-io-count');
  const pollTd = tr.querySelector('.mqtt-poll-count');
  if (ioTd) { ioTd.textContent = deviceIoCountText(dev); if (dev.type === 'dtv') ioTd.title = dtvPolicyHint(dev); }
  if (pollTd) { pollTd.textContent = devicePollCountText(dev); if (dev.type === 'dtv') pollTd.title = dtvPolicyHint(dev); }
}

function onPollConfigChanged(devId) {
  markUnsaved();
  refreshDeviceListCounts(devId);
}

function deviceTypeBadge(type) {
  const labels = {mr02m:'МР-02м', dtv:'ДТВ-RS-485', ce02m3:'СЭ-02м-3', led:'LED', template:'Шаблон', carel:'Carel', spodes:'Меркурий (СПОДЭС)'};
  return h('span', {'class':'badge badge-info'}, labels[type] || type);
}

function mr02mProfile(dev) {
  return MR02M_TYPES[getModuleTypeCode(dev)] || {do: 0, di: 0, ao: 0, ai: 0};
}

/** Физический канал включён, если в YAML нет записи или enabled !== false (как getOrCreateChannel). */
function mr02mPhysicalChannelEnabled(channels, kind, idx) {
  const ch = (channels?.[kind] || []).find(c => c.ch === idx);
  return ch ? ch.enabled !== false : true;
}

/** Carel controls the bridge publishes. One home: sa02m_carel.controls.CONTROLS.
 *  Names and order are pinned by opt/sa02m-carel/tests/test_controls_pin.py.
 *  `write` is the mqtt_set.cgi shape. net_enable, sys_mode and fan_exhaust are
 *  writable on the bus, but that CGI refuses them (mqtt-set-endpoint.md) —
 *  a write box would only toast bad_control. family '' falls to crst, same
 *  as controls_for(). */
const CAREL_CONTROLS = [
  {name:'unit_on',           label:'Пуск',                       units:'',   write:'switch', fam:'both'},
  {name:'unit_status',       label:'Код состояния',              units:'',   write:'',       fam:'both'},
  {name:'unit_status_text',  label:'Статус',                     units:'',   write:'',       fam:'both'},
  {name:'plant_state',       label:'Состояние установки',        units:'',   write:'',       fam:'both'},
  {name:'supply_temp',       label:'Температура притока',        units:'°C', write:'',       fam:'both'},
  {name:'return_water_temp', label:'Температура обратной воды',  units:'°C', write:'',       fam:'both'},
  {name:'room_temp',         label:'Температура помещения',      units:'°C', write:'',       fam:'crst'},
  {name:'outdoor_temp',      label:'Температура улицы',          units:'°C', write:'',       fam:'both'},
  {name:'heat_valve',        label:'Клапан нагрева',             units:'%',  write:'',       fam:'both'},
  {name:'setpoint',          label:'Уставка зима',               units:'°C', write:'temp',   fam:'both'},
  {name:'setpoint_summer',   label:'Уставка лето',               units:'°C', write:'temp',   fam:'both'},
  {name:'season',            label:'Сезон',                      units:'',   write:'',       fam:'both'},
  {name:'net_enable',        label:'Разрешение запуска по сети', units:'',   write:'',       fam:'both'},
  {name:'sys_mode',          label:'Режим работы',               units:'',   write:'',       fam:'crst'},
  {name:'fan_supply',        label:'Приточный вентилятор',       units:'%',  write:'pct',    fam:'crst'},
  {name:'fan_exhaust',       label:'Вытяжной вентилятор',        units:'%',  write:'',       fam:'crst'},
  {name:'fan_step',          label:'Ступень вентилятора',        units:'',   write:'step',   fam:'uaria'},
  {name:'pump',              label:'Насос',                      units:'',   write:'',       fam:'both'},
  {name:'alarm',             label:'Тревога',                    units:'',   write:'',       fam:'both'},
  {name:'alarm_count',       label:'Число тревог',               units:'',   write:'',       fam:'both'},
  {name:'alarm_text',        label:'Текст тревоги',              units:'',   write:'',       fam:'both'},
  {name:'alarm_reset',       label:'Сброс тревог',               units:'',   write:'',       fam:'both'},
];

function carelFamilyOf(dev) {
  return String((dev && dev.family) || '').trim().toLowerCase() === 'uaria' ? 'uaria' : 'crst';
}

function carelChannelList(dev) {
  const fam = carelFamilyOf(dev);
  return CAREL_CONTROLS.filter(c => c.fam === 'both' || c.fam === fam);
}

function templateChannelList(dev) {
  if (!dev || dev.type !== 'template') return [];
  const name = String(dev.template || '');
  const cat = (_templateCatalog || []).find(t => t && t.name === name);
  const ch = cat && Array.isArray(cat.channels) ? cat.channels : [];
  if (!ch.length) return [];
  const extra = new Set(Array.isArray(dev.wb_extra) ? dev.wb_extra : []);
  const idBytes = new TextEncoder().encode(String(dev.id)).length;
  return ch.filter(c => c && (!c.optional || extra.has(c.name)) && typeof c.name === 'string' && c.name &&
    (c.max_device_id_bytes == null || idBytes <= c.max_device_id_bytes));
}

function countChannelsEnabled(dev) {
  if (dev.type === 'carel') return carelChannelList(dev).length;
  if (dev.type === 'template') return templateChannelList(dev).length;
  if (dev.type === 'mr02m') {
    const mt = mr02mProfile(dev);
    const channels = dev.channels || {};
    let n = 0;
    for (let i = 1; i <= mt.do; i++) if (mr02mPhysicalChannelEnabled(channels, 'do', i)) n++;
    for (let i = 1; i <= mt.di; i++) if (mr02mPhysicalChannelEnabled(channels, 'di', i)) n++;
    for (let i = 1; i <= mt.ao; i++) if (mr02mPhysicalChannelEnabled(channels, 'ao', i)) n++;
    for (let i = 1; i <= mt.ai; i++) if (mr02mPhysicalChannelEnabled(channels, 'ai', i)) n++;
    return n;
  }
  if (dev.type === 'dtv') return !_dtvCaps || dtvAutomatic(dev) ? null
    : dtvSelectedSensors(dev).length + _dtvCaps.always_polled_keys.length;
  if (dev.type === 'ce02m3') return CE02M3_CHANNELS.filter(ch => ceChannelEnabled(dev, ch)).length;
  return 0;
}

function countChannelsTotal(dev) {
  if (dev.type === 'carel') return carelChannelList(dev).length;
  if (dev.type === 'template') return templateChannelList(dev).length;
  if (dev.type === 'mr02m') {
    const mt = mr02mProfile(dev);
    return mt.do + mt.di + mt.ao + mt.ai;
  }
  if (dev.type === 'dtv') return _dtvCaps ? _dtvCaps.sensor_keys.length + _dtvCaps.always_polled_keys.length : null;
  if (dev.type === 'ce02m3') return CE02M3_CHANNELS.length;
  return 0;
}

function sysVarsForDevice(dev) {
  if (dev.type === 'mr02m') return MR02M_SYS_VARS;
  if (dev.type === 'dtv') return DTV_SYS_VARS;
  if (dev.type === 'ce02m3') return CE02M3_SYS_VARS;
  return [];
}

/** Системный канал включён для опроса (enabled !== false, как в modbus_mqtt_bridge._sys_enabled). */
function sysChannelPollEnabled(dev, key) {
  const sys = dev.channels?.sys;
  if (!sys || !Array.isArray(sys)) return true;
  const ch = sys.find(c => c.key === key);
  return ch ? ch.enabled !== false : true;
}

function countSysPollEnabled(dev) {
  let n = 0;
  for (const item of sysVarsForDevice(dev)) {
    if (sysChannelPollEnabled(dev, item.key)) n++;
  }
  return n;
}

/** Число MQTT-контролов с активным опросом: системные + физические I/O / датчики. */
function countPollEnabled(dev) {
  let n = countSysPollEnabled(dev);
  if (dev.type === 'mr02m' || dev.type === 'ce02m3') {
    n += countChannelsEnabled(dev);
  } else if (dev.type === 'dtv') {
    const count = countChannelsEnabled(dev);
    if (count == null) return null;
    n += count;
  } else if (dev.type === 'template') {
    n += templateChannelList(dev).length;
  } else if (dev.type === 'carel') {
    n += carelChannelList(dev).length;
  }
  return n;
}

// ── Accordion ─────────────────────────────────────────────────────────────────
function renderAccordion() {
  const container = document.getElementById('mqtt-accordion');
  if (!container) return;
  stopChannelPoll();
  _accordionBuilt.clear();
  container.innerHTML = '';
  for (const dev of _config.devices || []) {
    container.appendChild(buildDeviceSection(dev));
  }
}

// Shared with the Devices widget and Home picker. Match the actual output
// contracts of wb_profile.output_word; e.g. channel_1 can be a bit or a level.
const WB_MR = /^wb-mr(?:3|6c|6cu|6cv3|wm2|m2-mini)$/;
const WB_LED = /^wb-led(?:-fw-3\.8)?$/;
const WB_MDM = /^wb-mdm3(?:-fw-2\.12)?$/;
const WB_MAO = /^wb-mao4(?:-20ma)?(?:-fw-2\.9)?$/;
const WB_OUTPUT_FAMILIES = [WB_MR, WB_LED, WB_MDM, WB_MAO];

function wbOutput(template, ch) {
  if (!ch) return null;
  const name = ch.name || ch.tag;
  if (typeof name !== 'string' || typeof template !== 'string') return null;
  const type = ch.wb_type || ch.type;
  const current = template.startsWith('wb-mao4-20ma');
  const led = /^(?:channel_[1-4]|channels_(?:1_2|3_4|1_2_3_4)|cct1|cct2|cct1_cct2|rgb_strip)$/;
  const scale = ch.scale ?? 1;
  if (template === 'wb-led' && /^cct1_cct2(?:_brightness)?$/.test(name)) return null;
  if (type === 'switch' && scale === 1 && (!ch.reg_type || ch.reg_type === 'coil') &&
      ((WB_MR.test(template) && (template === 'wb-mr3' ? /^relay_[1-3]$/ :
        template.startsWith('wb-mr6') ? /^relay_[1-6]$/ : /^relay_[12]$/).test(name)) ||
       (WB_MDM.test(template) && /^relay_[1-3]$/.test(name)) ||
       (WB_LED.test(template) && led.test(name)) ||
       (WB_MAO.test(template) && (current ? /^channel_[1-4]$/ : /^channel_[1-4]_switch$/).test(name))))
    return {type, step: 1, min: 0, max: 1};
  const unit = ch.units || ch.unit;
  if (type === 'range' && scale === (current ? 0.1 : 1) && (!unit || unit === '%') &&
      ch.min === 0 && ch.max === 100 && (!ch.reg_type || ch.reg_type === 'holding') &&
      ((WB_LED.test(template) && name.endsWith('_brightness') && led.test(name.slice(0, -'_brightness'.length))) ||
       (WB_MDM.test(template) && /^channel_[1-3]$/.test(name)) ||
       (WB_MAO.test(template) && (current ? /^channel_[1-4]_level$/ : /^channel_[1-4]_dimming_level$/).test(name))))
    return {type, step: scale, min: 0, max: 100};
  return null;
}

function wbValueOk(spec, value) {
  if (!spec || typeof value !== 'string') return false;
  if (spec.type === 'switch') return /^[01]$/.test(value);
  return /^\d{1,3}(?:\.\d)?$/.test(value) && Number(value) <= spec.max &&
    (spec.step === 0.1 || Number.isInteger(Number(value)));
}
window.sa02mWbOutputs = Object.freeze({spec: wbOutput, valid: wbValueOk});

function wbCurrentChannel(dev, name, data = _wbSamples.get(dev)) {
  const rec = _liveByDevice[dev.id]?.[name];
  const loc = data?.poll_location;
  const port = String(dev.port || '').replace(/^\/dev\//, '').replace(/^RS-485-([0-4])$/, (_, n) => 'COM' + (+n + 1));
  const age = Math.max(Date.now() / 1000 + (_wbClock.get(data) || 0), Number(data?.ts) || 0) - data?.observed_at;
  if (_unsaved || _configReadFailed || _mqttBridgePending || dev.identity_error || dev.enabled === false ||
      !loc || loc.addr !== dev.address || (dev.host ? loc.host !== dev.host : !port || loc.com !== port) ||
      data.ok !== true || data.source !== 'cache' || data.online === false || String(data.device) !== String(dev.id) ||
      !Number.isFinite(data.observed_at) || !(age >= -1 && age <= 30) || !data.errors ||
      data.errors.serial || data.errors[name] || data.controls?.serial !== String(dev.wb_serial) ||
      !rec || rec.isError || rec.value !== data.controls[name]) return false;
  const channels = (_templateCatalog || []).find(item => item.name === dev.template)?.channels || [];
  const ch = channels.find(item => item.name === name);
  if (ch?.web_write !== true || ch.readonly !== false || !wbValueOk(wbOutput(dev.template, ch), rec.value)) return false;
  return !channels.some(other => other !== ch && other.address === ch.address && other.reg_type === ch.reg_type &&
    ch.address != null && data.controls[other.name] != null && !data.errors[other.name]);
}

async function writeWbControl(dev, name, value) {
  if (_wbWriteChecks.has(dev)) return;
  _wbWriteChecks.add(dev);
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 4500);
  try {
    // Re-read both authorities on the gesture. This also protects older
    // manually named devices whose MQTT ID did not include the serial.
    const [cfg, live] = await Promise.all([
      apiGet('cgi-bin/mqtt_config.cgi', controller.signal),
      apiGet('cgi-bin/mqtt_live.cgi?device=' + encodeURIComponent(dev.id), controller.signal),
    ]);
    const peers = Array.isArray(cfg?.devices) ? cfg.devices.filter(item =>
      String(item.id) === String(dev.id) || Number(item.wb_serial) === dev.wb_serial ||
      (item.address === dev.address && (dev.host ? item.host === dev.host &&
        (item.tcp_port ?? 4001) === (dev.tcp_port ?? 4001) : item.port === dev.port))) : [];
    if (!cfg || cfg.error || cfg.ok === false || !_config.devices.includes(dev) || !isAccordionOpen(dev.id) ||
        peers.length !== 1 || ['id', 'type', 'template', 'wb_serial', 'transport', 'address',
          'port', 'host', 'tcp_port', 'baudrate', 'stopbits'].some(key => peers[0][key] !== dev[key]) ||
        peers[0].enabled === false || peers[0].identity_error || !wbCurrentChannel(dev, name, live)) {
      showToast(uiT('Идентификация не подтверждена'), 'err');
      return;
    }
    writeTemplateControl(dev, name, String(Number(value)));
  } catch (error) {
    showToast(uiT('Ошибка чтения или записи'), 'err');
  } finally {
    clearTimeout(timer);
    _wbWriteChecks.delete(dev);
  }
}

function writeTemplateControl(dev, ctrl, raw) {
  const value = String(raw == null ? '' : raw).trim();
  if (value === '' || !Number.isFinite(Number(value))) return;
  fetch('cgi-bin/mqtt_set.cgi', {
    method: 'POST',
    headers: withCsrfHeaders({'Content-Type': 'application/x-www-form-urlencoded'}),
    body: 'device=' + encodeURIComponent(dev.id)
      + '&control=' + encodeURIComponent(ctrl)
      + '&value=' + encodeURIComponent(value),
    credentials: 'same-origin',
  })
    .then(r => r.json())
    .then(j => {
      if (j && j.ok) return;
      showToast('Ошибка: ' + ((j && j.error) || 'unknown'), 'err');
    })
    .catch(() => showToast('Нет связи с сервером', 'err'));
}

/* The bridge clamps a fan_supply write up to this floor (bridge_carel.py
   _wb_fan), so below it the box would write a value the user did not type.
   Copy of sa02m_carel.carel_ahu.FAN_PCT_MIN, pinned by js-unit-carel-card-ladder. */
const CAREL_FAN_PCT_MIN = 20;

/** Payload for mqtt_set.cgi. '' = empty field (no write). null = refuse. */
function carelWritePayload(dev, ch, raw) {
  const text = String(raw == null ? '' : raw).trim().replace(',', '.');
  if (text === '') return '';
  const n = Number(text);
  if (!Number.isFinite(n)) return null;
  if (ch.write === 'temp') {
    const max = carelFamilyOf(dev) === 'uaria' ? 50 : 99;
    const one = Math.round(n * 10) / 10;
    if (one < 0 || one > max) return null;
    const s = one.toFixed(1);
    return s.endsWith('.0') ? s.slice(0, -2) : s;
  }
  if (ch.write === 'pct') {
    const v = Math.round(n);
    if (v < CAREL_FAN_PCT_MIN || v > 100) return null;
    return String(v);
  }
  if (ch.write === 'step') {
    const v = Math.round(n);
    if (v < 1 || v > 10) return null;
    return String(v);
  }
  return null;
}

function carelNumberInput(dev, ch) {
  const limits = ch.write === 'temp'
    ? {min: '0', max: carelFamilyOf(dev) === 'uaria' ? '50' : '99', step: '0.5'}
    : ch.write === 'pct'
      ? {min: String(CAREL_FAN_PCT_MIN), max: '100', step: '1'}
      : {min: '1', max: '10', step: '1'};
  return h('input', {
    'type': 'number',
    'class': 'mqtt-ao-input',
    'min': limits.min,
    'max': limits.max,
    'step': limits.step,
    'title': 'Записать (Enter)',
    'onkeydown': e => {
      if (e.key !== 'Enter') return;
      e.preventDefault();
      const payload = carelWritePayload(dev, ch, e.target.value);
      if (payload == null) {
        showToast('Некорректное значение', 'warn');
        return;
      }
      if (payload === '') return;
      writeTemplateControl(dev, ch.name, payload);
      if (e.target && typeof e.target.blur === 'function') e.target.blur();
    },
  });
}

function buildCarelChannels(dev, container) {
  const channels = carelChannelList(dev);
  const row = mqttChannelWidgetsRow();
  container.appendChild(row);
  const pack = buildChannelWidget(carelFamilyOf(dev) === 'uaria' ? 'uAria' : 'c.pCOmini');
  for (const ch of channels) {
    const topic = topicPath(dev.id, ch.name);
    const line = h('div', {'class': 'mqtt-ch-row'},
      h('span', {'class': 'mqtt-ch-name', 'title': ch.label}, ch.label),
      h('span', {'class': 'topic-preview mono', 'title': topic}, ch.name),
      liveSpan(dev.id, ch.name, ch.units || ''),
    );
    if (ch.write === 'switch') line.appendChild(buildDoToggleBtn(dev, ch.name, true));
    else if (ch.write) line.appendChild(carelNumberInput(dev, ch));
    pack.body.appendChild(line);
  }
  row.appendChild(pack.widget);
}

function wbRegisterLabel(ch, dev, cat) {
  const address = ch.address == null ? '' : String(ch.address + (Number(dev.wb_slot || 1) - 1) * (cat.wb_slot_stride || 0));
  return [address && (ch.reg_type + ' ' + address), ch.format, ch.units, ch.fw && ('FW ≥ ' + ch.fw),
    ch.condition].filter(Boolean).join(' · ');
}

function wbOptions(dev, cat, body) {
  const extra = new Set(Array.isArray(dev.wb_extra) ? dev.wb_extra : []);
  const fields = cat.parameters || [];
  const optional = cat.channels.filter(c => c.optional);
  if (!optional.length && !fields.length) return;
  const desc = h('details', {'class': 'mqtt-wb-options'}, h('summary', {},
    uiT('Дополнительные каналы и параметры') + ' (' + optional.length + ' / ' + fields.length + ')'));
  desc.addEventListener('toggle', () => {
    if (!desc.open || desc.querySelector('input')) return;
    const search = h('input', {type:'search', placeholder:uiT('Поиск по названию или регистру')});
    const list = h('div', {'class':'mqtt-wb-list'});
    desc.append(search, list);
    function render() {
      list.replaceChildren();
      const q = search.value.trim().toLowerCase();
      for (const ch of [...optional, ...fields]) {
        const label = ch.title + ' · ' + (ch.name || ch.id);
        const info = wbRegisterLabel(ch, dev, cat);
        if (q && !(label + ' ' + info).toLowerCase().includes(q)) continue;
        const line = h('label', {}, label, h('small', {}, info));
        if (ch.optional) {
          const input = h('input', {type:'checkbox', onchange: () => {
            if (input.checked) extra.add(ch.name); else extra.delete(ch.name);
            dev.wb_extra = [...extra];
            markUnsaved();
            renderDeviceList();
          }});
          input.checked = extra.has(ch.name);
          line.prepend(input);
        } else if (ch.virtual && Array.isArray(ch.enum)) {
          const select = h('select', {'aria-label': ch.title}, h('option', {value:''}, '—'));
          for (const v of ch.enum) select.appendChild(h('option', {value:v}, String(v)));
          select.value = String(dev.wb_virtual?.[ch.id] ?? '');
          select.onchange = () => {
            dev.wb_virtual = {...dev.wb_virtual};
            if (select.value) dev.wb_virtual[ch.id] = Number(select.value);
            else delete dev.wb_virtual[ch.id];
            markUnsaved();
          };
          line.append(select);
        }
        list.appendChild(line);
      }
    }
    search.oninput = render;
    render();
  });
  desc.addEventListener('toggle', () => {
    if (!desc.open && desc.querySelector('input')) refreshTemplateBodiesAfterCatalog();
  });
  body.appendChild(desc);
}

function buildTemplateChannels(dev, container) {
  const channels = templateChannelList(dev);
  const row = mqttChannelWidgetsRow();
  container.appendChild(row);
  const cat = (_templateCatalog || []).find(t => t && t.name === String(dev.template || ''));
  const pack = buildChannelWidget(templateCaption(dev.template, cat && cat.title) || uiT('Каналы шаблона'));
  row.appendChild(pack.widget);
  if (cat && cat.lazy) {
    pack.body.appendChild(h('div', {'class':'muted'}, uiT('Загрузка каналов…')));
    void loadTemplateDetails(cat).then(ok => {
      if (ok) refreshTemplateBodiesAfterCatalog();
      else pack.body.replaceChildren(h('button', {type:'button', 'class':'btn btn-sm',
        onclick: refreshTemplateBodiesAfterCatalog}, uiT('Повторить')));
    });
    return;
  }
  if (cat && cat.wb) wbOptions(dev, cat, pack.body);
  const localRtu = !dev.transport || dev.transport === 'rtu';
  // mqtt_set.cgi permits writes only to a flat ASCII device ID (up to 64 characters).
  const canWriteDevice = /^[a-zA-Z0-9._-]{1,64}$/.test(String(dev.id));
  const eligible = new Set(channels.filter(ch => ch.fast_eligible === true).map(ch => ch.name));
  // Old selections can outlive a replaced or temporarily unavailable template.
  if (localRtu && Array.isArray(dev.fmb_event_channels) &&
      dev.fmb_event_channels.some(name => !eligible.has(name))) {
    pack.body.appendChild(h('button', {type: 'button', 'class': 'btn btn-sm', onclick: () => {
      dev.fmb_event_channels = [];
      dev.fast_modbus = false;
      markUnsaved();
      refreshTemplateBodiesAfterCatalog();
    }}, uiT('Снять все подписки Fast Modbus')));
  }
  if (!channels.length) {
    pack.body.appendChild(h('div', {'class': 'muted'}, uiT(cat ? 'Шаблон без каналов' : 'Каналы шаблона недоступны')));
    if (!cat) pack.body.appendChild(h('button', {
      type: 'button', 'class': 'btn btn-sm',
      onclick: async () => { await fetchTemplateCatalog(true); refreshTemplateBodiesAfterCatalog(); },
    }, uiT('Повторить')));
    return;
  }
  for (const ch of channels) {
    const name = ch.name;
    const canSelectEvents = localRtu && eligible.has(name);
    // The MTD scan fingerprint also supports event selection on serial.
    if (name === 'device_status' && dev.template === 'mtdx62-mb' && !canSelectEvents) continue;
    const topic = topicPath(dev.id, name);
    const line = h('div', {'class': 'mqtt-ch-row'},
      h('input', {
        'type': 'text',
        'class': 'mqtt-ch-label-input',
        'value': ch.title || name,
        'readonly': '',
        'tabindex': '-1',
      }),
      h('span', {'class': 'topic-preview mono', 'title': topic}, name),
      liveSpan(dev.id, name, ch.units || ''),
    );
    if (cat && cat.wb) {
      const info = wbRegisterLabel(ch, dev, cat);
      line.title = info;
      line.querySelector('input').title = (ch.title || name) + ' · ' + info;
      // All WB writes need a fresh, serial-bound channel. Even an apparently
      // unconditional MAO4 channel disappears in custom-scale mode 100.
      if (ch.condition || ch.fw || ch.web_write || WB_MAO.test(dev.template)) line.setAttribute('data-wb-conditional', '');
    }
    if (canSelectEvents) {
      const label = uiT('Fast Modbus');
      const input = h('input', {type: 'checkbox', 'aria-label': label + ' — ' + name,
        onchange: e => {
          const selected = new Set(dev.fast_modbus !== false && Array.isArray(dev.fmb_event_channels)
            ? dev.fmb_event_channels.filter(n => eligible.has(n)) : []);
          if (e.target.checked) selected.add(name); else selected.delete(name);
          dev.fmb_event_channels = [...selected];
          dev.fast_modbus = selected.size > 0;
          markUnsaved();
        },
      });
      input.checked = dev.fast_modbus !== false && Array.isArray(dev.fmb_event_channels)
        && dev.fmb_event_channels.includes(name);
      line.appendChild(h('label', {'class': 'mqtt-ch-toggle'}, input, label));
    }
    const spec = cat.wb && wbOutput(dev.template, ch);
    if (canWriteDevice && ch.web_write === true && (!cat.wb || (spec && ch.readonly === false &&
        Number.isInteger(dev.wb_serial) && dev.wb_serial > 0 && dev.wb_serial < 0xffffffff &&
        ['rtu', 'rtu_tcp'].includes(dev.transport || 'rtu')))) {
      line.appendChild(h('input', {
        'type': 'number',
        'class': 'mqtt-ao-input',
        'step': spec ? spec.step : 'any',
        'disabled': spec && !wbCurrentChannel(dev, name) ? '' : null,
        'min': spec ? spec.min : null,
        'max': spec ? spec.max : null,
        'title': uiT('Записать (Enter)'),
        'onkeydown': e => {
          if (e.key !== 'Enter') return;
          e.preventDefault();
          if (!e.target.checkValidity()) { e.target.reportValidity(); return; }
          if (spec && (!e.isTrusted || e.repeat || !wbCurrentChannel(dev, name) ||
              !wbValueOk(spec, e.target.value))) return;
          if (spec) void writeWbControl(dev, name, e.target.value);
          else writeTemplateControl(dev, name, e.target.value);
          if (e.target && typeof e.target.blur === 'function') e.target.blur();
        },
      }));
    }
    pack.body.appendChild(line);
  }
}

function buildDeviceChannels(dev, container) {
  if (dev.type === 'mr02m') buildMR02mChannels(dev, container);
  else if (dev.type === 'dtv') buildDTVChannels(dev, container);
  else if (dev.type === 'ce02m3') buildCE02M3Channels(dev, container);
  else if (dev.type === 'template') buildTemplateChannels(dev, container);
  else if (dev.type === 'carel') buildCarelChannels(dev, container);
}

function ensureAccordionBody(dev) {
  if (_accordionBuilt.has(dev.id)) return;
  const body = document.getElementById(`acc-body-${dev.id}`);
  if (!body) return;
  body.innerHTML = '';
  const snapshot = _mrSnapshots.get(dev);
  const pristine = snapshot && snapshot.editor === JSON.stringify(dev);
  buildDeviceChannels(dev, body);
  if (pristine) snapshot.editor = JSON.stringify(dev);
  _accordionBuilt.add(dev.id);
}

function buildDeviceSection(dev) {
  const title = formatDeviceDisplayName(dev);
  const body = h('div', {
    'class': 'mqtt-accordion-body',
    'id': `acc-body-${dev.id}`,
    'hidden': '',
    'data-device-id': dev.id,
  });
  const header = h('div', {'class':'mqtt-accordion-header', 'onclick': () => toggleAccordion(dev.id)},
    h('span', {'class':'mqtt-accordion-arrow', 'id': `acc-arrow-${dev.id}`}, '+'),
    h('span', {}, title)
  );
  return h('div', {'class':'mqtt-accordion-section'}, header, body);
}

function toggleAccordion(id) {
  const body = document.getElementById(`acc-body-${id}`);
  const arrow = document.getElementById(`acc-arrow-${id}`);
  if (!body) return;
  const opening = body.hasAttribute('hidden');
  if (opening) {
    document.querySelectorAll('.mqtt-accordion-body').forEach(el => {
      if (el.id !== `acc-body-${id}`) el.setAttribute('hidden', '');
    });
    document.querySelectorAll('.mqtt-accordion-arrow').forEach(el => {
      if (el.id !== `acc-arrow-${id}`) el.textContent = '+';
    });
    body.removeAttribute('hidden');
    if (arrow) arrow.textContent = '-';
    const dev = (_config.devices || []).find(d => d.id === id);
    if (dev) void openDeviceChannels(dev);
    return;
  }
  body.setAttribute('hidden', '');
  if (arrow) arrow.textContent = '+';
  if (_channelPollDevId === id) stopChannelPoll();
}

async function openDeviceChannels(dev) {
  const devId = dev.id;
  const body = document.getElementById(`acc-body-${devId}`);
  if (body) body.classList.add('mqtt-ch-loading');
  ensureAccordionBody(dev);
  await prefetchDeviceLive(devId);
  if (body) body.classList.remove('mqtt-ch-loading');
  if (isAccordionOpen(devId)) startChannelPoll(devId);
}

function appendMr02mDoGroup(dev, channels, count) {
  const pack = buildChannelWidget('DO — дискретные выходы');
  for (let i = 1; i <= count; i++) {
    const chCfg = getOrCreateChannel(channels, 'do', i);
    const ctrl = `do_${i}`;
    const row = buildChannelRow(chCfg, topicPath(dev.id, ctrl), 'do', i, dev, ctrl, '');
    row.appendChild(buildDoToggleBtn(dev, ctrl, chCfg.enabled !== false));
    const cb = row.querySelector('.mqtt-ch-toggle input[type=checkbox]');
    if (cb) cb.addEventListener('change', e => setDoToggleChannelEnabled(dev.id, ctrl, e.target.checked));
    pack.body.appendChild(row);
  }
  return pack.widget;
}

function syncMr02mDiCounterFlagsFromDom(dev) {
  if (dev.type !== 'mr02m') return;
  const body = document.getElementById(`acc-body-${dev.id}`);
  if (!body) return;
  ensureMr02mChannels(dev);
  body.querySelectorAll('.mqtt-ch-row[data-di-ch]').forEach(row => {
    const ch = Number(row.getAttribute('data-di-ch'));
    if (!ch) return;
    const cb = row.querySelector('.mqtt-counter-label input[type=checkbox]');
    if (!cb) return;
    getOrCreateChannel(dev.channels, 'di', ch).counter = cb.checked;
  });
}

function appendMr02mDiGroup(dev, channels, count) {
  const pack = buildChannelWidget('DI — дискретные входы');
  for (let i = 1; i <= count; i++) {
    const chCfg = getOrCreateChannel(channels, 'di', i);
    const row = buildChannelRow(chCfg, topicPath(dev.id, `di_${i}`), 'di', i, dev, `di_${i}`, '');
    row.setAttribute('data-di-ch', String(i));
    const countCtrl = `di_${i}_count`;
    const countLive = liveSpan(dev.id, countCtrl, '');
    row.appendChild(h('label', {'class': 'mqtt-counter-label'},
      h('input', {'type': 'checkbox', checked: chCfg.counter !== false ? '' : undefined,
        'onchange': e => {
          chCfg.counter = e.target.checked;
          updateLiveCell(dev.id, countCtrl);
          markUnsaved();
        }}),
      ' счётчик',
    ));
    row.appendChild(countLive);
    pack.body.appendChild(row);
  }
  return pack.widget;
}

function appendMr02mAoGroup(dev, channels, count) {
  const pack = buildChannelWidget(mrAoIsDimmer(dev) ? 'AO — управление диммерами' : 'AO — аналоговые выходы');
  if (mrAoIsDimmer(dev)) pack.body.appendChild(h('div', {'class': 'flasher-config-note'}, 'Заданная яркость, не измерение напряжения нагрузки. Включение выхода задаётся отдельно через DO.'));
  for (let i = 1; i <= count; i++) {
    const chCfg = getOrCreateChannel(channels, 'ao', i);
    const ctrl = `ao_${i}`;
    const row = buildChannelRow(chCfg, topicPath(dev.id, ctrl), 'ao', i, dev, ctrl, mrAoIsDimmer(dev) ? '%' : 'В');
    row.appendChild(buildAoSetpointInput(dev, ctrl, chCfg.enabled !== false));
    const cb = row.querySelector('.mqtt-ch-toggle input[type=checkbox]');
    if (cb) cb.addEventListener('change', e => setAoInputChannelEnabled(dev.id, ctrl, e.target.checked));
    pack.body.appendChild(row);
  }
  return pack.widget;
}

/** Static AI row sizes (type "Выключен" one-line). Survives stale main.css cache. */
function ensureAiRowLayoutStyles() {
  if (document.getElementById('mqtt-ai-row-layout-css')) return;
  const style = document.createElement('style');
  style.id = 'mqtt-ai-row-layout-css';
  style.textContent = [
    '.mqtt-ch-row[data-ai-ch],.mqtt-ch-row-ai{flex-wrap:nowrap!important;min-width:0}',
    '.mqtt-ch-row[data-ai-ch] .mqtt-ch-label-input,.mqtt-ch-row-ai .mqtt-ch-label-input{',
    'flex:0 0 7.5rem!important;width:7.5rem!important;min-width:7.5rem!important;max-width:7.5rem!important;box-sizing:border-box}',
    '.mqtt-ch-row[data-ai-ch] .topic-preview,.mqtt-ch-row-ai .topic-preview{',
    'flex:0 0 auto;max-width:2.75rem;overflow:hidden;text-overflow:ellipsis}',
    '.mqtt-ch-row[data-ai-ch] .mqtt-select-small,.mqtt-ch-row[data-ai-ch] .mqtt-ai-type-select,',
    '.mqtt-ch-row-ai .mqtt-select-small,.mqtt-ch-row-ai .mqtt-ai-type-select{',
    'flex:0 0 14.5rem!important;width:14.5rem!important;min-width:14.5rem!important;max-width:14.5rem!important;',
    'box-sizing:border-box;field-sizing:fixed;overflow:hidden;text-overflow:ellipsis}',
    '.mqtt-ch-row[data-ai-ch] .mqtt-ch-live,.mqtt-ch-row-ai .mqtt-ch-live{',
    'width:3.5rem!important;min-width:3.5rem!important;max-width:3.5rem!important}',
    '.mqtt-ch-row[data-ai-ch] .mqtt-ch-live-wrap,.mqtt-ch-row-ai .mqtt-ch-live-wrap{',
    'margin-left:auto;flex:0 0 auto;flex-shrink:0}',
  ].join('');
  document.head.appendChild(style);
}

/** Сразу на модуль: mqtt_set.cgi → ai_type_N → мост пишет holding. Без «Сохранить». */
function applyAiSensorType(dev, ch, code) {
  const mt = getModuleTypeCode(dev);
  const targets = [ch];
  if (!mr02mAiIsNLeg(mt, ch) && mr02mAiMirrorTypeToN(code) && mr02mAiIsNLeg(mt, ch + 1)) {
    targets.push(ch + 1);
  }
  const fail = (j) => {
    for (const t of targets) {
      aiTypeDropPending(dev.id, t);
    }
    refreshAiTypeSelects(dev);
    if (j && j.error === 'unauthorized') showToast('Нет доступа', 'err');
    else if (j && j.error === 'publish_failed') showToast('Брокер MQTT недоступен', 'err');
    else if (j) showToast('Ошибка: ' + (j.error || 'unknown'), 'err');
    else showToast('Нет связи с сервером', 'err');
  };
  fetch('cgi-bin/mqtt_set.cgi', {
    method: 'POST',
    headers: withCsrfHeaders({'Content-Type': 'application/x-www-form-urlencoded'}),
    body: `device=${encodeURIComponent(dev.id)}&control=${encodeURIComponent('ai_type_' + ch)}&value=${code}`,
    credentials: 'same-origin',
  })
    .then(r => r.json())
    .then(j => {
      if (j && j.ok) showToast('Запрос типа датчика отправлен в MQTT');
      else fail(j);
    })
    .catch(() => fail(null));
}

function appendMr02mAiGroup(dev, channels, mtCode, count) {
  ensureAiRowLayoutStyles();
  const pack = buildChannelWidget('AI — аналоговые входы');
  for (let i = 1; i <= count; i++) {
    const chCfg = getOrCreateChannel(channels, 'ai', i);
    const ctrl = `ai_${i}`;
    const effType = mr02mAiEffectiveSensorType(dev, i, channels);
    const row = buildChannelRow(
      chCfg, topicPath(dev.id, ctrl), 'ai', i, dev, ctrl, '', {skipLive: true});
    row.classList.add('mqtt-ch-row-ai');
    row.setAttribute('data-ai-ch', String(i));
    const sel = h('select', {'class': 'mqtt-select-small mqtt-ai-type-select',
      'onfocus': () => aiTypeEditGuardAdd(dev.id, i),
      'onblur': () => aiTypeEditGuardReleaseLater(dev.id, i),
      'onchange': e => {
        const code = Number(e.target.value);
        if (!Number.isFinite(code)) return;
        const opts = {confirmMs: _AI_TYPE_CONFIRM_MS};
        aiTypeSetPending(dev.id, i, code, opts);
        if (!mr02mAiIsNLeg(mtCode, i) && mr02mAiMirrorTypeToN(code) &&
            mr02mAiIsNLeg(mtCode, i + 1)) aiTypeSetPending(dev.id, i + 1, code, opts);
        refreshAiTypeSelects(dev);
        applyAiSensorType(dev, i, code);
      }});
    const nMirror = mr02mAiNMirrorActive(dev, i, channels, mtCode);
    sel.disabled = chCfg.enabled === false;
    row.querySelector('.mqtt-ch-toggle input').addEventListener('change', () => refreshAiTypeSelects(dev));
    if (nMirror) {
      sel.disabled = true;
      sel.title = 'Тип наследуется с P-канала (ТХА / 3-проводный RTD)';
    }
    for (const s of AI_SENSOR_LABELS) {
      const opt = h('option', {'value': String(s.code)}, s.label);
      if (s.code === effType) opt.selected = true;
      sel.appendChild(opt);
    }
    row.appendChild(sel);
    row.appendChild(liveSpan(dev.id, ctrl, aiUnitsForCode(effType)));
    pack.body.appendChild(row);
  }
  return pack.widget;
}

function ensureMr02mChannels(dev) {
  if (dev.type !== 'mr02m') return;
  const mt = mr02mProfile(dev);
  const channels = dev.channels || (dev.channels = {});
  for (let i = 1; i <= mt.do; i++) getOrCreateChannel(channels, 'do', i);
  for (let i = 1; i <= mt.di; i++) getOrCreateChannel(channels, 'di', i);
  for (let i = 1; i <= mt.ao; i++) getOrCreateChannel(channels, 'ao', i);
  for (let i = 1; i <= mt.ai; i++) getOrCreateChannel(channels, 'ai', i);
}

function buildMrCounters(dev, mt) {
  const rows = h('div', {'class': 'mqtt-ch-widget-body'});
  const group = h('details', {'class': 'widget mqtt-ch-widget', 'data-mr-counters': ''},
    h('summary', {}, uiT('Счётчики выходов и сигналы входов')), rows);
  const labels = {count: 'включения', freq: 'частота', short: 'короткие нажатия',
    long: 'длинные нажатия', double: 'двойные нажатия', shortlong: 'короткое и длинное нажатия'};
  function refresh() {
    if (!group.open) return;
    const keys = [];
    for (const kind of ['do', 'di']) {
      for (let i = 1; i <= mt[kind]; i++) {
        if (!mr02mPhysicalChannelEnabled(dev.channels, kind, i)) continue;
        const suffixes = kind === 'do' ? ['count'] : ['freq', 'short', 'long', 'double', 'shortlong'];
        for (const suffix of suffixes) {
          const key = `${kind}_${i}_${suffix}`;
          const rec = _liveByDevice[dev.id]?.[key];
          if (rec && rec.value !== '') keys.push(key);
        }
      }
    }
    // Live values update in place. Rebuild only on first open or a mode change.
    const signature = keys.join(',');
    if (rows.dataset.keys === signature) return;
    rows.dataset.keys = signature;
    rows.replaceChildren();
    if (!keys.length) rows.appendChild(h('p', {'class': 'field-hint'}, uiT('Нет показаний')));
    for (const key of keys) {
      const [kind, i, suffix] = key.split('_');
      rows.appendChild(h('div', {'class': 'mqtt-ch-row'},
        h('span', {'class': 'mqtt-ch-name'}, `${kind.toUpperCase()}${i} · ${uiT(labels[suffix])}`),
        h('span', {'class': 'topic-preview mono', title: topicPath(dev.id, key)}, key),
        liveSpan(dev.id, key, suffix === 'freq' ? 'Hz' : '')));
    }
  }
  group.addEventListener('toggle', refresh);
  group.addEventListener('mr-refresh', refresh);
  return group;
}

function buildMR02mChannels(dev, container) {
  ensureMr02mChannels(dev);
  const channels = dev.channels || {};
  const mtCode = getModuleTypeCode(dev);
  const mt = MR02M_TYPES[mtCode] || {do:6, di:8, ao:0, ai:0};

  const row = mqttChannelWidgetsRow();
  container.appendChild(row);

  row.appendChild(buildSysChannelGroup(dev, 'Системные', MR02M_SYS_VARS));
  if (mt.do > 0) row.appendChild(appendMr02mDoGroup(dev, channels, mt.do));
  if (mt.di > 0) row.appendChild(appendMr02mDiGroup(dev, channels, mt.di));
  if (mt.ai > 0) row.appendChild(appendMr02mAiGroup(dev, channels, mtCode, mt.ai));
  if (mt.ao > 0) row.appendChild(appendMr02mAoGroup(dev, channels, mt.ao));
  if (mt.do || mt.di) row.appendChild(buildMrCounters(dev, mt));
}

function buildDTVChannels(dev, container) {
  const notice = h('p', {'class': 'field-hint', 'data-dtv-policy': ''});
  const updateNotice = () => {
    notice.textContent = !_dtvCaps ? dtvPolicyHint(dev) : uiT(dtvAutomatic(dev)
      ? 'Выбор датчиков автоматический. Изменение флажка задаст ручной выбор из полного списка ниже.'
      : dev.sensors_present.length === 0 ? 'Опрос всех поддерживаемых датчиков' : 'Ручной выбор датчиков');
  };
  container.appendChild(h('div', {'class': 'widget-title'}, uiT('Поддерживаемые датчики')));
  updateNotice();
  container.appendChild(notice);
  container.appendChild(h('p', {'class': 'field-hint'}, uiT('Список поддерживаемых каналов не подтверждает наличие датчиков в устройстве.')));
  const row = mqttChannelWidgetsRow();
  container.appendChild(row);
  row.appendChild(buildSysChannelGroup(dev, uiT('Системные'), DTV_SYS_VARS, true));

  const groups = {};
  for (const key of _dtvCaps ? _dtvCaps.sensor_keys : []) {
    const s = Object.prototype.hasOwnProperty.call(DTV_PRESENTATION, key) ? DTV_PRESENTATION[key]
      : {key, label: key, group: 'other'};
    if (!groups[s.group]) {
      const label = {temperature:'Температура', humidity:'Влажность / Давление',
        pressure:'Давление', iaq:'Качество воздуха', presence:'Присутствие LD2412',
        inputs:'Входы', other:'Другие датчики'}[s.group] || s.group;
      const pack = buildChannelWidget(uiT(label));
      groups[s.group] = pack.body;
      row.appendChild(pack.widget);
    }
    const topic = topicPath(dev.id, key);
    const input = h('input', {type:'checkbox', 'data-dtv-sensor': key, 'aria-label': uiT(s.label),
      onchange: e => {
        if (!dtvSelectionChange(dev, key, e.target.checked)) e.target.checked = dtvSelectedSensors(dev).includes(key);
        updateNotice();
      }});
    input.checked = dtvSelectedSensors(dev).includes(key);
    groups[s.group].appendChild(h('div', {'class':'mqtt-ch-row'},
      h('label', {'class':'mqtt-ch-toggle'}, input,
        h('span', {'class':'mqtt-ch-name', title: uiT(s.label)}, uiT(s.label))),
      h('span', {'class':'topic-preview', title: topic}, topic),
      liveSpan(dev.id, key, DTV_SENSOR_UNITS[key] || ''),
    ));
  }
  const outputs = buildChannelWidget(uiT('Выходы'));
  outputs.body.appendChild(h('p', {'class':'field-hint'}, uiT('Выходы опрашиваются постоянно.')));
  // Existing command controls remain available even on a partially updated panel.
  for (const s of DTV_SENSORS.filter(item => item.group === 'outputs')) {
    const topic = topicPath(dev.id, s.key);
    outputs.body.appendChild(h('div', {'class':'mqtt-ch-row', 'data-dtv-output': s.key},
      h('span', {'class':'mqtt-ch-name'}, uiT(s.label)),
      h('span', {'class':'topic-preview', title: topic}, topic),
      liveSpan(dev.id, s.key, ''), buildDoToggleBtn(dev, s.key, true)));
  }
  row.appendChild(outputs.widget);
  const intervals = h('div', {'class':'mqtt-form-row'});
  for (const [key, label] of [['poll_sensors_s', 'Опрос датчиков:'], ['poll_presence_s', 'Присутствие:']]) {
    const supplied = Object.prototype.hasOwnProperty.call(dev, key);
    const value = supplied ? dev[key] : _dtvCaps ? _dtvCaps.poll_defaults[key] : '';
    intervals.appendChild(h('label', {}, uiT(label)));
    intervals.appendChild(h('input', {type:'number', 'class':'mqtt-input-small', value,
      'aria-label': uiT(label), 'data-dtv-interval': key,
      oninput: e => { dev[key] = Number(e.target.value); markUnsaved(); }}));
    intervals.appendChild(h('span', {}, uiT('с')));
  }
  container.appendChild(intervals);
}

function buildCE02M3Channels(dev, container) {
  const row = mqttChannelWidgetsRow();
  container.appendChild(row);
  row.appendChild(buildSysChannelGroup(dev, uiT('Системные'), CE02M3_SYS_VARS, true));

  const ctPack = buildChannelWidget('Параметры CT');
  // Keep label + value on one row (widget .mqtt-form-row defaults to column).
  ctPack.body.appendChild(h('div', {'class': 'mqtt-form-row mqtt-ct-ratio-row'},
    h('label', {}, 'Коэффициент CT (K×1000):'),
    h('input', {'type': 'number', 'class': 'mqtt-input-small', 'value': dev.ct_ratio || 4000,
      'oninput': e => { dev.ct_ratio = Number(e.target.value); markUnsaved(); }}),
  ));
  // CE-02m-3 MODBUS_VARIABLES.txt (Holding 557-559): I_primary = I_chip × K/1000,
  // factory K=4000 = an 80 A CT, 1000 = no scaling. The device already scales to
  // primary; this value is only published as ct_ratio_x1000 (bridge_dtv_ce.py) —
  // the device's own per-phase ratios are written in the flasher window.
  ctPack.body.appendChild(h('div', {'class': 'mqtt-ct-hint',
    'title': 'Только для справки в MQTT: счётчик сам пересчитывает токи в первичную цепь. Коэффициенты счётчика по фазам задаются в окне настройки «Устройства RS-485».'},
    '4000 = ТТ 80 А (заводской), 1000 = ×1 · справочно'));
  row.appendChild(ctPack.widget);

  const groupMeta = {
    voltages: 'Напряжения (В)',
    currents: 'Токи (А)',
    power_active: 'Активная мощность (Вт)',
    power_reactive: 'Реактивная мощность (вар)',
    power_apparent: 'Полная мощность (ВА)',
    power_factor: 'Cos φ / Частота',
    energy: 'Счётчики энергии',
  };

  // Poll intervals row
  const intervals = h('div', {'class':'mqtt-form-row'},
    h('label', {}, 'Опрос мощности:'),
    h('input', {'type':'number','class':'mqtt-input-small','value': dev.poll_power_s || 5,
      'oninput': e => { dev.poll_power_s = Number(e.target.value); markUnsaved(); }}),
    h('span', {}, 'с'),
    h('label', {'style':'margin-left:12px'}, 'Счётчики:'),
    h('input', {'type':'number','class':'mqtt-input-small','value': dev.poll_energy_s || 60,
      'oninput': e => { dev.poll_energy_s = Number(e.target.value); markUnsaved(); }}),
    h('span', {}, 'с')
  );
  container.appendChild(intervals);

  const groups = {};
  for (const [gk, gl] of Object.entries(groupMeta)) {
    const pack = buildChannelWidget(uiT(gl));
    groups[gk] = pack.body;
    row.appendChild(pack.widget);
  }

  // One switch in YAML can affect multiple rows and invalidate another
  // group. Reconcile the checkbox properties without rebuilding the form.
  const toggles = new Map();
  function syncToggles() {
    for (const [ch, input] of toggles) {
      input.checked = ceChannelEnabled(dev, ch);
      input.disabled = Boolean(ch.fixed) || !ceChannelAvailable(dev, ch);
    }
  }
  for (const ch of CE02M3_CHANNELS) {
    const topic = topicPath(dev.id, ch.key);
    const input = h('input', {type:'checkbox', 'data-ce-channel':ch.key, 'aria-label':uiT(ch.label),
      onchange: e => {
        if (ch.fixed || !ceChannelAvailable(dev, ch)) return;
        if (ch.perPhase) {
          dev.publish_per_phase_energy = e.target.checked;
        } else {
          if (!dev.channels_enabled) dev.channels_enabled = {};
          dev.channels_enabled[ch.en || ch.group] = e.target.checked;
        }
        syncToggles();
        onPollConfigChanged(dev.id);
      },
    });
    toggles.set(ch, input);
    groups[ch.group].appendChild(h('div', {'class':'mqtt-ch-row'},
      h('label', {'class':'mqtt-ch-toggle'}, input, h('span', {'class':'mqtt-ch-name'}, uiT(ch.label))),
      h('span', {'class':'topic-preview', 'title':topic}, topic),
      liveSpan(dev.id, ch.key, ch.unit || ''),
    ));
  }
  syncToggles();
}

function buildChannelRow(chCfg, topicHint, kind, idx, dev, controlName, unit, opts) {
  const ctrl = controlName || `${kind}_${idx}`;
  const row = h('div', {'class': 'mqtt-ch-row'},
    h('label', {'class': 'mqtt-ch-toggle'},
      h('input', {
        'type': 'checkbox',
        checked: chCfg.enabled !== false ? '' : undefined,
        'onchange': e => {
          chCfg.enabled = e.target.checked;
          onPollConfigChanged(dev.id);
        },
      }),
    ),
    h('input', {
      'type': 'text',
      'class': 'mqtt-ch-label-input',
      'placeholder': `${kind.toUpperCase()}${idx}`,
      'value': chCfg.label || '',
      'oninput': e => {
        chCfg.label = e.target.value;
        markUnsaved();
      },
    }),
    h('span', {'class': 'topic-preview mono', 'title': topicHint}, ctrl),
  );
  if (!opts || !opts.skipLive) {
    row.appendChild(liveSpan(dev.id, ctrl, unit || ''));
  }
  return row;
}

function getOrCreateChannel(channels, kind, idx) {
  if (!channels[kind]) channels[kind] = [];
  let ch = channels[kind].find(c => c.ch === idx);
  if (!ch) {
    ch = {ch: idx, label: '', enabled: true};
    channels[kind].push(ch);
  }
  return ch;
}

// ── Scan modal ────────────────────────────────────────────────────────────────
function showScanModal() {
  const m = document.getElementById('mqtt-scan-modal');
  if (!m) return;
  m.removeAttribute('hidden');
  const resultsEl = document.getElementById('mqtt-scan-results');
  if (resultsEl) resultsEl.innerHTML = '';
  const statusEl = document.getElementById('mqtt-scan-status');
  if (statusEl) statusEl.textContent = '';
  const btn = document.getElementById('mqtt-scan-btn');
  if (btn) { btn.disabled = false; btn.textContent = 'Сканировать'; }
  setScanProgress(0, false);
  const hostEl = document.getElementById('mqtt-scan-host');
  const tcpEl = document.getElementById('mqtt-scan-tcp');
  if (hostEl && !String(hostEl.value || '').trim()) hostEl.value = '192.168.1.10';
  if (tcpEl && String(tcpEl.value == null ? '' : tcpEl.value).trim() === '') tcpEl.value = '4001';
  applyScanVia();
}

function setScanRowShown(id, shown) {
  const row = document.getElementById(id);
  if (!row) return;
  // .gw-field is display:flex, which outranks the hidden attribute.
  row.style.display = shown ? '' : 'none';
}

function applyScanVia() {
  const viaEl = document.getElementById('mqtt-scan-via');
  const gw = !!viaEl && viaEl.value === 'gateway';
  const params = document.querySelector('#mqtt-scan-modal .mqtt-scan-params');
  if (params) params.classList.toggle('is-scan-gw', gw);
  setScanRowShown('mqtt-scan-port-row', !gw);
  setScanRowShown('mqtt-scan-baud-row', !gw);
  setScanRowShown('mqtt-scan-host-row', gw);
  setScanRowShown('mqtt-scan-tcp-row', gw);
}

function scanHostOk(host) {
  const m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(String(host || '').trim());
  if (!m) return false;
  if ([m[1], m[2], m[3], m[4]].some((s) => s.length > 1 && s.charAt(0) === '0')) return false;
  const oct = [m[1], m[2], m[3], m[4]].map(Number);
  if (oct.some((n) => n > 255)) return false;
  if (oct[0] === 0 || oct[0] === 127 || oct[0] >= 224) return false;
  return true;
}

let _scanAbort = null;
let _scanGen = 0;
let _scanView = null;
let _scanPct = -1;
let _scanStdProgress = false;
let _scanWindow = null;
const SCAN_FAST_PCT = 18;
const SCAN_CHUNK = 4;

function hideScanModal() {
  _scanGen += 1;
  _scanView = null;
  _scanStdProgress = false;
  _scanWindow = null;
  if (_scanAbort) {
    _scanAbort.abort();
    _scanAbort = null;
  }
  setScanProgress(0, false);
  const m = document.getElementById('mqtt-scan-modal');
  if (m) m.setAttribute('hidden', '');
}

function setScanProgress(pct, active) {
  const root = document.getElementById('mqtt-scan-progress');
  const fill = document.getElementById('mqtt-scan-progress-fill');
  const label = document.getElementById('mqtt-scan-progress-label');
  const track = document.getElementById('mqtt-scan-progress-track');
  if (!root || !fill || !label || !track) return;
  if (!active) {
    _scanPct = -1;
    root.classList.add('is-idle');
    fill.style.transition = 'none';
    fill.style.width = '0%';
    label.textContent = '';
    track.setAttribute('aria-valuenow', '0');
    return;
  }
  let n = Number(pct);
  if (!Number.isFinite(n)) n = 0;
  if (n < 0) n = 0;
  if (n > 100) n = 100;
  if (_scanPct >= 0 && n < _scanPct) n = _scanPct;
  const fromIdle = _scanPct < 0;
  root.classList.remove('is-idle');
  if (fromIdle) {
    fill.style.transition = 'none';
    fill.style.width = '0%';
    void fill.offsetWidth;
  }
  fill.style.transition = '';
  _scanPct = n;
  fill.style.width = n.toFixed(2) + '%';
  label.textContent = Math.round(n) + ' %';
  track.setAttribute('aria-valuenow', String(Math.round(n)));
}

function scanAddrWindows(maxAddr) {
  const out = [];
  let lo = 1;
  while (lo <= maxAddr) {
    const hi = Math.min(maxAddr, lo + SCAN_CHUNK - 1);
    out.push({lo: lo, hi: hi});
    lo = hi + 1;
  }
  return out;
}

function scanStandardPct(ev) {
  const done = Number(ev && ev.done);
  const total = Number(ev && ev.total);
  if (!Number.isFinite(done) || !Number.isFinite(total) || total <= 0) return null;
  const ratio = done / total;
  const clamped = ratio < 0 ? 0 : (ratio > 1 ? 1 : ratio);
  const win = _scanWindow;
  if (!win || !win.max) {
    return SCAN_FAST_PCT + (100 - SCAN_FAST_PCT) * clamped;
  }
  const base = (win.lo - 1) / win.max;
  const span = (win.hi - win.lo + 1) / win.max;
  return SCAN_FAST_PCT + (100 - SCAN_FAST_PCT) * (base + span * clamped);
}

function setScanStatus(text, busy) {
  const statusEl = document.getElementById('mqtt-scan-status');
  if (!statusEl) return;
  statusEl.textContent = '';
  if (busy) statusEl.appendChild(h('span', {'class': 'mqtt-scan-spinner'}));
  statusEl.appendChild(document.createTextNode(text));
}

function scanListedAlready(target, dev) {
  if (!target || !dev) return false;
  const serial = inspectWbScan(dev)?.serial;
  if (serial && _config.devices.some(item => Number(item.wb_serial) === serial)) return true;
  if (target.via === 'gateway') {
    return !!findListedGatewayDevice(target.host, target.tcpPort, dev.addr);
  }
  return scanDeviceAlreadyListed(target.port, dev.addr);
}

/** Types the scan table offers, in select order. */
const SCAN_TYPE_OPTIONS = [
  ['mr02m','МР-02м'], ['dtv','ДТВ-RS-485'], ['ce02m3','СЭ-02м-3'], ['led','LED'],
  ['template','MTD262-MB'], ['carel','Carel'],
];

/** The types a scan row may offer. A gateway row offers only what the bridge
 *  accepts over rtu_tcp (a Carel there fails the whole save with
 *  type_not_tcp_capable); never an empty list — an unknown set offers all. */
function scanTypeOptions(gateway) {
  if (!gateway || !_rtuTcpTypes) return SCAN_TYPE_OPTIONS;
  const allowed = SCAN_TYPE_OPTIONS.filter(([v]) => _rtuTcpTypes.includes(v));
  return allowed.length ? allowed : SCAN_TYPE_OPTIONS;
}

/** The type a scan row starts with — '' when the scan did not identify it,
 *  or identified a type this row cannot offer.
 *  Never a guess: a foreign device pre-set to МР-02м got an MR poller and
 *  Fast Modbus aimed at it by one «Добавить все». */
function scanPreselectType(dev, options = SCAN_TYPE_OPTIONS) {
  const t = dev && dev.type;
  if (t === 'template' && dev.template !== 'mtdx62-mb' && !inspectWbScan(dev)?.eligible) return '';
  return options.some(([v]) => v === t) ? t : '';
}

function scanText(ru, en) {
  return window.sa02mI18n?.lang === 'en' ? en : uiT(ru);
}

function scanDraftNotice(view, message) {
  if (!view.notice) {
    view.notice = h('div', {role: 'status', 'class': 'mqtt-scan-status'});
    view.el.appendChild(view.notice);
  }
  view.notice.textContent = message;
}

function offerScanApply(view) {
  if (view.saveBtn) return;
  const button = h('button', {id: 'mqtt-scan-save-btn', type: 'button', 'class': 'btn btn-primary btn-sm'},
    uiT('Сохранить и применить'));
  view.saveBtn = button;
  view.el.appendChild(button);
  button.disabled = !!_scanAbort;
  button.onclick = async () => {
    if (button.disabled || view !== _scanView || _scanAbort) return;
    button.disabled = true;
    scanDraftNotice(view, uiT('Применение настроек'));
    const ok = await saveAndApply();
    if (view !== _scanView) return;
    scanDraftNotice(view, uiT(ok ? 'Настройки сохранены.' :
      (_mqttBridgeErrorPrefix || 'Сохранение настроек не подтверждено')));
    if (ok && !_unsaved) {
      button.remove();
      view.saveBtn = null;
    } else button.disabled = false;
  };
}

// Catalog membership is checked on the operator's Add action. Discovery
// itself never opens the configuration, adds a row or restarts the bridge.
async function prepareWbDraft() {
  if (_mqttBridgePending) return false;
  if (_configRead || !_mqttConfigLoaded || _configReadFailed) {
    if (!await loadConfig()) return false;
  }
  if (!Array.isArray(_templateCatalog)) await fetchTemplateIndex(false);
  return !_mqttBridgePending && !_configReadFailed && Array.isArray(_templateCatalog);
}

async function addScanRows(view, onlyIndex) {
  if (view.adding || view !== _scanView) return;
  const rows = view.tbody.querySelectorAll('tr');
  const entries = [];
  view.devices.forEach((d, i) => {
    if ((onlyIndex != null && i !== onlyIndex) || view.blocked.has(Number(d.addr)) ||
        scanListedAlready(view.target, d)) return;
    const tr = rows[i];
    const select = tr?.querySelector('select');
    const input = tr?.querySelector('input');
    const button = tr?.querySelector('button');
    if (select?.value && input && button) entries.push({d, select, input, button});
  });
  if (!entries.length) return;
  view.adding = true;
  if (view.addAllBtn) view.addAllBtn.disabled = true;
  entries.forEach(({button}) => { button.disabled = true; });
  try {
    if (entries.some(({d}) => inspectWbScan(d)?.full) && !await prepareWbDraft()) {
      scanDraftNotice(view, scanText('Не удалось загрузить конфигурацию или каталог MQTT',
        'Could not load MQTT configuration or catalog'));
      return;
    }
    if (view !== _scanView) return;
    const target = view.target;
    let added = 0;
    for (const {d, select, input, button} of entries) {
      // The operator can change a native row while the WB catalog loads.
      const type = select.value;
      if (!type || view.blocked.has(Number(d.addr)) || scanListedAlready(target, d)) continue;
      if (addDeviceFromScan(d, type, input.value, target.port, target.baud,
          target.via === 'gateway' ? target : null)) {
        added++;
        button.replaceWith(scanListedCheck());
      }
    }
    if (added) offerScanApply(view);
    scanDraftNotice(view, scanAddSummary(added, entries.length - added));
  } finally {
    view.adding = false;
    for (const {button, select} of entries) button.disabled = !select.value;
    if (view.addAllBtn) view.addAllBtn.disabled = false;
    refreshScanAddAll();
  }
}

function refreshScanAddAll() {
  const view = _scanView;
  if (!view) return;
  const already = (d) => scanListedAlready(view.target, d);
  // Rows and view.devices are appended together, so row i is device i.
  const rows = view.tbody.querySelectorAll('tr');
  const typed = (i) => {
    const tr = rows[i];
    const sel = tr && tr.querySelector('select');
    return !!(sel && sel.value);
  };
  const blocked = (d) => view.blocked.has(Number(d.addr));
  const newCount = view.devices.filter((d, i) => !blocked(d) && !already(d) && typed(i)).length;
  if (newCount <= 0) {
    if (view.addAllBtn) view.addAllBtn.remove();
    view.addAllBtn = null;
    return;
  }
  const label = uiT('+ Добавить все') + ' (' + newCount + ')';
  if (!view.addAllBtn) {
    const addAllBtn = h('button', {'class': 'btn btn-sm', 'style': 'margin-top:8px'}, label);
    addAllBtn.onclick = () => addScanRows(view);
    view.addAllBtn = addAllBtn;
    view.el.appendChild(addAllBtn);
  } else {
    view.addAllBtn.textContent = label;
  }
}

function beginScanResults(target) {
  const el = document.getElementById('mqtt-scan-results');
  if (!el) return null;
  el.innerHTML = '';
  const table = h('table', {'class': 'mqtt-device-table mqtt-scan-table'});
  table.appendChild(h('thead', {}, h('tr', {},
    h('th', {}, 'Адрес'), h('th', {'class': 'mqtt-scan-sig'}, 'Сигнатура'),
    h('th', {}, 'Тип'), h('th', {}, 'Имя'), h('th', {})
  )));
  const tbody = h('tbody');
  table.appendChild(tbody);
  el.appendChild(table);
  _scanView = {
    el, tbody, target, seen: new Set(), blocked: new Set(), devices: [], addAllBtn: null,
  };
  return _scanView;
}

function scanSerialHex(serial) {
  if (!Number.isInteger(serial) || serial < 0 || serial > 0xffffffff) return '';
  return '0x' + serial.toString(16).toUpperCase().padStart(8, '0');
}

// The scanner owns profile selection. These H290 pairs also have historical
// read-only maps without H250. Never upgrade such a row based on its label.
const WB_DIAGNOSTIC_PAIRS = [
  ['mr6cG', 'WBMR6C', 'WB-MR6C', 'wb-mr6c', 'wb-mr6c-diag'],
  ['ledGe', 'WB-LED', 'WB-LED', 'wb-led', 'wb-led-diag'],
  ['dali3G', 'WB-DALI', 'WB-DALI3', 'wb-dali', 'wb-dali3-diag'],
  ['dali3G15', 'WB-DALI', 'WB-DALI3', 'wb-dali', 'wb-dali3-diag'],
];

// The compact catalog omits hw. Cross-check the scanner against the exact
// H200 keys and firmware cutovers in wb_profiles.json; bare MAP3E is ambiguous.
const WB_PROFILE_STEMS = new Map([
  ['WB-MDALI', 'wb-dali'], ['WBMR6', 'wb-mr6c'], ['WBMR3', 'wb-mr3'], ['MRWL3', 'wb-mr3'],
  ['MR6CU', 'wb-mr6cu'], ['MRPS6', 'wb-mr6cu'], ['WB-MR6C v.3', 'wb-mr6cv3'],
  ['WBMR2m', 'wb-mrm2-mini'], ['WB-MRM2-mini/NO', 'wb-mrm2-mini'],
  ['WB-MRM2-mini/NC', 'wb-mrm2-mini-nc'], ['MRWM2', 'wb-mrwm2'],
  ['MAP12E', 'wb-map12e'], ['MAP6S', 'wb-map6s'], ['MAP6SE', 'wb-map6s'],
  ['WB-MAP3E', 'wb-map3e'], ['WB-MAP3ET', 'wb-map3et'], ['WB-MAP3EV', 'wb-map3ev'],
  ['WBMD3', 'wb-mdm3'], ['WB-M1W2 v.3', 'wb-m1w2'], ['WB-MAI2-mini/CC v.3', 'wb-mai2-cc'],
  ['WBMAI6', 'wb-mai6'], ['WBMAO4', 'wb-mao4'], ['WB-MAO4-20mA', 'wb-mao4-20ma'],
  ['WBMCM8', 'wb-mcm8'], ['WB-MCM8HV', 'wb-mcm8-hv'], ['WBMIO', 'wb-mio'],
  ['WB-MIR v.3', 'wb-mir_v3'], ['WBMSv2', 'wb-ms_v2'], ['WBMSW4', 'wb-msw_v4'],
  ['WBMWAC-v2', 'wb-mwac2_ver2'], ['WB-UPS v.3', 'wb-ups-v3'],
]);
const WB_PROFILE_CUTOVERS = new Map([
  ['wb-mai2-cc', [[4, 32]]], ['wb-mai6', [[2, 4], [2, 2]]],
  ['wb-mao4', [[2, 9]]], ['wb-mao4-20ma', [[2, 9]]], ['wb-mcm8', [[1, 12]]],
  ['wb-mdm3', [[2, 12]]], ['wb-mir_v3', [[4, 35]]], ['wb-ms_v2', [[4, 36]]],
]);

function wbOtherProfileMatches(model, signature, template, major, minor) {
  const stem = WB_PROFILE_STEMS.get(model);
  if (!stem || !/^[A-Za-z0-9._-]{2,12}$/.test(signature)) return false;
  const atLeast = ([a, b]) => major > a || (major === a && minor >= b);
  const version = WB_PROFILE_CUTOVERS.get(stem)?.find(atLeast);
  let expected = version ? stem + '-fw-' + version.join('.') : stem;
  if (stem === 'wb-m1w2') expected = atLeast([4, 35]) ? 'wb-m1w2_v3-multiple_w1' : 'wb-m1w2-buttons';
  if (stem === 'wb-map12e' || stem === 'wb-map6s' || stem === 'wb-map3e') {
    if (stem !== 'wb-map3e' && major < 2) return false;
    expected = stem + '-fw2';
  }
  if (template !== expected) return false;
  const compact = value => value.toLowerCase().replace(/^wb/, '').replace(/[./ _-]/g, '');
  const firmwareCode = compact(signature.replace(/G(?:\d+|e)?$/, ''));
  return firmwareCode === compact(model) || firmwareCode === compact(stem);
}

function inspectWbScan(d) {
  if (!d) return null;
  const template = String(d.template || '');
  const signature = String(d.signature || '');
  const pair = WB_DIAGNOSTIC_PAIRS.find(p => p[0] === signature);
  if (!pair && !d.wb_model && !d.wb_fw && d.wb_serial == null &&
      !/^wb/i.test(template) && !/^wb/i.test(signature) && !/^wb/i.test(d.type_name || '') &&
      !/WB/i.test(d.identity_error || '')) return null;
  const serial = d.wb_serial ?? d.register_serial;
  const addr = d.addr ?? d.address;
  const fw = d.wb_fw;
  const label = String(d.type_name || '').split(' · ')[0];
  const model = pair?.[2] || (/^WB/i.test(label) ? label : d.wb_model || signature || 'WB');
  const diagnostic = pair && template === pair[4] && !fw && d.register_serial === serial &&
    (d.wb_model == null || d.wb_model === pair[1]);
  const hasVersion = typeof fw === 'string' && /^\d{1,5}\.\d{1,5}\.\d{1,5}$/.test(fw);
  const [major, minor] = hasVersion ? fw.split('.').map(Number) : [];
  const expected = d.wb_model === 'WB-LED' && (major > 3 || (major === 3 && minor >= 8))
    ? 'wb-led-fw-3.8' : pair?.[3];
  const matched = pair ? d.wb_model === pair[1] && template === expected
    : wbOtherProfileMatches(d.wb_model, signature, template, major, minor);
  const full = hasVersion && matched && typeof d.wb_model === 'string' && !!d.wb_model &&
    !!signature && (!d.app_version || d.app_version === fw) &&
    d.wb_serial === serial && d.register_serial === serial &&
    /^wb-[a-z0-9._-]+$/.test(template) && !template.includes('..') && !template.endsWith('-diag');
  const eligible = !!((full || diagnostic) && !d.identity_error && !d.in_bootloader &&
    !d.signature_inferred && (!d.type || d.type === 'template') &&
    Number.isInteger(addr) && addr >= 1 && addr <= 247 && (d.address == null || d.address === addr) &&
    Number.isInteger(serial) && serial > 0 && serial < 0xffffffff &&
    (!d.register_serial_source || d.register_serial_source === 'FC04:270:high-low') &&
    (d.serial_dec == null || String(d.serial_dec) === String(serial)) &&
    [d.serial_hex, d.wb_scan_serial_hex].every(s => s == null ||
      (typeof s === 'string' && /^0x[0-9a-f]{8}$/i.test(s) && Number(s) === serial)) &&
    [d.register_serial, d.fast_serial, d.wb_scan_serial, d.serial].every(s => s == null || s === serial));
  const control = full && WB_OUTPUT_FAMILIES.some(pattern => pattern.test(template));
  const support = !eligible ? uiT('Идентификация не подтверждена')
    : template === 'wb-dali' ? scanText('Шины DALI · управление после подтверждения адресатов',
      'DALI buses · control after target confirmation')
    : uiT(control ? 'Управление' : 'Диагностика');
  return {model, support, template, serial: eligible ? serial : null, eligible, full};
}

function showScanAddressConflicts(conflicts) {
  const view = _scanView;
  if (!view || !Array.isArray(conflicts)) return;
  const lines = [];
  for (const item of conflicts) {
    if (!item || !Number.isInteger(item.addr) || item.addr < 1 || item.addr > 247
        || !Array.isArray(item.serials)) continue;
    const serials = [...new Set(item.serials.filter(
      (sn) => Number.isInteger(sn) && sn >= 0 && sn <= 0xffffffff))];
    if (serials.length < 2) continue;
    view.blocked.add(item.addr);
    lines.push(h('li', {}, String(item.addr) + ': '
      + serials.map(scanSerialHex).join(', ')));
  }
  if (!lines.length) return;
  view.el.appendChild(h('div', {'role': 'alert'},
    h('p', {}, uiT('Конфликт адресов Modbus. Эти адреса не опрашиваются и не добавляются.')),
    h('ul', {}, ...lines)));
}

function appendScanDevice(dev) {
  const view = _scanView;
  if (!view || !dev) return;
  const addr = Number(dev.addr);
  if (!Number.isInteger(addr) || view.seen.has(addr) || view.blocked.has(addr)) return;
  view.seen.add(addr);
  view.devices.push(dev);
  const target = view.target;
  const gateway = target.via === 'gateway';
  const port = target.port;
  const baud = target.baud;
  const wb = inspectWbScan(dev);
  const invalid = dev.identity_error || (wb && !wb.eligible) ||
    (!wb && dev.type === 'template' && dev.template !== 'mtdx62-mb');
  if (invalid) view.blocked.add(addr);
  const typeOptions = invalid ? [] : scanTypeOptions(gateway).filter(([value]) => !wb || value === 'template');
  const devType = scanPreselectType(dev, typeOptions);
  const typeSelect = h('select', {'class': 'mqtt-select-small'});
  if (!devType) {
    const ph = h('option', {value: ''}, uiT('— тип —'));
    ph.selected = true;
    typeSelect.appendChild(ph);
  }
  for (const [val, lbl] of typeOptions) {
    const opt = h('option', {value: val}, wb ? wb.model : lbl);
    if (val === devType) opt.selected = true;
    typeSelect.appendChild(opt);
  }
  const listedDev = gateway
    ? findListedGatewayDevice(target.host, target.tcpPort, dev.addr)
    : findListedDevice(port, dev.addr);
  const nameValue = listedDev
    ? (stripComAddrSuffix(listedDev.name) || scanShortName(dev, devType))
    : scanShortName(dev, devType);
  const nameInput = h('input', {
    'type': 'text', 'class': 'mqtt-ch-label-input',
    'placeholder': 'Сигнатура / имя',
    'value': nameValue,
  });
  let addBtn = null;
  typeSelect.addEventListener('change', () => {
    const d = {...dev, type: typeSelect.value};
    delete d.name;
    nameInput.value = typeSelect.value ? scanShortName(d, typeSelect.value) : '';
    if (addBtn) addBtn.disabled = !typeSelect.value;
    refreshScanAddAll();
  });
  const listed = !!listedDev || !!(wb?.serial && scanListedAlready(target, dev));
  const index = view.devices.length - 1;
  typeSelect.disabled = !!(wb || listed || invalid);
  nameInput.disabled = !!(listed || invalid);
  const actionCell = h('td', {'class': 'mqtt-scan-action'}, listed
    ? scanListedCheck()
    : (() => {
        addBtn = h('button', {'class': 'btn btn-primary btn-sm'}, uiT('+ Добавить'));
        addBtn.disabled = !typeSelect.value;
        addBtn.onclick = () => {
          if (!typeSelect.value || view.blocked.has(addr)) return;
          if (wb) return addScanRows(view, index);
          if (addDeviceFromScan(dev, typeSelect.value, nameInput.value, port, baud, gateway ? target : null) === true) {
            addBtn.replaceWith(scanListedCheck());
            refreshScanAddAll();
            offerScanApply(view);
          }
        };
        return addBtn;
      })());
  const sn = invalid ? null : (wb?.serial ?? dev.fast_serial ?? dev.register_serial);
  const wireSn = scanSerialHex(sn);
  view.tbody.appendChild(h('tr', {},
    h('td', {'class': 'mono'}, String(dev.addr)),
    h('td', {'class': 'mqtt-scan-sig'}, scanTypeHint(dev)
      + (wireSn ? ' · SN ' + wireSn + ' (' + sn + ')' : '')
      + (invalid ? ' · ' + uiT('Идентификация не подтверждена') : '')),
    h('td', {}, typeSelect,
      wb ? h('div', {'class': 'field-hint', style: 'white-space:normal;overflow-wrap:anywhere'},
        wb.support + (wb.serial ? ' · SN ' + wb.serial : '') +
        (wb.eligible && wb.full ? ' · v' + dev.wb_fw : '')) : null),
    h('td', {}, nameInput),
    actionCell
  ));
  refreshScanAddAll();
}

function takeScanLine(line, onDevice, onProgress) {
  const text = String(line || '').replace(/\r$/, '').trim();
  if (!text) return {empty: true};
  let obj;
  try { obj = JSON.parse(text); }
  catch (_) { return {error: {ok: false, error: 'invalid_response'}}; }
  if (obj && obj.event === 'progress') {
    if (onProgress) onProgress(obj);
    return {saw: true};
  }
  if (obj && obj.event === 'device' && obj.device) {
    onDevice(obj.device);
    return {saw: true};
  }
  if (obj && obj.ok === false) return {error: obj, saw: true};
  if (obj && obj.event === 'done') {
    if (Array.isArray(obj.devices)) obj.devices.forEach(onDevice);
    return {done: obj, saw: true};
  }
  if (obj && obj.ok === true && Array.isArray(obj.devices)) {
    obj.devices.forEach(onDevice);
    return {done: obj, saw: true};
  }
  return {saw: true};
}

async function postScanPhase(body, signal, onDevice, onProgress) {
  const r = await fetch('cgi-bin/mqtt_scan.cgi', {
    method: 'POST',
    credentials: 'include',
    headers: withCsrfHeaders({'Content-Type': 'application/json'}),
    body: JSON.stringify(body),
    signal,
  });
  if (!r.ok) {
    const text = await r.text();
    let parsed = null;
    try { parsed = JSON.parse(text); } catch (_) { /* nginx error page */ }
    const err = (parsed && parsed.error) ? parsed.error : ('HTTP ' + r.status);
    return {error: {ok: false, error: err}};
  }
  const apply = (chunk, acc) => {
    const got = takeScanLine(chunk, onDevice, onProgress);
    if (got.saw) acc.saw = true;
    if (got.error) acc.error = got.error;
    if (got.done) acc.done = got.done;
  };
  const acc = {saw: false, error: null, done: null};
  if (!r.body || typeof r.body.getReader !== 'function') {
    const text = await r.text();
    text.split('\n').forEach((line) => apply(line, acc));
  } else {
    const reader = r.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    while (true) {
      const chunk = await reader.read();
      if (chunk.done) break;
      buf += dec.decode(chunk.value, {stream: true});
      let nl = buf.indexOf('\n');
      while (nl >= 0) {
        apply(buf.slice(0, nl), acc);
        buf = buf.slice(nl + 1);
        nl = buf.indexOf('\n');
      }
    }
    buf += dec.decode();
    if (buf.trim()) apply(buf, acc);
  }
  if (!acc.done && !acc.error) return {error: {ok: false, error: 'invalid_response'}};
  return {error: acc.error, done: acc.done};
}

async function runScan() {
  const viaEl = document.getElementById('mqtt-scan-via');
  const fastProfile = document.getElementById('mqtt-scan-fast-profile')?.value === 'legacy' ? 'legacy' : 'modern';
  const portEl  = document.getElementById('mqtt-scan-port');
  const baudEl  = document.getElementById('mqtt-scan-baud');
  const rangeEl = document.getElementById('mqtt-scan-range');
  const hostEl = document.getElementById('mqtt-scan-host');
  const tcpEl = document.getElementById('mqtt-scan-tcp');
  const btn   = document.getElementById('mqtt-scan-btn');
  const statusEl  = document.getElementById('mqtt-scan-status');
  const resultsEl = document.getElementById('mqtt-scan-results');
  if (!portEl || !baudEl || !rangeEl || !btn || !statusEl || !resultsEl) return;
  const via = viaEl && viaEl.value === 'gateway' ? 'gateway' : 'com';
  const port  = portEl.value;
  const baud  = Number(baudEl.value);
  const range = Number(rangeEl.value);
  const host = hostEl ? hostEl.value.trim() : '';
  const tcp = tcpEl ? Number(tcpEl.value) : 0;

  if (via === 'gateway' && (!scanHostOk(host) || !Number.isInteger(tcp) || tcp < 1 || tcp > 65535)) {
    statusEl.textContent = uiT('Укажите IP шлюза и TCP-порт');
    return;
  }

  _scanGen += 1;
  const gen = _scanGen;
  if (_scanAbort) _scanAbort.abort();
  const ac = new AbortController();
  _scanAbort = ac;
  const alive = () => gen === _scanGen && !ac.signal.aborted;

  btn.disabled = true;
  btn.textContent = 'Сканирование';
  const target = via === 'gateway'
    ? {via: 'gateway', host, tcpPort: tcp}
    : {via: 'com', port, baud};
  beginScanResults(target);
  _scanStdProgress = false;
  _scanWindow = null;
  setScanProgress(0, false);
  setScanProgress(0, true);
  setScanStatus(uiT('Быстрый поиск…'), true);

  const base = via === 'gateway'
    ? {via: 'gateway', host, tcp_port: tcp, max_addr: range}
    : {via: 'com', port, baudrate: baud, max_addr: range};
  const onDevice = (dev) => { if (alive()) appendScanDevice(dev); };
  const onProgress = (ev) => {
    if (!alive() || !_scanStdProgress) return;
    const pct = scanStandardPct(ev);
    if (pct == null) return;
    setScanProgress(pct, true);
  };
  const showError = (data) => {
    const err = data && data.error ? uiT(String(data.error)) : 'неизвестная';
    setScanStatus(uiT('Ошибка') + ': ' + err, false);
  };
  const finishBar = () => { if (alive()) setScanProgress(100, true); };

  try {
    // Address-conflict information is terminal. Do not make a fast row
    // actionable until that information has been applied.
    const fastDevices = new Map();
    const fast = await postScanPhase(
      Object.assign({}, base, {phase: 'fast', fast_profile: fastProfile}), ac.signal,
      (dev) => { if (dev) fastDevices.set(Number(dev.addr), dev); }, onProgress);
    if (!alive()) return;
    if (fast.error) {
      showError(fast.error);
      finishBar();
      return;
    }
    const fastReport = fast.done && fast.done.fast_scan;
    const fastStatus = fastReport && fastReport.status;
    showScanAddressConflicts(fastReport && fastReport.address_conflicts);
    if ((fast.done && fast.done.cancelled) || fastStatus === 'cancelled') {
      setScanStatus(uiT('Сканирование отменено'), false);
      return;
    }
    fastDevices.forEach(onDevice);
    const fastWarning = fastStatus === 'timeout'
      ? uiT('Быстрый поиск: нет ответа.')
      : fastStatus === 'partial' ? uiT('Быстрый поиск завершён не полностью.') : '';
    const finishStatus = (message) => setScanStatus(
      fastWarning ? message + ' ' + fastWarning : message, false);
    setScanProgress(SCAN_FAST_PCT, true);
    _scanStdProgress = true;
    setScanStatus(uiT('Обычный опрос…'), true);
    const known = _scanView ? [...new Set([..._scanView.seen, ..._scanView.blocked])] : [];
    const windows = scanAddrWindows(range);
    for (let wi = 0; wi < windows.length; wi++) {
      const win = windows[wi];
      _scanWindow = {lo: win.lo, hi: win.hi, max: range};
      const std = await postScanPhase(
        Object.assign({}, base, {
          phase: 'standard',
          max_addr: win.hi,
          addr_from: win.lo,
          known_addrs: known,
        }),
        ac.signal, onDevice, onProgress);
      if (!alive()) return;
      if (std.error) {
        showError(std.error);
        finishBar();
        return;
      }
      if (std.done && std.done.cancelled) {
        setScanStatus(uiT('Сканирование отменено'), false);
        return;
      }
      if (_scanView) {
        _scanView.seen.forEach((addr) => {
          if (known.indexOf(addr) < 0) known.push(addr);
        });
      }
      setScanProgress(
        SCAN_FAST_PCT + (100 - SCAN_FAST_PCT) * (win.hi / range), true);
    }
    _scanWindow = null;
    finishBar();
    const n = _scanView ? _scanView.devices.length : 0;
    if (n === 0) {
      if (_scanView && _scanView.blocked.size > 0) {
        finishStatus(uiT('Нет устройств с уникальными адресами для добавления.'));
        return;
      }
      finishStatus(via === 'gateway'
        ? uiT('Устройства не найдены. Проверьте IP шлюза, TCP-порт и линию RS-485.')
        : 'Устройства не найдены. Проверьте порт, скорость и подключение.');
      return;
    }
    if (via === 'gateway') {
      finishStatus(
        uiT('Найдено устройств через шлюз') + ': ' + n + ' (' + host + ':' + tcp + ')');
      return;
    }
    finishStatus('Найдено: ' + n + '. Проверьте имя и добавьте нужные.');
  } catch (e) {
    if (!alive() || (e && e.name === 'AbortError')) return;
    showError({error: String(e)});
    finishBar();
  } finally {
    if (gen === _scanGen) {
      _scanStdProgress = false;
      btn.disabled = false;
      btn.textContent = 'Сканировать';
      if (_scanAbort === ac) _scanAbort = null;
      if (_scanView?.saveBtn) _scanView.saveBtn.disabled = false;
    }
  }
}

function buildGatewayConfigName(shortName, host, tcp, addr) {
  const where = String(host || '').trim() + ':' + tcp;
  const base = (shortName || '').trim();
  if (!base) return 'Устройство (' + where + ' addr=' + addr + ')';
  return base + ' (' + where + ' addr=' + addr + ')';
}

function scanAddSummary(added, skipped) {
  return scanText('Добавлено в конфигурацию', 'Added to configuration') + ' ' + added +
    (skipped ? ' · ' + scanText('Пропущено', 'Skipped') + ' ' + skipped : '');
}

async function addFlasherWbRows(rows, portKey) {
  const port = String(portKey || '').replace(/^(?:\/dev\/)?(COM[1-5])$/, '/dev/$1');
  const candidates = Array.isArray(rows) ? rows : [];
  const result = (added, message) => {
    const skipped = candidates.length - added;
    return {added, skipped, message: message || scanAddSummary(added, skipped)};
  };
  if (!/^\/dev\/COM[1-5]$/.test(port) || !candidates.some(d => inspectWbScan(d)?.eligible)) {
    return result(0, uiT('Идентификация не подтверждена'));
  }
  if (!await prepareWbDraft()) return result(0, scanText('Не удалось загрузить конфигурацию или каталог MQTT',
    'Could not load MQTT configuration or catalog'));
  let added = 0;
  for (const row of candidates) {
    const wb = inspectWbScan(row);
    if (!wb?.eligible || !wb.full || row.address == null || !row.baudrate || !row.stopbits ||
        candidates.some(other => other !== row && other?.address === row.address &&
          inspectWbScan(other)?.serial !== wb.serial)) continue;
    const scan = {...row, addr: row.address, type: 'template'};
    if (addDeviceFromScan(scan, 'template', wb.model, port, row.baudrate, null)) added++;
  }
  return result(added);
}

// Public bridge for the RS-485 tab. inspect is side-effect free. add only
// stages a draft; the operator must separately call mqttSaveAndApply.
window.mqttWbScan = {
  inspect: inspectWbScan, add: addFlasherWbRows,
  applyError: () => _mqttBridgeErrorPrefix ? uiT(_mqttBridgeErrorPrefix) : '',
};

// New auto-added devices must not inherit the MQTT commands of hardware
// replaced at the same address. Keep the serial even for long gateway routes.
function wbScanId(base, dev) {
  if (!dev.wb_serial) return base;
  const suffix = '-sn' + dev.wb_serial;
  const id = base + suffix;
  return /^[a-zA-Z0-9._-]{1,64}$/.test(id) ? id : dev.template + suffix;
}

function addGatewayDeviceFromScan(scanDev, type, name, gateway) {
  const addr = scanDev.addr;
  const host = String(gateway.host || '').trim();
  const tcp = Number(gateway.tcpPort);
  const stem = scanDev.template;
  const id = wbScanId(makeRtuTcpDeviceId(type, host, tcp, addr, stem), scanDev);
  if (_config.devices.find(d => d.id === id)) {
    showToast('Устройство ' + id + ' уже добавлено', 'warn');
    return;
  }
  const shortName = (name || '').trim() || scanShortName(scanDev, type);
  const dev = {
    id, type, transport: 'rtu_tcp', host, tcp_port: tcp, address: addr,
    name: buildGatewayConfigName(shortName, host, tcp, addr),
  };
  if (type === 'mr02m') {
    const mt = Number(scanDev.module_type);
    dev.module_type = (mt && MR02M_TYPES[mt]) ? mt : 1;
    // Fast Modbus is an RS-485 broadcast. The gateway socket is one RTU pipe.
    dev.fast_modbus = false;
    dev.poll_s = 1; dev.poll_do_di_s = 1; dev.poll_ai_ao_s = 1; dev.poll_diag_s = 60;
    dev.channels = {};
  } else if (type === 'dtv') {
    dev.fast_modbus = false;
    dev.poll_sensors_s = 1; dev.poll_presence_s = 1; dev.poll_diag_s = 60;
    dev.sensors_present = DTV_SENSORS.map(s => s.key);
  } else if (type === 'ce02m3') {
    dev.fast_modbus = false;
    dev.poll_power_s = 5; dev.poll_energy_s = 60; dev.poll_diag_s = 120;
    dev.ct_ratio = 4000; dev.phases = ['A','B','C']; dev.channels_enabled = {};
  } else if (type === 'led') {
    dev.fast_modbus = false;
    dev.poll_s = 2;
    dev.poll_text_s = 30;
  } else if (type === 'template') {
    dev.template = stem;
    dev.fast_modbus = false;
    if (scanDev.wb_serial) dev.wb_serial = scanDev.wb_serial;
    dev.poll_s = 2;
  }
  _config.devices.push(dev);
  _scanAdditions.add(dev);
  markUnsaved();
  renderDeviceList();
  renderAccordion();
  showToast((name || id) + ' добавлено');
  return true;
}

function addDeviceFromScan(scanDev, type, name, port, baud, gateway) {
  if (scanDev.identity_error || _mqttBridgePending || _configReadFailed || _configRead) return false;
  if (!type) {
    showToast('Выберите тип устройства', 'warn');
    return;
  }
  const remote = gateway?.via === 'gateway';
  if (!scanTypeOptions(remote).some(([key]) => key === type)) return false;
  if (scanListedAlready(remote ? gateway : {port}, scanDev)) return false;
  const wb = inspectWbScan(scanDev);
  if (wb) {
    if (type !== 'template' || !wb.eligible) return false;
    if (wb.full) {
      const maps = (_templateCatalog || []).filter(t => t?.name === wb.template);
      if (maps.length !== 1 || maps[0].wb !== true || maps[0].wb_slot_stride ||
          (maps[0].device_type && maps[0].device_type !== wb.template)) return false;
    }
    if (!remote && (!/^\/dev\/COM[1-5]$/.test(port) ||
        !Number.isInteger(scanDev.baudrate ?? baud) || (scanDev.baudrate ?? baud) < 1 ||
        (scanDev.parity != null && scanDev.parity !== 'N') ||
        (scanDev.stopbits != null && ![1, 2].includes(scanDev.stopbits)))) return false;
    scanDev = {...scanDev, wb_serial: wb.serial};
  } else if (type === 'template') {
    // A manual choice of MTD on an untyped row is explicit. A missing or
    // foreign profile on a detected template must never become that choice.
    if (scanDev.template !== 'mtdx62-mb' && (scanDev.template || scanDev.type === 'template')) return false;
    scanDev = {...scanDev, template: 'mtdx62-mb'};
  }
  if (remote) return addGatewayDeviceFromScan(scanDev, type, name, gateway);
  const addr = scanDev.addr;
  const id = type === 'template' ? wbScanId(scanDev.template + '-' + port.replace('/dev/', '') + '-' + addr, scanDev)
    : makeDeviceId(type, port, addr);

  if (_config.devices.find(d => d.id === id)) {
    showToast('Устройство ' + id + ' уже добавлено', 'warn');
    return;
  }

  const shortName = (name || '').trim() || scanShortName(scanDev, type);
  const dev = {
    id, type, port, baudrate: Number(scanDev.baudrate) || baud || 115200, address: addr,
    name: buildDeviceConfigName(shortName, port, addr),
  };
  if (Number(scanDev.stopbits) === 2 || wb) dev.stopbits = Number(scanDev.stopbits) === 2 ? 2 : 1;
  if (wb?.full && scanDev.template === 'wb-dali' && wb.serial === 486846 &&
      addr === 146 && port === '/dev/COM1' && dev.baudrate === 9600 && dev.stopbits === 2) {
    dev.wb_dali_gears = true;
  }
  if (type === 'mr02m') {
    const mt = Number(scanDev.module_type);
    dev.module_type = (mt && MR02M_TYPES[mt]) ? mt : 1;
    dev.fast_modbus = true;
    dev.poll_s = 1; dev.poll_do_di_s = 1; dev.poll_ai_ao_s = 1; dev.poll_diag_s = 60;
    dev.channels = {};
  } else if (type === 'dtv') {
    dev.fast_modbus = true;
    dev.poll_sensors_s = 1; dev.poll_presence_s = 1; dev.poll_diag_s = 60;
    dev.sensors_present = DTV_SENSORS.map(s => s.key);
  } else if (type === 'ce02m3') {
    // CE: classic first; FMB only with explicit fast_modbus:true after stable poll.
    dev.fast_modbus = false;
    dev.poll_power_s = 5; dev.poll_energy_s = 60; dev.poll_diag_s = 120;
    dev.ct_ratio = 4000; dev.phases = ['A','B','C']; dev.channels_enabled = {};
  } else if (type === 'led') {
    dev.fast_modbus = true;
    // PlayCtrl 416 + colour; text block is slower. Same baud as the COM's
    // other devices — mixed baud on one port is unsupported.
    dev.poll_s = 2;
    dev.poll_text_s = 30;
  } else if (type === 'carel') {
    dev.family = scanDev.family === 'uaria' ? 'uaria' : 'crst';
    dev.poll_s = 2;
  } else if (type === 'template') {
    dev.template = scanDev.template;
    if (scanDev.wb_serial) {
      dev.wb_serial = scanDev.wb_serial;
      dev.fast_modbus = false;
    }
    dev.poll_s = 2;
  }

  _config.devices.push(dev);
  _scanAdditions.add(dev);
  markUnsaved();
  renderDeviceList();
  renderAccordion();
  showToast((name || id) + ' добавлено');
  return true;
}

// ── Add/Remove device ─────────────────────────────────────────────────────────
function removeDevice(id) {
  if (!confirm(`Удалить устройство ${id}?`)) return;
  _config.devices = _config.devices.filter(d => d.id !== id);
  _selectedDeviceIds.delete(id);
  markUnsaved();
  renderDeviceList();
  renderAccordion();
}

// ── Device-template picker (type: template) ──────────────────────────────────
let _templateCatalog = null;

async function loadTemplateDetails(item) {
  if (!item.lazy) return true;
  if (!item.loading) {
    item.loading = apiGet('cgi-bin/mqtt_templates.cgi?name=' + encodeURIComponent(item.name))
      .then(data => {
        const row = data?.templates?.find(t => t.name === item.name);
        if (!row || !Array.isArray(row.channels)) return false;
        Object.assign(item, row, {lazy:false});
        return true;
      }).catch(() => false).finally(() => { delete item.loading; });
  }
  return item.loading;
}

function fillTemplateSelect(sel, list) {
  const selected = sel.value;
  sel.innerHTML = '';
  if (!list.length) {
    sel.appendChild(h('option', {value: ''}, uiT('нет доступных шаблонов')));
    return;
  }
  for (const t of list) {
    if (['wb-led-diag', 'wb-dali3-diag', 'wb-mr6c-diag'].includes(t.name)) continue;
    const label = templateCaption(t.name, (t.title || t.name || '').trim() || t.name);
    // Honesty: register maps are unverified against hardware until bench-checked.
    const suffix = t.verified ? '' : ' — ' + uiT('не проверено на оборудовании');
    sel.appendChild(h('option', {value: t.name}, label + suffix));
  }
  if (selected && list.some(t => t.name === selected)) sel.value = selected;
}

function onTemplateChange() {
  const key = document.getElementById('mqtt-add-template')?.value;
  const item = (_templateCatalog || []).find(t => t.name === key);
  const tr = document.getElementById('mqtt-add-transport');
  const port = document.getElementById('mqtt-add-tcp-port');
  if (key === 'pi02m' && _tcpCaps && tr && port) {
    tr.value = 'tcp';
    port.value = '9999';
    document.getElementById('mqtt-add-addr').value = '1';
    onAddTransportChange();
  } else if (port?.value === '9999') {
    port.value = '502';
  }
  setRowShown('mqtt-add-slot-row', !!item?.wb_slot_stride);
  updateAddModalId();
}

let _templateRead = null;
async function fetchTemplateIndex(force) {
  if (!force && Array.isArray(_templateCatalog)) return;
  if (!_templateRead) {
    _templateRead = apiGet('cgi-bin/mqtt_templates.cgi').then(data => {
      if (data?.ok === true && !data.error && Array.isArray(data.templates)) _templateCatalog = data.templates;
    }).catch(() => {}).finally(() => { _templateRead = null; });
  }
  return _templateRead;
}

async function fetchTemplateCatalog(force) {
  await fetchTemplateIndex(force);
  const configured = new Set((_config.devices || []).map(d => d.template));
  for (const item of _templateCatalog || []) {
    if (item.lazy && configured.has(item.name)) await loadTemplateDetails(item);
  }
  return _templateCatalog || [];
}

async function loadTemplateCatalog(force) {
  const sel = document.getElementById('mqtt-add-template');
  const list = await fetchTemplateCatalog(force);
  if (!sel) return;
  fillTemplateSelect(sel, list);
  updateAddModalId();
}

function setRowShown(id, shown) {
  const row = document.getElementById(id);
  if (!row) return;
  if (shown) row.removeAttribute('hidden'); else row.setAttribute('hidden', '');
}

/** Ethernet picked in the modal — only possible once the CGI advertised TCP. */
function addTransportIsTcp() {
  const el = document.getElementById('mqtt-add-transport');
  return !!_tcpCaps && !!el && el.value === 'tcp';
}

function addTransportIsWrapper() {
  const el = document.getElementById('mqtt-add-transport');
  const typeEl = document.getElementById('mqtt-add-type');
  return !!el && el.value === 'wrapper' && !!typeEl && typeEl.value === 'spodes';
}

function addTransportIsTransparent() {
  const el = document.getElementById('mqtt-add-transport');
  const typeEl = document.getElementById('mqtt-add-type');
  return !!el && el.value === 'transparent' && !!typeEl && typeEl.value === 'spodes';
}

function onAddTypeChange() {
  const typeEl = document.getElementById('mqtt-add-type');
  const type = typeEl ? typeEl.value : '';
  const tr = document.getElementById('mqtt-add-transport');
  if (type !== 'spodes' && tr && (tr.value === 'wrapper' || tr.value === 'transparent')) {
    tr.value = 'rtu';
  }
  const rows = dialogRows(addTransportIsTcp(), type, !!_tcpCaps);
  setRowShown('mqtt-add-template-row', rows.template);
  setRowShown('mqtt-add-slot-row', rows.template && !!_templateCatalog?.find(
    t => t.name === document.getElementById('mqtt-add-template')?.value)?.wb_slot_stride);
  setRowShown('mqtt-add-carel-family-row', rows.carelFamily);
  if (rows.template) void loadTemplateCatalog(false);
  applySpodesDialog(type);
  updateAddModalId();
}

/** SPODES rows stay out of dialogRows() — that object is pinned by equality. */
function applySpodesDialog(type) {
  const spodes = type === 'spodes';
  const tr = document.getElementById('mqtt-add-transport');
  const wrapOpt = tr ? tr.querySelector('option[value="wrapper"]') : null;
  const gwOpt = tr ? tr.querySelector('option[value="transparent"]') : null;
  const tcpOpt = tr ? tr.querySelector('option[value="tcp"]') : null;
  if (wrapOpt) {
    wrapOpt.hidden = !spodes;
    wrapOpt.disabled = !spodes;
  }
  if (gwOpt) {
    gwOpt.hidden = !spodes;
    gwOpt.disabled = !spodes;
  }
  if (tcpOpt) {
    const showTcp = !spodes && !!_tcpCaps;
    tcpOpt.hidden = !showTcp;
    tcpOpt.disabled = !showTcp;
  }
  setRowShown('mqtt-add-transport-row', !!_tcpCaps || spodes);
  setRowShown('mqtt-add-spodes-row', spodes);
  const addrLabel = document.getElementById('mqtt-add-addr-label');
  if (addrLabel) addrLabel.textContent = uiT(spodes ? 'Адрес HDLC' : 'Адрес Modbus');
  const addrEl = document.getElementById('mqtt-add-addr');
  if (addrEl) addrEl.max = spodes ? '16383' : String(addrMax(addTransportIsTcp()));
  const viaGateway = spodes && addTransportIsTransparent();
  const viaWrapper = spodes && addTransportIsWrapper();
  if (viaGateway || viaWrapper) {
    setRowShown('mqtt-add-port-row', false);
    setRowShown('mqtt-add-host-row', true);
    setRowShown('mqtt-add-tcp-port-row', true);
    setRowShown('mqtt-add-probe-row', false);
    const tcpPortEl = document.getElementById('mqtt-add-tcp-port');
    const cur = tcpPortEl ? tcpPortEl.value : '';
    if (tcpPortEl && (cur === '' || cur === '502' || cur === (viaGateway ? '4059' : '4001'))) {
      tcpPortEl.value = viaGateway ? '4001' : '4059';
    }
  }
}

/** RS-485 ⇄ Ethernet: the type list narrows to what the bridge takes over TCP
 *  (server's `capabilities.tcp_types`); the COM row gives way to IP + TCP port
 *  and «Проверить связь». The rules for the address itself are the server's —
 *  none are copied here. */
function onAddTransportChange() {
  const tcp = addTransportIsTcp();
  const typeEl = document.getElementById('mqtt-add-type');
  if (typeEl) {
    const tcpTypes = tcp ? _tcpCaps.tcp_types : null;
    for (const opt of typeEl.options) {
      const on = typeOptionAllowed(opt.value, tcp, tcpTypes);
      opt.hidden = !on;
      opt.disabled = !on;
    }
    const cur = typeEl.options[typeEl.selectedIndex];
    if (!cur || cur.disabled) {
      const first = [...typeEl.options].find(o => !o.disabled);
      if (first) typeEl.value = first.value;
    }
  }
  const rows = dialogRows(tcp, typeEl ? typeEl.value : '', !!_tcpCaps);
  setRowShown('mqtt-add-port-row', rows.port);
  setRowShown('mqtt-add-host-row', rows.host);
  setRowShown('mqtt-add-tcp-port-row', rows.tcpPort);
  setRowShown('mqtt-add-probe-row', rows.probe);
  const addrEl = document.getElementById('mqtt-add-addr');
  if (addrEl) addrEl.max = String(addrMax(tcp));
  onAddTypeChange();
}

function showAddModal() {
  const modal = document.getElementById('mqtt-add-modal');
  if (modal) modal.removeAttribute('hidden');
  const trEl = document.getElementById('mqtt-add-transport');
  if (trEl) trEl.value = 'rtu';
  setRowShown('mqtt-add-transport-row', !!_tcpCaps);
  const typeEl = document.getElementById('mqtt-add-type');
  if (typeEl) typeEl.value = 'mr02m';
  const tRow = document.getElementById('mqtt-add-template-row');
  if (tRow) tRow.setAttribute('hidden', '');
  const portEl = document.getElementById('mqtt-add-port');
  if (portEl) portEl.value = '/dev/COM1';
  const addrEl = document.getElementById('mqtt-add-addr');
  if (addrEl) addrEl.value = '1';
  const nameEl = document.getElementById('mqtt-add-name');
  if (nameEl) nameEl.value = '';
  const hostEl = document.getElementById('mqtt-add-host');
  if (hostEl) hostEl.value = '';
  const tcpPortEl = document.getElementById('mqtt-add-tcp-port');
  if (tcpPortEl) tcpPortEl.value = String((_tcpCaps && _tcpCaps.tcp_default_port) || 502);
  const famEl = document.getElementById('mqtt-add-carel-family');
  if (famEl) famEl.value = 'crst';
  const assocEl = document.getElementById('mqtt-add-assoc');
  if (assocEl) assocEl.value = 'public';
  for (const sid of ['mqtt-add-spodes-password', 'mqtt-add-spodes-key',
                     'mqtt-add-spodes-auth', 'mqtt-add-spodes-title']) {
    const secretEl = document.getElementById(sid);
    if (secretEl) secretEl.value = '';
  }
  onAddTransportChange();
}

function hideAddModal() {
  const modal = document.getElementById('mqtt-add-modal');
  if (modal) modal.setAttribute('hidden', '');
}

function updateAddModalId() {
  const typeEl = document.getElementById('mqtt-add-type');
  const portEl = document.getElementById('mqtt-add-port');
  const addrEl = document.getElementById('mqtt-add-addr');
  const idEl = document.getElementById('mqtt-add-id');
  // Every edit of type / template / family / host / address / transport lands
  // here: a verdict must never sit under fields it was not measured for.
  clearTcpProbeResult();
  if (!typeEl || !portEl || !addrEl || !idEl) return;
  if (addTransportIsTcp() || addTransportIsWrapper() || addTransportIsTransparent()) {
    const hostEl = document.getElementById('mqtt-add-host');
    idEl.value = makeTcpDeviceId(typeEl.value, hostEl ? hostEl.value : '', addrEl.value);
    return;
  }
  idEl.value = makeDeviceId(typeEl.value, portEl.value, addrEl.value);
}

/** The dialog's Ethernet fields → the one entry shape (mqtt/tcp-dialog.js), or
 *  null after a presence toast. Shared by «Добавить» and «Проверить связь». */
function readTcpEntry(type, addr, name, idEl, templateName) {
  const hostEl = document.getElementById('mqtt-add-host');
  const tcpPortEl = document.getElementById('mqtt-add-tcp-port');
  const famEl = document.getElementById('mqtt-add-carel-family');
  const host = hostEl ? String(hostEl.value || '').trim() : '';
  if (!host) {
    showToast('Укажите IP-адрес устройства', 'warn');
    return null;
  }
  let family = '';
  if (type === 'carel') {
    family = famEl ? String(famEl.value || '') : '';
    if (!family) {
      showToast('Выберите семейство Carel', 'warn');
      return null;
    }
  }
  const id = (idEl ? idEl.value.trim() : '') || makeTcpDeviceId(type, host, addr);
  return buildTcpEntry({
    id, type, template: templateName, family, host,
    tcpPort: tcpPortEl ? tcpPortEl.value : '', address: addr,
    name: name || (type === 'template' && templateName === 'mp02-ahu' ? AHU_PLC_NAME : ''),
  });
}

/** Add a Modbus TCP device (YAML grammar: docs/contracts/bridge-modbus-tcp.md).
 *  Presence checks only — whether the address is allowed is decided by the
 *  server on save (the bridge's own validator), not re-implemented here. */
function confirmAddTcpDevice(type, addr, name, idEl, templateName) {
  const dev = readTcpEntry(type, addr, name, idEl, templateName);
  if (!dev) return;
  if (type === 'template') applyProfileDefaults(dev);
  if (_config.devices.find(d => d.id === dev.id)) {
    showToast(`Устройство ${dev.id} уже добавлено`, 'warn');
    return;
  }

  _config.devices.push(dev);
  markUnsaved();
  hideAddModal();
  renderDeviceList();
  renderAccordion();
}

function _field(id) {
  const el = document.getElementById(id);
  return el ? String(el.value || '').trim() : '';
}

/** Public may omit the password. Reader and configurator need both keys. */
function readSpodesSecrets() {
  const role = _field('mqtt-add-assoc') || 'public';
  const secrets = {
    association: role,
    password: _field('mqtt-add-spodes-password'),
    encryption_key: _field('mqtt-add-spodes-key'),
    authentication_key: _field('mqtt-add-spodes-auth'),
    system_title: _field('mqtt-add-spodes-title'),
  };
  if (role !== 'public'
      && (!secrets.encryption_key || !secrets.authentication_key || !secrets.system_title)) {
    showToast(uiT('Для чтения и настройки укажите оба ключа и системный заголовок'), 'warn');
    return null;
  }
  return secrets;
}

function pushNewDevice(dev) {
  if (_config.devices.find(d => d.id === dev.id)) {
    showToast(`Устройство ${dev.id} уже добавлено`, 'warn');
    return;
  }
  _config.devices.push(dev);
  markUnsaved();
  hideAddModal();
  renderDeviceList();
  renderAccordion();
}

function confirmAddSpodesSerial(port, addr, name, idEl, secrets) {
  const id = (idEl && idEl.value.trim()) || makeDeviceId('spodes', port, addr);
  const dev = {
    id, type: 'spodes', port, baudrate: 9600,
    hdlc_address: addr, address: addr,
    name: name || buildDeviceConfigName('Меркурий', port, addr),
    poll_power_s: 5, poll_energy_s: 60, poll_profile_s: 900,
  };
  Object.assign(dev, secrets);
  pushNewDevice(dev);
}

function confirmAddSpodesTransparent(addr, name, idEl) {
  const host = _field('mqtt-add-host');
  if (!host) {
    showToast(uiT('Укажите IP-адрес устройства'), 'warn');
    return;
  }
  const secrets = readSpodesSecrets();
  if (!secrets) return;
  const tcp_port = parseInt(_field('mqtt-add-tcp-port'), 10) || 4001;
  const id = (idEl && idEl.value.trim()) || makeTcpDeviceId('spodes', host, addr);
  const dev = {
    id, type: 'spodes', transport: 'transparent', host, tcp_port,
    hdlc_address: addr, address: addr,
    name: name || `Меркурий (${host}:${tcp_port} addr=${addr})`,
    poll_power_s: 5, poll_energy_s: 60, poll_profile_s: 900,
  };
  Object.assign(dev, secrets);
  pushNewDevice(dev);
}

function confirmAddSpodesWrapper(addr, name, idEl) {
  const host = _field('mqtt-add-host');
  if (!host) {
    showToast(uiT('Укажите IP-адрес устройства'), 'warn');
    return;
  }
  const secrets = readSpodesSecrets();
  if (!secrets) return;
  const tcp_port = parseInt(_field('mqtt-add-tcp-port'), 10) || 4059;
  const id = (idEl && idEl.value.trim()) || makeTcpDeviceId('spodes', host, addr);
  const dev = {
    id, type: 'spodes', transport: 'wrapper', host, tcp_port,
    hdlc_address: addr, address: addr,
    name: name || `Меркурий (${host}:${tcp_port} addr=${addr})`,
    poll_power_s: 5, poll_energy_s: 60, poll_profile_s: 900,
  };
  Object.assign(dev, secrets);
  pushNewDevice(dev);
}

function confirmAddDevice() {
  const typeEl = document.getElementById('mqtt-add-type');
  const portEl = document.getElementById('mqtt-add-port');
  const addrEl = document.getElementById('mqtt-add-addr');
  const nameEl = document.getElementById('mqtt-add-name');
  const idEl   = document.getElementById('mqtt-add-id');
  if (!typeEl || !portEl || !addrEl || !nameEl || !idEl) return;
  const type = typeEl.value;
  const port = portEl.value;
  const addr = parseInt(addrEl.value, 10);
  const name = nameEl.value.trim();

  // Template device: a picked template is required. MTD262-MB on a port that
  // already has devices takes that port's baud and stays 8N1, so it shares
  // the line. A sensor found only at 8N2 gets stopbits 2 from the scan.
  let templateName = '';
  if (type === 'template') {
    const tEl = document.getElementById('mqtt-add-template');
    templateName = tEl ? String(tEl.value || '').trim() : '';
    if (templateName === 'pi02m' && (!addTransportIsTcp() || !(addr >= 1 && addr <= 248))) {
      showToast('Для ПИ-02м укажите Modbus TCP и адрес от 1 до 248', 'warn');
      return;
    }
    if (!templateName) {
      showToast('Выберите шаблон устройства', 'warn');
      return;
    }
  }
  if (type === 'spodes' && addTransportIsTransparent()) {
    confirmAddSpodesTransparent(addr, name, idEl);
    return;
  }
  if (type === 'spodes' && addTransportIsWrapper()) {
    confirmAddSpodesWrapper(addr, name, idEl);
    return;
  }
  if (addTransportIsTcp()) {
    confirmAddTcpDevice(type, addr, name, idEl, templateName);
    return;
  }
  if (type === 'spodes') {
    const secrets = readSpodesSecrets();
    if (!secrets) return;
    confirmAddSpodesSerial(port, addr, name, idEl, secrets);
    return;
  }

  const id = idEl.value.trim() || makeDeviceId(type, port, addr);
  // Cyntron DTV/MR/CE factory line: 115200 8N1; a template alone: 9600.
  // MTD262-MB dropped onto a live port takes that port's baud (COM3 is 19200).
  let baudrate = (type === 'template') ? 9600 : 115200;
  if (type === 'template' && templateName === 'mtdx62-mb') {
    const peer = (_config.devices || []).find(d => d.port === port && d.baudrate);
    if (peer) baudrate = Number(peer.baudrate) || baudrate;
  }

  if (_config.devices.find(d => d.id === id)) {
    showToast(`Устройство ${id} уже добавлено`, 'warn');
    return;
  }

  const shortName = name || (type === 'dtv' ? 'ДТВ-RS-485' : type === 'ce02m3' ? 'СЭ-02м-3' : id);
  const dev = {
    id, type, port, baudrate, address: addr,
    name: (type === 'dtv' || type === 'ce02m3')
      ? buildDeviceConfigName(shortName === id ? (type === 'dtv' ? 'ДТВ-RS-485' : 'СЭ-02м-3') : shortName, port, addr)
      : (name || id),
  };
  if (type === 'template') {
    dev.template = templateName;
    dev.poll_s = 2;
    applyProfileDefaults(dev);
  }
  if (type === 'mr02m') {
    dev.module_type = 1;
    dev.fast_modbus = true;
    dev.poll_s = 1;
    dev.poll_do_di_s = 1;
    dev.poll_ai_ao_s = 1;
    dev.poll_diag_s = 60;
    dev.channels = {};
  } else if (type === 'dtv') {
    dev.fast_modbus = true;
    dev.poll_sensors_s = 1;
    dev.poll_presence_s = 1;
    dev.poll_diag_s = 60;
    dev.sensors_present = DTV_SENSORS.map(s => s.key);
  } else if (type === 'ce02m3') {
    dev.fast_modbus = false;
    dev.poll_power_s = 5;
    dev.poll_energy_s = 60;
    dev.poll_diag_s = 120;
    dev.ct_ratio = 4000;
    dev.phases = ['A','B','C'];
    dev.channels_enabled = {};
  } else if (type === 'led') {
    dev.fast_modbus = true;
    dev.poll_s = 2;
    dev.poll_text_s = 30;
  }

  _config.devices.push(dev);
  markUnsaved();
  hideAddModal();
  renderDeviceList();
  renderAccordion();
}

// ── Save & Apply ──────────────────────────────────────────────────────────────
async function saveAndApply() {
  if (_mqttBridgePending || _svcCtlPending['mqtt-bridge'] || _configRead ||
      _configReadFailed || (_mqttTabSeq && !_mqttConfigLoaded)) return false;
  const deadline = Date.now() + 180000;
  let saved = false;
  _mqttBridgePending = { action: 'apply' };
  _svcCtlPending['mqtt-bridge'] = 'apply';
  _mqttBridgeError = '';
  _mqttBridgeErrorPrefix = '';
  _mqttStatusSeq += 1;
  applyMqttBridgeControlUI(_lastMqttBrokerStatus);
  if (_lastSvcCtlData) renderServicesControl(_lastSvcCtlData);
  try {
    const additions = (_config.devices || []).filter(dev => _scanAdditions.has(dev));
    const submittedMr = new Map();
    const devices = (_config.devices || []).map(dev => {
      if (dev.type === 'mr02m') {
        const snapshot = _mrSnapshots.get(dev);
        if (additions.length && snapshot && snapshot.editor === JSON.stringify(dev)) {
          return JSON.parse(snapshot.original);
        }
        syncMr02mDiCounterFlagsFromDom(dev);
        ensureMr02mChannels(dev);
        normalizeMr02mAiPairsAll(dev);
        submittedMr.set(dev, JSON.stringify(dev));
      }
      return dev;
    });
    // Persist first without the legacy uncorrelated background restart.
    // One lock/deadline covers persistence and both existing service actions.
    const payload = Object.assign({}, _config, {devices, restart: false});
    const submitted = _draftRevision;
    const {response, data} = await svcCtlFetchJson('cgi-bin/mqtt_config.cgi', {
      method: 'POST', credentials: 'same-origin',
      headers: withCsrfHeaders({'Content-Type': 'application/json; charset=utf-8'}),
      body: JSON.stringify(payload),
    }, deadline);
    if (!response.ok || !data || data.ok !== true) {
      throw new Error(saveRefusalText(data, uiT) || (data && data.error) || 'invalid_result');
    }
    saved = true;
    for (const [dev, original] of submittedMr) _mrSnapshots.set(dev, {original, editor: original});
    if (_draftRevision === submitted) _unsaved = false;
    await mqttBridgeCommand('stop', deadline);
    await mqttBridgeCommand('start', deadline);
    await mqttBridgeWaitStatus('start', deadline);
    for (const dev of additions) _scanAdditions.delete(dev);
    // Publish only after the matching save, restart and fresh bridge status.
    // RS-485 can retire its Apply button; widgets refresh without starting
    // the Devices tab's polling loop on a background tab.
    window.dispatchEvent?.(new Event('mqtt-config-applied'));
    void Promise.resolve().then(() => window.wbWidgetsRefresh?.()).catch(() => {});
    for (const dev of _config.devices || []) {
      if (isAccordionOpen(dev.id)) {
        refreshAiTypeSelects(dev);
        void prefetchDeviceLive(dev.id);
      }
    }
    showToast('Настройки сохранены.');
    return true;
  } catch (error) {
    _mqttBridgeErrorPrefix = saved ? 'Настройки сохранены, применение не завершено' : 'Сохранение настроек не подтверждено';
    _mqttBridgeError = error && error.message ? error.message : 'invalid_result';
    _mqttBridgeNeedsStatus = true;
    return false;
  } finally {
    _mqttStatusSeq += 1;
    _mqttBridgePending = null;
    delete _svcCtlPending['mqtt-bridge'];
    applyMqttBridgeControlUI(_lastMqttBrokerStatus);
    if (_lastSvcCtlData) renderServicesControl(_lastSvcCtlData);
  }
}

// ── «Проверить связь» (docs/contracts/bridge-modbus-tcp.md §10) ────────────────
// Bumped on every clear: a reply that lands after the fields changed (or after
// the dialog was reopened) belongs to a question nobody is asking any more.
let _tcpProbeSeq = 0;

function clearTcpProbeResult() {
  _tcpProbeSeq++;
  const resEl = document.getElementById('mqtt-add-probe-result');
  if (!resEl) return;
  // A no-break space keeps the line's height, so a verdict never shifts the
  // fields below it.
  resEl.textContent = '\u00a0';
  resEl.className = 'field-hint';
}

/** One read-only Modbus TCP request from the board to the typed endpoint and
 *  unit — a hint, never a gate on «Добавить». */
async function probeTcpDevice() {
  const btn = document.getElementById('mqtt-add-probe-btn');
  const resEl = document.getElementById('mqtt-add-probe-result');
  const typeEl = document.getElementById('mqtt-add-type');
  const addrEl = document.getElementById('mqtt-add-addr');
  const tEl = document.getElementById('mqtt-add-template');
  if (!btn || !resEl || !typeEl || !addrEl || !addTransportIsTcp()) return;
  const entry = readTcpEntry(typeEl.value, parseInt(addrEl.value, 10), '',
    document.getElementById('mqtt-add-id'), tEl ? String(tEl.value || '').trim() : '');
  if (!entry) return;
  clearTcpProbeResult();
  const seq = _tcpProbeSeq;
  btn.disabled = true;
  btn.textContent = uiT('Проверка…');
  resEl.replaceChildren(h('span', {'class': 'mqtt-scan-spinner'}),
    document.createTextNode(` ${uiT('Подключение к')} ${entry.host}:${entry.tcp_port}…`));
  const res = await apiPost('cgi-bin/mqtt_tcp_probe.cgi', entry)
    .catch(() => ({ ok: false, error: 'network' }));
  btn.disabled = false;
  btn.textContent = uiT('Проверить связь');
  if (seq !== _tcpProbeSeq) return;
  // The board echoes what it measured; a verdict for other fields is dropped.
  if (res && res.ok === true
      && (res.host !== entry.host || res.tcp_port !== entry.tcp_port || res.address !== entry.address)) {
    resEl.textContent = '\u00a0';
    return;
  }
  const view = probeResultView(res, uiT);
  resEl.className = view.state === 'ok' ? 'field-hint is-ok' : 'field-hint warn';
  resEl.textContent = view.text;
}

function markUnsaved() {
  _unsaved = true;
  _draftRevision++;
}

// ── Topic monitor ─────────────────────────────────────────────────────────────
async function pollMonitorDevice(deviceId) {
  if (_monitorPaused || deviceId == null || deviceId === '') return;
  const data = await apiGet(
    `cgi-bin/mqtt_monitor_poll.cgi?device=${encodeURIComponent(deviceId)}`).catch(() => null);
  const logEl = document.getElementById('mqtt-monitor-log');
  if (!data || !data.ok) return;
  const hint = logEl?.querySelector('.mqtt-monitor-hint');
  if (hint) hint.remove();
  const batch = [];
  for (const ev of data.events || []) {
    if (!ev || !ev.topic) continue;
    const prev = _monitorLastVal[ev.topic];
    if (!_monitorPrimed || prev !== ev.value) {
      _monitorLastVal[ev.topic] = ev.value;
      batch.push(ev);
    }
  }
  if (batch.length) {
    for (const ev of batch) {
      queueMonitorLine(ev.ts, ev.topic, ev.value);
      ingestMonitorTopic(ev.topic, ev.value);
    }
  }
  _monitorPrimed = true;
}

function startMonitor() {
  stopMonitor();
  _monitorPaused = false;
  _monitorLastVal = Object.create(null);
  _monitorPrimed = false;
  const filter = document.getElementById('mqtt-monitor-filter')?.value || '';
  const logEl = document.getElementById('mqtt-monitor-log');
  if (!filter) {
    if (logEl && !logEl.children.length) {
      logEl.appendChild(h('div', {'class': 'mqtt-monitor-hint'},
        'Выберите устройство в списке — поток топиков не запускается на «все», чтобы не блокировать каналы.'));
    }
    return;
  }
  if (logEl) {
    const hint = logEl.querySelector('.mqtt-monitor-hint');
    if (hint) hint.remove();
    logEl.appendChild(h('div', {'class': 'mqtt-monitor-hint'}, 'Загрузка'));
  }
  void pollMonitorDevice(filter);
  _monitorPollTimer = setInterval(() => pollMonitorDevice(filter), 1000);
}

function stopMonitor() {
  if (_monitorPollTimer) {
    clearInterval(_monitorPollTimer);
    _monitorPollTimer = null;
  }
}

const _monitorQueue = [];
let _monitorFlushRaf = 0;

function queueMonitorLine(ts, topic, value) {
  _monitorQueue.push({ts, topic, value});
  if (!_monitorFlushRaf) {
    _monitorFlushRaf = requestAnimationFrame(flushMonitorQueue);
  }
}

function flushMonitorQueue() {
  _monitorFlushRaf = 0;
  const el = document.getElementById('mqtt-monitor-log');
  if (!el || !_monitorQueue.length) return;
  const frag = document.createDocumentFragment();
  for (const m of _monitorQueue) {
    frag.appendChild(h('div', {'class': 'mqtt-monitor-line'},
      h('span', {'class': 'mqtt-monitor-ts'}, m.ts),
      h('span', {'class': 'mqtt-monitor-topic'}, m.topic),
      h('span', {'class': 'mqtt-monitor-val'}, m.value),
    ));
  }
  _monitorQueue.length = 0;
  el.appendChild(frag);
  while (el.children.length > 100) el.removeChild(el.firstChild);
  el.scrollTop = el.scrollHeight;
}

function appendMonitorLine(ts, topic, value) {
  queueMonitorLine(ts, topic, value);
}

function clearMonitor() {
  const el = document.getElementById('mqtt-monitor-log');
  if (el) el.innerHTML = '';
  _monitorLastVal = Object.create(null);
  _monitorPrimed = false;
}

// ── Tab init ──────────────────────────────────────────────────────────────────
window.mqttTabInit = function() {
  if (window._mqttStatusTimer) {
    clearInterval(window._mqttStatusTimer);
    window._mqttStatusTimer = null;
  }
  const seq = ++_mqttTabSeq;
  // Cached bus config paints before any fetch. Broker status (mqtt_status.cgi,
  // systemctl) starts only after the config GET has painted, so it cannot
  // occupy the fcgiwrap worker ahead of the device list.
  if (_mqttConfigLoaded) paintMqttDevices();
  void (async () => {
    await loadConfig();
    if (seq !== _mqttTabSeq) return;
    void refreshBrokerStatus();
    if (seq !== _mqttTabSeq) return;
    window._mqttStatusTimer = setInterval(refreshBrokerStatus, 10000);
  })();
};

window.mqttTabDestroy = function() {
  _mqttTabSeq += 1;
  stopMonitor();
  stopChannelPoll();
  // The two dialogs live at the document root (they must be positioned
  // against the viewport, not against the transformed .tab-pane), so leaving
  // the tab no longer hides them with it — close them here instead.
  hideScanModal();
  hideAddModal();
  if (window._mqttStatusTimer) {
    clearInterval(window._mqttStatusTimer);
    window._mqttStatusTimer = null;
  }
};

// ── Expose to global for HTML onclick ────────────────────────────────────────
window.mqttSaveAndApply  = saveAndApply;
window.mqttShowAddModal  = showAddModal;
window.mqttHideAddModal  = hideAddModal;
window.mqttConfirmAdd    = confirmAddDevice;
window.mqttUpdateId      = updateAddModalId;
function applyProfileDefaults(dev) {
  const item = (_templateCatalog || []).find(t => t.name === dev.template);
  if (dev.template === 'pi02m') dev.poll_s = 10;
  if (!item?.wb) return;
  dev.fast_modbus = false;
  if (item.wb_slot_stride) dev.wb_slot = Number(document.getElementById('mqtt-add-slot')?.value || 1);
  if (dev.port) {
    const peer = (_config.devices || []).find(d => d.port === dev.port && d.baudrate);
    dev.baudrate = peer ? Number(peer.baudrate) : 9600;
    dev.stopbits = peer ? (peer.stopbits || 1) : 2;
  }
}

window.mqttOnTemplateChange = onTemplateChange;
window.mqttOnAddTypeChange = onAddTypeChange;
window.mqttOnAddTransportChange = onAddTransportChange;
window.mqttProbeTcp      = probeTcpDevice;
window.mqttClearProbe    = clearTcpProbeResult;
window.mqttShowScanModal = showScanModal;
window.mqttHideScanModal = hideScanModal;
window.mqttScanViaChange = applyScanVia;
window.mqttRunScan       = runScan;
window.mqttStartMonitor  = startMonitor;
window.mqttStopMonitor   = stopMonitor;
window.mqttClearMonitor  = clearMonitor;
window.mqttTogglePause   = () => { _monitorPaused = !_monitorPaused; };
window.mqttCtrl          = async (action) => {
  const res = await apiPost('cgi-bin/mqtt_ctrl.cgi', {action}).catch(() => null);
  if (res?.ok) { showToast(`Выполнено: ${action}`); setTimeout(refreshBrokerStatus, 1500); }
  else showToast('Ошибка: ' + (res?.error || '?'), 'err');
};

async function mqttBridgeCommand(action, deadline) {
  if (Date.now() >= deadline) throw new Error('timeout');
  const {response, data} = await svcCtlFetchJson('cgi-bin/services_ctrl.cgi', {
    method: 'POST', credentials: 'same-origin',
    headers: withCsrfHeaders({ 'Content-Type': 'application/json; charset=utf-8' }),
    body: JSON.stringify({ id: 'mqtt-bridge', action }),
  }, deadline);
  if (!response.ok || !data || data.ok !== true) throw new Error((data && data.error) || 'invalid_result');
  if (data.pending !== true || !/^[a-f0-9]{32}$/.test(data.op_id || '') || data.id !== 'mqtt-bridge' || data.action !== action) {
    throw new Error('invalid_result');
  }
  await pollServiceCtlDone('mqtt-bridge', action, 90000, 2000, data.op_id, deadline);
}

async function mqttBridgeWaitStatus(action, deadline) {
  // The correlated helper result and service list prove completion. The MQTT
  // readback supplies the independent broker fields and the final bridge paint.
  while (true) {
    if (Date.now() >= deadline) throw new Error('timeout');
    const status = await refreshBrokerStatus(deadline);
    const freshState = mqttBridgeUiState(status);
    if (freshState === (action === 'stop' ? 'disabled' : 'active')) break;
    await new Promise(resolve => setTimeout(resolve, Math.min(2000, Math.max(0, deadline - Date.now()))));
  }
}

window.mqttToggleBridge = async function mqttToggleBridge() {
  if (_mqttBridgePending || _svcCtlPending['mqtt-bridge']) return;
  const state = _mqttBridgeNeedsStatus ? 'unknown' : mqttBridgeUiState(_lastMqttBrokerStatus);
  if (state === 'unknown') {
    applyMqttBridgeControlUI(_lastMqttBrokerStatus);
    return;
  }
  const action = state === 'active' ? 'stop' : 'start';
  const msg = action === 'stop'
    ? 'Остановить мост Modbus→MQTT? Служба будет отключена и не запустится после перезагрузки до ручного включения.'
    : 'Запустить мост Modbus→MQTT?';
  if (!confirm(uiT(msg))) return;
  const deadline = Date.now() + 90000;
  _mqttBridgePending = { action };
  _svcCtlPending['mqtt-bridge'] = action;
  _mqttBridgeError = '';
  _mqttBridgeErrorPrefix = '';
  _mqttStatusSeq += 1;
  applyMqttBridgeControlUI(_lastMqttBrokerStatus);
  if (_lastSvcCtlData) renderServicesControl(_lastSvcCtlData);
  try {
    await mqttBridgeCommand(action, deadline);
    await mqttBridgeWaitStatus(action, deadline);
  } catch (error) {
    _mqttBridgeError = error && error.message ? error.message : 'invalid_result';
    _mqttBridgeNeedsStatus = true;
  } finally {
    _mqttStatusSeq += 1;
    _mqttBridgePending = null;
    delete _svcCtlPending['mqtt-bridge'];
    applyMqttBridgeControlUI(_lastMqttBrokerStatus);
    if (_lastSvcCtlData) renderServicesControl(_lastSvcCtlData);
  }
};
