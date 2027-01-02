/** SA-02m outbound Matter bridge. The only command channel is its parent's stdio. */
import {readFileSync, lstatSync, realpathSync, openSync, writeFileSync, fsyncSync, renameSync, closeSync} from 'node:fs';
import {isAbsolute, join} from 'node:path';
import {networkInterfaces} from 'node:os';
import {randomBytes} from 'node:crypto';
import {parseArgs} from 'node:util';
import {matchIdentity} from './identity-policy.mjs';
import {productIdentity} from './attestation.mjs';
import {Commands, Gate, Refusal, check, measurement, level, percent, actors} from './model.mjs';
import {ServerNode, Environment, Endpoint, Logger, LogLevel, Seconds, Crypto, Network} from '@matter/main';
import {NodeJsNetwork} from '@matter/nodejs';
import {AggregatorEndpoint} from '@matter/main/endpoints/aggregator';
import {BridgedDeviceBasicInformationServer, OccupancySensingServer} from '@matter/main/behaviors';
import {OnOffLightDevice, OnOffPlugInUnitDevice, DimmableLightDevice, ContactSensorDevice,
    OccupancySensorDevice, TemperatureSensorDevice, HumiditySensorDevice, LightSensorDevice,
    WaterLeakDetectorDevice} from '@matter/main/devices';
import {DeviceCommissioner, PaseClient} from '@matter/protocol';
import {Status, StatusResponseError} from '@matter/types';

// Never send SDK output or onboarding information to journald/stdout.
process.umask(0o077);
Logger.level=LogLevel.FATAL;
Logger.destinations={};
const env=Environment.default;
env.vars.set('runtime.signals',false);
env.vars.set('ble.enable',false);
const byEndpoint=new WeakMap();
const devices=new Map();
let server, aggregator, storage, registry, writing=false, stopping=false;
let interfaceName, addressSet, product;
function argumentsFor(checkOnly) {
    try {
        const options={attestation:{type:'string'},'credential-fd':{type:'string'}};
        if (checkOnly) options['check-attestation']={type:'boolean'};
        else Object.assign(options,{storage:{type:'string'},interface:{type:'string'},port:{type:'string'}});
        const {tokens,values}=parseArgs({options,tokens:true});
        check(tokens.length===Object.keys(values).length && tokens.every(t=>t.kind==='option'),'attestation');
        if (checkOnly) check(values['check-attestation']===true && values.attestation==='production','attestation');
        return values;
    } catch {
        throw new Refusal('attestation');
    }
}
let pending=0, work=Promise.resolve();

function send(message) {
    if (process.stdout.writableLength>131072) throw new Refusal('backpressure');
    process.stdout.write(JSON.stringify(message)+'\n');
}
const gate=new Gate(send);

function unsupported() {
    throw new StatusResponseError('Not supported by actuator',Status.UnsupportedCommand);
}
async function forward(behavior, target) {
    const device=byEndpoint.get(behavior.endpoint);
    if (!device?.online || !behavior.context.session?.fabric || writing || stopping)
        throw new StatusResponseError('Unavailable', Status.Failure);
    const row=devices.get(device.key);
    if (!row || row.device!==device) throw new StatusResponseError('Removed',Status.Failure);
    // The Matter transaction may still roll back after the device relays
    // readback. Require one verified snapshot before skipping this key again.
    row.applied=undefined;
    let report;
    try {
        report=await gate.write(device,target);
    } catch (err) {
        throw new StatusResponseError('Device did not acknowledge',err.message==='busy'?Status.Busy:Status.Failure);
    }
    if (row.device!==device || !device.online) throw new StatusResponseError('Removed',Status.Failure);
    device.values=report;
    const agent=behavior.agent;
    agent.onOff.state.onOff=report.power;
    if (device.kind==='dimmer') agent.levelControl.state.currentLevel=level(report.brightness);
}

