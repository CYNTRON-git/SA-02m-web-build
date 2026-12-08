#!/usr/bin/env python3
"""Real private MQTT 5 broker/clients -> actual MQTT service -> engine -> synthetic DALI.

Starts its own disposable, ACL-protected, loopback-only broker. Accepts no
arguments pointing to an existing broker, COM port, or physical gateway.
"""
import json
from pathlib import Path
import sys
import threading
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "mqtt"))
from acl_broker import IsolatedBroker
from dali_mqtt import DaliMqttService, Light, PahoBridge
from dali_scenarios import qualify, require, rig
from sa02m_dali_engine import DaliError


class Inbox:
    def __init__(self):
        self.condition = threading.Condition()
        self.rows = []
        self.ready = threading.Event()
        self.connected = threading.Event()

    def install(self, client):
        def online(_client, _ud, _flags, reason, _props):
            if not reason.is_failure:
                self.connected.set()

        def suback(_client, _ud, _mid, reasons, _props):
            if reasons and all(not x.is_failure for x in reasons):
                self.ready.set()

        def recv(_client, _ud, message):
            with self.condition:
                self.rows.append((message.topic, bytes(message.payload)))
                self.condition.notify_all()

        client.on_connect, client.on_subscribe, client.on_message = online, suback, recv

    def mark(self):
        with self.condition:
            return len(self.rows)

    def json_message(self, start, topic, **wanted):
        deadline = time.monotonic() + 3.0
        with self.condition:
            while True:
                for key, raw in self.rows[start:]:
                    if key == topic:
                        doc = json.loads(raw)
                        if isinstance(doc, dict) and all(doc.get(k) == v for k, v in wanted.items()):
                            return doc
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RuntimeError(f"broker observation timeout: {topic}, expected {wanted}")
                self.condition.wait(remaining)

    def has_reply(self, start, topic, label, statuses):
        with self.condition:
            for path, raw in self.rows[start:]:
                if path == topic:
                    doc = json.loads(raw)
                    if doc.get("id") == label and doc.get("status") in statuses:
                        return True
            return False


def publish(client, topic, doc, *, retain=False):
    packet = client.publish(topic, json.dumps(doc, separators=(",", ":")), qos=1, retain=retain)
    packet.wait_for_publish(timeout=2)
    require(packet.rc == 0 and packet.is_published(), "MQTT transport did not publish")


