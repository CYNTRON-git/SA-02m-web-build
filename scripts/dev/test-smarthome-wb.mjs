// comment-mutation-proof-exempt: real browser selections, outgoing API documents and Rules lookups.
// Run with node scripts/dev/test-smarthome-wb.mjs. No server, board or broker.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {chromium} from 'playwright';

const origin = 'http://sa02m.test';
const web = new URL('../../www/network_config/', import.meta.url);
const devices = [];
function moduleRow(id, template, wb_model, name, address, model_ru = '', wb_status = 'ready') {
  const channels = {di: [], do: [], ai: [], ao: [], other: [], diag: []};
  devices.push({id, type: template ? 'template' : 'mr02m', template, wb_model, model_ru, name,
    wb_status: template ? wb_status : undefined, port: 'COM1', address, channels});
  return (group, tag, title, type, writable, extra = {}) => {
    const ch = {tag, title, topic: '/devices/' + id + '/controls/' + tag, type, enabled: true, scale: 1,
      rw: writable ? 'rw' : 'r', readonly: !writable, command_supported: writable, sub: [], ...extra};
    if (template && ch.command_supported === true && !('wb_binding' in ch))
      ch.wb_binding = {serial: 10000 + address, template};
    channels[group].push(ch);
    return ch;
  };
}
const rack = moduleRow('rack.north', 'wb-mr6c', 'WB-MR6C',
  'Северный щит · освещение длинного коридора и лестницы на втором этаже', 31,
  'WB-MR6C · шесть релейных выходов');
const relay = rack('do', 'relay_1', 'Реле 1', 'switch', true);
const off = rack('do', 'relay_2', 'Реле 2', 'switch', true, {enabled: false});
const malformed = rack('do', 'relay_3', 'Реле 3', 'switch', true, {command_supported: 'true'});
const missing = rack('do', 'relay_4', 'Реле 4', 'switch', true, {command_supported: undefined});
const conflict = rack('do', 'relay_5', 'Реле 5', 'switch', true, {rw: 'r'});
const alias = rack('do', 'relay_1_v2', 'Реле 1 (2)', 'switch', false);
const input = rack('di', 'input_1', 'Вход 1', 'switch', false);
const led = moduleRow('lighting', 'wb-led', 'WB-LED', 'Подсветка', 32);
const brightness = led('ao', 'channel_1_brightness', 'Канал 1 яркость', 'range', true, {min: 0, max: 100});
const raw = led('ao', 'channel_1_raw', 'ШИМ', 'range', true, {min: 0, max: 255});
const wrongScale = led('ao', 'channel_2_brightness', 'Канал 2 яркость', 'range', true, {min: 0, max: 255});
const ledSwitch = led('do', 'channel_1', 'Канал 1', 'switch', true);
const mao = moduleRow('analog', 'wb-mao4-fw-2.9', 'WB-MAO4', 'Уровень', 38);
const maoSwitch = mao('do', 'channel_1_switch', 'Канал 1', 'switch', true);
const maoLevel = mao('ao', 'channel_1_dimming_level', 'Уровень 1', 'range', true, {min: 0, max: 100});
const current = moduleRow('current', 'wb-mao4-20ma-fw-2.9', 'WB-MAO4-20mA', 'Ток', 39);
const currentSwitch = current('do', 'channel_1', 'Канал 1', 'switch', true);
const currentLevel = current('ao', 'channel_1_level', 'Уровень 1', 'range', true, {min: 0, max: 100, units: '%', scale: 0.1});
const wrongStep = current('ao', 'channel_2_level', 'Уровень 2', 'range', true, {min: 0, max: 100, units: '%', scale: 1});
const noStamp = current('ao', 'channel_3_level', 'Уровень 3', 'range', true, {min: 0, max: 100, scale: 0.1, wb_binding: null});
const nc = moduleRow('nc', 'wb-mrm2-mini-nc', 'WB-MRM2-mini/NC', 'Обратная полярность', 40);
const ncRelay = nc('do', 'relay_1', 'Реле 1', 'switch', true);
const dimmer = moduleRow('dimmer', 'wb-mdm3', 'WB-MDM3', 'Бра', 33);
const level = dimmer('ao', 'channel_1', 'Канал 1', 'range', true, {min: 0, max: 100, units: '%'});
const dali = moduleRow('gateway', 'wb-dali', 'WB-DALI', 'Шлюз DALI', 34, '', 'read_only');
const supply = dali('diag', 'bus_1_powered', 'Шина 1 · питание', 'switch', false);
const temp = dali('diag', 'bus_1_temperature', 'Шина 1 · температура', 'temperature', false, {units: 'deg C', scale: 0.1});
const fakeRelay = dali('do', 'relay_1', 'Ложное реле', 'switch', true);
const climate = moduleRow('air', 'wb-msw_v4', 'WB-MSW v.4', 'Климат', 35);
const humidity = climate('ai', 'humidity', 'Влажность', 'value', false, {units: '%, RH', scale: 0.01});
const native = moduleRow('mr02m-COM1-36', '', '', '', 36);
const mr = native('do', 'do_1', 'DO1', undefined, true, {command_supported: undefined});
const inputs = moduleRow('inputs', 'wbio-di-wd-14', 'WBIO-DI-WD-14', 'Входы', 37);
const tenth = inputs('di', 'input_10', 'Вход 10', 'switch', false);
const second = inputs('di', 'input_2', 'Вход 2', 'switch', false);

