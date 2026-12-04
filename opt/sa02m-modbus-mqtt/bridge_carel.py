# -*- coding: utf-8 -*-
"""Carel AHU poller (`type: carel`) — c.pCOmini / c.pCO (family crst) and uAria.

Why a poller of its own rather than a `type: template` entry:

  * the uAria map is IEEE float32 spread over two big-endian words, and template
    writeback is 16-bit only — a setpoint written one word at a time makes the
    PLC act on a half-updated number (docs/contracts/template-device.md §3);
  * starting the unit is a WRITE PLAN, not a register: the c.pCOmini needs
    Ma18 (coil 130) enabled and a settle before the BMS coil 65 is honoured, the
    uAria needs Gs04 (coil 13) before coil 0 — a template has no way to express
    that, and a bare coil write reads as "the command was accepted" while the
    unit stays off;
  * the plant status is a decoded enum plus eleven alarm bit-packs, not a value.

The register map itself is NOT here: it lives in `sa02m_carel` (installed to
/opt/sa02m-carel, shared with the flasher daemon). Contract:
docs/contracts/carel-ahu.md. Control inventory: `sa02m_carel.controls`.

The uAria local-terminal coil 30 is never written — it is the keypad's own
on/off, and a BMS master toggling it fights the operator standing at the unit.
No action in this module maps to it.
"""
from __future__ import annotations

from bridge_serial import ScanHold

import os
import sys
import threading
import time

import bridge_bus
from bridge_device import DevicePoller
from bridge_mqtt import DeviceLiveCache, MQTTPublisher


def _import_carel():
    """Import the shared Carel package from wherever it is deployed.

    /opt/sa02m-carel is on no service's PYTHONPATH: the bridge runs out of
    /opt/sa02m-modbus-mqtt as root, the flasher out of /opt/sa02m-flasher as its
    own user. Try the installed path first, then the repo layout (tests and a
    dev checkout run from the repo root).
    """
    try:
        from sa02m_carel import carel_ahu, controls  # noqa: F401
        return carel_ahu, controls
    except ImportError:
        pass
    candidates = [os.environ.get("SA02M_CAREL_DIR", "/opt/sa02m-carel")]
    here = os.path.dirname(os.path.abspath(__file__))
    candidates.append(os.path.join(os.path.dirname(here), "sa02m-carel"))
    for path in candidates:
        if path and os.path.isdir(path) and path not in sys.path:
            sys.path.insert(0, path)
    from sa02m_carel import carel_ahu, controls  # re-raise if truly absent
    return carel_ahu, controls


ca, cc = _import_carel()

# One decoded snapshot per poll; a failed read leaves the control untouched
# rather than publishing a fabricated value.
DEFAULT_POLL_S = 2.0
_CRST_RELAYS = {name: reg for reg, name, _ in ca.CRST_NO_DI}
DI_DAMPER = _CRST_RELAYS["Cr_Dmp"]
DI_FAN = _CRST_RELAYS["Cr_Sfan"]
IR_FAN_OUTPUT = next(reg for reg, name, *_ in ca.CRST_AO_IR if name == "Cy_Sfsc")

# The timer that releases an alarm-reset pulse. A module name, not a bare
# `threading.Timer`, so a test substitutes it and no real timer outlives the
# test that armed it.
PulseTimer = threading.Timer

# Writeback-queue name of the release. NOT "alarm_reset": the queue coalesces
# per (device, control), and a press arriving before the worker ran a release
# queued under the same name would replace it — the coil would stay latched.
ALARM_RESET_RELEASE = "alarm_reset.release"


