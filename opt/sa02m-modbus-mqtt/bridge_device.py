"""Device runtime base for the SA-02m bridge: poller base + port cycle.

DevicePoller (availability state machine, writeback plumbing, FMB
insurance switching) and PortCycleScheduler (one thread per port:baud,
interleaved EVENTS + POLLING). Split out of modbus_mqtt_bridge.py by the
bridge decompose (backlog "Decompose worklist" — the entry was the
fastest-growing module across three audits).

At the split it was NOT quite verbatim, and this was the whole of the
difference: DevicePoller's
two references to the monolith's module globals are now qualified —
get_port(...) reads bridge_serial.get_port(...) and WritebackWorker reads
bridge_serial.WritebackWorker. Name resolution only — no logic change, and
every class body is otherwise byte-identical to the monolith. Note the
asymmetry with bridge_fmb.py, which routes get_port through a shim on the
entry module instead: patching modbus_mqtt_bridge.get_port reaches the FMB
call sites but NOT these two. Nothing in production patches that name.

Transport (1.0.6.56): a device's bus comes from bridge_bus.device_bus — the
serial path exactly as before when the entry has no `transport`, or a Modbus
TCP client (bridge_tcp) for `transport: tcp`. A TCP poller has
port_path=None and never reaches bridge_serial.get_port, so it can never open,
lease or report a COM port (docs/contracts/bridge-modbus-tcp.md).
"""

from __future__ import annotations

import time
import threading
import logging

import bridge_bus
import bridge_rtu_tcp
import bridge_serial
import bridge_tcp
from bridge_serial import ModbusSerial, WRITEBACK_POLL_GRACE_S
from bridge_fmb import (
    FastModbusEventPortManager, FMB_INSURANCE_POLL_S,
    FMB_BALANCING_THRESHOLD_S, FMB_MAX_POLL_TIME_S,
)
from bridge_mqtt import DeviceLiveCache, MQTTPublisher
from bridge_mqtt_session import guard_queued_command, observed_method, publication_observation


def stopbits_of(value) -> int:
    """Serial stop bits for one device: 1 (default, every CYNTRON module) or 2.

    Anything else is 1. Parity is not configurable — the port stays 8N.
    """
    try:
        n = int(value)
    except (TypeError, ValueError):
        return 1
    return 2 if n == 2 else 1