// Wait for confirmed readback inside the invoking transaction. Local updates
// use endpoint.set(), so a telemetry update cannot start another write.
function controlled(type, dimmer=false) {
    class Relay extends type.requirements.OnOffServer {
        on() { return forward(this,{power:true}); }
        off() { return forward(this,{power:false}); }
        toggle() { return forward(this,{power:!this.state.onOff}); }
        offWithEffect() { return this.off(); }
        onWithRecallGlobalScene() { return this.on(); }
        onWithTimedOff() { return unsupported(); }
    }
    class NoSceneRecall extends type.requirements.ScenesManagementServer {
        recallScene() { return unsupported(); }
    }
    if (!dimmer) return type.with(Relay,NoSceneRecall);
    class Dimmer extends type.requirements.LevelControlServer {
        // No autonomous transition may generate a second write.
        handleOnOffChange() {}
        moveToLevelLogic(n) { return forward(this,{brightness:percent(n)}); }
        moveToLevelWithOnOff({level:n}) {
            if (n===0) return forward(this,{power:false});
            return forward(this,{brightness:percent(n)});
        }
        stepLogic(mode,size) {
            const n=(this.state.currentLevel??1)+(mode===0?size:-size);
            return forward(this,{brightness:percent(Math.min(254,Math.max(1,n)))});
        }
        moveLogic() { return unsupported(); }
        stopLogic() {}
    }
    return type.with(Relay,NoSceneRecall,Dimmer);
}
const types={
    light:controlled(OnOffLightDevice),dimmer:controlled(DimmableLightDevice,true),
    outlet:controlled(OnOffPlugInUnitDevice),temperature:TemperatureSensorDevice,
    humidity:HumiditySensorDevice,illuminance:LightSensorDevice,contact:ContactSensorDevice,
    leak:WaterLeakDetectorDevice,motion:OccupancySensorDevice.with(OccupancySensingServer.with('PassiveInfrared')),
};
for (const kind of Object.keys(types)) types[kind]=types[kind].with(BridgedDeviceBasicInformationServer);

function config(d) {
    const props={bridgedDeviceBasicInformation:{nodeLabel:d.name,reachable:d.online}};
    if (!d.online) return props;
    if (actors.has(d.kind)) {
        props.onOff={onOff:d.values.power};
        if (d.kind==='dimmer') props.levelControl={currentLevel:level(d.values.brightness)};
    } else Object.assign(props,measurement(d.kind,d.values.value));
    return props;
}

function addresses() {
    const list=networkInterfaces()[interfaceName]?.filter(item=>!item.internal) ?? [];
    const v4=list.find(i=>i.family==='IPv4')?.address;
    const all6=list.filter(i=>i.family==='IPv6').map(i=>i.address);
    const v6=all6.find(addr=>!addr.startsWith('fe80:')) ?? all6[0];
    check(v6 && !v6.startsWith('ff'),'interface');
    return {ipv4:Boolean(v4), listeningAddressIpv4:v4,
        listeningAddressIpv6:v6.startsWith('fe80:')?v6+'%'+interfaceName:v6};
}

// mDNS must not publish a second, unbound address (e.g. link-local next
// to a selected ULA). Also narrow General Diagnostics to the chosen LAN.
class DedicatedNetwork extends NodeJsNetwork {
    getNetInterfaces(config) {
        return super.getNetInterfaces(config).filter(row=>row.name===interfaceName);
    }
    getIpMac(name) {
        if (name!==interfaceName) return;
        const details=super.getIpMac(name);
        if (!details) return;
        const v6=addressSet.listeningAddressIpv6.split('%')[0];
        return {...details,ipV4:details.ipV4.filter(ip=>ip===addressSet.listeningAddressIpv4),
            ipV6:details.ipV6.filter(ip=>ip===v6)};
    }
}

function loadRegistry() {
    const path=join(storage,'endpoint-ids.json');
    try {
        const stat=lstatSync(path);
        check(stat.isFile() && stat.nlink===1 && stat.size<=524288,'storage');
        const result=JSON.parse(readFileSync(path,'utf8'));
        matchIdentity(result,product.identity);
        check(/^[a-f0-9]{24}$/.test(result.serial) && Array.isArray(result.keys) &&
            result.keys.length<=4096,'storage');
        const seen=new Set();
        for (const [key,kind] of result.keys) {
            check(/^[a-f0-9]{24}$/.test(key) && Object.hasOwn(types,kind) && !seen.has(key),'storage');
            seen.add(key);
        }
        return result;
    } catch(e) {
        if (e instanceof Refusal && e.message==='attestation') throw e;
        if (e.code!=='ENOENT') throw new Refusal('storage');
        return {serial:randomBytes(12).toString('hex'),keys:[]};
    }
}

