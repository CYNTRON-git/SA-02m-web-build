# Web diagnostic tools — catalog and selection rule

Project-local quick catalog for every agent: how to run, render, and verify
this web UI WITHOUT a device, plus the on-repo helper scripts. Adapted from
the MR-02m `hw-diagnostic-tools.md` (same role: read this BEFORE writing any
ad-hoc verification script). POINTERS ONLY — each tool's full doc stays in its
one home. Machine-facing: English. Loaded via `CLAUDE.md` `@`-import.

## Standing rules

1. **Verify visibly, not by assertion.** Any UI-visible change is verified by
   the headless render recipe below (screenshots of the affected states) —
   "the CSS looks right" is not verification.
2. **No ad-hoc frameworks.** The stack below (python http.server + Playwright
   + CGI stubs) is the standing harness; extend it, don't reinvent it.
3. **State coverage** — verify the states the change touches: dark AND light
   theme; `up/down/absent` link; warn thresholds (CPU ≥80, t ≥80 °C, RAM/disk
   ≥90); USB storage vs modem; narrow viewport (~500 px); both HW variants
   where `data-hide-for` is involved.
4. Scratch scripts live in the session scratchpad, never committed; a recipe
   worth keeping graduates into `scripts/` + a row here.

## Headless UI verification (the standing recipe)

No backend is needed — stub CGI and drive the `apply*` functions directly:

```js
// Playwright, chromium at /opt/pw-browsers/chromium (pre-installed in CCR)
// 1. serve statics:  cd www/network_config && python3 -m http.server 8901
// 2. auth guard:     add cookie session_token=test for http://127.0.0.1:8901
// 3. stub backend:   page.route('**/cgi-bin/**', r => r.fulfill({status:200,
//                      contentType:'application/json', body:'{}'}))
// 4. inject states:  page.evaluate(() => applyPriorityStatus({cpu_usage:87,
//                      temp_c:83.5, ...}))  — same for applyNetworkStatus,
//                      applyServicesStatus, applyRs485Status, applyStorageStatus
// 5. screenshot:     page.screenshot() / locator('.widget').screenshot()
// Light theme: document.documentElement.setAttribute('data-theme','light')
// High-DPI icon check: newPage({ deviceScaleFactor: 4 })
```

Red 404 toasts in these screenshots are the stubbed backend, not a UI bug —
say so when relaying screenshots to the Operator.

### Geometry / layout driver (просмотр вёрстки)

To ASSERT layout (not just eyeball it) and to get full-page screenshots per
viewport for a human to review the вёрстка, use the geometry driver
`.ai-dev/quality/checks/ui-layout.mjs` (quality row `ui-layout`, review beat):
`npm run ui-layout:install` once, then `npm run ui-layout`. It renders the
dashboard + every «Управление» sub-pane (one surface each) across phone/tablet/desktop × both themes
× both HW variants and measures real `getBoundingClientRect` / Range geometry.
A further, geometry-only surface renders the «Устройства» cards from a stubbed
`/api/devices` (RU + EN) and gates that every value fits its tile with no
layout jump, every card header stays one line with nothing overlapping, and
no tile text is left in Russian in EN — the fixture and width list are in the
driver.

GATED checks (a real violation exits non-zero, gated at the supported widths):
services column alignment · horizontal overflow, BOTH the page scrolling sideways
AND an element clipped past the edge while an ancestor clamps scrollWidth · touch
targets vs a printed deviation ledger · no card overlap · VERTICAL clipping (a box
whose `overflow-y:hidden` hides content taller than itself — the missed class:
a mobile drawer/tile swallowing its controls) · INTRA-BOX horizontal clipping
(a box whose `overflow-x:hidden|clip` hides content wider than itself — the
class the past-the-viewport check cannot see; gated at the supported widths on
both surfaces AND at phone-portrait on «Управление», report-only at
phone-portrait on the dashboard) · «Управление» ONE COLUMN at ≤560px (every
tile spans the grid's content width; the `span 2` Службы card used to mint an
implicit second column on every phone — 1.0.6.53) · mobile KPI value CENTRING (at
≤560px each direct-child `.widget-val` sits at the true vertical centre of its
tile, measured on the text box) · WCAG AA contrast (≥4.5:1, both themes, backdrop
SAMPLED from rendered pixels) — GATED since 1.0.5.39: a measured pair below the
floor that is NOT in `CONTRAST_WHITELIST` FAILS the run, named with element +
ratio. `CONTRAST_WHITELIST` is the accepted-debt ledger — deliberately muted or
disabled states (WCAG 1.4.3 inactive-component exemption), each with a `floor`
ratchet + reason. Every collection check is NON-VACUOUS: a selector that stops
matching FAILS, it does not pass on zero elements; and the contrast ledger is
non-vacuous both ways (a stale entry that excuses nothing sub-AA, or a whitelisted
pair that has deepened below its `floor`, FAILS — mirroring the touch ledger).

Contrast blanks each glyph INLINE with `!important` before sampling the backdrop,
not via a `body *` stylesheet: an app rule setting `color` with `!important` at a
higher specificity (e.g. the `.hw-io-btn` action-button labels) would otherwise
survive the blank and pollute its own sampled backdrop — understating the ratio
(the tiny green buttons read ~3.8:1 that way while really at ~7:1 on their fill).

