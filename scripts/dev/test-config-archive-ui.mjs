#!/usr/bin/env node
// comment-mutation-proof-exempt: behavioural test of the shipped fetch guard and backup panel in a VM.
import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';
import { gzipSync } from 'node:zlib';

const read = path => readFileSync(new URL('../../www/network_config/static/js/' + path, import.meta.url), 'utf8');
const app = read('app.js');
const guard = app.slice(0, app.indexOf('/* ── Navigation'));
const status = read('app/status.js');
const sample = {
  ok: true, files: 3, changed: 1, changes: ['settings/<name>'], groups: ['mqtt'],
  created_at: '2026-12-14T08:00:00Z', preview_id: '1'.repeat(64), reboot_required: true
};
const pick = () => new File(['test'], 'example.sa02backup');
const binary = 'application/octet-stream';
function download(headers = {}, content = 'SA02M-CONFIG\x00\x02sample') {
  const size = String(Buffer.byteLength(content));
  return new Response(content, {headers: {
    'Content-Type': binary, 'Content-Disposition': 'attachment; filename="example.sa02backup"',
    'Content-Length': size, 'X-SA02M-Size': size, ...headers
  }});
}

function panel(...responses) {
  const nodes = new Map(), requests = [], saved = [], timeouts = [], clones = [];
  function el(id) {
    if (!nodes.has(id)) nodes.set(id, {
      hidden: id === 'config-archive-progress', value: '', textContent: '', disabled: false, click() {},
      setAttribute(key, value) { this[key] = String(value); },
      removeAttribute(key) { delete this[key]; }
    });
    return nodes.get(id);
  }
  const retries = [];
  const ui = {
    document: {
      cookie: 'session_token=' + randomBytes(32).toString('hex') + '; sa02m_csrf=mock', querySelector: () => null, getElementById: el,
      createElement() { return {click() { saved.push(this.download); }, remove() {}}; },
      body: {appendChild() {}}
    },
    setTimeout(fn, delay) {
      timeouts.push(delay);
      if (delay === 2000) retries.push(fn);
    },
    clearTimeout() {},
    URL: {createObjectURL: () => 'blob:test'}, location: {pathname: '/index.html'},
    AbortController, toast() {}, addEventListener() {},
    async fetch(url, init) {
      requests.push({url, ...init});
      const response = await responses.shift();
      const clone = response.clone.bind(response);
      response.clone = () => { clones.push(response.headers.get('Content-Type')); return clone(); };
      return response;
    }
  };
  ui.window = ui;
  vm.runInNewContext(guard, ui);
  vm.runInNewContext(status, ui);
  return {ui, el, requests, saved, timeouts, clones, retries};
}

function expectArchiveProgress(el, busy) {
  const bar = el('config-archive-progress');
  assert.equal(bar.hidden, !busy);
  assert.equal(bar['aria-valuenow'], undefined);
  if (busy) {
    const status = el('config-archive-status');
    assert.equal(status.hidden, false);
    assert.ok(status.textContent);
    assert.doesNotMatch(status.textContent, /%/);
  }
}

test('archive progress covers each request, including the wait for a restore response, but not confirmation', async () => {
  for (const result of [{...sample, reboot_accepted:true}, {ok:false,error_code:'E_CHANGED'}]) {
    let reply;
    const pending = new Promise(resolve => { reply = resolve; });
    const {ui, el, requests} = panel(Response.json(sample), pending);
    const preview = ui.previewConfigArchive(pick());
    expectArchiveProgress(el, true);
    await preview;
    expectArchiveProgress(el, false);
    assert.equal(el('config-archive-preview').hidden, false);
    const restore = ui.restoreConfigArchive();
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(requests.length, 2);
    expectArchiveProgress(el, true);
    reply(Response.json(result));
    await restore;
    expectArchiveProgress(el, false);
    assert.equal(el('config-archive-status').hidden, false);
    assert.equal(el('config-archive-status').className, 'web-upd-status ' + (result.ok ? 'is-ok' : 'is-err'));
  }
});

test('failed previews and cancelled confirmations leave no archive progress behind', async () => {
  for (const result of [sample, {ok:false,error_code:'E_ARCHIVE'}]) {
    const {ui, el, requests} = panel(Response.json(result));
    const preview = ui.previewConfigArchive(pick());
    expectArchiveProgress(el, true);
    await preview;
    if (result.ok) ui.cancelConfigArchive();
    expectArchiveProgress(el, false);
    assert.equal(el('config-archive-status').hidden, result.ok);
    assert.equal(requests.length, 1);
  }
});

test('factory reset accepts the old gzip download only, even on HTTP 200', async () => {
  const {ui, el, saved, requests} = panel(
    new Response(gzipSync('sample'), {headers: {'Content-Type':'application/gzip'}}),
    Response.json({ok:false, error:'failed'})
  );
  ui.openFactoryResetModal();
  el('factory-reset-confirm-input').value = 'SA02M-RESET';
  await ui.downloadWebBackup(true);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(el('factory-reset-confirm-btn').disabled, false);
  assert.equal(requests[0].url, 'cgi-bin/web_backup.cgi');
  await ui.downloadWebBackup(true);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(el('factory-reset-confirm-btn').disabled, true);
  assert.equal(saved.length, 1);
});

