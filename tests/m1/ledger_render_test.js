// Renders web/ledger.js (schema 2 and 3) against a fake DOM and prints a JSON summary. Run by test_snapshot.py:
//   node tests/m1/ledger_render_test.js
// The fake DOM throws if anything assigns innerHTML/outerHTML or calls insertAdjacentHTML, and it records every
// element created (HTML and SVG), so hostile text can only ever reach the page as text.
'use strict';
const path = require('path');
const api = require(path.join(__dirname, '..', '..', 'web', 'ledger.js'));

const created = [];
class El {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.className = ''; this.style = {}; this.attrs = {};
    this._text = ''; this.value = ''; this.hidden = false; created.push(tag);
  }
  get textContent() { return this._text; }
  set textContent(v) { this._text = String(v); if (v === '') this.children = []; }
  appendChild(c) { this.children.push(c); return c; }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === 'class') this.className = String(v); }
  getAttribute(k) { return this.attrs[k]; }
  set innerHTML(v) { throw new Error('innerHTML assigned'); }
  set outerHTML(v) { throw new Error('outerHTML assigned'); }
  insertAdjacentHTML() { throw new Error('insertAdjacentHTML called'); }
}
const doc = {
  createElement: (t) => new El(t),
  createElementNS: (ns, t) => { if (ns !== 'http://www.w3.org/2000/svg') throw new Error('bad ns'); return new El(t); },
};
const walk = (e, out) => { out.push(e); (e.children || []).forEach((c) => walk(c, out)); return out; };
const has = (e, cls) => String(e.className).split(/\s+/).includes(cls);

const EVIL = '<script>alert("x")</script> O\'REILLY "AUTO" <img src=x onerror=alert(1)>';
const months = Array.from({ length: 12 }, (_, i) => `${i < 10 ? 2029 : 2030}-${String(((i + 2) % 12) + 1).padStart(2, '0')}`);
// months: 2029-03 .. 2029-12, 2030-01, 2030-02
const groups = ['Groceries', 'Dining', 'Fuel & Auto', 'Home & Bills', 'Debt Service', 'Shopping', 'Fun & Hobbies', 'Taxes & Fees', 'Uncategorized'];
const series = (k) => months.map((mo, i) => ({ month: mo, income_cents: 100000 + i * k, spend_cents: 60000 + i * 700,
  net_cents: 40000 + i * (k - 700), transfers_cents: 5000 }));
const sbg = {};
months.forEach((mo, i) => {
  sbg[mo] = {}; groups.forEach((g, j) => { sbg[mo][g] = (i === 4 && j % 2) ? 0 : (j + 1) * 1000 + i * 13; });
});
// Budget room fixtures (current month is months[11], the 3 before it are months[8..10]; their average for group j
// is (j + 1) * 1000 + 117):
//   Dining (j=1) 5000 vs avg 2117 -> flagged; Fuel & Auto (j=2) 3741 vs 3117 (limit 3740.4) -> flagged;
//   Debt Service (j=4) 6140 vs 5117 (limit 6140.4) -> NOT flagged (boundary). A group with no history is
//   exercised on a variant below (zeroing it here would remove a donut slice).
sbg[months[11]]['Dining'] = 5000;
sbg[months[11]]['Fuel & Auto'] = 3741;
sbg[months[11]]['Debt Service'] = 6140;
sbg[months[11]]['Groceries'] = 1300;
const debtMonthly = months.map((mo, i) => ({ month: mo, debt_payment_cents: 20000 + i * 100,
  loan_payment_cents: i >= 2 ? 15000 : 0, total_cents: 20000 + i * 100 + (i >= 2 ? 15000 : 0) }));
