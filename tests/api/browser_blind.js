// Real-browser check of the Deer blind building and the Notebook room: enter and leave it like the barn, the interior's props,
// the sun and moon card, the notebook (add, validate, edit, search, soft delete, hostile text), API down and back, Night, layout
// at 400, 1100 and 1920, and that the barn and the stall still work.   node tests/api/browser_blind.js
//
// Needs playwright-core and a Chromium-family browser (PLAYWRIGHT_CORE, CHROME_PATH) and python3 on the path, like
// tests/market/browser_market.js. Prints "SKIP: reason" and exits 0 when any is missing. The API is the REAL service code
// (api/hq_api) over an in-memory store (tests/api/dev_server.py), reached through a proxy at /api like nginx does; everything
// is synthetic, nothing is written to disk and nothing outside 127.0.0.1 is contacted.
'use strict';
const fs = require('fs');
const http = require('http');
const path = require('path');
const { spawn, spawnSync } = require('child_process');

const WEB = path.join(__dirname, '..', '..', 'web');
const MIME = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.json': 'application/json', '.woff2': 'font/woff2' };
const EVIL = '<script>alert("x")</script> O\'REILLY <img src=x onerror=alert(1)>';

function loadPlaywright() { try { return require(process.env.PLAYWRIGHT_CORE || 'playwright-core'); } catch (e) { return null; } }
function findBrowser() {
  return [process.env.CHROME_PATH, 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe', 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
    '/usr/bin/chromium', '/usr/bin/chromium-browser', '/usr/bin/google-chrome']
    .filter(Boolean).find((p) => { try { return fs.statSync(p).isFile(); } catch (e) { return false; } });
}
function findPython() {
  for (const c of [process.env.PYTHON, process.platform === 'win32' ? 'python' : 'python3', 'python3', 'python'].filter(Boolean)) {
    const r = spawnSync(c, ['--version'], { encoding: 'utf8' });
    if (r.status === 0 && /Python 3/.test(r.stdout + r.stderr)) return c;
  }
  return null;
}

function startApi(py) {
  return new Promise((ok, no) => {
    const child = spawn(py, ['-I', '-B', path.join(__dirname, 'dev_server.py'), '0'], { stdio: ['ignore', 'pipe', 'inherit'] });
    let buf = '';
    child.stdout.on('data', (d) => { buf += d; const m = /READY (\d+)/.exec(buf); if (m) ok({ child, port: Number(m[1]) }); });
    child.on('error', no);
    setTimeout(() => no(new Error('api did not start')), 8000);
  });
}

// A synthetic weather snapshot (docs/WEATHER.md) built relative to the browser's clock: observed `ageMin` minutes ago.
function weatherFixture(w) {
  const now = Date.now(), iso = (t) => new Date(t).toISOString().replace(/\.\d+Z$/, 'Z');
  const hour0 = Math.floor(now / 3600000) * 3600000 + (w.kind === 'passed' ? -48 * 3600000 : 0);
  const dirs = ['NE', 'E', 'Calm', 'SE', 'S', 'SW', 'W', 'NW', 'N', 'NE', 'E', 'SE'];
  const ageMin = w.kind === 'stale' ? 240 : w.kind === 'old' ? 190 : 12;
  const d = {
    schema: w.kind === 'wrongschema' ? 2 : 1, generated_at: iso(now - 60000), source: 'National Weather Service (api.weather.gov), nearest station: not measured at the blind itself',
    location_is_placeholder: false, station_id: 'KTST', station_name: 'Testville Municipal Airport', observed_at: iso(now - ageMin * 60000),
    temp_f: 39.2, wind_mph: 11.2, wind_gust_mph: w.kind === 'nogust' ? null : 18.0, wind_deg: 315, wind_dir: 'NW', pressure_inhg: 29.92, pressure_trend: 'falling', description: 'Mostly Cloudy',
    next_12h: dirs.map((dir, i) => ({ time: iso(hour0 + i * 3600000), temp_f: 41 - i, wind_mph: dir === 'Calm' ? 0 : 4 + i, wind_dir: dir, short: 'Cloudy' }))
  };
  if (w.kind === 'nulls') Object.assign(d, { temp_f: null, wind_mph: null, wind_gust_mph: null, wind_deg: null, wind_dir: null, pressure_inhg: null, pressure_trend: null, description: null });
  if (w.kind === 'hostile') Object.assign(d, { station_name: '<img src=x onerror=alert(1)>', description: '<script>alert(1)</script>' });
  return d;
}

