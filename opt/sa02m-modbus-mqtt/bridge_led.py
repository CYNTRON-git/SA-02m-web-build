# -*- coding: utf-8 -*-
"""LED strip poller (`type: led`) — MR-02m RGBW_WS2812 (type 120, MB2WS base 400).

Why a poller of its own rather than a `type: template` entry:

  * every settings register 400..419 is LOCK-GATED. A write has to be bracketed
    by an unlock of register 410 → dependency-ordered writes → re-lock (the key
    and the order are the map's, `rgbw_lock_bracket_writes`), and a template
    emits a bare FC06.
    PlayCtrl 416 is inside that block, so an unbracketed "off" is REFUSED by the
    device while the ack reads normal: the strip keeps playing and MQTT reports
    it off. That fail-open is the whole reason `power` is not a template row;
  * the marquee text is a 64-register cp1251 block write, not a value;
  * `color` is three registers (PWM R/G/B permille) presented as one control,
    written in ONE FC16 so a half-applied colour never reaches the LEDs.

The register map is NOT here: it lives in `sa02m_led` (installed to /opt/sa02m-led,
shared with the flasher daemon). Control inventory: `sa02m_led.controls`.
Contract: docs/contracts/led-mb2ws.md. Topics: docs/MQTT_TOPICS.md.

MIXED BAUD ON ONE LINE IS NOT SUPPORTED — deliberately. The strip leaves the
factory at 115200 while the Carel units on the same bench line sit at 19200.
The bridge pools serial handles by `port:baud` (bridge_serial.get_port) and runs
one PortCycleScheduler per key, and ModbusSerial opens the tty with
`exclusive=True`; two keys on one physical port therefore mean a second
`serial.Serial` open on a locked device, not a shared line. There is no
per-transaction baud arbitration and adding one would re-open and re-configure
the tty around every frame, slowing every other device on that line. So: put the
strip on its own COM port, or change the strip's baud to the line's. The entry
module logs the conflict by name at composition
(`modbus_mqtt_bridge.mixed_baud_port_conflicts`) instead of failing silently.

The type-120 product map and event producers are verified against the firmware
source (svc_mb_mr02_rgbw.c and svc_rgbw_fmb.c). Optional diagnostics never
take the device offline when a bank is unavailable.
"""
from __future__ import annotations

from bridge_serial import FMB_EVT_INPUT, ScanHold

import os
import re
import sys
import threading
import time

from bridge_device import DevicePoller
from bridge_mqtt import DeviceLiveCache, MQTTPublisher


def _import_led():
    """Import the shared LED package from wherever it is deployed.

    /opt/sa02m-led is on no service's PYTHONPATH: the bridge runs out of
    /opt/sa02m-modbus-mqtt as root, the flasher out of /opt/sa02m-flasher as its
    own user. Try the installed path first, then the repo layout (tests and a
    dev checkout run from the repo root).
    """
    try:
        from sa02m_led import led_mb2ws, controls  # noqa: F401
        return led_mb2ws, controls
    except ImportError:
        pass
    candidates = [os.environ.get("SA02M_LED_DIR", "/opt/sa02m-led")]
    here = os.path.dirname(os.path.abspath(__file__))
    candidates.append(os.path.join(os.path.dirname(here), "sa02m-led"))
    for path in candidates:
        if path and os.path.isdir(path) and path not in sys.path:
            sys.path.insert(0, path)
    from sa02m_led import led_mb2ws, controls  # re-raise if truly absent
    return led_mb2ws, controls


lm, lc = _import_led()
try:
    from sa02m_led import audio_sidechannel as audio_peer
except ImportError:
    audio_peer = None  # partial/older LED package: ordinary LED remains available

DEFAULT_POLL_S = 2.0
# The marquee window is 64 registers (a ~133-byte reply). It is volatile on the
# device and changes only when something writes it, so it rides a slow cadence
# instead of the 2 s loop — the read-back exists to tell the truth after a power
# cycle wiped it, not to track a value that moves on its own.
DEFAULT_TEXT_POLL_S = 30.0

# The ONLY multi-register writes this poller may issue: {start: length}.
# An executor guard independent of the control table, because the address that
# must never be written is one the map itself refuses to name — the pre-1.0.2.2
# marquee base sat below the safe-state PWM block and a text write drove those
# outputs to 100 %. A block write that drifts down to it is refused here even if
# a future control table asks for it.
_LEGAL_BLOCK_WRITES = {
    lm.MB2WS_TEXT_BASE: lm.MB2WS_TEXT_REG_COUNT,
    lm.RGBW_PWM_HOLDING_BASE: 3,          # the R/G/B triple of `color`
}

_TRUE_WORDS = ("1", "true", "on", "yes")
_FALSE_WORDS = ("0", "false", "off", "no")

# Service operations bypass MQTT; only the audio UID may queue them on the
# opt-in Unix peer. FxAux readback remains readonly for ordinary subscribers.
STREAM_CONTROLS = ("music_level", "music_color")
FX_AUX_CONTROL = "fx_aux"
_AUDIO_COMMANDS = frozenset(STREAM_CONTROLS + (FX_AUX_CONTROL, "session_begin"))
_FX_AUX_WORD_RE = re.compile(r"^[0-9]{1,5}\Z")
# `music_level` payload: the percent field FX 43 / FX 75 read from the low byte.
MUSIC_LEVEL_MAX = 100


