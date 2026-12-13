// comment-mutation-proof-exempt: real catalog projection and shipped browser controls.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {readFileSync, mkdirSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import path from 'node:path';
import {chromium} from './node_modules/playwright/index.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const web = path.join(root, 'www/network_config');
const bridge = path.join(root, 'opt/sa02m-modbus-mqtt');
const source = readFileSync(path.join(web, 'cgi-bin/mqtt_templates.cgi'), 'utf8');
const script = source.split("<<'PYEOF'\n")[1].split('\nPYEOF')[0];
const pattern = readFileSync(path.join(web, 'cgi-bin/lib_mqtt_write_controls.sh'), 'utf8')
  .match(/^MQTT_WEB_WRITE_PATTERN='([^']+)'/m)[1];
const templates = path.join(bridge, 'templates');
function catalog(query='') {
  return JSON.parse(execFileSync(process.env.PYTHON || 'python3', ['-B','-',templates,bridge,pattern], {
    input:script, env:{...process.env, QUERY_STRING:query, SA02M_WB_TEMPLATES_DIR:templates},
  }));
}
const all = catalog();
assert.equal(all.templates.filter(t => t.wb && t.lazy && !t.channels).length, 52);
assert.ok(!all.templates.some(t => t.name === 'wb-mai11'));
assert.equal(catalog('name=../invalid').templates.length, 0);
assert.equal(catalog('name=wb-mr6c').templates[0].channels.filter(ch=>ch.web_write).length, 6);
const browser = await chromium.launch();
const out = path.join(root,'.tmp/wb-catalog');
mkdirSync(out,{recursive:true});
try {
  for(const width of [500, 1440]) {
    const page = await browser.newPage({viewport:{width,height:960}});
    page.setDefaultTimeout(7000);
    const live={id:'wb-38', type:'template',template:'wb-mr6c', wb_serial:4265597582,
      transport:'rtu_tcp',host:'192.168.1.10',tcp_port:4005,address:38};
    const origin='http://sa02m.test';
    const errors=[];
    page.on('pageerror', e=>errors.push(e.message));
    await page.context().addCookies([{name:'session_token',value:'fixture',url:origin}]);
    await page.route('**/*', async route=>{
      const url=new URL(route.request().url());
      const p=url.pathname;
      if(p.startsWith('/cgi-bin/')||p.startsWith('/api/')) {
        let json={};
        if(p.endsWith('mqtt_templates.cgi')) json=url.search?catalog(url.search.slice(1)):all;
        if(p.endsWith('mqtt_config.cgi')) json={devices:[live],capabilities:{tcp_types:['template','carel']}};
        if(p.endsWith('mqtt_live.cgi')) json={ok:true,device:live.id,controls:{relay_1:'0',serial:'4265597582'},errors:{}};
        if(p.endsWith('mqtt_set.cgi')) errors.push('unrequested command');
        return route.fulfill({json});
      }
      try { await route.fulfill({path:path.join(web,p)}); }
      catch { await route.fulfill({status:404,body:''}); }
    });
    await page.goto(origin+'/index.html');
    await page.evaluate(() => window.switchTab("mqtt"));
    const body=page.locator('#acc-body-wb-38');
    await body.locator('..').locator('.mqtt-accordion-header').click();
    await body.locator('.mqtt-wb-options summary').click();
    const search=body.locator('input[type="search"]');
    await search.fill('input_1_freq');
    const option=body.locator('.mqtt-wb-list input[type="checkbox"]').first();
    await option.check();
    assert.equal(await body.locator('.mqtt-ao-input').count(),6);
    await body.screenshot({path:path.join(out,'profile-'+width+'.png')});
    await page.evaluate(()=>window.mqttShowAddModal());
    await page.selectOption('#mqtt-add-type','template');
    await page.selectOption('#mqtt-add-template','pi02m');
    assert.equal(await page.inputValue('#mqtt-add-transport'),'tcp');
    assert.equal(await page.inputValue('#mqtt-add-tcp-port'),'9999');
    await page.selectOption('#mqtt-add-template','wbio-do-r10a-8');
    await page.selectOption('#mqtt-add-slot','2');
    assert.match(await page.inputValue('#mqtt-add-id'),/wbio-do-r10a-8-s2/);
    const el=page.locator('#mqtt-add-template');
    const box=await el.boundingBox();
    assert.ok(box && box.x>=0 && box.x+box.width<=width, JSON.stringify(box));
    await page.screenshot({path:path.join(out,'add-'+width+'.png')});
    assert.deepEqual(errors,[]);
    console.log('PASS WB catalog and PI TCP',width,box);
    await page.close();
  }
} finally { await browser.close(); }
