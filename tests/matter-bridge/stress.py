"""Exercise the public bridge IPC with a synthetic 32-endpoint fleet on an isolated LAN."""
import asyncio
import os
from time import monotonic
from pathlib import Path

from controller import Bridge


async def run():
    sim = Bridge()
    try:
        await stress(sim)
    finally:
        if hasattr(sim, "process") and sim.process.returncode is None:
            sim.process.terminate()
            await sim.process.wait()


async def stress(sim):
    Path('/lab/bridge').mkdir(mode=0o700)
    sim.rows = [dict(key=f'{i:024x}',kind='temperature',name=f'Датчик {i}',online=True,
                     values={'value':20}) for i in range(32)]
    before = monotonic()
    first = await sim.start()
    print("32 endpoints, cold start s", round(monotonic()-before, 3))
    timings = []
    assert len(set(first['endpoints'].values())) == 32
    for tick in range(128):
        for i, row in enumerate(sim.rows):
            row['online'] = (i+tick) % 5 != 0
            row['values']['value'] = tick*.25 + i - 20
        sim.rows.reverse()
        start = monotonic()
        ack = await sim.command('sync', devices=sim.rows)
        timings.append(1000*(monotonic()-start))
        assert ack['endpoints'] == first['endpoints'] and not ack['window']
    print("32 endpoints, sync count, p50 / p95 / max ms",len(timings),
          *(round(sorted(timings)[i], 2) for i in (63, 121, -1)))
    print(next(line for line in Path(f"/proc/{sim.process.pid}/status").read_text().splitlines()
               if line.startswith("VmRSS:")))
    assert not sim.actions
    await sim.command('sync', devices=[])
    restored = await sim.command('sync', devices=sim.rows)
    assert restored['endpoints'] == first['endpoints']
    await sim.stop()
    assert (await sim.start())['endpoints'] == first['endpoints']
    await sim.stop()
    print('PASS 4096 measurements, offline changes, no actuator callbacks, 32 endpoint IDs stable')


if __name__ == '__main__':
    if not (os.geteuid() == 0 and Path('/.dockerenv').is_file() and Path.cwd() == Path('/lab')):
        raise SystemExit('Requires disposable lab')
    asyncio.run(run())