class LedPoller(DevicePoller):
    """Poll an LED strip and publish the controls named in sa02m_led.controls,
    plus the optionally provisioned private audio peer. The fx_aux state
    stays read-only on the broker."""

    def __init__(self, cfg: dict, pub: MQTTPublisher):
        super().__init__(cfg, pub)
        self._poll_s = float(cfg.get("poll_s", DEFAULT_POLL_S))
        self._poll_text_s = float(cfg.get("poll_text_s", DEFAULT_TEXT_POLL_S))
        self._t_poll = 0.0
        self._t_text = 0.0
        self._event_fw = None
        self._diagnostic_fw = None
        self._event_epoch = 0
        self._input_updates = {}
        self._yaml_applied = False
        self._yaml_attempts = 0
        self._names = set(lc.control_names())
        # What `music_level` composes 455 against: the running FX (from the
        # poll, or from our own FX write) and the last 455 the device held.
        # None = not known yet; the stream write then reads it first.
        # Shared by the poll thread and the port's writeback worker: every
        # compare-and-assign / assign-and-bump of these four, and the pair read
        # a stream frame packs from, goes under _live_lock (a compare landing
        # between a write's assign and its bump would reinstate the old
        # value). Never held across a bus transaction.
        self._live_lock = threading.Lock()
        self._fx_id = None
        self._fx_writes = 0      # bumped by every FX write of ours
        self._fx_aux = None
        self._aux_writes = 0     # bumped by every 455 write of ours (stream or raw)
        self._audio_receiver = None
        self._audio_epoch = 0
        self._audio_effect = None

    # --- setup ----------------------------------------------------------------

    def _serial_enabled(self) -> bool:
        for entry in (self.cfg.get("channels") or {}).get("sys") or []:
            if isinstance(entry, dict) and entry.get("key") == "serial":
                return entry.get("enabled") is not False
        return True

    def setup(self) -> None:
        name = self.cfg.get("name") or "LED (%s addr=%d)" % (
            self.port_path.replace("/dev/", ""), self.address)
        self.publish_device_meta(name, driver="led")
        if self._serial_enabled():
            self.pub.pub_control_meta(self.device_id, "serial", "type", "text")
            self.pub.pub_control_meta(self.device_id, "serial", "readonly", "1")
            self.pub.pub_control_meta(self.device_id, "serial", "title", "Серийный номер")
        for cname, wb_type, units, readonly, _reg in lc.CONTROLS:
            self.pub.pub_control_meta(self.device_id, cname, "type", wb_type)
            self.pub.pub_control_meta(
                self.device_id, cname, "readonly", "1" if readonly else "0")
            if units:
                self.pub.pub_control_units(self.device_id, cname, units)
        for cname, (lo, hi) in lc.RANGE_LIMITS.items():
            self.pub.pub_control_meta(self.device_id, cname, "min", str(lo))
            self.pub.pub_control_meta(self.device_id, cname, "max", str(hi))
        self.pub.pub_control_meta(
            self.device_id, "text", "max", str(lc.TEXT_MAX_CHARS))
        for cname in lc.writable_names():
            self.pub.subscribe_writeback(
                self.device_id, cname, self._make_writeback_cb(cname))
        self.pub.pub_control_meta(self.device_id, FX_AUX_CONTROL, "type", "value")
        self.pub.pub_control_meta(self.device_id, FX_AUX_CONTROL, "readonly", "1")
        if self._audio_receiver is None and audio_peer is not None:
            self._audio_receiver = audio_peer.open_receiver(
                self.device_id, self._audio_ready, self._queue_audio,
            )

    def stop(self) -> None:
        super().stop()
        if self._audio_receiver is not None:
            self._audio_receiver.close()
            self._audio_receiver = None

    def _audio_ready(self) -> bool:
        with self._live_lock:
            return bool(self._online is True and self._fx_id is not None
                        and self._fx_aux is not None and not self._stop.is_set())

    def _queue_audio(self, name: str, payload: str, deadline: float) -> bool:
        if audio_peer is None or not self._audio_ready() or not audio_peer.payload_ok(name, payload):
            return False
        with self._live_lock:
            if name in (audio_peer.BEGIN, FX_AUX_CONTROL):
                # Supersede any frames still queued for the preceding plan.
                self._audio_epoch += 1
                self._audio_effect = None
            epoch = self._audio_epoch

        def apply() -> None:
            if not self._audio_ready() or time.monotonic() >= deadline:
                return
            with self._live_lock:
                if epoch != self._audio_epoch:
                    return
                active, fx_id = self._audio_effect, self._fx_id
            if name == audio_peer.BEGIN:
                power, effect = payload.split(":")
                try:
                    if power == "1":
                        self._wb_power("1")
                    self._wb_effect(effect)
                except (ValueError, OSError) as exc:
                    self.log.warning("private audio start was not verified: %s", exc)
                    return
                with self._live_lock:
                    if epoch == self._audio_epoch:
                        self._audio_effect = int(effect)
                return
            if name in STREAM_CONTROLS:
                # The start plan and frame execute in the same port queue.
                # A dropped/expired start or another change of effect must
                # not let this frame write the previous effect's layout.
                legal = (0,) if name == "music_color" else (43, 75)
                if active not in legal or fx_id != active:
                    return
            self._writeback(name, payload)

        self._wb_submit(name, apply)
        return True

    def fmb_firmware_version(self):
        # A configured address may now hold a different device. Read identity
        # on each configuration attempt, before sending any 0x18.
        self._event_fw = None
        if self._read_optional("input", 0, 1) != [lm.RGBW_WS2812_TYPE_CODE]:
            return None
        sig = self._read_optional("holding", 290, 12)
        if not sig or len(sig) != 12 or any(not 0 <= word <= 127 for word in sig):
            return None
        signature = bytes(sig).rstrip(b'\0 ').decode('ascii')
        if lm.normalize_sig(signature) not in lm.LED_SIGNATURE_ALIASES or self._read_optional("holding", 122, 1) != [1]:
            return None
        self._event_fw = lm.rgbw_version_words(self._read_optional("holding", 320, 4))
        self._diagnostic_fw = self._event_fw
        return self._event_fw

    def fmb_event_ranges(self):
        if self._event_fw is None or self._event_fw < lm.RGBW_FMB_WB_MIN_FW:
            return []
        return [(FMB_EVT_INPUT, lm.RGBW_DI_INPUT_BASE, lm.RGBW_DI_COUNT),
                (FMB_EVT_INPUT, lm.RGBW_IREG_OCP_BASE, lm.RGBW_PWM_CHANNELS),
                (FMB_EVT_INPUT, lm.RGBW_IREG_NTC, 1)]

    def fmb_firmware_invalidate(self):
        self._event_fw = None
        self._diagnostic_fw = None
        with self._live_lock:
            self._event_epoch += 1

    def fmb_query_context(self):
        return self._event_epoch

    def fmb_dispatch(self, evt_type, reg, val):
        self.fmb_dispatch_observed(evt_type, reg, val, query_started_at=time.monotonic(),
                                   context=self.fmb_query_context())

    def fmb_dispatch_observed(self, evt_type, reg, val, *, query_started_at, context):
        name = lc.EVENT_INPUTS.get(reg)
        if name is None or evt_type != FMB_EVT_INPUT or not self.fmb_covers_io():
            return
        values = {}
        if reg == lm.RGBW_IREG_NTC:
            has_source = self._event_fw is not None and self._event_fw >= lm.RGBW_TEMP_SOURCE_MIN_FW
            if has_source:
                # The event carries no source. Read it together with IR131:
                # a queued event can outlive a sensor change or loss.
                query_started_at = time.monotonic()
                source, val = lm.rgbw_source_sample(lambda reg, count: self._read_optional('input', reg, count))
            else:
                source = None
            degrees, label = lm.rgbw_board_temperature(val, source, source_supported=has_source, event=True)
            values = {"temperature": str(degrees) if degrees is not None else None, "temperature_source": label}
        else:
            values[name] = lc.input_flag_value(val)
        with self._live_lock:
            if self._event_epoch == context and self.fmb_covers_io():
                for control, value in values.items():
                    self._publish_input(control, value, query_started_at)

    # --- poll -----------------------------------------------------------------

    def poll_io(self) -> None:
        now = time.monotonic()
        if now - self._t_poll < self._poll_s:
            return
        self._t_poll = now
        t_read = now
        fx_writes = self._fx_writes   # one attribute load: atomic, no lock needed
        snap = self._read_snapshot()
        if snap is None:
            return
        self._apply_yaml_defaults(snap)
        # A snapshot read while our own FX write landed is older than that
        # write: it must not hand `music_level` the previous effect's 455
        # layout. A counter, not a timestamp — monotonic() ticks at ~16 ms on
        # some hosts, so a read and a write can share one reading.
        fx_id = lm.rgbw_resolve_fx_id(self._base_reg(snap, lm.MB2WS_FX_ID))
        with self._live_lock:
            if fx_writes == self._fx_writes:
                self._fx_id = fx_id
        self._publish(self._controls_from_snapshot(snap), t_read)
        DeviceLiveCache.flush_file(self.device_id)

    def poll_slow_if_due(self, now: float) -> None:
        if now - self._t_text < self._poll_text_s:
            return
        self._t_text = now
        if self._serial_enabled():
            self._poll_cyntron_serial()
        self._poll_fx_aux()
        regs = self._read_optional(
            "holding", lm.MB2WS_TEXT_BASE, lm.MB2WS_TEXT_REG_COUNT)
        if regs is None:
            self.pub.pub_error(self.device_id, "text", "r")
            DeviceLiveCache.flush_file(self.device_id)
            return
        # An empty read-back is the TRUTH, not a lost write: 516..579 is
        # pixel-data class and a power cycle clears it.
        self._publish({"text": lm.rgbw_unpack_text_cp1251(regs)}, now)
        DeviceLiveCache.flush_file(self.device_id)

    def _poll_fx_aux(self) -> None:
        """FxAux 455 → readonly `fx_aux`, the raw word as a decimal string.

        Slow cadence: it changes only when something writes it, and the reader
        is the light-music daemon's start snapshot, not a live display. Its own
        optional read — 455 is not inside the 400..419 block.

        A read during which one of our 455 writes completed is older than that
        write and is dropped — neither published nor cached. Otherwise a read
        on the bus just before the stop's raw restore would publish the
        streamed word AFTER the restore and a next session would snapshot it.
        """
        aux_writes = self._aux_writes   # one attribute load: atomic, no lock needed
        aux = self._read_optional("holding", lm.MB2WS_FX_AUX, 1)
        if aux is None:
            with self._live_lock:
                if self._aux_writes == aux_writes:
                    self._fx_aux = None
            self.pub.pub_error(self.device_id, FX_AUX_CONTROL, "r")
            return
        word = int(aux[0]) & 0xFFFF
        with self._live_lock:
            if aux_writes != self._aux_writes:
                return
            self._fx_aux = word
            self.pub.pub_control(self.device_id, FX_AUX_CONTROL, str(word))
            self.pub.pub_error(self.device_id, FX_AUX_CONTROL, "")

    def _publish(self, values: dict, t_read: float) -> None:
        for cname, value in values.items():
            if cname not in self._names:
                continue
            if cname in lc.EVENT_INPUTS.values() or cname == "temperature_source":
                with self._live_lock:
                    self._publish_input(cname, value, t_read)
                continue
            if value is None:
                # Block absent / read failed: an error flag, never a made-up 0.
                self.pub.pub_error(self.device_id, cname, "r")
                continue
            self._wb_publish_poll(cname, value, t_read)
            self.pub.pub_error(self.device_id, cname, "")

    def _publish_input(self, name, value, started_at):
        # Keep the compare and publish under _live_lock for both the event and
        # classic paths. Equal timestamps cover multiple records in one frame.
        if started_at < self._input_updates.get(name, -1):
            return
        self._input_updates[name] = started_at
        if value is not None:
            self.pub.pub_control(self.device_id, name, value)
        self.pub.pub_error(self.device_id, name, "r" if value is None else "")

    def _read_optional(self, kind: str, start: int, count: int):
        """Read a block that may not exist on this firmware — None on failure.

        Deliberately NOT through the inherited read wrappers: those feed the
        availability state machine, and an unmapped optional block would take a
        perfectly healthy strip offline and back off the whole poll. The port
        object is still the pooled ModbusSerial, so the port lease is unaffected.
        """
        port = self.get_port()
        fn = (port.read_input_registers if kind == "input"
              else port.read_holding_registers)
        try:
            return fn(self.address, start, count)
        except ScanHold:
            raise
        except Exception as e:
            self.log.debug("led optional block %s %d+%d: %s", kind, start, count, e)
            return None

    def _read_snapshot(self) -> dict | None:
        """Read settings and independent optional telemetry blocks."""
        a = self.address
        try:
            span = (lm.MB2WS_LOCK_GATED_LAST - lm.MB2WS_LOCK_GATED_FIRST) + 1
            base = self.read_holding_registers(a, lm.MB2WS_LOCK_GATED_FIRST, span)
        except ScanHold:
            raise
        except Exception as e:
            self._diagnostic_fw = None
            self.log_poll_fail("led poll", e)
            return None
        out: dict = {"base": [int(v) & 0xFFFF for v in base]}
        out["pwm"] = self._read_optional(
            "holding", lm.RGBW_PWM_HOLDING_BASE, lm.RGBW_PWM_CHANNELS)
        # 434 is the FX color1 word. It is not inside 400..419 and not next
        # to the PWM block, so it is its own read. A miss publishes no colour
        # rather than the power-channel triple, which does not paint pixels.
        user = self._read_optional("holding", lm.MB2WS_USER_COLOR, 1)
        out["user_color"] = None if user is None else int(user[0]) & 0xFFFF
        # 33..36 and 49 are separated by addresses this product's low map does
        # not document as mapped, and one unmapped address fails a whole block.
        mode = self._read_optional(
            "holding", lm.RGBW_PWM_STRIP_MODE_HOLDING, 1)
        out["pwm_mode"] = None if mode is None else int(mode[0]) & 0xFFFF
        if self._diagnostic_fw is None:
            self._diagnostic_fw = lm.rgbw_version_words(self._read_optional("holding", 320, 4))
        out["supply"] = lm.rgbw_read_supply(lambda reg, count: self._read_optional("input", reg, count),
                                           self._diagnostic_fw)
        out["ocp"] = self._read_optional("input", lm.RGBW_IREG_OCP_BASE, lm.RGBW_PWM_CHANNELS)
        out["di"] = self._read_optional(
            "input", lm.RGBW_DI_INPUT_BASE, lm.RGBW_DI_COUNT)
        lines = self._read_optional("holding", lm.MB2WS_TEXT_LINES, 1)
        out["text_lines"] = None if lines is None else int(lines[0]) & 0xFFFF
        return out

    # --- snapshot -> controls -------------------------------------------------

    def _controls_from_snapshot(self, snap: dict) -> dict:
        base = snap["base"]

        def reg(address: int) -> int:
            return base[address - lm.MB2WS_LOCK_GATED_FIRST]

        play = reg(lm.MB2WS_PLAY_CTRL)
        # A Gyver alias (128..209) is the same effect by another number; the
        # control publishes the canonical id so a read-back matches what was
        # written and the group lookup cannot fall off the end of the catalog.
        fx_id = lm.rgbw_resolve_fx_id(reg(lm.MB2WS_FX_ID))
        out = {
            "power": "1" if play == lm.MB2WS_PLAY_PLAY else "0",
            "play_state": str(play),
            "brightness": str(reg(lm.MB2WS_FX_PARAM)),
            "effect": str(fx_id),
            "effect_group": lm.rgbw_fx_group_of(fx_id),
            "speed": str(reg(lm.MB2WS_FX_SPEED)),
            "scene_source": str(reg(lm.MB2WS_RENDER_SOURCE)),
            "led_count": str(reg(lm.MB2WS_LED_COUNT0)),
            "led_type": str(reg(lm.MB2WS_LED_TYPE)),
            "line_mode": str(reg(lm.MB2WS_LINE_MODE)),
        }
        raw_color = snap.get("user_color")
        out["color"] = (
            None if raw_color is None else lm.rgbw_user_color_to_hex(raw_color)
        )
        raw_lines = snap.get("text_lines")
        out["text_lines"] = (
            None if raw_lines is None
            else str(lm.rgbw_text_lines_ui_code(raw_lines))
        )
        out.update(self._pwm_controls(snap))
        supply = snap["supply"]
        out["temperature"] = str(supply["ntc_c"]) if supply["ntc_c"] is not None else None
        out["temperature_source"] = supply["temperature_source"]
        out["vled"] = str(supply["vled_v"]) if "vled_v" in supply else None
        for key, base, count in (("di", lm.RGBW_DI_INPUT_BASE, lm.RGBW_DI_COUNT),
                                 ("ocp", lm.RGBW_IREG_OCP_BASE, lm.RGBW_PWM_CHANNELS)):
            words = snap.get(key) or []
            for i in range(count):
                reg = base + i
                out[lc.EVENT_INPUTS[reg]] = lc.input_flag_value(words[i] if i < len(words) else None)
        return out

    @staticmethod
    def _pwm_controls(snap: dict) -> dict:
        pwm = snap.get("pwm")
        mode = snap.get("pwm_mode")
        out = {"pwm_mode": None if mode is None else str(mode)}
        if pwm is None or len(pwm) < lm.RGBW_PWM_CHANNELS:
            out["white"] = None
            return out
        w = int(pwm[3]) & 0xFFFF
        out["white"] = str(w)
        return out

    # MR parity (offline_after_fails): after this many failed polls the restore
    # is marked applied and the poller goes quiet instead of re-running the
    # lock-bracketed batch every poll_s on a COM shared with Carel and MPLC4.
    YAML_RESTORE_ATTEMPTS = 3
    # FxParam 255 with a long strip lights every panel at full power. 40 is
    # the modest level written BEFORE LedCount when the yaml would otherwise
    # leave brightness at full scale. It is not a second config home: the
    # yaml `brightness` key still wins when it is already below full scale.
    _MODEST_FX_BRIGHTNESS = 40

    def _base_reg(self, snap: dict, address: int) -> int:
        return int(snap["base"][address - lm.MB2WS_LOCK_GATED_FIRST]) & 0xFFFF

    def _set_base_reg(self, snap: dict, address: int, value: int) -> None:
        snap["base"][address - lm.MB2WS_LOCK_GATED_FIRST] = int(value) & 0xFFFF

    def _apply_yaml_defaults(self, snap: dict) -> None:
        """One-shot restore of the yaml-pinned registers.

        Layout 418, text lines 494, FX id (`effect`) and FX brightness
        (`brightness`) are the original four. `led_count` (holding 400) is
        restored the same way so a restart does not collapse the 4×16×16
        chain back to one pixel. Static FX id 0 is the brightness-and-colour
        fill (color1 is holding 434, scaled by 407), not an animation.

        LedCount is its own lock bracket and is never in the same batch as
        brightness: the map orders 400 before 407, which would grow the strip
        while it is still at full brightness. A pinned count above 1 refuses
        a full-scale brightness (255) and writes the modest level first.
        400 does not fit the pixel format → the count is not written.
        494 is not lock-gated. Live values that already match are left alone.
        A failing write is retried on the next poll at most
        YAML_RESTORE_ATTEMPTS times, then given up.
        """
        if self._yaml_applied:
            return
        self._yaml_attempts += 1
        full = lc.RANGE_LIMITS["brightness"][1]
        layout = lm.rgbw_layout_from_yaml(self.cfg)
        lines = lm.rgbw_text_lines_from_yaml(self.cfg)
        pinned_count = _yaml_led_count(self.cfg)
        want_br = None
        if self.cfg.get("brightness") is not None:
            want_br = _clamp(int(self.cfg.get("brightness")), *lc.RANGE_LIMITS["brightness"])
        if pinned_count is not None and pinned_count > 1 and (
            want_br is None or want_br >= full
        ):
            want_br = self._MODEST_FX_BRIGHTNESS
        try:
            live_br = self._base_reg(snap, lm.MB2WS_FX_PARAM)
            if want_br is not None and live_br != want_br:
                self._write_settings({lm.MB2WS_FX_PARAM: want_br})
                self._set_base_reg(snap, lm.MB2WS_FX_PARAM, want_br)
                live_br = want_br
            settings: dict = {}
            if layout is not None and self._base_reg(snap, lm.MB2WS_MATRIX_LAYOUT) != int(layout):
                settings[lm.MB2WS_MATRIX_LAYOUT] = int(layout)
            fx = self.cfg.get("effect")
            if fx is not None:
                live_fx = lm.rgbw_resolve_fx_id(self._base_reg(snap, lm.MB2WS_FX_ID))
                if live_fx != int(fx):
                    settings[lm.MB2WS_FX_ID] = int(fx)
            if settings:
                self._write_settings(settings)
                if lm.MB2WS_MATRIX_LAYOUT in settings:
                    self._set_base_reg(snap, lm.MB2WS_MATRIX_LAYOUT, settings[lm.MB2WS_MATRIX_LAYOUT])
                if lm.MB2WS_FX_ID in settings:
                    self._set_base_reg(snap, lm.MB2WS_FX_ID, settings[lm.MB2WS_FX_ID])
            if pinned_count is not None and self._base_reg(snap, lm.MB2WS_LED_COUNT0) != pinned_count:
                if live_br >= full:
                    self.log.warning(
                        "led yaml: refused LedCount %s while brightness is %s",
                        pinned_count, live_br)
                elif not _led_count_fits(snap, pinned_count):
                    self.log.warning(
                        "led yaml: refused LedCount %s — it does not fit the pixel format",
                        pinned_count)
                else:
                    self._write_settings({lm.MB2WS_LED_COUNT0: pinned_count})
                    self._set_base_reg(snap, lm.MB2WS_LED_COUNT0, pinned_count)
            if lines is not None and snap.get("text_lines") != lines:
                self._wb_write_retry(
                    lambda: self.write_register(
                        self.address, lm.MB2WS_TEXT_LINES, int(lines)))
                snap["text_lines"] = int(lines)
            self._yaml_applied = True
        except Exception as e:
            if self._yaml_attempts >= self.YAML_RESTORE_ATTEMPTS:
                self._yaml_applied = True
                self.log.warning(
                    "led yaml defaults: giving up after %d attempts: %s",
                    self._yaml_attempts, e)
            else:
                self.log.warning("led yaml defaults (attempt %d/%d): %s",
                                 self._yaml_attempts,
                                 self.YAML_RESTORE_ATTEMPTS, e)

    # --- writeback ------------------------------------------------------------

    def _make_writeback_cb(self, name: str):
        def cb(client, userdata, msg):
            # MQTT 3.1.1 cannot authenticate the original publisher here, and
            # retain is not a safety boundary for live delivery. Keep this
            # check even if a future registration mistakenly reaches here.
            if name in _AUDIO_COMMANDS or name not in lc.writable_names():
                return
            if msg.retain:
                # A retained /on must not replay a stop (or a colour) at broker
                # restart — the strip's state is the device's, not the broker's.
                return
            try:
                payload = msg.payload.decode().strip()
            except UnicodeDecodeError:
                return
            self._wb_submit(name, lambda: self._writeback(name, payload))
        return cb

    def _writeback(self, name: str, payload: str) -> None:
        if self._wb_offline_skip(name):
            return
        try:
            handler = getattr(self, "_wb_" + name, None)
            if handler is None:
                self.log.warning("led writeback: no handler for %s", name)
                return
            handler(payload)
        except Exception as e:
            # Every handler validates its payload BEFORE it touches the bus, so
            # a refusal here means nothing was written.
            self.log.warning("led writeback %s: %s", name, e)
            self.pub.pub_error(self.device_id, name, "w")

    # --- write primitives -----------------------------------------------------

    def _write_settings(self, writes: dict) -> None:
        """Write settings-block registers through the map's lock bracket.

        The call site NEVER decides whether an unlock is needed and never orders
        the writes: `rgbw_lock_bracket_writes` derives both from the map. A
        hand-listed set is exactly how PlayCtrl 416 lost its unlock on the
        desktop and a reported "stop" left the strip playing.

        On a failed write the bracket is closed by hand before re-raising: the
        map's helper is pure and cannot know a write failed, and a device left
        with 410 unlocked accepts settings writes from anything on the line.
        """
        plan = lm.rgbw_lock_bracket_writes(writes)
        try:
            for reg, value in plan:
                self._wb_write_retry(
                    lambda r=reg, v=value: self.write_register(self.address, r, v))
        except Exception:
            if any(lm.rgbw_reg_is_lock_gated(r) for r in writes):
                try:
                    self.get_port().write_register(
                        self.address, lm.MB2WS_LOCK, 0)
                except Exception:
                    pass
            raise
        if lm.MB2WS_FX_ID in writes:
            fx_id = lm.rgbw_resolve_fx_id(int(writes[lm.MB2WS_FX_ID]))
            with self._live_lock:
                self._fx_id = fx_id
                self._fx_writes += 1

    def _write_block(self, start: int, values) -> None:
        """One FC16, refused unless (start, length) is a sanctioned block write."""
        vals = [int(v) & 0xFFFF for v in values]
        expected = _LEGAL_BLOCK_WRITES.get(int(start))
        if expected is None or expected != len(vals):
            raise ValueError(
                "refused block write %d x%d — not a sanctioned LED block"
                % (int(start), len(vals)))
        self._wb_write_retry(
            lambda: self.get_port().write_registers(self.address, int(start), vals))

    # --- writeback handlers ---------------------------------------------------

    def _wb_power(self, payload: str) -> None:
        """Alice/cloud on_off → light or black, never weather FX 64.

        ON writes STATIC (or yaml `effect`) + RenderSource=FX + Play, in one
        lock bracket. Static is the solid fill: color1 (holding 434) scaled
        by FxParam 407, not an animation and not the power-PWM triple.
        STOP alone leaves the last meteo frame on the LEDs;
        OFF walks `rgbw_stop_blank_writes` in that list's order (402 before
        416 would be the map's address sort — the plan order is load-bearing).
        """
        on = _bool_payload(payload)
        if on:
            self._write_settings(self._power_on_settings())
            self._wb_done("power", "1")
            return
        self._write_blank_plan(lm.rgbw_stop_blank_writes())
        self._wb_done("power", "0")

    def _power_on_settings(self) -> dict:
        fx = self.cfg.get("effect")
        fx_id = (
            lm.rgbw_clamp_fx_id(int(fx)) if fx is not None
            else lm.RGBW_FX_MODE_STATIC
        )
        br = self.cfg.get("brightness")
        brightness = (
            _clamp(int(br), *lc.RANGE_LIMITS["brightness"])
            if br is not None else lc.RANGE_LIMITS["brightness"][1]
        )
        return {
            lm.MB2WS_RENDER_SOURCE: lm.MB2WS_RENDER_FX,
            lm.MB2WS_FX_ID: fx_id,
            lm.MB2WS_FX_PARAM: brightness,
            lm.MB2WS_PLAY_CTRL: lm.MB2WS_PLAY_PLAY,
        }

    def _write_blank_plan(self, plan) -> None:
        for reg, value, _gated in plan:
            if int(reg) == lm.MB2WS_CMD and not lm.rgbw_cmd_is_allowed(int(value)):
                raise ValueError("refused LED CMD %s" % (value,))
            if lm.rgbw_reg_is_lock_gated(reg):
                self._write_settings({int(reg): int(value)})
            else:
                self._wb_write_retry(
                    lambda r=int(reg), v=int(value): self.write_register(
                        self.address, r, v))

    def _wb_brightness(self, payload: str) -> None:
        self._wb_ranged_setting("brightness", payload, lm.MB2WS_FX_PARAM)

    def _wb_speed(self, payload: str) -> None:
        self._wb_ranged_setting("speed", payload, lm.MB2WS_FX_SPEED)

    def _wb_scene_source(self, payload: str) -> None:
        self._wb_ranged_setting("scene_source", payload, lm.MB2WS_RENDER_SOURCE)

    def _wb_effect(self, payload: str) -> None:
        """FxId 405 — clamped by the MAP, not by a number typed here.

        `controls.RANGE_LIMITS['effect']` mirrors the same bound; the package
        tests pin the two against each other so a firmware that grows an effect
        cannot leave one of them behind.
        """
        fx_id = lm.rgbw_clamp_fx_id(_int_payload(payload))
        self._write_settings({lm.MB2WS_FX_ID: fx_id})
        self._wb_done("effect", str(fx_id))

    def _wb_ranged_setting(self, name: str, payload: str, reg: int) -> None:
        value = _clamp(_int_payload(payload), *lc.RANGE_LIMITS[name])
        self._write_settings({reg: value})
        self._wb_done(name, str(value))

    def _wb_white(self, payload: str) -> None:
        """The W channel — a plain FC06: the PWM block is not lock-gated."""
        value = _clamp(_int_payload(payload), *lc.RANGE_LIMITS["white"])
        self._wb_write_retry(
            lambda: self.write_register(
                self.address, lm.RGBW_PWM_HOLDING_BASE + 3, value))
        self._wb_done("white", str(value))

    def _wb_color(self, payload: str) -> None:
        """Holding 434, the RGB565 word FX color1 is filled from.

        Static mode paints every pixel from that word, then brightness
        (FxParam 407) scales it. The power-PWM triple 33..35 does not.
        One FC06: the register is a single word, and it is not lock-gated.
        """
        rgb = _parse_color(payload)
        if rgb is None:
            raise ValueError("unparseable colour payload %r" % (payload,))
        word = lm.rgbw_rgb8_to_user_color(*rgb)
        self._wb_write_retry(
            lambda: self.write_register(self.address, lm.MB2WS_USER_COLOR, word))
        self._wb_done("color", lm.rgbw_user_color_to_hex(word))

    # --- light-music stream (led-mb2ws.md §4 «Поток светомузыки») ------------
    # Up to 8 writes/s on a line shared with Carel and MR-02m. Each handler is
    # ONE FC06 and then only clears its own write-error flag (a no-op publish
    # while it is already clear) — never `_wb_done`, whose forced echo and
    # live-cache flush would cost an MQTT publish and a file rewrite per frame.

    def _wb_music_color(self, payload: str) -> None:
        """Holding 434 from `#RRGGBB`, the same encoder as `color` (black → 1)."""
        text = str(payload or "").strip()
        rgb = _hex_rgb8(text) if text.startswith("#") else None
        if rgb is None:
            raise ValueError("unparseable stream colour %r" % (payload,))
        word = lm.rgbw_rgb8_to_user_color(*rgb)
        self._wb_write_retry(
            lambda: self.write_register(self.address, lm.MB2WS_USER_COLOR, word))
        self.pub.pub_error(self.device_id, "music_color", "")

    def _wb_music_level(self, payload: str) -> None:
        """FxAux 455: loudness 0..100 into the low byte's level field.

        Bit 7 and the high byte are the strip's own (orientation, colour
        override): taken from the last 455 the device held and packed by the
        map for the RUNNING effect's layout — never hand-packed here.
        """
        level = _clamp(_int_payload(payload), 0, MUSIC_LEVEL_MAX)
        with self._live_lock:
            fx_id, aux = self._fx_id, self._fx_aux
        if fx_id is None:
            fx_id = lm.rgbw_resolve_fx_id(self._read_one(lm.MB2WS_FX_ID))
            with self._live_lock:
                if self._fx_id is None:
                    self._fx_id = fx_id
        if aux is None:
            aux = self._read_one(lm.MB2WS_FX_AUX)
        _low, flag, high = lm.rgbw_fx_aux_decompose(fx_id, aux)
        word = lm.rgbw_fx_aux_compose(fx_id, level, flag, high)
        self._wb_write_retry(
            lambda: self.write_register(self.address, lm.MB2WS_FX_AUX, word))
        with self._live_lock:
            self._fx_aux = word
            self._aux_writes += 1
        self.pub.pub_error(self.device_id, "music_level", "")

    def _wb_fx_aux(self, payload: str) -> None:
        """The raw 455 word back, exactly — every byte, whatever FX runs.

        `music_level` packs for the running layout and so drops what that
        layout does not read; a restore must not. Decimal 0..65535 only,
        refused before the bus otherwise (`rgbw_fx_aux_word_ok`). One FC06,
        not `_wb_done` (no echo bookkeeping, no live-cache flush) — but, once
        it landed, ONE forced publish of the written word: the restore is the strip's state from
        now on, and a retained `fx_aux` still holding a streamed word (the slow
        read runs every ~30 s) is what a next session would snapshot. Published
        under the same lock as the slow read's guard, so a read that straddled
        this write cannot publish after it.
        """
        text = str(payload or "").strip()
        word = int(text) if _FX_AUX_WORD_RE.match(text) else None
        if not lm.rgbw_fx_aux_word_ok(word):
            raise ValueError("refused 455 word %r" % (payload,))
        self._wb_write_retry(
            lambda: self.write_register(self.address, lm.MB2WS_FX_AUX, word))
        with self._live_lock:
            self._fx_aux = word
            self._aux_writes += 1
            self.pub.pub_control(self.device_id, FX_AUX_CONTROL, str(word), force=True)
            self.pub.pub_error(self.device_id, FX_AUX_CONTROL, "")

    def _read_one(self, address: int) -> int:
        """One holding register, raising on failure (the caller writes nothing)."""
        regs = self._read_optional("holding", address, 1)
        if not regs:
            raise IOError("read of holding %d failed" % address)
        return int(regs[0]) & 0xFFFF

    def _wb_text(self, payload: str) -> None:
        """The marquee window — always the full 64 registers at the CURRENT base.

        Never a partial write and never a computed start: the packer produces the
        whole window, `_write_block` refuses any other shape, and the map owns
        the base address (the one that had to move off the safe-state AO block).
        """
        text = lm.rgbw_truncate_text(payload)
        self._write_block(lm.MB2WS_TEXT_BASE, lm.rgbw_pack_text_cp1251(text))
        self._wb_done("text", text)


