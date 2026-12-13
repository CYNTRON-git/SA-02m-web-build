// comment-mutation-proof-exempt: Chromium drives shipped tabs against delayed and failed CGI responses, asserting DOM, request counts and resumed polling.
import {test, before, after} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {readFile} from 'node:fs/promises';
import {chromium} from 'playwright';

const web = new URL('../../www/network_config/', import.meta.url);
let browser;
before(async () => { browser = await chromium.launch(); });
after(async () => { await browser?.close(); });
const device = {id:'ahu', type:'carel', transport:'tcp', host:'192.0.2.1', address:1};
const healthy = {
  'cloud.cgi': {state:'standby', service_active:'active', server_reachable:true},
  'sa02m_alice_api.cgi': {ok:true, client_enabled:true, status:{state:'connected'}, gateway:{available:true}},
  'gateway_config.cgi': {ports:{COM1:{enabled:true, mode:'modbus_tcp', tcp_port:1502}}},
  'gateway_status.cgi': {service_active:true, service_state:'active', ports:{COM1:{running:true}}},
  'mqtt_config.cgi': {devices:[device]},
  'mqtt_live.cgi': {ok:true, device:'ahu', controls:{plant_state:'alarm', operating_state:'run'}, errors:{}},
};
const wait = ms => new Promise(resolve => setTimeout(resolve,ms));
async function until(predicate, message) {
  const until = Date.now() + 4000;
  while (!await predicate() && Date.now() < until) await wait(15);
  assert.ok(await predicate(), message);
}

async function openPanel(t) {
  const calls = [], errors = [], handlers = {};
  const server = createServer(async (req,res) => {
    const url = new URL(req.url,'http://localhost');
    if (url.pathname.startsWith('/cgi-bin/') || url.pathname.startsWith('/api/')) {
      const key = req.method+' '+url.pathname.split('/').pop();
      calls.push(key);
      res.setHeader('Content-Type','application/json');
      if (handlers[key]) return handlers[key](res,url,req);
      res.end(JSON.stringify(healthy[key.slice(4)] || {}));
      return;
    }
    const file = new URL('.'+url.pathname,web);
    try {
      assert.ok(file.href.startsWith(web.href));
      const data = await readFile(file);
      res.setHeader('Content-Type',url.pathname.endsWith('.js')?'text/javascript':url.pathname.endsWith('.css')?'text/css':'text/html');
      res.end(data);
    } catch { res.writeHead(404); res.end(); }
  });
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const origin = 'http://127.0.0.1:'+server.address().port;
  const context = await browser.newContext({viewport:{width:1440,height:960}});
  t.after(async () => {
    await context.close();
    server.closeAllConnections();
    server.close();
    assert.deepEqual(errors,[]);
  });
  await context.addCookies([{name:'session_token',value:'test',url:origin}]);
  const page = await context.newPage();
  page.on('pageerror',err=>errors.push(err.message));
  page.setDefaultTimeout(8000);
  await page.goto(origin+'/index.html');
  await page.evaluate(()=>teardownStatusPolling());
  await page.clock.install();
  return {page,handlers,count:key=>calls.filter(k=>k===key).length};
}