const data = {
  schema: 3, debt_monthly: debtMonthly, generated_at: '2030-02-10T06:00:00+00:00', needs_review: 3,
  months, last_full_month: '2030-01', groups,
  accounts: [
    { name: 'Synth Bank/' + EVIL, owner: 'joint', rows: 12, min_date: '2029-03-02', max_date: '2030-02-09',
      last_import: '2030-02-10T05:59:00+00:00', monthly: series(900) },
    { name: 'Synth Bank/Savings', owner: 'cody', rows: 1, min_date: null, max_date: null, last_import: null, monthly: series(0) },
  ],
  monthly_all: series(1000),
  spend_by_group: sbg,
  uncategorized_share: Object.fromEntries(months.map((m, i) => [m, i / 40])),
  owners: { cody: series(800), partner: series(200), joint: series(0) },
  top_merchants_90d: [{ description: EVIL, count: 5, total_cents: 12000 }, { description: 'SHOP B', count: 1, total_cents: 600 },
    { description: 'PURCHASE POS ACME', count: 2, total_cents: 500 }],
  recent: [{ date: '2030-02-09', account: 'Synth Bank/' + EVIL, description: EVIL, amount_cents: -4999,
             owner: 'cody', source_category: EVIL, category: 'Dining' },
           { date: '2030-02-08', account: 'Synth Bank/Savings', description: 'PAYROLL', amount_cents: 100000,
             owner: 'joint', source_category: 'Payroll' }],
};

function snapshot(d) {
  const root = new El('div');
  const drawn = api.render(root, d, doc);
  return { root, drawn, all: walk(root, []) };
}

const main = snapshot(data);
const texts = main.all.map((e) => e.textContent).filter((t) => t !== '');

// Exercise every interactive control: they must redraw without throwing.
let controlsOk = true;
try {
  main.all.filter((e) => e.tagName === 'select').forEach((sel) => {
    sel.children.forEach((o) => { sel.value = o.value; sel.onchange && sel.onchange(); });
  });
  main.all.filter((e) => has(e, 'segbtn')).forEach((b) => b.onclick && b.onclick());
  main.all.filter((e) => has(e, 'mcol')).forEach((c) => { c.onclick && c.onclick(); });
  main.all.filter((e) => has(e, 'linkbtn')).forEach((b) => b.onclick && b.onclick());
} catch (e) { controlsOk = false; }

// The owner toggle must change the data shown, not just the button state.
const detailFor = (btnIdx) => {
  const r = snapshot(data);
  const btns = r.all.filter((e) => has(e, 'segbtn'));
  btns[btnIdx].onclick();
  const cols = walk(r.root, []).filter((e) => has(e, 'mcol'));
  cols[cols.length - 1].onclick();
  const det = walk(r.root, []).filter((e) => has(e, 'ldetail'))[0];
  return det.children.map((c) => c.textContent);
};
const ownerDetail = { all: detailFor(0), cody: detailFor(1), partner: detailFor(2), joint: detailFor(3) };

const sliceDegs = main.all.filter((e) => has(e, 'slice')).map((e) => Number(e.attrs['data-deg']));
const dollarLeaves = main.all.filter((e) => e.children.length === 0 && /\$\d/.test(e.textContent));
const bad = [null, undefined, {}, [], 'x', 7, { schema: 2 }, { schema: 1, accounts: [], recent: [] },
  { ...data, schema: 1 }, { ...data, schema: 4 }, { ...data, debt_monthly: null }, { ...data, debt_monthly: 'x' }, { ...data, spend_by_group: [] }, { ...data, groups: 'nope' }, { ...data, owners: null },
  { ...data, months: ['2030-01'] }, { ...data, monthly_all: 'x' }, { ...data, accounts: [null] }];
const badResults = bad.map((d) => {
  try {
    const r = snapshot(d);
    return { drawn: r.drawn, text: r.root.children.map((c) => c.textContent) };
  } catch (e) { return { threw: String(e) }; }
});

// Two mounts from the same data object must be fully independent: the renderer keeps no shared state.
const isolation = (() => {
  const before = JSON.stringify(data);
  const A = snapshot(data), B = snapshot(data);
  const view = (r) => {
    const all = walk(r.root, []);
    const sel = all.filter((e) => e.tagName === 'select' && e.attrs['aria-label'] === 'Month for the spend breakdown')[0];
    const legend = all.filter((e) => e.tagName === 'ol' && has(e, 'legend'))[0];
    const pressed = all.filter((e) => has(e, 'segbtn')).map((b) => b.attrs['aria-pressed']);
    const bars = all.filter((e) => has(e, 'mpair')).map((p) => p.children.map((c) => c.style.height).join('/')).join(',');
    return { month: sel.value, legend: walk(legend, []).map((e) => e.textContent).join('|'), pressed, bars,
      slices: all.filter((e) => has(e, 'slice')).length };
  };
  const b0 = view(B);
  // A: owner -> cody, month -> an older month with different numbers
  walk(A.root, []).filter((e) => has(e, 'segbtn'))[1].onclick();
  const selA = walk(A.root, []).filter((e) => e.tagName === 'select' && e.attrs['aria-label'] === 'Month for the spend breakdown')[0];
  selA.value = months[2]; selA.onchange();
  const a1 = view(A), b1 = view(B);
  return { aChanged: a1.month === months[2] && a1.pressed[1] === 'true' && a1.pressed[0] === 'false',
           bUntouched: JSON.stringify(b0) === JSON.stringify(b1), legendDiffers: a1.legend !== b1.legend,
           barsDiffer: a1.bars !== b1.bars, dataUnchanged: JSON.stringify(data) === before,
           bDefaults: b1.month === '2030-01' && b1.pressed[0] === 'true' };
})();

