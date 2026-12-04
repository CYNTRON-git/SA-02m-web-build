#!/usr/bin/env bash
# Resolve offline dependencies against the target's exact dpkg inventory in a Noble builder.
set -euo pipefail
export LC_ALL=C
here=$(cd -- "$(dirname -- "$0")" && pwd)
deb=$(realpath "${1:?usage: offline.sh RECEIVER.deb TARGET-STATUS OUTPUT_DIRECTORY}")
status=$(realpath "${2:?target dpkg status file required}")
out=${3:?output directory required}
test "$(dpkg-deb -f "$deb" Package)" = sa02m-airplay2
test "$(dpkg-deb -f "$deb" Architecture)" = armhf
mkdir -p "$out"
out=$(realpath "$out")
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
chmod 755 "$stage"
mkdir -p "$stage/debs/partial" "$stage/dpkg"
ln -s "$status" "$stage/dpkg/status"
# Prefer matching sibling binaries when a source package is partly present on the board.
dpkg-query --admindir="$stage/dpkg" -W --showformat='${db:Status-Status}\t${source:Package}\t${source:Version}\n' |
    awk -F '\t' '$1 == "installed" && !seen[$2,$3]++ {
        printf "Package: src:%s:any\nPin: version %s\nPin-Priority: 990\n\n", $2, $3
    }' > "$stage/preferences"
apt_args=(-o APT::Architecture=armhf -o APT::Architectures::=armhf
          -o "Dir::Etc::preferences=$stage/preferences" -o "Dir::State::status=$status" -o "Dir::Cache::archives=$stage/debs"
          -o APT::Keep-Downloaded-Packages=true --no-install-recommends --no-remove)
apt-get "${apt_args[@]}" -s install "$deb" > "$stage/resolution.txt"
# A side-load must keep every package owned by the target OS at its original version.
if grep -Eq '^Inst [^ ]+ \[' "$stage/resolution.txt"; then
    cat "$stage/resolution.txt" >&2
    echo "Resolution requires a target package upgrade; inspect the package set before deployment." >&2
    exit 1
fi
apt-get "${apt_args[@]}" -y --download-only install "$deb"
cp -- "$deb" "$stage/debs/"
bundle="$out/sa02m-airplay2-armhf-offline.tar"
(
    cd "$stage"
    for item in debs/*.deb; do dpkg-deb -W --showformat='${Package}\t${Version}\t${Architecture}\n' "$item"; done > packages.tsv
    awk -F '\t' 'NF != 3 || ($3 != "armhf" && $3 != "all") {exit 1}' packages.tsv
    install -m755 "$here/install-offline.sh" install-offline.sh
    sha256sum "$status" | cut -d' ' -f1 > target-dpkg-status.sha256
    sha256sum debs/*.deb packages.tsv target-dpkg-status.sha256 resolution.txt > SHA256SUMS
    tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner -cf "$bundle" SHA256SUMS packages.tsv target-dpkg-status.sha256 resolution.txt install-offline.sh debs/*.deb
)
(cd "$out" && sha256sum "$(basename "$bundle")" > "$(basename "$bundle").sha256")
