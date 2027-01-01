// comment-mutation-proof-exempt: real panel, generated inventory and Python document validation.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {mkdtempSync, writeFileSync, rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {chromium} from 'playwright';

const root = fileURLToPath(new URL('../../', import.meta.url));
const web = join(root, 'www/network_config');
const origin = 'http://home-radio.test';
const tmp = mkdtempSync(join(tmpdir(), 'sa02m-radio-ui-'));
const snapshot = join(tmp, 'home.json');
const lamps = [
  {name:'Свет кухни', id:'zb_0011223344556677_1', controls:['power','brightness','color_temp']},
  {name:'Датчик', id:'zb_0011223344556688_2', controls:['temperature','humidity','pressure','battery']},
  {name:'Вход', id:'zb_0011223344556699_1', controls:['contact','occupancy','leak','smoke','illuminance']},
  {name:'Щит', id:'zb_0011223344556600_1', controls:['electrical_power','voltage','energy']},
].map(d => ({...d, model:'Demo', online:true, values:{}, last_seen:Math.floor(Date.now()/1000)}));
const adapter = {id:'aa11223344556677', name:'SONOFF Dongle Plus MG24', port:'ttyUSB0', driver:'cp210x', stack:'ember'};
writeFileSync(snapshot, JSON.stringify({version:1, devices:lamps}));
const run = (src, data = null) => JSON.parse(execFileSync(process.env.PYTHON || 'python3',
  ['-B', '-c', 'import json, sys\nfrom sa02m_alice.config import zigbee, models\n' + src], {
    cwd:root, input:JSON.stringify(data), encoding:'utf8',
    env:{...process.env, SA02M_RADIO_HOME:snapshot, PYTHONPATH:join(root,'opt/sa02m-alice')},
  }));
