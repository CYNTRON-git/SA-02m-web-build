#!/bin/bash
# nfqueue-pack.sh rt-output smp-output new-archive.tar.gz
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
test ! -e "$3"
test ! -L "$3"
path=$(cd "$(dirname "$3")" && pwd)/$(basename "$3")
folder=$(mktemp -d)
trap 'rm -rf -- "$folder"' EXIT
mkdir "$folder/nfqueue"
src=$1
for p in rt smp; do
    if [ "$p" = smp ]; then src=$2; fi
    (cd "$src"; shasum -a256 -c "$here/nfqueue-$p.sha256")
    mkdir "$folder/nfqueue/$p"
    cp "$src"/{nfnetlink_queue.ko,nft_queue.ko,xt_NFQUEUE.ko,build-id.txt,release,metadata.txt} "$folder/nfqueue/$p/"
    cp "$here/nfqueue-$p.sha256" "$folder/nfqueue/$p.sha256"
    cp "$here/../$p.output.sha256" "$folder/nfqueue/$p.kernel.sha256"
done
cp "$here/nfqueue_install.py" "$folder/nfqueue/install.py"
cp "$here/../../wifi5/install.py" "$folder/nfqueue/module_checks.py"
cd "$folder/nfqueue"
find . -type f |LC_ALL=C sort | xargs shasum -a256 >../SHA256SUMS
mv ../SHA256SUMS .
cd ..
COPYFILE_DISABLE=1 tar -czf "$path" nfqueue
shasum -a256 "$path"