REPORT-ONLY pass (measured and PRINTED with numbers every run, not gated — the
findings are pre-existing debt whose fix-vs-accept is an Operator decision):
the 11px HIG font floor (SA-02m's compact desktop/tablet-first admin scale sits
just under it by design). Gating it is a one-line change plus its seeded
`FONT_WHITELIST`, mirroring the touch/contrast ledger discipline. Screenshots land
in the gitignored `.ai-dev/quality/screenshots/`. Chromium-only, fixed viewports,
geometry + type/contrast but no visual-regression baseline — limits and the full
port rationale (adapted from the sibling cloud driver) are in the driver's header.

## Contrast (color work)

WCAG 2.1 relative-luminance math (what gradients.app / convertico compute):
`ratio = (L1+0.05)/(L2+0.05)`. Keep/extend the session script pattern
(`contrast.js` — pairs table → ratio + AA/AAA grade) and paste the resulting
ratios into the plan/review. Floors: `web-code-rigor.md ## CSS / UI floors`.

## Quality gates

| Need | Command | Trap / note |
|---|---|---|
| Builder green check | `node .ai-dev/quality/run.mjs build` (`--touched` for the diff subset) | the runner prints the rows it ran — read that, not a list in prose |
| Reviewer beat | `node .ai-dev/quality/run.mjs review` | same |
| Which rows exist / what "green" means | `.ai-dev/quality/tools.json` | THE one home (dozens of rows, growing every release); add a tool = add a row, never edit the runner |
| Simulate I2C2 boot recovery | `bash scripts/dev/test-i2c2-recovery.sh` and `scripts/dev/i2c2/` | [Host tools and pinned SSH simulator](../I2C2-BOOT-NEGATIVE-QA.ru.md#дополнительные-модели). Physical acceptance requires the bench procedure in the same guide. |

## Version / release helpers

| Need | Command | Trap / note |
|---|---|---|
| Sync version from branch | `python3 scripts/sync-app-version.py` | branch name must be `X.Y.Z[.W]`; updates VERSION + APP_VERSION + every `?v=` |
| Check only | `python3 scripts/sync-app-version.py --check` | exit 1 on skew — quality row |
| Deploy www only to a device | `scripts/update-www-only.sh` (see script header) | device deploys are per `docs/` runbooks — never improvised (invariant 4) |

## Backend probes (against a real device)

| Need | Command | Trap / note |
|---|---|---|
| Status part | `curl -s 'http://<ip>/cgi-bin/status.cgi?part=priority'` | needs session cookie for protected endpoints: login via `login.cgi` first |
| CGI syntax before deploy | `bash -n www/network_config/cgi-bin/<x>.cgi` | quality row runs all |
| Flasher daemon state | `curl -s http://<ip>:<flasher-port>/status` | port lease semantics: `sa02m-domain.md ## Subsystems` |
| PHY driver bound to eth0 (icplus vs Generic PHY) | `ssh root@<ip> sa02m-dtb-patch.sh check` | read-only, no root needed: exit 0 = ICPlus IP101A/G, 1 = Generic PHY, 2 = DT node / sysfs unreadable. On a cold boot the link comes from fix-eth's link cycles (down/up + autoneg restart), not from the driver; under icplus the down/up did it and a lone autoneg restart (`mii-tool -r`) did not, while a cable plugged in after the watchdog's cycle budget got link without an interface restart (the bench run cannot tell whether the watchdog's repeated autoneg restart or the PHY itself raised it; bench 1.135, BUGLOG 2026-10-30). The fix is `apply` + reboot, by hand only (`docs/deployment.md` «Пути деплоя») |
| Verify a DEPLOYED release on a board | `scp scripts/dev/verify-release-on-board.sh root@<ip>:/tmp/` then `ssh root@<ip> 'bash /tmp/verify-release-on-board.sh [X.Y.Z.W]'` | 14 checks: version homes, core units, 0-byte unit fragment + 0-byte served asset, runner stamp, the live scenario sandbox (deadline, HTTP target policy, runs journal, per-run cap read from its one home), an exposed scene as an Alice device, the Carel wide archive, the runtime watchdog, the persistent journal (Armbian RAM-log hooks off, runtime journal empty, 1-min sync in force — FAILs on a board without a full install of >=1.0.6.51, since OTA carries neither file; a full install fixes it), and this version's offline-update output. Version comes from the argument or the board's own `VERSION`. Board-only by design and deliberately NOT a quality row — in CI it could only skip; off a board it exits 2 with zero PASS lines. Skips are counted and printed as skips |
| Measure on-board speech recognition (USB mic) | `scripts/dev/stt-eval-board.py files …` / `… live …` in a board-side venv (setup + usage in its header) | sherpa-onnx + RU streaming model: load time, RSS/MemAvailable, RTF, WER, command matching; `live` reads `arecord` (`SA02M_MIC_DEV`). Board-only, NOT a quality row. Results and the decision: `docs/decisions/speech-recognition.md` |

## Symptom → tool (quick dispatch)

| Symptom | First move |
|---|---|
| Widget stuck at `—` / not updating | trace recipe `web-workflow.md ## «Значение —»` — code first, not logs |
| UI broken after deploy, works locally | cache: check `?v=` version skew (`sync-app-version.py --check`) |
| Page fully blank | `node --check` every bundle (one syntax error bricks all) |
| Colors unreadable / theme complaint | contrast script + both-theme screenshots |
| Button does nothing | id contract grep + browser console via Playwright `page.on('console')` |
| CGI returns 500 | `bash -n` the endpoint, then run it locally with stubbed env vars |
