#!/usr/bin/env bash
# build-homekit-wheelhouse.sh — the offline wheelhouse for the HomeKit bridge
# venv (plan D9; lock provenance: docs/decisions/homekit-home-connect.md G1).
#
# Downloads EXACTLY the wheels opt/sa02m-homekit/requirements.lock pins, for
# the board (manylinux armv7l, CPython 3.12), into <out_dir>. pip checks every
# file against the lock's sha256 (--require-hashes; the lock carries the armv7l
# hash for each package). Copy <out_dir>/*.whl to /opt/vendor-installers/homekit/
# on the board or the offline media: scripts/06c-homekit.sh then installs with
# `--no-index --find-links` (scripts/lib.sh sa02m_venv_install_locked) and needs
# no network. The ARM cffi wheel comes from the managed product wheelset.
#
# Refuses to report success on a partial or wrong download: one wheel per
# pinned package, nothing extra, and every wheel matches the chosen architecture or is pure Python.
#
# Usage: bash scripts/dev/build-homekit-wheelhouse.sh <out_dir> [armv7l|x86_64]
# Needs: python3 with pip, and PyPI (or a configured pip index) reachable.
# Dev-only; never shipped to the device. Harness (offline, pip shimmed):
# scripts/dev/test-build-homekit-wheelhouse.sh — it points HK_WHEELHOUSE_LOCK
# at a fixture lock; leave it unset for a real build.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."

LOCK=${HK_WHEELHOUSE_LOCK:-opt/sa02m-homekit/requirements.lock}
OUT=${1:-}
ARCH=${2:-armv7l}
case "$ARCH" in
    armv7l)
        platforms=(--platform manylinux_2_31_armv7l --platform manylinux2014_armv7l
                   --platform manylinux_2_17_armv7l --platform linux_armv7l)
        # pip verifies the exact private cffi wheel digest in requirements.lock.
        sources=(opt/sa02m-python-manager/wheelhouse/*)
        [ "${#sources[@]}" -eq 1 ] && [ -d "${sources[0]}" ] || exit 1
        platforms+=(--find-links "${sources[0]}") ;;
    x86_64)
        platforms=(--platform manylinux_2_28_x86_64 --platform manylinux2014_x86_64
                   --platform manylinux_2_17_x86_64) ;;
    *) echo "unsupported architecture: $ARCH" >&2; exit 2 ;;
esac
[ -n "$OUT" ] || { echo "usage: bash scripts/dev/build-homekit-wheelhouse.sh <out_dir> [armv7l|x86_64]" >&2; exit 2; }
[ -r "$LOCK" ] || { echo "build-homekit-wheelhouse: $LOCK not readable" >&2; exit 1; }
mkdir -p -- "$OUT"

timeout 900 python3 -m pip download --no-deps --only-binary=:all: --require-hashes \
    "${platforms[@]}" \
    --python-version 3.12 --implementation cp --abi cp312 --abi abi3 --abi none \
    -d "$OUT" -r "$LOCK"

# Package names the lock pins (PEP 503-normalised: lower case, [-_.] -> _).
want=$(sed -nE 's/^([A-Za-z0-9_.-]+)==.*/\1/p' "$LOCK" | tr 'A-Z' 'a-z' | tr -- '-.' '__' | sort -u)
# `|| true`: grep -c exits 1 on a zero count, which set -e/pipefail would turn
# into a silent abort before the vacuous message below.
n_want=$(printf '%s\n' "$want" | grep -c . || true)
[ "$n_want" -ge 1 ] || { echo "build-homekit-wheelhouse: no pinned package parsed from $LOCK (vacuous)" >&2; exit 1; }

# pip validates the wheels it selects. An existing output directory can also
# contain an older wheel for the same project from a previous media build.
pins=$(awk '
    /^[A-Za-z0-9_.-]+==/ {
        split($1, parts, "==")
        name = tolower(parts[1])
        gsub(/[-.]/, "_", name)
        pin = name "==" parts[2]
    }
    /^[A-Za-z0-9_.-]+==|^[[:space:]]+--hash=/ {
        for (i = 1; i <= NF && $i !~ /^#/; i++)
            if ($i ~ /^--hash=sha256:/) print pin " " $i
    }
' "$LOCK")

fails=0
got=""
for w in "$OUT"/*.whl; do
    [ -e "$w" ] || continue
    b=$(basename -- "$w")
    case "$b" in
        *_"$ARCH".whl|*-none-any.whl) ;;
        *) echo "build-homekit-wheelhouse: $b is not an $ARCH or pure-Python wheel" >&2; fails=$((fails + 1)) ;;
    esac
    name=$(printf '%s\n' "${b%%-*}" | tr 'A-Z' 'a-z' | tr -- '-.' '__')
    tail=${b#*-}
    digest=$(sha256sum < "$w")
    if ! grep -Fxq -- "$name==${tail%%-*} --hash=sha256:${digest%% *}" <<< "$pins"; then
        echo "build-homekit-wheelhouse: $b does not match a locked wheel digest" >&2
        fails=$((fails + 1))
    fi
    got="$got
$name"
done
got=$(printf '%s\n' "$got" | grep . | sort || true)
if [ "$got" != "$want" ]; then
    echo "build-homekit-wheelhouse: wheels in $OUT do not match the lock" >&2
    echo "  lock:  $(printf '%s ' $want)" >&2
    echo "  found: $(printf '%s ' $got)" >&2
    fails=$((fails + 1))
fi
if [ "$fails" -ne 0 ]; then
    exit 1
fi
echo "build-homekit-wheelhouse: $n_want wheels for $ARCH/cp312 in $OUT — copy them to /opt/vendor-installers/homekit/"