class CarelPoller(DevicePoller):
    """Poll a Carel AHU and publish the controls named in sa02m_carel.controls."""

    def __init__(self, cfg: dict, pub: MQTTPublisher):
        super().__init__(cfg, pub)
        self.family = self._resolve_family(cfg)
        self.pid_gate = threading.Lock()
        self.pid_owns_setpoint = False
        self._poll_s = float(cfg.get("poll_s", DEFAULT_POLL_S))
        self._t_poll = 0.0
        self._version = None  # firmware tuple, decides the UnitStatus table
        ver = str(cfg.get("app_version") or "").strip()
        if ver:
            self._version = _parse_version(ver)
        self._detail = cfg.get("ahu_detail") is True and self.family == cc.FAMILY_CRST
        self._map_conflict = False
        # The alarm-reset pulse in flight: (timer, coil) or None. Read by the
        # worker (press, release) and by stop() on the caller's thread.
        self._pulse_lock = threading.Lock()
        self._pulse_timer = None
        self._pulse_coil = None

    # --- identity -------------------------------------------------------------

    @staticmethod
    def _resolve_family(cfg: dict) -> str:
        fam = str(cfg.get("family") or "").strip().lower()
        if fam in (cc.FAMILY_CRST, cc.FAMILY_UARIA):
            return fam
        sig = str(cfg.get("signature") or "").strip()
        if sig:
            return ca.family_from_signature(sig)
        return cc.FAMILY_CRST

    def _identify(self) -> None:
        """Fill family/version from FC17 when the YAML entry did not say.

        A wrong family reads the wrong map (int16x10 vs float32), so this runs
        once at setup even when the entry named a family — the answer only
        overrides an absent one.
        """
        try:
            payload = self.get_port().report_slave_id(self.address)
        except ScanHold:
            raise
        except Exception as e:  # pragma: no cover - transport specific
            self.log.debug("carel FC17: %s", e)
            return
        if not payload:
            return
        fp = ca.parse_report_slave_id(payload)
        if self._detail:
            self._map_conflict = fp is None or fp.app_id not in ca.CRST_AHU_APPLICATIONS
            if self._map_conflict:
                self.log.warning("FC17 does not identify the configured CRST AHU application")
                return
        if fp is None:
            return
        if not str(self.cfg.get("family") or "").strip():
            self.family = fp.family
        if self._version is None and fp.version != (0, 0, 0, 0):
            self._version = fp.version
        self.log.info("carel identity: %s (%s) v%s",
                      fp.app_id, self.family, fp.version_str())

    # --- setup ----------------------------------------------------------------

    def setup(self) -> None:
        self._identify()
        self._warn_unknown_version()
        model = "uAria" if self.family == cc.FAMILY_UARIA else "c.pCOmini"
        # bus.label: "COM3" on RS-485 (as before), "192.168.1.50:502" on TCP.
        name = self.cfg.get("name") or "Carel %s (%s addr=%d)" % (
            model, self.bus.label, self.address)
        self.publish_device_meta(name, driver="carel")
        for cname, wb_type, units, readonly, _fams in cc.controls_for(self.family, ahu_detail=self._detail):
            self.pub.pub_control_meta(self.device_id, cname, "type", wb_type)
            self.pub.pub_control_meta(
                self.device_id, cname, "readonly", "1" if readonly else "0")
            if units:
                self.pub.pub_control_units(self.device_id, cname, units)
        lo, hi = cc.SETPOINT_RANGE[self.family]
        for cname in ("setpoint", "setpoint_summer"):
            self.pub.pub_control_meta(self.device_id, cname, "min", str(lo))
            self.pub.pub_control_meta(self.device_id, cname, "max", str(hi))
        self._setup_writeback()

    def _warn_unknown_version(self) -> None:
        """TCP c.pCOmini with no firmware version: say which table is assumed.

        FC17 over Carel Ethernet is unverified, and without a version the
        UnitStatus table falls back to v2 — wrong status text and plant state
        for firmware older than 2.02.xx.52. The uAria has one table, so only
        the c.pCOmini is concerned; RS-485 is unchanged.
        """
        if (self.bus.transport in (bridge_bus.TRANSPORT_TCP, bridge_bus.TRANSPORT_RTU_TCP)
                and self.family == cc.FAMILY_CRST and self._version is None):
            self.log.warning("carel over TCP: no firmware version (no FC17 "
                             "answer, no app_version) — status table assumed "
                             "v2; set app_version in the device entry")

    def _setup_writeback(self) -> None:
        for cname in cc.writable_names(self.family):
            self.pub.subscribe_writeback(
                self.device_id, cname, self._make_writeback_cb(cname))

    def fmb_event_ranges(self):
        """No Fast Modbus: a Carel PLC speaks plain Modbus RTU only."""
        return []

    # --- poll -----------------------------------------------------------------

    def poll_io(self) -> None:
        now = time.monotonic()
        if now - self._t_poll < self._poll_s:
            return
        self._t_poll = now
        if self._detail and self._map_conflict:
            self._identify()
            if self._map_conflict:
                self.mark_fail()
                return
        t_read = now
        snap = self._read_snapshot()
        if snap is None:
            return
        for cname, value in self._controls_from_snapshot(snap).items():
            if value is None:
                # Sensor absent / read failed: an error flag, never a made-up 0.
                self.pub.pub_error(self.device_id, cname, "r")
                continue
            self._wb_publish_poll(cname, value, t_read)
            self.pub.pub_error(self.device_id, cname, "")
        DeviceLiveCache.flush_file(self.device_id)

    def _read_snapshot(self) -> dict | None:
        try:
            if self.family == cc.FAMILY_UARIA:
                return self._read_uaria()
            return self._read_crst()
        except ScanHold:
            raise
        except Exception as e:
            self.log_poll_fail("carel poll", e)
            return None

    def _read_crst(self) -> dict:
        out: dict = {"family": cc.FAMILY_CRST}
        a = self.address
        ir = self.read_input_registers(a, ca.IR_OAT, 4)          # IR1..4
        out["oat_raw"] = int(ir[0])
        out["oat"] = ca.int16_x10_to_phys(ir[0])
        out["sat"] = ca.int16_x10_to_phys(ir[1])
        out["rmt_raw"] = int(ir[2])
        out["rmt"] = ca.int16_x10_to_phys(ir[2])
        out["rwt"] = ca.int16_x10_to_phys(ir[3])
        out["valve"] = float(_s16(self.read_input_registers(a, ca.IR_HEAT_VALVE, 1)[0]))
        if self._detail:
            raw = self._optional_block(self.get_port().read_input_registers, ca.IR_DISP_SP, 1)
            out["disp_sp"] = (ca.int16_x10_to_phys(raw[ca.IR_DISP_SP])
                              if ca.IR_DISP_SP in raw else None)
        else:
            out["disp_sp"] = ca.int16_x10_to_phys(self.read_input_registers(a, ca.IR_DISP_SP, 1)[0])
        out["unit"] = int(self.read_input_registers(a, ca.IR_UNIT_STATUS, 1)[0])
        words = self._read_alarm_packs(a)
        out["alarms"] = ca.decode_alarm_packs(words)
        hr = self.read_holding_registers(a, ca.HR_SYS_MODE, 6)   # HR49..54
        out["mode"] = int(hr[0])
        out["sp_w"] = ca.int16_x10_to_phys(hr[2])
        out["sp_s"] = ca.int16_x10_to_phys(hr[3])
        out["fan_sa"] = ca.int16_x10_to_phys(hr[4])
        out["fan_ea"] = ca.int16_x10_to_phys(hr[5])
        coils = self.read_coils(a, ca.COIL_BMS_OFF_ON, 3)        # 65..67
        out["bms_run"] = bool(coils[0])
        out["season_summer"] = bool(coils[2])
        ma = self.read_coils(a, ca.COIL_MA17, 4)                 # 129..132
        out["ma18"] = bool(ma[1])
        if self._detail:
            di = self._optional_block(self.get_port().read_discrete_inputs, ca.DI_KEYBOARD, 2)
            out["keyboard_on"] = bool(di[ca.DI_KEYBOARD]) if ca.DI_KEYBOARD in di else None
            out["sys_on"] = bool(di[ca.DI_SYS_ON]) if ca.DI_SYS_ON in di else None
        else:
            di = self.read_discrete_inputs(a, ca.DI_KEYBOARD, 2)
            out["keyboard_on"], out["sys_on"] = bool(di[0]), bool(di[1])
        out["pump"] = bool(self.read_discrete_inputs(a, ca.DI_PUMP, 1)[0])
        if self._detail:
            port = self.get_port()
            relays = self._optional_block(port.read_discrete_inputs, DI_DAMPER, 2)
            speed = self._optional_block(port.read_input_registers, IR_FAN_OUTPUT, 1)
            detail = {
                "damper_cmd": _int_str(relays.get(DI_DAMPER)),
                "supply_fan_cmd": _int_str(relays.get(DI_FAN)),
                "supply_fan_pct": _int_str(speed.get(IR_FAN_OUTPUT)),
                "keyboard_on": _int_str(out["keyboard_on"]),
                "system_on": _int_str(out["sys_on"]),
                "active_setpoint": _num(out["disp_sp"]),
            }
            detail.update({f"alarm_word_{r}": _int_str(words.get(r)) for r in ca.IR_ALARM_PACKS})
            detail.update({f"di_word_{r}": _int_str(words.get(r)) for r in ca.IR_DISTAT_PACKS})
            out["detail"] = detail
            out["alarms_complete"] = all(r in words for r in ca.IR_ALARM_PACKS)
        return out

    def _optional_block(self, read, start, count):
        # An unavailable diagnostic register does not make the mandatory bank offline.
        try:
            values = read(self.address, start, count)
        except ScanHold:
            raise
        except (OSError, ValueError) as exc:
            self.log.debug("Carel optional block %d+%d: %s", start, count, exc)
            return {}
        return dict(enumerate(values, start))

    def _read_alarm_packs(self, addr: int) -> dict:
        """IR301..317 in one read where the PLC allows it, else the 301..310 run.

        The bench c.pCOmini answers the 17-register read; an older application
        rejects it because 311..315 are a different block. Falling back keeps the
        first ten packs rather than losing the alarm state entirely.
        """
        try:
            regs = self.read_input_registers(addr, 301, 17)
            return dict(enumerate(regs, 301))
        except ScanHold:
            raise
        except Exception:
            if not self._detail:
                return dict(enumerate(self.read_input_registers(addr, 301, 10), 301))
            words = {}
            read = self.get_port().read_input_registers
            for start, count in ((301, 10), (311, 5), (316, 1), (317, 1)):
                words.update(self._optional_block(read, start, count))
            return words

    def _read_uaria(self) -> dict:
        out: dict = {"family": cc.FAMILY_UARIA}
        a = self.address
        ir = self.read_input_registers(a, 0, 36)
        out["oat_raw"] = ca.be_float32(ir[0], ir[1])
        out["oat"] = out["oat_raw"]
        out["sat"] = ca.be_float32(ir[2], ir[3])
        out["rwt"] = ca.be_float32(ir[4], ir[5])
        out["valve"] = ca.be_float32(ir[18], ir[19])
        out["unit"] = int(ir[ca.IR_UARIA_STATUS])
        out["fan_pct"] = ca.be_float32(ir[33], ir[34])
        hr = self.read_holding_registers(a, ca.HR_UARIA_SP, 5)   # HR30..34
        out["sp_w"] = ca.be_float32(hr[0], hr[1])
        out["sp_s"] = ca.be_float32(hr[2], hr[3])
        out["season_code"] = int(hr[4])
        fan = self.read_holding_registers(a, ca.HR_UARIA_FAN_MIN, 3)  # 195..197
        # USINT: only the low byte is the step (the window masks it the same way).
        out["fan_step"] = int(fan[2]) & 0xFF
        out["uaria_run"] = bool(self.read_coils(a, ca.COIL_UARIA_NET_ON_OFF, 1)[0])
        out["gs04"] = bool(self.read_coils(a, ca.COIL_UARIA_NET_ENABLE, 1)[0])
        # NO3 «Нагрев/охлаждение». 0 нагрев, 1 охлаждение. Not a new address.
        out["heat_cool"] = bool(self.read_coils(a, ca.COIL_UARIA_HEAT_COOL, 1)[0])
        di = self.read_discrete_inputs(a, 0, 86)
        out["pump"] = bool(di[ca.DI_UARIA_PUMP])
        out["crit"] = bool(di[ca.DI_UARIA_CRIT])
        alarm_di = self.read_discrete_inputs(a, 101, 57)
        active = [101 + i for i, bit in enumerate(alarm_di) if bit]
        out["alarms"] = ca.decode_uaria_alarm_dis(active)
        return out

    # --- snapshot -> controls -------------------------------------------------

    def _controls_from_snapshot(self, snap: dict) -> dict:
        # `alarm_reset` is deliberately absent: a pushbutton has no state, so
        # the poll neither publishes a value for it nor flags it `r`.
        alarms = snap.get("alarms") or []
        state = ca.plant_run_state(snap, self.family, version=self._version)
        running = bool(snap.get("uaria_run") if self.family == cc.FAMILY_UARIA
                       else snap.get("bms_run"))
        out = {
            "unit_on": "1" if running else "0",
            "unit_status": _int_str(snap.get("unit")),
            "unit_status_text": self._status_text(snap.get("unit")),
            "plant_state": state,
            "supply_temp": _num(snap.get("sat")),
            "return_water_temp": _num(snap.get("rwt")),
            "outdoor_temp": self._outdoor_temp(snap),
            "heat_valve": _num(snap.get("valve")),
            "setpoint": _num(snap.get("sp_w")),
            "setpoint_summer": _num(snap.get("sp_s")),
            # Same words on both families: 0 зима, 1 лето. c.pCO coil 67,
            # uAria coil 17 (0 нагрев / 1 охлаждение). Not a write.
            "season": self._season_payload(snap),
            "pump": "1" if snap.get("pump") else "0",
            "alarm": "1" if alarms else "0",
            "alarm_count": str(len(alarms)),
            "alarm_text": ",".join(str(a.get("code") or "") for a in alarms),
        }
        if self.family == cc.FAMILY_UARIA:
            out["net_enable"] = "1" if snap.get("gs04") else "0"
            out["fan_step"] = _int_str(snap.get("fan_step"))
        else:
            out["net_enable"] = "1" if snap.get("ma18") else "0"
            out["sys_mode"] = _int_str(snap.get("mode"))
            out["fan_supply"] = _num(snap.get("fan_sa"))
            out["fan_exhaust"] = _num(snap.get("fan_ea"))
            out["room_temp"] = self._room_temp(snap)
            out.update(snap.get("detail", {}))
            if snap.get("alarms_complete") is False:
                out["alarm_count"] = out["alarm_text"] = None
                if not alarms:
                    out["alarm"] = None
        return out

    def _season_payload(self, snap: dict) -> str:
        if self.family == cc.FAMILY_UARIA:
            return "1" if snap.get("heat_cool") else "0"
        return "1" if snap.get("season_summer") else "0"

    @staticmethod
    def _room_temp(snap: dict):
        """Room air — an optional probe (ca.OPTIONAL_PROBES owns the reasoning)."""
        if ca.probe_is_unfitted("rmt", snap.get("rmt_raw")):
            return None
        return _num(snap.get("rmt"))

    @staticmethod
    def _outdoor_temp(snap: dict):
        """Outdoor air — the same optional probe rule as the room.

        This one shipped wrong: the room reading was withheld on an exact zero
        while the outdoor reading beside it, from an identically unfitted input,
        was published as a measurement. Both come from inputs the PLC does not
        alarm when they are absent, so both are judged the same way now.
        """
        if ca.probe_is_unfitted("oat", snap.get("oat_raw")):
            return None
        return _num(snap.get("oat"))

    def _status_text(self, code) -> str:
        """The status word for THIS family and firmware.

        The two families number their statuses differently: uAria has its own
        five-entry table, while the c.pCOmini has two (the table changed with
        application 2.02.xx.52). Reading a uAria code out of the c.pCOmini table
        produced «Выключено по сети BMS» for a controller that says «Выключено
        по сети» — bench 1.135, 2026-09-03.
        """
        if code is None:
            return ""
        if self.family == cc.FAMILY_UARIA:
            return ca.uaria_unit_status_label(int(code))
        v1, v2 = ca.unit_status_labels(int(code))
        return v2 if ca.unit_status_use_v2(self._version) else v1

    # --- writeback ------------------------------------------------------------

    def _make_writeback_cb(self, name: str):
        def cb(client, userdata, msg):
            if msg.retain:
                # A retained /on must not re-fire a start command on restart.
                return
            try:
                payload = msg.payload.decode().strip()
            except UnicodeDecodeError:
                return
            self._wb_submit(name, lambda: self._writeback(name, payload))
        return cb

    def _writeback(self, name: str, payload: str) -> None:
        if name == "alarm_reset" and not _is_press(payload):
            # A button release asks for nothing, so an offline device has
            # nothing to refuse: no `w` flag for it.
            return
        if self._wb_offline_skip(name):
            return
        try:
            if self._detail:
                self._identify()
                if self._map_conflict:
                    raise ValueError("FC17 conflicts with the CRST AHU register map")
            handler = getattr(self, "_wb_" + name, None)
            if handler is None:
                self.log.warning("carel writeback: no handler for %s", name)
                return
            if name == "setpoint":
                with self.pid_gate:
                    if self.pid_owns_setpoint:
                        raise ValueError("Уставка занята опытом автонастройки ПИД")
                    handler(payload)
            else:
                handler(payload)
        except Exception as e:
            # The payload belongs in the refusal line too: «the fan did not
            # move and we do not know why» is as unresolvable as the opposite.
            self.log.warning("carel writeback %s %s: %s",
                             name, _audit_payload(payload), _audit_text(e))
            self.pub.pub_error(self.device_id, name, "w")

    def _wb_audit(self, name: str, requested: str, applied, target: str) -> None:
        """One journal line per ACCEPTED write: what was asked, what was
        written after the clamp, and where.

        Why this exists: until 1.0.6.50 a Carel write left no trace at all,
        and on a line running frame loss «the fan moved and we do not know
        why» could not be told from «it did not». It covers every Carel write
        handler, not only the fan — `unit_on` starts an air handler.

        `applied` is printed only when it differs from what was requested,
        i.e. exactly when the clamp changed the command. One line per write,
        none per poll: the producer is a human tapping an app.
        """
        shown = _audit_payload(requested)
        if applied is None or _same_value(requested, applied):
            self.log.info("writeback %s: requested %s -> %s", name, shown, target)
        else:
            self.log.info("writeback %s: requested %s, applied %s -> %s",
                          name, shown, applied, target)

    def _wb_unit_on(self, payload: str) -> None:
        on = payload not in ("0", "false", "False", "")
        if self.family == cc.FAMILY_UARIA:
            gs04 = self.read_coils(self.address, ca.COIL_UARIA_NET_ENABLE, 1)[0]
            writes, err = ca.uaria_start_writes(net_enable=int(gs04), on=on)
        else:
            writes, err = ca.start_write_plan(
                mam18=None, sys_mode_target=None, bms_on=on)
        if err:
            self.log.warning("carel start plan refused: %s", err)
            self.pub.pub_error(self.device_id, "unit_on", "w")
            return
        self._apply_plan(writes)
        self._wb_audit("unit_on", payload, "1" if on else "0",
                       _write_targets(writes))
        self._wb_done("unit_on", "1" if on else "0")

    def _apply_plan(self, writes) -> None:
        """Run a write plan in order, honouring the Ma18 settle.

        The c.pCOmini latches Ma18 asynchronously: coil 65 written immediately
        after coil 130 is evaluated against the old permission and the unit
        stays off while the command reads as accepted. The uAria plan (Gs04,
        then coil 0) has no settle — contract §4, as the window runs it.
        """
        for w in writes:
            if w.kind == ca.KIND_COIL:
                self._wb_write_retry(
                    lambda w=w: self.get_port().write_coil(
                        self.address, w.address, bool(w.value)))
                if w.address == ca.COIL_MA18 and w.value:
                    time.sleep(ca.START_MA18_SETTLE_S)
            else:
                self._wb_write_retry(
                    lambda w=w: self.write_register(
                        self.address, w.address, int(w.value) & 0xFFFF))

    def _write_setpoint(self, name: str, payload: str, crst_reg: int,
                        uaria_reg: int) -> None:
        lo, hi = cc.SETPOINT_RANGE[self.family]
        value = max(lo, min(hi, float(payload)))
        if self.family == cc.FAMILY_UARIA:
            words = ca.float32_to_be_words(value)
            self._wb_write_retry(
                lambda: self.get_port().write_registers(self.address, uaria_reg, words))
        else:
            raw = ca.phys_to_raw_x10(value, lo, hi)
            self._wb_write_retry(
                lambda: self.write_register(self.address, crst_reg, raw))
        reg = uaria_reg if self.family == cc.FAMILY_UARIA else crst_reg
        self._wb_audit(name, payload, _num(value), "register %d" % reg)
        self._wb_done(name, _num(value))

    def _wb_setpoint(self, payload: str) -> None:
        self._write_setpoint("setpoint", payload, ca.HR_SP_WINTER, ca.HR_UARIA_SP)

    def _wb_setpoint_summer(self, payload: str) -> None:
        self._write_setpoint("setpoint_summer", payload,
                             ca.HR_SP_SUMMER, ca.HR_UARIA_SP_SUMMER)

    def _wb_net_enable(self, payload: str) -> None:
        on = payload not in ("0", "false", "False", "")
        w = ca.net_enable_write(self.family, on)
        self._wb_write_retry(
            lambda: self.get_port().write_coil(self.address, w.address, bool(w.value)))
        self._wb_audit("net_enable", payload, "1" if on else "0",
                       "coil %d" % w.address)
        self._wb_done("net_enable", "1" if on else "0")

    def _wb_sys_mode(self, payload: str) -> None:
        mode = ca.clamp_sys_mode(int(float(payload)))
        self._wb_write_retry(
            lambda: self.write_register(self.address, ca.HR_SYS_MODE, mode))
        self._wb_audit("sys_mode", payload, mode,
                       "register %d" % ca.HR_SYS_MODE)
        self._wb_done("sys_mode", str(mode))

    def _wb_fan(self, name: str, payload: str, reg: int) -> None:
        value = max(ca.FAN_PCT_MIN, min(ca.FAN_PCT_MAX, float(payload)))
        raw = ca.phys_to_raw_x10(value, ca.FAN_PCT_MIN, ca.FAN_PCT_MAX)
        self._wb_write_retry(lambda: self.write_register(self.address, reg, raw))
        self._wb_audit(name, payload, _num(value), "register %d" % reg)
        self._wb_done(name, _num(value))

    def _wb_fan_supply(self, payload: str) -> None:
        self._wb_fan("fan_supply", payload, ca.HR_FAN_SUPPLY)

    def _wb_fan_exhaust(self, payload: str) -> None:
        self._wb_fan("fan_exhaust", payload, ca.HR_FAN_EXHAUST)

    def _wb_fan_step(self, payload: str) -> None:
        step = max(ca.UARIA_FAN_STEP_MIN,
                   min(ca.UARIA_FAN_STEP_MAX, int(float(payload))))
        self._wb_write_retry(
            lambda: self.write_register(self.address, ca.HR_UARIA_FAN_SP, step))
        self._wb_audit("fan_step", payload, step,
                       "register %d" % ca.HR_UARIA_FAN_SP)
        self._wb_done("fan_step", str(step))

    # --- alarm reset (pushbutton) --------------------------------------------

    def _wb_alarm_reset(self, payload: str) -> None:
        """A press pulses the family's reset coil: 1 now, 0 after the pulse.

        `_writeback` hands this only a press (`_is_press`); the release a
        button client may publish never gets here. The 0 is NOT written by
        sleeping here: this runs on the port's writeback worker, and holding
        it for the pulse would stall every other write on a line several
        devices share. A timer re-submits the release through the same
        queue, so the port is not held between the two writes. A press during
        a pulse is not a second pulse.
        """
        coil = ca.alarm_reset_coil(self.family)
        with self._pulse_lock:
            if self._pulse_timer is not None:
                self.log.info("writeback alarm_reset: pulse on coil %d in "
                              "progress, press ignored", coil)
                return
            # Armed BEFORE the write: a write that failed on our side may
            # still have latched the coil, and the release must follow anyway.
            timer = PulseTimer(ca.ALARM_RESET_PULSE_S,
                               self._alarm_reset_due, args=(coil,))
            timer.daemon = True
            self._pulse_timer, self._pulse_coil = timer, coil
        timer.start()
        self._wb_write_retry(
            lambda: self.get_port().write_coil(self.address, coil, True))
        self._wb_audit("alarm_reset", payload, None,
                       "coil %d (pulse %g s)" % (coil, ca.ALARM_RESET_PULSE_S))
        # No echo (a pushbutton has no value); clear a previous refusal.
        self.pub.pub_error(self.device_id, "alarm_reset", "")

    def _alarm_reset_due(self, coil: int) -> None:
        """Timer thread: queue the release; the worker does the bus write."""
        self._wb_submit(ALARM_RESET_RELEASE,
                        lambda: self._alarm_reset_release(coil))

    def _alarm_reset_release(self, coil: int) -> None:
        """Write the reset coil back to 0.

        Not routed through `_writeback`, so the offline skip does not apply:
        a line that dropped mid-pulse must still get the 0 when it answers,
        or the coil stays latched.
        """
        try:
            self._wb_write_retry(
                lambda: self.get_port().write_coil(self.address, coil, False))
        except Exception as e:
            self.log.warning("carel alarm_reset: release of coil %d failed: %s",
                             coil, _audit_text(e))
            self.pub.pub_error(self.device_id, "alarm_reset", "w")
        else:
            self.log.info("writeback alarm_reset: released coil %d", coil)
        finally:
            with self._pulse_lock:
                self._pulse_timer = self._pulse_coil = None

    def stop(self) -> None:
        """Cancel a pending release timer and queue the release now.

        Best effort: nothing waits for the queue on exit, so on a fast
        shutdown (or a crash) the 0 may never reach the bus and the coil stays
        at 1 — contract carel-ahu.md §4 names that residual. Queuing it beats
        dropping it; releasing early only shortens the last pulse.
        """
        super().stop()
        with self._pulse_lock:
            timer, coil = self._pulse_timer, self._pulse_coil
        if timer is None:
            return
        timer.cancel()
        self._alarm_reset_due(coil)


