import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const url = new URL('../../www/network_config/static/js/gateway.js', import.meta.url);
const code = fs.readFileSync(url, 'utf8').replace(/\}\)\(\);\s*$/, `
  window.renderIdentity = _downstreamIdentityHtml;
  window.setStatus = status => { _status = status; };
})();`);
const context = { window: {}, uiT: x => x };
vm.runInNewContext(code, context);
const { renderIdentity, setStatus } = context.window;
const st = {
  running: true, mode: 'rtu_over_tcp',
  last_downstream_identity: { serial: 0xFEFF0001, unit: 6, outer_fc: 0x60, serial_hex: '<malformed>' },
};
assert.equal(renderIdentity(st), String(0xFEFF0001) + ' (0xFEFF0001) · Modbus 6 · FC 0x60');
assert.equal(renderIdentity({ ...st, running: false }), '—');
assert.match(renderIdentity({ ...st, mode: 'transparent' }), /SN не извлекается/);
assert.equal(renderIdentity({ ...st, last_downstream_identity: { serial: -1, unit: 6, outer_fc: 0x46 } }), '—');
setStatus({ stale: true });
assert.equal(renderIdentity(st), '—');
console.log('Gateway downstream serial display: 5 checks PASS');
