// comment-mutation-proof-exempt: renders real hardware widgets in Chromium and checks response-dependent state/error recovery.
import {createServer} from 'node:http';
import {readFile, mkdir} from 'node:fs/promises';
import assert from 'node:assert/strict';
import {chromium} from './node_modules/playwright/index.mjs';
const www = new URL('../../www/network_config/', import.meta.url);
const out = new URL('../../.tmp/remediation-20261106/hardware-browser/', import.meta.url);
let state = {}, accepted = false, hardwareOffline = false, posts = 0;
let releaseVariant, variantRequested;
const server = createServer(async (req, res) => {
  const url = new URL(req.url, 'http://localhost');
  if (url.pathname.includes('/cgi-bin/') || url.pathname.startsWith('/api/')) {
    res.setHeader('Content-Type', 'application/json');
    let result = {ok: true, jobs: [], entries: []};
    if (url.pathname.endsWith('/hw_set.cgi')) {
      posts++;
      result = accepted ? {ok: true, channel: 'beeper', value: 1} : {ok: false, error: 'channel_unavailable'};
    } else if (url.pathname.endsWith('/status.cgi')) {
      if (hardwareOffline && url.searchParams.get('part') === 'hardware') {
        res.writeHead(503); res.end('{}'); return;
      }
      result = state;
    }
    else if (url.pathname.endsWith('/variant.cgi')) {
      result = {variant: state.hw_variant, serial_map: ''};
      // Deliver initialization after the hardware state to exercise the late reply.
      releaseVariant = () => res.end(JSON.stringify(result));
      variantRequested();
      return;
    }
    res.end(JSON.stringify(result));
    return;
  }
  try {
    const file = new URL('.' + url.pathname, www);
    assert.ok(file.href.startsWith(www.href));
    const data = await readFile(file);
    res.setHeader('Content-Type', url.pathname.endsWith('.js') ? 'text/javascript' : url.pathname.endsWith('.css') ? 'text/css' : url.pathname.endsWith('.svg') ? 'image/svg+xml' : url.pathname.endsWith('.png') ? 'image/png' : 'text/html');
    res.end(data);
  } catch {res.writeHead(404); res.end();}
});
await mkdir(out, {recursive: true});
const browser = await chromium.launch({headless: true});
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const origin = 'http://127.0.0.1:' + server.address().port;
let cells = 0;
try {
  for (const theme of ['dark', 'light']) for (const variant of ['sa02m-1eth', 'sa02m-2eth']) for (const width of [1600, 500]) {
    state = {hw_variant: variant, hw_backend: 'i2c_expander', hw_configured: 1,
      hw_i2c_busy: 0, hw_i2c_expander_absent: 0, hw_pin_do: variant === 'sa02m-1eth' ? 1 : 0,
      hw_pin_beeper: 1, hw_pin_alarm_led: 1, hw_pin_usb_power: 1,
      hw_do: variant === 'sa02m-1eth' ? -1 : null, hw_beeper: -1, hw_alarm_led: -1, hw_usb_power: -1};
    accepted = false;
    releaseVariant = null;
    const variantRequest = new Promise(resolve => { variantRequested = resolve; });
    const context = await browser.newContext({viewport: {width, height: 1000}});
    await context.addCookies([{name: 'session_token', value: 'test', url: origin}]);
    const page = await context.newPage(), errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(origin + '/index.html');
    let variantDeadline;
    try {
      await Promise.race([variantRequest, new Promise((_, reject) => {
        variantDeadline = setTimeout(() => reject(new Error('initial variant request was not received')), 5000);
      })]);
    } finally { clearTimeout(variantDeadline); }
    await page.evaluate(({theme, state}) => {
      teardownStatusPolling();
      document.documentElement.setAttribute('data-theme', theme);
      sa02mI18n.setLang('ru');
      applyHardwareStatus(state);
      // Only the pending real loadVariant() response fills this sentinel.
      document.getElementById('hw-variant-select').value = '';
    }, {theme, state});
    assert.equal(typeof releaseVariant, 'function');
    releaseVariant();
    await page.waitForFunction(() => document.getElementById('hw-variant-select').value !== '');
    console.log(`late variant response applied: ${theme} ${variant} ${width}`);
    assert.equal(await page.locator('#hw-beeper-btn').innerText(), 'н/д');
    assert.equal(await page.locator('#hw-beeper-btn').isDisabled(), false);
    assert.equal(await page.locator('#hw-do-btn').isVisible(), variant === 'sa02m-1eth');
    assert.equal(await page.locator('#hw-do-btn').isDisabled(), variant !== 'sa02m-1eth');
    const refresh = page.locator('#hw-sysfs-refresh');
    for (const [backend, pollDisabled, expectVisible] of [
      ['i2c_expander', 1, false], ['gpio_sysfs', 1, true], ['gpio_sysfs', 0, false],
    ]) {
      await page.evaluate(s => applyHardwareStatus(s),
        {...state, hw_backend: backend, hw_poll_disabled: pollDisabled});
      const flags = await refresh.evaluate(button => ({
        hidden: button.hidden, display: getComputedStyle(button).display,
        hasBox: button.getClientRects().length > 0,
      }));
      assert.deepEqual(flags, {hidden: !expectVisible, display: expectVisible ? 'inline-flex' : 'none',
        hasBox: expectVisible}, backend + ' with hw_poll_disabled=' + pollDisabled);
    }
    await page.evaluate(s => applyHardwareStatus(s), state);
    assert.equal(await page.locator('#hw-beeper-btn').isVisible(), true);
    const evidence = {...state, hw_poll_disabled: 1, hw_sample_state: 'measured', hw_sample_uptime: 995,
      hw_usb_source: 'gpio_holder', hw_usb_uptime: 998, hw_beeper: 0, hw_alarm_led: 1, hw_usb_power: 0,
      _status_meta: {served_uptime: 1000, ttl_s: 10, age_s: 5}};
    async function read(values) {
      state = values;
      await page.evaluate(d => { applyHardwareStatus(d); noteStatusSuccess('hardware',d); }, values);
      return page.locator('#hw-beeper-btn, #hw-alarm_led-btn, #hw-usb-st').evaluateAll(controls =>
        controls.map(el => ({word:el.textContent, available:el.getAttribute('aria-description'), color:getComputedStyle(el).color})));
    }
    const fresh = await read(evidence);
    assert.deepEqual(fresh.map(c=>[c.word,c.available]),[['Тихо','Доступно'],['ВКЛ','Доступно'],['ВЫКЛ','Доступно']]);
    const partial = await read({...evidence, hw_sample_uptime: 1});
    assert.deepEqual(partial.map(c=>c.available), ['Недоступно','Недоступно','Доступно']);
    assert.notEqual(partial[0].color, fresh[0].color, 'confirmed OFF must differ from unavailable');
    assert.notEqual(partial[1].color, fresh[1].color, 'confirmed ON must differ from unavailable');
    const usbMissing = await read({...evidence, hw_usb_uptime: 1, hw_beeper: -1});
    assert.deepEqual(usbMissing.map(c=>c.available), ['Недоступно','Доступно','Недоступно']);
    assert.notEqual(usbMissing[2].color, fresh[2].color, 'confirmed USB OFF must differ from unavailable');
    assert.deepEqual((await read({...evidence, hw_i2c_busy:1})).map(c=>c.available), ['Недоступно','Недоступно','Доступно']);
    assert.deepEqual((await read({...evidence, hw_pin_beeper:0, hw_usb_source:'unknown'})).map(c=>c.available), ['Недоступно','Доступно','Недоступно']);
    const gpio = {...evidence, hw_backend:'gpio_sysfs', hw_sample_state:'measured_gpio', hw_usb_source:'gpio_sysfs'};
    assert.deepEqual(await read(gpio), fresh);
    assert.equal(await page.locator('.hw-block [title], .hw-block[title], .hw-block .dashboard-quality, #hw-hint').count(), 0);
    assert.doesNotMatch(await page.locator('.hw-block').innerText(), /[Аа]втоопрос|[Вв]озраст|[Пп]оследнее|[Тт]елеметри/);
    hardwareOffline = true;
    await page.evaluate(() => new Promise(resolve => fetchBackgroundPart('hardware', applyHardwareStatus, true, resolve)));
    await page.waitForFunction(()=>document.getElementById('hw-alarm_led-btn').getAttribute('aria-description')==='Недоступно');
    assert.equal(await page.locator('#hw-usb-st').innerText(),'н/д');
    const controls = page.locator('#hw-beeper-btn, #hw-usb-st');
    const contrast = await controls.evaluateAll(nodes => nodes.map(node => {
      const components = color => color.match(/[\d.]+/g).map(Number);
      const luminance = color => components(color).slice(0, 3).map(v => v / 255)
        .map(v => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4)
        .reduce((sum, v, i) => sum + v * [.2126, .7152, .0722][i], 0);
      let parent = node, background;
      while (parent) {
        background = getComputedStyle(parent).backgroundColor;
        const rgba = components(background);
        if (rgba.length === 3 || rgba[3] === 1) break;
        parent = parent.parentElement;
      }
      if (!parent) throw new Error('Missing opaque background');
      const a = luminance(getComputedStyle(node).color), b = luminance(background);
      return (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
    }));
    assert.ok(contrast.every(ratio => ratio >= 4.5), theme + ' unavailable indicator contrast ' + contrast);

    // The POST can succeed while the readback service is still unavailable.
    accepted = true;
    for (const [channel, selector] of [['beeper', '#hw-beeper-btn'], ['usb_power', '#hw-usb-st']]) {
      await page.evaluate(ch => setHw(ch, 1), channel);
      await page.waitForFunction(id => document.querySelector(id).getAttribute('aria-description') === 'Доступно', selector);
      await page.evaluate(() => new Promise(done => fetchBackgroundPart('hardware', applyHardwareStatus, true, done)));
      assert.equal(await page.locator(selector).innerText(), 'н/д', channel + ' after failed readback');
      assert.equal(await page.locator(selector).getAttribute('aria-description'), 'Недоступно');
    }
    accepted = false;
    hardwareOffline = false;
    const valid = state;
    state = {ok: true};
    await page.evaluate(() => new Promise(done => fetchBackgroundPart('hardware', applyHardwareStatus, true, done)));
    assert.equal(await page.locator('#hw-usb-st').innerText(), 'н/д', 'incomplete reply must keep readings unavailable');
    state = valid;
    await page.evaluate(() => new Promise(resolve => fetchBackgroundPart('hardware', applyHardwareStatus, true, resolve)));
    await page.waitForFunction(()=>document.getElementById('hw-alarm_led-btn').getAttribute('aria-description')==='Доступно');
    assert.equal(await page.locator('#hw-usb-st').innerText(),'ВЫКЛ');
    await read({...state, hw_beeper:-1});
    const drawnHidden = await page.locator('.btn[hidden]').evaluateAll(buttons =>
      buttons.filter(b => getComputedStyle(b).display !== 'none').map(b => b.id || b.textContent.trim()));
    assert.deepEqual(drawnHidden, [], 'Hidden buttons must not be rendered on any tab');
    const before = posts;
    await page.locator('#hw-beeper-btn').click();
    await page.waitForFunction(() => document.getElementById('hw-error-beeper').textContent.includes('Канал недоступен'));
    assert.equal(posts, before + 1);
    assert.equal(await page.locator('#hw-beeper-btn').isDisabled(), false);
    await page.evaluate(() => sa02mI18n.setLang('en'));
    await page.waitForFunction(() => document.getElementById('hw-error-beeper').textContent.includes('Channel is unavailable for this hardware variant. Check the selected variant.'));
    assert.equal(await page.locator('#hw-do-btn').isDisabled(), variant !== 'sa02m-1eth');
    await page.screenshot({path: new URL(`${theme}-${variant}-${width}.png`, out).pathname.replace(/^\/([A-Za-z]:)/, '$1'), fullPage: true});
    accepted = true; state.hw_beeper = 1;
    await page.locator('#hw-beeper-btn').click();
    await page.waitForFunction(() => document.getElementById('hw-beeper-btn').classList.contains('hw-on'));
    assert.equal(await page.locator('#hw-beeper-btn').isDisabled(), false);
    assert.deepEqual(errors, []);
    assert.equal(await page.locator('.hw-block').evaluate(el => el.scrollWidth <= el.clientWidth + 1), true);
    await context.close(); cells++;
  }
  console.log(`PASS hardware-capabilities-browser: ${cells} cells; unknown/unavailable, RU/EN errors, recovery, no page errors`);
} finally {
  await browser.close();
  await new Promise(resolve => server.close(resolve));
}