// Room cards: cash flow, budget pace, debt.
const leaves = (cls) => {
  const s = main.all.filter((e) => e.tagName === 'section' && has(e, cls))[0];
  return s ? walk(s, []).filter((e) => e.children.length === 0 && e.textContent !== '').map((e) => e.textContent) : [];
};
const sectionLeaves = (d, cls) => {
  const r = snapshot(d);
  const s = r.all.filter((e) => e.tagName === 'section' && has(e, cls))[0];
  return s ? walk(s, []).filter((e) => e.children.length === 0 && e.textContent !== '').map((e) => e.textContent) : null;
};
const nothing = { ...data, monthly_all: months.map((m) => ({ month: m, income_cents: 0, spend_cents: 0, net_cents: 0, transfers_cents: 0 })),
  spend_by_group: {}, debt_monthly: months.map((m) => ({ month: m, debt_payment_cents: 0, loan_payment_cents: 0, total_cents: 0 })) };
const schema2 = { ...data, schema: 2 };
delete schema2.debt_monthly;
const budgetCalc = api.budgetRows(data);
const noHistory = { ...data, spend_by_group: { ...data.spend_by_group } };
[8, 9, 10].forEach((i) => { noHistory.spend_by_group[months[i]] = { ...data.spend_by_group[months[i]], 'Taxes & Fees': 0 }; });
const newRow = api.budgetRows(noHistory).rows.filter((r) => r.group === 'Taxes & Fees')[0];
const budgetEvil = { ...data, groups: data.groups.concat([EVIL]),
  spend_by_group: { ...data.spend_by_group, [months[11]]: { ...data.spend_by_group[months[11]], [EVIL]: 900 } } };
const rooms = {
  cash: leaves('lsec-cash'),
  budget: leaves('lsec-budget'),
  debt: leaves('lsec-debt'),
  budgetRows: budgetCalc.rows.map((r) => [r.group, r.flagged, r.isNew, r.now, r.avg]),
  newRow: [newRow.flagged, newRow.isNew, newRow.avg], budgetFlagged: budgetCalc.flagged, budgetBase: budgetCalc.base,
  recentMeta: main.all.filter((e) => has(e, 'tmeta')).map((e) => e.textContent),
  snapshotStamp: texts.filter((t) => /^\d{4}-\d\d-\d\d \d\d:\d\d/.test(t)),
  trendLines: main.all.filter((e) => e.tagName === 'polyline').map((e) => String(e.className)),
  trendPointCounts: main.all.filter((e) => e.tagName === 'polyline').map((e) => e.attrs.points.split(' ').length),
  trendPointsFinite: main.all.filter((e) => e.tagName === 'polyline')
    .every((e) => e.attrs.points.split(/[ ,]/).every((n) => isFinite(Number(n)))),
  debtBars: main.all.filter((e) => has(e, 'dcol')).length,
  empty: { cash: sectionLeaves(nothing, 'lsec-cash'), budget: sectionLeaves(nothing, 'lsec-budget'),
           debt: sectionLeaves(nothing, 'lsec-debt') },
  schema2Debt: sectionLeaves(schema2, 'lsec-debt'),
  schema2Drawn: snapshot(schema2).drawn,
  evilBudgetAsText: sectionLeaves(budgetEvil, 'lsec-budget').filter((t) => t === EVIL).length,
};
// Bills read from email (optional key): synthetic rows, one hostile biller name, one unknown status.
const withBills = { ...data, bills: [
  { biller: 'Synth Power', kind: 'bill', status: 'paid', amount_cents: 12345, minimum_cents: null, due_date: '2030-02-20',
    date: '2030-02-01', paid_cents: 12345, paid_date: '2030-02-08' },
  { biller: 'Synth Card', kind: 'bill', status: 'minimum_paid', amount_cents: 50000, minimum_cents: 2500, due_date: '2030-02-15',
    date: '2030-01-25', paid_cents: 2500, paid_date: '2030-02-10' },
  { biller: EVIL, kind: 'bill', status: 'bogus', amount_cents: null, minimum_cents: null, due_date: null, date: '2030-02-02',
    paid_cents: null, paid_date: null },
  { biller: 'Synth Insurance', kind: 'payment', status: 'payment', amount_cents: 9910, minimum_cents: null, due_date: null,
    date: '2030-02-05', paid_cents: null, paid_date: null },
  null] };
