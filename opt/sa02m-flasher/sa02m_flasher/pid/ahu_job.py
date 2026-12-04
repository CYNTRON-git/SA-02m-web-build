"""Water-heating autotune on a live, bridge-owned Carel poller."""
import math
import time
from dataclasses import replace
from itertools import groupby

from .analysis import compute_stats
from .experiments.setpoint_step import run_setpoint_step
from .ident.fopdt import fit_fopdt
from .profile import (ALARM_KEYS, KEY_FAN, KEY_REG_TYPE, KEY_SP_WRITE, KEY_SYS_ON, KEY_TI,
                      KEY_WIN_SUM, KEY_XP, T_COIL, T_DI, T_HR, T_IR, builtin_cpco_mini)
from .supervisor import SafetyTrip, Supervisor, plant_stopped_issue
from .transport import TransportError
from .tuning.carel_form import bounds_from_profile
from .tuning.recommend import auto_recommend
from ..module_profiles import carel_ahu

WRITABLE = (KEY_SP_WRITE, KEY_XP, KEY_TI)
# The CRSTDrAHAQ STD_E exports 2.02.01.B36, B52 and 2.03.01.41 agree on all
# twenty register definitions. The installation owner confirms version continuity.
def identify(poller):
    if poller.cfg.get("type") != "carel" or poller.family != "crst":
        raise ValueError("Требуется установка Carel c.pCO mini семейства CRST")
    port = poller.get_port()
    fp = carel_ahu().parse_report_slave_id(port.report_slave_id(poller.address))
    if fp is None:
        raise RuntimeError("Контроллер не подтвердил приложение и версию по FC17")
    label = " ".join(part for part in (fp.app_id, fp.std_mark, fp.version_str()) if part)
    crst = fp.app_id == "CRSTDrAHAQ" and fp.std_mark == "STD_E" and any(fp.version)
    crkr = fp.app_id == "CRKRFAHAQ" and fp.version == (2, 3, 6, 6)
    if fp.family != "crst" or not (crst or crkr):
        raise ValueError("Карта регулятора для " + label + " не подтверждена")
    return label


def profile_for(identity):
    profile = builtin_cpco_mini()
    if identity.startswith("CRSTDrAHAQ STD_E "):
        profile.name = "cpco-mini-crstdrahaq-std-e"
        profile.description = identity
        profile.regs[KEY_XP] = replace(profile.reg(KEY_XP), raw_min=1, raw_max=1200)
    return profile


class BridgeTransport:
    """Use the actual port owner's frame locking, timeouts and FC echo checks."""
    def __init__(self, poller, identity):
        self.poller = poller
        self.identity = identity

    def _read(self, table, addr, count):
        port = self.poller.get_port()
        reader = {T_HR: port.read_holding_registers, T_IR: port.read_input_registers,
                  T_DI: port.read_discrete_inputs, T_COIL: port.read_coils}[table]
        try:
            words = reader(self.poller.address, addr, count)
            if len(words) != count:
                raise ValueError("неполный ответ")
            return list(words)
        except Exception as exc:
            raise TransportError(f"Чтение {table} {addr}: {exc}") from exc

    def read_words(self, profile, key):
        reg = profile.reg(key)
        return self._read(reg.table, profile.wire_addr(key), reg.count)

    def read_values(self, profile, keys):
        result = {}
        entries = sorted((profile.reg(key).table, profile.wire_addr(key), key)
                         for key in set(keys) if profile.has(key))
        for table, group in groupby(entries, key=lambda entry: entry[0]):
            # Both admitted c.pCO maps use single words. Read adjacent addresses together.
            for _, run in groupby(enumerate(group), key=lambda row: row[1][1] - row[0]):
                block = [entry for _, entry in run]
                words = self._read(table, block[0][1], len(block))
                for (_, _, key), word in zip(block, words):
                    result[key] = profile.reg(key).decode([word])
        return result

    def write_words(self, profile, key, words):
        if key not in WRITABLE or len(words) != 1:
            raise ValueError("Запись вне контура нагревателя")
        try:
            if identify(self.poller) != self.identity:
                raise ValueError("Приложение или версия контроллера изменились")
            self.poller.get_port().write_register(self.poller.address, profile.wire_addr(key), words[0])
            if self.read_words(profile, key) != words:
                raise ValueError("контрольное чтение не совпало")
        except Exception as exc:
            raise TransportError(f"Запись {key}: {exc}") from exc


class JobSupervisor(Supervisor):
    def __init__(self, transport, cancel):
        super().__init__(transport, profile_for(transport.identity))
        self.cancel_event = cancel

    def cancel_requested(self):
        return self.cancel_event.is_set()

    def check_running(self):
        values = self.tr.read_values(self.profile, [KEY_SYS_ON, KEY_WIN_SUM, KEY_REG_TYPE, KEY_FAN])
        reason = plant_stopped_issue(values)
        if reason or values[KEY_WIN_SUM] != 0 or values[KEY_REG_TYPE] != 0 or values[KEY_FAN] <= 0:
            raise SafetyTrip(reason or "Требуются зима, прямое регулирование и работающий вентилятор")

    def write_value(self, key, phys, t=0):
        if self.cancel_requested():
            raise SafetyTrip("Остановлено оператором")
        self.check_running()
        super().write_value(key, phys, t)


