#!/bin/bash
set -euo pipefail
cd /trial
mkdir -p dev sys
tar xf -
/work/profiles/rt/output/host/bin/arm-none-linux-gnueabihf-gcc \
  -Os -static -s -Werror -Wall -Wextra guest.c -o init
find . -not -name guest.c -print0 | LC_ALL=C sort -z | xargs -0 touch -h -t 197001010000.00
find . -not -name guest.c | LC_ALL=C sort | cpio --reproducible --owner=0:0 -o -H newc |gzip -n
