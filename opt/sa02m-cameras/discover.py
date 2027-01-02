"""Inspect media advertised by one LAN camera. No streaming, auth or configuration writes."""
from __future__ import annotations

import base64
import errno
import json
from pathlib import Path
import re
import socket
import sys
import time
from xml.etree import ElementTree as ET

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import configure


MAX_PATHS = 6
MAX_BODY = 65536
MAX_HEADER = 8192
DEADLINE = 7
VIDEO = frozenset({"H264", "H265", "JPEG", "MJPEG", "MP4V-ES"})
HLS_AUDIO = frozenset({"OPUS", "AAC", "MPEG4-GENERIC", "MP4A-LATM"})
AUDIO = HLS_AUDIO | {"PCMA", "PCMU", "G726"}
MEDIA_NS = "http://www.onvif.org/ver10/media/wsdl"
SCHEMA_NS = "http://www.onvif.org/ver10/schema"


def _local(host):
    if sys.platform.startswith("linux"):
        # Read the kernel's actual interface addresses and subnet broadcasts.
        # This includes secondary IPs, unlike picking the default interface.
        with open("/proc/net/fib_trie", "rb") as stream:
            table = stream.read(1024 * 1024 + 1)
        if len(table) > 1024 * 1024 or b"host LOCAL" not in table:
            return True
        ip = host.encode()
        lines = table.splitlines()
        return any(line.split()[-1:] == [ip] and
                   (b" LOCAL" in following or b" BROADCAST" in following)
                   for line, following in zip(lines, lines[1:]))
    # Developer hosts without procfs. A local bind sends no packets.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.bind((host, 0))
        except OSError as exc:
            return exc.errno != errno.EADDRNOTAVAIL
        return True


def validate_host(host) -> bool:
    try:
        return (isinstance(host, str) and len(host) <= 15 and
                configure.private_host(host) == host and
                not host.endswith((".0", ".255")) and not _local(host))
    except (OSError, ValueError):
        return False


def _timeout(end):
    remaining = end - time.monotonic()
    if remaining <= 0:
        raise TimeoutError()
    return remaining


def _chunks(raw):
    data = bytearray()
    while raw:
        line, split, raw = raw.partition(b"\r\n")
        size = line.split(b";", 1)[0]
        if not split or not re.fullmatch(b"[0-9a-fA-F]{1,6}", size):
            raise ValueError()
        length = int(size, 16)
        if not length:
            return bytes(data)
        if raw[length:length + 2] != b"\r\n":
            raise ValueError()
        data.extend(raw[:length])
        raw = raw[length + 2:]
    raise ValueError()


def _exchange(host, port, request, deadline):
    """Raw IPv4 only. Never resolve DNS, consult proxies, follow redirects or send cookies."""
    end = min(deadline, time.monotonic() + 1.4)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(_timeout(end))
        sock.connect((host, port))
        sock.settimeout(_timeout(end))
        sock.sendall(request)
        buf = bytearray()
        while b"\r\n\r\n" not in buf:
            sock.settimeout(_timeout(end))
            part = sock.recv(4096)
            if not part or len(buf) > MAX_HEADER:
                raise ValueError()
            buf.extend(part)
        head, _, body = bytes(buf).partition(b"\r\n\r\n")
        if len(head) > MAX_HEADER or len(body) > MAX_BODY:
            raise ValueError()
        first, *lines = head.split(b"\r\n")
        protocol = rb"RTSP/1\.0" if port == 554 else rb"HTTP/1\.[01]"
        status = re.fullmatch(protocol + rb" ([0-9]{3})(?: .*)?", first)
        if not status:
            raise ValueError()
        code = int(status[1])
        if code != 200:
            return code, b""
        lengths = []
        chunked = False
        for line in lines:
            key, _, value = line.partition(b":")
            if key.lower() == b"content-length":
                if not re.fullmatch(rb"[0-9]{1,6}", value.strip()):
                    raise ValueError()
                lengths.append(int(value.strip()))
            if key.lower() == b"transfer-encoding":
                if port != 80 or value.strip().lower() != b"chunked":
                    raise ValueError()
                chunked = True
        if len(lengths) > 1 or (chunked and lengths):
            raise ValueError()
        target = lengths[0] if lengths else None
        if target is not None and target > MAX_BODY:
            raise ValueError()
        data = bytearray(body)
        while target is None or len(data) < target:
            sock.settimeout(_timeout(end))
            part = sock.recv(4096)
            if not part:
                break
            data.extend(part)
            if len(data) > MAX_BODY:
                raise ValueError()
        if target is not None and len(data) != target:
            raise ValueError()
        return code, _chunks(bytes(data)) if chunked else bytes(data)