const devices = run('print(json.dumps(list(zigbee.entries(set()))))');
const additional = {};
const posts = [];
const errors = [];
const browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH || undefined});
try {
  const page = await browser.newPage({viewport:{width:1320,height:900}});
  page.setDefaultTimeout(5000);
  page.on('pageerror', e => errors.push(e.message));
  await page.context().addCookies([{name:'session_token', value:'test', url:origin}]);
  await page.route('**/*', route => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname === '/cgi-bin/zigbee.cgi') {
      return route.fulfill({json:{ok:true, present:true, adapters:[adapter], selected:adapter.id,
        state:'online', error:'', channel:15, join:0, devices:lamps, ...additional}});
    }
    if (url.pathname === '/cgi-bin/sa02m_alice_topics.cgi') return route.fulfill({json:{ok:true, devices}});
    if (url.pathname === '/cgi-bin/sa02m_alice_api.cgi') {
      if (req.method() === 'POST') {
        const data = req.postDataJSON();
        assert.equal(data.action,'upsert_device');
        const [validated, err] = run('print(json.dumps(models.validate_device(json.load(sys.stdin))))', data.device);
        assert.equal(err, null);
        posts.push(validated);
      }
      return route.fulfill({json:{ok:true, devices:{devices:posts, rooms:[]}}});
    }
    if (/^\/(cgi-bin|api)\//.test(url.pathname)) return route.fulfill({json:{ok:true,items:[]}});
    if (url.pathname.startsWith('/static/') || url.pathname === '/index.html')
      return route.fulfill({path:join(web,url.pathname)});
    return route.fulfill({status:404,body:''});
  });
  await page.addInitScript(() => { Object.hasOwn = undefined; });
  await page.goto(origin + '/index.html');
  const row = page.locator('#sh-rows .sh-row-kind');
  const modal = page.locator('#sh-modal');
  const open = async dev => {
    await page.locator('#nav-zigbee').click();
    await page.locator('.zb-device[data-id="' + dev.id + '"] [data-action="home"]').click();
    await modal.waitFor();
  };
  const close = () => page.evaluate(() => window.shCloseModal());
  for (const [i, dev] of lamps.entries()) {
    await open(dev);
    assert.equal(posts.length, i, 'Open must not persist');
    assert.equal(await page.locator('#sh-dev-name').inputValue(), dev.name);
    assert.equal(await page.locator('#sh-dev-export').isChecked(), false);
    assert.equal(await page.locator('#sh-radio-notice').isVisible(), true);
    assert.equal(await page.locator('#sh-dev-homekit').isChecked(), false);
    assert.equal(await row.count(), dev.controls.filter(k => k !== 'color_temp').length);
    for (const button of await page.locator('#sh-rows .sh-row-bind').all()) {
      const box = await button.boundingBox();
      assert.ok(box.width > 10 && box.x >= 0 && box.x + box.width <= page.viewportSize().width + 1);
    }
    if (i === 0) {
      assert.deepEqual(await row.evaluateAll(nodes => nodes.map(n => n.value)), ['switch','wb_brightness']);
      assert.equal(await page.inputValue('#sh-dev-type'), 'devices.types.light');
      if (process.env.SA_ZIGBEE_SHOTS)
        await page.screenshot({path:join(process.env.SA_ZIGBEE_SHOTS, 'home-draft.png')});
    }
    await page.locator('#sh-dev-save').click();
    await page.locator('#sh-device-list .sh-dev-row').nth(i).waitFor();
    assert.equal(posts[i].alice_visible, false);
    assert.ok(!posts[i].homekit_visible);
    assert.ok([...posts[i].properties, ...posts[i].capabilities].every(c => c.mqtt.startsWith('/devices/'+dev.id+'/controls/')));
    await close();
  }
  assert.equal(posts[1].properties.find(p => p.parameters.instance === 'pressure').scale,7.50062);
  assert.deepEqual(posts[0].capabilities[1].parameters.range,{min:0,max:100,precision:1});
  await open(lamps[0]);
  assert.equal(await page.locator('#sh-dev-cancel').isVisible(),true,'Reopen edits existing Home device');
  await close();
  await page.setViewportSize({width:390, height:844});
  await page.evaluate(() => window.sa02mI18n.setLang('en'));
  await page.evaluate(id => window.sa02mZigbeeHome.open(id), lamps[1].id);
  await page.waitForFunction(() => document.getElementById('sh-radio-notice').textContent.includes('CYNTRON Cloud'));
  assert.match(await page.locator('#sh-radio-notice').innerText(), /CYNTRON Cloud/);
  assert.equal(await page.locator('#sh-modal-title').innerText(), lamps[1].name);
  for (const button of await page.locator('#sh-rows .sh-row-bind').all()) {
    const box = await button.boundingBox();
    assert.ok(box.width > 10 && box.x >= 0 && box.x + box.width <= 391);
  }
  if (process.env.SA_ZIGBEE_SHOTS)
    await page.screenshot({path:join(process.env.SA_ZIGBEE_SHOTS, 'home-phone.png')});
  const titles = page.locator('#sh-device-list .sh-dev-row[data-radio] > .mono');
  await titles.first().scrollIntoViewIfNeeded();
  assert.deepEqual(await titles.allTextContents(), lamps.map(d => d.name));
  for (const title of await titles.all()) {
    const box = await title.boundingBox();
    assert.ok(box.width > 140 && box.height < 32, JSON.stringify(box));
  }
  if (process.env.SA_ZIGBEE_SHOTS)
    await page.screenshot({path:join(process.env.SA_ZIGBEE_SHOTS, 'home-phone-devices.png')});
  await close();
  await page.setViewportSize({width:1320, height:900});
  await page.evaluate(() => window.sa02mI18n.setLang('ru'));
  await page.evaluate(() => window.shOpenModal());
  await page.locator('#sh-rows .sh-row-bind').click();
  await page.locator('#sh-pick-search').fill('Zigbee');
  const option = page.locator('#sh-pick-list [data-topic$="/controls/contact"]');
  assert.match(await option.innerText(), /Открытие/);
  await option.click();
  assert.equal(await row.inputValue(),'open');
  assert.equal(await page.locator('#sh-dev-export').isChecked(),false);
  assert.equal(posts.length,4);
  await close();

  // Deliver the same producer-owned snapshot to the native picker and the
  // validator. Unadmitted Bluetooth candidates must not enter either path.
  const now = Math.floor(Date.now() / 1000);
  const dimmer = {name:'Свет Z-Wave', id:'zw_0123456789abcdef_1', model:'Dimmer',
    controls:['power','brightness'], values:{power:1,brightness:51}, last_seen:now,
    online:true, node:9, secure:false};
  const thermometer = {name:'Датчик BLE', id:'ble_123456789abcdef0_1', model:'BTHome v2',
    controls:['temperature','humidity','battery'], values:{temperature:22,humidity:45,battery:80},
    last_seen:now, online:true, saved:true, can_read:true};
  const unadmitted = {...thermometer, id:'ble_2222222222222222_1', saved:false,
    can_read:false, can_save:true, name:'Candidate'};
  const protectedNode = {...dimmer, id:'zw_2222222222222222_1', name:'Secure',
    controls:[], secure:true, online:false};
  const mt = {...dimmer,name:'Свет Matter', id:'mt_00123456789abcde_1',node:'8',endpoint:2,model:'Matter light'};
  const extraMatter = [
    {name:'Датчик протечки Matter',device_type:0x43,values:{leak:1,battery:53},dtype:'devices.types.sensor.water_leak'},
    {name:'Датчик дыма Matter',device_type:0x76,values:{smoke:1,battery:80},dtype:'devices.types.sensor.smoke'},
    {name:'Счётчик Matter',device_type:0x510,values:{voltage:228,electrical_power:-151,energy:61.42},dtype:'devices.types.smart_meter.electricity'},
    {name:'Свет в коридоре',device_type:0x100,values:{power:1},dtype:'devices.types.light'}
  ].map((d,i)=>({...d,id:'mt_112233445566770'+i+'_1', node:'81',endpoint:i+1,online:true,
    model:'Matter',last_seen:now,controls:Object.keys(d.values)}));
  const outlet={...mt,device_type:0x10a,id:'mt_0123456789aaaaaa_1',name:'Meter outlet',
    controls:['voltage','power','brightness'],values:{power:1,brightness:22,voltage:228}};
  const noActions = {...mt, id:'mt_3333333333333333_1',name:'No channels',controls:[],values:{}};
  writeFileSync(snapshot, JSON.stringify({version:1, devices:[...lamps,dimmer,thermometer,mt,...extraMatter,outlet]}));
  devices.splice(0,devices.length,...run('print(json.dumps(list(zigbee.entries(set()))))'));
  additional.multi = true;
  additional.radios = [
    {id:'1111111111111111',protocol:'zwave',name:'Z-Wave.Me UZB',port:'ttyACM0',stack:'zwave'},
    {id:'2222222222222222',protocol:'ble',name:'ASUS USB-BT500',port:'hci0',stack:'bluez'},
    {id:'3333333333333333',protocol:'matter',name:'Matter Server',port:'local',stack:'matter'}
  ];
  additional.protocols = {
    zwave:{devices:[dimmer,protectedNode],selected:additional.radios[0].id,state:'online'},
    matter:{devices:[mt,noActions,...extraMatter,outlet],selected:additional.radios[2].id,state:'online'},
    ble:{devices:[thermometer,unadmitted],selected:additional.radios[1].id,state:'online'}
  };
  const outletRows=devices.filter(d=>d.id===outlet.id);
  assert.equal(outletRows.length,1);
  assert.deepEqual(outletRows[0].channels.other.map(c=>c.zigbee_kind),['voltage']);
  for (const [key,d,other] of [['zwave',dimmer,protectedNode],['ble',thermometer,unadmitted],['matter',mt,noActions],
                              ...extraMatter.map(d=>['matter',d,noActions])]) {
    const before = posts.length;
    await page.click('#nav-zigbee');
    await page.locator('#rf-switch [data-radio="'+key+'"]').click();
    const card = item => page.locator('#rf-cards [data-id="'+item.id+'"]');
    await card(other).waitFor();
    assert.equal(await card(other).locator('[data-action="home"]').count(), 0);
    if(key==='matter') {
      assert.equal(await card(outlet).locator('[data-action="off"],[data-action="on"],[data-action="brightness"]').count(),0);
      if(!d.controls.includes('power'))
        assert.equal(await card(d).locator('[data-action="off"],[data-action="on"],[data-action="brightness"]').count(),0);
    }
    await card(d).locator('[data-action="home"]').click();
    await modal.waitFor();
    assert.equal(await page.inputValue('#sh-dev-name'), d.name);
    assert.equal(await row.count(), d.controls.length);
    if(d.dtype)assert.equal(await page.inputValue('#sh-dev-type'),d.dtype);
    assert.equal(await page.locator('#sh-dev-export').isChecked(), false);
    assert.equal(await page.locator('#sh-dev-homekit').isChecked(), false);
    assert.equal(await page.locator('#sh-radio-notice').isVisible(), true);
    assert.equal(before,posts.length);
    const desktopNames = await page.locator('.sh-dev-row[data-radio] > .mono').evaluateAll(els =>
      els.map(el => ({name:el.textContent, width:el.getBoundingClientRect().width})));
    for (const item of desktopNames)
      assert.ok(item.width >= 100, 'Radio title must not split into individual letters: ' + JSON.stringify(item));
    if (process.env.SA_ZIGBEE_SHOTS)
      await page.screenshot({path:join(process.env.SA_ZIGBEE_SHOTS, 'home-'+key+(d.dtype?'-'+d.endpoint:'')+'.png')});
    await page.click('#sh-dev-save');
    await page.locator('#sh-device-list .sh-dev-row').nth(before).waitFor();
    const saved = posts[before];
    const cap = saved.capabilities || [];
    assert.equal(saved.alice_visible,false);
    assert.ok(!saved.homekit_visible);
    assert.equal(cap.length,d.controls.filter(k=>['power','brightness'].includes(k)).length);
    const bindings = [...cap,...(saved.properties || [])].map(c => c.mqtt).sort();
    assert.deepEqual(bindings,d.controls.map(tag => '/devices/'+d.id+'/controls/'+tag).sort());
    await close();
    await page.evaluate(id => window.sa02mZigbeeHome.open(id),d.id);
    assert.equal(await page.locator('#sh-dev-cancel').isVisible(),true);
    assert.equal(posts.length,before + 1);
    await close();
  }
  // A delayed catalogue must fill the picker without resetting manual edits.
  let release;
  const delayed = new Promise(resolve => { release = resolve; });
  await page.route('**/cgi-bin/sa02m_alice_topics.cgi?format=inventory', async route => {
    await delayed;
    await route.fulfill({json:{ok:true, devices}});
  });
  await page.evaluate(() => {
    document.getElementById('sh-rows').replaceChildren();
    window.pendingOpen = window.shOpenModal();
  });
  await row.first().waitFor({timeout:12000});
  await page.locator('#sh-dev-name').fill('Черновик');
  await page.evaluate(() => { window.originalRow = document.querySelector('#sh-rows .sh-bind-row'); });
  release();
  await page.evaluate(() => window.pendingOpen);
  assert.ok(await page.evaluate(() => window.originalRow === document.querySelector('#sh-rows .sh-bind-row')));
  await page.locator('#sh-rows .sh-row-bind').first().click();
  await page.locator('#sh-pick-modal').waitFor();
  assert.equal(await page.locator('#sh-pick-manual').isVisible(), false);
  assert.ok(await page.locator('#sh-pick-list .sh-pick-dev').count() > 0);
  assert.equal(await page.locator('#sh-dev-name').inputValue(), 'Черновик');
  await close();
  assert.equal(posts.length,7+extraMatter.length);
  console.log('BLE, Z-Wave and Matter → Home: read-only sensor, dimmer, private by default, edit and refusal of secure/unadmitted nodes passed.');
  assert.deepEqual(errors,[]);
  console.log('Zigbee → Home: 4 validated drafts, all 14 channels, no implicit export, reopen and picker passed.');
} finally {
  await browser.close();
  rmSync(tmp,{recursive:true});
}
