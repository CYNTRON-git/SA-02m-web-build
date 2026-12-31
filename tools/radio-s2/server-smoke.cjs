// Use the official server and the mock driver published with that exact server.
// All radio calls below terminate at the synthetic lamp and sensor.
const { EventEmitter } = require('node:events');
const path = require('node:path');
const { ZwavejsServer, serverVersion } = require('@zwave-js/server');
const { createMockDriver } = require(path.resolve(path.dirname(require.resolve('@zwave-js/server')), '../mock/index.js'));
const { SecurityClass } = require('@zwave-js/core');
const { InterviewStage, NodeStatus, SetValueStatus, libVersion } = require('zwave-js');
const assert = require('node:assert/strict');

function device(number, cc, security, initialValue) {
  const node = new EventEmitter();
  const dimmer = cc === 38;
  const prop = dimmer ? 'currentValue' : 'Air temperature';
  let current = initialValue;
  const valueId = {endpoint: 0, commandClass: cc, property: prop};
  const targetId = {...valueId, property: 'targetValue'};
  return Object.assign(node, {
    nodeId: number, index: 0, status: NodeStatus.Alive, ready: true, protocol: 0,
    manufacturerId: 123, productId: 45, productType: 67, isControllerNode: false,
    interviewStage: InterviewStage.Complete, isListening: true, isSecure: true,
    deviceClass: { basic: 4, generic: {key: dimmer ? 17 : 33}, specific: {key: 1} },
    dsk: Buffer.alloc(16, number),
    getHighestSecurityClass: () => security,
    hasSecurityClass: requested => security === requested,
    getAllEndpoints: () => [node], getEndpoint: index => index === 0 && node,
    getSupportedCCInstances: () => [{ccId: cc}], getCCVersion: () => 4,
    isCCSecure: id => id === cc,
    getDefinedValueIDs: () => dimmer ? [valueId, targetId] : [valueId],
    getValueMetadata: id => ({type: 'number', readable: id.property === prop, writeable: id.property === 'targetValue',
      ...(!dimmer && {unit: '°C', ccSpecific: {sensorType: 1, scale: 0}})}),
    getValue: () => 99, // deliberately different from live state
    async pollValue(id) { assert.deepEqual(id, valueId); return current; },
    async setValue(id, level) {
      assert(dimmer && security === SecurityClass.S2_Authenticated);
      assert.deepEqual(id, targetId);
      current = level;
      node.emit('value updated', node, {...valueId, newValue: 99});
      return {status: SetValueStatus.Success};
    }
  });
}
async function run() {
  assert.equal(serverVersion, '3.13.0');
  assert.equal(libVersion, '15.34.0');
  const driver = createMockDriver();
  driver.serialPort = '/dev/serial/by-id/usb-Mock-if00-port0';
  Object.assign(driver.controller, {homeId: 123, ownNodeId: 1, manufacturerId: 0x147, productType: 0x401,
    productId: 0x301, status: 0, inclusionState: 0, rfRegion: 7});
  for (const n of [device(3, 38, SecurityClass.S2_Authenticated, 55),
                   device(4, 49, SecurityClass.S2_AccessControl, 21.5),
                   device(5, 38, SecurityClass.S0_Legacy, 11)]) {
    driver.controller.nodes.set(n.nodeId, n);
  }
  const server = new ZwavejsServer(driver, {host:'127.0.0.1',port:3045, enableDNSServiceDiscovery:false,
    logger: {debug(){}, info(){}, warn(){}, error(){}}});
  await server.start(false);
  process.stdout.write('ready\n');
  process.on('SIGTERM', async () => { await server.destroy(); process.exit(0); });
}
run().catch(error => { console.error(error.name); process.exit(1); });
