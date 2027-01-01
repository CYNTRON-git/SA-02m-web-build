// comment-mutation-proof-exempt: simulated status/POST boundary exercised by the real panel in Chromium.
import assert from 'node:assert/strict';
import {mkdir} from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {chromium} from 'playwright';

const root=fileURLToPath(new URL('../../www/network_config/',import.meta.url));
const shots=process.env.SA_WIFI5_SHOTS;
if(shots)await mkdir(shots,{recursive:true});
const browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH || undefined});
const origin='https://wifi-modes.test';
const adapter={id:'9'.repeat(16),name:'USB 5 GHz',iface:'wlan0',driver:'mt76x2u',issue:''};
const lane={iface:'eth1',ip:'192.168.50.1',cidr:'192.168.50.0/24'};
const upstream={iface:'eth0',ip:'192.168.60.1',cidr:'192.168.60.0/24'};
const fixture='QA-'+Math.random().toString(36).slice(2,12);
async function run(width,lang,theme){
  const page=await browser.newPage({viewport:{width,height:1050}});
  page.setDefaultTimeout(6000);
  const state={ok:true,secure:true,state:'ready',error:'',adapters:[adapter],busy:false,active:null,profile:null,networks:[],scan_adapter:'',
    lans:[{...lane,iface:'eth0',cidr:'192.168.50.1/24'}, {...lane,iface:'wlan0'}, {...lane,iface:'eth2'}, lane]};
  const id=k=>page.locator('#w5-'+k);
  const choose=kind=>page.locator('#w5-mode input[value="'+kind+'"]').check();
  const errors=[],writes=[];
  let reads=0,dialogs=0,assigned=[lane];
  page.on('pageerror',e=>errors.push(e.message));
  page.on('console',e=>{if(e.text().includes(fixture))errors.push('credential in log');});
  page.on('dialog',async d=>{dialogs++;await d.dismiss();});

  await page.context().addCookies(['session_token','sa02m_csrf'].map(name=>({name,value:'c'.repeat(64),url:origin})));
  await page.addInitScript(({lang,theme})=>{
    localStorage.setItem('sa02m-lang',lang);localStorage.setItem('sa02m-theme',theme);
  },{lang,theme});
  await page.route('**/*',async route=>{
    const req=route.request(), u=new URL(req.url());
    if(u.origin!==origin)return route.abort();
    if(u.pathname==='/cgi-bin/wifi5.cgi'){
      assert.equal(u.search,'');
      if(req.method()==='GET'){reads++;return route.fulfill({json:state});}
      assert.equal(req.method(),'POST');
      assert.equal(req.headers()['x-sa02m-csrf'],'c'.repeat(64));
      const body=req.postDataJSON();
      assert.equal(body.action,'connect');
      assert.ok(body.passphrase===fixture);
      assert.ok(body.adapter===adapter.id&&body.ssid==='Lab WAN'&&body.security==='wpa2');
      assert.ok(!('target_ip' in body)&&!('target_port' in body));
      assert.equal(body.probe_ip,'1.1.1.1');
      assert.equal(body.probe_port,443);
      if(body.mode==='local'){
        for(const key of ['lan','lan_cidr','lans','confirm_gateway'])assert.ok(!(key in body));
      }else{
        assert.equal(body.mode,'gateway');
        if(assigned.length===1){
          assert.equal(body.lan,assigned[0].iface);
          assert.equal(body.lan_cidr,assigned[0].cidr);assert.ok(!('lans' in body));
        }else{
          assert.ok(!('lan' in body)&&!('lan_cidr' in body));
          assert.deepEqual(body.lans,assigned.map(({iface,cidr})=>({iface,cidr})));
        }
        assert.equal(body.confirm_gateway,true);
      }
      writes.push(body.mode);
      const {passphrase,action,confirm_gateway,...profile}=body;
      state.profile={...profile,enabled:true};
      state.state='online';
      state.active={...profile,iface:'wlan0',ip:'10.20.30.8',freq:5500,latency_ms:21,
        signal:-57,bitrate:300,route_metric:600,shared:body.mode==='gateway'};
      return route.fulfill({json:{ok:true}});
    }
    if(/^\/(cgi-bin|api)\//.test(u.pathname))return route.fulfill({json:{ok:true,variant:'sa02m-2eth',items:[]}});
    const f=path.join(root,u.pathname==='/'?'index.html':u.pathname);
    if(!f.startsWith(root))return route.abort();
    return route.fulfill({path:f});
  });
  async function verify(label){
    await page.waitForTimeout(90);
    const issues=await page.evaluate(()=>{
      const box=document.querySelector('.main').getBoundingClientRect();
      const controls=document.querySelectorAll('#wifi5 .w5-field,#wifi5 button,#wifi5 .w5-modes label,#wifi5 .w5-warning,#wifi5 .w5-note');
      return [...controls].filter(e=>{
        const r=e.getBoundingClientRect();
        return r.width&&(r.right>box.right+1||r.left<box.left-1||r.height<43&&e.matches('button,label,.w5-field')||
          e.matches('button,label')&&e.scrollWidth>e.clientWidth+2);
      }).map(x=>x.id||x.className);
    });
    assert.deepEqual(issues,[],label);
    if(shots){
      await id('mode').evaluate(n=>n.scrollIntoView({block:'start'}));
      await page.screenshot({path:path.join(shots,'mode-'+label+'-'+width+'.png')});
    }
  }
  async function refresh(){
    const before=reads;
    await id('refresh').click();
    for(let i=0;i<60&&reads===before;i++)await page.waitForTimeout(20);
    assert.ok(reads>before);
    await page.waitForTimeout(80);
  }
  try{
    await page.goto(origin+'/#network');
    await id('mode').waitFor();
    assert.ok(await id('ip').isVisible());assert.equal(await id('port').inputValue(),'8883');
    await id('ip').fill('10.0.0.1');
    await choose('local');
    assert.ok(await id('ip').isHidden());assert.ok(await id('lan').isHidden());
    assert.equal(await page.locator('#w5-use,#w5-wan-hint,#w5-hint-tcp,.w5-warning').count(),0);
    assert.equal(await id('probe-port').inputValue(),'443');
    await id('ssid').fill('Lab WAN');
    await id('probe-ip').fill('1.1.1.1');
    await verify('local');
    await id('pass').fill(fixture);
    for(const invalid of ['127.0.0.1','192.168.0.8','0.0.0.0','100.64.3.9','172.16.0.3','224.1.1.1','10.0.0.1','203.0.113.8']){
      await id('probe-ip').fill(invalid);await id('connect').click();
      assert.match(await id('feedback').textContent(),/IPv4/);
      assert.equal(writes.length,0);
    }
    await id('probe-ip').fill('1.1.1.1');await id('probe-port').fill('0');
    await id('connect').click();assert.match(await id('feedback').textContent(),/65535/);
    await id('probe-port').fill('443');await choose('master');
    assert.equal(await id('ip').inputValue(),'10.0.0.1');
    await choose('local');assert.equal(await id('probe-ip').inputValue(),'1.1.1.1');
    await id('connect').click();await id('current').waitFor();
    assert.deepEqual(writes,['local']);assert.equal(await id('pass').inputValue(),'');
    assert.match(await id('link-kind').textContent(),/600/);
    assert.match(await id('link-kind').textContent(),/Только для СА|Controller only/);
    await choose('gateway');assert.ok(await id('lan').isVisible());
    assert.equal(await id('lan').locator('option').count(),2);
    assert.ok(await id('connect').isDisabled());
    await id('lan').selectOption('eth1');
    assert.equal(await id('cidr').inputValue(),lane.cidr);
    assert.ok(await id('cidr').getAttribute('readonly')!==null);
    assert.ok((await id('lan-help').textContent()).includes(lane.ip));
    await verify('gateway');
    state.lans=[{...lane,ip:'192.168.50.2'}];await refresh();
    assert.equal(await id('lan').inputValue(),'');assert.ok(await id('connect').isDisabled());
    state.lans=[lane];await refresh();
    await id('lan').selectOption('eth1');await id('pass').fill(fixture);
    await id('connect').click();assert.equal(dialogs,0);
    await page.waitForFunction(()=>document.getElementById('w5-profile-meta').textContent.includes('eth1'));
    assert.deepEqual(writes,['local','gateway']);assert.equal(await id('pass').inputValue(),'');
    assert.match(await id('link-kind').textContent(),/Шлюз активен|Gateway active/);
    state.active.shared=false;await refresh();
    assert.match(await id('link-kind').textContent(),/Только для СА|Controller only/);
    state.lans=[upstream,lane];
    await refresh();
    const check=iface=>page.locator('#w5-lans input[value="'+iface+'"]');
    assert.ok(await check('eth1').isChecked());
    assert.ok(!await check('eth0').isChecked());
    await check('eth1').uncheck();
    assert.ok(await id('connect').isDisabled());
    await check('eth0').check();
    assigned=[upstream];
    await id('pass').fill(fixture);await id('connect').click();
    await page.waitForFunction(()=>document.getElementById('w5-profile-meta').textContent.includes('eth0'));
    assert.ok(!await check('eth1').isChecked());
    await check('eth1').check();assigned=[upstream,lane];
    await verify('two-ports');
    await id('pass').fill(fixture);await id('connect').click();
    await page.waitForFunction(()=>document.getElementById('w5-profile-meta').textContent.includes('eth1'));
    assert.deepEqual(writes,['local','gateway','gateway','gateway']);
    state.active.shared_lans=['eth0','eth1'];await refresh();
    assert.match(await id('link-kind').textContent(),/eth0 \+ eth1/);
    state.active.shared_lans=['eth1'];state.lans=[lane];await refresh();
    assert.doesNotMatch(await id('link-kind').textContent(),/eth0/);
    assert.match(await id('link-kind').textContent(),/eth1/);
    assert.equal(await id('lan').inputValue(),'eth1');
    state.lans=[{...upstream,cidr:'192.168.50.0/25',ip:'192.168.50.3'},lane];await refresh();
    assert.ok(!await check('eth0').isChecked());
    await check('eth0').check();
    assert.ok(await id('connect').isDisabled());
    assert.match(await id('lan-help').textContent(),/пересекаются|overlap/);
    state.lans=[lane,{...lane}];await refresh();
    assert.ok(await id('connect').isDisabled());
    assert.ok(!await page.evaluate(password=>[document.body.innerText,JSON.stringify(localStorage),JSON.stringify(sessionStorage)].some(x=>x.includes(password)),fixture));
    assert.equal(dialogs,0);assert.deepEqual(errors,[]);
  }finally{await page.close();}
}
try{
  for(const [width,lang,theme] of [[1440,'ru','light'],[820,'en','light'],[390,'ru','dark'],[320,'en','dark']]){
    await run(width,lang,theme);console.log('PASS master/local/gateway',width,lang,theme);
  }
}finally{await browser.close();}
