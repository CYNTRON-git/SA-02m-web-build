// Isolated test only. Matter.js handles onboarding and keeps its secrets in tmpfs.
import { ServerNode, Endpoint, Logger, LogLevel } from '@matter/main';
import { DimmableLightDevice } from '@matter/main/devices';
import { writeFileSync, existsSync } from 'node:fs';

const guest = process.ppid === 1 && process.env.MATTER_QEMU_FIXTURE === '1';
if ((!guest && !existsSync('/.dockerenv')) || process.cwd() !== '/lab') throw new Error('Disposable lab required');
Logger.level = LogLevel.ERROR;
const node = await ServerNode.create({id:'lab', network:{port:5541}, basicInformation:{nodeLabel:'Bench Lamp'}});
await node.add(new Endpoint(DimmableLightDevice, {id:'lamp'}));
await node.start();
writeFileSync('/lab/fixture-code',node.state.commissioning.pairingCodes.manualPairingCode,{mode:0o600,flag:'wx'});
await node.lifecycle.offline;
