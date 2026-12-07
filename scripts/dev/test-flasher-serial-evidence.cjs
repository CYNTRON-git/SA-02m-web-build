const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('www/network_config/static/js/flasher.js', 'utf8');
const env = {state: {devices: []}};
const get = (name) => {
  const pattern = new RegExp('^  function ' + name + '\\([^]*?^  }', 'm');
  const match = source.match(pattern);
  assert(match, name);
  return match[0];
};
vm.createContext(env);
vm.runInContext([
  'serialU32', 'serialHex', 'serialUnread', 'serialDetail', 'scanDeviceRowKey',
  'mergeScanField', 'upsertScannedDevice', 'deviceSerialNumeric',
].map(get).join('\n') + '\nfunction firmwareIdentityMissing(s) { return !s || s === "—"; }', env);
assert.equal(env.serialHex(0x80ff0001), '0x80FF0001');
assert.equal(env.serialDetail({serial: 0x80ff0001}), '2164195329');
for (const v of [0, -1, 0xFFFFFFFF, 0x100000000, '0', undefined]) assert.equal(env.serialHex(v), '—');
const item = {address: 11, serial: 235596385, serial_hex: '0x0E0AEA61', serial_dec: '235596385',
  baudrate: 115200, parity: 'N', stopbits: 1, wb_scan_serial: 235596385, serial_state: 'fast'};
env.upsertScannedDevice(item);
env.upsertScannedDevice({...item, serial: 0, serial_dec: '', serial_hex: '—', serial_state: 'conflict'});
assert.equal(env.state.devices[0].serial, 0);
assert.equal(env.state.devices[0].serial_dec, '');
assert.equal(env.serialDetail(env.state.devices[0]), 'Источники SN расходятся');
assert.equal(env.deviceSerialNumeric(env.state.devices[0]), 0xFFFFFFFF);
env.upsertScannedDevice({...item, address: 12});
env.upsertScannedDevice({...item, wb_scan_serial: 235596386});
assert.equal(env.state.devices.length, 3);
console.log('Flasher web serial evidence: high-bit, unknown, conflict invalidation, route keys PASS');
