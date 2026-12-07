"""In-place device-document reload: watch, retained grace, subscription diff.

A binding edit used to apply by restarting the whole unit, which cost the
account a 60–150 s window with ZERO devices (the Socket.IO session went down
with the process). The registry could already `reload()` in place; what was
missing is a trigger, a subscription diff, and retained handling for the
topics a reload newly subscribes.

The trigger is a stat change in the device document or its bridge YAML inputs,
polled by the watchdog that already re-reads client_enabled() every second. It needs no new
verb, no signal semantics, no unit change and no sudoers change — and it
covers EVERY writer (the CGI, a hand edit, an offline restore), not just one
caller. Rationale and the rejected alternatives: the 1.0.6.19 plan; the seam
this module keeps is homed in docs/contracts/alice-mqtt-mapping.md.

Nothing here imports main.py, so every unit is independently testable.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Dict, Iterable, Optional, Set, Tuple

from ..common.config_store import file_fingerprint as devices_fingerprint
from ..config import inventory, scene_devices


class DevicesWatcher:
    """Watch the device document and the source of its hardware write permissions."""

    def __init__(self, path: str) -> None:
        self._path = path
        # Seed at construction so a quiet first tick does not report a change.
        self._fp = self._fingerprint()

    def _fingerprint(self):
        return devices_fingerprint(self._path), inventory.bridge_config_fingerprint()

    @property
    def path(self) -> str:
        return self._path

    def changed(self) -> bool:
        """True when the document changed since the last call.

        The new fingerprint is COMMITTED BEFORE the caller loads the document.
        That ordering is load-bearing: a write landing during the load is then
        seen again on the next tick — one redundant reload, never a missed one.
        Load-then-commit would record the new fingerprint while holding the old
        document and miss that write permanently.
        """
        fp = self._fingerprint()
        previous, self._fp = self._fp, fp
        return fp != previous

    def arm(self) -> None:
        """Re-baseline without acting — used on the connect path, which
        subscribes from the document it just fingerprinted."""
        self.changed()


class RulesExposureWatcher:
    """Polls the scenario store for a change to the EXPOSED-SCENE projection.

    Sibling of `DevicesWatcher` with a second stage. The scenario store is
    written by the cloud channel for reasons that have nothing to do with
    Alice (a `library` edit, `vars`, a `mode` action), and rebuilding the
    catalogue for each of those would churn the account's device list for
    nothing. So: one `os.stat` per tick as before, and ONLY when that moves
    do we parse the document and compare
    `scene_devices.exposure_fingerprint`. Run records cost nothing either
    way — since 1.0.6.41 they live in the sibling journal, which this path
    never stats.

    Yandex profile only — the cloud profile lists no scene devices (F4), so
    the cloud unit constructs no watcher. The HomeKit bridge builds its own
    with `fingerprint=scene_devices.homekit_exposure_fingerprint` (every scene
    row matters there: ticking lives in the device document, not the store).
    """

    def __init__(self, path: Optional[str] = None,
                 load: Optional[Callable[[str], Dict[str, Any]]] = None,
                 fingerprint: Optional[Callable[[Any], Tuple[Any, ...]]] = None) -> None:
        self._path = scene_devices.rules_store_path() if path is None else path
        self._load = load or scene_devices.load_rules_doc
        self._fingerprint = fingerprint or scene_devices.exposure_fingerprint
        # Seed both stages at construction so a quiet first tick is not a change.
        self._fp = devices_fingerprint(self._path) if self._path else None
        self._exposure = self._read_exposure()

    @property
    def path(self) -> str:
        return self._path

    def _read_exposure(self) -> Tuple[Any, ...]:
        """The projection the catalogue depends on; never raises — this runs
        on the watchdog tick and a hand-broken store must not kill the loop.
        A store we cannot read projects nothing, which is what the catalogue
        build does with it too (one behaviour, not two)."""
        if not self._path:
            return ()
        try:
            return self._fingerprint(self._load(self._path))
        except Exception as exc:
            log = logging.getLogger("sa02m_alice.client")
            log.error("scenario store unreadable for exposure watch: %s", exc)
            return ()

    def changed(self) -> bool:
        """True when the set/name/room of the scenes exposed to Alice moved.

        Same commit-before-load ordering as `DevicesWatcher.changed` and for
        the same reason: a write landing during our read is seen again on the
        next tick — one redundant reload, never a missed one.
        """
        if not self._path:
            return False
        fp = devices_fingerprint(self._path)
        previous, self._fp = self._fp, fp
        if fp == previous:
            return False
        exposure = self._read_exposure()
        was, self._exposure = self._exposure, exposure
        return exposure != was

    def arm(self) -> None:
        """Re-baseline without acting — the connect path rebuilds the
        catalogue itself and must not reload again on the next tick."""
        self.changed()


class RetainedGrace:
    """Per-topic window in which a retained message is cached, never reported.

    The connect path has a single global window (~1 s after subscribe). A
    reload subscribes new topics in steady state, where that flag is off, so
    without this the retained burst of every added topic would be reported as
    a change — a burst of events that never happened, and a violation of the
    1.0.6.16 rule (cache retained, never report it).
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._until: Dict[str, float] = {}

    def arm(self, topics: Iterable[str], window_s: float) -> None:
        deadline = self._clock() + float(window_s)
        with self._lock:
            for topic in topics:
                # Re-arming just extends the window — a redundant reload is safe.
                self._until[topic] = deadline

    def suppress(self, topic: str) -> bool:
        """True while `topic` is inside its grace window. Prunes on access, so
        the map cannot grow past the topics currently armed."""
        now = self._clock()
        with self._lock:
            if not self._until:
                return False
            expired = [t for t, until in self._until.items() if until <= now]
            for t in expired:
                del self._until[t]
            return topic in self._until

    def armed_count(self) -> int:
        with self._lock:
            return len(self._until)


