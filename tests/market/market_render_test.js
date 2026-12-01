// Renders web/market.js against a fake DOM with SYNTHETIC snapshots only (no real balance, trade or id).
//   node tests/market/market_render_test.js        prints one line per failure and "N pass M fail"; exit 1 on any failure.
// The fake DOM throws if anything assigns innerHTML/outerHTML or calls insertAdjacentHTML, and it records every element
// created, so hostile text can only ever reach the page as text.
'use strict';
const assert = require('assert');
const path = require('path');
const api = require(path.join(__dirname, '..', '..', 'web', 'market.js'));

const created = [];
class El {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.className = ''; this.style = {}; this.attrs = {};
    this._text = ''; this.hidden = false; created.push(tag);
  }
  get textContent() { return this._text; }
  set textContent(v) { this._text = String(v); if (v === '') this.children = []; }
  appendChild(c) { this.children.push(c); return c; }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === 'class') this.className = String(v); }
  set innerHTML(v) { throw new Error('innerHTML assigned'); }
  set outerHTML(v) { throw new Error('outerHTML assigned'); }
  insertAdjacentHTML() { throw new Error('insertAdjacentHTML called'); }
}
const doc = {
  createElement: (t) => new El(t),
  createElementNS: (ns, t) => { if (ns !== 'http://www.w3.org/2000/svg') throw new Error('bad ns'); return new El(t); },
};
const walk = (e, out = []) => { out.push(e); (e.children || []).forEach((c) => walk(c, out)); return out; };
const has = (e, cls) => String(e.className).split(/\s+/).includes(cls);
const leaves = (e) => walk(e).filter((x) => x.children.length === 0 && x.textContent !== '');
const MIN = 60000;

const { GEN, EVIL, days, snap, legacy, tradeRow, signalRow, at, dayPnl } = require('./fixture');
const NOW = Date.parse(GEN) + 10 * MIN;                      // the snapshot is 10 minutes old unless a test says otherwise

// Every panel and every detail view the page can show, drawn side by side so the room helpers below can look in any of them.
const VIEW_IDS = ['desk', 'portfolio', 'signals', 'sentiment', 'health', 'open'];
function draw(d, now = NOW) {
  const root = new El('div');
  const P = api.build(d, doc, { now });
  if (P) {
    root.appendChild(P.line()); root.appendChild(P.crew());
    P.status().forEach((n) => root.appendChild(n));
    VIEW_IDS.forEach((id) => P.view(id).forEach((n) => root.appendChild(n)));
  } else api.renderState(root, 'invalid', doc);
  return { root, drawn: !!P, P, all: walk(root), texts: leaves(root).map((e) => e.textContent) };
}
const room = (r, id) => r.all.find((e) => has(e, 'lsec-mk-' + id));
const roomIds = (r) => Array.from(new Set(r.all.map((e) => String(e.className).split(' ').filter((c) => c.startsWith('lsec-mk-'))[0]).filter(Boolean)));
const roomCount = (r) => roomIds(r).length;
const ROOM_COUNT = 14;   // crypto, stocks, today, notes, crew, desk, open, trades, strat, signals, sent, health, jobs, scan
const details = (r) => r.all.filter((e) => e.tagName === 'details' && has(e, 'mk-det'));
const kpiVals = (r, id, label) => walk(room(r, id)).filter((e) => has(e, 'kpi') && e.children[0] && e.children[0].textContent === label)
  .map((e) => e.children[1].textContent);
const rowsIn = (r, id) => walk(room(r, id)).filter((e) => has(e, 'mk-row'));
const rowText = (row) => leaves(row).map((e) => e.textContent);
const dump = (r) => walk(r.root).map((e) => e.textContent + ' ' + JSON.stringify(e.attrs) + ' ' + e.className).join('\n');
const d0 = (r, id) => room(r, id);
const lineText = (r) => leaves(r.P.line()).map((e) => e.textContent)[0];
const roomTexts = (r, id) => leaves(room(r, id)).map((e) => e.textContent);
const ENDPOINTS = ['dashboard', 'status', 'paper_stats', 'paper_daily', 'paper_trades_open', 'paper_trades', 'paper_signals',
  'sentiment_latest', 'broker_portfolio'];

let pass = 0, fail = 0;
function check(name, fn) {
  try { fn(); pass++; } catch (e) { fail++; console.log('FAIL ' + name + ': ' + String(e.message).split('\n')[0]); }
}

check('build gives the header line, the crew, four status panels and a view per prop', () => {
  const r = draw(legacy());
  assert.ok(r.drawn);
  const P = r.P;
  assert.ok(has(P.line(), 'mk-strip'));
  assert.deepStrictEqual(leaves(P.crew()).slice(0, 1).map((e) => e.textContent), ['Crew']);
  assert.deepStrictEqual(P.status().map((n) => leaves(n)[0].textContent), ['Crypto portfolio', 'Stocks', 'Today', 'Notifications']);
  assert.strictEqual(roomCount(r), ROOM_COUNT);
  const titles = (id) => P.view(id).map((n) => leaves(n)[0].textContent);
  assert.deepStrictEqual(titles('home'), ['Paper Desk']);
  assert.deepStrictEqual(titles('desk'), ['Paper Desk', 'Open paper trades', 'Recent trades', 'Strategy breakdown']);
  assert.deepStrictEqual(titles('portfolio'), ['Crypto portfolio']);
  assert.deepStrictEqual(titles('signals'), ['Signal board']);
  assert.deepStrictEqual(titles('sentiment'), ['Sentiment']);
  assert.deepStrictEqual(titles('health'), ['Bot Health', 'Jobs & tickers', 'Last scan']);
  assert.deepStrictEqual(titles('open'), ['Open paper trades']);
  assert.deepStrictEqual(titles('nonsense'), ['Paper Desk'], 'an unknown view is the home view');
  assert.strictEqual(api.build({ schema: 2, endpoints: {} }, doc), null);
});

check('the home view is tiles and chart only; a selected view shows its sections expanded, each with a count in its summary', () => {
  const r = draw(snap());
  const P = r.P;
  assert.strictEqual(walk(P.view('home')[0]).filter((e) => e.tagName === 'details').length, 0, 'home: no sections');
  const sections = [].concat.apply([], ['desk', 'signals', 'health', 'open'].map((id) => P.view(id))).filter((n) => n.tagName === 'details');
  assert.deepStrictEqual(sections.map((d) => d.className.split(' ')[2]), ['lsec-mk-open', 'lsec-mk-trades', 'lsec-mk-strat', 'lsec-mk-signals', 'lsec-mk-jobs', 'lsec-mk-scan', 'lsec-mk-open']);
  sections.forEach((d) => assert.strictEqual(d.attrs.open, '', 'expanded: ' + d.className));
  const sum = (id) => leaves(room(r, id).children[0]).map((e) => e.textContent);
  assert.deepStrictEqual(sum('open'), ['Open paper trades', '3', '1 STALE OPEN']);
  assert.deepStrictEqual(sum('trades'), ['Recent trades', '2']);
  assert.deepStrictEqual(sum('signals'), ['Signal board', '2']);
  assert.deepStrictEqual(sum('jobs'), ['Jobs & tickers', '5 jobs · 3 tickers']);
  assert.deepStrictEqual(sum('scan'), ['Last scan', '4 opportunities']);
  assert.deepStrictEqual(sum('strat'), ['Strategy breakdown', '1']);
});

check('hostile text is drawn as text only', () => {
  const r = draw(legacy());
  assert.ok(r.texts.some((t) => t === EVIL), 'market name');
  assert.ok(r.texts.some((t) => t.includes(EVIL)), 'signal reason in a meta line');
  assert.strictEqual(created.filter((t) => ['script', 'img', 'iframe', 'a', 'form', 'input'].includes(t)).length, 0);
  const evilEverywhere = legacy();
  evilEverywhere.endpoints.status.jobs[0].name = EVIL;
  evilEverywhere.endpoints.status.jobs[0].error = EVIL;
  evilEverywhere.endpoints.paper_signals[0].ticker = EVIL;
  evilEverywhere.endpoints.sentiment_latest.label = EVIL;
  evilEverywhere.endpoints.broker_portfolio.holdings[0].symbol = EVIL;
  evilEverywhere.endpoints.paper_stats = { _error: EVIL };
  assert.ok(draw(evilEverywhere).drawn);
});