test('Alice waits for cleanup before a new claim and keeps the registration link visible',async t=>{
  const {page,handlers,count}=await openPanel(t);
  let reply={...healthy['sa02m_alice_api.cgi'],mtls:{cert_present:true},
    status:{state:'unlink_failed',reason:'wipe_failed'}};
  const url='https://example.test/new-claim';
  handlers['GET sa02m_alice_api.cgi']=res=>res.end(JSON.stringify(reply));
  handlers['POST sa02m_alice_api.cgi']=res=>{
    reply={...reply,link:{pending:true,registration_url:url}};
    res.end(JSON.stringify({ok:true,enrollment:{registration_url:url}}));
  };
  await page.evaluate(()=>{window.open=()=>null;systemSelectSub('home');});
  const button=page.locator('#alice-btn-link'),label=page.locator('#alice-link-status-val');
  await page.waitForFunction(()=>document.querySelector('#alice-link-status-val').textContent==='Ошибка отвязки');
  assert.equal(await button.isDisabled(),true);
  for(const [width,theme,variant] of [[390,'light','sa02m-1eth'],[1440,'dark','sa02m-2eth']]){
    await page.setViewportSize({width,height:900});
    await page.evaluate(({theme,variant})=>{
      document.documentElement.setAttribute('data-theme',theme);
      applyVariantVisibility(variant);
    },{theme,variant});
    const box=await label.boundingBox();
    assert.ok(box && box.width>0 && box.x>=0 && box.x+box.width<=width,'visible failed unlink label');
    const reason=page.locator('#alice-msg');
    assert.equal(await reason.isVisible(),true,'the reason must have a real box, even after the toast disappears');
    assert.match(await reason.innerText(),/^Причина: /);
    assert.ok(await reason.evaluate(el=>el.scrollWidth<=el.clientWidth),'the reason fits the card');
    if(process.env.SA02M_INTEGRATION_SHOTS) await page.locator('#alice-card').screenshot({
      path:process.env.SA02M_INTEGRATION_SHOTS+'/alice-failed-'+theme+'.png'});
  }
  reply={...reply,mtls:{cert_present:false},status:{state:'unlinked'}};
  await page.evaluate(()=>window.sa02mAliceRefresh());
  assert.equal(await button.isEnabled(),true);
  await button.click();
  const link=page.locator('#alice-reg-link');
  await page.waitForFunction(()=>document.querySelector('#alice-btn-link').dataset.action==='complete_link');
  assert.equal(await link.isVisible(),true);
  assert.equal(await link.getAttribute('href'),url);
  assert.equal(count('POST sa02m_alice_api.cgi'),1);
});

test('cloud action is single-flight across polls and recovers from a truncated response',async t=>{
  const {page,handlers,count}=await openPanel(t);
  handlers['POST cloud.cgi']=res=>res.write('{');
  await page.evaluate(()=>systemSelectSub('cloud'));
  const button=page.locator('#cloud-btn-agent');
  await button.click();
  await until(()=>count('POST cloud.cgi')===1,'toggle was submitted');
  await page.clock.fastForward(5100);
  await page.waitForTimeout(150);
  assert.equal(await button.isDisabled(),true,'a poll must not unlock a pending action');
  await button.evaluate(el=>el.click());
  await page.clock.fastForward(26000);
  await page.clock.fastForward(5100);
  await until(async()=>await button.isEnabled(),'the timeout allows a fresh action after readback');
  assert.equal(count('POST cloud.cgi'),1);
});

test('cancel reports CGI rejection instead of success',async t=>{
  const {page,handlers,count}=await openPanel(t);
  handlers['GET cloud.cgi']=res=>res.end(JSON.stringify({...healthy['cloud.cgi'],state:'pairing',claim_code:'DEMO'}));
  handlers['POST cloud.cgi']=res=>res.end(JSON.stringify({ok:false,error:'rejected'}));
  await page.evaluate(()=>{
    window.notices=[];
    window.cardNotice=(text,ok)=>window.notices.push(ok);
    systemSelectSub('cloud');
  });
  await page.locator('#cloud-btn-cancel').click();
  await page.waitForFunction(()=>window.notices.length);
  assert.deepEqual(await page.evaluate(()=>window.notices),[false]);
  assert.equal(count('POST cloud.cgi'),1);
});

test('manual cloud probe cannot replace a newer status after leaving and returning',async t=>{
  const {page,handlers,count}=await openPanel(t);
  let held, reachable=false;
  handlers['GET cloud.cgi']=(res,url)=>{
    if(url.searchParams.has('recheck')) {held=res;return;}
    res.end(JSON.stringify({...healthy['cloud.cgi'],server_reachable:reachable}));
  };
  await page.evaluate(()=>systemSelectSub('cloud'));
  await page.locator('#cloud-recheck').click();
  await until(()=>!!held,'manual check started');
  reachable=true;
  await page.evaluate(()=>{switchTab('dashboard');systemSelectSub('cloud');});
  await page.locator('#cloud-offline').waitFor({state:'hidden'});
  held.end(JSON.stringify({...healthy['cloud.cgi'],server_reachable:false}));
  await page.waitForTimeout(150);
  assert.equal(await page.locator('#cloud-offline').isVisible(),false);
  assert.equal(count('GET cloud.cgi'),3);
});

