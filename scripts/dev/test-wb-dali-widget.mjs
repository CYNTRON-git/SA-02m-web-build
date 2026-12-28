// comment-mutation-proof-exempt: Chromium exercises the shipped module, theme and translations over intercepted HTTP.
import assert from 'node:assert/strict';
import {fileURLToPath} from 'node:url';
import {chromium} from 'playwright';

const root = new URL('../../www/network_config/', import.meta.url);
const origin = 'http://sa-dali.test';
const device = {id: 'wb-dali-COM1-146', type: 'template', template: 'wb-dali',
  port: '/dev/COM1', baudrate: 9600, address: 146, stopbits: 2, wb_serial: 486846};
const gears = [{bus: 1, short: 0}, {bus: 1, short: 1}, {bus: 3, short: null}];
const csrf = '7d'.repeat(32);
function contrast(h) {
  const channels = css => css.match(/[\d.]+/g).map(Number);
  const luminance = rgb => rgb.slice(0,3).reduce((sum,v,i) => {
    const c = v / 255;
    return sum + [0.2126,0.7152,0.0722][i] * (c < 0.04045 ? c/12.92 : ((c+0.055)/1.055)**2.4);
  },0);
  return Math.min(...Array.from(h.querySelectorAll('button,input,[role=status],strong,span'), el => {
    const css = getComputedStyle(el);
    let bg = [0,0,0], a = 1;
    for (let parent=el; a>0 && parent; parent=parent.parentElement) {
      const color = channels(getComputedStyle(parent).backgroundColor), opacity = color[3] ?? 1;
      bg = bg.map((v,i) => v+a*opacity*color[i]);
      a *= 1-opacity;
    }
    const text = luminance(channels(css.color)), fill = luminance(bg);
    return (Math.max(text,fill)+0.05)/(Math.min(text,fill)+0.05);
  }));
}
const html = `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<link rel="stylesheet" href="static/css/main.css"><script src="static/js/i18n.js"></script>
<script type="module" src="static/js/wb-dali-widget.js"></script>
<div class="app"><main class="main"><div id="tab-devices"><div class="dev-grid">
<article class="widget dev-card dev-card--wb"><div class="widget-title">WB-DALI3</div>
<div class="dev-body"><div class="dev-metrics"><div class="dev-kpi">DA1</div><div class="dev-kpi">DA2</div>
<div class="dev-kpi">DA3</div></div><div class="wb-dali-host"></div></div></article>
</div></div></main></div>`;

