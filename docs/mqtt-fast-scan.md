# Fast Modbus scan in the MQTT web UI

The fast phase sends BEGIN and NEXT with outer function `0x46` by default.
The HTTP response keeps the original NDJSON device and terminal records.
New terminals include `fast_scan` with `profile`, `status`, `hits`, and an
optional `reason`. The top-level `ok` still reports whether the request ran.

| Status | Meaning |
| --- | --- |
| `complete` | Valid FOUND frame(s), then a CRC-valid slave END |
| `empty` | A valid END arrived before a FOUND |
| `timeout` | No frame arrived on BEGIN (arbitration padding alone is not a frame) |
| `partial` | The session did not finish cleanly: e.g. missing END after a hit, damaged frame, bad transport, or safety limit |
| `cancelled` | Scanner was interrupted; the service sends no further scan requests and releases the lease |

Any faulty/absent end is distinct from a positive empty result. The browser
can still run its existing standard sweep after a timeout or partial fast
phase, but carries the warning to the final display. Standard-only scans and
older terminal messages still work. Aborting HTTP in the browser may prevent
the browser from receiving the server's terminal record; server-side
interruption is tested separately.

A diagnostic caller may supply `"phase":"fast","fast_profile":"legacy"` to
the same authenticated POST endpoint to run a separate, bounded `0x60`
session. It is not started automatically and no NEXT switches function
codes. This adds no Fast write commands. Multiple distinct serials at one RTU address appear in
`fast_scan.address_conflicts` as `{addr, serials}`. The scanner skips those
addresses for identification and standard fallback. The web UI displays
the serials in hexadecimal and excludes these addresses from Add and Add All.
It neither readdresses devices nor modifies already configured pollers.
Conflict detection covers only devices that gave a valid FOUND in this
session; a physical mixed line is not yet validated. Gateway clients at low
UART rates should provide the actual `baudrate` for the fast receive window.

Reference: [Wiren Board scan order and END frame](https://github.com/wirenboard/wb-modbus-ext-scanner/blob/main/docs/protocol.en.md#scan-order).

For each unique Fast hit the device row and terminal preserve the CRC-checked
`fast_serial` (raw unsigned wire value) and `fast_serial_profile` (`modern`
or `legacy`). The browser renders eight hexadecimal digits. Standard-only
rows do not invent a serial or infer an order from its digits. These fields
do not configure a device, authorize an update, assert physical uniqueness,
or prove that the observed value is its factory assignment. Compare snapshots
before and after a separately authorized update, using the same port/profile,
and independently check the expected assigned identity.

