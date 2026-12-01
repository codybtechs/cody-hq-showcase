// Draws web/stall.js (the stall interior) into a fake DOM with SYNTHETIC facts only.
//   node tests/market/stall_render_test.js        prints one line per failure and "N pass M fail"; exit 1 on any failure.
// The fake DOM throws if anything assigns innerHTML/outerHTML or calls insertAdjacentHTML, so the room can only be built from
// shapes and text nodes.
'use strict';
const assert = require('assert');
const path = require('path');
const market = require(path.join(__dirname, '..', '..', 'web', 'market.js'));
const stall = require(path.join(__dirname, '..', '..', 'web', 'stall.js'));
const { GEN, EVIL, snap, at } = require('./fixture');

const created = [];
class El {
  constructor(tag) { this.tagName = tag; this.children = []; this.className = ''; this.attrs = {}; this._text = ''; this.handlers = {}; created.push(tag); }
  get textContent() { return this._text; }
  set textContent(v) { this._text = String(v); if (v === '') this.children = []; }
  appendChild(c) { this.children.push(c); return c; }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === 'class') this.className = String(v); }
  getAttribute(k) { return this.attrs[k]; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(t, fn) { (this.handlers[t] = this.handlers[t] || []).push(fn); }
  fire(t, ev) { (this.handlers[t] || []).forEach((fn) => fn(ev || {})); }
  set innerHTML(v) { throw new Error('innerHTML assigned'); }
  set outerHTML(v) { throw new Error('outerHTML assigned'); }
  insertAdjacentHTML() { throw new Error('insertAdjacentHTML called'); }
}
const doc = { createElementNS: (ns, t) => { if (ns !== 'http://www.w3.org/2000/svg') throw new Error('bad ns'); return new El(t); }, createElement: () => { throw new Error('html element in the room'); } };
global.CodyMarket = market;                       // the room reads the short "no snapshot" texts from it, as in the browser
const walk = (e, out = []) => { out.push(e); e.children.forEach((c) => walk(c, out)); return out; };
const has = (e, c) => String(e.className).split(/\s+/).includes(c);
const texts = (root) => walk(root).filter((e) => e.tagName === 'text').map((e) => e.textContent).filter(Boolean);

function mount() {
  const o = { base: new El('g'), lit: new El('g'), hit: new El('g'), picks: [], left: 0 };
  o.room = stall.init({ doc, base: o.base, lit: o.lit, hit: o.hit, onSelect: (v) => o.picks.push(v), onLeave: () => { o.left++; } });
  o.hits = {}; o.hit.children.forEach((h) => { o.hits[h.attrs.id] = h; });
  return o;
}
const NOW = Date.parse(GEN) + 10 * 60000;
const factsOf = (d) => market.build(d, doc, { now: NOW }).facts;

let pass = 0, fail = 0;
function check(name, fn) { try { fn(); pass++; } catch (e) { fail++; console.log('FAIL ' + name + ': ' + String(e.message).split('\n')[0]); } }

const PROPS = { hitChalk: 'portfolio', hitCrates: 'portfolio', hitDesk: 'desk', hitPost: 'signals', hitBaro: 'sentiment', hitBell: 'health', hitStale: 'open',
  hit_paper_trader: 'health', hit_rh_monitor: 'health', hit_sentiment: 'health', hit_signal_tracker: 'health', hit_kalshi_scan: 'health' };

check('every prop is a focusable button that selects its view; the mat leaves', () => {
  const m = mount();
  assert.deepStrictEqual(Object.keys(m.hits).sort(), Object.keys(PROPS).concat(['hitSMat']).sort());
  Object.keys(PROPS).forEach((id) => {
    const h = m.hits[id];
    assert.strictEqual(h.attrs.tabindex, '0', id); assert.strictEqual(h.attrs.role, 'button', id);
    assert.ok(h.attrs['aria-label'].length > 3, id); assert.ok(has(h, 'hit'), id);
    assert.strictEqual(h.attrs['data-view'], PROPS[id], id);
    h.fire('click');
  });
  assert.deepStrictEqual(m.picks, Object.keys(PROPS).map((id) => PROPS[id]));
  const mat = m.hits.hitSMat;
  assert.strictEqual(mat.attrs.tabindex, '0'); assert.strictEqual(mat.attrs.role, 'button'); assert.strictEqual(mat.attrs['aria-label'], 'Leave the market stall');
  assert.strictEqual(mat.attrs['data-view'], undefined, 'the mat selects nothing');
  mat.fire('click'); assert.strictEqual(m.left, 1);
  ['Enter', ' '].forEach((k) => { m.picks.length = 0; let prevented = 0; m.hits.hitDesk.fire('keydown', { key: k, preventDefault: () => { prevented++; } }); assert.deepStrictEqual(m.picks, ['desk']); assert.strictEqual(prevented, 1); });
  m.picks.length = 0; m.hits.hitDesk.fire('keydown', { key: 'a', preventDefault: () => {} }); assert.deepStrictEqual(m.picks, []);
  m.hits.hitSMat.fire('keydown', { key: 'Enter', preventDefault: () => {} }); assert.strictEqual(m.left, 2);
});

