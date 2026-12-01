// Real-browser check of the Farmhouse inbox: unread count on the map button, list, mark read, empty, API down, rate limit, hostile text,
// links, polling, layout.   node tests/mailbox/browser_mailbox.js
//
// Needs playwright-core and a Chromium-family browser (PLAYWRIGHT_CORE, CHROME_PATH), like tests/api/browser_blind.js. Prints
// "SKIP: reason" and exits 0 when either is missing. The API is a FAKE written here (GET /api/mailbox, POST /api/mailbox/<id>/read)
// so each case controls exactly what the server says; the real service is covered by tests/api. Synthetic data only, nothing is
// written to disk, nothing outside 127.0.0.1 is contacted.
'use strict';
const fs = require('fs');
const http = require('http');
const path = require('path');

const WEB = path.join(__dirname, '..', '..', 'web');
const MIME = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.json': 'application/json', '.woff2': 'font/woff2' };

function loadPlaywright() { try { return require(process.env.PLAYWRIGHT_CORE || 'playwright-core'); } catch (e) { return null; } }
function findBrowser() {
  return [process.env.CHROME_PATH, 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe', 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
    '/usr/bin/chromium', '/usr/bin/chromium-browser', '/usr/bin/google-chrome']
    .filter(Boolean).find((p) => { try { return fs.statSync(p).isFile(); } catch (e) { return false; } });
}

const ago = (min) => new Date(Date.now() - min * 60000).toISOString().replace(/\.\d+Z$/, 'Z');
function msg(id, severity, title, over) {
  return Object.assign({ id, ts: ago(id * 5), source: 'categorizer', severity, title, body_scrubbed: '', read_at: null, link: null }, over || {});
}

// the fake HQ API; state.mode picks what it answers: ok | down503 | reset (connection dropped) | limited
function serve(state) {
  const srv = http.createServer((req, res) => {
    const url = decodeURIComponent(req.url.split('?')[0]);
    state.seen.push({ method: req.method, url, query: req.url.split('?')[1] || '', origin: req.headers.origin, client: req.headers['x-hq-client'], host: req.headers.host });
    const json = (code, body, h) => { res.writeHead(code, Object.assign({ 'content-type': 'application/json' }, h || {})); res.end(JSON.stringify(body)); };
    if (url === '/api/mailbox' && req.method === 'GET') {
      if (state.mode === 'reset') return req.socket.destroy();
      if (state.mode === 'down503') return json(503, { error: { code: 'unavailable' } });
      if (state.mode === 'limited') return json(429, { error: { code: 'rate_limited' } }, { 'retry-after': '5' });
      if (state.mode === 'garbage') { res.writeHead(200, { 'content-type': 'text/html' }); return res.end('<html>nginx</html>'); }
      return json(200, { messages: state.messages.slice().sort((a, b) => b.id - a.id) });
    }
    const m = /^\/api\/mailbox\/(\d+)\/read$/.exec(url);
    if (m && req.method === 'POST') {
      if (state.readMode === 'limited') return json(429, { error: { code: 'rate_limited' } }, { 'retry-after': '5' });
      if (state.readMode === 'fail') return json(503, { error: { code: 'unavailable' } });
      const found = state.messages.find((x) => x.id === Number(m[1]));
      if (!found) return json(404, { error: { code: 'not_found' } });
      found.read_at = found.read_at || ago(0);
      return json(200, { message: found });
    }
    if (url.startsWith('/api/')) return json(404, { error: { code: 'not_found' } });
    if (url === '/favicon.ico') { res.writeHead(204); return res.end(); }
    if (url.startsWith('/data/')) { res.writeHead(404); return res.end(); }
    const file = path.normalize(path.join(WEB, url === '/' ? 'index.html' : url));
    if (!file.startsWith(WEB)) { res.writeHead(404); return res.end(); }
    fs.readFile(file, (err, buf) => {
      if (err) { res.writeHead(404); return res.end(); }
      res.writeHead(200, { 'content-type': MIME[path.extname(file)] || 'application/octet-stream' });
      res.end(buf);
    });
  });
  return new Promise((ok) => srv.listen(0, '127.0.0.1', () => ok(srv)));
}

