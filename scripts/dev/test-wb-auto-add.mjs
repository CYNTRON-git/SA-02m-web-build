// comment-mutation-proof-exempt: browser clicks exercise shipped modules and inspect the outgoing configuration.
import assert from 'node:assert/strict';
import {fileURLToPath} from 'node:url';
import {chromium} from 'playwright';

const origin = 'http://sa02m.test';
const web = new URL('../../www/network_config/', import.meta.url);
const line = {baudrate:9600, stopbits:2};
const port = '/dev/COM1';
const wb = [
  [1, 'WB-MR6C', 'WBMR6C', 'mr6cG', '1.23.0', 'wb-mr6c'],
  [2, 'WB-LED', 'WB-LED', 'ledGe', '3.7.1', 'wb-led'],
  [3, 'WB-DALI3', 'WB-DALI', 'dali3G15', '1.0.2', 'wb-dali'],
].map(([addr, name, wb_model, signature, wb_fw, template]) => ({
  ...line, addr, type:'template', type_name:name, name, wb_model, signature, wb_fw, template,
  wb_serial:0xf0000000 + addr, register_serial:0xf0000000 + addr,
  register_serial_source:'FC04:270:high-low',
}));
const mr = ['6DO5DI2AO','6AI2AO'].map((signature, i) => ({
  ...line, addr:4+i, type:'mr02m', type_name:signature, signature, module_type:11+i, register_serial:101+i,
}));
const existing = {...line, id:'manual', name:'Manual', type:'mr02m', module_type:12,
  port, address:5, fast_modbus:false, poll_s:7, channels:{}};
const mixed = [...wb, ...mr];
const duplicate = {...wb[0], addr:12};
const diagnostic = {...line, addr:10, signature:'ledGe', type:'template', type_name:'WB-LED',
  template:'wb-led-diag', register_serial:710, register_serial_source:'FC04:270:high-low'};
const invalid = [
  {...wb[0], addr:6, fast_serial:42},
  {...wb[1], addr:7, wb_serial:0xffffffff, register_serial:0xffffffff},
  {...wb[2], addr:8, template:'wb-unknown'},
  {addr:9, type:'template', type_name:'unknown', signature:'unknown'},
  {...wb[1], addr:11, wb_model:'WBMR6C'},
  {...wb[1], addr:13, wb_fw:'3.8.0'}, // This revision requires wb-led-fw-3.8.
  {...wb[2], addr:14, wb_fw:'invalid'},
  {...wb[0], addr:15, signature:'mdm3G', wb_model:'WB-UNKNOWN', wb_fw:'1.2.3', template:'wb-mr3',
    name:'WB-MR3', type_name:'WB-MR3', wb_serial:715, register_serial:715, fast_serial:715},
  {...wb[1], addr:16, serial_hex:'0x00000001'},
  {...wb[0], addr:17, signature:'mr3G', wb_model:'WBMR3', wb_fw:'1.2.3', template:'wb-mr3-fw-0.1',
    name:'WB-MR3', type_name:'WB-MR3', wb_serial:717, register_serial:717, fast_serial:717},
  {...wb[0], addr:18, signature:'mdm3G', wb_model:'WBMD3', wb_fw:'2.12.0', template:'wb-mdm3',
    name:'WB-MDM3', type_name:'WB-MDM3', wb_serial:718, register_serial:718, fast_serial:718},
];
const templates = wb.map(d => ({name:d.template, device_type:d.template, title:d.name, wb:true, lazy:true}));