def run():
    model, lease, engine = rig()
    for bus in (1, 2, 3):
        qualify(engine, bus)
    lights = [Light(name, bus, 9) for name, bus in (("bench_a", 1), ("bench_b", 2), ("bench_c", 3))]
    ids = [x.device_id for x in lights]
    service = DaliMqttService(engine, lights, enable_commands=True, instance_id="lab",
                              fresh_seconds=30, trusted_error_type=DaliError)
    results = []
    with IsolatedBroker(ids, instance_id="lab") as broker:
        daemon = broker.client("daemon")
        operator = broker.client("operator")
        inbox = Inbox()
        inbox.install(operator)
        bridge = PahoBridge(service, daemon, command_acl_verified=True)
        started = False
        try:
            # This script only receives freshly generated credentials and a port of
            # its OWN subprocess. Neither the shared factory broker nor UART is opened.
            operator.connect("127.0.0.1", broker.port, clean_start=True)
            operator.loop_start()
            require(inbox.connected.wait(3), "private operator client did not connect")
            subs = [(service.topic(i, leaf), 0) for i in ids for leaf in ("reply", "observation")]
            rc, _ = operator.subscribe(subs)
            require(rc == 0 and inbox.ready.wait(3), "operator subscriptions not admitted")
            bridge.start()
            started = True
            daemon.connect("127.0.0.1", broker.port, clean_start=True)
            daemon.loop_start()
            require(bridge.ready.wait(3), "private daemon subscriptions not admitted")
            for name, level in zip(ids, (21, 87, 184)):
                begin = inbox.mark()
                require(bridge.refresh(name), f"refresh not admitted: {name}")
                inbox.json_message(begin, service.topic(name, "observation"), quality="observed", level=level)
            results.append("three independent bus/address pairs observed on broker topics")
            require(bridge.arm(), "command grant refused for isolated ACL MQTT5 session")

            def prepare(name, label, level):
                begin = inbox.mark()
                publish(operator, service.topic(name, "prepare"), {"id": label, "level": level})
                ch = inbox.json_message(begin, service.topic(name, "reply"), id=label, status="challenge")
                return {"id": label, "level": level, "epoch": ch["epoch"], "nonce": ch["nonce"]}

            def commit(name, body, status, *, actual=None):
                begin = inbox.mark()
                publish(operator, service.topic(name, "commit"), body)
                receipt = inbox.json_message(begin, service.topic(name, "reply"), id=body["id"], status=status)
                if actual is not None:
                    require(receipt.get("actual") == actual, "reply lost the independent observed level")
                return begin

            # Never expose a remembered /on write; also, live retained commands must
            # not actuate on a v5 RAP-preserving command subscription. The independent
            # challenge is a same-publisher/same-subscriber processing barrier.
            good = prepare("bench_b", "good_run02", 135)
            beforex = inbox.mark()
            publish(operator, service.topic("bench_b", "commit"), good, retain=True)
            bad = prepare("bench_a", "lost_run03", 109)
            require(not inbox.has_reply(beforex, service.topic("bench_b", "reply"), good["id"],
                                        {"accepted", "confirmed", "effect_unknown"}), "live retained command changed run")
            require(all(r["op"] != "set" for r in model.accepted), "retained command reached DALI")
            results.append("live retained command with a current challenge did not enqueue DAPC")
            # The ignored retained packet did not consume a challenge; this fresh
            # non-retained transmission must perform precisely one DAPC + one query.
            mark = commit("bench_b", good, "confirmed", actual=135)
            inbox.json_message(mark, service.topic("bench_b", "observation"), quality="observed", level=135)
            require([model.buses[x].levels[9] for x in (1, 2, 3)] == [21, 135, 184],
                    "unexpected neighboring effect")
            commands = len(model.accepted)
            commit("bench_b", good, "invalid_grant")
            require(len(model.accepted) == commands, "duplicate command caused a second bus transfer")
            results.append("address 9 on bus 2 confirmed by query; neighbors unchanged; duplicate ignored")

            model.fault(3, "mismatch", match="set")
            mismatch = prepare("bench_c", "fade_run04", 204)
            mark = commit("bench_c", mismatch, "readback_mismatch", actual=184)
            inbox.json_message(mark, service.topic("bench_c", "observation"), quality="observed", level=184)
            results.append("requested 204, observed 184: typed mismatch not confirmed")

            model.fault(1, "ack_lost", match="set")
            mark = commit("bench_a", bad, "effect_unknown")
            inbox.json_message(mark, service.topic("bench_a", "observation"), quality="effect_unknown", level=None)
            model.sleep(1)
            require([model.buses[x].levels[9] for x in (1, 2, 3)] == [109, 135, 184],
                    "lost-ACK model did not include a possible effect")
            require(sum(r["op"] == "set" for r in model.accepted) == 3, "an uncertain command retried")
            results.append("lost FC16 ACK: simulated gear changed but MQTT reported unknown, no retry")
        finally:
            joined = bridge.stop() if started else True
            for client in (daemon, operator):
                client.disconnect()
                client.loop_stop()
            require(joined, "MQTT worker did not stop")

    return {"verdict": "BROKER_SIM_PASS", "mqtt": "MQTT5/Paho/launch-owned private Mosquitto with ACL",
            "backend": "candidate DaliEngine + independent in-memory WB-DALI3 queue",
            "hardware": "NOT_TESTED", "checks": results,
            "accepted_fc16": len(model.accepted), "dapc": sum(r["op"] == "set" for r in model.accepted)}


if __name__ == "__main__":
    if len(sys.argv) != 1:
        raise SystemExit("mqtt_chain does not accept connection/device arguments")
    try:
        print(json.dumps(run(), indent=2))
    except Exception as exc:
        print(json.dumps({"verdict": "BROKER_SIM_FAIL", "hardware": "NOT_TESTED",
                          "reason": f"{type(exc).__name__}: {exc}"}))
        sys.exit(1)

