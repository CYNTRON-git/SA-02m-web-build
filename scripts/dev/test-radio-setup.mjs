// comment-mutation-proof-exempt: complete Chromium workflow against a disposable in-memory controller.
import assert from 'node:assert/strict';
import {mkdir} from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {chromium} from 'playwright';

const root=fileURLToPath(new URL('../../www/network_config/',import.meta.url));
const shots=process.env.SA_RADIO_SETUP_SHOTS;
if(shots)await mkdir(shots,{recursive:true});
const browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||undefined});
const image={role:'thread',version:'2.4.4',baud:460800,source:'main',factory:false,
  name:'donglepmg24_mg24_openthread_stable_2.4.4_460800.gbl',size:120264,sha256:'b'.repeat(64)};
const latest={...image,source:'latest',baud:115200,name:image.name.replace('460800','115200')};
const original={role:'ember',version:'7.4.5.0',baud:115200};
const file={name:'renamed.gbl',mimeType:'application/octet-stream',buffer:Buffer.alloc(image.size,0xa5)};
const token='e'.repeat(32),csrf='d'.repeat(64),code='12345678901';
const pad=n=>n.toString(16).padStart(24,'0');
const rows=Array.from({length:34},(_,i)=>({
  name:['Свет в гостиной','Протечка в подвале','Датчик на кухне','Влажность в спальне'][i]||
    (i===5?'<svg onload=alert(1)>':i===6?'A'.repeat(62):'Sensor '+i),
  key:pad(i+1),kind:['light','leak','temperature','humidity'][i%4],online:i!==1
}));
// Segno 1.6.6 version 1-M test matrix. The payload CYNTRON-QA-LOCAL cannot pair a real device.
const qr=[
  '111111100001101111111',
  '100000100110001000001',
  '101110101110101011101',
  '101110101010101011101',
  '101110101011101011101',
  '100000101100101000001',
  '111111101010101111111',
  '000000001111100000000',
  '101111100010101111100',
  '111000011110101110001',
  '001110110111010010111',
  '110000000100010101111',
  '110100111101010011100',
  '000000001010100000101',
  '111111100100110111100',
  '100000101000100100100',
  '101110101100110001001',
  '101110101110100111100',
  '101110101110000111100',
  '100000100101011001001',
  '111111101000001100000'
];
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));

