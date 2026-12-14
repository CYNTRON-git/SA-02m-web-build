#!/usr/bin/env node
// comment-mutation-proof-exempt: behavioural test — the shipped panel produces requests; the real CGI parses them and dispatches to a recording controller stub.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

const web = fileURLToPath(new URL('../../www/network_config/', import.meta.url));
const source = readFileSync(join(web, 'static/js/app/status.js'), 'utf8');
const check = {
  deployed_version: '1.0.8.7', remote_version: '1.0.8.8', remote_commit: 'a'.repeat(40),
  update_available: true, selection: 'b'.repeat(64), error: ''
};
const valid = { version: check.remote_version, signature_ok: true, compatible: true };
const settle = () => new Promise(resolve => setImmediate(resolve));

function panel() {
  const nodes = new Map();
  function el(id) {
    if (!nodes.has(id)) nodes.set(id, { style: {}, classList: { add() {}, remove() {} }, setAttribute() {} });
    return nodes.get(id);
  }
  const requests = [];
  const ui = {
    window: {}, document: { getElementById: el },
    setText(id, text) { el(id).textContent = text; },
    uiT: s => s, toast() {}, withCsrfHeaders: headers => headers || {}
  };
  vm.runInNewContext(source, ui);
  ui.fetchWithTimeout = (url, init) => {
    requests.push({url, ...init});
    return new Promise(() => {});
  };
  return { ui, el, requests };
}

