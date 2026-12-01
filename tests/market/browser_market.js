// Real-browser check of the Market Stall building: enter and leave it like the barn, its props, panels and detail views,
// widths 400 to 2560, Night, Hide $, reduced motion, failure states, and that the barn still behaves as before.
//   node tests/market/browser_market.js
//
// Needs playwright-core and a Chromium-family browser, located from the environment like tests/m1/browser_ledger.js:
//   PLAYWRIGHT_CORE   path of the playwright-core package (default: require('playwright-core'))
//   CHROME_PATH       browser executable (default: installed Chrome/Edge or a Linux chromium)
// Prints "SKIP: reason" and exits 0 when either is missing. Everything is synthetic and served from memory: the
// snapshot is never written to disk and nothing outside 127.0.0.1 is contacted.
'use strict';
const fs = require('fs');
const http = require('http');
const path = require('path');
const { snap, EVIL } = require('./fixture');

const WEB = path.join(__dirname, '..', '..', 'web');
const MIME = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.json': 'application/json',
  '.woff2': 'font/woff2' };

function loadPlaywright() {
  try { return require(process.env.PLAYWRIGHT_CORE || 'playwright-core'); } catch (e) { return null; }
}
function findBrowser() {
  return [process.env.CHROME_PATH, 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe', 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
    '/usr/bin/chromium', '/usr/bin/chromium-browser', '/usr/bin/google-chrome']
    .filter(Boolean).find((p) => { try { return fs.statSync(p).isFile(); } catch (e) { return false; } });
}

// state.mode: 'ok' (serves state.doc) | '404' | 'raw' (serves state.raw) | '500'. state.seen collects every request.
function serve(state) {
  const srv = http.createServer((req, res) => {
    const url = decodeURIComponent(req.url.split('?')[0]);
    state.seen.push(req.method + ' ' + url);
    if (url === '/favicon.ico') { res.writeHead(204); return res.end(); }
    if (url === '/api/mailbox') { res.writeHead(200, { 'content-type': 'application/json' }); return res.end('{"messages":[]}'); }   // the inbox's one read (web/inbox.js)
    if (url === '/data/ledger.json') { res.writeHead(404); return res.end(); }
    if (url === '/data/market_snapshot.json') {
      if (state.mode === '404') { res.writeHead(404); return res.end(); }
      if (state.mode === '500') { res.writeHead(500); return res.end(); }
      res.writeHead(200, { 'content-type': MIME['.json'], 'cache-control': 'no-store' });
      return res.end(state.mode === 'raw' ? state.raw : JSON.stringify(state.doc));
    }
    const file = path.normalize(path.join(WEB, url === '/' ? 'index.html' : url));
    if (!file.startsWith(WEB) || url.startsWith('/data/')) { res.writeHead(404); return res.end(); }
    fs.readFile(file, (err, buf) => {
      if (err) { res.writeHead(404); return res.end(); }
      res.writeHead(200, { 'content-type': MIME[path.extname(file)] || 'application/octet-stream' });
      res.end(buf);
    });
  });
  return new Promise((ok) => srv.listen(0, '127.0.0.1', () => ok(srv)));
}

// Fresh and stale documents are dated relative to the real clock, since the page judges age against Date.now().
function dated(minutesAgo) {
  const d = snap();
  d.generated_at = new Date(Date.now() - minutesAgo * 60000).toISOString();
  d.endpoints.status.jobs.forEach((j) => { if (j.last_success_at) j.last_success_at = new Date(Date.now() - 3 * 60000).toISOString(); });
  d.endpoints.paper_trades_open.trades[1].symbol = EVIL;
  d.endpoints.paper_trades_open.trades[2].entry_time = new Date(Date.now() - 3 * 86400000 - 3600000).toISOString();     // the stale-open one
  return d;
}