test('gateway stops when initial status finishes after leaving the tab',async t=>{
  const {page,handlers,count}=await openPanel(t);
  let held;
  handlers['GET gateway_status.cgi']=res=>{held=res;};
  await page.evaluate(()=>switchTab('gateway'));
  await until(()=>!!held,'initial status started');
  await page.evaluate(()=>switchTab('dashboard'));
  held.end(JSON.stringify(healthy['gateway_status.cgi']));
  await page.waitForTimeout(150);
  await page.clock.fastForward(5500);
  await page.waitForTimeout(150);
  assert.equal(count('GET gateway_status.cgi'),1,'no polls on a closed gateway');
});

test('unreadable gateway settings never become editable defaults and recover without F5',async t=>{
  const {page,handlers,count}=await openPanel(t);
  handlers['GET gateway_config.cgi']=res=>res.end(JSON.stringify({error:'unavailable',ports:{}}));
  await page.evaluate(()=>switchTab('gateway'));
  await until(()=>count('GET gateway_config.cgi')===1,'config requested');
  await page.locator('[data-gateway-sub="COM1"]').click();
  await page.locator('#gw-content').filter({hasText:'Настройки шлюза недоступны'}).waitFor();
  assert.equal(await page.locator('#gw-save-btn-COM1:enabled').count(),0,'must not overwrite unknown COM2–COM5');
  delete handlers['GET gateway_config.cgi'];
  await page.clock.fastForward(5100);
  await page.locator('#gw-save-btn-COM1:enabled').waitFor();
  assert.equal(await page.locator('#gw-tcpport-COM1').inputValue(),'1502');
  assert.equal(await page.locator('#gw-baud-COM1').inputValue(),'19200');
  assert.equal(await page.locator('#gw-data-COM1').inputValue(),'8');
});

test('a gateway outage clears live badges without replacing edits, then resumes',async t=>{
  const {page,handlers,count}=await openPanel(t);
  await page.evaluate(()=>switchTab('gateway'));
  await page.locator('#gw-ports-table').waitFor();
  await page.locator('[data-gateway-sub="COM1"]').click();
  await page.locator('.gw-port-form-head .badge-ok').waitFor();
  await page.locator('#gw-tcpport-COM1').fill('2502');
  handlers['GET gateway_status.cgi']=res=>res.write('{');
  await page.clock.fastForward(5100);
  await until(()=>count('GET gateway_status.cgi')===2,'stalled poll started');
  await page.clock.fastForward(5100);
  await page.waitForTimeout(100);
  assert.equal(count('GET gateway_status.cgi'),2,'stalled body must not accumulate requests');
  await page.clock.fastForward(5100);
  await page.locator('.gw-port-form-head .badge-unk').waitFor();
  if (process.env.SA02M_INTEGRATION_SHOTS) await page.locator('.gw-port-panel').screenshot({
    path:process.env.SA02M_INTEGRATION_SHOTS+'/gateway-stale.png'});
  delete handlers['GET gateway_status.cgi'];
  await page.clock.fastForward(5100);
  await page.locator('.gw-port-form-head .badge-ok').waitFor();
  assert.equal(await page.locator('#gw-tcpport-COM1').inputValue(),'2502');
});

for(const [lang,label,status] of [['ru','Режим работы установки','Работает'],['en','Unit operating state','Running']]) {
  test('Carel operating state is readable and read-only in '+lang,async t=>{
    const {page}=await openPanel(t);
    await page.evaluate(lang=>window.sa02mI18n.setLang(lang),lang);
    await page.waitForFunction(lang=>document.documentElement.lang===lang,lang);
    await page.locator('[data-tab=mqtt]').click();
    await page.locator('#acc-body-ahu').locator('..').locator('.mqtt-accordion-header').click();
    const row=page.locator('.mqtt-ch-row').filter({has:page.getByText('operating_state',{exact:true})});
    await row.locator('.mqtt-ch-live').filter({hasText:/run|Работает|Running/}).waitFor();
    assert.equal(await row.locator('.mqtt-ch-name').innerText(),label);
    assert.equal(await row.locator('.mqtt-ch-live').innerText(),status);
    assert.equal(await row.locator('input,button,select').count(),0);
  });
}

