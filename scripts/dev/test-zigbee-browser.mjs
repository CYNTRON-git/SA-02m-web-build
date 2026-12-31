// comment-mutation-proof-exempt: synthetic HTTP in Chromium exercises the complete panel and real user input.
import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { mkdir } from 'node:fs/promises';
import { chromium } from 'playwright';

const root = fileURLToPath(new URL('../../www/network_config/', import.meta.url));
const origin = 'http://sa-zigbee.test';
const shots = process.env.SA_ZIGBEE_SHOTS;
if (shots) await mkdir(shots, {recursive: true});
const browser = await chromium.launch();
try {
  const page = await browser.newPage({ viewport: {width: 1320, height: 900} });
  page.setDefaultTimeout(4500);
  const errors = [], actions = [];
  const adapter = { id: 'a1b2c3d4e5f67890', name: 'SONOFF Dongle Plus MG24', port: 'ttyUSB0',
    driver: 'cp210x', stack: 'ember', issue: '' };
  const next = { ok: true, adapters: [], selected: '', state: 'idle', error: '', channel: 0, join: 0, devices: [] };
  const lamp = {identify:true, manufacturer:'SONOFF',ieee:'00:11:22:33:44:55:66:77',nwk:'0x1B13',endpoint:1,role:'router',clusters:[3,6,8,768],id:'zb_0011223344556677_1', name:'Подвес над столом', model:'ZB Light', online:true,
    controls:['power','brightness','color_temp','linkquality'], last_seen: Math.floor(Date.now()/1000),
    values:{power:0,brightness:85,color_temp:305,linkquality:184}};
  const sensor = {id:'zb_0011223344556688_1', name:'Гостиная', model:'SNZB-02P', online:true,
    controls:['temperature','humidity','battery','linkquality'], last_seen:lamp.last_seen,
    values:{temperature:22.3,humidity:44,battery:92,linkquality:143}};
  const contact = {id:'zb_0011223344556699_1',name:'Окно в кабинете',model:'SNZB-04P',online:false,
    controls:['contact','battery'],last_seen:lamp.last_seen-90000,values:{contact:0,battery:36}};
  let discovered = 0, fail = false, hold = false, dispatch;
  page.on('pageerror', e => errors.push(e.message));
  await page.context().addCookies(['session_token','sa02m_csrf'].map(name => ({name, value:'c'.repeat(64), url:origin})));
  await page.route('**/*', async route => {
    const req = route.request(), url = new URL(req.url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname === '/cgi-bin/zigbee.cgi') {
      if (req.method() === 'POST') {
        assert.equal(req.headers()['x-sa02m-csrf'], 'c'.repeat(64));
        const action = req.postDataJSON();
        actions.push(action);
        if (hold) await new Promise(resolve => { dispatch = resolve; });
        const dev = next.devices.find(d => d.id === action.id);
        switch (action.action) {
          case 'start': Object.assign(next,{selected:action.adapter,state:'error',error:'not_formed'}); break;
          case 'form': Object.assign(next,{state:'online',channel:action.channel,error:''}); break;
          case 'stop': Object.assign(next,{selected:'',state:'idle',join:0,channel:0,devices:[]}); break;
          case 'join': next.join = action.seconds; break;
          case 'rename': dev.name = action.name; break;
          case 'set': dev.values[action.control] = action.value; break;
          case 'remove': next.devices = next.devices.filter(d => d.id !== dev.id); break;
          case 'identify': break;
          case 'configure': dev.configured = true; break;
          case 'read': return route.fulfill({json:{ok:false,error:'timeout'}});
          default: throw new Error('Unexpected action');
        }
        return route.fulfill({json: {ok:true}});
      }
      if (url.search === '?presence=1') {
        discovered++;
        return route.fulfill({json:{ok:true,present:next.adapters.length > 0}});
      }
      return route.fulfill({json:fail ? {ok:false,error:'unavailable'} : next});
    }
    if (/^\/(cgi-bin|api)\//.test(url.pathname)) return route.fulfill({json:{ok:true,variant:'sa02m-1eth',items:[]}});
    const file = path.join(root,url.pathname === '/' ? 'index.html' : url.pathname);
    if (!file.startsWith(root)) return route.abort();
    return route.fulfill({path:file});
  });
  const byId = id => page.locator('#zb-'+id);
  const nav = page.locator('#nav-zigbee');
  const click = id => byId(id).click();
  const shot = async name => {
    await page.waitForTimeout(260);
    const outside = await page.evaluate(() => {
      const main = document.querySelector('.main').getBoundingClientRect();
      return [...document.querySelectorAll('#tab-zigbee button, #tab-zigbee input, #tab-zigbee select, .zb-device')]
        .filter(el => {
          const box = el.getBoundingClientRect();
          return box.width && (box.left < main.left - 1 || box.right > main.right + 1 || box.height < 43);
        }).map(el => el.id || el.className);
    });
    assert.deepEqual(outside, [], name);
    if (page.viewportSize().width <= 390) {
      const headerFit = await page.evaluate(() => {
        const logo = document.querySelector('.topbar-logo-img').getBoundingClientRect();
        const controls = document.querySelector('.topbar-controls').getBoundingClientRect();
        const brand = document.querySelector('.topbar-branding');
        return logo.width > 0 && logo.right <= controls.left && brand.scrollWidth <= brand.clientWidth;
      });
      assert.ok(headerFit, name + ' must fit logo and version');
    }
    if (shots) await page.screenshot({path:path.join(shots,name+'.png')});
  };
  await page.goto(origin+'/#zigbee');
  assert.equal(await nav.count(),1);
  assert.equal(await nav.isVisible(),false);
  assert.equal(await page.locator('#tab-dashboard').isVisible(),true);
  await page.waitForTimeout(400);
  assert.ok(discovered);
  const wake = () => page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
  next.adapters = [{...adapter, issue:'driver', port:''}];
  await wake();
  await nav.click();
  await byId('issue').waitFor();
  assert.match(await byId('issue').innerText(), /драйвер/iu);
  assert.equal(actions.length,0);
  assert.equal(await byId('start').isEnabled() && await byId('start').isVisible(),false);
  next.adapters = [{...adapter,id:'1234567890abcdef',port:'ttyUSB1',issue:'busy'},adapter];
  await click('refresh');
  await byId('adapter').selectOption('1234567890abcdef');
  assert.match(await byId('issue').innerText(), /занят/iu);
  await byId('adapter').selectOption(adapter.id);
  await shot('choose');
  await click('start');
  await click('form');
  await click('cancel');
  assert.deepEqual(actions,[{action:'start',adapter:adapter.id}]);
  await click('form');
  await byId('channel').selectOption('20');
  await shot('form');
  await click('confirm');
  await click('join');
  await byId('close').waitFor();
  assert.deepEqual(actions.slice(-2),[{action:'form',adapter:adapter.id,channel:20},{action:'join',seconds:120}]);
  await shot('joining');
  next.interviews = [lamp.ieee];
  await click('refresh');
  await byId('interviews').getByText(/00:11/).waitFor();
  next.interviews = [];
  next.added = [lamp.ieee];
  next.devices = [lamp,sensor,contact];
  await click('close');
  await page.waitForSelector('.zb-device');
  assert.equal(actions.at(-1).seconds,0);
  assert.equal(await page.locator('.zb-device').count(),3);
  await byId('show-new').waitFor();
  await click('show-new');
  assert.equal(await page.locator('.zb-device:visible').count(),1);
  await byId('filter').selectOption('all');
  await page.evaluate(() => document.querySelector('.main').scrollTo(0,0));
  await shot('network');
  await click('rows');
  await shot('list');
  await byId('filter').selectOption('offline');
  assert.equal(await page.locator('.zb-device:visible').count(),1);
  await byId('filter').selectOption('all');
  await byId('search').fill('0011223344556677');
  assert.equal(await page.locator('.zb-device:visible').count(),1);
  await byId('search').fill('XXX');
  await click('clear');
  assert.equal(await page.locator('.zb-device:visible').count(),3);
  await click('grid');
  await page.locator('[data-action="identify"]').click();
  await byId('message').getByText(/5 секунд/).waitFor();
  assert.deepEqual(actions.at(-1),{action:'identify',id:lamp.id});
  const first = page.locator('.zb-device').first();
  const act = key => first.locator('[data-action="'+key+'"]').click();
  hold = true;
  await act('on');
  await first.locator('[data-action="on"]:disabled').waitFor();
  await first.locator('[data-action="on"]').evaluate(btn => btn.click());
  await page.waitForTimeout(230);
  assert.equal(actions.filter(a => a.action === 'set').length,1);
  hold = false;
  dispatch();
  await first.locator('[data-action="off"]:enabled').waitFor();
  assert.deepEqual(actions.at(-1),{action:'set',control:'power',id:lamp.id,value:1});
  await act('brightness');
  await byId('number').fill('75');
  await click('confirm');
  await page.waitForFunction(() => document.querySelector('.zb-device').textContent.includes('75'));
  assert.equal(actions.at(-1).value,75);
  await byId('search').fill(sensor.model);
  assert.equal(await page.locator('.zb-device:visible').count(),1);
  await byId('search').fill('');
  await act('color_temp');
  await byId('number').fill('100');
  await click('confirm');
  assert.equal(await byId('dialog').isVisible(),true);
  await byId('number').fill('400');
  await click('confirm');
  await page.waitForFunction(() => document.querySelector('.zb-device').textContent.includes('400'));
  assert.deepEqual(actions.at(-1),{action:'set',id:lamp.id,control:'color_temp',value:400});
  await first.locator('summary').click();
  assert.match(await first.locator('.zb-passport').innerText(),/00:11:22:33/);
  await act('configure');
  await click('confirm');
  await first.locator('.zb-passport').getByText('Выполнена').waitFor();
  await shot('detail');
  await act('rename');
  const hostile = '<img src=x onerror=alert(1)>';
  await byId('name').fill(hostile);
  await wake();
  await page.waitForTimeout(250);
  assert.equal(await byId('name').inputValue(),hostile);
  await click('confirm');
  await first.getByText(hostile,{exact:true}).waitFor();
  assert.equal(await first.locator('img').count(),0);
  await act('read');
  await byId('message').getByText(/ответ/iu).waitFor();
  await act('remove');
  await click('cancel');
  assert.equal(actions.at(-1).action,'read');
  await act('remove');
  await click('confirm');
  await page.waitForFunction(() => document.querySelectorAll('.zb-device').length === 2);
  next.added = [];
  const few = next.devices;
  next.devices = Array.from({length:64}, (_,i) => ({...sensor, id:'zb_'+String(i).padStart(16,'0')+'_1',
    name:'Датчик '+(i+1), values:{...sensor.values,battery:i+5}}));
  await click('refresh');
  await page.waitForFunction(() => document.querySelectorAll('.zb-device').length === 64);
  await byId('sort').selectOption('charge');
  await byId('filter').selectOption('battery');
  assert.equal(await page.locator('.zb-device:visible').count(),16);
  await click('rows');
  await shot('many');
  await page.setViewportSize({width:390,height:844});
  await click('options');
  await byId('filter').selectOption('all');
  await click('options');
  await shot('mobile-list');
  await click('grid');
  next.devices = few;
  await click('refresh');
  await page.waitForFunction(() => document.querySelectorAll('.zb-device').length === 2);
  await page.evaluate(() => window.sa02mI18n.setLang('en'));
  await page.waitForSelector('[lang="en"]');
  await page.evaluate(() => document.documentElement.dataset.theme = 'light');
  await page.setViewportSize({width:390,height:844});
  await shot('phone-en');
  assert.match(await page.locator('#tab-zigbee').innerText(), /Temperature/);
  await page.setViewportSize({width:320,height:690});
  await shot('small');
  fail = true;
  await click('refresh');
  await byId('stale').waitFor();
  assert.ok(await byId('join').isDisabled());
  fail = false;
  await click('refresh');
  await byId('stale').waitFor({state:'hidden'});
  await page.setViewportSize({width:820,height:900});
  await shot('tablet');
  await page.evaluate(() => window.sa02mI18n.setLang('ru'));
  await page.waitForSelector('[lang="ru"]');
  await page.setViewportSize({width:375,height:800});
  await shot('phone-ru');
  for (const width of [320,360,370]) {
    await page.setViewportSize({width,height:720});
    await shot('phone-ru-' + width);
  }
  await click('stop');
  await byId('start').waitFor();
  next.adapters = [];
  await wake();
  await page.locator('#tab-dashboard').waitFor();
  assert.equal(await nav.getAttribute('hidden'),'');
  next.adapters = [adapter];
  await page.reload();
  await byId('start').waitFor();
  assert.equal(actions.at(-1).action,'stop');
  await page.locator('#nav-burger').click();
  await nav.click();
  assert.ok(await nav.evaluate(n => n.classList.contains('active')));
  await page.waitForTimeout(260);
  assert.equal(await page.locator('.app.nav-open').count(),0);
  assert.deepEqual(errors,[]);
  console.log('Zigbee hotplug, controls, confirmation, stale state, RU/EN and geometry passed.');
} finally {
  await browser.close();
}
