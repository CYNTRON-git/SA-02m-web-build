// Only the server's admission GET runs on mount. A user action starts one
// addressed job; neither MQTT telemetry nor a POST acknowledgement is a level.
const endpoint = 'cgi-bin/wb_dali.cgi';
const cards = new WeakMap();
const gears = [{bus: 1, short: 0}, {bus: 1, short: 1}, {bus: 3, short: null}];
const liveMs = 15000;
const levelMs = 60000;
const pollMs = 5000;

function uiT(text) {
  return window.sa02mI18n ? window.sa02mI18n.t(text) : text;
}

function node(parent, tag, className) {
  const el = document.createElement(tag);
  el.className = className;
  parent.appendChild(el);
  return el;
}

function button(parent, action) {
  const el = node(parent, 'button', 'dev-fan-btn');
  el.type = 'button';
  el.style.fontSize = '12px';
  el.addEventListener('click', action);
  return el;
}

function sameGear(a, b) {
  return a && a.bus === b.bus && a.short === b.short;
}

function inRange(value, min, max) {
  return Number.isInteger(value) && value >= min && value <= max;
}

function validLevel(value, bounds) {
  return value === 0 || inRange(value, bounds.minimum, bounds.maximum);
}

function verified(result, target) {
  return result && result.ok !== false && result.readback_confirmed !== false &&
    inRange(result.minimum, 0, 254) &&
    inRange(result.maximum, Math.max(1, result.minimum), 254) &&
    validLevel(result.level, result) &&
    (target === undefined || (result.target === target &&
      result.observed === target && result.level === result.observed));
}

async function request(query, body) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 8000);
  try {
    const options = body ? {
      method: 'POST',
      headers: withCsrfHeaders({'Content-Type': 'application/x-www-form-urlencoded'}),
      body: new URLSearchParams(body).toString()
    } : {};
    if (body && !options.headers['X-SA02M-CSRF']) return {ok: false, error: 'csrf'};
    const response = await fetch(endpoint + (query ? '?' + new URLSearchParams(query) : ''), {
      ...options, signal: controller.signal, cache: 'no-store', credentials: 'same-origin', redirect: 'error'
    });
    if (!response.ok) throw new Error('HTTP');
    return await response.json();
  } finally {
    clearTimeout(timeout);
  }
}

function issue(error) {
  switch (error) {
    case 'disabled':
    case 'not_bound': return uiT('Диагностика');
    case 'busy': return uiT('Шина занята');
    case 'unauthorized':
    case 'E_CSRF':
    case 'csrf': return uiT('Сессия устарела, обновите страницу');
    case 'unavailable': return uiT('Недоступно');
    default: return uiT('Нет подтверждения');
  }
}