check('generated_at is shown in UTC, also when the input has an offset', () => {
  assert.ok(draw(legacy()).texts.includes('2030-02-10 06:00 UTC'));
  const d = legacy(); d.generated_at = '2030-02-10T01:00:00-05:00';
  assert.ok(draw(d).texts.includes('2030-02-10 06:00 UTC'));
  const e = legacy(); e.generated_at = 1896933600;           // epoch seconds
  assert.ok(draw(e, 1896933600 * 1000 + MIN).texts.some((t) => /^\d{4}-\d\d-\d\d \d\d:\d\d UTC$/.test(t)));
});

check('freshness: fresh at 15 minutes exactly, stale after, badge says which', () => {
  const badge = (now) => draw(legacy(), now).all.filter((e) => has(e, 'mk-fresh'))[0];
  const at = (m) => Date.parse(GEN) + m * MIN;
  assert.strictEqual(badge(at(10)).textContent, 'FRESH');
  assert.ok(has(badge(at(10)), 'mk-ok'));
  assert.strictEqual(badge(at(15)).textContent, 'FRESH');
  assert.strictEqual(badge(at(15.2)).textContent, 'STALE · 15 min old');
  assert.ok(has(badge(at(15.2)), 'mk-stale'));
  assert.strictEqual(badge(at(60 * 5)).textContent, 'STALE · 5 h old');
  assert.strictEqual(badge(at(60 * 24 * 3)).textContent, 'STALE · 3 d old');
  assert.strictEqual(badge(at(-30)).textContent, 'FRESH', 'a snapshot from the browser\'s future is not stale');
  assert.ok(draw(legacy(), at(40)).texts.some((t) => /older than 15 minutes/.test(t)));
  assert.ok(!draw(legacy(), at(5)).texts.some((t) => /older than 15 minutes/.test(t)));
  assert.strictEqual(api.STALE_MIN, 15);
});

check('missing or unreadable generated_at is stale with unknown age', () => {
  [undefined, null, '', 'not a date', {}, [], true, -5].forEach((g) => {
    const d = legacy(); if (g === undefined) delete d.generated_at; else d.generated_at = g;
    const r = draw(d);
    assert.ok(r.drawn);
    assert.strictEqual(r.all.filter((e) => has(e, 'mk-fresh'))[0].textContent, 'STALE · age unknown');
  });
});

check('paper desk numbers', () => {
  const r = draw(legacy());
  const t = roomTexts(r, 'desk');
  assert.ok(t.includes('+$123.45'), 'total pnl');
  assert.ok(t.includes('60%'), 'win rate from 6 wins and 4 losses');
  assert.deepStrictEqual(kpiVals(r, 'desk', 'Closed'), ['8'], 'total_trades 10 minus the 2 open');
  assert.deepStrictEqual(kpiVals(r, 'desk', 'Avg P&L / trade'), ['+$12.35'], 'total_pnl / total_trades');
  assert.deepStrictEqual(kpiVals(r, 'desk', 'Open'), ['2'], 'open count from the open endpoint');
  assert.ok(t.includes('$1,000.50'), 'balance');
  assert.ok(r.texts.includes('-$1.50') && r.texts.includes('+$2.00'), 'open pnl signed');
  assert.ok(r.texts.includes('+$0.50') && r.texts.includes('-$2.00'), 'closed pnl signed');
});

check('win rate: explicit fraction, explicit percent, none', () => {
  const rate = (stats) => { const d = legacy(); d.endpoints.paper_stats = stats; return roomTexts(draw(d), 'desk'); };
  assert.ok(rate({ win_rate: 0.625 }).includes('62.5%'));
  assert.ok(rate({ win_rate: 62.5 }).includes('62.5%'));
  assert.ok(rate({ win_rate: '0.5' }).includes('50%'));
  assert.ok(!rate({ total_trades: 4 }).some((x) => x.endsWith('%')), 'no rate is a dash, not 0%');
  assert.ok(rate({ wins: 0, losses: 0, total_trades: 0 }).includes('—'));
});

check('daily chart: one bar per day, sign decides direction, capped at 30', () => {
  const r = draw(legacy());
  const bars = r.all.filter((e) => has(e, 'mk-bar'));
  assert.strictEqual(bars.length, 10);
  const want = days(10, (i) => (i % 3 === 0 ? -2.5 * (i + 1) : 4 * i)).map((d) => (d.pnl >= 0 ? 'up' : 'down'));
  assert.deepStrictEqual(bars.map((b) => String(b.className).split(' ')[1]), want);
  assert.ok(bars.every((b) => ['x', 'y', 'width', 'height'].every((k) => isFinite(Number(b.attrs[k])))));
  const long = legacy(); long.endpoints.paper_daily = days(45, (i) => i - 20);
  assert.strictEqual(draw(long).all.filter((e) => has(e, 'mk-bar')).length, 30);
  const flat = legacy(); flat.endpoints.paper_daily = days(5, () => 0);
  assert.strictEqual(draw(flat).all.filter((e) => has(e, 'mk-bar')).length, 5, 'all-zero days do not divide by zero');
  const odd = legacy(); odd.endpoints.paper_daily = [{ date: 'a', pnl: 'x' }, { date: 'b' }, { date: 'c', pnl: null }, { date: 'd', pnl: '3.5' }];
  assert.strictEqual(draw(odd).all.filter((e) => has(e, 'mk-bar')).length, 1, 'rows without a number are skipped');
  const asMap = legacy(); asMap.endpoints.paper_daily = { '2030-01-02': 3, '2030-01-01': -1 };
  assert.strictEqual(draw(asMap).all.filter((e) => has(e, 'mk-bar')).length, 2, 'a date -> pnl map is accepted');
});

check('unknown fields and ids are never drawn', () => {
  const all = draw(legacy()).texts.join('\n');
  ['CANARY', '12345678'].forEach((c) => assert.ok(!all.includes(c), 'leaked ' + c));
});

check('every money amount carries .amt so Hide $ blurs it', () => {
  const r = draw(legacy());
  const bad = [];
  const visit = (e, inAmt) => {
    const a = inAmt || has(e, 'amt');
    if (e.children.length === 0 && /\$\d/.test(e.textContent) && !a) bad.push(e.textContent);
    e.children.forEach((c) => visit(c, a));
  };
  visit(r.root, false);
  assert.deepStrictEqual(bad, []);
  assert.ok(r.all.filter((e) => has(e, 'amt')).length >= 8);
});

check('a missing endpoint empties its room only', () => {
  ENDPOINTS.forEach((ep) => {
    const d = legacy(); delete d.endpoints[ep];
    const r = draw(d);
    assert.ok(r.drawn, ep);
    assert.strictEqual(roomCount(r), ROOM_COUNT, ep);
  });
  const none = legacy(); none.endpoints = {};
  const r = draw(none);
  assert.ok(r.drawn);
  assert.ok(roomTexts(r, 'desk').includes('not in the snapshot'));
  assert.ok(roomTexts(r, 'signals').includes('not in the snapshot'));
  assert.ok(roomTexts(r, 'sent').includes('not in the snapshot'));
  assert.ok(roomTexts(r, 'crypto').includes('not in the snapshot'));
  assert.ok(roomTexts(r, 'health').includes('not in the snapshot'));
  assert.ok(/no jobs reported/.test(lineText(r)));
});

check('a null endpoint is the same as a missing one', () => {
  const d = legacy(); ENDPOINTS.forEach((ep) => { d.endpoints[ep] = null; });
  const r = draw(d);
  assert.ok(r.drawn);
  assert.ok(roomTexts(r, 'signals').includes('not in the snapshot'));
});

check('an endpoint the host could not fetch says so, other rooms keep drawing', () => {
  const d = legacy(); d.endpoints.paper_signals = { _error: 'HTTP 503 from the bot' }; d.endpoints.broker_portfolio = { _error: 'timeout' };
  const r = draw(d);
  assert.ok(roomTexts(r, 'signals').includes('the host could not fetch this: HTTP 503 from the bot'));
  assert.ok(roomTexts(r, 'crypto').includes('the host could not fetch this: timeout'));
  assert.ok(roomTexts(r, 'desk').includes('+$123.45'));
  const s = legacy(); s.endpoints.status = { _error: 'down' }; s.endpoints.dashboard = null;
  const h = draw(s);
  assert.ok(roomTexts(h, 'health').includes('the host could not fetch this: down'));
  assert.ok(/no jobs reported/.test(lineText(h)));
  const bot = legacy(); bot.endpoints.paper_stats = { error: 'bot-side error text', total_pnl: 1 };
  assert.ok(roomTexts(draw(bot), 'desk').includes('+$1.00'), 'only _error is the cron marker; a bot field named error is not');
});

