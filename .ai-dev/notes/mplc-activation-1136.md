# MPLC4 activation on bench 1.136 — «Wrong SystemKey / Not activated» (2026-08-17)

Durable diagnosis (moved out of the volatile resume pointer). This is a
vendor-runtime / licensing matter, **not** a SA-02m-web-build code bug.

## Symptom
On 1.136 the MPLC4 runtime logs (`/var/log/mplc4/0/<date>.txt`) at each start:
`Wrong SystemKey` ×3 → `<Protect> Not activated (4)!`, followed by the request key.
The web «Обновление проекта MPLC» license line therefore shows «не активирована».

## What is actually true
- The installed file `/opt/mplc4/server/mplc.key` matched the license issued by the
  API and recorded in the stand activation journal for this controller.
- The runtime subsequently derived a different request key from the MAC of eth0.
  At activation it used the hardware SystemKey. The current lookup rejects the installed license.

## Root cause (hypothesis, high-confidence)
The runtime stopped reading the hardware SystemKey and fell back to MAC. Coincides
with: MPLC version now `1.3.10.34421 RC_20260813` (vs activation-time `…34027…
+cyntron`) AND this session's `/opt/mplc4` driver `.so` swap (09-mplc.sh crash
fix). One of these broke SystemKey reading.

## Fix direction (vendor-runtime, Operator/4D-dev)
Restore the MPLC version and driver that read the same hardware SystemKey used for activation.

## Reference facts
- Request key = `000C0000` + MAC eth0. The A40i board has NO hardware MAC; the
  image derives a stable MAC from SID (`/usr/local/sbin/sa02m-pre-start.sh`); a
  MAC override sits in `/etc/sa02m-mac.conf`. **If the MAC is not pinned, the
  license dies on reboot.** The MAC configured on the bench board is pinned in
  `/etc/sa02m-mac.conf` but is NOT the SID-stable value and NOT a licensed one.
- Stand 1.135 key store: `/var/lib/sa02m-stand/license_keys/` (files named by
  request key), journal `/var/lib/sa02m-stand/license_keys.jsonl`. Activation
  project: `C:\Users\admin\Downloads\hardpy_tests` (`lib/license_activation.py`,
  MasterActivator API). The store also contains an entry for the SID-derived request key.
