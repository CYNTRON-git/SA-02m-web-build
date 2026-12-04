#!/usr/bin/env python3
"""Inspect release bytes for CODESYS activation tickets without logging matched data."""
import argparse
import bz2
import gzip
import hashlib
import io
import json
import lzma
import os
from pathlib import Path
import re
import stat
import tarfile
import tempfile
import zipfile


# Start at the first separator, so even a multi-GiB disk can be read linearly.
GROUPS = re.compile(rb'-(?=(?:[A-Za-z0-9]{5}-){3}[A-Za-z0-9]{5})')
WIDE_GROUPS = re.compile(rb'-(?=\x00(?:(?:[A-Za-z0-9]\x00){5}-\x00){3}(?:[A-Za-z0-9]\x00){4}[A-Za-z0-9])')
LABEL = re.compile(rb'(?:\bticket\b|activation[ -]+code|' +
                   'тикет|код активации'.encode() + rb')[^\r\n\x00]{0,80}$', re.I)
BLOCK = 1024 * 1024
OVERLAP = 320


class ScanFailure(ValueError):
    """Safe aggregate diagnostic; never include a match, path or document fragment."""


def fingerprints(path):
    if path is None:
        return set()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as data:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_mode & 0o077 or st.st_size > 1024 * 1024:
            raise ScanFailure('release fingerprint file must be private and regular')
        lines = data.read().splitlines()
    if not lines or any(not re.fullmatch(b'[0-9a-f]{64}', line) for line in lines):
        raise ScanFailure('invalid release fingerprint list')
    return {bytes.fromhex(line.decode()) for line in lines}


