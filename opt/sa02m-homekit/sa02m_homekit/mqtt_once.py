"""Bounded QoS1 command session: never reconnect a client that has issued a command.

This file is also shipped in Rules: either optional service can be installed
on its own. Keep the two transport copies equivalent.
"""
from __future__ import annotations

import socket
import time

ACK = "broker_ack"
BLOCKED = "not_admitted"
UNKNOWN = "delivery_unconfirmed"
ACK_WINDOW_S = 0.5


def _client():
    import paho.mqtt.client as mqtt

    kwargs = {"clean_session": True, "reconnect_on_failure": False}
    if hasattr(mqtt, "CallbackAPIVersion"):
        return mqtt.Client(mqtt.CallbackAPIVersion.VERSION1, **kwargs)
    return mqtt.Client(**kwargs)


def send_once(host, port, topic, payload, *, submit, client_factory=None, timeout=ACK_WINDOW_S):
    """submit(operation) is an atomic admission check immediately before send.

    The owner performs its own epoch check again before crediting the result.
    ACK is a broker transport receipt; it is not a physical readback or, in
    MQTT 3.1.1, proof that a broker ACL authorized the command.
    """
    client = None
    attempted = False
    try:
        client = (client_factory or _client)()
        if not callable(getattr(client, "socket", None)):
            return BLOCKED
        # In the pinned Paho 1.6.1 there is no public timeout setter; its
        # socket uses this field. Do not start an unbounded replacement after
        # a torn install with a mqtt implementation that exposes neither.
        if hasattr(type(client), "connect_timeout"):
            client.connect_timeout = timeout
        elif hasattr(client, "_connect_timeout"):
            client._connect_timeout = timeout
        else:
            return BLOCKED
        connack = []
        client.on_connect = lambda _c, _u, _f, rc, *_x: connack.append(rc == 0)
        deadline = time.monotonic() + timeout
        if client.connect(host, port, keepalive=10) != 0:
            return BLOCKED

        def until(check):
            while not check():
                seconds = min(0.04, deadline - time.monotonic())
                if seconds <= 0 or client.loop(timeout=seconds) != 0:
                    return False
            return True

        if not until(lambda: bool(connack)) or connack != [True] or time.monotonic() >= deadline:
            return BLOCKED

        def issue():
            nonlocal attempted
            if time.monotonic() >= deadline:
                return None
            attempted = True
            return client.publish(topic, payload, qos=1, retain=False)

        info = submit(issue)
        if not attempted:
            return BLOCKED
        if info is None or info.rc != 0:
            return UNKNOWN
        return ACK if until(info.is_published) else UNKNOWN
    except (ImportError, AttributeError, TypeError, ValueError, OSError, RuntimeError):
        return UNKNOWN if attempted else BLOCKED
    finally:
        if client is not None and callable(getattr(client, "socket", None)):
            # Do not flush Paho's outbound queue on a timeout. This socket
            # and this single-use client will not be put through reconnect.
            sock = client.socket()
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                finally:
                    try:
                        sock.close()
                    except OSError:
                        pass
