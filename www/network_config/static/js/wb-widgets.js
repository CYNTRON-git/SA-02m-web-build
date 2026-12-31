/* The Devices tab owns the grid and the timer. WB readings come from the
   authenticated bridge cache, independently of the history daemon. */
const relay = /^relay_[1-6]$/;
const lamps = window.sa02mDaliLamps;
const hasLamps = dev => dev.template === 'wb-dali' && dev.wb_dali_gears === true;
const catalogKey = dev => encodeURIComponent(dev.template) + (hasLamps(dev) ? "&gears=1" : "");
const output = (dev, ch) => hasLamps(dev) ? lamps?.spec(dev, ch) : window.sa02mWbOutputs?.spec(dev.template, ch);
const valid = (spec, value) => window.sa02mWbOutputs?.valid(spec, value);
const isDali = (name) => /^wb-dali(?:3)?(?:-diag)?$/.test(name);
function outputLabel(name) {
  if (relay.test(name)) return 'K' + name.slice(-1);
  return name.replace(/_(brightness|switch|dimming_level|level)$/, '')
    .replace(/^channels?_/, 'CH ').replace(/_/g, '+').toUpperCase();
}
const isSerial = (n) => Number.isInteger(n) && n > 0 && n < 0xffffffff;
const own = (obj, key) => Object.prototype.hasOwnProperty.call(obj || {}, key);
const clockOffset = new WeakMap();
const boardNow = live => Date.now() / 1000 + (clockOffset.get(live) || 0);

function binding({dev, conflict}) {
  const {name, label, title, ...settings} = dev;
  return JSON.stringify([settings, conflict]);
}

function model(dev) {
  return isDali(dev.template) ? "WB-DALI3" : dev.template.toUpperCase();
}

