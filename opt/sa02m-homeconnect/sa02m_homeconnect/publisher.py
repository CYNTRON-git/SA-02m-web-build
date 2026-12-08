"""Appliances as WB devices on the local broker (docs/MQTT_TOPICS.md convention).

Topics, all retained, QoS 1 (docs/contracts/home-connect.md §3):

* `/devices/hc-<id>/meta` — `{"driver":"sa02m-homeconnect","title":{…},"type":…}`
  plus the legacy subtopics `/meta/name`, `/meta/driver`;
* `/devices/hc-<id>/controls/<name>` — the value; its `/meta` JSON
  (`type`, `readonly: true`, `order`, `units`, `title`) and subtopics
  `/meta/type`, `/meta/readonly` = `1`, `/meta/order`, `/meta/units`;
* `/devices/hc-<id>/meta/error` — `"r"` while the appliance is disconnected
  or the cloud stream is down, `""` when live (P2).

READ-ONLY: nothing is subscribed, no `/on` topic exists. Controls come only
from mapping.MAPPING. The publisher keeps the retained state it owns in a
cache and republishes all of it on every broker (re)connect, so a broker that
restarted without persistence gets the state back; while the event stream is
alive the daemon also re-sends the live appliances' control values on a
heartbeat (`republish_values`, main.VALUE_HEARTBEAT_S) so consumers that age
values do not call a quiet appliance stale.
"""

from __future__ import annotations

import json
import logging
import threading
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from . import constants as C
from . import mapping

log = logging.getLogger("sa02m_homeconnect.publisher")

# publish(topic, payload, retain) -> sent?
PublishFn = Callable[[str, str, bool], bool]


def device_topic(dev_id: str) -> str:
    return "/devices/%s" % dev_id


def control_topic(dev_id: str, control: str) -> str:
    return "/devices/%s/controls/%s" % (dev_id, control)


def _control_meta(control: mapping.Control) -> List[Tuple[str, str]]:
    blob: Dict[str, object] = {
        "type": control.wb_type,
        "readonly": True,
        "order": mapping.CONTROL_ORDER[control.name],
        "title": {"en": control.name},
    }
    subs = [("meta/type", control.wb_type), ("meta/readonly", "1"),
            ("meta/order", str(mapping.CONTROL_ORDER[control.name]))]
    if control.units:
        blob["units"] = control.units
        subs.append(("meta/units", control.units))
    return [("meta", json.dumps(blob, ensure_ascii=False, sort_keys=True))] + subs


def all_topics(dev_id: str) -> List[str]:
    """Every topic this client may have published for `dev_id` (the closed set
    a cleanup clears)."""
    base = device_topic(dev_id)
    topics = [base + "/meta", base + "/meta/name", base + "/meta/driver", base + "/meta/error"]
    for control in mapping.MAPPING:
        ctopic = control_topic(dev_id, control.name)
        topics.append(ctopic)
        topics.extend("%s/%s" % (ctopic, sub) for sub, _ in _control_meta(control))
    return topics


class Publisher:
    def __init__(self, publish: PublishFn) -> None:
        self._publish = publish
        self._lock = threading.Lock()
        self._retained: Dict[str, str] = {}
        self._control_meta_done: set = set()
        self._held: set[str] = set()

    def _held_topic(self, topic: str) -> bool:
        return topic.split("/", 3)[2] in self._held

    def _put(self, topic: str, payload: str) -> None:
        with self._lock:
            if self._retained.get(topic) == payload:
                return
            self._retained[topic] = payload
            if not self._held_topic(topic):
                self._publish(topic, payload, True)

    def announce(self, dev_id: str, title: str, appliance_type: str) -> None:
        base = device_topic(dev_id)
        blob: Dict[str, object] = {"driver": C.DRIVER, "title": {"en": title, "ru": title}}
        if appliance_type:
            blob["type"] = appliance_type
        self._put(base + "/meta", json.dumps(blob, ensure_ascii=False, sort_keys=True))
        self._put(base + "/meta/name", title)
        self._put(base + "/meta/driver", C.DRIVER)

    def set_control(self, dev_id: str, name: str, payload: str) -> None:
        control = mapping.CONTROLS.get(name)
        if control is None:
            raise ValueError("control %r is not in mapping.MAPPING" % name)
        ctopic = control_topic(dev_id, name)
        key = (dev_id, name)
        if key not in self._control_meta_done:
            for sub, value in _control_meta(control):
                self._put("%s/%s" % (ctopic, sub), value)
            self._control_meta_done.add(key)
        self._put(ctopic, payload)

    def apply(self, dev_id: str, updates: Iterable[mapping.Update]) -> List[str]:
        names = []
        for name, payload in updates:
            self.set_control(dev_id, name, payload)
            names.append(name)
        return names

    def set_error(self, dev_id: str, failing: bool) -> None:
        self._put(device_topic(dev_id) + "/meta/error", "r" if failing else "")

    def error_of(self, dev_id: str) -> Optional[str]:
        with self._lock:
            return self._retained.get(device_topic(dev_id) + "/meta/error")

    def clear_device(self, dev_id: str) -> None:
        """Forget old data and hold any new generation until MQTT cleanup."""
        prefix = device_topic(dev_id) + "/"
        with self._lock:
            self._held.add(dev_id)
            for topic in list(self._retained):
                if topic.startswith(prefix):
                    del self._retained[topic]
            self._control_meta_done = {k for k in self._control_meta_done if k[0] != dev_id}

    def finish_clear(self, dev_id: str) -> None:
        """Deletion PUBACKs arrived; a relinked device may advertise again."""
        prefix = device_topic(dev_id) + "/"
        with self._lock:
            self._held.discard(dev_id)
            for topic, payload in sorted(self._retained.items()):
                if topic.startswith(prefix):
                    self._publish(topic, payload, True)

    def published_controls(self, dev_id: str) -> List[str]:
        with self._lock:
            if dev_id in self._held:
                return []
            prefix = device_topic(dev_id) + "/controls/"
            return sorted({t[len(prefix):] for t in self._retained
                           if t.startswith(prefix) and "/" not in t[len(prefix):]})

    def republish_all(self) -> int:
        with self._lock:
            items = [(t, v) for t, v in sorted(self._retained.items()) if not self._held_topic(t)]
            for topic, payload in items:
                self._publish(topic, payload, True)
            return len(items)

    def republish_values(self) -> int:
        """Re-send the cached control VALUES of every appliance whose
        `meta/error` is `""` — the value heartbeat (main.VALUE_HEARTBEAT_S).
        An appliance flagged `"r"`, or not flagged yet, is skipped: its values
        are not known to be current, and a re-send would make them look fresh.
        Meta topics are never re-sent (nobody ages them)."""
        with self._lock:
            items = []
            for topic, payload in sorted(self._retained.items()):
                if not topic.startswith("/devices/"):
                    continue
                dev_id, sep, rest = topic[len("/devices/"):].partition("/controls/")
                if not sep or "/" in rest or "/" in dev_id or dev_id in self._held:
                    continue
                if self._retained.get(device_topic(dev_id) + "/meta/error") != "":
                    continue
                items.append((topic, payload))
            for topic, payload in items:
                self._publish(topic, payload, True)
            return len(items)
