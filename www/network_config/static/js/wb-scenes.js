/* Local DALI scene controls. A successful Rules run only queues the action.
   Confirm it against a new DALI sample, independently of the scene journal. */
const instances = new WeakMap();
const t = text => window.sa02mI18n ? window.sa02mI18n.t(text) : text;
const make = (parent, tag, className, text = '') => {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  if (tag === 'button') node.type = 'button';
  parent.append(node);
  return node;
};
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));

async function api(ctx, op, fields = {}) {
  const init = {
    method: 'POST', credentials:'same-origin', redirect:'error', cache:'no-store',
    signal: AbortSignal.timeout(18000), headers: withCsrfHeaders({'Content-Type':'application/json'}),
    body: JSON.stringify({op, gear:ctx.gear, home:ctx.homeId, parent:ctx.deviceId, ...fields})
  };
  if (!init.headers['X-SA02M-CSRF']) throw Error('csrf');
  const result = await fetch('cgi-bin/wb_scenes.cgi', init);
  const payload = await result.json();
  if (!result.ok || payload.ok !== true) throw Error(payload.error || 'unknown');
  return payload;
}

async function measurement(ctx) {
  const response = await fetch('cgi-bin/mqtt_live.cgi?device=' + encodeURIComponent(ctx.deviceId),
    {cache:'no-store', signal:AbortSignal.timeout(7000), redirect:'error'});
  const live = await response.json();
  const key = ctx.gear;
  if (live?.ok !== true || live.source !== 'cache' || live.device !== ctx.deviceId ||
      live.controls?.serial !== '486846' || live.errors?.serial ||
      live.poll_location?.com !== 'COM1' || live.poll_location.addr !== 146) return null;
  const values = ['observed_at','code','level','power'].map(k => key + '_' + k);
  if (values.some(k => live.errors?.[k] || !/^\d+(?:\.\d+)?$/.test(live.controls[k]))) return null;
  const [at,code,level,on] = values.map(k => Number(live.controls[k]));
  if (!Number.isInteger(code) || code > 254 || Math.round(code*1000/254)/10 !== level ||
      Number(code > 0) !== on) return null;
  return {at,code};
}

function build(host, binding) {
  const state = {binding, busy:false};
  const panel = make(host,'details','dali-scene-panel');
  const summary = make(panel,'summary','',t('Сцены'));
  const note = make(panel,'div','dali-scene-note');
  note.setAttribute('role','status');
  const list = make(panel,'div','dali-scene-list');
  const form = make(panel,'form','dali-create');
  const name = make(form,'input','dali-name');
  name.placeholder = t('Название сцены');
  name.setAttribute('aria-label',name.placeholder);
  name.maxLength = 64;
  name.required = true;
  const amount = make(form,'input','dali-level');
  amount.type = 'number';
  amount.min = '0';
  amount.max = '100';
  amount.step = '0.1';
  amount.required = true;
  amount.placeholder = '%';
  amount.setAttribute('aria-label',t('Новый уровень') + ', %');
  const save = make(form,'button','btn dali-save',t('Сохранить'));
  save.type = 'submit';
  state.sync = () => {
    for (const btn of panel.querySelectorAll('button')) {
      btn.disabled = state.busy || btn.dataset.off === '1' ||
        (!btn.classList.contains('dali-delete') && !state.binding.isReady());
    }
  };
  const current = () => host.isConnected && instances.get(host) === state;
  async function action(task) {
    if (state.busy || !current()) return;
    state.busy = true;
    state.sync();
    note.textContent = '…';
    try {
      const text = await task(state.binding);
      if (current()) note.textContent = text;
    } catch (e) {
      if (current()) note.textContent = e.message === 'duplicate' ? t('Имя уже занято') :
        t('Нет подтверждения');
    } finally {
      state.busy = false;
      if (current()) state.sync();
    }
  }
  async function show(ctx) {
    const {scenes} = await api(ctx,'list');
    if (!current()) return '';
    list.replaceChildren();
    for (const scene of scenes) {
      const row = make(list,'div','dali-row');
      row.dataset.scene = scene.id;
      make(row,'span','',scene.name + ' · ' + scene.value + ' %');
      const play = make(row,'button','btn dali-run',t('Запустить'));
      play.dataset.off = scene.enabled ? '0' : '1';
      play.onclick = () => action(async c => {
        if (!c.isReady()) return t('Недоступно');
        const baseline = await measurement(c);
        if (!baseline || !current() || !c.isReady()) return t('Нет подтверждения');
        const res = await api(c,'run',{id:scene.id,expected:scene.value});
        if (!res.queued || res.id !== scene.id || res.value !== scene.value) return t('Нет подтверждения');
        const target = scene.value ? Math.max(1,Math.floor((Math.round(scene.value*10)*254+500)/1000)) : 0;
        const deadline = performance.now() + 40000;
        while (current() && performance.now() < deadline) {
          await wait(700);
          const actual = await measurement(c).catch(()=>null);
          if (actual && actual.at > baseline.at && actual.code === target && c.isReady())
            return t('Подтверждено') + ' · DALI ' + actual.code;
        }
        return t('Нет подтверждения');
      });
      make(row,'button','btn dali-delete',t('Удалить')).onclick = () => {
        if (!window.confirm(t('Удалить') + ' «' + scene.name + '»?')) return;
        action(async c => {await api(c,'delete',{id:scene.id,expected:scene.value}); return show(c);});
      };
    }
    return scenes.length ? '' : t('Сцен пока нет');
  }
  form.onsubmit = event => {
    event.preventDefault();
    const value = amount.valueAsNumber;
    if (!name.value.trim() || !form.checkValidity() || !Number.isFinite(value)) return;
    action(async c => {
      if (!c.isReady()) return t('Недоступно');
      await api(c,'create',{name:name.value.trim(),value});
      form.reset();
      return show(c);
    });
  };
  panel.addEventListener('click', event => event.stopPropagation());
  panel.addEventListener('keydown', event => event.stopPropagation());
  panel.ontoggle = () => { if (panel.open) action(show); };
  return state;
}

window.mountWbDaliScenes = (host, binding) => {
  let state = instances.get(host);
  if (!state || !host.firstChild || ['homeId','deviceId','gear'].some(k=>state.binding[k] !== binding[k])) {
    host.replaceChildren();
    state = build(host,binding);
    instances.set(host,state);
  }
  state.binding = binding;
  state.sync();
};