check('wrong types in any endpoint never throw and never lose a room', () => {
  const junk = [0, 1, -1, 1e308, NaN, 'x', '', '<b>', true, false, [], {}, [null], [1, 'a', null], [[]], [{}], { a: 1 }, { a: { b: { c: 1 } } },
    [{ market: { x: 1 }, pnl: [], side: {}, qty: 'abc', created_at: {} }], { jobs: 5 }, { jobs: [null, 1, 'x', {}] }, { holdings: 'x' },
    { holdings: [{ symbol: [], value: {} }] }, { __proto__: { a: 1 }, constructor: 5 }];
  ENDPOINTS.forEach((ep) => junk.forEach((j) => {
    const d = legacy(); d.endpoints[ep] = j;
    const r = draw(d);
    assert.ok(r.drawn, ep + ' ' + JSON.stringify(j));
    assert.strictEqual(roomCount(r), ROOM_COUNT, ep + ' ' + JSON.stringify(j));
  }));
  const parsed = JSON.parse('{"schema":1,"generated_at":"' + GEN + '","endpoints":{"__proto__":{"x":1},"status":{"__proto__":{"jobs":[{"name":"p"}]}}}}');
  assert.ok(draw(parsed).drawn);
});

check('an unusual generated_at or endpoints container does not throw', () => {
  [{ schema: 1, endpoints: {} }, { schema: 1, endpoints: {}, generated_at: 12 }, { schema: 1, generated_at: GEN, endpoints: { status: { jobs: { a: { last_success: 5e20 } } } } }]
    .forEach((d) => assert.ok(draw(d).drawn));
});

check('unreadable files say so: invalid shapes are not drawn', () => {
  [null, undefined, [], 'x', 7, true, {}, { schema: 2, endpoints: {} }, { schema: '1', endpoints: {} }, { schema: 1 }, { schema: 1, endpoints: [] },
    { schema: 1, endpoints: 'x' }].forEach((d) => {
    const r = draw(d);
    assert.strictEqual(r.drawn, false, JSON.stringify(d));
    assert.deepStrictEqual(r.texts, [api.MSG.invalid]);
  });
});

check('loading states: none / invalid / error have distinct, calm text', () => {
  const state = (why) => { const root = new El('div'); api.renderState(root, why, doc); return leaves(root); };
  assert.strictEqual(state('none')[0].textContent, api.MSG.none);
  assert.ok(!has(state('none')[0], 'err'));
  assert.strictEqual(state('invalid')[0].textContent, api.MSG.invalid);
  assert.ok(has(state('invalid')[0], 'err'));
  assert.strictEqual(state('error')[0].textContent, api.MSG.error);
  assert.strictEqual(state('whatever')[0].textContent, api.MSG.none);
  assert.notStrictEqual(api.MSG.none, api.MSG.invalid);
  assert.notStrictEqual(api.MSG.invalid, api.MSG.error);
});

check('signals: newest first, capped at 30 with a count, order kept when times are unusable', () => {
  const d = legacy();
  d.endpoints.paper_signals = Array.from({ length: 40 }, (_, i) => ({ ticker: 'SYN-' + i, signal: 'buy', created_at: new Date(Date.UTC(2030, 1, 1, 0, i)).toISOString() }));
  const r = draw(d);
  const names = r.all.filter((e) => has(e, 'mname') && room(r, 'signals') && walk(room(r, 'signals')).includes(e)).map((e) => e.textContent);
  assert.strictEqual(names.length, 30);
  assert.strictEqual(names[0], 'SYN-39');
  assert.strictEqual(names[29], 'SYN-10');
  assert.ok(roomTexts(r, 'signals').includes('showing the latest 30 of 40'));
  d.endpoints.paper_signals[3].created_at = 'garbage';
  const r2 = draw(d);
  const first = r2.all.filter((e) => has(e, 'mname') && walk(room(r2, 'signals')).includes(e))[0].textContent;
  assert.strictEqual(first, 'SYN-0', 'one unparseable time keeps the bot\'s order');
  const w = legacy(); w.endpoints.paper_signals = { signals: [{ ticker: 'WRAPPED', signal: 'buy' }] };
  assert.ok(roomTexts(draw(w), 'signals').includes('WRAPPED'));
  const empty = legacy(); empty.endpoints.paper_signals = [];
  assert.ok(roomTexts(draw(empty), 'signals').includes('no signals recorded yet'));
});

check('sentiment: single reading, a map of readings, unknown shape', () => {
  const t = roomTexts(draw(legacy()), 'sent');
  assert.ok(t.includes('0.25') && t.includes('Mildly bullish'));
  assert.ok(t.some((x) => x.includes('2030-02-10 05:45 UTC')));
  const many = legacy(); many.endpoints.sentiment_latest = { BTCX: { score: 55, label: 'Neutral' }, ETHX: { score: 71, label: 'Greedy' }, junk: 5 };
  const m = roomTexts(draw(many), 'sent');
  assert.ok(m.includes('BTCX') && m.includes('ETHX') && m.includes('71') && m.includes('Greedy'));
  const unk = legacy(); unk.endpoints.sentiment_latest = { weird: 'thing' };
  assert.ok(roomTexts(draw(unk), 'sent').some((x) => /no fields this page recognises/.test(x)));
});

check('crypto: sorted by value, share of the portfolio, no order controls, array payloads', () => {
  const r = draw(legacy());
  const t = roomTexts(r, 'crypto');
  assert.ok(t.includes('$2,500.00') && t.includes('$100.00'), 'total and cash from the payload');
  const names = walk(room(r, 'crypto')).filter((e) => has(e, 'mname')).map((e) => e.textContent);
  assert.deepStrictEqual(names, ['FAKEBIT', 'SYNTHCOIN']);
  assert.ok(t.includes('92%') && t.includes('8%'), '% of the portfolio value shown');
  assert.ok(t.includes('Crypto portfolio') && t.includes('% of portfolio value'));
  assert.strictEqual(walk(room(r, 'crypto')).filter((e) => ['button', 'input', 'select', 'form', 'a'].includes(e.tagName)).length, 0);
  const arr = legacy(); arr.endpoints.broker_portfolio = [{ symbol: 'ARR', value: 5 }];
  assert.ok(roomTexts(draw(arr), 'crypto').includes('ARR'));
  const nototal = legacy(); delete nototal.endpoints.broker_portfolio.total_value;
  const nt = draw(nototal);
  assert.ok(roomTexts(nt, 'crypto').includes('Listed holdings (sum)') && roomTexts(nt, 'crypto').includes('% of listed holdings'));
  const keyed = legacy(); keyed.endpoints.broker_portfolio = { holdings: { KEYCOIN: { quantity: 1, market_value: 9 } } };
  assert.ok(roomTexts(draw(keyed), 'crypto').includes('KEYCOIN'));
  const none = legacy(); none.endpoints.broker_portfolio = { total_value: 0, holdings: [] };
  assert.ok(roomTexts(draw(none), 'crypto').includes('no holdings listed in the portfolio payload'));
});