# --- small helpers -----------------------------------------------------------

def _clamp(value: int, lo: int, hi: int) -> int:
    return max(int(lo), min(int(hi), int(value)))


def _int_payload(payload: str) -> int:
    """MQTT payload → int, raising on anything else (never a silent 0)."""
    return int(float(str(payload).strip()))


def _bool_payload(payload: str) -> bool:
    """MQTT payload → bool, raising on anything that is not a known word.

    A switch payload the device would act on must be recognised, not guessed:
    treating every unknown string as "on" is how a typo turns a strip on.
    """
    t = str(payload).strip().lower()
    if t in _TRUE_WORDS:
        return True
    if t in _FALSE_WORDS:
        return False
    raise ValueError("unrecognised switch payload %r" % (payload,))


def _yaml_led_count(cfg: dict):
    """Yaml `led_count` → holding 400, or None when the key is absent or absurd."""
    raw = cfg.get("led_count")
    if raw is None:
        return None
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return None
    if n < 1 or n > lm.MB2WS_MAX_PX0_RGB:
        return None
    return n


def _led_count_fits(snap: dict, count: int) -> bool:
    """True when `count` survives the map's pool clamp for this snapshot."""
    base = snap["base"]
    origin = lm.MB2WS_LOCK_GATED_FIRST
    pf = int(base[lm.MB2WS_PIXEL_FORMAT - origin]) & 0xFFFF
    n1 = int(base[lm.MB2WS_LED_COUNT1 - origin]) & 0xFFFF
    return lm.rgbw_matrix_fits_pool(count, pixel_format=pf, led_count1=n1)


