/* SA-02m Web Interface -- STATUS POLLING (dashboard status widgets: priority
   widgets polled separately, the rest in the background). Extracted from app.js
   (F10 decomposition). Plain classic script sharing the global scope; original
   load order preserved. See index.html for the ordered <script> tags. */
'use strict';

/* ══════════════════════════════════════════════════════════════════════════
   STATUS POLLING — приоритетные виджеты отдельно, остальное в фоне
   ══════════════════════════════════════════════════════════════════════════ */
const STATUS_SNAPSHOT_INTERVAL_MS = 6000;
const STATUS_SNAPSHOT_TIMEOUT_MS = 3000;
let _statusSnapshotMode = false;
let _statusSnapshotBusy = false;
let _statusSnapshotLastFetchMs = -Infinity;
let _statusSnapshotBoot = null;
const _statusSnapshotBarriers = {};
const _statusSnapshotEpochs = { hardware: 0, services: 0 };
const _statusSnapshotBodyRevision = {};
function statusMonotonicNow() {
  return typeof performance !== 'undefined' ? performance.now() : Date.now();
}
function statusPageActive() {
  const pane = document.getElementById('tab-dashboard');
  return !document.hidden && Boolean(pane && pane.classList && pane.classList.contains('active'));
}
function statusSnapshotBarrier(part) {
  _statusSnapshotEpochs[part]++;
  _statusSnapshotBarriers[part] = { boot: _statusSnapshotBoot, floor: null };
}
function statusSnapshotBodyAllowed(part, reply, epochs) {
  if (Object.prototype.hasOwnProperty.call(_statusSnapshotEpochs, part) &&
      epochs[part] !== _statusSnapshotEpochs[part]) return false;
  const barrier = _statusSnapshotBarriers[part];
  if (!barrier) return true;
  const boot = reply.snapshot.boot_id;
  if (barrier.boot !== null && barrier.boot !== boot) {
    delete _statusSnapshotBarriers[part];
    return true;
  }
  barrier.boot = boot;
  // The first response requested AFTER the readback establishes a server
  // uptime witness. A collection already in flight cannot cross this fence.
  if (barrier.floor === null) barrier.floor = reply.served_uptime;
  const meta = reply.snapshot.parts[part] && reply.snapshot.parts[part]._status_meta;
  if (!meta || !Number.isFinite(meta.sample_started_uptime) || meta.sample_started_uptime <= barrier.floor) return false;
  delete _statusSnapshotBarriers[part];
  return true;
}
let _statusSnapshotApplied = {};
const widgetBusy = { priority: false };
const backgroundBusy = {
  main: false,
  storage: false,
  time: false,
  uptime: false,
  network: false,
  load: false,
  system: false,
  services: false,
  hardware: false,
  rs485: false
};
/** Части дашборда, раньше собиравшиеся в одном part=main — rolling scheduler с фазовым сдвигом. */
const BACKGROUND_STATUS_PARTS = ['storage', 'time', 'uptime', 'network', 'load', 'system', 'services', 'hardware'];
/** Лёгкие части (кеш / быстрый CGI) vs тяжёлые (network, services, rs485 cold ~4 s). */
const LIGHT_STATUS_PARTS = ['storage', 'hardware', 'uptime', 'load', 'system'];
const HEAVY_STATUS_PARTS = ['network', 'services'];
const HEAVY_STATUS_PARTS_ALL = HEAVY_STATUS_PARTS.concat(['priority', 'rs485', 'main']);
/** Период light/heavy и фазы (мс): heavy реже и с большим зазором. */
const LIGHT_PART_PERIOD_MS = 6000;
const HEAVY_PART_PERIOD_MS = 12000;
const LIGHT_PART_PHASE_MS = {
  storage: 0,
  // hardware reads a TTL-cached status.cgi part (~0.4 s, no live I2C hit), so it
  // is a LIGHT part, not heavy: it must not sit behind the 2.2 s heavy-queue gap
  // (network/services/priority/rs485/main) that pushed the HW block to ~18 s
  // after load. Early phase → it populates in the first wave.
  hardware: 500,
  uptime: 750,
  load: 1500,
  system: 2250
};
const HEAVY_PART_PHASE_MS = {
  network: 3500,
  services: 6500
};
/** @deprecated — для fetchStatusMain stagger burst */
const BACKGROUND_PART_PERIOD_MS = LIGHT_PART_PERIOD_MS;
const BACKGROUND_PART_PHASE_MS = Object.assign({}, LIGHT_PART_PHASE_MS, HEAVY_PART_PHASE_MS, { time: 3000 });
const PRIORITY_POLL_PHASE_MS = 500;
/** RS-485 first-polls early (before the services list) so its activity data
 *  appears ahead of «Службы»; steady-state interval stays 12 s. Phase kept
 *  >= network (3500) so «Сеть» still paints first, and < services-fast (4000)
 *  so RS-485 lands before the services list. The 2.2 s heavy-queue gap still
 *  serializes it against network/services (shared ARM CPU). */
const RS485_POLL_PHASE_MS = 3600;
/** part=services&fast=1 — early service list: skips the `sudo CTL list` refinement;
 *  a cold build still takes ~4 s on the board (bench 1.135, 2026-11-11), a cached one well under 1 s;
 *  one-shot on init, just after RS-485, treated as a LIGHT fetch. The full
 *  services heavy poll (phase 6500) still lands second and refines disabled/masked. */
const SERVICES_FAST_PHASE_MS = 4000;
/** Глобальная очередь status.cgi: не более одного запроса одновременно. */
const STATUS_GLOBAL_MIN_GAP_MS = 350;
const STATUS_HEAVY_MIN_GAP_MS = 2200;
/** После hw_set — повторный опрос; если раунд ещё в полёте — не терять повтор. */
let mainBundleRefreshQueued = false;
let statusMainRoundBusy = false;
let rs485RefreshQueued = false;
const backgroundLoaded = {
  main: false,
  storage: false,
  time: false,
  uptime: false,
  network: false,
  load: false,
  system: false,
  services: false,
  hardware: false,
  rs485: false
};
let _lastRs485Ports = null;
const statusFailures = {
  priority: 0,
  main: 0,
  rs485: 0
};
const statusPauseUntil = { main: 0, rs485: 0 };
/** Request timeout per part — the ONE home (statusRequestTimeout reads it, the
 *  freshness deadline below is derived from it). Body-inclusive: the clock runs
 *  from the request start to the end of r.json(). A value must cover the part's
 *  real worst-case build on the A40i with margin, or every cache expiry turns
 *  into a false «Ошибка обновления»: a cold `services` build is ~9 s (audit
 *  p95 8.5 s, bench 136 2026-10-21 9.3 s) and a cold `main` ~14 s, so both get
 *  20 s; the fast parts keep their short values. The cost of a long timeout is
 *  paid only while a request really hangs (single-flight queue). */
const STATUS_TIMEOUT_MS = {
  priority: 3000,
  /** part=main is no longer requested by the client (fetchStatusMain fans out
   *  per part); kept for the CGI's cold-build figure should a caller return. */
  main: 20000,
  rs485: 10000,
  storage: 6000,
  time: 4000,
  uptime: 3000,
  network: 5000,
  load: 3000,
  system: 4000,
  services: 20000,
  /** The init one-shot (fetchServicesFast) skips the CTL list and is best-effort:
   *  it must not hold the queue for the full services budget. */
  services_fast: 8000,
  hardware: 10000
};
/** Интервалы опроса и минимальный зазор между запросами одной части (клиентский rate-limit). */
const STATUS_POLL_INTERVAL_MS = { priority: 6000, main: 6000, rs485: 12000 };
const STATUS_MIN_GAP_MS = {
  priority: 800,
  main: 1500,
  rs485: 1500,
  storage: 1200,
  time: 1200,
  uptime: 1200,
  network: 1200,
  load: 1200,
  system: 1500,
  services: 1500,
  hardware: 1500
};

/** Карта SA02M_STATUS_ENABLE_* с status.cgi?part=blocks (1=опрос, 0=пропуск). */
let _statusBlocksConfig = null;

function isStatusBlockEnabled(part) {
  if (!_statusBlocksConfig) return part !== 'time';
  const v = _statusBlocksConfig[part];
  if (v === 0 || v === false) return false;
  if (v === 1 || v === true) return true;
  return part !== 'time';
}

/** GPIO-виджеты опрашиваем всегда: при hardware=0 CGI отдаёт TTL-кэш (hw_poll_disabled=1). */
function shouldFetchBackgroundPart(part) {
  if (part === 'hardware') return true;
  return isStatusBlockEnabled(part);
}

function activeBackgroundParts() {
  return BACKGROUND_STATUS_PARTS.filter(function (p) { return shouldFetchBackgroundPart(p); });
}

const STATUS_BLOCKS_FETCH_TIMEOUT_MS = 4000;

function fetchStatusBlocksConfig(onReady) {
  const generation = _statusPollGeneration;
  const ctrl = new AbortController();
  const timer = setTimeout(function () {
    try { ctrl.abort(); } catch (_) {}
  }, STATUS_BLOCKS_FETCH_TIMEOUT_MS);
  fetch('cgi-bin/status.cgi?part=blocks', {
    cache: 'no-store',
    credentials: 'same-origin',
    signal: ctrl.signal
  })
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (j) {
      if (generation === _statusPollGeneration && j && typeof j === 'object' && !j.error) _statusBlocksConfig = j;
    })
    .catch(function () { /* keep null → default enable all except time */ })
    .finally(function () {
      clearTimeout(timer);
      if (onReady) onReady();
    });
}

let _statusPollGeneration = 0;
let _statusPollTimers = { priority: null, rs485: null, bootstrap: null };
let _statusInitTimeouts = [];
let _statusFetchQueue = [];
let _statusFetchInFlight = false;
let _statusSlot = null;
let _statusPreviousPart = null;
let _statusQueuePumpTimer = null;
let _statusLastGlobalFetchMs = -Infinity;
let _statusLastHeavyStartMs = -Infinity;

function isHeavyStatusPart(part) {
  return HEAVY_STATUS_PARTS_ALL.indexOf(part) >= 0;
}

function clearStatusFetchQueue() {
  _statusFetchQueue = [];
  if (_statusQueuePumpTimer) {
    clearTimeout(_statusQueuePumpTimer);
    _statusQueuePumpTimer = null;
  }
}

function scheduleStatusFetch(part, delayMs, runner) {
  const delay = Math.max(0, delayMs || 0);
  const at = statusMonotonicNow() + delay;
  const dup = _statusFetchQueue.some(function (item) { return item.part === part; });
  if (dup) return;
  _statusFetchQueue.push({ part: part, at: at, queuedAt: statusMonotonicNow(), runner: runner });
  _statusFetchQueue.sort(function (a, b) { return a.at - b.at; });
  pumpStatusFetchQueue();
}

function pumpStatusFetchQueue() {
  if (_statusFetchInFlight) return;
  const now = statusMonotonicNow();
  if (_statusFetchQueue.length === 0) return;
  if (_statusFetchQueue[0].at > now) {
    if (_statusQueuePumpTimer) clearTimeout(_statusQueuePumpTimer);
    _statusQueuePumpTimer = setTimeout(pumpStatusFetchQueue, Math.max(50, _statusFetchQueue[0].at - now));
    return;
  }
  const sinceGlobal = now - _statusLastGlobalFetchMs;
  if (sinceGlobal < STATUS_GLOBAL_MIN_GAP_MS) {
    if (_statusQueuePumpTimer) clearTimeout(_statusQueuePumpTimer);
    _statusQueuePumpTimer = setTimeout(pumpStatusFetchQueue, STATUS_GLOBAL_MIN_GAP_MS - sinceGlobal);
    return;
  }
  // Prefer overdue metrics, but always give an older background request a turn
  // after priority. Deduplication bounds the queue to one entry per part.
  const duePriority = _statusFetchQueue.findIndex(function (v) { return v.part === 'priority' && v.at <= now; });
  const pick = duePriority >= 0 && _statusPreviousPart !== 'priority' ? duePriority : 0;
  const item = _statusFetchQueue.splice(pick, 1)[0];
  if (isHeavyStatusPart(item.part)) {
    const sinceHeavy = now - _statusLastHeavyStartMs;
    if (sinceHeavy < STATUS_HEAVY_MIN_GAP_MS) {
      item.at = now + (STATUS_HEAVY_MIN_GAP_MS - sinceHeavy);
      _statusFetchQueue.unshift(item);
      if (_statusQueuePumpTimer) clearTimeout(_statusQueuePumpTimer);
      _statusQueuePumpTimer = setTimeout(pumpStatusFetchQueue, STATUS_HEAVY_MIN_GAP_MS - sinceHeavy);
      return;
    }
    _statusLastHeavyStartMs = now;
  }
  const slot = {};
  _statusSlot = slot;
  _statusPreviousPart = item.part;
  _statusFetchInFlight = true;
  _statusLastGlobalFetchMs = now;
  let released = false;
  const release = function () {
    if (released) return;
    released = true;
    if (_statusSlot !== slot) return;
    _statusSlot = null;
    _statusFetchInFlight = false;
    if (_statusQueuePumpTimer) clearTimeout(_statusQueuePumpTimer);
    _statusQueuePumpTimer = setTimeout(pumpStatusFetchQueue, STATUS_GLOBAL_MIN_GAP_MS);
  };
  const queueWaitMs = Math.max(0, statusMonotonicNow() - (item.queuedAt || item.at));
  try {
    item.runner(release, { queueWaitMs: queueWaitMs });
  } catch (_) {
    release();
  }
}
let _statusFetchAbort = { priority: null, main: null, rs485: null };
let _statusLastFetchMs = { priority: -Infinity, main: -Infinity, rs485: -Infinity };
BACKGROUND_STATUS_PARTS.forEach(function (p) {
  _statusFetchAbort[p] = null;
  _statusLastFetchMs[p] = -Infinity;
});
let _statusLifecycleBound = false;

function statusRequestTimeout(part, _queueWaitMs) {
  return STATUS_TIMEOUT_MS[part] || 3500;
}

function isBenignStatusFetchError(e, timedOut) {
  if (!e) return true;
  if (e.stale) return true;
  if (e.name === 'AbortError' && !timedOut) return true;
  return false;
}

function abortStatusPart(part) {
  const ctrl = _statusFetchAbort[part];
  if (!ctrl) return;
  try { ctrl.abort(); } catch (_) {}
  _statusFetchAbort[part] = null;
}

function abortAllStatusFetches() {
  ['priority', 'main', 'rs485', 'services_fast', 'snapshot'].concat(BACKGROUND_STATUS_PARTS).forEach(abortStatusPart);
}

function clearStatusPollTimers() {
  Object.keys(_statusPollTimers).forEach(function (key) {
    if (_statusPollTimers[key]) {
      clearInterval(_statusPollTimers[key]);
      _statusPollTimers[key] = null;
    }
  });
  _statusInitTimeouts.forEach(function (id) { clearTimeout(id); });
  _statusInitTimeouts = [];
}

function resetBackgroundLoadedFlags() {
  Object.keys(backgroundLoaded).forEach(function (k) { backgroundLoaded[k] = false; });
}

function teardownStatusPolling() {
  _statusPollGeneration += 1;
  _statusSnapshotMode = false;
  _statusSnapshotBusy = false;
  _statusSnapshotLastFetchMs = -Infinity;
  _statusSnapshotApplied = {};
  clearStatusPollTimers();
  clearStatusFetchQueue();
  abortAllStatusFetches();
  widgetBusy.priority = false;
  Object.keys(backgroundBusy).forEach(function (k) { backgroundBusy[k] = false; });
  mainBundleRefreshQueued = false;
  rs485RefreshQueued = false;
  statusMainRoundBusy = false;
  _statusSlot = null;
  _statusFetchInFlight = false;
}

function canFetchStatusPart(part, force) {
  if (!force && isStatusPartPaused(part)) return false;
  if (!force && part !== 'main' && isStatusPartPaused('main')) return false;
  if (force) return true;
  const gap = STATUS_MIN_GAP_MS[part] || 1000;
  return (statusMonotonicNow() - (_statusLastFetchMs[part] ?? -Infinity)) >= gap;
}

/** Fetch status.cgi с AbortController, отменой предыдущего запроса той же части и проверкой поколения. */
function statusFetchJson(part, url, timeoutMs, gen, onTimeout) {
  abortStatusPart(part);
  const ctrl = new AbortController();
  _statusFetchAbort[part] = ctrl;
  const timer = setTimeout(function () {
    if (onTimeout) onTimeout();
    ctrl.abort();
  }, timeoutMs);
  const options = {
    cache: 'no-store',
    credentials: 'same-origin',
    signal: ctrl.signal
  };
  if (part === 'snapshot' && statusPageActive()) options.headers = {'X-SA02M-Dashboard': 'active'};
  return fetch(url, options).then(function (r) {
    if (!r.ok) throw new Error('HTTP ' + r.status);
    return r.json();
  }).then(function (d) {
    if (gen !== _statusPollGeneration || ctrl.signal.aborted) {
      throw Object.assign(new DOMException('Stale poll', 'AbortError'), { stale: true });
    }
    if (!d || d.error) throw new Error(d && d.error || 'Invalid status');
    return d;
  }).finally(function () {
    clearTimeout(timer);
    if (_statusFetchAbort[part] === ctrl) _statusFetchAbort[part] = null;
  });
}

function bindStatusPollingLifecycle() {
  if (_statusLifecycleBound) return;
  _statusLifecycleBound = true;
  // beforeunload can be cancelled; retire only a confirmed departure.
  window.addEventListener('pagehide', teardownStatusPolling);
  window.addEventListener('pageshow', function (e) {
    if (e.persisted) initStatusPolling();
  });
  let wasActive = statusPageActive();
  const reconcile = function () {
    const active = statusPageActive();
    if (active === wasActive) return;
    wasActive = active;
    if (!active) teardownStatusPolling();
    else initStatusPolling();
  };
  document.addEventListener('visibilitychange', reconcile);
  const pane = document.getElementById('tab-dashboard');
  if (pane && typeof MutationObserver !== 'undefined') {
    new MutationObserver(reconcile).observe(pane, {attributes: true, attributeFilter: ['class']});
  }
}

function startPriorityPollTimer(gen) {
  const tick = function () {
    if (gen !== _statusPollGeneration) return;
    fetchPriorityPart('priority');
  };
  _statusInitTimeouts.push(setTimeout(function () {
    if (gen !== _statusPollGeneration) return;
    tick();
    _statusPollTimers.priority = setInterval(tick, STATUS_POLL_INTERVAL_MS.priority);
  }, PRIORITY_POLL_PHASE_MS));
}

function startRs485PollTimer(gen) {
  const tick = function () {
    if (gen !== _statusPollGeneration) return;
    fetchStatusRs485();
  };
  _statusInitTimeouts.push(setTimeout(function () {
    if (gen !== _statusPollGeneration) return;
    tick();
    _statusPollTimers.rs485 = setInterval(tick, STATUS_POLL_INTERVAL_MS.rs485);
  }, RS485_POLL_PHASE_MS));
}