check('bot health: per job state, summary, last success', () => {
  const r = draw(legacy());
  const states = walk(room(r, 'jobs')).filter((e) => has(e, 'mk-state')).map((e) => e.textContent);
  assert.deepStrictEqual(states, ['OK', 'OVERDUE', 'OK', 'FAILING', 'UNKNOWN']);
  assert.ok(/5 on shift · 1 overdue · 1 failing/.test(lineText(r)), 'header line: ' + lineText(r));
  const t = roomTexts(r, 'health');
  assert.ok(t.includes('2030-02-10 05:58 UTC'), 'last success is the newest job success');
  assert.ok(roomTexts(r, 'jobs').some((x) => x.includes('overdue by about')));
  assert.ok(roomTexts(r, 'jobs').some((x) => x.includes('timeout once')));
  assert.ok(t.includes('2 ok') && t.includes('1 overdue · 1 failing'));
  const calm = legacy(); calm.endpoints.status.jobs = calm.endpoints.status.jobs.slice(0, 1);
  assert.ok(draw(calm).texts.includes('ok'));
  const late = legacy(); late.endpoints.status.jobs = late.endpoints.status.jobs.slice(0, 2);
  assert.ok(/1 overdue/.test(lineText(draw(late))));
  const stale = draw(legacy(), Date.parse(GEN) + 90 * MIN);
  assert.ok(roomTexts(stale, 'health').some((x) => /snapshot itself is stale/.test(x)));
  const nojobs = legacy(); nojobs.endpoints.status = { status: 'running' };
  const nj = draw(nojobs);
  assert.ok(roomTexts(nj, 'jobs').some((x) => /no per-job health/.test(x)));
  assert.ok(nj.texts.includes('running'));
  const bad = legacy(); bad.endpoints.status = { status: 'crashed', jobs: [] };
  assert.strictEqual(draw(bad).P.facts.bell.problem, true, 'the bell rings when the bot reports a problem');
  const bool = legacy(); bool.endpoints.status = { healthy: false };
  assert.ok(roomTexts(draw(bool), 'health').includes('not ok'));
});

check('job health rules: interval, grace, explicit flags, never guessed', () => {
  const ref = Date.parse(GEN);
  const job = (o) => api.jobHealth(o, ref).state;
  const ago = (sec) => new Date(ref - sec * 1000).toISOString();
  assert.strictEqual(job({ name: 'a', interval_seconds: 300, last_success: ago(600) }), 'OK', 'exactly 2 intervals is not overdue');
  assert.strictEqual(job({ name: 'a', interval_seconds: 300, last_success: ago(601) }), 'OVERDUE');
  assert.strictEqual(job({ name: 'a', interval_minutes: 5, last_success: ago(601) }), 'OVERDUE');
  assert.strictEqual(job({ name: 'a', interval: '5m', last_success: ago(601) }), 'OVERDUE');
  assert.strictEqual(job({ name: 'a', interval: '2 hours', last_success: ago(3600 * 3) }), 'OK');
  assert.strictEqual(job({ name: 'a', interval: 300, last_success: ago(601) }), 'OVERDUE', 'a bare number is seconds');
  assert.strictEqual(job({ name: 'a', last_success: ago(86400 * 30) }), 'UNKNOWN', 'no interval: never marked overdue');
  assert.strictEqual(job({ name: 'a', status: 'ok', last_success: ago(86400 * 30) }), 'OK');
  assert.strictEqual(job({ name: 'a', overdue: true }), 'OVERDUE');
  assert.strictEqual(job({ name: 'a', is_stale: true, status: 'ok' }), 'STALE', 'the bot\'s stale flag is its own state');
  assert.strictEqual(job({ name: 'a', stale: true, overdue: true }), 'OVERDUE');
  assert.strictEqual(job({ name: 'a', overdue: false, interval_seconds: 5, last_success: ago(9999), status: 'ok' }), 'OK', 'the bot\'s own flag wins');
  assert.strictEqual(job({ name: 'a', status: 'failed', last_success: ago(1), interval_seconds: 300 }), 'FAILING');
  assert.strictEqual(job({ name: 'a', ok: false }), 'FAILING');
  assert.strictEqual(job({ name: 'a', ok: true }), 'OK');
  assert.strictEqual(job({}), 'UNKNOWN');
  assert.strictEqual(api.jobHealth({ name: 'a', interval_seconds: 300, last_success: ago(9999) }, null).state, 'UNKNOWN', 'no snapshot time, no derived overdue');
  assert.strictEqual(job({ name: 'a', interval_seconds: 0, last_success: ago(9999) }), 'UNKNOWN');
  assert.strictEqual(job({ name: 'a', interval_seconds: -5, last_success: ago(9999) }), 'UNKNOWN');
  assert.strictEqual(job({ name: 'a', interval_seconds: 300, last_success: 'garbage' }), 'UNKNOWN');
});

check('timestamps: epoch seconds and ms, numeric strings, junk', () => {
  assert.strictEqual(api.fmtTs(1896933600), '2030-02-10 06:00 UTC');
  assert.strictEqual(api.fmtTs(1896933600 * 1000), '2030-02-10 06:00 UTC');
  assert.strictEqual(api.fmtTs('1896933600'), '2030-02-10 06:00 UTC');
  assert.strictEqual(api.fmtTs('2030-02-10T01:00:00-05:00'), '2030-02-10 06:00 UTC');
  assert.strictEqual(api.fmtTs('last tuesday'), 'last tuesday');
  assert.strictEqual(api.fmtTs({}), '—');
  assert.strictEqual(api.toMs(-1), null);
  assert.strictEqual(api.toMs(1e20), null);
  assert.strictEqual(api.toMs(NaN), null);
  assert.strictEqual(api.toMs(true), null);
});

check('number formatting never turns missing into zero', () => {
  assert.strictEqual(api.dollars(-1.5, true), '-$1.50');
  assert.strictEqual(api.dollars(1.5, true), '+$1.50');
  assert.strictEqual(api.dollars(0, true), '$0.00');
  assert.strictEqual(api.dollars(-0.001, true), '$0.00');
  assert.strictEqual(api.dollars(1234567.891), '$1,234,567.89');
  assert.strictEqual(api.dollars('12.5'), '$12.50');
  ['', null, undefined, 'x', true, [], {}, NaN, Infinity].forEach((v) => assert.strictEqual(api.dollars(v), '—', String(v)));
  assert.strictEqual(api.dollars(1e15), '$1.000e+15');
  assert.strictEqual(api.plain(100, 0), '100');
  assert.strictEqual(api.plain(1000, 4), '1,000');
  assert.strictEqual(api.plain(0.5), '0.5');
  assert.strictEqual(api.plain(0.12345678, 8), '0.12345678');
  assert.strictEqual(api.plain(-0.00001), '0');
  assert.strictEqual(api.plain(null), '—');
});

check('the pnl signs are text, not only colour', () => {
  const r = draw(legacy());
  ['open', 'trades'].forEach((id) => {
    const pnls = walk(room(r, id)).filter((e) => has(e, 'mk-val') && e.children.length === 0).map((e) => e.textContent);
    assert.ok(pnls.length >= 2 && pnls.every((x) => /^[+-]\$/.test(x)), id);
  });
});

check('long lists are capped and say so; recent trades show 10 then "show more"', () => {
  const d = legacy();
  d.endpoints.paper_trades_open = Array.from({ length: 40 }, (_, i) => ({ market: 'O' + i, opened_at: new Date(Date.UTC(2030, 1, 1, 0, i)).toISOString() }));
  d.endpoints.paper_trades = Array.from({ length: 60 }, (_, i) => ({ market: 'C' + i, closed_at: new Date(Date.UTC(2030, 1, 1, 0, i)).toISOString() }));
  const r = draw(d);
  const nrows = (id) => walk(room(r, id)).filter((e) => has(e, 'mk-row')).length;
  assert.strictEqual(nrows('open'), 25);
  assert.strictEqual(nrows('trades'), 25);
  assert.ok(roomTexts(r, 'open').includes('showing 25 of 40') && roomTexts(r, 'trades').includes('showing 25 of 60'));
  assert.deepStrictEqual(roomTexts(r, 'open').slice(0, 2), ['Open paper trades', '40']);
  assert.deepStrictEqual(roomTexts(r, 'trades').slice(0, 2), ['Recent trades', '60'], 'the count is the whole list');
  const more = walk(room(r, 'trades')).filter((e) => has(e, 'mk-more'));
  assert.strictEqual(more.length, 1);
  assert.strictEqual(leaves(more[0])[0].textContent, 'show 15 more');
  assert.strictEqual(walk(more[0]).filter((e) => has(e, 'mk-row')).length, 15);
  const ol = walk(room(r, 'trades')).filter((e) => e.tagName === 'ol')[0];
  assert.strictEqual(ol.children.length, 10, 'ten rows before the fold');
  assert.strictEqual(more[0].attrs.open, undefined, 'the fold is closed');
  assert.strictEqual(walk(room(draw(legacy()), 'trades')).filter((e) => has(e, 'mk-more')).length, 0, 'no fold for 10 rows or fewer');
});

