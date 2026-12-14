#!/bin/bash
# The manual POST and the hourly timer share the same bounded check.
set -euo pipefail
LIB=/usr/local/lib/sa02m-web-build-lib.sh
[ -f "$LIB" ] && . "$LIB"
STATEDIR="${SA02M_WEB_BUILD_STATEDIR:-/var/lib/sa02m-web-build}"
UPDATE_STATE="${SA02M_UPDATE_STATEDIR:-/var/lib/sa02m-update}"
ROOT="${SA02M_UPDATE_LIB_ROOT:-/opt/sa02m-update}"
BRANCH="${SA02M_WEB_BUILD_BRANCH:-main}"
REPO="${SA02M_WEB_BUILD_REPO_URL:-https://github.com/CYNTRON-git/SA-02m-web-build.git}"
if type resolve_web_build_branch >/dev/null 2>&1; then
    BRANCH="$(resolve_web_build_branch)"
fi
mkdir -p -m 755 "$STATEDIR"
error=$(python3 -I - "$ROOT" "$STATEDIR" "$UPDATE_STATE" "$BRANCH" "$REPO" "${SA02M_WEB_VERSION_FILE:-/var/www/network_config/VERSION}" <<'PY'
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
from lib.site import version_at, write_check
write_check(Path(sys.argv[2]), Path(sys.argv[3]), version_at(Path(sys.argv[6])), sys.argv[4], sys.argv[5])
PY
)
if [[ -n "$error" && ( "${1:-}" == --manual || "${SA02M_WEB_UPDATE_CHECK_MANUAL:-0}" == 1 ) ]]; then
    echo "$(date '+%Y-%m-%d %H:%M:%S') sa02m-web-update-check: $error" >>/var/log/sa02m_install.log 2>/dev/null || true
fi
