// comment-mutation-proof-exempt: renders real hardware widgets in Chromium and checks response-dependent state/error recovery.
import {createServer} from 'node:http';
import {readFile, mkdir} from 'node:fs/promises';
import assert from 'node:assert/strict';
import {chromium} from './node_modules/playwright/index.mjs';
const www = new URL('../../www/network_config/', import.meta.url);
const out = new URL('../../.tmp/remediation-20261106/hardware-browser/', import.meta.url);
let state = {}, accepted = false, posts = 0;
let releaseVariant, variantRequested;
const server = createServer(async (req, res) => {
  const url = new URL(req.url, 'http://localhost');
  if (url.pathname.includes('/cgi-bin/') || url.pathname.startsWith('/api/')) {
    res.setHeader('Content-Type', 'application/json');
    let result = {ok: true, jobs: [], entries: []};
    if (url.pathname.endsWith('/hw_set.cgi')) {
      posts++;
      result = accepted ? {ok: true, channel: 'beeper', value: 1} : {ok: false, error: 'channel_unavailable'};
    } else if (url.pathname.endsWith('/status.cgi')) result = state;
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