const billSnap = snapshot(withBills);
const billSec = billSnap.all.filter((e) => e.tagName === 'section' && has(e, 'lsec-bills'))[0];
rooms.bills = {
  drawn: billSnap.drawn,
  order: billSnap.all.filter((e) => e.tagName === 'section' && String(e.className).startsWith('lsec')).map((e) => e.className),
  rows: billSec ? walk(billSec, []).filter((e) => has(e, 'trow')).map((e) => String(e.className)) : null,
  leaves: billSec ? walk(billSec, []).filter((e) => e.children.length === 0 && e.textContent !== '').map((e) => e.textContent) : null,
  emptyListDrawsNothing: snapshot({ ...data, bills: [] }).all.filter((e) => has(e, 'lsec-bills')).length,
};

const angleSets = [[1, 2, 3], [5], [0, 0, 7, 0], [1e-9, 1], [33.3, 33.3, 33.4], [], [0, 0]];
console.log(JSON.stringify({
  drawn: main.drawn, controlsOk, isolation,
  evilAsText: texts.filter((t) => t === EVIL).length,
  evilInAnyText: texts.some((t) => t.includes('<script>')),
  scriptElements: created.filter((t) => t === 'script' || t === 'img' || t === 'iframe').length,
  sectionClasses: main.all.filter((e) => e.tagName === 'section' && String(e.className).startsWith('lsec'))
    .map((e) => e.className),
  sliceClasses: main.all.filter((e) => has(e, 'slice')).map((e) => String(e.className).split(/\s+/).pop()),
  dotClasses: main.all.filter((e) => has(e, 'lg-dot')).map((e) => String(e.className).split(/\s+/).pop()),
  legendNames: main.all.filter((e) => e.tagName === 'ol' && has(e, 'legend')).flatMap((ol) => walk(ol, []))
    .filter((e) => e.children.length === 0).map((e) => e.textContent),
  sliceCount: sliceDegs.length, sliceSum: sliceDegs.reduce((a, b) => a + b, 0),
  angleSums: angleSets.map((a) => api.donutAngles(a).reduce((x, y) => x + y, 0)),
  ownerDetail,
  rowsSingular: texts.includes('1 row'), rowsPluralBug: texts.some((t) => /1 rows/.test(t)), rows12: texts.includes('12 rows'),
  merchantNames: main.all.filter((e) => has(e, 'mname')).map((e) => e.textContent),
  merchantStored: data.top_merchants_90d.map((m) => m.description),
  anglesProportion: api.donutAngles([1, 1, 2]),
  angleLens: angleSets.map((a) => api.donutAngles(a).length),
  barCols: main.all.filter((e) => has(e, 'mcol')).length,
  merchRows: main.all.filter((e) => has(e, 'mrow')).length,
  accountCards: main.all.filter((e) => has(e, 'lcard')).length,
  txRows: main.all.filter((e) => has(e, 'trow')).length,
  dollarLeafCount: dollarLeaves.length,
  dollarLeavesWithoutAmt: dollarLeaves.filter((e) => !has(e, 'amt')).length,
  hasTitleWithMoney: main.all.some((e) => e.title && /\$/.test(e.title)),
  badResults, rooms,
  money: [api.money(-4999), api.money(123456789), api.money(5), api.money(0), api.money('x')],
}));
