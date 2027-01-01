// comment-mutation-proof-exempt: Chromium checks the served panel using a simulated controller and no network access.
import assert from 'node:assert/strict';
import {mkdir} from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {chromium} from 'playwright';

const root = fileURLToPath(new URL('../../www/network_config/',import.meta.url));
const shots = process.env.SA_WIFI5_SHOTS;
if (shots) await mkdir(shots,{recursive:true});
const browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH || undefined});
const first = {id:'a'.repeat(16),name:'MediaTek MT7612U',iface:'wlan0',driver:'mt76x2u',issue:''};
const second = {...first,id:'b'.repeat(16),iface:'wlan1'};
const links = [
  {ssid:'SA-Control',bssid:'02:12:34:56:78:9a',freq:5220,signal:-44,security:'sae'},
  {ssid:'Office',bssid:'02:12:34:56:78:9b',freq:5180,signal:-60,security:'wpa2'},
  {ssid:'Other-band',bssid:'02:12:34:56:78:9c',freq:2412,signal:-48,security:'sae'},
  {ssid:'Guest',bssid:'02:12:34:56:78:9d',freq:5765,signal:-68,security:'unsupported'}
];
const profile={adapter:first.id,ssid:links[0].ssid,bssid:links[0].bssid,security:'sae',
  target_ip:'192.168.50.1',target_port:8883,enabled:true};
const active={...links[0],adapter:first.id,iface:first.iface,bitrate:433.3,ip:'192.168.50.43',latency_ms:3};
const fixturePass='Test-only-'+Math.random().toString(36).slice(2,12);

