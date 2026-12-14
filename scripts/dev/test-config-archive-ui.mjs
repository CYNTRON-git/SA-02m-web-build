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
    if (!nodes.has(id)) nodes.set(id, {hidden: false, value: '', textContent: '', disabled: false, click() {}});
    return nodes.get(id);
  }
  const ui = {
    document: {
      cookie: 'session_token=' + randomBytes(32).toString('hex') + '; sa02m_csrf=mock', querySelector: () => null, getElementById: el,
      createElement() { return {click() { saved.push(this.download); }, remove() {}}; },
      body: {appendChild() {}}
    },
    setTimeout(fn, delay) { timeouts.push(delay); }, clearTimeout() {},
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
  return {ui, el, requests, saved, timeouts, clones};
}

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
  assert.ok(timeouts.includes(300000));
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
  const {ui, el, requests} = panel(Response.json(sample), Response.json(sample));
  const file = pick();
  await ui.previewConfigArchive(file);
  assert.equal(requests[0].url, 'cgi-bin/config_archive.cgi?op=preview');
  assert.equal(requests[0].method, 'POST');
  assert.equal(requests[0].body, file);
  assert.equal(requests[0].headers['Content-Type'], binary);
  assert.equal(requests[0].headers['X-SA02M-CSRF'], 'mock');
  assert.equal(el('config-archive-paths').textContent, sample.changes[0]);
  assert.equal(el('config-archive-apply').disabled, true);
  await ui.restoreConfigArchive();
  assert.equal(requests.length, 1);
  el('config-archive-agree').checked = true;
  ui.onConfigArchiveConfirm();
  assert.equal(el('config-archive-apply').disabled, false);
  await Promise.all([ui.restoreConfigArchive(), ui.restoreConfigArchive()]);
  assert.equal(requests.length, 2);
  assert.equal(requests[1].url, 'cgi-bin/config_archive.cgi?op=restore');
  assert.equal(requests[1].method, 'POST');
  assert.equal(requests[1].headers['Content-Type'], 'application/json');
  assert.equal(requests[1].headers['X-SA02M-CSRF'], 'mock');
  assert.deepEqual(JSON.parse(requests[1].body), {confirm:true, preview_id:sample.preview_id});
  assert.equal(el('config-archive-preview').hidden, true);
  assert.match(el('config-archive-status').textContent, /перезагруз/i);
});

test('invalid selection, failed preview, changed files or cancel invalidate prior approval', async () => {
  for (const next of [null, {size:0,name:'empty.sa02backup'}, {size:67108865,name:'big.sa02backup'},
    {size:1,name:'old.tar.gz'}, pick()]) {
    const {ui, el, requests} = panel(Response.json(sample), Response.json({...sample,preview_id:'bad'}));
    await ui.previewConfigArchive(pick());
    el('config-archive-agree').checked = true;
    if (next) await ui.previewConfigArchive(next);
    else ui.cancelConfigArchive();
    assert.equal(el('config-archive-preview').hidden, true);
    assert.equal(el('config-archive-agree').checked, false);
    await ui.restoreConfigArchive();
    assert.equal(requests.length, next instanceof File ? 2 : 1);
  }
  const {ui, el, requests} = panel(Response.json(sample), Response.json({ok:false,error_code:'E_CHANGED'}));
  await ui.previewConfigArchive(pick());
  el('config-archive-agree').checked = true;
  await ui.restoreConfigArchive();
  assert.equal(el('config-archive-status').className, 'web-upd-status is-err');
  el('config-archive-agree').checked = true;
  await ui.restoreConfigArchive();
  assert.equal(requests.length, 2);
});

test('no changes, incomplete differences or an unrelated restore result cannot authorize a write', async () => {
  for (const reply of [{...sample,changes:[],changed:0}, {...sample,changes:[]}, {...sample,changes:['']},
    {...sample,changed:5}, {...sample,preview_id:[sample.preview_id]}]) {
    const {ui,el,requests} = panel(Response.json(reply));
    await ui.previewConfigArchive(pick());
    assert.equal(el('config-archive-preview').hidden,true);
    el('config-archive-agree').checked = true;
    await ui.restoreConfigArchive();
    assert.equal(requests.length,1);
  }
  const {ui,el} = panel(Response.json(sample),Response.json({...sample,preview_id:'a'.repeat(64)}));
  await ui.previewConfigArchive(pick());
  el('config-archive-agree').checked = true;
  await ui.restoreConfigArchive();
  assert.equal(el('config-archive-status').className,'web-upd-status is-err');
});

test('a suspended tab cannot confirm an expired preview even before its timer fires', async () => {
  const {ui, el, requests} = panel(Response.json(sample));
  let now = 1000;
  ui.Date = {now: () => now};
  await ui.previewConfigArchive(pick());
  el('config-archive-agree').checked = true;
  now += 600001;
  await ui.restoreConfigArchive();
  assert.equal(requests.length, 1);
  assert.equal(el('config-archive-preview').hidden, true);
  assert.equal(el('config-archive-agree').checked, false);
  assert.match(el('config-archive-status').textContent, /устарела/);
});