const browser = await chromium.launch();
try {
  for (const lang of ['ru','en']) for (const theme of ['dark','light']) {
    const page = await browser.newPage({serviceWorkers: 'block'});
    page.setDefaultTimeout(4000);
    await page.clock.install();
    const errors = [], posts = [], polls = [], gates = [];
    const capabilities = {ok: true, device: device.id, enabled: false, busy: false, reason: 'disabled', gears};
    let response = {}, pollResponse = {}, interrupted = false;
    let postRefusal = null, pollRefusal = null;
    function job(body, changes) {
      const level = Number(body.level ?? 95);
      const result = {level, minimum: 3, maximum: 254};
      if (body.op === 'set') Object.assign(result, {target: level, observed: level});
      return {ok: true, job: body.request, device: body.device, bus: Number(body.bus),
        short: body.short === 'none' ? null : Number(body.short), op: body.op, state: 'done', result, ...changes};
    }
    page.on('pageerror', e => errors.push(e.message));
    await page.addInitScript(({lang, csrf}) => {
      localStorage.setItem('sa02m-lang', lang);
      window.withCsrfHeaders = headers => ({...headers, 'X-SA02M-CSRF': csrf});
    }, {lang, csrf});
    await page.route('**/*', async route => {
      const req = route.request(), url = new URL(req.url());
      if (url.origin !== origin) {errors.push(url.origin); return route.abort();}
      if (url.pathname === '/') return route.fulfill({contentType: 'text/html', body: html});
      if (['/static/css/main.css','/static/js/i18n.js','/static/js/wb-dali-widget.js'].includes(url.pathname))
        return route.fulfill({path: fileURLToPath(new URL('.' + url.pathname, root))});
      if (url.pathname !== '/cgi-bin/wb_dali.cgi') {
        if (url.pathname.includes('cgi-bin') || req.method() !== 'GET') errors.push(url.pathname);
        return route.abort();
      }
      if (req.method() === 'POST') {
        const body = Object.fromEntries(new URLSearchParams(req.postData()));
        posts.push(body);
        if (req.headers()['x-sa02m-csrf'] !== csrf || url.search ||
            req.headers()['content-type'] !== 'application/x-www-form-urlencoded') errors.push('POST headers');
        if (interrupted) return route.abort();
        return route.fulfill({json: postRefusal || job(body, response)});
      }
      const query = Object.fromEntries(url.searchParams);
      if (query.job) {
        polls.push(query);
        return route.fulfill({json: pollRefusal || job(posts.at(-1), pollResponse)});
      }
      gates.push(query);
      return route.fulfill({json: capabilities});
    });
    await page.goto(origin);
    await page.evaluate(theme => {document.documentElement.dataset.theme = theme;}, theme);
    const host = page.locator('.wb-dali-host'), status = host.locator('[role=status]');
    const input = host.locator('input'), buttons = host.locator('button');
    const [first, second, third, refresh, apply, off] = Array.from({length:6}, (_,i) => buttons.nth(i));
    const live = {ok:true, source:'cache', device:device.id, controls:{serial:'486846'}, errors:{},
      poll_location:{com:'COM1',addr:146}, observed_at:10000, ts:10001};
    const mount = (changes = {}, online = true, dev = device) => page.evaluate(args =>
      window.mountWbDali(document.querySelector('.wb-dali-host'), args),
      {device: dev, live: {...live,...changes}, online});
    const mutation = async (control) => {
      const count = posts.length;
      await control.click();
      await page.waitForFunction(() => document.querySelector('.wb-dali-host section').ariaBusy === 'false'
        && !document.querySelector('.wb-dali-host button:nth-of-type(1)').disabled);
      assert.equal(posts.length, count + 1);
    };
    const ready = () => host.locator('button:enabled').first().waitFor();
    await mount();
    await status.filter({hasText:lang === 'ru' ? 'Диагностика' : 'Diagnostics'}).waitFor();
    assert.equal(await refresh.isVisible(), false);
    assert.deepEqual(gates, [{device:device.id}]);
    Object.assign(capabilities, {enabled:true, reason:''});
    await page.clock.fastForward(5100);
    await mount();
    await ready();
    assert.equal(posts.length, 0);
    assert.equal(await off.isDisabled(), true);
    assert.equal(await apply.isDisabled(), true);
    assert.match(await third.innerText(), lang === 'ru' ? /без КА/ : /no SA/);
    await mutation(refresh);
    assert.match(posts[0].request, /^[0-9a-f]{32}$/);
    assert.deepEqual(posts[0], {device:device.id, op:'read', bus:'1', short:'0', request:posts[0].request});
    assert.equal(await input.inputValue(), '95');
    for (const raw of ['','-1','2','1.2','255','1e2']) {
      await input.fill(raw);
      assert.equal(await apply.isDisabled(), true, raw);
    }
    await input.fill('254');
    await mount();
    assert.equal(await input.inputValue(), '254');
    assert.match(await first.innerText(), /95/);
    const ratio = await host.evaluate(contrast);
    assert.ok(ratio >= 4.5, theme + ' text contrast ' + ratio);
    for (const [width,height] of [[320,640],[390,844],[1024,600],[1101,680],[1280,720],[1600,900]]) {
      await page.setViewportSize({width,height});
      const geometry = await host.evaluate(h => {
        const card = h.closest('.dev-card').getBoundingClientRect();
        const nodes = Array.from(h.querySelectorAll('button,input'));
        const rects = nodes.map(e => e.getBoundingClientRect());
        return nodes.map((el,i) => {
          const r = rects[i];
          return r.left >= card.left && r.right <= card.right && r.height >= 30 &&
            el.scrollWidth <= el.clientWidth + 1 && !rects.slice(i+1).some(q =>
              r.right > q.left && q.right > r.left && r.bottom > q.top && q.bottom > r.top);
        });
      });
      assert.deepEqual(geometry, Array(7).fill(true), lang+' '+width+'px '+JSON.stringify(geometry));
    }
    if (lang === 'en') assert.doesNotMatch(await host.innerText(), /[а-яё]/i);
    await mutation(apply);
    assert.equal(posts.at(-1).level,'254');
    assert.match(await first.innerText(), /254/);
    await mutation(off);
    assert.equal(posts.at(-1).level,'0');
    assert.equal(await input.inputValue(),'0');
    await second.click();
    assert.equal(await apply.isDisabled(), true);
    await mutation(refresh);
    assert.equal(posts.at(-1).short, '1');
    assert.match(await first.innerText(), /\b0\b/);
    await input.fill('128');
    response = {result:{minimum:3, maximum:254, level:128, target:128, observed:127}};
    await mutation(apply);
    assert.equal(await off.isDisabled(), true);
    assert.doesNotMatch(await second.innerText(), /128/);
    for (response of [{job:'f'.repeat(32)}, {device:'other'}, {bus:2}, {short:0}, {op:'set'},
        {ok:false,error:'uncertain'}, {state:'failed', error:'uncertain'},
        {result:{level:255,minimum:0,maximum:254}}]) {
      await mutation(refresh);
      assert.equal(await input.isDisabled(), true);
    }
    await third.click();
    response = {state:'running'};
    await refresh.click();
    await page.waitForFunction(() => document.querySelector('.wb-dali-host section').ariaBusy === 'true');
    await page.waitForTimeout(50);
    const before = posts.length;
    assert.equal(await host.locator('button:enabled,input:enabled').count(), 0);
    await buttons.evaluateAll(nodes => nodes.forEach(n => n.click()));
    await mount({}, false);
    await page.clock.fastForward(90000);
    await page.waitForFunction(() => document.querySelector('.wb-dali-host section').ariaBusy === 'false');
    assert.equal(posts.length, before);
    assert.equal(posts.at(-1).short,'none');
    assert.equal(posts.at(-1).bus,'3');
    assert.deepEqual(polls.at(-1), {device:device.id,job:posts.at(-1).request});
    assert.equal(await off.isDisabled(), true);
    live.observed_at += 100; live.ts += 100;
    await mount();
    await ready();
    assert.equal(await input.inputValue(),'95');
    interrupted = true;
    await input.fill('142');
    await apply.click();
    await page.waitForTimeout(60);
    await page.clock.fastForward(5500);
    await ready();
    assert.equal(posts.length,before+1);
    assert.deepEqual(polls.at(-1), {device:device.id,job:posts.at(-1).request});
    assert.equal(await input.inputValue(),'142');
    interrupted = false;
    response = {};
    for (let n=0;n<7;n++) {
      await page.clock.fastForward(9200);
      live.observed_at += 9; live.ts += 9;
      await mount();
      await ready();
    }
    assert.equal(await off.isDisabled(), true);
    await mutation(refresh);
    await mount({controls:{serial:'777'}});
    assert.equal(await host.locator('button:enabled').count(),0);
    await mount();
    await ready();
    assert.equal(await input.isDisabled(),true);
    await mount({age_s:90});
    assert.equal(await refresh.isDisabled(),true);
    await mount({source:'mqtt'});
    assert.equal(await refresh.isDisabled(),true);
    await mount({device:'different'});
    assert.equal(await refresh.isDisabled(),true);
    await mount();
    await ready();
    await mutation(refresh);
    await page.clock.fastForward(16000);
    assert.equal(await off.isDisabled(),true);
    await mount();
    assert.equal(await refresh.isDisabled(),true);
    live.observed_at += 30; live.ts += 30;
    capabilities.gears = gears.slice(0,2);
    await mount();
    await ready();
    assert.equal(await third.isDisabled(),true);
    const after = posts.length;
    await third.evaluate(b => b.click());
    assert.equal(posts.length,after);
    await mutation(refresh);
    await mount({},true,{...device,template:'wb-dali3-diag'});
    assert.equal(await host.locator('input').count(),0);
    capabilities.gears = gears;
    await mount();
    await ready();
    assert.equal(await input.isDisabled(),true);
    response = {state:'running'};
    await refresh.click();
    await page.waitForTimeout(50);
    const other = {...device,id:'replacement',wb_serial:586846};
    capabilities.device = other.id;
    await mount({device:other.id,controls:{serial:'586846'}},true,other);
    await ready();
    await page.clock.fastForward(5100);
    assert.equal(await input.isDisabled(),true);
    assert.equal(polls.length,2);
    // The COM1 lease outlives telemetry. A CGI timeout on the confirmed
    // DA1/0 job must not end the operation or dispatch another POST.
    capabilities.device = device.id;
    const fresh = async () => {
      live.observed_at += 100;
      live.ts += 100;
      await mount();
      await ready();
    };
    const poll = async ms => {
      const reply = page.waitForResponse(r => new URL(r.url()).searchParams.has('job'));
      await page.clock.fastForward(ms);
      await (await reply).finished();
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(resolve)));
    };
    await fresh();
    const start = posts.length;
    const firstPoll = polls.length;
    await refresh.click();
    await page.waitForTimeout(50);
    const query = {device:device.id, job:posts.at(-1).request};
    assert.equal(posts.at(-1).short,'0');
    assert.equal(posts.at(-1).bus,'1');
    await mount({source:'mqtt', observed_at:null, ts:live.ts + 20},false);
    pollRefusal = {ok:false, error:'unavailable'};
    await poll(30000);
    assert.equal(await host.locator('section').getAttribute('aria-busy'),'true');
    assert.equal(await host.locator('button:enabled,input:enabled').count(),0);
    await poll(5200);
    pollRefusal = null;
    pollResponse = {result:{minimum:3,maximum:254,level:0}};
    await poll(20000);
    assert.deepEqual(polls.slice(firstPoll),[query,query,query]);
    assert.equal(posts.length,start+1);
    assert.equal(await host.locator('section').getAttribute('aria-busy'),'false');
    const gateCount = gates.length;
    await mount(); // Replaying the pre-lease sample cannot authorize an action.
    await page.waitForTimeout(50);
    assert.equal(gates.length,gateCount);
    assert.equal(await refresh.isDisabled(),true);
    await fresh();
    assert.equal(await input.inputValue(),'0');
    assert.equal(await off.isEnabled(),true);
    // A failed job is terminal even when its error uses the same spelling.
    pollResponse = {state:'failed',error:'unavailable'};
    await refresh.click();
    await page.waitForTimeout(50);
    await poll(5200);
    await ready();
    assert.equal(await input.isDisabled(),true);
    // No running acknowledgement: neither a refused POST nor an interrupted
    // POST followed by a refusal grants permission to keep polling.
    postRefusal = {ok:false,error:'unavailable'};
    await mutation(refresh);
    assert.equal(polls.length,firstPoll+4);
    interrupted = true;
    pollRefusal = postRefusal;
    await refresh.click();
    await page.waitForTimeout(50);
    await poll(5200);
    await ready();
    assert.equal(await input.isDisabled(),true);
    assert.equal(polls.length,firstPoll+5);
    assert.equal(posts.length,start+4);
    interrupted = false;
    postRefusal = null;
    await fresh();
    await refresh.click();
    await page.waitForTimeout(50);
    await poll(5200);
    await page.clock.fastForward(390100);
    assert.equal(await host.locator('section').getAttribute('aria-busy'),'false');
    assert.equal(polls.length,firstPoll+6);
    assert.equal(posts.length,start+5);
    pollRefusal = null;
    // On recovery a 12-second-old snapshot has only three seconds left.
    live.observed_at += 400;
    live.ts = live.observed_at + 12;
    await mount();
    await ready();
    assert.equal(await input.isDisabled(),true);
    await page.clock.fastForward(1900);
    await mount();
    await page.clock.fastForward(1600);
    assert.equal(await refresh.isDisabled(),true);
    await page.clock.fastForward(2000); // Next five-second admission slot.
    live.ts = live.observed_at + 1;
    await fresh();
    await page.evaluate(() => {window.withCsrfHeaders = h => h;});
    const noToken = posts.length;
    await refresh.click();
    await ready();
    assert.equal(posts.length,noToken);
    assert.equal(await input.isDisabled(),true);
    assert.equal(new Set(posts.map(p=>p.request)).size,posts.length);
    assert.deepEqual(errors,[]);
    console.log('PASS',lang,theme,'6 viewports,',posts.length,'explicit actions,',polls.length,
      'job queries, min contrast',ratio.toFixed(2));
    await page.close();
  }
} finally {await browser.close();}
