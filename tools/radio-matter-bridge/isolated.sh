#!/bin/bash
# Disposable standalone integration lab. No bind mounts or physical interfaces.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
deps=$(cd "${1:?directory with controller node_modules and Python linux/}" && pwd)
runtime=$(cd "${2:?directory with bridge node_modules and entrypoint}" && pwd)
image=${MATTER_LAB_IMAGE:-cyntron-build:cloud-node22}
mode=${3:-controller}
case "$mode" in
    supervisor) test "${runtime##*/}" = sa02m-matter-bridge ;;
    controller|stress|credentials|benchmark) ;;
    *) exit 2 ;;
esac
test -d "$deps/node_modules/matter-server" && test -d "$deps/linux/pyroute2"
test -f "$runtime/node_modules/@matter/main/package.json"
test -f "$runtime/bridge.mjs" && test -f "$runtime/model.mjs"
export COPYFILE_DISABLE=1
flags=(-cf -)
if [[ $(uname) == Darwin ]]; then flags+=(--no-xattrs); fi
{
    tar "${flags[@]}" --exclude='*.map' --exclude='*/dist/cjs*' --exclude='*.ts' \
        -C "$deps" node_modules linux \
        -C "$root/opt/sa02m-radio" matter_link.py network.py zcl.py discovery.py \
        -C "$here" benchmark.py -C "$root/tests/matter-bridge" controller.py stress.py supervisor.py provider.mjs credentials.py
    if [[ $mode == supervisor ]]; then
        tar "${flags[@]}" --exclude='__pycache__' -C "$root" \
            opt/sa02m-{radio,export} opt/sa02m-alice/{sa02m_alice,tests/test_home_api.py} \
            opt/sa02m-rules/sa02m_rules opt/sa02m-devices/sa02m_devices
        tar "${flags[@]}" --exclude='*.map' --exclude='*/dist/cjs*' --exclude='*.ts' \
            --exclude='opt/sa02m-matter-bridge/bin' -C "$runtime/../.." opt/sa02m-matter-bridge
    else
        tar "${flags[@]}" --exclude='*.map' --exclude='*/dist/cjs*' --exclude='*.ts' \
            --exclude='./bin' -C "$runtime" .
    fi
} | docker run --rm --platform linux/amd64 --network none \
    --tmpfs /lab:rw,nosuid,nodev,size=450m,exec \
    --env HOME=/lab --env "QA_MODE=$mode" --user 0 --cap-add NET_ADMIN -i "$image" bash -ec '
set -euo pipefail
cd /lab
umask 077
tar --ignore-zeros -xf -
export PYTHONPATH=/lab/linux
if [ "$QA_MODE" = credentials ]; then
    chmod 0755 /lab
    chmod -R a+rX node_modules
    chmod 0644 ./*.mjs
    exec timeout 180s python3 -Bu credentials.py
fi
if [ "$QA_MODE" = supervisor ]; then
  chmod 0755 /lab opt
  chmod -R a+rX opt/sa02m-matter-bridge
  mkdir -m 0755 opt/sa02m-matter-bridge/bin
  ln -s "$(command -v node)" opt/sa02m-matter-bridge/bin/node
  testscript=supervisor.py
  lan=br-sa
else
  testscript=controller.py
  lan=eth0
fi
timeout 15s python3 -B "$testscript" setup
sleep 2
if [ "$QA_MODE" = benchmark ]; then
  exec timeout 175s python3 -Bu benchmark.py /lab
fi
if [ "$QA_MODE" = stress ]; then
  timeout 140s python3 -Bu stress.py
  exit 0
fi
node node_modules/matter-server/dist/esm/bin.js --listen-address /run/sa02m-matter.sock \
 --storage-path /lab/controller --primary-interface "$lan" --dcl-offline --enable-test-net-dcl \
 --disable-ota --disable-dashboard --log-level error >/dev/null 2>&1 &
server=$!
for _ in $(seq 1 60); do
    kill -0 "$server" && ! test -S /run/sa02m-matter.sock || break
    sleep 1
done
test -S /run/sa02m-matter.sock
chmod 0660 /run/sa02m-matter.sock
timeout 190s python3 -Bu "$testscript" run
'
