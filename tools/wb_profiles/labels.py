"""Russian display names for SA profiles, derived from short register identifiers."""
import re

FAMILIES = (
    ("wb-map3ev", "трёхфазный вольтметр"),
    ("wb-map", "измеритель параметров сети"),
    ("wb-dali", "шлюз освещения DALI"),
    ("wb-led", "четырёхканальный диммер"),
    ("wb-m1w2", "интерфейс 1-Wire"),
    ("wb-mai2", "два токовых входа 0–20 мА"),
    ("wb-mai", "аналоговые входы"),
    ("wb-mao4-20ma", "четыре токовых выхода 0–20 мА"),
    ("wb-mao", "аналоговые выходы"),
    ("wb-mcm8-hv", "контроль сетевого напряжения"),
    ("wb-mcm", "счётчик импульсов"),
    ("wb-mdm", "диммер"),
    ("wb-mio", "подключение модулей WBIO"),
    ("wb-mir", "ИК-передатчик"),
    ("wb-mrwm", "реле с измерением мощности"),
    ("wb-mr3", "три релейных выхода"),
    ("wb-mr6", "шесть релейных выходов"),
    ("wb-mr", "релейные выходы"),
    ("wb-ms", "датчик микроклимата"),
    ("wb-mwac", "защита от протечек"),
    ("wb-ups", "резервное питание"),
    ("wbe2-i-ebus", "интерфейс котла eBUS"),
    ("wbe2-i-opentherm", "интерфейс котла OpenTherm"),
    ("wbio-di", "дискретные входы через WB-MIO"),
    ("wbio-do", "дискретные выходы через WB-MIO"),
)
NAMES = {
    "co2": "Углекислый газ CO₂", "sound_level": "Уровень шума", "sound_db_offset": "Поправка уровня шума",
    "dew_point": "Точка росы", "absolute_humidity": "Абсолютная влажность",
    "air_quality_index": "Индекс качества воздуха", "air_quality_voc": "Летучие органические вещества",
    "current_motion": "Уровень движения", "max_motion": "Пик движения",
    "co2_autocalibration_period": "Период автокалибровки CO₂",
    "co2_baseline_calibration": "Калибровка нуля CO₂", "co2_reference_sensor_value": "Эталонное значение CO₂",
    "buzzer": "Звуковой сигнал", "red_led": "Красный светодиод", "green_led": "Зелёный светодиод",
    "led_period_s": "Период мигания", "led_glow_duration_ms": "Время свечения",
    "voc_equivalent_co2_concentration": "Концентрация CO₂ по VOC", "voc_baseline": "Базовый уровень VOC",
    "voc_version": "Версия датчика VOC", "successful_th_readings": "Успешные измерения T и RH",
    "erroneous_th_readings": "Ошибки измерения T и RH", "selfheating_compensation_deg": "Поправка саморазогрева",
    "temperature_without_compensation": "Температура без поправки",
    "humidity_without_compensation": "Влажность без поправки", "external_temperature_sensor": "Внешняя температура",
    "external_temperature_sensor_ok": "Исправность термодатчика", "disable_indication": "Отключение индикации",
    "battery_charge_level": "Уровень заряда", "battery_current": "Ток батареи",
    "battery_temperature": "Температура батареи", "battery_voltage": "Напряжение батареи",
    "battery_status": "Состояние батареи", "ocv": "Напряжение холостого хода",
    "vinreg_setpoint": "Уставка входного напряжения", "output_voltage": "Выходное напряжение",
    "charging_input_current": "Входной ток зарядки", "max_discharge_current": "Предельный ток разряда",
    "charging_current_setpoint": "Уставка тока заряда", "adc_loop_duration": "Длительность цикла АЦП",
    "avcc_reference": "Опорное напряжение AVCC", "internal_temperature": "Внутренняя температура",
    "error_code": "Код ошибки", "water_pressure": "Давление воды", "hot_water_setpoint": "Уставка ГВС",
    "low_water_pressure": "Низкое давление воды", "water_overtemperature": "Перегрев воды",
    "invalid_connection": "Ошибка подключения", "heating_setpoint": "Уставка отопления",
    "calculated_heating_setpoint": "Расчётная уставка отопления", "room_temperature": "Комнатная температура",
    "room_temperature_setpoint": "Уставка комнатной температуры", "outdoor_temperature": "Уличная температура",
    "hot_water_temperature": "Температура ГВС", "heating_temperature": "Температура отопления",
    "heating_return_water_temperature": "Температура обратной линии", "heating_options": "Параметры отопления",
    "boiler_manufacturer": "Производитель котла", "boiler_status": "Состояние котла",
    "boiler_flame_status": "Наличие пламени", "master_dhw_enable": "Разрешение ГВС",
    "master_otc_active": "Погодозависимое управление", "ot_masterid": "Идентификатор ведущего OT",
    "ot_master_id": "Идентификатор ведущего OT", "season_reg": "Сезонный режим", "season_regime": "Сезонный режим",
    "dhw_gest": "Управление ГВС", "dhw_override": "Переопределение ГВС", "dhw_transfer": "Передача ГВС",
    "heating_status": "Состояние отопления", "heating_setpoint_max": "Верхний предел отопления",
    "heating_setpoint_min": "Нижний предел отопления", "hot_water_setpoint_max": "Верхний предел ГВС",
    "hot_water_setpoint_min": "Нижний предел ГВС", "ivout_overloaded": "Перегрузка IVout",
    "leakage_mode": "Режим протечки", "cleaning_mode": "Режим уборки", "date_and_time": "Дата и время",
    "bank_ram": "Банк в ОЗУ", "upeak": "Пик напряжения", "upeak_inst": "Мгновенный пик напряжения",
    "bit_mask_of_input_states": "Битовая маска входов", "use_algorithm": "Применение алгоритма",
    "poll_timeout_s": "Тайм-аут опроса", "peaks_measurement_period_s": "Период измерения пиков",
    "antiseize_duration": "Длительность профилактики", "antiseize_start_hour": "Час начала профилактики",
    "fade_rgb_h": "Скорость смены оттенка RGB", "fw": "Версия прошивки", "hw_batch": "Партия",
    "t_mcu": "Температура процессора", "v_mcu": "Напряжение процессора",
    "v_min_vin": "Минимум входного напряжения", "v_vin": "Напряжение на входе",
    "serial": "Серийный номер", "fw_version": "Версия прошивки", "hw_batch_number": "Номер партии",
    "uptime": "Время работы", "supply_voltage": "Напряжение питания",
    "input_voltage": "Входное напряжение", "mcu_temperature": "Температура процессора",
    "board_temperature": "Температура платы", "mcu_voltage": "Питание процессора",
    "allowed_power": "Допустимая мощность", "overcurrent": "Перегрузка по току",
    "minimum_voltage_since_startup": "Минимальное напряжение после пуска",
    "minimum_mcu_voltage_since_startup": "Минимальное питание процессора после пуска",
    "hue_changing": "Смена оттенка", "hue_changing_rate": "Скорость смены оттенка",
    "rgb_strip": "Лента RGB", "rgb_strip_hue": "Оттенок RGB", "rgb_strip_saturation": "Насыщенность RGB",
    "rgb_strip_brightness": "Яркость RGB", "rgb_palette_red": "Красный RGB",
    "rgb_palette_green": "Зелёный RGB", "rgb_palette_blue": "Синий RGB",
    "dimmer_mode": "Режим диммера", "baud_rate": "Скорость связи",
    "safety_timer_s": "Таймер безопасности", "frequency": "Частота",
    "humidity": "Влажность", "temperature": "Температура", "illuminance": "Освещённость",
}
WORDS = {
    "ls": "сцена", "sens": "датчик", "name": "назначение", "non": "кроме",
    "max": "максимум", "min": "минимум", "deg": "°", "hall": "Холл",
    "vdiv": "делитель", "arm": "плечо", "res": "сопротивление", "powerup": "при пуске",
    "fader": "плавное изменение", "pulse": "импульс", "up": "пуск", "cyclic": "цикл",
    "low": "нижний", "high": "верхний", "period": "период", "zero": "ноль", "rated": "номинал",
    "repeat": "повтор", "br": "яркость", "inc": "увеличение", "dec": "уменьшение",
    "heating": "отопление", "phi": "сдвиг фаз", "ct": "ТТ", "ctrl": "управление",
    "restore": "восстановление", "setpoint": "уставка", "indication": "индикация",
    "auto": "авто", "disable": "отключение", "water": "вода", "boiler": "котёл",
    "decrement": "уменьшение", "increment": "увеличение", "condition": "условие",
    "duty": "заполнение", "cycle": "цикл", "filter": "фильтр", "di": "дискретный вход",
    "readings": "измерения", "curve": "кривая", "deadtime": "пауза", "room": "комната",
    "dhw": "ГВС", "detection": "обнаружение", "behavior": "поведение", "antiseize": "профилактика",
    "pressure": "давление", "battery": "батарея", "master": "ведущий", "cold": "холодный",
    "junction": "спай", "pulses": "импульсы", "per": "за", "controlled": "управляемый",
    "increase": "увеличение", "decrease": "уменьшение", "response": "ответ", "no": "без",
    "buttons": "кнопки", "sensors": "датчики", "duration": "длительность", "outdoor": "наружный",
    "enable": "включение", "enabled": "включено", "peak": "пик", "peaks": "пики",
    "measurement": "измерение", "normalization": "нормализация", "const": "постоянная",
    "options": "опции", "climate": "климат", "revolutions": "обороты", "do": "дискретный выход",
    "countdown": "осталось", "air": "воздух", "modulation": "модуляция", "dir": "направление",
    "threshold": "порог", "compensation": "поправка", "internal": "внутренний", "quality": "качество",
    "motion": "движение", "flame": "пламя", "loss": "потеря", "debug": "диагностика",
    "field": "поле", "days": "дней", "until": "до", "next": "следующей",
    "volume": "объём", "overvoltage": "перенапряжение", "undervoltage": "низкое напряжение",
    "charge": "заряд", "charger": "зарядное устройство", "discharger": "разряд",
    "load": "нагрузка", "discharge": "разряд", "charging": "зарядка", "backup": "резерв",
    "blue": "синий", "green": "зелёный", "red": "красный", "hue": "оттенок", "saturation": "насыщенность",
    "strip": "лента", "monitor": "монитор", "frame": "кадр", "reply": "ответ",
    "send": "отправка", "bulk": "группа", "pointer": "указатель", "sporadic": "событие",
    "input": "вход", "inputs": "входы", "output": "выход", "outputs": "выходы", "in": "вход",
    "out": "выход", "channel": "канал", "channels": "каналы", "ch": "канал", "relay": "реле",
    "bus": "шина", "overheat": "перегрев", "state": "состояние", "powered": "питание",
    "power": "мощность", "supply": "питание", "status": "статус", "temperature": "температура",
    "counter": "счётчик", "press": "нажатие", "short": "короткое", "single": "одинарное",
    "long": "долгое", "double": "двойное", "shortlong": "короткое и долгое",
    "freq": "частота", "frequency": "частота", "timer": "таймер", "time": "время",
    "curtain": "штора", "open": "открыть", "close": "закрыть", "mode": "режим",
    "encoder": "энкодер", "position": "положение", "cct": "CCT", "brightness": "яркость",
    "voltage": "напряжение", "current": "ток", "resistance": "сопротивление", "value": "значение",
    "percent": "процент", "raw": "исходное", "level": "уровень", "switch": "переключатель",
    "sensor": "датчик", "ok": "исправен", "external": "внешний", "temp": "температура",
    "id": "ID", "new": "новый", "found": "найденный", "last": "последнее", "valid": "достоверное",
    "without": "без", "offset": "поправка", "recording": "запись", "command": "команда",
    "play": "передача", "learn": "обучение", "from": "из", "to": "в", "size": "размер",
    "editing": "изменение", "button": "кнопка", "front": "передняя", "panel": "панель",
    "action": "действие", "actions": "действия", "on": "вкл.", "off": "выкл.", "toggle": "инверсия",
    "sp": "короткое нажатие", "lp": "удержание", "dp": "двойное нажатие", "slp": "короткое и долгое",
    "hold": "удержание", "secp": "повтор", "waiting": "ожидание", "debounce": "антидребезг",
    "type": "тип", "ms": "мс", "safety": "безопасность", "safe": "безопасный",
    "behaviour": "реакция", "delay": "задержка", "startup": "пуск", "restart": "перезапуск",
    "contact": "контакт", "closure": "замыкание", "opening": "размыкание", "control": "управление",
    "reset": "сброс", "all": "все", "counters": "счётчики", "light": "свет", "scene": "сцена",
    "rate": "скорость", "change": "изменение", "changing": "изменение", "step": "шаг",
    "steps": "шаги", "data": "данные", "measurements": "измерения", "gain": "усиление",
    "lowpass": "ФНЧ", "total": "сумма", "energy": "энергия", "phase": "фаза", "angle": "угол",
    "hr": "гармоника", "irms": "ток RMS", "urms": "напряжение RMS", "real": "фактически",
    "turns": "витки", "reverse": "реверс", "fading": "плавное изменение", "leakage": "протечка",
    "selection": "выбор", "params": "параметры", "count": "количество", "fault": "неисправность",
    "number": "номер", "interval": "интервал", "read": "чтение", "write": "запись",
    "scale": "масштаб", "physical": "физическая величина", "dimming": "диммирование",
}


