// Isolated test only. Matter.js handles onboarding and keeps its secrets in tmpfs.
import { ServerNode, Endpoint, Logger, LogLevel } from '@matter/main';
import { DimmableLightDevice, ElectricalMeterDevice, WaterLeakDetectorDevice, SmokeCoAlarmDevice } from '@matter/main/devices';
import { ElectricalPowerMeasurementServer, ElectricalEnergyMeasurementServer, SmokeCoAlarmServer } from '@matter/main/behaviors';
import { ElectricalPowerMeasurement } from '@matter/main/clusters';
import { writeFileSync, existsSync } from 'node:fs';

const guest = process.ppid === 1 && process.env.MATTER_QEMU_FIXTURE === '1';
if ((!guest && !existsSync('/.dockerenv')) || process.cwd() !== '/lab') throw new Error('Disposable lab required');
Logger.level = LogLevel.ERROR;
const node = await ServerNode.create({id:'lab', network:{port:5541}, basicInformation:{nodeLabel:'Bench Lamp'}});
await node.add(new Endpoint(DimmableLightDevice, {id:'lamp'}));
// Keep the small single-lamp guest compatible with the existing ARM boot harness.
if (!guest) {
    await node.add(new Endpoint(WaterLeakDetectorDevice, {id:'leak', booleanState:{stateValue:true}}));
    const alarm = SmokeCoAlarmDevice.with(SmokeCoAlarmServer.with('SmokeAlarm'));
    await node.add(new Endpoint(alarm, {id:'smoke', smokeCoAlarm:{smokeState:2, expressedState:1}}));
    const meter = ElectricalMeterDevice.with(
        ElectricalPowerMeasurementServer.with('AlternatingCurrent'),
        ElectricalEnergyMeasurementServer.with('ImportedEnergy','CumulativeEnergy'));
    const accuracy = measurementType => ({
        measurementType, measured:true, minMeasuredValue:0, maxMeasuredValue:100000000,
        accuracyRanges:[{rangeMin:0, rangeMax:100000000, percentMax:100}]
    });
    const type = ElectricalPowerMeasurement.MeasurementType;
    await node.add(new Endpoint(meter, {
        id:'meter',
        electricalPowerMeasurement: {
            numberOfMeasurementTypes:2, powerMode:ElectricalPowerMeasurement.PowerMode.Ac,
            accuracy:[accuracy(type.Voltage),accuracy(type.ActivePower)],
            voltage:230400, activePower:84500
        },
        electricalEnergyMeasurement: {
            accuracy:accuracy(type.ElectricalEnergy), cumulativeEnergyImported:{energy:2560000}
        }
    }));
}
await node.start();
writeFileSync('/lab/fixture-code',node.state.commissioning.pairingCodes.manualPairingCode,{mode:0o600,flag:'wx'});
await node.lifecycle.offline;