// ---- the bot's real shapes (fixture snap()); the checks above run the older guessed shapes (legacy()) as fallbacks ----

check('real shapes: wrappers, headline tiles, today rail and the open count', () => {
  const r = draw(snap());
  assert.ok(r.drawn);
  assert.deepStrictEqual(kpiVals(r, 'desk', 'Total P&L'), ['+$123.45']);
  assert.deepStrictEqual(kpiVals(r, 'desk', 'Win rate'), ['55%'], 'all-time, from wins and losses');
  assert.deepStrictEqual(kpiVals(r, 'today', 'Win rate'), ['66.7%']);
  assert.deepStrictEqual(kpiVals(r, 'desk', 'Closed'), ['37'], 'total_trades 40 includes the 3 open ones');
  assert.deepStrictEqual(kpiVals(r, 'desk', 'Avg P&L / trade'), ['+$3.09'], 'total_pnl / total_trades = 123.45 / 40');
  assert.deepStrictEqual(kpiVals(r, 'desk', 'Open'), ['3'], 'the open trades list, NOT status.open_positions (which says 0)');
  assert.deepStrictEqual(kpiVals(r, 'desk', 'Closed trades'), []);
  assert.deepStrictEqual(kpiVals(r, 'desk', 'Paper balance'), [], 'no balance field in the real shape, so no tile');
  assert.deepStrictEqual(kpiVals(r, 'today', 'Today P&L'), ['+$12.50']);
  assert.deepStrictEqual(kpiVals(r, 'today', 'Trades taken'), ['3']);
  assert.deepStrictEqual(kpiVals(r, 'today', 'Best trade'), ['SYNA +$5.00']);
  assert.deepStrictEqual(kpiVals(r, 'today', 'Worst trade'), ['SYNB -$3.25']);
  assert.ok(!roomTexts(r, 'desk').some((x) => /avg win|avg loss/.test(x)), 'no avg win / loss when paper_stats has none');
  const t = roomTexts(r, 'strat');
  assert.ok(t.includes('momo') && t.includes('-$3.25') && t.includes('2 W · 1 L'), 'strategy_today row');
});

check('crew: the five known jobs first with their role, any other job as plain Crew, one card per job', () => {
  const r = draw(snap());
  const cards = walk(room(r, 'crew')).filter((e) => has(e, 'mk-crew-card'));
  assert.deepStrictEqual(cards.map((c) => leaves(c).map((e) => e.textContent).slice(0, 3)),
    [['paper_trader', 'Trader', 'OK'], ['rh_monitor', 'Weigher', 'OVERDUE'], ['sentiment', 'Weatherman', 'FAILING'], ['signal_tracker', 'Signalman', 'PAUSED'], ['kalshi_scan', 'Scout', 'OVERDUE']]);
  assert.deepStrictEqual(leaves(cards[0]).map((e) => e.textContent).slice(3), ['last success 2030-02-10 05:58 UTC · 120 runs · every 5 min']);
  assert.ok(cards.every((c) => c.attrs.tabindex === '0' && c.attrs.role === 'button' && c.attrs['data-view'] === 'health' && /,/.test(c.attrs['aria-label'])));
  const d = snap(); d.endpoints.status.jobs.push({ id: 'extra_job', interval_seconds: 60, healthy: true, runs: 3 });
  d.endpoints.status.jobs.unshift({ id: 'first_unknown', healthy: true });
  const names = walk(room(draw(d), 'crew')).filter((e) => has(e, 'mk-crew-card')).map((c) => leaves(c).slice(0, 2).map((e) => e.textContent));
  assert.deepStrictEqual(names.map((x) => x[0]), ['paper_trader', 'rh_monitor', 'sentiment', 'signal_tracker', 'kalshi_scan', 'first_unknown', 'extra_job']);
  assert.deepStrictEqual(names.slice(5).map((x) => x[1]), ['Crew', 'Crew']);
  const none = snap(); delete none.endpoints.status; delete none.endpoints.dashboard.system;
  assert.ok(roomTexts(draw(none), 'crew').includes('no jobs in the status payload'));
  const evil = snap(); evil.endpoints.status.jobs[0].id = EVIL;
  assert.ok(draw(evil).texts.some((t) => t.includes('<script>')));
});

check('stale state: the bot\'s stale flag shows STALE, counts as overdue, and is judged like the other states', () => {
  const d = snap(); d.endpoints.status.jobs[0] = { id: 'paper_trader', healthy: true, stale: true, overdue: true, interval_seconds: 300, last_success_at: at(-2) };
  const r = draw(d);
  const card = walk(room(r, 'crew')).filter((e) => has(e, 'mk-crew-card'))[0];
  assert.strictEqual(leaves(card)[2].textContent, 'OVERDUE', 'both flags present: the overdue flag says what it says');
  const e = snap(); e.endpoints.status.jobs[0] = { id: 'paper_trader', healthy: true, stale: true, interval_seconds: 300, last_success_at: at(-2) };
  const r2 = draw(e);
  assert.strictEqual(leaves(walk(room(r2, 'crew')).filter((x) => has(x, 'mk-crew-card'))[0])[2].textContent, 'STALE');
  assert.ok(/3 overdue/.test(lineText(r2)), 'stale counts with overdue: ' + lineText(r2));
  assert.strictEqual(r2.P.facts.crew[0].lamp, 'warn');
});

check('header line, notifications and facts', () => {
  const r = draw(snap());
  assert.strictEqual(lineText(r), '4 on shift · 2 overdue · 1 failing · 1 stale trade · snapshot fresh 10 min · paper · read-only');
  assert.ok(r.texts.includes('2030-02-10 06:00 UTC'));
  const cards = walk(room(r, 'notes')).filter((e) => has(e, 'mk-note-card')).map((c) => ({ view: c.attrs['data-view'], t: leaves(c).map((e) => e.textContent) }));
  assert.deepStrictEqual(cards.map((c) => c.view), ['open', 'health', 'health', 'health', 'health'].slice(0, cards.length));
  assert.deepStrictEqual(cards[0].t, ['1 stale open trade', 'SYNOLD 3 d']);
  assert.deepStrictEqual(cards.slice(1).map((c) => c.t[0]), ['rh_monitor overdue', 'sentiment failing', 'kalshi_scan overdue']);
  const stale = draw(snap(), Date.parse(GEN) + 40 * MIN);
  assert.ok(roomTexts(stale, 'notes').includes('Snapshot is stale'));
  assert.ok(/snapshot STALE 40 min/.test(lineText(stale)));
  const calm = snap();
  calm.endpoints.status.jobs = calm.endpoints.status.jobs.slice(0, 1); calm.endpoints.paper_trades_open = { trades: [] }; calm.endpoints.dashboard.open_trades = [];
  assert.deepStrictEqual(roomTexts(draw(calm), 'notes').slice(0, 2), ['Notifications', 'All quiet']);
  const f = r.P.facts;
  assert.deepStrictEqual(f.portfolio, { total: '$1,250.00', power: '$50.00' });
  assert.deepStrictEqual(f.crates, [{ sym: 'SYNE', value: '$1,000', share: 0.8 }, { sym: 'SYNB', value: '$150', share: 0.12 }]);
  assert.deepStrictEqual(f.desk, { pnl: '+$123.45', sign: 'pos' });
  assert.strictEqual(f.signal.kind, 'sell'); assert.strictEqual(f.signal.sym, 'SYNB');
  assert.deepStrictEqual(f.sentiment, { fg: 61, label: 'Greed', vix: '17.5' });
  assert.deepStrictEqual(f.bell, { problem: true, text: '1 failing' });
  assert.deepStrictEqual(f.stale, { count: 1, oldest: 3 });
  assert.deepStrictEqual(f.crew.map((c) => [c.key, c.role, c.state, c.lamp]), [['paper_trader', 'Trader', 'OK', 'ok'], ['rh_monitor', 'Weigher', 'OVERDUE', 'warn'],
    ['sentiment', 'Weatherman', 'FAILING', 'bad'], ['signal_tracker', 'Signalman', 'PAUSED', 'off'], ['kalshi_scan', 'Scout', 'OVERDUE', 'warn']]);
  const ok = snap();
  ok.endpoints.status.jobs = ok.endpoints.status.jobs.slice(0, 1);
  assert.strictEqual(draw(ok).P.facts.bell.problem, false, 'a healthy bot leaves the bell quiet');
  const odd = snap(); odd.endpoints.status.jobs[0].id = 'unknown_job';
  assert.strictEqual(draw(odd).P.facts.crew[0].state, 'NO DATA');
  const none = snap(); none.endpoints = {};
  const nf = draw(none).P.facts;
  assert.deepStrictEqual([nf.portfolio.total, nf.crates.length, nf.signal.kind, nf.sentiment.fg, nf.stale.count], ['—', 0, 'none', null, 0]);
});