# ── Base device poller ─────────────────────────────────────────────────────────
class DevicePoller:
    @observed_method
    def _poll_cyntron_serial(self) -> None:
        """Publish the explicitly configured native FC04 identity, never guess."""
        try:
            order = self.cfg.get("serial_word_order", "legacy-low-high")
            if order not in ("legacy-low-high", "wb-high-low"):
                raise ValueError("unverified serial word order")
            expected = self.cfg.get("expected_serial")
            if (order == "wb-high-low" or "expected_serial" in self.cfg) and (
                type(expected) is not int or not 0 < expected < 0xffffffff
            ):
                raise ValueError("invalid serial pin")
            words = self.read_input_registers(self.address, 270, 2)
            if len(words) != 2 or any(type(w) is not int or not 0 <= w <= 0xffff for w in words):
                raise ValueError("invalid serial register pair")
            lo, hi = words if order == "legacy-low-high" else reversed(words)
            sn = (hi << 16) | lo
            if sn in (0, 0xffffffff) or (expected is not None and sn != expected):
                raise ValueError("blank or mismatched serial")
        except bridge_serial.ScanHold:
            raise
        except Exception:
            self.pub.pub_error(self.device_id, "serial", "r")
            return
        self.pub.pub_control(self.device_id, "serial", str(sn))
        self.pub.pub_error(self.device_id, "serial", "")

    def __init__(self, cfg: dict, pub: MQTTPublisher):
        self.cfg       = cfg
        self.pub       = pub
        self.device_id = cfg["id"]
        self.bus       = bridge_bus.device_bus(cfg)
        # RTU only; a TCP poller that ever fell back to a port path would
        # open a COM line, so there is none to fall back to.
        self.port_path = self.bus.port
        self.baudrate  = self.bus.baudrate
        self.address   = int(cfg.get("address", 1))
        self.stopbits  = stopbits_of(cfg.get("stopbits", 1))
        self._stop     = threading.Event()
        self._meta_ok  = False
        self.log       = logging.getLogger(f"dev.{self.device_id}")
        if "stopbits" in cfg:
            try:
                declared = int(cfg["stopbits"])
            except (TypeError, ValueError):
                declared = None
            if declared not in (1, 2):
                self.log.warning(
                    "stopbits %r is not 1 or 2; opening 8N1", cfg.get("stopbits"))
        # Availability / error back-off (wb-mqtt-serial style). A device that
        # stops answering must not keep hammering the shared half-duplex RS-485
        # bus and starving healthy devices, so failed reads back off
        # exponentially up to ``backoff_max_s`` and the device is flagged
        # offline (device-level meta/error="r") after ``offline_after_fails``.
        self._fail_threshold = max(1, int(cfg.get("offline_after_fails", 3)))
        self._backoff_base_s = float(cfg.get("backoff_base_s", 2.0))
        self._backoff_max_s  = float(cfg.get("backoff_max_s", 30.0))
        self._fail_count     = 0
        self._classic_ok_count = 0
        # None until the first read decides: the first success publishes the
        # device-level "" (clearing a stale retained "r"), the threshold-th
        # failure publishes "r". Only an explicit False is "offline" below —
        # an unknown device is still written to and its failures still warn.
        self._online: bool | None = None
        self._backoff_until  = 0.0
        # Последняя MQTT-запись по каналу: name → (value, monotonic ts).
        # Защищает свежий writeback от затирания устаревшим поллом (A2).
        self._wb_recent: dict[str, tuple[str, float]] = {}
        self._wb_offline_log_t = 0.0
        # When True, hot-path classic intervals are floored to FMB_INSURANCE_POLL_S
        # (wb-mqtt-serial DEFAULT_SPORADIC_ONLY_READ_RATE_LIMIT) while events
        # deliver changes; PortCycleScheduler POLLING task still calls poll_io.
        self._fmb_io_covered = False

    def set_fmb_io_covered(self, covered: bool) -> None:
        """Arm/disarm ≥500 ms classic insurance while Fast Modbus events are live."""
        covered = bool(covered)
        if covered == self._fmb_io_covered:
            return
        self._fmb_io_covered = covered
        # MR / DTV expose interval attrs; CE has none — no-op.
        for attr in ("_poll_do_di_s", "_poll_ai_ao_s",
                     "_poll_sensors_s", "_poll_presence_s"):
            if not hasattr(self, attr):
                continue
            saved = f"{attr}_pre_fmb"
            if covered:
                if not hasattr(self, saved):
                    setattr(self, saved, float(getattr(self, attr)))
                setattr(self, attr, max(float(getattr(self, attr)), FMB_INSURANCE_POLL_S))
            elif hasattr(self, saved):
                setattr(self, attr, float(getattr(self, saved)))
                delattr(self, saved)

    def fmb_covers_io(self) -> bool:
        return self._fmb_io_covered

    def get_port(self) -> ModbusSerial:
        if self.bus.transport == bridge_bus.TRANSPORT_TCP:
            return bridge_tcp.get_tcp_client(
                self.bus.host, self.bus.tcp_port, self.bus.timeout_s)
        if self.bus.transport == bridge_bus.TRANSPORT_RTU_TCP:
            return bridge_rtu_tcp.get_client(
                self.bus.host, self.bus.tcp_port, self.bus.timeout_s)
        return bridge_serial.get_port(
            self.port_path, self.baudrate, self.stopbits)

    # --- Writeback (очередь + worker, вне MQTT callback) ----------------------

    def _wb_submit(self, name: str, job) -> None:
        bridge_serial.WritebackWorker.for_port(self.bus.key).submit(
            (self.device_id, name), guard_queued_command(job))

    def _wb_offline_skip(self, name: str) -> bool:
        """A3: устройство offline (meta/error=r) — не долбить шину записями."""
        if self._online is not False:
            return False
        now = time.monotonic()
        if now - self._wb_offline_log_t >= 10.0:
            self._wb_offline_log_t = now
            self.log.warning("writeback %s skipped: device offline", name)
        self.pub.pub_error(self.device_id, name, "w")
        return True

    def _wb_write_retry(self, write_fn) -> None:
        """D4 аудита: одна повторная попытка записи после короткой паузы
        сглаживает единичную коллизию шины (wb-mqtt-serial ретраит transient
        ошибки записи в фоне до MaxWriteFailTime).

        The retry is logged HERE because this is the only place that knows it
        happened: the caller sees a plain success and the journal would
        otherwise show a clean write on a line that needed two attempts —
        exactly the signal an intermittent bus needs. Base class, so every
        driver gets it. Nothing is logged on the poll loop.
        """
        try:
            write_fn()
        except Exception as e:
            self.log.warning("writeback retry after %s", e)
            time.sleep(0.1)
            write_fn()

    def _wb_done(self, name: str, value: str) -> None:
        """A2: echo сразу после успешной записи + мгновенный flush кэша.

        force: echo обязан уйти в MQTT даже при неизменном значении —
        HardPy подтверждает запись именно по нему.
        """
        self._wb_recent[name] = (value, time.monotonic())
        self.pub.pub_control(self.device_id, name, value, force=True)
        self.pub.pub_error(self.device_id, name, "")
        DeviceLiveCache.flush_file(self.device_id)

    def _wb_publish_poll(self, name: str, value: str, t_read: float) -> None:
        """Публикация из полла, не затирающая свежий writeback (A2).

        Если по каналу была запись, снимок полла начат до неё (или запись
        моложе WRITEBACK_POLL_GRACE_S) и значения расходятся — снимок для
        этого канала пропускается: это гонка read→write→publish, а не
        реальное состояние. Совпавшее значение снимает защиту.
        """
        wb = self._wb_recent.get(name)
        if wb is not None:
            wb_val, wb_ts = wb
            if value != wb_val and (
                    wb_ts >= t_read
                    or time.monotonic() - wb_ts < WRITEBACK_POLL_GRACE_S):
                return
            self._wb_recent.pop(name, None)
        self.pub.pub_control(self.device_id, name, value)

    def publish_device_meta(self, name: str, driver: str = "modbus-rtu") -> None:
        if self._meta_ok:
            return
        self.pub.pub_meta(self.device_id, "name", name)
        self.pub.pub_meta(self.device_id, "driver", driver)
        self._meta_ok = True

    # --- Availability state machine ------------------------------------------

    def mark_ok(self) -> None:
        """A read succeeded — device is alive again."""
        self._fail_count = 0
        self._backoff_until = 0.0
        self._classic_ok_count = getattr(self, "_classic_ok_count", 0) + 1
        DeviceLiveCache.set_online(self.device_id, True)
        if self._online is not True:
            # The first answer after a start (None) and a recovery (False)
            # both publish: the former clears a stale retained "r".
            if self._online is False:
                self.log.info("device back online")
            self._online = True
            self.pub.device_online(self.device_id, True)
        elif isinstance(self.pub, MQTTPublisher):
            self.pub.refresh_observed_device(self.device_id)

    def mark_fail(self) -> None:
        """A read failed — count it and (once past threshold) go offline + back off."""
        self._fail_count += 1
        if self._fail_count >= self._fail_threshold:
            over = self._fail_count - self._fail_threshold
            # The exponent is capped (as bridge_fmb._note_failed_pass does)
            # because 2 ** over is an int that outgrows a float after ~1024
            # failures past the threshold: bench 1.135, 2026-10-29, a device
            # silent for ~8.5 h made this line raise OverflowError BEFORE
            # _backoff_until was set, so the device was never backed off again
            # — full-rate polls, 3 log lines/s, the bridge at 23 % CPU. 2^16 x
            # the base is far above any backoff_max_s; the cap is a guard, not
            # a tunable.
            delay = min(self._backoff_base_s * (2 ** min(over, 16)),
                        self._backoff_max_s)
            self._backoff_until = time.monotonic() + delay
            DeviceLiveCache.set_online(self.device_id, False)
            if self._online is not False:
                self._online = False
                self.log.warning("device offline after %d failed reads — "
                                  "backing off polling%s", self._fail_count,
                                  self._offline_where())
                self.pub.device_online(self.device_id, False)

    def log_poll_fail(self, label: str, exc: object) -> None:
        """The per-attempt failure line of a poller: WARNING while the device
        still counts as online (the failures leading to the offline
        transition), DEBUG once it is flagged offline — a dead device is
        reported once by "device offline after N failed reads", not again on
        every back-off retry (2/min/device at the 30 s cap; seven unplugged
        devices on bench 1.135 wrote ~20 k such lines a day). The transition
        lines keep their levels; a recovery makes the next failure WARNING
        again."""
        if isinstance(exc, bridge_serial.ScanHold):
            self.log.debug("%s: scan hold", label)
        elif self._online is not False:
            self.log.warning("%s: %s", label, exc)
        else:
            self.log.debug("%s: %s", label, exc)

    def _offline_where(self) -> str:
        """TCP only: name the endpoint and unit id — a device that answers
        another unit id (a Carel on 255) is otherwise offline with no clue.
        Empty on RS-485, so the serial journal line is unchanged."""
        if self.bus.transport not in (
                bridge_bus.TRANSPORT_TCP, bridge_bus.TRANSPORT_RTU_TCP):
            return ""
        return " (%s unit %d)" % (self.bus.label, self.address)

    def classic_ready_for_fmb(self, min_ok: int = 2) -> bool:
        """True after a few successful classic reads (safe to send 0x18)."""
        return self._online is True and getattr(self, "_classic_ok_count", 0) >= min_ok

    def in_backoff(self) -> bool:
        return time.monotonic() < self._backoff_until

    def _io(self, fn, *args):
        """Run a Modbus read and feed the availability state machine."""
        try:
            res = fn(*args)
            self.mark_ok()
            return res
        except bridge_serial.ScanHold:
            raise
        except Exception:
            self.mark_fail()
            raise

    # Read wrappers that drive availability (writes do not affect device online state).
    def read_coils(self, addr: int, start: int, count: int) -> list[int]:
        return self._io(self.get_port().read_coils, addr, start, count)

    def read_discrete_inputs(self, addr: int, start: int, count: int) -> list[int]:
        return self._io(self.get_port().read_discrete_inputs, addr, start, count)

    def read_holding_registers(self, addr: int, start: int, count: int) -> list[int]:
        return self._io(self.get_port().read_holding_registers, addr, start, count)

    def read_input_registers(self, addr: int, start: int, count: int) -> list[int]:
        return self._io(self.get_port().read_input_registers, addr, start, count)

    def write_register(self, addr: int, reg: int, value: int) -> None:
        self.get_port().write_register(addr, reg, value)

    def stop(self) -> None:
        self._stop.set()

    def setup(self) -> None:
        """Однократная инициализация (вызывается из потока порта)."""

    def clear_stale_control_errors(self) -> None:
        """Take back the meta/error flags an earlier bridge process left on
        the controls setup() published meta for. Called by the port scheduler
        right after setup(), before the first poll — a control still at fault
        is flagged again by that poll (docs/MQTT_TOPICS.md, meta/error)."""
        self.pub.clear_control_errors(self.device_id,
                                      self.pub.control_names(self.device_id))

    def poll_io(self) -> None:
        """Один проход основных измерений (в общем цикле порта)."""

    def poll_slow_if_due(self, now: float) -> None:
        """Редкий опрос (диагностика, счётчики энергии) по своим интервалам."""

    # --- Fast Modbus events (optional per device type) ------------------------

    def fmb_event_ranges(self) -> list[tuple[int, int, int]]:
        """Event ranges [(evt_type, start_reg, count)] for configure_events.
        [] (the default) = the device type has no Fast Modbus event support."""
        return []

    def fmb_dispatch(self, evt_type: int, reg: int, val: int) -> None:
        """Publish one Fast Modbus event (called from the FMB manager thread).
        Must validate (evt_type, reg) against the device's own map and never
        raise — an unknown event is ignored, not an error."""

    def run(self) -> None:
        raise NotImplementedError


