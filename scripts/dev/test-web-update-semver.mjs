#!/usr/bin/env node
// comment-mutation-proof-exempt: behavioural harness - brace-extracts the SHIPPED status.js functions and RUNS them in a vm against a minimal DOM; every assertion is a computed result (a compare, a button state, a refusal text), never a source-line pin a comment token could satisfy. Its RED/GREEN evidence is the pre-fix tree (a7183c1~1 for the gate, 1f6f1a1 for the C9/C13 cases) recorded in the header below.
/* Unit-test status.js internet-update gate: dotted-integer compare,
   webUpdResolveAvailable, applyWebUpdateCheckUI button disable, and — since
   1.0.6.39 — (D) the Apply guard is DATA-derived only (audit C9: the old
   webUpdStatusSaysNone() regex over localized rendered text is gone, so a DICT
   wording change or a third locale can no longer re-open or jam a root-
   launching POST) and (E) the CGI's refusal codes are handled explicitly
   (audit C13: E_NO_UPDATE / E_CHECK_STALE map to their own status line and
   keep Apply disabled instead of the generic «Ошибка обновления»; contract:
   docs/contracts/web-update.md). PROVEN RED on 1f6f1a1: D — POST refused
   while the data said "update available" because the status text read
   «Обновлений нет», and webUpdStatusSaysNone still defined; E — no
   webUpdApplyRefusal in status.js.
   (F, 1.0.6.52 field incident) the poll loop STOPS on a stale transaction
   (`stale:true` from the CGI — the runner is gone) and says so with the next
   step instead of polling «Проверка сервисов…» 85 % forever; a rolled-back
   transaction shows the runner's reason; _webUpdFinish keeps that specific
   text instead of clobbering it with the generic «Ошибка обновления. См.
   Журнал событий.». PROVEN RED on 6ba943d (1.0.6.50): 7 FAIL — stale ignored
   by _webUpdIsTerminal/_webUpdStageText/_webUpdApplyTxnUI, rolled_back text
   fixed, _webUpdFinish clobbers.
   (G, 1.0.6.53 bench incident) a code-less «error» from the launch POST — or a
   timed-out POST — is re-checked ONCE by a status GET before the panel shows
   «Ошибка обновления»; a busy board hands over to the poll loop. PROVEN RED
   on 91157d5 (1.0.6.52): 9 FAIL — G1/G3 finish('error') on the first answer
   with no GET, G2 no re-check, G7 no _webUpdConfirmError. G8/G8b (review
   1.0.6.53 finding 2): E_CSRF is the widget's own line, never re-checked, no
   second toast — PROVEN RED on cda6687: 8 FAIL (E_CSRF fell into the re-check
   path; _webUpdFinishRefused toasted unconditionally). */
import fs from 'fs';
import path from 'path';
import vm from 'vm';
import { fileURLToPath } from 'url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.join(HERE, '..', '..', 'www', 'network_config', 'static', 'js', 'app', 'status.js');
const src = fs.readFileSync(SRC, 'utf8');

function extractFn(name) {
  const start = src.indexOf('function ' + name + '(');
  if (start < 0) throw new Error('missing function ' + name);
  let i = src.indexOf('{', start);
  let depth = 0;
  for (; i < src.length; i++) {
    const ch = src[i];
    if (ch === '{') depth++;
    else if (ch === '}') {
      depth--;
      if (depth === 0) return src.slice(start, i + 1);
    }
  }
  throw new Error('unclosed function ' + name);
}

function makeEls() {
  return {
    'web-upd-apply-btn': {
      hidden: false,
      disabled: true,
      textContent: 'Применить',
      title: '',
      attrs: {},
      setAttribute(k, v) { this.attrs[k] = v; }
    },
    'web-upd-status': {
      hidden: true,
      textContent: '',
      classList: { remove() {}, add() {} }
    },
    'web-upd-deployed-ver': { textContent: '—' },
    'web-upd-remote-ver': { textContent: '—' },
    'web-upd-checked': { textContent: '—' }
  };
}