check('open count comes from the list: empty list is 0, no list falls back to the bot number, nothing is a dash', () => {
  const open = (mut) => { const d = snap(); mut(d.endpoints); return kpiVals(draw(d), 'desk', 'Open'); };
  assert.deepStrictEqual(open((e) => { e.paper_trades_open = { trades: [] }; e.dashboard.open_trades = []; e.status.open_positions = 5; }), ['0']);
  assert.deepStrictEqual(open((e) => { delete e.paper_trades_open; delete e.dashboard.open_trades; e.status.open_positions = 5; }), ['5']);
  assert.deepStrictEqual(open((e) => { delete e.paper_trades_open; delete e.dashboard.open_trades; delete e.status.open_positions; }), ['—']);
  assert.deepStrictEqual(open((e) => { e.paper_trades_open = { _error: 'down' }; delete e.dashboard.open_trades; e.status.open_positions = 5; }), ['5']);
  const closed = (mut) => { const d = snap(); mut(d.endpoints); return kpiVals(draw(d), 'desk', 'Closed'); };
  assert.deepStrictEqual(closed((e) => { delete e.paper_trades_open; delete e.dashboard.open_trades; delete e.status.open_positions; }), ['—'], 'cannot subtract an unknown open count');
  assert.deepStrictEqual(closed((e) => { delete e.paper_stats.total_trades; }), ['—']);
  assert.deepStrictEqual(closed((e) => { e.paper_stats.total_trades = 1; }), ['0'], 'never negative');
});

check('avg win / avg loss appear only when paper_stats has them', () => {
  const d = snap(); d.endpoints.paper_stats.avg_win = 4.5; d.endpoints.paper_stats.avg_loss = -2.25;
  const r = draw(d);
  const leg = walk(room(r, 'desk')).filter((e) => has(e, 'lleg')).map((e) => leaves(e).map((x) => x.textContent)).filter((x) => x[0] === 'avg win');
  assert.deepStrictEqual(leg, [['avg win', '+$4.50', 'avg loss', '-$2.25']]);
  const one = snap(); one.endpoints.paper_stats.avg_win = 4.5;
  assert.ok(roomTexts(draw(one), 'desk').includes('avg win'));
  const none = snap(); none.endpoints.paper_stats.avg_win = 'x'; none.endpoints.paper_stats.avg_loss = null;
  assert.ok(!roomTexts(draw(none), 'desk').includes('avg win'));
});

check('stale open trades: older than 24 h at snapshot time get a STALE OPEN badge with the age in days', () => {
  const r = draw(snap());
  const rows = rowsIn(r, 'open').map(rowText);
  assert.deepStrictEqual(rows[0].slice(0, 4), ['SYNOLD', 'long', 'momo', 'STALE OPEN · 3 d'], 'stale first');
  assert.ok(rows.slice(1).every((x) => !x.some((y) => /STALE OPEN/.test(y))));
  assert.strictEqual(r.all.filter((e) => has(e, 'mk-stale-open')).length, 4, 'row chip and summary badge, in the section and in the wide column');
  assert.deepStrictEqual(leaves(room(r, 'open').children[0]).map((e) => e.textContent), ['Open paper trades', '3', '1 STALE OPEN']);
  assert.deepStrictEqual(kpiVals(r, 'desk', 'Open'), ['3']);
  assert.ok(r.texts.includes('1 stale') && /1 stale trade/.test(lineText(r)), 'tile note and header line');
  const age = (minutes, extra) => {
    const d = snap(); d.endpoints.paper_trades_open.trades = [tradeRow(9, Object.assign({ entry_time: at(-minutes) }, extra || {}))];
    return rowsIn(draw(d), 'open').map(rowText)[0].filter((x) => /STALE OPEN/.test(x));
  };
  assert.deepStrictEqual(age(24 * 60), [], 'exactly 24 h is not stale');
  assert.deepStrictEqual(age(24 * 60 + 1), ['STALE OPEN · 1 d']);
  assert.deepStrictEqual(age(24 * 60 * 2 - 1), ['STALE OPEN · 1 d']);
  assert.deepStrictEqual(age(24 * 60 * 80), ['STALE OPEN · 80 d']);
  assert.deepStrictEqual(age(24 * 60 * 5, { entry_time: 'garbage' }), [], 'an unreadable entry time is not guessed');
  assert.deepStrictEqual(age(24 * 60 * 5, { entry_time: null }), []);
  // judged at snapshot time: a stale snapshot does not age every trade
  const d = snap(); d.endpoints.paper_trades_open.trades = [tradeRow(9, { entry_time: at(-120) })];
  assert.deepStrictEqual(rowsIn(draw(d, Date.parse(GEN) + 5 * 24 * 60 * MIN), 'open').map(rowText)[0].filter((x) => /STALE OPEN/.test(x)), []);
  // epoch-second entry times work too
  const e = snap(); e.endpoints.paper_trades_open.trades = [tradeRow(9, { entry_time: Date.parse(GEN) / 1000 - 3 * 86400 - 60 })];
  assert.deepStrictEqual(rowsIn(draw(e), 'open').map(rowText)[0].filter((x) => /STALE OPEN/.test(x)), ['STALE OPEN · 3 d']);
});

check('strategy name on every trade and signal row: strategy_today name, else strategy N, else the row\'s own name', () => {
  const r = draw(snap());
  const chip = (id) => rowsIn(r, id).map((x) => leaves(x).filter((e) => has(e, 'mk-strat')).map((e) => e.textContent));
  assert.deepStrictEqual(chip('open'), [['momo'], ['strategy 9'], ['momo']]);
  assert.deepStrictEqual(chip('trades'), [['momo'], ['momo']]);
  assert.deepStrictEqual(chip('signals'), [['momo'], ['momo']]);
  const d = snap(); delete d.endpoints.dashboard.strategy_today;
  const nr = draw(d);
  assert.deepStrictEqual(rowsIn(nr, 'trades').map((x) => leaves(x).filter((e) => has(e, 'mk-strat')).map((e) => e.textContent)), [['strategy 2'], ['strategy 2']]);
  // two strategies taking the same signal: two rows, told apart by the chip
  const two = snap(); two.endpoints.dashboard.strategy_today.push({ losses: 0, name: 'trend', pnl: 1, strategy_id: 3, wins: 1 });
  two.endpoints.paper_signals.signals = [signalRow(1, { strategy_id: 2 }), signalRow(1, { strategy_id: 3 })];
  assert.deepStrictEqual(rowsIn(draw(two), 'signals').map((x) => rowText(x).slice(0, 3)), [['SYNA', 'buy', 'momo'], ['SYNA', 'buy', 'trend']]);
  // a row's own strategy_name is used when there is no id
  const own = snap(); own.endpoints.paper_signals.signals = [signalRow(1, { strategy_id: undefined, strategy_name: 'ownname' })];
  assert.deepStrictEqual(rowsIn(draw(own), 'signals').map((x) => rowText(x).slice(2, 3)), [['ownname']]);
  // only a small whole number is ever drawn from strategy_id
  ['123456789012', 'CANARY-ACCT', -1, 1.5, 10000, {}, true, ''].forEach((bad) => {
    const b = snap(); b.endpoints.paper_trades.trades[0].strategy_id = bad;
    const out = dump(draw(b));
    assert.ok(!/CANARY|123456789012|strategy -1|strategy 1\.5|strategy 10000/.test(out), String(bad));
  });
  const ok = snap(); ok.endpoints.paper_trades.trades[0].strategy_id = '7';
  assert.ok(rowsIn(draw(ok), 'trades').map(rowText).find((x) => x[0] === 'SYNB').includes('strategy 7'));
});