for(const [lang,offline,online] of [['ru','Нет связи с облаком','Подключено'],['en','Cloud unreachable','Connected']]) {
  test('cloud heartbeat failure and recovery in '+lang+' including legacy agents',async t=>{
    const {page,handlers,count}=await openPanel(t);
    let report={};
    handlers['GET cloud.cgi']=res=>res.end(JSON.stringify({...healthy['cloud.cgi'],state:'active',...report}));
    await page.evaluate(lang=>window.sa02mI18n.setLang(lang),lang);
    await page.waitForFunction(lang=>document.documentElement.lang===lang,lang);
    await page.evaluate(()=>systemSelectSub('cloud'));
    const badge=page.locator('#cloud-conn-state');
    await badge.locator('.badge-ok').waitFor();
    assert.equal(await badge.innerText(),online);
    report={heartbeat_ok:false,last_heartbeat:null};
    await page.clock.fastForward(5100);
    await until(()=>count('GET cloud.cgi')===2,'failed heartbeat received');
    await badge.locator('.badge-err').waitFor();
    assert.equal(await badge.innerText(),offline);
    assert.equal(await page.locator('#cloud-row-ts').isVisible(),false);
    if (process.env.SA02M_INTEGRATION_SHOTS) {
      for(const [width,theme] of [[390,'light'],[1440,'dark']]) {
        await page.setViewportSize({width,height:900});
        await page.evaluate(theme=>document.documentElement.setAttribute('data-theme',theme),theme);
        await page.locator('#cloud-card').screenshot({
          path:process.env.SA02M_INTEGRATION_SHOTS+'/heartbeat-'+lang+'-'+theme+'.png'});
      }
    }
    report={heartbeat_ok:true,last_heartbeat:Math.floor(Date.now()/1000)};
    await page.clock.fastForward(5100);
    await badge.locator('.badge-ok').waitFor();
    assert.equal(await badge.innerText(),online);
    assert.equal(await page.locator('#cloud-row-ts').isVisible(),true);
  });
}

test('stopped cloud service never inherits a connected badge or negative age',async t=>{
  const {page,handlers}=await openPanel(t);
  let service='active';
  handlers['GET cloud.cgi']=res=>res.end(JSON.stringify({...healthy['cloud.cgi'],
    state:'active',service_enabled:'enabled',service_active:service,
    heartbeat_ok:true,last_heartbeat:Math.floor(Date.now()/1000)+3600}));
  await page.evaluate(()=>systemSelectSub('cloud'));
  const badge=page.locator('#cloud-conn-state .badge-ok');
  await badge.waitFor();
  const states=[];
  for(const state of ['failed','inactive','unknown','active']){
    service=state;
    await page.evaluate(()=>cloudRecheck());
    states.push([await badge.count(),await page.locator('#cloud-last-ts').textContent()]);
  }
  assert.deepEqual(states,[[0,'—'],[0,'—'],[0,'—'],[1,'—']]);
});

test('tab and section navigation under repeated theme, viewport, language and board changes',async t=>{
  const {page}=await openPanel(t);
  const checks=await page.evaluate(async()=>{
    const views=[];
    for(const [kind,n] of [['tab',8],['system-sub',5],['gateway-sub',6]]) {
      const keys=Array.from(document.querySelectorAll('[data-'+kind+']'),el=>el.getAttribute('data-'+kind));
      if(keys.length!==n) throw Error('Update navigation coverage for '+kind);
      for(const key of keys) views.push([kind,key]);
    }
    return views;
  });
  let total=0;
  for(const width of [390,1440]) {
    await page.setViewportSize({width,height:900});
    for(const theme of ['dark','light']) for(const variant of ['sa02m-1eth','sa02m-2eth']) for(const lang of ['ru','en']) {
      await page.evaluate(({theme,variant,lang})=>{
        document.documentElement.setAttribute('data-theme',theme);
        applyVariantVisibility(variant);
        window.sa02mI18n.setLang(lang);
      },{theme,variant,lang});
      await page.waitForFunction(()=>!document.getElementById('lang-toggle').disabled);
      const failures=await page.evaluate(async ({checks,variant})=>{
        const failures=[];
        const click=(kind,key)=>document.querySelector('[data-'+kind+'="'+key+'"]').click();
        const frame=()=>new Promise(requestAnimationFrame);
        for(const [kind,key] of checks) {
          const tab=kind==='tab'?key:kind.split('-')[0];
          if(!document.querySelector('#tab-'+tab+'.active') && kind!=='tab') click('tab',tab);
          click(kind,key);
          await frame();
          const panel=document.querySelector('#tab-'+tab+'.active');
          const r=panel?.getBoundingClientRect();
          if(!r?.width||r.left < -1||r.right>innerWidth+1||document.documentElement.scrollWidth>innerWidth+1)
            failures.push([kind,key,r?.left,r?.right]);
          if(kind!=='tab'&&!document.querySelector('[data-'+kind+'="'+key+'"].active')) failures.push([kind,key,'inactive']);
          if(kind==='system-sub'&&document.getElementById('sys-pane-'+key).hidden) failures.push([kind,key,'hidden']);
          if(tab==='network'&&!!panel.querySelector('[data-hide-for="sa02m-1eth"]').getBoundingClientRect().width!==(variant==='sa02m-2eth'))
            failures.push([kind,key,'wrong Ethernet variant']);
        }
        return failures;
      },{checks,variant});
      assert.deepEqual(failures,[],JSON.stringify({width,theme,variant,lang,failures}));
      total+=checks.length;
    }
  }
  assert.equal(total,304);
});

