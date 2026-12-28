// comment-mutation-proof-exempt: Chromium gestures and the production catalog, inventory and device validator.
// Run from the repository root. Set WB_LAMP_PREVIEW to save geometry and screenshots.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {mkdir, writeFile} from 'node:fs/promises';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {chromium} from 'playwright';

const web = new URL('../../www/network_config/', import.meta.url);
const root = new URL('../../', import.meta.url);
const origin = 'http://sa02m.test';
const preview = process.env.WB_LAMP_PREVIEW;
const csrf = 'ab'.repeat(32);
const now = () => Date.now() / 1000;
const gears = ['dali_da1_0', 'dali_da1_1', 'dali_da3_u'];
const parent = {id: 'wb-dali-COM1-146', type: 'template', template: 'wb-dali', transport: 'rtu',
  port: '/dev/COM1', address: 146, baudrate: 9600, stopbits: 2, wb_serial: 486846, wb_dali_gears: true};
const live = {device: parent.id, ok: true, source: 'cache', poll_location: {com: 'COM1', addr: 146},
  ts: now(), observed_at: now() - 1, controls: {serial: '486846'}, errors: {}};

function observe(gear, code, timestamp = now()) {
  live.controls[gear + '_power'] = code ? '1' : '0';
  live.controls[gear + '_level'] = String(Math.round(code * 1000 / 254) / 10);
  live.controls[gear + '_code'] = String(code);
  live.controls[gear + '_observed_at'] = String(timestamp);
}
for (const n of [1, 2, 3]) {
  for (const [key, value] of Object.entries({temperature: 30 + n, powered: 1, power_supply_status: 1, state: 1, overheat: 0}))
    live.controls['bus_' + n + '_' + key] = String(value);
  observe(gears[n - 1], [0, 127, 201][n - 1], now() - 2);
}

function python(code, data) {
  return execFileSync('python3', ['-IB', '-c', code], {cwd: root, input: JSON.stringify(data), encoding: 'utf8'});
}
const bridge = 'opt/sa02m-modbus-mqtt';
const head = `
import sys, os, json, pathlib, re
from unittest.mock import patch
sys.path[:0] = ['${bridge}', 'opt/sa02m-alice']
from sa02m_alice.config import wb_inventory as wb
cgi = pathlib.Path('www/network_config/cgi-bin')
policy = cgi / 'lib_mqtt_write_controls.sh'
pattern = re.search("MQTT_WEB_WRITE_PATTERN='([^']+)'", policy.read_text())[1]
`;
const catalog = JSON.parse(python(head + `
sys.argv = ['-', '${bridge}/templates', '${bridge}', pattern]
os.environ.update(QUERY_STRING='name=wb-dali&gears=1', SA02M_WB_TEMPLATES_DIR=sys.argv[1])
exec((cgi / 'mqtt_templates.cgi').read_text().split("<<'PYEOF'")[1].split('PYEOF')[0])
`, {}));
const inventory = JSON.parse(python(head + `
device, live = json.load(sys.stdin)
with patch.object(wb, '_WRITE_POLICY', policy):
    print(json.dumps(list(wb.catalogue([device], {device['id']: live}).values())))
`, [parent, live]));
const channels = inventory[0].channels;
assert.equal(inventory[0].wb_status, 'ready');
assert.equal(channels.do.length, 3);
assert.equal(channels.ao.length, 3);
assert.equal(catalog.templates[0].channels.filter(ch => ch.web_write).length, 6);

const errors = [], commands = [], saves = [], saved = [], geometry = [];
const scenes = [], sceneOps = [];
const devices = [parent];
let reject = false, failHome = false, fallback = false;