# --- small helpers -----------------------------------------------------------

AUDIT_PAYLOAD_MAX = 32
AUDIT_REASON_MAX = 120


def _audit_clip(value, limit: int) -> str:
    r"""`repr`, truncated to `limit` characters of the original.

    The MQTT payload is attacker-influenced on the LAN (1883 is
    loopback-only and 1884 needs auth, but it is still untrusted data
    reaching a log sink): `repr` turns a newline into the two characters
    `\n`, so it cannot forge a second journal line, and the truncation stops
    a long payload flooding the journal. One line, bounded, always.
    """
    text = str(value)
    if len(text) > limit:
        text = text[:limit] + "…"
    return repr(text)


def _audit_payload(payload) -> str:
    """The MQTT payload as it goes into a journal line."""
    return _audit_clip(payload, AUDIT_PAYLOAD_MAX)


def _audit_text(reason) -> str:
    """A driver's error message as it goes into a journal line.

    Clipped by the same rule and for the same reason: the message a
    conversion or a bus error raises can quote the payload verbatim, so
    escaping our own field alone would not make the LINE newline-free.
    Longer limit because an error message is the thing being read.
    """
    return _audit_clip(reason, AUDIT_REASON_MAX)


def _is_press(payload) -> bool:
    """A pushbutton press: "1" or "true". Anything else is a release."""
    return payload in ("1", "true")