def _uri_path(host, uri):
    prefix = "rtsp://" + host
    if not uri.startswith(prefix):
        return None
    path = uri[len(prefix):]
    if path.startswith(":554/"):
        path = path[4:]
    if not path.startswith("/"):
        return None
    src = prefix + ":554" + path
    return path if len(src) <= 256 and configure.SOURCE.fullmatch(src) else None


def _media_call(query, method, args=""):
    envelope = (f'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
                f'xmlns:trt="{MEDIA_NS}" xmlns:tt="{SCHEMA_NS}">'
                f'<s:Body><trt:{method}>{args}</trt:{method}></s:Body></s:Envelope>')
    raw = query(80, 'POST /onvif/media_service HTTP/1.1',
                f'Content-Type: application/soap+xml; charset=utf-8; action="{MEDIA_NS}/{method}"\r\n'
                f'Content-Length: {len(envelope)}\r\n', envelope)
    if not raw or b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper() or b"\0" in raw:
        return None
    try:
        return ET.fromstring(raw.decode("utf-8"))
    except (ValueError, ET.ParseError, LookupError):
        return None


def _onvif(host, query):
    response = _media_call(query, "GetProfiles")
    if response is None:
        return {}
    paths = {}
    for profile in response.findall(f".//{{{MEDIA_NS}}}Profiles")[:MAX_PATHS]:
        token = profile.get('token', '')
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", token):
            continue
        data = _media_call(query, "GetStreamUri",
                           "<trt:StreamSetup><tt:Stream>RTP-Unicast</tt:Stream>"
                           "<tt:Transport><tt:Protocol>RTSP</tt:Protocol></tt:Transport>"
                           "</trt:StreamSetup>"
                           f"<trt:ProfileToken>{token}</trt:ProfileToken>")
        if data is None:
            continue
        path = _uri_path(host, data.findtext(f".//{{{SCHEMA_NS}}}Uri", ""))
        if path:
            cfg = profile.find(f"{{{SCHEMA_NS}}}VideoEncoderConfiguration")
            paths[path] = {}
            if cfg is not None:
                for field in ("Width", "Height", "FrameRateLimit"):
                    item = cfg.findtext(f".//{{{SCHEMA_NS}}}{field}", "")
                    if re.fullmatch(r"[0-9]{1,5}", item):
                        paths[path][field] = int(item)
    return paths


class _Bits:
    """Bounded SPS fields. A truncated or unsupported SPS loses metadata only."""
    def __init__(self, data):
        self.bits = "".join(f"{byte:08b}" for byte in data)
        self.pos = 0

    def read(self, count=1):
        self.pos += count
        if self.pos > len(self.bits):
            raise ValueError()
        return int(self.bits[self.pos - count:self.pos], 2)

    def ue(self):
        start = self.pos
        while not self.read():
            if self.pos - start > 20:
                raise ValueError()
        zeros = self.pos - start - 1
        return (1 << zeros) - 1 + (self.read(zeros) if zeros else 0)


def _sps(encoded):
    data = base64.b64decode(encoded, validate=True)
    if not data or data[0] & 31 != 7 or len(data) > 1024:
        raise ValueError()
    bits = _Bits(data[1:].replace(b"\x00\x00\x03", b"\x00\x00"))
    profile = bits.read(8)
    bits.read(16)
    bits.ue()
    chroma = 1
    if profile in (100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135):
        chroma = bits.ue()
        if chroma > 3:
            raise ValueError()
        if chroma == 3 and bits.read():
            chroma = 0
        bits.ue()
        bits.ue()
        bits.read()
        if bits.read():  # Custom scaling lists are outside this lightweight reader.
            raise ValueError()
    bits.ue()
    order = bits.ue()
    if order == 0:
        bits.ue()
    elif order == 1:
        bits.read()
        bits.ue()
        bits.ue()
        count = bits.ue()
        if count > 255:
            raise ValueError()
        for _ in range(count):
            bits.ue()
    elif order != 2:
        raise ValueError()
    bits.ue()
    bits.read()
    width, height = 16 * (bits.ue() + 1), 16 * (bits.ue() + 1)
    frame_only = bits.read()
    height *= 2 - frame_only
    if not frame_only:
        bits.read()
    bits.read()
    if bits.read():
        width -= (bits.ue() + bits.ue()) * (2 if chroma in (1, 2) else 1)
        height -= (bits.ue() + bits.ue()) * (2 if chroma == 1 else 1) * (2 - frame_only)
    return width, height


