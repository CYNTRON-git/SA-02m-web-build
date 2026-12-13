/* ═══════════════════════════════════════════════════════════════════════════
   СА-02м  — Шлюз RS-485 → Ethernet
   gateway.js  v1.0.3.32
   ═══════════════════════════════════════════════════════════════════════════ */

'use strict';

(function () {

// ── Constants ─────────────────────────────────────────────────────────────────
const PORTS   = ['COM1', 'COM2', 'COM3', 'COM4', 'COM5'];
const MODES   = [
  { value: 'modbus_tcp',   label: 'Modbus TCP' },
  { value: 'rtu_over_tcp', label: 'RTU over TCP' },
  { value: 'transparent',  label: 'Прозрачный' },
];
const BAUDS     = [1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200];
const PARITIES  = [
  { value: 'none', label: 'Нет (N)' },
  { value: 'even', label: 'Чётный (E)' },
  { value: 'odd',  label: 'Нечётный (O)' },
];
const STOPBITS  = [{ value: 1, label: '1' }, { value: 2, label: '2' }];
const DATABITS  = [7, 8];

// COM1..COM5 → N = 1..5. The field is overwritten only when the operator
// changes the mode select; a stored tcp_port stays until that change.
function _comNumber(port) {
  const idx = PORTS.indexOf(port);
  return idx >= 0 ? idx + 1 : 0;
}

function _defaultTcpPort(port, mode) {
  const n = _comNumber(port);
  if (n < 1) return 502;
  if (mode === 'transparent' || mode === 'rtu_over_tcp') return 4000 + n;
  return 501 + n;
}

function _shownMode(mode) {
  if (mode === 'modbus_tcp' || mode === 'rtu_over_tcp' || mode === 'transparent') return mode;
  return 'modbus_tcp';
}

// Stored mode "disabled" is no longer in the selector. The enable toggle
// stays off; the dropdown may show Modbus TCP. Nothing is written until Save.
function _portToggleOn(cfg) {
  if (!cfg || !cfg.enabled) return false;
  const mode = cfg.mode;
  return mode === 'modbus_tcp' || mode === 'rtu_over_tcp' || mode === 'transparent';
}

// ── State ─────────────────────────────────────────────────────────────────────
let _config      = {};
let _status      = {};
let _activeSub   = 'device';
let _pollTimer   = null;
let _read        = null;
let _configReady = false;
let _configFailed = false;
let _submitting  = false;
let _initialized = false;
let _dirty       = {};

// ── Public API ────────────────────────────────────────────────────────────────
window.gatewayInit = function () {
  _openSubNav();
  if (!_initialized) {
    _initialized = true;
    _buildContentArea();
    _bindSubNavClicks();
  }
  if (_read || _pollTimer) return;
  _configReady = _configFailed = false;
  _selectSub(_activeSub);
  return _pollGateway();
};

function _retireGatewayReads() {
  clearTimeout(_pollTimer);
  _pollTimer = null;
  if (_read) _read.abort();
  _read = null;
}

window.gatewayDestroy = function () {
  _retireGatewayReads();
  _closeSubNav();
};

// ── Sidebar sub-nav management ────────────────────────────────────────────────
function _openSubNav() {
  const sub  = document.getElementById('nav-gateway-sub');
  const item = document.getElementById('nav-gateway');
  if (sub)  sub.classList.add('open');
  if (item) item.classList.add('expanded');
}

function _closeSubNav() {
  const sub  = document.getElementById('nav-gateway-sub');
  const item = document.getElementById('nav-gateway');
  if (sub)  sub.classList.remove('open');
  if (item) item.classList.remove('expanded');
}

function _isSubNavOpen() {
  const sub = document.getElementById('nav-gateway-sub');
  return !!(sub && sub.classList.contains('open'));
}

function _isGatewayTabActive() {
  const pane = document.getElementById('tab-gateway');
  return !!(pane && pane.classList.contains('active'));
}

/** Parent nav click: collapse when gateway tab active and sub-nav already open. */
window.gatewayNavClick = function () {
  if (_isGatewayTabActive() && _isSubNavOpen()) {
    _closeSubNav();
    return true;
  }
  return false;
};

function _bindSubNavClicks() {
  const sub = document.getElementById('nav-gateway-sub');
  if (!sub) return;
  sub.querySelectorAll('[data-gateway-sub]').forEach(el => {
    el.addEventListener('click', function (ev) {
      ev.stopPropagation();
      _selectSub(this.dataset.gatewaySub);
    });
  });
}

function _selectSub(key) {
  _activeSub = key;
  document.querySelectorAll('#nav-gateway-sub [data-gateway-sub]').forEach(el => {
    el.classList.toggle('active', el.dataset.gatewaySub === key);
  });
  const area = document.getElementById('gw-content');
  if (!area) return;
  if (!_configReady) {
    area.textContent = _configFailed ? uiT('Настройки шлюза недоступны. Повторяем запрос…') : uiT('Загрузка настроек');
    return;
  }
  if (key === 'device') {
    _renderDevicePanel(area);
  } else if (PORTS.includes(key)) {
    _renderPortPanel(area, key);
  }
}

// ── Content area skeleton ─────────────────────────────────────────────────────
function _buildContentArea() {
  const pane = document.getElementById('tab-gateway');
  if (!pane) return;
  pane.innerHTML = `
    <div class="page-header">
      <h2 data-i18n="Шлюз RS-485 → Ethernet">Шлюз RS-485 → Ethernet</h2>
      <p data-i18n="Преобразователь интерфейсов RS-485/TCP: Modbus TCP, RTU over TCP, прозрачный режим">Преобразователь интерфейсов RS-485/TCP: Modbus TCP, RTU over TCP, прозрачный режим</p>
    </div>
    <div id="gw-content"></div>`;
  if (window.sa02mI18n && typeof window.sa02mI18n.applyDataI18n === 'function') {
    window.sa02mI18n.applyDataI18n();
  }
}

// ── Device panel ──────────────────────────────────────────────────────────────
// Named `uiT` (not a private alias) on purpose: the i18n-dict-contract gate
// sweeps literals passed to `uiT(...)`, so every visible string in this file is
// mechanically required to have an EN entry in i18n.js from now on.
function uiT(s) {
  return (window.sa02mI18n && window.sa02mI18n.t) ? window.sa02mI18n.t(s) : s;
}

// Config values reach this file from gateway_config.cgi, which returns the YAML
// verbatim on GET — a hand-edited /etc/sa02m-gateway.yaml can therefore carry
// anything. Escape before innerHTML (web-code-rigor.md, Frontend floors):
// escAttr() is app.js's (promoted from here in 1.0.6.39; app.js loads first).

function _gwToggleBtnHtml(active) {
  const on = !!active;
  const label = uiT(on ? 'Остановить' : 'Запустить');
  const cls = on ? 'btn btn-sm hw-io-btn hw-io-to-off' : 'btn btn-sm hw-io-btn hw-io-to-on';
  const title = uiT(on ? 'Остановить шлюз RS-485→Ethernet' : 'Запустить шлюз RS-485→Ethernet');
  return `<button type="button" class="${cls}" id="gw-btn-toggle" title="${title}">${label}</button>`;
}

function _ownershipScopeHtml(port) {
  const state = _status.port_coordinator || {};
  const scope = (state.configured_scopes || {})['/dev/' + port];
  if (!state.available || !Array.isArray(scope)) {
    return `<div class="field-hint warn">${escAttr(port)}: ${uiT('Координатор портов недоступен')}</div>`;
  }
  const whole = scope.length ? `; ${uiT('целиком службы')}: ${scope.map(escAttr).join(', ')}` : '';
  const failed = scope.filter(unit => (state.services || {})[unit]?.phase === 'restore_failed');
  return `<div class="field-hint">${escAttr(port)}: ${uiT('пауза MQTT только на этом порту')}${whole}</div>` +
    (failed.length ? `<div class="field-hint warn">${uiT('Восстановление служб ожидается')}: ${failed.map(escAttr).join(', ')}</div>` : '');
}

function _renderDevicePanel(area) {
  const active = _status.service_active;
  const svcClass = active ? 'badge badge-ok' : 'badge badge-err';
  const svcText = uiT(({ active: 'Активен', inactive: 'Остановлен', activating: 'Запускается',
    deactivating: 'Останавливается', failed: 'Ошибка' })[_status.service_state] || 'Недоступно');

  const activePorts = PORTS.filter(p => _portToggleOn(_config[p]));
  const runningPorts = PORTS.filter(p => {
    const st = (_status.ports || {})[p];
    return st && st.running;
  });

  area.innerHTML = `
    <div class="gw-device-stack">
    <div class="widget">
      <div class="widget-title gw-svc-title">
        <span class="gw-svc-title-label">Шлюз</span>
        <span id="gw-svc-badge" class="${svcClass}">${svcText}</span>
      </div>
      <div class="gw-svc-summary">
        <span class="gw-svc-summary-meta">
          Включено портов: ${activePorts.length} / 5 &nbsp;|&nbsp; Работают: ${runningPorts.length}
        </span>
      </div>
      ${activePorts.map(_ownershipScopeHtml).join('')}
      <div class="btn-group gw-svc-actions">
        ${_gwToggleBtnHtml(active)}
        <button class="btn btn-sm btn-warn" id="gw-btn-restart">Перезапустить</button>
      </div>
    </div>

    <div class="widget">
      <div class="widget-title">Порты</div>
      <table id="gw-ports-table" class="gw-ports-table">
        <thead>
          <tr>
            <th>Порт</th>
            <th>Режим</th>
            <th>TCP</th>
            <th>Бод</th>
            <th>Статус</th>
          </tr>
        </thead>
        <tbody>
          ${PORTS.map(p => {
            const cfg = _config[p] || {};
            const st  = (_status.ports || {})[p] || {};
            const on = _portToggleOn(cfg);
            const shown = _shownMode(cfg.mode);
            const modeLabel = MODES.find(m => m.value === shown)?.label || '—';
            const running = st.running;
            const dot = on
              ? (running ? '<span style="color:var(--green)">●</span>' : '<span style="color:var(--red)">●</span>')
              : '<span style="color:var(--text-dim)">○</span>';
            return `<tr>
              <td><a href="#" class="gw-port-link" data-port="${p}">${p}</a></td>
              <td class="gw-ports-muted">${on ? modeLabel : '—'}</td>
              <td class="gw-ports-muted">${on ? (cfg.tcp_port || _defaultTcpPort(p, shown)) : '—'}</td>
              <td class="gw-ports-muted">${on ? (cfg.baudrate || _defaultPortCfg(p).baudrate) : '—'}</td>
              <td>${dot}</td>
            </tr>`;
          }).join('')}
        </tbody>
      </table>
    </div>
    </div>`;

  area.querySelectorAll('.gw-port-link').forEach(a => {
    a.addEventListener('click', function (ev) {
      ev.preventDefault();
      _selectSub(this.dataset.port);
    });
  });
  area.querySelector('#gw-btn-toggle').onclick = () => _svcCtrl(active ? 'stop' : 'start');
  area.querySelector('#gw-btn-restart').onclick = () => _svcCtrl('restart');
  _syncControls();
}

// ── Port panel ────────────────────────────────────────────────────────────────
function _renderPortPanel(area, port) {
  const cfg  = _config[port] || _defaultPortCfg(port);
  const defaults = _defaultPortCfg(port);
  const st   = (_status.ports || {})[port] || {};
  const mode = _shownMode(cfg.mode);
  const toggleOn = _portToggleOn(cfg);

  const fmbHint = escAttr(uiT('Отвечать локально на WB Fast Modbus probe'));
  area.innerHTML = `
    <div class="widget gw-port-panel">
      <div class="widget-title">${port}</div>
      <div class="gw-port-form-head">
        <span id="gw-status-${port}">${_statusBadgeHtml(st, cfg)}</span>
        <div id="gw-counters-${port}" class="gw-counters">${_countersHtml(st)}</div>
      </div>

      <div id="gw-owner-${port}">${_ownershipScopeHtml(port)}</div>
      <div class="gw-form-rows">

        <div class="gw-form-row">
          <div class="gw-field gw-field--en">
            <label class="gw-field-label" for="gw-en-${port}">Включить порт</label>
            <label class="toggle-inline">
              <input type="checkbox" class="toggle toggle-wide" id="gw-en-${port}"
                     ${toggleOn ? 'checked' : ''}>
            </label>
          </div>

          <label class="gw-field gw-field--mode">
            <span class="gw-field-label">Режим работы</span>
            <select id="gw-mode-${port}" class="gw-field-control">
              ${MODES.map(m =>
                `<option value="${m.value}"${mode === m.value ? ' selected' : ''}>${m.label}</option>`
              ).join('')}
            </select>
          </label>

          <div id="gw-tcp-fields-${port}" class="gw-cond-block">
            <label class="gw-field gw-field--tcp">
              <span class="gw-field-label">TCP-порт</span>
              <input type="number" id="gw-tcpport-${port}" class="gw-field-control"
                     value="${cfg.tcp_port || _defaultTcpPort(port, mode)}" min="1" max="65535">
            </label>
          </div>

          <div id="gw-fmb-field-${port}" class="gw-cond-block${mode === 'modbus_tcp' ? '' : ' gw-block-collapsed'}">
            <div class="gw-field gw-field--fmb">
              <label class="gw-field-label" for="gw-fmb-${port}" title="${fmbHint}">Fast Modbus probe (FC&nbsp;0x47)</label>
              <label class="toggle-inline">
                <input type="checkbox" class="toggle toggle-wide" id="gw-fmb-${port}"
                       ${cfg.fast_modbus_probe !== false ? 'checked' : ''}>
              </label>
            </div>
          </div>
        </div>

        <div class="gw-form-row">
          <label class="gw-field gw-field--baud">
            <span class="gw-field-label">Скорость (бод)</span>
            <select id="gw-baud-${port}" class="gw-field-control">
              ${BAUDS.map(b =>
                `<option value="${b}"${parseInt(cfg.baudrate ?? defaults.baudrate) === b ? ' selected' : ''}>${b}</option>`
              ).join('')}
            </select>
          </label>

          <label class="gw-field gw-field--data">
            <span class="gw-field-label">Биты данных</span>
            <select id="gw-data-${port}" class="gw-field-control">
              ${DATABITS.map(d =>
                `<option value="${d}"${parseInt(cfg.databits ?? defaults.databits) === d ? ' selected' : ''}>${d}</option>`
              ).join('')}
            </select>
          </label>

          <label class="gw-field gw-field--parity">
            <span class="gw-field-label">Чётность</span>
            <select id="gw-parity-${port}" class="gw-field-control">
              ${PARITIES.map(p =>
                `<option value="${p.value}"${cfg.parity === p.value ? ' selected' : ''}>${p.label}</option>`
              ).join('')}
            </select>
          </label>

          <label class="gw-field gw-field--stop">
            <span class="gw-field-label">Стоп-биты</span>
            <select id="gw-stop-${port}" class="gw-field-control">
              ${STOPBITS.map(s =>
                `<option value="${s.value}"${parseInt(cfg.stopbits) === s.value ? ' selected' : ''}>${s.label}</option>`
              ).join('')}
            </select>
          </label>
        </div>

        <div id="gw-access-warn-${port}" class="field-hint warn gw-access-warn${_accessWarnNeeded(cfg) ? '' : ' gw-block-collapsed'}">
          ${uiT('Внимание: включённый порт принимает подключения с любого компьютера в сети — без пароля. Ограничьте доступ полем «Разрешённые адреса» ниже.')}
        </div>

        <div class="gw-form-row">
          <label class="gw-field gw-field--bind">
            <span class="gw-field-label">${uiT('Адрес прослушивания')}</span>
            <input type="text" id="gw-bind-${port}" class="gw-field-control"
                   value="${escAttr(cfg.bind || '0.0.0.0')}" placeholder="0.0.0.0"
                   title="${escAttr(uiT('0.0.0.0 — все сетевые интерфейсы платы'))}">
          </label>

          <label class="gw-field gw-field--allow">
            <span class="gw-field-label">${uiT('Разрешённые адреса')}</span>
            <input type="text" id="gw-allow-${port}" class="gw-field-control"
                   value="${escAttr((cfg.allow_from || []).join(', '))}"
                   placeholder="192.168.1.10, 192.168.2.0/24"
                   title="${escAttr(uiT('Пусто — подключаться может любой. Через запятую: адреса и диапазоны, которым разрешено подключаться к этому порту.'))}">
          </label>
        </div>

        <p class="field-hint">${uiT('0.0.0.0 — все сетевые интерфейсы платы')}</p>
        <p class="field-hint">${uiT('Пусто — подключаться может любой. Через запятую: адреса и диапазоны, которым разрешено подключаться к этому порту.')}</p>

      </div>

      <div class="gw-save-row">
        <span id="gw-save-status-${port}" class="gw-save-status"></span>
        <button class="btn btn-sm" id="gw-reset-btn-${port}">Сбросить</button>
        <button class="btn btn-primary" id="gw-save-btn-${port}">Сохранить</button>
      </div>
    </div>`;

  const modeEl = area.querySelector(`#gw-mode-${port}`);
  modeEl.addEventListener('change', () => _onModeChange(port));

  area.querySelector(`#gw-save-btn-${port}`).addEventListener('click', () => _savePort(port));
  area.querySelector(`#gw-reset-btn-${port}`).addEventListener('click', () => {
    delete _dirty[port];
    const a = document.getElementById('gw-content');
    if (a) _renderPortPanel(a, port);
  });

  const fields = ['gw-en-', 'gw-tcpport-', 'gw-fmb-', 'gw-baud-', 'gw-parity-', 'gw-stop-',
                  'gw-data-', 'gw-bind-', 'gw-allow-'];
  fields.forEach(prefix => {
    const el = area.querySelector(`#${prefix}${port}`);
    if (el) el.addEventListener('change', () => { _dirty[port] = true; });
  });

  // The warning belongs at the MOMENT of enabling, not only on the next reload:
  // the operator is told what the port will accept while deciding to open it.
  ['gw-en-', 'gw-allow-', 'gw-bind-'].forEach(prefix => {
    const el = area.querySelector(`#${prefix}${port}`);
    if (el) el.addEventListener('change', () => _updateAccessWarn(port));
  });
  _syncControls();
}

// True when this port will accept connections from anyone on the network:
// enabled, actually serving a TCP mode, not bound to loopback, and with no
// allow-list narrowing it. A loopback bind is the one address that makes the
// port unreachable from the network, so warning there would be untrue — and a
// warning that cries wolf is one the operator stops reading.
// Behaviour pinned by gateway-acl-contract (cases 16-23), which runs THIS
// function, extracted from the shipped file.
function _accessWarnNeeded(cfg) {
  const bind = String(cfg.bind == null ? '' : cfg.bind).trim() || '0.0.0.0';
  const loopback = /^127\./.test(bind) || bind === '::1';
  return !!cfg.enabled && (cfg.mode || 'disabled') !== 'disabled'
         && !loopback
         && !_allowListRestricts(cfg.allow_from);
}

// An allow-list entry that narrows nothing. The daemon parses every entry with
// `ipaddress.ip_network(entry, strict=False)` (serial_gateway.py
// `_parse_allow_from`) and admits a peer with `addr in net`, so the prefix
// LENGTH decides: any /0 covers its whole address family, whatever the entry
// looks like — `0.0.0.0/0`, `::/0`, the netmask spelling `0.0.0.0/0.0.0.0`, and
// the host forms strict=False normalises (`192.168.1.10/0` -> `0.0.0.0/0`).
// A bare address carries no prefix and is a single host (`0.0.0.0` -> /32),
// which restricts. Keeping this identical to the daemon's notion of
// "restricted" is the point of the function: a panel calling a wide-open list
// restricted tells the operator exactly the lie the warning exists to prevent.
function _allowEntryIsOpen(entry) {
  const s = String(entry == null ? '' : entry).trim();
  const slash = s.indexOf('/');
  if (slash < 0) return false;
  const prefix = s.slice(slash + 1).trim();
  if (/^[0-9]+$/.test(prefix)) return parseInt(prefix, 10) === 0;
  return /^0+\.0+\.0+\.0+$/.test(prefix);
}

// True only when the list really narrows access: non-empty AND with no entry
// that admits everyone. One wide-open entry opens the port whatever else the
// list holds — the daemon accepts a peer matching ANY entry.
function _allowListRestricts(list) {
  if (!list || !list.length) return false;
  return !Array.prototype.some.call(list, _allowEntryIsOpen);
}

function _updateAccessWarn(port) {
  const area = document.getElementById('gw-content');
  if (!area) return;
  const box = area.querySelector(`#gw-access-warn-${port}`);
  if (!box) return;
  const enabled = area.querySelector(`#gw-en-${port}`)?.checked === true;
  const mode    = area.querySelector(`#gw-mode-${port}`)?.value || 'disabled';
  const bind    = area.querySelector(`#gw-bind-${port}`)?.value;
  const allow   = _parseAllowInput(area.querySelector(`#gw-allow-${port}`)?.value);
  box.classList.toggle('gw-block-collapsed',
                       !_accessWarnNeeded({ enabled, mode, bind, allow_from: allow }));
}

// Comma- or whitespace-separated input → list. Validation belongs to the
// endpoint and the daemon (both refuse a malformed entry rather than dropping
// it); this only splits.
function _parseAllowInput(raw) {
  return String(raw || '').split(/[\s,]+/).filter(Boolean);
}

function _onModeChange(port) {
  const area = document.getElementById('gw-content');
  if (!area) return;
  const mode = area.querySelector(`#gw-mode-${port}`)?.value || 'modbus_tcp';
  const tcpDiv = area.querySelector(`#gw-tcp-fields-${port}`);
  const fmbDiv = area.querySelector(`#gw-fmb-field-${port}`);
  if (tcpDiv) tcpDiv.classList.remove('gw-block-collapsed');
  if (fmbDiv) fmbDiv.classList.toggle('gw-block-collapsed', mode !== 'modbus_tcp');
  const portEl = area.querySelector(`#gw-tcpport-${port}`);
  if (portEl) portEl.value = String(_defaultTcpPort(port, mode));
  _updateAccessWarn(port);
  _dirty[port] = true;
}

// ── Save port ─────────────────────────────────────────────────────────────────
function _syncControls() {
  document.querySelectorAll('#gw-content button, #gw-content input, #gw-content select').forEach(el => {
    const service = el.id === 'gw-btn-toggle' || el.id === 'gw-btn-restart';
    el.disabled = _submitting || !_configReady || (service && typeof _status.service_active !== 'boolean');
  });
}

async function _savePort(port) {
  if (_submitting || !_configReady) return;
  const cfg = _readFormCfg(port);
  if (!cfg) return;

  _submitting = true;
  _retireGatewayReads();
  _syncControls();
  const statusEl = document.getElementById(`gw-save-status-${port}`);
  if (statusEl) { statusEl.textContent = 'Сохранение'; statusEl.style.color = 'var(--text-sec)'; }

  try {
    const resp = await fetchWithTimeout('cgi-bin/gateway_config.cgi', {
      method: 'POST',
      headers: withCsrfHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ ports: { ..._config, [port]: cfg } }),
    }, 25000);
    if (!resp.ok) throw new Error('HTTP ' + resp.status);
    const data = await resp.json();
    if (data.ok) {
      // The next port save submits the whole map, including this port.
      // Keep only confirmed settings in that map.
      _config[port] = cfg;
      delete _dirty[port];
      if (_configReady && _isGatewayTabActive()) {
        if (_activeSub === port && !statusEl?.isConnected) _selectSub(port);
        _refreshActivePanel();
        _updateSubNavDots();
      }
      if (statusEl) { statusEl.textContent = 'Сохранено'; statusEl.style.color = 'var(--green)'; }
      if (typeof toast === 'function') toast(`${port} сохранён`, 'ok');
    } else {
      if (statusEl) { statusEl.textContent = 'Ошибка: ' + (data.error || '?'); statusEl.style.color = 'var(--red)'; }
    }
  } catch (e) {
    // The controller might have applied the write before losing the reply.
    // Read it back before another full-map save can overwrite the result.
    if (typeof toast === 'function') toast(uiT('Ошибка соединения с устройством'), 'error');
    if (_isGatewayTabActive()) {
      _retireGatewayReads();
      _configReady = false;
      _configFailed = true;
      _selectSub(_activeSub);
      _queuePoll(1200);
    }
  } finally {
    _submitting = false;
    _syncControls();
    // Reentry during the save deferred the initial load. Only a read
    // started after the reply can be trusted for the next full-map write.
    if (_isGatewayTabActive() && !_pollTimer) _pollGateway();
  }
}

