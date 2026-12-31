#!/bin/bash
set -eu
case "$1" in
    rt) extra=CONFIG_PREEMPT_RT=y ;;
    smp) extra=CONFIG_SMP=y ;;
    *) exit 2 ;;
esac
config=$2
test -s "$config"
case "$config" in /*) ;; *) config="$PWD/$config" ;; esac
cd "$(dirname "$0")"
awk -v extra="$extra" -v profile="$1" '
FNR==NR { if ($0 ~ /^CONFIG_/) got[$1]=$2; next }
function check(key,val) {
    if (got[key]!=val && !(val=="n" && !got[key])) {
        print "ERROR: need " key "=" val ", got " got[key]; bad=1
    }
}
/^CONFIG_/ {check($1,$2)}
END {
    split(extra, pair, "="); check(pair[1],pair[2])
    if(profile=="smp")check("CONFIG_PREEMPT_RT","n")
    exit bad
}' FS='=' "$config" required.config