const saved = new Map(), posts = [], errors = [];
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM_PATH || undefined,
  args: ['--single-process', '--no-zygote', '--disable-gpu', '--disable-background-networking',
    '--disable-component-update', '--no-first-run', '--disable-sync', '--host-resolver-rules=MAP * ~NOTFOUND'],
});
try {
  const page = await browser.newPage({viewport: {width: 1440, height: 960}, serviceWorkers: 'block'});
  page.setDefaultTimeout(4000);
  page.on('pageerror', e => errors.push(e.message));
  await page.context().addCookies([{name: 'session_token', value: 'fixture', url: origin}]);
  await page.context().route('**/*', route => {
    const req = route.request(), url = new URL(req.url()), path = url.pathname;
    if (url.origin !== origin) {
      errors.push('Unexpected origin ' + url.origin);
      return route.abort();
    }
    if (path === '/cgi-bin/sa02m_alice_api.cgi') {
      if (req.method() === 'POST') {
        const body = req.postDataJSON();
        posts.push(body);
        if (body.action !== 'upsert_device') {
          errors.push('Unexpected action ' + body.action);
          return route.abort();
        }
        const id = body.device.id || 'device-' + (saved.size + 1);
        const stored = structuredClone(body.device);
        for (const item of stored.capabilities) delete item.wb_rebind;
        saved.set(id, {...stored, id});
        return route.fulfill({json: {ok: true}});
      }
      return route.fulfill({json: {ok: true, devices: {devices: [...saved.values()], rooms: []},
        scene_devices: [{scene_id: 'evening', name: 'Вечер'}]}});
    }
    if (req.method() !== 'GET') errors.push(req.method() + ' ' + path);
    if (path === '/cgi-bin/sa02m_alice_topics.cgi' && url.searchParams.get('format') === 'inventory')
      return route.fulfill({json: {ok: true, devices, count: devices.length}});
    if (path.startsWith('/cgi-bin/') || path.startsWith('/api/')) return route.fulfill({json: {}});
    if (path === '/index.html' || path.startsWith('/static/')) {
      const file = new URL('.' + path, web);
      if (file.href.startsWith(web.href)) return route.fulfill({path: fileURLToPath(file)});
    }
    return route.fulfill({status: 404, body: ''});
  });
  await page.goto(origin + '/index.html');
  await page.evaluate(() => window.shOpenModal());
  const bind = page.locator('#sh-rows .sh-row-bind');
  const topic = page.locator('#sh-rows .sh-row-topic');
  const kind = page.locator('#sh-rows .sh-row-kind');
  const name = page.locator('#sh-dev-name');
  const search = page.locator('#sh-pick-search');
  const option = ch => page.locator('#sh-pick-list button[data-topic="' + ch.topic + '"]');
  const head = id => page.locator('.sh-pick-dev[data-id="' + id + '"] [data-act="dev"]');
  const submit = page.locator('#sh-dev-save');
  const cancel = page.locator('#sh-dev-cancel');
  const list = page.locator('#sh-pick-list');
  const edit = id => page.locator('.sh-dev-row[data-id="' + id + '"] [data-act="edit"]');
  const nextId = () => 'device-' + (saved.size + 1);

  async function bounds(button) {
    await button.scrollIntoViewIfNeeded();
    const box = await button.boundingBox();
    assert.ok(box && box.width > 0 && box.height > 0 && box.x >= -1 &&
      box.x + box.width <= page.viewportSize().width + 1, JSON.stringify(box));
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
  }

  async function roundTrip(ch, expectedKind, dtype, query = '') {
    const before = posts.length;
    await bind.click();
    if (query) await search.fill(query);
    else {
      const header = head(ch.topic.split('/')[2]);
      await bounds(header);
      await header.click();
    }
    assert.equal(await option(ch).count(), 1, 'Channel offered: ' + ch.topic);
    assert.equal(await list.getByRole('button', {name: ch.title}).and(option(ch)).count(), 1, ch.title);
    await bounds(option(ch));
    await option(ch).click();
    assert.equal(await topic.inputValue(), ch.topic);
    assert.equal(await kind.inputValue(), expectedKind, ch.topic);
    assert.equal(await page.inputValue('#sh-dev-type'), 'devices.types.' + dtype);
    const label = await name.inputValue();
    assert.ok(label.trim(), 'Missing suggested name for ' + ch.topic);
    assert.equal(posts.length, before, 'Picking must not save');
    const id = nextId();
    await submit.click();
    await edit(id).click();
    assert.equal(posts.length, before + 1);
    const doc = saved.get(id);
    assert.equal(doc.name, label);
    assert.equal(doc.type, 'devices.types.' + dtype);
    const items = [...doc.capabilities, ...doc.properties];
    assert.equal(items.length, 1);
    assert.equal(items[0].mqtt, ch.topic);
    const cap = posts.at(-1).device.capabilities[0];
    if (cap && cap.writable !== false && ch.command_supported === true) {
      assert.equal(cap.wb_rebind, true, ch.topic);
      assert.deepEqual(cap.wb_binding, ch.wb_binding);
    } else if (cap) assert.equal(cap.wb_rebind, undefined);
    assert.equal(await kind.inputValue(), expectedKind, 'Reopened ' + ch.topic);
    assert.equal(await topic.inputValue(), ch.topic);
    assert.equal(await name.inputValue(), label);
    assert.ok((await bind.innerText()).includes(ch.title));
    assert.equal(await page.getByRole('button', {name: ch.title}).and(bind).count(), 1);
    await bounds(bind);
    await cancel.click();
    return items[0];
  }

  await bind.click();
  const rackTitle = await head('rack.north').innerText();
  assert.match(rackTitle, /WB-MR6C · шесть релейных выходов/);
  assert.match(rackTitle, /Северный щит/);
  await head('inputs').click();
  assert.deepEqual(await list.locator('[data-act="ch"]').evaluateAll(nodes => nodes.map(n => n.dataset.topic)),
    [second.topic, tenth.topic]);
  await search.fill('COM1');
  for (const ch of [relay, brightness, supply]) assert.equal(await option(ch).count(), 1, ch.topic);
  for (const ch of [off, raw, wrongScale, wrongStep, noStamp]) assert.equal(await option(ch).count(), 0, ch.topic);
  await page.evaluate(() => window.shPickClose());
  const output = await roundTrip(relay, 'switch', 'switch');
  assert.equal(output.type, 'devices.capabilities.on_off');
  assert.notEqual(output.writable, false);
  for (const ch of [ledSwitch, maoSwitch, currentSwitch]) {
    const item = await roundTrip(ch, 'switch', 'switch');
    assert.equal(item.type, 'devices.capabilities.on_off');
    assert.notEqual(item.writable, false);
  }
  for (const ch of [brightness, level, maoLevel, currentLevel]) {
    const item = await roundTrip(ch, 'wb_brightness', 'light');
    assert.equal(item.type, 'devices.capabilities.range');
    assert.deepEqual(item.parameters, {instance: 'brightness', unit: 'unit.percent',
      range: {min: 0, max: 100, precision: ch === currentLevel ? 0.1 : 1}});
    assert.equal(item.range_scale, undefined);
    assert.notEqual(item.writable, false);
  }
  // A rename/re-save must not adopt a new serial. Explicitly picking
  // the output again carries the displayed binding and a one-shot intent.
  const relayId = [...saved.values()].find(d => d.capabilities[0]?.mqtt === relay.topic).id;
  await edit(relayId).click();
  await name.fill('Relay renamed');
  await submit.click();
  await cancel.waitFor({state: 'hidden'});
  const renamed = posts.at(-1).device.capabilities[0];
  assert.deepEqual(renamed.wb_binding, relay.wb_binding);
  assert.equal(renamed.wb_rebind, undefined);
  await edit(relayId).click();
  await bind.click();
  await search.fill('COM1');
  await option(relay).click();
  await submit.click();
  await cancel.waitFor({state: 'hidden'});
  const rebound = posts.at(-1).device.capabilities[0];
  assert.deepEqual(rebound.wb_binding, relay.wb_binding);
  assert.equal(rebound.wb_rebind, true);
  await page.setViewportSize({width: 390, height: 844});
  await page.evaluate(() => { document.documentElement.dataset.theme = 'light'; });
  for (const ch of [input, supply]) {
    const item = await roundTrip(ch, 'state_ro', 'sensor', ch === supply ? 'Шина питание' : '');
    assert.equal(item.type, 'devices.capabilities.on_off');
    assert.equal(item.writable, false);
  }
  for (const [ch, instance, unit] of [[temp, 'temperature', 'unit.temperature.celsius'],
    [humidity, 'humidity', 'unit.percent']]) {
    const item = await roundTrip(ch, instance, 'sensor.climate', ch.title);
    assert.equal(item.type, 'devices.properties.float');
    assert.deepEqual(item.parameters, {instance, unit});
    assert.equal(item.scale, undefined);
  }
  console.log('PASS WB relay, LED, MDM3, input, DALI diagnostics and measurements saved and reopened');

  // An explicitly selected switch must never expose a sensor as an action.
  await kind.selectOption('switch');
  await bind.click();
  await head('rack.north').click();
  const blocked = [input, alias, off, malformed, missing, conflict, brightness, raw, wrongScale,
    temp, supply, fakeRelay, humidity, ncRelay, wrongStep, noStamp];
  const checkSwitches = async () => {
    assert.equal(await option(relay).count(), 1);
    for (const ch of blocked) assert.equal(await option(ch).count(), 0, ch.topic);
  };
  await checkSwitches();
  await search.fill('COM1');
  await checkSwitches();
  assert.equal(await option(mr).count(), 1);
  const unknown = '/devices/rack.north/controls/unlisted';
  for (const value of [...blocked.map(ch => ch.topic), unknown]) {
    await page.evaluate(t => {
      document.getElementById('sh-pick-manual-in').value = t;
      window.shPickManualApply();
    }, value);
    assert.equal(await topic.inputValue(), '', 'Manual selection: ' + value);
    assert.ok(await search.isVisible());
  }
  await option(mr).click();
  assert.equal(await topic.inputValue(), mr.topic);
  await name.fill('Relay MR');
  const mrId = nextId();
  await submit.click();
  await edit(mrId).waitFor();
  const nativeItem = posts.at(-1).device.capabilities[0];
  assert.equal(nativeItem.mqtt, mr.topic);
  assert.equal(nativeItem.type, 'devices.capabilities.on_off');
  assert.notEqual(nativeItem.writable, false);

  // An available command must not promote an intentional read-only binding.
  await kind.selectOption('state_ro');
  await name.fill('Relay status');
  const status = await roundTrip(relay, 'state_ro', 'sensor');
  assert.equal(status.writable, false);

  // Recheck at save even if a previously valid row is retyped or retargeted.
  const inputDoc = [...saved.values()].find(d => d.capabilities[0]?.mqtt === input.topic);
  await edit(inputDoc.id).click();
  assert.equal(await topic.inputValue(), input.topic);
  await kind.selectOption('switch');
  const writeCount = posts.length;
  for (const value of [input.topic, supply.topic, off.topic, fakeRelay.topic, malformed.topic, missing.topic, unknown]) {
    await topic.evaluate((el, t) => { el.value = t; }, value);
    await page.evaluate(() => window.shAddDevice());
    assert.ok(await page.locator('#sh-bind-msg.is-err').isVisible(), value);
    assert.ok((await page.innerText('#sh-bind-msg')).includes(value));
    assert.equal(posts.length, writeCount, 'Rejected before POST: ' + value);
  }
  const scene = page.locator('#sh-device-list .sh-dev-scene');
  assert.match(await scene.innerText(), /Вечер/);
  assert.equal(await scene.locator('button').count(), 0);
  assert.deepEqual(errors, []);
  console.log('PASS disabled, false, missing and malformed flags, manual paths, save guard and legacy MR');
} finally {
  await browser.close();
}