async function exercise(page, mode) {
  const flash = mode === 'flasher', gateway = mode === 'gateway';
  await page.setViewportSize({width:gateway ? 500 : 1440, height:960});
  const errors = [], mutations = [], scans = [], saves = [];
  let operation;
  const recordError = e => errors.push(e.message);
  page.on('pageerror', recordError);
  await page.route('**/*', async route => {
    const req = route.request(), url = new URL(req.url()), path = url.pathname;
    const json = data => route.fulfill({json:data});
    try {
      assert.equal(url.origin, origin);
      if (req.method() !== 'GET') {
        assert.equal(req.method(), 'POST');
        const body = req.postDataJSON();
        if (path === '/api/flasher/scan') {
          scans.push(body);
          return await json({job_id:'mock'});
        }
        if (path === '/cgi-bin/mqtt_scan.cgi') {
          scans.push(body);
          const devices = gateway ? [wb[0], ...invalid, diagnostic] : [...mixed, duplicate];
          const rows = body.phase === 'fast' ? devices.slice(0,1) :
            devices.filter(d => d.addr >= body.addr_from && d.addr <= body.max_addr);
          return await json({event:'done', ok:true, devices:rows});
        }
        mutations.push(path);
        if (path === '/cgi-bin/mqtt_config.cgi') {
          saves.push(body);
          return await json(gateway ? {ok:false,error:'fixture_refusal'} : {ok:true});
        }
        assert.equal(path, '/cgi-bin/services_ctrl.cgi');
        assert.deepEqual(body, {id:'mqtt-bridge', action:mutations.length === 2 ? 'stop' : 'start'});
        operation = {...body, op_id:String(mutations.length).padStart(32,'0')};
        return await json({ok:true, pending:true, ...operation});
      }
      if (path === '/api/flasher/ports') return await json({ports:['COM1','COM2'].map(key =>
        ({key, device_path:'/dev/'+key, exists:true, busy_pids:[], active_services:[], active_job:null}))});
      if (path === '/api/flasher/firmware') return await json({entries:[
        {file:'fixture.wbfw',channel:'upload',kind:'app',downloaded:true,signatures:['mr6cG']},
        {file:'other.wbfw',channel:'upload',kind:'app',downloaded:true,signatures:['ledGe']},
      ]});
      if (path === '/api/flasher/jobs/mock/events') return await route.fulfill({
        contentType:'text/event-stream', body:'event: end\ndata: {"state":"done"}\n\n',
      });
      if (path === '/api/flasher/jobs/mock') {
        const devices = mixed.map(({addr, ...d}) => ({
          ...d, address:addr, parity:'N', app_version:d.wb_fw || '1.0.0.1',
          serial:d.register_serial, serial_dec:String(d.register_serial), wb_scan_serial:d.register_serial,
        }));
        devices.push({...line, address:6, parity:'N', signature:'mr6cG', app_version:'1.23.0',
          serial:601, serial_dec:'601', wb_scan_serial:601});
        return await json({state:'done', port:'COM1', devices});
      }
      if (path === '/cgi-bin/mqtt_config.cgi') return await json({devices:[existing],
        capabilities:{rtu_tcp_types:['template','mr02m']}});
      if (path === '/cgi-bin/mqtt_templates.cgi') {
        const name = url.searchParams.get('name');
        return await json({ok:true, templates:name ? templates.filter(t => t.name === name)
          .map(t => ({...t, lazy:false, channels:[]})) : templates});
      }
      const active = operation?.action !== 'stop';
      if (path === '/cgi-bin/services_ctrl.cgi') return await json(url.searchParams.has('result')
        ? {ok:true,...operation}
        : {ok:true,services:[{id:'mqtt-bridge',installed:true,active:active?'active':'inactive'}]});
      if (path === '/cgi-bin/mqtt_status.cgi') return await json({bridge_active:active,bridge_disabled:!active});
      if (/^\/(api|cgi-bin)\//.test(path)) return await json({ok:true});
      const file = new URL('.'+path, web);
      assert.ok(file.href.startsWith(web.href));
      await route.fulfill({path:fileURLToPath(file)});
    } catch (err) {
      errors.push(path+' '+err.message);
      await route.abort().catch(() => {});
    }
  });
  try {
    await page.goto(origin+'/index.html?mode='+mode);
    await page.evaluate(tab => {
      if (typeof teardownStatusPolling === 'function') teardownStatusPolling();
      window.refreshes = [];
      window.wbWidgetsRefresh = () => window.refreshes.push('widgets');
      window.addEventListener('mqtt-config-applied', () => window.refreshes.push('event'));
      window.switchTab(tab);
    }, flash ? 'flasher' : 'mqtt');
    const scansByMode = await page.evaluate(proto => [
      ['WBMAO4', 'mao4G', '2.8.0', 'wb-mao4'],
      ['WBMAO4', 'mao4G', '2.9.0', 'wb-mao4-fw-2.9'],
      ['WB-MAO4-20mA', 'mao4-20maG', '2.8.0', 'wb-mao4-20ma'],
      ['WB-MAO4-20mA', 'mao4-20maG', '2.9.0', 'wb-mao4-20ma-fw-2.9'],
      ['WB-MRM2-mini/NC', 'mrm2miniNCG', '1.4.0', 'wb-mrm2-mini-nc'],
    ].map(([wb_model, signature, wb_fw, template]) =>
      window.mqttWbScan.inspect({...proto, wb_model, signature, wb_fw, template})), wb[0]);
    for (const row of scansByMode) {
      assert.ok(row.eligible, row.template);
      assert.match(row.support, row.template.endsWith('-nc') ? /диагност/i : /управлен/i);
      assert.equal(row.serial, wb[0].wb_serial);
    }
    const rows = page.locator(flash ? '#flasher-devices-table tbody tr' : '#mqtt-scan-results tbody tr');
    const byAddress = addr => rows.filter({has:page.locator('td:first-child').filter({hasText:new RegExp('^'+addr+'$')})});
    if (flash) {
      await page.selectOption('#flasher-port','COM1');
      await page.locator('#flasher-baudrates input:checked:not([value="9600"])').evaluateAll(inputs =>
        inputs.forEach(input => input.click()));
      await page.click('#flasher-scan-btn');
      await page.locator('#flasher-wb-add-all').waitFor();
      assert.equal(scans[0].port,'COM1');
      assert.deepEqual(scans[0].baudrates,[9600]);
      assert.equal(await byAddress(6).locator('.flasher-wb-add:enabled').count(),0);
      await byAddress(6).locator('.flasher-wb-verify').waitFor();
      const firmware = page.locator('#flasher-fw-list .flasher-fw-name');
      await firmware.nth(1).waitFor();
      await byAddress(6).locator('td:first-child').click();
      await page.locator('#flasher-devices-table tr.is-selected').waitFor();
      assert.equal(await page.locator('#flasher-fw-list .flasher-fw-row').count(),0);
      assert.ok(await page.locator('#flasher-flash-btn').isDisabled());
      await byAddress(6).locator('td:first-child').click();
      await page.locator('#flasher-devices-table tr.is-selected').waitFor({state:'detached'});
      await byAddress(1).locator('td:first-child').click();
      await page.locator('#flasher-devices-table tr.is-selected').waitFor();
      assert.deepEqual(await firmware.allTextContents(),['fixture.wbfw']);
      await page.selectOption('#flasher-port','COM2');
      assert.equal(await firmware.count(),0);
      assert.ok(await page.locator('#flasher-flash-btn').isDisabled());
    } else {
      await page.locator('#mqtt-device-tbody tr[data-device-id="manual"]').waitFor({state:'attached'});
      await page.click('[onclick="mqttShowScanModal()"]');
      if (gateway) {
        await page.selectOption('#mqtt-scan-via','gateway');
        await page.fill('#mqtt-scan-host','192.0.2.10');
        await page.fill('#mqtt-scan-tcp','4005');
      } else {
        await page.selectOption('#mqtt-scan-port',port);
        await page.selectOption('#mqtt-scan-baud','9600');
      }
      await page.click('#mqtt-scan-btn');
      await page.locator('#mqtt-scan-btn:enabled').waitFor();
      assert.equal(scans[0].via, gateway ? 'gateway' : 'com');
      assert.ok(scans.some(s => s.phase === 'standard'));
    }
    assert.equal(await rows.count(),gateway ? invalid.length + 2 : mixed.length + 1);
    assert.deepEqual(mutations,[]);
    for (const d of gateway ? wb.slice(0,1) : wb) {
      const text = await byAddress(d.addr).innerText();
      assert.ok(text.includes(d.name),text);
      assert.ok(text.includes(String(d.wb_serial)),text);
      assert.match(text,/управлен/i);
      if (d.template === 'wb-dali') assert.match(text,/шин.*подтвержд.*адресат/is);
    }
    if (gateway) {
      for (const d of invalid) assert.equal(await byAddress(d.addr).locator('button:enabled').count(),0);
      assert.match(await byAddress(diagnostic.addr).innerText(),/Диагностика/i);
    }
    const save = page.locator(flash ? '#flasher-wb-save' : '#mqtt-scan-save-btn');
    await byAddress(1).locator(flash ? '.flasher-wb-add' : 'button').click();
    await save.waitFor();
    if (!gateway) {
      const addAll = flash ? page.locator('#flasher-wb-add-all') :
        page.locator('#mqtt-scan-results button').filter({hasText:/Добавить все/i});
      await addAll.click();
      await page.locator('#mqtt-device-tbody tr[data-device-id="wb-dali-COM1-3-sn4026531843"]').waitFor({state:'attached'});
    }
    assert.deepEqual(mutations,[]);
    assert.deepEqual(await page.evaluate(() => window.refreshes),[]);
    await save.click();
    if (gateway) {
      await page.locator('#mqtt-bridge-control-status').filter({hasText:/не подтверждено/i}).waitFor({state:'attached'});
      assert.deepEqual(await page.evaluate(() => window.refreshes),[]);
    } else {
      await page.waitForFunction(() => window.refreshes.length >= 2);
      assert.deepEqual(await page.evaluate(() => window.refreshes.sort()),['event','widgets']);
    }
    assert.deepEqual(mutations,['/cgi-bin/mqtt_config.cgi',...(gateway ? [] : Array(2).fill('/cgi-bin/services_ctrl.cgi'))]);
    assert.equal(saves[0].restart,false);
    const devices = saves[0].devices;
    assert.equal(devices.length,gateway ? 2 : flash ? 4 : 5);
    const manual = devices.find(d => d.id === 'manual');
    assert.deepEqual(manual,existing);
    for (const d of gateway ? wb.slice(0,1) : wb) {
      const saved = devices.find(x => x.address === d.addr);
      assert.deepEqual([saved.type,saved.template,saved.wb_serial,saved.fast_modbus],['template',d.template,d.wb_serial,false]);
      if (gateway) {
        assert.deepEqual([saved.id,saved.transport,saved.host,saved.tcp_port],['wb-mr6c-rtu-192_0_2_10-4005-1-sn'+d.wb_serial,'rtu_tcp','192.0.2.10',4005]);
        for (const key of ['port','baudrate','stopbits']) assert.ok(!(key in saved));
      } else {
        assert.equal(saved.id,d.template+'-COM1-'+d.addr+'-sn'+d.wb_serial);
        assert.deepEqual([saved.port,saved.baudrate,saved.stopbits],[port,9600,2]);
      }
    }
    if (mode === 'mqtt') {
      const native = devices.find(d => d.address === 4);
      assert.deepEqual([native.type,native.module_type,native.stopbits],['mr02m',11,2]);
      assert.equal(devices.filter(d => d.wb_serial === duplicate.wb_serial).length,1);
      assert.ok(!devices.some(d => d.address === duplicate.addr));
    }
    if (flash) {
      await byAddress(6).locator('.flasher-wb-verify').click();
      await page.locator('#mqtt-scan-modal').waitFor();
      assert.equal(await page.inputValue('#mqtt-scan-port'),port);
      assert.equal(await page.inputValue('#mqtt-scan-baud'),'9600');
      assert.equal(scans.length,1,'opening verification must not start another scan');
    }
    assert.deepEqual(errors,[]);
    console.log('PASS WB auto-add',mode);
  } catch (e) {
    console.error(mode,errors,mutations);
    throw e;
  } finally {
    await page.goto('about:blank');
    await page.unrouteAll({behavior:'wait'});
    page.off('pageerror', recordError);
  }
}

const browser = await chromium.launch({headless:true,args:[
  '--single-process','--no-zygote','--disable-background-networking','--disable-component-update',
  '--disable-sync','--disk-cache-size=1','--disable-gpu','--host-resolver-rules=MAP * ~NOTFOUND',
]});
try {
  const page = await browser.newPage({serviceWorkers:'block'});
  page.setDefaultTimeout(10000);
  await page.context().addCookies(['session_token','sa02m_csrf'].map(name => ({name, value:'fixture', url:origin})));
  await page.addInitScript(() => {
    if (location.hostname !== 'sa02m.test') return;
    localStorage.clear();
    sessionStorage.clear();
    localStorage.setItem('sa02m-lang','ru');
    localStorage.setItem('sa02m-theme',location.search.includes('gateway') ? 'light' : 'dark');
  });
  for (const mode of ['mqtt','flasher','gateway']) await exercise(page,mode);
} finally { await browser.close(); }