def _clear_stale_errors(p, log) -> None:
    """After setup(), once per poller per process — never on the poll path."""
    try:
        p.clear_stale_control_errors()
    except Exception as e:
        log.debug("clear stale errors %s: %s", p.device_id, e)


def _setup_pollers(pollers, stop, hold, log) -> None:
    for p in pollers:
        while not stop.is_set():
            if hold.is_set():
                stop.wait(0.05)
                continue
            try:
                with DeviceLiveCache.flush_changes():
                    p.setup()
            except bridge_serial.ScanHold:
                # Retry only the interrupted setup after the reservation ends.
                stop.wait(0.05)
                continue
            except Exception as e:
                log.error("setup %s: %s", p.device_id, e)
            _clear_stale_errors(p, log)
            break


# ── Port cycle (wb-mqtt-serial TSerialClientRegisterAndEventsReader) ─────────
class PortCycleScheduler:
    """One thread per port:baud — interleaved EVENTS + POLLING (TimeBalancer).

    Mirrors OpenPortCycle:
      * EVENTS (High): event_burst ≤100 ms, reschedule @ ReadEventsPeriod
      * POLLING (Low): classic poll_io / poll_slow within ≤100 ms slice
      * Wait until next deadline, capped at MAX_POLL_TIME (MQTT writeback)
      * BALANCING_THRESHOLD: if event time accumulates ≥500 ms → Force poll
    """

    def __init__(self, port_path: str, baudrate: int,
                 pollers: list[DevicePoller],
                 fmb: FastModbusEventPortManager | None = None,
                 line_stats=None):
        """line_stats: the 60 s stats-line suffix source — None = the UART
        counters of `port_path` (RS-485); a TCP bus passes its client's
        TcpLineStats and `port_path` is then the host:port label."""
        self._port_path = port_path
        self._baudrate = baudrate
        self._pollers = pollers
        self._fmb = fmb
        self._line_stats = line_stats
        self._stop = threading.Event()
        self._scan_hold = threading.Event()
        # Set by the lease thread when it takes the line (bridge_scan_lease
        # _arm); consumed here so the FMB manager is only touched by its own
        # port thread.
        self._fmb_rearm = threading.Event()
        self._poll_idx = 0
        tag = port_path.replace("/dev/", "")
        self._log = logging.getLogger(f"port.{tag}")

    def stop(self) -> None:
        self._stop.set()
        if self._fmb is not None:
            self._fmb.stop()
        for p in self._pollers:
            p.stop()

    def _rearm_fmb_if_due(self) -> None:
        """Once per lease: the line is back, set the FMB subscriptions again
        (docs/contracts/port-ownership.md)."""
        if self._fmb_rearm.is_set() and self._fmb is not None:
            self._fmb_rearm.clear()
            self._fmb.rearm_after_line_return()

    @DeviceLiveCache.flush_changes()
    def _classic_slice(self, budget_s: float, read_at_least_one: bool) -> bool:
        """RegisterPoller.OpenPortCycle — one time-boxed classic pass."""
        t0 = time.monotonic()
        n = len(self._pollers)
        if n == 0:
            return False
        did_bus = False
        for i in range(n):
            if self._stop.is_set():
                break
            if self._scan_hold.is_set():
                raise bridge_serial.ScanHold()
            elapsed = time.monotonic() - t0
            if elapsed >= budget_s and (did_bus or not read_at_least_one):
                break
            p = self._pollers[(self._poll_idx + i) % n]
            if p.in_backoff():
                continue
            try:
                before = time.monotonic()
                with publication_observation(getattr(p, "pub", None)):
                    p.poll_io()
                if time.monotonic() - before >= 0.005:
                    did_bus = True
            except bridge_serial.ScanHold:
                raise
            except Exception as e:
                self._log.debug("poll_io %s: %s", p.device_id, e)
        self._poll_idx = (self._poll_idx + 1) % n
        # Slow channels every slice (diag/uptime) — cheap when not due.
        # Every slow branch is a bus read (uptime/diag/energy/text, the
        # MR-02m late init), so a backed-off device is skipped here as
        # poll_io skips it above (and as HdlcPortScheduler.run always
        # did): without the gate a never-initialised MR-02m retried its
        # init at a full read timeout on every slice with its 30 s
        # back-off armed — 21 init reads in 20 slices (review 2026-10-29).
        for p in self._pollers:
            if self._stop.is_set():
                break
            if self._scan_hold.is_set():
                raise bridge_serial.ScanHold()
            if p.in_backoff():
                continue
            try:
                with publication_observation(getattr(p, "pub", None)):
                    p.poll_slow_if_due(t0)
            except bridge_serial.ScanHold:
                raise
            except Exception as e:
                self._log.debug("poll_slow %s: %s", p.device_id, e)
        return did_bus

    def run(self) -> None:
        time.sleep(0.5)
        _setup_pollers(self._pollers, self._stop, self._scan_hold, self._log)

        # Classic warmup before any FC46 0x18 — configure_events goes only to
        # a slave that already answers classic reads. Not the fix for the CE
        # COM2 wedge (CE firmware, docs/contracts/fmb-event-wire.md §3).
        if not self._stop.is_set():
            for p in self._pollers:
                if self._stop.is_set():
                    break
                if self._scan_hold.is_set():
                    break
                try:
                    if not p.in_backoff():
                        with DeviceLiveCache.flush_changes(), publication_observation(getattr(p, "pub", None)):
                            p.poll_io()
                except bridge_serial.ScanHold:
                    break
                except Exception as e:
                    self._log.debug("warmup poll %s: %s", p.device_id, e)
            time.sleep(0.3)

        if self._fmb is not None and self._fmb.has_devices():
            if not self._stop.is_set() and not self._scan_hold.is_set():
                # Ready devices now; others via retry_unconfigured / only_ready.
                try:
                    self._fmb.configure_all(only_ready=True)
                except bridge_serial.ScanHold:
                    pass  # Still eligible for retry_unconfigured after release.

        has_fmb = self._fmb is not None and self._fmb.has_configured()
        self._log.info(
            "wb-style port cycle on %s, %d device(s), fmb=%s",
            self._port_path, len(self._pollers),
            "on" if has_fmb else "off")

        now = time.monotonic()
        next_events = now
        next_poll = now
        next_fmb_retry = now + 10.0
        high_time_accum = 0.0
        last_too_small = False
        silent_polls = 0
        cyc_n = 0
        cyc_busy_max = 0.0
        cyc_busy_sum = 0.0
        stats_t = now
        # UART fe/brk/oe deltas per stats line — line-level evidence next to
        # the transaction errors (one /proc read per port per 60 s).
        uart = self._line_stats if self._line_stats is not None else \
            bridge_serial.UartCounterDelta(self._port_path, logger=self._log)

        while not self._stop.is_set():
            if self._scan_hold.is_set():
                if self._stop.wait(0.05):
                    break
                continue
            self._rearm_fmb_if_due()
            now = time.monotonic()
            has_fmb = self._fmb is not None and self._fmb.has_configured()
            # Offline at first configure_all → quiet retry until device answers.
            if (self._fmb is not None and self._fmb.has_devices()
                    and not has_fmb and now >= next_fmb_retry):
                try:
                    has_fmb = self._fmb.retry_unconfigured()
                except bridge_serial.ScanHold:
                    self._stop.wait(0.05)
                    continue
                except Exception as e:
                    self._log.debug("FMB configure retry: %s", e)
                next_fmb_retry = now + (5.0 if has_fmb else 15.0)
                if has_fmb:
                    self._log.info(
                        "wb-style port cycle on %s: fmb became on",
                        self._port_path)

            # GetDeadline + cap at MAX_POLL_TIME (responsive MQTT writeback).
            if has_fmb:
                deadline = min(next_events, next_poll)
            else:
                deadline = next_poll
            wait = min(max(0.0, deadline - now), FMB_MAX_POLL_TIME_S)
            if last_too_small:
                # WB: idle counted as High so balancing can Force a poll.
                high_time_accum += wait
            if self._stop.wait(wait):
                break
            if self._scan_hold.is_set():
                continue

            now = time.monotonic()
            force_poll = high_time_accum >= FMB_BALANCING_THRESHOLD_S
            do_events = (has_fmb and now >= next_events and not force_poll)

            if do_events:
                assert self._fmb is not None
                t0 = time.monotonic()
                try:
                    self._fmb.reconfigure_pending()
                    publisher = getattr(self._pollers[0], "pub", None) if self._pollers else None
                    with publication_observation(publisher):
                        burst_silent = self._fmb.event_burst()
                except bridge_serial.ScanHold:
                    self._stop.wait(0.05)
                    continue
                except Exception as e:
                    self._log.debug("events: %s", e)
                    burst_silent = 1
                spent = time.monotonic() - t0
                high_time_accum += spent
                next_events = t0 + self._fmb.event_period_s
                last_too_small = False
                if burst_silent:
                    silent_polls += burst_silent
                    if silent_polls >= 10:
                        self._log.warning(
                            "FMB events: no responses — classic at full rate")
                        self._fmb.set_insurance(False)
                        # Treat as no FMB until answers return.
                        next_events = time.monotonic() + 2.0
                else:
                    if silent_polls >= 10:
                        self._fmb.set_insurance(True)
                    silent_polls = 0
            else:
                # POLLING task (Low) — Force if balancing threshold hit or no FMB.
                read_at_least_one = force_poll or not has_fmb
                t0 = time.monotonic()
                did = False
                try:
                    did = self._classic_slice(FMB_MAX_POLL_TIME_S, read_at_least_one)
                    if self._fmb is not None and not self._stop.is_set():
                        self._fmb.configure_template_step()
                except bridge_serial.ScanHold:
                    self._stop.wait(0.05)
                    continue
                except Exception as e:
                    self._log.warning("classic poll / template subscription: %s", e)
                spent = time.monotonic() - t0
                if force_poll:
                    high_time_accum = 0.0
                if spent >= 0.005:
                    cyc_n += 1
                    cyc_busy_sum += spent
                    cyc_busy_max = max(cyc_busy_max, spent)
                if not did or spent < 0.005:
                    last_too_small = True
                    next_poll = now + 0.05
                else:
                    last_too_small = False
                    next_poll = now
                # Keep EVENTS scheduled when FMB live (WB Contains check).
                if has_fmb and next_events < now:
                    next_events = now

            if time.monotonic() - stats_t >= 60 and cyc_n:
                self._log.info(
                    "poll cycles: n=%d avg=%.0f ms max=%.0f ms fmb=%s%s",
                    cyc_n, cyc_busy_sum / cyc_n * 1000, cyc_busy_max * 1000,
                    "on" if has_fmb else "off", uart.suffix())
                cyc_n = 0
                cyc_busy_max = cyc_busy_sum = 0.0
                stats_t = time.monotonic()