function startLightPartPollTimer(gen, part) {
  const phase = LIGHT_PART_PHASE_MS[part] || 0;
  const timerKey = 'part_' + part;
  const tick = function () {
    if (gen !== _statusPollGeneration) return;
    fetchBackgroundPart(part, null, false, null);
  };
  _statusInitTimeouts.push(setTimeout(function () {
    if (gen !== _statusPollGeneration) return;
    tick();
    _statusPollTimers[timerKey] = setInterval(tick, LIGHT_PART_PERIOD_MS);
  }, phase));
}

function startHeavyPartPollTimer(gen, part) {
  const phase = HEAVY_PART_PHASE_MS[part] || 0;
  const timerKey = 'part_' + part;
  const tick = function () {
    if (gen !== _statusPollGeneration) return;
    fetchBackgroundPart(part, null, false, null);
  };
  _statusInitTimeouts.push(setTimeout(function () {
    if (gen !== _statusPollGeneration) return;
    tick();
    _statusPollTimers[timerKey] = setInterval(tick, HEAVY_PART_PERIOD_MS);
  }, phase));
}

function startBackgroundPartPollTimer(gen, part) {
  if (LIGHT_STATUS_PARTS.indexOf(part) >= 0) {
    startLightPartPollTimer(gen, part);
  } else if (HEAVY_STATUS_PARTS.indexOf(part) >= 0) {
    startHeavyPartPollTimer(gen, part);
  } else {
    const phase = BACKGROUND_PART_PHASE_MS[part] || 0;
    const timerKey = 'part_' + part;
    const tick = function () {
      if (gen !== _statusPollGeneration) return;
      fetchBackgroundPart(part, null, false, null);
    };
    _statusInitTimeouts.push(setTimeout(function () {
      if (gen !== _statusPollGeneration) return;
      tick();
      _statusPollTimers[timerKey] = setInterval(tick, LIGHT_PART_PERIOD_MS);
    }, phase));
  }
}

function startAllBackgroundPartPollTimers(gen) {
  activeBackgroundParts().forEach(function (part) {
    startBackgroundPartPollTimer(gen, part);
  });
}

function applyStatusSnapshot(reply, epochs) {
  epochs = epochs || Object.assign({}, _statusSnapshotEpochs);
  const snapshot = reply && reply.snapshot;
  if (!snapshot || snapshot.schema !== 1 || !snapshot.parts || typeof snapshot.parts !== 'object' ||
      !Number.isFinite(snapshot.generated_uptime) || !Number.isFinite(reply.served_uptime) ||
      typeof snapshot.boot_id !== 'string' || !snapshot.boot_id) {
    throw new Error('Invalid dashboard snapshot');
  }
  const elapsed = reply.served_uptime - snapshot.generated_uptime;
  const parts = snapshot.parts;
  _statusSnapshotBoot = snapshot.boot_id;
  if (parts.blocks && !parts.blocks.error) _statusBlocksConfig = parts.blocks;
  ['priority'].concat(BACKGROUND_STATUS_PARTS, ['rs485']).forEach(function (part) {
    const original = parts[part];
    if ((part !== 'hardware' && !isStatusBlockEnabled(part)) || (original && original._status_disabled === true)) {
      if (part in backgroundLoaded) backgroundLoaded[part] = true;
      delete statusFreshness[part];
      return;
    }
    if (!original) {
      if (snapshot.errors && snapshot.errors[part]) noteStatusFailure(part, new Error('Collection failed'));
      else statusFreshness[part] = { warming: true, sourceAgeMs: null, receivedAt: statusMonotonicNow() };
      return;
    }
    const accepted = statusSnapshotBodyAllowed(part, reply, epochs);
    if (!accepted && (part !== 'services' || !_lastPartStatus.services)) return;
    const data = Object.assign({}, accepted ? original : _lastPartStatus.services);
    const sourceMeta = original._status_meta || {};
    if (accepted) data._status_meta = Object.assign({}, sourceMeta, {
      age_s: Number.isFinite(sourceMeta.age_s) && sourceMeta.age_s >= 0 && elapsed >= 0
        ? sourceMeta.age_s + elapsed : null
    });
    if (part === 'services') {
      const coordinator = parts.coordinator;
      data.port_coordinator = Object.assign({}, coordinator && coordinator.port_coordinator);
      const meta = coordinator && coordinator._status_meta;
      const age = meta && Number.isFinite(meta.age_s) && meta.age_s >= 0 && elapsed >= 0 ? meta.age_s + elapsed : null;
      const deadline = (meta && Number.isFinite(meta.ttl_s) ? meta.ttl_s : 0) +
        (statusRefreshBudgetMs(meta) + STATUS_SNAPSHOT_INTERVAL_MS + STATUS_SNAPSHOT_TIMEOUT_MS) / 1000;
      if (age === null || age > deadline || (snapshot.errors && snapshot.errors.coordinator)) {
        // Retain unfinished leases even when liveness can no longer be trusted.
        data.port_coordinator.available = false;
        data.port_coordinator.error = 'snapshot_unavailable';
      }
    }
    const apply = part === 'priority' ? applyPriorityStatus : part === 'rs485' ? applyRs485Status : getBackgroundPartApply(part);
    if (accepted) _statusSnapshotBodyRevision[part] = snapshot.boot_id + ':' + sourceMeta.sample_started_uptime + ':' + sourceMeta.measured_at;
    const revision = _statusSnapshotBodyRevision[part] + (part === 'services' ? JSON.stringify(data.port_coordinator) : '');
    if (apply && _statusSnapshotApplied[part] !== revision) {
      if (part !== 'priority' && part !== 'rs485') _lastPartStatus[part] = data;
      apply(data);
      _statusSnapshotApplied[part] = revision;
      if (part === 'priority') ['cpu', 'temp', 'ram', 'disk'].forEach(function (name) { writePriorityWarmupPart(name, data); });
    }
    if (part in backgroundLoaded) backgroundLoaded[part] = true;
    if (accepted) noteStatusSuccess(part, data);
    if (accepted && snapshot.errors && snapshot.errors[part]) noteStatusFailure(part, new Error('Collection failed'));
    if (reply.activity_ack === false || (snapshot.collection && snapshot.collection.activity_error)) {
      noteStatusFailure(part, new Error('Dashboard activity unavailable'));
    }
  });
  backgroundLoaded.main = activeBackgroundParts().every(function (part) { return backgroundLoaded[part]; });
  renderStatusFreshness();
}

function scheduleStatusSnapshotPoll(gen) {
  if (gen !== _statusPollGeneration || !_statusSnapshotMode || _statusSnapshotBusy || !statusPageActive()) return;
  if (_statusPollTimers.snapshot) clearTimeout(_statusPollTimers.snapshot);
  // Anchor the next request to actual queue admission. An early callback waits
  // only the remainder, and a late wake sends one request without catch-up.
  const delay = Math.max(0, Math.ceil(STATUS_SNAPSHOT_INTERVAL_MS - (statusMonotonicNow() - _statusSnapshotLastFetchMs)));
  _statusPollTimers.snapshot = setTimeout(function () {
    if (gen !== _statusPollGeneration) return;
    _statusPollTimers.snapshot = null;
    if (_statusSnapshotMode) fetchStatusSnapshot(false);
  }, delay);
}

function fetchStatusSnapshot(force, onReady, onUnavailable) {
  if (_statusSnapshotBusy || !statusPageActive()) return;
  const gen = _statusPollGeneration;
  if (!force && statusMonotonicNow() - _statusSnapshotLastFetchMs < STATUS_SNAPSHOT_INTERVAL_MS) {
    scheduleStatusSnapshotPoll(gen);
    return;
  }
  if (_statusPollTimers.snapshot) clearTimeout(_statusPollTimers.snapshot);
  _statusPollTimers.snapshot = null;
  _statusSnapshotBusy = true;
  scheduleStatusFetch('snapshot', 0, function (release) {
    if (gen !== _statusPollGeneration) { release(); return; }
    if (!statusPageActive()) { _statusSnapshotBusy = false; release(); return; }
    _statusSnapshotLastFetchMs = statusMonotonicNow();
    const epochs = Object.assign({}, _statusSnapshotEpochs);
    let timedOut = false;
    statusFetchJson('snapshot', 'cgi-bin/status_snapshot.cgi', STATUS_SNAPSHOT_TIMEOUT_MS, gen, function () { timedOut = true; })
      .then(function (reply) {
        applyStatusSnapshot(reply, epochs);
        _statusSnapshotMode = true;
        renderStatusFreshness();
        if (onReady) onReady();
      })
      .catch(function (error) {
        if (gen !== _statusPollGeneration || isBenignStatusFetchError(error, timedOut)) return;
        if (!_statusSnapshotMode && onUnavailable) { onUnavailable(); return; }
        ['priority'].concat(activeBackgroundParts(), ['rs485']).forEach(function (part) {
          if (isStatusBlockEnabled(part) || part === 'hardware') noteStatusFailure(part, error);
        });
      })
      .finally(function () {
        if (gen === _statusPollGeneration) _statusSnapshotBusy = false;
        release();
        scheduleStatusSnapshotPoll(gen);
      });
  });
}

function initStatusPolling() {
  teardownStatusPolling();
  bindStatusPollingLifecycle();
  if (!statusPageActive()) return;
  resetBackgroundLoadedFlags();
  clearHwHintPending();
  _statusBlocksConfig = null;
  const gen = _statusPollGeneration;
  let pollingStarted = false;

  const scheduleInitial = function () {
    if (pollingStarted || gen !== _statusPollGeneration) return;
    pollingStarted = true;
    BACKGROUND_STATUS_PARTS.forEach(function (p) {
      if (!shouldFetchBackgroundPart(p)) backgroundLoaded[p] = true;
    });
    if (!isStatusBlockEnabled('rs485')) backgroundLoaded.rs485 = true;
    _statusPollTimers.freshness = setInterval(renderStatusFreshness, 1000);
    startPriorityPollTimer(gen);
    startAllBackgroundPartPollTimers(gen);
    startRs485PollTimer(gen);
    if (isStatusBlockEnabled('services')) {
      _statusInitTimeouts.push(setTimeout(function () {
        if (gen !== _statusPollGeneration) return;
        fetchServicesFast(gen);
      }, SERVICES_FAST_PHASE_MS));
    }
    bootstrapBackgroundWidgets(gen);
  };

  const deferScheduleInitial = function () {
    if (typeof requestAnimationFrame === 'function') {
      requestAnimationFrame(function () { requestAnimationFrame(scheduleInitial); });
    } else {
      _statusInitTimeouts.push(setTimeout(scheduleInitial, 0));
    }
  };

  fetchStatusSnapshot(true, function () {
    if (gen !== _statusPollGeneration || pollingStarted) return;
    pollingStarted = true;
    _statusPollTimers.freshness = setInterval(renderStatusFreshness, 1000);
  }, function () {
    // One capability probe per page generation. Older boards keep the existing
    // bounded scheduler; a running snapshot mode never starts duplicate polls.
    fetchStatusBlocksConfig(deferScheduleInitial);
    _statusInitTimeouts.push(setTimeout(scheduleInitial, 600));
  });
}

function isStatusPartPaused(part) {
  return (statusPauseUntil[part] || 0) > statusMonotonicNow();
}

function setStatusPartPause(part, ms) {
  statusPauseUntil[part] = statusMonotonicNow() + ms;
}

const statusFreshness = {};
let _lastPortCoordinator = null;
/* Dashboard names for the freshness banner: a part id is a wire name, not a
   label the Operator knows. Keys: priority, rs485 and BACKGROUND_STATUS_PARTS. */
const STATUS_PART_LABELS = {
  priority: 'CPU, температура, ОЗУ, диск', rs485: 'RS-485', storage: 'Накопители', time: 'Время',
  uptime: 'Uptime', network: 'Сеть', load: 'Нагрузка', system: 'Система', services: 'Службы', hardware: 'Оборудование'
};
function statusPartLabel(part) {
  return statusText(STATUS_PART_LABELS[part] || part);
}
/* Freshness deadline = source TTL (`_status_meta.ttl_s`, status.cgi's cache table
   is its one home) + the poll-side deadline derived from the scheduler tables
   above — never a constant. With one request in flight at a time
   (scheduleStatusFetch) a part's next successful poll lags its 6/12 s timer by
   the whole queue: on bench 136 (2026-10-21, no fault) the background set
   cycled every 23–30 s and rs485 every 18–23 s, and the old «ttl + 2 periods»
   flagged healthy parts «Данные устарели» between two HTTP 200s on every cycle.
   The bound used here is the queue's own guarantee, not a measurement: one
   slot per queued part (dedupe), each slot at most its timeout plus the global
   gap (a heavy slot at least the heavy gap), background parts FIFO with a due
   priority allowed between any two slots, priority itself waiting for the
   request in flight plus one background slot (it jumps the FIFO, never twice
   in a row). Loose by design: the banner is a warning floor, not a speed SLA
   (docs/contracts/status-polling.md); a request that fails or times out is
   reported at once through noteStatusFailure, the deadline only covers silence.
   A part never fetched this page load has no entry and is neither. */
function statusPartPeriodMs(part) {
  if (STATUS_POLL_INTERVAL_MS[part]) return STATUS_POLL_INTERVAL_MS[part];
  return HEAVY_STATUS_PARTS.indexOf(part) >= 0 ? HEAVY_PART_PERIOD_MS : LIGHT_PART_PERIOD_MS;
}
/** Longest time one request of `part` can hold the single-flight slot. */
function statusSlotMs(part) {
  const timeout = STATUS_TIMEOUT_MS[part] || 3500;
  return Math.max(timeout, isHeavyStatusPart(part) ? STATUS_HEAVY_MIN_GAP_MS : 0) + STATUS_GLOBAL_MIN_GAP_MS;
}
const _statusPollDeadlineMs = {};
function statusPollDeadlineMs(part) {
  if (_statusPollDeadlineMs[part]) return _statusPollDeadlineMs[part];
  const polled = ['priority', 'rs485'].concat(BACKGROUND_STATUS_PARTS);
  const others = polled.filter(function (p) { return p !== part && p !== 'priority'; });
  const slots = others.map(statusSlotMs);
  const wait = part === 'priority'
    ? 2 * Math.max.apply(null, slots)
    : slots.reduce(function (sum, ms) { return sum + ms; }, 0) + (others.length + 1) * statusSlotMs('priority');
  _statusPollDeadlineMs[part] = statusPartPeriodMs(part) + wait + statusSlotMs(part);
  return _statusPollDeadlineMs[part];
}
function statusRefreshBudgetMs(meta) {
  const seconds = meta && meta.refresh_budget_s;
  if (!Number.isFinite(seconds) || seconds < 0) return 0;
  const ms = seconds * 1000;
  return Number.isFinite(ms) ? ms : 0;
}
function statusStaleAfter(part, ttlMs, refreshBudgetMs) {
  if (_statusSnapshotMode) return (ttlMs || 0) + (refreshBudgetMs || 0) + STATUS_SNAPSHOT_INTERVAL_MS + STATUS_SNAPSHOT_TIMEOUT_MS;
  return (ttlMs || 0) + statusPollDeadlineMs(part);
}
/* Existing freshness tick; update local quality only when it changes. */
function renderStatusFreshness() {
  const now = statusMonotonicNow();
  Object.keys(statusFreshness).forEach(function (part) {
    if (!isStatusBlockEnabled(part)) return;
    const f = statusFreshness[part];
    const age = f.sourceAgeMs == null || now < f.receivedAt ? null : f.sourceAgeMs + now - f.receivedAt;
    const state = f.warming ? 'warming' : f.error ? 'error' : age == null ? 'unknown' : age > statusStaleAfter(part, f.ttlMs, f.refreshBudgetMs) ? 'stale' : 'fresh';
    f.state = state;
  });
  renderDashboardCardQuality();
}
function renderDashboardCardQuality() {
  const rank = {fresh: 0, warming: 1, stale: 2, unknown: 3, error: 4};
  document.querySelectorAll('#tab-dashboard [data-status-parts]').forEach(function (card) {
    const parts = card.dataset.statusParts.split(' ').filter(isStatusBlockEnabled);
    const issues = [];
    let state = 'fresh';
    parts.forEach(function (part) {
      const f = statusFreshness[part];
      const quality = f && f.state || 'unknown';
      if (rank[quality] > rank[state]) state = quality;
      if (quality !== 'fresh') issues.push(statusPartLabel(part) + ': ' + statusText(quality === 'warming' ? 'Подготовка данных' : quality === 'error' ? 'Ошибка обновления' : quality === 'stale' ? 'Данные устарели' : 'Возраст данных неизвестен'));
    });
    if (_lastPortCoordinator && (parts.indexOf('services') >= 0 || parts.indexOf('rs485') >= 0)) {
      const lines = portCoordinatorLines(_lastPortCoordinator);
      issues.push.apply(issues, lines);
      if (lines.length && state === 'fresh') state = 'unknown';
    }
    const title = issues.join('; ');
    if (card.dataset.statusState !== state) card.dataset.statusState = state;
    if (card.title !== title) card.title = title;
    const disclosure = card.querySelector('.dashboard-quality');
    if (!disclosure) return;
    const summary = disclosure.querySelector('summary');
    const description = disclosure.querySelector('.dashboard-quality-text');
    const label = statusText('Состояние') + (title ? ': ' + title : '');
    if (summary.getAttribute('aria-label') !== label) summary.setAttribute('aria-label', label);
    if (description.textContent !== title) description.textContent = title;
    if (disclosure.hidden !== !title) disclosure.hidden = !title;
    if (!title && disclosure.open) disclosure.open = false;
  });
}
function statusText(text) {
  return window.sa02mI18n ? window.sa02mI18n.t(text) : text;
}
function noteStatusFailure(part, err) {
  statusFailures[part] = (statusFailures[part] || 0) + 1;
  const f = statusFreshness[part] || (statusFreshness[part] = { sourceAgeMs: null, receivedAt: statusMonotonicNow() });
  f.warming = false;
  f.error = String(err && err.message || 'Request failed');
  if (statusFailures[part] >= 5) setStatusPartPause(part, 25000);
  renderStatusFreshness();
}
function noteStatusSuccess(part, data) {
  statusFailures[part] = 0;
  statusPauseUntil[part] = 0;
  if (part !== 'main') {
    const meta = data && data._status_meta;
    statusFreshness[part] = {
      receivedAt: statusMonotonicNow(), error: null,
      sourceAgeMs: meta && Number.isFinite(meta.age_s) && meta.age_s >= 0 ? meta.age_s * 1000 : null,
      ttlMs: meta && Number.isFinite(meta.ttl_s) && meta.ttl_s >= 0 ? meta.ttl_s * 1000 : 0,
      refreshBudgetMs: statusRefreshBudgetMs(meta)
    };
  }
  renderStatusFreshness();
}

