#!/usr/bin/env node
// comment-mutation-proof-exempt: exercises the shipped UI in Chromium with an isolated source and measured dialog geometry.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const { chromium } = createRequire(import.meta.url)('playwright');
const web = fileURLToPath(new URL('../../www/network_config/', import.meta.url));
const origin = 'http://sa02m-cameras.test';
const api = '/api/cameras/v1/';
const example = { cameras: [
  {id: 'office', name: 'Luckfox', room: 'Офис'},
  {id: 'hall_2', name: '<b>Hall</b>', room: 'Камеры'}
] };
const browser = await chromium.launch({ headless: true });
const errors = [];
const requests = [];

try {
  const context = await browser.newContext({viewport: {width: 1280, height: 720}});
  await context.addCookies([{name:'session_token', value:'test', url:origin}]);
  let catalog = example, status = 200;
  await context.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) {
      errors.push('unwanted external request');
      return route.abort();
    }
    if (url.pathname.startsWith(api) || url.pathname.includes('/vendor/')) requests.push(url.pathname);
    if (url.pathname === api + 'catalog.json') return route.fulfill({status, json:catalog});
    if (url.pathname.startsWith(api)) return route.fulfill({status:403, body:''});
    if (url.pathname === '/') return route.fulfill({path:path.join(web, 'index.html')});
    if (url.pathname.startsWith('/static/')) return route.fulfill({path:path.join(web, url.pathname)});
    return route.fulfill({json:{}});
  });
  const page = await context.newPage();
  page.on('pageerror', error => errors.push(error.message));
  page.setDefaultTimeout(6000);
  const dialog = page.locator('#camera-dialog');
  const toggle = page.locator('#camera-toggle');
  const select = page.locator('#camera-select');
  const check = text => page.waitForFunction(expected => document.querySelector('#camera-status').textContent === expected, text);
  async function open() {
    await page.click('#sh-btn-cameras');
    await dialog.waitFor();
    await page.waitForSelector('#camera-toggle:enabled');
  }
  await page.goto(origin);
  await page.evaluate(() => systemSelectSub('home'));
  assert.deepEqual(requests, []);
  await open();
  assert.deepEqual(requests, [api + 'catalog.json']);
  assert.deepEqual(await select.locator('option').allTextContents(), ['Luckfox · Офис', '<b>Hall</b> · Камеры']);
  assert.equal(await select.locator('b').count(), 0);
  await check('Просмотр остановлен');
  // Use the actual vendored player for the first manifest, with a forced LAN denial.
  await toggle.click();
  await check('Камеры доступны только в локальной сети');
  assert.deepEqual(requests, [api + 'catalog.json', '/static/vendor/hls.light.min.js', api + 'office/index.m3u8']);
  assert.equal(await toggle.textContent(), 'Повторить');
  // Simulate playback events for lifecycle coverage. This does not assert video decoding.
  await page.evaluate(() => {
    window.runs = [];
    window.Hls = class {
      static isSupported() { return true; }
      constructor() { this.handlers = {}; window.runs.push(this); }
      on(name, fn) { this.handlers[name] = fn; }
      loadSource(url) { this.url = url; }
      attachMedia(video) { this.video = video; this.handlers.ready(); }
      destroy() { this.destroyed = true; }
    };
    Hls.Events = {MANIFEST_PARSED:'ready', ERROR:'error'};
    const video = document.querySelector('#camera-video');
    video.play = async () => video.dispatchEvent(new Event('playing'));
    video.requestFullscreen = async () => { window.fullRequested = true; };
  });
  await toggle.click();
  await check('Прямой эфир');
  await page.click('#camera-fullscreen');
  assert.equal(await page.evaluate(() => window.fullRequested), true);
  for (const [width, height] of [[1600, 1000], [1280, 720], [812, 375], [375, 812], [320, 568]]) {
    await page.setViewportSize({width, height});
    for (const [theme, language] of [['dark','ru'], ['light','en']]) {
      await page.evaluate(([theme, lang]) => {
        document.documentElement.dataset.theme = theme;
        window.sa02mI18n.setLang(lang);
      }, [theme, language]);
      await check(language === 'en' ? 'Live' : 'Прямой эфир');
      assert.equal(await toggle.textContent(), language === 'en' ? 'Stop' : 'Остановить');
      assert.equal(await select.locator('option').last().textContent(), '<b>Hall</b> · Камеры');
      const boxes = await dialog.evaluate(node => {
        const nodes = [node, ...node.querySelectorAll('button, select, video, [role=status]')];
        return nodes.map(el => {
          const {x,y,width,height} = el.getBoundingClientRect();
          return {id:el.id, x,y,width,height, overflow:el.scrollWidth - el.clientWidth};
        });
      });
      for (const box of boxes) {
        const label = JSON.stringify({width, height, theme, box});
        assert(box.x >= 0 && box.x + box.width <= width + 1, label);
        assert(box.y >= 0 && box.y + box.height <= height + 1, label);
        assert(box.width > 0 && box.height > 0 && box.overflow <= 1, label);
      }
      console.log('camera geometry OK', width, height, theme, language);
    }
  }
  await select.selectOption('hall_2');
  await check('Playback stopped');
  assert.equal(await page.evaluate(() => runs[0].destroyed), true);
  await toggle.click();
  await page.evaluate(() => runs[0].handlers.error('', {fatal:true}));
  await check('Live');
  assert.equal(await page.evaluate(() => runs[1].url), 'api/cameras/v1/hall_2/index.m3u8');
  await page.evaluate(() => runs[1].handlers.error('', {fatal:false, response:{code:401}}));
  await check('Session expired. Sign in again.');
  assert.equal(await page.evaluate(() => runs[1].destroyed), true);
  await toggle.click();
  await page.evaluate(() => {
    Object.defineProperty(document, 'hidden', {configurable:true, value:true});
    document.dispatchEvent(new Event('visibilitychange'));
    delete document.hidden;
  });
  await check('Playback stopped');
  await toggle.click();
  await page.keyboard.press('Escape');
  await dialog.waitFor({state:'hidden'});
  await open();
  await toggle.click();
  await page.evaluate(() => switchTab('dashboard'));
  await dialog.waitFor({state:'hidden'});
  assert.equal(await page.evaluate(() => runs.length === 5 && runs.every(r => r.destroyed)), true);
  await page.evaluate(() => systemSelectSub('home'));
  catalog = {cameras:[{name:'malformed', id:'../bad'}]};
  await open();
  await check('Could not load cameras');
  assert.equal(await select.locator('option').count(), 0);
  catalog = {cameras:[]};
  await toggle.click();
  await check('No cameras have been added');
  status = 403;
  await toggle.click();
  await check('Cameras are only available on the local network');
  status = 404;
  await toggle.click();
  await check('No cameras have been added');
  await page.click('#camera-close');
  await dialog.waitFor({state:'hidden'});
  const beforeProxy = requests.length;
  await page.evaluate(() => history.replaceState(null, '', '/devcfg/example/'));
  await page.click('#sh-btn-cameras');
  await check('Cameras are only available on the local network');
  assert.equal(await toggle.isDisabled(), true);
  assert.equal(requests.length, beforeProxy);
  assert.deepEqual(errors, []);
  console.log('camera UI lifecycle OK');
} finally {
  await browser.close();
}