def model_name(model, name):
    aliases = {
        "wb-dali": "WB-DALI3",
        "wb-m1w2-buttons": "WB-M1W2 v.3",
        "wb-m1w2_v3-multiple_w1": "WB-M1W2 v.3",
        "wb-mai2-cc": "WB-MAI2-mini/CC v.3",
        "wb-mai2-cc-fw-4.32": "WB-MAI2-mini/CC v.3",
        "wb-mio": "WB-MIO / WB-MGE v.3",
        "wb-mr3": "WB-MR3LV / WB-MRWL3",
        "wb-mr6c": "WB-MR6C v.2 / WB-MR6LV / WB-MR6LV/L",
        "wb-mr6cu": "WB-MR6CU v.2 / WB-MRPS6/S",
        "wb-mrm2-mini": "WB-MRM2-mini v.2 NO",
        "wb-mrm2-mini-nc": "WB-MRM2-mini v.2 NC",
        "wb-msw_v4_th": "WB-MSW v.4 TH",
        "wb-mwac2_ver2": "WB-MWAC v.2",
        "wb-ups-v3": "WB-UPS v.3",
    }
    return aliases.get(model, name)


def device_title(model, name):
    kind = next(text for prefix, text in FAMILIES if model.startswith(prefix))
    if "-fw-" in model:
        kind += ", от версии " + model.split("-fw-")[1]
    if model.endswith("buttons"):
        kind += ", кнопки"
    if model.endswith("multiple_w1"):
        kind += ", несколько датчиков, от версии 4.35"
    if model == "wb-msw_v4_th":
        kind = "температура и влажность"
    return name + " · " + kind


