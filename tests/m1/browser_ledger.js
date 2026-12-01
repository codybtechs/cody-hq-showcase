// Real-browser check of the Ledger overlay and the inline Ledger section (web/index.html + web/ledger.js).  node tests/m1/browser_ledger.js
//
// Needs playwright-core and a Chromium-family browser. Not a repo dependency, so it is located from env:
//   PLAYWRIGHT_CORE   path of the playwright-core package (default: require('playwright-core'))
//   CHROME_PATH       browser executable (default: /opt/pw-browsers/chromium*/..., then installed Chrome/Edge)
// Prints "SKIP: reason" and exits 0 when either is missing. Everything is synthetic and served from memory:
// no ledger.json, screenshot or other artifact is ever written to disk.
'use strict';
const fs = require('fs');
const http = require('http');
const path = require('path');

const ROOT = path.join(__dirname, '..', '..');
const WEB = path.join(ROOT, 'web');

function loadPlaywright() {
  try { return require(process.env.PLAYWRIGHT_CORE || 'playwright-core'); } catch (e) { return null; }
}
function findBrowser() {
  const c = [process.env.CHROME_PATH];
  try {
    const base = '/opt/pw-browsers';
    fs.readdirSync(base).filter((d) => d.startsWith('chromium')).forEach((d) => {
      ['chrome-linux/chrome', 'chrome'].forEach((x) => c.push(path.join(base, d, x)));
    });
  } catch (e) { /* not present */ }
  c.push('/opt/pw-browsers/chromium', 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
    '/usr/bin/chromium', '/usr/bin/chromium-browser', '/usr/bin/google-chrome');
  return c.filter(Boolean).find((p) => { try { return fs.statSync(p).isFile(); } catch (e) { return false; } });
}

function synthetic() {
  const months = [];
  for (let i = 0; i < 12; i++) months.push(`${i < 10 ? 2029 : 2030}-${String(((i + 2) % 12) + 1).padStart(2, '0')}`);
  const groups = ['Groceries', 'Dining', 'Fuel & Auto', 'Home & Bills', 'Debt Service', 'Shopping', 'Fun & Hobbies', 'Taxes & Fees',
    'Uncategorized'];
  const series = (k) => months.map((mo, i) => ({ month: mo, income_cents: 250000 + i * k, spend_cents: 180000 + i * 900,
    net_cents: 70000 + i * (k - 900), transfers_cents: 12000 }));
  const sbg = {};
  months.forEach((mo, i) => { sbg[mo] = {}; groups.forEach((g, j) => { sbg[mo][g] = (j + 1) * 7000 + i * 31; }); });
  sbg[months[11]]['Dining'] = 3 * sbg[months[10]]['Dining'];     // budget room: flagged (over 20%)
  const debt_monthly = months.map((mo, i) => ({ month: mo, debt_payment_cents: 30000 + i * 50,
    loan_payment_cents: 12000, total_cents: 42000 + i * 50 }));
  return {
    schema: 3, debt_monthly, generated_at: '2030-02-10T06:00:00+00:00', needs_review: 4, months, last_full_month: '2030-01', groups,
    accounts: [
      { name: 'Synth Bank/Checking', owner: 'joint', rows: 1, min_date: '2030-01-02', max_date: '2030-01-02',
        last_import: '2030-02-10T05:59:00+00:00', monthly: series(1500) },
      { name: 'Synth Bank/A very long account name that must wrap instead of overflowing the card', owner: 'cody',
        rows: 482, min_date: '2029-03-02', max_date: '2030-02-09', last_import: '2030-02-10T05:59:00+00:00',
        monthly: series(900) },
    ],
    monthly_all: series(1500), spend_by_group: sbg,
    uncategorized_share: Object.fromEntries(months.map((m, i) => [m, 0.05 + i / 50])),
    owners: { cody: series(900), partner: series(300), joint: series(0) },
    top_merchants_90d: [
      { description: 'PURCHASE ACME GROCERY WITH A VERY LONG MERCHANT NAME THAT SHOULD WRAP NICELY ON A PHONE',
        count: 12, total_cents: 128000 },
      { description: 'POS NORTHWIND FUEL', count: 7, total_cents: 64000 },
      { description: 'CONTOSO COFFEE', count: 1, total_cents: 900 },
      { description: EVIL, count: 2, total_cents: 700 },
    ],
    recent: Array.from({ length: 12 }, (_, i) => ({
      date: `2030-02-${String(9 - (i % 8)).padStart(2, '0')}`, account: 'Synth Bank/Checking',
      description: i === 0 ? 'A LONG DESCRIPTION '.repeat(6).trim() : (i === 1 ? EVIL : `SYNTH SHOP ${i}`),
      amount_cents: i % 4 === 0 ? 250000 : -(1000 + i * 137), owner: i % 2 ? 'cody' : 'joint',
      source_category: i === 1 ? EVIL : (i === 2 ? 'Purchase' : (i % 3 ? 'Groceries' : null)),
      category: i === 2 ? 'Dining' : undefined })),
  };
}

