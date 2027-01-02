#!/bin/bash
# nfqueue-build.sh rt|smp linux.tar.xz kernel-output new-output-folder
set -euo pipefail
d=$(cd "$(dirname "$0")/../.." && pwd)
case "$1" in rt|smp) p=$1 ;; *) exit 2 ;; esac
test "$(basename "$2")" = linux.tar.xz
mkdir "$4"
docker volume inspect cyntron-sa-bsp-work >/dev/null
COPYFILE_DISABLE=1 tar -cf - -C "$(dirname "$2")" linux.tar.xz -C "$3" zImage release kernel.config Module.symvers System.map build-id.txt |
 docker run --rm -i --platform linux/amd64 --network none --cpus=2.0 --memory=2850m --tmpfs /trial:size=2540m,exec \
 -v cyntron-sa-bsp-work:/work:ro -v "$d:/inputs:ro" sha256:9af56be350d47f08b71df02abac56118fdc3bfa886adc26c64eb612fb3d50e7a \
 bash /inputs/radio-lts/multipan/nfqueue-compile.sh "$p" > "$4.tar"
tar -xf "$4.tar" -C "$4"
(cd "$4"; shasum -a256 -c SHA256SUMS)