function cssVar(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}
function threshColor(val, warnAt, critAt) {
  return val >= critAt ? cssVar('--meter-red') : val >= warnAt ? cssVar('--meter-yellow') : cssVar('--meter-cyan');
}
// Tag a dashboard value with a threshold class so the mobile KPI tiles (where the
// progress bar is hidden, main.css ≤560) still carry the warn/crit colour cue.
// Desktop keeps the bars; the CSS only colours the value at ≤560. Guarded.
// Render a KPI value as a large number + a smaller unit (Operator 2026-07-19:
// «значения крупнее, размерности меньше»). Splits the leading numeric part from
// the unit suffix; the .v-unit is shrunk by CSS on the mobile KPI tiles only.
// Uses createElement/textContent (no HTML injection).
function setValUnit(id, str) {
  var el = document.getElementById(id);
  if (!el) return;
  var s = String(str);
  var m = s.match(/^([\d., \s-]+)(.*)$/);
  el.textContent = '';
  if (!m) { el.textContent = s; return; }
  var num = m[1].replace(/\s+$/, '');
  var unit = m[2];
  var nEl = document.createElement('span');
  nEl.className = 'v-num';
  nEl.textContent = num;
  el.appendChild(nEl);
  if (unit) {
    var uEl = document.createElement('span');
    uEl.className = 'v-unit';
    uEl.textContent = unit;
    el.appendChild(uEl);
  }
}
// Storage KPI (RAM / disk): on the mobile KPI tile the big value is the PERCENT
// and the sub is «used из total» on one line (Operator 2026-07-19); desktop keeps
// «used» as the value and «из total» as the sub. Re-evaluated each poll.
function setStorageKpi(base, usedKb, totalKb, pct) {
  var mobile = window.matchMedia && window.matchMedia('(max-width: 560px)').matches;
  if (mobile) {
    // Big value = percent; sub = «used из total» on ONE line (Operator 2026-07-19:
    // «свободно free» made it wrap to 2 lines — dropped so it stays one line).
    setValUnit(base + '-val', pct + '%');
    setText(base + '-sub', fmtKB(usedKb) + ' ' + uiT('из') + ' ' + fmtKB(totalKb));
  } else {
    setValUnit(base + '-val', fmtKB(usedKb));
    setText(base + '-sub', uiT('из') + ' ' + fmtKB(totalKb));
  }
}
function setValThresh(id, val, warnAt, critAt) {
  var el = document.getElementById(id);
  if (!el) return;
  el.classList.remove('val-warn', 'val-crit');
  var v = parseFloat(val);
  if (isNaN(v)) return;
  if (v >= critAt) el.classList.add('val-crit');
  else if (v >= warnAt) el.classList.add('val-warn');
}

/** USB / microSD: префикс полей в JSON — usb_* или sd_* */
function applyRemovableDisk(mounted, base, d) {
  const val = document.getElementById(base + '-val');
  const detail = document.getElementById(base + '-detail');
  const sub = document.getElementById(base + '-sub');
  if (!val || !detail) return;
  if (!mounted) {
    val.textContent = uiT('НЕТ');
    val.classList.add('widget-val-removable-empty');
    detail.classList.add('dash-kpi-bar-spacer');
    detail.setAttribute('aria-hidden', 'true');
    detail.style.display = '';
    if (sub) sub.style.display = 'none';
    return;
  }
  val.classList.remove('widget-val-removable-empty');
  detail.classList.remove('dash-kpi-bar-spacer');
  detail.removeAttribute('aria-hidden');
  detail.style.display = '';
  if (sub) sub.style.display = '';
  const used = d[base + '_used_kb'];
  const total = d[base + '_total_kb'];
  const free = d[base + '_free_kb'];
  const pct = parseInt(d[base + '_pct'], 10) || 0;
  setText(base + '-val', fmtKB(used));
  setText(base + '-sub', uiT('из') + ' ' + fmtKB(total));
  setText(base + '-pct', pct + '%');
  setText(base + '-free', uiT('свободно') + ' ' + fmtKB(free));
  const bar = document.getElementById(base + '-bar');
  if (bar) {
    bar.style.width = pct + '%';
    bar.style.background = threshColor(pct, 70, 90);
  }
}

let _lastPriorityStatus = null;

function applyPriorityStatus(d) {
  _lastPriorityStatus = d;

  /* CPU */
  if (d.cpu_usage !== undefined) {
    setValUnit('cpu-val', d.cpu_usage + '%');
    setValThresh('cpu-val', d.cpu_usage, 60, 80);
    const cpuBar = document.getElementById('cpu-bar');
    if (cpuBar) {
      cpuBar.style.width = Math.min(100, Math.max(0, parseFloat(d.cpu_usage) || 0)) + '%';
      cpuBar.style.background = threshColor(d.cpu_usage, 60, 80);
    }
  }

  /* RAM */
  if (d.ram_used_kb !== undefined) {
    setStorageKpi('ram', d.ram_used_kb, d.ram_total_kb, d.ram_pct);
    setValThresh('ram-val', d.ram_pct, 70, 90);
    setText('ram-pct', d.ram_pct + '%');
    setText('ram-free', uiT('свободно') + ' ' + fmtKB(d.ram_free_kb));
    const ramBar = document.getElementById('ram-bar');
    if (ramBar) {
      ramBar.style.width = d.ram_pct + '%';
      ramBar.style.background = threshColor(d.ram_pct, 70, 90);
    }
  }

  /* SWAP — слот зарезервирован до первого ответа priority; без swap после загрузки — убираем */
  const sb = document.getElementById('swap-block');
  if (d.swap_total_kb > 0) {
    if (sb) {
      sb.style.display = '';
      sb.classList.add('swap-active');
      sb.classList.remove('swap-block-collapsed');
      sb.removeAttribute('aria-hidden');
    }
    setText('swap-pct', d.swap_pct + '%');
    setText('swap-lbl', fmtKB(d.swap_used_kb) + ' / ' + fmtKB(d.swap_total_kb));
    const swapBar = document.getElementById('swap-bar');
    if (swapBar) {
      swapBar.style.width = d.swap_pct + '%';
      swapBar.style.background = d.swap_pct > 80 ? cssVar('--meter-red') : cssVar('--meter-orange');
    }
  } else if (sb) {
    sb.classList.remove('swap-active');
    sb.setAttribute('aria-hidden', 'true');
    sb.classList.add('swap-block-collapsed');
    sb.style.display = 'none';
  }

  /* Температура: шкала 30–100 °C; цвет <70 зелёный, 70–80 жёлтый, ≥80 красный */
  if (d.temp_c !== undefined) {
    setValUnit('temp-val', d.temp_c + '°C');
    setValThresh('temp-val', d.temp_c, 70, 80);
    const tempBar = document.getElementById('temp-bar');
    const tempHint = document.getElementById('temp-gauge-hint');
    const tc = parseFloat(d.temp_c) || 0;
    if (tempBar) {
      tempBar.style.width = tempToGaugePct(d.temp_c) + '%';
      tempBar.style.background = tc >= 80 ? cssVar('--meter-red') : tc >= 70 ? cssVar('--meter-yellow') : cssVar('--meter-green');
    }
    if (tempHint) {
      tempHint.textContent = uiT(tc >= 80 ? 'Выше нормы' : 'В норме');
    }
  }

  /* Disk */
  if (d.disk_used_kb !== undefined) {
    setStorageKpi('disk', d.disk_used_kb, d.disk_total_kb, d.disk_pct);
    setValThresh('disk-val', d.disk_pct, 70, 90);
    setText('disk-pct', d.disk_pct + '%');
    setText('disk-free', uiT('свободно') + ' ' + fmtKB(d.disk_free_kb));
    const diskBar = document.getElementById('disk-bar');
    if (diskBar) {
      diskBar.style.width = d.disk_pct + '%';
      diskBar.style.background = threshColor(d.disk_pct, 70, 90);
    }
  }
}

function applyStorageStatus(d) {
  if (d.usb_modem_present) {
    applyUsbModem(d);
  } else {
    var sv = document.getElementById('usb-storage-view');
    var mv = document.getElementById('usb-modem-view');
    var tt = document.getElementById('usb-widget-title');
    if (sv) sv.style.display = '';
    if (mv) mv.style.display = 'none';
    if (tt) tt.textContent = uiT('USB-flash');
    setUsbWidgetIcon('storage');
    applyRemovableDisk(!!d.usb_mounted, 'usb', d);
  }
  applyRemovableDisk(!!d.sd_mounted, 'sd', d);
}

/* Иконка-чип USB-виджета: флешка или модем — по фактически подключённому устройству */
var USB_WIDGET_ICONS = {
  storage: '<svg viewBox="0 0 24 24"><rect x="8" y="9" width="8" height="12" rx="1.5"/><path d="M10 9V4a1 1 0 0 1 1-1h2a1 1 0 0 1 1 1v5"/><path d="M11 6h.01M13 6h.01"/></svg>',
  modem: '<svg viewBox="0 0 24 24"><path d="M5 12.55a11 11 0 0 1 14.08 0"/><path d="M8.53 15.61a6 6 0 0 1 6.95 0"/><path d="M12 19h.01"/></svg>'
};

function setUsbWidgetIcon(kind) {
  var ico = document.getElementById('usb-widget-ico');
  if (!ico || ico.dataset.kind === kind) return;
  ico.innerHTML = USB_WIDGET_ICONS[kind] || USB_WIDGET_ICONS.storage;
  ico.dataset.kind = kind;
}

function applyUsbModem(d) {
  var sv = document.getElementById('usb-storage-view');
  var mv = document.getElementById('usb-modem-view');
  var tt = document.getElementById('usb-widget-title');
  var detail = document.getElementById('usb-detail');
  if (sv) sv.style.display = 'none';
  if (mv) mv.style.display = '';
  if (detail) detail.style.display = 'none';
  if (tt) tt.textContent = uiT('USB-модем');
  setUsbWidgetIcon('modem');

  var stateEl = document.getElementById('usb-modem-state-val');
  if (stateEl) {
    var st = d.usb_modem_state || '';
    if (st === 'up') {
      stateEl.textContent = uiT('Подключён');
      stateEl.className = 'widget-val on';
    } else if (st === 'init') {
      stateEl.textContent = uiT('Инициализация');
      stateEl.className = 'widget-val';
    } else if (st === 'down' || st === 'unknown' || st === '') {
      stateEl.textContent = uiT('Нет сети');
      stateEl.className = 'widget-val off';
    } else {
      stateEl.textContent = st;
      stateEl.className = 'widget-val';
    }
  }

  var parts = [d.usb_modem_vendor, d.usb_modem_model].filter(function(s) { return s && s.trim(); });
  setText('usb-modem-model', parts.join(' — ') || '');

  var iface = d.usb_modem_iface ? '[' + d.usb_modem_iface + ']' : '';
  setText('usb-modem-ip', d.usb_modem_ip ? d.usb_modem_ip + ' ' + iface : iface);

  var rx = typeof d.usb_modem_rx === 'number' ? fmtBytes(d.usb_modem_rx) : '—';
  var tx = typeof d.usb_modem_tx === 'number' ? fmtBytes(d.usb_modem_tx) : '—';
  setText('usb-modem-traffic', uiT('↓ ' + rx + ' / ↑ ' + tx));
}

function applyTimeStatus(d) {
  if (d.datetime_sys) setText('time-sys-disp', d.datetime_sys);
  else if (d.datetime) setText('time-sys-disp', d.datetime);
  if (document.getElementById('time-rtc-disp')) {
    const utc = (d.rtc_datetime !== undefined && d.rtc_datetime !== null)
      ? String(d.rtc_datetime).trim()
      : '';
    // Prefer the device-local value; fall back to raw UTC for a cached-JS /
    // older-CGI device that does not yet emit rtc_datetime_local.
    const local = (d.rtc_datetime_local !== undefined && d.rtc_datetime_local !== null)
      ? String(d.rtc_datetime_local).trim()
      : '';
    setRtcReadout(local || utc, utc);
  }
}

function refreshTimeReadouts() {
  fetch('cgi-bin/config.cgi', { cache: 'no-store', credentials: 'same-origin' })
    .then(r => r.json())
    .then(d => {
      applyTimeStatus({ datetime: d.datetime, rtc_datetime: d.rtc_datetime ?? '', rtc_datetime_local: d.rtc_datetime_local ?? '' });
    })
    .catch(() => {});
}

window.refreshTimeReadouts = refreshTimeReadouts;

function applyUptimeStatus(d) {
  var sec = d.uptime_sec ?? d.uptime_s;
  // Mobile KPI tile shows only the two most significant units (Operator);
  // desktop keeps the full string. Re-evaluated each poll (uptime re-polls).
  var mobile = window.matchMedia && window.matchMedia('(max-width: 560px)').matches;
  setText('uptime-val', (mobile ? fmtUptime2 : fmtUptime)(sec));
}

/** Плейсхолдер pill (ширина «Нет линка») — резерв места до ответа status.cgi. */
function ethPillPlaceholderText() {
  return uiT('Нет линка');
}

/** Показывает только «Линк» / «Нет линка»; до ответа status.cgi и при absent — pill невидим, место зарезервировано. */
function applyEthIfaceState(spanId, operstate) {
  const el = document.getElementById(spanId);
  if (!el) return;
  // The «Линк / Нет линка» pill is replaced by a coloured block-title background
  // (Operator 2026-07-19): green (translucent + outline) when the link is up,
  // grey otherwise. The pill span itself is kept hidden for a11y compatibility.
  el.textContent = '';
  el.setAttribute('hidden', 'hidden');
  el.setAttribute('aria-hidden', 'true');
  el.className = 'eth-state eth-state-hidden';
  const title = el.closest ? el.closest('.eth-hdr-title') : null;
  if (!title) return;
  const s = (operstate === undefined || operstate === null) ? '' : String(operstate).trim().toLowerCase();
  title.classList.remove('eth-link-up', 'eth-link-down');
  title.classList.add(s === 'up' ? 'eth-link-up' : 'eth-link-down');
}

/** Dashboard Ethernet widget: «Static: 1.2.3.4» или «DHCP: 1.2.3.4». */
function formatEthIpWidget(ipRaw, modeRaw) {
  const ip = (ipRaw !== undefined && ipRaw !== null) ? String(ipRaw).trim() : '';
  let mode = (modeRaw !== undefined && modeRaw !== null) ? String(modeRaw).trim().toLowerCase() : '';
  if (ip && mode !== 'dhcp' && mode !== 'static') mode = 'static';
  if (mode === 'dhcp') {
    const prefix = uiT('DHCP:');
    return ip ? `${prefix} ${ip}` : prefix;
  }
  if (mode === 'static') {
    const prefix = uiT('Static:');
    return ip ? `${prefix} ${ip}` : prefix;
  }
  return ip || '—';
}

function applyNetworkStatus(d) {
  applyEthIfaceState('eth0-state', d.eth0_operstate);
  applyEthIfaceState('eth1-state', d.eth1_operstate);
  setText('eth0-rx', fmtTrafficBytes(d.net_rx_bytes || 0));
  setText('eth0-tx', fmtTrafficBytes(d.net_tx_bytes || 0));
  setText('eth1-rx', fmtTrafficBytes(d.net1_rx_bytes || 0));
  setText('eth1-tx', fmtTrafficBytes(d.net1_tx_bytes || 0));
  setText('eth0-ip', formatEthIpWidget(d.eth0_ip, d.eth0_mode));
  setText('eth1-ip', formatEthIpWidget(d.eth1_ip, d.eth1_mode));
  if (d.ip) setText('tb-ip', d.ip);
}

function applyLoadStatus(d) {
  setText('load-1',  d.load_1  || '—');
  setText('load-5',  d.load_5  || '—');
  setText('load-15', d.load_15 || '—');
  // Always short «Проц.:» so it fits one line next to «… МГц» in Нагрузка.
  setText('proc-info', uiT('Проц.: ' + (d.proc_running || 0) + ' / ' + (d.proc_total || 0)));
  if (d.cpu_freq_mhz) {
    const thr = d.cpu_throttle ? ' (' + d.cpu_throttle + '%)' : '';
    setText('cpu-freq', d.cpu_freq_mhz + ' ' + uiT('МГц') + thr);
  } else {
    setText('cpu-freq', '0 ' + uiT('МГц'));
  }
}

function applySystemStatus(d) {
  _lastSystemStatus = d;
  if (d.cpu_model) setText('cpu-model',   d.cpu_model);
  else setText('cpu-model', '\u00a0');
  const armbianEl = document.getElementById('armbian-info');
  if (d.armbian_version) {
    setText('armbian-info', d.armbian_version);
    if (armbianEl) armbianEl.classList.remove('widget-sub-inert');
  } else if (armbianEl) {
    armbianEl.textContent = '\u00a0';
    armbianEl.classList.add('widget-sub-inert');
  }
  if (d.kernel) {
    var kernelKind = (d.kernel_is_rt === 1 || d.kernel_is_rt === true) ? uiT('RT') : uiT('без RT');
    setText('kernel-info', uiT('Ядро:') + ' ' + d.kernel + ' · ' + kernelKind);
  } else {
    setText('kernel-info', '\u00a0');
  }

  updateCpuProfileTile(d);

  const btn = document.getElementById('storage-format-toggle');
  const lbl = document.getElementById('storage-format-toggle-label');
  if (btn) {
    const installed = d.storage_mount_installed === 1;
    const installedKnown = installed || d.storage_mount_installed === 0;
    const valueKnown = d.storage_auto_format === 0 || d.storage_auto_format === 1;
    const on = d.storage_auto_format === 1;
    const ready = installed && valueKnown;
    btn.dataset.storageReady = ready ? '1' : '0';
    btn.dataset.storageOn = on ? '1' : '0';
    btn.disabled = !ready;
    btn.className = 'btn btn-danger system-action-btn';
    const label = !installedKnown || (installed && !valueKnown) ? 'Нет данных'
      : !installed ? 'НЕ УСТАНОВЛЕНО' : on ? 'ВКЛЮЧЕНО' : 'ОТКЛЮЧЕНО';
    if (lbl) { lbl.dataset.i18n = label; lbl.textContent = uiT(label); }
    if (!installedKnown || (installed && !valueKnown)) {
      btn.title = uiT('Нет данных');
    } else if (!installed) {
      btn.title = uiT('Нет storage-mount — выполните установку системы (install.sh)');
    } else {
      btn.title = uiT('Нажмите, чтобы переключить: при выкл. раздел без ФС или NTFS не форматируется');
    }
  }
}

function toggleStorageAutoFormat() {
  const btn = document.getElementById('storage-format-toggle');
  if (!btn || btn.disabled) return;
  const on = btn.dataset.storageOn === '1';
  setStorageAutoFormat(on ? 0 : 1);
}

