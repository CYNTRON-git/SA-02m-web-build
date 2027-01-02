"""Run the pinned I2C2 simulator on a trusted Linux host over SSH."""

import argparse
import hashlib
import re
import subprocess


REV = "8466115c394ff10487b4881fd861129d0a3d63c1"
SOURCE = "etc/sa02m-pre-start.sh"
TEST = "scripts/dev/test-i2c2-recovery.sh"
DIGESTS = {
    SOURCE: "60f08f4cfca89b7ae924740f3fb2ed0518358efff03064fb8eced73e8e873b82",
    TEST: "e80ace46a3b1e589e79307eee105fa494e781249617a8b41eb3f94cc8a92c211",
}


def verified(name):
    # Prefer the pinned local object without switching or modifying the checkout.
    obj = subprocess.run(
        ["git", "show", f"{REV}:{name}"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=12,
    )
    if obj.returncode == 0:
        data = obj.stdout
    else:
        url = f"https://raw.githubusercontent.com/CYNTRON-git/SA-02m-web-build/{REV}/{name}"
        data = subprocess.check_output(
            ["curl", "-q", "--fail", "--silent", "--show-error",
             "--proto", "=https", "--max-time", "25", url],
            timeout=30,
        )
    if hashlib.sha256(data).hexdigest() != DIGESTS[name]:
        raise SystemExit("Content verification failed for " + name)
    return data.decode("utf-8")


def simulator(source, test):
    # Only the GPIO function runs. The harness inspects its caller as text.
    parts = []
    for fn in ("sa02m_i2c2_gpio_recover", "sa02m_i2c2_recover_and_init"):
        matches = re.findall("^" + fn + r"\(\) \{.*?^\}", source, re.S | re.M)
        if len(matches) != 1:
            raise SystemExit("Unexpected function boundaries for " + fn)
        parts.append(matches[0])
    body = r"""set -eu
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
d=$(mktemp -d /tmp/sa02m-sim.XXXXXXXX)
trap 'rm -rf -- "$d"' EXIT
trap 'exit 1' HUP INT TERM
export TMPDIR="$d"
printf 'Simulator only. No driver, GPIO or I2C access.\n'
uname -srmo
printf 'Bash %s\n' "$BASH_VERSION"
for tool in gpioget gpioset; do
  if command -v "$tool" >/dev/null; then "$tool" --version || echo "unknown $tool version"; else echo "$tool absent"; fi
done
for file in /usr/local/sbin/sa02m-pre-start.sh /usr/local/sbin/sa02m-i2c2-unbind.sh /etc/udev/rules.d/50-sa02m-i2c2-unbind.rules; do
  if [ -f "$file" ] && [ -r "$file" ]; then sha256sum "$file"; else echo "unavailable $file"; fi
done
"""
    for dest, content in (("source.txt", "\n".join(parts)), ("test.sh", test)):
        marker = "SA02M_END_" + hashlib.sha256(content.encode()).hexdigest()
        body += f"""cat > "$d/{dest}" <<'{marker}'
{content}
{marker}
"""
    return body + """
bash -n "$d/source.txt"
bash -n "$d/test.sh"
nice -n 15 timeout 120 bash "$d/test.sh" "$d/source.txt"
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--host", required=True, help="known SSH host or IPv4 address")
    parser.add_argument("user", nargs="?", help="SSH user (default from SSH config)")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9._-]*", args.host):
        parser.error("invalid SSH host")
    if args.user is not None and not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9._-]*", args.user):
        parser.error("invalid SSH user")

    print("Source commit", REV, flush=True)
    body = simulator(verified(SOURCE), verified(TEST))
    opts = [
        "ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
        "-o", "ConnectTimeout=6", "-o", "ClearAllForwardings=yes", "-o", "ForwardAgent=no",
    ]
    if args.user:
        opts += ["-l", args.user]
    return subprocess.run(
        opts + [args.host, "env -u BASH_ENV bash --noprofile --norc -s"],
        input=body.encode(), timeout=145,
    ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