const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM_PATH || undefined,
  args: ['--single-process', '--no-zygote', '--disable-gpu', '--disable-background-networking',
    '--disable-component-update', '--no-first-run', '--disable-sync', '--host-resolver-rules=MAP * ~NOTFOUND'],
});
try {
  const page = await browser.newPage({viewport: {width: 1440, height: 1000}, serviceWorkers: 'block'});
  page.on('pageerror', e => errors.push(e.message));
  page.setDefaultTimeout(6000);
  await page.context().addCookies([
    {name: 'session_token', value: 'fixture', url: origin}, {name: 'sa02m_csrf', value: csrf, url: origin},
  ]);
  await page.context().route('**/*', async route => {
    const req = route.request(), url = new URL(req.url()), path = url.pathname;
    const send = json => route.fulfill({json});
    if (origin !== url.origin || path === '/cgi-bin/wb_dali.cgi') {
      errors.push('Unexpected request ' + path);
      return route.abort();
    }
    if (req.method() === 'POST' && req.headers()['x-sa02m-csrf'] !== csrf) errors.push('Missing CSRF');
    if (path === '/cgi-bin/mqtt_config.cgi') return send({devices});
    if (path === '/cgi-bin/mqtt_templates.cgi') {
      if (url.searchParams.get('gears') === '1' && url.searchParams.get('name') === 'wb-dali') return send(catalog);
      return send({ok: true, templates: []});
    }
    if (path === '/cgi-bin/mqtt_live.cgi') {
      if (url.searchParams.get('device') !== parent.id) errors.push('Wrong live device');
      if (fallback) return send({ok: true, source: 'mqtt', device: parent.id,
        controls: live.controls, errors: live.errors, units: {}, ts: now()});
      return send(live);
    }
    if (path === '/cgi-bin/mqtt_set.cgi' && req.method() === 'POST') {
      const form = Object.fromEntries(new URLSearchParams(req.postData()));
      commands.push(form);
      return send(reject ? {ok: false, error: 'publish_failed'} : {ok: true, ...form});
    }
    if (path === '/cgi-bin/sa02m_alice_topics.cgi') return send({ok: true, devices: inventory});
    if (path === '/cgi-bin/wb_scenes.cgi') {
      const {gear, home, parent: id, op, name, value} = req.postDataJSON();
      if (gear !== gears[0] || home !== saved[0].id || id !== parent.id) errors.push('Bad scene receiver');
      sceneOps.push(op);
      if (op === 'create') scenes.push({id: 'scene-1', name, value, enabled: true});
      if (op === 'delete') scenes.pop();
      if (op === 'run') {
        observe(gear, 127);
        return send({ok: true, queued: true, id: scenes[0].id, value: scenes[0].value});
      }
      return send({ok: true, scenes});
    }
    if (path === '/cgi-bin/sa02m_alice_api.cgi') {
      if (req.method() === 'GET') return send(failHome ? {ok: false} : {ok: true, devices: {devices: saved, rooms: []}});
      const body = req.postDataJSON();
      saves.push(body);
      const lamp = structuredClone(body.device);
      lamp.id = 'lamp-' + (saved.length + 1);
      for (const cap of lamp.capabilities) delete cap.wb_rebind;
      saved.push(lamp);
      return send({ok: true, device: lamp});
    }
    if (req.method() !== 'GET') errors.push(req.method() + ' ' + path);
    if (path.startsWith('/api/') || path.startsWith('/cgi-bin/')) return send({ok: true});
    if (path === '/index.html' || path.startsWith('/static/')) {
      const file = new URL('.' + path, web);
      if (file.href.startsWith(web.href)) return route.fulfill({path: fileURLToPath(file)}).catch(() => route.abort());
    }
    return route.abort();
  });
  await page.goto(origin + '/index.html');
  await page.evaluate(() => {
    window.mountWbDali = () => { throw new Error('Unexpected old widget'); };
    const original = window.mountWbDaliScenes;
    window.sceneHooks = {};
    window.mountWbDaliScenes = (host, opts) => {
      window.sceneHooks[opts.gear] = {host, opts};
      original?.(host, opts);
    };
    window.switchTab('devices');
  });
  const card = i => page.locator('#dev-grid .wb-lamp[data-gear="' + gears[i] + '"]');
  const power = i => card(i).locator('.wb-relay');
  const level = i => card(i).locator('.wb-level input');
  const add = i => card(i).locator('.wb-dali-add');
  const feedback = (i, state) => card(i).locator('.wb-feedback[data-state="' + state + '"]');
  const refresh = () => page.evaluate(() => window.wbWidgetsRefresh());
  const enabled = selector => selector.and(page.locator(':enabled')).waitFor();
  const selectHome = async (i, accept) => {
    page.once('dialog', dialog => accept ? dialog.accept() : dialog.dismiss());
    await add(i).click();
  };
  await enabled(add(0));
  const gateway = page.locator('#dev-grid [data-device-id="' + parent.id + '"]');
  assert.equal(await gateway.locator('.wb-buses .dev-kpi').count(), 3);
  assert.equal(await gateway.locator('[data-control], .wb-dali-host:not(:empty)').count(), 0);
  assert.equal(await page.locator('#dev-grid .dev-card--wb').count(), 4);
  for (const i of [0, 1, 2]) {
    assert.equal(await power(i).getAttribute('data-control'), gears[i] + '_power');
    assert.equal(await level(i).getAttribute('data-control'), gears[i] + '_level');
    assert.deepEqual(await level(i).evaluate(el => [el.min, el.max, el.step, el.value]),
      ['0', '100', '0.1', live.controls[gears[i] + '_level']]);
    assert.equal(await add(i).isEnabled(), true);
  }
  async function layout(tag) {
    if (preview) await mkdir(preview, {recursive: true});
    for (const [width, theme] of [[320, 'light'], [390, 'dark'], [1101, 'light'], [1440, 'dark']]) {
      await page.setViewportSize({width, height: 1800});
      await page.evaluate(t => { document.documentElement.dataset.theme = t; }, theme);
      await refresh();
      await page.evaluate(() => document.fonts.ready);
      await page.locator('#dev-grid').evaluate(grid => {
        for (const animation of grid.getAnimations({subtree: true}))
          if (animation instanceof CSSTransition) animation.finish();
      });
      const coordinates = await page.locator('#dev-grid .wb-lamp').evaluateAll(cards => cards.map(card => {
        const box = n => {
          const {x, y, width, height} = n.getBoundingClientRect();
          return {x, y, width, height, overflow: n.scrollWidth - n.clientWidth};
        };
        const contrast = el => {
          const luminance = rgb => rgb.match(/[0-9.]+/g).slice(0, 3).reduce((sum, x, i) => {
            const v = Number(x) / 255;
            const linear = v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
            return sum + linear * [0.2126, 0.7152, 0.0722][i];
          }, 0);
          const style = getComputedStyle(el);
          const a = luminance(style.color), b = luminance(style.backgroundColor);
          return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
        };
        return {gear: card.dataset.gear, card: box(card), title: box(card.querySelector('.dev-card-title')),
          ratios: [...card.querySelectorAll('.wb-level, .wb-relay, .wb-dali-add')].map(contrast),
          controls: [...card.querySelectorAll('.wb-relay, .wb-level input, .wb-dali-add, details[open] input, details[open] button')].map(box)};
      }));
      assert.equal(coordinates.length, 3);
      for (const {card, gear, title, controls, ratios} of coordinates) {
        assert.ok(card.x >= -1 && card.x + card.width <= width + 1 && card.overflow <= 1, JSON.stringify(card));
        assert.ok(title.overflow <= 1, JSON.stringify({width, gear, title}));
        assert.ok(ratios.every(n => n >= 4.5), JSON.stringify({gear, width, ratios}));
        assert.equal(controls.length, tag === 'scenes' && gear === gears[0] ? 8 : 3);
        for (const c of controls) {
          assert.ok(c.x >= card.x && c.x + c.width <= card.x + card.width + 1 &&
            c.y >= card.y && c.y + c.height <= card.y + card.height + 1 && c.height >= 32 &&
            c.width >= 44 && c.overflow <= 1, JSON.stringify({width, card, c}));
        }
      }
      geometry.push({tag, width, theme, coordinates});
      if (preview) await page.locator('#dev-grid').screenshot({path: join(preview, tag + '-' + width + '.png'), animations: 'disabled'});
    }
    if (preview) await writeFile(join(preview, 'lamp-geometry.json'), JSON.stringify(geometry, null, 2));
  }
  await layout('lamps');
  await page.evaluate(() => window.sa02mI18n.setLang('en'));
  await refresh();
  await add(0).filter({hasText: 'Add to Home'}).waitFor();
  await layout('lamps-en');
  await page.evaluate(() => window.sa02mI18n.setLang('ru'));
  await refresh();
  console.log('PASS real catalog, independent cards, gateway diagnostics and geometry');

  // Picking either half of a light in an empty Home editor must seed both
  // channels. Unlike the card's confirmation this only prepares a draft.
  for (const ch of [channels.do[0], channels.ao[2]]) {
    await page.evaluate(() => window.shOpenModal());
    await page.locator('#sh-rows .sh-row-bind').click();
    await page.locator('#sh-pick-search').fill(ch.tag);
    await page.locator('#sh-pick-list button[data-topic="' + ch.topic + '"]').click();
    assert.equal(await page.inputValue('#sh-dev-type'), 'devices.types.light');
    assert.deepEqual(await page.locator('#sh-rows .sh-row-topic').evaluateAll(nodes => nodes.map(n => n.value)),
      ['_power', '_level'].map(suffix => '/devices/' + parent.id + '/controls/' + ch.wb_binding.gear + suffix));
    assert.equal(await page.locator('#sh-dev-export').isChecked(), false);
    await page.evaluate(() => window.shCloseModal());
  }
  assert.equal(saves.length, 0);
  console.log('PASS Home editor pair selection without unintended persistence');

  await power(0).evaluate(el => el.click());
  await add(0).evaluate(el => el.click());
  await selectHome(0, false);
  assert.deepEqual([commands, saves], [[], []]);
  await power(0).click();
  await feedback(0, 'pending').waitFor();
  assert.equal(await power(0).getAttribute('aria-pressed'), 'false');
  assert.deepEqual(commands, [{device: parent.id, control: gears[0] + '_power', value: '1'}]);
  const old = live.controls[gears[0] + '_observed_at'];
  live.ts = live.observed_at = now();
  observe(gears[0], 64, old);
  await refresh();
  assert.ok(await feedback(0, 'pending').isVisible(), 'A new gateway timestamp is not a lamp observation');
  assert.equal(await power(0).getAttribute('aria-pressed'), 'false');
  observe(gears[0], 64);
  fallback = true;
  await refresh();
  assert.ok(await feedback(0, 'pending').isVisible(), 'Retained MQTT while COM1 is occupied');
  assert.equal(await power(0).getAttribute('aria-pressed'), 'false');
  await page.waitForResponse(r => r.url().includes('/mqtt_live.cgi'));
  fallback = false;
  await feedback(0, 'confirmed').waitFor();
  assert.equal(commands.length, 1, 'A slow observation must never repeat the write');
  assert.equal(await power(0).getAttribute('aria-pressed'), 'true');
  await level(1).press('PageUp');
  await feedback(1, 'pending').waitFor();
  assert.deepEqual(commands[1], {device: parent.id, control: gears[1] + '_level', value: '60'});
  observe(gears[1], 152);
  await refresh();
  await feedback(1, 'confirmed').waitFor();
  assert.equal(await level(1).inputValue(), '59.8', 'Quantized DALI readback');
  reject = true;
  await power(2).click();
  await feedback(2, 'error').waitFor();
  assert.deepEqual(commands[2], {device: parent.id, control: gears[2] + '_power', value: '0'});
  reject = false;
  await refresh();
  await power(2).click();
  await feedback(2, 'pending').waitFor();
  fallback = true;
  live.errors[gears[2] + '_code'] = 'w';
  await refresh();
  await feedback(2, 'unknown').waitFor();
  assert.ok(await power(2).isDisabled(), 'Error on the MQTT fallback must invalidate pending state');
  delete live.errors[gears[2] + '_code'];
  fallback = false;
  await refresh();
  await power(2).click();
  await feedback(2, 'pending').waitFor();
  fallback = true;
  await refresh();
  assert.ok(await feedback(2, 'pending').isVisible());
  parent.wb_serial = 486847;
  observe(gears[2], 0);
  fallback = false;
  await card(2).locator('.wb-relay[aria-pressed="mixed"]').waitFor();
  assert.ok(await power(2).isDisabled());
  assert.equal(await feedback(2, 'confirmed').count(), 0, 'Configuration changed while waiting for COM1');
  assert.equal(commands.length, 5);
  parent.wb_serial = 486846;
  observe(gears[2], 201);
  await refresh();
  console.log('PASS retained MQTT gap, late cache, channel fault and changed binding without resending');
  console.log('PASS trusted CSRF writes, readback per lamp, rounding and rejection');

  for (const [field, bad] of [['serial', '486847'], [gears[0] + '_code', '7'],
    [gears[0] + '_observed_at', String(now() - 200)], [gears[0] + '_power', '0']]) {
    const value = live.controls[field];
    live.controls[field] = bad;
    await refresh();
    assert.ok(await power(0).isDisabled() && await level(0).isDisabled() && await add(0).isDisabled(), field);
    if (field !== 'serial') assert.ok(await power(1).isEnabled());
    live.controls[field] = value;
  }
  live.errors[gears[1] + '_power'] = 'r';
  await refresh();
  assert.ok(await level(1).isDisabled());
  if (preview) await card(1).screenshot({path: join(preview, 'unavailable.png')});
  delete live.errors[gears[1] + '_power'];
  devices.push({...parent, id: 'conflict', wb_dali_gears: false});
  await refresh();
  assert.ok(await power(0).isDisabled());
  devices.pop();
  for (const conflict of [{type: 'dtv', address: 146}, {id: 'other', port: '/dev/RS-485-0', addr: '146'}]) {
    devices.push(conflict);
    await refresh();
    assert.ok(await power(0).isDisabled());
    devices.pop();
  }
  parent.stopbits = 1;
  await refresh();
  assert.ok(await power(1).isDisabled());
  parent.stopbits = 2;
  await refresh();
  await enabled(add(0));
  await page.context().clearCookies({name: 'sa02m_csrf'});
  await selectHome(0, true);
  await feedback(0, 'error').waitFor();
  assert.equal(saves.length, 0);
  await page.context().addCookies([{name: 'sa02m_csrf', value: csrf, url: origin}]);
  const stamp = channels.ao[0].wb_binding;
  stamp.gear = gears[2];
  await selectHome(0, true);
  await feedback(0, 'error').waitFor();
  assert.equal(saves.length, 0);
  stamp.gear = gears[0];
  console.log('PASS stale, inconsistent, conflicting and changed receiver guards');

  for (const i of [0, 1, 2]) {
    await enabled(add(i));
    await selectHome(i, true);
    await card(i).and(page.locator('[data-home-id="lamp-' + (i + 1) + '"]')).waitFor();
    assert.equal(saves.length, i + 1);
    assert.equal(saves[i].action, 'upsert_device');
    const d = saves[i].device;
    assert.equal(d.type, 'devices.types.light');
    assert.deepEqual([d.alice_visible, d.homekit_visible, d.properties], [false, false, []]);
    const [bit, range] = d.capabilities;
    assert.equal(d.capabilities.length, 2);
    assert.equal(bit.type, 'devices.capabilities.on_off');
    assert.deepEqual(bit.parameters, {instance: 'on'});
    assert.equal(range.type, 'devices.capabilities.range');
    assert.deepEqual(range.parameters, {instance: 'brightness', unit: 'unit.percent', range: {min: 0, max: 100, precision: 0.1}});
    for (const [cap, suffix] of [[bit, '_power'], [range, '_level']]) {
      assert.equal(cap.mqtt, '/devices/' + parent.id + '/controls/' + gears[i] + suffix);
      assert.deepEqual(cap.wb_binding, {template: 'wb-dali', serial: 486846, gear: gears[i]});
      assert.equal(cap.wb_rebind, true);
    }
    assert.ok(await add(i).isDisabled());
    await page.waitForFunction(gear => window.sceneHooks[gear]?.opts.isReady(), gears[i]);
  }
  python(head + `
from sa02m_alice.config import models, wb_dali
channels, posts = json.load(sys.stdin)
topics = {ch['topic']: ch for group in channels.values() for ch in group}
def readonly(topic):
    return False
readonly.wb_channel = topics.get
with patch.object(models, 'led_readonly_source', return_value=readonly):
    for post in posts:
        doc, err = models.validate_device(post['device'])
        assert not err and not wb_dali.device_error(doc), err
`, [channels, saves]);
  await layout('bound');
  const panel = card(0).locator('.dali-scene-panel');
  await panel.locator('summary').click();
  await enabled(panel.locator('.dali-save'));
  await panel.locator('.dali-name').fill('Вечерний свет');
  await panel.locator('.dali-level').fill('50');
  await panel.locator('.dali-save').click();
  await enabled(panel.locator('.dali-run'));
  await layout('scenes');
  await panel.locator('.dali-run').click();
  await panel.locator('.dali-scene-note').filter({hasText: 'DALI 127'}).waitFor();
  page.once('dialog', dialog => dialog.accept());
  await panel.locator('.dali-delete').click();
  await panel.locator('.dali-run').waitFor({state: 'detached'});
  assert.deepEqual(sceneOps, ['list', 'create', 'list', 'run', 'delete', 'list']);
  console.log('PASS real scene controls and mocked create/run/readback/delete');
  saved.push({...saved[1], id: 'duplicate'});
  await refresh();
  await card(1).and(page.locator(':not([data-home-id])')).waitFor();
  assert.ok(await add(1).isDisabled());
  assert.equal(await page.evaluate(gear => window.sceneHooks[gear].opts.isReady(), gears[1]), false);
  saved.pop();
  failHome = true;
  await refresh();
  await card(0).and(page.locator(':not([data-home-id])')).waitFor();
  assert.ok(await add(0).isDisabled());
  failHome = false;
  await page.evaluate(() => { window.switchTab('system'); window.switchTab('devices'); });
  await page.waitForFunction(() => document.querySelectorAll('#dev-grid [data-home-id]').length === 3);
  assert.equal(commands.length, 5);
  assert.equal(saves.length, 3);
  assert.deepEqual(errors, []);
  console.log('PASS confirmed Home pairs, server validator, duplicate suppression, scene guards and tab re-entry');
} finally {
  await browser.close();
}
