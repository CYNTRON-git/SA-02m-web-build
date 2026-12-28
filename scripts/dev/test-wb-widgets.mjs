// comment-mutation-proof-exempt: real bundled UI, Chromium gestures and intercepted HTTP responses.
// Run from the repository root with node scripts/dev/test-wb-widgets.mjs.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { execFileSync } from 'node:child_process';

const origin = 'http://sa02m.test';
const web = new URL('../../www/network_config/', import.meta.url);
const index = await readFile(new URL('index.html', web), 'utf8');
const html = index.includes('static/css/wb-widgets.css') ? index
  : index.replace('</head>', '<link rel="stylesheet" href="static/css/wb-widgets.css"></head>');
const csrf = '5b'.repeat(32);
const now = () => Date.now() / 1000;
const device = (id, template, address) => ({
  id, type: 'template', template, port: '/dev/COM1', address, wb_serial: 4000000000 + address,
});
const rack = device('rack.north', 'wb-mr6c', 31);
const led = device('lighting', 'wb-led', 32);
const dali = device('dali-west', 'wb-dali', 33);
const sensor = device('air', 'wb-msw_v4', 34);
const other = device('rack.south', 'wb-mr6c', 35);
const channels = (count, fn) => Array.from({length: count}, (_, i) => fn(i + 1));
const fields = {
  'wb-mr6c': {
    ...Object.fromEntries(channels(6, i => ['relay_' + i, String((i + 1) % 2)])),
    input_1: '1', supply_voltage: '24.3', mcu_temperature: '37.2',
  },
  'wb-led': {
    ...Object.fromEntries(channels(4, i => ['channel_' + i + '_brightness', String(15 * i)])),
    board_temperature: '32', input_1: '0',
  },
  'wb-dali': {
    ...Object.assign({}, ...channels(3, i => ({
      ['bus_' + i + '_temperature']: String(30 + i),
      ['bus_' + i + '_powered']: '1', ['bus_' + i + '_state']: '1',
      ['bus_' + i + '_power_supply_status']: '1', ['bus_' + i + '_overheat']: i === 2 ? '1' : '0',
    }))),
    input_1: '1', front_panel_button_1: '0', front_panel_button_1_single_press_counter: '17',
  },
  'wb-msw_v4': {temperature: '23.5', humidity: '45'},
};
const catalog = {
  'wb-mr6c': 'WB-MR6C', 'wb-led': 'WB-LED', 'wb-dali': 'WB-DALI3', 'wb-msw_v4': 'WB-MSW v.4',
};
// Project the firmware's own factory catalog exactly as mqtt_templates.cgi does.
// Keep only its command channels; the synthetic samples below select a mode.
const factory = JSON.parse(execFileSync('python3', ['-IB', '-c', `
from pathlib import Path
import json, re, sys
sys.path.insert(0,'opt/sa02m-modbus-mqtt')
import wb_profile
from bridge_template_channels import channel_catalog
rules = Path("www/network_config/cgi-bin/lib_mqtt_write_controls.sh").read_text()
pattern = re.search("MQTT_WEB_WRITE_PATTERN='([^']+)'", rules)[1]
out = {}
for name, meta in wb_profile.index().items():
    path = Path("opt/sa02m-modbus-mqtt/templates/config-" + name + ".json")
    channels = [dict(c, web_write=True) for c in channel_catalog(json.loads(path.read_text()))
                if not c['readonly'] and re.fullmatch(pattern, c['name'])]
    if channels:
        out[name] = dict(name=name, title=meta['title'], device_type=name, wb=True, channels=channels)
print(json.dumps(out))
`], {cwd: new URL('../../', import.meta.url)}));
const actualProfiles = new Set();
function profile(name) {
  if (actualProfiles.has(name)) return factory[name];
  const keys = ['serial', ...Object.keys(fields[name])];
  return {name, title: catalog[name], device_type: name, wb: true, channels: keys.map(key => {
    const range = key.endsWith('_brightness');
    const output = range || /^relay_/.test(key);
    const binary = /^(relay_\d+|input_\d+|front_panel_button_\d+|bus_\d+_(powered|state|power_supply_status|overheat))$/.test(key);
    return {
      name: key, title: key.replaceAll('_', ' '), type: range ? 'range' : binary ? 'switch' : 'value',
      readonly: !output, web_write: output && key !== 'channel_4_brightness',
      ...(range ? {min: 0, max: 100} : {}),
    };
  })};
}
function sample(d) {
  return {
    ok: true, device: d.id, source: 'cache', ts: now(), observed_at: now() - 1,
    poll_location: {com: 'COM1', addr: d.address}, errors: {}, units: {},
    controls: {serial: String(d.wb_serial), ...fields[d.template]},
  };
}
const native = {
  ok: true, available: [],
  dtv: [{id: 'climate', kind: 'dtv', label: 'DTV', ok: true, age_s: 1, room_temp: 21.5}],
  ce: [{id: 'meter', kind: 'ce', label: 'CE', ok: true, age_s: 1, voltage: {a: 231.2}}],
  mr: [{id: 'analog', kind: 'mr', label: 'MR', ok: true, age_s: 1, ai_count: 6,
    channels: [{ch: 1, enabled: true, sensor_code: 1, unit: '°C', value: 28.5}]}],
};
let devices = [rack, led, dali, sensor];
let apiUp = false;
let apiCalls = 0;
let postOk = true;
let holdLed;
const live = new Map([...devices, other].map(d => [d.id, sample(d)]));
const details = new Map();
const reads = new Map();
const writes = [];
const errors = [];
const modules = [];
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM_PATH || undefined,
  args: ['--single-process', '--no-zygote', '--disable-gpu', '--disable-background-networking',
    '--disable-component-update', '--no-first-run', '--disable-sync', '--host-resolver-rules=MAP * ~NOTFOUND'],
});
try {
  const page = await browser.newPage({viewport: {width: 1440, height: 1000}, serviceWorkers: 'block'});
  page.setDefaultTimeout(7000);
  page.on('pageerror', e => errors.push(e.message));
  await page.context().addCookies([
    {name: 'session_token', value: 'fixture', url: origin},
    {name: 'sa02m_csrf', value: csrf, url: origin},
  ]);
  await page.route('**/*', async route => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    const json = (body, status = 200) => route.fulfill({status, json: body});
    if (url.origin !== origin) {
      errors.push('Unexpected origin ' + url.origin);
      return route.abort();
    }
    if (path === '/cgi-bin/mqtt_set.cgi') {
      const form = Object.fromEntries(new URLSearchParams(req.postData()));
      writes.push({method: req.method(), csrf: req.headers()['x-sa02m-csrf'], form});
      return json(postOk ? {ok: true, ...form, value: Number(form.value)} : {ok: false, error: 'publish_failed'});
    }
    if (path === '/api/devices') {
      apiCalls++;
      return apiUp ? json(native) : json({ok: false}, 503);
    }
    if (path === '/api/devices/events') return json({ok: true, events: []});
    if (path === '/cgi-bin/mqtt_config.cgi') return json({devices});
    if (path === '/cgi-bin/mqtt_templates.cgi') {
      const name = url.searchParams.get('name');
      if (!name) return json({ok: true, templates: Object.keys(catalog).map(k => ({
        name: k, wb: true, lazy: true, title: catalog[k], device_type: k,
      }))});
      details.set(name, (details.get(name) || 0) + 1);
      return json({ok: true, templates: Object.hasOwn(catalog, name) ? [profile(name)] : []});
    }
    if (path === '/cgi-bin/mqtt_live.cgi') {
      const id = url.searchParams.get('device');
      reads.set(id, (reads.get(id) || 0) + 1);
      if (id === led.id && holdLed) await holdLed;
      return json(live.get(id) || {ok: false, controls: {}});
    }
    if (path.startsWith('/api/') || path.startsWith('/cgi-bin/')) return json({});
    if (path.endsWith('/wb-widgets.js')) modules.push(url.searchParams.get('v'));
    if (path === '/index.html') return route.fulfill({contentType: 'text/html', body: html});
    if (path.startsWith('/static/')) {
      const file = new URL('.' + path, web);
      if (file.href.startsWith(web.href)) return route.fulfill({path: fileURLToPath(file)});
    }
    return route.fulfill({status: 404, body: ''});
  });

  const cards = page.locator('#dev-grid .dev-card--wb');
  const card = d => page.locator('#dev-grid .dev-card[data-device-id="' + d.id + '"]');
  const relay = (i = 1, d = rack) => card(d).locator('.wb-relay[data-control="relay_' + i + '"]');
  const level = i => card(led).locator('input[type=range][data-control="channel_' + i + '_brightness"]');
  const feedback = (d, state) => card(d).locator('.wb-feedback[data-state="' + state + '"]');
  const refresh = () => page.evaluate(() => window.wbWidgetsRefresh());
  const noCommands = async d => assert.equal(
    await card(d).locator('.dev-body [data-control]:enabled').count(), 0, 'Unsafe controls on ' + d.id,
  );

  await page.goto(origin + '/index.html');
  assert.deepEqual(modules, [], 'WB should be lazy');
  await page.evaluate(() => window.switchTab('devices'));
  await relay().and(page.locator(':enabled')).waitFor();
  await page.waitForFunction(() => document.querySelectorAll('#dev-grid .dev-card--wb .dev-pill.ok').length === 4);
  assert.ok(apiCalls > 0, 'Devices API outage was exercised');
  assert.equal(modules.length, 1);
  assert.ok(modules[0], 'Versioned lazy import');
  assert.equal(await cards.count(), 4);
  assert.equal(await page.locator('.dev-card--wb').count(), 4);
  assert.equal(await page.locator('#dev-empty').isVisible(), false);
  assert.equal(await card(rack).locator('.wb-relay').count(), 6);
  assert.equal(await relay().getAttribute('aria-pressed'), 'false');
  assert.equal(await relay(2).getAttribute('aria-pressed'), 'true');
  assert.equal(await level(1).inputValue(), '15');
  assert.equal(await level(4).and(page.locator(':enabled')).count(), 0, 'Catalog denied channel 4');
  assert.match(await card(rack).innerText(), /24[.,]3/);
  assert.match(await card(sensor).innerText(), /23[.,]5/);
  await noCommands(sensor);
  await noCommands(dali);
  for (const i of [1, 2, 3]) {
    const bus = card(dali).locator('[data-key="bus_' + i + '_temperature"]');
    assert.equal(await bus.locator('.dev-kpi-val').textContent(), String(30 + i));
    assert.match(await bus.locator('[data-key$="_powered"]').textContent(), /1$/);
    assert.equal(await bus.locator('.wb-alarm').count(), i === 2 ? 1 : 0);
  }
  await card(dali).locator('.wb-signals [data-key=input_1].is-on').waitFor();
  await card(dali).locator('.wb-signals [data-key=front_panel_button_1]').waitFor();
  assert.deepEqual(errors, []);
  console.log('PASS saved WB devices, DALI diagnostics and offline devices API');

  await page.evaluate(() => {
    window.probe = {calls: [], changed: false};
    window.mountWbDali = (host, {device, live, online}) => {
      const p = window.probe;
      p.host ||= host;
      if (p.host !== host) p.changed = true;
      p.name = device.name;
      p.calls.push([device.id, live.device, online, device.address]);
    };
  });
  await refresh();
  devices[2] = {...dali, name: 'West hall'};
  await refresh();
  assert.equal(await card(dali).locator('.dev-card-title').textContent(), 'West hall');
  assert.ok(await page.evaluate(() => window.probe.name === 'West hall' && !window.probe.changed
    && window.probe.host.isConnected), 'A display name change replaced the DALI host');
  for (const [width, theme] of [[390, 'light'], [1440, 'dark']]) {
    await page.evaluate(t => { document.documentElement.dataset.theme = t; }, theme);
    await page.setViewportSize({width, height: 1000});
    await refresh();
    const overflow = await cards.evaluateAll(nodes => nodes.filter(el => {
      const r = el.getBoundingClientRect();
      return !r.width || r.left < -1 || r.right > innerWidth + 1 || el.scrollWidth > el.clientWidth + 2;
    }).map(el => el.dataset.deviceId));
    assert.deepEqual(overflow, [], 'WB bounds at ' + width);
  }
  const probe = await page.evaluate(() => ({
    calls: window.probe.calls, changed: window.probe.changed, attached: window.probe.host?.isConnected,
  }));
  assert.ok(probe.calls.length >= 3 && probe.attached && !probe.changed, JSON.stringify(probe));
  assert.deepEqual(probe.calls.at(-1), [dali.id, dali.id, true, dali.address]);
  assert.equal(await card(dali).locator('.wb-dali-host').count(), 1);
  assert.deepEqual(writes, []);

  await relay().evaluate(el => el.click());
  await level(1).evaluate(el => {
    el.value = '83';
    el.dispatchEvent(new Event('change', {bubbles: true}));
  });
  assert.equal(await cards.locator('.wb-feedback:is([data-state=checking],[data-state=pending])').count(), 0);
  await refresh();
  assert.deepEqual(writes, [], 'Programmatic events must never write');
  const sampleBefore = live.get(rack.id);
  const receipt = page.waitForResponse(r => new URL(r.url()).pathname === '/cgi-bin/mqtt_set.cgi');
  await relay().click();
  await receipt;
  await feedback(rack, 'pending').waitFor();
  assert.equal(await relay().isDisabled(), true);
  assert.deepEqual(writes, [{method: 'POST', csrf, form: {device: rack.id, control: 'relay_1', value: '1'}}]);
  assert.equal(await relay().getAttribute('aria-pressed'), 'false', 'Publication is not a relay reading');
  // Echo from an unchanged bus observation must not confirm the command.
  sampleBefore.controls.relay_1 = '1';
  sampleBefore.ts = now();
  const initialReads = reads.get(rack.id);
  const staleResponse = await page.waitForResponse(r => {
    const url = new URL(r.url());
    return url.pathname.endsWith('/mqtt_live.cgi') && url.searchParams.get('device') === rack.id;
  });
  await staleResponse.finished();
  await new Promise(resolve => setTimeout(resolve, 200));
  assert.ok(reads.get(rack.id) > initialReads);
  assert.equal(await relay().getAttribute('aria-pressed'), 'false', 'An unobserved echo changed the relay');
  assert.equal(await feedback(rack, 'confirmed').count(), 0, 'An old observation was accepted');
  assert.ok(await feedback(rack, 'pending').isVisible(), 'Await a later observation');
  await refresh();
  assert.ok(await feedback(rack, 'pending').isVisible(), 'A config refresh cancelled readback');
  assert.ok(await relay().isDisabled());
  assert.equal(await relay().getAttribute('aria-pressed'), 'false');
  sampleBefore.observed_at = sampleBefore.ts = now();
  await feedback(rack, 'confirmed').waitFor();
  assert.equal(await relay().getAttribute('aria-pressed'), 'true');
  postOk = false;
  await level(1).press('ArrowRight');
  await feedback(led, 'error').waitFor();
  assert.deepEqual(writes[1], {method: 'POST', csrf, form: {device: led.id, control: 'channel_1_brightness', value: '16'}});
  console.log('PASS gestures, CSRF, independent readback and rejected brightness write');

  await page.context().clearCookies({name: 'sa02m_csrf'});
  assert.equal(await page.evaluate(() => window.getSa02mCsrfToken()), '');
  await relay(2).click();
  await feedback(rack, 'error').waitFor();
  assert.equal(writes.length, 2, 'POST without a session token');
  await page.context().addCookies([{name: 'sa02m_csrf', value: csrf, url: origin}]);

  devices.push(other);
  await refresh();
  assert.equal(await cards.count(), 5);
  assert.equal(details.get(rack.template), 1, 'Duplicate catalog reads');
  const second = live.get(other.id);
  second.controls.serial = '9999';
  await refresh();
  await noCommands(other);
  second.controls.serial = String(other.wb_serial);
  second.ok = false;
  await refresh();
  await noCommands(other);
  assert.equal(await card(other).locator('.dev-pill.ok').count(), 0);
  second.ok = true;
  second.source = 'mqtt';
  await refresh();
  await noCommands(other);
  second.source = 'cache';
  second.poll_location = {com: 'COM2', addr: other.address};
  await refresh();
  await noCommands(other);
  second.poll_location = {com: 'COM1', addr: other.address + 1};
  await refresh();
  await noCommands(other);
  delete second.poll_location;
  await refresh();
  await noCommands(other);
  second.poll_location = {com: 'COM1', addr: other.address};

  const localLocation = second.poll_location;
  const gateway = {...other, transport: 'rtu_tcp', host: '192.0.2.17'};
  delete gateway.port;
  devices[4] = gateway;
  second.poll_location = {host: gateway.host, addr: gateway.address};
  await refresh();
  assert.ok(await relay(1, gateway).isEnabled(), 'The implicit RTU-over-TCP port is usable');
  const collision = {...gateway, id: 'rack.duplicate', wb_serial: 4000000037, tcp_port: 4001};
  devices.push(collision);
  live.set(collision.id, {...sample(collision), poll_location: {...second.poll_location}});
  await refresh();
  await noCommands(gateway);
  await noCommands(collision);
  devices.pop();
  live.delete(collision.id);
  devices[4] = other;
  second.poll_location = localLocation;
  second.observed_at = now() - 90;
  await refresh();
  await noCommands(other);
  second.observed_at = now();
  delete second.controls.relay_1;
  await refresh();
  assert.equal(await relay(1, other).and(page.locator(':enabled')).count(), 0);
  assert.ok(await relay(2, other).isEnabled());
  second.controls.relay_1 = '0';
  second.errors.relay_1 = 'r';
  await refresh();
  assert.ok(await relay(1, other).isDisabled(), 'A cached value must not mask a channel read error');
  assert.ok(await relay(2, other).isEnabled(), 'An unrelated relay should remain usable');
  delete second.errors.relay_1;
  await refresh();
  assert.ok(await relay(1, other).isEnabled(), 'The relay should recover after the error clears');
  devices[4] = {...other, wb_serial: undefined};
  await refresh();
  await noCommands(other);
  devices[4] = other;
  devices.push({...other, address: 36, wb_serial: 4000000036});
  await refresh();
  assert.ok(await card(other).count() <= 1, 'Duplicate device ID');
  await noCommands(other);
  devices[5] = {id: 'native-collision', type: 'dtv', port: '/dev/COM1', address: other.address};
  await refresh();
  await noCommands(other);
  devices = devices.slice(0, 4);
  await refresh();
  assert.equal(await card(other).count(), 0);
  console.log('PASS add/remove, catalog reuse and unsafe channel or identity changes');

  // The first worker has read a new relay state while the second is blocked.
  // A click on the old face must not invert the state invisible to the user.
  assert.equal(await relay().getAttribute('aria-pressed'), 'true');
  sampleBefore.controls.relay_1 = '0';
  sampleBefore.ts = sampleBefore.observed_at = now();
  let releaseLed;
  holdLed = new Promise(resolve => { releaseLed = resolve; });
  const nextWorkerRead = page.waitForRequest(req => {
    const url = new URL(req.url());
    return url.pathname.endsWith('/mqtt_live.cgi') && url.searchParams.get('device') === dali.id;
  });
  const delayed = refresh();
  try {
    await nextWorkerRead;
    if (await relay().getAttribute('aria-pressed') === 'true') {
      await relay().click({force: true});
      await page.waitForFunction(() => !document.querySelector('[data-device-id="rack.north"] .wb-feedback[data-state=checking]'));
    }
  } finally {
    releaseLed();
    holdLed = null;
    await delayed;
  }
  assert.equal(await relay().getAttribute('aria-pressed'), 'false');
  assert.equal(writes.length, 2, 'Clicked stale relay while waiting for another device');

  // A click starts before pointerup. Do not reinterpret it on a different reading.
  assert.ok(await relay().isEnabled());
  await relay().hover();
  await page.mouse.down();
  try {
    sampleBefore.controls.relay_1 = '1';
    sampleBefore.ts = sampleBefore.observed_at = now();
    await refresh();
    assert.equal(await relay().getAttribute('aria-pressed'), 'true');
  } finally {
    await page.mouse.up();
  }
  await page.waitForFunction(() =>
    !document.querySelector('[data-device-id="rack.north"] .wb-feedback[data-state=checking]'));
  assert.equal(writes.length, 2, 'A relay changed between pointerdown and pointerup');

  page.once('dialog', dialog => dialog.accept('North relay'));
  await card(rack).locator('[data-role=rename]').click();
  await page.evaluate(() => window.switchTab('system'));
  apiUp = true;
  devices = [rack, dali];
  await page.evaluate(() => window.switchTab('devices'));
  await page.waitForFunction(() => document.querySelectorAll('#dev-grid .dev-card').length === 5
    && document.querySelectorAll('#dev-grid .dev-card--wb').length === 2);
  assert.equal(await card(led).count(), 0);
  assert.equal(await card(rack).locator('.dev-card-title').textContent(), 'North relay');
  for (const [kind, key, value] of [['dtv', 'temp', '21.5'], ['ce', 'ua', '231.2'], ['mr', 'ai_1', '28.5']]) {
    const field = page.locator('#dev-grid [data-kind="' + kind + '"] [data-f="' + key + '"]');
    assert.equal(Number(await field.textContent()), Number(value));
  }
  assert.equal(writes.length, 2);
  assert.deepEqual(errors, []);
  console.log('PASS tab re-entry, persisted name and DTV, CE, MR readings alongside WB');

  devices = [];
  await refresh();
  const profiles = Object.values(factory);
  assert.equal(profiles.length, 14);
  let targets = 0;
  for (const [i, item] of profiles.entries()) {
    const d = device('device' + i, item.name, 45 + i);
    actualProfiles.add(item.name);
    catalog[item.name] = item.title;
    fields[item.name] = Object.fromEntries(item.channels.map(ch =>
      [ch.name, ch.type === 'switch' ? '0' : ch.scale === 0.1 ? '17.2' : '22']));
    live.set(d.id, sample(d));
    devices.push(d);
    targets += item.channels.length;
  }
  assert.equal(targets, 111);
  await refresh();
  for (const d of devices) {
    const controls = await card(d).locator('[data-control]:enabled').evaluateAll(nodes =>
      Object.fromEntries(nodes.map(n => [n.dataset.control, [n.type, n.step]])));
    const expected = Object.fromEntries(factory[d.template].channels.map(ch =>
      [ch.name, ch.type === 'switch' ? ['button', undefined] : ['range', String(ch.scale)]]));
    assert.deepEqual(controls, expected, d.template);
  }
  console.log('PASS all 111 output shapes from 14 actual command profiles across alternative modes');
  const current = devices.find(d => d.template === 'wb-mao4-20ma-fw-2.9');
  const record = live.get(current.id);
  const slider = card(current).locator('[data-control=channel_1_level]');
  const bit = card(current).locator('[data-control=channel_1]');
  assert.equal(await slider.inputValue(), '17.2');
  postOk = true;
  await slider.press('ArrowRight');
  await feedback(current, 'pending').waitFor();
  assert.deepEqual(writes.at(-1).form, {device: current.id, control: 'channel_1_level', value: '17.3'});
  record.controls.channel_1_level = '17.3';
  record.observed_at = record.ts = now();
  await refresh();
  await feedback(current, 'confirmed').waitFor();
  await bit.click();
  await feedback(current, 'pending').waitFor();
  assert.deepEqual(writes.at(-1).form, {device: current.id, control: 'channel_1', value: '1'});
  record.controls.channel_1 = '1';
  record.observed_at = record.ts = now();
  await refresh();
  await feedback(current, 'confirmed').waitFor();
  assert.equal(await bit.getAttribute('aria-pressed'), 'true');
  record.controls.channel_1_level = '17.31';
  record.controls.channel_1 = '2';
  await refresh();
  assert.ok(await slider.isDisabled());
  assert.ok(await bit.isDisabled());
  delete record.controls.channel_1;
  delete record.controls.channel_1_level;
  await refresh();
  assert.equal(await slider.count(), 0);
  assert.equal(await bit.count(), 0);
  assert.equal(writes.length, 4);
  console.log('PASS MAO4-20mA tenth-percent command, binary switch, independent readback and unavailable mode');

  devices = [current];
  record.controls.channel_1 = '0';
  record.controls.channel_1_level = '17.3';
  record.observed_at = record.ts = now();
  await page.evaluate(() => window.switchTab('mqtt'));
  const header = page.locator('#mqtt-accordion .mqtt-accordion-header');
  await header.click();
  const channel = name => page.locator('#mqtt-accordion [data-wb-conditional]')
    .filter({has: page.locator('[data-live="' + current.id + ':' + name + '"]')}).locator('input[type=number]');
  const entry = channel('channel_1_level');
  await entry.and(page.locator(':enabled')).waitFor();
  assert.equal(await entry.getAttribute('step'), '0.1');
  assert.equal(await entry.getAttribute('max'), '100');
  assert.equal(await channel('channel_1').getAttribute('max'), '1');
  await entry.fill('63.37');
  await entry.press('Enter');
  assert.equal(writes.length, 4);
  await entry.fill('63.3');
  const response = page.waitForResponse(r => new URL(r.url()).pathname === '/cgi-bin/mqtt_set.cgi');
  await entry.press('Enter');
  await response;
  assert.deepEqual(writes.at(-1).form, {device: current.id, control: 'channel_1_level', value: '63.3'});
  devices = [{...current, wb_serial: 999}];
  await entry.fill('12.3');
  await entry.press('Enter');
  await page.locator('#mqtt-toast').filter({hasText: /Идентификация не подтверждена|Identity.*not/i}).waitFor();
  assert.equal(writes.length, 5, 'Changed YAML binding rejected before POST');
  devices = [current];
  record.controls.serial = '999';
  await entry.and(page.locator(':disabled')).waitFor();
  record.controls.serial = String(current.wb_serial);
  await entry.and(page.locator(':enabled')).waitFor();
  delete record.controls.channel_1_level;
  await entry.and(page.locator(':disabled')).waitFor();
  assert.equal(writes.length, 5);
  assert.deepEqual(errors, []);
  console.log('PASS MQTT decimal step, invalid resolution, serial mismatch and retired MAO level');
} finally {
  await browser.close();
}
