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
  const checks = [];
  const profiles = [
    {path:'/live/0', codec:'H264', width:1920, height:1080, fps:30, audio:null, supported:true},
    {path:'/live/1', codec:'H264', width:704, height:576, fps:25, audio:'PCMA', supported:true},
    {path:'/live/2', codec:'H265', width:1280, height:720, fps:null, audio:null, supported:false}
  ];
  let releaseLate, omitPrior = false;
  const late = new Promise(resolve => { releaseLate = resolve; });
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
    if (url.pathname === api + 'discover') {
      const req = route.request();
      assert.equal(req.method(), 'POST');
      assert.equal(req.headers()['x-sa02m-csrf'], csrf);
      const body = req.postDataJSON();
      assert.deepEqual(Object.keys(body), ['host']);
      const {host} = body;
      checks.push(host);
      const result = {host, name:'Luckfox Ultra W', profiles, recommended:'/live/1', error:null};
      if (host === '10.2.3.10') return route.fulfill({json:{...result, name:'', profiles:[profiles[0]], recommended:''}});
      if (host === '10.2.3.9' && omitPrior) return route.fulfill({json:{...result, profiles:[profiles[1]]}});
      if (host === '10.2.3.4') {
        await late;
        return route.fulfill({json:{...result, name:'late camera'}}).catch(() => {});
      }
      if (host === '10.2.3.5') return route.fulfill({json:{...result, profiles:[], error:'auth_required'}});
      if (host === '10.2.3.6') return route.fulfill({json:{...result, profiles:[profiles[2]], error:'unsupported_codec'}});
      if (host === '10.2.3.7') return route.fulfill({status:429,json:{error:'rate_limited'}});
      if (host === '10.1.2.3') return route.fulfill({json:{...result, profiles:[profiles[1]]}});
      if (host === '10.2.3.8') return route.fulfill({json:{...result, profiles:[
        '/live/1?token=bad', '//evil', '/a/../b', 'rtsp://address', '/$MTX_QUERY'
      ].map(path => ({...profiles[1], path}))}});
      return route.fulfill({json:result});
    }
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
  assert.deepEqual(await page.locator('#camera-hosts option').allTextContents(), settings.allowed_hosts);
  assert.deepEqual(checks, []);
  assert.equal(await page.inputValue('#camera-path'), '/live/1');
  assert.equal(await page.isDisabled('#camera-path'), true);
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
  await page.evaluate(() => document.querySelector('#sh-dev-room').append(new Option('Test Lab', 'office')));
  await page.click('#camera-add');
  const ip = page.locator('#camera-host');
  const stream = page.locator('#camera-path');
  const probe = page.locator('#camera-discover');
  const hint = text => page.waitForFunction(expected => document.querySelector('#camera-hint').textContent.includes(expected), text);
  const chooseHost = async host => {
    await ip.fill('');
    await ip.pressSequentially(host);
    await ip.press('Enter');
  };
  assert.equal(await page.locator('#camera-id').isVisible(), false);
  assert.equal(await ip.inputValue(), '');
  assert.equal(await page.inputValue('#camera-room'), 'Home');
  assert((await page.locator('#camera-rooms option').allTextContents()).includes('Test Lab'));
  for (const address of ['127.0.0.1', '203.0.113.5', '10.0.0.255', '10.0.0.0', '10.0.0.01', '10.0.1', '10.2.3.4:554']) {
    await chooseHost(address);
    await hint('Enter the local camera IP address');
    assert.equal(await save.isDisabled(), true);
  }
  assert.deepEqual(checks, []);
  // The first response comes back after the second. A late check must not
  // replace the active IP's profiles or the operator's handwritten text.
  await ip.fill('');
  await ip.pressSequentially('10.2.3.1');
  await page.waitForTimeout(1000); // An intermediate valid IP must not start discovery.
  await ip.pressSequentially('0');
  await page.waitForTimeout(1000);
  assert.deepEqual(checks, []);
  await ip.fill('');
  await ip.pressSequentially('10.2.3.4');
  const first = page.waitForRequest(r => r.url().endsWith('discover'));
  await ip.press('Tab');
  await first;
  await ip.fill('10.2.3.9');
  assert.equal(await save.isDisabled(), true);
  assert.equal(await stream.isDisabled(), true);
  await page.waitForSelector('#camera-save:enabled');
  releaseLate();
  assert.deepEqual(checks, ['10.2.3.4','10.2.3.9']);
  assert.equal(await stream.inputValue(), '/live/1');
  assert.equal(await name.inputValue(), 'Luckfox Ultra W');
  const generatedId = await page.inputValue('#camera-id');
  assert.match(generatedId, /^cam-[a-f0-9]{16}$/);
  assert.equal(await page.locator('#camera-recommended').isVisible(), true);
  assert.match(await page.textContent('#camera-profile-info'), /704×576.*H264.*25 fps.*PCMA.*Video only/);
  assert.equal(await page.locator('#camera-path option').count(), 3);
  assert.equal(await page.locator('#camera-path option').last().isDisabled(), true);
  for (const [width, height] of [[320,568], [375,812], [812,375], [1280,720]]) {
    await page.setViewportSize({width, height});
    const fits = await page.evaluate(() => {
      const form = document.querySelector('#camera-edit-form');
      const controls = ['host', 'path', 'name', 'room', 'discover', 'save', 'back', 'recommended', 'profile-info'];
      return form.scrollWidth <= form.clientWidth + 1 && controls.every(id => {
        const node = document.getElementById('camera-' + id);
        node.scrollIntoView({block:'nearest'});
        const r = node.getBoundingClientRect();
        return r.width > 0 && r.height > 0 && r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight;
      });
    });
    assert(fits, 'discovered stream geometry ' + width);
  }
  await stream.selectOption('/live/0');
  assert.equal(await page.locator('#camera-recommended').isVisible(), false);
  await stream.evaluate(el => {el.value = '/live/2'; el.dispatchEvent(new Event('change'));});
  assert.equal(await save.isDisabled(), true);
  await name.fill('Garage');
  await page.fill('#camera-room', 'Parking');
  for (const [address, message] of [
    ['10.2.3.5','requires a password'],
    ['10.2.3.6','No compatible stream'],
    ['10.2.3.7','Too many checks'],
    ['10.2.3.8','No streams found'],
    ['10.1.2.3','This stream is already listed']
  ]) {
    await chooseHost(address);
    await hint(message);
    assert.equal(await save.isDisabled(), true);
    assert.equal(await stream.isDisabled(), true);
    assert.equal(await name.inputValue(), 'Garage');
  }
  assert.equal(writes.length, 0);
  await ip.fill('');
  await ip.pressSequentially('10.2.3.9');
  await probe.click();
  await page.waitForSelector('#camera-save:enabled');
  assert.equal(await name.inputValue(), 'Garage');
  assert.equal(await page.inputValue('#camera-room'), 'Parking');
  await stream.selectOption('/live/0');
  await hint('may affect recording');
  assert(await page.isVisible('#camera-hint.camera-warning'));
  let confirmation = '';
  page.once('dialog', d => { confirmation = d.message(); return d.dismiss(); });
  await save.click();
  assert.match(confirmation, /main stream.*network load.*recorder/);
  assert.equal(writes.length, 0);
  page.once('dialog', d => d.accept());
  console.log('camera discovery, host changes, errors and profile selection OK');
  await page.evaluate(() => {
    const button = document.querySelector('#camera-save');
    button.click();
    button.click();
  });
  await editCheck('Saved');
  assert.equal(writes.length, 1);
  assert.equal(settings.cameras.length, 3);
  assert.equal(await page.inputValue('#camera-edit-select'), generatedId);
  assert.deepEqual(writes[0].cameras[2], {id:generatedId, name:'Garage', room:'Parking', host:'10.2.3.9', path:'/live/0'});
  // A disappearing /live/0 must not be silently replaced with /live/1.
  omitPrior = true;
  await probe.click();
  await page.waitForSelector('#camera-path:enabled');
  await hint('previous stream is unavailable');
  assert.equal(await stream.inputValue(), '');
  assert.equal(await save.isDisabled(), true);
  omitPrior = false;
  await probe.click();
  await hint('Select a stream manually');
  assert.equal(await stream.inputValue(), '');
  await stream.selectOption('/live/0');
  assert.equal(await name.inputValue(), 'Garage');
  assert.equal(await save.isDisabled(), true);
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
  assert.equal(await page.locator('[data-camera-id=' + generatedId + '] strong').textContent(), 'Driveway');
  assert.equal(await page.evaluate(() => runs.length), beforeSettings);
  await toggle.click();
  await check('Live');
  assert.equal(await page.evaluate(() => runs[runs.length-1].url), 'api/cameras/v1/' + generatedId + '/index.m3u8');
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
  assert.equal(await page.textContent('#camera-settings'), 'Add camera');
  await page.setViewportSize({width:320,height:568});
  await page.evaluate(() => window.sa02mI18n.setLang('ru'));
  await check('Камеры ещё не добавлены');
  assert.equal(await page.textContent('#camera-settings'), 'Добавить камеру');
  assert(await dialog.evaluate(node => node.scrollWidth <= node.clientWidth + 1));
  await page.click('#camera-settings');
  await page.waitForSelector('#camera-host:enabled');
  assert.equal(await ip.inputValue(), '');
  assert.equal(await page.locator('#camera-choose').isVisible(), false);
  assert.equal(await save.isDisabled(), true);
  assert.equal(await page.locator('#camera-widgets').isVisible(), false);
  // End-to-end default path on an empty panel: type only an IP and save.
  await ip.fill('10.2.3.9');
  await page.waitForSelector('#camera-save:enabled');
  assert.match(await page.textContent('#camera-profile-info'), /704×576.*H264.*25 кадр/);
  await save.click();
  await editCheck('Сохранено');
  assert.equal(settings.cameras.length, 1);
  assert.equal(settings.cameras[0].name, 'Luckfox Ultra W');
  assert.equal(settings.cameras[0].host, '10.2.3.9');
  assert.equal(settings.cameras[0].path, '/live/1');
  assert(settings.cameras[0].room);
  await page.click('#camera-add');
  await ip.fill('10.2.3.9');
  await hint('Рекомендуемый поток уже добавлен');
  assert.equal(await stream.inputValue(), '');
  assert.equal(await save.isDisabled(), true);
  const otherId = await page.inputValue('#camera-id');
  assert.match(otherId, /^cam-[a-f0-9]{16}$/);
  assert.notEqual(otherId, settings.cameras[0].id);
  await stream.selectOption('/live/0');
  await hint('может повлиять на запись');
  assert.equal(await save.isDisabled(), false);
  await chooseHost('10.2.3.10');
  await hint('Выберите поток вручную');
  assert.equal(await name.inputValue(), 'Камера 1');
  assert.equal(await page.inputValue('#camera-id'), otherId);
  assert(!JSON.stringify([otherId, await name.inputValue()]).includes('10.2.3.10'));
  console.log('no intermediate IP checks, opaque IDs, neutral camera name OK');
  assert.equal(await stream.inputValue(), '');
  assert.equal(await save.isDisabled(), true);
  await stream.selectOption('/live/0');
  await hint('может повлиять на запись');
  assert.equal(await save.isDisabled(), false);
  console.log('no automatic main stream, duplicate, missing path, manual selection and confirmation OK');
  page.once('dialog', d => d.accept());
  await page.click('#camera-back');
  await page.click('#camera-close');
  await page.evaluate(() => window.sa02mI18n.setLang('en'));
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