test('one rejected gateway save cannot taint another port',async t=>{
  const {page,handlers,count}=await openPanel(t);
  const submitted=[];
  handlers['POST gateway_config.cgi']=async (res,url,req)=>{
    let raw='';
    for await (const chunk of req) raw+=chunk;
    submitted.push(JSON.parse(raw).ports);
    res.end(JSON.stringify(submitted.length===1?{ok:false,error:'rejected'}:{ok:true}));
  };
  await page.evaluate(()=>switchTab('gateway'));
  await page.locator('#gw-ports-table').waitFor();
  await page.locator('[data-gateway-sub="COM1"]').click();
  await page.locator('#gw-tcpport-COM1').fill('2502');
  await page.locator('#gw-save-btn-COM1').click();
  await page.locator('#gw-save-status-COM1').filter({hasText:'rejected'}).waitFor();
  await page.locator('[data-gateway-sub="COM2"]').click();
  await page.locator('#gw-save-btn-COM2').click();
  await until(()=>submitted.length===2,'second save received');
  assert.equal(count('POST gateway_config.cgi'),2);
  assert.equal(submitted[0].COM1.tcp_port,2502);
  assert.equal(submitted[1].COM1.tcp_port,1502);
});

for(const [action,button] of [['gateway_config.cgi','#gw-save-btn-COM1'],['gateway_ctrl.cgi','#gw-btn-restart']]) {
  test(action+' blocks duplicate submits during a lost response and recovers',async t=>{
    const {page,handlers,count}=await openPanel(t);
    handlers['POST '+action]=res=>res.write('{');
    await page.evaluate(()=>switchTab('gateway'));
    await page.locator('#gw-ports-table').waitFor();
    if(action==='gateway_config.cgi') await page.locator('[data-gateway-sub="COM1"]').click();
    const submit=page.locator(button);
    await submit.evaluate(el=>{el.click();el.click();});
    await until(()=>count('POST '+action)>0,'action sent');
    await page.clock.fastForward(5100);
    await page.waitForTimeout(100);
    assert.equal(await submit.isDisabled(),true);
    await page.clock.fastForward(26000);
    if(action==='gateway_config.cgi') {
      await page.locator('#gw-content').filter({hasText:'Настройки шлюза недоступны'}).waitFor();
    }
    await page.clock.fastForward(5100);
    await until(async()=>await submit.isEnabled(),'controls recovered from a lost response');
    if(action==='gateway_config.cgi') assert.equal(count('GET gateway_config.cgi'),2,'read actual settings after an unconfirmed write');
    assert.equal(count('POST '+action),1);
  });
}

