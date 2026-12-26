"""Local file and ownership policy for configuration archive v2."""
from __future__ import annotations

from contextlib import contextmanager
import grp
import json
import os
from pathlib import Path
import pwd
import re
import stat

MAX_FILES = 1024
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
CHUNK = 64 * 1024
STATE_DIR = "/var/lib/sa02m-config-archive"


class ArchiveError(Exception):
    """Only a stable code crosses the privileged boundary."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


# No prefix grants. In particular the widget filter is not a grant to the
# production stand's directory, and no service gets its runtime state back.
FILES = {
    "/etc/sa02m_network.conf": "network",
    "/etc/sa02m_modem.conf": "network",
    "/etc/sa02m-modbus-mqtt.yaml": "mqtt",
    "/etc/sa02m-gateway.yaml": "mqtt",
    "/etc/sa02m-mqtt-opcua.conf": "mqtt",
    "/etc/sa02m-mqtt-snmp.conf": "mqtt",
    "/etc/sa02m_serial_profile.conf": "profiles",
    "/etc/sa02m/port-coordinator.json": "profiles",
    "/etc/sa02m_cpu.conf": "profiles",
    "/etc/sa02m_status_blocks.conf": "services",
    "/etc/sa02m_flasher.conf": "services",
    "/etc/sa02m_failure_monitor.conf": "services",
    "/etc/sa02m_userspace_watchdog.conf": "services",
    "/etc/sa02m-phase-energy.json": "services",
    "/etc/sa02m-rules/scenarios.json": "rules",
    "/etc/sa02m-rules/http-allow.json": "rules",
    "/etc/sa02m/location.json": "home",
    "/etc/sa02m-alice/location.json": "home",
    "/etc/sa02m-alice/sa02m-alice-client.conf": "home",
    "/etc/sa02m-alice/sa02m-alice-devices.conf": "home",
    "/etc/sa02m-alice-client.conf": "home",
    "/etc/sa02m-alice-devices.conf": "home",
    "/etc/sa02m-homekit/sa02m-homekit.conf": "home",
    "/etc/sa02m-homeconnect/sa02m-homeconnect.conf": "home",
    "/var/lib/sa02m-stand/devices_widgets.json": "widgets",
}
# Read per request or refreshed by the running service. All other files
# have at least one startup reader or require a service restart.
LIVE_PATHS = frozenset({
    "/etc/sa02m_status_blocks.conf",
    "/var/lib/sa02m-stand/devices_widgets.json",
    "/etc/sa02m-rules/scenarios.json",
    "/etc/sa02m-rules/http-allow.json",
})
MQTT_TEMPLATES = "/opt/sa02m-modbus-mqtt/templates"
# Pin the release's whole set. The bridge accepts both spellings for each
# device. A custom file must never shadow a factory template by either name.
FACTORY_TEMPLATES = frozenset({
    "config-example.json",
    "config-mp02-ahu.json",
    "config-mtdx62-mb.json",
    "config-pi02m.json",
    "config-wb-dali.json",
    "config-wb-dali3-diag.json",
    "config-wb-led-diag.json",
    "config-wb-led-fw-3.8.json",
    "config-wb-led.json",
    "config-wb-m1w2-buttons.json",
    "config-wb-m1w2_v3-multiple_w1.json",
    "config-wb-mai2-cc-fw-4.32.json",
    "config-wb-mai2-cc.json",
    "config-wb-mai6-fw-2.2.json",
    "config-wb-mai6-fw-2.4.json",
    "config-wb-mai6.json",
    "config-wb-mao4-20ma-fw-2.9.json",
    "config-wb-mao4-20ma.json",
    "config-wb-mao4-fw-2.9.json",
    "config-wb-mao4.json",
    "config-wb-map12e-fw2.json",
    "config-wb-map3e-fw2.json",
    "config-wb-map3et.json",
    "config-wb-map3ev.json",
    "config-wb-map6s-fw2.json",
    "config-wb-mcm8-fw-1.12.json",
    "config-wb-mcm8-hv.json",
    "config-wb-mcm8.json",
    "config-wb-mdm3-fw-2.12.json",
    "config-wb-mdm3.json",
    "config-wb-mio.json",
    "config-wb-mir_v3-fw-4.35.json",
    "config-wb-mir_v3.json",
    "config-wb-mr3.json",
    "config-wb-mr6c-diag.json",
    "config-wb-mr6c.json",
    "config-wb-mr6cu.json",
    "config-wb-mr6cv3.json",
    "config-wb-mrm2-mini-nc.json",
    "config-wb-mrm2-mini.json",
    "config-wb-mrwm2.json",
    "config-wb-ms_v2-fw-4.36.json",
    "config-wb-ms_v2.json",
    "config-wb-msw_v4.json",
    "config-wb-msw_v4_th.json",
    "config-wb-mwac2_ver2.json",
    "config-wb-ups-v3.json",
    "config-wbe2-i-ebus.json",
    "config-wbe2-i-opentherm-fw1.3.json",
    "config-wbe2-i-opentherm-fw1.4.json",
    "config-wbe2-i-opentherm-fw1.7.3.json",
    "config-wbe2-i-opentherm-fw1.93.json",
    "config-wbio-di-hvd-16.json",
    "config-wbio-di-hvd-8.json",
    "config-wbio-di-wd-14.json",
    "config-wbio-do-r10a-8.json",
    "config-wbio-do-r10r-4.json",
    "config-wbio-do-r1g-16.json",
    "config-wbio-do-ssr-8.json",
})
COLLECTIONS = {
    MQTT_TEMPLATES: ("templates", re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,248}\.json")),
    "/etc/network/interfaces.d": ("network", re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\.conf")),
    "/etc/sa02m-device-templates/user": ("templates", re.compile(r"[\w-][\w .-]{0,119}\.json")),
}
DIRS = {
    "/etc/sa02m-alice": (0o771, "root", "www-data"),
    "/etc/sa02m-homekit": (0o2750, "www-data", "sa02m-homekit"),
    "/etc/sa02m-homeconnect": (0o2750, "www-data", "sa02m-homeconnect"),
}
APP_DIRS = {*DIRS, "/etc/sa02m-device-templates/user", "/var/lib/sa02m-stand"}


def allowed_member(parent, name):
    if not COLLECTIONS[parent][1].fullmatch(name) or len(name.encode()) > 255:
        return False
    if parent == MQTT_TEMPLATES:
        short = re.sub(r"^(?:config-)+", "", name.lower())
        if ".." in name or short == ".json" or "config-" + short in FACTORY_TEMPLATES:
            return False
    return True


def group(path: str) -> str:
    if not isinstance(path, str):
        raise ArchiveError("E_PATH")
    if path in FILES:
        return FILES[path]
    parent, _, name = path.rpartition("/")
    if parent in COLLECTIONS and allowed_member(parent, name):
        return COLLECTIONS[parent][0]
    raise ArchiveError("E_PATH")


def ownership(root, mode, user, owner_group):
    if root != Path("/"):
        return mode, os.geteuid(), os.getegid()
    return mode, pwd.getpwnam(user).pw_uid, grp.getgrnam(owner_group).gr_gid


def new_file(root, path):
    category = group(path)
    parent = path.rpartition("/")[0]
    if path == "/etc/sa02m_flasher.conf":
        return ownership(root, 0o640, "root", "sa02m-flasher")
    if path == "/etc/sa02m-alice/sa02m-alice-devices.conf":
        try:
            return ownership(root, 0o640, "www-data", "sa02m-alice-devices")
        except KeyError:
            pass  # HomeKit has never been installed on this board.
    if parent == "/etc/sa02m-alice" and path.endswith(".conf"):
        return ownership(root, 0o660, "root", "www-data")
    if parent in DIRS:
        return ownership(root, 0o640, *DIRS[parent][1:])
    if category == "mqtt" and path.endswith(".yaml"):
        return ownership(root, 0o660, "root", "www-data")
    if category == "home":
        return ownership(root, 0o640, "root", "www-data")
    if category == "widgets" or path.endswith(("-snmp.conf", "-opcua.conf")):
        return ownership(root, 0o600, "root", "root")
    return ownership(root, 0o644, "root", "root")


def trusted_dir(info):
    return info.st_uid == os.geteuid() and not info.st_mode & 0o022


@contextmanager
def directory(root, path, *, create=False):
    """Pin each parent. Only a final application directory can be writable."""
    flags = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    prefix = ""
    try:
        for name in path.lstrip("/").split("/"):
            prefix += "/" + name
            try:
                child = os.open(name, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    yield None
                    return
                if path in (MQTT_TEMPLATES, "/var/lib/sa02m-stand"):
                    raise ArchiveError("E_PATH")
                mode, user, owner_group = DIRS.get(prefix, (0o755, "root", "root"))
                if prefix == STATE_DIR:
                    mode = 0o700
                _, uid, gid = ownership(root, mode, user, owner_group)
                os.mkdir(name, 0o700, dir_fd=fd)
                os.fsync(fd)
                child = os.open(name, flags, dir_fd=fd)
                try:
                    os.fchown(child, uid, gid)
                    os.fchmod(child, mode)
                    os.fsync(child)
                except BaseException:
                    os.close(child)
                    raise
            os.close(fd)
            fd = child
            info = os.fstat(fd)
            if not trusted_dir(info) and (prefix != path or path not in APP_DIRS):
                raise ArchiveError("E_PATH")
            if prefix == STATE_DIR and stat.S_IMODE(info.st_mode) != 0o700:
                raise ArchiveError("E_PATH")
        yield fd
    finally:
        os.close(fd)


def candidates(root):
    paths = list(FILES)
    for parent in COLLECTIONS:
        with directory(root, parent) as fd:
            if fd is None:
                continue
            with os.scandir(fd) as entries:
                for entry in entries:
                    if allowed_member(parent, entry.name):
                        paths.append(parent + "/" + entry.name)
                        if len(paths) > MAX_FILES + len(FILES):
                            raise ArchiveError("E_LIMIT")
    return sorted(paths)


def regular(path, *, dir_fd=None, private=False):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=dir_fd)
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
            (private and (info.st_uid != os.geteuid() or info.st_mode & 0o077))):
        os.close(fd)
        raise ArchiveError("E_PATH")
    return os.fdopen(fd, "rb")


def permissions(path, info):
    # Preserve local ownership for installed services. Never restore special
    # bits or turn a user-writable application file into a root-owned script.
    mode = stat.S_IMODE(info.st_mode)
    if path.startswith(MQTT_TEMPLATES + "/") and (mode != 0o644 or info.st_uid != os.geteuid()):
        raise ArchiveError("E_PATH")
    if mode & ~0o664:
        raise ArchiveError("E_PATH")
    if group(path) in ("network", "services", "profiles") and (
            info.st_uid != os.geteuid() or mode & 0o022):
        raise ArchiveError("E_PATH")
    return mode, info.st_uid, info.st_gid


def validate_content(path, stream, size, *, live=False):
    # MACs are controlled by the board, even when the archive is authentic.
    if path.startswith("/etc/network/interfaces.d/") and not live:
        if size > 65536:
            raise ArchiveError("E_LIMIT")
        offset = stream.tell()
        try:
            if re.search(rb"(?m)^[ \t]*hwaddress(?:[ \t]|$)", stream.read(size)):
                raise ArchiveError("E_FORMAT")
        finally:
            stream.seek(offset)
        return
    # Before the store split, a scenario document could also dispatch pending
    # notifications. Refuse those snapshots in both directions.
    if path.startswith(MQTT_TEMPLATES + "/") and not live:
        if size > 2 * 1024 * 1024:
            raise ArchiveError("E_LIMIT")
        offset = stream.tell()
        if not isinstance(json.loads(stream.read(size)), dict):
            raise ArchiveError("E_FORMAT")
        stream.seek(offset)
        return
    if path != "/etc/sa02m-rules/scenarios.json":
        return
    if size > 2 * 1024 * 1024:
        if live:
            return
        raise ArchiveError("E_LIMIT")
    offset = stream.tell()
    try:
        data = json.loads(stream.read(size))
    except (ValueError, RecursionError):
        # Recovery must work even when the live document was torn on disk.
        if live:
            return
        raise ArchiveError("E_FORMAT") from None
    finally:
        stream.seek(offset)
    if not isinstance(data, dict):
        if live:
            return
        raise ArchiveError("E_FORMAT")
    if data.get("notify_queue") or data.get("runs"):
        raise ArchiveError("E_FORMAT")
