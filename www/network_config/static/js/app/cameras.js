/* The local viewer consumes public fields only. Keep the editor separate. */
(function () {
  'use strict';

  const el = id => document.getElementById(id);
  const openButton = el('sh-btn-cameras');
  const dialog = el('camera-dialog');
  const closeButton = el('camera-close');
  const select = el('camera-select');
  const video = el('camera-video');
  const status = el('camera-status');
  const toggle = el('camera-toggle');
  const fullscreen = el('camera-fullscreen');
  if (!openButton || !dialog || !closeButton || !select || !video || !status || !toggle || !fullscreen) return;

  const widgets = el('camera-widgets');
  const template = el('camera-widget-template');
  const settings = el('camera-settings');
  if (!widgets || !template || !settings) return;
  const base = 'api/cameras/v1/';
  const idPattern = /^[a-z][a-z0-9_-]{0,31}$/;
  const stopped = 'Просмотр остановлен';
  const unavailable = 'Не удалось получить видео с камеры';
  const localOnly = 'Камеры доступны только в локальной сети';
  let catalog = null;
  let stream = null;
  let library = null;
  const editor = window.bindCameraSettings?.({base, idPattern, label, onCatalog: renderCatalog});
  settings.disabled = !editor || location.pathname.startsWith('/devcfg/');

  function label(node, text) {
    node.dataset.i18n = text;
    node.textContent = uiT(text);
  }

  function accessMessage(code) {
    if (code === 401) return 'Сеанс завершён. Войдите снова.';
    if (code === 403) return localOnly;
    return '';
  }

  function widgetState(id, message) {
    const item = Array.from(widgets.children).find(node => node.dataset.cameraId === id);
    if (item) label(item.querySelector('.camera-widget-state'), message);
  }

  function stop(message = stopped) {
    const previous = stream;
    stream = null;
    if (previous) {
      clearTimeout(previous.deadline);
      widgetState(previous.id, message === stopped ? 'По запросу' : 'Просмотр прерван');
      video.onplaying = video.onwaiting = video.ontimeupdate = video.onerror = video.onended = null;
      if (previous.hls) previous.hls.destroy();
      video.pause();
      video.removeAttribute('src');
      video.load();
    }
    dialog.removeAttribute('data-playing');
    fullscreen.hidden = true;
    label(status, message);
    label(toggle, message === stopped ? 'Смотреть' : 'Повторить');
  }

  // A stalled player may keep reloading playlists. Limit the entire startup
  // and then extend the lease only while the playback clock actually advances.
  function deadline(run, ms) {
    clearTimeout(run.deadline);
    run.deadline = setTimeout(() => {
      if (stream === run) run.recover();
    }, ms);
  }

  function loadLibrary() {
    if (window.Hls) return Promise.resolve(window.Hls);
    if (!library) {
      library = new Promise((resolve, reject) => {
        const script = document.createElement('script');
        const fail = () => {
          clearTimeout(timer);
          script.remove();
          library = null;
          reject(new Error('player'));
        };
        const timer = setTimeout(fail, 10000);
        script.src = 'static/vendor/hls.light.min.js?v=' + APP_VERSION + '&r=cam2';
        script.onerror = fail;
        script.onload = () => {
          clearTimeout(timer);
          if (window.Hls) resolve(window.Hls);
          else fail();
        };
        document.head.appendChild(script);
      });
    }
    return library;
  }

  async function start(retried = false) {
    if (stream || !dialog.open || document.hidden || !idPattern.test(select.value)) return;
    const run = {time: 0, id: select.value};
    stream = run;
    const url = base + select.value + '/index.m3u8';
    label(status, 'Подключаемся к камере…');
    widgetState(run.id, 'Подключаемся к камере…');
    label(toggle, 'Остановить');
    deadline(run, 30000);
    const fail = (message = unavailable) => {
      if (stream === run) stop(message);
    };
    // A late segment may already have left the rolling window. Discard the
    // expired timeline and request a fresh live playlist once per user action.
    run.recover = () => {
      if (stream !== run) return;
      if (retried) return fail();
      stop();
      const pending = {id:run.id};
      stream = pending;
      label(toggle, 'Остановить');
      label(status, 'Возвращаемся к прямому эфиру…');
      widgetState(run.id, 'Возвращаемся к прямому эфиру…');
      pending.deadline = setTimeout(() => {
        if (stream !== pending) return;
        stream = null;
        if (select.value === run.id && !document.hidden && dialog.open) start(true);
        else stop();
      }, 1400);
    };
    const play = () => {
      if (stream === run) video.play().catch(() => fail());
    };
    video.onplaying = () => {
      if (stream !== run) return;
      dialog.setAttribute('data-playing', '');
      fullscreen.hidden = !(video.requestFullscreen || video.webkitEnterFullscreen);
      label(status, 'Прямой эфир');
      widgetState(run.id, 'Прямой эфир');
    };
    video.onwaiting = () => {
      if (stream === run) label(status, 'Буферизация…');
    };
    video.ontimeupdate = () => {
      if (stream !== run || video.currentTime <= run.time) return;
      run.time = video.currentTime;
      deadline(run, 16000);
    };
    video.onerror = () => video.error?.code === 3 ? run.recover() : fail();
    video.onended = run.recover;
    // Chromium can advertise 'maybe' for native HLS even when only MSE works.
    const native = video.canPlayType('application/vnd.apple.mpegurl');
    if (native && (!window.MediaSource || navigator.vendor === 'Apple Computer, Inc.')) {
      video.src = url;
      play();
      return;
    }
    let Hls;
    try {
      Hls = await loadLibrary();
    } catch (_) {
      fail('Не удалось загрузить проигрыватель');
      return;
    }
    if (stream !== run) return;
    try {
      if (!Hls.isSupported()) return fail('Браузер не поддерживает этот формат видео');
      const hls = new Hls({
        maxBufferLength: 12, backBufferLength: 4, lowLatencyMode: false,
        liveSyncDurationCount: 3, liveMaxLatencyDurationCount: 5
      });
      run.hls = hls;
      hls.on(Hls.Events.ERROR, (_, data) => {
        const code = data.response?.code || data.networkDetails?.status;
        const denied = accessMessage(code);
        if (denied) return fail(denied);
        if (code === 429 || (code === 404 && (data.frag || data.details === 'fragLoadError')) ||
            (data.fatal && data.type === 'mediaError')) return run.recover();
        if (data.fatal) fail();
      });
      hls.on(Hls.Events.MANIFEST_PARSED, play);
      hls.loadSource(url);
      hls.attachMedia(video);
    } catch (_) {
      fail();
    }
  }

  function renderCatalog(cameras, preferred) {
    if (!Array.isArray(cameras) || cameras.length > 4) throw new Error('catalog');
    const choices = cameras.map(camera => {
      if (typeof camera?.id !== 'string' || !idPattern.test(camera.id) ||
          typeof camera.name !== 'string' || !camera.name.trim() ||
          (camera.room != null && typeof camera.room !== 'string')) throw new Error('camera');
      const option = new Option([camera.name, camera.room].filter(Boolean).join(' · '), camera.id);
      option.setAttribute('translate', 'no');
      return option;
    });
    widgets.textContent = select.textContent = '';
    widgets.hidden = select.disabled = !choices.length;
    label(settings, choices.length ? 'Настройки' : 'Добавить камеру');
    toggle.disabled = false;
    select.append(...choices);
    if (preferred && choices.some(option => option.value === preferred)) select.value = preferred;
    label(status, choices.length ? stopped : 'Камеры ещё не добавлены');
    label(toggle, choices.length ? 'Смотреть' : 'Повторить');
    for (const camera of cameras) {
      const item = template.content.firstElementChild.cloneNode(true);
      item.dataset.cameraId = camera.id;
      item.querySelector('strong').textContent = camera.name;
      item.querySelector('.camera-widget-room').textContent = camera.room || '';
      label(item.querySelector('.camera-widget-state'), 'По запросу');
      label(item.querySelector('.camera-widget-watch'), 'Смотреть');
      item.addEventListener('click', () => {
        if (dialog.open) return;
        openViewer();
        select.value = camera.id;
        start();
      });
      widgets.append(item);
    }
  }

  function clearCatalog() {
    if (catalog) catalog.abort();
    catalog = null;
    widgets.hidden = true;
    widgets.textContent = select.textContent = '';
    toggle.disabled = select.disabled = true;
  }

  async function loadCatalog() {
    if (catalog) return;
    clearCatalog();
    label(settings, 'Настройки');
    settings.disabled = !editor || location.pathname.startsWith('/devcfg/');
    label(toggle, 'Смотреть');
    if (location.pathname.startsWith('/devcfg/')) {
      label(status, localOnly);
      return;
    }
    label(status, 'Загружаем список камер…');
    const request = new AbortController();
    catalog = request;
    try {
      const response = await fetchWithTimeout(base + 'catalog.json', {
        credentials: 'same-origin', cache: 'no-store', redirect: 'error', signal: request.signal
      }, 9000);
      if (!response.ok) throw response;
      const body = await response.json();
      if (request === catalog) renderCatalog(body?.cameras);
    } catch (error) {
      if (request !== catalog) return;
      label(status, error?.status === 404 ? 'Камеры ещё не добавлены' :
        accessMessage(error?.status) || 'Не удалось загрузить список камер');
      label(toggle, 'Повторить');
    } finally {
      if (request === catalog) {
        catalog = null;
        toggle.disabled = false;
      }
    }
  }

  function close() {
    if (editor && !editor.close()) return;
    if (catalog) {
      catalog.abort();
      catalog = null;
    }
    stop();
    if (dialog.open) dialog.close();
  }

  function openViewer() {
    if (dialog.open) return;
    dialog.showModal();
    if (location.pathname.startsWith('/devcfg/') || !select.value) loadCatalog();
    else stop();
  }

  openButton.addEventListener('click', openViewer);
  settings.addEventListener('click', () => {
    if (!editor || location.pathname.startsWith('/devcfg/')) return;
    if (catalog) clearCatalog();
    stop();
    editor.open(select.value);
  });
  toggle.addEventListener('click', () => {
    if (stream) stop();
    else if (select.value) start();
    else loadCatalog();
  });
  select.addEventListener('change', () => stop());
  fullscreen.addEventListener('click', async () => {
    const run = stream;
    if (!run) return;
    try {
      if (video.requestFullscreen) await video.requestFullscreen();
      else video.webkitEnterFullscreen();
    } catch (_) {
      if (stream === run) label(status, 'Полноэкранный режим недоступен');
    }
  });
  closeButton.addEventListener('click', close);
  dialog.addEventListener('cancel', event => { event.preventDefault(); close(); });
  // A native close event can arrive after Home has started a new widget fetch.
  dialog.addEventListener('close', () => { if (!dialog.open && stream) stop(); });
  dialog.addEventListener('click', event => {
    if (event.target !== dialog) return;
    const box = dialog.getBoundingClientRect();
    if (event.clientX < box.left || event.clientX > box.right ||
        event.clientY < box.top || event.clientY > box.bottom) close();
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden && stream) stop();
  });
  window.addEventListener('pagehide', () => {
    editor?.close(true);
    close();
    clearCatalog();
  });
  el('logout-btn')?.addEventListener('click', close);
  window.openCameras = openViewer;
  window.cameraTabInit = loadCatalog;
  window.cameraTabDestroy = () => {
    if (dialog.open) close();
    if (!dialog.open) clearCatalog();
  };
  window.addEventListener('hashchange', () => {
    if (location.hash === '#cameras' && !dialog.open) applyDeepLinkTab();
  });
})();