test('a gateway service command invalidates previous status until a new readback',async t=>{
  const {page,handlers,count}=await openPanel(t);
  const oldStatus=healthy['gateway_status.cgi'];
  const stopped={...oldStatus,service_active:false,service_state:'inactive'};
  const held=[];
  await page.evaluate(()=>switchTab('gateway'));
  const toggle=page.locator('#gw-btn-toggle');
  await toggle.waitFor();
  handlers['GET gateway_status.cgi']=res=>held.push(res);
  handlers['POST gateway_ctrl.cgi']=res=>res.end(JSON.stringify({ok:true,action:'stop'}));
  await page.clock.fastForward(5100);
  await until(()=>held.length===1,'a poll started before the command');
  await toggle.click();
  await until(()=>count('POST gateway_ctrl.cgi')===1,'stop submitted');
  await page.locator('#toast-area').filter({hasText:'выполнена'}).waitFor();
  assert.equal(await toggle.isDisabled(),true,'no second stop while the old status is cached');
  held[0].end(JSON.stringify(oldStatus));
  await page.clock.fastForward(1400);
  await until(()=>held.length===2,'the command triggers an independent readback');
  assert.equal(await toggle.isDisabled(),true,'the old GET must not re-enable the button');
  held[1].end(JSON.stringify(stopped));
  await until(async()=>await toggle.isEnabled(),'toggle recovered after an observed state');
  assert.equal(await toggle.innerText(),'Запустить');
  assert.equal(count('POST gateway_ctrl.cgi'),1);
});

test('cloud activation unlocks after an interrupted reply without repeating the token',async t=>{
  const {page,handlers,count}=await openPanel(t);
  handlers['POST cloud.cgi']=res=>res.write('{');
  await page.evaluate(()=>systemSelectSub('cloud'));
  await page.locator('#cloud-btn-agent:enabled').waitFor();
  await page.locator('#cloud-token-fallback summary').click();
  const button=page.locator('#cloud-btn-activate');
  await page.locator('#cloud-token').fill('DEMO');
  await button.click();
  await until(()=>count('POST cloud.cgi')===1,'activation submitted');
  await page.clock.fastForward(5100);
  assert.equal(await button.isDisabled(),true);
  await page.clock.fastForward(26000);
  await page.clock.fastForward(5100);
  await until(async()=>await button.isEnabled(),'a lost reply cannot leave activation permanently pending');
  assert.equal(await page.locator('#cloud-token').inputValue(),'DEMO');
  assert.equal(count('POST cloud.cgi'),1);
});

for(const failure of [false,true]) {
  test('a queued hardware read and a forced refresh share one completion, failure='+failure,async t=>{
    const {page,handlers}=await openPanel(t);
    const reads=[];
    handlers['GET status.cgi']=(res,url)=>{
      if(url.searchParams.get('part')==='hardware') {
        reads.push(url.searchParams.get('no_cache'));
        if(failure) res.writeHead(503);
      }
      res.end(JSON.stringify({hw_configured:1,hw_poll_disabled:1}));
    };
    await page.evaluate(()=>{
      teardownStatusPolling();
      _statusBlocksConfig=Object.fromEntries(BACKGROUND_STATUS_PARTS.map(k=>[k,0]));
      window.receipts=[];
      scheduleStatusFetch('held',0,release=>{window.releaseHeld=release;});
    });
    await page.waitForFunction(()=>!!window.releaseHeld);
    await page.evaluate(()=>{
      fetchBackgroundPart('hardware',applyHardwareStatus,false,failed=>receipts.push(failed));
      fetchStatusMain(true);
    });
    await page.clock.fastForward(550);
    assert.equal(await page.evaluate(()=>statusMainRoundBusy),true);
    await page.evaluate(()=>releaseHeld());
    await page.clock.fastForward(400);
    await page.waitForFunction(()=>receipts.length===1&&!_statusFetchInFlight);
    const result=await page.evaluate(()=>({pending:statusMainRoundBusy,receipts}));
    assert.deepEqual(result,{pending:false,receipts:[failure]});
    assert.deepEqual(reads,['1'],'the forced readback must bypass the cache without a duplicate GET');
  });
}

test('a busy first dashboard part cannot finish the round before its staggered reads',async t=>{
  const {page}=await openPanel(t);
  const busy=await page.evaluate(()=>{
    teardownStatusPolling();
    backgroundBusy.storage=true;
    fetchStatusMain(true);
    return statusMainRoundBusy;
  });
  assert.equal(busy,true,'hardware and other parts are still pending');
});

