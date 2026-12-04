#!/usr/bin/env bash
# Install exclusively from sibling debs and the existing Noble armhf package state.
set -euo pipefail
export LC_ALL=C
action=${1:-check}
case "$action" in
    check|install) ;;
    *) echo "Usage: $0 [check|install]" >&2; exit 2 ;;
esac
cd -- "$(dirname -- "$0")"
# The archive comes with an external SHA-256. Use only its listed package files.
packages=()
while read -r digest file; do
    case "$file" in
        packages.tsv|target-dpkg-status.sha256|resolution.txt) continue ;;
    esac
    if [[ ! $digest =~ ^[[:xdigit:]]{64}$ || ! $file =~ ^debs/[A-Za-z0-9.+%:~_-]+\.deb$ ]]; then
        echo "Invalid package checksum record." >&2
        exit 1
    fi
    packages+=("./$file")
done < SHA256SUMS
test "${#packages[@]}" -gt 0
sha256sum --quiet -c SHA256SUMS
# shellcheck disable=SC1091
. /etc/os-release
if [[ $(dpkg --print-architecture) != armhf || ${VERSION_CODENAME:-} != noble ]]; then
    echo "This bundle is for Ubuntu Noble armhf." >&2
    exit 1
fi
if [[ $(sha256sum /var/lib/dpkg/status | cut -d' ' -f1) != "$(cat target-dpkg-status.sha256)" ]]; then
    echo "The target inventory differs from the build reference; checking its current local APT plan."
fi

# --no-download in Noble suppresses file acquisition too. Empty sources and indexes
# leave only explicitly supplied local files and the installed package database.
state=$(mktemp -d)
trap 'rm -rf -- "$state"' EXIT
chmod 755 "$state"
mkdir -p "$state/lists/partial"
opts=(-o Dir::Etc::sourcelist=/dev/null -o Dir::Etc::sourceparts=-
      -o "Dir::State::lists=$state/lists" -o Dir::Cache::pkgcache= -o Dir::Cache::srcpkgcache=
      --no-remove --no-install-recommends)
apt-get "${opts[@]}" -s install "${packages[@]}" | tee "$state/plan"
if grep -Eq '^Inst [^ ]+ \[' "$state/plan"; then
    echo "The offline plan would replace an installed package version." >&2
    exit 1
fi
grep -Eq '^0 upgraded, [0-9]+ newly installed, 0 to remove' "$state/plan"
if [[ $action == install ]]; then
    apt-get "${opts[@]}" -y install "${packages[@]}"
    dpkg-query -W --showformat='${db:Status-Status}\t${Package}\t${Version}\t${Architecture}\n' > "$state/installed"
    awk -F '\t' '
        NR == FNR {if ($1 == "installed") installed[$2, $4] = $3; next}
        installed[$1, $3] != $2 {print "Installed version mismatch for " $1 > "/dev/stderr"; fail = 1}
        END {exit fail}
    ' "$state/installed" packages.tsv
fi
