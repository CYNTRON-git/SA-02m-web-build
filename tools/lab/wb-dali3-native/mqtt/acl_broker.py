"""Loopback-only disposable ACL broker for tests, not an installer or broker client for SA."""
import base64
import hashlib
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import time

KNOWN_TEST_BUILD = "/tmp/sa02m-mosquitto-stand-20261208/source/src/mosquitto"


def broker_binary():
    value = os.environ.get("DALI_TEST_MOSQUITTO")
    return value or (KNOWN_TEST_BUILD if Path(KNOWN_TEST_BUILD).is_file() else shutil.which("mosquitto"))


def acl_text(ids, instance_id="sa02m"):
    """Generate an exact ACL for one independent instance, no unbounded write wildcard."""
    names = list(ids)
    if not names or len(names) != len(set(names)) or len(names) > 192:
        raise ValueError("invalid test light set")
    for item in [*names, instance_id]:
        if not isinstance(item, str) or not re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+){0,3}", item) or len(item) > 48:
            raise ValueError("unsafe test id")
    prefix = "/cyntron/dali/v1/" + instance_id
    by_role = {"daemon": ["topic write " + prefix + "/availability"],
               "operator": ["topic read " + prefix + "/availability"],
               "viewer": ["topic read " + prefix + "/availability"]}
    for name in names:
        rpc = prefix + "/" + name
        dev = "/devices/" + name
        for role, permission in (("daemon", "write"), ("operator", "read"), ("viewer", "read")):
            by_role[role] += [f"topic {permission} {dev}/#", f"topic {permission} {rpc}/observation"]
        for key in ("prepare", "commit"):
            by_role["daemon"].append(f"topic read {rpc}/{key}")
            by_role["operator"].append(f"topic write {rpc}/{key}")
        by_role["daemon"].append(f"topic write {rpc}/reply")
        by_role["operator"].append(f"topic read {rpc}/reply")
    return "".join("user " + role + "\n" + "\n".join(rules) + "\n\n" for role, rules in by_role.items())


class IsolatedBroker:
    """Starts one new private broker on loopback; refuses remote/supplied ports and root."""
    def __init__(self, ids, instance_id="sa02m"):
        self._acl_text = acl_text(ids, instance_id)
        self._secrets = {role: secrets.token_hex(24) for role in ("daemon", "operator", "viewer")}
        self._dir = self._proc = self._log = None
        self.port = None

    def __enter__(self):
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            raise RuntimeError("run the isolated broker as an unprivileged user")
        binary = broker_binary()
        if not binary:
            raise RuntimeError("Mosquitto test binary unavailable")
        self._dir = tempfile.TemporaryDirectory(prefix="dali-mqtt-loopback-")
        path = Path(self._dir.name)
        try:
            # This workspace's explicitly no-TLS test binary accepts plaintext random
            # test passwords only. Every other binary defaults to salted PBKDF2-SHA512.
            plain = os.path.realpath(binary) == KNOWN_TEST_BUILD
            pw = []
            for name, password in self._secrets.items():
                if plain:
                    encoded = password
                else:
                    salt = secrets.token_bytes(12)
                    hashed = hashlib.pbkdf2_hmac("sha512", password.encode(), salt, 20000)
                    b64 = lambda b: base64.b64encode(b).decode("ascii")
                    encoded = f"$7$20000${b64(salt)}${b64(hashed)}"
                pw.append(name + ":" + encoded)
            secret_file = path / "passwords"
            secret_file.write_text("\n".join(pw) + "\n", encoding="ascii")
            secret_file.chmod(0o600)
            (path / "acl").write_text(self._acl_text, encoding="ascii")
            (path / "acl").chmod(0o600)
            with socket.socket() as reservation:
                reservation.bind(("127.0.0.1", 0))
                self.port = reservation.getsockname()[1]
            conf = path / "mosquitto.conf"
            conf.write_text(f"listener {self.port} 127.0.0.1\nallow_anonymous false\n"
                            f"password_file {secret_file}\nacl_file {path / 'acl'}\n"
                            "persistence false\nmax_packet_size 16384\n", encoding="utf-8")
            self._log = (path / "broker.log").open("w+")
            self._proc = subprocess.Popen([binary, "-c", str(conf)], stdin=subprocess.DEVNULL,
                                          stdout=self._log, stderr=subprocess.STDOUT)
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                if self._proc.poll() is not None:
                    raise RuntimeError("private MQTT broker failed to start")
                try:
                    with socket.create_connection(("127.0.0.1", self.port), timeout=.15):
                        return self
                except OSError:
                    time.sleep(.025)
            raise RuntimeError("private MQTT broker setup timed out")
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def client(self, role, *, connected=False, v5=True):
        import paho.mqtt.client as mqtt
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="dali-test-"+secrets.token_hex(6),
                        clean_session=None if v5 else True, protocol=mqtt.MQTTv5 if v5 else mqtt.MQTTv311,
                        reconnect_on_failure=False)
        if role is not None:  # None only to verify anonymous admission is rejected
            c.username_pw_set(role, self._secrets[role])
        if connected:
            c.connect("127.0.0.1", self.port, **({"clean_start": True} if v5 else {}))
            c.loop_start()
        return c

    def __exit__(self, *_exc):
        if self._proc is not None:
            self._proc.terminate()
            try:
                self._proc.wait(3)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait(2)
        if self._log:
            self._log.close()
        if self._dir:
            self._dir.cleanup()
