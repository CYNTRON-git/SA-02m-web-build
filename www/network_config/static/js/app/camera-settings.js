/* Panel settings stay in the open editor. The viewer gets public fields only. */
window.bindCameraSettings = function (options) {
  'use strict';

  const {base, idPattern, label, onCatalog} = options;
  const el = key => document.getElementById('camera-' + key);
  const dialog = el('settings-dialog');
  const form = el('edit-form');
  const fields = el('fields');
  const picker = el('edit-select');
  const add = el('add');
  const remove = el('delete');
  const save = el('save');
  const reload = el('reload');
  const back = el('back');
  const status = el('edit-status');
  const keys = ['id', 'name', 'room', 'host', 'path'];
  if (![dialog, form, fields, picker, add, remove, save, reload, back, status, ...keys.map(el)].every(Boolean)) return null;

  const discard = 'Отменить несохранённые изменения?';
  const conflict = 'Список изменился. Загрузить актуальные настройки и отменить свои правки?';
  const invalid = 'Проверьте параметры камеры';
  const codes = {
    invalid_settings: invalid, invalid_json: invalid,
    host_not_allowed: 'Этот адрес не разрешён на контроллере',
    csrf: 'Обновите страницу и войдите снова',
    unauthorized: 'Сеанс завершён. Войдите снова.',
    stale_revision: 'Список изменился. Обновите его перед сохранением.',
    busy: 'Настройки заняты. Повторите позже.',
    unavailable: 'Служба камер недоступна',
    apply_failed: 'Не удалось применить настройки камер',
    rollback_failed: 'Не удалось восстановить настройки. Проверьте службу камер.'
  };
  let model = null, request = null, selected = '', initial = null, stale = false;

  function read() {
    return Object.fromEntries(keys.map(key => [key, el(key).value]));
  }

  function dirty() {
    return initial && keys.some(key => initial[key] !== el(key).value);
  }

  function sync() {
    fields.disabled = !!request || !model;
    back.disabled = !!request;
    add.disabled = !selected || !model || model.cameras.length >= 4 || stale;
    remove.hidden = !selected || stale;
    remove.disabled = !!request || remove.hidden;
    save.disabled = !!request || !model || stale || !model.allowed_hosts.length || !dirty();
    reload.hidden = !!request || (!!model && !stale);
  }

  function validHost(host) {
    if (typeof host !== 'string') return false;
    const parts = host.split('.');
    if (parts.length !== 4 || !parts.every(p => /^(0|[1-9][0-9]{0,2})$/.test(p) && +p <= 255)) return false;
    return parts[0] === '10' || (parts[0] === '192' && parts[1] === '168') ||
      (parts[0] === '172' && +parts[1] >= 16 && +parts[1] <= 31);
  }

  function issue(camera, peers, hosts) {
    const {id, name, room, host, path} = camera;
    if (!keys.every(key => typeof camera[key] === 'string')) return invalid;
    if (!idPattern.test(id) || id === 'all' || id === 'all_others' || peers.some(c => c.id === id))
      return 'Выберите уникальный идентификатор камеры';
    if ([name, room].some(s => !s || s !== s.trim() || Array.from(s).length > 64 || /\p{C}/u.test(s)))
      return 'Введите название и комнату без пробелов по краям';
    if (!hosts.includes(host)) return codes.host_not_allowed;
    if (!/^(?:\/[A-Za-z0-9_-][A-Za-z0-9_.-]*)+$/.test(path) || host.length + path.length + 11 > 256)
      return 'Укажите путь потока, например /live/1';
    if (peers.some(c => c.host === host && c.path === path)) return 'Этот поток уже добавлен';
    return '';
  }

  function choose(camera, message = '') {
    selected = camera?.id || '';
    picker.textContent = '';
    model.cameras.forEach(c => {
      const option = new Option(c.name + ' · ' + c.room, c.id);
      option.setAttribute('translate', 'no');
      picker.append(option);
    });
    if (!camera) {
      const option = new Option('', '');
      label(option, 'Новая камера');
      picker.append(option);
    }
    picker.value = selected;
    el('id').readOnly = !!camera;
    el('id-hint').hidden = !!camera;
    el('host').textContent = '';
    model.allowed_hosts.forEach(host => el('host').append(new Option(host, host)));
    for (const key of keys) el(key).value = camera?.[key] || (key === 'host' ? model.allowed_hosts[0] || '' : '');
    initial = read();
    label(status, model.allowed_hosts.length ? message : 'На контроллере нет разрешённых адресов');
    form.scrollTop = 0;
    sync();
  }

  function accept(data, preferred, message) {
    if (!data || typeof data.revision !== 'string' || !data.revision ||
        !Array.isArray(data.allowed_hosts) || !data.allowed_hosts.every(validHost) ||
        !Array.isArray(data.cameras) || data.cameras.length > 4 ||
        data.cameras.some((c, i, rows) => !c || issue(c, rows.slice(0, i), data.allowed_hosts)))
      throw new Error('settings');
    model = data;
    stale = false;
    choose(data.cameras.find(c => c.id === preferred) || data.cameras[0], message);
    onCatalog(data.cameras.map(({id, name, room}) => ({id, name, room})), selected);
  }

  async function exchange(cameras, preferred) {
    if (request || !dialog.open || location.pathname.startsWith('/devcfg/')) return;
    const controller = new AbortController();
    request = controller;
    sync();
    const writing = !!cameras;
    let refresh = false;
    label(status, writing ? 'Применяем настройки…' : 'Загружаем настройки…');
    try {
      const options = {signal:controller.signal, cache:'no-store', credentials:'same-origin', redirect:'error'};
      if (writing) {
        options.headers = withCsrfHeaders({'Content-Type':'application/json'});
        if (!options.headers['X-SA02M-CSRF']) {
          label(status, codes.csrf);
          return;
        }
        options.method = 'PUT';
        options.body = JSON.stringify({revision:model.revision, cameras});
      }
      const response = await fetchWithTimeout(base + 'settings', options, writing ? 30000 : 9000);
      const data = await response.json().catch(() => null);
      if (request !== controller) return;
      if (!response.ok || data?.error || data?.error_code) {
        const code = data?.error || data?.error_code;
        const known = Object.prototype.hasOwnProperty.call(codes, code) && codes[code];
        label(status, known || (response.status === 401 ? codes.unauthorized : codes.unavailable));
        if (response.status === 409 && code === 'stale_revision') {
          stale = true;
          refresh = !dirty() || window.confirm(uiT(conflict));
        }
        if (code === 'rollback_failed' || code === 'commit_uncertain') stale = true;
        if (code === 'commit_uncertain') label(status, 'Сохранение не подтверждено. Обновите список.');
        return;
      }
      accept(data, preferred, writing ? 'Сохранено' : '');
    } catch (_) {
      if (request !== controller) return;
      if (writing) stale = true;
      label(status, writing ? 'Сохранение не подтверждено. Обновите список.' : codes.unavailable);
    } finally {
      if (request === controller) {
        request = null;
        sync();
        if (refresh) exchange(null, selected);
      }
    }
  }

  function close(force = false) {
    if (!dialog.open) return true;
    if (!force && (request || (dirty() && !window.confirm(uiT(discard))))) return false;
    if (request) request.abort();
    request = model = initial = null;
    selected = '';
    stale = false;
    picker.textContent = el('host').textContent = '';
    form.reset();
    dialog.close();
    return true;
  }

  form.addEventListener('input', sync);
  form.addEventListener('submit', event => {
    event.preventDefault();
    if (save.disabled || !model || request || stale || !dirty()) return;
    const item = read();
    const error = issue(item, model.cameras.filter(c => c.id !== selected), model.allowed_hosts);
    if (error || (selected && item.id !== selected) || (!selected && model.cameras.length >= 4)) {
      label(status, error || invalid);
      return;
    }
    const cameras = selected ? model.cameras.map(c => c.id === selected ? item : c) : [...model.cameras, item];
    exchange(cameras, item.id);
  });
  picker.addEventListener('change', () => {
    if (dirty() && !window.confirm(uiT(discard))) picker.value = selected;
    else choose(model.cameras.find(c => c.id === picker.value));
  });
  add.addEventListener('click', () => {
    if (dirty() && !window.confirm(uiT(discard))) return;
    choose(null);
    el('name').focus();
  });
  remove.addEventListener('click', () => {
    if (request || !selected || stale) return;
    if (!window.confirm(uiT('Удалить камеру из Умного дома вместе с несохранёнными правками?'))) return;
    exchange(model.cameras.filter(c => c.id !== selected));
  });
  reload.addEventListener('click', () => {
    if (!dirty() || window.confirm(uiT(discard))) exchange(null, selected);
  });
  back.addEventListener('click', () => close());
  dialog.addEventListener('cancel', event => { event.preventDefault(); close(); });
  window.addEventListener('beforeunload', event => {
    if (dialog.open && (dirty() || request)) {
      event.preventDefault();
      event.returnValue = '';
    }
  });
  return {
    open(preferred) {
      if (dialog.open || location.pathname.startsWith('/devcfg/')) return;
      dialog.showModal();
      exchange(null, preferred);
    },
    close
  };
};