function assign(snapshot) {
    // Reserve identifiers before touching the network. Keeping revoked IDs
    // prevents an old controller reference from operating a different device.
    const keys=[...registry.keys];
    const numbers=new Map();
    for (const d of snapshot.values()) {
        let pos=keys.findIndex(pair=>pair[0]===d.key);
        if (pos<0) {
            check(keys.length<4096,'limit');
            pos=keys.push([d.key,d.kind])-1;
        }
        check(keys[pos][1]===d.kind,'identity');
        numbers.set(d.key,2+pos);
    }
    if (!registry.saved || keys.length!==registry.keys.length) {
        const path=join(storage,'endpoint-ids.json');
        const tmp=path+'.'+randomBytes(6).toString('hex');
        const fd=openSync(tmp,'wx',0o600);
        try {
            writeFileSync(fd,JSON.stringify({serial:registry.serial,identity:product.identity,keys}));
            fsyncSync(fd);
        } finally {closeSync(fd);}
        renameSync(tmp,path);
        const dir=openSync(storage,'r');
        try { fsyncSync(dir); } finally { closeSync(dir); }
        registry.keys=keys;
        registry.saved=true;
    }
    return numbers;
}

// Inputs are canonicalized by model.snapshot. Compare the three possible
// scalar values without stringifying an entire 32-device catalogue.
function sameReport(previous,d) {
    return previous!==undefined && previous.key===d.key && previous.kind===d.kind &&
        previous.name===d.name && previous.online===d.online &&
        previous.values.power===d.values.power &&
        previous.values.brightness===d.values.brightness &&
        previous.values.value===d.values.value;
}

async function sync(snapshot) {
    const numbers=assign(snapshot);
    let updated=0;
    writing=true;
    try {
        for (const [key,row] of devices) {
            const next=snapshot.get(key);
            if (next?.online) continue;
            row.device.online=false;
            gate.cancel(key);
            if (!next) {
                devices.delete(key);
                await row.ep.delete();
            }
        }
        for (const d of snapshot.values()) {
            let row=devices.get(d.key);
            if (gate.busy(d.key)) continue; // the next snapshot reconciles readback
            if (sameReport(row?.applied,d)) continue;
            if (!row) {
                const props=config(d);
                Object.assign(props.bridgedDeviceBasicInformation,{serialNumber:d.key,uniqueId:d.key,
                    productName:'CYNTRON '+d.kind});
                const ep=new Endpoint(types[d.kind],{id:'device-'+d.key,number:numbers.get(d.key),...props});
                await aggregator.add(ep);
                row={ep};
                devices.set(d.key,row);
            }
            // Reapply live state after matter.js restores persisted attributes.
            await row.ep.set(config(d));
            // Keep the last applied values independent of runtime liveness
            // and command state. Neither is proof of an SDK commit.
            row.applied={...d,values:{...d.values}};
            ++updated;
            row.device=d;
            byEndpoint.set(row.ep,d);
        }
    } finally {writing=false;}
    return updated;
}

function status() {
    return {...product.summary,commissioned:server.lifecycle.isCommissioned,window:server.env.get(DeviceCommissioner).windowStatus!==0,
        count:devices.size,endpoints:Object.fromEntries(Array.from(devices,([key,r])=>[key,r.ep.number]))};
}

async function start(snapshot) {
    check(!server,'busy');
    const args=argumentsFor(false);
    product=await productIdentity(args,env.get(Crypto),AggregatorEndpoint.deviceType);
    storage=args.storage;
    check(storage && isAbsolute(storage) && realpathSync(storage)===storage,'storage');
    const stat=lstatSync(storage);
    check(stat.isDirectory() && stat.uid===process.geteuid() && (stat.mode & 0o077)===0,'storage');
    interfaceName=args.interface;
    check(['eth0','eth1','br-sa'].includes(interfaceName),'interface');
    const port=Number(args.port);
    check(Number.isInteger(port) && port>=1024 && port<=65535);
    addressSet=addresses();
    registry=loadRegistry();
    env.vars.set('mdns.networkInterface',interfaceName);
    env.vars.set('mdns.ipv4',addressSet.ipv4);
    env.vars.set('storage',{path:storage});
    env.vars.set('nodejs.network',false);
    env.set(Network,new DedicatedNetwork());
    const model=product.basicInformation?.productName??'SA-02m Bridge';
    server=await ServerNode.create({id:'sa-'+registry.serial,
        network:{...addressSet,port,tcp:false,ble:false},
        commissioning:{enabled:false},productDescription:{name:model,deviceType:AggregatorEndpoint.deviceType},
        ...(product.certification?{operationalCredentials:{certification:product.certification}}:{}),
        basicInformation:{nodeLabel:model,productName:model,serialNumber:registry.serial,uniqueId:registry.serial,
            ...product.basicInformation}});
    if (product.confirm) {
        try {await product.confirm(server);} catch {throw new Refusal('attestation');}
    }
    aggregator=new Endpoint(AggregatorEndpoint,{id:'aggregator',number:1});
    await server.add(aggregator);
    await sync(snapshot);
    await server.start();
}