function makeCtx(els) {
  const ctx = {
    _webUpdTxnActive: false,
    _webUpdLastCheck: null,
    _webUpdOnlineCanApply: false,
    uiT: (s) => s,
    setText: (id, v) => { if (els[id]) els[id].textContent = v; },
    document: { getElementById: (id) => els[id] || null }
  };
  const code = [
    'shortGitSha',
    'deployedRefDisplay',
    'fmtWebUpdChecked',
    'compareSemver',
    'webUpdResolveAvailable',
    'webUpdOnlineApplyAllowed',
    'webUpdSetOnlineApplyEnabled',
    'webUpdVersionDisplay',
    'applyWebUpdateCheckUI',
    'webUpdShouldPostApply'
  ].map(extractFn)
    // Present on one side of the 1.0.6.39 change only — extracted when found
    // so BOTH trees run to a verdict (section D/E) instead of throwing here.
    .concat(['webUpdStatusSaysNone', 'webUpdApplyRefusal'].map(extractFnOpt))
    .join('\n\n');
  vm.runInNewContext(code, ctx, { filename: 'status.js-extract' });
  return ctx;
}

function extractFnOpt(name) {
  return src.indexOf('function ' + name + '(') < 0 ? '' : extractFn(name);
}

let fails = 0;
function ok(name) { process.stdout.write('  ok    ' + name + '\n'); }
function bad(name, detail) {
  process.stdout.write('  FAIL  ' + name + (detail ? ' — ' + detail : '') + '\n');
  fails += 1;
}
function eq(name, got, want) {
  if (got === want) ok(name);
  else bad(name, 'got ' + JSON.stringify(got) + ' want ' + JSON.stringify(want));
}

const bare = makeCtx(makeEls());

process.stdout.write('A. compareSemver (dotted integers)\n');
eq('1.0.6.37 > 1.0.6.29', bare.compareSemver('1.0.6.37', '1.0.6.29'), 1);
eq('1.0.6.29 < 1.0.6.37', bare.compareSemver('1.0.6.29', '1.0.6.37'), -1);
eq('equal 1.0.6.37', bare.compareSemver('1.0.6.37', '1.0.6.37'), 0);
eq('1.0.6 == 1.0.6.0', bare.compareSemver('1.0.6', '1.0.6.0'), 0);
eq('1.0.6 > 1.0.5.99', bare.compareSemver('1.0.6', '1.0.5.99'), 1);
eq('invalid → null', bare.compareSemver('1.0.x', '1.0.6.29'), null);
eq('not string-compare 1.0.6.9 < 1.0.6.10', bare.compareSemver('1.0.6.9', '1.0.6.10'), -1);

process.stdout.write('B. webUpdResolveAvailable (internet Apply gate)\n');
eq(
  'current 1.0.6.37 > available 1.0.6.29 → false',
  bare.webUpdResolveAvailable({
    deployed_version: '1.0.6.37',
    remote_version: '1.0.6.29',
    update_available: true
  }),
  false
);
eq(
  'current == available → false',
  bare.webUpdResolveAvailable({
    deployed_version: '1.0.6.29',
    remote_version: '1.0.6.29',
    update_available: true
  }),
  false
);
eq(
  'current 1.0.6.29 < available 1.0.6.37 → true',
  bare.webUpdResolveAvailable({
    deployed_version: '1.0.6.29',
    remote_version: '1.0.6.37',
    update_available: false
  }),
  true
);
eq(
  'failed check (no versions, no remote) → null',
  bare.webUpdResolveAvailable({
    error: 'network_or_git_failed',
    update_available: null
  }),
  null
);
eq(
  'unparsable versions → null (do not enable)',
  bare.webUpdResolveAvailable({
    deployed_version: '1.0.x',
    remote_version: 'nope',
    update_available: true
  }),
  null
);
eq(
  'update_available false without versions → false',
  bare.webUpdResolveAvailable({ update_available: false }),
  false
);
eq(
  'null payload → null',
  bare.webUpdResolveAvailable(null),
  null
);

process.stdout.write('C. applyWebUpdateCheckUI (internet Apply disabled)\n');