// Check only the document-to-scenario boundary. Never read an installed roster.
execFileSync('python3', ['-IB', '-c', `
import json, sys
from unittest.mock import mock_open, patch
sys.path[:0] = ['opt/sa02m-rules', 'opt/sa02m-alice']
from sa02m_rules import device_index
from sa02m_alice.config import models, wb_inventory
doc = json.load(sys.stdin)
channels = doc.pop('channels')
assert len(doc['devices']) == 14
def readonly(topic):
    return False
readonly.wb_channel = channels.get
with patch.object(models, 'led_readonly_source', return_value=readonly):
    for i, dev in enumerate(doc['devices']):
        clean, error = models.validate_device(dev)
        assert not error, (dev, error)
        doc['devices'][i] = clean
        for item in dev['capabilities']:
            channel = channels.get(item['mqtt'])
            if channel and channel['command_supported'] is False:
                forged = dict(dev, capabilities=[dict(item, writable=True)])
                assert models.validate_device(forged)[1], forged
            if item.get('wb_binding'):
                picked = dict(item, wb_rebind=True)
                clean_item, error = wb_inventory.prepare_item(picked, 'capability', channel)
                assert not error and clean_item == item
                replaced = dict(channel, wb_binding=dict(channel['wb_binding'], serial=7777))
                assert wb_inventory.prepare_item(picked, 'capability', replaced)[1]
                assert wb_inventory.command_error(item, replaced)
                assert not wb_inventory.command_error(item, channel)
def blocker(topic):
    ch = channels.get(topic)
    return 'read_only' if ch and ch['command_supported'] is False else ''
def incompatible(cap):
    return wb_inventory.command_error(cap, channels.get(cap['mqtt']))
blocker.incompatible = incompatible
with patch.object(device_index, 'open', mock_open(read_data=json.dumps(doc)), create=True):
    index = device_index.load_index('fixture', write_blocker=blocker)
    legacy = device_index.load_index('fixture', write_blocker=lambda topic: '')
assert index.loaded and legacy.loaded
for dev in doc['devices']:
    did = dev['id']
    for item in dev['capabilities']:
        cap = item['type'].split('.')[-1]
        target = index.resolve(did, cap, item['parameters']['instance'])
        expected = (None, 'read_only') if item.get('writable') is False else (item['mqtt'], '')
        assert target == expected, (did, target, expected)
        if 'wb_binding' in item:
            assert legacy.resolve(did, cap, item['parameters']['instance']) == (None, 'read_only')
    for item in dev['properties']:
        key = item['parameters']['instance']
        assert index.prop_topics[did, key] == item['mqtt']
        assert index.resolve(did, key) == (None, 'unknown_target')
`], {cwd: new URL('../../', import.meta.url), input: JSON.stringify({
  devices: [...saved.values()],
  channels: Object.fromEntries([relay, brightness, level, ledSwitch, maoSwitch, currentSwitch, maoLevel, currentLevel, input, supply, temp, humidity].map(ch => [ch.topic, ch])),
})});
console.log('PASS Alice names, WB binding validation and Rules write targets vs read-only inputs');