async function main() {
  const pw = loadPlaywright(), exe = findBrowser();
  if (!pw) { console.log('SKIP: playwright-core not found (set PLAYWRIGHT_CORE)'); return 0; }
  if (!exe) { console.log('SKIP: no Chromium-family browser found (set CHROME_PATH)'); return 0; }
  const state = { seen: [], mode: 'ok', readMode: 'ok', messages: [] };
  const srv = await serve(state);
  const base = `http://127.0.0.1:${srv.address().port}/`;
  const browser = await pw.chromium.launch({ executablePath: exe, args: ['--no-sandbox', '--disable-gpu'] });
  const results = [], fails = [];
  const check = (name, ok, detail) => { results.push({ name, ok: !!ok, detail }); if (!ok) fails.push(name); };

  async function open(width, opts) {
    const ctx = await browser.newContext(Object.assign({ viewport: { width, height: 800 } }, opts || {}));
    const page = await ctx.newPage();
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    page.on('console', (m) => { if (m.type() === 'error' && !/404|50\d|429|Failed to load resource|ERR_/.test(m.text())) errors.push(m.text()); });
    await page.exposeFunction('__pwned', () => { errors.push('PWNED: injected script ran'); });
    await page.goto(base, { waitUntil: 'load' });
    return { ctx, page, errors };
  }
  const settled = (page) => page.waitForFunction(() => { const s = document.getElementById('inStatus'); return s && s.textContent !== 'Loading\u2026'; });
  const badge = (page) => page.evaluate(() => { const c = document.getElementById('mCnt'); return { n: c.dataset.n, text: c.textContent, shown: getComputedStyle(c).display !== 'none' }; });
  const rows = (page) => page.evaluate(() => Array.from(document.querySelectorAll('#inList li')).map((li) => ({
    cls: li.className, sev: (li.querySelector('.sevb') || {}).textContent, title: (li.querySelector('.msg-title') || {}).textContent,
    body: (li.querySelector('.msg-body') || {}).textContent || '', meta: (li.querySelector('.msg-meta') || {}).textContent, href: (li.querySelector('a') || { getAttribute() { return null; } }).getAttribute('href'),
    weight: getComputedStyle(li.querySelector('.msg-title')).fontWeight })));
  const status = (page) => page.evaluate(() => { const s = document.getElementById('inStatus'); return { text: s.textContent, shown: !s.hidden }; });
  const openPanel = async (page) => { await page.click('#tgM'); await settled(page); };

  try {
    // ---- 1. unread count, list, severity, body, relative time, source
    state.messages = [
      msg(1, 'info', 'Mailbox is live', { source: 'farmhouse', body_scrubbed: 'Test message from tools/mailbox.py.', ts: ago(125) }),
      msg(2, 'warn', 'Weather snapshot failed', { source: 'weather', link: '#blind', ts: ago(7) }),
      msg(3, 'crit', '3 transactions categorized, 1 need review', { body_scrubbed: 'line one\nline two', ts: ago(0.2) }),
      msg(4, 'info', 'Already seen', { read_at: ago(1), ts: ago(60 * 60) })
    ];
    for (const width of [400, 1100]) {
      const { ctx, page, errors } = await open(width);
      const tag = `${width}px`;
      await page.waitForFunction(() => document.getElementById('mCnt').dataset.n !== '0');
      check(`${tag}: the button counts UNREAD messages only (3 of 4)`, JSON.stringify(await badge(page)) === JSON.stringify({ n: '3', text: '3', shown: true }), JSON.stringify(await badge(page)));
      check(`${tag}: the page starts with the inbox closed and no sample rows in the source`, await page.evaluate(() => document.getElementById('inbox').hidden) && !/Nightly backup verified|Import finished/.test(fs.readFileSync(path.join(WEB, 'index.html'), 'utf8')));
      await openPanel(page);
      const r = await rows(page);
      check(`${tag}: four rows, newest first`, r.map((x) => x.title).join('|') === 'Already seen|3 transactions categorized, 1 need review|Weather snapshot failed|Mailbox is live', r.map((x) => x.title).join('|'));
      const by = Object.fromEntries(r.map((x) => [x.title, x]));
      check(`${tag}: severity badges say info, warn, crit`, by['Mailbox is live'].sev === 'info' && by['Weather snapshot failed'].sev === 'warn' && by['3 transactions categorized, 1 need review'].sev === 'crit');
      check(`${tag}: times read "N min ago", "N h ago", "N d ago", "just now"`, /^2 h ago · farmhouse$/.test(by['Mailbox is live'].meta) && /^7 min ago · weather$/.test(by['Weather snapshot failed'].meta) && /^just now · categorizer$/.test(by['3 transactions categorized, 1 need review'].meta) && /^2 d ago/.test(by['Already seen'].meta), JSON.stringify(r.map((x) => x.meta)));
      check(`${tag}: the body is shown, and a body line break survives`, by['Mailbox is live'].body === 'Test message from tools/mailbox.py.' && by['3 transactions categorized, 1 need review'].body === 'line one\nline two');
      check(`${tag}: unread rows are bold and read ones are marked read`, by['Mailbox is live'].cls.includes('unread') && Number(by['Mailbox is live'].weight) >= 600 && by['Already seen'].cls.includes('read') && !by['Already seen'].cls.includes('unread'));
      check(`${tag}: an in-page link is offered, rows without a link have none`, by['Weather snapshot failed'].href === '#blind' && by['Mailbox is live'].href === null);
      check(`${tag}: the empty and error line is hidden while there are rows`, (await status(page)).shown === false);
      const fit = await page.evaluate(() => { const i = document.getElementById('inbox').getBoundingClientRect(); return { right: i.right <= innerWidth + 1, noScroll: document.documentElement.scrollWidth <= innerWidth + 1 }; });
      check(`${tag}: the panel fits the screen with no sideways scroll`, fit.right && fit.noScroll, JSON.stringify(fit));
      check(`${tag}: rows are real buttons that take keyboard focus`, await page.evaluate(() => { const b = document.querySelector('#inList .msg'); b.focus(); return document.activeElement === b && b.tagName === 'BUTTON'; }));

      // ---- 2. mark read
      const before = state.seen.length;
      await page.click('#inList li:has(.msg-title:text-is("Mailbox is live")) .msg');
      await page.waitForFunction(() => document.getElementById('mCnt').dataset.n === '2');
      const post = state.seen.slice(before).filter((s) => s.method === 'POST');
      check(`${tag}: clicking an unread row POSTs once to /api/mailbox/1/read with X-HQ-Client: web and a same-origin Origin`, post.length === 1 && post[0].url === '/api/mailbox/1/read' && post[0].client === 'web' && (post[0].origin === undefined || post[0].origin === 'http://' + post[0].host), JSON.stringify(post));
      check(`${tag}: the count drops to 2 and the row turns read`, (await badge(page)).n === '2' && (await rows(page)).find((x) => x.title === 'Mailbox is live').cls.includes('read'));
      await page.click('#inList li:has(.msg-title:text-is("Mailbox is live")) .msg');
      await page.waitForTimeout(150);
      check(`${tag}: clicking a read row sends nothing`, state.seen.slice(before).filter((s) => s.method === 'POST').length === 1);
      state.messages.forEach((m) => { m.read_at = null; }); state.messages[3].read_at = ago(1);
      check(`${tag}: no console or page errors`, errors.length === 0, errors.join(' | '));
      await ctx.close();
    }

    // ---- 3. everything read: the badge disappears
    state.messages = [msg(1, 'info', 'Seen', { read_at: ago(1) })];
    {
      const { ctx, page } = await open(1100);
      await openPanel(page);
      check('zero unread hides the badge but still lists the read message', !(await badge(page)).shown && (await badge(page)).n === '0' && (await rows(page)).length === 1);
      await ctx.close();
    }

    // ---- 4. empty
    state.messages = [];
    {
      const { ctx, page } = await open(1100);
      await openPanel(page);
      const s = await status(page);
      check('empty mailbox says "Nothing here. The farm is quiet." and has no rows and no badge', s.shown && s.text === 'Nothing here. The farm is quiet.' && (await rows(page)).length === 0 && !(await badge(page)).shown, JSON.stringify(s));
      await ctx.close();
    }

    // ---- 5. API unreachable / unavailable / garbage / limited: a clear message and never fake rows
    state.messages = [msg(1, 'info', 'Should never appear')];
    for (const [mode, re] of [['reset', /not reachable/], ['down503', /database is not available/], ['garbage', /cannot read/], ['limited', /Too many requests/]]) {
      state.mode = mode;
      const { ctx, page, errors } = await open(1100);
      await openPanel(page);
      const s = await status(page), body = await page.evaluate(() => document.getElementById('inbox').innerText);
      check(`API ${mode}: a clear message, no rows, no badge, no sample text`, s.shown && re.test(s.text) && (await rows(page)).length === 0 && !(await badge(page)).shown && !/Should never appear|Nightly backup|Import finished|Handyman/.test(body), s.text);
      check(`API ${mode}: the rest of the page still works (the map is there, the panel closes)`, await page.evaluate(() => { document.getElementById('inClose').click(); return document.getElementById('inbox').hidden && !!document.getElementById('world'); }));
      check(`API ${mode}: no page errors`, errors.length === 0, errors.join(' | '));
      await ctx.close();
    }
    state.mode = 'ok';

    // ---- 6. recovery on reopen
    {
      state.mode = 'down503';
      const { ctx, page } = await open(1100);
      await openPanel(page);
      state.mode = 'ok';
      await page.click('#inClose');
      await openPanel(page);
      await page.waitForFunction(() => document.querySelectorAll('#inList li').length === 1);
      check('after the API comes back, reopening shows the real rows and the count', (await badge(page)).n === '1' && (await status(page)).shown === false);
      await ctx.close();
    }

    // ---- 7. mark read refused or failing: it stays unread and says so
    state.messages = [msg(1, 'warn', 'Needs reading')];
    for (const [mode, re] of [['limited', /Too many requests/], ['fail', /Could not mark that message read/]]) {
      state.readMode = mode;
      const { ctx, page } = await open(1100);
      await openPanel(page);
      await page.click('#inList .msg');
      await page.waitForFunction(() => !document.getElementById('inStatus').hidden);
      const s = await status(page);
      check(`mark read answered ${mode}: the row stays unread, the count stays 1, and a short note says why`, re.test(s.text) && (await badge(page)).n === '1' && (await rows(page))[0].cls.includes('unread'), s.text);
      state.readMode = 'ok';
      await page.click('#inList .msg');
      await page.waitForFunction(() => document.getElementById('mCnt').dataset.n === '0');
      check(`mark read after ${mode}: a retry works and the note clears`, (await status(page)).shown === false && (await rows(page))[0].cls.includes('read'));
      state.messages.forEach((m) => { m.read_at = null; });
      await ctx.close();
    }

    // ---- 8. hostile text and links
    const EVIL = '<img src=x onerror=window.__pwned()> <script>window.__pwned()</script> O\'REILLY "quoted" &amp;';
    state.messages = [
      msg(1, 'info', EVIL, { body_scrubbed: EVIL + '\n<b>bold</b>', source: '<i>src</i>', link: '#ok-link' }),
      msg(2, 'warn', 'js link', { link: 'javascript:window.__pwned()' }),
      msg(3, 'warn', 'external link', { link: 'https://evil.example/x' }),
      msg(4, 'warn', 'protocol-relative link', { link: '//evil.example/x' }),
      msg(5, 'warn', 'backslash link', { link: '/\\evil.example' }),
      msg(6, 'warn', 'path link', { link: '/ledger' }),
      msg(7, 'bogus', 'unknown severity falls back to info', {}),
      msg(8, 'info', 'null body', { body_scrubbed: null })
    ];
    {
      const { ctx, page, errors } = await open(1100);
      await openPanel(page);
      const r = await rows(page), by = Object.fromEntries(r.map((x) => [x.title, x]));
      check('hostile title and body are shown as literal text', by[EVIL] && by[EVIL].body === EVIL + '\n<b>bold</b>' && by[EVIL].meta.endsWith('<i>src</i>'), JSON.stringify(r[r.length - 1]).slice(0, 200));
      check('no element was created from the text (no img, script, b or i inside the list)', await page.evaluate(() => document.querySelectorAll('#inList img, #inList script, #inList b i, #inList i, #inList .msg-body b').length === 0));
      check('the injected handler never ran', errors.length === 0 && await page.evaluate(() => !document.querySelector('#inList [onerror]')), errors.join(' | '));
      check('only # and / links are rendered; javascript:, https:, // and /\\ are ignored', by[EVIL].href === '#ok-link' && by['js link'].href === null && by['external link'].href === null &&
        by['protocol-relative link'].href === null && by['backslash link'].href === null && by['path link'].href === '/ledger', JSON.stringify(r.map((x) => x.href)));
      check('an unknown severity is drawn as info; a null body is simply absent', by['unknown severity falls back to info'].sev === 'info' && by['null body'].body === '');
      check('every rendered link is same-site and opens in this tab', await page.evaluate(() => Array.from(document.querySelectorAll('#inList a')).every((a) => (a.origin === location.origin) && !a.target)));
      await ctx.close();
    }

    // ---- 9. polling: every 60 s while the page is visible
    state.messages = [msg(1, 'info', 'First')];
    {
      const { ctx, page } = await open(1100, {});
      await page.clock.install();
      await page.reload({ waitUntil: 'load' });
      await page.waitForFunction(() => document.getElementById('mCnt').dataset.n === '1');
      state.messages.push(msg(2, 'warn', 'Second'));
      const n0 = state.seen.filter((s) => s.method === 'GET' && s.url === '/api/mailbox').length;
      await page.clock.runFor(61000);
      await page.waitForFunction(() => document.getElementById('mCnt').dataset.n === '2');
      const n1 = state.seen.filter((s) => s.method === 'GET' && s.url === '/api/mailbox').length;
      check('the badge updates by itself after 60 s, without opening the panel', n1 === n0 + 1 && (await badge(page)).n === '2', `${n0} -> ${n1}`);
      check('the list request is GET /api/mailbox?limit=50', state.seen.some((s) => s.url === '/api/mailbox' && s.query === 'limit=50'));
      await ctx.close();
    }

    // ---- 10. the map still works and the page made no other kind of request
    {
      const api = state.seen.filter((s) => s.url.startsWith('/api/'));
      check('the only API paths touched are GET /api/mailbox and POST /api/mailbox/<id>/read', api.every((s) => (s.method === 'GET' && s.url === '/api/mailbox') || (s.method === 'POST' && /^\/api\/mailbox\/\d+\/read$/.test(s.url))), JSON.stringify(Array.from(new Set(api.map((s) => s.method + ' ' + s.url))).slice(0, 6)));
      check('every POST carried X-HQ-Client: web', api.filter((s) => s.method === 'POST').every((s) => s.client === 'web'));
      check('no request left the one origin', state.seen.every((s) => s.host === new URL(base).host));
    }
  } catch (e) {
    check('the run finished without an unexpected error', false, String(e.stack || e.message).slice(0, 400));
  } finally {
    await browser.close();
    srv.close();
  }
  results.forEach((r) => console.log((r.ok ? 'PASS ' : 'FAIL ') + r.name + (r.ok || !r.detail ? '' : '  [' + String(r.detail).slice(0, 300) + ']')));
  console.log(`browser checks: ${results.length - fails.length} pass, ${fails.length} fail`);
  return fails.length ? 1 : 0;
}

main().then((c) => process.exit(c), (e) => { console.error('ERROR', String(e).slice(0, 600)); process.exit(1); });
