"""Local state projection. Never treat retained commands as new requests."""
import asyncio
import logging
import re
import time

TOPIC = re.compile(r"/sa02m-radio/((?:zb|zw|mt)_[a-f0-9]{16}_[0-9]{1,3})/controls/(power|brightness)/on")
LWT = "/devices/zb_coordinator/meta/error"


class Bridge:
    def __init__(self, dispatch, changed, generation, port=1883):
        import paho.mqtt.client as mqtt

        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, protocol=mqtt.MQTTv5)
        self.client.will_set(LWT, "r", retain=True)
        self.client.reconnect_delay_set(1, 30)
        self.client.max_queued_messages_set(512)
        self.client.on_connect = self.connected
        self.client.on_message = self.message
        self.loop = asyncio.get_running_loop()
        self.dispatch, self.changed = dispatch, changed
        self.started = time.monotonic()
        self.known = {}
        self.reset = True
        self.pending = {}
        self.generation = generation
        self.queues = {k: asyncio.Queue(maxsize=8) for k in ("zb", "zw", "mt")}
        self.client.connect_async("127.0.0.1", port, 30)
        self.client.loop_start()

    def connected(self, client, userdata, flags, reason, props):
        if not reason.is_failure:
            from paho.mqtt.client import SubscribeOptions
            client.subscribe("/sa02m-radio/+/controls/+/on",
                             options=SubscribeOptions(retainAsPublished=True, retainHandling=2))
            self.loop.call_soon_threadsafe(self.replay)

    def replay(self):
        self.reset = True
        self.changed()

    def message(self, client, userdata, msg):
        stamp = time.monotonic()
        match = TOPIC.fullmatch(msg.topic)
        if not match or msg.retain or not re.fullmatch(rb"(0|[1-9][0-9]{0,2})(?:\.0+)?", msg.payload[:16]) or len(msg.payload) > 12:
            return
        mid, tag = match.groups()
        # Capture the owner's integer epoch on ingress, before scheduling.
        # The event loop handoff and the FIFO share one age budget.
        owner = mid.partition("_")[0]
        receipt = (stamp, self.generation(owner))
        req = dict(action="set", id=mid, control=tag, value=int(float(msg.payload)))
        self.loop.call_soon_threadsafe(self.accept, req, receipt)

    def accept(self, req, receipt=None):
        owner = req["id"].partition("_")[0]
        now, current = time.monotonic(), self.generation(owner)
        stamp, generation = receipt if receipt is not None else (now, current)
        if now - stamp > 3 or generation != current:
            logging.warning("radio command expired before enqueue")
            return
        queue = self.queues[owner]
        try:
            queue.put_nowait((stamp, generation, req))
        except asyncio.QueueFull:
            logging.warning("radio command queue full")
            return
        if owner not in self.pending or self.pending[owner].done():
            self.pending[owner] = asyncio.create_task(self.drain(owner, queue))

    async def drain(self, owner, queue):
        while not queue.empty():
            stamp, generation, req = queue.get_nowait()
            if time.monotonic() - stamp > 3 or self.generation(owner) != generation:
                logging.warning("radio command expired")
                continue
            reply = await self.dispatch(req)
            if not reply["ok"]:
                logging.warning("radio command: %s", reply["error"])

    def publish(self, rows, online, pulse):
        if not self.client.is_connected():
            return
        publish = self.client.publish
        current = {row["id"]: row for row in rows}
        if self.reset:
            publish(LWT, "" if online else "r", retain=True)
        for key in self.known.keys() - current.keys():
            root = f"/devices/{key}"
            publish(root + "/meta/error", "r", retain=True)
            for tag in self.known[key]["values"]:
                publish(root + "/controls/" + tag, "", retain=True)
        for key, row in current.items():
            root = f"/devices/{key}"
            old = self.known.get(key, {})
            if self.reset or old.get("online") != row["online"]:
                publish(root + "/meta/error", "" if row["online"] else "r", retain=True)
            if row["online"] and (pulse or self.reset or not old.get("online")):
                publish(root + "/controls/uptime_s", int(time.monotonic() - self.started))
            for tag in old.get("values", {}).keys() - row["values"].keys():
                publish(root + "/controls/" + tag, "", retain=True)
            for tag, val in row["values"].items():
                if self.reset or (row["online"] and not old.get("online")) or old.get("observed", {}).get(tag) != row["observed"][tag]:
                    publish(root + "/controls/" + tag, str(val), retain=True)
        if getattr(self, "online", None) != online:
            publish(LWT, "" if online else "r", retain=True)
        self.online = online
        self.known = current
        self.reset = False

    def close(self):
        self.client.publish(LWT, "r", retain=True)
        self.client.disconnect()
        self.client.loop_stop()
