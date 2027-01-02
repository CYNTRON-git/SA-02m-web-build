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
  const host = el('host');
  const path = el('path');
  const probe = el('discover');
  const hint = el('hint');
  const details = el('profile-info');
  const badge = el('recommended');
  const keys = ['id', 'name', 'room', 'host', 'path'];
  if (![dialog, form, fields, picker, add, remove, save, reload, back, status, probe, hint, details, badge, el('hosts'), el('rooms'), el('choose'), ...keys.map(el)].every(Boolean)) return null;

  const discard = 'Отменить несохранённые изменения?';
  const conflict = 'Список изменился. Загрузить актуальные настройки и отменить свои правки?';
  const invalid = 'Проверьте параметры камеры';
  const codes = {
    invalid_settings: invalid, invalid_json: invalid,
    host_not_allowed: 'Проверка устарела. Проверьте камеру ещё раз.',
    invalid_host: 'Введите локальный IP-адрес камеры, например 192.168.1.10',
    auth_required: 'Камера требует пароль. Выберите поток с доступом из локальной сети.',
    no_profiles: 'Потоки не найдены. Проверьте адрес и доступ к RTSP на камере.',
    unsupported_codec: 'Нет совместимого потока. Для просмотра нужен H.264.',
    timeout: 'Камера не ответила вовремя. Проверьте связь и повторите.',
    rate_limited: 'Слишком частые проверки. Повторите через несколько секунд.',
    csrf: 'Обновите страницу и войдите снова',
    unauthorized: 'Сеанс завершён. Войдите снова.',
    stale_revision: 'Список изменился. Обновите его перед сохранением.',
    busy: 'Настройки заняты. Повторите позже.',
    unavailable: 'Служба камер недоступна',
    apply_failed: 'Не удалось применить настройки камер',
    rollback_failed: 'Не удалось восстановить настройки. Проверьте службу камер.'
  };
  let model = null, request = null, selected = '', initial = null, stale = false;
  let pending = null, timer = null, nextCheck = 0, source = null, manualName = false;
  let hostEdited = false, previousHost = '';
  const mainPath = '/live/0';
  const mainWarning = 'Основной поток может использоваться регистратором. Дополнительное подключение увеличит нагрузку на камеру и сеть и может повлиять на запись.';
  const mainConfirm = 'Подключить основной поток? Это увеличит нагрузку на камеру и сеть и может повлиять на запись регистратора.';
  const checking = 'Проверяем потоки камеры…';
  const find = 'Введите IP-адрес и нажмите «Проверить». При вставке адреса поиск начнётся сразу.';
  const suggest = 'Дополнительный поток снижает нагрузку на сеть. Настройки записи не изменятся.';
  function canCheck(address) {
    return validHost(address) && !address.endsWith('.0') && !address.endsWith('.255') && address !== location.hostname;
  }
  const validPath = (address, value) => typeof value === 'string' &&
    /^(?:\/[A-Za-z0-9_-][A-Za-z0-9_.-]*)+$/.test(value) && address.length + value.length + 11 <= 256;
  const validLabel = s => typeof s === 'string' && s && s === s.trim() && Array.from(s).length <= 64 && !/\p{C}/u.test(s);

  function confirmed() {
    return source?.host === host.value && source.paths.has(path.value) &&
      (path.value !== mainPath || !source.profiles || source.mainChosen);
  }

  function read() {
    return Object.fromEntries(keys.map(key => [key, el(key).value]));
  }

  function dirty() {
    // Clearing the select while rechecking an unchanged address isn't an edit.
    return initial && keys.some(key => !(key === 'path' && !path.value && selected) && initial[key] !== el(key).value);
  }

  function sync() {
    fields.disabled = !!request || !model;
    back.disabled = !!request;
    add.hidden = !selected || !model || model.cameras.length >= 4 || stale;
    remove.hidden = !selected || stale;
    remove.disabled = !!request || remove.hidden;
    probe.disabled = !!pending || stale;
    fields.setAttribute('aria-busy', String(!!pending));
    save.disabled = !!request || !model || stale || !!pending || !!timer || !confirmed() || !dirty() ||
      !validLabel(el('name').value) || !validLabel(el('room').value);
    reload.hidden = !!request || (!!model && !stale);
  }

  function validHost(host) {
    if (typeof host !== 'string') return false;
    const parts = host.split('.');
    if (parts.length !== 4 || !parts.every(p => /^(0|[1-9][0-9]{0,2})$/.test(p) && +p <= 255)) return false;
    return parts[0] === '10' || (parts[0] === '192' && parts[1] === '168') ||
      (parts[0] === '172' && +parts[1] >= 16 && +parts[1] <= 31);
  }

  function issue(camera, peers) {
    const {id, name, room, host, path} = camera;
    if (!keys.every(key => typeof camera[key] === 'string')) return invalid;
    if (!idPattern.test(id) || id === 'all' || id === 'all_others' || peers.some(c => c.id === id))
      return 'Выберите уникальный идентификатор камеры';
    if (!validLabel(name) || !validLabel(room)) return 'Введите название и комнату без пробелов по краям';
    if (!validHost(host) || !validPath(host, path)) return invalid;
    if (peers.some(c => c.host === host && c.path === path)) return 'Этот поток уже добавлен';
    return '';
  }

  function cancelCheck() {
    clearTimeout(timer);
    timer = null;
    if (pending) pending.abort();
    pending = null;
  }

  function resetSource() {
    source = null;
    hint.classList.remove('camera-warning');
    path.textContent = '';
    path.disabled = true;
    badge.hidden = details.hidden = true;
    details.textContent = '';
  }

  // Public IDs are also visible in the HLS request path. Keep them
  // independent of the private source address and stable throughout editing.
  function autoId() {
    for (let n = 0; n < 5; n++) {
      const bytes = window.crypto.getRandomValues(new Uint8Array(8));
      const id = 'cam-' + Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
      if (!model.cameras.some(c => c.id === id)) return id;
    }
    throw new Error('camera_id');
  }

  function autoName(data) {
    if (validLabel(data.name) && !data.name.includes(data.host)) return data.name;
    const prefix = uiT('Камера') + ' ';
    let n = 1;
    while (model.cameras.some(c => c.name === prefix + n)) n++;
    return prefix + n;
  }

  function describe(profile) {
    const values = [];
    if (Number.isInteger(profile.width) && Number.isInteger(profile.height) && profile.width > 0 && profile.height > 0)
      values.push(profile.width + '×' + profile.height);
    if (/^[A-Za-z0-9._-]{1,24}$/.test(profile.codec || '')) values.push(profile.codec);
    if (Number.isFinite(profile.fps) && profile.fps > 0)
      values.push(Math.round(profile.fps * 100) / 100 + ' ' + uiT('кадр/с'));
    values.push(profile.path);
    return values.join(' · ');
  }

  function showProfile() {
    const profile = source?.profiles?.find(p => p.path === path.value);
    if (!profile) return;
    badge.hidden = path.value !== source.recommended;
    details.hidden = false;
    const audio = /^[A-Za-z0-9._-]{1,24}$/.test(profile.audio || '') ? profile.audio : '';
    details.textContent = describe(profile) + (audio ? ' · ' + audio + ' · ' + uiT('Просмотр без звука') : '');
    hint.classList.toggle('camera-warning', path.value === mainPath);
    label(hint, path.value === mainPath ? mainWarning : suggest);
  }

  function applyProfiles(data, preferred) {
    const profiles = data.profiles.filter(p => p && validPath(data.host, p.path));
    const paths = new Set();
    const taken = new Set(model.cameras.filter(c => c.id !== selected && c.host === data.host).map(c => c.path));
    const recommended = data.recommended === mainPath ? '' : data.recommended;
    for (const profile of profiles) {
      const compatible = !data.error && profile.supported === true;
      const used = taken.has(profile.path);
      const prefix = !compatible ? uiT('Несовместим') : used ? uiT('Уже добавлен') :
        profile.path === mainPath ? uiT('Основной поток') : profile.path === recommended ? uiT('Рекомендуем') : '';
      const option = new Option((prefix ? prefix + ' · ' : '') + describe(profile), profile.path);
      option.setAttribute('translate', 'no');
      option.disabled = !compatible || used;
      if (!option.disabled) paths.add(profile.path);
      path.append(option);
    }
    // Never let the browser's first option silently substitute a different
    // stream when a camera is already listed or its previous path vanished.
    const wanted = preferred || recommended;
    const automatic = wanted && wanted !== mainPath && paths.has(wanted);
    if (!automatic) {
      const placeholder = new Option(uiT('Выберите поток'), '');
      placeholder.disabled = true;
      path.prepend(placeholder);
      path.value = '';
    }
    if (!paths.size) {
      label(hint, !data.error && profiles.some(p => p.supported === true) ? 'Этот поток уже добавлен' :
        profiles.length ? codes.unsupported_codec : codes.no_profiles);
      return;
    }
    source = {host:data.host, profiles, paths, recommended};
    path.disabled = false;
    if (automatic) path.value = wanted;
    if (!el('id').value) el('id').value = autoId();
    if (!manualName) el('name').value = autoName(data);
    if (automatic) showProfile();
    else if (preferred && !paths.has(preferred)) label(hint, 'Прежний поток недоступен. Выберите другой поток вручную.');
    else if (taken.has(recommended)) label(hint, 'Рекомендуемый поток уже добавлен. Выберите другой поток вручную.');
    else label(hint, 'Выберите поток вручную. Основной поток может использоваться регистратором.');
  }

  async function discover() {
    clearTimeout(timer);
    timer = null;
    if (pending || request || stale || !dialog.open || !model || location.pathname.startsWith('/devcfg/')) return;
    hostEdited = false;
    const address = host.value;
    if (!canCheck(address)) {
      label(hint, codes.invalid_host);
      return;
    }
    const wait = nextCheck - Date.now();
    if (wait > 0) {
      label(hint, checking);
      timer = setTimeout(discover, wait);
      sync();
      return;
    }
    const headers = withCsrfHeaders({'Content-Type':'application/json'});
    if (!headers['X-SA02M-CSRF']) {
      label(hint, codes.csrf);
      return;
    }
    const check = new AbortController();
    const preferred = (source?.host === address && path.value) || (initial.host === address ? initial.path : '');
    pending = check;
    nextCheck = Date.now() + 2100;
    resetSource();
    label(hint, checking);
    label(status, '');
    sync();
    try {
      const response = await fetchWithTimeout(base + 'discover', {
        method:'POST', headers, body:JSON.stringify({host:address}), signal:check.signal,
        credentials:'same-origin', cache:'no-store', redirect:'error'
      }, 15000);
      const data = await response.json().catch(() => null);
      if (check !== pending || host.value !== address) return;
      if (!response.ok || data?.host !== address || !Array.isArray(data?.profiles) ||
          (data.error && data.error !== 'unsupported_codec')) {
        const error = data?.error;
        const fallback = response.status === 401 ? codes.unauthorized :
          response.status === 429 ? codes.rate_limited : codes.unavailable;
        label(hint, Object.prototype.hasOwnProperty.call(codes, error) ? codes[error] : fallback);
        return;
      }
      applyProfiles(data, preferred);
    } catch (error) {
      if (check === pending) {
        resetSource();
        label(hint, error.name === 'AbortError' ? codes.timeout : codes.unavailable);
      }
    } finally {
      if (check === pending) {
        pending = null;
        sync();
      }
    }
  }

  function rooms() {
    // Reuse the room options already supplied by the Home poll, without
    // subscribing to its refreshes or replacing a room the user is editing.
    const existing = Array.from(document.querySelectorAll('#sh-dev-room option'))
      .filter(option => option.value).map(option => option.textContent);
    return Array.from(new Set([...existing, ...model.cameras.map(c => c.room)].filter(validLabel)));
  }

  function choose(camera, message = '') {
    cancelCheck();
    resetSource();
    selected = camera?.id || '';
    manualName = !!camera;
    el('choose').hidden = !model.cameras.length;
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
    el('hosts').textContent = el('rooms').textContent = '';
    model.allowed_hosts.forEach(ip => el('hosts').append(new Option(ip, ip)));
    const suggestions = rooms();
    suggestions.forEach(room => el('rooms').append(new Option(room, room)));
    hostEdited = false;
    previousHost = host.value = camera?.host || '';
    el('id').value = camera?.id || '';
    el('name').value = camera?.name || '';
    el('room').value = camera?.room || (suggestions.length === 1 ? suggestions[0] : uiT('Дом'));
    if (camera) {
      // Editing a label doesn't need a second connection to a working source.
      source = {host:camera.host, paths:new Set([camera.path])};
      path.append(new Option(camera.path, camera.path));
    }
    initial = read();
    if (camera?.path === mainPath) {
      hint.classList.add('camera-warning');
      label(hint, mainWarning);
    } else label(hint, camera ? 'Нажмите «Проверить», чтобы выбрать другой поток.' : find);
    label(status, message);
    form.scrollTop = 0;
    sync();
  }

  function accept(data, preferred, message) {
    if (!data || typeof data.revision !== 'string' || !data.revision ||
        !Array.isArray(data.allowed_hosts) || !data.allowed_hosts.every(validHost) ||
        !Array.isArray(data.cameras) || data.cameras.length > 4 ||
        data.cameras.some((c, i, rows) => !c || issue(c, rows.slice(0, i))))
      throw new Error('settings');
    model = data;
    stale = false;
    choose(data.cameras.find(c => c.id === preferred) || data.cameras[0], message);
    onCatalog(data.cameras.map(({id, name, room}) => ({id, name, room})), selected);
  }

  async function exchange(cameras, preferred) {
    if (request || !dialog.open || location.pathname.startsWith('/devcfg/')) return;
    cancelCheck();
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
        if (code === 'host_not_allowed') {
          resetSource();
          label(hint, codes.host_not_allowed);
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
        if (model && !selected && !writing) host.focus();
        if (refresh) exchange(null, selected);
      }
    }
  }

  function close(force = false) {
    if (!dialog.open) return true;
    if (!force && (request || (dirty() && !window.confirm(uiT(discard))))) return false;
    hostEdited = false;
    cancelCheck();
    resetSource();
    if (request) request.abort();
    request = model = initial = null;
    selected = '';
    stale = false;
    picker.textContent = el('hosts').textContent = el('rooms').textContent = '';
    el('id').value = '';
    form.reset();
    dialog.close();
    return true;
  }

  host.addEventListener('input', event => {
    cancelCheck();
    resetSource();
    host.value = host.value.trim();
    hostEdited = true;
    if (!manualName) el('name').value = '';
    label(status, '');
    label(hint, find);
    // A pause after the first digit in the last octet is not a commit.
    // A complete paste, autofill or datalist selection is one input event.
    const whole = event.data?.trim() === host.value ||
      (event.data == null && (!previousHost || event.inputType === 'insertReplacementText'));
    previousHost = host.value;
    if (!event.isComposing && whole && canCheck(host.value)) discover();
    sync();
  });
  host.addEventListener('blur', event => {
    if (!hostEdited || !host.value || [back, picker, remove, add].includes(event.relatedTarget)) return;
    discover();
  });
  host.addEventListener('keydown', event => {
    if (event.key === 'Enter') {
      event.preventDefault();
      discover();
    }
  });
  probe.addEventListener('click', discover);
  el('name').addEventListener('input', () => { manualName = true; });
  path.addEventListener('change', () => {
    if (source) source.mainChosen = path.value === mainPath;
    showProfile();
    sync();
  });
  form.addEventListener('input', sync);
  form.addEventListener('submit', event => {
    event.preventDefault();
    if (save.disabled || !model || request || pending || stale || !dirty() || !confirmed()) return;
    const item = read();
    const error = issue(item, model.cameras.filter(c => c.id !== selected));
    if (error || (selected && item.id !== selected) || (!selected && model.cameras.length >= 4)) {
      label(status, error || invalid);
      return;
    }
    if (item.path === mainPath && (initial.host !== item.host || initial.path !== mainPath) &&
        !window.confirm(uiT(mainConfirm))) return;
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
    host.focus();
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
