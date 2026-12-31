#!/bin/bash
# Additional Noble armhf runtime needed solely by the two-RCP trial.
set -euo pipefail
[[ $(dpkg --print-architecture) == armhf ]] || exit 1
cd /
libs=(lib/arm-linux-gnueabihf/{libstdc++.so.6,libm.so.6,librt.so.1,libutil.so.1})
for file in "${libs[@]}"; do
    [[ -f $file && $(stat -Lc %u -- "$file") == 0 ]] || exit 1
done
sha256sum "${libs[@]}" >&2
tar -chf - --numeric-owner --mtime=@0 -- "${libs[@]}"