function fetchWithTimeout(url, options, timeoutMs) {
  const c = new AbortController();
  const outer = options && options.signal;
  const abort = function () { c.abort(); };
  if (outer) {
    if (outer.aborted) c.abort();
    else outer.addEventListener('abort', abort, { once: true });
  }
  const cleanup = function () {
    clearTimeout(t);
    if (outer) outer.removeEventListener('abort', abort);
  };
  const t = setTimeout(function () { c.abort(); cleanup(); }, timeoutMs || 12000);
  return fetch(url, Object.assign({}, options || {}, { signal: c.signal })).then(function (r) {
    ['json', 'text', 'blob', 'arrayBuffer', 'formData'].forEach(function (name) {
      if (typeof r[name] !== 'function') return;
      const read = r[name].bind(r);
      r[name] = function () { return read().finally(cleanup); };
    });
    return r;
  }, function (e) { cleanup(); throw e; });
}

function setStorageAutoFormat(enabled) {
  const btn = document.getElementById('storage-format-toggle');
  if (!btn || btn.disabled || btn.dataset.storageReady !== '1') return;
  const body = 'enabled=' + encodeURIComponent(enabled ? '1' : '0');
  fetchWithTimeout('cgi-bin/storage_format_set.cgi', {
    method: 'POST',
    headers: withCsrfHeaders({ 'Content-Type': 'application/x-www-form-urlencoded' }),
    body,
    credentials: 'same-origin'
  }, 12000)
    .then(function (r) { return r.json(); })
    .then(function (j) {
      if (j.ok) {
        fetchSystemWidget();
        toast(enabled ? 'ВКЛЮЧЕНО' : 'ОТКЛЮЧЕНО', 'success');
      } else if (j.error === 'storage_tools_not_installed') {
        toast('На устройстве не установлен storage-mount (запустите установщик)', 'error');
      } else {
        toast('Ошибка: ' + (j.error || 'unknown'), 'error');
      }
    })
    .catch(function (e) {
      if (e && e.name === 'AbortError') {
        toast('Таймаут запроса — интерфейс не завис, повторите', 'error');
      } else {
        toast('Нет связи с сервером', 'error');
      }
    });
}

let _lastPartStatus = {};
let _lastServicesStatus = null;

function getBackgroundPartApply(part) {
  switch (part) {
    case 'storage': return applyStorageStatus;
    case 'time': return applyTimeStatus;
    case 'uptime': return applyUptimeStatus;
    case 'network': return applyNetworkStatus;
    case 'load': return applyLoadStatus;
    case 'system': return applySystemStatus;
    case 'services': return applyServicesStatus;
    case 'hardware': return applyHardwareStatus;
    default: return null;
  }
}

function allBackgroundPartsLoaded() {
  return activeBackgroundParts().every(function (p) { return backgroundLoaded[p]; });
}

function syncMainLoadedFlag() {
  backgroundLoaded.main = allBackgroundPartsLoaded();
}

function applyCachedBackgroundPartsI18n() {
  BACKGROUND_STATUS_PARTS.forEach(function (part) {
    const d = _lastPartStatus[part];
    const applyFn = getBackgroundPartApply(part);
    if (d && applyFn) applyFn(d);
  });
}

function portCoordinatorLines(snapshot) {
  if (!snapshot) return [];
  const lines = [];
  if (!snapshot.available) lines.push(statusText(snapshot.error === 'snapshot_unavailable'
    ? 'Нет свежих данных о координаторе портов' : 'Координатор портов недоступен'));
  const purposes = { gateway: 'Шлюз', scan: 'Поиск', flasher: 'Настройка устройств' };
  (Array.isArray(snapshot.leases) ? snapshot.leases : []).forEach(function (lease) {
    let text = String(lease.port || '') + ': ' + statusText(purposes[lease.purpose] || 'Операция с портом');
    if (lease.phase !== 'owned') text += ' · ' + statusText(lease.phase === 'recovering' ? 'Восстановление' : 'Подготовка');
    if (Array.isArray(lease.services) && lease.services.length) text += ' · ' + statusText('Приостановлены целиком') + ': ' + lease.services.join(', ');
    lines.push(text);
  });
  Object.entries(snapshot.services || {}).forEach(function (entry) {
    const unit = entry[0], state = entry[1];
    lines.push(unit + ': ' + statusText(state.phase === 'restore_failed' ? 'Ошибка восстановления службы' : state.phase === 'stopping' ? 'Останавливается' : 'Приостановлено'));
  });
  return lines;
}
function renderPortCoordinator(snapshot) {
  _lastPortCoordinator = snapshot || null;
  renderDashboardCardQuality();
}

function applyServicesStatus(d) {
  _lastServicesStatus = d;
  renderPortCoordinator(d.port_coordinator);
  renderServicesDynamic(d);
  applyVplcNavLink(d);
}

/* Sidebar «vPLC ↗» (index.html #nav-vplc, a static node outside every
   renderer-owned container) follows svc_vplc_ui — status.cgi's probe of the
   vPLC page server: the vplc-plant-ui unit file installed AND its unix socket
   /run/vplc-plant-ui/ui.sock (the one nginx /vplc/ proxies to) present; systemd
   removes the socket's directory when the unit stops, so a socket means a bound
   server (docs/contracts/vplc-page-seam.md §3-§4). Running → shown; stopped or absent →
   hidden on the next services poll (the part is cached up to 45 s, so a
   just-stopped page can still answer 502 until then). A payload without the field (an
   older backend, the part disabled → "unknown") leaves the link as it is. */
function applyVplcNavLink(d) {
  const link = document.getElementById('nav-vplc');
  if (!link || !d || typeof d.svc_vplc_ui !== 'string' || d.svc_vplc_ui === 'unknown') return;
  // Navigation remains reachable during startup; the readiness badge is separate.
  link.hidden = !(svcStateIsActive(d.svc_vplc_ui) || normSvcState(d.svc_vplc_ui) === 'activating');
}

window.refreshMainStatusI18n = function () {
  applyCachedBackgroundPartsI18n();
  renderStatusFreshness();
};

window.refreshPriorityStatusI18n = function () {
  if (_lastPriorityStatus) applyPriorityStatus(_lastPriorityStatus);
};

window.refreshServicesDynamicI18n = function () {
  if (_lastServicesStatus) renderServicesDynamic(_lastServicesStatus);
};

function deviceTitleRu(variant) {
  return variant === 'sa02m-2eth'
    ? 'Сервер автоматизации СА-02м-2'
    : 'Сервер автоматизации СА-02м';
}

// Short model name for the mobile topbar (main.css ≤700 shows this instead of
// the full title so the compact cloud-style controls fit on the logo's row).
function deviceTitleShort(variant) {
  return variant === 'sa02m-2eth' ? 'СА-02м-2' : 'СА-02м';
}

function applyDeviceTitle() {
  const title = document.getElementById('device-title');
  if (!title) return;
  const ru = deviceTitleRu(_boardVariant);
  title.textContent = window.sa02mI18n ? window.sa02mI18n.t(ru) : ru;
  // Full-text tooltip so the ellipsis (mobile topbar, main.css ≤700) never
  // truncates without a title; mirrors the current variant + language.
  title.setAttribute('title', title.textContent);
  // Short model name — the mobile topbar shows this (СА-02м / СА-02м-2);
  // translated so EN mode shows the Latin SA-02m like the full title. Guarded.
  var shortEl = document.getElementById('device-title-short');
  if (shortEl) {
    var shortRu = deviceTitleShort(_boardVariant);
    shortEl.textContent = window.sa02mI18n ? window.sa02mI18n.t(shortRu) : shortRu;
  }
}

window.applyDeviceTitle = applyDeviceTitle;

function applyVariantVisibility(variant) {
  const v = variant || 'sa02m-1eth';
  _boardVariant = v;
  document.querySelectorAll('[data-hide-for]').forEach(function(el) {
    const hideFor = el.dataset.hideFor.split(/\s+/).filter(Boolean);
    el.style.display = hideFor.includes(v) ? 'none' : '';
  });
  const ethGrid = document.querySelector('.network-eth-grid');
  if (ethGrid) {
    ethGrid.classList.toggle('network-eth-grid-single', v !== 'sa02m-2eth');
  }
  const title = document.getElementById('device-title');
  if (title) applyDeviceTitle();
  const netDesc = document.getElementById('network-page-desc');
  if (netDesc) {
    netDesc.textContent = uiT(v === 'sa02m-2eth'
      ? 'Конфигурация Ethernet № 1 и № 2'
      : 'Конфигурация Ethernet № 1');
  }
  if (!backgroundLoaded.rs485) renderRs485Skeleton();
}

let _lastHwMetrics = null;

function hwMetricsPayloadValid(d) {
  return !!(d && (d.hw_configured !== undefined || d.hw_poll_disabled !== undefined));
}

function clearHwHintPending() {
  const hint = document.getElementById('hw-hint');
  if (!hint) return;
  hint.textContent = '';
  hint.style.display = 'none';
}

function applyHardwareStatus(d) {
  if (!hwMetricsPayloadValid(d)) return;
  _lastHwMetrics = d;
  const hint = document.getElementById('hw-hint');
  if (hint) {
    let msg = '';
    if (d.hw_i2c_busy === 1) {
      msg = 'ШИНА I2C ЗАНЯТА ДРУГОЙ СЛУЖБОЙ';
    } else if (d.hw_i2c_expander_absent === 1) {
      msg = 'НЕТ СВЯЗИ С МИКРОСХЕМОЙ РАСШИРЕНИЯ I2C';
    } else if (d.hw_configured === 0 && d.hw_poll_disabled !== 1) {
      msg = 'Каналы не заданы — отредактируйте /etc/sa02m_hw.conf';
    }
    const messages = msg ? [uiT(msg)] : [];
    if (d.hw_poll_disabled === 1) {
      messages.push(uiT('Сохранённые показания; автоопрос отключён'));
      const age = d._status_meta && d._status_meta.age_s;
      if (typeof age !== 'number' || !Number.isFinite(age) || age < 0) {
        messages.push(uiT('Возраст данных неизвестен'));
      }
    }
    hint.textContent = messages.join(' · ');
    hint.style.display = messages.length ? '' : 'none';
  }
  if (d.hw_variant !== undefined) applyVariantVisibility(d.hw_variant);
  applyHwChannel('hw-do-st', 'do', d.hw_do);
  applyHwChannel('hw-beep-st', 'beeper', d.hw_beeper);
  applyHwChannel('hw-led-st', 'alarm_led', d.hw_alarm_led);
  let usbPl = d.hw_usb_power;
  clearPendingUsbPowerIfServerMatches(usbPl);
  // An older cached producer exposes only the legacy wall-clock deadline.
  const usbPending = typeof pendingUsbPowerMonotonicUntil === 'number'
    ? performance.now() < pendingUsbPowerMonotonicUntil
    : Date.now() < pendingUsbPowerUntil;
  if (pendingUsbPowerVal !== null && usbPending) {
    usbPl = pendingUsbPowerVal;
  }
  applyHwChannel('hw-usb-st', 'usb_power', usbPl);
  const pin = (k, legacy) => (d[k] !== undefined ? !!d[k] : !!legacy);
  const anyHw = !!d.hw_configured;
  setHwChannelBtns('do',        pin('hw_pin_do', anyHw));
  setHwChannelBtns('beeper',    pin('hw_pin_beeper', anyHw));
  setHwChannelBtns('alarm_led', pin('hw_pin_alarm_led', anyHw));
  setHwChannelBtns('usb_power', pin('hw_pin_usb_power', anyHw));
}

function applyRs485Status(d) {
  if (d.rs485 && d.rs485.length) renderRs485(d.rs485);
}

function fetchPriorityPart(_part, persist = true) {
  if (_statusSnapshotMode) { fetchStatusSnapshot(false); return; }
  if (widgetBusy.priority) return;
  if (!canFetchStatusPart('priority', false)) return;
  scheduleStatusFetch('priority', 0, function (release, meta) {
    const gen = _statusPollGeneration;
    if (widgetBusy.priority) { release(); return; }
    if (!canFetchStatusPart('priority', false)) { release(); return; }
    widgetBusy.priority = true;
    _statusLastFetchMs.priority = statusMonotonicNow();
    let timedOut = false;
    const queueWaitMs = meta && meta.queueWaitMs ? meta.queueWaitMs : 0;
    statusFetchJson('priority', 'cgi-bin/status.cgi?part=priority', statusRequestTimeout('priority', queueWaitMs), gen, function () {
      timedOut = true;
    })
      .then(d => {
        if (d.error) return;
        applyPriorityStatus(d);
        if (persist) ['cpu', 'temp', 'ram', 'disk'].forEach((part) => writePriorityWarmupPart(part, d));
        noteStatusSuccess('priority', d);
      })
      .catch((e) => {
        if (gen !== _statusPollGeneration) return;
        if (isBenignStatusFetchError(e, timedOut)) return;
        noteStatusFailure('priority', e);
      })
      .finally(() => {
        if (gen === _statusPollGeneration) widgetBusy.priority = false;
        release();
      });
  });
}

/** Поколение опроса HW: увеличивается после hw_set, чтобы отложенный JSON не затирал UI свежими кнопками. */
let mainStatusEpoch = 0;
function bumpMainStatusEpoch() {
  mainStatusEpoch++;
  statusSnapshotBarrier('hardware');
}

function fetchBackgroundPart(part, applyFn, force, onDone) {
  if (_statusSnapshotMode && !force) {
    fetchStatusSnapshot(false);
    if (onDone) onDone(false);
    return;
  }
  if (BACKGROUND_STATUS_PARTS.indexOf(part) >= 0 && !shouldFetchBackgroundPart(part)) {
    backgroundLoaded[part] = true;
    if (onDone) onDone(false);
    return;
  }
  if (backgroundBusy[part]) {
    if (part === 'rs485') rs485RefreshQueued = true;
    if (onDone) onDone(false);
    return;
  }
  if (!force && !canFetchStatusPart(part, false)) {
    if (onDone) onDone(false);
    return;
  }
  if (!applyFn && part !== 'rs485') applyFn = getBackgroundPartApply(part);
  if (part !== 'rs485' && !applyFn) {
    if (onDone) onDone(false);
    return;
  }
  scheduleStatusFetch(part, 0, function (release, meta) {
    const gen = _statusPollGeneration;
    if (backgroundBusy[part]) {
      if (part === 'rs485') rs485RefreshQueued = true;
      release();
      if (onDone) onDone(false);
      return;
    }
    if (!force && !canFetchStatusPart(part, false)) {
      release();
      if (onDone) onDone(false);
      return;
    }
    backgroundBusy[part] = true;
    _statusLastFetchMs[part] = statusMonotonicNow();
    let timedOut = false;
    let reported = false;
    const reportDone = function (failed) {
      if (reported) return;
      reported = true;
      if (onDone) onDone(!!failed);
    };
    let url = 'cgi-bin/status.cgi?part=' + encodeURIComponent(part);
    if (force) url += '&no_cache=1';
    const epochAtStart = part === 'hardware' ? mainStatusEpoch : null;
    const apply = applyFn || applyRs485Status;
    const queueWaitMs = meta && meta.queueWaitMs ? meta.queueWaitMs : 0;
    statusFetchJson(part, url, statusRequestTimeout(part, queueWaitMs), gen, function () {
      timedOut = true;
    })
      .then(d => {
        if (epochAtStart !== null && epochAtStart !== mainStatusEpoch) return;
        if (d.error) return;
        if (part === 'services' && force) {
          statusSnapshotBarrier('services');
          _statusSnapshotBodyRevision.services = 'readback:' + _statusSnapshotEpochs.services;
          delete _statusSnapshotApplied.services;
        }
        if (part === 'rs485') {
          apply(d);
        } else {
          _lastPartStatus[part] = d;
          apply(d);
        }
        backgroundLoaded[part] = true;
        noteStatusSuccess(part, d);
      })
      .catch((e) => {
        if (gen !== _statusPollGeneration) return;
        if (isBenignStatusFetchError(e, timedOut)) return;
        noteStatusFailure(part, e);
        reportDone(true);
        if (gen === _statusPollGeneration && part === 'hardware' && !backgroundLoaded.hardware) {
          _statusInitTimeouts.push(setTimeout(function () {
            if (gen !== _statusPollGeneration) return;
            fetchBackgroundPart('hardware', applyHardwareStatus, true);
          }, 800));
        }
      })
      .finally(() => {
        if (gen !== _statusPollGeneration) { release(); return; }
        backgroundBusy[part] = false;
        if (part === 'rs485' && rs485RefreshQueued) {
          rs485RefreshQueued = false;
          fetchBackgroundPart('rs485', applyRs485Status);
        }
        reportDone(false);
        release();
      });
  });
}

/**
 * One-shot early paint of the services list on init: hits
 * status.cgi?part=services&fast=1, which skips the `sudo CTL list` refinement; a
 * cold build still takes ~4 s on the board (bench 1.135, 2026-11-11), a cached
 * answer well under 1 s. The recurring full `services`
 * heavy poll (phase 6500) then refines disabled/masked states. Queued through
 * scheduleStatusFetch under a distinct 'services_fast' key so it is NOT deduped
 * against the full 'services' poll and is treated as a LIGHT fetch (no 2.2 s
 * heavy gap), while still respecting the 350 ms global gap. Best-effort: on any
 * failure the full poll paints the list as before. backgroundLoaded.services is
 * left for the full poll to set, so its refinement is never skipped.
 */
function fetchServicesFast(gen) {
  if (!isStatusBlockEnabled('services')) return;
  if (backgroundLoaded.services) return;
  scheduleStatusFetch('services_fast', 0, function (release, meta) {
    if (gen !== _statusPollGeneration || backgroundLoaded.services) {
      release();
      return;
    }
    const url = 'cgi-bin/status.cgi?part=services&fast=1';
    const queueWaitMs = meta && meta.queueWaitMs ? meta.queueWaitMs : 0;
    statusFetchJson('services_fast', url, statusRequestTimeout('services_fast', queueWaitMs), gen, function () {})
      .then(function (d) {
        if (gen !== _statusPollGeneration || !d || d.error || backgroundLoaded.services) return;
        _lastPartStatus.services = d;
        applyServicesStatus(d);
      })
      .catch(function () { /* best-effort — the full services poll is the real one */ })
      .finally(function () { release(); });
  });
}

function fetchStatusMain(force) {
  if (_statusSnapshotMode && !force) { fetchStatusSnapshot(false); return; }
  if (statusMainRoundBusy) {
    if (force) mainBundleRefreshQueued = true;
    return;
  }
  if (!canFetchStatusPart('main', !!force)) return;
  statusMainRoundBusy = true;
  const generation = _statusPollGeneration;
  _statusLastFetchMs.main = statusMonotonicNow();
  let pending = 0;
  let roundHadFailure = false;
  const finishPart = function (failed) {
    if (generation !== _statusPollGeneration) return;
    if (failed) roundHadFailure = true;
    pending -= 1;
    if (pending > 0) return;
    statusMainRoundBusy = false;
    syncMainLoadedFlag();
    if (!roundHadFailure) noteStatusSuccess('main');
    if (mainBundleRefreshQueued) {
      mainBundleRefreshQueued = false;
      fetchStatusMain(true);
    }
  };
  activeBackgroundParts().forEach(function (part) {
    pending += 1;
    const phase = BACKGROUND_PART_PHASE_MS[part] || 0;
    const launch = function () {
      if (generation !== _statusPollGeneration) return;
      fetchBackgroundPart(part, null, !!force, finishPart);
    };
    if (phase === 0) {
      launch();
    } else {
      _statusInitTimeouts.push(setTimeout(launch, phase));
    }
  });
  if (pending === 0) statusMainRoundBusy = false;
}