const EVIL = '<img src=x onerror="window.__xss=1"><script>window.__xss=2</script> O\'REILLY';

const MIME = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css',
  '.json': 'application/json', '.woff2': 'font/woff2', '.woff': 'font/woff', '.svg': 'image/svg+xml' };

function serve(doc, opts) {
  opts = opts || {};
  const srv = http.createServer((req, res) => {
    const url = decodeURIComponent(req.url.split('?')[0]);
    if (url === '/favicon.ico') { res.writeHead(204); return res.end(); }
    if (url === '/api/mailbox') { res.writeHead(200, { 'content-type': 'application/json' }); return res.end('{"messages":[]}'); }   // the inbox's one read (web/inbox.js)
    if (url === '/data/ledger.json' && opts.status) { res.writeHead(opts.status); return res.end(); }
    if (url === '/data/ledger.json' && opts.raw !== undefined) {
      res.writeHead(200, { 'content-type': MIME['.json'] });
      return res.end(opts.raw);
    }
    if (url === '/data/ledger.json' && opts.delay) {
      return setTimeout(() => { res.writeHead(200, { 'content-type': MIME['.json'] }); res.end(JSON.stringify(doc)); }, opts.delay);
    }
    if (url === '/data/ledger.json' && doc === null) { res.writeHead(404); return res.end(); }
    if (url === '/data/ledger.json') {
      res.writeHead(200, { 'content-type': MIME['.json'], 'cache-control': 'no-store' });
      return res.end(JSON.stringify(doc));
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

// WCAG contrast of every text-bearing element inside the overlay body, against the nearest opaque background.
const CONTRAST_JS = `(SELECTOR) => {
  const parse = (c) => { const m = c.match(/rgba?\\(([^)]+)\\)/); if (!m) return null;
    const p = m[1].split(',').map((x) => parseFloat(x)); return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 }; };
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
  const bgOf = (el) => { for (let e = el; e; e = e.parentElement) { const c = parse(getComputedStyle(e).backgroundColor);
    if (c && c.a > 0.5) return c; } return { r: 255, g: 255, b: 255, a: 1 }; };
  let worst = { ratio: 99, cls: '' }, n = 0;
  document.querySelectorAll(SELECTOR + ' *').forEach((el) => {
    const own = Array.from(el.childNodes).some((x) => x.nodeType === 3 && x.textContent.trim());
    if (!own || el.offsetParent === null) return;
    const fg = parse(getComputedStyle(el).color), bg = bgOf(el); if (!fg) return;
    const a = lum(fg), b = lum(bg), ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    n++; if (ratio < worst.ratio) worst = { ratio: Math.round(ratio * 100) / 100, cls: el.className || el.tagName };
  });
  return { n, worst };
}`;

async function main() {
  const pw = loadPlaywright();
  const exe = findBrowser();
  if (!pw) { console.log('SKIP: playwright-core not found (set PLAYWRIGHT_CORE)'); return 0; }
  if (!exe) { console.log('SKIP: no Chromium-family browser found (set CHROME_PATH)'); return 0; }
  const srv = await serve(synthetic());
  const base = `http://127.0.0.1:${srv.address().port}/`;
  const browser = await pw.chromium.launch({ executablePath: exe, args: ['--no-sandbox'] });
  const results = [];
  const fails = [];
  const check = (name, ok, detail) => { results.push({ name, ok: !!ok, detail }); if (!ok) fails.push(name); };

  // The barn: entering must not open anything; the corkboard scrolls to the inline, real-snapshot Ledger.
  async function barnFlow(label, width, height) {
    const ctx = await browser.newContext({ viewport: { width, height }, colorScheme: 'light', timezoneId: 'America/Detroit',
      reducedMotion: 'no-preference' });
    const page = await ctx.newPage();
    const problems = [];
    page.on('pageerror', (e) => problems.push('pageerror ' + String(e).slice(0, 100)));
    page.on('console', (m) => { if (m.type() === 'error') problems.push('console ' + m.text().slice(0, 100)); });
    await page.goto(base, { waitUntil: 'load' });
    await page.waitForFunction(() => /LIVE SNAPSHOT/.test(document.getElementById('dataBadge').textContent));
    const badge = await page.textContent('#dataBadge');
    check(`${label}: header chip says LIVE SNAPSHOT with an explicit UTC time`, badge === 'LIVE SNAPSHOT 2030-02-10 06:00 UTC', badge);
    const chipShown = () => page.evaluate(() => { const c = document.getElementById('dataBadge'); return !c.hidden && getComputedStyle(c).display !== 'none' && c.offsetParent !== null; });
    check(`${label}: on the overworld the snapshot chip is hidden`, !(await chipShown()));
    const foot = await page.textContent('.foot');
    check(`${label}: footer has no "mock data" wording`, !/mock data/i.test(foot), foot);

    if (width >= 1000) await page.click('#hitBarn');
    else { await page.focus('#hitBarn'); await page.keyboard.press('Enter'); }   // the barn is off-screen at phone width
    await page.waitForFunction(() => !document.getElementById('room').hasAttribute('hidden') && document.getElementById('iris').hidden,
      null, { timeout: 8000 });
    const lobby = await page.evaluate(() => ({ overlay: document.getElementById('ledgerOverlay').hidden,
      inbox: document.getElementById('inbox').hidden, led: document.documentElement.classList.contains('led-open'),
      y: window.scrollY, crumb: document.getElementById('crumb').textContent,
      doors: document.querySelectorAll('#rHit [data-lock]').length, board: !!document.getElementById('hitBoard') }));
    check(`${label}: entering the barn lands in the lobby, nothing opens`,
      lobby.overlay && lobby.inbox && !lobby.led && lobby.y === 0 && lobby.doors === 3 && lobby.board && /finance barn/.test(lobby.crumb),
      JSON.stringify(lobby));

    check(`${label}: inside the Finance barn the chip is shown, with the snapshot time`, (await chipShown()) && /^LIVE SNAPSHOT 2030-02-10 06:00 UTC$/.test(await page.textContent('#dataBadge')));

    const inlineTop = () => page.evaluate(() => document.getElementById('ledgerInline').getBoundingClientRect().top);
    const arrived = () => page.waitForFunction(() => { const t = document.getElementById('ledgerInline').getBoundingClientRect().top;
      return t >= 0 && t < 250; }, null, { timeout: 5000 }).then(() => true, () => false);
    // smooth scrolling: wait until the scroll position has stopped moving
    const settle = async () => { let last = -1, same = 0;
      for (let i = 0; i < 60 && same < 3; i++) { const y = await page.evaluate(() => window.scrollY);
        same = y === last ? same + 1 : 0; last = y; await page.waitForTimeout(60); } };
    await page.click('#hitBoard');
    check(`${label}: corkboard click scrolls to #ledgerInline`, await arrived(), String(await inlineTop()));
    const inl = await page.evaluate(() => { const c = document.getElementById('ledgerInline');
      return { sections: c.querySelectorAll(':scope > .lsec').length, flash: document.getElementById('ledgerSection').classList.contains('flash'),
        overlayHidden: document.getElementById('ledgerOverlay').hidden }; });
    check(`${label}: inline mount shows the 10 real sections, overlay stays closed`, inl.sections === 10 && inl.overlayHidden, JSON.stringify(inl));
    check(`${label}: flash highlight on arrival`, inl.flash);
    const pageText = await page.evaluate(() => document.body.textContent + ' ' + document.body.innerText);
    check(`${label}: no mock merchants anywhere on the page`, !/hardware barn|streamly|venmo|domain registrar|sample ledger/i.test(pageText));
    const real = await page.evaluate(() => document.getElementById('ledgerInline').innerText);
    check(`${label}: inline has real-snapshot content`, /482 rows/.test(real) && /NORTHWIND FUEL/.test(real) && /Synth Bank/.test(real));
    check(`${label}: corkboard badge shows needs_review`, (await page.textContent('#qBadge')) === '4');
    check(`${label}: Payload log card is labelled as a sample`,
      /Sample \(design preview\)/.test(await page.textContent('[aria-label="Payload audit"] h2')));

    // keyboard: Enter and Space on the focused corkboard scroll again
    await settle();
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.focus('#hitBoard');
    await page.keyboard.press('Enter');
    check(`${label}: corkboard Enter scrolls to #ledgerInline`, await arrived(), String(await inlineTop()));
    await settle();
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.focus('#hitBoard');
    await page.keyboard.press(' ');
    check(`${label}: corkboard Space scrolls to #ledgerInline`, await arrived(), String(await inlineTop()));

    // hostile text stays text
    const hostile = await page.evaluate(() => ({ imgs: document.querySelectorAll('img').length,
      scriptsInLedger: document.querySelectorAll('#ledgerInline script, #ledBody script, #ledgerInline iframe').length,
      onerror: document.querySelectorAll('[onerror]').length, xss: window.__xss === undefined,
      shown: document.getElementById('ledgerInline').innerText.indexOf('<img src=x') >= 0 }));
    check(`${label}: hostile text renders as text, no img/script nodes`, hostile.imgs === 0 && hostile.scriptsInLedger === 0 &&
      hostile.onerror === 0 && hostile.xss && hostile.shown, JSON.stringify(hostile));

    // inline and overlay are independent mounts
    await page.click('#ledgerInline .seg button:nth-child(2)');
    await page.selectOption('#ledgerInline .lsec-donut select', '2029-12');
    const pressed = (sel) => page.evaluate((q) => Array.from(document.querySelectorAll(q + ' .seg button'))
      .map((b) => b.getAttribute('aria-pressed')).join(), sel);
    check(`${label}: inline owner toggle works`, (await pressed('#ledgerInline')) === 'false,true,false,false');
    await page.click('#tgL');
    await page.waitForSelector('#ledgerOverlay:not([hidden]) .lsec');
    check(`${label}: toolbar Ledger still opens the full-screen overlay`, await page.evaluate(() =>
      !document.getElementById('ledgerOverlay').hidden && document.querySelectorAll('#ledBody > .lsec').length === 10));
    check(`${label}: overlay is unaffected by inline toggles`, (await pressed('#ledBody')) === 'true,false,false,false' &&
      (await page.inputValue('#ledBody .lsec-donut select')) === '2030-01');
    await page.keyboard.press('Escape');
    check(`${label}: Esc closes the overlay`, await page.evaluate(() => document.getElementById('ledgerOverlay').hidden));

    // Night follows the toolbar toggle and restyles the inline section
    const inlineBg = () => page.evaluate(() => getComputedStyle(document.getElementById('ledgerSection')).backgroundColor);
    const innerBg = () => page.evaluate(() => getComputedStyle(document.querySelector('#ledgerInline .lsec-kpi')).backgroundColor);
    const day = [await inlineBg(), await innerBg()];
    const dayC = await page.evaluate("(" + CONTRAST_JS + ")('#ledgerInline')");
    await page.click('#tgN');
    const night = [await inlineBg(), await innerBg()];
    const nightC = await page.evaluate("(" + CONTRAST_JS + ")('#ledgerInline')");
    const nCls = await page.evaluate(() => document.getElementById('ledgerSection').classList.contains('led-night'));
    check(`${label}: Night restyles the inline section`, nCls && night[0] !== day[0] && night[1] !== day[1], JSON.stringify({ day, night }));
    check(`${label}: inline text contrast >= 4.5 day (${dayC.worst.ratio}) and night (${nightC.worst.ratio})`,
      dayC.worst.ratio >= 4.5 && nightC.worst.ratio >= 4.5, JSON.stringify({ dayC, nightC }));
    const over = () => page.evaluate(() => {
      const c = document.getElementById('ledgerSection');
      const wide = Array.from(c.querySelectorAll('*')).filter((e) => e.getBoundingClientRect().right >
        document.documentElement.clientWidth + 1 && e.offsetParent !== null);
      return { docW: document.documentElement.scrollWidth, docC: document.documentElement.clientWidth,
        wide: wide.slice(0, 3).map((e) => e.className || e.tagName) };
    });
    let o = await over();
    check(`${label}: no horizontal overflow with the inline section (night)`, o.docW <= o.docC && o.wide.length === 0, JSON.stringify(o));
    await page.click('#tgN');
    o = await over();
    check(`${label}: no horizontal overflow with the inline section (day)`, o.docW <= o.docC && o.wide.length === 0, JSON.stringify(o));
    check(`${label}: barn flow had no console or page errors`, problems.length === 0, problems.join(' | '));
    await ctx.close();
  }

  // Missing or wrong-schema snapshot: calm message, NO SNAPSHOT chip, no errors.
  async function emptyFlow(name, doc, opts, want, isErr) {
    const s2 = await serve(doc, opts);
    const ctx = await browser.newContext({ viewport: { width: 400, height: 800 } });
    const page = await ctx.newPage();
    const problems = [];
    page.on('pageerror', (e) => problems.push('pageerror ' + String(e).slice(0, 100)));
    page.on('console', (m) => { if (m.type() === 'error' && !/404|500|Failed to load resource/.test(m.text())) problems.push('console ' + m.text().slice(0, 100)); });
    await page.goto(`http://127.0.0.1:${s2.address().port}/`, { waitUntil: 'load' });
    await page.waitForFunction(() => !/loading/i.test(document.getElementById('ledgerInline').textContent));
    const r = await page.evaluate(() => ({ badge: document.getElementById('dataBadge').textContent,
      msg: document.getElementById('ledgerInline').textContent, overlay: document.getElementById('ledBody').textContent,
      err: !!document.querySelector('#ledgerInline .led-empty.err'),
      card: !!document.querySelector('#ledgerInline > .lsec .led-empty'),
      sections: document.querySelectorAll('#ledgerInline .lsec-kpi').length,
      scrollW: document.documentElement.scrollWidth, clientW: document.documentElement.clientWidth }));
    check(`${name}: NO SNAPSHOT chip and calm message in both mounts`, r.badge === 'NO SNAPSHOT' && r.msg === want &&
      r.overlay === want && r.card && r.sections === 0 && r.err === !!isErr && r.scrollW <= r.clientW, JSON.stringify(r));
    check(`${name}: no page errors`, problems.length === 0, problems.join(' | '));
    await ctx.close();
    s2.close();
  }
  try {
    for (const [label, width, height] of [['1280', 1280, 800], ['400', 400, 800]]) {
      const ctx = await browser.newContext({ viewport: { width, height }, colorScheme: 'light', reducedMotion: 'no-preference' });
      const page = await ctx.newPage();
      const errors = [];
      page.on('pageerror', (e) => errors.push(String(e).slice(0, 120)));
      await page.goto(base, { waitUntil: 'load' });
      const open = async () => {
        await page.click('#tgL');
        await page.waitForSelector('#ledgerOverlay:not([hidden]) .lsec', { timeout: 5000 });
      };
      const hidden = () => page.evaluate(() => document.getElementById('ledgerOverlay').hidden);
      const activeId = () => page.evaluate(() => document.activeElement && (document.activeElement.id || document.activeElement.tagName));

      await open();
      check(`${label}: opens and renders 10 sections`, (await page.locator('#ledBody > .lsec').count()) === 10);
      check(`${label}: Close has focus on open`, (await activeId()) === 'ledClose', await activeId());

      // Esc with focus on Close
      await page.focus('#ledClose');
      await page.keyboard.press('Escape');
      check(`${label}: Esc closes with focus on Close`, await hidden());
      check(`${label}: focus returns to the Ledger button`, (await activeId()) === 'tgL', await activeId());

      // Esc with focus in the body
      await open();
      await page.evaluate(() => { document.activeElement.blur(); });
      const act = await activeId();
      await page.keyboard.press('Escape');
      check(`${label}: Esc closes with focus in the body (active=${act})`, (await hidden()) && act === 'BODY', act);

      // Esc with focus on a select inside the overlay
      await open();
      await page.focus('#ledBody select');
      await page.keyboard.press('Escape');
      check(`${label}: Esc closes with focus on a control`, await hidden());

      await open();
      // polish
      const text = await page.evaluate(() => document.getElementById('ledBody').innerText);
      check(`${label}: "1 row" singular, "482 rows" plural`, /\n1 row\b/.test('\n' + text) && !/\b1 rows\b/.test(text) && /482 rows/.test(text));
      check(`${label}: merchant prefix stripped (display only)`, /ACME GROCERY WITH/.test(text) && !/PURCHASE ACME/.test(text) &&
        /NORTHWIND FUEL/.test(text) && !/POS NORTHWIND/.test(text));
      const rooms = await page.evaluate(() => {
        const q = (c) => document.querySelector('#ledBody .lsec-' + c);
        const box = (n) => n ? n.getBoundingClientRect() : { width: 0, right: 0 };
        return { cash: q('cash') && q('cash').innerText, budget: q('budget') && q('budget').innerText,
          debt: q('debt') && q('debt').innerText, trend: !!q('cash polyline.tr-in'), bars: q('debt').querySelectorAll('.dcol').length,
          rows: q('budget').querySelectorAll('.brow').length, flagged: q('budget').querySelectorAll('.brow.over').length,
          cashW: box(q('cash')).width, budgetRight: box(q('budget')).right, sheetW: document.getElementById('ledgerOverlay').clientWidth };
      });
      check(`${label}: cash flow room draws the trend and 12-month totals`, rooms.trend && /In · 12 mo/i.test(rooms.cash) &&
        /Net · 12 mo/i.test(rooms.cash), String(rooms.cash).slice(0, 120));
      check(`${label}: budget room flags the group that is over, with text not just colour`, rooms.flagged === 1 &&
        /over \+\d+%/.test(rooms.budget) && /1 group is more than 20% over/.test(rooms.budget), String(rooms.budget).slice(0, 160));
      check(`${label}: debt room draws 12 months and the totals`, rooms.bars === 12 && /12 mo total/i.test(rooms.debt) &&
        /debt payments/i.test(rooms.debt) && /loan payments/i.test(rooms.debt), String(rooms.debt).slice(0, 120));
      check(`${label}: room cards fit the sheet width`, rooms.budgetRight <= rooms.sheetW + 1, JSON.stringify(rooms));

      // keyboard: Tab reaches the controls and the focus ring is drawn
      const ring = [];
      await page.focus('#ledClose');
      for (let i = 0; i < 6; i++) {
        await page.keyboard.press('Tab');
        ring.push(await page.evaluate(() => { const e = document.activeElement; const cs = getComputedStyle(e);
          return { tag: e.tagName, cls: String(e.className).slice(0, 20), ok: cs.outlineStyle !== 'none' && parseFloat(cs.outlineWidth) >= 2 }; }));
      }
      check(`${label}: keyboard focus ring is visible on the first 6 tab stops`, ring.length === 6 && ring.every((r) => r.ok), JSON.stringify(ring));
      await page.focus('#ledClose');
      const why = await page.evaluate(() => { const b = document.querySelector('.linkbtn'); const cs = getComputedStyle(b);
        return { color: cs.color, bg: cs.backgroundColor }; });
      check(`${label}: why? is not default link blue`, why.color !== 'rgb(0, 0, 238)' && why.color !== 'rgb(31, 111, 235)', why.color);

      // Hide $ inside the overlay, synced with the toolbar button
      const amtFilter = () => page.evaluate(() => getComputedStyle(document.querySelector('#ledBody .kpi .amt')).filter);
      check(`${label}: amounts readable before Hide $`, (await amtFilter()) === 'none');
      await page.click('#ledHide');
      check(`${label}: Hide $ blurs .amt inside the overlay`, /blur/.test(await amtFilter()), await amtFilter());
      const blurState = await page.evaluate(() => ({ app: document.getElementById('app').classList.contains('blur'),
        a: document.getElementById('ledHide').getAttribute('aria-pressed'), b: document.getElementById('tgB').getAttribute('aria-pressed') }));
      check(`${label}: Hide $ state shared with #tgB`, blurState.app && blurState.a === 'true' && blurState.b === 'true', JSON.stringify(blurState));
      const legendBlur = await page.evaluate(() => getComputedStyle(document.querySelector('#ledBody .legend .amt')).filter);
      check(`${label}: legend amounts blur too`, /blur/.test(legendBlur));
      await page.evaluate(() => document.getElementById('tgB').click());
      const unblur = await page.evaluate(() => ({ app: document.getElementById('app').classList.contains('blur'),
        a: document.getElementById('ledHide').getAttribute('aria-pressed') }));
      check(`${label}: toggling #tgB un-blurs and syncs the overlay button`, !unblur.app && unblur.a === 'false', JSON.stringify(unblur));

      // Night
      const bg = () => page.evaluate(() => getComputedStyle(document.querySelector('.led-sheet')).backgroundColor);
      const dayBg = await bg();
      const dayContrast = await page.evaluate("(" + CONTRAST_JS + ")('#ledBody')");
      await page.click('#ledNight');
      const nightBg = await bg();
      check(`${label}: Night changes the overlay background`, nightBg !== dayBg, `${dayBg} -> ${nightBg}`);
      const ns = await page.evaluate(() => ({ cls: document.getElementById('ledgerOverlay').classList.contains('led-night'),
        a: document.getElementById('ledNight').getAttribute('aria-pressed'), b: document.getElementById('tgN').getAttribute('aria-pressed'),
        label: document.getElementById('ledNight').textContent, tlabel: document.getElementById('tgN').textContent }));
      check(`${label}: Night state shared with #tgN`, ns.cls && ns.a === 'true' && ns.b === 'true' && ns.label === 'Day' && ns.tlabel === 'Day', JSON.stringify(ns));
      const nightContrast = await page.evaluate("(" + CONTRAST_JS + ")('#ledBody')");
      check(`${label}: night text contrast >= 4.5 (min ${nightContrast.worst.ratio} on ${nightContrast.worst.cls}, ${nightContrast.n} elements)`,
        nightContrast.worst.ratio >= 4.5);
      check(`${label}: day text contrast >= 4.5 (min ${dayContrast.worst.ratio} on ${dayContrast.worst.cls})`, dayContrast.worst.ratio >= 4.5);

      // Horizontal overflow, night then day
      const overflow = () => page.evaluate(() => {
        const o = document.getElementById('ledgerOverlay'), b = document.getElementById('ledBody');
        const wide = Array.from(b.querySelectorAll('*')).filter((e) => e.getBoundingClientRect().right > o.clientWidth + 1 && e.offsetParent !== null);
        return { docW: document.documentElement.scrollWidth, docC: document.documentElement.clientWidth,
          ovW: o.scrollWidth, ovC: o.clientWidth, wide: wide.slice(0, 3).map((e) => e.className || e.tagName) };
      });
      let ov = await overflow();
      check(`${label}: no horizontal overflow (night)`, ov.docW <= ov.docC && ov.ovW <= ov.ovC && ov.wide.length === 0, JSON.stringify(ov));
      await page.click('#ledNight');
      ov = await overflow();
      check(`${label}: no horizontal overflow (day)`, ov.docW <= ov.docC && ov.ovW <= ov.ovC && ov.wide.length === 0, JSON.stringify(ov));

      // Interactive controls still work in a real DOM
      await page.selectOption('#ledBody .lsec-donut select', '2029-12');
      check(`${label}: month selector redraws the donut`, (await page.locator('#ledBody .lsec-donut .slice').count()) === 9);
      await page.click('#ledBody .seg button:nth-child(2)');
      check(`${label}: owner toggle pressed`, (await page.getAttribute('#ledBody .seg button:nth-child(2)', 'aria-pressed')) === 'true');
      check(`${label}: no page errors`, errors.length === 0, errors.join(' | '));
      await ctx.close();
      await barnFlow(label, width, height);
    }
    const NONE = 'no snapshot yet, run tools/export_snapshot.py';
    const INVALID = 'the snapshot is unreadable or from a different version: re-run tools/export_snapshot.py';
    const ERROR = 'could not load the snapshot: check the connection and reload the page';
    await emptyFlow('no snapshot (404)', null, {}, NONE, false);
    await emptyFlow('unknown schema 4 snapshot', Object.assign(synthetic(), { schema: 4 }), {}, INVALID, true);
    await emptyFlow('unparseable snapshot', null, { raw: '{not json' }, INVALID, true);
    await emptyFlow('server error (500)', null, { status: 500 }, ERROR, true);
    {   // schema 2 file from before this branch: the dashboard draws and the debt room asks for a re-export
      const old = synthetic(); old.schema = 2; delete old.debt_monthly;
      const s3 = await serve(old);
      const ctx = await browser.newContext({ viewport: { width: 400, height: 800 } });
      const page = await ctx.newPage();
      await page.goto(`http://127.0.0.1:${s3.address().port}/`, { waitUntil: 'load' });
      await page.waitForFunction(() => /LIVE SNAPSHOT/.test(document.getElementById('dataBadge').textContent));
      const t = await page.evaluate(() => document.querySelector('#ledgerInline .lsec-debt').innerText);
      check('schema 2 snapshot: debt room asks for a re-export, the rest draws', /schema 3: re-run tools\/export_snapshot\.py/.test(t) &&
        (await page.locator('#ledgerInline > .lsec').count()) === 10, t.slice(0, 100));
      await ctx.close();
      s3.close();
    }
    {   // the chip is the ledger's age, so it shows in the barn only: not on the overworld, the Deer blind or the Market stall
      const ctx = await browser.newContext({ viewport: { width: 1100, height: 800 } });
      const page = await ctx.newPage();
      await page.goto(base, { waitUntil: 'load' });
      await page.waitForFunction(() => /LIVE SNAPSHOT/.test(document.getElementById('dataBadge').textContent));
      const shown = () => page.evaluate(() => { const c = document.getElementById('dataBadge'); return !c.hidden && getComputedStyle(c).display !== 'none' && c.offsetParent !== null; });
      const click = (id) => page.evaluate((i) => document.getElementById(i).dispatchEvent(new MouseEvent('click', { bubbles: true })), id);
      const inRoom = (room) => page.waitForFunction((r) => !document.getElementById(r).hasAttribute('hidden') && document.getElementById('iris').hidden, room, { timeout: 8000 });
      const toWorld = async (mat) => { await click(mat); await page.waitForFunction(() => !document.getElementById('world').hasAttribute('hidden') && document.getElementById('iris').hidden, null, { timeout: 8000 }); };
      check('scene chip: hidden on the overworld', !(await shown()));
      await click('hitBarn'); await inRoom('room');
      check('scene chip: visible in the Finance barn', await shown());
      await toWorld('hitMat');
      check('scene chip: hidden again back on the overworld', !(await shown()));
      await click('hitBlind'); await inRoom('blindRoom');
      check('scene chip: hidden in the Deer blind', !(await shown()));
      await toWorld('hitBMat');
      await click('hitMarket'); await inRoom('stallRoom');
      check('scene chip: hidden in the Market stall', !(await shown()));
      await toWorld('hitSMat');
      await click('hitBarn'); await inRoom('room');
      check('scene chip: visible again on re-entering the barn', await shown());
      await ctx.close();
    }
    {   // loading state: both mounts say so until the snapshot arrives
      const s4 = await serve(synthetic(), { delay: 700 });
      const ctx = await browser.newContext({ viewport: { width: 400, height: 800 } });
      const page = await ctx.newPage();
      await page.goto(`http://127.0.0.1:${s4.address().port}/`, { waitUntil: 'domcontentloaded' });
      const early = await page.evaluate(() => [document.getElementById('ledgerInline').textContent,
        document.getElementById('ledBody').textContent]);
      check('loading: both mounts say "loading the snapshot" before data arrives',
        early.every((x) => /loading the snapshot/.test(x)), JSON.stringify(early));
      await page.waitForFunction(() => /LIVE SNAPSHOT/.test(document.getElementById('dataBadge').textContent));
      await ctx.close();
      s4.close();
    }
  } finally {
    await browser.close();
    srv.close();
  }
  results.forEach((r) => console.log((r.ok ? 'PASS ' : 'FAIL ') + r.name + (r.ok || !r.detail ? '' : '  [' + r.detail + ']')));
  console.log(`browser checks: ${results.length - fails.length} pass, ${fails.length} fail`);
  return fails.length ? 1 : 0;
}

main().then((c) => process.exit(c), (e) => { console.error('ERROR', String(e.stack || e).slice(0, 700)); process.exit(1); });