def apply_reload(
    registry: Any,
    mqtt: Any,
    grace: RetainedGrace,
    *,
    window_s: float,
    log: logging.Logger,
) -> Tuple[Set[str], Set[str]]:
    """Re-read the device document and diff the MQTT subscriptions.

    Returns (added, removed) topic sets — empty when nothing changed or when
    the document could not be loaded. `mqtt` is duck-typed (subscribe /
    unsubscribe) so tests can pass a fake.
    """
    managed = callable(getattr(type(mqtt), "managed_topics", None))
    # A bridge-only change can alter the registry's desired topics BEFORE
    # reload(). Compare to the real link's prior managed subscriptions.
    old: Set[str] = mqtt.managed_topics() if managed else set(registry.subscribe_topics())
    try:
        registry.reload()
    except Exception as exc:
        # DeviceRegistry.reload() assigns the freshly loaded document FIRST, so
        # a corrupt (hand-edited) file leaves the previous document and every
        # index untouched. Keep serving it — but never silently: a reload that
        # stopped working must be visible in the journal.
        log.error("device document reload failed, keeping the previous set: %s", exc)
        return set(), set()

    new: Set[str] = mqtt.desired_topics() if managed else set(registry.subscribe_topics())
    subscribe = mqtt.subscribe_managed if managed else mqtt.subscribe
    unsubscribe = mqtt.unsubscribe_managed if managed else mqtt.unsubscribe
    added = new - old
    removed = old - new

    for topic in sorted(removed):  # sorted() for deterministic assertions only
        try:
            result = unsubscribe(topic)
            if managed and result[0] != 0:
                log.warning("MQTT unsubscribe refused for %s (rc=%s)", topic, result[0])
        except Exception as exc:
            log.error("unsubscribe failed for %s: %s", topic, exc)

    if added:
        # ARM BEFORE SUBSCRIBE. The broker can deliver the retained burst on
        # the paho thread before subscribe() even returns here; arming after
        # would let those messages be reported as state changes.
        grace.arm(added, window_s)
        for topic in sorted(added):
            try:
                result = subscribe(topic, qos=1)
                if managed and result[0] != 0:
                    log.warning("MQTT subscribe refused for %s (rc=%s)", topic, result[0])
            except Exception as exc:
                log.error("subscribe failed for %s: %s", topic, exc)

    if added or removed:
        log.info(
            "device document reloaded: +%d/-%d topics", len(added), len(removed)
        )
    return added, removed
