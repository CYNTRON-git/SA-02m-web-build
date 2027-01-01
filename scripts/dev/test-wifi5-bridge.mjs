// comment-mutation-proof-exempt: real Chromium tests, all control endpoints are local in-process test doubles.
import assert from 'node:assert/strict';
import {mkdir} from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {chromium} from 'playwright';

const root=fileURLToPath(new URL('../../www/network_config/',import.meta.url));
const origin='https://sa-ports.test';
const browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH || undefined});
const shots=process.env.SA_WIFI5_SHOTS;
if(shots)await mkdir(shots,{recursive:true});
async function run(width,variant,lang){
  const dual=variant==='sa02m-2eth';
  const page=await browser.newPage({viewport:{width,height:960}});
  page.setDefaultTimeout(6000);
  const data={ok:true,supported:dual,state:'separate',error:'',ports:['eth0','eth1'],ip:'192.168.5.1',allowed:true};
  const adapter={id:'a'.repeat(16),name:'USB WLAN',driver:'mt76x2u',iface:'wlan0',issue:''};
  const wifi={ok:true,adapters:[adapter],active:{adapter:adapter.id,ssid:'Lab',freq:5180,ip:'10.0.0.2',route_metric:600,shared:false},
    state:'online',secure:true,busy:false,networks:[],profile:{adapter:adapter.id,mode:'local',ssid:'Lab',security:'sae',bssid:'',enabled:true,probe_ip:'1.1.1.1',probe_port:443},
    lans:[{iface:'eth0',ip:'192.168.5.1',cidr:'192.168.5.0/24'},{iface:'eth1',ip:'192.168.6.1',cidr:'192.168.6.0/24'}]};
  let gets=0,dialogs=0;
  let release;
  const holdFirst=new Promise(resolve=>{release=resolve;});
  const changes=[],errors=[],unexpected=[];
  const eb=key=>page.locator('#eb-'+key);
  const w=key=>page.locator('#w5-'+key);
  const box=page.locator('#eth-bridge');
  page.on('pageerror',e=>errors.push(e.message));
  page.on('dialog',async d=>{dialogs++;await d.dismiss();});
  await page.addInitScript(language=>{localStorage.setItem('sa02m-lang',language);
    localStorage.setItem('sa02m-theme',language==='ru'?'light':'dark');},lang);
  await page.context().addCookies(['session_token','sa02m_csrf'].map(name=>({name,value:'f'.repeat(64),url:origin})));
  await page.route('**/*',async route=>{
    const req=route.request(),u=new URL(req.url());
    const send=json=>route.fulfill({json});
    if(u.origin!==origin)return route.abort();
    if(req.method()==='POST'){
      if(!['/cgi-bin/ethernet_bridge.cgi','/cgi-bin/wifi5.cgi'].includes(u.pathname)){
        unexpected.push(u.pathname);return send({ok:false});
      }
      assert.equal(req.headers()['x-sa02m-csrf'],'f'.repeat(64));
      const cmd=req.postDataJSON();
      if(u.pathname.endsWith('wifi5.cgi')){
        assert.equal(cmd.action,'sharing');
        assert.ok(!('passphrase' in cmd));
        if(cmd.mode==='gateway'){
          assert.deepEqual(cmd,{action:'sharing',mode:'gateway',confirm_gateway:true,lans:[{iface:'br-sa',cidr:'192.168.5.0/24'}]});
          wifi.profile.lans=cmd.lans;
        }else assert.deepEqual(cmd,{action:'sharing',mode:'local'});
        wifi.profile.mode=cmd.mode;
        wifi.active.shared=cmd.mode==='gateway';
        wifi.active.shared_lans=wifi.active.shared?['br-sa']:[];
        if(!wifi.active.shared)delete wifi.profile.lans;
        changes.push(cmd.mode);
      }else{
        assert.ok(['apply','separate'].includes(cmd.action));
        assert.deepEqual(cmd,{action:cmd.action});
        data.state=cmd.action==='apply'?'applying':'separate';
        changes.push(cmd.action);
      }
      return send({ok:true});
    }
    if(u.pathname==='/cgi-bin/ethernet_bridge.cgi'){
      gets++;
      if(gets===1)await holdFirst;
      return send(data);
    }
    if(u.pathname==='/cgi-bin/wifi5.cgi')return send(wifi);
    if(/^\/(cgi-bin|api)\//.test(u.pathname))return send({ok:true,variant,items:[]});
    const file=path.join(root,u.pathname==='/'?'index.html':u.pathname);
    if(!file.startsWith(root))return route.abort();
    return route.fulfill({path:file});
  });
  async function refresh(fields){
    Object.assign(data,fields);
    const before=gets;
    await eb('refresh').click();
    for(let n=0;n<75&&gets===before;n++)await page.waitForTimeout(12);
    assert.ok(gets>before);await page.waitForTimeout(70);
  }
  async function blocked(){
    assert.ok(await page.locator('.network-eth-grid').isHidden());
    for(const id of ['net-form','net-form-eth1']){
      const allowed=await page.locator('#'+id).evaluate(f=>f.dispatchEvent(new Event('submit',{bubbles:true,cancelable:true})));
      assert.ok(!allowed);
    }
    assert.deepEqual(unexpected,[]);
  }
  try{
    await page.goto(origin+'/index.html');
    assert.equal(gets,0);
    await page.evaluate(()=>window.switchTab('network'));await w('main').waitFor();
    if(!dual){
      assert.ok(await box.isHidden());assert.equal(gets,0);
      assert.ok(await page.locator('#net-form').isVisible());
      return;
    }
    await page.locator('#net-form').evaluate(f=>f.dispatchEvent(new Event('submit',{bubbles:true,cancelable:true})));
    await page.waitForTimeout(60);assert.deepEqual(unexpected,[]);
    release();
    await box.waitFor();
    assert.equal(await eb('separate').innerText(),lang==='ru'?'Отдельно':'Separate');
    assert.equal(await eb('apply').innerText(),lang==='ru'?'Прозрачный':'Transparent');
    assert.equal(await page.locator('#eb-confirm,#eb-pending,#eb-cancel,#eb-time,.eb-warning,#network-page-desc').count(),0);
    assert.equal(await eb('separate').getAttribute('aria-pressed'),'true');
    await eb('apply').click();
    await page.waitForFunction(()=>document.querySelector('#eb-apply').disabled);
    await blocked();
    assert.deepEqual(changes,['apply']);assert.equal(dialogs,0);
    assert.ok(await eb('separate').isDisabled());
    data.state='bridge';
    await page.waitForFunction(()=>window.sa02mEthernetBridge()==='bridge');await blocked();
    assert.equal(await eb('apply').getAttribute('aria-pressed'),'true');
    assert.equal(await eb('state').innerText(),data.ip);
    const dims=await box.evaluate(e=>[...e.querySelectorAll('#eb-actions button')].map(b=>{
      const r=document.createRange();r.selectNodeContents(b);
      return [b.offsetTop,r.getClientRects().length,b.clientWidth>=b.scrollWidth];
    }));
    assert.equal(dims[0][0],dims[1][0]);assert.deepEqual(dims.map(x=>x.slice(1)),[[1,true],[1,true]]);
    const issues=await box.evaluate(e=>[...e.querySelectorAll('button')].filter(n=>{
      const r=n.getBoundingClientRect();return r.width && (r.left<0||r.right>innerWidth||r.height<43);
    }).length);
    assert.equal(issues,0);
    assert.ok(await box.evaluate(e=>e.offsetHeight<165));
    await refresh({state:'bridge'});
    assert.deepEqual(changes,['apply']);
    if(shots)await page.screenshot({path:path.join(shots,'ethernet-'+lang+'-'+width+'.png')});
    await w('mode').locator('[value=gateway]').check();
    assert.ok(await w('connect').isDisabled());
    wifi.lans.push({iface:'br-sa',ip:'192.168.5.1',cidr:'192.168.5.0/24'});
    await w('refresh').click();
    await page.waitForFunction(()=>document.querySelector('#w5-lan option[value="br-sa"]'));
    assert.equal(await w('lan').locator('option').count(),2);
    await w('lan').selectOption('br-sa');
    await w('connect').click();
    await page.waitForFunction(()=>document.getElementById('w5-link-kind').textContent.includes('br-sa'));
    await w('mode').locator('[value=local]').check();await w('connect').click();
    await page.waitForFunction(()=>!document.getElementById('w5-link-kind').textContent.includes('br-sa'));
    await eb('separate').click();await page.locator('.network-eth-grid').waitFor();
    assert.equal(await eb('separate').getAttribute('aria-pressed'),'true');
    if(shots)await page.screenshot({path:path.join(shots,'separate-'+lang+'-'+width+'.png')});
    await refresh({allowed:false});
    assert.ok(await eb('apply').isDisabled());
    assert.equal(dialogs,0);assert.deepEqual(changes,['apply','gateway','local','separate']);
    assert.deepEqual(unexpected,[]);assert.deepEqual(errors,[]);
  }finally{await page.close();}
}
try{
  for(const [width,variant,lang] of [[1440,'sa02m-2eth','ru'],[390,'sa02m-2eth','ru'],[320,'sa02m-2eth','en'],[320,'sa02m-2eth','ru'],[820,'sa02m-2eth','en'],[390,'sa02m-1eth','ru']]){
    await run(width,variant,lang);console.log('PASS port management',width,variant,lang);
  }
}finally{await browser.close();}