function runCheck(payload) {
  const els = makeEls();
  const ctx = makeCtx(els);
  ctx.applyWebUpdateCheckUI(payload);
  return { els, ctx };
}

{
  const { els, ctx } = runCheck({
    deployed_version: '1.0.6.37',
    remote_version: '1.0.6.29',
    update_available: true,
    checked_at: '2026-09-07T12:34:03Z'
  });
  eq('operator case: status «Обновлений нет»', els['web-upd-status'].textContent, 'Обновлений нет');
  eq('operator case: Apply disabled', els['web-upd-apply-btn'].disabled, true);
  eq('operator case: aria-disabled', els['web-upd-apply-btn'].attrs['aria-disabled'], 'true');
  eq('operator case: no POST', ctx.webUpdShouldPostApply(), false);
  eq('operator case: versions shown', els['web-upd-deployed-ver'].textContent, '1.0.6.37');
  eq('operator case: remote shown', els['web-upd-remote-ver'].textContent, '1.0.6.29');
}

{
  const { els, ctx } = runCheck({
    deployed_version: '1.0.6.29',
    remote_version: '1.0.6.37',
    update_available: true
  });
  eq('older board: Apply enabled', els['web-upd-apply-btn'].disabled, false);
  eq('older board: POST allowed', ctx.webUpdShouldPostApply(), true);
}

{
  const { els, ctx } = runCheck({
    error: 'network_or_git_failed',
    update_available: null
  });
  eq('failed check: Apply disabled', els['web-upd-apply-btn'].disabled, true);
  eq('failed check: no POST', ctx.webUpdShouldPostApply(), false);
}

{
  const { els, ctx } = runCheck({ error: 'unauthorized' });
  eq('unauthorized: Apply disabled', els['web-upd-apply-btn'].disabled, true);
  eq('unauthorized: no POST', ctx.webUpdShouldPostApply(), false);
}

{
  const els = makeEls();
  els['web-upd-file-apply-btn'] = { disabled: false };
  const ctx = makeCtx(els);
  ctx.applyWebUpdateCheckUI({
    deployed_version: '1.0.6.37',
    remote_version: '1.0.6.29',
    update_available: true
  });
  eq('file Apply untouched when GitHub has nothing', els['web-upd-file-apply-btn'].disabled, false);
}

process.stdout.write('D. the Apply guard is data-derived only (no localized-text probe)\n');
eq('webUpdStatusSaysNone is gone from status.js', typeof bare.webUpdStatusSaysNone, 'undefined');
{
  // The rendered status says «Обновлений нет» (a stale line, a renamed DICT
  // entry, a locale the regex never knew) while the DATA says an update is
  // available: the data decides. Before 1.0.6.39 the text probe vetoed it.
  const els = makeEls();
  const ctx = makeCtx(els);
  ctx.applyWebUpdateCheckUI({ deployed_version: '1.0.6.29', remote_version: '1.0.6.37', update_available: true });
  els['web-upd-status'].hidden = false;
  els['web-upd-status'].textContent = 'Обновлений нет';
  eq('status text «Обновлений нет» does not veto a data-available POST', ctx.webUpdShouldPostApply(), true);
  eq('webUpdOnlineApplyAllowed ignores the rendered text', ctx.webUpdOnlineApplyAllowed(ctx._webUpdLastCheck), true);
}
{
  // The inverse: the text says nothing at all, the data says "current is
  // newer" — still refused, from the data.
  const els = makeEls();
  const ctx = makeCtx(els);
  ctx.applyWebUpdateCheckUI({ deployed_version: '1.0.6.37', remote_version: '1.0.6.29', update_available: true });
  els['web-upd-status'].hidden = true;
  els['web-upd-status'].textContent = '';
  eq('an empty status line does not re-open a data-refused POST', ctx.webUpdShouldPostApply(), false);
}