check('real shapes: 99 unordered days, last 30 drawn', () => {
  const r = draw(snap());
  const bars = walk(room(r, 'desk')).filter((e) => has(e, 'mk-bar'));
  assert.strictEqual(bars.length, 30);
  const want = []; for (let i = 69; i < 99; i++) want.push(dayPnl(i) >= 0 ? 'up' : 'down');
  assert.deepStrictEqual(bars.map((b) => String(b.className).split(' ')[1]), want);
  let sum = 0; for (let i = 69; i < 99; i++) sum += dayPnl(i);
  const leg = walk(room(r, 'desk')).filter((e) => has(e, 'lleg'))[0];
  assert.ok(leaves(leg).some((e) => e.textContent === api.dollars(sum, true)), 'sum of the same 30 days');
  assert.ok(leaves(leg).some((e) => /^best 2030-\d\d-\d\d$/.test(e.textContent)), 'best day is one of the last 30');
});

check('real shapes: trade rows with strategy chip (symbol, direction, strategy, shares, entry, exit, result, reason)', () => {
  const r = draw(snap());
  assert.deepStrictEqual(rowsIn(r, 'open').map(rowText), [
    ['SYNOLD', 'long', 'momo', 'STALE OPEN · 3 d', '3 × · entry 42.5 · 2030-02-07 05:55 UTC'],
    ['SYNC', 'short', 'strategy 9', '3 × · entry 42.5 · 2030-02-10 05:00 UTC'],
    ['SYNA', 'long', 'momo', '3 × · entry 42.5 · 2030-02-10 04:00 UTC']], 'stale first, then newest first, no value when the bot has no unrealised P&L');
  assert.deepStrictEqual(rowsIn(r, 'trades').map(rowText), [
    ['SYNE', 'short', 'momo', '-$2.25', '3 × · entry 42.5 · exit 44 · -4.5% · stop · 2030-02-10 02:40 UTC'],
    ['SYNB', 'long', 'momo', '+$5.50', '3 × · entry 42.5 · exit 48 · 12.9% · tp1 · 2030-02-10 01:00 UTC']]);
});

check('real shapes: signal rows, fold and fallbacks', () => {
  const r = draw(snap());
  const rows = rowsIn(r, 'signals').map(rowText);
  assert.deepStrictEqual(rows[0].slice(0, 4), ['SYNB', 'sell', 'momo', '-0.4']);
  assert.ok(rows[0][4].includes('choppy') && rows[0][4].includes('bias bullish') && rows[0][4].includes('vix 17.5'));
  assert.deepStrictEqual(rows[1].slice(0, 4), ['SYNA', 'buy', 'momo', '0.62']);
  const d = snap(); delete d.endpoints.paper_signals;
  const f = draw(d);
  assert.ok(rowsIn(f, 'signals').map(rowText)[0].some((x) => x.includes('momo')));
  assert.ok(roomTexts(f, 'signals').some((x) => /from dashboard live signals/.test(x)));
  const e = snap(); delete e.endpoints.paper_signals; delete e.endpoints.dashboard;
  assert.ok(roomTexts(draw(e), 'signals').some((x) => /from the latest signal in the stats/.test(x)));
  const many = snap(); many.endpoints.paper_signals.signals = Array.from({ length: 14 }, (_, i) => signalRow(i, { symbol: 'S' + i }));
  const m = draw(many);
  assert.deepStrictEqual(roomTexts(m, 'signals').slice(0, 2), ['Signal board', '14']);
  assert.strictEqual(walk(room(m, 'signals')).filter((e2) => e2.tagName === 'ol')[0].children.length, 10);
  assert.ok(roomTexts(m, 'signals').includes('show 4 more'));
});

check('real shapes: sentiment cards', () => {
  const t = roomTexts(draw(snap()), 'sent');
  ['Fear & Greed', '61', 'Greed', 'VIX', '17.5', 'low', 'BTC momentum', '0.012', 'SPY momentum', '-0.004', 'Market bias', 'bullish', 'as of 2030-02-10 05:56 UTC']
    .forEach((x) => assert.ok(t.includes(x), x));
  const d = snap(); delete d.endpoints.sentiment_latest;
  assert.ok(roomTexts(draw(d), 'sent').includes('Greed'), 'dashboard.sentiment fallback');
});

check('real shapes: crypto portfolio from account and holdings', () => {
  const r = draw(snap());
  assert.deepStrictEqual(kpiVals(r, 'crypto', 'Portfolio value'), ['$1,250.00']);
  assert.deepStrictEqual(kpiVals(r, 'crypto', 'Buying power'), ['$50.00']);
  assert.ok(roomTexts(r, 'crypto').includes('fetched 2030-02-10 05:58 UTC'));
  assert.ok(roomTexts(r, 'crypto').includes('Holdings · 2'));
  assert.deepStrictEqual(rowsIn(r, 'crypto').length, 0);
  const rows = walk(room(r, 'crypto')).filter((e) => has(e, 'mk-hold')).map(rowText);
  assert.deepStrictEqual(rows, [['SYNE', '$1,000.00', '80%'], ['SYNB', '$150.00', '12%']], 'asset, value, % of the portfolio value');
  const d = snap(); delete d.endpoints.broker_portfolio;
  const f = draw(d);
  assert.deepStrictEqual(kpiVals(f, 'crypto', 'Portfolio value'), ['$1,250.00']);
  assert.ok(roomTexts(f, 'crypto').includes('SYNB') && roomTexts(f, 'crypto').includes('$150.00'), 'dashboard.broker');
});

check('stocks placeholder', () => {
  const r = draw(snap());
  assert.deepStrictEqual(roomTexts(r, 'stocks'), ['Stocks', 'not connected yet']);
});

check('real shapes: bot health rail and the jobs & tickers section use the bot\'s own flags', () => {
  const r = draw(snap());
  const rows = walk(room(r, 'jobs')).filter((e) => has(e, 'mk-row')).map(rowText);
  assert.deepStrictEqual(rows.slice(0, 5).map((x) => [x[0], x[1]]), [['paper_trader', 'OK'], ['rh_monitor', 'OVERDUE'], ['sentiment', 'FAILING'],
    ['signal_tracker', 'PAUSED'], ['kalshi_scan', 'OVERDUE']]);
  assert.ok(rows[1][2].includes('overdue (flagged by the bot)') && rows[1][2].includes('4 missed runs'), 'flag wins over a recent success');
  assert.ok(!rows[1][2].includes('overdue by about'));
  assert.ok(rows[2][2].includes('3 failures in a row') && rows[2][2].includes('last error: timeout at 2030-02-10 05:58 UTC'));
  assert.ok(rows[4][2].includes('overdue by about 35 min'), 'no flags and an interval: derived');
  assert.ok(rows[0][2].includes('120 runs, 2 failures'));
  assert.deepStrictEqual(rows.slice(5).map((x) => [x[0], x[2]]), [['SYNA', 'OK'], ['SYNC', 'STALE'], ['SYND', 'FAILING']]);
  assert.ok(rows[7][3].includes('4 failures in a row') && rows[7][3].includes('last error: no quote'));
  assert.ok(/1 failing/.test(lineText(r)));
  assert.deepStrictEqual(kpiVals(r, 'health', 'Bot reports'), ['ok']);
  assert.deepStrictEqual(kpiVals(r, 'health', 'Last success'), ['2030-02-10 05:58 UTC']);
  assert.deepStrictEqual(kpiVals(r, 'health', 'Jobs'), ['1 ok']);
  const h = roomTexts(r, 'health');
  assert.ok(h.includes('2 overdue · 1 failing · 1 paused'));
  assert.ok(h.includes('v0.0.0-synth · next run 2030-02-10 06:20 UTC'));
  const j = roomTexts(r, 'jobs');
  assert.ok(j.includes('started 2030-02-09 06:00 UTC · scan every 0.5 h'));
  const sc = roomTexts(r, 'scan');
  assert.ok(sc.includes('synthetic scan summary') && sc.includes('schedule') && sc.includes('120') && sc.includes('4 opportunities'));
  // connections are dots with a label; a down one says so in words
  const conn = walk(room(r, 'health')).filter((e) => has(e, 'mk-conn'));
  assert.deepStrictEqual(conn.map((c) => leaves(c).map((e) => e.textContent)), [['bot'], ['scheduler'], ['Kalshi'], ['news (down)'], ['Claude']]);
  assert.deepStrictEqual(conn.map((c) => c.children[0].className), ['mk-dot', 'mk-dot', 'mk-dot', 'mk-dot bad', 'mk-dot']);
});