function fetchSystemWidget() {
  fetchBackgroundPart('system', applySystemStatus);
}

function shortGitSha(sha) {
  if (sha == null || typeof sha !== 'string') return '—';
  const s = sha.trim();
  if (!s) return '—';
  return s.length <= 7 ? s : s.slice(0, 7);
}

function deployedRefDisplay(j) {
  if (j && j.deployed_commit != null && typeof j.deployed_commit === 'string' && j.deployed_commit.trim()) {
    return shortGitSha(j.deployed_commit);
  }
  if (j && j.deployed_label != null && String(j.deployed_label).trim()) {
    return String(j.deployed_label).trim();
  }
  return '—';
}

/** ISO UTC → DD.MM.YY HH:mm:ss (например 22.05.26 12:09:35). */
function fmtWebUpdChecked(raw) {
  if (raw == null || raw === '') return '—';
  const s = String(raw).trim();
  if (!s || s === '—') return '—';
  const m = s.match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})/);
  if (m) {
    return m[3] + '.' + m[2] + '.' + m[1].slice(-2) + ' ' + m[4] + ':' + m[5] + ':' + m[6];
  }
  return s;
}

/** semver M.M.P[.S]: -1 if a<b, 0 equal, 1 if a>b; null if invalid */
function compareSemver(a, b) {
  const re = /^(\d+)\.(\d+)\.(\d+)(?:\.(\d+))?$/;
  const ma = re.exec(String(a).trim());
  const mb = re.exec(String(b).trim());
  if (!ma || !mb) return null;
  const pa = [+ma[1], +ma[2], +ma[3], ma[4] != null ? +ma[4] : 0];
  const pb = [+mb[1], +mb[2], +mb[3], mb[4] != null ? +mb[4] : 0];
  const len = Math.max(pa.length, pb.length);
  for (let i = 0; i < len; i++) {
    const na = pa[i] || 0;
    const nb = pb[i] || 0;
    if (na > nb) return 1;
    if (na < nb) return -1;
  }
  return 0;
}

function webUpdResolveAvailable(j) {
  if (!j || typeof j !== 'object' || j.error) return null;
  // Legacy checks omit selection. A malformed binding must not become a legacy request.
  if (j.selection != null && (typeof j.selection !== 'string' || !/^[a-f0-9]{64}$/.test(j.selection))) return null;
  const depVer = j.deployed_version != null ? String(j.deployed_version).trim() : '';
  const remVer = j.remote_version != null ? String(j.remote_version).trim() : '';
  if (depVer && remVer) {
    const cmp = compareSemver(depVer, remVer);
    // Dotted-integer compare wins over update_available / commit fallback:
    // current ≥ available (e.g. 1.0.6.37 vs origin/main 1.0.6.29) is not an update.
    if (cmp !== null) return cmp < 0;
    return null;
  }
  if (j.update_available === false) return false;
  if (j.update_available === true) return true;
  const rem = String(j.remote_commit || '').trim().toLowerCase();
  if (!rem) return null;
  const dep = String(j.deployed_commit || '').trim().toLowerCase();
  if (dep) {
    return dep !== rem && !rem.startsWith(dep) && !dep.startsWith(rem.slice(0, 7));
  }
  const lab = deployedRefDisplay(j).toLowerCase();
  if (lab !== '—' && /^[a-f0-9]{7,40}$/.test(lab)) {
    return lab !== rem && !rem.startsWith(lab);
  }
  return null;
}

// Data-derived only (audit C9): the answer is in the last check payload.
// Until 1.0.6.39 this also regex-probed the RENDERED status text («Обновлений
// нет» / «No updates available») — a DICT wording change, a third locale or
// the i18n observer not having run yet silently re-opened or jammed a
// root-launching POST. Derive, never scrape.
function webUpdOnlineApplyAllowed(j) {
  return webUpdResolveAvailable(j) === true;
}

// The CGI's explicit refusals (docs/contracts/web-update.md): each gets its
// own status line and keeps Apply disabled, instead of the generic «Ошибка
// обновления» + error toast. null = not a refusal (the caller's normal path).
function webUpdApplyRefusal(j) {
  if (!j || j.ok !== false) return null;
  const code = String(j.error_code || '');
  const recovery = {
    E_MEMORY: 'Мало свободной оперативной памяти. Остановите лишние службы и повторите попытку.',
    E_BOOTSTRAP_REQUIRED: 'Перед обновлением выполните install.sh --refresh из проверенной версии',
    E_RECOVERY_REQUIRED: 'Сначала восстановите незавершённое обновление',
    E_BUSY: 'Порт занят другой операцией — дождитесь её завершения'
  };
  if (recovery[code]) return { status: recovery[code], tone: 'is-err', canApply: false };
  if (code === 'E_NO_UPDATE') {
    return { status: 'Обновлений нет', tone: 'is-ok', canApply: false };
  }
  if (code === 'E_CHECK_STALE') {
    return { status: 'Сведения об обновлении устарели — нажмите «Проверить»', tone: 'is-warn', canApply: false };
  }
  if (code === 'E_CSRF') {
    // The app.js fetch wrapper has ALREADY reacted to this body (proxy toast /
    // token refresh + retry / logout — selective-csrf-policy.md «Реакция
    // панели»); here it is only the widget's honest line: no status re-check
    // (the launch never ran), Apply per the last check's data, and no second
    // toast (toast:false — _webUpdFinishRefused honours it).
    return { status: 'Ошибка защиты сессии — повторите действие', tone: 'is-err',
             canApply: webUpdOnlineApplyAllowed(_webUpdLastCheck), toast: false };
  }
  return null;
}

function webUpdSetOnlineApplyEnabled(canApply) {
  _webUpdOnlineCanApply = !!canApply && !_webUpdTxnActive;
  const applyBtn = document.getElementById('web-upd-apply-btn');
  if (!applyBtn) return;
  applyBtn.hidden = false;
  applyBtn.disabled = !_webUpdOnlineCanApply;
  applyBtn.setAttribute('aria-disabled', applyBtn.disabled ? 'true' : 'false');
  applyBtn.title = applyBtn.disabled && webUpdResolveAvailable(_webUpdLastCheck) === false ? uiT('Обновлений нет') : '';
  if (!_webUpdTxnActive) applyBtn.textContent = uiT('Применить');
}

function webUpdVersionDisplay(ver, commitOrLabel, fallbackLabel) {
  const v = ver != null && String(ver).trim() ? String(ver).trim() : '';
  if (v) return v;
  if (commitOrLabel != null && typeof commitOrLabel === 'string' && commitOrLabel.trim()) {
    return shortGitSha(commitOrLabel);
  }
  if (fallbackLabel != null && String(fallbackLabel).trim() && String(fallbackLabel).trim() !== '—') {
    return String(fallbackLabel).trim();
  }
  return '—';
}

function applyWebUpdateCheckUI(j) {
  if (!j || typeof j !== 'object' || j.error === 'unauthorized') {
    _webUpdLastCheck = null;
    webUpdSetOnlineApplyEnabled(false);
    return;
  }
  _webUpdLastCheck = j;
  const depVer = webUpdVersionDisplay(j.deployed_version, j.deployed_commit, deployedRefDisplay(j));
  const remVer = webUpdVersionDisplay(j.remote_version, j.remote_commit, null);
  setText('web-upd-deployed-ver', depVer);
  setText('web-upd-remote-ver', remVer);
  setText('web-upd-source', j.source === 'site' ? 'cyntron.ru' : j.source === 'github' ? 'GitHub' : '—');
  setText('web-upd-checked', fmtWebUpdChecked(j.checked_at));
  if (_webUpdTxnActive) return;
  const st = document.getElementById('web-upd-status');
  if (!st) {
    webUpdSetOnlineApplyEnabled(webUpdOnlineApplyAllowed(j));
    return;
  }
  st.classList.remove('is-ok', 'is-warn', 'is-err', 'is-muted');
  const emsg = j.error && j.error !== 'no_cache_yet' ? String(j.error) : '';
  const ua = webUpdResolveAvailable(j);
  if (ua === true) {
    const github = j.source === 'github';
    st.textContent = github
      ? uiT('GitHub. Установка по коммиту без подписи пакета .sa02m.')
      : uiT('Доступно обновление');
    st.classList.add(github ? 'is-warn' : 'is-ok');
    st.hidden = false;
  } else if (ua === false) {
    st.textContent = uiT('Обновлений нет');
    st.classList.add('is-muted');
    st.hidden = false;
  } else if (emsg || j.selection != null) {
    if (emsg === 'incompatible_update') st.textContent = uiT('Обновление несовместимо с контроллером.');
    else if (emsg === 'invalid_catalog') st.textContent = uiT('Не удалось проверить каталог обновлений.');
    else if (emsg === 'network_or_git_failed') st.textContent = uiT('Сервер обновлений недоступен. Можно выбрать файл .fit или .sa02m.');
    else st.textContent = uiT('Проверка не удалась.');
    st.classList.add('is-err');
    st.hidden = false;
  } else {
    st.textContent = '';
    st.hidden = true;
  }
  // Internet Apply only — file-package apply is a different control.
  webUpdSetOnlineApplyEnabled(ua === true);
}

// A cached GET started on tab entry must never supersede a later manual check.
var _webUpdCheckGeneration = 0;
function loadWebUpdateStatus() {
  const button = document.getElementById('web-upd-check-btn');
  if (_webUpdTxnActive || (button && button.disabled)) return;
  const generation = ++_webUpdCheckGeneration;
  fetchWithTimeout('cgi-bin/web_update_check.cgi', {
    credentials: 'same-origin',
    cache: 'no-store'
  }, 8000)
    .then(function (r) { return r.json(); })
    .then(function (j) { if (generation === _webUpdCheckGeneration) applyWebUpdateCheckUI(j); })
    .catch(function () { if (generation === _webUpdCheckGeneration) applyWebUpdateCheckUI(null); });
}

function checkWebUpdatesManual() {
  if (_webUpdTxnActive) return;
  const generation = ++_webUpdCheckGeneration;
  const btn = document.getElementById('web-upd-check-btn');
  if (btn) btn.disabled = true;
  webUpdSetOnlineApplyEnabled(false);
  _webUpdSetStatus('Проверка…', 'is-muted');
  _webUpdSetProgress(true);
  fetchWithTimeout('cgi-bin/web_update_check.cgi?force=1', {
    method: 'POST',
    credentials: 'same-origin',
    cache: 'no-store',
    headers: withCsrfHeaders()
  }, 30000)
    .then(function (r) { return r.json(); })
    .then(function (j) {
      if (generation !== _webUpdCheckGeneration || _webUpdTxnActive) return;
      applyWebUpdateCheckUI(j);
      if (j.error === 'unauthorized') {
        _webUpdSetStatus('Сессия истекла', 'is-err');
        toast('Сессия истекла', 'error');
      } else if (j.error && j.error !== 'no_cache_yet') {
        toast('Проверка не удалась.', 'error');
      } else {
        const ua = webUpdResolveAvailable(j);
        if (ua === true) toast('Доступно обновление', 'info');
        else if (ua === false) toast('Обновлений нет', 'success');
        else toast('Проверка выполнена', 'info');
      }
    })
    .catch(function (e) {
      if (generation !== _webUpdCheckGeneration || _webUpdTxnActive) return;
      applyWebUpdateCheckUI(null);
      _webUpdSetStatus('Проверка не удалась.', 'is-err');
      if (e && e.name === 'AbortError') {
        toast('Таймаут — повторите', 'error');
      } else {
        toast('Нет связи с сервером', 'error');
      }
    })
    .finally(function () {
      if (generation !== _webUpdCheckGeneration || _webUpdTxnActive) return;
      _webUpdSetProgress(false);
      if (btn) btn.disabled = false;
    });
}

var _webUpdPollTimer = null;
var _webUpdPollBackoffMs = 2000;
var _webUpdPollInFlight = false;
var _webUpdTxnActive = false;
var _webUpdExpected = null;
var _webUpdFinalChecks = 0;
var _webUpdOfflineReady = false;
var _webUpdInspect = null;
var _webUpdInspectGeneration = 0;
var _webUpdLastCheck = null;
var _webUpdOnlineCanApply = false;
var _factoryResetBackupDone = false;
var _factoryResetPollTimer = null;
var _factoryResetPollBackoffMs = 2000;
var _factoryResetPollInFlight = false;
var _factoryResetPollTries = 0;

var WEB_UPD_STAGE_UI = {
  upload: 'Загрузка файла…',
  uploaded: 'Проверка пакета…',
  validating: 'Проверка пакета…',
  backing_up: 'Создание резервной копии…',
  applying: 'Установка…',
  verifying: 'Проверка сервисов…',
  committing: 'Проверка сервисов…',
  done: 'Обновление установлено. Страница обновится через 5 с…',
  checking_version: 'Проверка установленной версии…',
  unconfirmed: 'Установка не подтверждена. Проверьте текущую версию и журнал событий.',
  disconnect: 'Плата применяет обновление. Повторное подключение…',
  error: 'Ошибка',
  cancelled: 'Обновление отменено',
  rolling_back: 'Откат…',
  rolled_back: 'Выполнен откат'
};

function _webUpdSetStatus(text, kind) {
  var st = document.getElementById('web-upd-status');
  if (!st) return;
  st.className = 'web-upd-status' + (kind ? ' ' + kind : '');
  st.textContent = text ? uiT(text) : '';
  st.hidden = !text;
}

// A busy operation without a measurement must never reuse the last percentage.
function _webUpdSetProgress(active, pct) {
  const bar = document.getElementById('web-upd-progress');
  if (!bar) return;
  const fill = document.getElementById('web-upd-progress-fill');
  const label = document.getElementById('web-upd-progress-label');
  const measured = active && Number.isFinite(pct);
  const percent = measured ? Math.max(0, Math.min(100, Math.round(pct))) : null;
  bar.hidden = !active;
  if (measured) bar.setAttribute('aria-valuenow', String(percent));
  else bar.removeAttribute('aria-valuenow');
  if (fill) fill.style.width = measured ? percent + '%' : '';
  if (label) label.textContent = measured ? percent + '%' : '';
}

function _webUpdLegacyStatus(j) {
  if (!j || typeof j !== 'object') return '';
  if (j.legacy && typeof j.legacy === 'object' && j.legacy.status != null) {
    return String(j.legacy.status);
  }
  if (j.status != null) return String(j.status);
  return '';
}

function _webUpdStageText(j) {
  if (!j || typeof j !== 'object') return '';
  if (j.cancel_requested && !_webUpdIsTerminal(j)) return 'Отмена запрошена — ожидается завершение операции';
  var stage = String(j.stage || '').trim();
  if (j.stale === true) {
    // The CGI saw no live runner for the transaction (docs/contracts/web-update.md
    // «GET — состояние»): say where it stopped and what the operator does next —
    // recover at boot hands a complete tree to sa02m-update-verify, so the reboot
    // finishes the update instead of rolling it back (1.0.6.52).
    var stageLabel = WEB_UPD_STAGE_UI[stage] || stage || '—';
    return 'Обновление прервано на этапе «' + uiT(stageLabel) + '». Перезагрузите плату — при загрузке проверка завершится сама.';
  }
  if (stage === 'rolled_back') {
    var rm = j.error_message != null ? String(j.error_message) : '';
    return rm ? ('Выполнен откат: ' + rm) : WEB_UPD_STAGE_UI.rolled_back;
  }
  if (stage === 'error') {
    var em = j.error_message != null ? String(j.error_message) : '';
    return em ? ('Ошибка: ' + em) : 'Ошибка обновления';
  }
  if (WEB_UPD_STAGE_UI[stage]) return WEB_UPD_STAGE_UI[stage];
  var legacy = _webUpdLegacyStatus(j);
  if (legacy === 'running') return 'Загрузка и установка обновления…';
  if (legacy === 'done') return WEB_UPD_STAGE_UI.done;
  if (legacy === 'error') return 'Ошибка обновления. См. Журнал событий.';
  return '';
}

/** Route update debug output to the shared Event Log panel (not the narrow update tile). */
function _webUpdShowLog(log) {
  if (log == null || log === '') return;
  var box = document.getElementById('log-box');
  if (!box) return;
  box.classList.remove('log-box-ssh-debug');
  var text = String(log);
  if (typeof renderLogText === 'function') {
    renderLogText(box, text);
  } else {
    box.textContent = text;
    box.scrollTop = box.scrollHeight;
  }
}

function _webUpdIsTerminal(j) {
  if (j && j.stale === true) return true;   // the runner is gone — nothing will move this
  var stage = String((j && j.stage) || '').trim();
  if (stage === 'done' || stage === 'error' || stage === 'cancelled' ||
      stage === 'rolled_back') return true;
  var legacy = _webUpdLegacyStatus(j);
  return legacy === 'done' || legacy === 'error';
}

function _webUpdIsBusy(j) {
  if (!j) return false;
  var stage = String(j.stage || '').trim();
  // An inspected upload waits for the operator. No runner is polling it.
  if (stage === 'uploaded') return false;
  if (stage && stage !== 'idle' && stage !== 'done' && stage !== 'error' &&
      stage !== 'cancelled' && stage !== 'rolled_back') return true;
  return _webUpdLegacyStatus(j) === 'running';
}

function setOfflineUpdateEnabled(ready, reason) {
  _webUpdOfflineReady = !!ready;
  var pick = document.getElementById('web-upd-file-pick-btn');
  var input = document.getElementById('web-upd-file-input');
  var hint = document.getElementById('web-upd-file-disabled-hint');
  var msg = reason || 'Доступно после обновления до версии с поддержкой загрузки из файла';
  if (pick) {
    pick.disabled = !ready || _webUpdTxnActive;
    pick.title = ready ? '' : uiT(msg);
  }
  if (input) input.disabled = !ready || _webUpdTxnActive;
  if (hint) {
    hint.hidden = !!ready;
    if (!ready) hint.textContent = uiT(msg);
  }
}

function initOfflineUpdateUi() {
  probeOfflineUpdateCapability();
}

// A reload may straddle the controller restart. Scope the pending receipt to
// this tab and panel path (including the controller prefix in the cloud).
function webUpdReceiptKey() {
  return 'sa02m-update:' + location.pathname;
}

function webUpdSaveExpected(expected) {
  _webUpdExpected = expected;
  try {
    const key = webUpdReceiptKey();
    if (expected) sessionStorage.setItem(key, JSON.stringify(expected));
    else sessionStorage.removeItem(key);
  } catch (_) { /* In-memory matching still works without session storage. */ }
}