process.stdout.write('E. the CGI refusal codes are handled explicitly (docs/contracts/web-update.md)\n');
if (typeof bare.webUpdApplyRefusal !== 'function') {
  bad('webUpdApplyRefusal is missing from status.js — E_NO_UPDATE / E_CHECK_STALE fall into the generic error path');
} else {
  const noUpd = bare.webUpdApplyRefusal({ ok: false, status: 'error', error: 'no_update', error_code: 'E_NO_UPDATE', log: 'Обновлений нет' });
  eq('E_NO_UPDATE → its own status line', noUpd && noUpd.status, 'Обновлений нет');
  eq('E_NO_UPDATE → Apply stays disabled', noUpd && noUpd.canApply, false);
  const stale = bare.webUpdApplyRefusal({ ok: false, status: 'error', error: 'check_stale', error_code: 'E_CHECK_STALE', log: 'x' });
  eq('E_CHECK_STALE → asks for a fresh check', stale && stale.status, 'Сведения об обновлении устарели — нажмите «Проверить»');
  eq('E_CHECK_STALE → Apply stays disabled', stale && stale.canApply, false);
  eq('a generic error is not a refusal (null → the error path)', bare.webUpdApplyRefusal({ ok: false, status: 'error', log: 'boom' }), null);
  eq('a running answer is not a refusal', bare.webUpdApplyRefusal({ ok: true, status: 'running' }), null);
  eq('a null payload is not a refusal', bare.webUpdApplyRefusal(null), null);
}

process.stdout.write('F. a stale transaction stops the poll and says so; rollback shows its reason (1.0.6.52)\n');

// `var NAME = { … };` object literal, brace-matched like extractFn.
function extractVar(name) {
  const start = src.indexOf('var ' + name + ' = {');
  if (start < 0) throw new Error('missing var ' + name);
  let i = src.indexOf('{', start);
  let depth = 0;
  for (; i < src.length; i++) {
    const ch = src[i];
    if (ch === '{') depth++;
    else if (ch === '}') {
      depth--;
      if (depth === 0) return src.slice(start, i + 1) + ';';
    }
  }
  throw new Error('unclosed var ' + name);
}

function makeTxnEls() {
  const els = makeEls();
  els['web-upd-status'] = { hidden: true, textContent: '', className: '' };
  els['web-upd-progress'] = {
    hidden: true,
    setAttribute(key, value) { this[key] = String(value); },
    removeAttribute(key) { delete this[key]; }
  };
  els['web-upd-progress-fill'] = { style: {} };
  els['web-upd-progress-label'] = { textContent: '' };
  return els;
}

function makeTxnCtx(els) {
  const ctx = {
    _webUpdTxnActive: true,
    _webUpdLastCheck: null,
    _webUpdOnlineCanApply: false,
    _webUpdPollTimer: null,
    _webUpdPollInFlight: false,
    _webUpdInspect: null,
    _webUpdOfflineReady: false,
    uiT: (s) => s,
    toast: () => {},
    clearTimeout: () => {},
    setTimeout: () => 1,
    location: { reload() {} },
    document: { getElementById: (id) => els[id] || null }
  };
  const code = [extractVar('WEB_UPD_STAGE_UI')].concat([
    '_webUpdSetStatus',
    '_webUpdSetProgress',
    '_webUpdLegacyStatus',
    '_webUpdStageText',
    '_webUpdShowLog',
    '_webUpdIsTerminal',
    '_webUpdIsBusy',
    'setOfflineUpdateEnabled',
    'webUpdResolveAvailable',
    'webUpdOnlineApplyAllowed',
    'webUpdSetOnlineApplyEnabled',
    '_webUpdApplyTxnUI',
    '_webUpdFinish'
  ].map(extractFn)).join('\n\n');
  vm.runInNewContext(code, ctx, { filename: 'status.js-txn-extract' });
  return ctx;
}