// the site: static files from web/, /api and /__test proxied to the Python service, everything seen is recorded
function serve(state) {
  const srv = http.createServer((req, res) => {
    const url = decodeURIComponent(req.url.split('?')[0]);
    state.seen.push({ method: req.method, url, origin: req.headers.origin, client: req.headers['x-hq-client'], host: req.headers.host });
    if (url.startsWith('/api/') || url.startsWith('/__test/')) {
      if (state.apiDown) { res.writeHead(503, { 'content-type': 'application/json' }); return res.end('{"error":{"code":"unavailable"}}'); }
      const headers = Object.assign({}, req.headers, { 'x-real-ip': '127.0.0.1' });
      const up = http.request({ host: '127.0.0.1', port: state.apiPort, method: req.method, path: req.url, headers }, (r) => { res.writeHead(r.statusCode, r.headers); r.pipe(res); });
      up.on('error', () => { res.writeHead(502); res.end(); });
      return req.pipe(up);
    }
    if (url === '/favicon.ico') { res.writeHead(204); return res.end(); }
    if (url === '/data/weather_snapshot.json') {
      const w = state.wx || { kind: 'missing' };
      if (w.kind === 'missing') { res.writeHead(404); return res.end(); }
      if (w.kind === 'broken') { res.writeHead(200, { 'content-type': 'application/json' }); return res.end('{not json'); }
      res.writeHead(200, { 'content-type': 'application/json' });
      return res.end(JSON.stringify(weatherFixture(w)));
    }
    if (url === '/data/ledger.json' || url === '/data/market_snapshot.json') { res.writeHead(404); return res.end(); }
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

const CONTRAST_JS = `() => {
  const parse = (c) => { if (c.startsWith('color(srgb')) { const q = c.slice(11, -1).split('/')[0].trim().split(/ +/).map((x) => parseFloat(x) * 255); return { r: q[0], g: q[1], b: q[2], a: 1 }; }
    const m = c.match(/rgba?\\(([^)]+)\\)/); if (!m) return null;
    const p = m[1].split(',').map((x) => parseFloat(x)); return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 }; };
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
  const bgOf = (el) => { for (let e = el; e; e = e.parentElement) { const c = parse(getComputedStyle(e).backgroundColor);
    if (c && c.a > 0.5) return c; } return { r: 255, g: 255, b: 255, a: 1 }; };
  let worst = { ratio: 99, cls: '' }, n = 0;
  document.querySelectorAll('#skyPanel *, #bookPanel *').forEach((el) => {
    const own = Array.from(el.childNodes).some((x) => x.nodeType === 3 && x.textContent.trim());
    if (!own || el.offsetParent === null) return;
    const fg = parse(getComputedStyle(el).color), bg = bgOf(el); if (!fg) return;
    const a = lum(fg), b = lum(bg), ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    n++; if (ratio < worst.ratio) worst = { ratio: Math.round(ratio * 100) / 100, cls: el.className || el.tagName };
  });
  return { n, worst };
}`;

async function main() {
  const pw = loadPlaywright(), exe = findBrowser(), py = findPython();
  if (!pw) { console.log('SKIP: playwright-core not found (set PLAYWRIGHT_CORE)'); return 0; }
  if (!exe) { console.log('SKIP: no Chromium-family browser found (set CHROME_PATH)'); return 0; }
  if (!py) { console.log('SKIP: python3 not found (set PYTHON)'); return 0; }
  const api = await startApi(py);
  const state = { seen: [], apiPort: api.port, apiDown: false };
  const srv = await serve(state);
  const base = `http://127.0.0.1:${srv.address().port}/`;
  const browser = await pw.chromium.launch({ executablePath: exe, args: ['--no-sandbox', '--disable-gpu'] });
  const results = [], fails = [];
  const check = (name, ok, detail) => { results.push({ name, ok: !!ok, detail }); if (!ok) fails.push(name); };
  const reset = () => fetch(base + '__test/reset').catch(() => {});

  async function open(width, height, opts) {
    const ctx = await browser.newContext(Object.assign({ viewport: { width, height } }, opts || {}));
    const page = await ctx.newPage();
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    page.on('console', (m) => { if (m.type() === 'error' && !/404|50\d|Failed to load resource/.test(m.text())) errors.push(m.text()); });
    await page.goto(base, { waitUntil: 'load' });
    return { ctx, page, errors };
  }
  const click = (page, id) => page.evaluate((i) => document.getElementById(i).dispatchEvent(new MouseEvent('click', { bubbles: true })), id);
  const inBlind = (page) => page.waitForFunction(() => !document.getElementById('blindRoom').hasAttribute('hidden') && document.getElementById('iris').hidden);
  const atWorld = (page) => page.waitForFunction(() => !document.getElementById('world').hasAttribute('hidden') && document.getElementById('iris').hidden);
  const enterBlind = async (page) => { await click(page, 'hitBlind'); await inBlind(page); };
  const nbReady = (page) => page.waitForFunction(() => { const b = document.getElementById('bookBody'); return b.querySelector('.nb-state, .nb-list, .nb-form') && !/loading the notebook/.test(b.innerText); });
  const text = (page, sel) => page.evaluate((s) => document.querySelector(s).innerText, sel);

  try {
    for (const [width, height] of [[400, 800], [1100, 800], [1920, 1080]]) {
      await reset();
      state.apiDown = false;
      state.wx = { kind: 'fresh' };
      const seenFrom = state.seen.length;
      const { ctx, page, errors } = await open(width, height);
      const tag = `${width}px`;
      await page.evaluate(() => fetch('/__test/recover'));
      check(`${tag}: the Deer blind is a door on the map, focusable, and nothing of it is showing yet`, await page.evaluate(() => {
        const d = document.getElementById('hitBlind');
        return d.getAttribute('tabindex') === '0' && d.getAttribute('role') === 'button' && /Deer blind/.test(d.getAttribute('aria-label')) &&
          ['skyPanel', 'bookPanel'].every((id) => document.getElementById(id).hidden) && document.getElementById('blindRoom').hasAttribute('hidden');
      }));
      check(`${tag}: the map labels it as live, no longer "planned"`, await page.evaluate(() => /Deer blind/.test(document.getElementById('legend').innerText) && !/Deer blind\s*phase 3/.test(document.getElementById('legend').innerText.replace(/\n/g, ' ')) &&
        !document.getElementById('wLab').textContent.includes('planned \u00b7 phase 3Deer')));
      await enterBlind(page);
      check(`${tag}: entering is the iris transition into the blind; breadcrumb says so; no overlay`, await page.evaluate(() => document.getElementById('crumb').textContent === 'homestead / deer blind' &&
        document.getElementById('app').classList.contains('blind') && document.getElementById('world').hasAttribute('hidden') && document.getElementById('stallRoom').hasAttribute('hidden') && document.getElementById('room').hasAttribute('hidden') &&
        document.querySelectorAll('.led-overlay:not([hidden])').length === 0 && !document.getElementById('skyPanel').hidden && !document.getElementById('bookPanel').hidden &&
        ['stallHead', 'crewPanel', 'statusPanel', 'stallDetailWrap', 'roomPanel'].every((id) => document.getElementById(id).hidden)));
      const props = await page.evaluate(() => ['hitWindow', 'hitBook', 'hitBMat'].map((id) => {
        const e = document.getElementById(id), r = e.getBoundingClientRect(), s = document.getElementById('stage').getBoundingClientRect();
        return { id, ok: e.getAttribute('tabindex') === '0' && e.getAttribute('role') === 'button' && (e.getAttribute('aria-label') || '').length > 3 && r.width > 4 && r.height > 4 &&
          r.left >= s.left - 1 && r.right <= s.right + 1 && r.top >= s.top - 1 && r.bottom <= s.bottom + 1 };
      }));
      check(`${tag}: window, notebook ledge and door mat are in the scene, focusable and labelled`, props.every((p) => p.ok), JSON.stringify(props));
      check(`${tag}: each takes keyboard focus`, await page.evaluate(() => ['hitWindow', 'hitBook', 'hitBMat'].every((id) => { const e = document.getElementById(id); e.focus(); return document.activeElement === e; })));
      const room = await page.evaluate(() => Array.from(document.querySelectorAll('#bBase text')).map((t) => t.textContent).join('|'));
      check(`${tag}: the window shows sunrise, sunset and the moon, computed locally`, /rise \d\d:\d\d\s+set \d\d:\d\d/.test(room) && /(New moon|Waxing crescent|Waxing gibbous|First quarter|Full moon|Waning gibbous|Last quarter|Waning crescent) \d+%/.test(room), room);

      // the sun and moon card
      const sky = await text(page, '#skyPanel');
      check(`${tag}: the card has sunrise, sunset, daylight, moon and how much is lit`, /SUNRISE\s+\d\d:\d\d/.test(sky) && /SUNSET\s+\d\d:\d\d/.test(sky) && /DAYLIGHT\s+\d+ h \d\d min/.test(sky) && /MOON/.test(sky) && /LIT\s+\d+%/.test(sky), sky.slice(0, 160));
      check(`${tag}: it says the coordinates are a placeholder and that no service is called`, /PLACEHOLDER/.test(sky) && /no weather or almanac service is called/.test(sky));
      const link = await page.evaluate(() => { const a = document.querySelector('#skyPanel a'); return { href: a.getAttribute('href'), rel: a.getAttribute('rel'), target: a.getAttribute('target'), n: document.querySelectorAll('#skyPanel a').length }; });
      check(`${tag}: one link to the Michigan DNR hunting page, opened safely`, link.href === 'https://www.michigan.gov/dnr/things-to-do/hunting' && /noopener/.test(link.rel) && link.target === '_blank' && link.n === 1, JSON.stringify(link));
      const pageText = await page.evaluate(() => document.body.innerText);
      check(`${tag}: it never states season dates or rules (it points to the DNR)`, /not kept here/.test(sky) && !/season\s+(opens|starts|begins|runs|dates?\s*:)/i.test(pageText) && !/bag limit\s*[:\d]/i.test(pageText) && !/(archery|firearm|rifle|muzzleloader)\s+season/i.test(pageText));

      // the weather readout, from the snapshot file
      await page.waitForFunction(() => /Station:/.test(document.getElementById('skyPanel').innerText));
      const wxp = await text(page, '#skyPanel');
      check(`${tag}: weather readout has temperature, wind arrow and mph, gusts, pressure with its trend`, /TEMP\s+39°F/.test(wxp) && /WIND \(FROM\)\s+↘ NW 11 mph/.test(wxp) && /GUSTS\s+18 mph/.test(wxp) && /PRESSURE\s+29\.92 inHg ↓ falling/.test(wxp), wxp.slice(wxp.indexOf('WEATHER'), wxp.indexOf('WEATHER') + 240));
      check(`${tag}: it names the station, says how old the reading is, and that it is not the blind itself`, /Station: Testville Municipal Airport \(KTST\) · observed 1[0-9] min ago\./.test(wxp) && /nearest National Weather Service station, not from the blind itself/.test(wxp), wxp.slice(-500));
      check(`${tag}: a fresh reading carries no STALE badge or warning`, !/STALE/.test(wxp));
      const strip = await page.evaluate(() => Array.from(document.querySelectorAll('#skyPanel .wx-hr')).map((li) => li.innerText.replace(/\n/g, ' ')));
      check(`${tag}: the next 12 hours is a strip of 12 cells (hour, temperature, wind arrow and mph; Calm said as Calm)`, strip.length === 12 && /^\d+ [AP]M 41°F ↙ NE 4 mph$/.test(strip[0]) && /Calm/.test(strip[2]) && strip.every((c) => /°F/.test(c)), JSON.stringify(strip.slice(0, 3)));
      check(`${tag}: the window plate shows the weather too`, /39°F\s+NW 11 mph/.test(await page.evaluate(() => Array.from(document.querySelectorAll('#bBase text')).map((t) => t.textContent).join('|'))));
      check(`${tag}: the snapshot is fetched with GET from the one exact path, nothing else outside /api`, state.seen.slice(seenFrom).filter((r) => r.url === '/data/weather_snapshot.json').every((r) => r.method === 'GET') &&
        state.seen.slice(seenFrom).filter((r) => r.url === '/data/weather_snapshot.json').length >= 1 && state.seen.slice(seenFrom).every((r) => /^\/(api\/|__test\/|data\/(weather_snapshot|ledger|market_snapshot)\.json|favicon|index|fonts\/|[a-z-]+\.(js|html)|$)/.test(r.url)), JSON.stringify(Array.from(new Set(state.seen.slice(seenFrom).map((r) => r.url)))));

      // the notebook
      await nbReady(page);
      check(`${tag}: the notebook room loads its form from the schema and starts empty`, /Sit log/.test(await text(page, '#bookPanel')) && /no entries yet/.test(await text(page, '#bookBody')));
      await page.click('#bookBody .nb-add');
      const form = await page.evaluate(() => Array.from(document.querySelectorAll('#bookBody .nb-form [data-path]')).map((c) => c.getAttribute('data-path')));
      check(`${tag}: the form is generated from the schema (every field of the sits collection)`, ['date', 'start_time', 'end_time', 'stand', 'wind_dir', 'wind_mph', 'temp_f', 'shot_taken', 'harvest_notes', 'notes'].every((f) => form.includes(f)), form.join(','));
      check(`${tag}: select options come from the config and the form focus starts in the first field`, await page.evaluate(() => Array.from(document.querySelectorAll('[data-path="stand"] option')).map((o) => o.textContent).join('|').includes('Ridge stand') && document.activeElement === document.querySelector('[data-path="date"]')));
      check(`${tag}: the new-entry form has a "Fill from current conditions" button next to the wind fields`, await page.evaluate(() => { const b = document.querySelector('#bookBody .nb-tool'); return !!b && /Fill from current conditions/.test(b.textContent) && b.nextElementSibling && b.nextElementSibling.getAttribute('role') === 'status' &&
        b.closest('.nb-tools').nextElementSibling.contains(document.querySelector('[data-path="wind_dir"]')); }));
      const postsBefore = state.seen.filter((r) => r.method !== 'GET' && r.url.startsWith('/api/')).length;
      await page.click('#bookBody .nb-tool');
      const filled = await page.evaluate(() => ({ dir: document.querySelector('[data-path="wind_dir"]').value, mph: document.querySelector('[data-path="wind_mph"]').value, temp: document.querySelector('[data-path="temp_f"]').value,
        msg: document.querySelector('.nb-toolmsg').textContent, gust: !!document.querySelector('[data-path="gust"]'), date: document.querySelector('[data-path="date"]').value }));
      check(`${tag}: Fill sets wind direction, wind mph and temperature from the snapshot (whole numbers) and nothing else`, filled.dir === 'NW' && filled.mph === '11' && filled.temp === '39' && filled.date === '', JSON.stringify(filled));
      check(`${tag}: it says where the numbers came from, that they are the station's, and that nothing is saved until Save`, /KTST/.test(filled.msg) && /not the blind/.test(filled.msg) && /Nothing is saved until you press Save/.test(filled.msg), filled.msg);
      await page.fill('[data-path="wind_mph"]', '14');
      check(`${tag}: the filled values stay editable, and nothing was sent to the API by filling`, (await page.inputValue('[data-path="wind_mph"]')) === '14' && state.seen.filter((r) => r.method !== 'GET' && r.url.startsWith('/api/')).length === postsBefore);
      await page.fill('[data-path="wind_mph"]', '');
      await page.selectOption('[data-path="wind_dir"]', '');
      await page.fill('[data-path="temp_f"]', '');
      await page.click('#bookBody .nb-save');
      await page.waitForFunction(() => document.querySelector('#bookBody [data-err="date"]').textContent !== '');
      const errs = await page.evaluate(() => ({ date: document.querySelector('[data-err="date"]').textContent, stand: document.querySelector('[data-err="stand"]').textContent, invalid: document.querySelector('[data-path="date"]').getAttribute('aria-invalid') }));
      check(`${tag}: saving an empty form shows the required fields next to them, nothing is saved`, errs.date === 'required' && errs.stand === 'required' && errs.invalid === 'true' && await page.evaluate(() => !!document.querySelector('.nb-form')), JSON.stringify(errs));
      await page.fill('[data-path="date"]', '2030-11-03');
      await page.selectOption('[data-path="stand"]', 'Ridge stand');
      await page.fill('[data-path="start_time"]', '25:99');
      await page.click('#bookBody .nb-save');
      const badT = await page.evaluate(() => ({ err: document.querySelector('[data-err="start_time"]').textContent, inv: document.querySelector('[data-path="start_time"]').getAttribute('aria-invalid'), form: !!document.querySelector('.nb-form') }));
      check(`${tag}: an impossible time says what is wanted ("use 24-hour time, like 06:00") and is not sent`, badT.err === 'use 24-hour time, like 06:00' && badT.inv === 'true' && badT.form, JSON.stringify(badT));
      check(`${tag}: the date's old "required" complaint was cleared when it was filled in (no stale red border)`, await page.evaluate(() => !document.querySelector('[data-path="date"]').hasAttribute('aria-invalid') && document.querySelector('[data-err="date"]').textContent === ''));
      // forgiving time entry: type, leave the field, read the normalised value
      for (const [typed, want] of [['6:00', '06:00'], ['6', '06:00'], ['600', '06:00'], ['0600', '06:00'], ['6am', '06:00'], ['6:30pm', '18:30'], ['18:05', '18:05'], ['12am', '00:00']]) {
        await page.fill('[data-path="end_time"]', typed);
        await page.press('[data-path="end_time"]', 'Tab');
        const got = await page.evaluate(() => { const c = document.querySelector('[data-path="end_time"]'); return { v: c.value, inv: c.hasAttribute('aria-invalid'), e: document.querySelector('[data-err="end_time"]').textContent }; });
        check(`${tag}: End "${typed}" becomes ${want} on blur, no error, no red border`, got.v === want && !got.inv && got.e === '', JSON.stringify(got));
      }
      await page.fill('[data-path="end_time"]', 'soon');
      await page.press('[data-path="end_time"]', 'Tab');
      check(`${tag}: End "soon" is flagged on blur with the hint`, await page.evaluate(() => document.querySelector('[data-err="end_time"]').textContent === 'use 24-hour time, like 06:00' && document.querySelector('[data-path="end_time"]').getAttribute('aria-invalid') === 'true'));
      await page.fill('[data-path="end_time"]', '10:00');
      check(`${tag}: correcting End to a valid 10:00 clears the red border and the message at once`, await page.evaluate(() => !document.querySelector('[data-path="end_time"]').hasAttribute('aria-invalid') && document.querySelector('[data-err="end_time"]').textContent === ''));
      await page.fill('[data-path="end_time"]', '');
      await page.press('[data-path="end_time"]', 'Tab');
      check(`${tag}: an empty time is fine`, await page.evaluate(() => !document.querySelector('[data-path="end_time"]').hasAttribute('aria-invalid')));
      await page.fill('[data-path="end_time"]', '9:40am');                      // left un-blurred: Save itself normalises
      await page.fill('[data-path="start_time"]', '06:10');
      await page.selectOption('[data-path="wind_dir"]', 'NW');
      await page.fill('[data-path="wind_mph"]', '8');
      await page.click('#bookBody .nb-addrow');
      await page.fill('[data-path="sightings[0].species"]', 'doe');
      await page.fill('[data-path="sightings[0].count"]', '2');
      await page.fill('[data-path="notes"]', 'frosty morning by the creek');
      await page.click('#bookBody .nb-save');
      await page.waitForFunction(() => document.querySelectorAll('#bookBody .nb-rec').length === 1);
      const rec = await text(page, '#bookBody .nb-rec');
      check(`${tag}: a saved entry appears in the list with its stand, wind, sightings and notes`, /2030-11-03/.test(rec) && /Ridge stand/.test(rec) && /Wind \(mph\) 8/.test(rec) && /doe/.test(rec) && /frosty morning by the creek/.test(rec) && /06:10/.test(rec) && /09:40/.test(rec), rec);
      check(`${tag}: the form is gone and the page says "Entry added."`, await page.evaluate(() => !document.querySelector('.nb-form') && /Entry added/.test(document.querySelector('.nb-notice').textContent)));

      // edit, search, hostile text
      await page.click('#bookBody .nb-rec [aria-label^="Edit entry"]');
      check(`${tag}: edit opens the form filled with the entry`, await page.evaluate(() => document.querySelector('[data-path="date"]').value === '2030-11-03' && document.querySelector('[data-path="stand"]').value === 'Ridge stand' && document.querySelector('[data-path="sightings[0].species"]').value === 'doe'));
      check(`${tag}: editing an old entry offers no "Fill from current conditions" (it would overwrite the past)`, await page.evaluate(() => !document.querySelector('#bookBody .nb-tool')));
      await page.fill('[data-path="notes"]', 'quiet, wind swung to the west');
      await page.click('#bookBody .nb-save');
      await page.waitForFunction(() => /wind swung/.test((document.querySelector('#bookBody .nb-rec') || { innerText: '' }).innerText));
      check(`${tag}: saving an edit updates the entry in place (still one entry)`, (await page.evaluate(() => document.querySelectorAll('#bookBody .nb-rec').length)) === 1);
      await page.click('#bookBody .nb-add');
      await page.fill('[data-path="date"]', '2030-11-05');
      await page.selectOption('[data-path="stand"]', 'Creek crossing');
      await page.fill('[data-path="notes"]', EVIL);
      await page.click('#bookBody .nb-addrow');
      await page.fill('[data-path="sightings[0].species"]', EVIL);
      await page.click('#bookBody .nb-save');
      await page.waitForFunction(() => document.querySelectorAll('#bookBody .nb-rec').length === 2);
      check(`${tag}: hostile text is drawn as text, no script or image element is made`, (await text(page, '#bookBody')).includes('<script>alert("x")</script>') &&
        (await page.locator('#bookBody script, #bookBody img, #skyPanel script').count()) === 0);
      await page.fill('#bookBody .nb-search', 'creek');
      await page.waitForFunction(() => /matching/.test(document.querySelector('#bookBody').innerText) || /no entries match/.test(document.querySelector('#bookBody').innerText));
      await page.waitForTimeout(150);
      const found = await page.evaluate(() => Array.from(document.querySelectorAll('#bookBody .nb-rec .nb-rec-title')).map((e) => e.textContent));
      check(`${tag}: search finds the entry that mentions the creek and hides the other`, JSON.stringify(found) === '["2030-11-05"]', JSON.stringify(found));
      await page.fill('#bookBody .nb-search', 'zzzznothing');
      await page.waitForFunction(() => /no entries match "zzzznothing"/.test(document.querySelector('#bookBody').innerText));
      check(`${tag}: no match says so`, true);
      await page.fill('#bookBody .nb-search', '');
      await page.waitForFunction(() => document.querySelectorAll('#bookBody .nb-rec').length === 2);

      // soft delete with confirm
      await page.click('#bookBody .nb-rec:first-child [aria-label^="Delete entry"]');
      check(`${tag}: delete asks first and says it hides, not erases`, /Delete this entry\? It is hidden, not erased\./.test(await text(page, '#bookBody .nb-rec:first-child')));
      await page.click('#bookBody .nb-rec:first-child >> text=Keep');
      check(`${tag}: Keep cancels (both entries still there)`, (await page.evaluate(() => document.querySelectorAll('#bookBody .nb-rec').length)) === 2);
      await page.click('#bookBody .nb-rec:first-child [aria-label^="Delete entry"]');
      await page.click('#bookBody .nb-rec:first-child [aria-label^="Confirm delete"]');
      await page.waitForFunction(() => document.querySelectorAll('#bookBody .nb-rec').length === 1);
      const gone = await page.evaluate(() => fetch('/api/notebook/sits?limit=100').then((r) => r.json()).then((j) => j.total));
      check(`${tag}: a deleted entry leaves the list and the API list (soft delete)`, gone === 1);

      // layout
      const geo = await page.evaluate(() => {
        const r = (sel) => { const e = document.querySelector(sel).getBoundingClientRect(); return { x: Math.round(e.left), y: Math.round(e.top), w: Math.round(e.width), b: Math.round(e.bottom), r: Math.round(e.right) }; };
        return { stage: r('#stage'), sky: r('#skyPanel'), book: r('#bookPanel'), vw: window.innerWidth, root: parseFloat(getComputedStyle(document.documentElement).fontSize),
          over: document.documentElement.scrollWidth - document.documentElement.clientWidth, h: document.getElementById('stage').getBoundingClientRect().height };
      });
      check(`${tag}: no horizontal overflow, scene no taller than the screen`, geo.over <= 0 && geo.h <= height, JSON.stringify(geo));
      if (width >= 1100) check(`${tag}: scene left, sun and moon right, the notebook under the scene (full width with a 24px gutter)`, geo.stage.x === 24 && geo.sky.x > geo.stage.r && geo.sky.r >= geo.vw - 25 && geo.book.y >= geo.stage.b - 1 && geo.book.x === geo.stage.x, JSON.stringify(geo));
      else check(`${tag}: phone order is scene, sun and moon, then the notebook`, geo.sky.y >= geo.stage.b - 1 && geo.book.y >= geo.sky.b - 1, JSON.stringify(geo));
      const wantRoot = Math.min(18, Math.max(14, 0.0085 * width + 6));
      check(`${tag}: base type scales with the viewport (root ${geo.root}px)`, Math.abs(geo.root - wantRoot) < 0.6);
      const small = await page.evaluate(() => { const o = []; document.querySelectorAll('#skyPanel *, #bookPanel *').forEach((e) => { if (e.offsetParent === null || !Array.from(e.childNodes).some((x) => x.nodeType === 3 && x.textContent.trim())) return; o.push(parseFloat(getComputedStyle(e).fontSize)); }); return Math.min.apply(null, o); });
      if (width >= 1100) check(`${tag}: no panel text under 12px (smallest ${small}px)`, small >= 12);

      // contrast, Night
      const light = await page.evaluate("(" + CONTRAST_JS + ")()");
      check(`${tag}: contrast in light >= 4.5 (worst ${light.worst.ratio} ${light.worst.cls})`, light.n > 20 && light.worst.ratio >= 4.5);
      await page.click('#tgN');
      check(`${tag}: Night darkens the room and both panels`, await page.evaluate(() => document.getElementById('blindRoom').classList.contains('night') && ['skyPanel', 'bookPanel'].every((id) => document.getElementById(id).classList.contains('led-night'))));
      const dark = await page.evaluate("(" + CONTRAST_JS + ")()");
      check(`${tag}: contrast in night >= 4.5 (worst ${dark.worst.ratio} ${dark.worst.cls})`, dark.n > 20 && dark.worst.ratio >= 4.5);
      await page.click('#tgN');
      await page.click('#tgB');
      check(`${tag}: Hide $ is harmless here (no money in this room)`, await page.evaluate(() => !!document.querySelector('#bookBody .nb-rec')));
      await page.click('#tgB');

      // leaving
      await click(page, 'hitWindow');
      await page.focus('#bookBody .nb-search');
      await page.keyboard.press('Escape');
      await atWorld(page);
      check(`${tag}: Esc from inside the notebook walks back out; focus returns to the blind's door; panels go away`, await page.evaluate(() => document.activeElement.id === 'hitBlind' && document.getElementById('crumb').textContent === 'homestead' &&
        ['skyPanel', 'bookPanel'].every((id) => document.getElementById(id).hidden) && !document.getElementById('app').classList.contains('blind') && document.getElementById('blindRoom').hasAttribute('hidden')));
      await enterBlind(page);
      check(`${tag}: coming back, the notebook is still there (refreshed from the API)`, await (async () => { await nbReady(page); return (await page.evaluate(() => document.querySelectorAll('#bookBody .nb-rec').length)) === 1; })());
      await page.click('#hitBMat');
      await atWorld(page);
      check(`${tag}: the door mat leaves too`, await page.evaluate(() => document.activeElement.id === 'hitBlind'));
      check(`${tag}: no console or page errors`, errors.length === 0, errors.join(' | ').slice(0, 200));
      if (width === 1100) {   // the other states of the snapshot, each in a fresh page
        const variants = [
          ['stale', (t) => /STALE/.test(t.panel) && /over 3 hours old/.test(t.panel) && /observed 4 h 0 min ago/.test(t.panel) && /STALE/.test(t.plate) && /Not filled: the weather reading is STALE/.test(t.fill) && t.mph === '' && t.dir === ''],
          ['old', (t) => /STALE/.test(t.panel) && /observed 3 h 1\d min ago/.test(t.panel) && /Not filled/.test(t.fill)],
          ['missing', (t) => /No weather snapshot yet/.test(t.panel) && /docs\/WEATHER\.md/.test(t.panel) && /no weather data/.test(t.plate) && /No weather snapshot yet/.test(t.fill) && t.mph === '' && /SUNRISE\s+\d\d:\d\d/.test(t.panel)],
          ['broken', (t) => /unreadable or from a different version/.test(t.panel) && /no weather data/.test(t.plate) && /unreadable/.test(t.fill)],
          ['wrongschema', (t) => /unreadable or from a different version/.test(t.panel) && /unreadable/.test(t.fill)],
          ['nulls', (t) => /TEMP\s+—/.test(t.panel) && /WIND \(FROM\)\s+—/.test(t.panel) && /PRESSURE\s+—/.test(t.panel) && /Not filled: the snapshot has no temperature or wind/.test(t.fill) && t.mph === ''],
          ['nogust', (t) => /GUSTS\s+—/.test(t.panel) && /TEMP\s+39/.test(t.panel) && /Filled/.test(t.fill) && t.mph === '11'],
          ['passed', (t) => /The forecast hours in this snapshot have passed/.test(t.panel) && /TEMP\s+39/.test(t.panel)],
          ['hostile', (t) => t.panel.includes('<img src=x onerror=alert(1)>') && t.panel.includes('<script>alert(1)</script>') && t.injected === 0]
        ];
        for (const [kind, ok] of variants) {
          state.wx = { kind };
          const v = await open(width, height);
          await enterBlind(v.page);
          await v.page.waitForFunction(() => !/Loading weather/.test(document.getElementById('skyPanel').innerText) && document.querySelector('#skyPanel .lsec-mk-wx'));
          await nbReady(v.page);
          const t = { panel: await text(v.page, '#skyPanel'), plate: await v.page.evaluate(() => Array.from(document.querySelectorAll('#bBase text')).map((x) => x.textContent).join('|')) };
          await v.page.click('#bookBody .nb-add');
          await v.page.click('#bookBody .nb-tool');
          Object.assign(t, await v.page.evaluate(() => ({ fill: document.querySelector('.nb-toolmsg').textContent, mph: document.querySelector('[data-path="wind_mph"]').value, dir: document.querySelector('[data-path="wind_dir"]').value,
            injected: document.querySelectorAll('#skyPanel img, #skyPanel script, #bookPanel img').length })));
          check(`${tag}: weather snapshot "${kind}" is handled`, ok(t), JSON.stringify(t).slice(0, 400));
          if (kind === 'stale') {
            check(`${tag}: a STALE reading shows the badge next to the heading and nothing numeric is hidden`, await v.page.evaluate(() => !!document.querySelector('#skyPanel .lsec-mk-wx .lsec-head .chip.mk-stale') && /TEMP\s+39/.test(document.getElementById('skyPanel').innerText)));
          }
          check(`${tag}: weather "${kind}": the rest of the blind still works (sun card, notebook form, no page errors)`, /SUNRISE/.test(t.panel) && v.errors.length === 0, v.errors.join('|'));
          await v.ctx.close();
        }
        state.wx = { kind: 'fresh' };
      }
      await ctx.close();
    }

    {   // the API database goes away and comes back; then the API itself is unreachable
      await reset();
      state.apiDown = false;
      const { ctx, page } = await open(1280, 900);
      await enterBlind(page);
      await nbReady(page);
      await page.evaluate(() => fetch('/__test/outage'));
      await page.fill('#bookBody .nb-search', 'x');
      await page.waitForFunction(() => /database is not available/.test(document.querySelector('#bookBody').innerText));
      check('API database down: the room says so, with a Try again button, and the scene and sky still work', await page.evaluate(() => !!document.querySelector('#bookBody .nb-error button') && !document.getElementById('blindRoom').hasAttribute('hidden') && /SUNRISE/.test(document.getElementById('skyPanel').innerText)));
      await page.evaluate(() => fetch('/__test/recover'));
      await page.click('#bookBody .nb-error button');
      await page.waitForFunction(() => !!document.querySelector('#bookBody .nb-rec, #bookBody .nb-state:not(.nb-error)') && !document.querySelector('#bookBody .nb-error'));
      check('and Try again brings the notebook back', true);
      await page.click('#hitBMat');
      await atWorld(page);
      state.apiDown = true;                                                    // nginx answers 503 for /api/ when the container is down
      await enterBlind(page);
      await page.waitForFunction(() => document.querySelector('#bookBody .nb-error'));
      check('API unreachable: the notebook says so; the sun and moon card still shows (placeholder coordinates); leaving works', await page.evaluate(() => /not available|not reachable/.test(document.querySelector('#bookBody').innerText) &&
        /SUNRISE\s+\d\d:\d\d/.test(document.getElementById('skyPanel').innerText) && /PLACEHOLDER/.test(document.getElementById('skyPanel').innerText)));
      check('API unreachable: the add button and search are off, nothing throws', await page.evaluate(() => document.querySelector('.nb-add').disabled && document.querySelector('.nb-search').disabled));
      await page.keyboard.press('Escape');
      await page.focus('#hitBMat');
      await page.keyboard.press('Escape');
      await atWorld(page);
      // nothing else on the site breaks: the barn and the stall still open
      await click(page, 'hitBarn');
      await page.waitForFunction(() => !document.getElementById('room').hasAttribute('hidden') && document.getElementById('iris').hidden);
      check('with the API down the Finance barn still opens', await page.evaluate(() => document.getElementById('crumb').textContent === 'homestead / finance barn / ledger'));
      await page.click('#hitMat');
      await atWorld(page);
      await click(page, 'hitMarket');
      await page.waitForFunction(() => !document.getElementById('stallRoom').hasAttribute('hidden') && document.getElementById('iris').hidden);
      check('and the Market stall still opens', await page.evaluate(() => document.getElementById('crumb').textContent === 'homestead / market stall'));
      await ctx.close();
      state.apiDown = false;
    }

    {   // reduced motion
      await reset();
      const { ctx, page } = await open(1280, 900, { reducedMotion: 'reduce' });
      await click(page, 'hitBlind');
      await inBlind(page);
      check('reduced motion: entering is a crossfade, focus lands on the door mat', await page.evaluate(() => document.getElementById('iris').hidden && document.activeElement.id === 'hitBMat'));
      await page.keyboard.press('Escape');
      await atWorld(page);
      check('reduced motion: leaving is a crossfade too', await page.evaluate(() => document.getElementById('iris').hidden));
      await ctx.close();
    }

    {   // what the browser sent: only the notebook's own calls, writes carry the client header and a same-origin Origin
      const api = state.seen.filter((s) => s.url.startsWith('/api/'));
      const reads = api.filter((s) => s.method === 'GET'), writes = api.filter((s) => s.method !== 'GET');
      check('the page only calls /api/collections, /api/notebook/sits, /api/homestead and the inbox /api/mailbox with GET', reads.every((s) => /^\/api\/(collections|homestead|mailbox|notebook\/sits(\/[0-9a-f-]{36})?)$/.test(s.url)), JSON.stringify(reads.map((s) => s.url).filter((u, i, a) => a.indexOf(u) === i)));
      check('every write is to /api/notebook/sits only, with X-HQ-Client: web and an Origin equal to the page', writes.length >= 6 && writes.every((s) => /^\/api\/notebook\/sits(\/[0-9a-f-]{36})?$/.test(s.url) && s.client === 'web' && s.origin === 'http://' + s.host), JSON.stringify(writes.slice(0, 2)));
      check('writes used POST, PATCH and DELETE and nothing else', new Set(writes.map((s) => s.method)).size === 3 && writes.every((s) => ['POST', 'PATCH', 'DELETE'].includes(s.method)));
      const other = state.seen.filter((s) => !/^(\/|\/index\.html|\/ledger\.js|\/market\.js|\/stall\.js|\/skycalc\.js|\/notebook\.js|\/inbox\.js|\/blind\.js|\/favicon\.ico|\/data\/ledger\.json|\/data\/market_snapshot\.json|\/data\/weather_snapshot\.json|\/fonts\/[\w.-]+\.woff2|\/api\/.*|\/__test\/.*)$/.test(s.url));
      check('nothing else was requested (no other path, and every request went to the one origin)', other.length === 0, JSON.stringify(other.slice(0, 3)));
    }
  } catch (e) {
    check('the run finished without an unexpected error', false, String(e.message).slice(0, 300));
  } finally {
    await browser.close();
    srv.close();
    api.child.kill();
  }
  results.forEach((r) => console.log((r.ok ? 'PASS ' : 'FAIL ') + r.name + (r.ok || !r.detail ? '' : '  [' + String(r.detail).slice(0, 300) + ']')));
  console.log(`browser checks: ${results.length - fails.length} pass, ${fails.length} fail`);
  return fails.length ? 1 : 0;
}

main().then((c) => process.exit(c), (e) => { console.error('ERROR', String(e).slice(0, 600)); process.exit(1); });
