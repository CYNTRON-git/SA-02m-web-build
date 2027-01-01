// comment-mutation-proof-exempt: integration with Chromium and a synthetic HTTP transport.
import {chromium} from 'playwright';
import assert from 'node:assert/strict';
import {mkdir} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import path from 'node:path';

const root = fileURLToPath(new URL('../../www/network_config/', import.meta.url));
const origin = 'http://radio.test';
const shots = process.env.SA_ZIGBEE_SHOTS;
if (shots) await mkdir(shots,{recursive:true});
const browser = await chromium.launch();
try {
  const page = await browser.newPage({viewport:{width:1440,height:940}});
  page.setDefaultTimeout(5000);
  await page.addInitScript(()=>{ Object.hasOwn = undefined; });
  const errors = [], posts = [];
  page.on('pageerror',err=>errors.push(err.message));
  const adapter = (protocol,k,name,stack,port,driver) => ({
    protocol, id:k.repeat(16), name, stack, port, driver, generation:'3', issue:'', confirm:true
  });
  const station = 'Z-Wave.Me Z-Station';
  const zw = adapter('zwave','a',station,'zwave','ttyUSB9','cp210x');
  const le = adapter('ble','b','ASUS USB-BT500','bluez','hci3','btusb');
  const th = adapter('thread','c','Nordic nRF528xx · OpenThread','otcli','ttyACM0','cdc_acm');
  const zb = adapter('zigbee','d',station,'ember','ttyUSB1','cp210x');
  const mesh = adapter('mesh','e','ASUS USB-BT500','mesh','hci3','btusb');
  const dfu = {...adapter('usb','f','Nordic nRF52840 · DFU','dfu','ttyACM2','cdc_acm'),issue:'dfu'};
  const state = () => ({state:'idle', selected:'', mode:'', devices:[], info:'', seconds:0});
  const protocols = {zwave:state(),ble:state(),thread:state(),mesh:state()};
  const data = {ok:true,adapters:[],state:'idle',selected:'',devices:[],channel:0,join:0,radios:[dfu],protocols};
  const now = Date.now()/1000;
  const lamp = {name:'Свет над столом',node:5,id:'zw_0000000000000005_1',manufacturer:'0x010F',model:'0102:1000',
    online:true,controls:['brightness','power'],values:{brightness:43,power:1},last_seen:now};
  const battery = {id:'ble_0000000000000006_1',name:'Термометр в гостиной',address:'BC:33:44:55:66:77',
    kind:'bthome',model:'BTHome v2',online:true,can_save:true,controls:['temperature','humidity','battery'],
    values:{temperature:22.75,humidity:46,battery:89},rssi:-58,last_seen:now};
  await page.context().addCookies(['session_token','sa02m_csrf'].map(name=>({name,value:'c'.repeat(64),url:origin})));
  await page.route('**/*',async route=>{
    const req = route.request(), url = new URL(req.url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname === '/cgi-bin/zigbee.cgi') {
      if (req.method() === 'GET') return route.fulfill({json:url.search ?
        {ok:true,present:!!(data.radios.length+data.adapters.length),multi:true} : data});
      assert.equal(req.headers()['x-sa02m-csrf'],'c'.repeat(64));
      const body = req.postDataJSON();
      posts.push(body);
      const slot = body.protocol ? protocols[body.protocol] : data;
      if (['start','exclude','attach','detach','include','create'].includes(body.action)) assert.equal(body.confirmed,true);
      if (body.action === 'start') {
        assert.equal(body.generation,'3');
        Object.assign(slot,{selected:body.adapter,state:'online',can_include:true,can_exclude:true});
      }
      if (body.action === 'create') slot.created = true;
      if (body.action === 'scan') {
        if (body.protocol === 'ble') slot.devices = [battery,{...battery,id:'ble_0000000000000007_1',
          address:'D0:33:44:55:66:78',name:'<svg onload=alert(1)>',controls:[],can_save:false,kind:'encrypted',model:'BTHome'}];
        if (body.protocol === 'zwave') slot.devices = [lamp,{...lamp,name:'Замок',node:6,id:'zw_0000000000000006_1',
          secure:true,online:false,controls:[],values:{}}];
        if (body.protocol === 'thread') slot.devices = [{id:'th_p_0000000000000001',name:'Workshop',channel:15,
          rssi:-62,details:'PAN 3781 · XPAN 0000000000000001 · LQI 220',online:true}];
        if (body.protocol === 'mesh') slot.devices = [{id:'mesh_0',name:'Mesh · 4013dd2a',model:'PB-ADV',
          uuid:'4013dd2a-87de-4ab1-b0e8-1234567890ab',online:true}];
      }
      if (['exclude','include'].includes(body.action)) Object.assign(slot,{mode:body.action,seconds:60});
      if (body.action === 'cancel') Object.assign(slot,{mode:'',seconds:0});
      if (body.action === 'set') lamp.values[body.control] = body.value;
      if (body.action === 'save') Object.assign(battery,{saved:true,can_save:false,can_read:true});
      if (body.action === 'rename') battery.name = body.name;
      if (body.action === 'stop') Object.assign(slot,state());
      return route.fulfill({json:{ok:true}});
    }
    if (/^\/(cgi-bin|api)\//.test(url.pathname)) return route.fulfill({json:{ok:true,variant:'sa02m-1eth',items:[]}});
    const file = path.join(root,url.pathname === '/'?'index.html':url.pathname);
    if (!file.startsWith(root)) return route.abort();
    return route.fulfill({path:file});
  });
  const id = key => page.locator('#rf-'+key);
  const act = key => page.locator('#rf-panel [data-action="'+key+'"]').first().click();
  const tab = protocol => page.locator('[data-radio="'+protocol+'"]').first().click();
  const ok = () => id('accept').click();
  const shot = async label => {
    await page.waitForTimeout(200);
    const bad = await page.evaluate(()=>{
      const frame = document.querySelector('.main').getBoundingClientRect();
      return [...document.querySelectorAll('#tab-zigbee button,#tab-zigbee input,#tab-zigbee select,.rf-device')]
        .filter(n=>{ const r=n.getBoundingClientRect(); return r.width && (r.left < frame.left-1 || r.right > frame.right+1 || r.height<43); })
        .map(n=>n.id || n.className);
    });
    assert.deepEqual(bad,[],label);
    const overlap = await page.evaluate(()=>{
      if (innerWidth < 1024) return false;
      return [...document.querySelectorAll('#rf-cards.rf-compact .rf-device')].some(row=>{
        const left = row.querySelector('h4')?.getBoundingClientRect();
        const right = row.querySelector('.rf-actions')?.getBoundingClientRect();
        const middle = row.querySelector('dl')?.getBoundingClientRect();
        return right?.width && (right.left < left.right || (middle?.width && right.left < middle.right));
      });
    });
    assert.equal(overlap,false,label+' action column');
    if (shots) await page.screenshot({path:path.join(shots,label+'.png')});
  };
  await page.goto(origin+'/#zigbee');
  await page.locator('#nav-zigbee').click();
  await id('tip').getByText(/DFU/).waitFor();
  await shot('dfu');
  assert.equal(posts.length,0);
  data.radios = [zw,le,th,mesh];
  data.adapters = [{...zb,issue:'verify_station'}];
  await page.locator('#zb-refresh').click();
  await tab('zigbee');
  await page.locator('#zb-issue').getByText(/Z-Station/).waitFor();
  await tab('zwave');
  await act('start');
  assert.match(await id('context').innerText(),/RU/);
  await id('cancel').click();
  assert.equal(posts.length,0);
  await act('start');
  data.adapters = [zb];
  await ok();
  await act('scan');
  await id('cards').getByText('Замок').waitFor();
  assert.equal(await id('cards').locator('article').last().locator('[data-action="on"]').count(),0);
  await shot('zwave');
  await act('brightness');
  await id('input').fill('36');
  await ok();
  await id('cards').getByText(/36\s*%/).waitFor();
  assert.deepEqual(posts.at(-1),{action:'set',protocol:'zwave',id:lamp.id,adapter:zw.id,control:'brightness',value:36});
  await act('include');
  await shot('consent');
  await ok();
  await act('cancel');
  await act('exclude');
  await id('cancel').click();
  assert.equal(posts.at(-1).action,'cancel');
  await tab('zigbee');
  await page.locator('#zb-start').click();
  await ok();
  await page.locator('#zb-join').waitFor();
  assert.deepEqual(posts.at(-1),{action:'start',adapter:zb.id,generation:'3',confirmed:true});
  await tab('ble');
  await act('start');
  await ok();
  await act('scan');
  await act('save');
  await id('cards').getByText('Сохранено').waitFor();
  await act('rename');
  await id('input').fill('Гостиная');
  await ok();
  await id('cards').getByText('Гостиная').waitFor();
  assert.equal(await id('cards').locator('svg').count(),0);
  await shot('ble');
  await id('query').fill('BC:33');
  assert.equal(await id('cards').locator('article:visible').count(),1);
  await id('query').fill('');
  await id('rows').click();
  for (const width of [1024,820,390,320]) {
    await page.setViewportSize({width,height:900});
    await shot('ble-'+width);
  }
  await act('stop');
  await tab('mesh');
  await act('start'); await ok(); await act('create'); await ok(); await act('scan');
  await id('cards').getByText(/PB-ADV/).waitFor();
  await shot('mesh');
  await tab('thread');
  await act('start'); await ok(); await act('scan');
  await id('cards').getByText('Workshop').waitFor();
  await shot('thread');
  await act('attach'); await ok();
  await page.evaluate(()=>window.sa02mI18n.setLang('en'));
  await page.locator('[lang=en]').waitFor();
  await page.evaluate(()=>document.documentElement.dataset.theme='light');
  await page.setViewportSize({width:1280,height:900});
  await shot('thread-light');
  await tab('zwave');
  await id('cards').getByText('S0/S2 required',{exact:true}).waitFor();
  await shot('zwave-light');
  // Switching to an admitted Z-Wave JS owner must not expose Classic inclusion.
  await act('stop');
  await page.locator('#rf-controls [data-action="start"]').waitFor();
  zw.backend = 'zwave-js';
  protocols.zwave = {...state(),backend:'zwave-js',info:'Z-Wave JS · S2 · RF RU',
    devices:[{...lamp,security:'S2 Authenticated'},{...lamp,id:'zw_005566778899aabb_1',
              name:'Entry',secure:true,online:false,controls:[],values:{}}]};
  await page.locator('#zb-refresh').click();
  await id('info').getByText(/Z-Wave JS/).waitFor();
  await act('start');
  assert.match(await id('context').innerText(),/Z-Wave JS/);
  await ok();
  await id('cards').getByText(/S2 Authenticated/).waitFor();
  assert.equal(posts.at(-1).backend,'zwave-js');
  assert.equal(await id('controls').locator('[data-action="include"],[data-action="exclude"]').count(),0);
  await shot('s2');
  const mt = adapter('matter','8','Matter Server','matter','local','OHF · Unix');
  data.adapters = [];
  data.radios = [mt];
  protocols.matter = {...state(), info:'Matter · API 15 · 1',
    devices:[{...lamp,id:'mt_1122334455667788_1',node:19,endpoint:1}],
    discovered:[{name:'New sensor',manufacturer:'900',model:'2001'}]};
  await page.locator('#zb-refresh').click();
  await id('model').getByText('Matter Server').waitFor();
  await act('start'); await ok();
  await id('cards').getByText(/EP 1/).waitFor();
  assert.deepEqual(posts.at(-1),{action:'start',protocol:'matter',confirmed:true,adapter:mt.id,generation:'3'});
  assert.equal(await id('discovered').getByText(/New sensor/).count(),1);
  await act('brightness'); await id('input').fill('42'); await ok();
  await page.waitForFunction(()=>document.getElementById('rf-accept').closest('dialog').open === false);
  assert.deepEqual(posts.at(-1),{action:'set',protocol:'matter',id:'mt_1122334455667788_1',
                               adapter:mt.id,control:'brightness',value:42});
  await shot('matter');
  await page.evaluate(()=>window.sa02mI18n.setLang('ru'));
  await page.locator('[lang=ru]').waitFor();
  await page.setViewportSize({width:360,height:800});
  await shot('matter-phone');
  const mtMeter={id:'mt_1133557799002244_1', node:'51', endpoint:2, name:'Счётчик', device_type:0x510,
    controls:['electrical_power','voltage','energy'],values:{electrical_power:-172,voltage:229.2,energy:71.3},online:true};
  const mtLeak={id:'mt_2244668800113355_1',node:'52',endpoint:1,name:'Протечка под раковиной',device_type:0x43,
    controls:['leak','battery'],values:{leak:1,battery:50},online:true};
  const mtSmoke={id:'mt_3344556677889911_1',node:'52',endpoint:3,name:'Дым в прихожей',device_type:0x76,
    controls:['smoke'],values:{smoke:1},online:false};
  Object.assign(protocols.matter,{configured_endpoints:6,active_endpoints:4,
    devices:[...protocols.matter.devices,mtMeter,mtLeak,mtSmoke]});
  await page.locator('#zb-refresh').click();
  await id('cards').getByText(mtMeter.name,{exact:true}).waitFor();
  assert.deepEqual(await id('matter-metrics').locator('dd').allTextContents(), ['3','3 / 4','1','6']);
  const card=d=>id('cards').locator('[data-id="'+d.id+'"]');
  assert.ok((await card(mtMeter).innerText()).includes('-172'));
  assert.match(await card(mtLeak).innerText(),/Тревога/);
  assert.doesNotMatch(await card(mtSmoke).innerText(),/Тревога/);
  for(const d of [mtMeter,mtLeak,mtSmoke]){
    assert.equal(await card(d).locator('[data-action="on"],[data-action="off"],[data-action="brightness"]').count(),0);
    assert.equal(await card(d).locator('[data-action="home"]').count(),1);
  }
  await id('matter-guide').locator('summary').click();
  await id('filter').selectOption('meter');
  assert.equal(await id('cards').locator('article:visible').count(),1);
  await shot('matter-meter-phone');
  await id('filter').selectOption('alarm');
  assert.equal(await id('cards').locator('article:visible').count(),2);
  await id('matter-guide').locator('summary').click();
  await id('filter').selectOption('all');await id('grid').click();
  await page.setViewportSize({width:1440,height:1050});
  await shot('matter-extended');
  await page.setViewportSize({width:320,height:840});await shot('matter-320');
  protocols.matter.mode='scan';protocols.matter.seconds=27;
  await page.locator('#zb-refresh').click();
  await page.waitForFunction(()=>document.getElementById('rf-progress').max===30);
  assert.equal(await id('panel').locator('input[type=password]').count(),0);
  console.log('PASS Matter adapter, unadmitted discovery, writes, S2 owner and Classic denial');
  data.radios = []; data.adapters = [];
  await page.locator('#zb-refresh').click();
  await page.locator('#tab-dashboard').waitFor();
  assert.deepEqual(errors,[]);
  console.log('PASS DFU, dual controller, Z-Wave, BLE, Mesh, Thread, RU/EN, viewports and hot unplug');
} finally {
  await browser.close();
}