{
  const txn = makeTxnCtx(makeTxnEls());
  eq('F1 stale:true is terminal (the poll stops)', txn._webUpdIsTerminal({ stage: 'verifying', stale: true }), true);
  eq('F1b stale:false at verifying is not terminal', txn._webUpdIsTerminal({ stage: 'verifying', stale: false }), false);
  const staleText = txn._webUpdStageText({ stage: 'verifying', stale: true });
  eq('F2 stale text names the interruption', staleText.indexOf('Обновление прервано') === 0, true);
  eq('F2b stale text names the stage it stopped at', staleText.indexOf('Проверка сервисов…') > 0, true);
  eq('F2c stale text tells the next step (reboot)', /Перезагрузите плату/.test(staleText), true);
  eq('F3 rolled_back + error_message shows the reason',
    txn._webUpdStageText({ stage: 'rolled_back', error_message: 'unit not active: nginx (inactive)' }),
    'Выполнен откат: unit not active: nginx (inactive)');
  eq('F3b rolled_back without a reason keeps the plain label',
    txn._webUpdStageText({ stage: 'rolled_back', error_message: null }), 'Выполнен откат');
  eq('F4 verifying, not stale → «Проверка сервисов…»',
    txn._webUpdStageText({ stage: 'verifying', stale: false }), 'Проверка сервисов…');
}

{
  // F5 the transaction UI on a stale answer: error tone, progress bar hidden.
  const els = makeTxnEls();
  const txn = makeTxnCtx(els);
  txn._webUpdApplyTxnUI({ stage: 'verifying', stale: true, progress_pct: 85, status: 'error', legacy: { status: 'error' } });
  eq('F5 stale → status tone is-err', /\bis-err\b/.test(els['web-upd-status'].className), true);
  eq('F5b stale → progress bar hidden', els['web-upd-progress'].hidden, true);
  const live = makeTxnEls();
  const ctxLive = makeTxnCtx(live);
  ctxLive._webUpdApplyTxnUI({ stage: 'verifying', stale: false, progress_pct: 85, status: 'running', legacy: { status: 'running' } });
  eq('F5c live verifying → progress bar shown', live['web-upd-progress'].hidden, false);
}

{
  // F6 _webUpdFinish keeps a specific terminal text when given one, and still
  // falls back to the generic line when not.
  const els = makeTxnEls();
  const txn = makeTxnCtx(els);
  txn._webUpdFinish('error', '', 'Обновление прервано на этапе «Проверка сервисов…». Перезагрузите плату — при загрузке проверка завершится сама.');
  eq('F6 finish(error, …, text) keeps the specific text',
    els['web-upd-status'].textContent.indexOf('Обновление прервано') === 0, true);
  eq('F6b finish stops the poll (txn inactive)', txn._webUpdTxnActive, false);
  const els2 = makeTxnEls();
  const txn2 = makeTxnCtx(els2);
  txn2._webUpdFinish('error', '');
  eq('F7 finish(error) without a text → the generic line', els2['web-upd-status'].textContent, 'Ошибка обновления. См. Журнал событий.');
}

process.stdout.write('G. a launch answer of «error» with no code is re-checked ONCE before it is believed (1.0.6.53)\n');
// Bench 1.135, 2026-09-23: a fast clone let the launcher hand off to the runner
// inside the CGI's 1 s, the POST answered {status:"error"} and the panel wrote
// «Ошибка обновления. См. Журнал событий.» over a running update (a reload
// showed the progress). applyWebUpdate now routes a code-less «error» — and the
// timeout/network .catch — through _webUpdConfirmError: ONE status GET, busy →
// hand over to the poll loop, else the error the answer named. Refusals with a
// code (E_NO_UPDATE / E_CHECK_STALE) and a «running» answer are untouched.
// Contract: docs/contracts/web-update.md «POST — ответ после запуска».
// fetchWithTimeout is a scripted stub (one answer per call, in order; 'reject'
// = timeout); the poll loop, finish and txn-UI are spies. PROVEN RED on
// 91157d5 (1.0.6.52): G1/G3 finish('error') on the first answer with no GET,
// G7 no _webUpdConfirmError in status.js.

function makeApplyEls() {
  const els = makeTxnEls();
  els['web-upd-apply-btn'].disabled = false;
  els['web-upd-check-btn'] = { disabled: false };
  return els;
}