def channel_id(row):
    name = row["name"].lower()
    if re.fullmatch(r"k\d+", name):
        return "relay_" + name[1:]
    if name in ("sn", "serial", "serial no", "serial number"):
        return "serial"
    return re.sub("[^a-z0-9]+", "_", name).strip("_")


POWER = {
    "p": "Активная мощность", "q": "Реактивная мощность", "s": "Полная мощность",
    "n": "Неактивная мощность", "pf": "Коэффициент мощности",
    "ipeak": "Пик тока", "upeak": "Пик напряжения", "irms": "Действующий ток",
    "urms": "Действующее напряжение", "phase_angle": "Угол сдвига фаз",
    "voltage_angle": "Угол напряжения", "ap_energy": "Активная энергия A+",
    "an_energy": "Активная энергия A−", "rp_energy": "Реактивная энергия R+",
    "rn_energy": "Реактивная энергия R−", "np_energy": "Неактивная энергия N+",
    "nn_energy": "Неактивная энергия N−",
}
PRESSES = {"single": "коротких", "short": "коротких", "long": "долгих", "double": "двойных",
           "shortlong": "коротких с удержанием", "short_long": "коротких с удержанием"}


def _special(key):
    hit = re.fullmatch(r"(?:ch_(\d+)_)?(total_)?(.+?)_(l?\d+)(?:_(inst))?", key)
    if hit and hit[3] in POWER:
        suffix = " · канал " + hit[1] if hit[1] else ""
        return POWER[hit[3]] + suffix + " · " + hit[4].upper() + (" (мгн.)" if hit[5] else "")
    hit = re.fullmatch(r"(?:ch_(\d+)_)?total_(.+)", key)
    if hit and hit[2] in POWER:
        return POWER[hit[2]] + " · сумма" + (" · канал " + hit[1] if hit[1] else "")
    hit = re.fullmatch(r"u_l(\d)_l(\d)", key)
    if hit:
        return f"Напряжение L{hit[1]}–L{hit[2]}"
    hit = re.fullmatch(r"(input|front_panel_button)_([fsp]?\d+)(?:_(.*))?", key)
    if hit:
        element = ("Вход " if hit[1] == "input" else "Кнопка панели ") + hit[2].upper()
        tail = hit[3]
        if not tail:
            return element
        if tail in ("freq", "frequency", "counter", "mode"):
            return element + " · " + {"counter": "счётчик", "freq": "частота",
                                      "frequency": "частота", "mode": "режим"}[tail]
        if tail.endswith("_press_counter") and tail[:-14] in PRESSES:
            if PRESSES[tail[:-14]] == "коротких с удержанием":
                return element + " · число нажатий с последующим удержанием"
            return element + " · число " + PRESSES[tail[:-14]] + " нажатий"
    hit = re.fullmatch(r"bus_(\d+)_(powered|power_supply_status|state|temperature|overheat)", key)
    if hit:
        return "Шина " + hit[1] + " · " + {
            "powered": "питание", "power_supply_status": "состояние источника питания",
            "state": "состояние", "temperature": "температура", "overheat": "перегрев",
        }[hit[2]]
    hit = re.fullmatch(r"(?:blocking_k|rom)(\d+)(_ram)?", key)
    if hit:
        return ("Копирование в ОЗУ из ПЗУ " if hit[2] else "Блокировка реле ") + hit[1]
    hit = re.fullmatch(r"cct(\d)(?:_cct(\d))?", key)
    if hit:
        return "Канал CCT " + hit[1] + (" + " + hit[2] if hit[2] else "")
    return None


def label(key):
    if key in NAMES:
        return NAMES[key]
    title = _special(key)
    if title:
        return title
    key = re.sub(r"([a-z])(\d)", r"\1_\2", key.lower())
    text = " ".join(WORDS.get(part, part.upper()) for part in key.split("_"))
    return text[:1].upper() + text[1:]
