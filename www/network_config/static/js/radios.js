'use strict';
/* One authenticated poll supplies every radio and the Home picker. */
window.saRadioPanel = function ({send,explain,fields,format,node,put,badge,states,action}) {
  const pane = document.getElementById('tab-zigbee');
  const el = key => document.getElementById('rf-' + key);
  const nav = document.querySelector('#nav-zigbee .nav-label');
  const dialog = el('dialog');
  const names = {zigbee:'Zigbee', zwave:'Z-Wave', ble:'Bluetooth LE', thread:'Thread', matter:'Matter', mesh:'Bluetooth Mesh', usb:'USB'};
  const modes = {scan:'Поиск устройств', include:'Ожидаем добавления', exclude:'Ожидаем исключения'};
  const results = {included:'Устройство добавлено',excluded:'Устройство исключено',done:'Опрос завершён',
    cancelled:'Операция остановлена',timeout:'Время ожидания истекло',failed:'Операция не подтверждена',
    secure:'Для этого устройства нужен стек с поддержкой S0/S2.'};
  const labels = {start:'Запустить',stop:'Остановить',cancel:'Завершить',scan:'Начать поиск',
    create:'Создать сеть Mesh', include:'Добавить без S0/S2',exclude:'Исключить',attach:'Подключить к сети',detach:'Отключить от сети',
    refresh:'Проверить сеть',save:'Сохранить датчик',remove:'Забыть датчик',rename:'Переименовать',
    read:'Опросить',home:'В Умный дом',on:'Включить',off:'Выключить',brightness:'Яркость, %'};
  const prompts = {
    matter:'Подключить устройства, разрешённые в локальном профиле Matter?',
    s2:'Подключиться к проверенному Z-Wave JS? Сопряжение и ввод PIN остаются в Z-Wave JS UI.',
    mesh:'Использовать выделенный HCI в службе Bluetooth Mesh?',
    create:'Создать локальную сеть Bluetooth Mesh? Сохраните резервную копию перед сменой контроллера.',
    include:'Только для устройств без защиты S0/S2. Для защищённых узлов используйте совместимый стек.',
    exclude:'Исключение может затронуть устройство из другой сети. Активируйте только выбранный прибор.',
    attach:'Использовать существующие настройки сети Thread на адаптере?',
    detach:'Связь по Thread будет прервана. Настройки сети сохранятся.',
    remove:'СА прекратит наблюдение за этим датчиком. Привязки в сценариях сохранены.',
    zwave:'Подтвердите модель и частотный регион. Для России нужен настроенный профиль RU. Заводской EU не равен RU.',
    thread:'Проверьте роль прошивки OpenThread и выбранный интерфейс.',
    ble:'Разрешить работу BlueZ с этим адаптером? Радио может быть включено.',
    zigbee:'Подтвердите, что выбрана прошивка координатора Zigbee NCP.'
  };
  const hints = {
    matter:'В Дом можно добавить только допущенные конечные точки. Поиск не открывает доступ к управлению.',
    s2:'Используются защищённые каналы S2. Добавляйте и исключайте устройства в Z-Wave JS UI.',
    mesh:'Для поиска PB-ADV необходим выделенный HCI и локальная служба Mesh.',
    ble:'Поиск длится одну минуту. Для Дома сохраните нужные датчики.',
    thread:'Поиск показывает соседей и сети Thread. Подключение использует уже заданные параметры сети.',
    zwave:'Опрос обновляет известные узлы. Для нового прибора откройте приём и включите режим добавления на нём.'
  };
  const menu = el('switch'), select = el('adapter'), cards = el('cards');
  const own = (map,k) => Object.prototype.hasOwnProperty.call(map,k);
  let current = '', snapshot, enabled, bad, protocol, adapter, pending, language = '';
  let tick, end = 0;
  const cache = new Map();
  function label(multi) {
    put(nav, multi ? uiT('Радиомодули') : 'Zigbee');
    put(el('title'), uiT(multi ? 'Радиомодули' : 'Сеть Zigbee'));
  }
  function clear() {
    cache.clear();
    cards.replaceChildren();
    el('query').value = '';
    select.replaceChildren();
    delete select.dataset.signature;
    delete el('filter').dataset.signature;
    if (dialog.open) dialog.close();
    clearInterval(tick);
  }
  function reset() {
    clear();
    snapshot = protocol = adapter = pending = null;
    current = '';
    menu.hidden = el('panel').hidden = true;
    pane.classList.remove('rf-other');
    enabled = false;
  }
  function layout(list) {
    cards.classList.toggle('rf-compact', list);
    el('grid').setAttribute('aria-pressed', String(!list));
    el('rows').setAttribute('aria-pressed', String(list));
    try { localStorage.setItem('sa02m.radio.view',list?'rows':'grid'); } catch {}
  }
  try { layout(localStorage.getItem('sa02m.radio.view') === 'rows'); } catch {}
  el('grid').onclick = () => layout(false);
  el('rows').onclick = () => layout(true);

  function selectOptions(target, pairs) {
    const signature = JSON.stringify(pairs);
    if (target.dataset.signature === signature) return;
    const last = target.value;
    target.replaceChildren();
    for (const [key, value] of pairs) target.add(new Option(value,key));
    if (pairs.some(p => p[0] === last)) target.value = last;
    target.dataset.signature = signature;
  }
  function switchTo(key) {
    if (current !== key) {
      clear();
      current = key;
    }
    pane.classList.toggle('rf-other',key !== 'zigbee');
    el('panel').hidden = key === 'zigbee';
    for (const btn of menu.children) btn.setAttribute('aria-pressed', String(btn.dataset.radio === key));
    if(key!=='thread') window.saThreadProfile?.(null);
    if (key !== 'zigbee') paint();
    else el('results').hidden = true;
  }
  const meterTags = ['voltage', 'electrical_power', 'energy'];
  const alarmTags = ['leak', 'smoke'];
  const any = (device, keys) => keys.some(tag => device.controls?.includes(tag));
  function matterLamp(device) {
    // A missing type is the original admitted snapshot. An explicit unknown
    // type cannot turn a meter, lock or outlet into a controllable light.
    return device.controls?.includes('power') && (!own(device,'device_type') ||
      [0x0100,0x0101,0x010c,0x010d].includes(device.device_type));
  }
  function matterAction(device,tag) {
    return !!device && matterLamp(device) && device.controls.includes(tag) &&
      (tag === 'power' || (tag === 'brightness' && device.device_type !== 0x0100));
  }
  function matterType(d) {
    if (matterLamp(d)) return matterAction(d,'brightness') ? 'Свет с регулировкой яркости' : 'Освещение';
    if (d.controls?.includes('smoke')) return 'Датчик дыма';
    if (d.controls?.includes('leak')) return 'Датчик протечки воды';
    if (d.controls?.includes('energy')) return 'Счётчик электроэнергии';
    if (any(d,meterTags)) return 'Электрические измерения';
    if (d.controls?.includes('contact')) return 'Датчик открытия';
    if (d.controls?.includes('occupancy')) return 'Датчик движения';
    if (any(d,['temperature','humidity','pressure'])) return 'Климат-датчик';
    return 'Только чтение';
  }
  function showMatter(online) {
    const section=el('matter'), stats=el('matter-metrics');
    section.hidden=current !== 'matter';
    stats.hidden=section.hidden || !online || bad;
    if (stats.hidden) {stats.replaceChildren();return;}
    const devices=protocol.devices;
    const metrics=[
      ['Узлы',new Set(devices.filter(d=>d.node != null).map(d=>String(d.node))).size],
      ['На связи',devices.filter(d=>d.online).length+' / '+devices.length],
      ['Управление светом',devices.filter(matterLamp).length],
      ['Назначено в профиле',Number.isSafeInteger(protocol.configured_endpoints)?protocol.configured_endpoints:'—']
    ];
    const signature=JSON.stringify([language,metrics]);
    if (stats.children.length && stats.dataset.signature === signature) return;
    stats.dataset.signature=signature;
    stats.replaceChildren();
    for(const [name,value] of metrics){
      const pair=node('div');
      pair.append(node('dt',null,uiT(name)),node('dd',null,value));
      stats.append(pair);
    }
  }
  function filter() {
    const query = el('query').value.toLowerCase().trim();
    const type = el('filter').value;
    let count = 0;
    for (const item of cache.values()) {
      const d = item.device;
      const keep = ({
        all:true, saved:d.saved, new:!d.saved, signal:d.online, offline:!d.online,
        light:matterLamp(d), meter:any(d,meterTags), alarm:any(d,alarmTags), sensor:!matterLamp(d),
        network:d.id.startsWith('th_p_'), neighbor:d.id.startsWith('th_n_'),
        low:d.battery_low || (Number.isFinite(d.values?.battery) && d.values.battery <= 20)
      })[type];
      item.element.hidden = !keep || !item.search.includes(query);
      if (!item.element.hidden) count++;
    }
    put(el('count'),uiT(current === 'thread'?'Сети и соседи':'Устройства')+' · '+
      (count === cache.size ? String(count) : count + ' / ' + cache.size));
    el('empty').hidden = count > 0;
    put(el('empty'),uiT(cache.size ? 'Совпадений нет.' : protocol.mode ? 'Поиск…' :
      current === 'matter' ? 'Нет доступных конечных точек. Проверьте назначения на сервере и обновите сеть.' :
      current === 'zwave' ? 'Нет узлов. Добавьте первое устройство.' : 'Здесь появятся результаты поиска.'));
  }
  el('query').oninput = filter;
  el('filter').onchange = filter;
  function entry(device) {
    const host = node('article','widget rf-device');
    host.dataset.id = device.id;
    const head = node('div','zb-row');
    const title = node('h4','zb-grow',device.name || device.model || device.id);
    title.setAttribute('translate','no');
    const status = node('span');
    const off = bad || !device.online;
    const managed = current === 'matter' || current === 'zwave';
    const security = protocol.backend === 'zwave-js' ? 'Требуется проверка S2' : 'Требуется S0/S2';
    const state = bad ? 'Нет данных' : device.secure ? security : off ? 'Нет связи'
      : device.saved ? 'Сохранено' : 'В сети';
    badge(status, state, off ? 'unk' : 'ok');
    head.append(title,status);
    const matter=current === 'matter';
    const writable=!matter || matterLamp(device);
    const data = [matter && uiT(matterType(device)),device.manufacturer, device.model, device.node && 'Node '+device.node, device.endpoint && 'EP '+device.endpoint,
      device.security, device.address,
      device.details,device.uuid, device.channel && uiT('Канал')+' '+device.channel,
      Number.isFinite(device.rssi) ? device.rssi+' dBm' : null].filter(Boolean).join(' · ');
    const meta = node('p','zb-note mono rf-meta',data);
    meta.setAttribute('translate','no');
    host.append(head,meta);
    const stats = node('dl','zb-values');
    for (const tag of device.controls || []) {
      if (!own(fields,tag) || (matter && ['power','brightness'].includes(tag) && !matterAction(device,tag))) continue;
      const field = node('div');
      const value = matter && off ? undefined : device.values?.[tag];
      const alarm = matter && alarmTags.includes(tag) && value === 1;
      field.append(node('dt',null,uiT(fields[tag][0])),
        node('dd',alarm ? 'badge badge-warn' : null,format(tag,value)));
      stats.appendChild(field);
    }
    if (stats.children.length) host.appendChild(stats);
    const note = device.secure && protocol.backend === 'zwave-js'
      ? 'Проверьте класс безопасности узла и канала в Z-Wave JS UI.' : device.secure ? results.secure : device.kind === 'encrypted' ?
      'Зашифрованный датчик. Значения недоступны.' : device.battery_low ? 'Низкий заряд' :
      String(device.kind || '').startsWith('mesh-') ? 'Обнаружена служба Mesh. Требуется отдельная настройка сети.' :
      current === 'ble' && !device.saved && !device.can_save ? 'Только обнаружение' : '';
    if (note) host.appendChild(node('p','zb-note',uiT(note)));
    if (matter && !writable) {
      const warning = any(device,alarmTags) ? 'Только наблюдение. Не заменяет штатную систему сигнализации.' :
        any(device,meterTags) ? 'Измерения доступны только для чтения. Переключение нагрузки отключено.' :
        'Только чтение';
      host.appendChild(node('p','zb-note',uiT(warning)));
    }
    if (device.last_seen) host.appendChild(node('p','zb-note',uiT('Последняя связь')+' · '+
      new Date(device.last_seen*1000).toLocaleString(document.documentElement.lang)));
    const tools = node('div','zb-row zb-left rf-actions');
    const button = (key, primary, blocked) => {
      const btn = action(tools,key,labels[key],primary?'btn-primary':'');
      btn.disabled = !!blocked || !enabled;
    };
    if (current === 'ble' && !device.saved && device.can_save) button('save',true);
    if (managed && writable && !device.secure && device.controls.includes('power')) {
      button(device.values?.power ? 'off' : 'on',true,off || protocol.mode || (matter && ![0,1].includes(device.values?.power)));
    }
    if (managed && !device.secure && device.controls.includes('brightness') && (!matter || matterAction(device,'brightness'))) {
      button('brightness',false,off || protocol.mode || (matter && !Number.isFinite(device.values?.brightness)));
    }
    if ((managed && !device.secure) || device.can_read) button('read',false,
      managed && !!protocol.mode);
    if ((managed && !device.secure || device.saved) && stats.children.length) button('home');
    if (managed || device.saved) button('rename');
    if (current === 'ble' && device.saved) button('remove');
    if (tools.children.length) host.appendChild(tools);
    else host.classList.add('rf-readonly');
    return {element:host,device,search:[device.name,data,device.id].join(' ').toLowerCase()};
  }
  function showInventory() {
    const choices = {all:'Все устройства',signal:'В сети',offline:'Нет связи',low:'Низкий заряд'};
    if (current === 'ble') Object.assign(choices,{saved:'Сохранённые',new:'Найденные'});
    if (current === 'matter') Object.assign(choices,{light:'Освещение',meter:'Электрические измерения',
      alarm:'Дым и протечки',sensor:'Только чтение'});
    const filters = current === 'thread' ? {all:'Все',network:'Сети',neighbor:'Соседи'} : choices;
    selectOptions(el('filter'),Object.entries(filters).map(([k,v])=>[k,uiT(v)]));
    const ids = new Set();
    for (const d of protocol.devices) {
      ids.add(d.id);
      const old = cache.get(d.id);
      // Ignore timestamp-only revisions for stable focus while reports arrive.
      const sig = JSON.stringify([{...d,observed:null,last_seen:Math.floor(d.last_seen/10)},enabled,bad,protocol.mode,language]);
      if (old && old.sig === sig) continue;
      const focused = old && old.element.contains(document.activeElement) && document.activeElement.dataset.action;
      const item = entry(d);
      item.sig = sig;
      if (old) old.element.replaceWith(item.element);
      else cards.appendChild(item.element);
      cache.set(d.id,item);
      if (focused) item.element.querySelector('[data-action="'+focused+'"]')?.focus({preventScroll:true});
    }
    for (const [id,item] of cache) if (!ids.has(id)) {
      item.element.remove();
      cache.delete(id);
    }
    filter();
  }
  function countdown() {
    const remaining = Math.max(0,Math.ceil((end-Date.now())/1000));
    el('progress').value = remaining;
    put(el('tip'),uiT(modes[protocol.mode])+' · '+remaining+' '+uiT('сек.'));
    if (!remaining) clearInterval(tick);
  }
  function paint() {
    const all = snapshot.radios.filter(a => a.protocol === current);
    protocol = snapshot.protocols?.[current] || {state:'idle',devices:[]};
    selectOptions(select, all.map(a => [a.id,[a.name,a.port || a.id.slice(-6),a.stack].join(' · ')]));
    if (protocol.selected) select.value = protocol.selected;
    adapter = all.find(a => a.id === (protocol.selected || select.value));
    select.hidden = all.length <= 1;
    select.disabled = !enabled || !!protocol.selected;
    put(el('model'),adapter?.name || names[current]);
    put(el('port'),adapter ? [adapter.port,adapter.driver,adapter.stack,adapter.id].filter(Boolean).join(' · ') : '');
    const online = protocol.state === 'online';
    badge(el('state'), bad ? 'Нет данных' : states[protocol.state] || 'Нет данных',
      bad ? 'unk' : online ? 'ok' : protocol.error ? 'warn' : 'unk');
    if(current==='thread')window.saThreadProfile?.(adapter,snapshot,enabled&&!bad);
    const issue = adapter?.issue || protocol.error;
    showMatter(online);
    const s2 = adapter?.backend === 'zwave-js' || protocol.backend === 'zwave-js';
    const hint = protocol.result && own(results,protocol.result) ? results[protocol.result] : hints[s2?'s2':current];
    put(el('info'), protocol.info || (s2 ? 'Z-Wave JS · S2' : ''));
    const found = current === 'matter' && online && !bad ? (protocol.discovered || []) : [];
    el('results').hidden = !found.length;
    const resultList = el('discovered');
    const fingerprint = JSON.stringify(found);
    if (fingerprint !== resultList.dataset.signature) {
      resultList.replaceChildren();
      for (const row of found) {
        const item = node('li',null,[row.name,row.manufacturer,row.model].filter(Boolean).join(' · '));
        item.setAttribute('translate','no');
        resultList.appendChild(item);
      }
      resultList.dataset.signature = fingerprint;
    }
    const alternative = current === 'matter' && ['identity','mismatch','denied'].includes(issue)
      ? 'Проверьте идентификатор сети Matter, список разрешённых узлов и права доступа к серверу.'
      : current === 'matter' && issue === 'unsupported' ? 'Проверьте совместимость версии Matter Server.'
      : current === 'matter' && ['connection','dependencies','offline'].includes(issue)
      ? 'Проверьте Matter Server и доступность локального сокета.'
      : s2 && ['connection','dependencies','offline'].includes(issue)
        ? 'Проверьте Z-Wave JS и профиль контроллера. Прямое управление портом отключено.'
      : current === 'mesh' && issue === 'dependencies'
      ? 'Нет совместимой выделенной службы Mesh. Проверьте ядро и настройки HCI.'
      : current === 'thread' && issue === 'dependencies'
        ? 'Для RCP требуется локальный OTBR с привязкой к выбранному порту.'
        : current === 'ble' && issue === 'dependencies' ? 'Проверьте установку BlueZ и состояние bluetoothd.' : '';
    put(el('tip'), alternative ? uiT(alternative) : issue ? explain(issue) : uiT(hint || ''));
    const controls = el('controls');
    const keys = [];
    if (protocol.selected) keys.push('stop');
    if (adapter && !adapter.issue && (!protocol.selected || protocol.state === 'error')) keys.push('start');
    if (online && protocol.mode && current !== 'thread') keys.push('cancel');
    if (online && !protocol.mode) {
      keys.unshift(current === 'mesh' && !protocol.created ? 'create' : 'scan');
      if (current === 'matter') keys.push('refresh');
      if (current === 'zwave' && !s2) {
        if (protocol.can_include) keys.push('include');
        if (protocol.can_exclude) keys.push('exclude');
      }
      if (current === 'thread') keys.push('refresh','attach','detach');
    }
    const signature = keys.join('/')+language+current;
    if (controls.dataset.signature !== signature) {
      controls.replaceChildren();
      for (const key of keys) action(controls,key,current === 'zwave' && key === 'scan' ?
        'Опросить сеть' : labels[key], ['start','scan'].includes(key) ? 'btn-primary' : '');
      controls.dataset.signature = signature;
    }
    for (const btn of controls.children) btn.disabled = !enabled;
    clearInterval(tick);
    el('progress').hidden = bad || !protocol.mode;
    if (!el('progress').hidden) {
      el('progress').max = current === 'matter' ? 30 :
        protocol.mode === 'scan' && current === 'zwave' ? 120 : current === 'thread'?10:60;
      end = Date.now()+1000*protocol.seconds;
      countdown();
      tick = setInterval(countdown,1000);
    }
    el('inventory').hidden = !online;
    if (online) showInventory();
    else { cache.clear(); cards.replaceChildren(); }
  }
  select.onchange = paint;
  function render(data, allowed, failed) {
    snapshot = data;
    enabled = allowed;
    bad = failed;
    language = document.documentElement.lang;
    const radio = data.radios || [];
    const present = new Set(radio.map(a=>a.protocol));
    if (data.adapters.length) present.add('zigbee');
    const keys = ['zwave','matter','ble','mesh','thread','zigbee','usb'].filter(key=>present.has(key));
    label(!!radio.length);
    menu.hidden = keys.length < 2;
    if (menu.dataset.signature !== keys.join('/')) {
      menu.replaceChildren();
      for (const key of keys) {
        const btn = node('button',null,names[key]);
        btn.type = 'button';
        btn.dataset.radio = key;
        btn.onclick = () => switchTo(key);
        menu.appendChild(btn);
      }
      menu.dataset.signature = keys.join('/');
    }
    if (pending && (!enabled || ![...radio,...data.adapters].some(a => a.id === pending.adapter &&
        a.generation === pending.generation && a.backend === pending.backend && (!a.issue || pending.action === 'stop')) ||
        (pending.id && !data.protocols?.[current]?.devices.some(d => d.id === pending.id)))) dialog.close();
    if(pending?.protocol==='matter' && pending.action==='brightness'){
      const owner=data.protocols?.matter;
      const item=owner?.devices?.find(d=>d.id===pending.id);
      if(owner?.state!=='online'||owner.mode||!item?.online||!matterAction(item,'brightness')||
         !Number.isFinite(item.values?.brightness)) dialog.close();
    }
    switchTo(present.has(current) ? current : keys[0] || 'zigbee');
  }
  function confirm(actionName, target, d) {
    const text = actionName === 'start' ? prompts[target.backend === 'zwave-js' ? 's2' : target.protocol] : prompts[actionName];
    pending = {action:actionName,adapter:target.id,generation:target.generation,backend:target.backend,protocol:target.protocol,id:d?.id};
    put(el('question'),uiT(labels[actionName]) + ' · ' + names[target.protocol]);
    put(el('context'),[d?.name || target.name, target.port, text && uiT(text)].filter(Boolean).join(' · '));
    const input = el('input');
    input.hidden = input.disabled = !['rename','brightness'].includes(actionName);
    input.type = actionName === 'brightness' ? 'number' : 'text';
    input.min = target.protocol === 'matter' ? 1 : 0;
    input.max = 100;
    input.maxLength = 64;
    input.value = actionName === 'rename' ? d.name : actionName === 'brightness' ? d.values.brightness : '';
    dialog.showModal();
    if (!input.hidden) input.select();
  }
  el('cancel').onclick = () => dialog.close();
  dialog.onclose = () => { pending = null; };
  el('form').onsubmit = event => {
    event.preventDefault();
    if (!pending || !enabled || !dialog.open) return;
    const {action,adapter,protocol,id} = pending;
    const cmd = {action,adapter};
    if (protocol !== 'zigbee') cmd.protocol = protocol;
    if (action === 'start') {
      cmd.generation = pending.generation;
      if (protocol === 'zwave' && pending.backend) cmd.backend = pending.backend;
    }
    if (id) cmd.id = id;
    if (action === 'brightness') Object.assign(cmd,{action:'set',control:'brightness',value:el('input').valueAsNumber});
    if (action === 'rename') cmd.name = el('input').value.trim();
    if (['start','create','include','exclude','attach','detach'].includes(action)) cmd.confirmed = true;
    dialog.close();
    send(cmd);
  };
  el('panel').onclick = async event => {
    const btn = event.target.closest('button[data-action]');
    if (!btn || btn.disabled || !enabled) return;
    const key = btn.dataset.action;
    const d = cache.get(btn.closest('article')?.dataset.id)?.device;
    const uid = protocol.selected || adapter?.id;
    if (!uid) return;
    if (key === 'home') {
      systemSelectSub('home');
      try { await window.sa02mZigbeeHome.open(d.id); }
      catch { toast(uiT('Не удалось загрузить каналы. Обновите список устройств.'),'error'); }
      return;
    }
    if (['start','create','include','exclude','attach','detach','rename','remove','brightness'].includes(key)) {
      confirm(key,adapter,d);
      return;
    }
    const cmd = {action:key, protocol:current, adapter:uid};
    if (d) cmd.id = d.id;
    if (key === 'on' || key === 'off') Object.assign(cmd,{action:'set',control:'power',value:key === 'on'?1:0});
    send(cmd);
  };
  return {render,reset,label,confirmZigbee:a=>confirm('start',a),
    language:()=>{ cache.clear();cards.replaceChildren(); }, scanning:()=>!!protocol?.mode};
};