def _parse_color(payload: str):
    """Colour payload → an 8-bit RGB triple, or None when unparseable.

    THREE forms are accepted:

      * `#RRGGBB` — the form this poller PUBLISHES, and the one the Alice
        bridge writes (`yandex_to_color_setting`);
      * a decimal 24-bit integer — the older Alice write form, still accepted
        so a retained command is not dropped;
      * `R;G;B` 0..255 — the Wiren Board convention for a control of type `rgb`.

    Bare `RRGGBB` without the `#` is NOT hex: it is ambiguous with the decimal
    form. The register itself is RGB565 (holding 434); quantising is the
    writer's job, not this parser's.
    """
    t = str(payload or "").strip()
    if not t:
        return None
    if ";" in t:
        parts = t.split(";")
        if len(parts) != 3:
            return None
        try:
            rgb = [int(float(p)) for p in parts]
        except ValueError:
            return None
        if any(v < 0 or v > 255 for v in rgb):
            return None
        return tuple(rgb)
    if t.startswith("#"):
        return _hex_rgb8(t)
    try:
        packed = int(float(t))
    except ValueError:
        return None
    if packed < 0 or packed > 0xFFFFFF:
        return None
    return _hex_rgb8("#%06X" % packed)


def _hex_rgb8(s: str):
    t = str(s or "").strip().lstrip("#")
    if len(t) != 6:
        return None
    try:
        return (int(t[0:2], 16), int(t[2:4], 16), int(t[4:6], 16))
    except ValueError:
        return None
