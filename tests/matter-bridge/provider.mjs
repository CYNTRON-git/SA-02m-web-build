// Run in an ephemeral network-free process with the full pinned ESM runtime.
import assert from 'node:assert/strict';
import {existsSync, openSync, fstatSync} from 'node:fs';
import {Environment,Crypto,Logger,LogLevel,ServerNode} from '@matter/main';
import {AggregatorEndpoint} from '@matter/main/endpoints/aggregator';
import {paaRoots} from '@matter/dcl-data/node';
import {offlineTrust,productIdentity} from './attestation.mjs';

assert.ok(existsSync('/.dockerenv') && process.cwd()==='/lab');
Logger.level=LogLevel.FATAL;
Logger.destinations={};
const env=Environment.default;
env.vars.set('storage.path','/lab/temporary');
const crypto=env.get(Crypto);
const dcl=await offlineTrust(crypto);
try {
    assert.equal(dcl.acceptsTestCertificates,false);
    assert.equal(dcl.offline,true);
    let production=0,excluded=0;
    for await (const entry of paaRoots({includeTest:true}).entries) {
        const result=dcl.getCertificate(Buffer.from(entry.subjectKeyId,'hex'));
        if (entry.kind==='production') {
            if (result?.isProduction) ++production;
        } else {
            assert.equal(result,undefined);
            ++excluded;
        }
    }
    assert.equal(excluded,102);
    // The dated snapshot can lose expired production anchors in the future.
    assert.ok(production>0 && production<=74);
    console.log('PASS offline DCL, production roots',production,'omitted test roots',excluded);
} finally {
    await dcl.close();
}
const fd=openSync('/lab/placeholder','r');
await assert.rejects(productIdentity({attestation:'production','credential-fd':String(fd)},
    crypto,AggregatorEndpoint.deviceType),/attestation/);
assert.throws(()=>fstatSync(fd),{code:'EBADF'});
console.log('PASS descriptor closed after rejected metadata');

// A rejecting provider must not be silently replaced with SDK development
// credentials. Do not create a PAA or use any customer/production credentials.
let calls=0;
const node=await ServerNode.create({id:'provider-test',
    productDescription:{name:'Private fixture',deviceType:AggregatorEndpoint.deviceType},
    commissioning:{enabled:false},
    operationalCredentials:{certification:async()=>{++calls;throw new Error('expected refusal');}}});
try {
    await assert.rejects(node.act(async agent=>agent.operationalCredentials.getCertification()));
    assert.equal(calls,1);
    assert.equal(node.lifecycle.isOnline,false);
    console.log('PASS exact SDK provider selected, no fallback, no network start');
} finally {
    await node.close();
}