async function run(width,lang,scheme,secure) {
  const origin=scheme+'://wifi5.test';
  const page=await browser.newPage({viewport:{width,height:940}});
  page.setDefaultTimeout(7000);
  const errors=[],actions=[],messages=[];
  let snapshot={ok:true,secure,adapters:[],profile:null,state:'absent',networks:[],active:null,scan_adapter:'',busy:false,error:''};
  let reads=0, hold=false, late=null, badPost=false;
  const id=k=>page.locator('#w5-'+k);
  const nav=t=>page.evaluate(tab=>window.switchTab(tab),t);
  const waitFor=predicate=>page.waitForFunction(predicate);
  async function update(changes) {
    snapshot={...snapshot,...changes};
    const before=reads;
    await id('refresh').click();
    const limit=Date.now()+3500;
    while(reads===before && Date.now()<limit)await page.waitForTimeout(10);
    assert.ok(reads>before);
    await page.waitForTimeout(80);
  }
  const photo=async key=>{
    await page.waitForTimeout(120);
    const invalid=await page.evaluate(()=>{
      const frame=document.querySelector('.main').getBoundingClientRect();
      return [...document.querySelectorAll('#wifi5 button,#wifi5 input:not([type="checkbox"]),#wifi5 select,#wifi5 summary,#wifi5 .w5-net,#wifi5 #w5-main')].filter(e=>{
        const r=e.getBoundingClientRect();
        return r.width && (r.left<frame.left-1||r.right>frame.right+1||r.height<43||e.clientWidth+2<e.scrollWidth&&e.matches('button,summary'));
      }).map(e=>e.id||e.className);
    });
    assert.deepEqual(invalid,[],key);
    if(shots) {
      await page.locator('#wifi5').evaluate(n=>n.scrollIntoView({block:'start'}));
      await page.screenshot({path:path.join(shots,[key,width,lang,scheme,secure].join('-')+'.png')});
    }
  };
  page.on('pageerror',e=>errors.push(e.message));
  page.on('console',e=>messages.push(e.text()));
  page.on('dialog',async d=>{assert.equal(d.type(),'confirm');await d.accept();});
  await page.context().addCookies(['session_token','sa02m_csrf'].map(name=>({name,value:'a'.repeat(64),url:origin})));
  await page.addInitScript(v=>{localStorage.setItem('sa02m-lang',v);localStorage.setItem('sa02m-theme',v==='en'?'dark':'light');},lang);
  await page.route('**/*',async route=>{
    const req=route.request(),u=new URL(req.url());
    if(u.origin!==origin)return route.abort();
    assert.ok(!req.url().includes(fixturePass));
    if(u.pathname==='/cgi-bin/wifi5.cgi'){
      if(req.method()==='GET'){
        reads++;
        if(hold){late=route;return;}
        return route.fulfill({json:snapshot});
      }
      assert.equal(req.method(),'POST');
      assert.equal(req.headers()['x-sa02m-csrf'],'a'.repeat(64));
      assert.match(req.headers()['content-type'],/^application\/json/);
      const body=req.postDataJSON();
      actions.push(body.action);
      if(body.action==='scan'){
        assert.deepEqual(body,{action:'scan',adapter:first.id});
        snapshot={...snapshot,networks:links,scan_adapter:first.id};
      }else if(body.action==='connect'){
        assert.equal(body.mode,'master');
        assert.ok(secure&&scheme==='https');
        assert.ok(body.passphrase===fixturePass);
        assert.ok(body.ssid===links[0].ssid && body.security==='sae' && body.adapter===first.id);
        assert.equal(body.bssid,badPost?'':links[0].bssid);
        assert.equal(body.target_ip,profile.target_ip);
        assert.equal(body.target_port,profile.target_port);
        if(badPost)return route.fulfill({json:{ok:false,error:'authentication'}});
        snapshot={...snapshot,state:'online',profile,active};
      }else if(body.action==='pause'||body.action==='resume'){
        assert.deepEqual(body,{action:body.action});
        const enabled=body.action==='resume';
        snapshot={...snapshot,profile:{...profile,enabled},state:enabled?'online':'paused',active:enabled?active:null};
      }else if(body.action==='forget'){
        assert.deepEqual(body,{action:'forget'});
        snapshot={...snapshot,state:'ready',profile:null,active:null};
      }else assert.fail('unexpected action');
      return route.fulfill({json:{ok:true}});
    }
    if(/^\/(cgi-bin|api)\//.test(u.pathname))return route.fulfill({json:{ok:true,variant:'sa02m-1eth',items:[]}});
    const file=path.join(root,u.pathname==='/'?'index.html':u.pathname);
    if(!file.startsWith(root))return route.abort();
    return route.fulfill({path:file});
  });
  try{
    await page.goto(origin+'/index.html');await page.waitForTimeout(200);
    assert.equal(reads,0,'wifi must be lazy');
    await nav('network');await id('summary').click();await photo('install');
    assert.equal(await id('main').isVisible(),false);
    snapshot={...snapshot,state:'ready',adapters:[first]};
    await id('retry').click();await id('scan').waitFor();
    await id('scan').click();
    await waitFor(()=>document.querySelectorAll('#w5-networks button').length===3);
    await photo('scan');
    await update({networks:[...links.slice(0,-1),{...links[3],ssid:'<svg onload=alert(1)>'}]});
    assert.equal(await id('networks').locator('svg').count(),0);
    assert.ok((await id('networks').textContent()).includes('<svg'));
    await update({networks:links});
    assert.equal(await id('networks').getByText('Other-band').count(),0);
    assert.ok(await id('networks').locator('button').last().isDisabled());
    await id('networks').locator('button').first().click();
    assert.equal(await id('security').inputValue(),'sae');assert.equal(await id('ssid').inputValue(),links[0].ssid);
    assert.equal(await id('lock').isChecked(),false);
    assert.equal(await id('port').inputValue(),'8883');
    if(scheme!=='https'||!secure){
      assert.ok(await id('https').isVisible());
      assert.ok(await id('pass').isDisabled());assert.ok(await id('connect').isDisabled());
      await id('form').evaluate(f=>f.dispatchEvent(new Event('submit',{bubbles:true,cancelable:true})));
      assert.deepEqual(actions,['scan']);return;
    }
    await id('pass').fill(fixturePass);await nav('dashboard');
    assert.equal(await id('pass').inputValue(),'');
    await nav('network');await id('connect').waitFor();
    await id('ssid').fill('Ю'.repeat(17));await id('pass').fill(fixturePass);await id('connect').click();
    assert.match(await id('feedback').textContent(),/UTF-8/);
    await id('ssid').fill(links[0].ssid);await id('pass').fill('short');await id('connect').click();
    assert.match(await id('feedback').textContent(),/ASCII/);
    await id('pass').fill(fixturePass);await id('ip').fill('8.8.8.8');await id('connect').click();
    assert.match(await id('feedback').textContent(),/IPv4/);
    await id('ip').fill(profile.target_ip);await id('port').fill('65536');await id('connect').click();
    assert.match(await id('feedback').textContent(),/65535/);
    assert.deepEqual(actions,['scan']);
    await id('port').fill('8883');badPost=true;
    await id('connect').click();await waitFor(()=>document.querySelector('#w5-feedback').dataset.level==='error'&&!document.getElementById('w5-connect').disabled);
    assert.equal(await id('pass').inputValue(),'');
    badPost=false;await id('networks').locator('button').first().click();
    await id('lock').check();await id('pass').fill(fixturePass);await id('connect').click();
    await id('current').waitFor();
    assert.ok(await id('scan').isDisabled());
    assert.match(await id('readings').textContent(),/433.3/);
    assert.equal(await id('pass').inputValue(),'');
    assert.ok(!messages.some(line=>line.includes(fixturePass)));
    assert.ok(!await page.evaluate(x=>[document.body.innerText,JSON.stringify(localStorage),JSON.stringify(sessionStorage)].some(y=>y.includes(x)),fixturePass));
    await photo('online');
    await id('pause').click();await id('resume').waitFor();await id('resume').click();await id('pause').waitFor();
    await update({state:'checking',busy:true,active:null});assert.ok(await id('scan').isDisabled());
    await update({state:'rollback',busy:false,error:'unreachable'});assert.ok(await id('status').isVisible());
    assert.match(await id('status').textContent(),/TCP/);
    assert.ok(!await id('current').isVisible());
    await update({state:'absent',adapters:[],error:''});
    assert.ok(await id('main').isVisible());assert.ok(await id('pass').isDisabled());
    await update({state:'ready',adapters:[second]});
    await id('adapter').selectOption(second.id);
    assert.equal(await id('ssid').inputValue(),'');
    await update({adapters:[first,second]});
    await id('adapter').selectOption(first.id);
    await id('forget').click();await id('profile').waitFor({state:'hidden'});
    await update({state:'error',error:'denied',adapters:[],profile:null});
    assert.ok(await id('forget').isVisible());assert.ok(await id('forget').isEnabled());
    assert.ok(await id('connect').isDisabled());
    await id('forget').click();await id('summary').waitFor();
    snapshot={...snapshot,state:'ready',error:'',adapters:[first]};
    await id('retry').click();await id('scan').waitFor();
    hold=true;await id('refresh').click();
    for(let i=0;!late&&i<50;i++)await page.waitForTimeout(12);
    assert.ok(late);await nav('dashboard');hold=false;
    snapshot={...snapshot,state:'absent',adapters:[],networks:[]};
    await nav('network');await id('summary').waitFor();
    await late.fulfill({json:{...snapshot,state:'online',adapters:[first],active}}).catch(()=>{});
    await page.waitForTimeout(80);assert.ok(!await id('main').isVisible());
    assert.deepEqual(actions,['scan','connect','connect','pause','resume','forget','forget']);
    assert.deepEqual(errors,[]);
  }finally{await page.close();}
}
try{
  for(const [width,lang,scheme,secure] of [[1440,'ru','https',true],[390,'en','https',true],[320,'ru','https',true],[820,'ru','http',true],[390,'ru','https',false]]){
    await run(width,lang,scheme,secure);console.log('PASS',width,lang,scheme,secure);
  }
}finally{await browser.close();}