check('the room is shapes and text only: no markup injection, no html elements, no links or forms', () => {
  const m = mount();
  m.room.update(factsOf(snap()));
  const bad = created.filter((t) => ['script', 'img', 'iframe', 'a', 'form', 'input', 'foreignObject', 'style'].includes(t));
  assert.deepStrictEqual(bad, []);
  assert.ok(walk(m.base).length > 300, 'a real room, not a stub');
});

check('a snapshot fills the chalkboard, crates, desk, lantern, barometer, bell, stale crates and crew lamps', () => {
  const m = mount(), f = factsOf(snap());
  m.room.update(f);
  const t = texts(m.base);
  ['PORTFOLIO', '$1,250.00', 'BUYING POWER', '$50.00', 'SYNE', '$1,000', 'SYNB', '$150', 'P&L +$123.45', 'SYNB sell', 'F&G 61 VIX 17.5', '1 FAILING', 'STALE OPEN', '1 · oldest 3 d']
    .forEach((x) => assert.ok(t.includes(x), 'missing ' + x + ' in ' + JSON.stringify(t)));
  assert.strictEqual(t.filter((x) => x === 'PORTFOLIO').length, 1);
  assert.ok(!t.includes('no snapshot yet'));
  const lamps = walk(m.base).filter((e) => e.tagName === 'circle' && e.attrs.stroke === '#fffaf0');
  const tally = (xs) => xs.reduce((a, x) => { a[x] = (a[x] || 0) + 1; return a; }, {});
  assert.deepStrictEqual(tally(lamps.map((l) => l.attrs.fill)), { '#2f9e6b': 1, '#e0b23a': 2, '#d6453a': 1, '#8a8f94': 1 }, 'ok, overdue x2, failing, paused');
  assert.deepStrictEqual(tally(lamps.map((l) => l.attrs.class)), { '': 4, blink: 1 }, 'only a failing job blinks');
  const aria = (id) => m.hits[id].attrs['aria-label'];
  assert.strictEqual(aria('hitChalk'), 'Portfolio value $1,250.00, buying power $50.00');
  assert.strictEqual(aria('hit_paper_trader'), 'Trader, OK');
  assert.strictEqual(aria('hit_sentiment'), 'Weatherman, FAILING');
  assert.strictEqual(aria('hit_signal_tracker'), 'Signalman, PAUSED');
  assert.strictEqual(aria('hitCrates'), 'Crates on the counter: SYNE $1,000, SYNB $150');
  assert.strictEqual(aria('hitStale'), 'Stale open trades: 1, oldest 3 days');
  assert.strictEqual(aria('hitBell'), 'Bot Health: problem, 1 failing');
  assert.ok(/fear and greed 61 Greed, VIX 17.5/.test(aria('hitBaro')), aria('hitBaro'));
  // the needle follows fear & greed; the bell swings and goes red on a problem
  const needle = walk(m.base).filter((e) => e.tagName === 'g' && /^rotate\(/.test(e.attrs.transform || ''))[0];
  assert.strictEqual(needle.attrs.transform, 'rotate(' + (-75 + 0.61 * 150).toFixed(1) + ')');
  const bell = walk(m.base).filter((e) => e.tagName === 'path' && e.attrs.d && e.attrs.d.startsWith('M-9,11'))[0];
  assert.strictEqual(bell.attrs.fill, '#d6453a');
  assert.ok(walk(m.base).some((e) => e.attrs.class === 'swing'));
  // three crates at most, sized by share
  const crateTags = walk(m.base).filter((e) => e.tagName === 'text' && has(e, 'amt') && /^\$/.test(e.textContent)).map((e) => e.textContent);
  assert.deepStrictEqual(crateTags.filter((x) => x === '$1,000' || x === '$150').sort(), ['$1,000', '$150']);
});

check('a quiet bot: green bell that does not swing, no stale crates, "none stale" on the sign', () => {
  const d = snap();
  d.endpoints.status.jobs = d.endpoints.status.jobs.slice(0, 1);
  d.endpoints.paper_trades_open = { trades: [] }; d.endpoints.dashboard.open_trades = [];
  const m = mount(); m.room.update(factsOf(d));
  const bell = walk(m.base).filter((e) => e.tagName === 'path' && e.attrs.d && e.attrs.d.startsWith('M-9,11'))[0];
  assert.strictEqual(bell.attrs.fill, '#c9a24a');
  assert.ok(!walk(m.base).some((e) => e.attrs.class === 'swing'));
  assert.ok(texts(m.base).includes('none stale'));
  assert.strictEqual(m.hits.hitBell.attrs['aria-label'].indexOf('problem'), -1);
  assert.strictEqual(m.hits.hitStale.attrs['aria-label'], 'Stale open trades: none');
});

check('stale crates: one per stale trade up to six', () => {
  const dusty = (n) => { const d = snap(); d.endpoints.paper_trades_open = { trades: Array.from({ length: n }, (_, i) => ({ symbol: 'O' + i, entry_time: at(-60 * 24 * (3 + i)) })) };
    const m = mount(); m.room.update(factsOf(d)); return walk(m.base).filter((e) => e.tagName === 'polygon' && e.attrs.fill === '#b9a98c').length; };
  assert.deepStrictEqual([0, 1, 2, 4, 6, 9].map(dusty), [0, 1, 2, 4, 6, 6]);
});

check('no snapshot: the room still stands, the chalkboard says why, every readout is empty and the lamps are off', () => {
  ['none', 'invalid', 'error', 'whatever'].forEach((why) => {
    const m = mount(); m.room.update(null, why);
    const t = texts(m.base);
    const want = { none: 'no snapshot yet', invalid: 'snapshot unreadable', error: 'could not load' }[why] || 'no snapshot yet';
    assert.ok(t.includes(want), why);
    assert.ok(t.includes('MARKET STALL'));
    assert.ok(!t.some((x) => /\$\d/.test(x)));
    assert.strictEqual(m.hit.children.length, Object.keys(PROPS).length + 1, 'every prop is still there');
    assert.ok(walk(m.base).filter((e) => e.tagName === 'circle' && e.attrs.stroke === '#fffaf0').every((l) => l.attrs.fill === '#8a8f94'));
    assert.strictEqual(m.hits.hit_paper_trader.attrs['aria-label'], 'Trader, no data');
  });
  const m = mount(); m.room.update({ snapshot: true, broken: true });
  assert.ok(texts(m.base).includes('no snapshot yet'), 'facts that could not be built read as no snapshot');
  // and a snapshot after a missing one repaints everything
  m.room.update(factsOf(snap()));
  assert.ok(texts(m.base).includes('$1,250.00') && !texts(m.base).includes('no snapshot yet'));
});

check('hostile and over-long text stays text; long readouts are squeezed to fit their board', () => {
  const d = snap();
  d.endpoints.broker_portfolio.account.portfolio_value = 123456789012.34;
  d.endpoints.broker_portfolio.holdings[0].asset = EVIL;
  d.endpoints.paper_signals.signals[0].symbol = EVIL;
  const m = mount(); m.room.update(factsOf(d));
  assert.ok(texts(m.base).some((x) => x.includes('<script>')), 'drawn as text');
  assert.deepStrictEqual(created.filter((t) => ['script', 'img', 'iframe'].includes(t)), []);
  const big = walk(m.base).filter((e) => e.tagName === 'text' && e.textContent.startsWith('$123,456'))[0];
  assert.ok(big && big.attrs.textLength, 'squeezed: ' + (big && big.textContent));
  // ids and account-number-like text never reach the room (the facts are built from the named fields only)
  const planted = snap(); planted.endpoints.broker_portfolio.holdings[0].asset = 'ACCT12345678XY'; planted.endpoints.status.account_number = '123456789012';
  const p = mount(); p.room.update(factsOf(planted));
  const all = walk(p.base).map((e) => e.textContent + JSON.stringify(e.attrs)).join('\n') + walk(p.hit).map((e) => JSON.stringify(e.attrs)).join('\n');
  ['12345678', '123456789012', 'CANARY'].forEach((x) => assert.ok(!all.includes(x), 'leaked ' + x));
  assert.ok(all.includes('ACCT#XY'));
});

check('money readouts carry .amt so Hide $ blurs them', () => {
  const m = mount(); m.room.update(factsOf(snap()));
  const money = walk(m.base).filter((e) => e.tagName === 'text' && /\$\d/.test(e.textContent));
  assert.ok(money.length >= 5, 'portfolio, power, two crate tags, desk label: ' + money.length);
  assert.ok(money.every((e) => has(e, 'amt')), money.filter((e) => !has(e, 'amt')).map((e) => e.textContent).join('|'));
});

check('update twice does not pile up: crates and stale crates are redrawn, not appended', () => {
  const m = mount(), f = factsOf(snap());
  m.room.update(f); const n1 = walk(m.base).length;
  m.room.update(f); m.room.update(f);
  assert.strictEqual(walk(m.base).length, n1);
  assert.strictEqual(m.hit.children.length, Object.keys(PROPS).length + 1);
});

console.log(pass + ' pass ' + fail + ' fail');
process.exit(fail ? 1 : 0);