class Audit:
    def __init__(self, known=()):
        self.known = set(known)
        self.members = self.containers = self.matches = self.bytes = 0

    def check_bytes(self, data, strict, offset=0, limit=None):
        # Wide ASCII between NULs occurs in UTF-16LE and UTF-16BE documents.
        patterns = [(GROUPS, 1)]
        if b'-\0' in data:
            patterns.append((WIDE_GROUPS, 2))
        for pattern, stride in patterns:
            for match in pattern.finditer(data):
                sep = match.start()
                start, end = sep - 5 * stride, sep + 23 * stride + 1
                if start < 0 or end <= offset or (limit is not None and end > limit):
                    continue
                if not data[start:sep:stride].isalnum():
                    continue
                if stride == 2 and data[start+1:sep:2] != bytes(5):
                    continue
                value = data[start:end:stride]
                known = self.known and hashlib.sha256(value.upper()).digest() in self.known
                before = data[max(0, start-stride):start:stride] if start >= stride else b''
                after = data[end+stride-1:end+stride]
                standalone = not (before.isalnum() or after.isalnum())
                context = data[start-min(start//stride, 100)*stride:start:stride].lower()
                if known or (standalone and (strict or LABEL.search(context))):
                    self.matches += 1

    def stream(self, data, strict):
        tail = b''
        # One lookahead byte keeps an adjacent letter in the next chunk from
        # turning the end of an ordinary identifier into a standalone ticket.
        pending = data.read(BLOCK)
        while pending:
            next_block = data.read(BLOCK)
            self.bytes += len(pending)
            if self.bytes > 32 * 1024**3:
                raise ScanFailure('release inspection exceeded its size limit')
            window = tail + pending
            self.check_bytes(window + next_block[:2], strict, len(tail), len(window))
            tail, pending = window[-OVERLAP:], next_block

    def member(self):
        self.members += 1
        if self.members > 500000:
            raise ScanFailure('release inspection exceeded its entry limit')

    def nested(self, stream, depth, project=False):
        if depth > 12:
            raise ScanFailure('release inspection exceeded its nesting limit')
        start = stream.read(512)
        stream.seek(0)
        if start.startswith(b'PK\x03\x04') or start.startswith(b'PK\x05\x06'):
            self.containers += 1
            with zipfile.ZipFile(stream) as z:
                self.check_bytes(z.comment, False)
                for entry in z.infolist():
                    self.member()
                    self.check_bytes(entry.filename.encode('utf-8'), project)
                    self.check_bytes(entry.comment, False)
                    if not entry.is_dir():
                        with z.open(entry) as data:
                            self.inspect_member(data, depth + 1, project)
            return
        if start[257:262] == b'ustar':
            self.containers += 1
            with tarfile.open(fileobj=stream, mode='r:') as t:
                for entry in t:
                    self.member()
                    # Source-owned files in the Git/Ethernet archive have no
                    # reason to contain an unlabelled activation-ticket shape.
                    strict = project and not entry.name.lstrip('/').startswith('vendor/')
                    for value in (entry.name, entry.linkname, *entry.pax_headers.values()):
                        self.check_bytes(value.encode('utf-8', 'surrogateescape'), strict)
                    if entry.isreg():
                        with t.extractfile(entry) as data:
                            self.inspect_member(data, depth + 1, strict)
            return
        codec = None
        if start.startswith(b'\x1f\x8b\x08'):
            codec = gzip.GzipFile
        elif start.startswith(b'\xfd7zXZ\x00'):
            codec = lzma.LZMAFile
        elif re.match(rb'BZh[1-9]', start):
            codec = bz2.BZ2File
        if codec:
            self.containers += 1
            with codec(fileobj=stream, mode='rb') if codec is gzip.GzipFile else codec(stream, 'rb') as data:
                self.inspect_member(data, depth + 1, project)
            return
        self.stream(stream, project)

    def inspect_member(self, data, depth, project):
        # Plain text/ELF usually dominates the tree. Buffer just the header;
        # spool only a nested container, which may need random-access reads.
        buffered = io.BufferedReader(data)
        try:
            head = buffered.peek(512)[:512]
            if head.startswith((b'PK\x03\x04', b'PK\x05\x06', b'\x1f\x8b\x08', b'\xfd7zXZ\x00')) or (
                    re.match(rb'BZh[1-9]', head) or head[257:262] == b'ustar'):
                with tempfile.SpooledTemporaryFile(max_size=4*BLOCK) as spool:
                    while block := buffered.read(BLOCK):
                        if spool.tell() + len(block) > 8 * 1024**3:
                            raise ScanFailure('nested release object exceeded its size limit')
                        spool.write(block)
                    spool.seek(0)
                    self.nested(spool, depth, project)
            else:
                self.stream(buffered, project)
        finally:
            buffered.detach()


def inspect_release(path, *, project=True, known_path=None, output_name=None):
    try:
        audit = Audit(fingerprints(known_path or os.environ.get('SA02M_RELEASE_TICKET_FINGERPRINTS')))
        audit.check_bytes(os.fsencode(output_name or Path(path).name), True)
        with Path(path).open('rb') as stream:
            audit.nested(stream, 0, project)
    except ScanFailure:
        raise
    except (OSError, EOFError, ValueError, RuntimeError, tarfile.TarError, zipfile.BadZipFile, lzma.LZMAError):
        raise ScanFailure('unable to inspect entire release artifact') from None
    if audit.matches:
        raise ScanFailure(f'release contains activation-ticket candidates (matches={audit.matches})')
    return dict(members=audit.members, containers=audit.containers, bytes_scanned=audit.bytes,
                exact_fingerprints=len(audit.known), matches=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('artifact', type=Path)
    parser.add_argument('--image', action='store_true', help='scan raw disk or compressed disk byte stream')
    parser.add_argument('--fingerprints', type=Path, help='private file of SHA-256 digests of uppercase tickets')
    args = parser.parse_args()
    try:
        print(json.dumps(inspect_release(args.artifact, project=not args.image, known_path=args.fingerprints)))
    except ScanFailure as exc:
        parser.exit(1, f'release-ticket-scan: {exc}\n')


if __name__ == '__main__':
    main()
