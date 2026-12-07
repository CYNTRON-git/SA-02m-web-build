const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const vm = require('node:vm');
const source = readFileSync(join(__dirname, '../../www/network_config/static/js/mqtt.js'), 'utf8');
function def(name) {
  const pos = source.indexOf((name === 'pollMonitorDevice' ? 'async ' : '') + 'function ' + name + '(');
  assert.ok(pos >= 0);
  return source.slice(pos, source.indexOf('\n}', pos) + 2);
}
const _config = {devices: [
  {id: 'mr', type: 'mr02m'}, {id: 'dtv', type: 'dtv'}, {id: 'ce', type: 'ce02m3'},
  {id: 'wb', type: 'template'}, {id: 'led', type: 'led'},
]};
const context = vm.createContext({_config});
vm.runInContext(['scanSerialHex', 'observedNativeSerialText', 'formatLiveDisplay'].map(def).join('\n'), context);
const format = (id, value, isError = false) => context.formatLiveDisplay('serial', {value, isError}, id);
for (const id of ['mr', 'dtv', 'ce', 'led']) {
  assert.equal(format(id, '2164195329'), '2164195329 (0x80FF0001)');
  assert.equal(format(id, '0x80ff0001'), '2164195329 (0x80FF0001)');
  assert.equal(format(id, '00001234'), '1234 (0x000004D2)');
  assert.equal(format(id, '1'), '1 (0x00000001)');
  for (const invalid of ['0', '0xFFFFFFFF', '4294967296', '-1', '1e8', '8000FF11', '0x00GG002A']) {
    assert.equal(format(id, invalid), '—');
  }
  assert.equal(format(id, '2164195329', true), '⚠');
}
assert.equal(format('wb', 'WB-SN-000123'), 'WB-SN-000123');
assert.equal(format('wb', '2164195329'), '2164195329');
console.log('MQTT live serial formatting passed');

const log = {
  children: [], querySelector: () => null,
  appendChild(frag) { this.children.push(...frag.children); },
};
const cell = {parentElement: {querySelector: () => null}};
Object.assign(context, {
  _liveByDevice: Object.create(null),
  _monitorPaused: false, _monitorPrimed: false,
  _monitorLastVal: Object.create(null), _monitorQueue: [], _monitorFlushRaf: 0,
  isAccordionOpen: () => false, requestAnimationFrame: () => 1,
  uiT: (s) => s, h: (tag, attrs, ...children) => ({tag, attrs, children}),
  document: {
    getElementById: () => log,
    createDocumentFragment: () => ({children: [], appendChild(el) { this.children.push(el); }}),
  },
});
vm.runInContext(['topicPath', 'ingestMonitorTopic', 'setLiveValue', 'updateLiveCell',
  'pollMonitorDevice', 'queueMonitorLine', 'flushMonitorQueue'].map(def).join('\n'), context);
const topic = '/devices/led/controls/serial';
const event = {topic, value: '2164195329', ts: '01:02:03'};
const err = {topic: topic + '/meta/error', value: 'r', ts: '01:02:04'};
const snapshots = [
  {ok: true, source: 'cache', events: [event]},
  {ok: true, source: 'cache', events: [event, err]},
  {ok: false, events: []},
  {ok: true, source: 'cache', events: [event]},
];
context.apiGet = async () => snapshots.shift();
(async () => {
  await context.pollMonitorDevice('led');
  context.updateLiveCell('led', 'serial', cell);
  assert.equal(cell.textContent, '2164195329 (0x80FF0001)');
  await context.pollMonitorDevice('led');
  context.updateLiveCell('led', 'serial', cell);
  assert.equal(cell.textContent, '⚠');
  assert.match(cell.className, /mqtt-ch-live-err/);
  assert.equal(context._liveByDevice.led.serial.value, '2164195329');
  context.flushMonitorQueue();
  assert.match(log.children.at(-1).children.at(-1).children[0], /Данные устарели/);
  await context.pollMonitorDevice('led');
  context.updateLiveCell('led', 'serial', cell);
  assert.equal(cell.textContent, '⚠');
  await context.pollMonitorDevice('led');
  context.updateLiveCell('led', 'serial', cell);
  assert.equal(cell.textContent, '2164195329 (0x80FF0001)');
  assert.match(cell.className, /mqtt-ch-live-ok/);
  console.log('MQTT monitor stale / same-SN recovery passed');
})().catch(err => { console.error(err); process.exitCode = 1; });