function _readFormCfg(port) {
  const getVal = id => document.getElementById(id)?.value;
  const getChk = id => document.getElementById(id)?.checked ?? false;
  const defs = _defaultPortCfg(port);
  const mode = getVal(`gw-mode-${port}`) || 'modbus_tcp';
  return {
    enabled:           getChk(`gw-en-${port}`),
    mode,
    tcp_port:          parseInt(getVal(`gw-tcpport-${port}`)) || _defaultTcpPort(port, mode),
    baudrate:          parseInt(getVal(`gw-baud-${port}`)) || defs.baudrate,
    parity:            getVal(`gw-parity-${port}`) || 'none',
    stopbits:          parseInt(getVal(`gw-stop-${port}`)) || defs.stopbits,
    databits:          parseInt(getVal(`gw-data-${port}`)) || 8,
    fast_modbus_probe: getChk(`gw-fmb-${port}`),
    // Carried on every save: gateway_config.cgi rewrites the whole per-port map,
    // so a key the panel does not send is erased from /etc/sa02m-gateway.yaml.
    bind:              (getVal(`gw-bind-${port}`) || '').trim() || '0.0.0.0',
    allow_from:        _parseAllowInput(getVal(`gw-allow-${port}`)),
  };
}

// ── Service control ────────────────────────────────────────────────────────────
async function _svcCtrl(action) {
  if (_submitting || !_configReady) return;
  _submitting = true;
  _retireGatewayReads();
  _syncControls();
  try {
    const resp = await fetchWithTimeout('cgi-bin/gateway_ctrl.cgi', {
      method: 'POST',
      headers: withCsrfHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ action }),
    }, 25000);
    if (!resp.ok) throw new Error('HTTP ' + resp.status);
    const data = await resp.json();
    if (data.ok) {
      if (typeof toast === 'function') toast(`Команда «${action}» выполнена`, 'ok');
    } else {
      if (typeof toast === 'function') toast(`Ошибка: ${data.error || '?'}`, 'error');
    }
  } catch (e) {
    if (typeof toast === 'function') toast('Сетевая ошибка: ' + e.message, 'error');
  } finally {
    // Reopening the tab during a command may have started another old GET.
    // Never choose Start/Stop from a status captured before the reply.
    _retireGatewayReads();
    _status = {stale: true, ports: {}};
    _submitting = false;
    _syncControls();
    if (_isGatewayTabActive()) {
      if (_configReady) _refreshActivePanel();
      _updateSubNavDots();
      _pollGateway();
    }
  }
}

