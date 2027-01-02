// Pure boundary: no Matter SDK, network or persistent state.
export const actors = new Set(['light','dimmer','outlet']);
const sensors = new Set(['humidity','temperature','contact','motion','leak','illuminance']);

export class Refusal extends Error {}
export function check(ok, error='invalid') {
    if (!ok) throw new Refusal(error);
}
function record(v) {
    return v !== null && typeof v === 'object' && Object.getPrototypeOf(v) === Object.prototype;
}
function exact(v, fields) {
    return record(v) && fields.length === Object.keys(v).length && fields.every(k=>Object.hasOwn(v,k));
}
function binary(v) {
    check(v===0 || v===1 || typeof v==='boolean');
    return Boolean(v);
}
function range(v, min, max) {
    check(Number.isFinite(v) && v>=min && v<=max);
    return v;
}
export const level = brightness => Math.max(1, Math.round(range(brightness,0,100)*254/100));
export const percent = n => n===0 ? 0 : Math.max(1,Math.round(range(n,1,254)*100/254));

export function measurement(kind,v) {
    switch (kind) {
    case 'temperature':
        return {temperatureMeasurement:{measuredValue:Math.round(range(v,-273.15,327.67)*100)}};
    case 'humidity':
        return {relativeHumidityMeasurement:{measuredValue:Math.round(range(v,0,100)*100)}};
    case 'illuminance':
        range(v,0,3576000);
        return {illuminanceMeasurement:{measuredValue:v===0?0:Math.max(1,Math.round(10000*Math.log10(v))+1)}};
    case 'contact':
        return {booleanState:{stateValue:!binary(v)}};
    case 'leak':
        return {booleanState:{stateValue:binary(v)}};
    case 'motion':
        return {occupancySensing:{occupancy:{occupied:binary(v)}}};
    default:
        throw new Refusal('invalid');
    }
}
function values(kind, v) {
    if (kind==='dimmer') {
        check(exact(v,['power','brightness']) && Number.isInteger(v.brightness));
        return {power:binary(v.power),brightness:range(v.brightness,0,100)};
    }
    if (actors.has(kind)) {
        check(exact(v,['power']));
        return {power:binary(v.power)};
    }
    check(exact(v,['value']));
    measurement(kind, v.value);
    return {value:v.value};
}
export function snapshot(rows) {
    check(Array.isArray(rows) && rows.length<=32);
    const seen = new Map();
    for (const d of rows) {
        check(exact(d,['name','key','kind','values','online']));
        check(typeof d.key==='string' && /^[a-f0-9]{24}$/.test(d.key) && !seen.has(d.key));
        check(typeof d.name==='string' && d.name.trim() && d.name.isWellFormed() && Buffer.byteLength(d.name)<=32 &&
            !/[\x00-\x1f\x7f-\x9f]/u.test(d.name));
        check((actors.has(d.kind) || sensors.has(d.kind)) && typeof d.online==='boolean');
        check(record(d.values));
        seen.set(d.key,{...d,values:d.online?values(d.kind,d.values):{}});
    }
    return seen;
}

export function Commands(input) {
    check(record(input) && Number.isSafeInteger(input.id) && input.id>=0);
    switch (input.op) {
    case 'start': case 'sync':
        check(exact(input,['id','op','devices']));
        return {...input,devices:snapshot(input.devices)};
    case 'open':
        check(exact(input,['id','op','seconds']) && Number.isInteger(input.seconds));
        range(input.seconds,15,900);
        return input;
    case 'close': case 'status': case 'stop':
        check(exact(input,['id','op']));
        return input;
    default:
        throw new Refusal('invalid');
    }
}

// Tokens are scoped to the parent/child pipe pair. Each actuator has at most
// one in-flight request. Reject stale results and never queue a second write.
export class Gate {
    #pending = new Map();
    #next = 1;
    #send;
    #timeout;
    constructor(send, timeout=6000) {
        this.#send=send;
        this.#timeout=timeout;
    }
    busy(key) { return this.#pending.has(key); }
    async write(device, target) {
        check(device?.online,'offline');
        check(actors.has(device.kind),'denied');
        check(!this.busy(device.key),'busy');
        const token=this.#next++;
        const actual=await new Promise((resolve,reject)=>{
            const entry={token,resolve,reject};
            this.#pending.set(device.key,entry);
            entry.timer=setTimeout(()=>this.cancel(device.key,'timeout'),this.#timeout);
            try {
                this.#send({op:'write',token,key:device.key,values:target});
            } catch {
                this.cancel(device.key,'offline');
            }
        });
        const report=values(device.kind,actual);
        for (const [k,v] of Object.entries(target)) check(report[k]===v,'readback');
        return report;
    }
    ack(msg) {
        for (const [key,pending] of this.#pending) {
            if (pending.token!==msg.token) continue;
            this.#pending.delete(key);
            clearTimeout(pending.timer);
            if (msg.ok===true && exact(msg,['op','ok','token','values'])) pending.resolve(msg.values);
            else pending.reject(new Refusal('denied'));
            return true;
        }
        return false;
    }
    cancel(key,reason='offline') {
        const pending=this.#pending.get(key);
        if (!pending) return;
        this.#pending.delete(key);
        clearTimeout(pending.timer);
        pending.reject(new Refusal(reason));
    }
}
