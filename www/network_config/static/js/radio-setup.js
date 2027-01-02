/* PMG24 maintenance, OTBR profiles and the independent Home publication list. */
(() => {
  'use strict';
  const $ = id=>document.getElementById(id);
  if(!$('pmg-box')||!$('ex-card'))return;
  const by=(prefix)=>key=>$(prefix+'-'+key), p=by('pmg'), t=by('th'), m=by('ex');
  const put=(el,text)=>{ if(el.textContent!==text) el.textContent=text; };
  const report=(el,text='',bad=false)=>{put(el,text);el.dataset.error=String(bad);};
  const errors={unavailable:'Служба недоступна',offline:'Нет связи',changed:'Настройки изменились',
    busy:'Порт или служба заняты',connection:'Нет связи с адаптером',timeout:'Нет ответа',
    image:'Неизвестная прошивка',backup:'Ошибка резервной копии',not_formed:'Сеть не создана',
    mismatch:'Профиль не совпадает',identity:'Адаптер изменился',permission:'Доступ запрещён',
    dependencies:'Компонент не установлен',conflict:'Конфликт настроек',memory:'Недостаточно памяти',
    unrecognized:'Прошивка не определена',unsupported:'Режим не поддерживается',
    verify:'Проверка не пройдена',write:'Ошибка записи',probe:'Определите прошивку',
    bootloader:'Загрузчик недоступен',not_empty:'На адаптере есть сеть',home:'Дом недоступен',
    https_required:'Требуется HTTPS',interface:'Нет связи по IPv6',storage:'Ошибка хранилища',
    attestation:'Ошибка удостоверения',limit:'Достигнут лимит',denied:'Доступ запрещён',invalid:'Ошибка параметров'};
  const tr=(lookup,key,fallback)=>uiT(Object.prototype.hasOwnProperty.call(lookup,key)?lookup[key]:fallback);
  const error=code=>tr(errors,code,'Ошибка операции');
  const has=id=>/^[a-f0-9]{16}$/.test(id);
  async function api(target,body){
    const ctrl=new AbortController(), timer=setTimeout(()=>ctrl.abort(),22000);
    const options={signal:ctrl.signal,credentials:'same-origin',mode:'same-origin',redirect:'error',
      referrerPolicy:'no-referrer',cache:'no-store'};
    if(body){
      options.method='POST';
      options.headers=withCsrfHeaders({'Content-Type':'application/json'});
      options.body=JSON.stringify(body);
    }
    try {
      const response=await fetch('cgi-bin/'+(target==='radio'?'zigbee.cgi':'radio_setup.cgi?'+target),options);
      const result=await response.json();
      if(!response.ok||result?.ok!==true)throw new Error(result?.error||'unavailable');
      return result;
    }finally{clearTimeout(timer);}
  }
  const zActive=()=>$('tab-zigbee').classList.contains('active')&&!document.hidden;
  const sActive=()=>$('tab-system').classList.contains('active')&&!$('sys-pane-home').hidden&&!document.hidden;
  const stages={probe:'Определение',backup:'Создание копии',restore:'Восстановление',
    writing:'Запись и проверка',flash:'Подготовка записи',done:'Готово'};
  const roles={ember:'Zigbee NCP',thread:'Thread RCP',router:'Zigbee Router',multipan:'MultiPAN',bootloader:'Gecko'};
  const fw=item=>item?[roles[item.role]||'—',item.version,item.baud].join(' · '):'—';
  let adapter, snapshot, usable=false, selected='', post=false, ticket, poll, pmgFail='', waiting=false;
  function resetFile(){
    ticket=null;p('file').value='';put(p('target'),'');
  }
  function drawPMG(){
    if(!adapter)return;
    const state=snapshot.pmg24, row=state.adapters[adapter.id];
    const job=state.job?.id===adapter.id&&state.job.generation===adapter.generation?state.job:{};
    const active=!!job.state&&!['error','done'].includes(job.state);
    const use=adapter.issue||snapshot.selected===adapter.id||!usable||post||active||waiting;
    const verified=row.verified===true;
    put(p('info'),fw(row.firmware));
    put(p('saved'),row.saved?uiT('Резервная копия')+' · '+new Date(row.saved*1000).toLocaleString(document.documentElement.lang):'');
    p('probe').disabled=!!use||!state.available;
    p('file').disabled=p('probe').disabled||!verified;
    p('backup').disabled=p('file').disabled||row.firmware?.role!=='ember';
    p('restore').hidden=!row.restorable;
    p('restore').disabled=p('backup').disabled;
    p('flash').disabled=p('file').disabled||!ticket;
    const fail=pmgFail||job.error||row.error||(!state.available?'dependencies':'');
    report(p('msg'),fail?error(fail):post||waiting?uiT('Выполняется…'):active?uiT(stages[job.state]||'Выполняется…'):
      use?uiT('Порт занят'):job.state==='done'?uiT('Готово'):!verified?error('probe'):'',!!fail);
  }
  window.saPmg24=(data,row,allowed,refresh)=>{
    const current=row&&data.pmg24?.adapters?.[row.id]&&has(row.id)?row:null;
    const key=current?current.id+'/'+current.generation:'';
    if(selected!==key){resetFile();pmgFail='';waiting=false;selected=key;p('box').open=false;}
    p('box').hidden=!current;adapter=current;snapshot=data;usable=allowed;poll=refresh;
    if(!current)return;
    if(!post)waiting=false;
    if(!allowed||current.issue||data.selected===current.id)resetFile();
    drawPMG();
  };
  async function perform(operation,extra={}){
    if(!adapter||post||!usable||!zActive()||p('box').hidden)return;
    const key=selected;
    const command={action:'pmg24',operation,adapter:adapter.id,generation:adapter.generation,...extra};
    pmgFail='';post=true;drawPMG();
    try{
      const reply=await api('radio',command);
      if(selected!==key||!zActive())return;
      if(operation==='stage'){
        if(!reply.image||!reply.ticket)throw new Error('image');
        ticket=reply;put(p('target'),fw(reply.image));
      }else{resetFile();waiting=true;}
    }catch(e){if(selected===key){pmgFail=e.message;resetFile();}}
    finally{post=false;drawPMG();if(zActive()&&selected===key&&waiting)poll();}
  }
  for(const action of ['probe','backup','restore','flash'])p(action).onclick=()=>{
    if(p(action).disabled)return;
    if(action==='flash'){
      if(!ticket||!confirm(uiT('Стереть данные донгла и записать прошивку?')+'\n'+adapter.port+' · '+fw(ticket.image)))return;
      perform(action,{ticket:ticket.ticket,sha256:ticket.image.sha256,confirm:true});
    }else if(action==='restore'){
      if(confirm(uiT('Восстановить сеть на этом адаптере?')))perform(action,{confirm:true});
    }else perform(action);
  };
  p('file').onchange=async()=>{
    const file=p('file').files[0],key=selected;
    resetFile();drawPMG();
    if(!file)return;
    if(!file.size||file.size>393216){pmgFail='image';drawPMG();return;}
    try{
      const buf=new Uint8Array(await file.arrayBuffer());
      if(selected!==key||p('file').disabled)return;
      let bytes='';
      for(let i=0;i<buf.length;i+=8192)bytes+=String.fromCharCode(...buf.subarray(i,i+8192));
      await perform('stage',{file:btoa(bytes)});
    }catch{pmgFail='image';drawPMG();}
  };
  p('library').ontoggle=async()=>{
    if(!p('library').open||p('list').options.length||!zActive())return;
    try{
      const result=await api('radio',{action:'pmg24',operation:'catalog'});
      const url=()=>{
        const image=result.images[Number(p('list').value)];
        if(!image||!/^donglepmg24_[a-z0-9_.]+\.gbl$/.test(image.name))return;
        const revision=image.source==='latest'?'fac7648c471c24a9130aaec847c5d395c03fd6a7':'b59addee1e0df369b72af6164ee7d2c9703ac5e0';
        p('url').href='https://github.com/iHost-Open-Source-Project/hassio-ihost-sonoff-dongle-flasher/blob/'+revision+'/firmware-build/'+image.name;
      };
      result.images.forEach((image,i)=>p('list').add(new Option(fw(image)+(image.factory?' · '+uiT('Заводская'):''),String(i))));
      p('list').onchange=url;url();
    }catch(e){pmgFail=e.message;drawPMG();}
  };

  const lans=['eth0','eth1','br-sa'];
  const portNames={'eth0':'Ethernet 1','eth1':'Ethernet 2','br-sa':'br-sa'};
  function ports(control,network,selected){
    const choices=network.ports.filter(x=>lans.includes(x.lan)&&
      (!['missing','conflict'].includes(x.state)||x.lan===selected));
    control.replaceChildren(...choices.map(x=>new Option(portNames[x.lan],x.lan)));
    if(choices.some(x=>x.lan===selected))control.value=selected;
  }
  let thread=null, thId='', thBusy=false, thUsed=false, thState;
  function thButtons(){
    const unavailable=thUsed||thBusy||!thState||thState.active;
    t('apply').disabled=!!unavailable||!t('lan').value||!!(thState?.profile&&thState.profile.id!==thread?.id);
    t('remove').hidden=!thState?.profile;
    t('remove').disabled=!!unavailable||thState?.profile?.id!==thread?.id;
    t('mode').disabled=!!unavailable;
    t('mode').options[1].disabled=thread?.variant!=='sonoff'||!thState?.multipan;
    t('baud').disabled=t('lan').disabled=t('flow').disabled=!!unavailable;
    t('baud').options[1].disabled=t('mode').value==='multipan';
    if(t('baud').value==='230400'&&t('mode').value==='multipan')t('baud').value='115200';
    t('flow-field').hidden=thread?.variant==='sonoff';
  }
  window.saThreadProfile=(item,data,active)=>{
    const id=item?.stack==='otrcp'&&has(item.id)?item.id+'/'+item.generation:'';
    if(thId!==id){t('profile').open=false;thState=null;thId=id;report(t('msg'));}
    t('profile').hidden=!id;thread=item;
    thUsed=!active||!!item?.issue||!!data?.protocols?.thread?.selected;
    if(id)thButtons();
  };
  async function loadThread(){
    if(!t('profile').open||!thId||thBusy||!zActive())return;
    const key=thId;
    thBusy=true;thButtons();
    try{
      const [res,lan]=await Promise.all([api('thread'),api('lan')]);
      if(key!==thId)return;
      thState=res;
      const cfg=res.profile;
      const sibling=snapshot?.adapters?.find(a=>a.resource===thread.resource);
      const known=snapshot?.pmg24?.adapters?.[sibling?.id]?.firmware;
      t('mode').value=cfg?.mode||(known?.role==='multipan'?'multipan':'otrcp');
      t('baud').value=String(cfg?.baud||(['thread','multipan'].includes(known?.role)?known.baud:460800));
      t('flow').checked=!!cfg?.flow;
      ports(t('lan'),lan,cfg?.lan||lan.lan);
      report(t('msg'),cfg?cfg.mode+' · '+cfg.baud+' · '+cfg.lan:uiT('Нет профиля'));
    }catch(e){if(thId===key)report(t('msg'),error(e.message),true);}
    finally{thBusy=false;thButtons();}
  }
  t('profile').ontoggle=loadThread;
  t('mode').onchange=thButtons;
  for(const op of ['apply','remove'])t(op).onclick=async()=>{
    if(t(op).disabled||!zActive()||!thId)return;
    const key=thId;
    const data=op==='apply'?{action:'configure',id:thread.id,generation:thread.generation,
      mode:t('mode').value,baud:Number(t('baud').value),flow:!t('flow-field').hidden&&t('flow').checked,lan:t('lan').value}:
      {action:'remove',id:thState.profile.id};
    thBusy=true;thButtons();
    try{
      const res=await api('thread',data);
      if(key!==thId)return;
      thState=res;report(t('msg'),uiT('Готово'));poll?.();
    }catch(e){if(thId===key)report(t('msg'),error(e.message),true);}
    finally{thBusy=false;thButtons();}
  };

  const labels={light:'Свет',outlet:'Розетка',dimmer:'Диммер',contact:'Открытие',leak:'Протечка',
    temperature:'Температура',humidity:'Влажность',motion:'Движение',illuminance:'Освещённость'};
  const netStates={ready:'Готово',off:'Выключено',waiting:'Ожидание',foreign:'Внешняя настройка',conflict:'Конфликт настроек'};
  const states={online:'В сети',starting:'Запуск…',error:'Ошибка',off:'Выключено'};
  let conflict=false;
  let cfg=null,lan=null,rows=[],choice=new Set(),timer,codeTimer,gen=0,editing=false,writing=false;
  function hideCode(){
    clearTimeout(codeTimer);
    m('qr').replaceChildren();m('pair').hidden=true;put(m('code'),'');
  }
  function pairing(reply){
    hideCode();
    if(!reply.window||!/^\d{11,21}$/.test(reply.code))return;
    put(m('code'),reply.code);
    const q=reply.qr;
    const valid=Array.isArray(q)&&q.length>10&&q.length<100&&q.every(r=>typeof r==='string'&&r.length===q.length&&/^[01]+$/.test(r));
    m('qr').hidden=!valid;
    if(valid){
      const side=q.length+8;
      m('qr').setAttribute('viewBox','0 0 '+side+' '+side);
      const path=document.createElementNS('http://www.w3.org/2000/svg','path');
      path.setAttribute('fill','#000');
      let d='';
      q.forEach((r,y)=>[...r].forEach((v,x)=>{if(v==='1')d+='M'+(x+4)+' '+(y+4)+'h1v1h-1z';}));
      path.setAttribute('d',d);m('qr').append(path);
    }
    m('pair').hidden=false;
    codeTimer=setTimeout(hideCode,180000);
  }
  function controls(){
    if(!cfg)return;
    const active=cfg.state==='online', busy=writing||cfg.state==='starting';
    const next=netStates[lan?.state]?lan.state:'off';
    const port=m('lan').value;
    const attached=lan?.ports?.find(x=>x.lan===port);
    const cancelling=cfg.state==='starting'&&cfg.enabled&&cfg.cancellable===true;
    const broken=cfg.attestation==='invalid';
    m('switch').disabled=conflict||(busy&&!cancelling)||writing||(!cfg.enabled&&(!cfg.installed||!choice.size||!port||broken));
    put(m('switch'),uiT(cancelling?'Отменить запуск':cfg.enabled?'Отключить':'Включить'));
    m('certificate').hidden=!cfg.attestation;
    put(m('identity'),tr({production:'Производственное',test:'Тестовое',invalid:'Ошибка удостоверения'},cfg.attestation,'Нет данных'));
    m('identity').className='badge badge-'+(broken?'warn':cfg.attestation==='production'?'ok':'unk');
    m('link').hidden=!active||cfg.window;
    m('close').hidden=!cfg.window;
    m('link').disabled=busy||!cfg.count||editing||broken;
    m('close').disabled=writing;
    m('refresh').disabled=m('undo').disabled=writing;
    m('save').disabled=conflict||busy||!editing||!port||(!choice.size&&cfg.enabled)||choice.size>32;
    m('reset').hidden=!!cfg.enabled;
    m('lan').disabled=busy||cfg.enabled;
    m('ipv6').disabled=busy||cfg.enabled||!port||!lan||(!!lan.lan&&lan.lan!==port)||(!lan.lan&&attached?.state!=='off');
    put(m('ipv6'),uiT(lan?.lan?'Отключить IPv6':'Включить IPv6'));
    put(m('net'),['IPv6',tr(netStates,lan?.lan?next:attached?.state,'Нет данных'),lan?.address].filter(Boolean).join(' · '));
    put(m('total'),uiT('Выбрано')+' '+choice.size+' / 32');
    put(m('summary'),[active&&!editing&&cfg.count<=cfg.keys.length?cfg.count+' / '+cfg.keys.length:uiT('Выбрано')+' '+choice.size,
      portNames[editing?port:cfg.lan],cfg.commissioned?uiT('Сопряжено'):''].filter(Boolean).join(' · '));
    const age=cfg.state==='starting'&&Number.isSafeInteger(cfg.starting_seconds)&&cfg.starting_seconds>0
      ? ' · '+cfg.starting_seconds+' '+uiT('сек.'):'';
    put(m('state'),cfg.installed?tr(states,cfg.state,'Нет данных')+age:error('dependencies'));
    m('state').className='badge badge-'+(active?'ok':cfg.error?'warn':'unk');
    for(const c of m('devices').querySelectorAll('input'))c.disabled=busy||(!c.checked&&choice.size>=32);
  }
  function renderList(){
    const list=m('devices');list.replaceChildren();
    const term=m('search').value.toLocaleLowerCase().trim();
    const known=new Set(rows.map(r=>r.key));
    for(const r of [...rows,...cfg.keys.filter(k=>!known.has(k)).map(key=>({key,name:uiT('Недоступно'),kind:'unknown',online:false}))]){
      const kind=tr(labels,r.kind,'Нет данных');
      if(term&&!(r.name+' '+kind).toLocaleLowerCase().includes(term))continue;
      const label=document.createElement('label'),input=document.createElement('input'),title=document.createElement('span');
      const type=document.createElement('small'),state=document.createElement('i');
      input.type='checkbox';input.checked=choice.has(r.key);input.value=r.key;
      input.onchange=()=>{
        if(input.checked)choice.add(r.key);else choice.delete(r.key);
        editing=true;controls();
      };
      const name=document.createElement('strong');name.setAttribute('translate','no');name.textContent=r.name;
      type.textContent=kind+(cfg.endpoints[r.key]?' · #'+cfg.endpoints[r.key]:'');
      state.dataset.online=String(r.online);state.textContent=uiT(r.online?'В сети':'Нет связи');
      title.append(name,type);label.append(input,title,state);list.append(label);
    }
    if(!list.childElementCount)put(list,uiT('Нет устройств'));
    controls();
  }
  function update(reply){
    if(!Array.isArray(reply.keys)||!Object.prototype.hasOwnProperty.call(states,reply.state)||!has(reply.revision))throw new Error('invalid');
    if(editing&&cfg&&reply.revision!==cfg.revision){
      conflict=true;report(m('msg'),error('changed'),true);
    }
    cfg=reply;m('card').hidden=false;
    if(!cfg.window||conflict)hideCode();
    if(!editing){choice=new Set(cfg.keys);if(lan)ports(m('lan'),lan,cfg.lan);}
    if(reply.devices)rows=reply.devices;
    if(m('setup').open&&reply.devices)renderList();
    controls();
    if(cfg.error)report(m('msg'),error(cfg.error),true);
  }
  function schedule(){
    clearTimeout(timer);
    if(sActive()&&!writing&&(cfg?.enabled||cfg?.state==='starting'))timer=setTimeout(()=>load(false),cfg.state==='starting'?2400:7000);
  }
  async function load(full){
    if(!sActive()||writing)return;
    const token=++gen;clearTimeout(timer);
    try{
      if(!lan||full){
        const info=await api('lan');
        if(!sActive()||token!==gen)return;
        lan=info;
      }
      const response=await api(full?'catalog':'bridge');
      if(!sActive()||token!==gen)return;
      report(m('msg'));update(response);
    }catch(e){
      if(token===gen){hideCode();report(m('msg'),error(e.message),true);}
    }finally{if(token===gen)schedule();}
  }
  async function act(scope,body){
    if(!sActive()||writing)return;
    const token=++gen;
    clearTimeout(timer);writing=true;controls();report(m('msg'),uiT('Выполняется…'));
    try{
      const result=await api(scope,body);
      if(!sActive()||token!==gen)return;
      if(scope==='lan'){
        lan=result;
        if(lan.lan&&lan.state==='waiting')setTimeout(()=>{if(gen===token)load(true);},2600);
      }else{
        if(['save','cancel_start'].includes(body.action)){editing=false;hideCode();}
        update(result);
        if(body.action==='open')pairing(result);
      }
      if(!result.error&&!conflict)report(m('msg'),uiT('Готово'));
    }catch(e){
      if(token===gen){hideCode();report(m('msg'),error(e.message),true);}
    }finally{
      if(token===gen){writing=false;controls();schedule();}
    }
  }
  const save=enabled=>act('bridge',{action:'save',lan:m('lan').value||cfg.lan,enabled,keys:[...choice],revision:cfg.revision});
  m('setup').ontoggle=()=>{if(m('setup').open)load(true);};
  m('search').oninput=()=>{if(cfg)renderList();};
  m('lan').onchange=()=>{editing=true;controls();};
  m('save').onclick=()=>save(cfg.enabled);
  m('switch').onclick=()=>cfg.cancellable&&cfg.state==='starting'
    ? act('bridge',{action:'cancel_start',revision:cfg.revision}):save(!cfg.enabled);
  m('refresh').onclick=()=>load(m('setup').open);
  m('undo').onclick=()=>{editing=conflict=false;report(m('msg'));choice=new Set(cfg.keys);ports(m('lan'),lan,cfg.lan);renderList();};
  m('ipv6').onclick=()=>act('lan',{action:lan.lan?'disable':'enable',lan:m('lan').value});
  for(const op of ['link','reset','close'])m(op).onclick=()=>{
    if(op==='link'&&(location.protocol!=='https:'||!cfg.secure)){
      report(m('msg'),error('https_required'),true);return;
    }
    if(op==='reset'&&!confirm(uiT('Сбросить сопряжения Matter?')))return;
    act('bridge',{action:op==='link'?'open':op,revision:cfg.revision});
  };
  let visible=false;
  function lifecycle(){
    if(!zActive()){resetFile();thId='';t('profile').open=false;}
    if(sActive()===visible)return;
    visible=sActive();gen++;clearTimeout(timer);hideCode();writing=false;
    if(visible)load(m('setup').open);
    else{editing=conflict=false;cfg=lan=null;rows=[];choice.clear();m('devices').replaceChildren();m('card').hidden=true;m('search').value='';}
  }
  const watch=new MutationObserver(lifecycle);
  for(const item of [$('sys-pane-home'),$('tab-system'),$('tab-zigbee')])if(item)watch.observe(item,{attributes:true,attributeFilter:['class','hidden']});
  document.addEventListener('visibilitychange',lifecycle);
  window.addEventListener('pagehide',hideCode);
  lifecycle();
})();