async function invoke(request) {
    if (request.op==='start') await start(request.devices);
    check(server && !stopping,'inactive');
    const commissioner=server.env.get(DeviceCommissioner);
    let secret;
    switch (request.op) {
    case 'sync':
        check(JSON.stringify(addresses())===JSON.stringify(addressSet),'interface');
        return {updated:await sync(request.devices),...status()};
    case 'open': {
        check(devices.size>0,'empty');
        check(!commissioner.isAdministratorWindowOpen,'busy');
        if (commissioner.windowStatus!==0) await commissioner.endCommissioning();
        const crypto=env.get(Crypto);
        await server.set({commissioning:{passcode:PaseClient.generateRandomPasscode(crypto),
            discriminator:PaseClient.generateRandomDiscriminator(crypto)}});
        await commissioner.allowBasicCommissioning({timeout:Seconds(request.seconds)});
        const {manualPairingCode:code,qrPairingCode:qr}=server.state.commissioning.pairingCodes;
        secret={code,qr};
        break;
    }
    case 'close':
        await commissioner.endCommissioning();
        break;
    case 'stop':
        await shutdown();
        return {attestation:product.summary.attestation,commissioned:false,window:false,count:0};
    }
    return {...status(),...secret};
}

async function shutdown() {
    if (stopping) return;
    stopping=true;
    for (const key of devices.keys()) gate.cancel(key);
    try {if (server) await server.close();} finally {product?.dispose?.();}
}
function finish(code) {
    if (stopping) return;
    setTimeout(()=>process.exit(1),7000).unref();
    shutdown().then(()=>process.exit(code),()=>process.exit(1));
}
function message(line) {
    let raw;
    try {raw=JSON.parse(line);} catch {return finish(2);}
    if (!raw || typeof raw!=='object') return finish(2);
    if (raw?.op==='ack') {gate.ack(raw);return;}
    if (++pending>16) return finish(2);
    work=work.then(async()=>{
        const id=Number.isSafeInteger(raw?.id)?raw.id:null;
        let fatal=false;
        try {
            const result=await invoke(Commands(raw));
            send({id,ok:true,...result});
        } catch(e) {
            send({id,ok:false,error:e instanceof Refusal?e.message:'sdk'});
            // A failed snapshot must never leave removed endpoints controllable.
            fatal=['start','sync'].includes(raw?.op);
        } finally {--pending;}
        if (fatal) finish(1);
        else if (raw.op==='stop') process.stdout.write('',()=>process.exit(0));
    }).catch(()=>finish(1));
}
async function preflight() {
    let result,exitCode;
    try {
        const issued=await productIdentity(argumentsFor(true),env.get(Crypto),AggregatorEndpoint.deviceType);
        result={ok:true,...issued.summary};
        issued.dispose();
        exitCode=0;
    } catch {
        result={ok:false,error:'attestation'};
        exitCode=1;
    }
    process.stdout.write(JSON.stringify(result)+'\n',()=>process.exit(exitCode));
}
if (process.argv.slice(2).some(a=>a==='--check-attestation'||a.startsWith('--check-attestation='))) {
    await preflight();
} else startPipe();
function startPipe() {
    let buffer=Buffer.alloc(0);
    process.stdin.on('data',chunk=>{
        buffer=Buffer.concat([buffer,chunk]);
        for (;;) {
            const n=buffer.indexOf(10);
            if (n<0) break;
            if (n>65535) return finish(2);
            message(buffer.subarray(0,n).toString('utf8'));
            buffer=buffer.subarray(n+1);
        }
        if (buffer.length>65535) finish(2);
    });
    process.stdin.on('end',()=>finish(0));
    process.stdout.on('error',()=>finish(1));
    for (const sig of ['SIGTERM','SIGINT']) process.on(sig,()=>finish(0));
    process.on('uncaughtException',()=>finish(1));
    process.on('unhandledRejection',()=>finish(1));
}
