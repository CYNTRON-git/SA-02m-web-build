#!/bin/bash
# Emit just the named, unconfigured armhf runtime files to stdout.
set -euo pipefail
[[ $(dpkg --print-architecture) == armhf ]] || exit 1
cd /
files=(usr/bin/dbus-daemon usr/bin/dbus-send lib/ld-linux-armhf.so.3)
for so in libjson-c.so.5 libapparmor.so.1 libaudit.so.1 libc.so.6 libcap-ng.so.0 libcap.so.2 \
    libdbus-1.so.3 libexpat.so.1 libgcc_s.so.1 libgcrypt.so.20 libgpg-error.so.0 \
    liblz4.so.1 liblzma.so.5 libpcre2-8.so.0 libselinux.so.1 libsystemd.so.0 libzstd.so.1; do
    files+=("lib/arm-linux-gnueabihf/$so")
done
for file in "${files[@]}"; do
    [[ -f $file && $(stat -Lc %u -- "$file") == 0 ]] || exit 1
done
sha256sum "${files[@]}" >&2
tar -chf - --numeric-owner --mtime=@0 -- "${files[@]}"