test('export sends CSRF, refreshes on JSON refusal and never clones binary payloads', async () => {
  const csrf = 'b'.repeat(64);
  const {ui, requests, saved, timeouts, clones} = panel(
    Response.json({ok:false, error_code:'E_CSRF'}), Response.json({ok:true, csrf}), download(), download()
  );
  await Promise.all([ui.downloadWebBackup(), ui.downloadWebBackup()]);
  assert.equal(requests.length, 3);
  assert.equal(requests[0].url, 'cgi-bin/config_archive.cgi?op=export');
  assert.equal(requests[0].method, 'POST');
  assert.ok(!requests[0].body);
  assert.equal(requests[0].headers['X-SA02M-CSRF'], 'mock');
  assert.equal(requests[1].url, 'cgi-bin/csrf_token.cgi');
  assert.equal(requests[2].headers['X-SA02M-CSRF'], csrf);
  assert.ok(timeouts.some(ms => ms > 299000 && ms <= 300000));
  await ui.downloadWebBackup();
  assert.deepEqual(saved, ['example.sa02backup','example.sa02backup']);
  assert.deepEqual(clones, ['application/json']);
});

test('a proxy may remove Content-Length but the body must match the protected size', async () => {
  const result = download();
  result.headers.delete('Content-Length');
  const {ui, saved} = panel(result);
  await ui.downloadWebBackup();
  assert.deepEqual(saved, ['example.sa02backup']);
});

test('export rejects HTTP 200 errors, wrong format, size disagreement and truncation', async () => {
  for (const result of [
    Response.json({ok:false, error_code:'E_SPACE'}), download({'Content-Type':'text/html'}),
    download({'Content-Length':'3'}), download({'X-SA02M-Size':''}), download({'Content-Disposition':''}),
    download({'X-SA02M-Size':'100', 'Content-Length':'100'}), download({}, JSON.stringify({ok:false}))
  ]) {
    const {ui, el, saved} = panel(result);
    await ui.downloadWebBackup();
    assert.equal(saved.length, 0);
    assert.equal(el('config-archive-status').className, 'web-upd-status is-err');
    assert.equal(el('web-upd-backup-btn').disabled, false);
  }
});

test('file preview precedes explicit approval and a single restore of the inspected id', async () => {
  const {ui, el, requests, timeouts} = panel(Response.json(sample), Response.json({...sample,reboot_accepted:true}));
  const file = pick();
  await ui.restoreConfigArchive();
  assert.equal(requests.length, 0);
  const preview = ui.previewConfigArchive(file);
  assert.equal(el('config-archive-apply').disabled, true);
  await ui.restoreConfigArchive();
  assert.equal(requests.length, 1);
  await preview;
  assert.equal(requests[0].url, 'cgi-bin/config_archive.cgi?op=preview');
  assert.equal(requests[0].method, 'POST');
  assert.equal(requests[0].body, file);
  assert.equal(requests[0].headers['Content-Type'], binary);
  assert.equal(requests[0].headers['X-SA02M-CSRF'], 'mock');
  assert.equal(requests.length, 1);
  assert.equal(el('config-archive-status').textContent, 'Архив проверен');
  assert.equal(el('config-archive-actions').hidden, true);
  assert.equal(el('config-archive-preview').hidden, false);
  assert.equal(el('config-archive-apply').disabled, false);
  await Promise.all([ui.restoreConfigArchive(), ui.restoreConfigArchive()]);
  assert.equal(requests.length, 2);
  assert.equal(requests[1].url, 'cgi-bin/config_archive.cgi?op=restore');
  assert.equal(requests[1].method, 'POST');
  assert.equal(requests[1].headers['Content-Type'], 'application/json');
  assert.equal(requests[1].headers['X-SA02M-CSRF'], 'mock');
  assert.deepEqual(JSON.parse(requests[1].body), {confirm:true, preview_id:sample.preview_id});
  assert.equal(el('config-archive-preview').hidden, true);
  assert.equal(el('config-archive-status').textContent, 'Настройки восстановлены');
  assert.equal(el('config-archive-apply').textContent, 'Восстановить и перезагрузить');
  assert.ok(timeouts.includes(180000));
  assert.equal(el('config-archive-actions').hidden, false);
  await ui.restoreConfigArchive();
  assert.equal(requests.length, 2);
});

test('live restore and uncertain reboot admission never reload or retry', async () => {
  for (const cold of [true, false]) {
    const preview = {...sample, reboot_required:cold};
    const {ui, el, requests, timeouts} = panel(Response.json(preview),Response.json({...preview,reboot_accepted:false}));
    await ui.previewConfigArchive(pick());
    assert.equal(el('config-archive-apply').textContent, cold ? 'Восстановить и перезагрузить' : 'Подтвердить восстановление');
    await ui.restoreConfigArchive();
    assert.equal(el('config-archive-status').textContent, cold ?
      'Настройки восстановлены. Перезагрузка не подтверждена' : 'Настройки восстановлены');
    assert.equal(timeouts.includes(180000), false);
    assert.equal(requests.length, 2);
  }
});

