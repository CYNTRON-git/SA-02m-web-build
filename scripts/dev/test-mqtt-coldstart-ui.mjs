#!/usr/bin/env node
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const js = readFileSync(new URL('../../www/network_config/static/js/mqtt.js', import.meta.url), 'utf8');
const start = js.indexOf('function forgetDeviceLive(');
const finish = js.indexOf('/** Тип модуля,', start);
assert.ok(start > 0 && finish > start, 'tests must execute the actual snapshot admission functions');

const ctx = {
  _liveByDevice: { meter: { serial: 'old' } },
  _liveUnits: { meter: {} }, _liveUptimeAnchor: { meter: {} },
  _liveSensorTypes: { meter: {} }, _liveSnapshotGeneration: { meter: 'old' },
  _aiTypeReadSeq: {}, _config: { devices: [] },
  refreshLiveCellsForDevice() {}, renderModuleTypeMismatch() {},
  aiTypeSweepPending() {}, aiTypeReconcilePending() {}, setLiveUptimeAnchor() {},
  sweepDoPending() {}, sweepAoPending() {},
  setLiveValue(id, key, value) { (ctx._liveByDevice[id] ||= {})[key] = value; },
};
vm.createContext(ctx);
vm.runInContext(js.slice(start, finish), ctx);
const healthy = (generation, serial) => ({ ok:true, freshness:'observed', generation, controls:{serial} });
assert.equal(ctx.useLiveSnapshotGeneration('meter',{ok:true, freshness:'unconfirmed'}),false);
assert.equal(ctx._liveByDevice.meter,undefined);
assert.equal(ctx._liveUptimeAnchor.meter,undefined);
assert.equal(ctx._liveSensorTypes.meter,undefined);
ctx._liveByDevice.meter = {serial:'prior-generation'};
ctx._liveSnapshotGeneration.meter = 'old';
assert.equal(ctx.useLiveSnapshotGeneration('meter',healthy('new','new-read')),true);
assert.equal(ctx._liveByDevice.meter,undefined);

const replies = [];
ctx.apiGet = () => new Promise(resolve => replies.push(resolve));
const slower = ctx.prefetchDeviceLive('meter');
const faster = ctx.prefetchDeviceLive('meter');
replies[1](healthy('new','new-read'));
await faster;
replies[0](healthy('old','late-read'));
assert.equal(await slower,null);
assert.equal(ctx._liveByDevice.meter.serial,'new-read');
const partial = ctx.prefetchDeviceLive('meter');
replies[2]({ok:true, freshness:'observed', generation:'same-owner.1',
           controls:{temperature:'22.5'}});
await partial;
assert.equal(ctx._liveByDevice.meter.serial,undefined);
assert.equal(ctx._liveByDevice.meter.temperature,'22.5');
ctx._liveByDevice.meter.serial = 'from-before-outage';
const sameWireGeneration = ctx.prefetchDeviceLive('meter');
replies[3]({ok:true, freshness:'observed', generation:'same-owner.1',
           controls:{temperature:'23'}});
await sameWireGeneration;
assert.equal(ctx._liveByDevice.meter.serial,undefined);

const m1 = js.indexOf('async function pollMonitorDevice(');
const m2 = js.indexOf('function startMonitor(',m1);
ctx._monitorPaused = false;
ctx._monitorPrimed = true;
ctx._monitorLastVal = {'/devices/meter/controls/serial':'same'};
ctx.document = {getElementById() { return null; }};
ctx.queueMonitorLine = () => {};
ctx.topicPath = (d,n) => '/devices/' + d + '/controls/' + n;
let applied = [];
ctx.ingestMonitorTopic = (t,v) => applied.push([t,v]);
ctx.apiGet = async () => ({ok:true, freshness:'observed', generation:'same-owner.2',
    source:'cache', events:[{topic:'/devices/meter/controls/serial',value:'same'}]});
vm.runInContext(js.slice(m1,m2),ctx);
await ctx.pollMonitorDevice('meter');
assert.deepEqual(applied,[['/devices/meter/controls/serial','same']]);
console.log('MQTT cache generation, partial recovery, unknown and response ordering: PASS');