// WCAG contrast of every text-bearing element in the stall panels, against the nearest opaque background.
const CONTRAST_JS = `() => {
  const parse = (c) => { if (c.startsWith('color(srgb')) { const q = c.slice(11, -1).split('/')[0].trim().split(/ +/).map((x) => parseFloat(x) * 255); return { r: q[0], g: q[1], b: q[2], a: 1 }; }
    const m = c.match(/rgba?\\(([^)]+)\\)/); if (!m) return null;
    const p = m[1].split(',').map((x) => parseFloat(x)); return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 }; };
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
  const bgOf = (el) => { for (let e = el; e; e = e.parentElement) { const c = parse(getComputedStyle(e).backgroundColor);
    if (c && c.a > 0.5) return c; } return { r: 255, g: 255, b: 255, a: 1 }; };
  let worst = { ratio: 99, cls: '' }, n = 0;
  document.querySelectorAll('#stallHead *, #crewPanel *, #statusPanel *, #stallDetailWrap *').forEach((el) => {
    const own = Array.from(el.childNodes).some((x) => x.nodeType === 3 && x.textContent.trim());
    if (!own || el.offsetParent === null) return;
    const fg = parse(getComputedStyle(el).color), bg = bgOf(el); if (!fg) return;
    const a = lum(fg), b = lum(bg), ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    n++; if (ratio < worst.ratio) worst = { ratio: Math.round(ratio * 100) / 100, cls: el.className || el.tagName };
  });
  return { n, worst };
}`;

const PROPS = ['hitChalk', 'hitCrates', 'hitDesk', 'hitPost', 'hitBaro', 'hitBell', 'hitStale', 'hit_paper_trader', 'hit_rh_monitor', 'hit_sentiment', 'hit_signal_tracker', 'hit_kalshi_scan'];
const PROP_VIEW = { hitChalk: ['Portfolio', 'Crypto portfolio'], hitCrates: ['Portfolio', 'Crypto portfolio'], hitDesk: ['Paper Desk: trades', 'Recent trades'], hitPost: ['Signal Board', 'Signal board'],
  hitBaro: ['Sentiment', 'FEAR & GREED'], hitBell: ['Bot Health', 'Jobs & tickers'], hitStale: ['Open paper trades', 'STALE OPEN · 3 d'], hit_paper_trader: ['Bot Health', 'Jobs & tickers'] };

