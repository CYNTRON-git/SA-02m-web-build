# SA-02m pilot: serial identity and Fast Modbus

| Consumer | Source of identity | Safety boundary |
| --- | --- | --- |
| MQTT discovery | Fast FOUND: four bytes big endian; scan UI lists conflicting serials separately | A known collision is neither probed by ordinary address nor made actionable in discovery. A partial scan cannot prove no other devices are present. |
| MQTT bridge config and roster | Modbus route + unit; no serial in classic replies or 0x11/0x12 | Reject all competing configured entries on a UART (regardless of baud) or one network endpoint/unit. Independent ports may reuse a unit. Runtime config admission and the web validator share the rule. |
| MQTT event poller | One local UART, registered slave address, then queue flag | An unknown sender is not dispatched or ACKed; even a valid frame from two physical slaves sharing one configured RTU address has no serial. One cannot distinguish them by CRC or ACK flag. Do not start events or regular writes on such a physical segment until isolated or readdressed under operator control. |
| Flasher identity displays and app/bootloader checks | HR270 low word, HR271 high word, bytes BE inside each word, for the current CYNTRON register contract | No magnitude guess. A known WB scan hint may reconcile swapped words only when the values are equal after swap (the 0x09 response envelope also checks exact SN on the by-SN update path). No global change to byte ordering of other registers. |
| Flasher update | Modern 0x46/0x08, reply 0x09, exact four-byte unsigned serial and CRC on the by-SN route | The WB firmware route is address-only here; detected duplicate address blocks that update before reset or transfer. New legacy 0x60 write support is not enabled. Cloned SNs, omitted peers or undiscovered physical devices still require an isolated line and independent identity check. |

The pilot adds no identity changes on devices. To accept this on a physical
line, compare the label and raw words/bytes from one isolated target first,
then use two devices with different serials on one RTU address. Demonstrate
neither MQTT dispatch nor an address-only update on the ambiguous binding;
probe the selected serial read-only through the outer envelope before
authorizing a physical update. Check that the other device never receives
reset/data and compare post-update firmware version and serial. Do not put
operational loads on the test bus.

An unregistered slave that repeatedly wins event arbitration can starve known
slaves. Do not synthesize an ACK to drain it: the queue is not owned by this
configuration. On the bench, record the offending bank and remove it from the
line or correct the roster; verify the classic fallback and event recovery
before reuse. This pilot does not alter event arbitration.

The legacy SN hint table is not a production allocation registry. In two
historical ranges it lists both СЭ-02м-3 and 10DICON, or both DTV and
6DO5DI2AO. Discovery leaves the signature unknown when more than one or no
entry matches. A single historical match remains only an inferred display
hint. Direct HR290 is authoritative; a CRC-valid Fast response from a
different SN does not identify this target. Neither a missing signature
nor an inferred hint can select a firmware family. These changes do not
alter any interval or factory provisioning policy.

