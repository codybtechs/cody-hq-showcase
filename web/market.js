/* Market Stall renderer. Reads the schema-1 snapshot a host-side cron drops at /opt/codyhq/data/market (docs/MARKET.md).
   The snapshot is a raw passthrough of a paper-trading bot's API responses, so nothing here trusts its shape: every
   field is looked up by a list of candidate names (the ALIASES in each room), unknown fields are never drawn (which
   also keeps ids and account numbers out of the page), and a missing field shows a dash, never a zero. A room whose
   endpoint is missing, null or marked {"_error": "..."} says so and the other rooms still draw.
   Like ledger.js, every value reaches the page through textContent or a validated number; this file never builds
   markup from data (tests/market enforces that by source scan and by rendering hostile text through a fake DOM
   that throws on any HTML-injection API). Read-only: there is no control here that sends anything anywhere. */
(function (root) {
  'use strict';

  var SVGNS = 'http://www.w3.org/2000/svg';
  var STALE_MIN = 15;          /* generated_at older than this shows STALE */
  var OVERDUE_FACTOR = 2;      /* a job with a known interval is overdue after this many intervals without a success */
  var LIMITS = { open: 25, trades: 25, signals: 30, days: 30, holdings: 30, jobs: 40, tickers: 40, first: 10 };
  var SHORT = { none: 'no snapshot yet', invalid: 'snapshot unreadable', error: 'could not load' };   /* for the chalkboard */
  var MSG = {
    none: 'no market snapshot yet: the host cron has not written one (docs/MARKET.md)',
    invalid: 'the market snapshot is unreadable or from a different version: check the host cron output',
    error: 'could not load the market snapshot: check the connection and press Refresh'
  };

  /* ---- tiny DOM helpers ---- */
  function el(doc, tag, cls, text) {
    var e = doc.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = String(text);
    return e;
  }
  function sv(doc, tag, attrs) {
    var e = doc.createElementNS(SVGNS, tag);
    Object.keys(attrs || {}).forEach(function (k) { e.setAttribute(k, String(attrs[k])); });
    return e;
  }
  function clear(node) { node.textContent = ''; }

  /* ---- defensive readers ---- */
  function isMap(x) { return !!x && typeof x === 'object' && !Array.isArray(x); }
  function has(o, k) { return Object.prototype.hasOwnProperty.call(o, k); }

  /* First present (not null) value among candidate names; undefined when none. */
  function pick(o, names) {
    if (!isMap(o)) return undefined;
    for (var j = 0; j < names.length; j++) {
      if (has(o, names[j]) && o[names[j]] !== null && o[names[j]] !== undefined) return o[names[j]];
    }
    return undefined;
  }
  /* The same over several objects, first object wins. */
  function pickAny(list, names) {
    for (var i = 0; i < list.length; i++) {
      var v = pick(list[i], names);
      if (v !== undefined) return v;
    }
    return undefined;
  }
  /* A finite number, or null. Never 0 for "missing": null, '', booleans and junk are all null. */
  function numOrNull(v) {
    if (typeof v === 'number') return isFinite(v) ? v : null;
    if (typeof v === 'string' && v.trim() !== '') { var n = Number(v); return isFinite(n) ? n : null; }
    return null;
  }
  function str(v, max) {
    if (typeof v === 'number' && isFinite(v)) v = String(v);
    if (typeof v === 'boolean') v = v ? 'yes' : 'no';
    if (typeof v !== 'string') return '';
    v = v.replace(/\s+/g, ' ').trim().replace(/\d{8,}/g, '#');     /* never let an account-number-like run reach the page */
    max = max || 80;
    return v.length > max ? v.slice(0, max - 1) + '…' : v;
  }
  function group3(n) { return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ','); }
  function dollars(v, signed) {
    var n = numOrNull(v);
    if (n === null) return '—';
    if (Math.abs(n) >= 1e12) return (n < 0 ? '-' : '') + '$' + Math.abs(n).toExponential(3);
    var c = Math.round(Math.abs(n) * 100), cents = String(c % 100);
    if (cents.length < 2) cents = '0' + cents;
    var sign = c === 0 ? '' : (n < 0 ? '-' : (signed ? '+' : ''));
    return sign + '$' + group3(Math.floor(c / 100)) + '.' + cents;
  }
  /* Quantities and prices: units are the bot's own, so no symbol; trim trailing zeros. */
  function plain(v, places) {
    var n = numOrNull(v);
    if (n === null) return '—';
    if (Math.abs(n) >= 1e12) return n.toExponential(3);
    var s = n.toFixed(places === undefined ? 4 : places);
    if (s.indexOf('.') >= 0) s = s.replace(/\.?0+$/, '');      /* never strip the zeros of a whole number */
    if (s === '-0') s = '0';
    var neg = s.charAt(0) === '-';
    var parts = (neg ? s.slice(1) : s).split('.');
    return (neg ? '-' : '') + group3(parts[0]) + (parts[1] ? '.' + parts[1] : '');
  }
  function percent(frac) {
    var n = numOrNull(frac);
    return n === null ? '—' : (Math.round(n * 1000) / 10) + '%';
  }
  /* Epoch seconds or milliseconds, numeric strings and ISO strings -> ms, or null. */
  function toMs(v) {
    var ms = null;
    if (typeof v === 'string' && /^\s*\d+(\.\d+)?\s*$/.test(v)) v = Number(v);
    if (typeof v === 'number' && isFinite(v)) ms = v < 1e11 ? v * 1000 : v;
    else if (typeof v === 'string' && v.trim() !== '') { var p = Date.parse(v); ms = isFinite(p) ? p : null; }
    return ms !== null && ms >= 0 && ms < 4.2e12 ? ms : null;      /* 1970..2103: anything else is junk here */
  }
  /* Always UTC, to the minute. Unparseable text is shown as text rather than hidden. */
  function fmtTs(v) {
    var ms = toMs(v);
    if (ms === null) return str(v, 16) || '—';
    return new Date(ms).toISOString().slice(0, 16).replace('T', ' ') + ' UTC';
  }
  function ageText(min) {
    if (min < 1) return 'under 1 min';
    if (min < 120) return Math.floor(min) + ' min';
    if (min < 2880) return Math.floor(min / 60) + ' h';
    return Math.floor(min / 1440) + ' d';
  }
  function signClass(v) {
    var n = numOrNull(v);
    return n === null || n === 0 ? '' : (n > 0 ? ' pos' : ' neg');
  }

  var WRAP = ['trades', 'days', 'signals', 'holdings', 'jobs', 'tickers', 'items', 'data', 'results', 'rows', 'positions'];
  /* Rows of an endpoint: an array, a wrapper holding one array, or a map of objects (key kept as _key). */
  function rowsOf(v) {
    var out = [];
    if (Array.isArray(v)) return v.filter(isMap);
    if (!isMap(v)) return out;
    for (var i = 0; i < WRAP.length; i++) if (Array.isArray(v[WRAP[i]])) return v[WRAP[i]].filter(isMap);
    Object.keys(v).forEach(function (k) {
      if (isMap(v[k])) { var r = {}; Object.keys(v[k]).forEach(function (x) { r[x] = v[k][x]; }); r._key = k; out.push(r); }
    });
    return out;
  }
  /* Newest first when every row has a usable time; otherwise the order the bot gave. */
  function newestFirst(rows, timeOf) {
    var keyed = rows.map(function (r, i) { return { r: r, t: toMs(timeOf(r)), i: i }; });
    if (!keyed.length || keyed.some(function (k) { return k.t === null; })) return rows;
    keyed.sort(function (a, b) { return (b.t - a.t) || (a.i - b.i); });
    return keyed.map(function (k) { return k.r; });
  }

  /* ---- endpoint access ---- */
  function valid(d) {
    return isMap(d) && d.schema === 1 && isMap(d.endpoints);
  }
  /* -> { state: 'ok' | 'missing' | 'error', value, error }. {"_error": "msg"} is the cron's marker for a failed fetch. */
  function endpoint(data, name) {
    var v = valid(data) && has(data.endpoints, name) ? data.endpoints[name] : undefined;
    if (v === undefined || v === null) return { state: 'missing', value: null, error: '' };
    if (isMap(v) && typeof v._error === 'string') return { state: 'error', value: null, error: str(v._error, 120) };
    return { state: 'ok', value: v, error: '' };
  }
  function freshness(data, now) {
    var ms = valid(data) ? toMs(data.generated_at) : null;
    if (ms === null) return { ms: null, ageMin: null, stale: true };
    var age = Math.max(0, (now - ms) / 60000);
    return { ms: ms, ageMin: age, stale: age > STALE_MIN };
  }

  /* ---- icons (inline SVG, decorative) ---- */
  function icon(doc, name) {
    var s = sv(doc, 'svg', { viewBox: '0 0 24 24', width: 20, height: 20, 'aria-hidden': 'true', 'class': 'ico' });
    var line = function (d) {
      return { d: d, fill: 'none', stroke: 'currentColor', 'stroke-width': 2, 'stroke-linecap': 'round',
               'stroke-linejoin': 'round' };
    };
    var shapes = {
      stall: [['path', { d: 'M3 9l2-5h14l2 5zM5 9v11h14V9M9 20v-6h6v6', fill: 'currentColor', opacity: '.85' }],
              ['path', { d: 'M3 9c0 2 3 2 3 0 0 2 3 2 3 0 0 2 3 2 3 0 0 2 3 2 3 0 0 2 3 2 3 0', stroke: 'var(--surface)',
                         'stroke-width': 1.2, fill: 'none' }]],
      chart: [['path', line('M4 20V10M10 20V4M16 20v-8M22 20H2')]],
      signal: [['path', line('M3 12h4l3-8 4 16 3-8h4')]],
      gauge: [['path', line('M4 17a8 8 0 1 1 16 0M12 17l4-5')]],
      coin: [['circle', { cx: 12, cy: 12, r: 9, fill: 'currentColor', opacity: '.85' }],
             ['path', { d: 'M12 7v10M9.5 9.5h4M9.5 14.5h4.5', stroke: 'var(--surface)', 'stroke-width': 1.5, fill: 'none' }]],
      pulse: [['path', line('M12 21s-8-5-8-11a4.5 4.5 0 0 1 8-2.8A4.5 4.5 0 0 1 20 10c0 6-8 11-8 11z')]]
    };
    (shapes[name] || shapes.coin).forEach(function (sh) { s.appendChild(sv(doc, sh[0], sh[1])); });
    return s;
  }
  function section(doc, id, iconName, title, extra) {
    var s = el(doc, 'section', 'lsec lsec-mk-' + id);
    var h = el(doc, 'header', 'lsec-head');
    h.appendChild(icon(doc, iconName));
    h.appendChild(el(doc, 'h3', null, title));
    if (extra) h.appendChild(extra);
    s.appendChild(h);
    return s;
  }
  function note(doc, text, cls) { return el(doc, 'p', cls || 'led-empty', text); }
  /* Why a room is empty: the endpoint is missing, failed on the host, or simply has nothing in it. */
  function emptyNote(doc, ep, nothing) {
    if (ep.state === 'error') return note(doc, 'the host could not fetch this: ' + (ep.error || 'no detail'), 'led-empty err');
    if (ep.state === 'missing') return note(doc, 'not in the snapshot');
    return note(doc, nothing);
  }

  function kpi(doc, label, value, cls) {
    var t = el(doc, 'div', 'kpi');
    t.appendChild(el(doc, 'small', null, label));
    t.appendChild(el(doc, 'strong', cls || '', value));
    return t;
  }
  /* One list row: title (+ chips) on the left, a value on the right, a muted line of details underneath. A chip is a string or
     { text, cls } (cls is one of this file's own class names, never data). */
  function listRow(doc, title, chips, valueText, valueCls, metaParts, metaCls) {
    var li = el(doc, 'li', 'mk-row');
    var head = el(doc, 'span', 'mk-title');
    head.appendChild(el(doc, 'span', 'mname', title || '—'));
    (Array.isArray(chips) ? chips : [chips]).forEach(function (c) {
      if (c && typeof c === 'object') head.appendChild(el(doc, 'span', 'chip ' + c.cls, c.text));
      else if (c) head.appendChild(el(doc, 'span', 'chip', c));
    });
    li.appendChild(head);
    li.appendChild(el(doc, 'span', valueCls || 'mk-val', valueText === undefined ? '' : valueText));
    var meta = metaParts.filter(function (p) { return p; }).join(' · ');
    if (meta) li.appendChild(el(doc, 'small', 'mk-meta' + (metaCls ? ' ' + metaCls : ''), meta));
    return li;
  }
  function tradeTitle(r) { return str(pick(r, ['symbol', 'market', 'ticker', 'market_ticker', 'title', 'event', '_key'])); }

  /* ---- strategy names ----
     strategy_id is only ever a small whole number here: it is the key into dashboard.strategy_today (which carries the
     name) and, failing that, the "N" of "strategy N". Anything else in that field (an account-number-like value, text)
     is ignored, not drawn. */
  var STRAT_ID = ['strategy_id'];
  var STRAT_NAME = ['name', 'strategy_name', 'strategy'];
  function stratId(r) {
    var v = pick(r, STRAT_ID);
    if (typeof v === 'number') return isFinite(v) && v >= 0 && v <= 9999 && Math.floor(v) === v ? String(v) : '';
    return typeof v === 'string' && /^\d{1,4}$/.test(v.trim()) ? v.trim() : '';
  }
  function stratLabel(r, names) {
    var id = stratId(r);
    if (id && has(names, id)) return names[id];
    var own = str(pick(r, ['strategy_name', 'strategy', 'model']), 30);
    return own || (id ? 'strategy ' + id : '');
  }

  /* ---- collapsed sections ---- */
  /* A <details> card, closed by default, with the count in its summary. -> { d, body }. */
  function det(doc, id, title, count, badge) {
    var d = el(doc, 'details', 'mk-det lsec lsec-mk-' + id), sm = el(doc, 'summary', 'mk-sum');
    sm.appendChild(el(doc, 'span', 'mk-sum-t', title));
    if (count !== undefined && count !== null) sm.appendChild(el(doc, 'span', 'mk-sum-n', count));
    if (badge) sm.appendChild(el(doc, 'span', 'chip mk-stale-open', badge));
    d.appendChild(sm);
    var body = el(doc, 'div', 'mk-det-body');
    d.appendChild(body);
    return { d: d, body: body };
  }
  /* The first `first` rows, then the rest behind a "show N more" <details> (no script: the browser toggles it). */
  function moreList(doc, rows, draw, first) {
    var wrap = el(doc, 'div', 'mk-list'), ol = el(doc, 'ol', 'mk-rows');
    rows.slice(0, first).forEach(function (r) { ol.appendChild(draw(r)); });
    wrap.appendChild(ol);
    if (rows.length > first) {
      var more = el(doc, 'details', 'mk-more'), ol2 = el(doc, 'ol', 'mk-rows');
      more.appendChild(el(doc, 'summary', 'mk-more-sum', 'show ' + (rows.length - first) + ' more'));
      rows.slice(first).forEach(function (r) { ol2.appendChild(draw(r)); });
      more.appendChild(ol2);
      wrap.appendChild(more);
    }
    return wrap;
  }
  /* A count for a summary: the number when the endpoint is there, a dash when it is not. */
  function cnt(n, ep) { return n ? String(n) : (ep && ep.state !== 'ok' ? '—' : '0'); }

  /* ---- Paper Desk ---- */
  /* Field names: the bot's real ones first, the older guesses after them as fallbacks. */
  var P_DAILY = ['daily_pnl', 'pnl', 'realized_pnl', 'net_pnl', 'profit', 'result_usd'];
  var P_OPEN = ['unrealized_pnl', 'current_pnl', 'result_usd', 'pnl'];
  var P_CLOSED = ['result_usd', 'realized_pnl', 'pnl', 'net_pnl', 'profit', 'profit_loss', 'daily_pnl'];
  var RATE = ['win_rate', 'winrate', 'win_pct'];
  var SIDE = ['direction', 'side', 'position', 'action'];
  var QTY = ['shares', 'quantity', 'qty', 'contracts', 'count', 'size'];
  var ENTRY = ['entry_price', 'price', 'avg_price', 'entry'];
  var EXIT = ['exit_price', 'close_price', 'settle_price'];
  var OPENED = ['entry_time', 'opened_at', 'created_at', 'timestamp', 'ts', 'time'];
  var CLOSED = ['exit_time', 'closed_at', 'settled_at', 'closed', 'timestamp', 'ts', 'created_at'];

  /* win_rate scale is not known: when every value in the snapshot is <= 1 they are fractions, otherwise percents. */
  function rateScale(list) {
    var n = list.map(numOrNull).filter(function (x) { return x !== null; });
    return n.length > 0 && n.every(function (x) { return x <= 1; });
  }
  /* -> percent number or null. Wins and losses, when both are given, are exact and win over the stored rate. */
  function ratePct(raw, wins, losses, fractional) {
    var w = numOrNull(wins), l = numOrNull(losses), r = numOrNull(raw);
    if (w !== null && l !== null && w + l > 0) return w / (w + l) * 100;
    return r === null ? null : (fractional ? r * 100 : r);
  }
  function pctText(p) { return p === null ? '—' : (Math.round(p * 10) / 10) + '%'; }

  function dailyRows(v) {
    var rows = rowsOf(v), out = [];
    if (rows.some(function (r) { return pick(r, P_DAILY) !== undefined; })) {
      return rows.map(function (r) {
        return { date: pick(r, ['date', 'day', 'd', '_key']), pnl: numOrNull(pick(r, P_DAILY)), rate: pick(r, RATE) };
      });
    }
    if (isMap(v)) Object.keys(v).forEach(function (k) { if (numOrNull(v[k]) !== null) out.push({ date: k, pnl: numOrNull(v[k]) }); });
    return out;
  }

  function pnlChart(doc, rows) {
    var W = rows.length * 12, H = 120, pad = 6, vals = rows.map(function (r) { return r.pnl; });
    var hi = Math.max.apply(null, vals.concat([0])), lo = Math.min.apply(null, vals.concat([0])), span = (hi - lo) || 1;
    var y = function (v) { return pad + (hi - v) / span * (H - 2 * pad); };
    var svg = sv(doc, 'svg', { viewBox: '0 0 ' + W + ' ' + H, role: 'img', 'class': 'mk-pnl-svg', preserveAspectRatio: 'none',
                               'aria-label': 'Daily paper P&L, ' + rows.length + ' days' });
    svg.appendChild(sv(doc, 'line', { x1: 0, x2: W, y1: y(0).toFixed(1), y2: y(0).toFixed(1), 'class': 'trend-zero' }));
    rows.forEach(function (r, i) {
      var top = r.pnl >= 0 ? y(r.pnl) : y(0), h = Math.abs(y(r.pnl) - y(0));
      if (r.pnl !== 0 && h < 1) h = 1;
      svg.appendChild(sv(doc, 'rect', { x: i * 12 + 2, y: top.toFixed(1), width: 8, height: h.toFixed(1),
                                        'class': 'mk-bar ' + (r.pnl >= 0 ? 'up' : 'down') }));
    });
    return svg;
  }

  /* An open trade older than this (at snapshot time) is flagged STALE OPEN. */
  var DAY_MS = 86400000;
  /* Whole days a trade has been open at refMs, or null when it is not older than 24 h (or has no readable entry time). */
  function staleDays(r, refMs) {
    var ms = toMs(pick(r, OPENED));
    if (ms === null || refMs === null) return null;
    var age = refMs - ms;
    return age > DAY_MS ? Math.max(1, Math.floor(age / DAY_MS)) : null;
  }
  function listShape(v) {
    if (Array.isArray(v)) return true;
    return isMap(v) && WRAP.some(function (k) { return Array.isArray(v[k]); });
  }

  /* Everything the rooms share, computed once: open trades and their count, stale opens, strategy names, rate scale. */
  function buildModel(data, fresh, now) {
    var dash = endpoint(data, 'dashboard'), stats = endpoint(data, 'paper_stats'), status = endpoint(data, 'status');
    var open = endpoint(data, 'paper_trades_open'), daily = endpoint(data, 'paper_daily');
    var dv = isMap(dash.value) ? dash.value : {};
    var today = isMap(dv.today_performance) ? dv.today_performance : null;
    var names = {};
    rowsOf(dv.strategy_today).forEach(function (r) {
      var id = stratId(r), n = str(pick(r, STRAT_NAME), 40);
      if (id && n) names[id] = n;
    });
    var openRows = rowsOf(open.value);
    if (!openRows.length) openRows = rowsOf(dv.open_trades);
    /* The open count comes from the open trades list. The bot's own open_positions number is only a fallback when no list
       came at all (it has been seen reading 0 beside a list of open trades). */
    var listed = listShape(open.value) || listShape(dv.open_trades);
    var openCount = openRows.length ? openRows.length : listed ? 0 : numOrNull(pickAny([stats.value, status.value], ['open_positions', 'open_trades', 'open']));
    var ref = fresh.ms !== null ? fresh.ms : now;
    var staleOpen = openRows.filter(function (r) { return staleDays(r, ref) !== null; }).length;
    var dayRows = dailyRows(daily.value);
    var fractional = rateScale([pick(stats.value, RATE), today ? pick(today, RATE) : null].concat(dayRows.map(function (r) { return r.rate; })));
    return { dash: dash, dv: dv, stats: stats, status: status, open: open, daily: daily, today: today, names: names, openRows: openRows,
             openCount: openCount, staleOpen: staleOpen, ref: ref, dayRows: dayRows, fractional: fractional };
  }

  function tradeRow(doc, r, open, m) {
    var p = pick(r, open ? P_OPEN : P_CLOSED), qty = pick(r, QTY), entry = pick(r, ENTRY), when = pick(r, open ? OPENED : CLOSED);
    var exit = pick(r, EXIT), pctv = pick(r, ['result_pct']), sd = open ? staleDays(r, m.ref) : null, strat = stratLabel(r, m.names);
    return listRow(doc, tradeTitle(r), [str(pick(r, SIDE), 12), strat ? { text: strat, cls: 'mk-strat' } : '',
        sd === null ? '' : { text: 'STALE OPEN · ' + sd + ' d', cls: 'mk-stale-open' }],
      p === undefined ? '' : dollars(p, true), 'amt mk-val' + signClass(p),
      [qty === undefined ? '' : plain(qty, 4) + ' ×', entry === undefined ? '' : 'entry ' + plain(entry),
        open || exit === undefined ? '' : 'exit ' + plain(exit),
        open || numOrNull(pctv) === null ? '' : plain(pctv, 2) + '%',
        open ? '' : str(pick(r, ['exit_reason', 'result', 'outcome', 'status']), 24),
        when === undefined ? '' : fmtTs(when)]);
  }

  /* ---- Paper Desk: headline tiles and the daily chart. The long lists are the collapsed sections below it. ---- */
  function paperDesk(doc, data, m) {
    var s = section(doc, 'desk', 'chart', 'Paper Desk');
    s.appendChild(note(doc, 'Paper trading only: no real order is placed by anything on this page.', 'lnote'));
    if (m.stats.state === 'ok') {
      var k = el(doc, 'div', 'kpis mk-kpis');
      var total = pick(m.stats.value, ['total_pnl', 'pnl', 'net_pnl', 'realized_pnl', 'total_profit', 'profit']);
      var trades = pick(m.stats.value, ['total_trades', 'trades', 'trade_count', 'n_trades', 'closed_trades']);
      var tn = numOrNull(trades), tp = numOrNull(total);
      var avg = tp !== null && tn !== null && tn > 0 ? tp / tn : null;
      k.appendChild(kpi(doc, 'Total P&L', dollars(total, true), 'amt' + signClass(total)));
      k.appendChild(kpi(doc, 'Win rate', pctText(ratePct(pick(m.stats.value, RATE), pick(m.stats.value, ['wins', 'winning_trades', 'won']),
        pick(m.stats.value, ['losses', 'losing_trades', 'lost']), m.fractional))));
      /* total_trades counts the open trades too, so closed = total minus the open list; no open count, no number */
      var closed = tn !== null && m.openCount !== null ? Math.max(0, tn - m.openCount) : null;
      k.appendChild(kpi(doc, 'Closed', plain(closed, 0)));
      k.appendChild(kpi(doc, 'Avg P&L / trade', dollars(avg, true), 'amt' + signClass(avg)));
      var openTile = kpi(doc, 'Open', plain(m.openCount, 0));
      if (m.staleOpen) openTile.appendChild(el(doc, 'small', 'delta', m.staleOpen + ' stale'));
      k.appendChild(openTile);
      var bal = pickAny([m.stats.value, m.dv], ['balance', 'equity', 'bankroll', 'account_value', 'paper_balance']);
      if (bal !== undefined) k.appendChild(kpi(doc, 'Paper balance', dollars(bal), 'amt'));
      s.appendChild(k);
      /* only when the bot sends them; never derived */
      var aw = pick(m.stats.value, ['avg_win', 'average_win', 'avg_winner']), al = pick(m.stats.value, ['avg_loss', 'average_loss', 'avg_loser']);
      if (numOrNull(aw) !== null || numOrNull(al) !== null) {
        var wl = el(doc, 'p', 'lleg');
        wl.appendChild(el(doc, 'span', 'key', 'avg win'));
        wl.appendChild(el(doc, 'span', 'amt' + signClass(aw), dollars(aw, true)));
        wl.appendChild(el(doc, 'span', 'key', 'avg loss'));
        wl.appendChild(el(doc, 'span', 'amt' + signClass(al), dollars(al, true)));
        s.appendChild(wl);
      }
    } else {
      s.appendChild(emptyNote(doc, m.stats, 'no stats'));
    }

    s.appendChild(el(doc, 'h4', 'mk-sub', 'Daily P&L · last ' + LIMITS.days + ' days'));
    var days = m.dayRows.filter(function (r) { return r.pnl !== null; });
    if (days.every(function (r) { return toMs(r.date) !== null; })) days.sort(function (a, b) { return toMs(a.date) - toMs(b.date); });
    days = days.slice(-LIMITS.days);
    if (!days.length) {
      s.appendChild(emptyNote(doc, m.daily, 'no daily P&L recorded yet'));
    } else {
      s.appendChild(pnlChart(doc, days));
      var best = days.reduce(function (a, r) { return r.pnl > a.pnl ? r : a; }, days[0]);
      var worst = days.reduce(function (a, r) { return r.pnl < a.pnl ? r : a; }, days[0]);
      var sum = days.reduce(function (a, r) { return a + r.pnl; }, 0);
      var leg = el(doc, 'p', 'lleg');
      leg.appendChild(el(doc, 'span', 'key', days.length + (days.length === 1 ? ' day' : ' days')));
      leg.appendChild(el(doc, 'span', 'key', 'sum'));
      leg.appendChild(el(doc, 'span', 'amt' + signClass(sum), dollars(sum, true)));
      leg.appendChild(el(doc, 'span', 'key', 'best ' + str(best.date, 10)));
      leg.appendChild(el(doc, 'span', 'amt' + signClass(best.pnl), dollars(best.pnl, true)));
      leg.appendChild(el(doc, 'span', 'key', 'worst ' + str(worst.date, 10)));
      leg.appendChild(el(doc, 'span', 'amt' + signClass(worst.pnl), dollars(worst.pnl, true)));
      s.appendChild(leg);
    }
    return s;
  }

  /* ---- right rail: today ---- */
  function todayRail(doc, data, m) {
    var s = section(doc, 'today', 'signal', 'Today');
    var today = m.today;
    if (!today) { s.appendChild(emptyNote(doc, m.dash, 'no figures for today')); return s; }
    var tk = el(doc, 'div', 'kpis mk-kpis'), tp = pick(today, ['total_pnl', 'pnl']);
    tk.appendChild(kpi(doc, 'Today P&L', dollars(tp, true), 'amt' + signClass(tp)));
    tk.appendChild(kpi(doc, 'Trades taken', plain(pick(today, ['trades_taken', 'trades']), 0)));
    tk.appendChild(kpi(doc, 'Win rate', pctText(ratePct(pick(today, RATE), pick(today, ['wins']), pick(today, ['losses']), m.fractional))));
    [['Best trade', 'best_trade'], ['Worst trade', 'worst_trade']].forEach(function (b) {
      var t = isMap(today[b[1]]) ? today[b[1]] : null, v = t ? pick(t, ['pnl', 'result_usd']) : undefined;
      if (v !== undefined) tk.appendChild(kpi(doc, b[0], (str(pick(t, ['symbol']), 16) + ' ' + dollars(v, true)).trim(), 'amt' + signClass(v)));
    });
    s.appendChild(tk);
    return s;
  }

  /* ---- collapsed sections of the main column ---- */
  /* stale ones first (they need a look), then newest first; a stable sort keeps the bot's order when times are unusable */
  function openOrdered(m) {
    var ordered = newestFirst(m.openRows, function (r) { return pick(r, OPENED); }).map(function (r, i) { return { r: r, i: i, st: staleDays(r, m.ref) !== null }; });
    ordered.sort(function (a, b) { return (b.st - a.st) || (a.i - b.i); });
    return ordered.map(function (o) { return o.r; });
  }
  function openDet(doc, data, m) {
    var rows = m.openRows;
    var x = det(doc, 'open', 'Open paper trades', m.openCount === null ? cnt(0, m.open) : String(m.openCount),
      m.staleOpen ? m.staleOpen + ' STALE OPEN' : '');
    if (!rows.length) { x.body.appendChild(emptyNote(doc, m.open, 'no open paper trades')); return x.d; }
    var ol = el(doc, 'ol', 'mk-rows');
    openOrdered(m).slice(0, LIMITS.open).forEach(function (r) { ol.appendChild(tradeRow(doc, r, true, m)); });
    x.body.appendChild(ol);
    if (rows.length > LIMITS.open) x.body.appendChild(note(doc, 'showing ' + LIMITS.open + ' of ' + rows.length, 'lnote'));
    return x.d;
  }
  function recentDet(doc, data, m) {
    var done = endpoint(data, 'paper_trades'), rows = rowsOf(done.value);
    var x = det(doc, 'trades', 'Recent trades', cnt(rows.length, done));
    if (!rows.length) { x.body.appendChild(emptyNote(doc, done, 'no closed paper trades yet')); return x.d; }
    var shown = newestFirst(rows, function (r) { return pick(r, CLOSED); }).slice(0, LIMITS.trades);
    x.body.appendChild(moreList(doc, shown, function (r) { return tradeRow(doc, r, false, m); }, LIMITS.first));
    if (rows.length > LIMITS.trades) x.body.appendChild(note(doc, 'showing ' + LIMITS.trades + ' of ' + rows.length, 'lnote'));
    return x.d;
  }
  /* Signal board: the same signal shows twice when two strategies take it; the strategy chip tells the rows apart. */
  function signalDet(doc, data, m) {
    var sg = signalRows(data, m), ep = sg.ep, rows = sg.rows, from = sg.from, TIME = SIG_TIME;
    var x = det(doc, 'signals', 'Signal board', cnt(rows.length, ep));
    if (!rows.length) { x.body.appendChild(emptyNote(doc, ep, 'no signals recorded yet')); return x.d; }
    var shown = newestFirst(rows, function (r) { return pick(r, TIME); }).slice(0, LIMITS.signals);
    x.body.appendChild(moreList(doc, shown, function (r) {
      var strength = pick(r, ['composite', 'strength', 'score', 'confidence', 'edge']), when = pick(r, TIME), vix = pick(r, ['vix']);
      var strat = stratLabel(r, m.names), bias = str(pick(r, ['market_bias']), 20);
      return listRow(doc, tradeTitle(r), [str(pick(r, ['signal', 'direction', 'side', 'action', 'type']), 14), strat ? { text: strat, cls: 'mk-strat' } : ''],
        strength === undefined ? '' : plain(strength, 3), 'mk-val', [
          when === undefined ? '' : fmtTs(when), str(pick(r, ['reason', 'source', 'note']), 60), bias ? 'bias ' + bias : '',
          pick(r, ['is_choppy']) === true ? 'choppy' : '', vix === undefined ? '' : 'vix ' + plain(vix, 2)]);
    }, LIMITS.first));
    x.body.appendChild(note(doc, (rows.length > LIMITS.signals ? 'showing the latest ' + LIMITS.signals + ' of ' + rows.length :
      rows.length + (rows.length === 1 ? ' signal' : ' signals')) + (from ? ' (from ' + from + ')' : ''), 'lnote'));
    return x.d;
  }
  function strategyDet(doc, data, m) {
    var rows = rowsOf(m.dv.strategy_today);
    var x = det(doc, 'strat', 'Strategy breakdown', cnt(rows.length, m.dash));
    if (!rows.length) { x.body.appendChild(emptyNote(doc, m.dash, 'no per-strategy figures')); return x.d; }
    x.body.appendChild(note(doc, 'Today, per strategy.', 'lnote'));
    var sl = el(doc, 'ol', 'mk-rows');
    rows.slice(0, LIMITS.jobs).forEach(function (r) {
      var sp = pick(r, ['pnl', 'daily_pnl']);
      sl.appendChild(listRow(doc, str(pick(r, STRAT_NAME), 40) || (stratId(r) ? 'strategy ' + stratId(r) : '—'), '', sp === undefined ? '' : dollars(sp, true),
        'amt mk-val' + signClass(sp), [plain(pick(r, ['wins']), 0) + ' W · ' + plain(pick(r, ['losses']), 0) + ' L']));
    });
    x.body.appendChild(sl);
    return x.d;
  }


  /* ---- Sentiment ---- */
  function sentimentItems(v) {
    var one = function (o, name) {
      return { name: name || '', score: pick(o, ['score', 'value', 'sentiment', 'sentiment_score', 'index', 'compound', 'fear_greed']),
               label: pick(o, ['label', 'classification', 'value_classification', 'mood', 'rating', 'sentiment_label']),
               when: pick(o, ['timestamp', 'ts', 'updated_at', 'created_at', 'as_of', 'time', 'date']),
               source: pick(o, ['source', 'provider']) };
    };
    if (!isMap(v)) return [];
    var top = one(v);
    if (numOrNull(top.score) !== null || str(top.label)) return [top];
    var out = [];
    Object.keys(v).forEach(function (k) {
      if (!isMap(v[k])) return;
      var it = one(v[k], k);
      if (numOrNull(it.score) !== null || str(it.label)) out.push(it);
    });
    return out;
  }
  function sentiment(doc, data) {
    var s = section(doc, 'sent', 'gauge', 'Sentiment');
    var ep = endpoint(data, 'sentiment_latest'), dash = endpoint(data, 'dashboard');
    var v = ep.state === 'ok' ? ep.value : (isMap(dash.value) && isMap(dash.value.sentiment) ? dash.value.sentiment : null);
    if (v === null) { s.appendChild(emptyNote(doc, ep, 'no sentiment reading')); return s; }
    /* the bot's own fields */
    var cards = [['Fear & Greed', pick(v, ['fg_value']), pick(v, ['fg_label']), 3], ['VIX', pick(v, ['vix']), pick(v, ['vix_label']), 2],
                 ['BTC momentum', pick(v, ['btc_momentum']), undefined, 3], ['SPY momentum', pick(v, ['spy_momentum']), undefined, 3]]
      .filter(function (c) { return numOrNull(c[1]) !== null || str(c[2]); });
    var bias = str(pick(v, ['market_bias']), 24), when = pick(v, ['timestamp', 'ts', 'updated_at', 'as_of', 'time', 'date']);
    if (cards.length || bias) {
      var k = el(doc, 'div', 'kpis mk-kpis');
      cards.forEach(function (c) {
        var t = kpi(doc, c[0], numOrNull(c[1]) === null ? '—' : plain(c[1], c[3]));
        if (str(c[2], 40)) t.appendChild(el(doc, 'span', 'mk-label', str(c[2], 40)));
        k.appendChild(t);
      });
      if (bias) k.appendChild(kpi(doc, 'Market bias', bias));
      s.appendChild(k);
      if (when !== undefined) s.appendChild(note(doc, 'as of ' + fmtTs(when), 'lnote'));
      return s;
    }
    var items = sentimentItems(v);
    if (!items.length) { s.appendChild(note(doc, 'the sentiment payload had no fields this page recognises (score, label)')); return s; }
    items.slice(0, 12).forEach(function (it) {
      var card = el(doc, 'div', 'kpi mk-sent');
      card.appendChild(el(doc, 'small', null, it.name ? str(it.name, 30) : 'Latest reading'));
      card.appendChild(el(doc, 'strong', null, numOrNull(it.score) === null ? '—' : plain(it.score, 3)));
      if (str(it.label, 40)) card.appendChild(el(doc, 'span', 'mk-label', str(it.label, 40)));
      var meta = [it.when === undefined ? '' : fmtTs(it.when), str(it.source, 30)].filter(function (x) { return x; }).join(' · ');
      if (meta) card.appendChild(el(doc, 'small', 'mk-meta', meta));
      s.appendChild(card);
    });
    s.appendChild(note(doc, 'The scale is the source\'s own (not normalised here), so read the score with its label.', 'lnote'));
    return s;
  }

  /* ---- Crypto Holdings (read-only) ---- */
  function holdingRows(v) {
    if (Array.isArray(v)) return rowsOf(v);
    if (!isMap(v)) return [];
    var keys = ['holdings', 'positions', 'crypto', 'assets', 'coins', 'results'];
    for (var i = 0; i < keys.length; i++) {
      if (has(v, keys[i]) && (Array.isArray(v[keys[i]]) || isMap(v[keys[i]]))) {
        var rows = rowsOf(v[keys[i]]);
        if (rows.length) return rows;
      }
    }
    return [];
  }
  /* Only the fields named below are ever read. Ids and account numbers (id, account_id, account_number, ...) are not in any
     list, so they cannot reach the page; str() also masks any run of 8 or more digits in text that is drawn. */
  function portfolioModel(data) {
    var ep = endpoint(data, 'broker_portfolio'), dash = endpoint(data, 'dashboard');
    var v = ep.state === 'ok' ? ep.value : (isMap(dash.value) && isMap(dash.value.broker) ? dash.value.broker : null);
    if (v === null) return { ep: ep, v: null, rows: [] };
    var acct = isMap(v) && isMap(v.account) ? v.account : null, both = [v, acct];
    var rows = holdingRows(v).map(function (r) {
      return { sym: str(pick(r, ['asset', 'symbol', 'currency', 'code', 'asset_code', 'ticker', 'name', '_key']), 20),
               value: numOrNull(pick(r, ['value', 'value_usd', 'market_value', 'equity', 'total_value', 'current_value'])) };
    });
    var listed = rows.reduce(function (a, r) { return a + (r.value === null ? 0 : r.value); }, 0);
    var total = pickAny(both, ['portfolio_value', 'total_value', 'total_equity', 'equity', 'market_value', 'crypto_value']);
    var totalN = numOrNull(total);
    /* share of the portfolio value shown above; of the listed holdings when the payload has no total */
    var base = totalN !== null && totalN > 0 ? totalN : listed;
    rows.sort(function (a, b) { return (b.value === null ? -1 : b.value) - (a.value === null ? -1 : a.value); });
    rows.forEach(function (r) { r.share = r.value !== null && base > 0 ? r.value / base : null; });
    return { ep: ep, v: v, acct: acct, rows: rows, listed: listed, total: total, totalN: totalN, base: base,
             cash: pickAny(both, ['buying_power', 'cash', 'cash_balance']), fetched: pickAny([v, acct], ['fetched_at', 'timestamp']) };
  }
  function cryptoHoldings(doc, data) {
    var s = section(doc, 'crypto', 'coin', 'Crypto portfolio');
    var pm = portfolioModel(data), rows = pm.rows;
    s.appendChild(note(doc, 'View only. Read from a snapshot of the bot\'s portfolio call; nothing here can trade or move funds.', 'lnote'));
    if (pm.v === null) { s.appendChild(emptyNote(doc, pm.ep, 'no portfolio data')); return s; }
    var k = el(doc, 'div', 'kpis mk-kpis');
    k.appendChild(kpi(doc, pm.total !== undefined ? 'Portfolio value' : 'Listed holdings (sum)',
      pm.total !== undefined ? dollars(pm.total) : (rows.some(function (r) { return r.value !== null; }) ? dollars(pm.listed) : '—'), 'amt'));
    if (pm.cash !== undefined) k.appendChild(kpi(doc, 'Buying power', dollars(pm.cash), 'amt'));
    s.appendChild(k);
    if (pm.fetched !== undefined) s.appendChild(note(doc, 'fetched ' + fmtTs(pm.fetched), 'lnote'));
    if (!rows.length) { s.appendChild(note(doc, 'no holdings listed in the portfolio payload')); return s; }
    s.appendChild(el(doc, 'h4', 'mk-sub', 'Holdings · ' + rows.length));
    var ol = el(doc, 'ol', 'mk-rows');
    rows.slice(0, LIMITS.holdings).forEach(function (r) {
      var li = el(doc, 'li', 'mk-hold');
      li.appendChild(el(doc, 'span', 'mname', r.sym || '—'));
      li.appendChild(el(doc, 'span', 'amt mk-val', r.value === null ? '—' : dollars(r.value)));
      li.appendChild(el(doc, 'span', 'mk-val mk-pct', r.share === null ? '—' : percent(r.share)));
      if (r.share !== null && r.share > 0) {
        var track = el(doc, 'span', 'mtrack mk-share'), fill = el(doc, 'i', 'mfill');
        fill.style.width = Math.min(100, r.share * 100).toFixed(1) + '%';
        track.appendChild(fill);
        li.appendChild(track);
      }
      ol.appendChild(li);
    });
    s.appendChild(ol);
    s.appendChild(note(doc, '% of ' + (pm.totalN !== null && pm.totalN > 0 ? 'portfolio value' : 'listed holdings'), 'lnote'));
    return s;
  }

  function stocksCard(doc) {
    var s = section(doc, 'stocks', 'chart', 'Stocks');
    s.appendChild(note(doc, 'not connected yet'));
    return s;
  }


  /* ---- Bot Health ---- */
  function classify(v) {
    if (v === true) return 'ok';
    if (v === false) return 'bad';
    if (typeof v !== 'string') return null;
    if (/^(ok|okay|healthy|running|up|active|good|success|succeeded|alive|ready)$/i.test(v.trim())) return 'ok';
    if (/(error|fail|down|dead|stopp|unhealth|crit|broken|crash)/i.test(v)) return 'bad';
    return null;
  }
  function intervalSeconds(j) {
    var sec = numOrNull(pick(j, ['interval_seconds', 'interval_sec', 'interval_s', 'every_seconds', 'period_seconds']));
    if (sec !== null && sec > 0) return sec;
    var min = numOrNull(pick(j, ['interval_minutes', 'interval_min', 'every_minutes', 'period_minutes']));
    if (min !== null && min > 0) return min * 60;
    var raw = pick(j, ['interval', 'every', 'period']);
    if (typeof raw === 'number' && raw > 0) return raw;                      /* a bare number is taken as seconds */
    var m = typeof raw === 'string' ? /^\s*(\d+(?:\.\d+)?)\s*(s|sec|secs|seconds?|m|min|mins|minutes?|h|hr|hrs|hours?)\s*$/i.exec(raw) : null;
    if (!m) return null;
    var unit = m[2].charAt(0).toLowerCase();
    return Number(m[1]) * (unit === 's' ? 1 : unit === 'm' ? 60 : 3600);
  }
  /* One job -> { name, state: OK | OVERDUE | FAILING | PAUSED | UNKNOWN, detail: [text] }. The bot's own overdue and stale
     flags decide; only when the job carries neither is overdue derived from interval and last success, judged at
     snapshot time. */
  function jobHealth(j, refMs) {
    var name = str(pick(j, ['id', 'name', 'job', 'task', '_key']), 40) || 'unnamed job';
    var cls = classify(pick(j, ['healthy', 'ok', 'status', 'state', 'result']));
    var paused = pick(j, ['paused', 'is_paused']) === true;
    var lastOk = pick(j, ['last_success_at', 'last_success', 'last_ok', 'last_successful_run', 'last_ok_at']);
    var lastOkMs = toMs(lastOk), every = intervalSeconds(j), detail = [];
    var ovFlag = pick(j, ['overdue', 'is_overdue']), stFlag = pick(j, ['stale', 'is_stale']);
    var botFlag = typeof ovFlag === 'boolean' || typeof stFlag === 'boolean';
    var overdue = ovFlag === true || stFlag === true, late = null;
    if (!botFlag && lastOkMs !== null && every !== null && refMs !== null) {
      late = (refMs - lastOkMs) / 1000 - every;
      overdue = (refMs - lastOkMs) / 1000 > OVERDUE_FACTOR * every;
    }
    detail.push(lastOkMs === null && lastOk === undefined ? 'no last success reported' : 'last success ' + fmtTs(lastOk));
    if (every !== null) detail.push('runs every ' + everyText(every));
    var runs = numOrNull(pick(j, ['runs'])), fails = numOrNull(pick(j, ['failures']));
    if (runs !== null) detail.push(plain(runs, 0) + ' runs' + (fails !== null ? ', ' + plain(fails, 0) + ' failures' : ''));
    var streak = numOrNull(pick(j, ['consecutive_failures'])), missed = numOrNull(pick(j, ['missed_runs']));
    if (streak !== null && streak > 0) detail.push(plain(streak, 0) + ' failures in a row');
    if (missed !== null && missed > 0) detail.push(plain(missed, 0) + ' missed runs');
    if (ovFlag === true) detail.push('overdue (flagged by the bot)');
    if (stFlag === true) detail.push('stale (flagged by the bot)');
    if (overdue && late !== null && late > 0) detail.push('overdue by about ' + ageText(late / 60));
    var next = pick(j, ['next_run_time']);
    if (next !== undefined) detail.push('next ' + fmtTs(next));
    var err = str(pick(j, ['last_error', 'error', 'message']), 80), errAt = pick(j, ['last_error_at']);
    if (err) detail.push('last error: ' + err + (errAt === undefined ? '' : ' at ' + fmtTs(errAt)));
    var state = paused ? 'PAUSED' : cls === 'bad' ? 'FAILING' : overdue ? (stFlag === true && ovFlag !== true ? 'STALE' : 'OVERDUE') :
      (cls === 'ok' || (lastOkMs !== null && every !== null && refMs !== null)) ? 'OK' : 'UNKNOWN';
    if (cls === 'bad' && overdue) detail.push('also overdue');
    return { name: name, state: state, detail: detail, lastOkMs: lastOkMs, lastOk: lastOk, runs: runs, every: every };
  }
  function tickerHealth(t) {
    var name = str(pick(t, ['symbol', 'name', '_key']), 24) || 'unnamed', fails = numOrNull(pick(t, ['consecutive_failures']));
    var stale = pick(t, ['stale', 'is_stale']) === true, failing = fails !== null && fails > 0, detail = [];
    var outcome = str(pick(t, ['last_outcome']), 30), ok = pick(t, ['last_success_at']), polled = pick(t, ['last_polled_at']);
    var scored = pick(t, ['last_scored_at']), err = str(pick(t, ['last_error']), 80), errAt = pick(t, ['last_error_at']);
    if (outcome) detail.push(outcome);
    if (ok !== undefined) detail.push('last success ' + fmtTs(ok));
    if (polled !== undefined) detail.push('polled ' + fmtTs(polled));
    if (scored !== undefined) detail.push('scored ' + fmtTs(scored));
    if (failing) detail.push(plain(fails, 0) + ' failures in a row');
    if (err) detail.push('last error: ' + err + (errAt === undefined ? '' : ' at ' + fmtTs(errAt)));
    return { name: name, kind: str(pick(t, ['asset_type']), 14), state: failing ? 'FAILING' : stale ? 'STALE' : 'OK', detail: detail };
  }
  var CONNECTIONS = [['scheduler_running', 'scheduler'], ['kalshi_connected', 'Kalshi'], ['news_connected', 'news'], ['claude_connected', 'Claude']];

  function botHealth(data, fresh) {
    var st = endpoint(data, 'status'), dash = endpoint(data, 'dashboard');
    var sv0 = isMap(st.value) ? st.value : null, dv = isMap(dash.value) ? dash.value : null;
    var sys = dv && isMap(dv.system) ? dv.system : null, src = [sv0, sys, dv];
    var jobs = rowsOf(pickAny([sv0, dv], ['jobs', 'job_health', 'scheduler', 'tasks', 'checks', 'services'])).slice(0, LIMITS.jobs)
      .map(function (j) { return jobHealth(j, fresh.ms); });
    var tickers = rowsOf(sv0 ? sv0.tickers : null).slice(0, LIMITS.tickers).map(tickerHealth);
    var overall = pickAny(src, ['healthy', 'status', 'state', 'health', 'ok', 'bot_running', 'running']);
    var verdict = classify(overall);
    var bad = jobs.filter(function (j) { return j.state === 'FAILING'; }).length;
    var late = jobs.filter(function (j) { return j.state === 'OVERDUE' || j.state === 'STALE'; }).length;
    var okJobs = jobs.filter(function (j) { return j.state === 'OK'; }).length;
    var paused = jobs.filter(function (j) { return j.state === 'PAUSED'; }).length;
    var staleT = tickers.filter(function (t) { return t.state !== 'OK'; }).length;
    var summary;
    if (st.state === 'error') summary = 'status fetch failed';
    else if (st.state !== 'ok' && dash.state !== 'ok') summary = 'no status';
    else if (bad) summary = bad + ' failing';
    else if (late) summary = late + ' overdue';
    else if (staleT) summary = staleT + (staleT === 1 ? ' ticker' : ' tickers') + ' stale';
    else if (verdict === 'bad') summary = 'reports a problem';
    else if (verdict === 'ok' || (jobs.length && jobs.every(function (j) { return j.state === 'OK' || j.state === 'PAUSED'; }))) summary = 'ok';
    else summary = 'unknown';
    var last = jobs.map(function (j) { return j.lastOkMs; }).filter(function (x) { return x !== null; });
    var lastMs = last.length ? Math.max.apply(null, last) :
      toMs(pickAny(src, ['last_success', 'last_success_at', 'last_run', 'last_scan', 'last_update', 'updated_at']));
    var conn = CONNECTIONS.map(function (c) { return [c[1], pick(sv0, [c[0]])]; })
      .filter(function (c) { return typeof c[1] === 'boolean'; });
    if (sys && typeof sys.bot_running === 'boolean') conn.unshift(['bot', sys.bot_running]);
    return { st: st, dash: dash, jobs: jobs, tickers: tickers, overall: overall, verdict: verdict, bad: bad, late: late, okJobs: okJobs, paused: paused, staleT: staleT,
             summary: summary, lastMs: lastMs, conn: conn, mode: str(pickAny(src, ['mode', 'trading_mode', 'env']), 20),
             version: str(pickAny(src, ['bot_version']), 20), nextRun: pickAny(src, ['next_run']), started: pick(sv0, ['started_at']),
             interval: numOrNull(pick(sv0, ['schedule_interval_hours'])), scan: sv0 && isMap(sv0.last_scan) ? sv0.last_scan : null };
  }
  function stateChip(doc, state) {
    return el(doc, 'span', 'mk-state ' + (state === 'OK' ? 'ok' : (state === 'UNKNOWN' || state === 'PAUSED') ? 'unk' : 'bad'), state);
  }
  /* ---- left rail: bot health summary ---- */
  function healthRoom(doc, h, fresh) {
    var s = section(doc, 'health', 'pulse', 'Bot Health');
    if (h.st.state !== 'ok' && h.dash.state !== 'ok') {
      s.appendChild(emptyNote(doc, h.st.state === 'missing' && h.dash.state === 'error' ? h.dash : h.st, 'no status'));
      return s;
    }
    if (fresh.stale) s.appendChild(note(doc, 'The snapshot itself is stale, so this health view is out of date too.', 'lnote mk-warn'));
    var k = el(doc, 'div', 'kpis mk-kpis');
    var verdictText = typeof h.overall === 'boolean' ? (h.overall ? 'ok' : 'not ok') : str(h.overall, 24) || '—';
    k.appendChild(kpi(doc, 'Bot reports', verdictText, h.verdict === 'bad' ? 'neg' : ''));
    k.appendChild(kpi(doc, 'Last success', h.lastMs === null ? '—' : fmtTs(h.lastMs)));
    var jobsKpi = kpi(doc, 'Jobs', h.jobs.length ? h.okJobs + ' ok' : '—');
    if (h.jobs.length) jobsKpi.appendChild(el(doc, 'small', 'delta', h.late + ' overdue · ' + h.bad + ' failing' + (h.paused ? ' · ' + h.paused + ' paused' : '')));
    k.appendChild(jobsKpi);
    s.appendChild(k);
    if (h.conn.length) {
      var leg = el(doc, 'p', 'lleg mk-conns');
      h.conn.forEach(function (c) {
        var one = el(doc, 'span', 'mk-conn');
        one.appendChild(el(doc, 'i', 'mk-dot' + (c[1] ? '' : ' bad')));
        one.appendChild(el(doc, 'span', null, c[1] ? c[0] : c[0] + ' (down)'));
        leg.appendChild(one);
      });
      s.appendChild(leg);
    }
    var meta = [h.version ? 'v' + h.version : '', h.nextRun === undefined ? '' : 'next run ' + fmtTs(h.nextRun)].filter(function (x) { return x; }).join(' · ');
    if (meta) s.appendChild(note(doc, meta, 'lnote'));
    return s;
  }

  /* ---- collapsed: jobs and tickers ---- */
  function jobsDet(doc, h) {
    var parts = [];
    if (h.jobs.length) parts.push(h.jobs.length + (h.jobs.length === 1 ? ' job' : ' jobs'));
    if (h.tickers.length) parts.push(h.tickers.length + (h.tickers.length === 1 ? ' ticker' : ' tickers'));
    var x = det(doc, 'jobs', 'Jobs & tickers', parts.length ? parts.join(' · ') : '—');
    if (h.st.state !== 'ok' && h.dash.state !== 'ok') {
      x.body.appendChild(emptyNote(doc, h.st.state === 'missing' && h.dash.state === 'error' ? h.dash : h.st, 'no status'));
      return x.d;
    }
    var facts = [h.started === undefined ? '' : 'started ' + fmtTs(h.started), h.interval === null ? '' : 'scan every ' + plain(h.interval, 2) + ' h',
                 h.mode ? 'mode ' + h.mode : ''].filter(function (p) { return p; }).join(' · ');
    if (facts) x.body.appendChild(note(doc, facts, 'lnote'));
    if (!h.jobs.length) {
      x.body.appendChild(note(doc, 'no per-job health in the status payload' + (h.overall === undefined ? ' (and no overall status field)' : '')));
    } else {
      x.body.appendChild(el(doc, 'h4', 'mk-sub', 'Jobs'));
      var ol = el(doc, 'ol', 'mk-rows');
      h.jobs.forEach(function (j) {
        var li = el(doc, 'li', 'mk-row');
        li.appendChild(el(doc, 'span', 'mname mk-title', j.name));
        li.appendChild(stateChip(doc, j.state));
        li.appendChild(el(doc, 'small', 'mk-meta', j.detail.join(' · ')));
        ol.appendChild(li);
      });
      x.body.appendChild(ol);
      x.body.appendChild(note(doc, 'OVERDUE and STALE are the bot\'s own flags. Only a job that carries neither flag is judged here: ' +
        'overdue after ' + OVERDUE_FACTOR + ' of its own intervals with no success, measured at snapshot time; with no interval it is never marked overdue.', 'lnote'));
    }
    if (h.tickers.length) {
      x.body.appendChild(el(doc, 'h4', 'mk-sub', 'Tickers'));
      var tl = el(doc, 'ol', 'mk-rows');
      h.tickers.forEach(function (t) {
        var li = el(doc, 'li', 'mk-row'), head = el(doc, 'span', 'mk-title');
        head.appendChild(el(doc, 'span', 'mname', t.name));
        if (t.kind) head.appendChild(el(doc, 'span', 'chip', t.kind));
        li.appendChild(head);
        li.appendChild(stateChip(doc, t.state));
        if (t.detail.length) li.appendChild(el(doc, 'small', 'mk-meta', t.detail.join(' · ')));
        tl.appendChild(li);
      });
      x.body.appendChild(tl);
    }
    return x.d;
  }

  /* ---- collapsed: last scan ---- */
  function scanDet(doc, h) {
    var sc = h.scan, opps = sc ? numOrNull(pick(sc, ['opportunities'])) : null;
    var x = det(doc, 'scan', 'Last scan', opps === null ? '—' : plain(opps, 0) + (opps === 1 ? ' opportunity' : ' opportunities'));
    if (!sc) { x.body.appendChild(note(doc, 'no scan reported in the status payload')); return x.d; }
    var sk = el(doc, 'div', 'kpis mk-kpis');
    if (pick(sc, ['ran_at']) !== undefined) sk.appendChild(kpi(doc, 'Ran at', fmtTs(pick(sc, ['ran_at']))));
    [['Markets seen', 'markets_seen'], ['Opportunities', 'opportunities'], ['Trades taken', 'trades_taken']].forEach(function (f) {
      if (numOrNull(pick(sc, [f[1]])) !== null) sk.appendChild(kpi(doc, f[0], plain(pick(sc, [f[1]]), 0)));
    });
    if (str(pick(sc, ['trigger']), 20)) sk.appendChild(kpi(doc, 'Trigger', str(pick(sc, ['trigger']), 20)));
    x.body.appendChild(sk);
    if (str(pick(sc, ['summary']), 160)) x.body.appendChild(note(doc, str(pick(sc, ['summary']), 160), 'lnote'));
    if (str(pick(sc, ['error']), 120)) x.body.appendChild(note(doc, 'scan error: ' + str(pick(sc, ['error']), 120), 'led-empty err'));
    return x.d;
  }


  /* One room failing to draw must not blank the others. */
  function safely(doc, id, iconName, title, draw) {
    try { return draw(); } catch (e) {
      var s = section(doc, id, iconName, title);
      s.appendChild(note(doc, 'this room could not be drawn from the snapshot', 'led-empty err'));
      return s;
    }
  }

  /* ---- the stall: header line, crew, notifications ---- */
  /* The five bot jobs the stall gives a character to: [job id in status.jobs, role]. Matched on the job's own id only. */
  var CREW = [['paper_trader', 'Trader'], ['rh_monitor', 'Weigher'], ['sentiment', 'Weatherman'], ['signal_tracker', 'Signalman'], ['kalshi_scan', 'Scout']];
  /* One entry per job: the five known ones first (in CREW order), then any other job as plain "Crew". */
  function crewList(h) {
    var by = Object.create(null), used = Object.create(null), out = [];
    h.jobs.forEach(function (j) { if (!(j.name in by)) by[j.name] = j; });
    CREW.forEach(function (c) { if (c[0] in by) { out.push({ key: c[0], role: c[1], job: by[c[0]] }); used[c[0]] = 1; } });
    h.jobs.forEach(function (j) { if (!(j.name in used)) { out.push({ key: j.name, role: 'Crew', job: j }); used[j.name] = 1; } });
    return out;
  }
  function lampOf(state) { return state === 'OK' ? 'ok' : state === 'FAILING' ? 'bad' : (state === 'OVERDUE' || state === 'STALE') ? 'warn' : 'off'; }

  /* The header status line: "5 on shift · 0 overdue · 3 stale trades · snapshot fresh 1 min · paper · read-only". */
  function statusLine(doc, data, fresh, h, m) {
    var s = el(doc, 'section', 'lsec lstrip mk-strip');
    var parts = [h.jobs.length ? (h.jobs.length - h.paused) + ' on shift' : 'no jobs reported'];
    if (h.jobs.length) parts.push(h.late + ' overdue');
    if (h.bad) parts.push(h.bad + ' failing');
    parts.push(m.staleOpen + ' stale ' + (m.staleOpen === 1 ? 'trade' : 'trades'));
    parts.push(fresh.ms === null ? 'snapshot age unknown' : 'snapshot ' + (fresh.stale ? 'STALE ' : 'fresh ') + ageText(fresh.ageMin));
    parts.push('paper', 'read-only');
    s.appendChild(el(doc, 'p', 'mk-line', parts.join(' · ')));
    if (fresh.ms !== null) s.appendChild(el(doc, 'small', 'mk-meta mk-stamp', fmtTs(data.generated_at)));
    var badge = el(doc, 'span', 'mk-fresh ' + (fresh.stale ? 'mk-stale' : 'mk-ok'),
      fresh.stale ? (fresh.ageMin === null ? 'STALE · age unknown' : 'STALE · ' + ageText(fresh.ageMin) + ' old') : 'FRESH');
    badge.setAttribute('role', 'status');
    s.appendChild(badge);
    if (fresh.stale) {
      s.appendChild(note(doc, fresh.ageMin === null
        ? 'generated_at is missing or unreadable, so this snapshot cannot be dated. Treat everything as old.'
        : 'This snapshot is older than ' + STALE_MIN + ' minutes: the host cron may have stopped. Everything here is as ' +
          'of the snapshot time, not now.', 'lnote mk-warn'));
    }
    return s;
  }

  /* An element that selects a detail view when pressed. `view` is one of this file's own ids, never data; the page wires
     the click and key handling. */
  function pressable(e, view, label) {
    e.setAttribute('tabindex', '0');
    e.setAttribute('role', 'button');
    e.setAttribute('data-view', view);
    e.setAttribute('aria-label', label);
    return e;
  }
  function everyText(sec) { return sec % 3600 === 0 ? sec / 3600 + ' h' : sec % 60 === 0 ? sec / 60 + ' min' : sec + ' s'; }

  /* Left panel: one card per job. */
  function crewView(doc, h) {
    var s = section(doc, 'crew', 'pulse', 'Crew');
    var list = crewList(h);
    if (!list.length) { s.appendChild(note(doc, 'no jobs in the status payload')); return s; }
    list.forEach(function (c) {
      var j = c.job, card = pressable(el(doc, 'div', 'mk-crew-card'), 'health', j.name + ', ' + c.role + ', ' + j.state);
      var head = el(doc, 'span', 'mk-title');
      head.appendChild(el(doc, 'span', 'mname', j.name));
      head.appendChild(el(doc, 'span', 'chip', c.role));
      card.appendChild(head);
      card.appendChild(stateChip(doc, j.state));
      var meta = [j.lastOkMs === null && j.lastOk === undefined ? 'no last success reported' : 'last success ' + fmtTs(j.lastOk),
                  j.runs === null ? '' : plain(j.runs, 0) + ' runs', j.every === null ? '' : 'every ' + everyText(j.every)].filter(function (x) { return x; });
      card.appendChild(el(doc, 'small', 'mk-meta', meta.join(' · ')));
      s.appendChild(card);
    });
    return s;
  }

  /* Right panel: what needs a look. Each card selects the view that shows it. */
  function notesView(doc, m, fresh, h) {
    var s = section(doc, 'notes', 'pulse', 'Notifications');
    var cards = [];
    if (m.staleOpen) {
      var old = m.openRows.map(function (r) { return { r: r, d: staleDays(r, m.ref) }; }).filter(function (x) { return x.d !== null; })
        .sort(function (a, b) { return b.d - a.d; });
      cards.push({ sev: 'warn', view: 'open', title: m.staleOpen + ' stale open ' + (m.staleOpen === 1 ? 'trade' : 'trades'),
        text: old.slice(0, 3).map(function (x) { return tradeTitle(x.r) + ' ' + x.d + ' d'; }).join(' · ') + (old.length > 3 ? ' · …' : '') });
    }
    h.jobs.forEach(function (j) {
      if (j.state === 'OVERDUE' || j.state === 'STALE' || j.state === 'FAILING') {
        cards.push({ sev: j.state === 'FAILING' ? 'bad' : 'warn', view: 'health', title: j.name + ' ' + j.state.toLowerCase(), text: j.detail[0] || '' });
      }
    });
    if (fresh.stale) {
      cards.push({ sev: 'warn', view: 'home', title: 'Snapshot is stale',
        text: fresh.ageMin === null ? 'age unknown' : ageText(fresh.ageMin) + ' old: the host cron may have stopped' });
    }
    if (!cards.length) cards.push({ sev: 'ok', view: 'home', title: 'All quiet', text: 'no stale trades, no overdue or failing jobs, snapshot fresh' });
    cards.slice(0, 12).forEach(function (c) {
      var card = pressable(el(doc, 'div', 'mk-note-card'), c.view, c.title);
      var head = el(doc, 'span', 'mk-title');
      head.appendChild(el(doc, 'i', 'mk-dot' + (c.sev === 'ok' ? '' : ' ' + c.sev)));
      head.appendChild(el(doc, 'span', 'mname', c.title));
      card.appendChild(head);
      if (c.text) card.appendChild(el(doc, 'small', 'mk-meta', c.text));
      s.appendChild(card);
    });
    return s;
  }

  /* ---- what the interior's props read: plain strings and numbers only ---- */
  function compactMoney(v) {
    var n = numOrNull(v);
    return n === null ? '—' : (n < 0 ? '-$' : '$') + group3(Math.round(Math.abs(n)));
  }
  function signalRows(data, m) {
    var ep = endpoint(data, 'paper_signals'), stats = endpoint(data, 'paper_stats'), from = '';
    var rows = rowsOf(ep.value);
    if (!rows.length && rowsOf(m.dv.live_signals).length) { rows = rowsOf(m.dv.live_signals); from = 'dashboard live signals'; }
    if (!rows.length && isMap(stats.value) && isMap(stats.value.latest_signal)) { rows = [stats.value.latest_signal]; from = 'the latest signal in the stats'; }
    return { ep: ep, rows: rows, from: from };
  }
  var SIG_TIME = ['timestamp', 'created_at', 'ts', 'time', 'generated_at'];
  function sceneFacts(data, fresh, h, m) {
    var pm = portfolioModel(data), f = { snapshot: true };
    f.portfolio = { total: pm.v === null ? '—' : (pm.total !== undefined ? dollars(pm.total) : (pm.rows.length ? dollars(pm.listed) : '—')),
                    power: pm.v === null || pm.cash === undefined ? '—' : dollars(pm.cash) };
    f.crates = pm.rows.filter(function (r) { return r.value !== null && r.value > 0; }).slice(0, 3).map(function (r) {
      return { sym: r.sym || '—', value: compactMoney(r.value), share: r.share === null ? 0 : Math.max(0, Math.min(1, r.share)) };
    });
    var total = pick(m.stats.value, ['total_pnl', 'pnl', 'net_pnl', 'realized_pnl', 'total_profit', 'profit']);
    f.desk = { pnl: dollars(total, true), sign: signClass(total).trim() };
    var sg = signalRows(data, m), last = sg.rows.length ? newestFirst(sg.rows, function (r) { return pick(r, SIG_TIME); })[0] : null;
    var word = last ? str(pick(last, ['signal', 'direction', 'side', 'action', 'type']), 14).toLowerCase() : '';
    f.signal = { kind: !last ? 'none' : /buy|long|up|bull/.test(word) ? 'buy' : /sell|short|down|bear/.test(word) ? 'sell' : 'none',
                 sym: last ? tradeTitle(last) : '', word: word };
    var sent = endpoint(data, 'sentiment_latest'), sv0 = sent.state === 'ok' ? sent.value : (isMap(m.dv.sentiment) ? m.dv.sentiment : null);
    var fg = numOrNull(pick(sv0, ['fg_value'])), vix = numOrNull(pick(sv0, ['vix']));
    f.sentiment = { fg: fg === null ? null : Math.max(0, Math.min(100, fg)), label: str(pick(sv0, ['fg_label']), 20), vix: vix === null ? '—' : plain(vix, 1) };
    var verdict = classify(pickAny([isMap(m.status.value) ? m.status.value : null, isMap(m.dv.system) ? m.dv.system : null, m.dv],
      ['healthy', 'status', 'state', 'health', 'ok', 'bot_running', 'running']));
    var problem = verdict === 'bad' || h.bad > 0 || h.late > 0;
    f.bell = { problem: problem, text: h.bad ? h.bad + ' failing' : h.late ? h.late + ' overdue' : verdict === 'bad' ? 'problem' : h.summary };
    var oldest = null;
    m.openRows.forEach(function (r) { var d = staleDays(r, m.ref); if (d !== null && (oldest === null || d > oldest)) oldest = d; });
    f.stale = { count: m.staleOpen, oldest: oldest };
    var by = Object.create(null);
    h.jobs.forEach(function (j) { if (!(j.name in by)) by[j.name] = j; });
    f.crew = CREW.map(function (c) {
      var j = c[0] in by ? by[c[0]] : null;
      return { key: c[0], role: c[1], state: j ? j.state : 'NO DATA', lamp: j ? lampOf(j.state) : 'off' };
    });
    return f;
  }

  /* build(data[, document[, { now }]]) -> null for an unusable snapshot, otherwise the panels and detail views:
       P.line()   header status line          P.crew()    left panel (one card per job)
       P.status() right panels: portfolio, stocks, today, notifications (an array of nodes)
       P.view(id) the detail panel for 'home' | 'desk' | 'portfolio' | 'signals' | 'sentiment' | 'health' | 'open'
       P.facts    plain values for the props of the interior
     Never throws on bad input; a view that fails to draw says so and the others still draw. */
  function build(data, doc, opts) {
    doc = doc || root.document;
    if (!valid(data)) return null;
    var now = opts && typeof opts.now === 'number' ? opts.now : Date.now();
    var fresh = freshness(data, now), health, m;
    try { health = botHealth(data, fresh); } catch (e) {
      health = { summary: 'unknown', jobs: [], tickers: [], okJobs: 0, bad: 0, late: 0, paused: 0, st: { state: 'missing' }, dash: { state: 'missing' }, conn: [] };
    }
    try { m = buildModel(data, fresh, now); } catch (e) {
      var none = { state: 'missing', value: null, error: '' };
      m = { dash: none, dv: {}, stats: none, status: none, open: none, daily: none, today: null, names: {}, openRows: [], openCount: null,
            staleOpen: 0, ref: now, dayRows: [], fractional: false };
    }
    var openIt = function (n) { if (n && String(n.tagName).toLowerCase() === 'details') n.setAttribute('open', ''); return n; };
    var P = { fresh: fresh, health: health, model: m };
    try { P.facts = sceneFacts(data, fresh, health, m); } catch (e) { P.facts = { snapshot: true, broken: true }; }
    P.line = function () { return safely(doc, 'strip', 'pulse', 'Status', function () { return statusLine(doc, data, fresh, health, m); }); };
    P.crew = function () { return safely(doc, 'crew', 'pulse', 'Crew', function () { return crewView(doc, health); }); };
    P.status = function () {
      return [safely(doc, 'crypto', 'coin', 'Crypto portfolio', function () { return cryptoHoldings(doc, data); }),
              safely(doc, 'stocks', 'chart', 'Stocks', function () { return stocksCard(doc); }),
              safely(doc, 'today', 'signal', 'Today', function () { return todayRail(doc, data, m); }),
              safely(doc, 'notes', 'pulse', 'Notifications', function () { return notesView(doc, m, fresh, health); })];
    };
    var parts = {
      desk: function () { return safely(doc, 'desk', 'chart', 'Paper Desk', function () { return paperDesk(doc, data, m); }); },
      open: function () { return safely(doc, 'open', 'chart', 'Open paper trades', function () { return openDet(doc, data, m); }); },
      trades: function () { return safely(doc, 'trades', 'chart', 'Recent trades', function () { return recentDet(doc, data, m); }); },
      strat: function () { return safely(doc, 'strat', 'chart', 'Strategy breakdown', function () { return strategyDet(doc, data, m); }); },
      signals: function () { return safely(doc, 'signals', 'signal', 'Signal board', function () { return signalDet(doc, data, m); }); },
      sent: function () { return safely(doc, 'sent', 'gauge', 'Sentiment', function () { return sentiment(doc, data); }); },
      crypto: function () { return safely(doc, 'crypto', 'coin', 'Crypto portfolio', function () { return cryptoHoldings(doc, data); }); },
      health: function () { return safely(doc, 'health', 'pulse', 'Bot Health', function () { return healthRoom(doc, health, fresh); }); },
      jobs: function () { return safely(doc, 'jobs', 'pulse', 'Jobs & tickers', function () { return jobsDet(doc, health); }); },
      scan: function () { return safely(doc, 'scan', 'pulse', 'Last scan', function () { return scanDet(doc, health); }); }
    };
    var VIEWS = { home: ['desk'], desk: ['desk', 'open', 'trades', 'strat'], portfolio: ['crypto'], signals: ['signals'], sentiment: ['sent'],
                  health: ['health', 'jobs', 'scan'], open: ['open'] };
    P.view = function (id) {
      var ids = has(VIEWS, id) ? VIEWS[id] : VIEWS.home;
      /* the home view is tiles and chart only; a selected view shows its sections expanded */
      return ids.map(function (k) { var n = parts[k](); return id === 'home' ? n : openIt(n); });
    };
    return P;
  }

  /* why: 'none' (404), 'invalid' (bad JSON, other schema, failed draw), 'error' (HTTP or network failure). */
  function renderState(container, why, doc) {
    doc = doc || root.document;
    clear(container);
    var s = el(doc, 'section', 'lsec');
    s.appendChild(el(doc, 'p', 'led-empty' + (why && why !== 'none' ? ' err' : ''), MSG[why] || MSG.none));
    container.appendChild(s);
  }

  var api = { build: build, renderState: renderState, valid: valid, freshness: freshness, jobHealth: jobHealth,
              dollars: dollars, plain: plain, toMs: toMs, fmtTs: fmtTs, STALE_MIN: STALE_MIN, MSG: MSG, SHORT: SHORT, CREW: CREW };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.CodyMarket = api;
})(typeof window !== 'undefined' ? window : globalThis);