async function main() {
  const pw = loadPlaywright();
  const exe = findBrowser();
  if (!pw) { console.log('SKIP: playwright-core not found (set PLAYWRIGHT_CORE)'); return 0; }
  if (!exe) { console.log('SKIP: no Chromium-family browser found (set CHROME_PATH)'); return 0; }
  const state = { mode: 'ok', doc: dated(2), raw: '', seen: [] };
  const srv = await serve(state);
  const base = `http://127.0.0.1:${srv.address().port}/`;
  const browser = await pw.chromium.launch({ executablePath: exe, args: ['--no-sandbox', '--disable-gpu'] });
  const results = [], fails = [];
  const check = (name, ok, detail) => { results.push({ name, ok: !!ok, detail }); if (!ok) fails.push(name); };
  const fetched = () => state.seen.filter((s) => s.includes('market_snapshot')).length;
  const stallText = (page) => page.evaluate(() => ['stallHead', 'crewPanel', 'statusPanel', 'stallDetailWrap'].map((id) => document.getElementById(id).innerText).join('\n'));
  const sceneText = (page) => page.evaluate(() => Array.from(document.querySelectorAll('#sBase text')).map((t) => t.textContent).join('|'));
  const inStall = (page) => page.waitForFunction(() => !document.getElementById('stallRoom').hasAttribute('hidden') && document.getElementById('iris').hidden && document.getElementById('stallDetail').children.length > 0);
  const atWorld = (page) => page.waitForFunction(() => !document.getElementById('world').hasAttribute('hidden') && document.getElementById('iris').hidden);

  async function open(width, height, opts) {
    const ctx = await browser.newContext(Object.assign({ viewport: { width, height } }, opts || {}));
    const page = await ctx.newPage();
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    page.on('console', (m) => { if (m.type() === 'error' && !/404|500/.test(m.text())) errors.push(m.text()); });
    await page.goto(base, { waitUntil: 'load' });
    return { ctx, page, errors };
  }
  const enterStall = async (page) => { await page.click('#hitMarket'); await inStall(page); };

  try {
    for (const [width, height] of [[400, 800], [1100, 800], [1280, 900], [1920, 1080], [2560, 1300]]) {
      state.mode = 'ok'; state.doc = dated(2);
      const before = fetched();
      const { ctx, page, errors } = await open(width, height);
      const tag = `${width}px`;
      check(`${tag}: no modal and no Market button are left on the page`, await page.evaluate(() => !document.getElementById('marketOverlay') && !document.getElementById('tgK') &&
        !Array.from(document.querySelectorAll('button')).some((b) => /^Market$/.test(b.textContent.trim()))));
      check(`${tag}: the stall panels are hidden on the overworld and the snapshot is not fetched yet`, fetched() === before && await page.evaluate(() =>
        ['stallHead', 'crewPanel', 'statusPanel', 'stallDetailWrap', 'stallRoom'].every((id) => document.getElementById(id).hasAttribute('hidden'))));
      await enterStall(page);
      check(`${tag}: tapping the stall on the map enters it (iris, camera) and breadcrumb says so`, await page.evaluate(() => document.getElementById('crumb').textContent === 'homestead / market stall' &&
        document.getElementById('world').hasAttribute('hidden') && document.getElementById('app').classList.contains('stall') && document.getElementById('worldPanel').hidden && document.getElementById('roomPanel').hidden));
      check(`${tag}: the snapshot is fetched once, on entering`, fetched() === before + 1, String(fetched() - before));
      check(`${tag}: no overlay is open`, await page.evaluate(() => document.querySelectorAll('.led-overlay:not([hidden])').length === 0 && !document.documentElement.classList.contains('led-open')));

      // props: present, visible, focusable, labelled
      const props = await page.evaluate((ids) => ids.map((id) => {
        const e = document.getElementById(id), r = e && e.getBoundingClientRect(), s = document.getElementById('stage').getBoundingClientRect();
        return { id, ok: !!e && e.getAttribute('tabindex') === '0' && e.getAttribute('role') === 'button' && (e.getAttribute('aria-label') || '').length > 3 && r.width > 4 && r.height > 4 &&
          r.left >= s.left - 1 && r.right <= s.right + 1 && r.top >= s.top - 1 && r.bottom <= s.bottom + 1 };
      }), PROPS.concat(['hitSMat']));
      check(`${tag}: all 12 props and the door mat are visible inside the scene, focusable and labelled`, props.every((p) => p.ok), JSON.stringify(props.filter((p) => !p.ok)));
      const focused = await page.evaluate((ids) => ids.filter((id) => { const e = document.getElementById(id); e.focus(); return document.activeElement === e; }).length, PROPS.concat(['hitSMat']));
      check(`${tag}: each one takes keyboard focus`, focused === PROPS.length + 1, String(focused));
      const sceneT = await sceneText(page);
      check(`${tag}: the room reads the data (portfolio, crates, desk, lantern, barometer, bell, stale crates)`,
        ['$1,250.00', '$50.00', 'SYNE', '$1,000', 'P&L +$123.45', 'SYNB sell', 'F&G 61 VIX 17.5', '1 FAILING', '1 · oldest 3 d'].every((x) => sceneT.includes(x)), sceneT.slice(0, 200));

      // layout
      const geo = await page.evaluate(() => {
        const r = (sel) => { const e = document.querySelector(sel).getBoundingClientRect(); return { x: Math.round(e.left), y: Math.round(e.top), w: Math.round(e.width), h: Math.round(e.height), r: Math.round(e.right), b: Math.round(e.bottom) }; };
        return { head: r('#stallHead'), crew: r('#crewPanel'), stage: r('#stage'), status: r('#statusPanel'), detail: r('#stallDetailWrap'), row: r('#stageRow'), vw: window.innerWidth,
          root: parseFloat(getComputedStyle(document.documentElement).fontSize), over: document.documentElement.scrollWidth - document.documentElement.clientWidth };
      });
      check(`${tag}: no horizontal overflow`, geo.over <= 0, JSON.stringify(geo));
      check(`${tag}: header status line sits above the scene, detail below it (under the scene on a wide screen, below everything otherwise)`, geo.head.b <= geo.stage.y + 1 &&
        (width >= 1100 ? Math.abs(geo.detail.x - geo.stage.x) <= 1 && geo.detail.w === geo.stage.w && geo.detail.y >= geo.stage.b - 1 : geo.detail.y >= Math.max(geo.stage.b, geo.crew.b, geo.status.b) - 1), JSON.stringify(geo));
      if (width >= 1100) {
        check(`${tag}: crew left | scene centre | status right on one row, full width with a 24px gutter`, geo.crew.x < geo.stage.x && geo.stage.x < geo.status.x && geo.crew.y === geo.stage.y && geo.stage.y === geo.status.y &&
          geo.row.x === 24 && Math.abs(geo.vw - geo.row.r - 24) <= 1, JSON.stringify(geo));
        check(`${tag}: the scene takes the width the side panels leave`, Math.abs((geo.status.x - geo.crew.r) - geo.stage.w) <= 40, JSON.stringify(geo));
        if (width >= 1545) check(`${tag}: side panels are fixed at 340px`, geo.crew.w === 340 && geo.status.w === 340, JSON.stringify(geo));
      } else if (width >= 700) {
        check(`${tag}: scene on top, status and crew side by side below it`, geo.stage.b <= geo.status.y + 1 && geo.status.y === geo.crew.y && geo.status.x < geo.crew.x, JSON.stringify(geo));
      } else {
        check(`${tag}: phone order is scene, status cards, crew, then the detail`, geo.stage.b <= geo.status.y + 1 && geo.status.b <= geo.crew.y + 1 && geo.crew.b <= geo.detail.y + 1, JSON.stringify(geo));
      }
      const wantRoot = Math.min(18, Math.max(14, 0.0085 * width + 6));
      check(`${tag}: base type scales with the viewport (root ${geo.root}px, want about ${wantRoot.toFixed(1)}px)`, Math.abs(geo.root - wantRoot) < 0.6);
      const small = await page.evaluate(() => {
        const out = [];
        document.querySelectorAll('#stallHead *, #crewPanel *, #statusPanel *, #stallDetailWrap *').forEach((e) => {
          if (e.offsetParent === null || !Array.from(e.childNodes).some((x) => x.nodeType === 3 && x.textContent.trim())) return;
          out.push(parseFloat(getComputedStyle(e).fontSize));
        });
        return Math.min.apply(null, out);
      });
      if (width >= 1100) check(`${tag}: no panel text under ${width >= 1900 ? 14 : 12}px (smallest ${small}px)`, small >= (width >= 1900 ? 14 : 12), String(small));
      check(`${tag}: the scene is not taller than the screen`, await page.evaluate(() => document.getElementById('stage').getBoundingClientRect().height <= window.innerHeight), JSON.stringify(geo.stage));

      // the default detail: tiles and chart; panels
      const home = await page.evaluate(() => ({ title: document.getElementById('sdTitle').textContent, back: document.getElementById('sdBack').hidden,
        tiles: document.querySelectorAll('#stallDetail .lsec-mk-desk .kpi').length, chart: document.querySelectorAll('#stallDetail .mk-bar').length, details: document.querySelectorAll('#stallDetail details').length }));
      check(`${tag}: default detail is the Paper Desk tiles and the 30-day chart, nothing expanded`, home.title === 'Paper Desk' && home.back && home.tiles === 5 && home.chart === 30 && home.details === 0, JSON.stringify(home));
      const side = await stallText(page);
      check(`${tag}: crew cards, portfolio, stocks placeholder, today and notifications are all there`,
        ['Crew', 'paper_trader', 'Trader', 'Scout', 'Crypto portfolio', 'not connected yet', 'Today', 'Notifications', '1 stale open trade', 'sentiment failing', '4 on shift · 1 overdue · 1 failing · 1 stale trade'].every((x) => side.includes(x)), side.slice(0, 160));
      check(`${tag}: header line says fresh, paper and read-only`, /snapshot fresh/.test(side) && /paper · read-only/.test(side) && (await page.evaluate(() => document.querySelector('#stallHead .mk-fresh').textContent)) === 'FRESH');
      check(`${tag}: hostile text is text, no script ran`, (await page.evaluate(() => { document.querySelector('#hitStale').dispatchEvent(new MouseEvent('click', { bubbles: true })); return document.getElementById('stallDetail').innerText; })).includes('<script>') &&
        !(await page.evaluate(() => window.__xss)) && (await page.locator('#stallDetailWrap script, #stallDetailWrap img, #crewPanel script, #statusPanel script').count()) === 0);
      await page.evaluate(() => document.getElementById('sdBack').click());

      // selecting: every prop opens its detail below the scene (no modal), expanded
      for (const id of Object.keys(PROP_VIEW)) {
        await page.evaluate((i) => document.getElementById(i).dispatchEvent(new MouseEvent('click', { bubbles: true })), id);
        const d = await page.evaluate(() => ({ title: document.getElementById('sdTitle').textContent, text: document.getElementById('stallDetail').innerText, back: !document.getElementById('sdBack').hidden,
          closed: Array.from(document.querySelectorAll('#stallDetail details.mk-det')).filter((x) => !x.open).length, modal: document.querySelectorAll('.led-overlay:not([hidden]), [aria-modal="true"]:not([hidden])').length }));
        check(`${tag}: ${id} opens "${PROP_VIEW[id][0]}" below the scene, expanded, no modal`, d.title === PROP_VIEW[id][0] && d.text.includes(PROP_VIEW[id][1]) && d.back && d.closed === 0 && d.modal === 0, JSON.stringify(d).slice(0, 220));
      }
      await page.evaluate(() => document.querySelector('#crewPanel [data-view]').click());
      check(`${tag}: a crew card opens Bot Health`, (await page.evaluate(() => document.getElementById('sdTitle').textContent)) === 'Bot Health');
      await page.evaluate(() => document.getElementById('sdBack').click());
      await page.evaluate(() => document.querySelector('#statusPanel .mk-note-card[data-view="open"]').click());
      check(`${tag}: a notification card opens the stale trades`, (await page.evaluate(() => document.getElementById('sdTitle').textContent)) === 'Open paper trades');
      await page.keyboard.press('Tab');
      await page.focus('#crewPanel .mk-crew-card'); await page.keyboard.press('Enter');
      check(`${tag}: crew cards work from the keyboard`, (await page.evaluate(() => document.getElementById('sdTitle').textContent)) === 'Bot Health');
      await page.click('#sdBack');
      check(`${tag}: Back to overview returns to the tiles and chart`, await page.evaluate(() => document.getElementById('sdTitle').textContent === 'Paper Desk' && document.getElementById('sdBack').hidden && document.querySelectorAll('#stallDetail details').length === 0));

      // contrast, Hide $, Night
      const light = await page.evaluate("(" + CONTRAST_JS + ")()");
      check(`${tag}: contrast in light >= 4.5 (worst ${light.worst.ratio} ${light.worst.cls})`, light.n > 40 && light.worst.ratio >= 4.5);
      await page.click('#tgB');
      const blurred = await page.evaluate(() => {
        const money = Array.from(document.querySelectorAll('#stallHead .amt, #crewPanel .amt, #statusPanel .amt, #stallDetailWrap .amt, #sBase .amt')).filter((e) => /\$\d/.test(e.textContent));
        return { n: money.length, blurred: money.filter((e) => getComputedStyle(e).filter.startsWith('blur')).length, svg: money.filter((e) => e.closest('svg')).length };
      });
      check(`${tag}: Hide $ blurs every dollar amount, the chalkboard, crate tags and desk book included (${blurred.blurred}/${blurred.n})`, blurred.n > 8 && blurred.blurred === blurred.n && blurred.svg >= 5, JSON.stringify(blurred));
      await page.click('#tgB');
      await page.click('#tgN');
      check(`${tag}: Night darkens the room and every panel`, await page.evaluate(() => document.getElementById('stallRoom').classList.contains('night') &&
        ['stallHead', 'crewPanel', 'statusPanel', 'stallDetailWrap'].every((id) => document.getElementById(id).classList.contains('led-night'))));
      await page.evaluate(() => document.getElementById('hitBell').dispatchEvent(new MouseEvent('click', { bubbles: true })));
      await page.evaluate(() => document.querySelectorAll('#stallDetail details').forEach((x) => { x.open = true; }));
      const dark = await page.evaluate("(" + CONTRAST_JS + ")()");
      check(`${tag}: contrast in night >= 4.5 (worst ${dark.worst.ratio} ${dark.worst.cls})`, dark.n > 40 && dark.worst.ratio >= 4.5);
      await page.click('#tgN');
      await page.click('#sdBack');

      // leaving
      await page.focus('#hitDesk');
      await page.keyboard.press('Escape');
      await atWorld(page);
      check(`${tag}: Esc leaves, focus returns to the stall on the map, panels go away`, await page.evaluate(() => document.activeElement.id === 'hitMarket' && document.getElementById('crumb').textContent === 'homestead' &&
        ['stallHead', 'crewPanel', 'statusPanel', 'stallDetailWrap', 'stallRoom'].every((id) => document.getElementById(id).hasAttribute('hidden')) && !document.getElementById('app').classList.contains('stall') && !document.getElementById('worldPanel').hidden));
      await enterStall(page);
      await page.focus('#crewPanel .mk-crew-card');
      await page.keyboard.press('Escape');
      await atWorld(page);
      check(`${tag}: Esc also works with focus in the side panels`, await page.evaluate(() => !document.getElementById('world').hasAttribute('hidden')));
      await enterStall(page);
      await page.click('#hitSMat');
      await atWorld(page);
      check(`${tag}: the door mat leaves`, await page.evaluate(() => document.activeElement.id === 'hitMarket'));
      check(`${tag}: no console or page errors`, errors.length === 0, errors.join(' | ').slice(0, 200));

      // the barn still behaves as before
      await page.evaluate(() => document.getElementById('hitBarn').dispatchEvent(new MouseEvent('click', { bubbles: true })));
      await page.waitForFunction(() => !document.getElementById('room').hasAttribute('hidden') && document.getElementById('iris').hidden);
      check(`${tag}: the barn still opens its own interior, breadcrumb and ledger panel; no stall panels`, await page.evaluate(() => document.getElementById('crumb').textContent === 'homestead / finance barn / ledger' &&
        !document.getElementById('roomPanel').hidden && document.getElementById('stallRoom').hasAttribute('hidden') && document.getElementById('stallHead').hidden && !document.getElementById('app').classList.contains('stall') &&
        document.getElementById('worldPanel').hidden && document.getElementById('stage').classList.contains('room') && !document.getElementById('stage').classList.contains('stall')));
      await page.evaluate(() => document.getElementById('tgL').click());
      await page.keyboard.press('Escape');
      check(`${tag}: in the barn Esc closes the Ledger first and stays in the barn`, await page.evaluate(() => document.getElementById('ledgerOverlay').hidden && !document.getElementById('room').hasAttribute('hidden')));
      await page.focus('#hitMat');
      await page.keyboard.press('Escape');
      await atWorld(page);
      check(`${tag}: and Esc then leaves the barn, focus back on its door`, await page.evaluate(() => document.activeElement.id === 'hitBarn' && document.getElementById('crumb').textContent === 'homestead'));
      await page.evaluate(() => document.getElementById('hitBarn').dispatchEvent(new MouseEvent('click', { bubbles: true })));
      await page.waitForFunction(() => !document.getElementById('room').hasAttribute('hidden') && document.getElementById('iris').hidden);
      await page.click('#hitMat');
      await atWorld(page);
      check(`${tag}: the barn's door mat still leaves`, true);
      await ctx.close();
    }

    {   // reduced motion: crossfade in and out, the bell does not swing
      state.mode = 'ok'; state.doc = dated(2);
      const { ctx, page } = await open(1280, 900, { reducedMotion: 'reduce' });
      await page.click('#hitMarket');
      await inStall(page);
      check('reduced motion: entering is a crossfade and the interior opens', await page.evaluate(() => document.getElementById('iris').hidden && !document.getElementById('stallRoom').hasAttribute('hidden')));
      check('reduced motion: focus lands on the door mat', await page.evaluate(() => document.activeElement.id === 'hitSMat'));
      check('reduced motion: nothing in the room is animating', await page.evaluate(() => Array.from(document.querySelectorAll('#sBase .bob, #sBase .swing, #sBase .blink')).every((e) => getComputedStyle(e).animationName === 'none')));
      await page.keyboard.press('Escape');
      await atWorld(page);
      check('reduced motion: leaving is a crossfade too', await page.evaluate(() => document.getElementById('iris').hidden && !document.getElementById('world').hasAttribute('hidden')));
      await ctx.close();
    }
    {   // animations pause with the tab, and run otherwise
      state.mode = 'ok'; state.doc = dated(2);
      const { ctx, page } = await open(1280, 900);
      await enterStall(page);
      check('animated: crew bob and the bell swing run while the tab is visible', await page.evaluate(() => Array.from(document.querySelectorAll('#sBase .bob')).every((e) => getComputedStyle(e).animationName === 'bob') &&
        Array.from(document.querySelectorAll('#sBase .swing')).every((e) => getComputedStyle(e).animationName === 'swing') && document.querySelectorAll('#sBase .swing').length === 1));
      await page.evaluate(() => { Object.defineProperty(document, 'hidden', { configurable: true, get: () => true }); document.dispatchEvent(new Event('visibilitychange')); });
      check('hidden tab: the stage is marked paused and the animations stop', await page.evaluate(() => document.getElementById('stage').classList.contains('paused') &&
        getComputedStyle(document.querySelector('#sBase .bob')).animationPlayState === 'paused'));
      await page.evaluate(() => { Object.defineProperty(document, 'hidden', { configurable: true, get: () => false }); document.dispatchEvent(new Event('visibilitychange')); });
      check('back in the tab: running again', await page.evaluate(() => getComputedStyle(document.querySelector('#sBase .bob')).animationPlayState === 'running'));
      await ctx.close();
    }
    {   // a quiet bot: green bell that does not swing
      state.mode = 'ok';
      const d = dated(2); d.endpoints.status.jobs = d.endpoints.status.jobs.slice(0, 1); d.endpoints.paper_trades_open = { trades: [] }; d.endpoints.dashboard.open_trades = [];
      state.doc = d;
      const { ctx, page } = await open(1280, 900);
      await enterStall(page);
      check('quiet bot: the bell is not red and does not swing, the notifications say all quiet', await page.evaluate(() => document.querySelectorAll('#sBase .swing').length === 0 && document.getElementById('statusPanel').innerText.includes('All quiet')));
      await ctx.close();
    }

    {   // stale snapshot
      state.mode = 'ok'; state.doc = dated(40);
      const { ctx, page } = await open(400, 800);
      await enterStall(page);
      const t = await stallText(page);
      check('stale: 40 minute old snapshot shows the STALE badge, the warning, a stale notification and a stale health view',
        /STALE · 40 min old/.test(t) && /older than 15 minutes/.test(t) && /Snapshot is stale/.test(t) && /snapshot STALE 40 min/.test(t), t.slice(0, 160));
      await page.evaluate(() => document.getElementById('hitBell').dispatchEvent(new MouseEvent('click', { bubbles: true })));
      check('stale: the health view says the snapshot itself is stale', /snapshot itself is stale/.test(await stallText(page)));
      check('stale: the badge is visible text with a non-colour cue (border and bold weight)', await page.evaluate(() => {
        const b = document.querySelector('#stallHead .mk-fresh'), cs = getComputedStyle(b);
        return b.offsetParent !== null && parseFloat(cs.borderTopWidth) >= 2 && Number(cs.fontWeight) >= 700; }));
      const light = await page.evaluate("(" + CONTRAST_JS + ")()");
      check(`stale: contrast >= 4.5 (worst ${light.worst.ratio} ${light.worst.cls})`, light.worst.ratio >= 4.5);
      await ctx.close();
    }

    {   // states: 404 -> file appears -> Refresh; bad JSON; wrong schema; 500; loading
      state.mode = '404';
      const { ctx, page } = await open(1280, 900);
      await enterStall(page);
      const empty = async () => ({ board: await sceneText(page), detail: await page.evaluate(() => document.getElementById('stallDetail').innerText),
        propsOk: await page.evaluate((ids) => ids.every((id) => document.getElementById(id).getAttribute('tabindex') === '0'), PROPS.concat(['hitSMat'])),
        side: await page.evaluate(() => document.getElementById('crewBody').children.length + document.getElementById('statusBody').children.length) });
      let e = await empty();
      check('404: the empty room still stands with a "no snapshot yet" chalkboard and every prop focusable', e.board.includes('no snapshot yet') && e.board.includes('MARKET STALL') && e.propsOk && !/\$\d/.test(e.board), e.board.slice(0, 120));
      check('404: the detail says no market snapshot yet (calm, not an error colour)', /no market snapshot yet/.test(e.detail) && await page.evaluate(() => !document.querySelector('#stallDetail .led-empty').classList.contains('err')));
      check('404: the crew and status panels are empty, the header says why', e.side === 0 && /no snapshot yet/.test(await page.evaluate(() => document.getElementById('stallLine').innerText)));
      await page.evaluate(() => document.getElementById('hitChalk').dispatchEvent(new MouseEvent('click', { bubbles: true })));
      check('404: selecting a prop still works and repeats the message', /no market snapshot yet/.test(await page.evaluate(() => document.getElementById('stallDetail').innerText)));
      state.mode = 'ok'; state.doc = dated(1);
      await page.click('#stallRefresh');
      await page.waitForFunction(() => document.querySelectorAll('#crewBody .mk-crew-card').length > 0);
      check('Refresh: picks up a snapshot that appeared after entering, and the chalkboard fills in', (await sceneText(page)).includes('$1,250.00') && !(await sceneText(page)).includes('no snapshot yet'));
      state.mode = 'raw'; state.raw = '{not json';
      await page.click('#stallRefresh');
      await page.waitForFunction(() => /unreadable/.test(document.getElementById('stallDetail').innerText));
      e = await empty();
      check('bad JSON: says unreadable in the detail and on the chalkboard; the room, Hide $ and Close-by-mat still work', e.board.includes('snapshot unreadable') && e.propsOk && e.side === 0 &&
        await page.evaluate(() => document.getElementById('tgB').offsetParent !== null && document.getElementById('hitSMat').getAttribute('tabindex') === '0'));
      state.mode = 'raw'; state.raw = JSON.stringify({ schema: 2, endpoints: {} });
      await page.click('#stallRefresh');
      await page.waitForFunction(() => /unreadable|different version/.test(document.getElementById('stallDetail').innerText));
      check('wrong schema: same unreadable message', true);
      state.mode = 'raw'; state.raw = '<html>502 Bad Gateway</html>';
      await page.click('#stallRefresh');
      await page.waitForFunction(() => /unreadable/.test(document.getElementById('stallDetail').innerText));
      check('an HTML error page served as 200 is unreadable, not a crash', true);
      state.mode = '500';
      await page.click('#stallRefresh');
      await page.waitForFunction(() => /could not load the market snapshot/.test(document.getElementById('stallDetail').innerText));
      check('500: says could not load, in the error colour, and on the chalkboard', (await sceneText(page)).includes('could not load') && await page.evaluate(() => document.querySelector('#stallDetail .led-empty').classList.contains('err')));
      state.mode = 'raw'; state.raw = JSON.stringify({ schema: 1, generated_at: new Date().toISOString(), endpoints: {} });
      await page.click('#stallRefresh');
      await page.waitForFunction(() => document.getElementById('stallLine').innerText.includes('no jobs reported'));
      const none = await stallText(page);
      check('empty endpoints: every panel says not in the snapshot, nothing throws, the chalkboard shows dashes', (none.match(/not in the snapshot/g) || []).length >= 3 && (await sceneText(page)).includes('PORTFOLIO'), none.slice(0, 120));
      await ctx.close();
    }

    {   // loading state
      const slow = { mode: 'ok', doc: dated(1), raw: '', seen: [] };
      const s2 = await serve(slow);
      const orig = s2.listeners('request')[0];
      s2.removeAllListeners('request');
      s2.on('request', (req, res) => { if (req.url.includes('market_snapshot')) setTimeout(() => orig(req, res), 4500); else orig(req, res); });
      const ctx = await browser.newContext({ viewport: { width: 400, height: 800 } });
      const page = await ctx.newPage();
      await page.goto(`http://127.0.0.1:${s2.address().port}/`, { waitUntil: 'load' });
      await page.click('#hitMarket');
      await page.waitForFunction(() => !document.getElementById('stallRoom').hasAttribute('hidden') && document.getElementById('iris').hidden);
      check('loading: the detail says so until the file arrives', /loading the snapshot/.test(await page.evaluate(() => document.getElementById('stallDetail').innerText)));
      await page.waitForFunction(() => document.querySelectorAll('#crewBody .mk-crew-card').length > 0);
      check('loading: then the room fills in', (await sceneText(page)).includes('$1,250.00'));
      await ctx.close();
      s2.close();
    }

    const bad = state.seen.filter((s) => !/^GET \/(|index\.html|ledger\.js|market\.js|stall\.js|skycalc\.js|notebook\.js|inbox\.js|blind\.js|api\/mailbox|favicon\.ico|data\/ledger\.json|data\/market_snapshot\.json|fonts\/[\w.-]+\.woff2)$/.test(s));
    check('only plain GETs of the page, its scripts, fonts, the two snapshot paths and the inbox GET /api/mailbox', bad.length === 0, bad.slice(0, 5).join(' | '));
  } finally {
    await browser.close();
    srv.close();
  }
  results.forEach((r) => console.log((r.ok ? 'PASS ' : 'FAIL ') + r.name + (r.ok || !r.detail ? '' : '  [' + r.detail + ']')));
  console.log(`browser checks: ${results.length - fails.length} pass, ${fails.length} fail`);
  return fails.length ? 1 : 0;
}

main().then((c) => process.exit(c), (e) => { console.error('ERROR', String(e).slice(0, 400)); process.exit(1); });
