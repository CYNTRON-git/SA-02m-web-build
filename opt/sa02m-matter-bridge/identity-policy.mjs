/** Strict admission of the flat factory document, independent of the SDK. */
import {check} from './model.mjs';
function requireIdentity(ok) {check(ok,'attestation');}
const fields=['v','vendorId','productId','vendorName','productName','serialNumber','dac','pai','cd','key'];
export function identityMode(args) {
    const mode=args.attestation??'test';
    const text=args['credential-fd'];
    if (mode==='test') {
        requireIdentity(text===undefined && args['check-attestation']===undefined);
        return {mode};
    }
    requireIdentity(mode==='production' && typeof text==='string' &&
        /^[1-9][0-9]{0,6}$/.test(text) && Number(text)>2);
    return {mode,fd:Number(text)};
}

function decode(raw) {
    requireIdentity(typeof raw==='string' && raw.length && raw.length<=8192);
    const value=Buffer.from(raw,'base64');
    requireIdentity(value.toString('base64')===raw);
    return value;
}

export function parseDocument(text) {
    const d=JSON.parse(text);
    // The file is a flat record. Match complete key tokens as well as parsed
    // keys so duplicate names cannot silently replace a credential.
    const properties=text.match(/"(?:[^"\\]|\\.)*"\s*:/gu);
    requireIdentity(d && typeof d==='object' && !Array.isArray(d) && d.v===1 &&
        properties?.length===fields.length && Object.keys(d).length===fields.length &&
        fields.every(key=>Object.hasOwn(d,key)));
    requireIdentity(Number.isInteger(d.vendorId) && d.vendorId>=1 && d.vendorId<=0xffef);
    requireIdentity(Number.isInteger(d.productId) && d.productId>=1 && d.productId<=65535);
    requireIdentity(typeof d.serialNumber==='string' && /^[a-zA-Z0-9_.-]{1,32}$/.test(d.serialNumber));
    for (const value of [d.vendorName,d.productName]) {
        requireIdentity(typeof value==='string' && value.trim() && value.isWellFormed() &&
            Buffer.byteLength(value)<=32 && !/[\x00-\x1f\x7f-\x9f]/u.test(value));
    }
    for (const key of ['dac','pai','cd','key']) d[key]=decode(d[key]);
    requireIdentity(d.key.length===32);
    return d;
}

export function matchIdentity(registry, identity) {
    // A registry from the original package predates the identity field.
    // Such installations always used development credentials.
    const actual=Object.hasOwn(registry,'identity')?registry.identity:'test';
    requireIdentity(actual===identity);
}

export function checkFindings(findings) {
    // The timestamp of an offline snapshot can postdate the DAC. No other
    // finding is informational for the purposes of admitting a release.
    requireIdentity(findings.every(f=>f.level==='info' && f.type==='PaaTrustStoreTimeMismatch'));
}
