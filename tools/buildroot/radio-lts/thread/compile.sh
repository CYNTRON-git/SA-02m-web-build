#!/bin/bash
# Cross-compile the POSIX radio host for the paired Nordic Spinel RCP.
set -euo pipefail
cd /trial
export SOURCE_DATE_EPOCH=1798675200 LC_ALL=C
tar -xf -
sha256sum -c /inputs/radio-lts/thread/source.sha256
mkdir -p src/third_party/mbedtls/repo/framework
tar xf ot.tar.gz -C src
tar xf mbedtls.tar.gz --strip-components=1 -C src/third_party/mbedtls/repo
tar xf mbedtls-framework.tar.gz --strip-components=1 -C src/third_party/mbedtls/repo/framework
export CROSS=/work/profiles/rt/output/host/bin/arm-none-linux-gnueabihf-
cmake -S src -B build -G Ninja -DCMAKE_BUILD_TYPE=MinSizeRel -DCMAKE_SYSTEM_NAME=Linux \
  -DCMAKE_SYSTEM_PROCESSOR=arm -DCMAKE_C_COMPILER="${CROSS}gcc" -DCMAKE_CXX_COMPILER="${CROSS}g++" \
  -DCMAKE_FIND_ROOT_PATH="$("${CROSS}gcc" -print-sysroot)" -DCMAKE_FIND_ROOT_PATH_MODE_LIBRARY=ONLY \
  -DCMAKE_FIND_ROOT_PATH_MODE_INCLUDE=ONLY -DBUILD_TESTING=OFF -DOT_READLINE=OFF \
  -DOT_PLATFORM=posix -DOT_PACKAGE_VERSION=48b630210ceb -DOT_DAEMON=ON -DOT_APP_CLI=ON -DOT_RCP=OFF -DOT_FTD=ON -DOT_MTD=OFF \
  -DOT_POSIX_RCP_HDLC_BUS=ON -DOT_BORDER_ROUTER=ON -DOT_BORDER_ROUTING=ON -DOT_BORDER_AGENT=ON \
  -DOT_BORDER_AGENT_ID=ON -DOT_BORDER_AGENT_MESHCOP_SERVICE=ON -DOT_MDNS=ON -DOT_SLAAC=ON \
  -DOT_ECDSA=ON -DOT_SRP_SERVER=ON -DOT_SRP_ADV_PROXY=ON -DOT_DNSSD_DISCOVERY_PROXY=ON -DOT_DNSSD_SERVER=ON \
  -DOT_DNS_CLIENT=ON -DOT_SERVICE=ON -DOT_JOINER=ON -DOT_COMMISSIONER=ON -DOT_NETDATA_PUBLISHER=ON \
  -DOT_RCP_RESTORATION_MAX_COUNT=2 -DOT_PING_SENDER=ON -DOT_COMPILE_WARNING_AS_ERROR=OFF
ninja -j2 -C build ot-daemon ot-ctl
for name in ot-daemon ot-ctl; do
    file=$(find build -type f -name "$name")
    "${CROSS}strip" -o "/out/$name" "$file"
    readelf -A "/out/$name" |grep -F 'VFP registers'
    readelf -d "/out/$name"|grep NEEDED
done
cp src/LICENSE /out/LICENSE.openthread
cp src/third_party/mbedtls/repo/LICENSE /out/LICENSE.mbedtls
cd /out && sha256sum ot-daemon ot-ctl LICENSE.* >SHA256SUMS