function dispatch(req, operation) {
  assert.equal(req.url, 'cgi-bin/web_update_apply.cgi');
  assert.equal(req.method, 'POST');
  const tmp = mkdtempSync(join(tmpdir(), 'sa02m-update-ui-'));
  try {
    // Use only a scratch session and a recording stub. No system service is started.
    writeFileSync(join(tmp, 'check.json'), JSON.stringify({
      ...check, checked_at: new Date().toISOString().replace(/\.\d+Z$/, 'Z')
    }));
    writeFileSync(join(tmp, 'systemctl'), '#!/bin/sh\nexit 1\n', { mode: 0o700 });
    writeFileSync(join(tmp, 'sudo'), '#!/bin/sh\nprintf "%s" "$*" > "$SA02M_SESSION_DIR/call"\necho \'{"ok":true,"http_status":202}\'\n',
      { mode: 0o700 });
    const result = execFileSync('bash', ['-ec', `
      . cgi-bin/lib_web_auth.sh
      tok=$(web_session_create admin)
      export HTTP_COOKIE="session_token=$tok"
      export HTTP_X_SA02M_CSRF="$(web_csrf_token_for_session "$tok")"
      exec bash "$1"
    `, 'test', req.url], {
      cwd: web, input: req.body || '', encoding: 'utf8', timeout: 10000,
      env: {
        ...process.env, PATH: tmp + ':' + process.env.PATH, SA02M_SESSION_DIR: join(tmp, 'sessions'),
        SA02M_WEB_BUILD_STATEDIR: tmp, SA02M_UPDATE_STATEDIR: tmp,
        REQUEST_METHOD: req.method, CONTENT_TYPE: req.headers['Content-Type'] || '',
        HTTP_X_SA02M_UPDATE: req.headers['X-SA02M-Update'] || '',
        CONTENT_LENGTH: String(Buffer.byteLength(req.body || ''))
      }
    });
    assert.match(result, /Status: 202 Accepted/);
    assert.equal(readFileSync(join(tmp, 'sessions/call'), 'utf8'),
      '-n /usr/local/libexec/sa02m-update-control ' + operation);
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
}

test('file confirmation travels from the panel through the real CGI to apply', () => {
  const { ui, requests } = panel();
  ui.applyOfflineInspectUI(valid, { ok: true });
  ui.applyOfflineUpdate();
  ui.applyOfflineUpdate();
  assert.equal(requests.length, 1);
  dispatch(requests[0], 'apply ' + valid.version);
});

test('an uploaded package survives a panel reload and waits for confirmation', async () => {
  const { ui, el } = panel();
  ui.fetchWithTimeout = async () => ({
    ok: true, json: async () => ({stage: 'uploaded', status: 'idle'}),
    text: async () => JSON.stringify({ok: true, inspect: valid})
  });
  let polls = 0;
  ui._webUpdStartPolling = () => { polls++; };
  ui.probeOfflineUpdateCapability();
  await settle();
  assert.equal(polls, 0);
  assert.equal(el('web-upd-file-apply-btn').disabled, false);
  assert.equal(el('web-upd-file-pick-btn').disabled, false);
  assert.equal(ui._webUpdIsBusy({stage: 'validating'}), true);
});

test('incomplete or rejected inspections cannot launch a file update', () => {
  for (const inspect of [{}, { ...valid, signature_ok: false }, { ...valid, compatible: false },
                         { ...valid, version: '' }, { ...valid, compatible: undefined }]) {
    const { ui, el, requests } = panel();
    ui.applyOfflineInspectUI(inspect, { ok: true });
    assert.equal(el('web-upd-file-apply-btn').disabled, true);
    ui.applyOfflineUpdate();
    assert.equal(requests.length, 0);
  }
});

test('the displayed source and selection come from the same check, including legacy replies', () => {
  for (const [origin, label] of [['site', 'cyntron.ru'], ['github', 'GitHub'], [undefined, '—']]) {
    const { ui, el, requests } = panel();
    ui.applyWebUpdateCheckUI({ ...check, source: origin, selection: origin && check.selection });
    assert.equal(el('web-upd-source').textContent, label);
    ui.applyWebUpdate();
    assert.equal(requests.length, 1);
    assert.equal(requests[0].headers['X-SA02M-Update'], origin && check.selection);
    assert.equal(requests[0].body, undefined);
    dispatch(requests[0], origin ? 'online ' + check.selection : 'online');
  }
});

test('an error overrides even a newer remote version with a commit', () => {
  for (const error of ['invalid_catalog', 'incompatible_update', 'network_or_git_failed', 'unknown']) {
    const { ui, el, requests } = panel();
    ui.applyWebUpdateCheckUI({ ...check, source: 'site' });
    assert.equal(el('web-upd-apply-btn').disabled, false);
    ui.applyWebUpdateCheckUI({ ...check, source: 'site', error });
    assert.equal(el('web-upd-apply-btn').disabled, true);
    assert.ok(el('web-upd-status').textContent);
    ui.applyWebUpdate();
    assert.equal(requests.length, 0);
  }
});

test('a malformed selection cannot silently fall back to the unbound request', () => {
  const { ui, requests } = panel();
  ui.applyWebUpdateCheckUI({ ...check, source: 'site', selection: 'invalid' });
  ui.applyWebUpdate();
  assert.equal(requests.length, 0);
});

test('a later failed inspection clears the previous file', async () => {
  const { ui, el, requests } = panel();
  const recordRequest = ui.fetchWithTimeout;
  ui.applyOfflineInspectUI(valid, {ok: true});
  ui.fetchWithTimeout = async () => ({
    ok: true, json: async () => ({stage: 'idle'}),
    text: async () => JSON.stringify({ok: false, error_code: 'E_SIG'})
  });
  ui.probeOfflineUpdateCapability();
  await settle();
  assert.equal(el('web-upd-inspect').hidden, true);
  assert.equal(el('web-upd-file-apply-btn').disabled, true);
  assert.equal(el('web-upd-file-pick-btn').disabled, false);
  ui.fetchWithTimeout = recordRequest;
  ui.applyOfflineUpdate();
  assert.equal(requests.length, 0);
});

test('a late cached response cannot overwrite a failed manual check', async () => {
  const { ui, el } = panel();
  let resolveCache;
  ui.fetchWithTimeout = (url, init) => init.method === 'POST'
    ? Promise.reject(new Error('offline'))
    : new Promise(resolve => { resolveCache = resolve; });
  ui.applyWebUpdateCheckUI({ ...check, source: 'site' });
  ui.loadWebUpdateStatus();
  ui.checkWebUpdatesManual();
  await settle();
  resolveCache({json: async () => ({ ...check, source: 'github' })});
  await settle();
  assert.equal(ui.webUpdShouldPostApply(), false);
  assert.equal(el('web-upd-status').textContent, 'Проверка не удалась.');
});

test('a confirmed cancellation clears the file and ends polling without reporting failure', async () => {
  const { ui, el } = panel();
  ui.applyOfflineInspectUI(valid, {ok: true});
  ui.fetchWithTimeout = async () => ({ ok: true, json: async () => ({stage: 'cancelled', status: 'idle'}) });
  ui.cancelOfflineUpdate();
  await settle();
  assert.equal(el('web-upd-status').textContent, 'Обновление отменено');
  assert.equal(el('web-upd-inspect').hidden, true);
  assert.equal(el('web-upd-file-apply-btn').disabled, true);
  assert.equal(ui._webUpdPollTimer, null);
});

const accepted = { ok: true, status: 'running', stage: 'validating', transaction_id: 'new-install' };
const done = { ...accepted, stage: 'done', status: 'done', result: 'success', operation: 'update',
  target_version: valid.version, installed_version: valid.version };

function installation(replies, store = new Map(), start = accepted) {
  const {ui, el} = panel();
  const notices = [];
  const timers = [];
  ui.location = {pathname: '/controller/index.html'};
  ui.sessionStorage = {
    getItem: key => store.get(key), setItem: (key, value) => store.set(key, value),
    removeItem: key => store.delete(key)
  };
  ui.toast = text => notices.push(text);
  ui.setTimeout = (callback, ms) => { timers.push({callback, ms}); return timers.length; };
  ui.clearTimeout = () => {};
  ui.fetchWithTimeout = async (url, init) => {
    if (url.endsWith('web_update_upload.cgi')) return {ok: true, text: async () => '{"ok":false}'};
    const post = init.method === 'POST';
    const packet = post ? start : replies.shift();
    if (!packet) throw new Error('connection lost during restart');
    return { ok: true, status: post ? 202 : 200, json: async () => packet };
  };
  ui.applyWebUpdateCheckUI({ ...check, source: 'site' });
  return {ui, notices, timers, status: () => el('web-upd-status').textContent};
}

test('only the accepted transaction and verified installation may finish successfully', async () => {
  for (const file of [true, false]) {
    const {ui, notices, timers, status} = installation([done]);
    if (file) {
      ui.applyOfflineInspectUI(valid, {ok: true});
      ui.applyOfflineUpdate();
    } else {
      ui.applyWebUpdate();
      ui.applyWebUpdateCheckUI({...check, remote_version: '1.0.8.9', source: 'github'});
    }
    await settle();
    assert.match(status(), /Обновление установлено/);
    assert.ok(notices.includes('Обновление применено успешно'));
    assert.deepEqual(timers.map(t => t.ms), [5000]);
  }
});

test('old, incomplete, failed or contradictory results never show success or trigger reload', async () => {
  for (const diff of [
    {transaction_id: 'previous'}, {transaction_id: undefined}, {installed_version: '1.0.8.7'},
    {installed_version: undefined}, {target_version: undefined}, {target_version: '1.0.8.9'},
    {target_version: '1.0.8.9', installed_version: '1.0.8.9'}, {result: 'pending'},
    {stage: 'verifying'}, {operation: 'factory_reset'}, {stale: true}, {ok: false}
  ]) {
    const {ui, notices, timers, status} = installation([{ ...done, ...diff }]);
    ui.applyWebUpdate();
    await settle();
    assert.doesNotMatch(status(), /Обновление установлено/, JSON.stringify(diff));
    assert.ok(!notices.includes('Обновление применено успешно'));
    assert.ok(!timers.some(t => t.ms === 5000));
  }
});

test('a file install cannot claim a different release or an unrelated POST result', async () => {
  for (const start of [accepted, {ok: true, status: 'running'}, {...done, ok: false}]) {
    const {ui, notices, status} = installation([done], new Map(), start);
    ui.applyOfflineInspectUI({ ...valid, version: '1.0.8.9' }, {ok: true});
    ui.applyOfflineUpdate();
    await settle();
    assert.doesNotMatch(status(), /Обновление установлено/);
    assert.ok(!notices.includes('Обновление применено успешно'));
  }
});

test('a legacy completion without a receipt is unconfirmed', async () => {
  const {ui, status} = installation([{status: 'done'}], new Map(), {ok: true, status: 'running'});
  ui.applyWebUpdate();
  await settle();
  assert.match(status(), /Установка не подтверждена/);
});

test('loss of connection retains the accepted ID and version across a page reload', async () => {
  for (const id of ['new-install', 'previous']) {
    const store = new Map();
    const first = installation([null], store);
    first.ui.applyWebUpdate();
    await settle();
    assert.match(first.status(), /Повторное подключение/);
    assert.ok(store.size > 0);
    const resumed = installation([{...done, transaction_id: id}], store);
    resumed.ui.probeOfflineUpdateCapability();
    await settle();
    assert.equal(resumed.notices.includes('Обновление применено успешно'), id === 'new-install');
    assert.equal(store.size, 0);
  }
});

test('rollback and interruption keep their own explanations after reconnect', async () => {
  for (const [stage, label] of [['rolled_back', /Выполнен откат/], ['verifying', /Обновление прервано/]]) {
    const result = { ...accepted, status: 'error', stage, stale: stage === 'verifying' };
    const {ui, timers, status} = installation([null, result]);
    ui.applyWebUpdate();
    await settle();
    assert.match(status(), /Повторное подключение/);
    timers.shift().callback();
    await settle();
    assert.match(status(), label);
  }
});

test('an available GitHub checkout explicitly warns about the unsigned install', () => {
  const {ui, el} = panel();
  ui.applyWebUpdateCheckUI({...check, source:'github'});
  assert.match(el('web-upd-status').textContent, /GitHub.*коммит.*без подписи.*\.sa02m/);
  ui.applyWebUpdateCheckUI({...check, source:'site'});
  assert.doesNotMatch(el('web-upd-status').textContent, /без подписи/);
});

test('a still-running launcher cannot report success before the final readback', async () => {
  const {ui, notices, status, timers} = installation([{...done, status: 'running'}, done]);
  ui.applyWebUpdate();
  await settle();
  assert.doesNotMatch(status(), /Обновление установлено/);
  assert.equal(notices.length, 0);
  timers.shift().callback();
  await settle();
  assert.match(status(), /Обновление установлено/);
});

test('a lost launch response never accepts the previous completed operation', async () => {
  const {ui, status, notices, timers} = installation([done], new Map(), null);
  ui.applyWebUpdate();
  await settle();
  timers.shift().callback();
  await settle();
  assert.doesNotMatch(status(), /Обновление установлено/);
  assert.ok(!notices.includes('Обновление применено успешно'));
  assert.equal(timers.length, 0);
});

test('after a successful install the check CGI stops offering the cached release', () => {
  const tmp = mkdtempSync(join(tmpdir(), 'sa02m-updated-'));
  try {
    writeFileSync(join(tmp, 'check.json'), JSON.stringify({ ...check, source: 'site' }));
    writeFileSync(join(tmp, 'VERSION'), '# actual\n' + check.remote_version + '\n');
    const output = execFileSync('bash', ['-ec', `
      . cgi-bin/lib_web_auth.sh
      tok=$(web_session_create admin)
      export HTTP_COOKIE="session_token=$tok"
      exec bash cgi-bin/web_update_check.cgi
    `], {
      cwd: web, encoding: 'utf8', timeout: 10000,
      env: { ...process.env, REQUEST_METHOD: 'GET', SA02M_SESSION_DIR: join(tmp, 'sessions'),
        SA02M_WEB_VERSION_FILE: join(tmp, 'VERSION'), SA02M_WEB_BUILD_STATEDIR: tmp }
    });
    const current = JSON.parse(output.split(/\r?\n\r?\n/)[1]);
    assert.equal(current.deployed_version, check.remote_version);
    assert.equal(current.update_available, null);
    assert.equal(current.selection, undefined);
    assert.equal(current.remote_version, null);
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
});

test('a file runner must exit before its recorded success is reported', async () => {
  const {ui, notices, status, timers} = installation([{...done, runner_alive: true}, {...done, runner_alive: false}]);
  ui.applyWebUpdate();
  await settle();
  assert.equal(notices.length, 0);
  assert.doesNotMatch(status(), /Обновление установлено/);
  timers.shift().callback();
  await settle();
  assert.match(status(), /Обновление установлено/);
});

test('SA135 file percentages stay within installation until the release is confirmed', async () => {
  const applying = (progress_pct, files_done, files_total = 1111) =>
    ({ ...accepted, stage: 'applying', progress_pct, files_done, files_total });
  const trace = [
    [{ ...accepted, stage: 'backing_up', progress_pct: 25 }, 25],
    [applying(35, 0, 0), 35],
    [applying(0, 0), 35],
    [applying(8, 92), 39],
    [applying(20, 229), 45],
    [applying(null, 1110), 83],
    [applying(100, 1111), 84],
    [{ ...accepted, stage: 'verifying', progress_pct: 85 }, 85],
    [{ ...accepted, stage: 'committing', progress_pct: 95 }, 95],
    [{ ...done, runner_alive: true, progress_pct: 100 }, 95],
    [done, 100]
  ];
  const { ui, timers, notices, status } = installation(trace.map(([reply]) => reply));
  const field = ui.document.getElementById;
  ui.applyWebUpdate();
  for (const [index, [reply, pct]] of trace.entries()) {
    if (index) timers.shift().callback();
    await settle();
    assert.equal(field('web-upd-progress').hidden, false, reply.stage);
    assert.equal(field('web-upd-progress-fill').style.width, pct + '%', JSON.stringify(reply));
    assert.equal(field('web-upd-progress-label').textContent, pct + '%');
    if (reply.stage === 'applying' && reply.files_total) {
      assert.ok(status().includes('(' + reply.files_done + '/1111)'));
    }
    assert.equal(notices.includes('Обновление применено успешно'), reply === done);
  }
});

test('the pre-copy step stays at 35 percent until file counts are available', () => {
  const { ui, el } = panel();
  ui._webUpdApplyTxnUI({ ...accepted, stage: 'applying', progress_pct: 40, files_done: 0, files_total: 0 });
  assert.equal(el('web-upd-progress-label').textContent, '35%');
});

test('missing progress, rollback and stale replies never reuse a completed file counter', () => {
  const { ui, el } = panel();
  const counts = {files_done: 1111, files_total: 1111};
  for (const reply of [
    { ...accepted, stage: 'applying', progress_pct: null },
    { ...accepted, stage: 'verifying', ...counts },
    { ...accepted, stage: 'rolling_back', progress_pct: 100, ...counts },
    { ...accepted, stage: 'applying', progress_pct: 100, stale: true, ...counts }
  ]) {
    ui._webUpdApplyTxnUI({ ...accepted, stage: 'applying', progress_pct: 100, ...counts });
    ui._webUpdApplyTxnUI(reply);
    assert.equal(el('web-upd-progress').hidden, true, JSON.stringify(reply));
    assert.equal(el('web-upd-progress-label').textContent, '');
  }
});
