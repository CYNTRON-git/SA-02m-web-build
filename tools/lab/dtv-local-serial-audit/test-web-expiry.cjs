'use strict';
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const test = require('node:test');
const script = fs.readFileSync(path.resolve(__dirname,
  '../../../www/network_config/static/js/dtv-local-serial.js'), 'utf8');

function simulate({budget = 20000, elapsed = 100, hidden = false, wallSkew = 0} = {}) {
  const birth = 100000;
  const receipt = {dataset: {validMs: String(budget)}, hidden: true, textContent: '0123'};
  const message = {hidden: false};
  const events = {};
  const doc = {hidden, getElementById: id => id.endsWith('receipt') ? receipt : message,
    addEventListener: (key, fn) => { events[key] = fn; }};
  const timers = [];
  let slept = wallSkew;
  vm.runInNewContext(script, {
    document: doc,
    window: {addEventListener: doc.addEventListener},
    performance: {timeOrigin: birth, now: () => elapsed},
    Date: {now: () => birth + elapsed + slept},
    setTimeout: (callback, delay) => timers.push({callback, delay})
  });
  return {receipt, message, events, doc, timers, suspend: delta => { slept += delta; }};
}

test('fresh at navigation, foreground and expires within server or browser limit', () => {
  for (const [budget, delay] of [[20000, 14900], [500, 400]]) {
    const w = simulate({budget});
    assert.equal(w.receipt.hidden, false);
    assert.equal(w.message.hidden, true);
    assert.equal(w.timers[0].delay, delay);
    w.timers[0].callback();
    assert.equal(w.receipt.hidden, true);
    assert.equal(w.receipt.textContent, '');
  }
});

test('expired, invalid, hidden or suspended response is never shown', () => {
  for (const options of [{budget: 25}, {budget: 'x'}, {hidden: true}, {wallSkew: 60000}]) {
    const w = simulate(options);
    assert.equal(w.receipt.hidden, true);
    assert.equal(w.receipt.textContent, '');
    assert.equal(w.timers.length, 0);
  }
});

test('hide/history and focus after system suspend clear without replay', () => {
  for (const event of ['pagehide', 'visibilitychange', 'focus']) {
    const w = simulate();
    w.doc.hidden = event === 'visibilitychange';
    if (event === 'focus') w.suspend(60000);
    w.events[event]();
    assert.equal(w.receipt.hidden, true);
    assert.equal(w.receipt.textContent, '');
  }
});
