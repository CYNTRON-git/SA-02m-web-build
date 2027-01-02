#!/bin/bash
# Run from the git checkout with disposable fixture dependencies; no device or host LAN.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
deps=$(cd "${1:?path to node_modules and linux}" && pwd)
root=$(cd "$here/../.." && pwd)
test -d "$deps/node_modules/matter-server"
flags=(-cf -)
if [[ $(uname) == Darwin ]]; then flags+=(--no-xattrs); fi
test -d "$deps/linux/aiohttp"
export COPYFILE_DISABLE=1
tar "${flags[@]}" --exclude='*.map' --exclude='*/dist/cjs*' --exclude='*.ts' \
    -C "$deps" node_modules linux \
    -C "$here" fixture.mjs check.py \
    -C "$root/opt/sa02m-radio" matter.py matter_link.py network.py zcl.py discovery.py demand.py hub.py maintenance.py pmg24.py pmg24.lock multipan.py service.py extension.py bridge.py zboss_worker.py \
  | docker run --rm --platform linux/amd64 --network none --tmpfs /lab:rw,nosuid,nodev,size=430m,exec \
    --env HOME=/lab --user 0 --cap-add NET_ADMIN -i cyntron-build:cloud-node22 \
    bash -c '
set -euo pipefail
cd /lab
umask 077
tar -xf -
export PYTHONPATH=/lab/linux
timeout 20s python3 -B check.py setup
sleep 2
node node_modules/matter-server/dist/esm/bin.js --listen-address /run/sa02m-matter.sock \
  --storage-path /lab/data --primary-interface fixture0 --dcl-offline --enable-test-net-dcl \
  --disable-ota --disable-dashboard --log-level error >/dev/null 2>&1 &
server=$!
node fixture.mjs >/dev/null 2>&1 &
light=$!
for _ in $(seq 1 150); do
  kill -0 "$server" && kill -0 "$light" || break
  if [ -S /run/sa02m-matter.sock ] && [ -s fixture-code ]; then break; fi
  sleep 1
done
if ! test -s fixture-code || ! test -S /run/sa02m-matter.sock; then
  echo "Server or virtual lamp did not start"
  exit 1
fi
chmod 0660 /run/sa02m-matter.sock
timeout 130s python3 -Bu check.py run
ps -o rss= -p "$server"
'