# Backward-compatible alias (tests / imports).
PortPollScheduler = PortCycleScheduler


class HdlcPortScheduler:
    """One thread for an HDLC UART, a transparent gateway or a wrapper socket.

    No Fast Modbus and no ModbusSerial: the poller owns the link and
    ``get_port`` is never called.
    """

    def __init__(self, label: str, pollers: list):
        self._label = label
        self._pollers = pollers
        self._stop = threading.Event()
        self._scan_hold = threading.Event()
        tag = str(label).replace("/dev/", "").replace(":", "_")
        self._log = logging.getLogger("port.%s" % tag)

    def stop(self) -> None:
        self._stop.set()
        for p in self._pollers:
            p.stop()

    def run(self) -> None:
        _setup_pollers(self._pollers, self._stop, self._scan_hold, self._log)
        while not self._stop.is_set():
            if self._scan_hold.is_set():
                if self._stop.wait(0.05):
                    return
                continue
            now = time.monotonic()
            interrupted = False
            for p in self._pollers:
                if self._stop.is_set():
                    return
                if self._scan_hold.is_set():
                    interrupted = True
                    break
                if p.in_backoff():
                    continue
                try:
                    with publication_observation(getattr(p, "pub", None)):
                        p.poll_io()
                except bridge_serial.ScanHold:
                    interrupted = True
                    break
                except Exception as e:
                    self._log.debug("poll_io %s: %s", p.device_id, e)
                if self._stop.is_set():
                    return
                if self._scan_hold.is_set():
                    interrupted = True
                    break
                try:
                    with publication_observation(getattr(p, "pub", None)):
                        p.poll_slow_if_due(now)
                except bridge_serial.ScanHold:
                    interrupted = True
                    break
                except Exception as e:
                    self._log.debug("poll_slow %s: %s", p.device_id, e)
            if self._stop.wait(0.05 if interrupted else 0.2):
                return
