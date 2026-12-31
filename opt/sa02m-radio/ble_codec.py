"""Read-only projections of Bluetooth SIG characteristics and open BTHome v2 data."""


def uuid(short):
    return f"0000{short:04x}-0000-1000-8000-00805f9b34fb"


BTHOME = uuid(0xfcd2)
BAS = uuid(0x180f)
ESS = uuid(0x181a)
# Negative width means a signed integer. Normalize pressure to kPa.
SENSORS = {
    0x01: ("battery", 1, 1),
    0x02: ("temperature", -2, 100),
    0x03: ("humidity", 2, 100),
    0x04: ("pressure", 3, 1000),
    0x05: ("illuminance", 3, 100),
    0x0a: ("energy", 3, 1000),
    0x0b: ("electrical_power", 3, 100),
    0x0c: ("voltage", 2, 1000),
    0x11: ("contact", 1, 1),
    0x1a: ("contact", 1, 1),
    0x1b: ("contact", 1, 1),
    0x21: ("occupancy", 1, 1),
    0x23: ("occupancy", 1, 1),
    0x29: ("smoke", 1, 1),
    0x2d: ("contact", 1, 1),
    0x2e: ("humidity", 1, 1),
    0x45: ("temperature", -2, 10),
    0x4a: ("voltage", 2, 10),
    0x4d: ("energy", 4, 1000),
    0x57: ("temperature", -1, 1),
    0x5c: ("electrical_power", -4, 100),
}
# Skip only known lengths. Do not interpret button events or command objects.
SKIP = {
    **{i: 1 for i in range(0x15, 0x2e)},
    0x06: 2, 0x07: 2, 0x08: 2, 0x09: 1, 0x0d: 2, 0x0e: 2, 0x0f: 1,
    0x10: 1, 0x12: 2, 0x13: 2, 0x14: 2, 0x2f: 1, 0x3a: 1, 0x3c: 2,
    0x3d: 2, 0x3e: 4, 0x3f: 2, 0x40: 2, 0x41: 2, 0x42: 3, 0x43: 2,
    0x44: 2, 0x46: 1, 0x47: 2, 0x48: 2, 0x49: 2, 0x4b: 3, 0x4c: 4,
    0x4e: 4, 0x4f: 4, 0x50: 4, 0x51: 2, 0x52: 2, 0x55: 4, 0x56: 2,
    0x59: 1, 0x5a: 2, 0x5b: 4, 0x5d: 2, 0x5e: 2, 0x5f: 2,
    0xf0: 2, 0xf1: 4, 0xf2: 3,
}
GATT = {
    (BAS, uuid(0x2a19)): SENSORS[1],
    (ESS, uuid(0x2a6e)): SENSORS[2],
    (ESS, uuid(0x2a6f)): SENSORS[3],
    (ESS, uuid(0x2a6d)): ("pressure", 4, 10000),
}


def decode(field, payload):
    name, width, scale = field
    if len(payload) != abs(width):
        raise ValueError("length")
    raw = int.from_bytes(payload, "little", signed=width < 0)
    value = raw if scale == 1 else raw / scale
    if ((name in ("contact", "occupancy", "smoke") and raw not in (0, 1))
            or (name in ("battery", "humidity") and not 0 <= value <= 100)
            or (name == "temperature" and value < -273.15)):
        raise ValueError("range")
    return name, value


def decode_gatt(service, characteristic, payload):
    field = GATT.get((service, characteristic))
    if not field or (field[0] == "pressure" and payload == b"\xff" * 4):
        raise ValueError("unsupported")
    return decode(field, payload)


def decode_advertisement(payload):
    """Accept a complete BlueZ ServiceData[FCD2] only; never guess unknown widths."""
    if not isinstance(payload, bytes) or not 2 <= len(payload) <= 254 or payload[0] not in (0x40, 0x44):
        raise ValueError("format")
    cursor, packet, values = 1, None, {}
    while cursor < len(payload):
        tag = payload[cursor]
        cursor += 1
        if tag == 0 and cursor == 2 and cursor < len(payload):
            packet = payload[cursor]
            cursor += 1
        elif tag in SENSORS:
            field = SENSORS[tag]
            end = cursor + abs(field[1])
            name, value = decode(field, payload[cursor:end])
            if name in values:
                raise ValueError("ambiguous channel")
            values[name] = value
            cursor = end
        elif tag in SKIP and cursor + SKIP[tag] <= len(payload):
            cursor += SKIP[tag]
        else:
            raise ValueError("unknown field")
    if not values:
        raise ValueError("no channels")
    return packet, values
