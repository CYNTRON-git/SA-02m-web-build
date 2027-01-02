import {test} from 'node:test';
import assert from 'node:assert/strict';
import {snapshot, Gate, level, percent, measurement, Commands} from '../../opt/sa02m-matter-bridge/model.mjs';

const key='fb6ae7566396fd53c6b9b32e';
const row={key,name:'Свет',kind:'dimmer',online:true,values:{power:true,brightness:50}};
test('snapshot only admits complete typed projections',()=>{
    assert.equal(snapshot([row]).get(key).values.brightness,50);
    assert.equal(snapshot([]).size,0);
    for(const fields of [{key:'x'},{kind:'__proto__'},{name:'я'.repeat(17)},{name:'\n'},
        {online:1},{values:{power:1}},{values:{power:'yes',brightness:90}},{values:{power:0,brightness:-1}},
        {node_id:1},{kind:'temperature',values:{value:Infinity}},{kind:'motion',values:{value:2}}]){
        assert.throws(()=>snapshot([{...row,...fields}]));
    }
    assert.throws(()=>snapshot([row,row]));
    assert.throws(()=>snapshot(Array.from({length:33},(_,i)=>({...row,key:String(i).padStart(24,'0')}))));
    assert.equal(snapshot([{...row,online:false,values:{}}]).get(key).online,false);
});
test('scale values and map contact open to Matter not-detected',()=>{
    for(let n=1;n<=100;n++)assert.equal(percent(level(n)),n);
    assert.equal(measurement('temperature',-4.1).temperatureMeasurement.measuredValue,-410);
    assert.equal(measurement('humidity',52.45).relativeHumidityMeasurement.measuredValue,5245);
    assert.equal(measurement('contact',true).booleanState.stateValue,false);
    assert.equal(measurement('motion',1).occupancySensing.occupancy.occupied,true);
    assert.equal(measurement('leak',true).booleanState.stateValue,true);
    assert.equal(measurement('illuminance',100).illuminanceMeasurement.measuredValue,20001);
});
test('readback gate checks token, value, kind and bounded deadline',async()=>{
    const stream=[];
    const gate=new Gate(v=>stream.push(v),24);
    const issue=()=>gate.write(row,{brightness:55});
    let result=issue();
    const {token}=stream[0];
    assert.equal(stream.length,1);
    assert.equal(gate.ack({op:'ack',token:token+1,ok:true,values:{power:1,brightness:55}}),false);
    await assert.rejects(issue(),/busy/);
    gate.ack({op:'ack',token,ok:true,values:{power:1,brightness:40}});
    await assert.rejects(result,/readback/);
    result=issue();
    gate.ack({op:'ack',token:stream.at(-1).token,ok:true,values:{power:1,brightness:55}});
    assert.deepEqual(await result,{power:true,brightness:55});
    const stalled=issue();
    await assert.rejects(stalled,/timeout/);
    assert.equal(gate.ack({op:'ack',token:stream.at(-1).token,ok:true,values:{power:true,brightness:55}}),false);
    const denied=issue();
    gate.cancel(key);
    await assert.rejects(denied,/offline/);
    await assert.rejects(gate.write({...row,online:false},{power:true}),/offline/);
    await assert.rejects(gate.write({...row,kind:'contact'},{power:true}),/denied/);
});
test('control stream rejects malformed commands',()=>{
    for (const msg of [{op:'open',seconds:0},{op:'open',seconds:901},{op:'open',seconds:'15'},
        {op:'close',code:'secret'},{op:'factory_reset'},{op:'start',devices:'bad'}]) {
        assert.throws(()=>Commands({id:1,...msg}));
    }
    assert.equal(Commands({id:9,op:'open',seconds:180}).op,'open');
});
