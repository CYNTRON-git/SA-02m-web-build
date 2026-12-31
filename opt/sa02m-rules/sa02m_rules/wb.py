"""Rules adapter for the same saved WB channels the Home picker offers."""
import re
import time


INPUT = r"(?:input(?:_[fs]?[0-9]{1,2})?|front_panel_button_[0-9]{1,2}|button)"
_PRESS = re.compile(r"(" + INPUT + r")(?:_(single|short|long|double)_press_counter)?")
_COUNT = re.compile(r"count_(single|long|double)_([0-9]{1,2})")


def button(control):
    if re.fullmatch(r"di_[0-9]{1,2}", control):
        return control, ""
    match = _PRESS.fullmatch(control)
    if match:
        gesture = match[2] or ""
        return match[1], "single" if gesture == "short" else gesture
    match = _COUNT.fullmatch(control)
    if match:
        return "di_" + match[2], match[1]
    return None


class Guard:
    """Keep the picker projection out of the MQTT hot path. Refresh on a
    roster change, the service cadence and directly before a WB write."""

    def __init__(self, legacy, inventory, lookup, validate=None):
        self.validate = validate
        self.legacy = legacy
        self.inventory = inventory
        self.lookup = lookup
        self.source = None
        self.rows = ()
        self.ids = set()
        self.channels = {}
        self.gear_values = {}
        self.identities = {}
        self.configured = set()
        self.next_poll = 0
        self.refresh()

    def refresh(self):
        revision = self.legacy.refresh()
        if revision != self.source:
            doc, _ = self.inventory._bridge_yaml()
            rows = self.inventory.bridge_families.yaml_devices(doc)
            if rows is not None:
                self.identities = {self.inventory.picker_id(dev): dev for dev in rows
                                   if self.inventory.wb_inventory.is_wb(dev)}
                self.configured = {self.inventory.picker_id(dev) for dev in rows}
                # A removed custom ID must not turn stale saved bindings
                # into unguarded legacy writes during a running session.
                self.ids = self.ids.difference(self.configured).union(self.identities)
                self.ids.discard("")
            self.rows = rows or ()
            self.allow = isinstance((doc or {}).get("devices"), list)
            self.source = revision
            self.channels = {}
            self.gear_values = {}
            self.next_poll = 0
        if self.ids and time.monotonic() >= self.next_poll:
            self._project()
        return revision, self.channels

    def _project(self):
        live = self.inventory.live_cache_rows(self.ids)
        entries = self.inventory.wb_inventory.catalogue(
            self.rows, live, allow_commands=self.allow,
            reserved=(self.inventory._controller_entry()["id"], self.inventory.AUDIO_DEVICE_ID))
        self.channels = {
            ch["topic"]: ch["type"] if ch.get("command_supported") and ch["rw"] == "rw" else ""
            for entry in entries.values() if entry["wb_status"] in ("ready", "read_only", "unbound")
            for group in entry["channels"].values() for ch in group
            if ch["enabled"]}
        self.gear_values = {ch["topic"]: ch["value"]
                            for entry in entries.values() if entry.get("wb_dali_gears")
                            for group in entry["channels"].values() for ch in group
                            if "gear" in ch.get("wb_binding", {}) and ch["topic"] in self.channels}
        self.next_poll = time.monotonic() + 1

    def owns(self, topic):
        return topic.startswith("/devices/") and topic.split("/", 3)[2] in self.ids

    def __call__(self, topic):
        if self.owns(topic):
            return "" if self.channels.get(topic) else "read_only"
        if "/controls/dali_da" in topic:
            return "read_only"
        # External WB brokers use their own unregistered device IDs and labels.
        mid = topic.split("/", 3)[2] if topic.startswith("/devices/") else ""
        if mid not in self.configured and self.inventory.wb_inventory._WB.match(mid):
            return ""
        return self.legacy(topic)

    def invalid_device(self, device):
        validate = getattr(self.inventory.wb_inventory, "device_error", None)
        return validate and validate(device)

    def incompatible(self, binding):
        topic = str(binding.get("mqtt", "")).rstrip("/")
        if "wb_binding" not in binding and not self.owns(topic):
            return False
        return not self.validate or bool(self.validate(binding))

    def command(self, topic, payload):
        channel = self.lookup(topic)
        if not channel or not channel.get("command_supported"):
            return "read only"
        kind = channel["type"]
        if kind == "switch" and payload in ("0", "1"):
            return ""
        pattern = r"[0-9]{1,3}(?:[.][0-9])?" if channel["scale"] == 0.1 else r"[0-9]{1,3}"
        if kind == "range" and re.fullmatch(pattern, payload) and float(payload) <= 100:
            return ""
        return "invalid capability value"


def valid_level(binding, value):
    """Never round an operator's endpoint to a different command."""
    if binding.get("type") != "devices.capabilities.range":
        return False
    step = binding.get("parameters", {}).get("range", {}).get("precision", 1)
    if type(value) not in (int, float) or not 0 <= value <= 100:
        return False
    return step in (1, 0.1) and (value * (10 if step == 0.1 else 1)) % 1 == 0


def gear_binding(binding):
    stamp = binding.get("wb_binding")
    return isinstance(stamp, dict) and "gear" in stamp


def valid_gear_value(binding, value):
    if binding.get("type") == "devices.capabilities.on_off":
        return type(value) in (bool, int) and value in (0, 1)
    return valid_level(binding, value)