// ── Load / refresh ─────────────────────────────────────────────────────────────
async function _readGateway(file, signal) {
  const resp = await fetchWithTimeout('cgi-bin/' + file, {cache: 'no-store', signal}, 8000);
  if (!resp.ok) throw new Error('HTTP ' + resp.status);
  const data = await resp.json();
  // A YAML read failure returns both error and an empty ports map. Do not
  // let a save of those defaults replace all five configured ports.
  if (!data || data.error || !data.ports || typeof data.ports !== 'object' || Array.isArray(data.ports)) {
    throw new Error('Invalid gateway data');
  }
  return data;
}

async function _pollGateway() {
  if (_read || _submitting || !_isGatewayTabActive()) return;
  const controller = new AbortController();
  _read = controller;
  try {
    const [config, status] = await Promise.all([
      _configReady ? null : _readGateway('gateway_config.cgi', controller.signal).catch(() => null),
      _readGateway('gateway_status.cgi', controller.signal).catch(() => null)
    ]);
    if (_read !== controller) return;
    _status = status || {stale: true, ports: {}};
    if (!_configReady) {
      _configFailed = !config;
      if (config) {
        _config = config.ports;
        for (const p of PORTS) {
          if (!_config[p]) _config[p] = _defaultPortCfg(p);
        }
        _configReady = true;
      }
      _selectSub(_activeSub);
    } else {
      _refreshActivePanel();
    }
    _updateSubNavDots();
  } finally {
    if (_read === controller) {
      _read = null;
      _queuePoll(5000);
    }
  }
}