function widget(host, key, device) {
  const id = device.id;
  const serial = device.wb_serial;
  host.textContent = '';
  const section = node(host, 'section', '');
  section.style.cssText = 'display:grid;gap:6px;min-width:0;cursor:default';
  section.addEventListener('click', event => event.stopPropagation());
  section.addEventListener('keydown', event => event.stopPropagation());
  const head = node(section, 'div', 'dev-act-row');
  head.style.fontSize = '0.8rem';
  const heading = node(head, 'strong', '');
  const message = node(head, 'span', 'muted');
  message.setAttribute('role', 'status');
  message.style.textAlign = 'right';
  const panel = node(section, 'div', '');
  const tabs = node(panel, 'div', 'dev-fan-steps');
  const rows = gears.map((gear, index) => {
    const tab = button(tabs, () => {
      if (pending || tab.disabled || index === selected) return;
      selected = index;
      render();
    });
    tab.style.color = 'var(--text)';
    const name = node(tab, 'span', '');
    const value = node(tab, 'strong', '');
    value.style.cssText = 'display:block;font-size:1rem;font-variant-numeric:tabular-nums';
    return {gear, tab, name, value, allowed: false};
  });
  const limits = node(panel, 'div', 'dev-act-row');
  limits.style.cssText = 'margin:6px 0;font-size:0.8rem';
  const range = node(limits, 'span', '');
  const refresh = button(limits, () => begin());
  refresh.style.flex = '0 0 40%';
  const actions = node(panel, 'div', 'dev-fan-steps');
  const input = node(actions, 'input', 'dev-mtd-set');
  input.type = 'number';
  input.inputMode = 'numeric';
  input.min = '0';
  input.max = '254';
  input.step = '1';
  input.style.cssText = 'width:27%;min-width:0;text-align:center';
  input.addEventListener('input', () => {
    if (!input.disabled) rows[selected].draft = input.value;
    render();
  });
  const apply = button(actions, () => begin(input.valueAsNumber));
  const off = button(actions, () => begin(0));
  for (const action of [refresh, apply, off]) action.style.height = '36px';
  let selected = 0, pending = null, gate = 'disabled', checking = false, resuming = false;
  let liveUntil = 0, gateUntil = 0, checked = 0, tick, sequence = 0, mismatch = false;
  let lastObservation = null, observationUntil = 0;

  function current() {
    return cards.get(host) === card && section.isConnected;
  }

  function clear(row) {
    row.sample = null;
    row.draft = '';
    row.note = '';
  }

  function revoke(error) {
    resuming = false;
    gate = error;
    gateUntil = 0;
    rows.forEach(clear);
  }

  function render() {
    clearTimeout(tick);
    const now = Date.now();
    const live = liveUntil > now;
    if ((!live || gateUntil <= now) && !pending && !gate && !resuming) revoke('unavailable');
    const active = rows[selected];
    const visible = !gate || !!pending;
    const ready = visible && live && !pending && !resuming && active.allowed;
    section.setAttribute('aria-busy', String(!!pending));
    section.setAttribute('aria-label', uiT('Управление светом'));
    heading.textContent = visible ? uiT('Управление светом') : 'DALI';
    panel.hidden = !visible;
    const deadlines = [liveUntil, gateUntil];
    rows.forEach((row, index) => {
      if (row.sample && row.until <= now) {
        clear(row);
        row.note = 'Уровень устарел';
      }
      if (row.sample) deadlines.push(row.until);
      const name = row.gear.short === null ? 'DA3 · ' + uiT('без КА') : 'DA1/' + row.gear.short;
      row.name.textContent = name;
      row.tab.title = row.gear.short === null ? 'DA3 · ' + uiT('Без короткого адреса') : name;
      row.tab.disabled = !ready || !row.allowed;
      row.tab.setAttribute('aria-pressed', String(index === selected));
      row.value.textContent = row.sample ? row.sample.level : '—';
    });
    const sample = active.sample;
    const bounds = sample ? (sample.minimum > 1 ? '0 · ' + sample.minimum : '0') +
      '…' + sample.maximum : '0…254';
    range.textContent = uiT('Уровень') + ' ' + bounds;
    input.setAttribute('aria-label', active.tab.title + ' · ' + range.textContent);
    refresh.textContent = uiT('Обновить');
    apply.textContent = uiT('Применить');
    off.textContent = uiT('Выключить');
    refresh.disabled = !ready;
    input.disabled = off.disabled = !ready || !sample;
    const draft = active.draft || '';
    if (input.value !== draft) input.value = draft;
    const valid = !!sample && /^\d{1,3}$/.test(draft) && validLevel(input.valueAsNumber, sample);
    input.setAttribute('aria-invalid', String(!input.disabled && !valid));
    apply.disabled = input.disabled || !valid;
    let status;
    if (mismatch) status = uiT('Проверьте SN');
    else if (pending) status = pending.level === undefined ? uiT('Ожидание…') :
      uiT('Задано') + ' ' + pending.level + '…';
    else if (!live) status = uiT('Опрос не подтверждён');
    else if (gate || resuming) status = checking && !checked ? uiT('Проверка…') : issue(gate);
    else status = active.note ? uiT(active.note) : uiT('Обновите уровень');
    if (message.textContent !== status) message.textContent = status;
    const next = Math.min(...deadlines.filter(t => t > now));
    if (Number.isFinite(next)) tick = setTimeout(render, next - now + 1);
  }

  // A capability reply started before a gesture or identity loss cannot
  // re-enable a control afterwards. The outer device poll drives renewal.
  async function admission() {
    const token = ++sequence;
    checking = true;
    render();
    let data;
    try { data = await request({device: id}); } catch { data = null; }
    if (token !== sequence || !current()) return;
    checking = false;
    resuming = false;
    checked = Date.now();
    if (data?.ok !== true || data.device !== id || data.enabled !== true || data.reason || data.error ||
        data.busy !== false || !Array.isArray(data.gears) || !data.gears.length ||
        !data.gears.every(item => gears.some(gear => sameGear(item, gear)))) {
      revoke(data?.busy === true ? 'busy' : data?.reason || data?.error || 'unavailable');
    } else {
      rows.forEach(row => {
        row.allowed = data.gears.some(item => sameGear(item, row.gear));
        if (!row.allowed) clear(row);
      });
      if (!rows[selected].allowed) selected = rows.findIndex(row => row.allowed);
      gate = '';
      gateUntil = checked + liveMs;
    }
    render();
  }

  async function begin(level) {
    render();
    const row = rows[selected];
    if (!current() || pending || refresh.disabled ||
        (level !== undefined && (input.disabled || !validLevel(level, row.sample)))) return;
    const {bus, short} = row.gear;
    const op = level === undefined ? 'read' : 'set';
    const job = Array.from(crypto.getRandomValues(new Uint8Array(16)),
      b => b.toString(16).padStart(2, '0')).join('');
    const body = {device: id, op, bus, short: short === null ? 'none' : short, request: job};
    if (op === 'set') body.level = level;
    // Includes broker admission, the 300 s operation and lease return. Never repeat a POST.
    const deadline = Date.now() + 390000;
    sequence++;
    checking = false;
    pending = {level};
    clear(row);
    render();
    // An interrupted POST is ambiguous. Recover exclusively by the same job ID.
    const matches = reply => reply?.ok === true && !reply.error && reply.device === id &&
      reply.job === job && reply.op === op && sameGear(reply, row.gear);
    let data, confirmed = false;
    try { data = await request(null, body); } catch { data = null; }
    while (current() && !pending.rejected && Date.now() < deadline) {
      // Only a matching running job makes a later status GET retryable.
      // The CGI's bare timeout envelope is distinct from a failed job.
      if (matches(data) && data.state === 'running') confirmed = true;
      else if (data !== null && !(confirmed && data?.ok === false &&
          data.error === 'unavailable' && Object.keys(data).length === 2)) break;
      await new Promise(resolve => setTimeout(resolve, pollMs));
      if (!current() || pending.rejected || Date.now() >= deadline) break;
      try { data = await request({device: id, job}); } catch { data = null; }
    }
    if (!current()) return;
    if (!pending.rejected && Date.now() < deadline && matches(data) &&
        data.state === 'done' && verified(data.result, level)) {
      row.sample = data.result;
      row.until = Date.now() + levelMs;
      row.draft = String(row.sample.level);
      row.note = 'Измерено';
    } else {
      row.note = ['csrf', 'unauthorized', 'E_CSRF'].includes(data?.error) ?
        'Сессия устарела, обновите страницу' : 'Нет подтверждения';
    }
    pending = null;
    checked = 0;
    // An exclusive COM lease can pause the MQTT reader for minutes. Keep the
    // correlated result, but require a fresh binding and admission to use it.
    resuming = !mismatch;
    if (liveUntil > Date.now()) admission();
    else render();
  }

  const card = {key, update(live, online) {
    const now = Date.now();
    const sn = live?.controls?.serial;
    mismatch = (live?.device != null && live.device !== id) ||
      (sn != null && String(sn) !== String(serial)) ||
      (live?.poll_location?.addr != null && live.poll_location.addr !== device.address);
    // Use the board's own timestamps for age. Replaying a frozen snapshot
    // must not renew its lease even if the two hosts' clocks are far apart.
    const observed = live?.observed_at ?? live?.ts;
    const age = live?.age_s ?? live?.age ?? (live?.ts != null ? live.ts - observed : 0);
    const ok = online === true && live?.ok === true && live.device === id &&
      live.source === 'cache' && sn != null && !live.errors?.serial && !mismatch &&
      Number.isFinite(observed) && Number.isFinite(age) && age >= 0 && age < liveMs / 1000;
    // A fallback MQTT sample during the COM lease cannot reset the clock
    // for the last cache observation. Its original age counts on every replay.
    if (ok) {
      const until = now + liveMs - age * 1000;
      observationUntil = observed === lastObservation ? Math.min(observationUntil, until) : until;
      lastObservation = observed;
    }
    liveUntil = ok ? observationUntil : 0;
    if (liveUntil <= now) {
      sequence++;
      checking = false;
      checked = 0;
      if (pending) {
        rows.forEach(clear);
        if (mismatch) pending.rejected = true;
      }
      if ((!pending && !resuming) || mismatch) revoke('unavailable');
    } else if (!pending && !checking && now - checked >= pollMs) {
      admission();
      return;
    }
    render();
  }};
  return card;
}

window.mountWbDali = function (host, {device, live, online}) {
  if (!host) return;
  if (!device?.id || device.type !== 'template' || device.template !== 'wb-dali' ||
      !inRange(device.wb_serial, 1, 0xfffffffe)) {
    cards.delete(host);
    host.textContent = 'DALI · ' + uiT('Диагностика');
    return;
  }
  const key = JSON.stringify([device.id, device.wb_serial, device.transport,
    device.host, device.port, device.tcp_port, device.address, device.baudrate, device.stopbits]);
  if (cards.get(host)?.key !== key) cards.set(host, widget(host, key, device));
  cards.get(host).update(live, online);
};