check('win_rate scale: all values <= 1 are fractions, any value above 1 makes them percents', () => {
  const rates = (stats, today_, daily) => {
    const d = snap(), today = d.endpoints.dashboard.today_performance;
    delete d.endpoints.paper_stats.win_rate; delete today.win_rate;
    Object.assign(d.endpoints.paper_stats, { wins: undefined, losses: undefined }, stats);
    Object.assign(today, { wins: undefined, losses: undefined }, today_);
    d.endpoints.paper_daily.days.forEach((x) => { x.win_rate = daily; });
    const r = draw(d);
    return kpiVals(r, 'desk', 'Win rate').concat(kpiVals(r, 'today', 'Win rate'));
  };
  assert.deepStrictEqual(rates({ win_rate: 0.5 }, { win_rate: 0.25 }, 0.5), ['50%', '25%'], 'fractions');
  assert.deepStrictEqual(rates({ win_rate: 1 }, { win_rate: 0 }, 1), ['100%', '0%'], 'a lone 1 is still a fraction');
  assert.deepStrictEqual(rates({ win_rate: 62.5 }, { win_rate: 40 }, 55), ['62.5%', '40%'], 'percents');
  assert.deepStrictEqual(rates({ win_rate: 0.5 }, { win_rate: 40 }, 0.5), ['0.5%', '40%'], 'one value above 1 anywhere: the rest are percents too');
  assert.deepStrictEqual(rates({ win_rate: '0.5' }, { win_rate: '0.25' }, 0.5), ['50%', '25%'], 'numeric strings');
  assert.deepStrictEqual(rates({}, {}, undefined), ['—', '—'], 'no rate at all is a dash');
  const d = snap(); d.endpoints.paper_stats.win_rate = 99;           // wins and losses (22/18) are exact and win
  assert.deepStrictEqual(kpiVals(draw(d), 'desk', 'Win rate')[0], '55%');
});

check('ids and account numbers never reach the DOM, text, attributes or classes', () => {
  const planted = snap();
  planted.endpoints.broker_portfolio.holdings.push({ asset: 'ACCT12345678XY', quantity: 1, value: 5, account_id: 'CANARY-X' });
  planted.endpoints.broker_portfolio.holdings.push({ asset: 'SYNF', quantity: 1, value: 5, account_number: '555566667777', accountNumber: 'CANARY-Y' });
  planted.endpoints.dashboard.broker.account = { id: 'CANARY-Z', account_number: '999988887777' };
  planted.endpoints.status.jobs[0].account_number = 'CANARY-J';
  planted.endpoints.status.tickers[0].account_id = 'CANARY-T';
  const out = dump(draw(planted));
  ['CANARY', '123456789012', '555566667777', '999988887777', '12345678'].forEach((x) => assert.ok(!out.includes(x), 'leaked ' + x));
  assert.ok(!/account_?(number|id)/i.test(out) && !/CANARY/i.test(out));
  assert.ok(out.includes('ACCT#XY'), 'a long digit run inside a drawn symbol is masked');
  const keyed = snap();
  keyed.endpoints.broker_portfolio.holdings = { '987654321098': { quantity: 1, value: 5 }, SYNK: { quantity: 2, value: 7 } };
  const k = dump(draw(keyed));
  assert.ok(!k.includes('987654321098') && k.includes('SYNK'));
  // the same with the dashboard as the only source
  const dashOnly = snap(); delete dashOnly.endpoints.broker_portfolio;
  assert.ok(!dump(draw(dashOnly)).includes('CANARY'));
});

check('real shapes: a missing number is a dash, never zero', () => {
  const d = snap();
  d.endpoints.paper_stats = {};
  d.endpoints.dashboard.today_performance = {};
  d.endpoints.paper_daily = { days: [{ date: '2030-01-01', daily_pnl: null }, { date: '2030-01-02' }] };
  const r = draw(d);
  assert.deepStrictEqual(kpiVals(r, 'desk', 'Total P&L'), ['—']);
  assert.deepStrictEqual(kpiVals(r, 'desk', 'Closed'), ['—']);
  assert.deepStrictEqual(kpiVals(r, 'desk', 'Avg P&L / trade'), ['—']);
  assert.deepStrictEqual(kpiVals(r, 'today', 'Today P&L'), ['—']);
  assert.deepStrictEqual(kpiVals(r, 'today', 'Trades taken'), ['—']);
  assert.strictEqual(walk(room(r, 'desk')).filter((e) => has(e, 'mk-bar')).length, 0);
  const z = snap(); z.endpoints.paper_stats.total_trades = 0;
  assert.deepStrictEqual(kpiVals(draw(z), 'desk', 'Avg P&L / trade'), ['—'], 'no divide by zero');
  const p = snap(); p.endpoints.broker_portfolio = { account: {}, holdings: [{ asset: 'SYNQ' }] };
  const c = draw(p);
  assert.deepStrictEqual(kpiVals(c, 'crypto', 'Listed holdings (sum)'), ['—']);
  assert.ok(roomTexts(c, 'crypto').filter((x) => x === '—').length >= 2);
});

check('only the dashboard present: rooms degrade, nothing throws', () => {
  const d = snap(); d.endpoints = { dashboard: d.endpoints.dashboard };
  const r = draw(d);
  assert.ok(r.drawn && roomCount(r) === ROOM_COUNT);
  assert.deepStrictEqual(rowsIn(r, 'open').map((x) => rowText(x)[0]), ['SYNC', 'SYNA'], 'open trades from dashboard.open_trades');
  assert.deepStrictEqual(roomTexts(r, 'open').slice(0, 2), ['Open paper trades', '2']);
  assert.ok(roomTexts(r, 'signals').some((x) => /dashboard live signals/.test(x)));
  assert.ok(roomTexts(r, 'sent').includes('Greed'));
  assert.deepStrictEqual(kpiVals(r, 'crypto', 'Portfolio value'), ['$1,250.00']);
  assert.deepStrictEqual(kpiVals(r, 'health', 'Bot reports'), ['ok']);
  assert.ok(roomTexts(r, 'jobs').some((x) => /no per-job health/.test(x)));
  assert.ok(roomTexts(r, 'desk').includes('not in the snapshot'), 'stats say so');
  assert.deepStrictEqual(kpiVals(r, 'today', 'Today P&L'), ['+$12.50']);
});

check('real shapes survive wrong types in every endpoint', () => {
  const junk = [0, 'x', true, [], {}, [null], [1, 'a'], { trades: 5 }, { days: 'x' }, { days: [null, 1, {}] }, { signals: [[]] }, { holdings: 'x' },
    { account: 5, holdings: [{ asset: {} }] }, { jobs: [null, 1], tickers: 'x', last_scan: 5 }, { jobs: [{ id: {}, healthy: {}, interval: {} }] }];
  ENDPOINTS.forEach((ep) => junk.forEach((j) => {
    const d = snap(); d.endpoints[ep] = j;
    const r = draw(d);
    assert.ok(r.drawn && roomCount(r) === ROOM_COUNT, ep + ' ' + JSON.stringify(j));
  }));
});

check('real shapes: hostile text in the new fields is text only', () => {
  const d = snap();
  d.endpoints.status.jobs[0].id = EVIL; d.endpoints.status.jobs[0].last_error = EVIL; d.endpoints.status.tickers[0].symbol = EVIL;
  d.endpoints.status.last_scan.summary = EVIL; d.endpoints.status.last_scan.error = EVIL;
  d.endpoints.sentiment_latest.fg_label = EVIL; d.endpoints.sentiment_latest.market_bias = EVIL;
  d.endpoints.paper_trades.trades[0].symbol = EVIL; d.endpoints.paper_trades.trades[0].exit_reason = EVIL;
  d.endpoints.paper_signals.signals[0].market_bias = EVIL; d.endpoints.broker_portfolio.holdings[0].asset = EVIL;
  const before = created.filter((t) => ['script', 'img', 'iframe'].includes(t)).length;
  const r = draw(d);
  assert.ok(r.drawn && r.texts.some((t) => t.includes('<script>')));
  assert.strictEqual(created.filter((t) => ['script', 'img', 'iframe'].includes(t)).length, before);
});

console.log(pass + ' pass ' + fail + ' fail');
process.exit(fail ? 1 : 0);
