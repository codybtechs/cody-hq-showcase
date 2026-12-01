/* Ledger dashboard renderer for the Finance barn. Reads the schema-2 or schema-3 snapshot written by
   tools/export_snapshot.py. Every value from the snapshot is placed with textContent or a validated number;
   this file never builds markup from data (tests/m1/test_snapshot.py enforces that by source scan and by
   rendering hostile text through a fake DOM that throws on any HTML-injection API). */
(function (root) {
  'use strict';

  var SVGNS = 'http://www.w3.org/2000/svg';
  var MONTH_NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  var OWNER_TABS = ['all', 'cody', 'partner', 'joint'];
  var RING_R = 70;
  var OVER_FACTOR = 1.2;   /* budget room: flag a group more than 20% over its 3-month average */
  var PALETTE = 9;   /* sl0..sl7 cycle (PALETTE - 1 colours); Uncategorized is always the stone slice */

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

  /* ---- numbers and labels ---- */
  function num(v) { var n = Number(v); return isFinite(n) ? n : 0; }
  function money(cents) {
    var n = num(cents), neg = n < 0, a = Math.abs(Math.round(n));
    var c = String(a % 100);
    if (c.length < 2) c = '0' + c;
    return (neg ? '-' : '') + '$' + String(Math.floor(a / 100)).replace(/\B(?=(\d{3})+(?!\d))/g, ',') + '.' + c;
  }
  function pct(x) { return Math.round(num(x) * 100) + '%'; }
  function monthLabel(ym) {
    var m = /^(\d{4})-(\d{2})$/.exec(String(ym));
    if (!m || +m[2] < 1 || +m[2] > 12) return String(ym).slice(0, 7);
    return MONTH_NAMES[+m[2] - 1];
  }
  function monthLong(ym) {
    var m = /^(\d{4})-(\d{2})$/.exec(String(ym));
    return m ? monthLabel(ym) + " '" + m[1].slice(2) : String(ym).slice(0, 7);
  }
  function shortAccount(name) {
    var s = String(name), i = s.lastIndexOf('/');
    return i >= 0 ? s.slice(i + 1) : s;
  }
  function rows(n) { return num(n) + (num(n) === 1 ? ' row' : ' rows'); }
  /* display only: "PURCHASE ACME" -> "ACME". Stored data and grouping are untouched. */
  function displayMerchant(s) {
    var t = String(s), prev;
    do {
      prev = t;
      t = t.replace(/^(?:PURCHASE|POS|DEBIT CARD|DEBIT|CHECK ?CARD|RECURRING)\s+/i, '');
    } while (t !== prev);
    return t.trim() ? t : String(s);
  }
  function stamp(iso) {
    if (!iso) return 'never';
    var s = String(iso), t = s.slice(0, 16).replace('T', ' ');
    return /(Z|[+-]00:?00)$/.test(s) ? t + ' UTC' : t;      /* the exporter writes UTC: say so */
  }

  /* Angles in degrees for donut slices; they always sum to exactly 360 (or [] when there is nothing). */
  function donutAngles(values) {
    var v = values.map(function (x) { return Math.max(0, num(x)); });
    var total = v.reduce(function (a, b) { return a + b; }, 0);
    if (total <= 0) return [];
    var out = v.map(function (x) { return x / total * 360; });
    var last = -1, i;
    for (i = 0; i < v.length; i++) if (v[i] > 0) last = i;
    var rest = 0;
    for (i = 0; i < out.length; i++) if (i !== last) rest += out[i];
    out[last] = 360 - rest;
    return out;
  }

  function isMap(x) { return !!x && typeof x === 'object' && !Array.isArray(x); }

  function valid(d) {
    return !!d && typeof d === 'object' &&
      (d.schema === 2 || (d.schema === 3 && Array.isArray(d.debt_monthly))) &&
      Array.isArray(d.accounts) && Array.isArray(d.recent) && Array.isArray(d.months) && d.months.length >= 3 &&
      Array.isArray(d.groups) && Array.isArray(d.monthly_all) && Array.isArray(d.top_merchants_90d) &&
      isMap(d.spend_by_group) && isMap(d.uncategorized_share) && isMap(d.owners) &&
      typeof d.last_full_month === 'string';
  }

  /* ---- icons (inline SVG, decorative) ---- */
  function icon(doc, name) {
    var s = sv(doc, 'svg', { viewBox: '0 0 24 24', width: 20, height: 20, 'aria-hidden': 'true', 'class': 'ico' });
    var shapes = {
      barn: [['path', { d: 'M3 21V10l9-6 9 6v11z', fill: 'currentColor', opacity: '.85' }],
             ['path', { d: 'M9 21v-7h6v7', fill: 'none', stroke: 'var(--surface)', 'stroke-width': 1.5 }],
             ['path', { d: 'M9 14l6 7M15 14l-6 7', stroke: 'var(--surface)', 'stroke-width': 1 }]],
      silo: [['path', { d: 'M7 21V8a5 5 0 0 1 10 0v13z', fill: 'currentColor', opacity: '.85' }],
             ['path', { d: 'M7 12h10M7 16h10', stroke: 'var(--surface)', 'stroke-width': 1 }]],
      wheat: [['path', { d: 'M12 22V8', stroke: 'currentColor', 'stroke-width': 2 }],
              ['path', { d: 'M12 8c-3 0-4-2-4-4 3 0 4 2 4 4zM12 8c3 0 4-2 4-4-3 0-4 2-4 4zM12 14c-3 0-4-2-4-4 3 0 4 2 4 4zM12 14c3 0 4-2 4-4-3 0-4 2-4 4z',
                fill: 'currentColor' }]],
      wave: [['path', { d: 'M2 9c3-4 5-4 8 0s5 4 8 0M2 16c3-4 5-4 8 0s5 4 8 0', fill: 'none', stroke: 'currentColor',
                        'stroke-width': 2, 'stroke-linecap': 'round' }]],
      anchor: [['circle', { cx: 12, cy: 5, r: 2.2, fill: 'none', stroke: 'currentColor', 'stroke-width': 2 }],
               ['path', { d: 'M12 7.5V20M7 11h10M5 14c0 4 3 6 7 6s7-2 7-6', fill: 'none', stroke: 'currentColor',
                          'stroke-width': 2, 'stroke-linecap': 'round' }]],
      scale: [['path', { d: 'M12 4v16M6 20h12M4 8h16', fill: 'none', stroke: 'currentColor', 'stroke-width': 2,
                         'stroke-linecap': 'round' }],
              ['path', { d: 'M4 8l-2 6a3 3 0 0 0 6 0zM20 8l-2 6a3 3 0 0 0 6 0z', fill: 'currentColor',
                         opacity: '.85' }]],
      coin: [['circle', { cx: 12, cy: 12, r: 9, fill: 'currentColor', opacity: '.85' }],
             ['circle', { cx: 12, cy: 12, r: 6, fill: 'none', stroke: 'var(--surface)', 'stroke-width': 1.5 }],
             ['path', { d: 'M12 8v8M10 10h3.5M10.5 14H14', stroke: 'var(--surface)', 'stroke-width': 1.5, fill: 'none' }]]
    };
    (shapes[name] || shapes.coin).forEach(function (sh) { s.appendChild(sv(doc, sh[0], sh[1])); });
    return s;
  }

  function section(doc, id, iconName, title, extra) {
    var s = el(doc, 'section', 'lsec lsec-' + id);
    var h = el(doc, 'header', 'lsec-head');
    h.appendChild(icon(doc, iconName));
    h.appendChild(el(doc, 'h3', null, title));
    if (extra) h.appendChild(extra);
    s.appendChild(h);
    return s;
  }

  function colorClass(data, group) {
    if (group === 'Uncategorized') return 'slu';
    var i = data.groups.indexOf(group);
    return 'sl' + ((i < 0 ? 0 : i) % (PALETTE - 1));
  }

  function lookup(series, month) {
    for (var i = 0; i < series.length; i++) if (series[i].month === month) return series[i];
    return { month: month, income_cents: 0, spend_cents: 0, net_cents: 0, transfers_cents: 0 };
  }

  function delta(doc, cur, prev, lowerIsBetter) {
    var c = num(cur), p = num(prev), text, cls = 'delta';
    if (p === 0) {
      text = c === 0 ? 'no change' : 'new';
    } else {
      var d = Math.round((c - p) / Math.abs(p) * 100);
      text = (d > 0 ? '▲ +' : d < 0 ? '▼ ' : '● ') + d + '%';
      var good = lowerIsBetter ? d < 0 : d > 0;
      if (d !== 0) cls += good ? ' good' : ' bad';
    }
    return el(doc, 'small', cls, text + ' vs prev month');
  }

  /* ---- sections ---- */
  function headerStrip(doc, data) {
    var s = el(doc, 'section', 'lsec lstrip');
    var items = [['Snapshot', stamp(data.generated_at)], ['Needs review', num(data.needs_review)]];
    items.forEach(function (it) {
      var c = el(doc, 'div', 'lchip');
      c.appendChild(el(doc, 'small', null, it[0]));
      c.appendChild(el(doc, 'strong', null, it[1]));
      s.appendChild(c);
    });
    data.accounts.forEach(function (a) {
      var c = el(doc, 'div', 'lchip');
      c.appendChild(el(doc, 'small', null, shortAccount(a.name)));
      c.appendChild(el(doc, 'strong', null, rows(a.rows)));
      s.appendChild(c);
    });
    return s;
  }

  function kpis(doc, data) {
    var s = section(doc, 'kpi', 'coin', 'Last full month: ' + monthLong(data.last_full_month));
    var idx = data.months.indexOf(data.last_full_month);
    var prevMonth = idx > 0 ? data.months[idx - 1] : '';
    var cur = lookup(data.monthly_all, data.last_full_month), prev = lookup(data.monthly_all, prevMonth);
    var row = el(doc, 'div', 'kpis');
    [['Out', cur.spend_cents, prev.spend_cents, true], ['In', cur.income_cents, prev.income_cents, false],
     ['Net', cur.net_cents, prev.net_cents, false]].forEach(function (k) {
      var t = el(doc, 'div', 'kpi');
      t.appendChild(el(doc, 'small', null, k[0]));
      t.appendChild(el(doc, 'strong', 'amt' + (k[0] === 'Net' && num(k[1]) > 0 ? ' pos' : ''), money(k[1])));
      t.appendChild(delta(doc, k[1], k[2], k[3]));
      row.appendChild(t);
    });
    s.appendChild(row);
    var note = el(doc, 'p', 'lnote');
    note.appendChild(el(doc, 'span', null, 'uncategorized ' + pct(data.uncategorized_share[data.last_full_month]) +
      ' of spend'));
    var why = el(doc, 'button', 'linkbtn', 'why?');
    why.setAttribute('type', 'button');
    why.setAttribute('aria-expanded', 'false');
    var explain = el(doc, 'p', 'lnote lexplain',
      'Categories come straight from the bank export and are only grouped here. Rule and model ' +
      'categorization arrives in milestone M2 (pending) and will shrink this number.');
    explain.hidden = true;
    why.onclick = function () {
      explain.hidden = !explain.hidden;
      why.setAttribute('aria-expanded', String(!explain.hidden));
    };
    note.appendChild(why);
    s.appendChild(note);
    s.appendChild(explain);
    var tr = num(cur.transfers_cents);
    var tnote = el(doc, 'p', 'lnote', 'Not counted as in or out (payments, transfers, retirement): ');
    tnote.appendChild(el(doc, 'span', 'amt', money(tr)));
    s.appendChild(tnote);
    return s;
  }

  /* ---- room cards: cash flow, budget, debt. All values come from the snapshot and are placed as text or
     validated numbers; bar heights and line points are computed from numbers only. ---- */
  function sum(list, key) {
    return list.reduce(function (a, r) { return a + num(r[key]); }, 0);
  }
  function seriesByMonth(data, series) {
    var by = {};
    (Array.isArray(series) ? series : []).forEach(function (m) { if (m && m.month) by[m.month] = m; });
    return data.months.map(function (mo) { return by[mo] || { month: mo }; });
  }

  /* Budget pace: the current (partial) month so far against the average of the 3 full months before it.
     A group is flagged when it is more than 20% over that average. Returns { rows, flagged, month, base }. */
  function budgetRows(data) {
    var n = data.months.length, cur = data.months[n - 1], base = data.months.slice(Math.max(0, n - 4), n - 1);
    var rows = [];
    data.groups.forEach(function (g) {
      var now = num((data.spend_by_group[cur] || {})[g]);
      var avg = base.length ? base.reduce(function (a, mo) { return a + num((data.spend_by_group[mo] || {})[g]); }, 0) /
        base.length : 0;
      if (now <= 0 && avg <= 0) return;
      rows.push({ group: g, now: now, avg: Math.round(avg), over: avg > 0 ? now / avg - 1 : 0,
                  flagged: avg > 0 && now > avg * OVER_FACTOR, isNew: avg <= 0 && now > 0 });
    });
    rows.sort(function (a, b) {
      return (Number(b.flagged) - Number(a.flagged)) || (b.now - a.now) || (a.group < b.group ? -1 : 1);
    });
    return { rows: rows, flagged: rows.filter(function (r) { return r.flagged; }).length, month: cur, base: base };
  }

  function trendChart(doc, label, months, lines) {
    var W = 300, H = 110, pad = 6, all = [0];
    lines.forEach(function (l) { l.values.forEach(function (v) { all.push(v); }); });
    var hi = Math.max.apply(null, all), lo = Math.min.apply(null, all), span = hi - lo || 1;
    var y = function (v) { return (pad + (hi - v) / span * (H - 2 * pad)).toFixed(1); };
    var x = function (i) { return (pad + i / Math.max(1, months.length - 1) * (W - 2 * pad)).toFixed(1); };
    var svg = sv(doc, 'svg', { viewBox: '0 0 ' + W + ' ' + H, role: 'img', 'class': 'trend-svg', 'aria-label': label,
                               preserveAspectRatio: 'none' });
    svg.appendChild(sv(doc, 'line', { x1: pad, x2: W - pad, y1: y(0), y2: y(0), 'class': 'trend-zero' }));
    lines.forEach(function (l) {
      var pts = l.values.map(function (v, i) { return x(i) + ',' + y(v); }).join(' ');
      svg.appendChild(sv(doc, 'polyline', { points: pts, fill: 'none', 'class': 'trend ' + l.cls,
                                            'vector-effect': 'non-scaling-stroke' }));
    });
    return svg;
  }

  function cashFlow(doc, data) {
    var s = section(doc, 'cash', 'wave', 'Cash flow, 12 months');
    var list = seriesByMonth(data, data.monthly_all);
    if (!list.some(function (m) { return num(m.income_cents) || num(m.spend_cents); })) {
      s.appendChild(el(doc, 'p', 'led-empty', 'no income or spending recorded in the last 12 months'));
      return s;
    }
    var tin = sum(list, 'income_cents'), tout = sum(list, 'spend_cents');
    var row = el(doc, 'div', 'kpis');
    [['In', tin, ''], ['Out', tout, ''], ['Net', tin - tout, tin - tout > 0 ? ' pos' : '']].forEach(function (k) {
      var t = el(doc, 'div', 'kpi');
      t.appendChild(el(doc, 'small', null, k[0] + ' · 12 mo'));
      t.appendChild(el(doc, 'strong', 'amt' + k[2], money(k[1])));
      row.appendChild(t);
    });
    s.appendChild(row);
    var nets = list.map(function (m) { return num(m.income_cents) - num(m.spend_cents); });
    s.appendChild(trendChart(doc, 'In, out and net by month, ' + monthLong(data.months[0]) + ' to ' +
      monthLong(data.months[data.months.length - 1]), data.months, [
      { cls: 'tr-in', values: list.map(function (m) { return num(m.income_cents); }) },
      { cls: 'tr-out', values: list.map(function (m) { return num(m.spend_cents); }) },
      { cls: 'tr-net', values: nets }]));
    var labs = el(doc, 'div', 'trend-labs');
    data.months.forEach(function (mo) { labs.appendChild(el(doc, 'span', 'mlab', monthLabel(mo))); });
    s.appendChild(labs);
    var leg = el(doc, 'p', 'lleg');
    leg.appendChild(el(doc, 'span', 'key in', 'in'));
    leg.appendChild(el(doc, 'span', 'key out', 'out'));
    leg.appendChild(el(doc, 'span', 'key net', 'net'));
    var neg = nets.filter(function (n) { return n < 0; }).length;
    leg.appendChild(el(doc, 'span', null, neg + (neg === 1 ? ' month' : ' months') + ' with net below zero'));
    s.appendChild(leg);
    return s;
  }

  function budget(doc, data) {
    var b = budgetRows(data);
    var s = section(doc, 'budget', 'scale', 'Budget pace, ' + monthLong(b.month));
    if (!b.rows.length) {
      s.appendChild(el(doc, 'p', 'led-empty', 'no spending recorded this month or in the 3 months before'));
      return s;
    }
    s.appendChild(el(doc, 'p', 'lnote', 'This month so far against the average of the previous ' + b.base.length +
      ' full months. A group is flagged when it is more than 20% over that average, so a flag early in the ' +
      'month is real and a quiet group may still catch up.'));
    s.appendChild(el(doc, 'p', 'lnote bstat' + (b.flagged ? ' bad' : ''),
      b.flagged ? b.flagged + (b.flagged === 1 ? ' group is' : ' groups are') + ' more than 20% over'
        : 'no group is more than 20% over'));
    var max = 1;
    b.rows.forEach(function (r) { max = Math.max(max, r.now, r.avg); });
    var ol = el(doc, 'ol', 'brows');
    b.rows.forEach(function (r) {
      var li = el(doc, 'li', 'brow' + (r.flagged ? ' over' : ''));
      li.appendChild(el(doc, 'span', 'mname', r.group));
      var tag = r.flagged ? 'over +' + Math.round(r.over * 100) + '%' : (r.isNew ? 'new' : 'on pace');
      li.appendChild(el(doc, 'span', 'bflag' + (r.flagged ? ' on' : ''), tag));
      li.appendChild(el(doc, 'span', 'amt mamt', money(r.now)));
      li.appendChild(el(doc, 'small', 'mcount amt', 'avg ' + money(r.avg)));
      var track = el(doc, 'span', 'mtrack btrack');
      var fill = el(doc, 'i', 'mfill bfill');
      fill.style.width = (r.now / max * 100).toFixed(1) + '%';
      var mark = el(doc, 'i', 'bmark');
      mark.style.left = (r.avg / max * 100).toFixed(1) + '%';
      track.appendChild(fill);
      track.appendChild(mark);
      li.appendChild(track);
      ol.appendChild(li);
    });
    s.appendChild(ol);
    return s;
  }

  function debt(doc, data) {
    var s = section(doc, 'debt', 'anchor', 'Debt payments, 12 months');
    if (!Array.isArray(data.debt_monthly)) {
      s.appendChild(el(doc, 'p', 'led-empty', 'debt totals need snapshot schema 3: re-run tools/export_snapshot.py'));
      return s;
    }
    var list = seriesByMonth(data, data.debt_monthly);
    var total = sum(list, 'total_cents');
    if (total <= 0) {
      s.appendChild(el(doc, 'p', 'led-empty', 'no debt or loan payments recorded in the last 12 months'));
      return s;
    }
    var at = function (mo) {
      for (var i = 0; i < list.length; i++) if (list[i].month === mo) return num(list[i].total_cents);
      return 0;
    };
    var idx = data.months.indexOf(data.last_full_month);
    var cur = at(data.last_full_month), prev = idx > 0 ? at(data.months[idx - 1]) : 0;
    var row = el(doc, 'div', 'kpis');
    var k1 = el(doc, 'div', 'kpi');
    k1.appendChild(el(doc, 'small', null, monthLabel(data.last_full_month) + ' paid'));
    k1.appendChild(el(doc, 'strong', 'amt', money(cur)));
    k1.appendChild(delta(doc, cur, prev, false));
    var k2 = el(doc, 'div', 'kpi');
    k2.appendChild(el(doc, 'small', null, '12 mo total'));
    k2.appendChild(el(doc, 'strong', 'amt', money(total)));
    var k3 = el(doc, 'div', 'kpi');
    k3.appendChild(el(doc, 'small', null, 'Monthly average'));
    k3.appendChild(el(doc, 'strong', 'amt', money(total / data.months.length)));
    [k1, k2, k3].forEach(function (k) { row.appendChild(k); });
    s.appendChild(row);
    var max = 1;
    list.forEach(function (m) { max = Math.max(max, num(m.total_cents)); });
    var chart = el(doc, 'div', 'mbars dbars');
    list.forEach(function (m) {
      var col = el(doc, 'div', 'dcol');
      var pair = el(doc, 'div', 'mpair stack');
      var lp = el(doc, 'i', 'bloan'), dp = el(doc, 'i', 'bdebt');
      lp.style.height = (num(m.loan_payment_cents) / max * 100).toFixed(1) + '%';
      dp.style.height = (num(m.debt_payment_cents) / max * 100).toFixed(1) + '%';
      pair.appendChild(dp);
      pair.appendChild(lp);
      col.appendChild(pair);
      col.appendChild(el(doc, 'span', 'mlab', monthLabel(m.month)));
      chart.appendChild(col);
    });
    chart.setAttribute('role', 'img');
    chart.setAttribute('aria-label', 'Debt and loan payments by month, total ' + money(total));
    s.appendChild(chart);
    var leg = el(doc, 'p', 'lleg');
    leg.appendChild(el(doc, 'span', 'key dp', 'debt payments'));
    leg.appendChild(el(doc, 'span', 'amt', money(sum(list, 'debt_payment_cents'))));
    leg.appendChild(el(doc, 'span', 'key lp', 'loan payments'));
    leg.appendChild(el(doc, 'span', 'amt', money(sum(list, 'loan_payment_cents'))));
    s.appendChild(leg);
    return s;
  }

  function donut(doc, data) {
    var state = { month: data.last_full_month };
    var pick = el(doc, 'select', 'lselect');
    pick.setAttribute('aria-label', 'Month for the spend breakdown');
    data.months.forEach(function (m) {
      var o = el(doc, 'option', null, monthLong(m));
      o.value = m;
      pick.appendChild(o);
    });
    pick.value = state.month;
    var s = section(doc, 'donut', 'wheat', 'Where it went', pick);
    var wrap = el(doc, 'div', 'donut-wrap');
    s.appendChild(wrap);

    function draw() {
      clear(wrap);
      var by = data.spend_by_group[state.month] || {};
      var rows = data.groups.map(function (g) { return { g: g, v: num(by[g]) }; })
        .filter(function (r) { return r.v > 0; });
      var total = rows.reduce(function (a, r) { return a + r.v; }, 0);
      if (!rows.length) {
        wrap.appendChild(el(doc, 'p', 'led-empty', 'no spending recorded for ' + monthLong(state.month)));
        return;
      }
      var angles = donutAngles(rows.map(function (r) { return r.v; }));
      var circ = 2 * Math.PI * RING_R;
      var box = el(doc, 'div', 'donut');
      var svg = sv(doc, 'svg', { viewBox: '0 0 200 200', role: 'img', 'class': 'donut-svg',
                                 'aria-label': 'Spend by group for ' + monthLong(state.month) });
      svg.appendChild(sv(doc, 'circle', { cx: 100, cy: 100, r: RING_R, fill: 'none', 'class': 'ring-bg',
                                          'stroke-width': 28 }));
      var done = 0;
      rows.forEach(function (r, i) {
        var len = angles[i] / 360 * circ;
        var c = sv(doc, 'circle', {
          cx: 100, cy: 100, r: RING_R, fill: 'none', 'stroke-width': 28,
          'class': 'slice ' + colorClass(data, r.g), 'data-deg': angles[i].toFixed(6),
          'stroke-dasharray': len.toFixed(3) + ' ' + (circ - len).toFixed(3),
          'stroke-dashoffset': (-done / 360 * circ).toFixed(3), transform: 'rotate(-90 100 100)'
        });
        done += angles[i];
        svg.appendChild(c);
      });
      box.appendChild(svg);
      var center = el(doc, 'div', 'donut-center');
      center.appendChild(el(doc, 'small', null, 'spent'));
      center.appendChild(el(doc, 'strong', 'amt', money(total)));
      box.appendChild(center);
      wrap.appendChild(box);
      var list = el(doc, 'ol', 'legend');
      rows.sort(function (a, b) { return b.v - a.v; }).forEach(function (r) {
        var li = el(doc, 'li', 'leg-row');
        li.appendChild(el(doc, 'i', 'lg-dot ' + colorClass(data, r.g)));
        li.appendChild(el(doc, 'span', 'lg-name', r.g));
        li.appendChild(el(doc, 'span', 'amt lg-amt', money(r.v)));
        li.appendChild(el(doc, 'span', 'lg-pct', pct(r.v / total)));
        list.appendChild(li);
      });
      wrap.appendChild(list);
    }
    pick.onchange = function () { state.month = pick.value; draw(); };
    draw();
    return s;
  }

  function monthlyBars(doc, data) {
    var state = { owner: 'all' };
    var tabs = el(doc, 'div', 'seg');
    tabs.setAttribute('role', 'group');
    tabs.setAttribute('aria-label', 'Owner');
    var s = section(doc, 'bars', 'silo', 'In and out, 12 months', tabs);
    var body = el(doc, 'div', 'bars-body');
    s.appendChild(body);
    var buttons = OWNER_TABS.map(function (o) {
      var b = el(doc, 'button', 'segbtn', o);
      b.setAttribute('type', 'button');
      b.setAttribute('aria-pressed', String(o === state.owner));
      b.onclick = function () {
        state.owner = o;
        buttons.forEach(function (x, i) { x.setAttribute('aria-pressed', String(OWNER_TABS[i] === o)); });
        draw();
      };
      tabs.appendChild(b);
      return b;
    });

    var detail = null;
    function showDetail(month, m) {
      if (!detail) return;
      clear(detail);
      detail.appendChild(el(doc, 'span', 'key', monthLong(month)));
      detail.appendChild(el(doc, 'span', 'key in', 'in'));
      detail.appendChild(el(doc, 'span', 'amt', money(m.income_cents)));
      detail.appendChild(el(doc, 'span', 'key out', 'out'));
      detail.appendChild(el(doc, 'span', 'amt', money(m.spend_cents)));
    }

    function draw() {
      clear(body);
      var series = state.owner === 'all' ? data.monthly_all : (Array.isArray(data.owners[state.owner]) ?
        data.owners[state.owner] : []);
      var byMonth = {};
      series.forEach(function (m) { byMonth[m.month] = m; });
      var max = 1, tin = 0, tout = 0;
      data.months.forEach(function (mo) {
        var m = byMonth[mo] || {};
        max = Math.max(max, num(m.income_cents), num(m.spend_cents));
        tin += num(m.income_cents);
        tout += num(m.spend_cents);
      });
      var chart = el(doc, 'div', 'mbars');
      data.months.forEach(function (mo) {
        var m = byMonth[mo] || {};
        var col = el(doc, 'div', 'mcol');
        var pair = el(doc, 'div', 'mpair');
        var bi = el(doc, 'i', 'bin'), bo = el(doc, 'i', 'bout');
        bi.style.height = (num(m.income_cents) / max * 100).toFixed(1) + '%';
        bo.style.height = (num(m.spend_cents) / max * 100).toFixed(1) + '%';
        pair.appendChild(bi);
        pair.appendChild(bo);
        col.appendChild(pair);
        col.appendChild(el(doc, 'span', 'mlab', monthLabel(mo)));
        col.setAttribute('tabindex', '0');
        col.setAttribute('role', 'button');
        col.setAttribute('aria-label', 'Show ' + monthLong(mo));
        col.onclick = col.onfocus = col.onmouseenter = (function (month, row) {
          return function () { showDetail(month, row); };
        })(mo, m);
        chart.appendChild(col);
      });
      body.appendChild(chart);
      detail = el(doc, 'p', 'lleg ldetail');
      detail.appendChild(el(doc, 'span', 'key', 'tap a month'));
      body.appendChild(detail);
      var leg = el(doc, 'p', 'lleg');
      leg.appendChild(el(doc, 'span', 'key in', 'in'));
      leg.appendChild(el(doc, 'span', 'amt', money(tin)));
      leg.appendChild(el(doc, 'span', 'key out', 'out'));
      leg.appendChild(el(doc, 'span', 'amt', money(tout)));
      leg.appendChild(el(doc, 'span', 'key net', 'net'));
      leg.appendChild(el(doc, 'span', 'amt', money(tin - tout)));
      body.appendChild(leg);
    }
    draw();
    return s;
  }

  function merchants(doc, data) {
    var s = section(doc, 'merch', 'coin', 'Top merchants, last 90 days');
    var list = data.top_merchants_90d;
    if (!list.length) {
      s.appendChild(el(doc, 'p', 'led-empty', 'no spending in the last 90 days'));
      return s;
    }
    var max = 1;
    list.forEach(function (m) { max = Math.max(max, num(m.total_cents)); });
    var ol = el(doc, 'ol', 'merch');
    list.forEach(function (m) {
      var li = el(doc, 'li', 'mrow');
      li.appendChild(el(doc, 'span', 'mname', displayMerchant(m.description)));
      li.appendChild(el(doc, 'small', 'mcount', num(m.count) + '×'));
      li.appendChild(el(doc, 'span', 'amt mamt', money(m.total_cents)));
      var track = el(doc, 'span', 'mtrack');
      var fill = el(doc, 'i', 'mfill');
      fill.style.width = (num(m.total_cents) / max * 100).toFixed(1) + '%';
      track.appendChild(fill);
      li.appendChild(track);
      ol.appendChild(li);
    });
    s.appendChild(ol);
    return s;
  }

  function accounts(doc, data) {
    var s = section(doc, 'acct', 'barn', 'Accounts');
    var grid = el(doc, 'div', 'acards');
    if (!data.accounts.length) grid.appendChild(el(doc, 'p', 'led-empty', 'no accounts imported yet'));
    data.accounts.forEach(function (a) {
      var c = el(doc, 'div', 'lcard');
      var head = el(doc, 'header', 'lhead');
      head.appendChild(el(doc, 'h4', null, a.name));
      head.appendChild(el(doc, 'span', 'chip', a.owner));
      c.appendChild(head);
      c.appendChild(el(doc, 'p', 'lfacts', rows(a.rows)));
      c.appendChild(el(doc, 'p', 'lfacts', (a.min_date || '-') + ' to ' + (a.max_date || '-')));
      c.appendChild(el(doc, 'p', 'lfacts', 'last import ' + stamp(a.last_import)));
      grid.appendChild(c);
    });
    s.appendChild(grid);
    return s;
  }

  function recent(doc, data) {
    var state = { account: '' };
    var pick = el(doc, 'select', 'lselect');
    pick.setAttribute('aria-label', 'Filter by account');
    var all = el(doc, 'option', null, 'All accounts');
    all.value = '';
    pick.appendChild(all);
    data.accounts.forEach(function (a) {
      var o = el(doc, 'option', null, a.name);
      o.value = a.name;
      pick.appendChild(o);
    });
    var s = section(doc, 'recent', 'wheat', 'Recent transactions', pick);
    var list = el(doc, 'div', 'trows');
    s.appendChild(list);

    function draw() {
      clear(list);
      var rows = data.recent.filter(function (r) { return !state.account || r.account === state.account; });
      if (!rows.length) list.appendChild(el(doc, 'p', 'led-empty', 'no transactions'));
      rows.forEach(function (r) {
        var t = el(doc, 'div', 'trow');
        t.appendChild(el(doc, 'span', 'tdate', r.date));
        t.appendChild(el(doc, 'span', 'tdesc', r.description));
        t.appendChild(el(doc, 'span', 'amt tamt' + (num(r.amount_cents) > 0 ? ' pos' : ''), money(r.amount_cents)));
        t.appendChild(el(doc, 'span', 'tmeta', shortAccount(r.account) + ' · ' + r.owner +
          (r.category || r.source_category ? ' · ' + (r.category || r.source_category) : '')));
        list.appendChild(t);
      });
    }
    pick.onchange = function () { state.account = pick.value; draw(); };
    draw();
    return s;
  }

  /* Bills and payments read from email (tools/bills_mail.py, docs/BILLS.md). Optional key: older snapshots have none,
     and then nothing is drawn. A record of what billers said, kept apart from the bank rows above. */
  var BILL_STATUS = { paid: 'paid', minimum_paid: 'minimum paid', nothing_due: 'nothing due', overdue: 'overdue', due: 'due',
                      check: 'check this one', payment: 'payment' };
  function bills(doc, data) {
    if (!Array.isArray(data.bills) || !data.bills.length) return null;
    var s = section(doc, 'bills', 'coin', 'Bills from email');
    var list = el(doc, 'div', 'trows');
    s.appendChild(list);
    data.bills.forEach(function (b) {
      if (!b || typeof b !== 'object') return;
      var status = BILL_STATUS[b.status] || 'check this one';
      var t = el(doc, 'div', 'trow bill-' + (BILL_STATUS[b.status] ? b.status : 'check'));
      t.appendChild(el(doc, 'span', 'tdate', b.kind === 'bill' && b.due_date ? b.due_date : b.date));
      t.appendChild(el(doc, 'span', 'tdesc', String(b.biller || 'Unknown') + (b.kind === 'payment' ? ' payment' : ' bill')));
      t.appendChild(el(doc, 'span', 'amt tamt' + (b.kind === 'payment' ? ' pos' : ''),
                       b.amount_cents === null || b.amount_cents === undefined ? 'no amount' : money(b.amount_cents)));
      var meta = status;
      if (b.kind === 'bill' && b.minimum_cents !== null && b.minimum_cents !== undefined) meta += ' · minimum ' + money(b.minimum_cents);
      if (b.paid_cents !== null && b.paid_cents !== undefined) meta += ' · paid ' + money(b.paid_cents) + (b.paid_date ? ' on ' + b.paid_date : '');
      if (b.kind === 'bill') meta += ' · emailed ' + b.date;
      t.appendChild(el(doc, 'span', 'tmeta', meta));
      list.appendChild(t);
    });
    return s;
  }

  /* render(container, data[, document]) -> true when a snapshot was drawn. Never throws on bad input. */
  function render(container, data, doc) {
    doc = doc || root.document;
    clear(container);
    var ok = false;
    try {
      if (valid(data)) {
        var frag = [headerStrip(doc, data), kpis(doc, data), cashFlow(doc, data), bills(doc, data), budget(doc, data),
                    debt(doc, data), donut(doc, data), monthlyBars(doc, data),
                    merchants(doc, data), accounts(doc, data), recent(doc, data)];
        frag.forEach(function (n) { if (n) container.appendChild(n); });
        ok = true;
      }
    } catch (e) {
      ok = false;
    }
    if (!ok) {
      clear(container);
      container.appendChild(el(doc, 'p', 'led-empty', 'no snapshot yet'));
    }
    return ok;
  }

  var api = { render: render, money: money, donutAngles: donutAngles, valid: valid, displayMerchant: displayMerchant,
              budgetRows: budgetRows };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.CodyLedger = api;
})(typeof window !== 'undefined' ? window : globalThis);
