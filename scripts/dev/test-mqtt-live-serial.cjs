const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const vm = require('node:vm');
const source = readFileSync(join(__dirname, '../../www/network_config/static/js/mqtt.js'), 'utf8');
function def(name) {
  const pos = source.indexOf('function ' + name + '(');
  assert.ok(pos >= 0);
  return source.slice(pos, source.indexOf('\n}', pos) + 2);
}
const _config = {devices: [
  {id: 'mr', type: 'mr02m'}, {id: 'dtv', type: 'dtv'}, {id: 'ce', type: 'ce02m3'},
  {id: 'wb', type: 'template'},
]};
const context = vm.createContext({_config});
vm.runInContext(['scanSerialHex', 'observedNativeSerialText', 'formatLiveDisplay'].map(def).join('\n'), context);
const format = (id, value, isError = false) => context.formatLiveDisplay('serial', {value, isError}, id);
for (const id of ['mr', 'dtv', 'ce']) {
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