class Clock:
    now = staticmethod(time.monotonic)

    def __init__(self, cancel):
        self.sleep = cancel.wait


def preflight(sup):
    # Read the complete declared map before mutating a single word. Distinguish saturated
    # sentinel values or an unrelated register block from physically plausible measurements.
    values = sup.tr.read_values(sup.profile, list(sup.profile.regs))
    bounds = {"pv": (sup.limits.pv_min, sup.limits.pv_max), "rwt": (-50, 150), "oat": (-80, 80),
              "valve_fb": (0, 100), "cv": (0, 100), "fan": (0, 100), "sp_active": (0, 50),
              "sp_write": (0, 50), "frost_sp": (0, 50), "sys_mode": (0, 5), "reg_type": (0, 2),
              "unit_status": (0, 12), "sys_on": (0, 1), "win_sum": (0, 1),
              "xp": (0.1, sup.profile.reg(KEY_XP).raw_max / sup.profile.reg(KEY_XP).scale), "ti": (0, 999)}
    bounds.update({key: (0, 1) for key in ALARM_KEYS})
    for key, (low, high) in bounds.items():
        if not low <= values[key] <= high:
            raise SafetyTrip("Недопустимое исходное значение %s: %s" % (sup.profile.reg(key).name, values[key]))
    if abs(values["sp_active"] - values["sp_write"]) > 0.2:
        raise SafetyTrip("Действующая уставка отличается от зимней уставки регулятора")
    issues = sup.precheck()
    if issues:
        raise SafetyTrip(" · ".join(issues))
    sup.check_running()


def step(sup, clock, original, publish):
    def sample(t, pv, sp, cv):
        sup.check_running()
        publish(elapsed_s=int(t), supply=round(pv, 1), setpoint=round(sp, 1), valve=round(cv, 1))

    result = run_setpoint_step(sup, clock, on_sample=sample, strict=True)
    if sup.tr.read_words(sup.profile, KEY_SP_WRITE) != original[KEY_SP_WRITE]:
        raise RuntimeError("Уставка не вернулась к исходному значению")
    if result.aborted or sup.cancel_requested():
        raise SafetyTrip(result.abort_reason or "Остановлено оператором")
    return result


def recommend(sup, result):
    model = fit_fopdt(result.t, result.cv, result.pv)
    if not (all(math.isfinite(v) for v in (model.r2, model.K, model.T, model.L))
            and model.excitation_ok and model.r2 >= 0.8 and model.K > 0 and model.T > 0):
        raise ValueError("Недостаточный отклик контура для расчёта коэффициентов")
    rec = auto_recommend(model.K, model.T, model.L, conservativeness="careful",
                         bounds=bounds_from_profile(sup.profile))
    if rec.warnings:
        raise ValueError("Рекомендация ограничена диапазоном регулятора: " + " · ".join(rec.warnings))
    if not (0 < rec.xp_k <= sup.profile.reg(KEY_XP).raw_max / sup.profile.reg(KEY_XP).scale
            and 0 < rec.ti_s <= 999):
        raise ValueError("Рекомендация выходит за пределы регулятора")
    return {"xp": rec.xp_k, "ti": rec.ti_s, "r2": round(model.r2, 3)}


def verify_response(before, after):
    """Compare common time on the raised setpoint, excluding baseline and return."""
    def active(trace):
        start = next((i for i, sp in enumerate(trace.sp) if sp >= trace.sp[0] + 1.5), None)
        if start is None:
            raise ValueError("Контроллер не принял ступень")
        stop = next((i for i in range(start + 1, len(trace.t)) if trace.sp[i] < trace.sp[0] + 1.5), len(trace.t))
        segment = [(trace.t[i] - trace.t[start], trace.pv[i], trace.sp[i], trace.cv[i])
                   for i in range(start, stop)]
        if len(segment) < 3 or segment[-1][1] - trace.pv[start] < 0.5:
            raise ValueError("Повторная ступень не подтвердила нагрев")
        return segment

    baseline, trial = active(before), active(after)
    duration = min(baseline[-1][0], trial[-1][0])

    def quality(segment):
        samples = [point for point in segment if point[0] <= duration]
        return compute_stats(*zip(*samples), step_amplitude=2.0)

    old, new = quality(baseline), quality(trial)
    # Cross-run comparison includes 0.1 °C quantization and slight load changes.
    if (new.mean_abs_dev > old.mean_abs_dev + max(0.2, 0.25 * old.mean_abs_dev)
            or new.overshoot_pct > max(15.0, old.overshoot_pct + 10.0)):
        raise ValueError("Проверка выявила ухудшение отклика: ошибка %.2f → %.2f °C, перерегулирование %.0f → %.0f %%"
                         % (old.mean_abs_dev, new.mean_abs_dev, old.overshoot_pct, new.overshoot_pct))
    return {"error_before": round(old.mean_abs_dev, 2), "error_after": round(new.mean_abs_dev, 2),
            "overshoot_before": round(old.overshoot_pct, 1), "overshoot_after": round(new.overshoot_pct, 1)}