function _refreshActivePanel() {
  const area = document.getElementById('gw-content');
  if (!area) return;
  if (_activeSub === 'device') {
    _renderDevicePanel(area);
  } else if (PORTS.includes(_activeSub)) {
    const countersEl = document.getElementById(`gw-counters-${_activeSub}`);
    const badge = document.getElementById(`gw-status-${_activeSub}`);
    const owner = document.getElementById(`gw-owner-${_activeSub}`);
    const st = (_status.ports || {})[_activeSub] || {};
    if (badge) badge.innerHTML = _statusBadgeHtml(st, _config[_activeSub]);
    if (owner) owner.innerHTML = _ownershipScopeHtml(_activeSub);
    if (countersEl) countersEl.innerHTML = _countersHtml(st);
  }
}

function _queuePoll(delay) {
  clearTimeout(_pollTimer);
  _pollTimer = setTimeout(() => {
    _pollTimer = null;
    _pollGateway();
  }, delay);
}

// ── Sub-nav dot badges ─────────────────────────────────────────────────────────
function _updateSubNavDots() {
  const portStatus = _status.ports || {};
  for (const port of PORTS) {
    const dot = document.getElementById(`gwdot-${port}`);
    if (!dot) continue;
    const st  = portStatus[port];
    const cfg = _config[port];
    if (!_configReady || _status.stale || !_portToggleOn(cfg)) {
      dot.textContent = '';
      dot.className = 'gw-sub-dot';
    } else if (st && st.running) {
      dot.textContent = '●';
      dot.className = 'gw-sub-dot gw-sub-dot-ok';
    } else {
      dot.textContent = '●';
      dot.className = 'gw-sub-dot gw-sub-dot-err';
    }
  }
}

