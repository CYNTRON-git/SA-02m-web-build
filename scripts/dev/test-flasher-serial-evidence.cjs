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
  'mergeScanField', 'preserveScanSelection', 'upsertScannedDevice', 'replaceScannedDevices', 'deviceSerialNumeric',
  'buildConfigSnapshotStubFromDevice', 'configDeviceFromSnapshot', 'targetNeedsFirmwareIdentification',
  'sortDevicesByAddress', 'isDeviceConfigSupported',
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

Object.assign(env, {
  selectedDeviceKeysFromIndices: () => [], restoreSelectionByKeys: () => {},
  currentConfigDevice: () => env.state.devices[0],
  deviceConfigKindFromSignature: () => 'ce', resolveApplicationLineProfile: () => item,
});
env.state.selectedDeviceIndices = new Set();
const ordinary = {...item, wb_scan_serial: null, signature: 'CE02M3', serial_state: 'input_match'};
env.replaceScannedDevices([ordinary]);
const stub = env.buildConfigSnapshotStubFromDevice(ordinary);
env.configDeviceFromSnapshot(stub);
assert.equal(env.state.devices[0].serial_state, 'input_match');
const foreign = {...ordinary, serial: 235596386, signature: 'LED'};
env.upsertScannedDevice(foreign);
assert.equal(env.state.devices[0].serial_state, 'conflict');
assert.equal(env.state.devices[0].signature, 'CE02M3');
assert.equal(env.targetNeedsFirmwareIdentification(env.state.devices[0]), true);
env.replaceScannedDevices([foreign]);
assert.equal(env.state.devices[0].serial, 0);
env.replaceScannedDevices([ordinary]);
assert.equal(env.state.devices[0].serial, ordinary.serial);
env.configDeviceFromSnapshot({...stub, info: {...stub.info, serial: 0,
  serial_state: 'conflict', signature: 'LED'}, network: {...stub.network, address: 12}});
assert.equal(env.state.devices[0].address, ordinary.address);
assert.equal(env.state.devices[0].signature, 'CE02M3');
assert.equal(env.targetNeedsFirmwareIdentification(env.state.devices[0]), true);
console.log('Flasher card selection: stub, same-address replacement, denial, and recovery PASS');

env.state.configOpen = true;
env.state.configDeviceIdx = 0;
env.currentConfigDevice = () => env.state.devices[env.state.configDeviceIdx];
env.deviceAddressNumeric = d => d.address;
const other = {...ordinary, address: 3};
env.replaceScannedDevices([ordinary, other]);
env.sortDevicesByAddress();
assert.equal(env.currentConfigDevice().address, ordinary.address);
env.replaceScannedDevices([other, ordinary]);
assert.equal(env.currentConfigDevice().address, ordinary.address);
env.replaceScannedDevices([other]);
assert.equal(env.currentConfigDevice(), undefined);
env.state.configOpen = false;
const duplicate = {...item, wb_scan_serial: item.wb_scan_serial+1, serial: item.serial+1};
env.state.devices = [item, duplicate];
assert.equal(env.isDeviceConfigSupported(item), false);
env.state.devices = [item, {...duplicate, baudrate: 9600}];
assert.equal(env.isDeviceConfigSupported(item), true);
console.log('Flasher open-card retention, removed row, duplicate address denial PASS');
