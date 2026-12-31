#!/bin/bash
# No host UART or host network. Optional mode exercises the exact armhf deployment archive.
set -euo pipefail
packages=${1:?directory of pinned npm dependencies or ARM artifacts}
vendor=${2:?directory of packaged ARM Python dependencies}
image=${3:-cyntron-build:sa-release-quality-full}
test -f "$vendor/aiohttp/__init__.py"
export COPYFILE_DISABLE=1
flags=()
if [ "$(uname)" = Darwin ]; then flags+=(--no-xattrs); fi
if [[ ${SA02M_ZJS_ARM:-0} == 1 ]]; then
    files=(qemu-arm-static arm-libs.tar sa02m-zwave-js-armhf-3.13.0.tar.gz sa02m-zwave-js-armhf-3.13.0.tar.gz.sha256)
else
    files=(node_modules)
fi
tar "${flags[@]}" -cf - -C "$packages" "${files[@]}" | docker run -i --rm --network none --hostname localhost \
    --user 0 -v "$PWD:/src:ro" -v "$vendor:/vendor:ro" "$image" bash -euc '
mkdir /tmp/check; cd /tmp/check
tar --no-same-owner -xf -
runtime=(node)
if test -f qemu-arm-static; then
    sha256sum -c sa02m-zwave-js-armhf-3.13.0.tar.gz.sha256
    tar -xzf sa02m-zwave-js-armhf-3.13.0.tar.gz
    sha256sum -c --quiet SHA256SUMS
    mkdir arm
    tar -xf arm-libs.tar -C arm
    runtime=(./qemu-arm-static -L "$PWD/arm" ./bin/node --max-old-space-size=144)
fi
cp /src/tools/radio-s2/server-smoke.cjs .
mkdir -m 0755 /etc/sa02m-zwave-js
printf "%s\n" "{\"port\":3045,\"peer_uid\":$(id -u builder),\"home_id\":123,\"controller_id\":1,\"serial\":\"/dev/serial/by-id/usb-Mock-if00-port0\"}" >/etc/sa02m-zwave-js/cccccccccccccccc.json
"${runtime[@]}" -e "console.log(process.version,process.arch)"
python3 -B /src/tools/radio-s2/pty-smoke.py "${runtime[@]}"
runuser -u builder -- "${runtime[@]}" server-smoke.cjs >server.log &
pid=$!
trap "kill $pid 2>/dev/null || true" EXIT
for n in $(seq 1 650); do grep -qx ready server.log && break; sleep .1; done
grep -qx ready server.log
ps -eo rss,comm |grep qemu-arm || :
timeout 25 runuser -u nobody -- env PYTHONPATH=/vendor python3 -B /src/tools/radio-s2/client-smoke.py'
