#!/bin/bash
# Run only inside an ephemeral Ubuntu Noble ARM64 build container.
# Use signed package indexes, pin exact armhf packages and cross-check every
# file. No guest daemon is executed while building the rootfs.
set -euo pipefail
exec 3>&1
exec 1>&2
dpkg --add-architecture armhf
sed -i 's|http://ports.ubuntu.com|https://ports.ubuntu.com|g;s/^Components:.*/Components: main universe/' /etc/apt/sources.list.d/ubuntu.sources
apt-get -o Acquire::Languages=none -o Acquire::Retries=1 -qq update
cd /result
mkdir files
case "$1" in deb|nft|dhcp) ;; *) exit 2 ;; esac
pins="$1.sha256"
cp "/inputs/${2:?}" "$pins"
packages=()
while read -r digest file; do
    package=${file%%_*}
    version=${file#*_}; version=${version%_*}; version=${version//%3a/:}
    if [[ $file == *_armhf.deb ]]; then package+=:armhf; fi
    [[ $digest =~ ^[0-9a-f]{64}$ ]] || exit 1
    packages+=("$package=$version")
done <"$pins"
apt-get download "${packages[@]}"
sha256sum -c --strict "$pins"
while read -r _ file; do dpkg-deb -x "$file" files; done <"$pins"
tar --sort=name --mtime=@0 --numeric-owner --owner=0 --group=0 -cf - "$pins" files >&3
