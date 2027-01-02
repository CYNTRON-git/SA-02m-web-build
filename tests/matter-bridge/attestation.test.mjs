import {test} from 'node:test';
import assert from 'node:assert/strict';
import {parseDocument,identityMode,matchIdentity,checkFindings} from '../../opt/sa02m-matter-bridge/identity-policy.mjs';

// Deliberately invalid payloads exercise format only. Never use provider credentials.
const invalid=Buffer.alloc(32,1).toString('base64');
const example={v:1,vendorId:1,productId:1,vendorName:'Fixture',productName:'Bridge',serialNumber:'TEST-01',
    key:invalid,dac:invalid,pai:invalid,cd:invalid};

test('only one FD in production and no implicit fallback',()=>{
    assert.equal(identityMode({}).mode,'test');
    assert.equal(identityMode({attestation:'test'}).mode,'test');
    assert.equal(identityMode({attestation:'production','credential-fd':'5'}).fd,5);
    for(const opt of [{attestation:'auto'},{attestation:'test','credential-fd':'5'},{attestation:'production'},
        {'credential-fd':'4'},{attestation:'production','credential-fd':'2'},
        {attestation:'production','credential-fd':'04'},{attestation:'production','credential-fd':'../file'}]){
        assert.throws(()=>identityMode(opt),/attestation/);
    }
});

test('bound identity cannot change under a retained fabric',()=>{
    const first='a'.repeat(64),other='b'.repeat(64);
    assert.doesNotThrow(()=>matchIdentity({},'test'));
    assert.doesNotThrow(()=>matchIdentity({identity:first},first));
    for(const [registry,id] of [[{},first],[{identity:first},other],[{identity:first},'test'],
        [{identity:'test'},first],[{identity:null},'test'],[{identity:0},first]]){
        assert.throws(()=>matchIdentity(registry,id),/attestation/);
    }
});

test('strict schema and canonical base64 are required',()=>{
    assert.equal(parseDocument(JSON.stringify(example)).vendorId,1);
    for(const delta of [{v:0},{v:'1'},{vendorId:0},{vendorId:0xfff1},{vendorId:true},{productId:0},
        {productId:'7'},{productId:65536},{key:''},{key:'0000'},{cd:invalid+'\n'},{dac:'!'},
        {pai:'AQA'},{extra:true},{productName:'x'.repeat(33)},{vendorName:'\x00'},
        {serialNumber:'aa/bb'},{serialNumber:'foo\nbar'},{serialNumber:'a'.repeat(33)}]){
        assert.throws(()=>parseDocument(JSON.stringify({...example,...delta})));
    }
    assert.throws(()=>parseDocument('{"v":1,'+JSON.stringify(example).slice(1)));
});

test('test and provisional attestation findings always refuse deployment',()=>{
    for(const finding of [{level:'info',type:'CertificationTypeTest'},
        {level:'warning',type:'CertificationTypeProvisional'},
        {level:'error',type:'TrustedAsTestCertificate'},
        {level:'warning',type:'DclServiceUnavailable'},{level:'info',type:'unknown'}]){
        assert.throws(()=>checkFindings([finding]),/attestation/);
    }
    assert.doesNotThrow(()=>checkFindings([]));
});
