/** Strict admission. No configuration path, key or certificate travels in IPC. */
import {fstatSync, readSync, readFileSync, closeSync, constants} from 'node:fs';
import {createHash} from 'node:crypto';
import {fileURLToPath} from 'node:url';
import {check,Refusal} from './model.mjs';
import {identityMode,parseDocument,checkFindings} from './identity-policy.mjs';
import {Environment,Crypto,StorageService,MemoryStorageDriver,PrivateKey} from '@matter/main';
import {Dac,Pai,DeviceCertification,DeviceAttestationValidator,TlvAttestation,
    CertificationDeclaration,DclCertificateService} from '@matter/protocol';
import {MATTER_EPOCH_OFFSET_S,VendorId} from '@matter/types';
import {paaRoots,cdSigners} from '@matter/dcl-data/node';

const pinned={
    'manifest.json':'a9463f51d8672706ac94f60fd6c73a781d7078ba77ce71c2d7b454b8e9ce2778',
    'data/paa-roots.jsonl':'d852247587b4afc31681d28fd45212be2a66b956553325f6ad746011bd65f318',
    'data/cd-signers.jsonl':'2bcfee08efdb28d3a7d7876c28a804f50e660ba0c7e66bce4400cc09d13ead7f',
};
function requireIdentity(ok) {
    check(ok,'attestation');
}
function credentials(fd) {
    let buffer;
    try {
        // Both launcher and child validate. There is no path lookup under a
        // less privileged UID. This channel is for Linux /proc and regular files.
        const stat=fstatSync(fd,{bigint:true});
        requireIdentity(stat.isFile() && stat.uid===0n && stat.gid===0n && stat.nlink===1n &&
            (stat.mode & 0o7777n)===0o600n && stat.size>0n && stat.size<=16384n);
        const info=readFileSync('/proc/self/fdinfo/'+fd,'ascii');
        const flags=/^flags:\s*([0-7]+)$/m.exec(info);
        requireIdentity(flags && (Number.parseInt(flags[1],8)&3)===constants.O_RDONLY && /^pos:\s*0$/m.test(info));
        buffer=Buffer.alloc(Number(stat.size)+1);
        requireIdentity(readSync(fd,buffer,0,buffer.length,null)===Number(stat.size));
        const after=fstatSync(fd,{bigint:true});
        requireIdentity(after.ctimeNs===stat.ctimeNs && after.mtimeNs===stat.mtimeNs && after.size===stat.size);
    } catch {
        buffer?.fill(0);
        throw new Refusal('attestation');
    } finally {
        closeSync(fd);
    }
    try {
        return parseDocument(new TextDecoder('utf-8',{fatal:true}).decode(buffer.subarray(0,-1)));
    } finally {
        buffer.fill(0);
    }
}

export async function offlineTrust(crypto) {
    const packageRoot=fileURLToPath(new URL('./node_modules/@matter/dcl-data/',import.meta.url));
    for (const [name,digest] of Object.entries(pinned)) {
        requireIdentity(createHash('sha256').update(readFileSync(packageRoot+name)).digest('hex')===digest);
    }
    // A new in-memory environment cannot inherit earlier DCL data or
    // certificates left in the device's writable storage.
    const isolated=new Environment('bridge-trust');
    isolated.set(Crypto,crypto);
    const storage=isolated.get(StorageService);
    storage.registerDriver(MemoryStorageDriver);
    storage.defaultDriver='memory';
    const settings={packageRoot,includeTest:false};
    const dcl=new DclCertificateService(isolated,{
        offline:true,acceptTestCertificates:false,fetchTestCertificates:false,
        fetchGithubCertificates:false,updateInterval:null,
        seed:{paaRoots:paaRoots(settings),cdSigners:cdSigners(settings)},
    });
    await dcl.construction;
    requireIdentity(dcl.offline && !dcl.acceptsTestCertificates);
    return dcl;
}

async function verified(doc, crypto, deviceType) {
    const {vendorId,productId,vendorName,productName,serialNumber}=doc;
    const vid=VendorId(vendorId);
    const product={vendorId:vid,productId,name:productName,deviceType};
    const materials={certificate:doc.dac,intermediateCertificate:doc.pai,declaration:doc.cd,privateKey:doc.key};
    const credential=new DeviceCertification(crypto,materials,product);
    let dcl;
    try {
        await credential.construction;
        const cd=CertificationDeclaration.parse(doc.cd).content;
        requireIdentity(cd.certificationType===2 && cd.deviceTypeId===deviceType);
        const now=Math.floor(Date.now()/1000)-MATTER_EPOCH_OFFSET_S;
        for (const cert of [Dac.fromAsn1(doc.dac).cert,Pai.fromAsn1(doc.pai).cert]) {
            requireIdentity(now>=cert.notBefore && (cert.notAfter===0 || now<=cert.notAfter));
        }
        // Exercise the exact Matter signing and validator APIs before any
        // networking starts. The local challenge is fresh and never exported.
        const attestationChallenge=crypto.randomBytes(16);
        const attestationNonce=crypto.randomBytes(32);
        const attestationElements=TlvAttestation.encode({declaration:doc.cd,attestationNonce,timestamp:0});
        const signed=await crypto.signEcdsa(PrivateKey(doc.key),[attestationElements,attestationChallenge]);
        dcl=await offlineTrust(crypto);
        const result=await DeviceAttestationValidator.validate(
            {crypto,attestationChallenge,dclCertificateService:dcl},
            {dac:doc.dac,pai:doc.pai,attestationNonce,attestationElements,
                attestationSignature:signed.bytes,vendorId:vid,productId});
        checkFindings(result.findings);
    } finally {
        await dcl?.close();
        await credential.close();
    }
    const identity=createHash('sha256').update(JSON.stringify([vendorId,productId,serialNumber]))
        .update(doc.dac).digest('hex');
    return {
        identity,summary:{attestation:'production',vendorId,productId,serialNumber},
        basicInformation:{vendorId:vid,productId,serialNumber,vendorName,productName},
        certification:async()=>materials,
        async confirm(server) {
            await server.act(async agent=>{
                const served=await agent.operationalCredentials.getCertification();
                requireIdentity(Buffer.from(served.certificate).equals(doc.dac) &&
                    Buffer.from(served.intermediateCertificate).equals(doc.pai) &&
                    Buffer.from(served.declaration).equals(doc.cd));
            });
        },
        dispose:()=>doc.key.fill(0),
    };
}

export async function productIdentity(args,crypto,deviceType) {
    let doc;
    try {
        const {mode,fd}=identityMode(args);
        if (mode==='test') return {identity:'test',summary:{attestation:'test'}};
        doc=credentials(fd);
        return await verified(doc,crypto,deviceType);
    } catch {
        doc?.key.fill(0);
        throw new Refusal('attestation');
    }
}
