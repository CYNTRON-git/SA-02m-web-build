#!/usr/bin/env bash
# Run with a trusted Bash pre-start source file only.
[[ "${BASH_SOURCE[0]}" == "$0" ]] || return 0
set -eu
if [[ $# != 1 || ! -f $1 ]]; then
  echo "Usage: bash $0 <trusted-pre-start-file>" >&2
  exit 2
fi
fn=$(awk '/^sa02m_i2c2_gpio_recover\(\) \{/{p=1}p{print}p&&/^}/{exit}' < "$1")
[[ -n "$fn" ]] || exit 2
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
for state in sda-high-scl-low sda-read-error sda-frees-scl-low; do
  : > "$tmp/log"
  : > "$tmp/events"
  (
    # shellcheck disable=SC2123  # Never fall through to real GPIO tools.
    PATH=/no-tools
    # shellcheck disable=SC2034  # Used by the extracted function.
    I2C2_SDA_LINE=257 I2C2_SCL_LINE=256
    gpioset() { echo "set $2" >> "$tmp/events"; }
    gpioget() {
      local value=0
      if [[ $2 = 257 ]]; then
        if [[ $state = sda-read-error ]]; then
          echo "SDA=ERR" >> "$tmp/events"
          return 5
        fi
        if [[ $state = sda-high-scl-low || -s "$tmp/events" ]]; then value=1; fi
      fi
      echo "$2=$value" >> "$tmp/events"
      echo "$value"
    }
    sleep() { :; }
    logp() { echo "$*" >> "$tmp/log"; }
    eval "$fn"
    rc=0
    sa02m_i2c2_gpio_recover || rc=$?
    printf '%s rc=%s\n' "$state" "$rc"
  )
  printf '  GPIO (256=SCL, 257=SDA): '; paste -sd ',' "$tmp/events"
  printf '  journal: '; paste -sd '|' "$tmp/log"; printf '\n'
done
