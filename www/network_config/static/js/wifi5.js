/* Dedicated 5 GHz station. The controller alone accepts a profile after DHCP and TCP. */
(() => {
  'use strict';
  const pane = document.getElementById('tab-network');
  const field = key => document.getElementById('w5-' + key);
  if (!pane || !field('form')) return;
  const visible = () => pane.classList.contains('active') && !document.hidden;
  const show = (key, on) => { field(key).hidden = !on; };
  const text = (key, value) => { field(key).textContent = value; };
  const supported = key => key === 'wpa2' || key === 'sae';
  const address = mac => typeof mac === 'string' && /^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$/.test(mac) &&
    !(parseInt(mac.slice(0,2),16) & 1) && mac !== '00:00:00:00:00:00';
  const validId = id => typeof id === 'string' && /^[0-9a-f]{16}$/.test(id);
  const frequency = value => Number.isInteger(value) && value >= 5000 && value < 5900;
  const ssidOk = ssid => typeof ssid === 'string' && ssid.length > 0 &&
    !/[\u0000-\u001f\u007f]/.test(ssid) && new TextEncoder().encode(ssid).length <= 32;
  const passOk = pass => typeof pass === 'string' && /^[ -~]{8,63}$/.test(pass);
  const ipv4 = ip => {
    const parts = ip.split('.');
    return parts.length === 4 && parts.every(p => /^(?:0|[1-9][0-9]{0,2})$/.test(p) && Number(p) <= 255)
      && (parts[0] === '10' || (parts[0] === '172' && Number(parts[1]) >= 16 && Number(parts[1]) <= 31)
        || (parts[0] === '192' && parts[1] === '168'));
  };
  const mode = () => field('mode').querySelector('input:checked')?.value || 'master';
  const validPort = value => /^[0-9]{1,5}$/.test(value) && Number(value) >= 1 && Number(value) <= 65535;
  const publicIP = value => {
    const parts = value.split('.');
    if (parts.length !== 4 || !parts.every(p => /^(?:0|[1-9][0-9]{0,2})$/.test(p) && Number(p) <= 255) || ipv4(value)) return false;
    const [a,b,c] = parts.map(Number);
    if (value === '192.0.0.9' || value === '192.0.0.10') return true;
    return a !== 0 && a !== 127 && a < 224 && !(a === 100 && b >= 64 && b < 128)
      && !(a === 169 && b === 254) && !(a === 192 && b === 0 && (c === 0 || c === 2))
      && !(a === 198 && (b === 18 || b === 19 || (b === 51 && c === 100)))
      && !(a === 203 && b === 0 && c === 113);
  };
  function validLan(row) {
    if (!row || !['eth0','eth1','br-sa'].includes(row.iface) || typeof row.ip !== 'string' ||
        typeof row.cidr !== 'string' || !ipv4(row.ip)) return false;
    const [base,prefix,...extra] = row.cidr.split('/');
    if (extra.length || !ipv4(base) || !/^[1-3][0-9]$|^[89]$/.test(prefix) || Number(prefix) > 30) return false;
    const asNumber = ip => ip.split('.').reduce((n,octet) => n*256+Number(octet),0);
    const size = 2 ** (32 - Number(prefix));
    const network = asNumber(base), local = asNumber(row.ip);
    const minimum = base.startsWith('192.') ? 16 : base.startsWith('172.') ? 12 : 8;
    return Number(prefix) >= minimum && network % size === 0 && local > network && local < network + size - 1;
  }
  const lans = () => {
    const candidates = Array.isArray(data?.lans) ? data.lans : [];
    const bridge=window.sa02mEthernetBridge?.();
    if (bridge==='blocked') return [];
    const unified=bridge==='bridge'||candidates.some(x=>x?.iface==='br-sa');
    return candidates.filter(row => validLan(row) && (row.iface==='br-sa')===unified &&
        candidates.filter(item => item?.iface===row.iface).length===1)
      .sort((a,b)=>a.iface.localeCompare(b.iface));
  };
  const requested = new Map();
  function selection(){
    return lans().filter(row=>sameNetwork(requested.get(row.iface),row));
  }
  function sameNetwork(a,b){
    return !!a && a.iface===b.iface && a.cidr===b.cidr && (!a.ip||a.ip===b.ip);
  }
  function overlaps(rows){
    if(rows.length<2)return false;
    const bounds=rows.map(item=>{
      const [base,prefix]=item.cidr.split('/');
      const start=base.split('.').reduce((n,octet)=>256*n+Number(octet),0);
      return [start,start+2**(32-Number(prefix))];
    });
    return bounds[0][0]<bounds[1][1] && bounds[1][0]<bounds[0][1];
  }
  const gatewayOK=()=>selection().length>0 && !overlaps(selection());
  function configured(profile){
    if(profile?.mode!=='gateway')return [];
    if(Array.isArray(profile.lans))return profile.lans;
    return [{iface:profile.lan,cidr:profile.lan_cidr}];
  }
  const modeTitle = value => value === 'gateway' ? uiT('СА как шлюз') :
    value === 'local' ? uiT('Интернет только для СА') : uiT('Связь с мастером');
  const metric = (value, unit) => Number.isFinite(value) ? value + ' ' + unit : '—';
  const auth = key => key === 'sae' ? 'WPA3' : key === 'wpa2' ? 'WPA2' : uiT('Защита не поддерживается');
  const states = {
    absent:'Адаптер отключён', ready:'Готов к подключению', scanning:'Поиск сетей',
    connecting:'Подключение', checking:'Проверка мастера', online:'Подключено',
    paused:'Приостановлено', error:'Ошибка подключения', rollback:'Возврат настроек'
  };
  const errors = {
    invalid:'Проверьте параметры сети и мастера.', denied:'Действие запрещено.',
    unavailable:'Служба Wi‑Fi недоступна',
    busy:'Дождитесь завершения операции.', timeout:'Нет ответа',
    driver:'Драйвер адаптера не загружен.', firmware:'Для адаптера требуется прошивка.',
    ambiguous:'Не удалось однозначно определить адаптер.', dependencies:'Проверьте установку компонентов Wi‑Fi.',
    identity:'Адаптер изменился', conflict:'Конфликт подсетей',
    authentication:'Ошибка авторизации Wi‑Fi',
    dhcp:'Не получен адрес по DHCP.', unreachable:'Порт TCP мастера недоступен',
    rollback:'Ошибка применения профиля',
    https_required:'Требуется HTTPS',
    unsupported:'Этот режим работы не поддерживается.'
  };
  const own = (map,key) => Object.prototype.hasOwnProperty.call(map,key);
  const reason = code => uiT(own(errors,code) ? errors[code] : errors.unavailable);
  const busy = data => !!data && (data.busy || ['scanning','connecting','checking'].includes(data.state));
  let data = null, running = false, epoch = 0, pending = null, polling = null, timer = null;
  let chosen = '', pin = '', dirty = false, lastProfile = '', scanResult = false;
  const selected = () => data?.adapters.find(a => a.id === chosen);
  const lockedProfile = () => data?.state === 'error' && !data.profile && data.error === 'denied';
  const secure = () => location.protocol === 'https:' && data?.secure === true;
  const disabled = () => !data || !!pending || busy(data);
  const emptySecret = () => { field('pass').value = ''; };

  function feedback(value = '', error = false) {
    field('feedback').dataset.level = error ? 'error' : 'info';
    text('feedback', value);
  }
  function setPin(mac, checked) {
    pin = address(mac) ? mac : '';
    show('lock-row', !!pin);
    text('mac', pin);
    field('lock').checked = !!pin && checked;
  }
  function showLan() {
    const rows=selection();
    field('cidr').value=rows[0]?.cidr || '';
    const message=overlaps(rows) ? uiT('Подсети пересекаются') :
      rows.length ? uiT('Шлюз для клиентов')+' · '+rows.map(r=>r.iface+' — '+r.ip).join(' / ') :
      lans().length ? '' :
      uiT('Нет доступных портов');
    text('lan-help',message);
  }
  function createLans(options) {
    const group=field('lans');
    group.replaceChildren();
    for (const row of options){
      const label=document.createElement('label');
      label.className='w5-lan';
      const check=document.createElement('input');
      check.type='checkbox';check.value=row.iface;check.checked=requested.has(row.iface);
      const description=document.createElement('span');
      description.setAttribute('translate','no');
      const title=document.createElement('strong');
      title.textContent=row.iface+' · '+row.ip;
      const network=document.createElement('span');
      network.className='w5-note';network.textContent=row.cidr;
      description.append(title,network);
      label.append(check,description);
      group.append(label);
      check.addEventListener('change',()=>{
        if(check.checked)requested.set(row.iface,row);else requested.delete(row.iface);
        dirty=true;showLan();controls();feedback();
      });
    }
  }
  function renderModes(saved) {
    const current=mode();
    show('master',current==='master');
    show('internet',current!=='master');
    show('gateway',current==='gateway');
    const options=lans(),select=field('lan');
    const version=JSON.stringify([options,document.documentElement.lang]);
    if (version!==select.listVersion || saved!==undefined) {
      const keep=saved===undefined ? Array.from(requested.values()) : configured(saved);
      requested.clear();
      for(const row of options) {
        if(keep.some(previous=>sameNetwork(previous,row)))requested.set(row.iface,row);
      }
      const many=options.length>1;
      show('lans',many);show('single',!many);
      select.listVersion=version;
      select.replaceChildren();
      const placeholder=document.createElement('option');
      placeholder.value='';placeholder.textContent=uiT('Выберите порт');
      select.append(placeholder);
      for (const row of options) {
        const option=document.createElement('option');
        option.value=row.iface;option.textContent=row.iface+' · '+row.ip;
        select.append(option);
      }
      select.value=many?'':selection()[0]?.iface||'';
      createLans(many?options:[]);
      showLan();
    }
  }
  function populate() {
    const profile = data?.profile;
    const same = profile && chosen === profile.adapter;
    field('ssid').value = same ? profile.ssid : '';
    field('security').value = same && supported(profile.security) ? profile.security : 'wpa2';
    field('ip').value = profile?.target_ip || '';
    field('port').value = String(profile?.target_port || 8883);
    field('probe-ip').value = profile?.probe_ip || '';
    field('probe-port').value = String(profile?.probe_port || 443);
    const kind = profile?.mode || 'master';
    for(const option of field('mode').querySelectorAll('input'))option.checked=option.value===kind;
    renderModes(kind==='gateway'?profile:null);
    setPin(same ? profile.bssid : '', true);
    dirty = false;
    emptySecret();
    feedback();
  }
  function liveChange(){
    const saved=data?.profile, link=data?.active;
    return data?.state==='online' && !!saved?.enabled && !!link && link.adapter===chosen &&
      saved.adapter===chosen && ['local','gateway'].includes(saved.mode) &&
      ['local','gateway'].includes(mode()) && link.ssid===saved.ssid &&
      field('ssid').value===saved.ssid && field('security').value===saved.security &&
      (field('lock').checked?pin:'')===(saved.bssid||'') && !field('pass').value &&
      field('probe-ip').value.trim()===saved.probe_ip && Number(field('probe-port').value)===saved.probe_port;
  }
  function sharingCTA(){
    const hot=liveChange() && secure();
    field('pass').required=!hot;
    text('connect',hot ? mode()==='gateway'?uiT('Применить выбор портов'):uiT('Отключить раздачу') :
      mode()==='gateway'?uiT('Включить шлюз'):uiT('Подключить'));
    field('connect').disabled=field('pass').disabled || (mode()==='gateway' && !gatewayOK()) ||
      (hot && mode()==='local' && data.profile.mode==='local');
  }
  function controls() {
    const adapter = selected();
    const current = !!adapter && !adapter.issue && !lockedProfile();
    const block = disabled();
    const saved = data?.profile;
    field('adapter').disabled = block || !data.adapters.length || (current && data.adapters.length === 1);
    field('scan').disabled = block || !current || !!data.active;
    field('refresh').disabled = !!pending;
    field('pause').disabled = block || !saved;
    field('resume').disabled = block || !saved || !data.adapters.some(a => a.id === saved.adapter && !a.issue);
    field('forget').disabled = block || (!saved && !lockedProfile());
    show('https', !secure());
    for (const key of ['mode','ssid','security','ip','port','probe-ip','probe-port','lan','lock','reset']) field(key).disabled = block || !current;
    for(const input of field('lans').querySelectorAll('input'))input.disabled=block||!current;
    field('pass').disabled = block || !current || !secure();
    sharingCTA();
    if (!current || !secure()) emptySecret();
    for (const button of field('networks').querySelectorAll('button')) {
      button.disabled = block || !current || button.dataset.supported !== 'yes';
    }
  }
  function networks() {
    const container = field('networks'), items = data?.scan_adapter === chosen ?
      data.networks.filter(n => n && frequency(n.freq) && address(n.bssid)) : [];
    const key = JSON.stringify([chosen,items,scanResult,busy(data),document.documentElement.lang]);
    if (key === container.listVersion) return;
    container.listVersion = key;
    container.replaceChildren();
    const sorted = items.slice().sort((a,b) => (b.signal ?? -200) - (a.signal ?? -200));
    for (const n of sorted) {
      const option = document.createElement('button');
      option.type = 'button';
      option.className = 'w5-net';
      option.dataset.supported = supported(n.security) && ssidOk(n.ssid) ? 'yes' : 'no';
      const name = document.createElement('span');
      name.className = 'w5-name';
      name.setAttribute('translate','no');
      name.textContent = n.ssid || uiT('Скрытая сеть');
      const desc = document.createElement('span');
      desc.className = 'w5-note';
      desc.textContent = [auth(n.security),metric(n.freq,uiT('МГц')),metric(n.signal,'dBm'),n.bssid].join(' · ');
      option.append(name,desc);
      option.setAttribute('aria-pressed',String(pin === n.bssid && field('ssid').value === n.ssid));
      option.addEventListener('click', () => {
        if (disabled() || option.disabled || !option.isConnected) return;
        field('ssid').value = n.ssid;
        field('security').value = n.security;
        emptySecret();setPin(n.bssid,false);dirty = true;feedback();
        for (const b of container.querySelectorAll('button')) b.setAttribute('aria-pressed', String(b === option));
        sharingCTA();
        if (secure()) field('pass').focus();
      });
      container.append(option);
    }
    if (!items.length && scanResult && !busy(data) && data?.scan_adapter === chosen && !data?.error) {
      const hint = document.createElement('div');
      hint.className = 'w5-note'; hint.textContent = uiT('Сети 5 ГГц не найдены. Можно ввести SSID вручную.');
      container.append(hint);
    }
  }
  function activeLink(link) {
    const ok = !!link && frequency(link.freq) && data.state === 'online';
    show('current', ok);
    field('readings').replaceChildren();
    if (!ok) { text('active-name','');text('link-kind','');return; }
    text('active-name',link.ssid);
    const details=[link.iface,link.bssid];
    if(Number.isSafeInteger(link.route_metric) && link.route_metric>0) {
      details.push(uiT('Метрика маршрута')+' '+link.route_metric);
    }
    const open=Array.isArray(link.shared_lans) ? link.shared_lans.filter(x=>['eth0','eth1','br-sa'].includes(x)) : null;
    if(open?.length)details.push(uiT('Шлюз активен')+' · '+open.join(' + '));
    else if(link.shared===true && !open)details.push(uiT('Шлюз активен'));
    else if(open && data.profile?.mode==='gateway')details.push(uiT('Нет активных портов раздачи'));
    else if(link.shared===false && Number.isSafeInteger(link.route_metric)){
      details.push(uiT('Только для СА'));
    }
    text('link-kind',details.filter(Boolean).join(' · '));
    for (const [label,value] of [[uiT('Адрес DHCP'),link.ip],[uiT('Частота'),metric(link.freq,uiT('МГц'))],
      [uiT('Сигнал'),metric(link.signal,'dBm')],[uiT('Скорость линка'),metric(link.bitrate,uiT('Мбит/с'))],
      [uiT('Задержка TCP'),metric(link.latency_ms,uiT('мс'))]]) {
      const pair=document.createElement('div'),term=document.createElement('dt'),reading=document.createElement('dd');
      term.textContent=label;reading.setAttribute('translate','no');reading.textContent=value || '—';
      pair.append(term,reading);field('readings').append(pair);
    }
  }
  function render() {
    if (!data) { controls();return; }
    const profile=data.profile;
    const available=!!(data.adapters.length || profile || data.active || lockedProfile());
    show('main',available);show('hint',!available);
    if (!available) {
      emptySecret();
      text('install',data.error ? reason(data.error) : uiT('Адаптер отключён'));
      return;
    }
    const selector=field('adapter');
    if (!chosen && profile) chosen=profile.adapter;
    if (!chosen && data.adapters.length===1) chosen=data.adapters[0].id;
    const options = data.adapters.map(a=>[a.id,[a.name,a.iface,a.driver].filter(Boolean).join(' · ')]);
    if (!selected()) options.unshift([chosen,chosen?uiT('Адаптер отключён'):uiT('Выберите адаптер')]);
    const edition=JSON.stringify(options);
    if (edition!==selector.listVersion){
      selector.listVersion=edition;selector.replaceChildren();
      for(const [id,name] of options) {
        const opt=document.createElement('option');opt.setAttribute('translate','no');
        opt.value=id;opt.textContent=name;selector.append(opt);
      }
    }
    selector.value=chosen;
    const identity=JSON.stringify([chosen,profile?.adapter,profile?.ssid,profile?.bssid,profile?.security,profile?.target_ip,profile?.target_port,profile?.mode,profile?.probe_ip,profile?.probe_port,profile?.lan,profile?.lan_cidr,profile?.lans]);
    if (!dirty && identity!==lastProfile) populate();
    lastProfile=identity;
    renderModes();
    field('state').dataset.state=data.state;text('state',uiT(states[data.state]));
    text('device-note',selected()?.issue ? reason(selected().issue) : !selected() ? (chosen ?
         reason('identity') : uiT('Выберите адаптер')) : '');
    const connectionMode=data.profile?.mode||mode();
    const internet=connectionMode!=='master';
    if(internet&&data.state==='checking')text('state',uiT('Проверка Интернета'));
    text('status',data.error==='unreachable'&&internet ? uiT('Порт TCP недоступен') :
      data.error?reason(data.error):'');show('status',!!data.error);
    show('profile',!!profile || lockedProfile());
    if(lockedProfile()){
      text('profile-name',uiT('Профиль недоступен'));
      text('profile-meta','');show('pause',false);show('resume',false);
    }else if(profile){
      text('profile-name',profile.ssid);
      const destination=profile.mode && profile.mode!=='master' ?
        profile.probe_ip+':'+profile.probe_port : profile.target_ip+':'+profile.target_port;
      text('profile-meta',[modeTitle(profile.mode),auth(profile.security),profile.bssid,destination,
        ...configured(profile).map(entry=>entry.iface+' '+entry.cidr)].filter(Boolean).join(' · '));
      show('pause',profile.enabled);show('resume',!profile.enabled);
    }
    activeLink(data.active);networks();controls();
  }

  function statusValid(value) {
    return !!value && value.ok===true && own(states,value.state) &&
      Array.isArray(value.adapters) && value.adapters.every(a=>a&&validId(a.id)) &&
      Array.isArray(value.networks) && (!value.profile||validId(value.profile.adapter));
  }
  function schedule(){
    clearTimeout(timer);
    if (running && visible() && !pending) timer=setTimeout(refresh,busy(data)?1800:12000);
  }
  async function request(body,controller){
    const alarm=setTimeout(()=>controller.abort(),body?18000:8500);
    try {
      const options={method:body?'POST':'GET',signal:controller.signal,credentials:'same-origin',
        mode:'same-origin',cache:'no-store',redirect:'error',referrerPolicy:'no-referrer'};
      if(body) {
        options.headers=withCsrfHeaders({'Content-Type':'application/json'});
        options.body=JSON.stringify(body);
      }
      const response=await fetch('cgi-bin/wifi5.cgi',options);
      const result=await response.json();
      if(!response.ok||result?.ok!==true)throw new Error(own(errors,result?.error)?result.error:'unavailable');
      return result;
    } catch(e) {
      throw new Error(controller.signal.aborted?'timeout':own(errors,e.message)?e.message:'unavailable');
    } finally { clearTimeout(alarm); }
  }
  async function refresh(){
    if(!running||!visible()||pending||polling)return;
    const gen=epoch,ctrl=new AbortController();
    polling=ctrl;clearTimeout(timer);
    try{
      const snapshot=await request(null,ctrl);
      if(gen!==epoch||!visible())return;
      if(!statusValid(snapshot))throw new Error('unavailable');
      data=snapshot;
      if(!busy(data) && field('feedback').dataset.level === 'info') feedback();
      render();
    }catch(e){
      if(gen!==epoch||!visible())return;
      data=null;emptySecret();
      show('main',false);show('hint',true);text('install',reason(e.message));controls();
    }finally{
      if(polling===ctrl)polling=null;
      if(gen===epoch)schedule();
    }
  }
  async function post(body){
    if(disabled()||!running||!visible())return;
    polling?.abort();polling=null;clearTimeout(timer);
    const gen=++epoch,ctrl=new AbortController();
    pending=ctrl;controls();feedback(uiT('Проверка соединения'));
    try{
      await request(body,ctrl);
      if(gen!==epoch||!visible())return;
      if(body.action==='scan')scanResult=true;
      if(['connect','forget','sharing'].includes(body.action)){dirty=false;lastProfile='';}
    }catch(e){
      if(gen===epoch && visible())feedback(reason(e.message),true);
    } finally {
      if(pending===ctrl)pending=null;
      if(gen===epoch){await refresh();if(gen===epoch && !busy(data) && field('feedback').dataset.level !== 'error') feedback();}
    }
  }
  function validate() {
    const ssid=field('ssid').value,security=field('security').value;
    const ipKey=mode()==='master'?'ip':'probe-ip',portKey=mode()==='master'?'port':'probe-port';
    const ip=field(ipKey).value.trim(),port=field(portKey).value.trim();
    if(!secure())return ['pass',reason('https_required')];
    if(!selected()||selected().issue)return ['adapter',reason('identity')];
    if(!ssidOk(ssid))return ['ssid',uiT('Имя сети должно занимать от 1 до 32 байт UTF-8.')];
    if(!supported(security))return ['security',reason('unsupported')];
    if(!liveChange()&&!passOk(field('pass').value))return ['pass',uiT('Введите от 8 до 63 печатных символов ASCII.')];
    if(mode()==='master'&&!ipv4(ip))return [ipKey,uiT('Введите частный IPv4 мастера в подсети Wi‑Fi.')];
    if(mode()!=='master'&&!publicIP(ip))return [ipKey,uiT('Введите публичный IPv4 для проверки Интернета.')];
    if(!validPort(port))return [portKey,uiT('Допустимый порт TCP от 1 до 65535.')];
    if(mode()==='gateway'&&!gatewayOK())return ['lan',uiT('Выберите выделенный порт для сети клиентов.')];
    return null;
  }

  field('form').addEventListener('submit',e=>{
    e.preventDefault();
    if(disabled()||!visible())return;
    const invalid=validate();
    if(invalid){feedback(invalid[1],true);field(invalid[0]).focus();return;}
    const kind=mode();
    if(liveChange()){
      const body={action:'sharing',mode:kind};
      if(kind==='gateway'){
        const rows=selection();
        if(!gatewayOK())return;
        body.lans=rows.map(({iface,cidr})=>({iface,cidr}));
        body.confirm_gateway=true;
      }else if(data.profile.mode!=='gateway')return;
      post(body);
      return;
    }
    const body={action:'connect',adapter:chosen,ssid:field('ssid').value,mode:kind,
      security:field('security').value,bssid:field('lock').checked?pin:''};
    if(kind==='master'){
      body.target_ip=field('ip').value.trim();body.target_port=Number(field('port').value);
    }else{
      body.probe_ip=field('probe-ip').value.trim();body.probe_port=Number(field('probe-port').value);
    }
    if(kind==='gateway'){
      const downstream=selection();
      if(!gatewayOK())return;
      if(downstream.length===1){
        body.lan=downstream[0].iface;body.lan_cidr=downstream[0].cidr;
      }else{
        body.lans=downstream.map(({iface,cidr})=>({iface,cidr}));
      }
      body.confirm_gateway=true;
    }
    body.passphrase=field('pass').value;
    emptySecret();post(body);
  });
  field('form').addEventListener('input',e=>{
    dirty=true;feedback();
    if([field('ssid'),field('security')].includes(e.target)){
      setPin('',false);emptySecret();
      for(const b of field('networks').querySelectorAll('button'))b.setAttribute('aria-pressed','false');
    }
    sharingCTA();
  });
  field('mode').addEventListener('change',()=>{dirty=true;renderModes();controls();feedback();});
  field('lan').addEventListener('change',()=>{
    requested.clear();
    const row=lans().find(item=>item.iface===field('lan').value);
    if(row)requested.set(row.iface,row);
    dirty=true;showLan();controls();feedback();
  });
  window.addEventListener('sa02m-ethernet-mode',()=>{if(data){renderModes();controls();}});
  field('adapter').addEventListener('change',()=>{
    chosen=field('adapter').value;scanResult=false;populate();render();
  });
  field('scan').addEventListener('click',()=>{
    if(selected()&&!selected().issue)post({action:'scan',adapter:chosen});
  });
  for (const op of ['pause','resume','forget'])field(op).addEventListener('click',()=>{
    if(disabled() || (!data.profile && !(op==='forget'&&lockedProfile())))return;
    if(op==='forget'&&!window.confirm(uiT('Удалить сохранённый профиль Wi‑Fi?')))return;
    emptySecret();post({action:op});
  });
  field('refresh').addEventListener('click',refresh);
  field('retry').addEventListener('click',refresh);
  field('reset').addEventListener('click',()=>{populate();field('networks').listVersion=null;render();});

  function lifecycle(){
    const active=visible();
    if(active===running)return;
    running=active;epoch++;clearTimeout(timer);
    if(active){refresh();return;}
    polling?.abort();pending?.abort();polling=pending=null;
    emptySecret();data=null;controls();show('main',false);show('hint',true);
  }
  new MutationObserver(lifecycle).observe(pane,{attributes:true,attributeFilter:['class']});
  document.addEventListener('visibilitychange',lifecycle);
  window.addEventListener('pagehide',()=>{emptySecret();});
  window.refreshWifi5I18n=render;
  lifecycle();
})();