async function run(width,lang,scheme='https'){
  const origin=scheme+'://sa-radio-setup.test';
  const extra=width===390&&lang==='ru'&&scheme==='https';
  const page=await browser.newPage({viewport:{width,height:1130},serviceWorkers:'block'});
  page.setDefaultTimeout(4500);
  // Old embedded browsers can lack Object.hasOwn.
  if(width===820&&lang==='en')await page.addInitScript(()=>{Object.hasOwn=undefined;});
  const errors=[],calls=[],dialogs=[],unexpected=[];
  let consent=false;
  if(page.routeWebSocket)await page.routeWebSocket('**/*',ws=>ws.close());
  page.on('pageerror',err=>errors.push(err.message));
  page.on('dialog',async d=>{
    if(d.type()!=='confirm'){errors.push('unexpected dialog');await d.dismiss();return;}
    dialogs.push(d.message());await (consent?d.accept():d.dismiss());
  });
  await page.addInitScript(language=>{
    localStorage.setItem('sa02m-lang',language);
    localStorage.setItem('sa02m-theme',language==='ru'?'light':'dark');
  },lang);
  await page.context().addCookies(['session_token','sa02m_csrf'].map(name=>({name,value:csrf,url:origin})));
  const pmg={variant:'sonoff',protocol:'zigbee',persistent:true,id:'a'.repeat(16),port:'ttyUSB2',
    stack:'ember',name:'SONOFF Dongle Plus MG24',resource:'b'.repeat(16),driver:'cp210x',issue:'',generation:'5'};
  const rcp={...pmg,id:'c'.repeat(16),protocol:'thread',stack:'otrcp',confirm:true};
  const current={saved:null,restorable:false,firmware:null,verified:false};
  const pmg24={available:true,job:{},adapters:{[pmg.id]:current}};
  const slot={state:'idle',selected:'',mode:'',info:'',devices:[],seconds:0};
  const data={ok:true,adapters:[pmg],radios:[rcp],state:'idle',selected:'',join:0,channel:0,devices:[],pmg24,
    protocols:{thread:slot}};
  let radioError=false,requests=0,rejectImage=false,holdStage=false,releaseStage;
  const lan={ok:true,lan:'',state:'off',address:'',ports:[{lan:'eth0',state:'off'},{lan:'eth1',state:'off'},{lan:'br-sa',state:'missing'}]};
  const thread={ok:true,profile:null,active:false,multipan:true};
  const bridge={ok:true,revision:'1'.repeat(16),enabled:false,installed:true,lan:'eth0',count:0,keys:[],endpoints:{},
    state:'off',attestation:'test',commissioned:false,window:false,error:'',secure:scheme==='https'};
  let fullCatalog=false,bridgeFault='',lateOpen=false,releaseOpen;
  const id=k=>page.locator('#'+k);
  const p=k=>id('pmg-'+k),t=k=>id('th-'+k),ex=k=>id('ex-'+k);
  const actions=what=>calls.filter(row=>row.body?.operation===what||row.body?.action===what);
  const posts=()=>calls.filter(row=>row.body);
  async function checkSecret(){
    const leak=await page.evaluate(secrets=>secrets.some(v=>[document.body.innerText,location.href,
      JSON.stringify(localStorage),JSON.stringify(sessionStorage)].some(x=>x.includes(v))),[code,token]);
    assert.equal(leak,false,'temporary credentials leaked');
  }
  await page.route('**/*',async route=>{
    const r=route.request(),u=new URL(r.url());
    const reply=json=>route.fulfill({json});
    if(u.origin!==origin){unexpected.push(u.origin);return route.abort();}
    if(u.pathname==='/cgi-bin/zigbee.cgi'||u.pathname==='/cgi-bin/radio_setup.cgi'){
      let body=null;
      if(r.method()==='POST'){
        if(r.headers()['x-sa02m-csrf']!==csrf||!r.headers()['content-type']?.startsWith('application/json')){
          errors.push('missing CSRF/content type');return reply({ok:false,error:'denied'});
        }
        body=r.postDataJSON();
      }
      const target=u.pathname.endsWith('/zigbee.cgi')?'radio':u.search.slice(1);
      calls.push({target,body});
      if(target==='radio'){
        if(!body){
          if(u.search)return reply({ok:true,present:true,multi:true});
          requests++;return reply(radioError?{ok:false,error:'unavailable'}:data);
        }
        if(body.action!=='pmg24'){unexpected.push(body.action);return reply({ok:false,error:'invalid'});}
        if(body.operation==='catalog')return reply({ok:true,images:[image,latest]});
        if(body.adapter!==pmg.id||body.generation!==pmg.generation){
          errors.push('wrong PMG24 binding');return reply({ok:false,error:'changed'});
        }
        if(body.operation==='stage'){
          if(holdStage)await new Promise(resolve=>{releaseStage=resolve;});
          return reply(rejectImage?{ok:false,error:'image'}:{ok:true,image,ticket:token});
        }
        if(!['probe','backup','flash','restore'].includes(body.operation))errors.push('unknown PMG command');
        if(body.operation==='probe')Object.assign(current,{firmware:original,verified:true});
        if(body.operation==='backup')Object.assign(current,{saved:1798761600,restorable:true});
        if(body.operation==='flash')Object.assign(current,{firmware:{role:'thread',version:'2.4.4.0',baud:460800}});
        pmg24.job={id:pmg.id,generation:pmg.generation,state:'done',result:body.operation,error:''};
        return reply({ok:true});
      }
      if(target==='lan'){
        if(body){
          const enabled=body.action==='enable';
          Object.assign(lan,{state:enabled?'ready':'off',lan:enabled?body.lan:'',address:enabled?'fe80::12:34':''});
          for(const port of lan.ports)if(port.lan===body.lan)port.state=lan.state;
        }
        return reply(lan);
      }
      if(target==='thread'){
        if(body){
          const {action,...profile}=body;
          thread.profile=action==='remove'?null:profile;
        }
        return reply(thread);
      }
      if(target==='catalog'&&!body)return reply({...bridge,devices:fullCatalog?rows:rows.slice(0,3)});
      if(target==='bridge'){
        if(!body)return reply(bridge);
        if(bridgeFault)return reply({ok:false,error:bridgeFault,details:'private-backend-message'});
        if(body.action==='save'){
          if(body.revision!==bridge.revision)return reply({ok:false,error:'changed'});
          Object.assign(bridge,{enabled:body.enabled,keys:body.keys,lan:body.lan,count:body.keys.length,
            state:body.enabled?'online':'off',endpoints:Object.fromEntries(body.keys.map((k,i)=>[k,i+2])),
            revision:(Number.parseInt(bridge.revision[0],16)+1).toString(16).repeat(16)});
        }else if(body.action==='cancel_start'){
          assert.deepEqual(body,{action:'cancel_start',revision:bridge.revision});
          Object.assign(bridge,{enabled:false,state:'off',cancellable:false,starting_seconds:0,revision:'d'.repeat(16)});
        }else if(body.action==='open'){
          if(scheme!=='https')return reply({ok:false,error:'https_required'});
          if(lateOpen)await new Promise(resolve=>{releaseOpen=resolve;});
          bridge.window=true;return reply({...bridge,code,qr});
        }else if(body.action==='close')bridge.window=false;
        else if(body.action==='reset')bridge.commissioned=false;
        else errors.push('unknown bridge operation');
        return reply(bridge);
      }
      unexpected.push(u.pathname+u.search);return reply({ok:false});
    }
    if(/^\/(cgi-bin|api)\//.test(u.pathname))return reply({ok:true,variant:'sa02m-2eth',items:[],devices:[]});
    const local=path.join(root,u.pathname==='/'?'index.html':u.pathname);
    if(!local.startsWith(root))return route.abort();
    return route.fulfill({path:local});
  });
  const until=async(test,why)=>{
    for(let i=0;i<130;i++){if(await test())return;await wait(20);}
    assert.fail(why+' '+errors.join(', '));
  };
  const enabled=async b=>until(async()=>await b.isVisible()&&await b.isEnabled(),'expected enabled '+b);
  async function poll(){
    const before=requests;await id('zb-refresh').click();
    await until(()=>requests>before,'no radio status');
    await page.waitForTimeout(100);
  }
  async function geometry(box,label){
    await box.scrollIntoViewIfNeeded();await page.waitForTimeout(140);
    const issues=await box.evaluate(root=>{
      const rect=root.getBoundingClientRect();
      const bounds=[];
      const controls=[...root.querySelectorAll('button,summary,select,a,input[type=search],.rc-file,.rc-list label,.rc-check')];
      for(const el of controls){
        const b=el.getBoundingClientRect();
        if(!b.width||!b.height)continue;
        if(b.left<rect.left-1||b.right>rect.right+1||b.left<0||b.right>innerWidth+1||b.height<43||
           el.scrollWidth>el.clientWidth+2)bounds.push([el.id||el.tagName,Math.round(b.left),Math.round(b.right),Math.round(b.height),el.scrollWidth,el.clientWidth]);
      }
      if(root.scrollWidth>root.clientWidth+2)bounds.push(['frame',root.scrollWidth,root.clientWidth]);
      return bounds;
    });
    assert.deepEqual(issues,[],label+' '+width+' '+lang);
    if(shots&&scheme==='https')await box.screenshot({path:path.join(shots,label+'-'+width+'-'+lang+'.png')});
  }
  async function assertQR(){
    const picture=await ex('qr').screenshot();
    const stats=await page.evaluate(async ({base64,matrix})=>{
      const raw=Uint8Array.from(atob(base64),c=>c.charCodeAt(0));
      const image=await createImageBitmap(new Blob([raw],{type:'image/png'}));
      const canvas=document.createElement('canvas');
      canvas.width=image.width;canvas.height=image.height;
      const ctx=canvas.getContext('2d');
      ctx.drawImage(image,0,0);image.close();
      const pixels=ctx.getImageData(0,0,canvas.width,canvas.height).data;
      let dark=0,white=0,other=0;
      const black=[];
      for(let i=0;i<pixels.length;i+=4){
        const r=pixels[i],g=pixels[i+1],b=pixels[i+2];
        if(Math.max(r,g,b)<20){
          dark++;black.push([i/4%canvas.width,Math.floor(i/4/canvas.width)]);
        }else if(Math.min(r,g,b)>235)white++;else other++;
      }
      if(!black.length)return {ok:false,dark,white,other};
      const xs=black.map(pair=>pair[0]),ys=black.map(pair=>pair[1]);
      const left=Math.min(...xs),top=Math.min(...ys),right=Math.max(...xs),bottom=Math.max(...ys);
      const dx=(right-left+1)/21,dy=(bottom-top+1)/21;
      let mismatch=0;
      for(let i=0;i<21;i++)for(let j=0;j<21;j++){
        const x=Math.floor(left+(i+.5)*dx),y=Math.floor(top+(j+.5)*dy);
        const ink=pixels[4*(y*canvas.width+x)]<20;
        if(ink!==(matrix[j][i]==='1'))mismatch++;
      }
      const margin=Math.min(left,top,canvas.width-1-right,canvas.height-1-bottom);
      return {ok:mismatch===0&&margin>=3.8*Math.max(dx,dy),mismatch,margin,dark,white,other};
    },{base64:picture.toString('base64'),matrix:qr});
    assert.ok(stats.ok,'QR damaged '+JSON.stringify(stats));
  }
  const details=box=>box.locator(':scope > summary').click();
  const tab=key=>page.locator('[data-radio="'+key+'"]').first().click();
  const home=async()=>{await page.evaluate(()=>window.systemSelectSub('home'));await ex('card').waitFor();};
  const upload=async(value=file)=>{await p('file').setInputFiles(value);};
  let step='startup';
  try{
    await page.goto(origin+'/');await page.waitForTimeout(130);
    assert.equal(posts().length,0);
    assert.ok(calls.every(c=>c.target==='radio'));
    await page.evaluate(()=>window.switchTab('zigbee'));
    await tab('zigbee');await p('box').waitFor();await details(p('box'));await enabled(p('probe'));
    assert.ok(await p('file').isDisabled());assert.ok(await p('backup').isDisabled());
    assert.equal(await p('probe').innerText(),lang==='ru'?'Определить':'Detect');
    if(extra){
      pmg24.available=false;await poll();assert.ok(await p('probe').isDisabled());
      pmg24.available=true;pmg.issue='busy';await poll();assert.ok(await p('probe').isDisabled());
      pmg.issue='';await poll();await enabled(p('probe'));
    }
    step='PMG probe';
    await p('probe').click();await enabled(p('file'));
    assert.deepEqual(actions('probe')[0].body,{action:'pmg24',operation:'probe',adapter:pmg.id,generation:'5'});
    assert.match(await p('info').textContent(),/Zigbee NCP.*7\.4\.5.*115200/);
    await p('backup').click();await enabled(p('restore'));
    assert.ok((await p('saved').textContent()).length>10);
    await p('restore').click();assert.equal(actions('restore').length,0);
    consent=true;await p('restore').click();await until(()=>actions('restore').length===1,'no restore');
    await enabled(p('file'));assert.equal(actions('restore')[0].body.confirm,true);
    step='catalog';
    await details(p('library'));await until(async()=>await p('list').locator('option').count()===2,'catalog unavailable');
    assert.match(await p('url').getAttribute('href'),/b59addee.*460800\.gbl$/);
    await p('list').selectOption('1');assert.match(await p('url').getAttribute('href'),/fac7648c.*115200\.gbl$/);
    step='file bounds';
    await upload({...file,buffer:Buffer.alloc(393217)});assert.equal(actions('stage').length,0);
    assert.ok(await p('flash').isDisabled());
    rejectImage=true;await upload();
    await until(async()=>await p('msg').getAttribute('data-error')==='true'&&actions('stage').length===1,'image error');
    assert.ok(await p('flash').isDisabled());rejectImage=false;await enabled(p('file'));
    step='prepare and confirm';
    await upload();await enabled(p('flash'));assert.match(await p('target').textContent(),/Thread RCP .*460800/);
    assert.equal(actions('stage').at(-1).body.file,file.buffer.toString('base64'));
    await checkSecret();await geometry(p('box'),'firmware');
    consent=false;await p('flash').click();assert.equal(actions('flash').length,0);
    assert.ok(dialogs.at(-1).includes(pmg.port)&&dialogs.at(-1).includes('460800'));
    consent=true;await p('flash').click();await until(()=>actions('flash').length===1,'no flash');
    await until(async()=>/Thread RCP/.test(await p('info').textContent()),'no verified readback');
    assert.deepEqual(actions('flash')[0].body,{action:'pmg24',operation:'flash',adapter:pmg.id,generation:'5',ticket:token,sha256:image.sha256,confirm:true});
    assert.ok(await p('flash').isDisabled()&&await p('backup').isDisabled());
    step='stale';
    await upload();await enabled(p('flash'));
    radioError=true;await poll();assert.ok(await p('flash').isDisabled()&&await p('probe').isDisabled());
    radioError=false;await poll();await enabled(p('probe'));assert.ok(await p('flash').isDisabled());
    holdStage=true;await upload();await until(()=>!!releaseStage,'file not in flight');
    pmg.generation='6';rcp.generation='6';await poll();releaseStage();holdStage=false;
    await details(p('box'));await enabled(p('probe'));assert.equal(await p('target').textContent(),'');
    assert.ok(await p('flash').isDisabled());assert.equal(actions('flash').length,1);
    if(extra){
      await upload();await enabled(p('flash'));
      const second={...pmg,id:'b'.repeat(16),generation:'31',port:'ttyUSB3'};
      pmg24.adapters[second.id]={...current,verified:false};
      data.adapters=[second];await poll();
      await details(p('box'));await enabled(p('probe'));
      assert.ok(await p('flash').isDisabled()&&await p('file').isDisabled());
      assert.equal(await p('target').textContent(),'');
      data.adapters=[pmg];await poll();
    }
    step='thread';
    await tab('thread');await t('profile').waitFor();await details(t('profile'));await enabled(t('apply'));
    assert.ok(await t('flow-field').isHidden());
    await t('lan').selectOption('eth1');await t('baud').selectOption('230400');
    await t('apply').click();await enabled(t('remove'));
    assert.deepEqual(actions('configure').at(-1).body,{action:'configure',id:rcp.id,generation:'6',mode:'otrcp',baud:230400,flow:false,lan:'eth1'});
    await t('remove').click();await t('remove').waitFor({state:'hidden'});
    await t('mode').selectOption('multipan');assert.ok(await t('baud').evaluate(el=>[...el.options].find(o=>o.value==='230400')?.disabled));
    await t('baud').selectOption('921600');await t('apply').click();await enabled(t('remove'));
    assert.deepEqual(actions('configure').at(-1).body,{action:'configure',id:rcp.id,generation:'6',mode:'multipan',baud:921600,flow:false,lan:'eth1'});
    await geometry(t('profile'),'thread');
    if(extra){
      step='thread binding';
      await details(t('profile'));
      thread.profile={...thread.profile,id:'9'.repeat(16)};
      await details(t('profile'));
      await until(async()=>await t('mode').isEnabled()&&(await t('msg').textContent()).includes('921600'),'thread owner status');
      assert.ok(await t('remove').isDisabled()&&await t('apply').isDisabled());
      await details(t('profile'));thread.profile=null;thread.multipan=false;
      await details(t('profile'));await until(async()=>await t('apply').isEnabled()&&await t('remove').isHidden(),'missing profile reset');
      assert.ok(await t('mode').evaluate(e=>e.options[1].disabled));
    }
    step='Matter setup';
    await home();await details(ex('setup'));await ex('devices').locator('input').first().waitFor();
    await ex('lan').selectOption('eth1');await enabled(ex('ipv6'));await ex('ipv6').click();
    await until(async()=>/fe80/.test(await ex('net').textContent()),'no IPv6');
    assert.deepEqual(actions('enable')[0].body,{action:'enable',lan:'eth1'});
    const check=n=>ex('devices').locator('input[value="'+pad(n)+'"]');
    assert.equal(await ex('devices').locator('svg').count(),0);
    await ex('search').fill('подвале');assert.equal(await ex('devices').locator('input').count(),1);
    await check(2).check();await ex('search').fill('');await check(1).check();
    assert.match(await ex('identity').textContent(),/Тестовое|Test/);
    await geometry(ex('card'),'matter');
    if(extra){
      step='selection limit';
      fullCatalog=true;await ex('refresh').click();await check(34).waitFor({state:'attached'});
      assert.equal(await ex('devices').locator('svg').count(),0);
      assert.equal(await ex('devices').locator('strong').nth(5).textContent(),rows[5].name);
      await ex('devices').evaluate(list=>{
        for(const input of [...list.querySelectorAll('input')].slice(2,32))input.click();
      });
      assert.equal(await ex('devices').locator(':checked').count(),32);
      assert.ok(await check(33).isDisabled());
      await check(3).uncheck();assert.ok(await check(33).isEnabled());
    }

    await ex('undo').click();assert.ok(!await check(1).isChecked()&&!await check(2).isChecked());
    await ex('lan').selectOption('eth1');await check(1).check();await check(2).check();
    if(extra){
      step='stale publication list';
      bridge.revision='7'.repeat(16);
      await ex('refresh').click();await until(async()=>await ex('save').isDisabled(),'stale draft accepted');
      assert.ok(await ex('switch').isDisabled());assert.equal(actions('save').length,0);
      assert.equal(await ex('msg').getAttribute('data-error'),'true');
      await ex('undo').click();await ex('lan').selectOption('eth1');await check(1).check();await check(2).check();
    }
    const expectedRevision=bridge.revision;
    await ex('save').click();await until(()=>actions('save').length===1,'no save');
    assert.deepEqual(actions('save')[0].body,{action:'save',lan:'eth1',enabled:false,keys:[pad(1),pad(2)],revision:expectedRevision});
    await enabled(ex('switch'));await ex('switch').click();await enabled(ex('link'));
    assert.ok(await ex('ipv6').isDisabled());assert.ok(await ex('lan').isDisabled());
    step='Matter pairing';
    await ex('link').click();
    if(scheme==='https'){
      await ex('pair').waitFor();assert.equal(await ex('code').textContent(),code);
      assert.ok((await ex('qr').locator('path').getAttribute('d')).includes('M'));
      if(width===390)await assertQR();
      if(extra){
        assert.deepEqual(actions('open').at(-1).body,{action:'open',revision:bridge.revision});
        await details(ex('setup'));await geometry(ex('card'),'pairing-fixture');
      }
      await ex('close').click();await ex('pair').waitFor({state:'hidden'});await checkSecret();
      assert.equal(await ex('code').textContent(),'');assert.equal(await ex('qr').locator('path').count(),0);
      await enabled(ex('link'));await ex('link').click();await ex('pair').waitFor();
      await page.evaluate(()=>window.switchTab('dashboard'));await checkSecret();
      assert.equal(await ex('code').textContent(),'');
      bridge.window=false;await home();await enabled(ex('link'));
      lateOpen=true;await ex('link').click();await until(()=>!!releaseOpen,'open not in flight');
      await page.evaluate(()=>window.switchTab('dashboard'));releaseOpen();lateOpen=false;
      await page.waitForTimeout(95);await checkSecret();assert.equal(await ex('code').textContent(),'');
      bridge.window=false;await home();await enabled(ex('link'));
      bridgeFault='timeout';await ex('link').click();
      await until(async()=>await ex('msg').getAttribute('data-error')==='true','no pairing error');
      assert.doesNotMatch(await ex('msg').textContent(),/private-backend/);bridgeFault='';
    }else{
      await until(async()=>await ex('msg').getAttribute('data-error')==='true','no HTTP refusal');
      assert.ok(await ex('pair').isHidden());assert.equal(actions('open').length,0);
    }
    await checkSecret();
    if(extra){
      step='IPv6 release and fabric reset';
      await enabled(ex('switch'));await ex('switch').click();await enabled(ex('switch'));await details(ex('setup'));await enabled(ex('ipv6'));
      await ex('ipv6').click();await until(()=>actions('disable').length===1,'IPv6 not released');
      assert.deepEqual(actions('disable')[0].body,{action:'disable',lan:'eth1'});
      consent=false;await ex('reset').click();assert.equal(actions('reset').length,0);
      consent=true;await ex('reset').click();await until(()=>actions('reset').length===1,'reset request absent');
      assert.deepEqual(actions('reset')[0].body,{action:'reset',revision:bridge.revision});
      step='provisioning and delayed start';
      Object.assign(bridge,{attestation:'invalid',keys:[pad(1)]});
      await enabled(ex('refresh'));await ex('refresh').click();
      await until(async()=>/удостоверения|Invalid identity/i.test(await ex('identity').textContent()),'missing identity error');
      assert.ok(await ex('switch').isDisabled());
      Object.assign(bridge,{attestation:'production',state:'starting',enabled:true,starting_seconds:44,cancellable:true});
      await ex('refresh').click();
      await until(async()=>/44/.test(await ex('state').textContent()),'no startup duration');
      assert.match(await ex('identity').textContent(),/Производственное|Production/);
      await geometry(ex('card'),'startup');
      await enabled(ex('switch'));await ex('switch').click();
      await until(()=>actions('cancel_start').length===1,'cancellation missing');
      await until(async()=>!/44/.test(await ex('state').textContent()),'startup not cancelled');
    }
    assert.deepEqual(unexpected,[]);assert.deepEqual(errors,[]);
    console.log('PASS setup',width,lang,scheme);
  }catch(e){
    console.error('FAIL',width,lang,step,errors.slice(-3),e.message.slice(0,390));
    if(shots)await page.screenshot({path:path.join(shots,'failure-'+width+'-'+lang+'.png')});
    throw e;
  }finally{if(holdStage)releaseStage?.();if(lateOpen)releaseOpen?.();await page.close();}
}

try{
  for(const [w,lang] of [[390,'ru'],[320,'en'],[820,'ru'],[1440,'en'],[320,'ru'],[390,'en'],[820,'en'],[1440,'ru']]){
    await run(w,lang);
  }
  await run(390,'ru','http');
}finally{await browser.close();}