def _same_value(requested, applied) -> bool:
    """True when the clamp changed nothing.

    Compared NUMERICALLY where both sides are numbers: a percent write of
    `"75"` is applied as `75.0`, and a string comparison would report every
    such write as clamped — «applied» would then mean nothing on the one
    line that exists to say what the clamp did.
    """
    try:
        return float(str(requested).strip()) == float(str(applied).strip())
    except (TypeError, ValueError):
        return str(applied) == str(requested).strip()


def _write_targets(writes) -> str:
    """`coil 130+coil 65` — the registers/coils a write plan touched."""
    parts = []
    for w in writes:
        kind = "coil" if w.kind == ca.KIND_COIL else "register"
        parts.append("%s %d" % (kind, w.address))
    return "+".join(parts) if parts else "nothing"


def _s16(raw: int) -> int:
    v = int(raw) & 0xFFFF
    return v - 0x10000 if v >= 0x8000 else v


def _num(value) -> str | None:
    if value is None:
        return None
    return str(round(float(value), 2))


def _int_str(value) -> str | None:
    if value is None:
        return None
    return str(int(value))


def _parse_version(text: str):
    parts = str(text).replace("-", ".").split(".")
    nums = []
    for p in parts:
        try:
            nums.append(int(p))
        except ValueError:
            return None
    while len(nums) < 4:
        nums.append(0)
    return tuple(nums[:4])
