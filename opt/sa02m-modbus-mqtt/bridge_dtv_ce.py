"""DTV (RTU-Sensor) and CE-02m-3 (energy meter) pollers for the SA-02m bridge.

DTVPoller (sensor autodetect, FMB fast channels + insurance rereads) and
CE02M3Poller (chunked power block, energy counters, FMB U/I events).
Split out of modbus_mqtt_bridge.py verbatim by the bridge decompose (backlog
"Decompose worklist" — the entry was the fastest-growing module across three
audits).
"""

from __future__ import annotations

from bridge_serial import ScanHold

import time

from bridge_dtv_catalog import DTV_REGS, DTV_COILS, POLL_DEFAULTS
from bridge_device import DevicePoller
from bridge_fmb import (CE_FMB_POWER_RANGE, CE_FMB_S32_FW, DTV_FMB_SAMPLER_FW,
                        DTV_FMB_WB_MIN_FW, FMB_INSURANCE_POLL_S)
from bridge_mqtt import DeviceLiveCache, MQTTPublisher, _make_title
from bridge_mr02m_map import MR02M_SYS_CONTROLS
from bridge_serial import (
    FMB_EVT_COIL, FMB_EVT_HOLDING, FMB_EVT_INPUT, MODBUS_INTER_FRAME_DELAY_S,
)

# The MQTT tab's «Системные» rows for DTV and CE (mqtt.js DTV_SYS_VARS /
# CE02M3_SYS_VARS). Same input registers and scales as on MR-02m (105/106
# uptime, 123 VDD, 124 temp), so type/units/default title come from the MR table.
DTV_CE_SYS_KEYS = ("uptime_s", "mcu_temp", "mcu_vdd")
DTV_CE_SYS_CONTROLS = tuple(
    c for c in MR02M_SYS_CONTROLS if c[0] in DTV_CE_SYS_KEYS)

# DTV sensor autodetect (a DTV configured without `sensors_present`): the
# cadence and the bound of the original setup() loop — 5 x (read + sleep 3 s)
# — kept, but run from the poll cycle instead of sleeping on the port thread.
DTV_DETECT_RETRY_S = 3.0
# temp_ext after a DTV reboot or an HR6 change: the firmware reports 0 while
# the input settles. UNVERIFIED value -- the DTV team named "the first
# seconds"; the conversion time is not documented by the firmware.
DTV_EXT_TEMP_SETTLE_S = 10.0
# Input 6 with an NTC10k type (HR6 1..4) and the probe open: -55.0 C.
DTV_EXT_TEMP_OPEN_NTC_RAW = 64986
# Input 6 fault markers (DTV team decision for firmware 1.0.2.17), NTC and
# Pt1000 alike: -9999 open circuit, +9999 short circuit. +-999.9 C is no
# measurement for any sensor type (Pt1000 ends at +850 C), so they need no
# firmware version (plan fix-1.0.7.37 A17).
DTV_EXT_TEMP_MARKERS = {0xD8F1: "open circuit (raw -9999)",
                        0x270F: "short circuit (raw 9999)"}
DTV_DETECT_EMPTY_FALLBACK = 5


class _DtvCeMixin:
    """Shared firmware identification and system channel publication.

    Publication and the CE uptime health-read exception are specified in
    docs/MQTT_TOPICS.md, the DTV/CE system-channel contract.
    """

    def __init__(self, cfg: dict, pub: MQTTPublisher):
        super().__init__(cfg, pub)
        self._fw_version: tuple[int, int, int, int] | None = None
        self._fw_read_warned = False
        # (evt_type, reg) -> monotonic START time of the last successful
        # classic read of that register (fmb_dispatch_ordered).
        self._fmb_read_floor: dict[tuple[int, int], float] = {}

    def _note_read_floor(self, evt_type: int, start: int, count: int,
                         t: float) -> None:
        for reg in range(start, start + count):
            self._fmb_read_floor[(evt_type, reg)] = t

    def fmb_dispatch_ordered(self, evt_type: int, reg: int, val: int, *,
                             origin: float) -> None:
        """An event older than the last read of its register is a replayed
        batch (the manager keeps a replay's first poll time): publishing it
        would roll the value back (audit 2026-11-11 A2-03)."""
        if origin < self._fmb_read_floor.get((evt_type, reg), float("-inf")):
            self.log.debug(
                "FMB event dropped: repeated batch older than the last read "
                "type=%02X reg=%d", evt_type, reg)
            return
        self.fmb_dispatch(evt_type, reg, val)

    # Firmware version, holding 320..323 = (major, minor, patch, build). The
    # FMB manager picks the configure_events wire from it
    # (docs/contracts/fmb-event-wire.md §3), so it is read before any 0x18.
    FW_VERSION_REG = 320

    def _read_fw_version(self) -> None:
        try:
            r = self.read_holding_registers(self.address,
                                            self.FW_VERSION_REG, 4)
            if len(r) != 4 or any(v == 0xffff for v in r):
                raise IOError("invalid firmware register values: %r" % (r,))
            self._fw_version = tuple(r)
            self._fw_read_warned = False
            self.log.info("firmware %s",
                          ".".join(str(v) for v in self._fw_version))
        except ScanHold:
            raise
        except Exception as e:
            self._fw_version = None
            # An unknown version is retried on a later pass:
            # warn once per failure streak, not once a minute.
            log = self.log.debug if self._fw_read_warned else self.log.warning
            self._fw_read_warned = True
            log("firmware version read (HR%d x4): %s",
                self.FW_VERSION_REG, e)

    def fmb_firmware_version(self):
        """Cached version; re-read on demand while unknown. Called on the
        port thread by the FMB manager right before it decides on a 0x18."""
        if self._fw_version is None:
            self._read_fw_version()
        return self._fw_version

    def fmb_firmware_invalidate(self) -> None:
        self._fw_version = None


    def _sys_ch_cfg(self, key: str) -> dict:
        channels = self.cfg.get("channels") or {}
        for e in channels.get("sys") or []:
            if isinstance(e, dict) and str(e.get("key", "")) == str(key):
                return e
        return {}

    def _sys_enabled(self, key: str) -> bool:
        return self._sys_ch_cfg(key).get("enabled", True)

    def _publish_sys_meta(self) -> None:
        for name, ctype, units, title in DTV_CE_SYS_CONTROLS:
            if not self._sys_enabled(name):
                continue
            self.pub.pub_control_meta(self.device_id, name, "type", ctype)
            self.pub.pub_control_meta(self.device_id, name, "readonly", "1")
            if units:
                self.pub.pub_control_units(self.device_id, name, units)
            # MQTT tab «Системные» label (yaml channels.sys[].label).
            label = str(self._sys_ch_cfg(name).get("label") or "").strip()
            self.pub.pub_control_meta(
                self.device_id, name, "title", _make_title(label or title, ""))


# CE-02m-3 energy counters (Input 580-611). The unit is the firmware's
# (CE-02m-3 docs/contracts/en-meter-measurement-map.md «Единица 580–647»,
# Core/Inc/en_meter_energy_scale.h): integer Wh of the PRIMARY circuit from
# CE_ENERGY_WH_FW; before it, counts of 1/320 Wh (K cancels out from
# CE_ENERGY_PRIMARY_FW; older firmware is secondary and needs x K/1000).
# What the bridge promises on MQTT: docs/contracts/ce-energy-mqtt.md.
CE_ENERGY_UNITS_PER_WH = 320
CE_ENERGY_PRIMARY_FW = (1, 0, 7, 4)
CE_ENERGY_WH_FW = (1, 0, 7, 11)
# Input 514-517 (A x10) stop saturating with 510-513 from this version on.
CE_CURRENT_FULL_RANGE_FW = (1, 0, 7, 5)
CE_CURRENT_CEILING_MA = 65534
# Holding 557-559 — CT ratio K x1000 per phase, legal range per the firmware.
CE_CT_RATIO_REG = 557
CE_CT_RATIO_MIN_X1000 = 1
CE_CT_RATIO_MAX_X1000 = 20000
# From 1.0.7.23 energy stays readable after ATM90E32 link loss. Input 680
# distinguishes that state from startup and a single missed signature.
CE_LINK_FLAGS_FW = (1, 0, 7, 23)
CE_LINK_FLAGS_REG = 680
CE_LINK_LOST = 1 << 13
CE_PQS_VALID = 1 << 15
CE_PQS_CYCLES_REG = 686
CE_PQS_OBS_FW = (1, 0, 7, 6)
CE_CACHE_PROBE_REG = 542        # 542-547: frequency, PF x4, ASIC temperature
CE_CACHE_PROBE_COUNT = 6


