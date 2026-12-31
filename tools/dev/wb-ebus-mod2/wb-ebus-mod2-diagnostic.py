"""Read the expansion card only. No polling of field devices or writes."""
import json
import pathlib
import signal
import struct
import sys
import time

import paho.mqtt.client as mqtt
import serial

BASE = "/devices/wb_ebus_mod2_diag"
PORT = pathlib.Path("/dev/ttyMOD2")
SIGNATURE = b"BEG102\x00W"
DEVICE = {"title": {"ru": "eBUS · MOD2 · диагностика шлюза", "en": "eBUS MOD2 gateway diagnostics"}, "driver": "wb-ebus-mod2-diagnostic"}
CHANNELS = {
    "Model": ("Модель шлюза", "Model"),
    "Firmware": ("Прошивка шлюза", "Firmware"),
    "Link": ("Связь с модулем", "Gateway link"),
    "RawCode": ("Код I205 без расшифровки", "Raw I205 code"),
}
REQUEST = bytes.fromhex("0c 04 00 c8 00 06")
STOP = False


def crc(frame):
    val = 0xffff
    for byte in frame:
        val ^= byte
        for _ in range(8):
            val = (val >> 1) ^ 0xa001 if val & 1 else val >> 1
    return struct.pack("<H", val)


def probe():
    if PORT.resolve() != pathlib.Path("/dev/ttyS6"):
        raise RuntimeError("wrong port")
    with serial.Serial(str(PORT), 19200, exclusive=True, timeout=1.25, write_timeout=1) as port:
        time.sleep(0.16)
        port.reset_input_buffer()
        port.write(REQUEST + crc(REQUEST))
        port.flush()
        r = port.read(17)
    if len(r) != 17 or r[:3] != b"\x0c\x04\x0c" or r[3:11] != SIGNATURE or crc(r[:-2]) != r[-2:]:
        raise ValueError("unsupported gateway or invalid response")
    version, raw = struct.unpack(">HH", r[11:15])
    return {"Model": "BEG-1.0.2-W", "Firmware": f"{version // 100}.{version % 100:02}", "Link": "Modbus OK", "RawCode": str(raw)}


def stop(*_):
    global STOP
    STOP = True


def run(clear):
    signal.signal(signal.SIGTERM, stop)
    cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, "wb_ebus_mod2_diag", transport="unix")
    cli.will_set(BASE + "/meta/error", b"r", qos=1, retain=True)
    cli.connect("/run/mosquitto/mosquitto.sock", keepalive=30)
    cli.loop_start()

    def publish(topic, value):
        if isinstance(value, dict):
            value = json.dumps(value, ensure_ascii=False)
        sent = cli.publish(BASE + topic, value, qos=1, retain=True)
        sent.wait_for_publish(3)
        if not sent.is_published():
            raise RuntimeError("MQTT confirmation timeout")

    if clear:
        for key in CHANNELS:
            publish("/controls/" + key, "")
            publish("/controls/" + key + "/meta", "")
        publish("/meta/error", "")
        publish("/meta", "")
    else:
        publish("/meta/error", "r")
        publish("/meta", DEVICE)
        for number, (key, (ru, en)) in enumerate(CHANNELS.items()):
            publish("/controls/" + key + "/meta", {"title": {"ru": ru, "en": en}, "type": "text", "readonly": True, "order": number})
        last = {}
        while not STOP:
            if not cli.is_connected():
                raise RuntimeError("connection lost")
            try:
                values = probe()
            except (ValueError, OSError):
                values = {"Link": "Нет связи со шлюзом"}
            if values != last:
                publish("/meta/error", "" if "Firmware" in values else "r")
                for name, value in values.items():
                    publish("/controls/" + name, value)
                last = values
            for _ in range(60):
                if STOP:
                    break
                time.sleep(0.1)
        publish("/meta/error", "r")
    cli.disconnect()
    cli.loop_stop()


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        print(probe())
    elif sys.argv[1:] in [[], ["--clear"]]:
        run(bool(sys.argv[1:]))
    else:
        raise SystemExit(2)
