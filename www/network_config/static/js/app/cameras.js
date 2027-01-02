/* Local, read-only camera viewer. Never put a source URL or viewer secret in the DOM. */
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

  const base = 'api/cameras/v1/';
  const idPattern = /^[a-z][a-z0-9_-]{0,31}$/;
  const stopped = 'Просмотр остановлен';
  const unavailable = 'Не удалось получить видео с камеры';
  const localOnly = 'Камеры доступны только в локальной сети';
  let catalog = null;
  let stream = null;
  let library = null;

  function label(node, text) {
    node.dataset.i18n = text;
    node.textContent = uiT(text);
  }

  function accessMessage(code) {
    if (code === 401) return 'Сеанс завершён. Войдите снова.';
    if (code === 403) return localOnly;
    return '';
  }

  function stop(message = stopped) {
    const previous = stream;
    stream = null;
    if (previous) {
      clearTimeout(previous.deadline);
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
      if (stream === run) stop(unavailable);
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
        script.src = 'static/vendor/hls.light.min.js?v=' + APP_VERSION + '&r=cam1';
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

  async function start() {
    if (stream || !dialog.open || document.hidden || !idPattern.test(select.value)) return;
    const run = {time: 0};
    stream = run;
    const url = base + select.value + '/index.m3u8';
    label(status, 'Подключаемся к камере…');
    label(toggle, 'Остановить');
    deadline(run, 30000);
    const fail = (message = unavailable) => {
      if (stream === run) stop(message);
    };
    const play = () => {
      if (stream === run) video.play().catch(() => fail());
    };
    video.onplaying = () => {
      if (stream !== run) return;
      dialog.setAttribute('data-playing', '');
      fullscreen.hidden = !(video.requestFullscreen || video.webkitEnterFullscreen);
      label(status, 'Прямой эфир');
    };
    video.onwaiting = () => {
      if (stream === run) label(status, 'Буферизация…');
    };
    video.ontimeupdate = () => {
      if (stream !== run || video.currentTime <= run.time) return;
      run.time = video.currentTime;
      deadline(run, 16000);
    };
    video.onerror = video.onended = () => fail();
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
      const hls = new Hls({maxBufferLength: 12, backBufferLength: 4, lowLatencyMode: false});
      run.hls = hls;
      hls.on(Hls.Events.ERROR, (_, data) => {
        const denied = accessMessage(data.response?.code);
        if (denied || data.fatal) fail(denied || unavailable);
      });
      hls.on(Hls.Events.MANIFEST_PARSED, play);
      hls.loadSource(url);
      hls.attachMedia(video);
    } catch (_) {
      fail();
    }
  }

  async function loadCatalog() {
    if (catalog) return;
    select.textContent = '';
    select.disabled = toggle.disabled = true;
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
      if (request !== catalog) return;
      if (!Array.isArray(body?.cameras)) throw new Error('catalog');
      const choices = body.cameras.map(camera => {
        if (typeof camera?.id !== 'string' || !idPattern.test(camera.id) ||
            typeof camera.name !== 'string' || !camera.name.trim() ||
            (camera.room != null && typeof camera.room !== 'string')) throw new Error('camera');
        const option = new Option([camera.name, camera.room].filter(Boolean).join(' · '), camera.id);
        option.setAttribute('translate', 'no');
        return option;
      });
      if (!choices.length) {
        label(status, 'Камеры ещё не добавлены');
        label(toggle, 'Повторить');
      } else {
        select.append(...choices);
        select.disabled = false;
        label(status, stopped);
      }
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
    if (catalog) catalog.abort();
    catalog = null;
    stop();
    select.textContent = '';
    if (dialog.open) dialog.close();
  }

  openButton.addEventListener('click', () => {
    if (dialog.open) return;
    dialog.showModal();
    loadCatalog();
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
  dialog.addEventListener('close', () => { if (!dialog.open && (catalog || stream)) close(); });
  dialog.addEventListener('click', event => {
    if (event.target !== dialog) return;
    const box = dialog.getBoundingClientRect();
    if (event.clientX < box.left || event.clientX > box.right ||
        event.clientY < box.top || event.clientY > box.bottom) close();
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden && stream) stop();
  });
  window.addEventListener('pagehide', close);
  el('logout-btn')?.addEventListener('click', close);
  window.cameraTabDestroy = () => { if (dialog.open) close(); };
})();