function com(port) {
  const path = String(port || "").replace(/^\/dev\//, "");
  return /^RS-485-[0-4]$/.test(path) ? "COM" + (Number(path.slice(-1)) + 1) : path;
}

function endpoint(dev) {
  if (dev.host) {
    const defaultPort = dev.transport === "rtu_tcp" ? 4001 : 502;
    return String(dev.host).toLowerCase() + ":" + Number(dev.tcp_port ?? defaultPort);
  }
  return com(dev.port);
}

// The MQTT namespace is shared by all device types. A duplicate binding
// cannot become safe by picking the first WB entry in the YAML array.
function roster(devices) {
  const seen = new Set(), ambiguous = new Set(), rows = new Map();
  for (const dev of devices) {
    if (!dev) continue;
    const id = String(dev.id ?? "");
    const keys = id ? ["id/" + id.trim()] : [];
    // An implicit RTU port still occupies COM1, even on an unnamed row.
    const bus = endpoint(dev) || "COM1";
    const address = dev.address ?? dev.addr;
    if (address != null) keys.push("bus/" + bus + "/" + Number(address));
    if (dev.wb_serial != null) keys.push("sn/" + Number(dev.wb_serial));
    for (const key of keys) {
      if (seen.has(key)) ambiguous.add(key);
      seen.add(key);
    }
    if (id && dev.type === "template" && typeof dev.template === "string" &&
        /^wb(?:io|e2)?-[a-zA-Z0-9._-]+$/.test(dev.template)
        && !rows.has(id)) rows.set(id, {id, dev, keys});
  }
  for (const row of rows.values()) row.conflict = row.keys.some(key => ambiguous.has(key));
  return rows;
}

function reading(live, key) {
  if (!own(live?.controls, key) || live.errors?.[key]) return null;
  const value = live.controls[key];
  return typeof value === "number" && Number.isFinite(value) ||
    typeof value === "string" && value.trim() ? String(value).trim() : null;
}

function measure(row, staleSeconds) {
  const {dev, live, conflict, id} = row;
  const loc = live?.poll_location;
  const mismatch = own(live, "poll_location") && (!loc || Number(loc.addr) !== Number(dev.address) ||
    (dev.host ? loc.host !== dev.host : loc.com !== com(dev.port)));
  const serial = reading(live, "serial");
  const bound = isSerial(dev.wb_serial) && serial === String(dev.wb_serial);
  const badIdentity = conflict || mismatch || dev.identity_error || live?.errors?.serial ||
    (dev.wb_serial != null && !bound);
  const age = Number.isFinite(live?.observed_at)
    ? Math.max(boardNow(live), Number.isFinite(live.ts) ? live.ts : 0) - live.observed_at : NaN;
  const fresh = age >= -1 && age <= staleSeconds;
  const ok = !!(fresh && !row.failed && !badIdentity && live?.ok === true && live.online !== false &&
    live.source === "cache" && String(live.device) === id && Object.keys(live.controls || {}).length);
  const located = ok && !!loc && own(live, "poll_location");
  const write = located && bound && dev.enabled !== false && !row.reconfiguring && row.catalog?.wb === true && !dev.template.endsWith("-diag")
    && /^[a-zA-Z0-9._-]{1,64}$/.test(id) && ["rtu", "rtu_tcp"].includes(dev.transport || "rtu");
  return {ok, write, badIdentity, location_source: located ? "sample" : "unknown",
    age_s: age >= -1 ? Math.max(0, age) : NaN};
}

function observed(row, gear) {
  if (!gear) return row.live?.observed_at;
  const time = reading(row.live, gear + '_observed_at');
  return /^\d+(?:\.\d+)?$/.test(time) ? Number(time) : NaN;
}

const percentOf = code => Math.round(code * 1000 / 254) / 10;

function clearLampErrors(live, gear) {
  return !!live.errors && typeof live.errors === 'object' && !Array.isArray(live.errors) &&
    ['serial', gear + '_power', gear + '_level', gear + '_code', gear + '_observed_at']
      .every(key => !own(live.errors, key) || live.errors[key] === '');
}

function lampStatus(row, gear, staleSeconds) {
  const {dev, live, channels} = row;
  const state = measure(row, staleSeconds);
  const badIdentity = state.badIdentity || dev.id !== row.id || dev.wb_serial !== 486846 || dev.address !== 146 ||
    dev.port !== '/dev/COM1' || dev.host != null || (own(dev, 'transport') && dev.transport !== 'rtu') ||
    dev.baudrate !== 9600 || dev.stopbits !== 2 || (dev.parity ?? 'N') !== 'N' ||
    (dev.databits ?? 8) !== 8 || (own(dev, 'enabled') && dev.enabled !== true) ||
    live?.poll_location?.addr !== dev.address || live?.poll_location?.com !== 'COM1';
  const age = live ? Math.max(boardNow(live), live.ts || 0) - observed(row, gear) : NaN;
  const power = gear + '_power', level = gear + '_level';
  const bit = reading(live, power), percent = reading(live, level);
  const code = reading(live, gear + '_code');
  const ok = state.ok && !badIdentity && age >= -1 && age <= staleSeconds &&
    clearLampErrors(live, gear) &&
    ['serial', power, level, gear + '_code', gear + '_observed_at'].every(key =>
      typeof live.controls[key] === 'string' && live.controls[key] === reading(live, key)) &&
    /^(0|[1-9]\d{0,2})$/.test(code) && Number(code) <= 254 && percent === String(percentOf(Number(code))) &&
    valid(output(dev, channels.get(power)), bit) && valid(output(dev, channels.get(level)), percent) &&
    (bit === '1') === (Number(percent) > 0);
  return {...state, ok: !!ok, badIdentity, write: !!ok && state.write,
    age_s: age >= -1 ? Math.max(state.age_s, age) : NaN};
}

function canSet(row, control, staleSeconds) {
  const ch = row.channels.get(control);
  if (hasLamps(row.dev)) {
    const spec = output(row.dev, ch);
    return !!spec && lampStatus(row, spec.gear, staleSeconds).write;
  }
  const value = reading(row.live, control);
  if (!measure(row, staleSeconds).write || ch?.web_write !== true || ch.readonly !== false ||
      !valid(output(row.dev, ch), value)) return false;
  // Several LED/curtain variants can refer to the same register. A poll
  // must expose only the active one before it can be targeted.
  if (ch.address != null) {
    for (const other of row.channels.values()) {
      if (other !== ch && other.reg_type === ch.reg_type && other.address === ch.address &&
          reading(row.live, other.name) !== null) return false;
    }
  }
  return true;
}

function element(parent, tag, cls, text) {
  const el = document.createElement(tag);
  el.className = cls;
  if (text != null) el.textContent = text;
  parent.appendChild(el);
  return el;
}

function displayName(ch) {
  if (window.sa02mI18n?.lang === "en") return ch.name.replace(/_/g, " ");
  return ch.title || ch.name;
}

function metric(parent, key, title, value, unit) {
  const tile = element(parent, "div", "dev-kpi");
  tile.dataset.key = key;
  element(tile, "span", "dev-kpi-idx", title);
  const line = element(tile, "span", "dev-kpi-row");
  element(line, "span", "dev-kpi-val", value ?? "—");
  element(line, "span", "dev-kpi-unit", value != null ? unit : "");
  return tile;
}

function paintTelemetry(body, row) {
  const {dev, live, channels} = row;
  const nodes = document.createDocumentFragment();
  const get = key => reading(live, key);
  const dali = isDali(dev.template);
  const metrics = element(nodes, "div", "dev-metrics wb-metrics" + (dali ? " wb-buses" : ""));
  const used = new Set(["serial"]);
  if (dali) {
    for (let n = 1; n <= 3; n++) {
      const prefix = "bus_" + n + "_";
      const key = prefix + "temperature";
      const tile = metric(metrics, key, "DALI " + n, get(key), "°C");
      used.add(key);
      for (const [suffix, label] of [["powered", uiT("Питание")], ["power_supply_status", "PSU"],
        ["state", uiT("Состояние")], ["overheat", uiT("Авария")]]) {
        const name = prefix + suffix, value = get(name);
        used.add(name);
        const line = element(tile, "span", "dev-kpi-sub", label + " · " + (value ?? "—"));
        line.dataset.key = name;
        if (suffix === "overheat" && value === "1") line.classList.add("wb-alarm");
      }
    }
  } else {
    for (const [name, label, unit] of [["board_temperature", uiT("Температура"), "°C"],
      ["allowed_power", uiT("Мощность"), "%"], ["overcurrent", uiT("Авария"), ""],
      ["supply_voltage", "U", "V"], ["mcu_temperature", uiT("Температура МК"), "°C"],
      ["temperature", uiT("Температура"), "°C"]]) {
      if (!channels.has(name) || get(name) == null && channels.get(name).optional) continue;
      used.add(name);
      const tile = metric(metrics, name, label, get(name), unit);
      if (name === "overcurrent" && get(name) === "1") tile.classList.add("wb-alarm");
    }
  }
  if (!metrics.childNodes.length) metrics.remove();
  const signals = element(nodes, "div", "wb-signals");
  const primary = [], extra = [];
  for (const ch of channels.values()) {
    const name = ch.name;
    if (used.has(name) || output(dev, ch) || (dali && name.startsWith('dali_'))) continue;
    if (!own(live?.controls, name) && !live?.errors?.[name]) continue;
    (/^(input|front_panel_button)_\d+$/.test(name) ? primary : extra).push(ch);
  }
  for (const ch of primary.concat(extra).slice(0, 36)) {
    const key = ch.name, value = get(key);
    const label = /^input_\d+$/.test(key) ? "DI" + key.slice(6)
      : /^front_panel_button_\d+$/.test(key) ? uiT("Кнопка") + " " + key.split("_").pop()
      : /^input_\d+_counter$/.test(key) ? "DI" + key.split("_")[1] + " Σ" : displayName(ch);
    const unit = value == null ? "" : live.units?.[key] || ch.units || "";
    const span = element(signals, "span", "wb-signal", label + " · " + (value ?? "—") + (unit ? " " + unit : ""));
    span.dataset.key = key;
    if (value === "1" && (ch.type === "switch" || primary.includes(ch))) span.classList.add("is-on");
  }
  if (!signals.childNodes.length) signals.remove();
  body.querySelector(".wb-telemetry").replaceChildren(nodes);
}

export function createWbWidgets(onChange, staleSeconds = 30) {
  let rows = new Map(), generation = 0, cycle = 0, refreshing = false, configAt = 0;
  const catalogs = new Map(), requests = new Set();
  const displayed = new WeakMap();

  async function json(path, options = {}) {
    const controller = new AbortController();
    requests.add(controller);
    // Configuration and Home requests enter Python and may wait behind
    // other CGI work. Keep a bounded read without cutting off a valid save.
    const limit = path.startsWith("sa02m_alice_api.cgi") ? 25000 :
      path.startsWith("mqtt_live.cgi") ? 8500 : 16000;
    const timeout = setTimeout(() => controller.abort(), limit);
    try {
      const res = await fetch("cgi-bin/" + path, {cache: "no-store", credentials: "same-origin",
        ...options, signal: controller.signal});
      if (!res.ok) throw new Error("HTTP " + res.status);
      const serverTime = Date.parse(res.headers?.get?.("Date")) / 1000;
      const offset = serverTime - Date.now() / 1000;
      const data = await res.json();
      if (data && typeof data === "object" && Math.abs(offset) > 2) clockOffset.set(data, offset);
      if (options.method === "POST" && data?.ok === false) throw new Error("rejected");
      if (!data || data.error) throw new Error("CGI");
      return data;
    } finally {
      clearTimeout(timeout);
      requests.delete(controller);
    }
  }

  async function config() {
    const data = await json("mqtt_config.cgi");
    if (data.ok === false || !Array.isArray(data.devices)) throw new Error("config");
    return roster(data.devices);
  }

  function template(dev) {
    const key = catalogKey(dev);
    if (!catalogs.has(key)) {
      const request = json("mqtt_templates.cgi?name=" + key).then(data => {
        const matches = data.templates?.filter(item => item?.name === dev.template);
        if (data.ok !== true || matches?.length !== 1 || !Array.isArray(matches[0].channels))
          throw new Error("catalog");
        const catalog = matches[0];
        const channels = new Map(catalog.channels.map(ch => [ch.name, ch]));
        if (channels.size !== catalog.channels.length) throw new Error("ambiguous");
        return {catalog, channels};
      }).catch(() => {
        if (catalogs.get(key) === request) catalogs.delete(key);
        return {catalog: null, channels: new Map()};
      });
      catalogs.set(key, request);
    }
    return catalogs.get(key);
  }

  function publish() {
    const devices = [];
    for (const row of rows.values()) {
      const {id, dev} = row;
      devices.push({kind: "wb", id, label: dev.name || model(dev),
        layoutKey: row.binding, row, ...measure(row, staleSeconds)});
      if (!hasLamps(dev) || !lamps) continue;
      for (const [gear, address] of Object.entries(lamps.gears)) {
        const link = row.home?.get(gear);
        const label = link?.name || uiT("Светильник") + " " + address;
        // A colon cannot be part of a WB device id. Commands always use row.id.
        devices.push({kind: "wb", id: id + ":" + gear, label, gear, link,
          layoutKey: row.binding, row, ...lampStatus(row, gear, staleSeconds)});
      }
    }
    onChange(devices);
  }

  // Read the Home roster once per configuration, never once per tile or poll.
  async function readHome(row) {
    const revision = row.homeRevision = (row.homeRevision || 0) + 1;
    try {
      const data = await json("sa02m_alice_api.cgi");
      if (data.ok !== true || !Array.isArray(data.devices?.devices)) throw new Error("home");
      if (revision !== row.homeRevision || rows.get(row.id) !== row) return;
      row.home = new Map(Object.keys(lamps.gears).map(gear =>
        [gear, lamps.link(data.devices.devices, row.id, gear)]));
    } catch (e) {
      if (revision !== row.homeRevision || rows.get(row.id) !== row) return;
      row.home = null;
    }
    publish();
  }

  function stop() {
    generation++;
    cycle++;
    refreshing = false;
    configAt = 0;
    for (const request of requests) request.abort();
    for (const row of rows.values()) {
      row.failed = true;
      row.homeRevision = (row.homeRevision || 0) + 1;
      row.home = row.adding = null;
      if (row.pending) {
        row.feedback = "unknown";
        row.feedbackAt = Date.now();
      }
      row.pending = null;
      row.awaiting = null;
    }
    publish();
  }

  async function sample(row) {
    const data = await json("mqtt_live.cgi?device=" + encodeURIComponent(row.id));
    if (data.device == null || String(data.device) !== row.id || !data.controls ||
        typeof data.controls !== "object" || Array.isArray(data.controls)) throw new Error("sample");
    return data;
  }

  function reconcile(row, live) {
    const {control, target, baseline, deadline} = row.awaiting;
    const expired = row.gear && performance.now() >= deadline;
    // mqtt_live.cgi falls back to retained MQTT while the DALI worker holds
    // COM1. It lacks the observation location and cannot prove success. Keep
    // waiting only if it reports no conflicting identity or lamp error.
    if (row.gear && !expired && live.source === "mqtt" && live.ok === true && live.online !== false &&
        (!own(live.controls, "serial") || live.controls.serial === String(row.dev.wb_serial)) &&
        (!own(live, "poll_location") || (live.poll_location?.com === "COM1" &&
          live.poll_location.addr === row.dev.address)) && clearLampErrors(live, row.gear)) return;
    if (row.gear && row.reconfiguring) return;
    const sampleRow = {...row, live, reconfiguring: false};
    if (expired || !canSet(sampleRow, control, staleSeconds)) {
      row.live = live;
      row.feedback = "unknown";
    } else if (observed(sampleRow, row.gear) > baseline && Number(reading(live, control)) === target) {
      row.live = live;
      row.feedback = "confirmed";
    } else {
      if (observed(sampleRow, row.gear) > baseline) row.live = live;
      return;
    }
    row.pending = row.awaiting = null;
    row.feedbackAt = Date.now();
  }

  async function refresh(forceConfig = false) {
    if (refreshing && !forceConfig) return;
    if (forceConfig) {
      configAt = 0;
      for (const row of rows.values()) row.reconfiguring = true;
    }
    refreshing = true;
    const gen = ++cycle;
    try {
      if (!configAt || Date.now() - configAt >= 30000) {
        const next = await config();
        if (gen !== cycle) return;
        for (const [id, row] of next) {
          row.binding = binding(row);
          const prior = rows.get(id);
          if (prior?.binding === row.binding) {
            prior.dev = row.dev;
            prior.reconfiguring = false;
            next.set(id, prior);
          }
          else Object.assign(row, {failed: true, channels: new Map()});
        }
        rows = next;
        for (const row of rows.values()) {
          if (lamps && hasLamps(row.dev) && !row.conflict && !row.adding) void readHome(row);
        }
        const names = new Set(Array.from(rows.values(), row => catalogKey(row.dev)));
        for (const name of catalogs.keys()) if (!names.has(name)) catalogs.delete(name);
        configAt = Date.now();
        publish();
      }
      const queue = rows.values();
      async function worker() {
        for (const row of queue) {
          if (gen !== cycle) return;
          if (row.conflict || row.adding || row.pending && !(forceConfig && row.awaiting)) continue;
          const revision = row.revision;
          const awaiting = row.awaiting;
          const profile = await template(row.dev);
          if (gen !== cycle) return;
          const live = await sample(row).catch(() => null);
          if (gen !== cycle || revision !== row.revision || awaiting !== row.awaiting) continue;
          Object.assign(row, profile);
          row.failed = !live;
          if (live && awaiting) reconcile(row, live);
          else if (live) row.live = live;
        }
      }
      await Promise.all([worker(), worker()]);
    } catch (e) {
      if (gen !== cycle) return;
      configAt = 0;
      for (const row of rows.values()) row.failed = true;
    } finally {
      if (gen === cycle) {
        refreshing = false;
        publish();
      }
    }
  }

  async function send(event, row, control, target) {
    if (event.isTrusted !== true || !event.currentTarget.isConnected || event.currentTarget.disabled ||
        row.pending || row.adding || rows.get(row.id) !== row) return;
    // Another device can delay the grid repaint. A slider also keeps its
    // draft during a drag. Never reinterpret either gesture on a newer value.
    const previous = displayed.get(event.currentTarget);
    if (!canSet(row, control, staleSeconds) || previous !== reading(row.live, control)) {
      publish();
      return;
    }
    const spec = output(row.dev, row.channels.get(control));
    if (spec.type === 'switch') target = 1 - Number(previous);
    if (!valid(spec, String(target)) || target === Number(previous)) return;
    const gen = generation;
    const revision = row.revision = (row.revision || 0) + 1;
    const current = () => gen === generation && rows.get(row.id) === row &&
      revision === row.revision && row.pending === control;
    row.pending = control;
    row.gear = spec.gear;
    row.feedback = "checking";
    publish();
    let posted = false;
    try {
      const entry = (await config()).get(row.id);
      if (!current()) return;
      if (!entry || entry.conflict || binding(entry) !== row.binding) {
        row.feedback = "error";
        row.failed = true;
        void refresh(true);
        return;
      }
      const before = await sample(row);
      if (!current()) return;
      row.live = before;
      if (!canSet(row, control, staleSeconds) || reading(row.live, control) !== previous)
        throw new Error("changed");
      const init = {method: "POST",
        headers: withCsrfHeaders({"Content-Type": "application/x-www-form-urlencoded"}),
        body: new URLSearchParams({device: row.id, control, value: String(target)}).toString()};
      if (!init.headers["X-SA02M-CSRF"]) throw new Error("csrf");
      posted = true;
      const reply = await json("mqtt_set.cgi", init);
      if (!current()) return;
      if (reply.ok !== true || reply.device != null && String(reply.device) !== row.id ||
          reply.control != null && reply.control !== control || reply.value != null && Number(reply.value) !== target)
        throw new Error("write");
      const baseline = Math.max(observed(row, spec.gear), Number(before.ts) || 0, boardNow(before));
      // DALI levels are reported as a percentage of the nearest nonzero
      // arc-power code. Integer tenths avoid floating-point ties at x.5.
      const code = target ? Math.max(1, Math.round(Math.round(target * 10) * 254 / 1000)) : 0;
      const expected = spec.gear && spec.type === 'range' ? percentOf(code) : target;
      const deadline = performance.now() + 40000;
      row.awaiting = {control, target: expected, baseline, deadline};
      row.feedback = "pending";
      publish();
      // A broker receipt or a new cache-file timestamp is not a bus observation.
      // A serialized DALI write may wait behind an active bus poll and fade.
      // Extend the observation window, never resubmit the command.
      for (let attempt = 0; attempt < (spec.gear ? 27 : 4) && current(); attempt++) {
        await new Promise(resolve => setTimeout(resolve, 1500));
        if (!current()) return;
        if (spec.gear && performance.now() >= deadline) break;
        const live = await sample(row);
        if (!current()) return;
        if (spec.gear && live.source === "cache" && observed({...row, live}, spec.gear) > baseline &&
            Number(reading(live, control)) === expected) {
          const entryNow = (await config()).get(row.id);
          if (!current()) return;
          if (!entryNow || binding(entryNow) !== row.binding) {
            row.failed = true;
            void refresh(true);
            break;
          }
        }
        reconcile(row, live);
        publish();
        if (!current()) return;
      }
      row.feedback = "unknown";
    } catch (e) {
      if (current()) {
        row.failed = true;
        row.feedback = posted && e.message !== "rejected" ? "unknown" : "error";
      }
    } finally {
      if (current()) {
        row.pending = row.awaiting = null;
        row.feedbackAt = Date.now();
        publish();
      }
    }
  }

  function wireRelay(button, row, name) {
    // Polling may repaint a relay between pressing and releasing the button.
    let press = null;
    button.addEventListener("pointerdown", e => {
      if (e.isTrusted && e.isPrimary && e.button === 0) press = {value: displayed.get(button)};
    });
    button.addEventListener("keydown", e => {
      if (!e.isTrusted || (e.key !== " " && e.key !== "Enter")) return;
      if (e.repeat) {
        e.preventDefault();
        return;
      }
      press = {value: displayed.get(button)};
    });
    const cancel = () => { press = null; };
    button.addEventListener("pointercancel", cancel);
    button.addEventListener("blur", cancel);
    button.addEventListener("click", e => {
      if (!e.isTrusted) return;
      const start = press;
      press = null;
      // Assistive technology can issue a trusted, zero-detail click directly.
      if (start ? start.value !== displayed.get(button) : e.detail !== 0) return;
      send(e, row, name);
    });
  }

  async function addLamp(event, row, gear, title) {
    const button = event.currentTarget;
    const label = title.textContent.trim();
    const available = () => rows.get(row.id) === row && button.isConnected &&
      lampStatus(row, gear, staleSeconds).write && !row.pending;
    if (!event.isTrusted || button.disabled || row.adding || !available() ||
        !window.confirm(uiT("Добавить в Дом") + " «" + label + "»?")) return;
    const gen = generation;
    const revision = row.revision = (row.revision || 0) + 1;
    const current = () => gen === generation && rows.get(row.id) === row && row.revision === revision;
    row.adding = gear;
    row.addError = null;
    publish();
    let posted = false;
    try {
      // Do not age the observation behind slower Home CGI work on the ARM.
      // The device document also checks for duplicate receivers under lock.
      const device = await lamps.draft(row.id, gear, label);
      if (!current()) return;
      const configNow = await config();
      if (!current()) return;
      const live = await sample(row);
      if (!current()) return;
      const entry = configNow.get(row.id);
      if (!entry || binding(entry) !== row.binding) {
        row.failed = true;
        void refresh(true);
        return;
      }
      row.live = live;
      const link = row.home?.get(gear);
      if (!link || !available()) throw new Error("binding");
      if (link.conflict || link.id) return;
      const init = {method: "POST", headers: withCsrfHeaders({"Content-Type": "application/json"}),
        body: JSON.stringify({action: "upsert_device", device})};
      if (!init.headers["X-SA02M-CSRF"]) throw new Error("csrf");
      posted = true;
      const reply = await json("sa02m_alice_api.cgi", init);
      if (!current()) return;
      await readHome(row);
      const bound = row.home?.get(gear);
      if (reply.ok !== true || !bound?.id || (reply.device && reply.device.id !== bound.id))
        throw new Error("unconfirmed");
    } catch (error) {
      if (current()) {
        row.addError = {gear, message: posted && error.message !== "rejected"
          ? uiT("Неизвестный результат") : uiT("Не удалось сохранить")};
        if (posted) await readHome(row);
      }
    } finally {
      if (current()) {
        row.adding = null;
        publish();
      }
    }
  }

  function buildLamp(el, body, {gear, row}) {
    el.dataset.gear = gear;
    el.classList.add("wb-lamp");
    const icon = el.querySelector(".w-ico svg");
    const outline = document.createElementNS("http://www.w3.org/2000/svg", "path");
    outline.setAttribute("d", "M9 16c0-3-4-4-4-8a7 7 0 0 1 14 0c0 4-4 5-4 8ZM9 19h6M11 22h2");
    icon?.replaceChildren(outline);
    const title = el.querySelector(".dev-card-title");
    const line = element(body, "div", "wb-lamp-line");
    const power = element(line, "button", "wb-relay");
    power.type = "button";
    power.dataset.control = gear + "_power";
    wireRelay(power, row, power.dataset.control);
    const add = element(line, "button", "btn wb-dali-add");
    add.type = "button";
    add.addEventListener("click", e => addLamp(e, row, gear, title));
    const group = element(body, "label", "wb-level");
    element(group, "span", "");
    const input = element(group, "input", "");
    input.type = "range";
    input.dataset.control = gear + "_level";
    input.min = "0";
    input.max = "100";
    input.step = "0.1";
    const result = element(group, "output", "");
    input.addEventListener("input", () => { result.textContent = input.value + "%"; });
    input.addEventListener("change", e => send(e, row, input.dataset.control, Number(input.value)));
    element(body, "div", "wb-feedback").setAttribute("role", "status");
    element(body, "div", "wb-dali-scenes");
  }

  function updateLamp(card, body, {gear, row, link}) {
    const title = card.querySelector(".dev-card-title").textContent;
    const status = lampStatus(row, gear, staleSeconds);
    const address = lamps.gears[gear];
    body.querySelector(".wb-meta").textContent = model(row.dev) + " · " + address +
      (gear === "dali_da3_u" ? " · " + uiT("Без адреса") : "");
    const blocked = !status.write || !!row.pending || !!row.adding;
    const power = body.querySelector(".wb-relay");
    const value = status.ok ? reading(row.live, power.dataset.control) : null;
    displayed.set(power, value);
    power.disabled = blocked;
    power.setAttribute("aria-pressed", value === null ? "mixed" : String(value === "1"));
    power.textContent = value === null ? "—" : value === "1" ? uiT("Вкл") : uiT("Выкл");
    power.setAttribute("aria-label", title + " · " + uiT("Питание"));
    const input = body.querySelector(".wb-level input");
    input.disabled = blocked;
    input.previousElementSibling.textContent = uiT("Яркость");
    input.setAttribute("aria-label", title + " · " + uiT("Яркость"));
    if (blocked || !input.matches(":active")) {
      const percent = status.ok ? reading(row.live, input.dataset.control) : null;
      displayed.set(input, percent);
      input.value = percent || "0";
      input.nextElementSibling.textContent = percent === null ? "—" : percent + "%";
    }
    const add = body.querySelector(".wb-dali-add");
    add.disabled = blocked || !link || !!link.conflict || !!link.id;
    add.textContent = row.adding === gear ? uiT("Сохранение") : link?.id ? uiT("В Доме")
      : link?.conflict ? uiT("Каналы заняты") : uiT("В Дом");
    const feedback = body.querySelector(".wb-feedback");
    showFeedback(feedback, row, status, row.gear === gear);
    if (!link?.id && !row.adding && !row.pending && status.ok &&
        (row.addError?.gear === gear || row.home === null)) {
      feedback.dataset.state = "error";
      feedback.textContent = row.addError?.gear === gear ? row.addError.message : uiT("Ошибка запроса API Алисы");
    }
    const host = body.querySelector(".wb-dali-scenes");
    if (card.dataset.homeId !== link?.id) host.replaceChildren();
    if (!link?.id) {
      delete card.dataset.homeId;
      return;
    }
    card.dataset.homeId = link.id;
    const isReady = () => card.isConnected && rows.get(row.id) === row &&
      row.home?.get(gear)?.id === link.id && !row.adding && !row.pending &&
      lampStatus(row, gear, staleSeconds).write;
    try {
      window.mountWbDaliScenes?.(host, {deviceId: row.id, gear, homeId: link.id,
        label: link.name || title, online: isReady(), isReady});
    } catch (e) {
      host.textContent = uiT("Ошибка обновления");
    }
  }

  function buildCard(el, d) {
    const body = el.querySelector(".dev-body");
    element(body, "div", "wb-meta");
    if (d.gear) return buildLamp(el, body, d);
    element(body, "div", "wb-relays");
    element(body, "div", "wb-levels");
    element(body, "div", "wb-telemetry");
    element(body, "div", "wb-feedback").setAttribute("role", "status");
    element(body, "div", "wb-dali-host");
  }

  function updateCard(card, d) {
    const row = d.row;
    const {dev, channels} = row;
    const body = card.querySelector(".dev-body");
    if (d.gear) return updateLamp(card, body, d);
    const status = measure(row, staleSeconds);
    const live = status.badIdentity ? null : row.live;
    const meta = [model(dev), endpoint(dev), dev.address == null ? "" : "#" + dev.address,
      dev.wb_serial ? "SN " + dev.wb_serial : reading(live, "serial") ? "SN " + reading(live, "serial") : ""];
    body.querySelector(".wb-meta").textContent = meta.filter(Boolean).join(" · ");
    const relays = body.querySelector(".wb-relays");
    const levels = body.querySelector(".wb-levels");
    const outputs = hasLamps(dev) ? [] : Array.from(channels.values()).filter(ch => output(dev, ch) &&
      (relay.test(ch.name) || own(live?.controls, ch.name)));
    const signature = JSON.stringify(outputs.map(ch => ch.name));
    if (relays.dataset.signature !== signature) {
      relays.dataset.signature = signature;
      relays.replaceChildren();
      levels.replaceChildren();
      for (const {name, type} of outputs) {
        if (type === 'switch') {
          const button = element(relays, "button", "wb-relay");
          button.type = "button";
          button.dataset.control = name;
          wireRelay(button, row, name);
        } else {
          const group = element(levels, "label", "wb-level");
          const label = outputLabel(name);
          element(group, "span", "", label);
          const input = element(group, "input", "");
          input.type = "range";
          input.dataset.control = name;
          input.setAttribute("aria-label", (dev.template.startsWith("wb-mao4") ? uiT("Уровень") : uiT("Яркость")) + " " + label);
          const output = element(group, "output", "");
          input.addEventListener("input", () => { output.textContent = input.value + "%"; });
          input.addEventListener("change", e => send(e, row, name, Number(input.value)));
        }
      }
    }
    for (const el of body.querySelectorAll(".wb-relay, .wb-level input")) {
      const name = el.dataset.control;
      const spec = output(dev, channels.get(name));
      const raw = reading(live, name);
      const value = valid(spec, raw) ? raw : null;
      el.disabled = !!row.pending || !canSet(row, name, staleSeconds);
      if (spec.type === 'switch') {
        displayed.set(el, value);
        const state = value === "1" ? uiT("Вкл") : value === "0" ? uiT("Выкл") : "—";
        const label = outputLabel(name);
        el.textContent = label + " · " + state;
        const title = relay.test(name) ? uiT("Реле") + " " + name.slice(-1) : label;
        el.setAttribute("aria-label", title + " · " + state);
        el.setAttribute("aria-pressed", value === "1" ? "true" : value === "0" ? "false" : "mixed");
      } else if (el.disabled || !el.matches(":active")) {
        displayed.set(el, value);
        el.min = String(spec.min);
        el.max = String(spec.max);
        el.step = String(spec.step);
        el.value = value ?? el.min;
        el.nextElementSibling.textContent = value == null ? "—" : value + "%";
      }
    }
    paintTelemetry(body, {...row, live});
    showFeedback(body.querySelector(".wb-feedback"), row, status, !hasLamps(dev));
    if (isDali(dev.template) && dev.wb_dali_gears !== true) {
      const host = body.querySelector(".wb-dali-host");
      const sample = !row.failed && row.live || {device: row.id, ok: false, controls: {}, errors: {}};
      try {
        window.mountWbDali?.(host, {device: dev, live: sample, online: status.write});
      } catch (e) {
        host.textContent = uiT("Ошибка обновления");
      }
    }
  }

  function showFeedback(feedback, row, status, active) {
    const message = {checking: uiT("Ожидание…"), pending: uiT("Ожидание подтверждения с шины"), confirmed: uiT("Подтверждено чтением"),
      error: uiT("Ошибка чтения или записи"), unknown: uiT("Неизвестный результат")};
    if (active && !status.ok && row.feedback === "confirmed") row.feedback = "info";
    const state = active && (row.pending || Date.now() - row.feedbackAt < 10000) ? row.feedback : "info";
    feedback.dataset.state = state;
    feedback.textContent = message[state] || (status.badIdentity ? uiT("Идентификация не подтверждена")
      : !status.ok ? uiT("Опрос не подтверждён") : !row.catalog ? uiT("Каналы шаблона недоступны")
      : !status.write ? uiT("Только чтение") : "");
  }

  return {refresh, stop, buildCard, updateCard};
}
