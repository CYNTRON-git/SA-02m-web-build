// Pass the output directory from test-mqtt-scan-cgi-wire.py. This replays its
// actual CGI records into the shipped JS stream parser, without a controller.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const out = process.argv[2];
if (!out) throw Error('Usage: node test-mqtt-scan-cgi-replay.cjs <SCANTEST_OUTPUT>');
const src = fs.readFileSync(path.join(__dirname, '../../www/network_config/static/js/mqtt.js'), 'utf8');
const start = src.indexOf('function takeScanLine('), end = src.indexOf('async function runScan()', start);
assert.ok(start > 0 && end > start);
async function parse(text) {
  const env = {
    TextDecoder, withCsrfHeaders: h => h,
    fetch: async (url, opts) => {
      assert.equal(url, 'cgi-bin/mqtt_scan.cgi'); assert.equal(opts.credentials, 'include');
      assert.equal(opts.method, 'POST');
      const buf = new TextEncoder().encode(text);
      let at = 0;
      return new Response(new ReadableStream({pull(c) {
        if (at >= buf.length) return c.close();
        const len = 1 + at % 7;
        c.enqueue(buf.slice(at, at + len)); at += len;
      }}));
    }
  };
  const submit = vm.runInNewContext(src.slice(start, end) + '\npostScanPhase', env);
  return submit({phase:'fast'}, undefined, () => {}, () => {});
}
(async () => {
  const get = name => fs.readFileSync(path.join(out, name + '.ndjson'), 'utf8');
  const cases = {empty:'empty', silent:'timeout', complete:'complete', partial:'partial',
    crc:'partial', legacy_empty:'empty', legacy_complete:'complete', conflict:'complete'};
  for (const [file, status] of Object.entries(cases)) {
    const r = await parse(get(file));
    assert.equal(r.error, null); assert.equal(r.done.fast_scan.status, status);
    assert.deepEqual(JSON.parse(JSON.stringify(r.done)), JSON.parse(get(file).trim().split('\n').at(-1)));
  }
  const main = (await parse(get('complete'))).done;
  assert.equal(main.devices[0].fast_serial, 0x80ff0001);           // unsigned wire SN
  const conflict = (await parse(get('conflict'))).done;
  assert.equal(conflict.devices.length, 1); assert.equal(conflict.devices[0].addr, 15);
  assert.equal(conflict.devices[0].fast_serial, 0xff00ff03);      // significant FFs
  assert.deepEqual(Array.from(conflict.fast_scan.address_conflicts[0].serials), [0x80ff0001, 0xffff0002]);
  const noTerminal = get('complete').trim().split('\n').slice(0, -1).join('\n');
  for (const truncated of [noTerminal, get('empty').slice(0,-8), '', '{"event":"progress"}\n']) {
    const r = await parse(truncated);
    assert.equal(r.error.error, 'invalid_response'); assert.ok(!r.done);
  }
  console.log('CGI -> fragmented web-stream parser: 8 valid traces; 4 incomplete responses rejected.');
})().catch(err => { console.error(err); process.exitCode = 1; });