function webUpdResume() {
  if (_webUpdTxnActive) return;
  let pending;
  try {
    pending = JSON.parse(sessionStorage.getItem(webUpdReceiptKey()));
  } catch (_) { /* No previous receipt in this tab. */ }
  if (pending && typeof pending.id === 'string' && typeof pending.version === 'string') {
    _webUpdTxnActive = true;
    webUpdSetOnlineApplyEnabled(false);
    _webUpdExpected = pending;
    _webUpdSetStatus(WEB_UPD_STAGE_UI.checking_version, 'is-warn');
    _webUpdSetProgress(true);
    _webUpdStartPolling();
    return;
  }
  // An unrelated finished operation on first visit is not a confirmation.
  fetchWithTimeout('cgi-bin/web_update_apply.cgi', {
    credentials: 'same-origin',
    cache: 'no-store'
  }, 8000)
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (j) {
      if (!_webUpdTxnActive && j && _webUpdIsBusy(j) && !_webUpdIsTerminal(j)) {
        _webUpdTxnActive = true;
        webUpdSetOnlineApplyEnabled(false);
        setOfflineUpdateEnabled(_webUpdOfflineReady);
        var fileApply = document.getElementById('web-upd-file-apply-btn');
        if (fileApply) fileApply.disabled = true;
        _webUpdApplyTxnUI(j);
        // A different tab can observe progress but did not accept this install.
        _webUpdStartPolling();
      }
    })
    .catch(function () { /* ignore */ });
}

function probeOfflineUpdateCapability() {
  webUpdResume();
  // A first load still needs the capability response even when resuming.
  if (_webUpdTxnActive && _webUpdOfflineReady) return;
  const generation = ++_webUpdInspectGeneration;
  // Inspection can revalidate the whole package on reload (controller limit 120 s).
  fetchWithTimeout('cgi-bin/web_update_upload.cgi', {
    credentials: 'same-origin',
    cache: 'no-store'
  }, 125000)
    .then(function (r) {
      return r.text().then(function (t) {
        var j = null;
        try { j = JSON.parse(t); } catch (e) { j = null; }
        return { r: r, j: j };
      });
    })
    .then(function (x) {
      if (generation !== _webUpdInspectGeneration) return;
      var j = x.j;
      if (!x.r.ok || !j || typeof j !== 'object' || j.error === 'unauthorized') {
        applyOfflineInspectUI(null);
        setOfflineUpdateEnabled(false);
        return;
      }
      var msg = String(j.error_message || j.error || '');
      if (j.error_code === 'E_CMD' && /missing|inspect|upload_receive|sudo/i.test(msg)) {
        applyOfflineInspectUI(null);
        setOfflineUpdateEnabled(false,
          'Доступно после обновления до версии с поддержкой загрузки из файла');
        return;
      }
      setOfflineUpdateEnabled(true);
      if (j.inspect && typeof j.inspect === 'object' && j.ok !== false) {
        applyOfflineInspectUI(j.inspect, j);
      } else if (!_webUpdTxnActive) {
        applyOfflineInspectUI(null);
      }
    })
    .catch(function () {
      if (generation !== _webUpdInspectGeneration) return;
      applyOfflineInspectUI(null);
      setOfflineUpdateEnabled(false);
    });
}

function pickOfflineUpdateFile() {
  var input = document.getElementById('web-upd-file-input');
  if (_webUpdTxnActive || !input || input.disabled) return;
  input.value = '';
  input.onchange = function () {
    var file = input.files && input.files[0];
    if (file && !_webUpdTxnActive) {
      applyOfflineInspectUI(null);
      uploadOfflineUpdateFile(file);
    }
  };
  input.click();
}

function applyOfflineInspectUI(inspect, wrap) {
  _webUpdInspect = inspect && inspect.signature_ok === true && inspect.compatible === true &&
    typeof inspect.version === 'string' && compareSemver(inspect.version, '0.0.0') === 1 &&
    (!wrap || wrap.ok !== false) ? inspect : null;
  var applyBtn = document.getElementById('web-upd-file-apply-btn');
  if (applyBtn) applyBtn.disabled = !_webUpdInspect || _webUpdTxnActive;
  var cancelBtn = document.getElementById('web-upd-file-cancel-btn');
  if (cancelBtn && !_webUpdTxnActive) {
    cancelBtn.hidden = !inspect;
    cancelBtn.disabled = !inspect;
  }
  var box = document.getElementById('web-upd-inspect');
  if (!box) return;
  if (!inspect) {
    box.hidden = true;
    return;
  }
  box.hidden = false;
  setText('web-upd-pkg-ver', inspect.version || (wrap && wrap.target_version) || '—');
  setText('web-upd-pkg-commit', inspect.commit || inspect.repo_commit || '—');
  var sigOk = inspect.signature_ok;
  setText('web-upd-pkg-sig', sigOk === true ? 'OK' : (sigOk === false ? uiT('нет') : '—'));
  var compat = inspect.compatible;
  setText('web-upd-pkg-compat', compat === true ? uiT('да') : (compat === false ? uiT('нет') : '—'));
  var warnEl = document.getElementById('web-upd-pkg-warnings');
  var warnings = inspect.warnings;
  if (warnEl) {
    if (Array.isArray(warnings) && warnings.length) {
      warnEl.hidden = false;
      warnEl.textContent = warnings.map(String).join('; ');
    } else {
      warnEl.hidden = true;
      warnEl.textContent = '';
    }
  }
  return !!_webUpdInspect;
}

function uploadOfflineUpdateFile(file) {
  if (_webUpdTxnActive) return;
  if (!_webUpdOfflineReady) {
    toast('Загрузка из файла недоступна', 'error');
    return;
  }
  if (!file || !/\.(?:fit|sa02m)$/i.test(file.name)) {
    toast('Выберите файл .fit или .sa02m', 'error');
    return;
  }
  ++_webUpdCheckGeneration;
  ++_webUpdInspectGeneration;
  _webUpdTxnActive = true;
  var pick = document.getElementById('web-upd-file-pick-btn');
  var applyBtn = document.getElementById('web-upd-file-apply-btn');
  if (pick) pick.disabled = true;
  if (applyBtn) applyBtn.disabled = true;
  const check = document.getElementById('web-upd-check-btn');
  const online = document.getElementById('web-upd-apply-btn');
  if (check) check.disabled = true;
  if (online) online.disabled = true;
  function finishUpload() {
    _webUpdTxnActive = false;
    _webUpdSetProgress(false);
    setOfflineUpdateEnabled(_webUpdOfflineReady);
    if (check) check.disabled = false;
    if (online) online.disabled = !_webUpdOnlineCanApply;
  }

  var fd = new FormData();
  fd.append('file', file, file.name);
  // One XMLHttpRequest per attempt: sa02mXhrWithCsrfRetry (app.js) runs this
  // factory once, and once more after a token refresh on a non-transit
  // E_CSRF — the same FormData (a stable File handle) with the fresh header,
  // the progress bar restarting with it. Network/timeout errors stay per attempt.
  var send = function (csrf, onAnswer) {
    _webUpdSetStatus('Загрузка файла…', 'is-warn');
    _webUpdSetProgress(true);
    var xhr = new XMLHttpRequest();
    xhr.open('POST', 'cgi-bin/web_update_upload.cgi', true);
    xhr.withCredentials = true;
    xhr.timeout = 600000;
    if (csrf) xhr.setRequestHeader('X-SA02M-CSRF', csrf);
    xhr.upload.onprogress = function (ev) {
      if (ev.lengthComputable && ev.total > 0 && ev.loaded < ev.total) {
        _webUpdSetProgress(true, Math.floor(100 * ev.loaded / ev.total));
      }
    };
    xhr.upload.onload = function () {
      _webUpdSetStatus('Проверка пакета…', 'is-warn');
      _webUpdSetProgress(true);
    };
    xhr.onabort = function () {
      finishUpload();
      _webUpdSetStatus('Обновление отменено', 'is-muted');
    };
    xhr.onerror = function () {
      finishUpload();
      _webUpdSetStatus('Ошибка загрузки файла', 'is-err');
      toast('Ошибка загрузки файла', 'error');
    };
    xhr.ontimeout = function () {
      finishUpload();
      _webUpdSetStatus('Таймаут загрузки файла', 'is-err');
      toast('Таймаут — повторите', 'error');
    };
    xhr.onload = function () { onAnswer(xhr); };
    xhr.send(fd);
  };
  sa02mXhrWithCsrfRetry(send, function (xhr) {
    finishUpload();
    var j = null;
    try { j = JSON.parse(xhr.responseText || '{}'); } catch (e) { j = null; }
    if (xhr.status === 404) {
      _webUpdSetStatus('Сервис загрузки недоступен', 'is-err');
      setOfflineUpdateEnabled(false);
      toast('Сервис загрузки недоступен', 'error');
      return;
    }
    if (j && j.error_code === 'E_CSRF') {
      // Refused before it ran, and app.js has already reacted (transit toast /
      // refresh + re-send / logout) — only the widget's own line, no second toast.
      _webUpdSetStatus('Ошибка защиты сессии — повторите действие', 'is-err');
      return;
    }
    if (xhr.status < 200 || xhr.status >= 300 || !j || j.ok === false) {
      var err = (j && (j.error_message || j.error)) || ('HTTP ' + xhr.status);
      _webUpdSetStatus('Ошибка: ' + err, 'is-err');
      toast('Ошибка: ' + err, 'error');
      return;
    }
    if (!applyOfflineInspectUI(j.inspect || j, j)) {
      _webUpdSetStatus('Пакет не прошёл проверку.', 'is-err');
      return;
    }
    _webUpdSetStatus('Пакет проверен. Можно установить обновление.', 'is-ok');
    toast('Пакет загружен', 'success');
  });
}

function applyOfflineUpdate() {
  if (_webUpdTxnActive) return;
  if (!_webUpdInspect) {
    toast('Сначала загрузите пакет .fit или .sa02m', 'error');
    return;
  }
  var ver = String(_webUpdInspect.version || '').trim();
  if (!ver) {
    toast('В пакете нет версии', 'error');
    return;
  }
  var applyBtn = document.getElementById('web-upd-file-apply-btn');
  var cancelBtn = document.getElementById('web-upd-file-cancel-btn');
  var checkBtn = document.getElementById('web-upd-check-btn');
  var onlineApply = document.getElementById('web-upd-apply-btn');
  if (applyBtn) applyBtn.disabled = true;
  if (cancelBtn) cancelBtn.hidden = false;
  if (checkBtn) checkBtn.disabled = true;
  if (onlineApply) onlineApply.disabled = true;
  ++_webUpdCheckGeneration;
  _webUpdTxnActive = true;
  _webUpdSetStatus('Создание резервной копии…', 'is-warn');
  _webUpdSetProgress(true);
  _webUpdShowLog('=== Обновление ===\nСоздание резервной копии…');

  fetchWithTimeout('cgi-bin/web_update_apply.cgi', {
    method: 'POST',
    credentials: 'same-origin',
    cache: 'no-store',
    headers: withCsrfHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ confirm_version: ver })
  }, 60000)
    .then(function (r) { return r.json().then(function (j) { return { r: r, j: j }; }); })
    .then(function (x) {
      var j = x.j || {};
      var refusal = webUpdApplyRefusal(j);
      if (refusal) {
        _webUpdFinishRefused(refusal, j.log);
        if (applyBtn) applyBtn.disabled = !_webUpdInspect;
        return;
      }
      if (j.ok !== false && (x.r.status === 202 || _webUpdIsBusy(j))) {
        _webUpdStartPolling(j, ver);
        return;
      }
      _webUpdFinish('error', j.log || j.error_message || '');
    })
    .catch(function () {
      _webUpdConfirmError('error', 'Нет ответа от сервера');
    });
}

function cancelOfflineUpdate() {
  fetchWithTimeout('cgi-bin/web_update_cancel.cgi', {
    method: 'POST',
    credentials: 'same-origin',
    cache: 'no-store',
    headers: withCsrfHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ action: 'cancel' })
  }, 10000)
    .then(function (r) { return r.json(); })
    .then(function (j) {
      if (j && j.ok === false) {
        toast('Ошибка: ' + (j.error_message || j.error || 'cancel'), 'error');
        return;
      }
      toast('Отмена запрошена', 'info');
      _webUpdStartPolling();
    })
    .catch(function () {
      toast('Нет связи с сервером', 'error');
    });
}

const CONFIG_ARCHIVE_LIMIT = 64 * 1024 * 1024;
const CONFIG_ARCHIVE_MAGIC = 'SA02M-CONFIG\x00\x02';
let configArchiveBusy = false;
let configArchivePreviewId = '';
let configArchiveDeadline = 0;
let configArchiveExpiryTimer = null;
let factoryBackupGeneration = 0;

function saveConfigBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(function () { URL.revokeObjectURL(url); }, 5000);
}

// The factory reset workflow still requires the legacy, gzip-only backup.
async function downloadWebBackup(forFactoryReset) {
  if (!forFactoryReset) return runConfigArchive('export');
  const btn = document.getElementById('factory-reset-backup-btn');
  if (btn.disabled) return;
  btn.disabled = true;
  const generation = ++factoryBackupGeneration;
  const ok = document.getElementById('factory-reset-backup-ok');
  ok.hidden = true;
  _factoryResetBackupDone = false;
  onFactoryResetConfirmInput();
  try {
    const r = await fetchWithTimeout('cgi-bin/web_backup.cgi', {
      credentials: 'same-origin', cache: 'no-store'
    }, 120000);
    if (!r.ok || !/^application\/gzip(?:\s*;|$)/i.test(r.headers.get('Content-Type') || '')) {
      if (/application\/json/i.test(r.headers.get('Content-Type') || '')) await r.json();
      throw new Error('E_ARCHIVE');
    }
    const blob = await r.blob();
    const magic = new Uint8Array(await blob.slice(0, 3).arrayBuffer());
    if (blob.size < 18 || magic[0] !== 31 || magic[1] !== 139 || magic[2] !== 8) throw new Error('E_ARCHIVE');
    if (generation !== factoryBackupGeneration) return;
    const name = /filename="?([a-z0-9._-]+\.tar\.gz)"?/i.exec(r.headers.get('Content-Disposition') || '');
    saveConfigBlob(blob, name ? name[1] : 'sa02m-backup-' + Date.now() + '.tar.gz');
    toast('Резервная копия скачана', 'success');
    _factoryResetBackupDone = true;
    ok.hidden = false;
    onFactoryResetConfirmInput();
  } catch (e) {
    toast('Сервис резервной копии недоступен', 'error');
  } finally {
    btn.disabled = false;
  }
}

function configArchiveStatus(message, style) {
  const el = document.getElementById('config-archive-status');
  el.textContent = message;
  el.className = 'web-upd-status ' + style;
  el.hidden = !message;
}

function cancelConfigArchive() {
  clearTimeout(configArchiveExpiryTimer);
  configArchiveExpiryTimer = null;
  configArchiveDeadline = 0;
  configArchivePreviewId = '';
  document.getElementById('config-archive-file').value = '';
  document.getElementById('config-archive-preview').hidden = true;
  document.getElementById('config-archive-actions').hidden = false;
  document.getElementById('config-archive-apply').disabled = true;
  configArchiveStatus('', '');
}

function pickConfigArchive() {
  if (configArchiveBusy) return;
  cancelConfigArchive();
  document.getElementById('config-archive-file').click();
}

function previewConfigArchive(file) {
  if (configArchiveBusy) return;
  cancelConfigArchive();
  if (!file) return;
  if (!/\.sa02backup$/i.test(file.name) || !file.size || file.size > CONFIG_ARCHIVE_LIMIT) {
    configArchiveStatus(uiT('Нужен файл .sa02backup до 64 МиБ'), 'is-err');
    return;
  }
  return runConfigArchive('preview', file);
}

function expireConfigArchive() {
  if (!configArchivePreviewId) return;
  cancelConfigArchive();
  configArchiveStatus(configArchiveError('E_STALE'), 'is-err');
}

function restoreConfigArchive() {
  if (configArchiveBusy || !configArchivePreviewId) return;
  if (Date.now() >= configArchiveDeadline) return expireConfigArchive();
  return runConfigArchive('restore', JSON.stringify({preview_id: configArchivePreviewId, confirm: true}));
}

function configArchiveError(code, operation) {
  const messages = {
    E_ARCHIVE: 'Недопустимый архив',
    E_CHANGED: 'Проверка устарела. Выберите файл заново',
    E_MEMORY: 'Недостаточно оперативной памяти',
    E_BUSY: 'Контроллер занят',
    E_SPACE: 'Недостаточно места',
    E_CSRF: 'Обновите страницу',
    E_CMD: 'Сервис недоступен',
    E_REQUEST: 'Запрос отклонён',
    E_RESTORE: 'Ошибка восстановления',
    E_DEVICE: 'Выберите файл заново',
    E_AUTH: 'Архив повреждён или с другой платы',
    E_LIMIT: 'Превышен лимит архива',
    E_EMPTY: 'Нет файлов для сохранения',
    E_RECOVERY: 'Не удалось завершить откат',
    E_IO: 'Ошибка чтения или записи'
  };
  const aliases = {E_FORMAT: 'E_ARCHIVE', E_PATH: 'E_ARCHIVE', E_LOCK: 'E_BUSY', E_STALE: 'E_CHANGED', E_DEPENDENCY: 'E_CMD'};
  if (Object.prototype.hasOwnProperty.call(aliases, code)) code = aliases[code];
  if (Object.prototype.hasOwnProperty.call(messages, code)) return uiT(messages[code]);
  return operation === 'restore' ? uiT('Результат восстановления неизвестен') :
    uiT('Ошибка ответа контроллера');
}

async function saveConfigArchiveResponse(r) {
  const size = r.headers.get('X-SA02M-Size');
  const length = r.headers.get('Content-Length');
  const match = /(?:^|;)\s*filename="?([a-z0-9._-]+\.sa02backup)"?(?:;|$)/i.exec(r.headers.get('Content-Disposition') || '');
  if (!r.ok || !match || !/^[1-9]\d*$/.test(size) || Number(size) > CONFIG_ARCHIVE_LIMIT || (length !== null && length !== size)) {
    if (r.body) await r.body.cancel();
    throw new Error('E_SIZE');
  }
  const blob = await r.blob();
  if (blob.size !== Number(size)) throw new Error('E_SIZE');
  if (await blob.slice(0, CONFIG_ARCHIVE_MAGIC.length).text() !== CONFIG_ARCHIVE_MAGIC) throw new Error('E_ARCHIVE');
  saveConfigBlob(blob, match[1]);
  configArchiveStatus(uiT('Архив передан браузеру'), 'is-ok');
}

