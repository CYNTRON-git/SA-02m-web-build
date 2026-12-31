// Diskless QEMU only. The optional second process is a throwaway Matter.js lamp.
import { WebSocket } from 'ws';
import { existsSync, readFileSync } from 'node:fs';
if (process.ppid !== 1 || process.cwd() !== '/lab') throw Error('Disposable guest required');
const fixture=process.env.MATTER_QEMU_FIXTURE==='1';
console.log('Node',process.arch,process.version);
const abort = setTimeout(() => {console.log('Listening timeout'); process.exit(2);}, 360000);
const poll = setInterval(() => {
  const file = '/run/sa02m-matter.sock';
  if(!existsSync(file) || (fixture && !existsSync('fixture-code'))) return;
  clearInterval(poll);
  const socket = new WebSocket('ws+unix://'+file+':/ws');
  socket.on('error', () => { console.log('WebSocket error'); process.exit(3); });
  const ask = (message_id,command,args={})=>socket.send(JSON.stringify({message_id,command,args}));
  const stop = () => {
    clearTimeout(abort);
    socket.close();
    process.kill(process.pid,'SIGINT');
  };
  let node_id;
  socket.on('message', frame => {
    const msg = JSON.parse(frame.toString());
    if(msg.event) return;
    if(msg.schema_version === 15 && typeof msg.sdk_version === 'string') {
      console.log('OHF API 15 listening');
      ask('smoke','start_listening');
    } else if (msg.message_id === 'smoke' && Array.isArray(msg.result) && !msg.result.length) {
      console.log('Matter Server start_listening PASS, process memory (KiB)',Math.ceil(process.memoryUsage().rss/1024));
      if(!fixture) return stop();
      ask('discover','discover');
    } else if (msg.message_id === 'discover' && msg.result?.length===1) {
      console.log('Isolated mDNS discovery PASS');
      ask('pair','commission_with_code',{code:readFileSync('fixture-code','utf8'),network_only:true,discovery_timeout_s:45});
    } else if (msg.message_id === 'pair' && Number.isSafeInteger(msg.result?.node_id)) {
      console.log('Virtual commissioning PASS');
      node_id = msg.result.node_id;
      ask('on','device_command',{node_id,endpoint_id:1,cluster_id:6,command_name:'On',payload:{}});
    } else if (msg.message_id === 'on' && msg.result===null) {
      ask('read','read',{node_id,attribute_paths:['1/6/0'],fabric_filtered:true});
    } else if (msg.message_id === 'read' && msg.result?.attributes?.['1/6/0']===true) {
      console.log('Real Matter On readback PASS, process memory (KiB)',Math.ceil(process.memoryUsage().rss/1024));
      stop();
    } else { console.log('Unexpected reply',msg.message_id,msg.error_code); process.exit(4); }
  });
}, 1000);
await import('./node_modules/matter-server/dist/esm/bin.js');
