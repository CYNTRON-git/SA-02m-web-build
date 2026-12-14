#!/bin/bash
# comment-mutation-proof-exempt: runs the shipped account setup on temporary synthetic files.
set -euo pipefail
cd "$(dirname "$0")/../.."
dir=$(mktemp -d)
trap 'rm -rf -- "$dir"' EXIT
# Run only the shipped account block, with its directory and file redirected.
sed -n '/^# .* htpasswd /,/^# .* nginx site config /p' scripts/03-webserver.sh |
    sed 's|^mkdir -p /etc/nginx$|mkdir -p "$(dirname "$AUTH_FILE")"|' >"$dir/block"
grep -q 'SA02M_INSTALL_PASS_GIVEN' "$dir/block"
run_case() {
    AUTH_FILE="$dir/account" SA02M_INSTALL_MODE=refresh SA02M_INSTALL_PASS_GIVEN="$1" \
      ADMIN_PASS="test-only" bash -e -c 'log() { :; }; source "$1"' _ "$dir/block"
}
printf 'synthetic:a\nsecond:b\n' >"$dir/before"
cp "$dir/before" "$dir/account"
run_case 0
cmp "$dir/before" "$dir/account"
run_case 1
grep -q '^admin:.' "$dir/account"
test "$(wc -l <"$dir/account")" -eq 1
test "$(stat -c %a "$dir/account")" = 600
mv "$dir/account" "$dir/changed"
ln -s "$dir/before" "$dir/account"
if run_case 0; then echo "Unexpected link accepted" >&2; exit 1; fi
unlink "$dir/account"
run_case 0
grep -q '^admin:.' "$dir/account"
echo 'panel account refresh: preserved, explicit change, link refusal, initial setup OK'
