/* Local Zigbee network. No inventory or names requested outside the open tab. */
(function () {
  'use strict';
  const nav = document.getElementById('nav-zigbee');
  const pane = document.getElementById('tab-zigbee');
  if (!nav || !pane) return;
  const el = key => pane.querySelector('#zb-' + key);
  const dialog = el('dialog');
  const list = el('list');
  const cards = new Map();
  let active = false, busy = false, stale = true, failed = false, data, edit;
  let timer, countdown, deadline, request, delayedLink = false;
  const states = { idle:'Остановлен', online:'В сети', starting:'Запуск…', error:'Ошибка', missing:'Нет адаптера' };
  const problems = {
    verify_station:'Сначала подтвердите Z-Station на вкладке Z-Wave.',
    hci_uart:'Для BLE нужна прошивка HCI и подключённый к Linux интерфейс HCI UART.',
    dfu:'Активен загрузчик Nordic DFU. Для работы выберите прошивку и перезапустите адаптер.',
    firmware:'Роль прошивки не распознана. Обмен с портом заблокирован.',
    confirm:'Требуется подтверждение операции.',
    failed:'Операция не подтверждена. Проверьте устройство и повторите чтение.',
    driver:'Для адаптера нужен драйвер USB. Установите его на сервере.',
    identity:'У адаптера нет уникального номера. Проверьте подключение.',
    ambiguous:'Не удалось различить адаптеры. Оставьте подключённым один.',
    busy:'Порт или координатор занят. Повторите после освобождения.',
    dependencies:'На сервере отсутствуют компоненты Zigbee.',
    not_formed:'На координаторе нет сети. Создайте сеть для первого подключения.',
    connection:'Координатор не отвечает. Проверьте USB и прошивку Zigbee NCP.',
    mismatch:'Сохранённая сеть не совпадает. Подключите исходный координатор.',
    timeout:'Нет ответа. Обновите данные перед повтором команды.',
    denied:'Запись запрещена. Проверьте права доступа.',
    unsupported:'Устройство не поддерживает эту функцию.',
    unavailable:'Служба Zigbee недоступна. Проверьте её на сервере.',
    invalid:'Проверьте параметры и обновите данные.',
    offline:'Нет связи с устройством. Разбудите его и повторите.',
    unauthorized:'Сеанс истёк. Войдите заново.',
    csrf:'Проверка сессии не пройдена. Обновите страницу.'
  };
  const fields = {
    power:['Питание', '', 'Выключено','Включено'], brightness:['Яркость','%'], color_temp:['Цветовая температура','миред'],
    temperature:['Температура','°C'], humidity:['Влажность','%'], illuminance:['Освещённость','лк'],
    pressure:['Давление','кПа'], occupancy:['Движение','','Нет','Есть'], contact:['Контакт','','Закрыто','Открыто'],
    leak:['Протечка','','Нет','Тревога'], smoke:['Дым','','Нет','Тревога'], battery:['Заряд батареи','%'],
    linkquality:['Качество связи','LQI'], electrical_power:['Мощность','Вт'], voltage:['Напряжение','В'],
    energy:['Электроэнергия','кВт·ч']
  };

  function node(tag, kind, value) {
    const item = document.createElement(tag);
    if (kind) item.className = kind;
    if (value != null) item.textContent = value;
    return item;
  }
  function put(target, value) {
    if (target.textContent !== value) target.textContent = value;
  }
  function message(value) {
    put(el('message'), value);
    el('message').hidden = !value;
  }
  function explain(key) {
    return uiT(Object.prototype.hasOwnProperty.call(problems, key)
      ? problems[key] : 'Не удалось выполнить команду. Обновите данные.');
  }
  function badge(target, text, style) {
    put(target, uiT(text));
    target.className = 'badge badge-' + style;
  }
  function action(parent, key, label, kind) {
    const btn = node('button', 'btn ' + (kind || ''), uiT(label));
    btn.type = 'button';
    btn.dataset.action = key;
    parent.appendChild(btn);
    return btn;
  }
  function format(key, value) {
    if (typeof value === 'boolean') value = Number(value);
    if (!Number.isFinite(value)) return '—';
    const field = fields[key];
    if (field.length === 4) return value === 0 || value === 1 ? uiT(field[value + 2]) : '—';
    return value.toLocaleString(document.documentElement.lang) + ' ' + uiT(field[1]);
  }
  const shapes = {
    lamp:'M9 17h6m-5 4h4M8 14a7 7 0 1 1 8 0l-1 2H9Z',
    relay:'M8 6a6 6 0 1 0 0 12h8a6 6 0 1 0 0-12ZM8 10a2 2 0 1 0 0 4 2 2 0 1 0 0-4',
    climate:'M9 13V5a3 3 0 0 1 6 0v8a5 5 0 1 1-6 0ZM12 8v10m5-12h3m-3 4h2',
    door:'M4 21V4h12v17M3 21h18M8 4v17m5-9h-1',
    drop:'M12 2C9 7 5 10 5 15a7 7 0 0 0 14 0c0-5-4-8-7-13ZM9 15a3 3 0 0 0 3 3',
    sensor:'M12 10a2 2 0 1 1 0 4 2 2 0 1 1 0-4m-5-3a7 7 0 0 0 0 10m10-10a7 7 0 0 1 0 10M4 4a11 11 0 0 0 0 16M20 4a11 11 0 0 1 0 16'
  };
  function glyph(dev) {
    const has = key => dev.controls.includes(key);
    const kind = has('brightness') ? 'lamp' : has('power') ? 'relay'
      : has('leak') ? 'drop' : has('contact') ? 'door' : has('temperature') ? 'climate' : 'sensor';
    const ns = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('class','zb-symbol zb-kind zb-' + kind);
    svg.setAttribute('aria-hidden','true');
    svg.setAttribute('viewBox','0 0 24 24');
    const mark = document.createElementNS(ns,'path');
    mark.setAttribute('d',shapes[kind]);
    svg.appendChild(mark);
    return svg;
  }
  function changeView(compact) {
    list.classList.toggle('zb-compact', compact);
    el('grid').setAttribute('aria-pressed',String(!compact));
    el('rows').setAttribute('aria-pressed',String(compact));
    try { localStorage.setItem('sa02m.zigbee.layout', compact ? 'rows' : 'grid'); } catch {}
  }
  function category(dev, key) {
    switch (key) {
      case 'new': return (data.added || []).includes(dev.ieee);
      case 'online': return dev.online;
      case 'offline': return !dev.online;
      case 'battery': return Number.isFinite(dev.values.battery) && dev.values.battery <= 20;
      case 'sensors': return !dev.controls.includes('power');
      case 'lights': return dev.controls.includes('power');
      default: return true;
    }
  }
  function sortDevices() {
    const key = el('sort').value;
    const items = [...data.devices];
    if (key === 'name') items.sort((a,b) => a.name.localeCompare(b.name,document.documentElement.lang,{numeric:true}));
    if (key === 'last') items.sort((a,b) => b.last_seen-a.last_seen);
    if (key === 'charge') items.sort((a,b) => (a.values.battery ?? 101)-(b.values.battery ?? 101));
    let previous = null;
    for (const dev of items) {
      const card = cards.get(dev.id).card;
      const next = previous ? previous.nextElementSibling : list.firstElementChild;
      if (card !== next) list.insertBefore(card, next);
      previous = card;
    }
  }
  function createCard(dev) {
    const card = node('article','widget zb-device');
    card.dataset.id = dev.id;
    const header = node('div','zb-row zb-card-head');
    const title = node('h4','zb-grow');
    title.setAttribute('translate','no');
    const status = node('span');
    const fresh = node('span','badge badge-ok',uiT('Новое'));
    header.append(glyph(dev), title, fresh, status);
    const model = node('p','zb-note mono');
    model.setAttribute('translate','no');
    const values = node('dl','zb-values');
    const readings = new Map();
    const commands = node('div','zb-row zb-left zb-commands');
    for (const key of dev.controls) {
      if (!Object.prototype.hasOwnProperty.call(fields, key)) continue;
      const pair = node('div');
      pair.dataset.channel = key;
      const value = node('dd');
      pair.append(node('dt',null,uiT(fields[key][0])),value);
      readings.set(key, value);
      values.appendChild(pair);
    }
    if (dev.controls.includes('power')) {
      action(commands,'on','Включить','btn-primary');
      action(commands,'off','Выключить');
    }
    for (const key of ['brightness','color_temp']) {
      if (dev.controls.includes(key)) action(commands,key,fields[key][0]);
    }
    const seen = node('p','zb-note');
    const tools = node('div','zb-row zb-left zb-tools');
    if (dev.controls.some(k => readings.has(k) && !['linkquality','color_temp'].includes(k))) {
      action(tools,'home','В Умный дом');
    }
    if (dev.controls.some(k => k !== 'linkquality')) action(tools,'read','Опросить');
    if (dev.identify) action(tools,'identify','Найти по сигналу');
    const manage = node('details','zb-manage');
    manage.appendChild(node('summary',null,uiT('Настройки')));
    const passport = node('dl','zb-passport');
    const buttons = node('div','zb-row zb-left');
    if (dev.controls.some(k => k !== 'linkquality')) action(buttons,'configure','Настроить отчёты');
    action(buttons,'rename','Переименовать');
    action(buttons,'remove','Удалить','btn-danger');
    manage.append(passport,buttons);
    card.append(header,model,values);
    if (commands.childElementCount) card.appendChild(commands);
    card.append(seen,tools,manage);
    return {card,title,status,model,seen,readings,fresh,passport,signature:JSON.stringify([dev.controls,dev.identify])};
  }

  function filter() {
    const query = el('search').value.toLowerCase().trim();
    let total = 0;
    for (const view of cards.values()) {
      const address = query.replace(/[:-]/g,'');
      const exact = view.key.includes(query) || (address.length > 2 && view.ieee.includes(address));
      view.card.hidden = !exact || !category(view.dev, el('filter').value);
      if (!view.card.hidden) total++;
    }
    put(el('count'), query || el('filter').value !== 'all' ? total + ' / ' + cards.size : String(total));
    el('options').classList.toggle('btn-primary', el('filter').value !== 'all' || el('sort').value !== 'default');
    el('empty-box').hidden = total > 0;
    el('clear').hidden = cards.size === 0;
    put(el('empty'), cards.size ? uiT('Совпадений нет.') : data.join
      ? uiT('Ждём первое устройство…') : uiT('В сети пока нет устройств. Чтобы начать, нажмите «Добавить устройство».'));
  }
  function renderDevices() {
    const ids = new Set(data.devices.map(dev => dev.id));
    for (const [id, view] of cards) {
      if (!ids.has(id)) {
        view.card.remove();
        cards.delete(id);
      }
    }
    for (const dev of data.devices) {
      let view = cards.get(dev.id);
      if (!view || view.signature !== JSON.stringify([dev.controls,dev.identify])) {
        if (view) view.card.remove();
        view = createCard(dev);
        list.appendChild(view.card);
        cards.set(dev.id, view);
      }
      view.dev = dev;
      view.key = [dev.name,dev.model,dev.id,dev.ieee,dev.nwk,dev.manufacturer].join(' ').toLowerCase();
      view.ieee = (dev.ieee || '').replace(/:/g,'').toLowerCase();
      view.fresh.hidden = !category(dev,'new');
      view.card.classList.toggle('zb-new', !view.fresh.hidden);
      view.card.classList.toggle('zb-low', category(dev,'battery'));
      view.card.classList.toggle('zb-offline', !dev.online || failed);
      const details = [
        ['ID',dev.id], ['IEEE',dev.ieee], ['NWK',dev.nwk], ['Endpoint',dev.endpoint],
        [uiT('Производитель'),dev.manufacturer], [uiT('Модель'),dev.model],
        [uiT('Роль в сети'),dev.role === 'router' ? uiT('Маршрутизатор') :
          dev.role === 'end' ? uiT('Конечное устройство') : '—'],
        [uiT('Кластеры ZCL'),(dev.clusters || []).map(c => '0x'+c.toString(16).padStart(4,'0')).join(' · ')],
        [uiT('Настройка отчётов'),dev.configured === true ? uiT('Выполнена') :
          dev.configured === false ? uiT('Проверьте устройство') : '—']
      ];
      const key = JSON.stringify(details);
      if (key !== view.info) {
        view.info = key;
        view.passport.replaceChildren();
        for (const [label,val] of details) {
          if (val == null || val === '') continue;
          const term = node('dd','mono',String(val));
          term.setAttribute('translate','no');
          view.passport.append(node('dt',null,label),term);
        }
      }
      put(view.title, dev.name || dev.model || dev.id);
      put(view.model, [dev.model, dev.nwk || dev.id.slice(-6), dev.endpoint && 'EP '+dev.endpoint].filter(Boolean).join(' · '));
      badge(view.status, failed ? 'Нет данных' : dev.online ? 'В сети' : 'Нет связи',
        !failed && dev.online ? 'ok' : 'unk');
      put(view.seen, uiT('Последняя связь') + ' · ' + (dev.last_seen
        ? new Date(dev.last_seen * 1000).toLocaleString(document.documentElement.lang) : '—'));
      for (const [key, target] of view.readings) put(target, format(key, dev.values[key]));
      if (!view.readings.size) put(view.card.querySelector('dl'), uiT('Нет поддерживаемых каналов.'));
      for (const b of view.card.querySelectorAll('button')) {
        const key = b.dataset.action;
        const write = ['on','off','brightness','color_temp','identify'].includes(key);
        b.disabled = stale || busy || (write && !dev.online)
          || (key === 'on' && dev.values.power === 1) || (key === 'off' && dev.values.power === 0);
      }
    }
    sortDevices();
    filter();
  }
  function tick() {
    const seconds = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
    el('progress').value = seconds;
    put(el('join-state'), seconds
      ? uiT('Приём открыт') + ' · ' + Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2,'0')
      : uiT('Проверяем состояние сети…'));
    if (!seconds) clearInterval(countdown);
  }
  const panel = window.saRadioPanel({send,explain,fields,format,node,put,badge,states,action});
  function render() {
    el('refresh').disabled = busy;
    el('stale').hidden = !failed;
    if (failed) badge(el('state'), 'Нет данных', 'unk');
    if (!data) return;
    panel.render(data, !busy && !stale, failed);
    const online = data.state === 'online';
    pane.classList.toggle('zb-running', online);
    pane.classList.toggle('zb-pairing', !!data.join);
    el('more').hidden = !online;
    const selected = data.adapters.find(a => a.id === data.selected);
    const select = el('adapter');
    const signature = JSON.stringify(data.adapters);
    if (select.dataset.signature !== signature) {
      const previous = select.value;
      select.textContent = '';
      if (data.adapters.length > 1) select.add(new Option(uiT('Выберите адаптер'),''));
      for (const a of data.adapters) select.add(new Option([a.name,a.port || a.id].join(' · '), a.id));
      if (previous && data.adapters.some(a => a.id === previous)) select.value = previous;
      select.dataset.signature = signature;
    }
    if (selected) select.value = selected.id;
    const adapter = data.selected ? selected : data.adapters.find(a => a.id === select.value);
    window.saPmg24?.(data,adapter,!busy && !stale && !failed,()=>poll());
    const issue = (adapter && adapter.issue) || data.error;
    const inUse = data.selected || online || data.state === 'starting';
    const allowed = !busy && !stale;
    select.hidden = data.adapters.length < 2 || !!inUse;
    select.disabled = !allowed;
    put(el('model'), select.hidden && adapter ? adapter.name : '');
    put(el('port'), adapter ? [adapter.port, adapter.driver, adapter.stack,
      data.channel ? uiT('Канал') + ' ' + data.channel : ''].filter(Boolean).join(' · ') : '');
    if (!failed) badge(el('state'), states[data.state], online ? 'ok' : data.state === 'error' ? 'warn' : 'unk');
    el('issue').hidden = !issue;
    put(el('issue'), issue ? explain(issue) : uiT('Запуск подключает существующую сеть. Для новой сети потребуется подтверждение.'));
    el('start').hidden = online || data.state === 'starting' || issue === 'not_formed' || !!(adapter && adapter.issue);
    el('start').disabled = !allowed || !adapter || !!(data.selected && !selected);
    el('stop').hidden = !inUse;
    el('stop').disabled = !allowed;
    el('form').hidden = !selected || data.state !== 'error' || issue !== 'not_formed';
    el('form').disabled = !allowed;
    el('pair').hidden = !online;
    el('devices').hidden = !online;
    el('join').hidden = !!data.join;
    el('close').hidden = !data.join;
    el('join').disabled = el('close').disabled = !allowed;
    clearInterval(countdown);
    if (failed) {
      put(el('join-state'), uiT('Нет данных'));
    } else if (online && data.join) {
      tick();
      countdown = setInterval(tick, 1000);
    } else {
      put(el('join-state'), uiT('Приём закрыт'));
    }
    const added = data.added || [];
    const waiting = data.interviews || [];
    el('show-new').hidden = !added.length;
    el('discovery').hidden = failed || (!data.join && !added.length && !waiting.length);
    el('progress').hidden = !data.join;
    put(el('discovery-note'), added.length ? uiT('Добавлено устройств') + ' · ' + added.length
      + ' — ' + uiT('Проверьте модель, задайте имя и выберите «В Умный дом».')
      : data.join ? uiT('Идёт поиск. Держите батарейное устройство активным.') : uiT('Окно сопряжения закрыто.'));
    put(el('interviews'), waiting.length ? (data.join ? uiT('Определяем устройство') :
      uiT('Определение не завершено. Разбудите устройство.')) + ' · ' + waiting.join(', ') : '');
    el('join-hint').hidden = failed;
    put(el('join-hint'), data.join
      ? uiT('Включите сопряжение на устройстве. После подключения закройте доступ.')
      : uiT('Откройте доступ на две минуты для подключения новых устройств.'));
    if (online) renderDevices();
    else resetList();
  }
  function resetList() {
    cards.clear();
    list.textContent = '';
    el('search').value = '';
  }

  // Discard an in-flight snapshot before any command, tab switch or page suspension.
  function cancelPoll() {
    clearTimeout(timer);
    if (request) request.abort();
    request = null;
  }
  async function api(path, options, controller, limit) {
    const alarm = setTimeout(() => controller.abort(), limit);
    try {
      const response = await fetch('cgi-bin/zigbee.cgi' + path, {
        credentials:'same-origin', cache:'no-store', signal:controller.signal, ...options
      });
      if (!response.ok) throw new Error('unavailable');
      const result = await response.json();
      if (result.ok !== true) throw new Error(result.error || 'failed');
      return result;
    } catch (error) {
      if (controller.signal.aborted) throw new Error('timeout');
      throw error;
    } finally {
      clearTimeout(alarm);
    }
  }
  function lost() {
    nav.hidden = true;
    if (active) switchTab('dashboard');
  }
  function isSnapshot(result) {
    return Array.isArray(result.adapters) && result.adapters.every(a => a && typeof a.id === 'string'
      && typeof a.name === 'string') && Object.prototype.hasOwnProperty.call(states, result.state)
      && Number.isInteger(result.join) && result.join >= 0 && result.join <= 120
      && Array.isArray(result.devices) && result.devices.every(d => d && typeof d.id === 'string'
        && typeof d.online === 'boolean' && Array.isArray(d.controls) && d.values && typeof d.values === 'object');
  }
  async function poll() {
    cancelPoll();
    if (busy || document.hidden) return;
    const controller = request = new AbortController();
    const full = active;
    try {
      const result = await api(full ? '' : '?presence=1', {}, controller, 6000);
      if (request !== controller) return;
      if (!full) {
        nav.hidden = result.present !== true;
        panel.label(!!result.multi);
        if (delayedLink && !nav.hidden && dashboardNoticeActive()) switchTab('zigbee');
        delayedLink = false;
        return;
      }
      if (!isSnapshot(result)) throw new Error('invalid');
      if (!result.adapters.length && !result.radios?.length) return lost();
      if (edit && (result.selected !== edit.adapter || result.state !== edit.state ||
          (edit.device && !result.devices.some(d => d.id === edit.device.id)) ||
          (edit.action === 'form' && (result.error !== 'not_formed' ||
            !result.adapters.some(a => a.id === edit.adapter && !a.issue))))) dialog.close();
      data = result;
      deadline = Date.now() + data.join * 1000;
      stale = failed = false;
      render();
    } catch (error) {
      if (request !== controller) return;
      stale = failed = true;
      if (dialog.open) dialog.close();
      if (full) render();
      else nav.hidden = true;
    } finally {
      if (request === controller) {
        request = null;
        timer = setTimeout(poll, active ? (data && (data.join || panel.scanning()) ? 2000 : 6000) : 12000);
      }
    }
  }
  async function send(command) {
    if (!active || busy || stale) return;
    busy = true;
    cancelPoll();
    message(uiT('Выполняем команду…'));
    render();
    try {
      await api('', { method:'POST', body:JSON.stringify(command),
        headers:withCsrfHeaders({'Content-Type':'application/json'}) }, new AbortController(), 25000);
      if (active) message(command.action === 'identify' ? uiT('Команда принята. Ищите сигнал в течение 5 секунд.') :
        command.action === 'configure' ? uiT('Отчёты настроены.') :
        command.action === 'read' ? uiT('Получены данные устройства.') : '');
    } catch (error) {
      if (active) message(explain(error.message));
    } finally {
      busy = false;
      stale = true;
      if (active) render();
      poll();
    }
  }

  function ask(action, device) {
    edit = {action,device,adapter:data.selected,state:data.state};
    let title, context, confirm = 'Сохранить';
    const name = el('name'), number = el('number');
    name.disabled = name.hidden = action !== 'rename';
    name.required = !name.disabled;
    number.disabled = number.hidden = !['brightness','color_temp'].includes(action);
    el('channel-label').hidden = action !== 'form';
    el('range').hidden = number.hidden;
    if (action === 'form') {
      title = 'Создать сеть Zigbee?';
      context = 'Проверьте, что это новый координатор. Для восстановления прежней сети нужна её резервная копия.';
      confirm = 'Создать сеть';
      el('channel').value = '15';
    } else if (action === 'configure') {
      title = 'Настроить отчёты?';
      context = device.name + ' · ' + uiT('СА повторно настроит передачу показаний. Разбудите датчик перед началом.');
      confirm = 'Настроить';
    } else if (action === 'remove') {
      title = 'Удалить устройство?';
      context = device.name + ' · ' + device.id + '. ' + uiT('СА удалит все каналы и отправит запрос на выход из сети. Спящее устройство может остаться в сети.');
      confirm = 'Удалить';
    } else if (action === 'rename') {
      title = 'Переименовать';
      context = device.id;
      name.value = device.name;
    } else {
      const brightness = action === 'brightness';
      title = brightness ? 'Яркость, %' : 'Цветовая температура, миред';
      number.min = brightness ? '1' : '153';
      number.max = brightness ? '100' : '500';
      number.value = device.values[action] || '';
      const slider = el('range');
      slider.min = number.min;
      slider.max = number.max;
      slider.value = number.value || number.min;
      slider.oninput = () => { number.value = slider.value; };
      number.oninput = () => { if (number.validity.valid) slider.value = number.value; };
      context = device.name + ' · ' + number.min + '–' + number.max;
      confirm = 'Применить';
    }
    put(el('question'), uiT(title));
    put(el('context'), device ? context : uiT(context));
    put(el('confirm'), uiT(confirm));
    el('confirm').className = action === 'remove' ? 'btn btn-danger' : 'btn btn-primary';
    dialog.showModal();
    if (!name.hidden) name.select();
    if (!number.hidden) number.select();
  }
  for (let channel = 11; channel <= 26; channel++) el('channel').add(new Option(String(channel),String(channel)));
  dialog.addEventListener('close', () => { edit = null; });
  el('cancel').onclick = () => dialog.close();
  el('edit').onsubmit = event => {
    event.preventDefault();
    if (!edit || !dialog.open || busy || stale || edit.adapter !== data.selected) return;
    const {action,device,adapter} = edit;
    let command;
    if (action === 'form') {
      command = {action,adapter,channel:Number(el('channel').value)};
      const chosen = data.adapters.find(a => a.id === adapter);
      if (chosen?.confirm) Object.assign(command,{confirmed:true,generation:chosen.generation});
    } else if (action === 'rename') {
      const name = el('name').value.trim();
      if (!name) {
        el('name').value = '';
        el('name').reportValidity();
        return;
      }
      command = {action,id:device.id,name};
    } else if (action === 'remove' || action === 'configure') {
      command = {action,id:device.id};
    } else {
      command = {action:'set',id:device.id,control:action,value:el('number').valueAsNumber};
    }
    dialog.close();
    send(command);
  };
  list.addEventListener('click', async event => {
    const button = event.target.closest('button[data-action]');
    if (!button || button.disabled || busy || stale) return;
    const id = button.closest('.zb-device').dataset.id;
    const device = data.devices.find(dev => dev.id === id);
    if (!device) return;
    const action = button.dataset.action;
    if (action === 'home') {
      systemSelectSub('home');
      try {
        await window.sa02mZigbeeHome.open(id);
      } catch (error) {
        toast(uiT('Не удалось загрузить каналы. Обновите список устройств.'), 'error');
      }
    } else if (action === 'on' || action === 'off') {
      send({action:'set',id,control:'power',value:action === 'on' ? 1 : 0});
    } else if (action === 'read' || action === 'identify') {
      send({action,id});
    } else {
      ask(action,device);
    }
  });
  el('adapter').onchange = render;
  el('search').oninput = filter;
  el('filter').onchange = filter;
  el('sort').onchange = () => { if (data) { sortDevices(); filter(); } };
  el('more').onclick = () => el('more').setAttribute('aria-expanded',String(pane.classList.toggle('zb-expanded')));
  el('options').onclick = () => el('options').setAttribute('aria-expanded',String(pane.classList.toggle('zb-options-open')));
  el('show-new').onclick = () => {
    el('filter').value = 'new';
    el('search').value = '';
    filter();
    el('dev-title').scrollIntoView({block:'start'});
  };
  el('clear').onclick = () => {
    el('filter').value = 'all';
    el('search').value = '';
    el('sort').value = 'default';
    sortDevices();
    filter();
    el('search').focus();
  };
  el('grid').onclick = () => changeView(false);
  el('rows').onclick = () => changeView(true);
  try { changeView(localStorage.getItem('sa02m.zigbee.layout') === 'rows'); } catch {}
  el('start').onclick = () => {
    const adapter = data.adapters.find(a => a.id === el('adapter').value);
    if (!adapter) return;
    if (adapter.confirm) panel.confirmZigbee(adapter);
    else send({action:'start',adapter:adapter.id});
  };
  el('stop').onclick = () => send({action:'stop'});
  el('form').onclick = () => ask('form');
  el('join').onclick = () => {
    el('filter').value = 'all';
    el('search').value = '';
    send({action:'join',seconds:120});
  };
  el('close').onclick = () => send({action:'join',seconds:0});
  el('refresh').onclick = () => {
    message('');
    poll();
  };
  window.zigbeeTabChange = visible => {
    delayedLink = false;
    if (visible === active) return;
    active = visible;
    stale = true;
    if (!visible) {
      panel.reset();
      clearInterval(countdown);
      if (dialog.open) dialog.close();
      resetList();
      data = null;
      el('devices').hidden = true;
      el('pair').hidden = true;
      message('');
    }
    if (visible) {
      failed = false;
      el('stale').hidden = true;
      el('state').textContent = '…';
      el('state').className = 'badge badge-unk';
      el('actions').querySelectorAll('button').forEach(btn => { btn.hidden = true; });
      el('adapter').hidden = true;
      el('issue').hidden = true;
      put(el('model'),'');
      put(el('port'),'');
      el('refresh').disabled = busy;
    }
    poll();
  };
  window.refreshZigbeeI18n = () => {
    if (data && active) {
      panel.language();
      cards.clear();
      list.textContent = '';
      delete el('adapter').dataset.signature;
      render();
    }
  };
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) poll();
    else {
      cancelPoll();
      stale = true;
      if (active) render();
      clearInterval(countdown);
    }
  });
  window.addEventListener('pagehide', cancelPoll);
  window.addEventListener('pageshow', event => { if (event.persisted) poll(); });
  document.addEventListener('DOMContentLoaded', () => {
    delayedLink = (location.hash || '#' + new URLSearchParams(location.search).get('tab')) === '#zigbee';
    poll();
  });
})();