function makeApplyCtx(els, script) {
  const calls = [];
  const spies = { startPolling: 0, finish: [], txnUI: 0, refused: [] };
  const ctx = {
    _webUpdTxnActive: false,
    _webUpdCheckGeneration: 0,
    _webUpdLastCheck: { deployed_version: '1.0.6.29', remote_version: '1.0.6.53', update_available: true },
    _webUpdOnlineCanApply: true,
    _webUpdPollTimer: null,
    _webUpdPollInFlight: false,
    _webUpdInspect: null,
    _webUpdOfflineReady: false,
    WEB_UPD_ERROR_RECHECK_MS: 0,
    uiT: (s) => s,
    toast: () => {},
    setText: () => {},
    withCsrfHeaders: (h) => Object.assign({}, h || {}),   // app.js helper, not under test here
    setTimeout: (fn) => { fn(); return 1; },
    clearTimeout: () => {},
    document: { getElementById: (id) => els[id] || null },
    fetchWithTimeout: (url, init) => {
      calls.push({ url, method: (init && init.method) || 'GET' });
      const a = script.shift();
      if (a === undefined || a === 'reject') return Promise.reject(new Error('timeout'));
      return Promise.resolve({ ok: true, json: () => Promise.resolve(a) });
    },
    _webUpdStartPolling: () => { spies.startPolling++; },
    _webUpdFinish: (st, log, text) => { spies.finish.push({ st, log, text }); },
    _webUpdApplyTxnUI: () => { spies.txnUI++; },
    _webUpdFinishRefused: (r) => { spies.refused.push(r); }
  };
  const code = [
    'compareSemver',
    'webUpdResolveAvailable',
    'webUpdOnlineApplyAllowed',
    'webUpdSetOnlineApplyEnabled',
    'webUpdShouldPostApply',
    'webUpdApplyRefusal',
    '_webUpdSetStatus',
    '_webUpdSetProgress',
    '_webUpdShowLog',
    '_webUpdLegacyStatus',
    '_webUpdIsBusy',
    'applyWebUpdate'
  ].map(extractFn).concat([extractFnOpt('_webUpdConfirmError')]).join('\n\n');
  vm.runInNewContext(code, ctx, { filename: 'status.js-apply-extract' });
  return { ctx, calls, spies };
}

// The apply chain is promise-based: let the microtasks (and the stubbed
// re-check timer, fired synchronously) settle before reading the spies.
const settle = () => new Promise((r) => setTimeout(r, 30));

async function runApply(script) {
  const { ctx, calls, spies } = makeApplyCtx(makeApplyEls(), script);
  ctx.applyWebUpdate();
  await settle();
  return { calls, spies };
}

