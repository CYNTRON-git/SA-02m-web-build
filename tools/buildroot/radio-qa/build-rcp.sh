#!/bin/bash
# Build the upstream simulated radio for a disposable ARM guest only.
set -euo pipefail
export SOURCE_DATE_EPOCH=1798675200 LC_ALL=C
cd /trial
tar -xf -
sha256sum --strict -c /inputs/radio-lts/thread/source.sha256
mkdir -p src/third_party/mbedtls/repo/framework
tar xf ot.tar.gz -C src
tar xf mbedtls.tar.gz --strip-components=1 -C src/third_party/mbedtls/repo
tar xf mbedtls-framework.tar.gz --strip-components=1 -C src/third_party/mbedtls/repo/framework
export CROSS=/work/profiles/rt/output/host/bin/arm-none-linux-gnueabihf-
cmake -S src -B build -G Ninja -DCMAKE_BUILD_TYPE=MinSizeRel -DCMAKE_SYSTEM_NAME=Linux \
  -DCMAKE_SYSTEM_PROCESSOR=arm -DCMAKE_C_COMPILER="${CROSS}gcc" -DCMAKE_CXX_COMPILER="${CROSS}g++" \
  -DCMAKE_FIND_ROOT_PATH="$("${CROSS}gcc" -print-sysroot)" -DCMAKE_FIND_ROOT_PATH_MODE_LIBRARY=ONLY \
  -DCMAKE_FIND_ROOT_PATH_MODE_INCLUDE=ONLY -DBUILD_TESTING=OFF -DOT_READLINE=OFF \
  -DOT_PLATFORM=simulation -DOT_PACKAGE_VERSION=48b630210ceb -DOT_APP_CLI=OFF -DOT_APP_NCP=OFF -DOT_APP_RCP=ON -DOT_RCP=ON \
  -DOT_FTD=OFF -DOT_MTD=OFF -DOT_COMPILE_WARNING_AS_ERROR=OFF
ninja -j2 -C build ot-rcp
file=$(find build -type f -name ot-rcp)
"${CROSS}strip" -o /out/ot-rcp "$file"
readelf -A /out/ot-rcp | grep -F 'VFP registers'
readelf -d /out/ot-rcp | grep NEEDED
cp src/LICENSE /out/LICENSE.openthread
cp src/third_party/mbedtls/repo/LICENSE /out/LICENSE.mbedtls
cd /out && sha256sum ot-rcp LICENSE.* > SHA256SUMS
sha256sum --strict -c /inputs/radio-qa/rcp.sha256