// ── Status helpers ────────────────────────────────────────────────────────────
function _statusBadgeHtml(st, cfg) {
  if (!_portToggleOn(cfg)) {
    return '<span class="badge badge-unk">Отключён</span>';
  }
  if (_status.stale) return `<span class="badge badge-unk">${uiT('Данные устарели')}</span>`;
  if (st && st.running) {
    const modeLabel = MODES.find(m => m.value === cfg.mode)?.label || cfg.mode;
    return `<span class="badge badge-ok">Работает</span>
            <span class="badge" style="background:var(--bg-panel);color:var(--text-sec);border:1px solid var(--border)">
              ${modeLabel}&nbsp;:${cfg.tcp_port || '?'}</span>`;
  }
  const err = st && st.last_error ? ` — ${escAttr(st.last_error)}` : '';
  return `<span class="badge badge-err">Остановлен${err}</span>`;
}

function _countersHtml(st) {
  if (!st || !st.running) return '';
  const fmtBytes = b => {
    b = parseInt(b) || 0;
    if (b >= 1048576) return (b / 1048576).toFixed(1) + ' МБ';
    if (b >= 1024)    return (b / 1024).toFixed(0) + ' КБ';
    return b + ' Б';
  };
  return `<span style="display:flex;gap:10px;font-size:.78rem;color:var(--text-sec);flex-wrap:wrap">
    <span>Клиентов: <b style="color:var(--text)">${st.tcp_clients ?? 0}</b></span>
    <span>TX: <b style="color:var(--text)">${fmtBytes(st.bytes_tx)}</b></span>
    <span>RX: <b style="color:var(--text)">${fmtBytes(st.bytes_rx)}</b></span>
    <span>Запросов: <b style="color:var(--text)">${st.requests ?? 0}</b></span>
    ${st.errors > 0 ? `<span style="color:var(--red)">Ошибок: <b>${st.errors}</b></span>` : ''}
  </span>`;
}

// ── Defaults ──────────────────────────────────────────────────────────────────
function _defaultPortCfg(port) {
  const highSpeed = port === 'COM4' || port === 'COM5';
  return {
    enabled: false,
    mode: 'modbus_tcp',
    tcp_port: _defaultTcpPort(port, 'modbus_tcp'),
    baudrate: highSpeed ? 115200 : 19200,
    parity: 'none',
    stopbits: 1,
    databits: 8,
    fast_modbus_probe: true,
    // Network access: all interfaces, no IP filtering — the behaviour every
    // release before 1.0.6.24 had, kept as the default on purpose so an
    // existing SCADA client does not lose its connection to an update.
    bind: '0.0.0.0',
    allow_from: [],
  };
}

})();