def _profile(path, raw, hints):
    """Use RTSP's SDP as the authority for the actual video track."""
    lines = raw.decode("ascii", errors="replace").splitlines()
    if "v=0" not in lines:
        return None
    section = None
    video_payloads = []
    video_codecs = {}
    audio = None
    attributes = []
    payloads = set()
    for line in lines:
        if line.startswith("m="):
            parts = line[2:].split()
            section = None
            if len(parts) >= 4 and parts[2] == "RTP/AVP":
                payloads = {p for p in parts[3:] if re.fullmatch(r"[0-9]{1,3}", p) and int(p) <= 127}
                if parts[0] == "video" and not video_payloads:
                    section = "video"
                    video_payloads = [p for p in parts[3:] if p in payloads]
                elif parts[0] == "audio":
                    section = "audio"
        elif section:
            match = re.fullmatch(r"a=rtpmap:(\d{1,3}) ([a-zA-Z0-9_-]{1,28})/(\d{1,8})(/\d{1,3})?", line)
            if match and match[1] in payloads:
                codec = match[2].upper()
                if section == "audio":
                    # A separate HLS audio playlist is not served by the panel.
                    # Check every offered audio track, not just the first one.
                    if audio is None or codec in HLS_AUDIO:
                        audio = codec if codec in AUDIO else "UNKNOWN"
                elif codec != "H264" or (match[3] == "90000" and not match[4]):
                    video_codecs.setdefault(match[1], codec if codec in VIDEO else "UNKNOWN")
            if section == "video":
                attributes.append(line)
    payload = next((p for p in video_payloads if p in video_codecs), None)
    if payload is None:
        return None
    video = video_codecs[payload]
    width, height, fps = (hints.get(key) for key in ("Width", "Height", "FrameRateLimit"))
    for line in attributes:
        size = re.fullmatch("a=framesize:" + payload + r" (\d{1,5})[-x](\d{1,5})", line)
        rate = re.fullmatch(r"a=framerate: *(\d{1,3}(?:\.\d{1,3})?)", line)
        if size:
            width, height = int(size[1]), int(size[2])
        if rate:
            fps = float(rate[1])
        if video == "H264" and line.startswith("a=fmtp:" + payload + " "):
            sps = re.search(r"sprop-parameter-sets=([a-zA-Z0-9+/=]{1,1368}),", line)
            if sps:
                try:
                    width, height = _sps(sps[1])
                except ValueError:
                    pass
    if not (width and height and 0 < width <= 16384 and 0 < height <= 16384):
        width = height = None
    # SPS timing is deliberately omitted: it can differ from the encoded cadence.
    return dict(path=path, codec=video, width=width, height=height,
                fps=fps if fps and 0 < fps <= 240 else None,
                audio=audio, supported=(video == "H264" and audio not in HLS_AUDIO))


def discover(host: str) -> dict:
    result = dict(host="", name="", profiles=[], recommended="", error=None)
    if not validate_host(host):
        return dict(result, error="invalid_host")
    result["host"] = host
    end = time.monotonic() + DEADLINE
    failures = set()

    def query(port, first_line, headers, body=""):
        request = (f"{first_line}\r\nHost: {host}\r\nConnection: close\r\n"
                   f"{headers}\r\n{body}").encode("ascii")
        try:
            code, data = _exchange(host, port, request, end)
        except TimeoutError:
            failures.add("timeout")
        except OSError:
            failures.add("unavailable")
        except ValueError:
            failures.add("no_profiles")
        else:
            if code == 200:
                return data
            failures.add("auth_required" if code in (401, 403) else "no_profiles")
        return b""

    page = query(80, "GET / HTTP/1.1", "Accept: text/html\r\n").decode("ascii", errors="replace")
    if "luckfox-ultraw" in page.lower():
        result["name"] = "Luckfox Ultra W"
    paths = {}
    for url in re.findall(r"""rtsp://[^\s<>"']+""", page):
        path = _uri_path(host, url)
        if path:
            paths.setdefault(path, {})
            if len(paths) >= MAX_PATHS:
                break
    if not paths and "auth_required" not in failures:
        paths = _onvif(host, query)
    if not paths:
        paths = {"/live/1": {}, "/live/0": {}}
    for path, hints in paths.items():
        if time.monotonic() >= end:
            failures.add("timeout")
            break
        sdp = query(554, f"DESCRIBE rtsp://{host}:554{path} RTSP/1.0",
                    "CSeq: 1\r\nAccept: application/sdp\r\n")
        profile = _profile(path, sdp, hints)
        if profile:
            result["profiles"].append(profile)
    usable = [p for p in result["profiles"] if p["supported"]]
    if usable:
        # Leave the recorder's main stream available only by explicit selection.
        alternatives = [p for p in usable if p["path"] != "/live/0"]
        if alternatives:
            chosen = min(alternatives, key=lambda p: (
                p["path"] != "/live/1", (p["width"] or 32768) * (p["height"] or 32768)))
            result["recommended"] = chosen["path"]
    elif result["profiles"]:
        result["error"] = "unsupported_codec"
    else:
        for code in ("auth_required", "timeout", "no_profiles", "unavailable"):
            if code in failures:
                result["error"] = code
                break
        result["error"] = result["error"] or "no_profiles"
    return result


if __name__ == "__main__":
    print(json.dumps(discover(sys.stdin.read(32)), allow_nan=False))