def _energy_wh(raw: int, k_x1000: float,
               units_per_wh: int = CE_ENERGY_UNITS_PER_WH) -> float:
    """Counter counts → Wh (varh, VAh) of the primary circuit. `k_x1000` is
    1000 on firmware that already accumulates primary energy, the CT ratio
    K x1000 on older firmware whose counters are secondary; `units_per_wh`
    is 1 on firmware that publishes Wh itself."""
    return raw * k_x1000 / (units_per_wh * 1000)


def _energy_payload(raw: int, k_x1000: float, units: int) -> str:
    # A uint64 already in Wh must not take a lossy round trip through binary64.
    if units == 1 and k_x1000 == 1000:
        return f"{raw}.000"
    return f"{_energy_wh(raw, k_x1000, units):.3f}"


# ── cyntron-dtv (RTU-Sensor) poller ───────────────────────────────────────────
class DTVPoller(_DtvCeMixin, DevicePoller):
    DTV_REGS = DTV_REGS
    DTV_COILS = DTV_COILS
    ZMOD_RENESAS_FW = (1, 0, 2, 4)
    SENSOR_MASK_FW = (1, 0, 1, 51)
    BANK_MASK_FW = (1, 0, 2, 14)
    SIGNED_INPUTS = frozenset((*range(1, 7), *range(10, 16)))
    SENSOR_LIVE_BITS = {
        1: 8, 2: 0, 3: 1, 4: 2, 5: 3, 7: 1, 8: 2, 9: 3, 10: 2, 11: 3, 12: 2,
        13: 3, 14: 2, 15: 3, 16: 3, 17: 3, 18: 3, 19: 4, 20: 4, 21: 4, 22: 4,
    }

    def __init__(self, cfg: dict, pub: MQTTPublisher):
        super().__init__(cfg, pub)
        self._sensors_present: set[str] = set()
        self._poll_sensors_s  = float(cfg.get("poll_sensors_s", POLL_DEFAULTS["poll_sensors_s"]))
        self._poll_presence_s = float(cfg.get("poll_presence_s", POLL_DEFAULTS["poll_presence_s"]))
        self._poll_diag_s     = float(cfg.get("poll_diag_s", POLL_DEFAULTS["poll_diag_s"]))
        self._poll_uptime_s   = float(cfg.get("poll_uptime_s", POLL_DEFAULTS["poll_uptime_s"]))
        # Low-rate classic insurance for the event-covered fast channels
        # (regs 25-30 + coils) while FMB is armed — NOT the 500 ms floor:
        # hot rereads of 25-30 alongside events caused the COM1 CRC storm
        # (BUGLOG 2026-07-21 16:40).
        # Clamped to >=0.5 s: a sub-0.5 value recreates the COM1 CRC storm
        self._poll_insurance_s = max(0.5, float(cfg.get("poll_insurance_s", 30)))
        # The monotonic clock has an arbitrary origin. Always run the
        # initial classic read before the normal sensor interval applies.
        self._t_sensors       = float("-inf")
        self._t_insurance     = 0.0
        self._t_presence      = 0.0
        self._t_diag          = 0.0
        self._t_uptime        = 0.0
        # Optional explicit list of sensor names to poll
        explicit = cfg.get("sensors_present")
        if isinstance(explicit, list):
            # An explicit EMPTY list — what the panel writes when every sensor
            # checkbox is unchecked (mqtt.js DTV_SENSORS) — means «all
            # present», as the old setup() fallback made it; never autodetect.
            self._sensors_present = (
                set(explicit) or {v[0] for v in self.DTV_REGS.values()})
            self._autodetect = False
        else:
            self._autodetect = True
        # Autodetect state: pending until a non-empty set is read (or the
        # empty-answer bound falls back to «all present»). Retried from
        # poll_io, never by sleeping in setup().
        self._detect_pending = self._autodetect
        self._t_detect = 0.0
        self._detect_empty_answers = 0
        self._sensor_model_confirmed: bool | None = None
        self._awaiting_bank_read: set[int] = set()
        self._uptime_last: int | None = None
        # HR6 (external temp type) last read, and the end of the window in
        # which a zero on Input 6 is the settling input, not a reading.
        self._ext_temp_mode: int | None = None
        self._ext_temp_hold_until = 0.0
        # The fault marker last logged for Input 6 (None = measuring): the
        # journal names a cause once per change, not once per poll.
        self._ext_temp_fault: str | None = None

    def _note_ext_temp_mode(self, mode: int) -> None:
        if self._ext_temp_mode is not None and mode != self._ext_temp_mode:
            self._ext_temp_hold_until = time.monotonic() + DTV_EXT_TEMP_SETTLE_S
        self._ext_temp_mode = mode

    def fmb_firmware_invalidate(self) -> None:
        super().fmb_firmware_invalidate()
        # 0x0F: the device rebooted -- its external input settles again.
        self._ext_temp_hold_until = time.monotonic() + DTV_EXT_TEMP_SETTLE_S
        self._sensor_model_confirmed = None
        self._awaiting_bank_read.update(self.SENSOR_LIVE_BITS)
        if self._autodetect:
            self._detect_pending = True
            self._detect_empty_answers = 0
            self._sensors_present.clear()

    def _absent_word(self, reg: int, raw: int) -> bool:
        return raw == 0x8000 and (reg in self.SIGNED_INPUTS or not self._wb_event_wire())

    def _try_autodetect(self) -> bool:
        """Read Input 1..30 once; return True when sensor metadata is ready.

        Tracked (read_input_registers) so a silent DTV feeds the availability
        machine and backs off like every other device. A read failure keeps
        detection pending without counting an attempt — silent is not
        sensorless, and a DTV unplugged at bridge start used to be assumed
        to carry ALL sensors (every absent channel with meta and a permanent
        «r» until the next restart). The old bound stays: five answers with
        no sensor reported ⇒ «all present» (a sensorless unit, or one whose
        sensors never come up)."""
        try:
            regs = self.read_input_registers(self.address, 1, 30)
        except ScanHold:
            raise
        except Exception as e:
            self.log_poll_fail("autodetect", e)
            return False
        inputs = [(reg, raw) for reg, raw in enumerate(regs, 1) if reg in self.DTV_REGS]
        if self._fw_version is None and any(
                raw == 0x8000 and reg not in self.SIGNED_INPUTS for reg, raw in inputs):
            if (all(raw == 0x8000 for _, raw in inputs)
                    and self._detect_empty_answers + 1 < DTV_DETECT_EMPTY_FALLBACK):
                self._detect_empty_answers += 1
                return False
            self._read_fw_version()
            if self._fw_version is None:
                # A version timeout must neither lose an unsigned channel forever
                # nor hold back the channels whose presence is already certain.
                found = {self.DTV_REGS[reg][0] for reg, raw in inputs if raw != 0x8000}
                changed = bool(found - self._sensors_present)
                self._sensors_present.update(found)
                return changed
        found = {self.DTV_REGS[reg][0] for reg, raw in inputs if not self._absent_word(reg, raw)}
        # An unpopulated I2C chip returns zero on current boards. Only the
        # completed boot inventory can exclude it until reboot. Bits 8/9
        # (DS18B20 and radar) are dynamic and must never hide those inputs.
        if any(raw == 0 and self.SENSOR_LIVE_BITS.get(reg, 8) < 5 for reg, raw in inputs):
            fw = self.fmb_firmware_version()
            if fw is not None and fw >= self.ZMOD_RENESAS_FW and self._is_sensor():
                boot = self._quality_word((FMB_EVT_INPUT, 65516), {})
                if boot is not None and boot & 0xfce0 == 0x8000:
                    for reg, bit in self.SENSOR_LIVE_BITS.items():
                        if bit < 5 and not boot & (1 << bit):
                            found.discard(self.DTV_REGS[reg][0])
        if found:
            self.log.info("Detected sensors: %s", sorted(found))
        else:
            self._detect_empty_answers += 1
            if self._detect_empty_answers < DTV_DETECT_EMPTY_FALLBACK:
                return False
            self.log.warning("no sensors reported %d times — assuming all present",
                             self._detect_empty_answers)
            found = {v[0] for v in self.DTV_REGS.values()}
        self._sensors_present = found
        self._detect_pending = False
        return True

    def _publish_sensor_meta(self) -> None:
        """Control meta for the sensor channels of the detected set."""
        for ch_name, _, mqtt_type, units in self.DTV_REGS.values():
            # mcu_vdd/mcu_temp (123/124) are «Системные»: _publish_sys_meta.
            if ch_name not in self._sensors_present or ch_name in DTV_CE_SYS_KEYS:
                continue
            self.pub.pub_control_meta(self.device_id, ch_name, "type", mqtt_type)
            self.pub.pub_control_meta(self.device_id, ch_name, "readonly", "1")
            self.pub.pub_control_units(self.device_id, ch_name, units)

    def _publish_meta(self) -> None:
        name = self.cfg.get("name") or f"DTV-RS-485 ({self.bus.label} addr={self.address})"
        self.publish_device_meta(name)
        # Empty while detection is pending: the sensor meta follows at the
        # first answer (poll_io), the coils and sys rows go out now.
        self._publish_sensor_meta()
        for coil, (ch_name, _) in self.DTV_COILS.items():
            self.pub.pub_control_meta(self.device_id, ch_name, "type", "switch")
        self._publish_sys_meta()

    def _quality_word(self, key: tuple[int, int], quality: dict) -> int | None:
        if key not in quality:
            kind, address = key
            read = self.read_holding_registers if kind == FMB_EVT_HOLDING else self.read_input_registers
            try:
                quality[key], = read(self.address, address, 1)
            except ScanHold:
                raise
            except Exception as exc:
                self.log.debug("sensor status %d: %s", address, exc)
                quality[key] = None
            if key == (FMB_EVT_HOLDING, 6) and quality[key] is not None:
                self._note_ext_temp_mode(int(quality[key]) & 0xFFFF)
        return quality[key]

    def _is_sensor(self) -> bool:
        if self._sensor_model_confirmed is not True:
            try:
                model = self.read_holding_registers(self.address, 200, 7)
            except ScanHold:
                raise
            except Exception:
                model = []
            if isinstance(model, (list, tuple)) and len(model) == 7:
                self._sensor_model_confirmed = list(model) == list(b"SENSOR\0")
        return self._sensor_model_confirmed is True

    def _live_sensor_mask(self, quality: dict) -> int | None:
        key = (FMB_EVT_INPUT, 65517)
        if key not in quality and not self._is_sensor():
            quality[key] = None
            return None
        flags = self._quality_word(key, quality)
        return flags if flags is not None and flags & 0xfee0 == 0x8000 else None

    def _confirmed_zero(self, reg: int, quality: dict) -> bool:
        # Freshness alone cannot validate missing pressure, gas warm-up or
        # impossible eCO2. These registers do not use 0 as a valid sample.
        if reg in (10, 11, 12, 13, 16, 17, 18, 21):
            return False
        if reg == 20 and self._fw_version >= self.ZMOD_RENESAS_FW:
            return False
        if reg in self.SENSOR_LIVE_BITS:
            flags = self._live_sensor_mask(quality)
            if flags is not None:
                if not (flags & (1 << self.SENSOR_LIVE_BITS[reg])):
                    return False
                if reg < 19:
                    return True
                # Fresh ZMOD data still needs algorithm readiness below.
        # The I2C bits of INPUT65516 are latched at boot. A fresh nonzero
        # measurement on the same sensor can corroborate a zero in this read.
        if reg in (4, 8, 14, 5, 9, 15):
            pressure = 12 if reg in (4, 8, 14) else 13
            return 3000 <= quality.get((FMB_EVT_INPUT, pressure), 0) <= 11000
        if reg == 3:
            return 0 < quality.get((FMB_EVT_INPUT, 7), 0) <= 1000
        if reg == 7:
            return quality.get((FMB_EVT_INPUT, 3), 0) not in (0, 0x8000)
        if 19 <= reg <= 22:
            key, mask = (FMB_EVT_INPUT, 349), 0x80  # current ZMOD watchdog
        elif reg == 6:
            key, mask = (FMB_EVT_HOLDING, 6), 7
        elif reg in (1, 25, 28, 29, 30):
            key = (FMB_EVT_INPUT, 65516)
            mask = 0x8100 if reg == 1 else 0x8200  # live DS18B20 or LD2412
        else:
            return False
        status = self._quality_word(key, quality)
        if status is None:
            return False
        if reg == 6:
            return 1 <= status <= 7
        return status != 0xffff and status & mask == mask

    def _publish_sensor_input(self, reg: int, raw: int, quality: dict | None = None) -> None:
        name, scale, _, _ = self.DTV_REGS[reg]
        version = self._fw_version
        renesas = version is not None and version >= self.ZMOD_RENESAS_FW
        if version is not None and version >= self.BANK_MASK_FW and reg in self.SENSOR_LIVE_BITS:
            if quality is None:
                # A queued event has no bank age. Only a confirmed classic
                # reread may recover this input after a failed block or reboot.
                if reg in self._awaiting_bank_read:
                    return
            else:
                # Firmware can expire a bit while the bank still holds an
                # older nonzero sample. H200 and a valid I65517 are mandatory.
                flags = self._live_sensor_mask(quality)
                self._awaiting_bank_read.add(reg)
                if flags is None or not flags & (1 << self.SENSOR_LIVE_BITS[reg]):
                    self.pub.pub_error(self.device_id, name, "r")
                    return
        if reg in (19, 20) and version is None:
            self.pub.pub_error(self.device_id, name, "r")
            return
        if reg == 6:
            fault = DTV_EXT_TEMP_MARKERS.get(raw & 0xFFFF)
            if fault is not None:
                if fault != self._ext_temp_fault:
                    self.log.warning("temp_ext: external sensor %s", fault)
                    self._ext_temp_fault = fault
                self.pub.pub_error(self.device_id, name, "r")
                return
            if self._ext_temp_unreadable(raw, quality):
                self.pub.pub_error(self.device_id, name, "r")
                return
        if renesas:
            if reg == 19:
                scale = 0.001  # µg/m³ on the wire; keep mg/m³ on MQTT
            elif reg == 20:
                scale = 0.01   # Renesas rating, 1.00..5.00
        if raw == 0 and version is not None and version >= self.SENSOR_MASK_FW and reg not in (26, 27):
            if quality is None:
                # A zero event has no timestamp or quality. The next regular
                # FC04 pass observes the value and its witness on this port.
                return
            if not self._confirmed_zero(reg, quality):
                self.pub.pub_error(self.device_id, name, "r")
                return
        if self._absent_word(reg, raw):
            self.pub.pub_error(self.device_id, name, "r")
            return
        if raw > 0x8000 and (reg in self.SIGNED_INPUTS
                             or (not self._wb_event_wire() and 25 <= reg <= 30)):
            raw -= 0x10000
        if reg == 6 and self._ext_temp_fault is not None:
            self.log.info("temp_ext: external sensor measuring again after %s",
                          self._ext_temp_fault.split(" (")[0])
            self._ext_temp_fault = None
        self.pub.pub_control(self.device_id, name, str(round(raw * scale, 3)))
        if quality is not None:
            self._awaiting_bank_read.discard(reg)
        self.pub.pub_error(self.device_id, name, "")

    def _ext_temp_unreadable(self, raw: int, quality: dict | None) -> bool:
        """Input 6 values that are not a temperature (audit 2026-11-11 A5-07):
        the open-NTC marker under an NTC type, and the zero of the settling
        input. Pt1000 (5..7) has no open marker -- an open Pt1000 reads 0.0."""
        if raw == 0 and time.monotonic() < self._ext_temp_hold_until:
            return True
        if raw != DTV_EXT_TEMP_OPEN_NTC_RAW:
            return False
        mode = None
        if quality is not None:
            mode = self._quality_word((FMB_EVT_HOLDING, 6), quality)
        if mode is None:
            mode = self._ext_temp_mode
        return mode is not None and 1 <= (int(mode) & 0xFFFF) <= 4

    def _poll_sensors(self, *, from_reg: int = 1, upto_reg: int = 30) -> None:
        # Bulk read regs from_reg..upto_reg (hot path truncates to 1..24 when
        # FMB owns 25..30; insurance rereads 25..30 alone). Publishing is the
        # same code path either way — payload formats stay byte-identical.
        start = max(1, min(30, int(from_reg)))
        count = max(1, min(30, int(upto_reg)) - start + 1)
        try:
            t_read = time.monotonic()
            regs = self.read_input_registers(self.address, start, count)
            if len(regs) != count:
                raise IOError("short sensor block")
            self._note_read_floor(FMB_EVT_INPUT, start, count, t_read)
            if self._fw_version is None and not self._detect_pending:
                self._read_fw_version()
            quality = {(FMB_EVT_INPUT, reg): raw for reg, raw in enumerate(regs, start)}
            for idx in range(count):
                reg = start + idx
                if reg in self.DTV_REGS and self.DTV_REGS[reg][0] in self._sensors_present:
                    self._publish_sensor_input(reg, regs[idx], quality)
        except ScanHold:
            raise
        except Exception as e:
            for reg in range(start, start + count):
                entry = self.DTV_REGS.get(reg)
                if entry and entry[0] in self._sensors_present:
                    if reg in self.SENSOR_LIVE_BITS:
                        self._awaiting_bank_read.add(reg)
                    self.pub.pub_error(self.device_id, entry[0], "r")
            self.log_poll_fail("sensor poll", e)

    def _poll_coils(self) -> None:
        try:
            t_read = time.monotonic()
            coils = self.read_coils(self.address, 1, 2)
            self._note_read_floor(FMB_EVT_COIL, 1, 2, t_read)
            for coil_num, (ch_name, _) in self.DTV_COILS.items():
                self._wb_publish_poll(
                    ch_name, str(coils[coil_num - 1]), t_read)
        except ScanHold:
            raise
        except Exception:
            pass

    # --- Fast Modbus events ---------------------------------------------------
    # Legacy fast channels: output echo and light/PB2/presence/radar inputs.
    # Slow sensors and diagnostics have a separate classic publication path.
    # Prerequisite: DTV firmware FMB mode = Holding 122 == 1; a rejected range
    # degrades per-range to classic polling (manager logs it).
    DTV_FMB_INPUT_START = 25
    DTV_FMB_INPUT_COUNT = 6
    DTV_WB_INPUT_LAST = 28

    def _wb_event_wire(self) -> bool:
        """WB subscription wire, record format and scales (>= 1.0.1.49)."""
        return self._fw_version is not None and self._fw_version >= DTV_FMB_WB_MIN_FW

    def _fc04_drives_events(self) -> bool:
        """The FC04 handler forms the sensor events: WB wire up to 1.0.2.6.
        From DTV_FMB_SAMPLER_FW the device samples in its own 1 Hz cycle
        (audit 2026-11-11 A2-12; docs/contracts/fmb-event-wire.md §3)."""
        return self._wb_event_wire() and self._fw_version < DTV_FMB_SAMPLER_FW

    # INPUT23/24: radar energies, no MQTT channel -- their events are switched
    # OFF, or the device default (HIGH) wins the arbitration over every
    # register the bridge does publish (audit 2026-11-11 A2-13).
    DTV_WB_DISABLED_INPUTS = (23, 24)

    def _wb_input_range(self) -> tuple[int, int, int]:
        return (FMB_EVT_INPUT, 1, self.DTV_WB_INPUT_LAST)

    def fmb_event_ranges(self) -> list[tuple[int, int, int]]:
        if self._wb_event_wire():
            # ONE record 1..28 -- three priority runs (1..22 LOW, 23..24 off,
            # 25..28 LOW) take three rows of the device table, where a hole
            # per absent sensor would take one more each. Absent sensors stay
            # LOW: their value never changes, so they raise no events, and
            # delivery filters the detected set anyway.
            return [self._wb_input_range()]
        return [
            (FMB_EVT_COIL, 1, len(self.DTV_COILS)),
            (FMB_EVT_INPUT, self.DTV_FMB_INPUT_START, self.DTV_FMB_INPUT_COUNT),
        ]

    def fmb_range_settings(self, rng) -> bytes | None:
        """Per-register priorities for the WB record of `rng`, or None for the
        manager's uniform LOW."""
        if not self._wb_event_wire() or tuple(rng) != self._wb_input_range():
            return None
        _kind, start, count = rng
        return bytes(0 if reg in self.DTV_WB_DISABLED_INPUTS else 1
                     for reg in range(start, start + count))

    def fmb_dispatch(self, evt_type: int, reg: int, val: int) -> None:
        if self._wb_event_wire():
            if (evt_type == FMB_EVT_INPUT and reg <= self.DTV_WB_INPUT_LAST
                    and reg in self.DTV_REGS and self.DTV_REGS[reg][0] in self._sensors_present):
                self._publish_sensor_input(reg, val)
            return
        if evt_type == FMB_EVT_COIL and reg in self.DTV_COILS:
            ch_name = self.DTV_COILS[reg][0]
            # Через _wb_publish_poll (не pub_control): событие-эхо не должно
            # затирать свежий writeback с другим значением (A2), как и полл.
            self._wb_publish_poll(ch_name, str(val & 1), time.monotonic())
            self.pub.pub_error(self.device_id, ch_name, "")
            return

        if (evt_type == FMB_EVT_INPUT
                and self.DTV_FMB_INPUT_START <= reg
                < self.DTV_FMB_INPUT_START + self.DTV_FMB_INPUT_COUNT
                and reg in self.DTV_REGS):
            ch_name = self.DTV_REGS[reg][0]
            if self._sensors_present and ch_name not in self._sensors_present:
                return   # sensor known-absent; empty set = autodetect pending
            self._publish_sensor_input(reg, val)
            return

        self.log.debug("FMB event ignored type=%02X reg=%d", evt_type, reg)

    def _poll_uptime(self) -> None:
        if not self._sys_enabled("uptime_s"):
            return
        try:
            r = self.read_input_registers(self.address, 105, 2)
            uptime = r[0] | (r[1] << 16)
            if self._uptime_last is not None and uptime < self._uptime_last:
                self.fmb_firmware_invalidate()
            self._uptime_last = uptime
            self.pub.pub_control(self.device_id, "uptime_s", str(uptime))
        except ScanHold:
            raise
        except Exception:
            pass

    def _poll_diag(self) -> None:
        for reg, (ch_name, scale, _, _) in [(k, v) for k, v in self.DTV_REGS.items()
                                             if k in (123, 124)]:
            if not self._sys_enabled(ch_name):
                continue
            try:
                r = self.read_input_registers(self.address, reg, 1)
                raw = r[0]
                if raw >= 0x8000:
                    raw -= 0x10000
                self.pub.pub_control(self.device_id, ch_name, str(round(raw * scale, 2)))
            except ScanHold:
                raise
            except Exception:
                pass

    def _poll_ext_temp_mode(self) -> None:
        # Holding reg 6 = external-temp type selector (code 0..7, EEPROM): 0=Off,
        # 1..4 NTC10k families, 5..7 Pt1000 (../cyntron-dtv MODBUS_VARIABLES.txt
        # reg 6). EEPROM config changes rarely, so this rides the slow diag
        # cadence — NOT the hot loop: an extra fast read here would recreate the
        # COM1 CRC storm the insurance clamp guards against. Published as
        # `ext_temp_mode` so the API can caption the external sensor NTC10k/Pt1000
        # and hide it on Off. A read failure keeps the last value (mirrors _poll_diag).
        try:
            r = self.read_holding_registers(self.address, 6, 1)
            self._note_ext_temp_mode(int(r[0]) & 0xFFFF)
            self.pub.pub_control(self.device_id, "ext_temp_mode", str(int(r[0]) & 0xFFFF))
            self.pub.pub_error(self.device_id, "ext_temp_mode", "")
        except ScanHold:
            raise
        except Exception:
            self.pub.pub_error(self.device_id, "ext_temp_mode", "r")

    def _writeback_coil(self, coil: int, name: str, on: bool) -> None:
        if self._wb_offline_skip(name):
            return
        try:
            self._wb_write_retry(
                lambda: self.get_port().write_coil(self.address, coil, on))
            self._wb_done(name, "1" if on else "0")
        except Exception as e:
            self.log.warning("writeback %s: %s", name, e)
            self.pub.pub_error(self.device_id, name, "w")

    def _setup_writeback(self) -> None:
        # Как в MR02mPoller: callback только ставит запись в очередь (A1).
        for coil_num, (ch_name, writable) in self.DTV_COILS.items():
            if not writable:
                continue
            def make_cb(coil: int, name: str):
                def cb(client, userdata, msg):
                    # Retained /on не переигрывается при рестарте (A4).
                    if msg.retain:
                        return
                    try:
                        v = msg.payload.decode().strip().lower()
                    except UnicodeDecodeError:
                        return
                    # Same grammar as MR02mPoller: `off` or garbage used to
                    # mean ON here (audit 2026-11-11 A5-08).
                    if v not in ("0", "1", "false", "true"):
                        self.log.warning(
                            "writeback %s: payload %r refused (expected 0/1)",
                            name, v[:16])
                        return
                    on = v in ("1", "true")
                    self._wb_submit(
                        name, lambda: self._writeback_coil(coil, name, on))
                return cb
            self.pub.subscribe_writeback(self.device_id, ch_name, make_cb(coil_num, ch_name))

    def setup(self) -> None:
        # ONE detect attempt, no sleep: the port thread runs every poller's
        # setup() before the first poll cycle, so the old 5 x (read + 3 s)
        # loop here held every other device on the port 15 s whenever a DTV
        # answered «no sensors» (booting beside the bridge, or sensorless) —
        # the DTV twin of the MR02mPoller.setup() case (bench 1.135,
        # 2026-10-29). Detection continues from poll_io under the normal
        # back-off; the port slice skips a backed-off poller there.
        if self._stop.is_set():
            return
        if self._detect_pending:
            self._t_detect = time.monotonic()
            self._try_autodetect()
        # Always, as before: device / coil / sys meta and the coil writeback,
        # so /on from Alice reaches a DTV that was silent at bridge start
        # (the 2026-09-10 MR guarantee). Sensor meta only once detected.
        self._publish_meta()
        self._setup_writeback()

    def poll_io(self) -> None:
        now = time.monotonic()
        if self._detect_pending:
            if now - self._t_detect >= DTV_DETECT_RETRY_S:
                self._t_detect = now
                if self._try_autodetect():
                    self._publish_sensor_meta()
                    # The sensor meta exists only now, so the scheduler's
                    # after-setup clear named none of these controls (the
                    # MR-02m late-init pattern). Once: _detect_pending is
                    # False from here on.
                    self.clear_stale_control_errors()
            if self._detect_pending and not self._sensors_present:
                return      # no sensor set yet — nothing to poll, as before
        # Honor poll_sensors_s — with FMB insurance the port cycle would
        # otherwise hammer FC04×30 every ≥500 ms and collide with events.
        fc04_driver = self._fc04_drives_events()
        insurance = self.fmb_covers_io() and not fc04_driver
        # >= 1.0.2.7 with the subscription armed: 25..28 come by events, the
        # radar distances 29..30 and the outputs have none -- they keep the
        # presence rate, or they would update once per insurance period.
        sampler = insurance and self._wb_event_wire()
        # Not armed on the WB wire: the schedule from before the 1.0.2.7
        # boundary (full FC04 + fast reads at the presence rate).
        driven_by_read = fc04_driver or (self._wb_event_wire() and not insurance)
        interval = self._poll_sensors_s
        if insurance:
            interval = max(interval, FMB_INSURANCE_POLL_S)
        did = False
        if now - self._t_sensors >= interval:
            self._t_sensors = now
            # Fast channels 25..30 + coils: events when FMB armed; else classic.
            if insurance:
                self._poll_sensors(upto_reg=24)
            else:
                self._poll_sensors(upto_reg=30)
                self._poll_coils()
                if driven_by_read:
                    self._t_insurance = now
            did = True
        # Insurance for the event-covered channels: a lost event (CRC error,
        # burst overflow) must not leave regs 25-30 / coils stale forever —
        # low-rate classic reread, mirroring the MR/CE insurance pattern.
        # Current DTV samples its event sources inside FC04. Preserve regular
        # reads of the fast inputs and both physical outputs between slow reads.
        if sampler:
            if now - self._t_insurance >= self._poll_insurance_s:
                self._t_insurance = now
                self._poll_sensors(from_reg=self.DTV_FMB_INPUT_START,
                                   upto_reg=self.DTV_WB_INPUT_LAST)
                did = True
            if now - self._t_presence >= self._poll_presence_s:
                self._t_presence = now
                self._poll_sensors(from_reg=self.DTV_WB_INPUT_LAST + 1,
                                   upto_reg=self.DTV_FMB_INPUT_START
                                   + self.DTV_FMB_INPUT_COUNT - 1)
                self._poll_coils()
                did = True
        fast_period = self._poll_presence_s if driven_by_read else self._poll_insurance_s
        if (not sampler and (insurance or driven_by_read)
                and now - self._t_insurance >= fast_period):
            self._t_insurance = now
            self._poll_sensors(from_reg=self.DTV_FMB_INPUT_START,
                               upto_reg=self.DTV_FMB_INPUT_START
                               + self.DTV_FMB_INPUT_COUNT - 1)
            self._poll_coils()
            did = True
        if did:
            DeviceLiveCache.flush_file(self.device_id)

    def poll_slow_if_due(self, now: float) -> None:
        flushed = False
        if now - self._t_uptime >= self._poll_uptime_s:
            self._poll_uptime()
            self._t_uptime = now
            flushed = True
        if now - self._t_diag >= self._poll_diag_s:
            self._poll_diag()
            self._poll_ext_temp_mode()
            self._t_diag = now
            flushed = True
        if flushed:
            DeviceLiveCache.flush_file(self.device_id)


