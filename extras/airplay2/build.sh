#!/usr/bin/env bash
# Build in a disposable Ubuntu Noble native/cross environment. The output directory is host-owned.
set -euo pipefail
export LC_ALL=C
here=$(cd -- "$(dirname -- "$0")" && pwd)
work=${1:?usage: build.sh WORK_DIRECTORY OUTPUT_DIRECTORY}
out=${2:?usage: build.sh WORK_DIRECTORY OUTPUT_DIRECTORY}
mkdir -p "$work" "$out"
work=$(realpath "$work")
out=$(realpath "$out")

shairport_commit=7ce90d89529dd760488f20592a7cbff626672f6c
nqptp_commit=ab8fb67483411640fd7f1e193889482f2421c37c
version=5.6.3+1.2.9-2
package=sa02m-airplay2
triplet=arm-linux-gnueabihf
native=$(dpkg-architecture -qDEB_BUILD_GNU_TYPE)

checkout() {
    local project=$1 tag=$2 commit=$3
    if [[ ! -d "$work/$project/.git" ]]; then
        git clone --depth 1 --branch "$tag" "https://github.com/mikebrady/$project.git" "$work/$project"
    fi
    [[ $(git -C "$work/$project" rev-parse HEAD) == "$commit" ]]
    git -C "$work/$project" diff --quiet HEAD --
}
checkout shairport-sync 5.6.3 "$shairport_commit"
checkout nqptp 1.2.9 "$nqptp_commit"
export SOURCE_DATE_EPOCH
SOURCE_DATE_EPOCH=$(git -C "$work/shairport-sync" show -s --format=%ct HEAD)
export PKG_CONFIG_LIBDIR="/usr/lib/$triplet/pkgconfig:/usr/share/pkgconfig"
export CC="$triplet-gcc"
export CXX="$triplet-g++"
export CFLAGS="-O2 -g0 -ffile-prefix-map=$work=/usr/src/sa02m-airplay2 -fstack-protector-strong -Wformat -Werror=format-security"
export CPPFLAGS="-D_FORTIFY_SOURCE=2"
export LDFLAGS="-Wl,-z,relro,-z,now"
for project in nqptp shairport-sync; do
    (
        cd "$work/$project"
        autoreconf -fi
        flags=(--build="$native" --host="$triplet" --prefix=/usr --sysconfdir=/etc)
        if [[ $project == shairport-sync ]]; then
            flags+=(--with-alsa --with-stdout --with-avahi --with-ssl=openssl --with-airplay-2 --with-soxr)
        fi
        ./configure "${flags[@]}"
        make -j2
    )
done

stage=$(mktemp -d "$work/pkg.XXXXXX")
trap 'rm -rf -- "$stage"' EXIT
root="$stage/root"
bindir="$root/usr/lib/$package"
docdir="$root/usr/share/doc/$package"
unitdir="$root/usr/lib/systemd/system"
mkdir -p "$root/DEBIAN" "$bindir" "$unitdir" "$docdir/examples" "$docdir/packaging" "$stage/debian"
for project in shairport-sync nqptp; do
    install -m755 "$work/$project/$project" "$bindir/"
    "$triplet-strip" --strip-unneeded "$bindir/$project"
done
install -m644 "$here"/sa02m-*.service "$unitdir/"
install -Dm644 "$here/sa02m-airplay2.sysusers" "$root/usr/lib/sysusers.d/sa02m-airplay2.conf"
install -m755 "$here/postinst" "$here/prerm" "$here/postrm" "$root/DEBIAN/"
install -m644 "$here/receiver.conf.example" "$docdir/examples/"
install -m644 "$work/nqptp/LICENSE" "$docdir/COPYING.nqptp"
install -m644 "$work/shairport-sync/LICENSES" "$docdir/copyright"
install -m644 "$here/README.md" "$docdir/"
# Ship the corresponding sources with this experimental package, including component notices.
for project in shairport-sync nqptp; do
    git -C "$work/$project" archive --format=tar.gz --prefix="$project/" HEAD > "$docdir/$project.source.tar.gz"
done
for file in build.sh offline.sh install-offline.sh README.md postinst prerm postrm sa02m-airplay2.sysusers receiver.conf.example sa02m-airplay2.service sa02m-airplay2-clock.service; do
    cp -p -- "$here/$file" "$docdir/packaging/"
done
cat > "$stage/debian/control" <<CONTROL
Source: $package
Section: sound
Priority: optional
Maintainer: CYNTRON <info@cyntron.ru>
Build-Depends: debhelper-compat (= 13)

Package: $package
Architecture: armhf
Description: Standalone AirPlay 2 audio receiver for SA-02m
CONTROL
deps=$(cd "$stage" && DEB_HOST_ARCH=armhf dpkg-shlibdeps -O -e"$bindir/shairport-sync" -e"$bindir/nqptp" | sed -n 's/^shlibs:Depends=//p')
test -n "$deps"
cat > "$root/DEBIAN/control" <<CONTROL
Package: $package
Version: $version
Architecture: armhf
Section: sound
Priority: optional
Maintainer: CYNTRON <info@cyntron.ru>
Depends: $deps, avahi-daemon, systemd
Description: Optional AirPlay 2 audio receiver for CYNTRON SA-02m
 Shairport Sync 5.6.3 and NQPTP 1.2.9. Services are started explicitly.
CONTROL
find "$root" -print0 | xargs -0 touch -h -d "@$SOURCE_DATE_EPOCH"
deb="${package}_${version}_armhf.deb"
dpkg-deb --root-owner-group -Zxz --build "$root" "$out/$deb"
(cd "$out" && sha256sum "$deb" > "$deb.sha256")