{
  // G1 the bench case: POST says «error» (no code) while the board is busy.
  const { calls, spies } = await runApply([{ ok: false, status: 'error', log: '' }, { ok: true, stage: 'applying', status: 'running' }]);
  eq('G1 code-less error → ONE status GET follows the POST', calls.length, 2);
  eq('G1 the re-check is a GET of the apply CGI', calls[1] && calls[1].method + ' ' + calls[1].url, 'GET cgi-bin/web_update_apply.cgi');
  eq('G1 board busy → the poll loop takes over', spies.startPolling, 1);
  eq('G1 the busy answer is painted before polling', spies.txnUI, 1);
  eq('G1 no error is shown', spies.finish.length, 0);
}
{
  // G2 the answer was honest: nothing is running behind it.
  const { calls, spies } = await runApply([{ ok: false, status: 'error', log: 'boom' }, { ok: true, status: 'idle' }]);
  eq('G2 code-less error + idle board → the error stands', spies.finish.length === 1 && spies.finish[0].st, 'error');
  eq('G2 the error keeps the POST log', spies.finish[0] && spies.finish[0].log, 'boom');
  eq('G2 exactly one re-check', calls.length, 2);
  eq('G2 no polling', spies.startPolling, 0);
}
{
  // G3 the POST timed out (the other branch of the same symptom) — same belt.
  const { calls, spies } = await runApply(['reject', { ok: true, stage: 'verifying' }]);
  eq('G3 POST timeout → one status GET', calls.length, 2);
  eq('G3 board busy → polling, not «Нет ответа от сервера»', spies.startPolling === 1 && spies.finish.length, 0);
}
{
  // G4 the POST timed out and the re-check failed too → the timeout error.
  const { spies } = await runApply(['reject', 'reject']);
  eq('G4 timeout + failed re-check → error with the timeout text',
    spies.finish.length === 1 && spies.finish[0].st === 'error' && spies.finish[0].log, 'Нет ответа от сервера');
}
{
  // G5 a refusal with a code is never re-checked (section E path unchanged).
  const { calls, spies } = await runApply([{ ok: false, status: 'error', error: 'no_update', error_code: 'E_NO_UPDATE', log: 'Обновлений нет' }]);
  eq('G5 E_NO_UPDATE → the refusal path, no GET', calls.length === 1 && spies.refused.length, 1);
  eq('G5 no polling, no generic error', spies.startPolling + spies.finish.length, 0);
}
{
  // G6 a «running» answer is believed as before (no extra GET).
  const { calls, spies } = await runApply([{ ok: true, status: 'running', legacy: { status: 'running' } }]);
  eq('G6 running → polling straight away', spies.startPolling, 1);
  eq('G6 no re-check on a running answer', calls.length, 1);
}
{
  // G7 non-vacuity: the belt exists by name (a renamed helper is a defect).
  const { ctx } = makeApplyCtx(makeApplyEls(), []);
  eq('G7 _webUpdConfirmError is defined in status.js', typeof ctx._webUpdConfirmError, 'function');
}
{
  // G8 (review 1.0.6.53, finding 2) E_CSRF is a refusal with a code: the
  // app.js fetch wrapper has ALREADY reacted to it (proxy toast / refresh +
  // retry / logout) by the time the body reaches applyWebUpdate, so the widget
  // shows its own honest line — no status re-check, no generic «Ошибка
  // обновления», no second toast. Apply follows the last check's data.
  // PROVEN RED on cda6687: webUpdApplyRefusal returned null for E_CSRF → one
  // GET → _webUpdFinish('error') (G8: refused 0, calls 2, finish 1).
  const { calls, spies } = await runApply([{ ok: false, error: 'csrf', error_code: 'E_CSRF', reason: 'no_header' }]);
  eq('G8 E_CSRF → the refusal path, no status GET', calls.length === 1 && spies.refused.length, 1);
  const r = spies.refused[0];
  eq('G8 the line names the session-protection error', !!(r && /защиты сессии/.test(r.status)), true);
  eq('G8 error tone', r && r.tone, 'is-err');
  eq('G8 Apply follows the last check (data said newer → stays enabled)', r && r.canApply, true);
  eq('G8 the widget adds no second toast', r && r.toast, false);
  eq('G8 no polling, no generic error', spies.startPolling + spies.finish.length, 0);
}
{
  // G8b _webUpdFinishRefused honours toast:false (the app.js layer owns the
  // E_CSRF toast) and still toasts a refusal that does not opt out.
  const toasts = [];
  const els = makeApplyEls();
  const ctx = {
    _webUpdTxnActive: true, _webUpdOfflineReady: false, _webUpdOnlineCanApply: false,
    _webUpdLastCheck: null,
    uiT: (s) => s, toast: (m) => toasts.push(String(m)),
    setOfflineUpdateEnabled: () => {}, _webUpdShowLog: () => {}, _webUpdSetStatus: () => {},
    _webUpdSetProgress: () => {}, webUpdSetOnlineApplyEnabled: () => {},
    document: { getElementById: (id) => els[id] || null }
  };
  vm.runInNewContext(extractFn('_webUpdFinishRefused'), ctx, { filename: 'status.js-refused-extract' });
  ctx._webUpdFinishRefused({ status: 'x', tone: 'is-err', canApply: false, toast: false }, '');
  eq('G8b toast:false → no widget toast', toasts.length, 0);
  ctx._webUpdFinishRefused({ status: 'Обновлений нет', tone: 'is-ok', canApply: false }, '');
  eq('G8b a refusal without the opt-out still toasts', toasts.join('|'), 'Обновлений нет');
}

if (fails) {
  process.stdout.write('test-web-update-semver: ' + fails + ' FAIL\n');
  process.exit(1);
}
process.stdout.write('test-web-update-semver: ok\n');