function showConfigArchivePreview(j, started) {
  if (typeof j.preview_id !== 'string' || !/^[a-f0-9]{64}$/.test(j.preview_id) ||
      typeof j.created_at !== 'string' || !j.created_at || typeof j.reboot_required !== 'boolean' ||
      !Number.isSafeInteger(j.files) || j.files < 1 || !Number.isSafeInteger(j.changed) || j.changed < 0 || j.changed > j.files ||
      !Array.isArray(j.groups) || !j.groups.every(item => typeof item === 'string') ||
      !Array.isArray(j.changes) || j.changed !== j.changes.length ||
      !j.changes.every(item => typeof item === 'string' && item.trim())) throw new Error('E_ARCHIVE');
  if (j.changed === 0) {
    configArchiveStatus(uiT('Настройки совпадают'), 'is-ok');
    return;
  }
  configArchivePreviewId = j.preview_id;
  const confirmButton = document.getElementById('config-archive-apply');
  const label = j.reboot_required ? 'Восстановить и перезагрузить' : 'Подтвердить восстановление';
  confirmButton.setAttribute('data-i18n', label);
  confirmButton.textContent = uiT(label);
  // Start at upload time. The controller independently enforces its own 600 s TTL.
  configArchiveDeadline = started + 600000;
  configArchiveExpiryTimer = setTimeout(expireConfigArchive, Math.max(0, configArchiveDeadline - Date.now()));
  document.getElementById('config-archive-actions').hidden = true;
  document.getElementById('config-archive-preview').hidden = false;
  configArchiveStatus(uiT('Архив проверен'), 'is-ok');
}

async function requestConfigArchive(operation, body, deadline) {
  // A firmware check can briefly own the lock. Only retry a refused export.
  const attempts = operation === 'export' ? 2 : 1;
  for (let attempt = 0; attempt < attempts; attempt++) {
    const r = await fetchWithTimeout('cgi-bin/config_archive.cgi?op=' + operation, {
      method: 'POST', credentials: 'same-origin', cache: 'no-store',
      headers: withCsrfHeaders({'Content-Type': operation === 'restore' ? 'application/json' : 'application/octet-stream'}),
      body: body
    }, Math.max(1, deadline - Date.now()));
    if (operation === 'export' && sa02mIsBinaryResponse(r)) {
      return saveConfigArchiveResponse(r);
    }
    if (!/^application\/json(?:\s*;|$)/i.test(r.headers.get('Content-Type') || '')) {
      if (r.body) await r.body.cancel();
      throw new Error('E_RESPONSE');
    }
    const j = await r.json();
    if (operation === 'export' && attempt === 0 && j && j.ok === false && j.error_code === 'E_BUSY' &&
        Date.now() + 2000 < deadline) {
      configArchiveStatus(uiT('Повтор через 2 с…'), 'is-muted');
      await new Promise(resolve => setTimeout(resolve, 2000));
      if (Date.now() >= deadline) throw new Error('E_BUSY');
      configArchiveStatus(uiT('Создание резервной копии…'), 'is-muted');
      continue;
    }
    if (!r.ok || !j || j.ok !== true || operation === 'export') throw new Error(j && j.error_code);
    return j;
  }
}

async function runConfigArchive(operation, body) {
  if (configArchiveBusy) return;
  configArchiveBusy = true;
  cancelConfigArchive();
  const save = document.getElementById('web-upd-backup-btn');
  const pick = document.getElementById('config-archive-pick');
  save.disabled = pick.disabled = true;
  const waiting = {export: 'Создание резервной копии…', preview: 'Проверка архива…', restore: 'Восстановление настроек…'};
  const progress = document.getElementById('config-archive-progress');
  configArchiveStatus(uiT(waiting[operation]), 'is-muted');
  progress.hidden = false;
  try {
    const started = Date.now();
    const j = await requestConfigArchive(operation, body, started + 300000);
    if (operation === 'export') return;
    if (operation === 'preview') showConfigArchivePreview(j, started);
    else {
      if (typeof j.reboot_required !== 'boolean' || j.preview_id !== JSON.parse(body).preview_id) throw new Error('E_RESPONSE');
      if (j.reboot_required && j.reboot_accepted !== true) {
        configArchiveStatus(uiT('Настройки восстановлены. Перезагрузка не подтверждена'), 'is-err');
      } else {
        configArchiveStatus(uiT('Настройки восстановлены'), 'is-ok');
        if (j.reboot_required) setTimeout(() => location.reload(), 180000);
      }
    }
  } catch (e) {
    configArchiveStatus(configArchiveError(e.message, operation), 'is-err');
  } finally {
    progress.hidden = true;
    save.disabled = pick.disabled = configArchiveBusy = false;
    document.getElementById('config-archive-apply').disabled = !configArchivePreviewId;
  }
}

function webUpdShouldPostApply() {
  if (_webUpdTxnActive) return false;
  if (!_webUpdOnlineCanApply) return false;
  if (webUpdResolveAvailable(_webUpdLastCheck) !== true) return false;
  const applyBtn = document.getElementById('web-upd-apply-btn');
  if (applyBtn && applyBtn.disabled) return false;
  return true;
}

function applyWebUpdate() {
  const applyBtn = document.getElementById('web-upd-apply-btn');
  const checkBtn = document.getElementById('web-upd-check-btn');
  if (!webUpdShouldPostApply()) {
    webUpdSetOnlineApplyEnabled(false);
    return;
  }
  if (applyBtn) { applyBtn.disabled = true; applyBtn.textContent = uiT('Применяется'); }
  if (checkBtn) checkBtn.disabled = true;
  ++_webUpdCheckGeneration;
  _webUpdTxnActive = true;
  _webUpdSetStatus('Загрузка и установка обновления…', 'is-warn');
  _webUpdSetProgress(true);
  _webUpdShowLog('=== Обновление ===\nОбновление запущено…');

  const headers = {};
  const selection = _webUpdLastCheck.selection;
  const expectedVersion = _webUpdLastCheck.remote_version;
  if (selection) headers['X-SA02M-Update'] = selection;
  fetchWithTimeout('cgi-bin/web_update_apply.cgi', {
    method: 'POST',
    credentials: 'same-origin',
    cache: 'no-store',
    headers: withCsrfHeaders(headers)
  }, 10000)
    .then(function (r) { return r.json(); })
    .then(function (j) {
      const refusal = webUpdApplyRefusal(j);
      if (refusal) {
        _webUpdFinishRefused(refusal, j.log || '');
      } else if (j.ok !== false && (j.status === 'running' || j.status === 'idle' || _webUpdIsBusy(j))) {
        _webUpdStartPolling(j, expectedVersion);
      } else {
        _webUpdConfirmError('error', j.log || '');
      }
    })
    .catch(function () {
      _webUpdConfirmError('error', 'Нет ответа от сервера');
    });
}

// A code-less «error» from the launch POST, or no answer at all (timeout /
// network), is NOT believed on the spot: one status GET after a short pause
// decides. A fast clone lets the launcher hand off to the runner inside the
// CGI's 1 s window with nothing for it to point at (bench 2026-09-23 —
// «Ошибка обновления» painted over a good OTA, a reload showed the progress),
// and a POST that timed out may still have launched. Busy → paint the answer
// and hand over to the poll loop; anything else → the error the answer named.
// Refusals with a code (webUpdApplyRefusal) never come here. Contract:
// docs/contracts/web-update.md «POST — ответ после запуска».
var WEB_UPD_ERROR_RECHECK_MS = 1500;
function _webUpdConfirmError(status, log) {
  setTimeout(function () {
    fetchWithTimeout('cgi-bin/web_update_apply.cgi', {
      credentials: 'same-origin', cache: 'no-store'
    }, 8000)
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j2) {
        if (j2 && _webUpdIsBusy(j2) && j2.stage !== 'done' && _webUpdLegacyStatus(j2) !== 'done') {
          _webUpdApplyTxnUI(j2);
          _webUpdStartPolling();
          return;
        }
        _webUpdFinish(status, log);
      })
      .catch(function () { _webUpdFinish(status, log); });
  }, WEB_UPD_ERROR_RECHECK_MS);
}

// A refused launch is not a failed update: no error toast, the CGI's own line
// as the status, Apply stays disabled until the next check says otherwise.
function _webUpdFinishRefused(refusal, log) {
  var checkBtn = document.getElementById('web-upd-check-btn');
  _webUpdTxnActive = false;
  if (checkBtn) checkBtn.disabled = false;
  setOfflineUpdateEnabled(_webUpdOfflineReady);
  if (log) _webUpdShowLog(log);
  _webUpdSetStatus(refusal.status, refusal.tone);
  _webUpdSetProgress(false);
  webUpdSetOnlineApplyEnabled(refusal.canApply);
  if (refusal.toast !== false) toast(refusal.status, 'info');
}

function _webUpdApplyTxnUI(j) {
  if (j && j.log) _webUpdShowLog(j.log);
  var txt = _webUpdStageText(j);
  var stage = String(j.stage || '');
  var kind = 'is-warn';
  if (stage === 'done' || _webUpdLegacyStatus(j) === 'done') kind = 'is-ok';
  else if (stage === 'error' || _webUpdLegacyStatus(j) === 'error' || j.stale === true) kind = 'is-err';
  if (txt) _webUpdSetStatus(txt, kind);
  let pct = j.progress_pct;
  if (!Number.isFinite(pct) && Number.isFinite(j.files_done) && j.files_total > 0) {
    pct = 100 * j.files_done / j.files_total;
  }
  _webUpdSetProgress(_webUpdIsBusy(j) && !_webUpdIsTerminal(j), pct);
  var cancelBtn = document.getElementById('web-upd-file-cancel-btn');
  if (cancelBtn) {
    var cancellable = stage === 'uploaded' || stage === 'validating' || stage === 'backing_up';
    cancelBtn.hidden = !cancellable;
    cancelBtn.disabled = !cancellable;
  }
}

function _webUpdSchedulePoll(delayMs) {
  if (_webUpdPollTimer) clearTimeout(_webUpdPollTimer);
  _webUpdPollTimer = setTimeout(function () {
    _webUpdPollTimer = null;
    _webUpdPollOnce();
  }, delayMs);
}

function webUpdConfirmed(j, expected) {
  return !!(expected && expected.id && expected.id === j.transaction_id &&
    j.ok === true && !j.stale && !j.error && !j.error_code && j.runner_alive !== true && j.operation === 'update' &&
    j.stage === 'done' && j.result === 'success' && j.status === 'done' && _webUpdLegacyStatus(j) === 'done' &&
    typeof j.target_version === 'string' && typeof j.installed_version === 'string' &&
    compareSemver(expected.version, j.target_version) === 0 &&
    compareSemver(expected.version, j.installed_version) === 0);
}

function _webUpdPollOnce() {
  if (_webUpdPollInFlight) return;
  _webUpdPollInFlight = true;
  fetchWithTimeout('cgi-bin/web_update_apply.cgi', {
    credentials: 'same-origin', cache: 'no-store'
  }, 8000)
    .then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    })
    .then(function (j) {
      _webUpdPollBackoffMs = 2000;
      if (!j || j.error === 'unauthorized') throw new Error('update status unavailable');
      const expected = _webUpdExpected;
      const foreign = expected && expected.id && j.transaction_id !== expected.id;
      const done = j.stage === 'done' || _webUpdLegacyStatus(j) === 'done';
      // The runner writes "done" before it releases the launcher's PID lock.
      if (!foreign && j.stage === 'done' && (_webUpdLegacyStatus(j) === 'running' || j.runner_alive === true) &&
          !j.stale && _webUpdFinalChecks++ < 5) {
        _webUpdPollInFlight = false;
        _webUpdSetStatus(WEB_UPD_STAGE_UI.checking_version, 'is-warn');
        _webUpdSetProgress(true);
        _webUpdSchedulePoll(2000);
        return;
      }
      // Check before rendering. Even a transient green "done" is misleading
      // when a reboot exposes an earlier journal or an older CGI.
      if (foreign || _webUpdIsTerminal(j) || !_webUpdIsBusy(j)) {
        _webUpdPollInFlight = false;
        webUpdSaveExpected(null);
        ++_webUpdCheckGeneration;
        if (foreign || (done && !webUpdConfirmed(j, expected)) || !_webUpdIsTerminal(j)) {
          _webUpdFinish('unconfirmed', '');
          return;
        }
        if (done) setText('web-upd-deployed-ver', j.installed_version);
        if (j.stage === 'cancelled') {
          applyOfflineInspectUI(null);
          _webUpdFinish('cancelled', j.log || '');
          return;
        }
        var keepText = (j.stale === true || j.stage === 'rolled_back') ? _webUpdStageText(j) : '';
        _webUpdFinish(
          done ? 'done' : 'error',
          j.log || j.error_message || '',
          keepText
        );
        return;
      }
      _webUpdApplyTxnUI(j);
      _webUpdPollInFlight = false;
      _webUpdSchedulePoll(2000);
    })
    .catch(function () {
      _webUpdPollInFlight = false;
      if (_webUpdTxnActive) {
        _webUpdSetStatus(WEB_UPD_STAGE_UI.disconnect, 'is-warn');
        _webUpdSetProgress(true);
        _webUpdPollBackoffMs = Math.min(600000, Math.max(2000, _webUpdPollBackoffMs * 2));
        _webUpdSchedulePoll(_webUpdPollBackoffMs);
      }
    });
}

function _webUpdStartPolling(accepted, version) {
  if (accepted) {
    webUpdSaveExpected({
      id: accepted.ok === true && typeof accepted.transaction_id === 'string' ? accepted.transaction_id : '',
      version: typeof version === 'string' ? version : ''
    });
  }
  _webUpdFinalChecks = 0;
  _webUpdPollBackoffMs = 2000;
  if (_webUpdPollTimer) clearTimeout(_webUpdPollTimer);
  _webUpdPollTimer = null;
  _webUpdPollOnce();
}

function _webUpdFinish(status, log, text) {
  var checkBtn = document.getElementById('web-upd-check-btn');
  var fileApply = document.getElementById('web-upd-file-apply-btn');
  var cancelBtn = document.getElementById('web-upd-file-cancel-btn');
  _webUpdTxnActive = false;
  _webUpdSetProgress(false);
  if (_webUpdPollTimer) { clearTimeout(_webUpdPollTimer); _webUpdPollTimer = null; }
  _webUpdPollInFlight = false;
  if (checkBtn) checkBtn.disabled = false;
  if (cancelBtn) { cancelBtn.hidden = true; cancelBtn.disabled = false; }
  if (fileApply) fileApply.disabled = !_webUpdInspect;
  setOfflineUpdateEnabled(_webUpdOfflineReady);
  if (log) _webUpdShowLog(log);
  if (status === 'unconfirmed') {
    _webUpdSetStatus(WEB_UPD_STAGE_UI.unconfirmed, 'is-warn');
    webUpdSetOnlineApplyEnabled(false);
  } else if (status === 'cancelled') {
    _webUpdSetStatus(WEB_UPD_STAGE_UI.cancelled, 'is-muted');
    webUpdSetOnlineApplyEnabled(webUpdOnlineApplyAllowed(_webUpdLastCheck));
  } else if (status === 'done') {
    _webUpdSetStatus(WEB_UPD_STAGE_UI.done, 'is-ok');
    webUpdSetOnlineApplyEnabled(false);
    toast('Обновление применено успешно', 'success');
    setTimeout(function () { location.reload(); }, 5000);
  } else {
    // `text` — a specific terminal line (stale / rolled back with a reason)
    // that must survive the finish; the generic line only when there is none.
    _webUpdSetStatus(text || 'Ошибка обновления. См. Журнал событий.', 'is-err');
    webUpdSetOnlineApplyEnabled(webUpdOnlineApplyAllowed(_webUpdLastCheck));
    toast('Ошибка обновления', 'error');
  }
}

/* ── «Обновление проекта MPLC» — upload + deploy a MasterSCADA project ──────
   Own poll loop, active only during a deploy (never on the status-poll hot
   path). The block lives outside any renderer-owned container. Endpoint +
   contract: cgi-bin/mplc_project_deploy.cgi, docs/contracts/mplc-project-deploy.md. */
var _mplcProjFile = null;
var _mplcProjActive = false;
var _mplcProjPollTimer = null;
var _mplcProjPollInFlight = false;

var MPLC_PROJ_STAGE_UI = {
  validate: 'Проверка файла…',
  stopping: 'Остановка MPLC…',
  backup: 'Резервная копия…',
  replace: 'Замена проекта…',
  starting: 'Запуск MPLC…',
  verify: 'Проверка загрузки…',
  done: 'Проект развёрнут'
};

var MPLC_PROJ_ERR_UI = {
  E_UPLOAD: 'битый файл загрузки',
  E_SIZE: 'файл слишком большой',
  E_ZIP: 'это не архив ZIP',
  E_TRAVERSAL: 'подозрительный архив',
  E_MEMBERS: 'это не экспорт проекта MasterSCADA',
  E_PROJINFO: 'повреждён ProjInfo.json',
  E_HASH: 'контрольная сумма не совпала',
  E_BUSY: 'идёт прошивка или сканирование RS-485',
  E_LOCK: 'развёртывание уже выполняется',
  E_STOP: 'не удалось остановить MPLC',
  E_BACKUP: 'не удалось создать резервную копию',
  E_EXTRACT: 'не удалось записать проект',
  E_START: 'не удалось запустить MPLC',
  E_VERIFY: 'MPLC не загрузил проект',
  E_RESTORE: 'не удалось восстановить предыдущий проект MPLC',
  E_CMD: 'служба развёртывания недоступна',
  E_CSRF: 'ошибка защиты сессии',
  E_INTERNAL: 'внутренняя ошибка'
};

function _mplcProjSetStatus(text, kind) {
  var st = document.getElementById('mplc-proj-status');
  if (!st) return;
  st.className = 'web-upd-status' + (kind ? ' ' + kind : '');
  st.textContent = text ? uiT(text) : '';
  st.hidden = !text;
}

function _mplcProjSetProgress(pct, label) {
  var wrap = document.getElementById('mplc-proj-progress');
  var fill = document.getElementById('mplc-proj-progress-fill');
  var lab = document.getElementById('mplc-proj-progress-label');
  if (!wrap) return;
  wrap.hidden = !(pct != null || !!label);
  if (fill && pct != null && Number.isFinite(Number(pct))) {
    fill.style.width = Math.max(0, Math.min(100, Number(pct))) + '%';
  }
  if (lab) lab.textContent = label ? uiT(label) : '';
}

// Stage → coarse progress %, so the bar advances through the deploy machine.
function _mplcProjStagePct(stage) {
  var order = ['validate', 'stopping', 'backup', 'replace', 'starting', 'verify', 'done'];
  var i = order.indexOf(String(stage || ''));
  return i < 0 ? null : Math.round((i / (order.length - 1)) * 100);
}

function _mplcProjErrText(j) {
  var code = j && j.error_code ? String(j.error_code) : '';
  if (MPLC_PROJ_ERR_UI[code]) return MPLC_PROJ_ERR_UI[code];
  return (j && j.error_message) ? String(j.error_message) : 'ошибка развёртывания';
}

