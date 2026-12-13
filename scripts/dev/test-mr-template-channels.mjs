// comment-mutation-proof-exempt: Chromium runs the actual MQTT module with a local snapshot.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {chromium} from './node_modules/playwright/index.mjs';

const www = new URL('../../www/network_config/', import.meta.url);
const flasher = await readFile(new URL('static/js/flasher.js', www), 'utf8');
const format = new Function(flasher.slice(flasher.indexOf('  const _AI_ENG_S32_MAX'),
  flasher.indexOf('  function aiFormatMeasuredDisplay')) + 'return aiFormatScaledDisplay;')();
assert.equal(format(36, -32768), '-32768');
assert.equal(format(37, 159), '159');

const browser = await chromium.launch({headless: true});
try {
  const page = await browser.newPage({viewport: {width: 1280, height: 900}});
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/*', async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/') return route.fulfill({contentType: 'text/html', body:
      '<link rel="stylesheet" href="/static/css/main.css"><script type="module" src="/static/js/mqtt.js"></script>'});
    if (!path.startsWith('/static/')) return route.abort();
    const file = new URL('.' + path, www);
    assert.ok(file.href.startsWith(www.href));
    if (path.endsWith('.css')) return route.fulfill({contentType: 'text/css', body: await readFile(file)});
    if (!path.endsWith('.js')) return route.abort();
    let body = await readFile(file, 'utf8');
    if (path.endsWith('/mqtt.js')) body += `
      window.mount = (dev, snapshot) => {
        _config = {devices: [dev]};
        const holder = document.createElement('div');
        holder.id = 'acc-body-' + dev.id;
        document.body.appendChild(holder);
        _liveSensorTypes[dev.id] = snapshot.sensor_types || {};
        _liveUnits[dev.id] = snapshot.units || {};
        for (const [key, value] of Object.entries(snapshot.controls)) {
          setLiveValue(dev.id, key, value, false, {skipDom: true});
        }
        buildMR02mChannels(dev, holder);
        _accordionBuilt.add(dev.id);
        refreshLiveCellsForDevice(dev.id);
        refreshAiTypeSelects(dev);
        syncMr02mDiCounterFlagsFromDom(dev);
        return dev.channels;
      };`;
    return route.fulfill({contentType: 'text/javascript', body});
  });
  await page.goto('http://mr.test/');
  const channels = await page.evaluate(() => {
    window.mount({id: 'ai', type: 'mr02m', module_type: 12, channels: {
      ai: [{ch: 1, enabled: false}, {ch: 2, enabled: true}]}},
      {controls: {ai_2: '-100'}, sensor_types: {ai_2: '40'}, units: {ai_2: 'raw'}});
    return window.mount({id: 'io', type: 'mr02m', module_type: 11, channels: {
      di: [{ch: 1, enabled: false, counter: false}, {ch: 2, enabled: true, counter: false}]}},
      {controls: {do_6_count: '65541', di_3_freq: '33', di_4_shortlong: '9'}});
  });
  assert.equal(channels.di[1].counter, false, 'saving the form must preserve a disabled counter');
  assert.equal(await page.locator('[data-di-ch="1"] .mqtt-ch-toggle input').isChecked(), false);
  assert.equal(await page.locator('[data-ai-ch="1"] select').isDisabled(), true);
  assert.equal(await page.locator('[data-ai-ch="2"] select').isDisabled(), false);
  assert.equal(await page.locator('[data-unit="ai:ai_2"]').innerText(), 'ед. шкалы');
  const group = page.locator('#acc-body-io details[data-mr-counters]');
  await group.locator('summary').click({timeout: 2000});
  for (const [name, expected] of [['do_6_count', '65541'], ['di_3_freq', '33'], ['di_4_shortlong', '9']]) {
    const val = group.locator('[data-live="io:' + name + '"]');
    assert.equal(await val.innerText({timeout: 2000}), expected);
    const rect = await val.boundingBox();
    assert.ok(rect && rect.width > 0 && rect.x >= 0 && rect.x + rect.width <= 1280, name);
    console.log(name, rect);
  }
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