test('a late settings read after reopening the gateway cannot undo an accepted port save',async t=>{
  const {page,handlers}=await openPanel(t);
  const submitted=[],stale=[];
  const original={ports:{COM1:{...healthy['gateway_config.cgi'].ports.COM1,baudrate:19200}}};
  let finish,applied=false;
  handlers['GET gateway_config.cgi']=res=>{
    if(!applied&&submitted.length) {stale.push(res);return;}
    res.end(JSON.stringify(applied?submitted[0]:original));
  };
  handlers['POST gateway_config.cgi']=async (res,url,req)=>{
    let body='';
    for await(const chunk of req) body+=chunk;
    submitted.push(JSON.parse(body));
    if(submitted.length===1) finish=()=>{applied=true;res.end('{"ok":true}');};
    else res.end('{"ok":true}');
  };
  await page.evaluate(()=>switchTab('gateway'));
  await page.locator('#gw-ports-table').waitFor();
  await page.locator('[data-gateway-sub="COM1"]').click();
  await page.locator('#gw-baud-COM1').selectOption('115200');
  await page.locator('#gw-save-btn-COM1').click();
  await until(()=>!!finish,'COM1 save started');
  await page.evaluate(()=>{switchTab('dashboard');switchTab('gateway');});
  await page.clock.fastForward(5100);
  await page.waitForTimeout(120);
  finish();
  await page.locator('#toast-area').filter({hasText:'COM1 сохранён'}).waitFor();
  for(const res of stale) res.end(JSON.stringify(original));
  await page.locator('#gw-save-btn-COM1:enabled').waitFor();
  await page.locator('[data-gateway-sub="COM2"]').click();
  await page.locator('#gw-save-btn-COM2').click();
  await until(()=>submitted.length===2,'COM2 save received');
  assert.equal(submitted[0].ports.COM1.baudrate,115200);
  assert.equal(submitted[1].ports.COM1.baudrate,115200,'the later COM2 save preserves COM1');
  assert.equal(stale.length,0,'no old full-map reads during the pending save');
});

test('repeated temporary HTTP 503 on gateway and cloud with tab churn', async t=>{
  const {page,handlers,count}=await openPanel(t);
  const cycles=process.env.SA02M_RECOVERY_STRESS==='1' ? 50 : 3;
  const expectedPolls=2*cycles+1;
  let down=false;
  const key='GET cloud.cgi';
  handlers[key]=res=>{
    if(down) res.writeHead(503);
    res.end(JSON.stringify(down?{}:{...healthy['cloud.cgi'],state:'active',heartbeat_ok:true}));
  };
  await page.evaluate(()=>systemSelectSub('cloud'));
  await page.locator('#cloud-conn-state .badge-ok').waitFor();
  const twoStates=async (success,failure)=>{
    for(let i=0;i<cycles;i++) {
      down=true;
      await page.clock.fastForward(5100);
      await page.locator(failure).waitFor();
      down=false;
      await page.clock.fastForward(5100);
      await page.locator(success).waitFor();
    }
  };
  await twoStates('#cloud-conn-state .badge-ok','#cloud-conn-state .badge-err');
  assert.equal(count(key),expectedPolls);
  await page.evaluate(()=>switchTab('gateway'));
  await page.locator('#gw-ports-table').waitFor();
  await page.locator('[data-gateway-sub="COM1"]').click();
  handlers['GET gateway_status.cgi']=res=>{
    if(down) res.writeHead(503);
    res.end(JSON.stringify(down?{}:healthy['gateway_status.cgi']));
  };
  await twoStates('.gw-port-form-head .badge-ok','.gw-port-form-head .badge-unk');
  assert.equal(count('GET gateway_status.cgi'),expectedPolls);
  assert.equal(count('GET gateway_config.cgi'),1);
  assert.equal(count(key),expectedPolls);
  assert.equal(count('POST cloud.cgi'),0);
  assert.equal(count('POST gateway_config.cgi'),0);
  await page.evaluate(()=>{for(let i=0;i<100;i++){systemSelectSub('home');systemSelectSub('cloud');switchTab('gateway');switchTab('dashboard');}});
  await page.waitForTimeout(300);
  const snapshot=()=>[key,'GET gateway_status.cgi','GET sa02m_alice_api.cgi','GET sa02m_homekit_api.cgi','GET sa02m_homeconnect_api.cgi'].map(count);
  const baseline=snapshot();
  for(let i=0;i<50;i++) await page.clock.fastForward(5100);
  assert.deepEqual(snapshot(),baseline);
  t.diagnostic(cycles+' recoveries per card, 100 navigation cycles, 255 s idle');
});