test('invalid selection, failed preview, changed files or cancel invalidate prior approval', async () => {
  for (const next of [null, {size:0,name:'empty.sa02backup'}, {size:67108865,name:'big.sa02backup'},
    {size:1,name:'old.tar.gz'}, pick()]) {
    const {ui, el, requests} = panel(Response.json(sample), Response.json({...sample,preview_id:'bad'}));
    await ui.previewConfigArchive(pick());
    if (next) await ui.previewConfigArchive(next);
    else ui.cancelConfigArchive();
    assert.equal(el('config-archive-preview').hidden, true);
    assert.equal(el('config-archive-apply').disabled, true);
    await ui.restoreConfigArchive();
    assert.equal(requests.length, next instanceof File ? 2 : 1);
  }
  const {ui, el, requests} = panel(Response.json(sample), Response.json({ok:false,error_code:'E_CHANGED'}));
  await ui.previewConfigArchive(pick());
  await ui.restoreConfigArchive();
  assert.equal(el('config-archive-status').className, 'web-upd-status is-err');
  await ui.restoreConfigArchive();
  assert.equal(requests.length, 2);
});

test('no changes, incomplete differences or an unrelated restore result cannot authorize a write', async () => {
  for (const reply of [{...sample,changes:[],changed:0}, {...sample,changes:[]}, {...sample,changes:['']},
    {...sample,changed:5}, {...sample,preview_id:[sample.preview_id]}]) {
    const {ui,el,requests} = panel(Response.json(reply));
    await ui.previewConfigArchive(pick());
    assert.equal(el('config-archive-preview').hidden, true);
    assert.equal(el('config-archive-apply').disabled, true);
    if (reply.changed === 0) assert.equal(el('config-archive-status').textContent, 'Настройки совпадают');
    await ui.restoreConfigArchive();
    assert.equal(requests.length,1);
  }
  const {ui,el} = panel(Response.json(sample),Response.json({...sample,preview_id:'a'.repeat(64)}));
  await ui.previewConfigArchive(pick());
  await ui.restoreConfigArchive();
  assert.equal(el('config-archive-status').className,'web-upd-status is-err');
});

test('a suspended tab cannot confirm an expired preview even before its timer fires', async () => {
  const {ui, el, requests} = panel(Response.json(sample));
  let now = 1000;
  ui.Date = {now: () => now};
  await ui.previewConfigArchive(pick());
  now += 600001;
  await ui.restoreConfigArchive();
  assert.equal(requests.length, 1);
  assert.equal(el('config-archive-preview').hidden, true);
  assert.equal(el('config-archive-apply').disabled, true);
  assert.match(el('config-archive-status').textContent, /устарела/);
});

test('only a busy export retries once after two seconds and keeps both actions locked', async () => {
  const busy = () => Response.json({ok:false,error_code:'E_BUSY'});
  for (const success of [true,false]) {
    const {ui, el, requests, retries, saved} = panel(busy(), success ? download() : busy());
    const done = ui.downloadWebBackup();
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(retries.length, 1);
    assert.equal(el('config-archive-status').textContent, 'Повтор через 2 с…');
    expectArchiveProgress(el, true);
    assert.equal(el('web-upd-backup-btn').disabled, true);
    assert.equal(el('config-archive-pick').disabled, true);
    await ui.downloadWebBackup();
    await ui.previewConfigArchive(pick());
    assert.equal(requests.length, 1);
    retries.shift()();
    await done;
    assert.deepEqual(requests.map(r => r.url), Array(2).fill('cgi-bin/config_archive.cgi?op=export'));
    assert.equal(retries.length, 0);
    assert.equal(saved.length, success ? 1 : 0);
    assert.equal(el('config-archive-status').textContent, success ? 'Архив передан браузеру' : 'Контроллер занят');
    expectArchiveProgress(el, false);
    assert.equal(el('web-upd-backup-btn').disabled, false);
    assert.equal(el('config-archive-pick').disabled, false);
  }
});

test('a busy preview or restore is never replayed and consumes confirmation', async () => {
  for (const restore of [false,true]) {
    const busy = Response.json({ok:false,error_code:'E_BUSY'});
    const {ui, el, requests, retries} = restore ? panel(Response.json(sample), busy) : panel(busy);
    await ui.previewConfigArchive(pick());
    await ui.restoreConfigArchive();
    await ui.restoreConfigArchive();
    assert.equal(requests.length, restore ? 2 : 1);
    assert.equal(retries.length, 0);
    assert.equal(el('config-archive-status').textContent, 'Контроллер занят');
    assert.equal(el('config-archive-preview').hidden, true);
    assert.equal(el('config-archive-apply').disabled, true);
    assert.equal(el('config-archive-actions').hidden, false);
  }
});
