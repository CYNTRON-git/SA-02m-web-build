const assert = require('node:assert/strict');
let _scanView, _scanGen = 0, _scanAbort, _scanStdProgress, _scanWindow;
let calls = [], lastStatus, added = [];
const SCAN_FAST_PCT = 10;
const uiT = (x) => x, setScanProgress = () => {}, setScanStatus = (x) => {lastStatus = x;};
const scanAddrWindows = () => [{lo:1,hi:32}];
const scanTypeOptions = () => [['led','LED']], scanPreselectType = (d) => d.type;
const scanShortName = () => 'LED', scanTypeHint = () => 'LED';
const findListedDevice = () => null, refreshScanAddAll = () => {}, scanListedCheck = () => h('span', {});
const addDeviceFromScan = (d) => added.push(d.addr);
const withCsrfHeaders = (x) => x;
const h = (tag, attrs, ...children) => ({
  tag, attrs, children, value: attrs?.value || '',
  appendChild(x) { this.children.push(x); },
  addEventListener() {},
  replaceWith() {},
});
const ids = {};
global.document = {
 getElementById(id) { return ids[id] ??= h('stub', {value: ({
 'mqtt-scan-port':'/dev/COM1', 'mqtt-scan-baud':'115200', 'mqtt-scan-range':'32',
 })[id]}); },
};
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const source = readFileSync(join(__dirname, '../../www/network_config/static/js/mqtt.js'), 'utf8');
const begin = source.indexOf('function beginScanResults(');
const run = source.indexOf('async function runScan()', begin);
const end = source.indexOf('\nfunction ', run + 1);
assert.ok(begin >= 0 && run > begin && end > run, 'scan functions exist');
eval(source.slice(begin, end) + "\n\nglobal.fetch = async (url, opts) => {\n assert.equal(url, 'cgi-bin/mqtt_scan.cgi');\n const request = JSON.parse(opts.body);\n calls.push(request);\n const done = (extra) => new Response(JSON.stringify({event:'done', ok:true, ...extra}));\n if (request.phase === 'fast') return done({\n  fast_scan:{status:'complete', address_conflicts:[{addr:12,serials:[0x1ff37,0xffffffff]}]},\n  devices:[{addr:12,type:'led'}, {addr:15,type:'led',fast_serial:0x80ff0001}],\n });\n assert.deepEqual([...request.known_addrs].sort((a,b)=>a-b), [12,15]);\n return done({devices:[{addr:12,type:'led'}, {addr:15,type:'led'}]});\n};\n(async () => {\n await runScan();\n assert.equal(calls.length, 2);\n assert.equal(calls[0].fast_profile, 'modern');\n assert.ok(!('fast_profile' in calls[1]));\n assert.deepEqual(_scanView.devices.map(x=>x.addr), [15]);\n assert.equal(added.length, 0);\n const rows = _scanView.tbody.children;\n assert.equal(rows.length, 1);\n assert.match(rows[0].children[1].children[0], /SN 0x80FF0001/);\n rows[0].children[2].children[0].value = 'led';\n rows[0].children[4].children[0].onclick();\n assert.deepEqual(added, [15]);\n const alert = _scanView.el.children.find(x => x.attrs?.role === 'alert');\n assert.equal(alert.children[1].children[0].children[0], '12: 0x0001FF37, 0xFFFFFFFF');\n assert.match(lastStatus, /Найдено: 1/);\n ids['mqtt-scan-fast-profile'].value='legacy';\n calls.length=0;\n await runScan();\n assert.equal(calls.length,2);\n assert.equal(calls[0].fast_profile,'legacy');\n assert.ok(!('fast_profile' in calls[1]));\n console.log('MQTT web conflict scan passed');\n})().catch(err=>{console.error(err); process.exitCode = 1;});\n");
