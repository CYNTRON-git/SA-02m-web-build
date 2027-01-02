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
  const csrf = 'a'.repeat(64);
  let settings = {revision:'v1', allowed_hosts:['10.1.2.3', '192.168.23.2'], cameras:[
    {...example.cameras[0], host:'10.1.2.3', path:'/live/1'},
    {...example.cameras[1], host:'192.168.23.2', path:'/live/1'}
  ]};
  const writes = [];
  let rejected = null;
  await context.addCookies([{name:'sa02m_csrf', value:csrf, url:origin}]);
  await context.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) {
      errors.push('unwanted external request');
      return route.abort();
    }
    if (url.pathname.startsWith(api) || url.pathname.includes('/vendor/')) requests.push(url.pathname);
    if (url.pathname === api + 'catalog.json') return route.fulfill({status, json:catalog});
    if (url.pathname === api + 'settings') {
      const request = route.request();
      if (request.method() === 'GET') return route.fulfill({json:settings});
      assert.equal(request.method(), 'PUT');
      assert.equal(request.headers()['x-sa02m-csrf'], csrf);
      const body = request.postDataJSON();
      assert.deepEqual(Object.keys(body).sort(), ['cameras', 'revision']);
      writes.push(body);
      if (rejected) return route.fulfill(rejected);
      assert.equal(body.revision, settings.revision);
      settings = {...settings, cameras:body.cameras, revision:'revision-' + writes.length};
      catalog = {cameras:settings.cameras.map(({id, name, room}) => ({id, name, room}))};
      return route.fulfill({json:settings});
    }
    if (url.pathname === '/login.html') return route.fulfill({path:path.join(web, 'login.html')});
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
  assert.deepEqual(requests, []);
  await page.evaluate(() => systemSelectSub('home'));
  await page.waitForSelector('#camera-widgets [data-camera-id=office]');
  assert.deepEqual(requests, [api + 'catalog.json']);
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
  await page.click('#camera-widgets [data-camera-id=hall_2]');
  await check('Live');
  assert.equal(await select.inputValue(), 'hall_2');
  assert.equal(await page.locator('[data-camera-id=hall_2] .camera-widget-state').textContent(), 'Live');
  assert(!requests.includes(api + 'settings'));
  const fakeError = payload => page.evaluate(data => runs[runs.length - 1].handlers.error('', data), payload);
  for (const error of [
    {fatal:false, details:'fragLoadError', response:{code:404}},
    {fatal:true, response:{code:429}},
    {fatal:true, type:'mediaError'}
  ]) {
    const before = await page.evaluate(() => runs.length);
    await fakeError(error);
    await check('Reconnecting to live video…');
    await check('Live');
    assert.equal(await page.evaluate(() => runs.length), before + 1);
    assert.equal(await page.evaluate(() => runs[runs.length - 2].destroyed), true);
    await fakeError(error);
    await check('Could not receive video from the camera');
    await toggle.click();
    await check('Live');
  }
  await fakeError({fatal:true, response:{code:429}});
  await check('Reconnecting to live video…');
  await toggle.click();
  await check('Playback stopped');
  const beforeSettings = await page.evaluate(() => runs.length);
  await page.click('#camera-settings');
  await page.waitForSelector('#camera-name:enabled');
  const editCheck = text => page.waitForFunction(expected =>
    document.querySelector('#camera-edit-status').textContent === expected, text);
  const save = page.locator('#camera-save');
  const name = page.locator('#camera-name');
  assert.equal(await page.inputValue('#camera-edit-select'), 'hall_2');
  assert.equal(await save.isDisabled(), true);
  assert.equal(await page.evaluate(() => document.querySelector('#camera-id').readOnly), true);
  assert.deepEqual(await page.locator('#camera-host option').allTextContents(), settings.allowed_hosts);
  for (const [width, height] of [[320,568], [812,375], [1280,720]]) {
    await page.setViewportSize({width, height});
    const geometry = await page.evaluate(() => {
      const modal = document.querySelector('#camera-settings-dialog');
      const form = document.querySelector('#camera-edit-form');
      const buttons = [modal, ...modal.querySelectorAll('.mqtt-modal-foot button:not([hidden]), #camera-back')];
      return form.scrollWidth <= form.clientWidth + 1 && buttons.every(node => {
        const r = node.getBoundingClientRect();
        return r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight;
      });
    });
    assert(geometry, 'settings geometry ' + width);
  }
  await page.click('#camera-add');
  await page.fill('#camera-id', 'garage');
  await name.fill('Garage');
  await page.fill('#camera-room', 'Parking');
  for (const path of ['/live/1?token=bad', '//evil', '/a/../b', 'rtsp://address', '/$MTX_QUERY']) {
    await page.fill('#camera-path', path);
    await save.click();
    await editCheck('Enter the stream path, for example /live/1');
  }
  await page.fill('#camera-path', '/live/1');
  await save.click();
  await editCheck('This stream is already listed');
  assert.equal(writes.length, 0);
  await page.fill('#camera-path', '/video/2');
  await page.evaluate(() => {
    const button = document.querySelector('#camera-save');
    button.click();
    button.click();
  });
  await editCheck('Saved');
  assert.equal(writes.length, 1);
  assert.equal(settings.cameras.length, 3);
  assert.equal(await page.inputValue('#camera-edit-select'), 'garage');
  await name.fill('Driveway');
  page.once('dialog', d => d.dismiss());
  await page.click('#camera-back');
  assert.equal(await name.inputValue(), 'Driveway');
  rejected = {status:409, json:{error:'busy'}};
  await save.click();
  await editCheck('Settings are busy. Try again later.');
  assert.equal(await name.inputValue(), 'Driveway');
  rejected = {status:503, json:{error:'apply_failed'}};
  await save.click();
  await editCheck('Could not apply camera settings');
  assert.equal(await name.inputValue(), 'Driveway');
  settings = {...settings, revision:'v-new'};
  rejected = {status:409, json:{error:'stale_revision'}};
  page.once('dialog', d => d.dismiss());
  await save.click();
  await editCheck('The list has changed. Reload it before saving.');
  assert.equal(await save.isDisabled(), true);
  assert.equal(await name.inputValue(), 'Driveway');
  rejected = null;
  page.once('dialog', d => d.accept());
  await page.click('#camera-reload');
  await page.waitForFunction(() => document.querySelector('#camera-name').value === 'Garage');
  await name.fill('Driveway');
  await save.click();
  await editCheck('Saved');
  assert.equal(writes.at(-1).revision, 'v-new');
  await page.click('#camera-back');
  assert.equal(await page.locator('[data-camera-id=garage] strong').textContent(), 'Driveway');
  assert.equal(await page.evaluate(() => runs.length), beforeSettings);
  await toggle.click();
  await check('Live');
  assert.equal(await page.evaluate(() => runs[runs.length-1].url), 'api/cameras/v1/garage/index.m3u8');
  await page.click('#camera-settings');
  await page.waitForSelector('#camera-edit-select:enabled');
  assert.equal(await page.evaluate(() => runs.every(run => run.destroyed)), true);
  page.once('dialog', d => d.dismiss());
  await page.click('#camera-delete');
  assert.equal(settings.cameras.length, 3);
  for (let count = 2; count >= 0; count--) {
    page.once('dialog', d => d.accept());
    await page.click('#camera-delete');
    await editCheck('Saved');
    assert.equal(settings.cameras.length, count);
  }
  await page.click('#camera-back');
  await check('No cameras have been added');
  await page.click('#camera-close');
  assert.equal(await page.locator('#camera-widgets').isVisible(), false);
  await page.evaluate(() => switchTab('dashboard'));
  console.log('camera settings, conflict, playback recovery and widget selection OK');
  catalog = {cameras:[{name:'malformed', id:'../bad'}]};
  await page.evaluate(() => systemSelectSub('home'));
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
  await page.click('#camera-close');
  status = 200;
  catalog = example;
  await page.goto(origin + '/#cameras');
  await dialog.waitFor();
  await page.waitForSelector('#camera-toggle:enabled');
  await page.click('#camera-close');
  await context.clearCookies();
  await page.goto(origin + '/#cameras', {waitUntil:'commit'});
  await page.reload({waitUntil:'commit'});
  await page.waitForURL('**/login.html');
  await context.addCookies([{name:'session_token', value:'new-session', url:origin}]);
  await page.goto(origin);
  await dialog.waitFor();
  await page.waitForSelector('#camera-toggle:enabled');
  assert.equal(await page.evaluate(() => sessionStorage.getItem('sa02m-open-cameras')), null);
  assert.equal(await page.evaluate(() => document.querySelector('#camera-video').hasAttribute('src')), false);
  console.log('camera deep link with and without prior login OK');
  assert.deepEqual(errors, []);
  console.log('camera UI lifecycle OK');
} finally {
  await browser.close();
}