# ── CE-02m-3 (3-phase energy meter) poller ────────────────────────────────────
class CE02M3Poller(_DtvCeMixin, DevicePoller):

    def __init__(self, cfg: dict, pub: MQTTPublisher):
        super().__init__(cfg, pub)
        # Device holding 557..559 (K×1000). CE FW already scales I/P/Q/S to primary
        # (I_pri = I_ASIC × K/1000); bridge must NOT apply CT again — MQTT current =
        # Modbus raw × 0.001 A. Keep cfg value for UI/meta only.
        self._ct_ratio_x1000 = int(cfg.get("ct_ratio", 4000))
        self._phases        = cfg.get("phases", ["A", "B", "C"])
        self._per_phase_energy = bool(cfg.get("publish_per_phase_energy", False))
        self._poll_power_s  = float(cfg.get("poll_power_s",   5))
        self._poll_energy_s = float(cfg.get("poll_energy_s", 60))
        self._poll_diag_s   = float(cfg.get("poll_diag_s",  120))
        self._poll_uptime_s = float(cfg.get("poll_uptime_s", 5))
        # Detect a missing measuring chip during warmup even at boot.
        self._t_power        = float("-inf")
        self._t_energy       = 0.0
        self._t_diag         = 0.0
        self._t_uptime       = 0.0
        ch = cfg.get("channels_enabled", {})
        self._en_volt  = ch.get("voltages", True)
        # The phase voltage group is the parent of the line voltage group.
        self._en_lvolt = self._en_volt and ch.get("line_voltages", True)
        self._en_curr  = ch.get("currents", True)
        self._en_pact  = ch.get("power_active", True)
        self._en_preac = ch.get("power_reactive", True)
        self._en_papp  = ch.get("power_apparent", False)
        self._en_pf    = ch.get("power_factor", True)
        self._en_freq  = ch.get("frequency", True)
        self._en_ener  = ch.get("energy", True)
        self._power_event_controls = self._make_power_event_controls()
        # Device CT ratios (Ka, Kb, Kc) x1000 — read only for firmware whose
        # energy counters are secondary; dropped with the version on a reboot.
        self._ct_k_x1000: tuple[int, int, int] | None = None
        self._energy_skip_reason: str | None = None
        self._uptime_last: int | None = None
        self._i_ceiling_warned = False
        # Energy batches converted at least once by THIS process; the unit
        # marker waits for all enabled ones (docs/contracts/ce-energy-mqtt.md).
        self._energy_converted: set[str] = set()
        self._energy_unit_announced = False
        self._failed_batches: set[str] = set()
        self._meter_link_lost = False
        self._cycles_sample: int | None = None

    @staticmethod
    def _s16(v: int) -> int:
        return v - 0x10000 if v >= 0x8000 else v

    @staticmethod
    def _s32(value: int) -> int:
        return value - 0x100000000 if value >= 0x80000000 else value

    @staticmethod
    def _uint64(r0: int, r1: int, r2: int, r3: int) -> int:
        """Assemble uint64 from 4 regs: r0=word0 (LSW), r3=word3 (MSB)."""
        return r0 | (r1 << 16) | (r2 << 32) | (r3 << 48)

    def _make_power_event_controls(self) -> dict[int, tuple[str, str]]:
        controls = {}
        for base, enabled, prefix, unit in (
            (518, self._en_pact, "power", "W"),
            (526, self._en_preac, "reactive", "var"),
            (534, self._en_papp, "apparent", "VA"),
        ):
            for i, phase in enumerate(("a", "b", "c", "total")):
                if enabled and (base != 518 or phase == "total" or phase.upper() in self._phases):
                    controls[base + 2 * i] = (f"{prefix}_{phase}", unit)
        if self._en_freq:
            controls[542] = ("frequency", "Hz")
        if self._en_pf:
            for i, phase in enumerate(("a", "b", "c", "total")):
                controls[543 + i] = (f"pf_{phase}", "")
        return controls

    def _publish_power_event_control(self, reg: int, raw: int) -> None:
        name, _unit = self._power_event_controls[reg]
        if reg < 542:
            value = self._s32(raw)
        elif reg == 542:
            value = round(raw * 0.01, 2)
        else:
            value = round(self._s16(raw) * 0.001, 3)
        self.pub.pub_control(self.device_id, name, str(value))

    def _power_controls(self) -> list[tuple[str, str]]:
        """(name, units) of every control _poll_power publishes under this
        config — the one list the meta and the meter-link error go over, so a
        disabled channel or an excluded phase gets neither."""
        ph3 = ("a", "b", "c")
        on = [ph for ph in ph3 if ph.upper() in self._phases]
        out: list[tuple[str, str]] = []
        if self._en_volt:
            out += [(f"voltage_{ph}", "V") for ph in on]
        if self._en_lvolt:
            out += [(f"voltage_{ln}", "V") for ln in ("ab", "bc", "ca")]
        if self._en_curr:
            out += [(f"current_{x}", "A") for x in (*ph3, "n")]
        out.extend(self._power_event_controls.values())
        out.append(("asic_temp", "°C"))
        return out

    def _energy_controls(self) -> list[tuple[str, str]]:
        """(name, units) of every control _poll_energy publishes."""
        if not self._en_ener:
            return []
        out = [("energy_active_import", "Wh"), ("energy_active_export", "Wh"),
               ("energy_reactive_import", "varh"),
               ("energy_reactive_export", "varh"), ("energy_apparent", "VAh")]
        if self._per_phase_energy:
            out += [(f"energy_active_import_{ph}", "Wh") for ph in ("a", "b", "c")]
        return out

    def _publish_meta(self) -> None:
        name = self.cfg.get("name") or f"CE-02m-3 ({self.bus.label} addr={self.address})"
        self.publish_device_meta(name)
        # Every control is a measurement: readonly. Meta only for a control the
        # polls publish (tests/test_ce02m3_meta.py — no orphan meta).
        for n, unit in self._power_controls() + self._energy_controls():
            self.pub.pub_control_meta(self.device_id, n, "readonly", "1")
            self.pub.pub_control_units(self.device_id, n, unit)
        self._publish_sys_meta()
        if self._sys_enabled("uptime_s"):
            self.pub.pub_control_units(self.device_id, "uptime_s", "s")
        # Device CT K×1000 (holding 557..559); not applied to MQTT currents
        self.pub.pub_control_meta(self.device_id, "ct_ratio_x1000", "readonly", "1")
        self.pub.pub_control(self.device_id, "ct_ratio_x1000", str(self._ct_ratio_x1000))
        # The energy_unit marker is NOT published here: see _energy_batch_done.

    def _meter_link_check(self, cache_zeroed: bool) -> bool:
        """Reject invalid measurement blocks before they can reach MQTT."""
        if self._fw_version is not None and self._fw_version >= CE_LINK_FLAGS_FW:
            try:
                flags, = self.read_input_registers(self.address, CE_LINK_FLAGS_REG, 1)
            except ScanHold:
                raise
            except Exception as exc:
                self.log.debug("meter link status read: %s", exc)
                return True
            # Bit 12 alone holds the last sample for one unconfirmed cycle.
            # An empty cache before the first committed cycle is not a zero.
            return bool(flags & CE_LINK_LOST) or (cache_zeroed and not flags & CE_PQS_VALID)
        if not cache_zeroed:
            self._cycles_sample = None
            return False
        fw = self._fw_version
        if fw is None or fw < CE_PQS_OBS_FW:
            return True
        try:
            cycles = int(self.read_input_registers(
                self.address, CE_PQS_CYCLES_REG, 1)[0]) & 0xFFFF
        except ScanHold:
            raise
        except Exception as e:
            self.log.debug("cycle counter read (IR%d): %s", CE_PQS_CYCLES_REG, e)
            return True     # fail closed: the zeros stay unpublished
        prev, self._cycles_sample = self._cycles_sample, cycles
        return prev is None or prev == cycles

    def _set_meter_link(self, lost: bool) -> None:
        """meta/error "r" on every measurement control while the chip link is
        lost, "" on recovery. Not the device-level error: the meter answers."""
        if lost == self._meter_link_lost:
            return
        self._meter_link_lost = lost
        if lost:
            # Restoring the power block cannot validate retained counters.
            self._failed_batches.update(self._energy_converted)
            self.log.warning("measuring chip data unavailable; measurements flagged meta/error=r")
        else:
            self.log.info("measuring chip link restored")
        for batch in ("power", "totals", "phases"):
            self._publish_batch_error(batch, lost or batch in self._failed_batches)

    def _publish_batch_error(self, batch: str, failed: bool) -> None:
        if batch == "power":
            controls = self._power_controls()
        else:
            energy = self._energy_controls()
            controls = energy[:5] if batch == "totals" else energy[5:]
        for name, _units in controls:
            self.pub.pub_error(self.device_id, name, "r" if failed else "")

    def _batch_result(self, batch: str, ok: bool) -> None:
        # A healthy slow energy read cannot validate a failed power block or
        # vice versa. Emit only transitions, including the first recovery.
        if ok:
            if batch not in self._failed_batches:
                return
            self._failed_batches.remove(batch)
        else:
            if batch in self._failed_batches:
                return
            self._failed_batches.add(batch)
        self._publish_batch_error(batch, not ok or self._meter_link_lost)

    def _current_amps(self, raw_ma: int, raw_x10: int | None) -> str | None:
        """Input 510-513 is uint16 mA that saturates at 65534 (65535 is the
        firmware's SPI-failure sentinel). Past the ceiling only the x10 twin
        514-517 knows the current, and only from fw 1.0.7.5 (before, it was
        derived from the clamped value). None = an event at the ceiling: it
        carries no twin, so the value is left to the poll."""
        raw_ma &= 0xFFFF
        if raw_ma == CE_CURRENT_CEILING_MA:
            fw = self._fw_version
            if fw is not None and fw >= CE_CURRENT_FULL_RANGE_FW:
                if raw_x10 is None:
                    return None
                return str(round((raw_x10 & 0xFFFF) / 10, 3))
            if not self._i_ceiling_warned:
                self._i_ceiling_warned = True
                self.log.warning(
                    "current at the 65.534 A register ceiling on firmware %s:"
                    " the real value is higher and readable only from 1.0.7.5"
                    " (Input 514-517)",
                    ".".join(str(v) for v in fw) if fw else "unknown")
        return str(round(raw_ma * 0.001, 3))

    def _read_power_input_block(self) -> list[int]:
        """Regs 500-547 (48). One FC04 of 101 B often truncates on COM2 (OE/short).

        Read in 24-reg chunks with retries; availability is updated once per block.
        """
        chunk = 24
        out: list[int] = []
        start = 500
        remaining = 48
        port = self.get_port()
        last_err: Exception | None = None
        while remaining:
            n = min(chunk, remaining)
            part: list[int] | None = None
            last_err = None
            for attempt in range(3):
                try:
                    part = port.read_input_registers(self.address, start, n)
                    if len(part) != n:
                        raise IOError("short power block")
                    last_err = None
                    break
                except ScanHold:
                    raise
                except Exception as e:
                    last_err = e
                    if attempt < 2:
                        time.sleep(MODBUS_INTER_FRAME_DELAY_S)
            if last_err is not None or part is None:
                self.mark_fail()
                raise last_err if last_err else IOError("power block read failed")
            out.extend(part)
            start += n
            remaining -= n
            if remaining:
                time.sleep(MODBUS_INTER_FRAME_DELAY_S)
        self.mark_ok()
        return out

    def _poll_power(self) -> None:
        # Regs 500-547: 48 registers (chunked — see _read_power_input_block)
        try:
            t_read = time.monotonic()
            regs = self._read_power_input_block()
        except ScanHold:
            raise
        except Exception as e:
            self._batch_result("power", False)
            self.log_poll_fail("power poll", e)
            return
        self._note_read_floor(FMB_EVT_INPUT, 500, 48, t_read)
        lost = self._meter_link_check(not any(regs))
        self._set_meter_link(lost)
        if lost:
            return

        ph3 = ["a", "b", "c"]

        if self._en_volt:
            # 500-502: Uph ×0.1 V
            for i, ph in enumerate(ph3):
                if ph.upper() in self._phases:
                    self.pub.pub_control(self.device_id, f"voltage_{ph}",
                                         str(round(regs[i] * 0.1, 1)))
        if self._en_lvolt:
            # 506-508: Uline ×0.1 V (ab, bc, ca)
            for i, ln in enumerate(["ab", "bc", "ca"]):
                self.pub.pub_control(self.device_id, f"voltage_{ln}",
                                     str(round(regs[6 + i] * 0.1, 1)))

        if self._en_curr:
            # 510-513: I A,B,C,N already primary (uint16 mA); no bridge CT
            # multiply. At the ceiling the x10 twin 514-517 carries the value.
            for i, name in enumerate(("current_a", "current_b", "current_c",
                                      "current_n")):
                amps = self._current_amps(regs[10 + i], regs[14 + i])
                if amps is not None:
                    self.pub.pub_control(self.device_id, name, amps)

        for reg in self._power_event_controls:
            offset = reg - 500
            raw = regs[offset]
            if reg < 542:
                raw |= regs[offset + 1] << 16
            self._publish_power_event_control(reg, raw)

        # 547: ASIC temperature (°C, signed)
        if len(regs) > 47:
            self.pub.pub_control(self.device_id, "asic_temp",
                                 str(self._s16(regs[47])))
        self._batch_result("power", True)

    # Fast Modbus events (CE-02m-3 firmware EN_METER set, 2026-07-18):
    # U phases Input 500-502 (V×10), I phases+N Input 510-513 (A×1000).
    # Priority via configure_events (0x18); without it push_input_reg is no-op.
    CE_FMB_U_START = 500
    CE_FMB_U_COUNT = 3
    CE_FMB_I_START = 510
    CE_FMB_I_COUNT = 4

    def fmb_event_ranges(self) -> list[tuple[int, int, int]]:
        ranges = [
            (FMB_EVT_INPUT, self.CE_FMB_U_START, self.CE_FMB_U_COUNT),
            (FMB_EVT_INPUT, self.CE_FMB_I_START, self.CE_FMB_I_COUNT),
        ]
        if (self._power_event_controls and self._fw_version is not None and self._fw_version >= CE_FMB_S32_FW
                and str(self.cfg.get("fmb_event_wire", "auto")).strip().lower() != "legacy"):
            ranges.append(CE_FMB_POWER_RANGE)
        return ranges

    def fmb_power_event_settings(self) -> bytes:
        _, start, count = CE_FMB_POWER_RANGE
        return bytes(reg in self._power_event_controls for reg in range(start, start + count))

    def fmb_dispatch(self, evt_type: int, reg: int, val: int) -> None:
        if evt_type != FMB_EVT_INPUT:
            self.log.debug("FMB event ignored type=%02X reg=%d", evt_type, reg)
            return
        if self._meter_link_lost:
            return
        ph3 = ["a", "b", "c"]
        if self.CE_FMB_U_START <= reg < self.CE_FMB_U_START + self.CE_FMB_U_COUNT:
            if not self._en_volt:
                return
            ph = ph3[reg - self.CE_FMB_U_START]
            if ph.upper() not in self._phases:
                return
            self.pub.pub_control(self.device_id, f"voltage_{ph}",
                                 str(round(val * 0.1, 1)))
            return
        if self.CE_FMB_I_START <= reg < self.CE_FMB_I_START + self.CE_FMB_I_COUNT:
            if not self._en_curr:
                return
            # Primary uint16 mA from CE FW — do not apply ct_ratio again
            amps = self._current_amps(val, None)
            if amps is None:
                return
            idx = reg - self.CE_FMB_I_START
            if idx < 3:
                self.pub.pub_control(self.device_id, f"current_{ph3[idx]}",
                                     amps)
            else:
                self.pub.pub_control(self.device_id, "current_n", amps)
            return
        if (self._fw_version is not None and self._fw_version >= CE_FMB_S32_FW
                and reg in self._power_event_controls):
            self._publish_power_event_control(reg, val)
            return
        self.log.debug("FMB event ignored type=%02X reg=%d", evt_type, reg)

    def _read_ct_ratios(self) -> None:
        """Holding 557-559 → (Ka, Kb, Kc) x1000; any value outside the legal
        range leaves the ratios unknown (a 0 would publish a zero counter)."""
        try:
            r = self.read_holding_registers(self.address, CE_CT_RATIO_REG, 3)
            if len(r) < 3:
                raise IOError("short reply: %d of 3 registers" % len(r))
            k = tuple(int(v) & 0xFFFF for v in r[:3])
            if not all(CE_CT_RATIO_MIN_X1000 <= v <= CE_CT_RATIO_MAX_X1000
                       for v in k):
                raise ValueError("CT ratio out of range: %s" % (k,))
            self._ct_k_x1000 = k
        except ScanHold:
            raise
        except Exception as e:
            self._ct_k_x1000 = None
            self.log.debug("CT ratio read (HR%d x3): %s", CE_CT_RATIO_REG, e)

    def _energy_factors(self) -> tuple[int, tuple[float, ...]] | None:
        """(counts per Wh, K x1000 for phase A, B, C, totals) to convert
        the counters to primary Wh, or None when the unit cannot be known this
        cycle (fail-closed: a skipped sample beats a wrong one —
        docs/contracts/ce-energy-mqtt.md)."""
        fw = self.fmb_firmware_version()
        if fw is None:
            self._energy_skip("firmware version unknown")
            return None
        if fw >= CE_ENERGY_WH_FW:
            return (1, (1000, 1000, 1000, 1000))
        if fw >= CE_ENERGY_PRIMARY_FW:
            return (CE_ENERGY_UNITS_PER_WH, (1000, 1000, 1000, 1000))
        if self._ct_k_x1000 is None:
            self._read_ct_ratios()
        if self._ct_k_x1000 is None:
            self._energy_skip("firmware %s counts secondary energy and the CT"
                              " ratio (HR557-559) is unread"
                              % ".".join(str(v) for v in fw))
            return None
        ka, kb, kc = self._ct_k_x1000
        return (CE_ENERGY_UNITS_PER_WH, (ka, kb, kc, (ka + kb + kc) / 3))

    def _energy_skip(self, reason: str) -> None:
        for batch in self._energy_converted:
            self._batch_result(batch, False)
        # One warning per episode; the poll repeats every poll_energy_s.
        if reason != self._energy_skip_reason:
            self._energy_skip_reason = reason
            self.log.warning("energy not published: %s", reason)
        else:
            self.log.debug("energy not published: %s", reason)

    def _poll_energy(self) -> None:
        if not self._en_ener:
            return
        if self._meter_link_lost:
            self.log.debug("energy not published: measuring chip link lost")
            return
        factors = self._energy_factors()
        if factors is None:
            return
        units, k = factors
        self._energy_skip_reason = None
        try:
            # 580-599: 5 × uint64 (total AP, AN, RP, RN, S); totals carry K̄
            regs = self.read_input_registers(self.address, 580, 20)
            if len(regs) != 20:
                raise IOError("short total energy block")
            if not any(regs) and (self._fw_version is None or self._fw_version < CE_LINK_FLAGS_FW):
                # A fresh meter or a lost chip link: 542-547 tell them apart
                # (a live chip reports at least its own temperature).
                probe = self.read_input_registers(
                    self.address, CE_CACHE_PROBE_REG, CE_CACHE_PROBE_COUNT)
                lost = self._meter_link_check(not any(probe))
                self._set_meter_link(lost)
                if lost:
                    return
            names = ["energy_active_import", "energy_active_export",
                     "energy_reactive_import", "energy_reactive_export",
                     "energy_apparent"]
            for i, name in enumerate(names):
                val = self._uint64(regs[i*4], regs[i*4+1], regs[i*4+2], regs[i*4+3])
                self.pub.pub_control(self.device_id, name,
                                     _energy_payload(val, k[3], units))
            self._energy_batch_done("totals")
        except ScanHold:
            raise
        except Exception as e:
            self._batch_result("totals", False)
            self.log.debug("energy poll: %s", e)

        if self._per_phase_energy:
            try:
                # 600-611: per-phase active import A,B,C, each with its own K
                regs = self.read_input_registers(self.address, 600, 12)
                if len(regs) != 12:
                    raise IOError("short phase energy block")
                for i, ph in enumerate(["a", "b", "c"]):
                    val = self._uint64(regs[i*4], regs[i*4+1], regs[i*4+2], regs[i*4+3])
                    self.pub.pub_control(self.device_id, f"energy_active_import_{ph}",
                                         _energy_payload(val, k[i], units))
                self._energy_batch_done("phases")
            except ScanHold:
                raise
            except Exception as e:
                self._batch_result("phases", False)
                self.log.debug("per-phase energy poll: %s", e)

    def _energy_batch_done(self, batch: str) -> None:
        """Retained meta/energy_unit=Wh goes out once per process, right
        after every enabled energy batch has been published converted — never
        at setup or while fail-closed, where a raw value retained by an old
        bridge would still sit under the marker."""
        self._batch_result(batch, True)
        self._energy_converted.add(batch)
        if self._energy_unit_announced:
            return
        need = {"totals", "phases"} if self._per_phase_energy else {"totals"}
        if need <= self._energy_converted:
            self.pub.pub_meta(self.device_id, "energy_unit", "Wh")
            self._energy_unit_announced = True

    def _poll_uptime(self) -> None:
        try:
            r = self.read_input_registers(self.address, 105, 2)
            uptime = (int(r[0]) & 0xFFFF) | ((int(r[1]) & 0xFFFF) << 16)
        except ScanHold:
            raise
        except Exception as e:
            self.log.debug("uptime poll: %s", e)
            return
        # Uptime going backwards = the meter rebooted, possibly into a new
        # firmware: the classic-poll twin of the FMB reboot event. Outside the
        # read's except on purpose — nothing here may be skipped silently.
        if self._uptime_last is not None and uptime < self._uptime_last:
            self.log.info("uptime %d → %d s: device rebooted",
                          self._uptime_last, uptime)
            self.fmb_firmware_invalidate()
        self._uptime_last = uptime
        if self._sys_enabled("uptime_s"):
            self.pub.pub_control(self.device_id, "uptime_s", str(uptime))

    def _poll_diag(self) -> None:
        vdd_on = self._sys_enabled("mcu_vdd")
        temp_on = self._sys_enabled("mcu_temp")
        if not (vdd_on or temp_on):
            return
        try:
            # Same scale as MR-02m / DTV: reg 123 ×0.01 V, reg 124 ×0.1 °C.
            r = self.read_input_registers(self.address, 123, 2)
            if vdd_on:
                self.pub.pub_control(
                    self.device_id, "mcu_vdd", str(round(r[0] * 0.01, 2)))
            if temp_on:
                self.pub.pub_control(
                    self.device_id, "mcu_temp",
                    str(round(self._s16(r[1]) * 0.1, 1)),
                )
        except ScanHold:
            raise
        except Exception:
            pass

    def fmb_firmware_invalidate(self) -> None:
        """A reboot event may follow a reflash — forget the cached version,
        and the CT ratios whose use depends on it."""
        super().fmb_firmware_invalidate()
        self._ct_k_x1000 = None

    def setup(self) -> None:
        self._publish_meta()
        self._read_fw_version()
        # Secondary-energy firmware: read K once here, not per energy cycle.
        if (self._en_ener and self._fw_version is not None
                and self._fw_version < CE_ENERGY_PRIMARY_FW):
            self._read_ct_ratios()

    def poll_io(self) -> None:
        # Honor poll_power_s — continuous scheduler used to hammer FC04×48
        # (~17 Hz), flooding COM2 and flipping meta/error offline/online.
        now = time.monotonic()
        if now - self._t_power < self._poll_power_s:
            return
        self._t_power = now
        self._poll_power()
        DeviceLiveCache.flush_file(self.device_id)

    def poll_slow_if_due(self, now: float) -> None:
        flushed = False
        if now - self._t_uptime >= self._poll_uptime_s:
            self._poll_uptime()
            self._t_uptime = now
            flushed = True
        if now - self._t_energy >= self._poll_energy_s:
            if self._en_ener and not self._meter_link_lost:
                # Check once before the entire counters pass. Even nonzero
                # restored totals cannot certify a live ATM90E32. A scan hold
                # between totals and phases preserves the completed batch.
                fw = self.fmb_firmware_version()
                if fw is None:
                    self._energy_skip("firmware version unknown")
                elif fw >= CE_LINK_FLAGS_FW and self._meter_link_check(True):
                    self._set_meter_link(True)
                else:
                    self._poll_energy()
            self._t_energy = now
            flushed = True
        if now - self._t_diag >= self._poll_diag_s:
            self._poll_diag()
            self._t_diag = now
            flushed = True
        if flushed:
            DeviceLiveCache.flush_file(self.device_id)