function _mplcProjFlasherBusy() {
  try {
    return !!(_lastSvcCtlData && _lastSvcCtlData.flasher_busy);
  } catch (e) {
    return false;
  }
}

function loadMplcProjectMeta() {
  var cur = document.getElementById('mplc-proj-current');
  var lic = document.getElementById('mplc-license-line');
  fetchWithTimeout('cgi-bin/mplc_project_deploy.cgi', {
    credentials: 'same-origin', cache: 'no-store'
  }, 8000)
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (j) {
      if (!j || typeof j !== 'object') return;
      if (cur) {
        if (j.deployed && j.project && j.project.name) {
          cur.textContent = j.project.name +
            (j.project.ide_version ? ' (IDE ' + j.project.ide_version + ')' : '');
        } else {
          cur.textContent = uiT('проект не развёрнут');
        }
      }
      if (lic) {
        var L = j.license;
        lic.title = '';   // never carry a tooltip over from the previous render
        if (L && L.activated === true && typeof L.points === 'number') {
          // Visible value stays SHORT: «№ 413850 · 100 / 1». The value column is
          // ~123 px — spelled out («точек 100 · клиентов 1») it measures 181 px
          // and wraps, so the words live in the title tooltip instead.
          // lic_number/clients/instances are the additive 1.0.6.4 fields: an
          // older backend omits them, so every part is added only when present.
          var nums = [L.points];
          if (typeof L.clients === 'number') nums.push(L.clients);
          var parts = [];
          if (typeof L.lic_number === 'number') parts.push('№ ' + L.lic_number);
          parts.push(nums.join(' / '));
          lic.textContent = parts.join(' · ');
          // The tooltip is the ONLY place the numbers are named — and the only
          // place экземпляры appear at all (a third number would wrap the line).
          var tip = [];
          if (typeof L.lic_number === 'number') tip.push(uiT('Лицензия') + ' № ' + L.lic_number);
          tip.push(uiT('точек') + ': ' + L.points);
          if (typeof L.clients === 'number') tip.push(uiT('клиентов') + ': ' + L.clients);
          if (typeof L.instances === 'number' && L.instances > 1) {
            tip.push(uiT('экземпляров') + ': ' + L.instances);
          }
          lic.title = tip.join(' · ');
        } else if (L && L.activated === false && !L.unknown) {
          lic.textContent = uiT('не активирована');
        } else {
          lic.textContent = '—';
        }
      }
    })
    .catch(function () { /* ignore — leave dash */ });

  // Resume the poll if a deploy is already running (F5 mid-deploy).
  fetchWithTimeout('cgi-bin/mplc_project_deploy.cgi?result=1', {
    credentials: 'same-origin', cache: 'no-store'
  }, 8000)
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (j) {
      if (j && j.pending) {
        _mplcProjActive = true;
        _mplcProjStartPolling();
      }
    })
    .catch(function () { /* ignore */ });
}

function pickMplcProjectFile() {
  var input = document.getElementById('mplc-proj-file-input');
  if (!input || _mplcProjActive) return;
  input.value = '';
  input.onchange = function () {
    var file = input.files && input.files[0];
    if (!file) return;
    if (!/\.zip$/i.test(file.name)) {
      toast('Выберите файл .zip', 'error');
      return;
    }
    _mplcProjFile = file;
    var nameEl = document.getElementById('mplc-proj-file-name');
    if (nameEl) nameEl.textContent = file.name;
    var chk = document.getElementById('mplc-proj-confirm-chk');
    if (chk) chk.checked = false;
    var picked = document.getElementById('mplc-proj-picked');
    if (picked) picked.hidden = false;
    onMplcProjectConfirmToggle();
  };
  input.click();
}

function onMplcProjectConfirmToggle() {
  var chk = document.getElementById('mplc-proj-confirm-chk');
  var btn = document.getElementById('mplc-proj-deploy-btn');
  if (btn) btn.disabled = !(chk && chk.checked && _mplcProjFile) || _mplcProjActive;
}

function cancelMplcProjectPick() {
  _mplcProjFile = null;
  var picked = document.getElementById('mplc-proj-picked');
  if (picked) picked.hidden = true;
  var input = document.getElementById('mplc-proj-file-input');
  if (input) input.value = '';
}

function deployMplcProject() {
  var chk = document.getElementById('mplc-proj-confirm-chk');
  if (!_mplcProjFile) { toast('Сначала выберите файл проекта', 'error'); return; }
  if (!chk || !chk.checked) { toast('Подтвердите замену проекта', 'error'); return; }
  if (_mplcProjFlasherBusy()) {
    toast('идёт прошивка или сканирование RS-485', 'warn');
    return;
  }
  var pick = document.getElementById('mplc-proj-pick-btn');
  var deployBtn = document.getElementById('mplc-proj-deploy-btn');
  if (pick) pick.disabled = true;
  if (deployBtn) deployBtn.disabled = true;
  _mplcProjActive = true;
  _mplcProjSetStatus('Загрузка файла…', 'is-warn');
  _mplcProjSetProgress(0, '0%');

  var fd = new FormData();
  fd.append('file', _mplcProjFile, _mplcProjFile.name);
  // One XMLHttpRequest per attempt — re-run once by sa02mXhrWithCsrfRetry
  // (app.js) after a token refresh, same FormData, fresh header (the
  // offline-package upload above has the full note).
  var send = function (csrf, onAnswer) {
    var xhr = new XMLHttpRequest();
    xhr.open('POST', 'cgi-bin/mplc_project_deploy.cgi', true);
    xhr.withCredentials = true;
    xhr.timeout = 120000;
    if (csrf) xhr.setRequestHeader('X-SA02M-CSRF', csrf);
    xhr.upload.onprogress = function (ev) {
      if (!ev.lengthComputable) return;
      var pct = Math.round((ev.loaded / ev.total) * 100);
      _mplcProjSetStatus('Загрузка файла…', 'is-warn');
      _mplcProjSetProgress(pct, pct + '%');
    };
    xhr.onerror = function () { _mplcProjFinish('error', { error_message: 'нет связи с сервером' }); };
    xhr.ontimeout = function () { _mplcProjFinish('error', { error_message: 'таймаут загрузки' }); };
    xhr.onload = function () { onAnswer(xhr); };
    xhr.send(fd);
  };
  sa02mXhrWithCsrfRetry(send, function (xhr) {
    var j = null;
    try { j = JSON.parse(xhr.responseText || '{}'); } catch (e) { j = null; }
    if (!j || xhr.status < 200 || xhr.status >= 300 || j.ok === false) {
      // An E_CSRF here is the refusal app.js already reacted to (proxy toast, or
      // logout): the status line keeps MPLC_PROJ_ERR_UI's words, but no second,
      // generic toast — Operator 2026-09-28, the offline upload / online Apply
      // precedent. Every other error keeps its toast.
      var csrfRefused = !!(j && j.error_code === 'E_CSRF');
      _mplcProjFinish('error', j || { error_message: 'HTTP ' + xhr.status }, { toast: !csrfRefused });
      return;
    }
    // Accepted — the deploy runs in the background; poll for its stages.
    _mplcProjSetStatus('Проверка файла…', 'is-warn');
    _mplcProjSetProgress(_mplcProjStagePct('validate'), '0%');
    _mplcProjStartPolling();
  });
}

function _mplcProjApplyStatusUI(j) {
  var stage = String(j.stage || '');
  var txt = MPLC_PROJ_STAGE_UI[stage] || '';
  var kind = 'is-warn';
  if (j.result === 'success') kind = 'is-ok';
  else if (j.result === 'error') kind = 'is-err';
  if (j.result === 'error') {
    _mplcProjSetStatus(uiT('Ошибка') + ': ' + uiT(_mplcProjErrText(j)), 'is-err');
  } else if (txt) {
    _mplcProjSetStatus(txt, kind);
  }
  var pct = _mplcProjStagePct(stage);
  if (j.result === 'error') pct = null;
  // Stage text only in status; bar label is percent (no duplicate stage string).
  var progLab = (pct != null && Number.isFinite(Number(pct))) ? (Math.round(Number(pct)) + '%') : '';
  _mplcProjSetProgress(pct, j.result === 'error' ? '' : progLab);
}

function _mplcProjPollOnce() {
  if (_mplcProjPollInFlight) return;
  _mplcProjPollInFlight = true;
  fetchWithTimeout('cgi-bin/mplc_project_deploy.cgi?result=1', {
    credentials: 'same-origin', cache: 'no-store'
  }, 8000)
    .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
    .then(function (j) {
      _mplcProjApplyStatusUI(j);
      if (j.pending === false && (j.result === 'success' || j.result === 'error')) {
        _mplcProjPollInFlight = false;
        _mplcProjFinish(j.result, j);
        return;
      }
      _mplcProjPollInFlight = false;
      _mplcProjPollTimer = setTimeout(_mplcProjPollOnce, 2000);
    })
    .catch(function () {
      _mplcProjPollInFlight = false;
      if (_mplcProjActive) {
        _mplcProjSetStatus('Ожидание ответа…', 'is-warn');
        _mplcProjPollTimer = setTimeout(_mplcProjPollOnce, 3000);
      }
    });
}

function _mplcProjStartPolling() {
  if (_mplcProjPollTimer) { clearTimeout(_mplcProjPollTimer); _mplcProjPollTimer = null; }
  _mplcProjPollOnce();
}

// opts.toast === false: the error line only, no «Ошибка развёртывания проекта»
// toast (a caller that already told the user — the E_CSRF upload refusal).
function _mplcProjFinish(result, j, opts) {
  _mplcProjActive = false;
  if (_mplcProjPollTimer) { clearTimeout(_mplcProjPollTimer); _mplcProjPollTimer = null; }
  _mplcProjPollInFlight = false;
  var pick = document.getElementById('mplc-proj-pick-btn');
  if (pick) pick.disabled = false;
  if (result === 'success') {
    _mplcProjSetStatus('Проект развёрнут', 'is-ok');
    _mplcProjSetProgress(100, '100%');
    toast('Проект MPLC развёрнут', 'success');
    _mplcProjFile = null;
    cancelMplcProjectPick();
    loadMplcProjectMeta();
  } else {
    _mplcProjSetStatus(uiT('Ошибка') + ': ' + uiT(_mplcProjErrText(j || {})), 'is-err');
    _mplcProjSetProgress(null, '');
    if (!opts || opts.toast !== false) toast('Ошибка развёртывания проекта', 'error');
    onMplcProjectConfirmToggle();
  }
}

function openFactoryResetModal() {
  _factoryResetBackupDone = false;
  var modal = document.getElementById('factory-reset-modal');
  var ok = document.getElementById('factory-reset-backup-ok');
  var input = document.getElementById('factory-reset-confirm-input');
  var msg = document.getElementById('factory-reset-modal-msg');
  if (ok) ok.hidden = true;
  if (input) input.value = '';
  if (msg) { msg.hidden = true; msg.textContent = ''; }
  onFactoryResetConfirmInput();
  if (modal) modal.hidden = false;
}

function closeFactoryResetModal() {
  factoryBackupGeneration++;
  var modal = document.getElementById('factory-reset-modal');
  if (modal) modal.hidden = true;
}

function onFactoryResetConfirmInput() {
  var input = document.getElementById('factory-reset-confirm-input');
  var btn = document.getElementById('factory-reset-confirm-btn');
  if (!btn) return;
  var ok = _factoryResetBackupDone && input && input.value === 'SA02M-RESET';
  btn.disabled = !ok;
}

function confirmFactoryReset() {
  var input = document.getElementById('factory-reset-confirm-input');
  var btn = document.getElementById('factory-reset-confirm-btn');
  var msg = document.getElementById('factory-reset-modal-msg');
  if (!_factoryResetBackupDone) {
    if (msg) { msg.hidden = false; msg.textContent = uiT('Сначала скачайте резервную копию'); }
    return;
  }
  if (!input || input.value !== 'SA02M-RESET') {
    if (msg) { msg.hidden = false; msg.textContent = uiT('Введите SA02M-RESET для подтверждения'); }
    return;
  }
  if (btn) btn.disabled = true;
  fetchWithTimeout('cgi-bin/web_factory_reset.cgi', {
    method: 'POST',
    credentials: 'same-origin',
    cache: 'no-store',
    headers: withCsrfHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ confirm_phrase: 'SA02M-RESET', backup_ok: true })
  }, 15000)
    .then(function (r) { return r.json().then(function (j) { return { r: r, j: j }; }); })
    .then(function (x) {
      var j = x.j || {};
      if (x.r.status === 404) {
        if (msg) { msg.hidden = false; msg.textContent = uiT('Сервис сброса недоступен'); }
        if (btn) btn.disabled = false;
        return;
      }
      if (j.ok === false) {
        if (msg) { msg.hidden = false; msg.textContent = uiT('Ошибка: ' + (j.error_message || j.error || 'reset')); }
        if (btn) btn.disabled = false;
        return;
      }
      closeFactoryResetModal();
      _factoryResetSetStatus('Создание резервной копии…', 'is-warn');
      _factoryResetStartPolling();
    })
    .catch(function () {
      if (msg) { msg.hidden = false; msg.textContent = uiT('Нет связи с сервером'); }
      if (btn) btn.disabled = false;
    });
}

function _factoryResetSetStatus(text, kind) {
  var st = document.getElementById('factory-reset-status');
  if (!st) return;
  st.className = 'web-upd-status' + (kind ? ' ' + kind : '');
  st.textContent = text ? uiT(text) : '';
  st.hidden = !text;
}

function _factoryResetSetProgress(pct, label) {
  var wrap = document.getElementById('factory-reset-progress');
  var fill = document.getElementById('factory-reset-progress-fill');
  var lab = document.getElementById('factory-reset-progress-label');
  if (!wrap) return;
  var show = pct != null || !!label;
  wrap.hidden = !show;
  if (fill && pct != null && Number.isFinite(Number(pct))) {
    fill.style.width = Math.max(0, Math.min(100, Number(pct))) + '%';
  }
  if (lab) lab.textContent = label ? uiT(label) : '';
}

function _factoryResetStageText(j) {
  var stage = String((j && j.stage) || '').trim();
  var map = {
    validating: 'Проверка…',
    backing_up: 'Создание резервной копии…',
    confirmed: 'Подтверждение…',
    wipe: 'Сброс настроек…',
    apply: 'Применение заводских значений…',
    verify: 'Проверка сервисов…',
    done: 'Сброс выполнен. Перезагрузка через 5 с…',
    rolling_back: 'Откат…',
    rolled_back: 'Выполнен откат',
    error: 'Ошибка сброса',
    disconnect: 'Плата выполняет сброс. Повторное подключение…'
  };
  if (stage === 'error' && j.error_message) return 'Ошибка: ' + j.error_message;
  return map[stage] || '';
}

function _factoryResetStartPolling() {
  _factoryResetPollBackoffMs = 2000;
  _factoryResetPollTries = 0;
  if (_factoryResetPollTimer) clearTimeout(_factoryResetPollTimer);
  _factoryResetPollTimer = null;
  _factoryResetPollOnce();
}

function _factoryResetPollOnce() {
  if (_factoryResetPollInFlight) return;
  _factoryResetPollInFlight = true;
  fetchWithTimeout('cgi-bin/web_factory_reset.cgi', {
    credentials: 'same-origin', cache: 'no-store'
  }, 8000)
    .then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    })
    .then(function (j) {
      _factoryResetPollBackoffMs = 2000;
      _factoryResetPollTries += 1;
      var op = String(j.operation || '');
      var stage = String(j.stage || '');
      if (op !== 'factory_reset' && (stage === 'idle' || !stage) && _factoryResetPollTries > 8) {
        _factoryResetPollInFlight = false;
        return;
      }
      if (op === 'factory_reset' || stage === 'confirmed' || stage === 'wipe' ||
          stage === 'apply' || stage === 'verify' || stage === 'backing_up' ||
          stage === 'validating') {
        var txt = _factoryResetStageText(j);
        var kind = (stage === 'done') ? 'is-ok' : (stage === 'error' || stage === 'rolled_back' ? 'is-err' : 'is-warn');
        if (txt) _factoryResetSetStatus(txt, kind);
        var frPct = j.progress_pct;
        var frLab = (frPct != null && Number.isFinite(Number(frPct)))
          ? (Math.max(0, Math.min(100, Math.round(Number(frPct)))) + '%')
          : '';
        _factoryResetSetProgress(frPct, frLab);
      }
      if (op === 'factory_reset' && stage === 'done') {
        _factoryResetPollInFlight = false;
        toast('Сброс выполнен', 'success');
        setTimeout(function () { location.reload(); }, 5000);
        return;
      }
      if (op === 'factory_reset' && (stage === 'error' || stage === 'rolled_back')) {
        _factoryResetPollInFlight = false;
        toast('Ошибка сброса', 'error');
        return;
      }
      _factoryResetPollInFlight = false;
      _factoryResetPollTimer = setTimeout(function () {
        _factoryResetPollTimer = null;
        _factoryResetPollOnce();
      }, 2000);
    })
    .catch(function () {
      _factoryResetPollInFlight = false;
      _factoryResetSetStatus('Плата выполняет сброс. Повторное подключение…', 'is-warn');
      _factoryResetPollBackoffMs = Math.min(600000, Math.max(2000, _factoryResetPollBackoffMs * 2));
      _factoryResetPollTimer = setTimeout(function () {
        _factoryResetPollTimer = null;
        _factoryResetPollOnce();
      }, _factoryResetPollBackoffMs);
    });
}

function fetchStatusRs485(force) {
  fetchBackgroundPart('rs485', applyRs485Status, !!force);
}

function fetchStatus() {
  fetchPriorityPart('priority');
  fetchStatusMain();
  fetchStatusRs485();
}

function allBackgroundWidgetsLoaded() {
  return Object.values(backgroundLoaded).every(Boolean);
}

function bootstrapBackgroundWidgets(pollGen) {
  let attempts = 0;
  if (_statusPollTimers.bootstrap) {
    clearInterval(_statusPollTimers.bootstrap);
    _statusPollTimers.bootstrap = null;
  }
  _statusInitTimeouts.push(setTimeout(function () {
    if (pollGen !== _statusPollGeneration) return;
    _statusPollTimers.bootstrap = setInterval(function () {
      if (pollGen !== _statusPollGeneration) {
        clearInterval(_statusPollTimers.bootstrap);
        _statusPollTimers.bootstrap = null;
        return;
      }
      if (allBackgroundWidgetsLoaded() || attempts >= 8) {
        clearInterval(_statusPollTimers.bootstrap);
        _statusPollTimers.bootstrap = null;
        return;
      }
      const missing = activeBackgroundParts().filter(function (p) { return !backgroundLoaded[p]; });
      if (missing.length > 0) {
        fetchBackgroundPart(missing[0], null, false, null);
      } else if (!backgroundLoaded.rs485 && isStatusBlockEnabled('rs485')) {
        fetchStatusRs485();
      }
      attempts += 1;
    }, 2500);
  }, 4000));
}

