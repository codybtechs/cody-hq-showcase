/* Market stall interior: a procedural isometric room in the barn's pixel style (same projection, same wall and floor
   treatment), drawn with DOM calls only. Nothing here is built from markup: static art is shapes, and every readout is a
   text node or a number turned into a coordinate. The props are the stall's data, each a focusable button that selects a
   detail view (the page decides what a view shows); the only exit is the door mat. Read-only: no control here sends
   anything anywhere, and this file never fetches.

     CodyStall.init({ doc, base, lit, hit, onSelect(view), onLeave() }) -> { update(facts, why), ids }
   `facts` is CodyMarket.build(...).facts (plain strings and numbers), or null with `why` when there is no snapshot. */
(function (root) {
  'use strict';

  var NS = 'http://www.w3.org/2000/svg';
  var QX = 340, QY = 126, QW = 48, QH = 24, WH = 112;
  var EDGE = { stroke: '#4a3626', 'stroke-width': 0.6, 'stroke-linejoin': 'round' };
  var LAMP = { ok: '#2f9e6b', warn: '#e0b23a', bad: '#d6453a', off: '#8a8f94' };
  var D = null;

  /* ---- builders ---- */
  function mk(tag, attrs, kids) {
    var e = D.createElementNS(NS, tag);
    Object.keys(attrs || {}).forEach(function (k) { e.setAttribute(k, String(attrs[k])); });
    (kids || []).forEach(function (c) { if (c) e.appendChild(c); });
    return e;
  }
  function add(parent) { for (var i = 1; i < arguments.length; i++) if (arguments[i]) parent.appendChild(arguments[i]); return parent; }
  function wipe(node) { node.textContent = ''; }
  function Q(x, y, z) { z = z || 0; return [QX + (x - y) * QW / 2, QY + (x + y) * QH / 2 - z]; }
  function pts(a) { return a.map(function (p) { return p[0].toFixed(1) + ',' + p[1].toFixed(1); }).join(' '); }
  function pg(a, fill, extra, opacity) {
    var at = { points: pts(a), fill: fill };
    if (opacity !== undefined) at.opacity = opacity;
    Object.keys(extra || {}).forEach(function (k) { at[k] = extra[k]; });
    return mk('polygon', at);
  }
  function ln(a, b, c, w) { return mk('line', { x1: a[0].toFixed(1), y1: a[1].toFixed(1), x2: b[0].toFixed(1), y2: b[1].toFixed(1), stroke: c, 'stroke-width': w || 1 }); }
  function rc(x, y, w, h, fill, opacity) { return mk('rect', { x: x, y: y, width: w, height: h, fill: fill, opacity: opacity === undefined ? 1 : opacity }); }
  function ci(x, y, r, fill, extra) { var at = { cx: x, cy: y, r: r, fill: fill }; Object.keys(extra || {}).forEach(function (k) { at[k] = extra[k]; }); return mk('circle', at); }
  function T(text, attrs) { var e = mk('text', attrs); e.textContent = String(text); return e; }
  /* An iso box: front-left face (y1), right face (x1) and top. */
  function box(x0, y0, w, d, z0, z1, top, left, right) {
    var x1 = x0 + w, y1 = y0 + d;
    return mk('g', {}, [pg([Q(x0, y1, z0), Q(x1, y1, z0), Q(x1, y1, z1), Q(x0, y1, z1)], left, EDGE),
                        pg([Q(x1, y0, z0), Q(x1, y1, z0), Q(x1, y1, z1), Q(x1, y0, z1)], right, EDGE),
                        pg([Q(x0, y0, z1), Q(x1, y0, z1), Q(x1, y1, z1), Q(x0, y1, z1)], top, EDGE)]);
  }
  /* Text laid on a wall or a face: angle is +26.57 along the right wall (and x-facing faces), -26.57 along the left wall. */
  function wallText(p, ang, text, size, fill, extra) {
    var at = { transform: 'translate(' + p[0].toFixed(1) + ' ' + p[1].toFixed(1) + ') skewY(' + ang + ')', 'text-anchor': 'middle', 'font-size': size, fill: fill,
               'font-family': 'JetBrains Mono,monospace', 'font-weight': 700 };
    Object.keys(extra || {}).forEach(function (k) { at[k] = extra[k]; });
    return T(text, at);
  }
  /* Keep a long readout inside its board: squeeze the glyphs rather than let them run off. */
  function fitText(el, text, size, maxW) {
    var w = String(text).length * size * 0.6;
    if (w > maxW) { el.setAttribute('textLength', String(maxW)); el.setAttribute('lengthAdjust', 'spacingAndGlyphs'); }
    else { el.removeAttribute('textLength'); el.removeAttribute('lengthAdjust'); }
  }

  /* ---- the room ---- */
  function walls(base, lit) {
    var a, b, i;
    for (a = 0; a < 8; a++) for (b = 0; b < 8; b++) {
      add(base, pg([Q(a, b), Q(a + 1, b), Q(a + 1, b + 1), Q(a, b + 1)], (a + b) % 2 ? '#cfa56b' : '#c49b63'));
    }
    for (a = 1; a < 8; a++) add(base, ln(Q(a, 0), Q(a, 8), '#a97f4c', 0.5));
    add(base, pg([Q(0, 8), Q(8, 8), Q(8, 8, -12), Q(0, 8, -12)], '#7d5a39', EDGE), pg([Q(8, 0), Q(8, 8), Q(8, 8, -12), Q(8, 0, -12)], '#6b4a2f', EDGE));
    add(base, pg([Q(0, 0), Q(0, 8), Q(0, 8, WH), Q(0, 0, WH)], '#8fa384', EDGE), pg([Q(0, 0), Q(8, 0), Q(8, 0, WH), Q(0, 0, WH)], '#a3b894', EDGE));
    for (a = 1; a < 16; a++) add(base, ln(Q(0, a / 2, 0), Q(0, a / 2, WH), '#788d6d', 0.6), ln(Q(a / 2, 0, 0), Q(a / 2, 0, WH), '#8aa07b', 0.6));
    /* striped awning along the top of both walls */
    for (a = 0; a < 16; a++) {
      var c = a % 2 ? '#f3ede2' : '#b5473a';
      add(base, pg([Q(a / 2, 0, WH - 15), Q((a + 1) / 2, 0, WH - 15), Q((a + 1) / 2, 0, WH), Q(a / 2, 0, WH)], c),
        pg([Q(0, a / 2, WH - 15), Q(0, (a + 1) / 2, WH - 15), Q(0, (a + 1) / 2, WH), Q(0, a / 2, WH)], c, null, 0.92),
        pg([Q(a / 2, 0, WH - 15), Q((a + 1) / 2, 0, WH - 15), Q((a + .5) / 2, 0, WH - 20)], c),
        pg([Q(0, a / 2, WH - 15), Q(0, (a + 1) / 2, WH - 15), Q(0, (a + .5) / 2, WH - 20)], c, null, 0.92));
    }
    add(base, ln(Q(0, 0, 0), Q(0, 0, WH), '#6f4a2a', 3),
      pg([Q(0, 0, 0), Q(8, 0, 0), Q(8, 0, 5), Q(0, 0, 5)], '#7a5231'), pg([Q(0, 0, 0), Q(0, 8, 0), Q(0, 8, 5), Q(0, 0, 5)], '#6a4527'));
    /* wall lanterns */
    [Q(0, 5.2, 74), Q(0, 6.7, 74)].forEach(function (p) {
      add(base, ln([p[0], p[1] - 8], [p[0], p[1] - 3], '#3a2c1e', 1.4), rc(p[0] - 4.5, p[1] - 3, 9, 11, '#3a2c1e'), rc(p[0] - 3, p[1] - 1.5, 6, 8, '#ffd36b'));
      add(lit, ci(p[0].toFixed(1), (p[1] + 2).toFixed(1), 40, 'url(#sglow)'));
    });
  }

  function init(o) {
    D = o.doc || root.document;
    var base = o.base, lit = o.lit, hit = o.hit;
    var onSelect = o.onSelect || function () {}, onLeave = o.onLeave || function () {};
    wipe(base); wipe(lit); wipe(hit);
    walls(base, lit);

    var ids = [], hits = {};
    function press(e, fn) {
      e.addEventListener('click', fn);
      e.addEventListener('keydown', function (ev) { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); fn(); } });
    }
    /* A transparent, focusable target; `view` is the detail it selects. */
    function target(id, shape, view, label) {
      shape.setAttribute('class', 'hit'); shape.setAttribute('id', id); shape.setAttribute('tabindex', '0'); shape.setAttribute('role', 'button');
      shape.setAttribute('aria-label', label); shape.setAttribute('data-view', view);
      press(shape, function () { onSelect(view); });
      hit.appendChild(shape); hits[id] = shape; ids.push(id);
      return shape;
    }
    function poly(a) { return mk('polygon', { points: pts(a) }); }
    function area(x0, x1, y0, y1, z0, z1) {
      return poly([Q(x0, y1, z0), Q(x1, y1, z0), Q(x1, y0, z0), Q(x1, y0, z1), Q(x0, y0, z1), Q(x0, y1, z1)]);
    }

    /* floor items are drawn back to front */
    var items = [];
    function item(k, node) { items.push({ k: k, n: node }); }
    var rug = mk('g', {}, [pg([Q(2.4, 2.0), Q(6.4, 2.0), Q(6.4, 6.3), Q(2.4, 6.3)], '#7a2c22', EDGE),
      pg([Q(2.7, 2.3), Q(6.1, 2.3), Q(6.1, 6.0), Q(2.7, 6.0)], 'none', { stroke: '#e8c36a', 'stroke-width': 1.2 })]);
    add(base, rug);

    /* door mat: the way out */
    var mat = pg([Q(6.4, 6.4), Q(7.6, 6.4), Q(7.6, 7.6), Q(6.4, 7.6)], '#3c4a57', { id: 'smat', stroke: '#e0b23a', 'stroke-width': 1.4 });
    var mc = Q(7, 7);
    add(base, mat, mk('path', { d: 'M' + (mc[0] - 6) + ',' + (mc[1] + 1) + ' l6,-5 l6,5 M' + mc[0] + ',' + (mc[1] - 4) + ' v8', fill: 'none', stroke: '#e0b23a', 'stroke-width': 1.4,
      transform: 'rotate(180 ' + mc[0] + ' ' + mc[1] + ')' }));

    /* counter along the left wall; the crates sit on it */
    item(5.4, add(mk('g'), box(0.3, 2.9, 1.0, 3.4, 0, 30, '#c79a63', '#a9794a', '#8f6238'),
      ln(Q(1.3, 2.9, 15), Q(1.3, 6.3, 15), '#7a5231', 1), ln(Q(1.3, 2.9, 7), Q(1.3, 6.3, 7), '#7a5231', 0.6),
      wallText(Q(1.3, 4.6, 19), -26.57, 'WEIGH STATION', 5.5, '#3a2c1e')));
    var gCrates = mk('g');
    item(5.5, gCrates);

    /* dusty crates in the back corner */
    var gStale = mk('g');
    item(1.9, gStale);

    /* the trader's desk, with the ledger book */
    item(8.3, add(mk('g'), box(3.4, 3.0, 2.6, 1.2, 0, 18, '#d6b07a', '#a9794a', '#8f6238'),
      box(3.9, 3.15, 1.0, 0.14, 18, 36, '#2b2f36', '#1f9a8a', '#20242a'), box(3.95, 3.5, 0.9, 0.4, 18, 19.5, '#c9ccd1', '#aeb2b8', '#9a9ea4'),
      box(5.05, 3.3, 0.8, 0.6, 18, 21, '#f3ede2', '#d9d0c0', '#b5473a'), ln(Q(5.45, 3.3, 21), Q(5.45, 3.9, 21), '#8a7a5a', 0.8)));
    var deskLabel = wallText(Q(4.7, 4.2, 9), 26.57, '', 6, '#2b2118', { 'class': 'amt' });
    var deskTitle = wallText(Q(4.7, 4.2, 14), 26.57, 'PAPER DESK', 5, '#3a2c1e');
    item(8.35, add(mk('g'), deskTitle, deskLabel));

    /* signal lantern post */
    var gPost = mk('g'), postGlow = ci(0, 0, 38, 'url(#sglow)', { opacity: 0.55 });
    var pp = Q(7.35, 2.75, 78);
    item(10.1, add(mk('g'), box(7.25, 2.65, 0.25, 0.25, 0, 66, '#6f5238', '#5e4630', '#4e3a26'), gPost));
    add(lit, mk('g', { transform: 'translate(' + pp[0].toFixed(1) + ' ' + pp[1].toFixed(1) + ')' }, [postGlow]));
    var postPlate = rc((pp[0] - 21).toFixed(1), (pp[1] + 13).toFixed(1), 42, 10, '#f3ede2');
    postPlate.setAttribute('stroke', '#8a6a48'); postPlate.setAttribute('stroke-width', '.6');
    var postTx = T('', { x: pp[0].toFixed(1), y: (pp[1] + 20.5).toFixed(1), 'text-anchor': 'middle', 'font-size': 6, fill: '#2b2118', 'font-family': 'JetBrains Mono,monospace', 'font-weight': 700 });

    /* plant in the bottom-left corner, like the barn's */
    item(12, add(mk('g'), box(0.5, 7.0, 0.7, 0.7, 0, 12, '#8a6440', '#6b4a2f', '#5e3d22'),
      ci(Q(0.85, 7.35, 18)[0].toFixed(1), Q(0.85, 7.35, 18)[1].toFixed(1), 9, '#4f9a3e'), ci((Q(0.85, 7.35, 18)[0] - 4).toFixed(1), (Q(0.85, 7.35, 18)[1] - 6).toFixed(1), 6, '#6bb356')));

    /* wall props: stale sign, chalkboard, bell, barometer */
    var wall = mk('g');
    var staleT1 = wallText(Q(1.42, 0, 70), 26.57, 'STALE OPEN', 6.5, '#f4efe3');
    var staleT2 = wallText(Q(1.42, 0, 59), 26.57, '', 6, '#f4efe3');
    add(wall, pg([Q(0.25, 0, 50), Q(2.6, 0, 50), Q(2.6, 0, 82), Q(0.25, 0, 82)], '#3a2c1e', EDGE), staleT1, staleT2);

    add(wall, pg([Q(2.8, 0, 36), Q(6.0, 0, 36), Q(6.0, 0, 98), Q(2.8, 0, 98)], '#5e3d22', EDGE), pg([Q(2.92, 0, 39), Q(5.88, 0, 39), Q(5.88, 0, 95), Q(2.92, 0, 95)], '#2f3b35', EDGE));
    var bc = Q(4.4, 0, 0);
    var bTitle = wallText([bc[0], bc[1] - 87 + 0], 26.57, 'PORTFOLIO', 6, '#cfe0d4', { 'font-weight': 400 });
    var bValue = wallText([bc[0], bc[1] - 73], 26.57, '', 12, '#f4efe3', { 'class': 'amt' });
    var bPowerL = wallText([bc[0], bc[1] - 58], 26.57, 'BUYING POWER', 5.5, '#cfe0d4', { 'font-weight': 400 });
    var bPower = wallText([bc[0], bc[1] - 47], 26.57, '', 8.5, '#e8c36a', { 'class': 'amt' });
    var bNote = wallText([bc[0], bc[1] - 60], 26.57, '', 7, '#f4efe3');
    add(wall, bTitle, bValue, bPowerL, bPower, bNote);

    /* bell on the right wall: the bot's health */
    var bellP = Q(6.95, 0.1, 86);
    var bell = mk('g', { transform: 'translate(' + bellP[0].toFixed(1) + ' ' + bellP[1].toFixed(1) + ')' });
    add(wall, ln([bellP[0] - 9, bellP[1] - 12], [bellP[0] + 9, bellP[1] - 12], '#3a2c1e', 2.4), ln([bellP[0], bellP[1] - 12], [bellP[0], bellP[1] - 7], '#3a2c1e', 1.2));
    var bellBody = mk('path', { d: 'M-9,11 Q-9,-4 0,-7 Q9,-4 9,11 Z', fill: '#c9a24a', stroke: '#6b5320', 'stroke-width': 0.8 });
    var bellSwing = mk('g', { 'class': 'swing-wrap' }, [bellBody, rc(-10.5, 10, 21, 2.5, '#8a6a1a'), ci(0, 14.5, 2.4, '#3a2c1e')]);
    bell.setAttribute('transform', 'translate(' + (bellP[0] + 0).toFixed(1) + ' ' + (bellP[1] - 5).toFixed(1) + ')');
    add(bell, bellSwing);
    add(wall, bell);
    var bellTx = T('', { x: bellP[0].toFixed(1), y: (bellP[1] + 25).toFixed(1), 'text-anchor': 'middle', 'font-size': 6, fill: '#3a2c1e', 'font-family': 'JetBrains Mono,monospace', 'font-weight': 700 });
    var bellPlate = rc((bellP[0] - 22).toFixed(1), (bellP[1] + 18).toFixed(1), 44, 10, '#f3ede2');
    bellPlate.setAttribute('stroke', '#8a6a48'); bellPlate.setAttribute('stroke-width', '.6');
    add(wall, bellPlate, bellTx);

    /* barometer on the left wall: fear & greed needle, VIX underneath */
    var bm = Q(0, 1.3, 82);
    var dial = mk('g', { transform: 'translate(' + bm[0].toFixed(1) + ' ' + bm[1].toFixed(1) + ') skewY(-26.57)' });
    add(dial, ci(0, 0, 19, '#6f4a2a'), ci(0, 0, 16, '#f3ede2'));
    [[-75, -25, '#d6453a'], [-25, 25, '#e0b23a'], [25, 75, '#2f9e6b']].forEach(function (z) {
      var a0 = z[0] * Math.PI / 180, a1 = z[1] * Math.PI / 180, r = 12;
      add(dial, mk('path', { d: 'M' + (r * Math.sin(a0)).toFixed(1) + ',' + (-r * Math.cos(a0)).toFixed(1) + ' A' + r + ',' + r + ' 0 0 1 ' + (r * Math.sin(a1)).toFixed(1) + ',' + (-r * Math.cos(a1)).toFixed(1),
        fill: 'none', stroke: z[2], 'stroke-width': 3 }));
    });
    var needle = mk('g', { transform: 'rotate(0)' }, [ln([0, 2], [0, -13], '#2b2118', 1.6)]);
    add(dial, needle, ci(0, 0, 2.2, '#2b2118'));
    var baroTx = wallText(Q(0, 1.3, 50), -26.57, '', 5.5, '#f4efe3');
    var baroPlate = pg([Q(0, 0.15, 46), Q(0, 2.45, 46), Q(0, 2.45, 58), Q(0, 0.15, 58)], '#3a2c1e', EDGE);
    add(wall, dial, baroPlate, baroTx);

    /* items and wall props go into the base in order */
    add(base, wall);
    items.sort(function (p, q) { return p.k - q.k; });

    /* the five crew: a character per job, with a status lamp */
    var SPRITES = [
      ['paper_trader', 'Trader', Q(4.7, 2.55), '#3f6f8f', '#2f9e6b', 'visor'],
      ['rh_monitor', 'Weigher', Q(1.95, 4.65), '#f3ede2', '#8a6440', 'apron'],
      ['sentiment', 'Weatherman', Q(1.9, 2.1), '#e0b23a', '#e0b23a', 'hood'],
      ['signal_tracker', 'Signalman', Q(6.5, 3.5), '#4a5f8a', '#4a5f8a', 'cap'],
      ['kalshi_scan', 'Scout', Q(5.0, 6.1), '#7a5a3a', '#6b4a2f', 'brim']
    ];
    var sprites = {};
    function person(p, role, body, hat, kind) {
      var g = mk('g', { transform: 'translate(' + p[0].toFixed(1) + ' ' + p[1].toFixed(1) + ')' });
      add(g, mk('ellipse', { cx: 0, cy: 0, rx: 7, ry: 2.6, fill: '#000', opacity: 0.2 }));
      var b = mk('g', { 'class': 'bob' });
      add(b, rc(-4, -9, 3, 9, '#3b3f4a'), rc(1, -9, 3, 9, '#3b3f4a'), rc(-5, -20, 10, 12, body), rc(-7, -19, 2, 8, body), rc(5, -19, 2, 8, body),
        rc(-3.5, -28, 7, 7, '#e8c19a'), rc(-3, -26, 1, 1, '#2b2118'), rc(1.5, -26, 1, 1, '#2b2118'));
      if (kind === 'visor') add(b, rc(-5, -30, 10, 3, hat), rc(-1, -19, 2, 8, '#b5473a'));
      else if (kind === 'apron') add(b, rc(-5, -30, 10, 2.5, hat), rc(-4, -16, 8, 8, '#ffffff', 0.85), rc(6, -14, 5, 5, '#c9ccd1'));
      else if (kind === 'hood') add(b, rc(-5, -31, 10, 4, hat), rc(-5, -28, 2, 4, hat), rc(3, -28, 2, 4, hat));
      else if (kind === 'cap') add(b, rc(-4.5, -31, 9, 3.5, hat), rc(1, -29, 6, 1.5, hat), rc(8, -26, 1.5, 12, '#6f5238'), rc(8.5, -26, 6, 4, '#d6453a'));
      else add(b, rc(-6, -30, 12, 2.5, hat), rc(-4, -32, 8, 3, hat), rc(-3, -23, 6, 2.5, '#2b2118'));
      add(g, b);
      var lamp = ci(0, -39, 3.4, LAMP.off, { stroke: '#fffaf0', 'stroke-width': 0.9 });
      add(g, lamp);
      return { g: g, lamp: lamp, role: role };
    }
    SPRITES.forEach(function (s) {
      var sp = person(s[2], s[1], s[3], s[4], s[5]);
      sprites[s[0]] = sp;
      item((s[2][1] - QY) / (QH / 2) + 0.4, sp.g);     /* depth: the x + y of where it stands, so it sorts with the furniture */
    });
    items.sort(function (p, q) { return p.k - q.k; });
    items.forEach(function (it) { add(base, it.n); });
    add(base, postPlate, postTx);

    /* hit targets, props first and the crew above them */
    var tBoard = target('hitChalk', area(2.8, 6.0, 0, 0, 36, 98), 'portfolio', 'Portfolio');
    var tCrates = target('hitCrates', area(0.3, 1.3, 2.9, 6.3, 30, 52), 'portfolio', 'Crates on the counter');
    var tDesk = target('hitDesk', area(3.4, 6.0, 3.0, 4.2, 0, 36), 'desk', 'Paper Desk');
    var tPost = target('hitPost', area(7.0, 7.7, 2.4, 3.1, 0, 90), 'signals', 'Signal Board');
    var tBaro = target('hitBaro', area(0, 0, 0.05, 2.55, 46, 102), 'sentiment', 'Sentiment');
    var tBell = target('hitBell', area(6.1, 7.8, 0, 0.2, 52, 100), 'health', 'Bot Health');
    var tStale = target('hitStale', poly([Q(0.2, 1.7, 0), Q(1.7, 1.7, 0), Q(1.7, 0.2, 0), Q(2.1, 0, 82), Q(0.3, 0, 82), Q(0.2, 0.2, 0)]), 'open', 'Stale open trades');
    SPRITES.forEach(function (s) {
      var p = s[2];
      var r = target('hit_' + s[0], mk('rect', { x: (p[0] - 11).toFixed(1), y: (p[1] - 44).toFixed(1), width: 22, height: 48 }), 'health', s[1]);
      sprites[s[0]].hit = r;
    });
    var tMat = mk('polygon', { points: pts([Q(6.4, 6.4), Q(7.6, 6.4), Q(7.6, 7.6), Q(6.4, 7.6)]), 'class': 'hit', id: 'hitSMat', tabindex: '0', role: 'button', 'aria-label': 'Leave the market stall' });
    press(tMat, onLeave);
    hit.appendChild(tMat); ids.push('hitSMat');

    /* ---- readouts ---- */
    function crateBox(slot, c, idx) {
      var s = Math.sqrt(c.share), w = 0.45 + 0.35 * s, h = 10 + 14 * s, cols = [['#d9b27c', '#b58850', '#9a7140'], ['#e6c86a', '#cfae4a', '#b8993e'], ['#cfa56c', '#b58850', '#9a7140']][idx % 3];
      var g = mk('g'), x0 = 0.8 - w / 2, y0 = slot - w / 2;
      add(g, box(x0, y0, w, w, 30, 30 + h, cols[0], cols[1], cols[2]), ln(Q(x0, y0 + w, 30 + h * 0.5), Q(x0 + w, y0 + w, 30 + h * 0.5), cols[2], 0.8));
      var top = Q(0.8, slot, 30 + h), tw = Math.max(c.sym.length * 4.6, c.value.length * 4.2) + 6;
      var tag = rc((top[0] - tw / 2).toFixed(1), (top[1] - 22).toFixed(1), tw.toFixed(1), 17, '#fffaf0');
      tag.setAttribute('stroke', '#8a6a48'); tag.setAttribute('stroke-width', '.6');
      add(g, tag, T(c.sym, { x: top[0].toFixed(1), y: (top[1] - 15).toFixed(1), 'text-anchor': 'middle', 'font-size': 6.5, fill: '#2b2118', 'font-family': 'JetBrains Mono,monospace', 'font-weight': 700 }),
        T(c.value, { x: top[0].toFixed(1), y: (top[1] - 8).toFixed(1), 'text-anchor': 'middle', 'font-size': 6, fill: '#245f45', 'font-family': 'JetBrains Mono,monospace', 'font-weight': 700, 'class': 'amt' }));
      return g;
    }
    var STALE_SLOTS = [[0.35, 0.35, 0], [1.0, 0.35, 0], [0.35, 1.0, 0], [1.0, 1.0, 0], [0.35, 0.35, 1], [1.0, 0.35, 1]];
    function dustyCrate(slot) {
      var x0 = slot[0], y0 = slot[1], z0 = slot[2] * 15, g = mk('g');
      add(g, box(x0, y0, 0.6, 0.6, z0, z0 + 15, '#b9a98c', '#9b8b70', '#867759'),
        ln(Q(x0, y0 + 0.6, z0 + 8), Q(x0 + 0.6, y0 + 0.6, z0 + 8), '#6e6048', 0.8), ln(Q(x0 + 0.6, y0, z0 + 8), Q(x0 + 0.6, y0 + 0.6, z0 + 8), '#6e6048', 0.8),
        ln(Q(x0, y0, z0 + 15), Q(x0 + 0.5, y0 + 0.3, z0 + 11), '#e8e2d2', 0.5), ln(Q(x0, y0, z0 + 15), Q(x0 + 0.2, y0 + 0.5, z0 + 11), '#e8e2d2', 0.5));
      return g;
    }
    function lampTo(sp, lamp, label) {
      sp.lamp.setAttribute('fill', LAMP[lamp] || LAMP.off);
      sp.lamp.setAttribute('class', lamp === 'bad' ? 'blink' : '');
      sp.hit.setAttribute('aria-label', label);
    }
    function dash(s) { return s === undefined || s === null || s === '' ? '—' : s; }

    function update(f, why) {
      var SHORT = (root.CodyMarket && root.CodyMarket.SHORT) || { none: 'no snapshot yet', invalid: 'snapshot unreadable', error: 'could not load' };
      var has = !!f && !f.broken;
      wipe(gCrates); wipe(gStale); wipe(gPost);
      /* chalkboard */
      if (!has) {
        var msg = SHORT[why] || SHORT.none;
        bValue.textContent = ''; bPower.textContent = ''; bPowerL.textContent = ''; bTitle.textContent = 'MARKET STALL';
        bNote.textContent = msg; fitText(bNote, msg, 8, 78);
        bNote.setAttribute('font-size', '8');
        tBoard.setAttribute('aria-label', 'Chalkboard: ' + msg);
      } else {
        bTitle.textContent = 'PORTFOLIO'; bNote.textContent = ''; bPowerL.textContent = 'BUYING POWER';
        var v = dash(f.portfolio && f.portfolio.total), pw = dash(f.portfolio && f.portfolio.power);
        bValue.textContent = v; fitText(bValue, v, 12, 78);
        bPower.textContent = pw; fitText(bPower, pw, 8.5, 70);
        tBoard.setAttribute('aria-label', 'Portfolio value ' + v + ', buying power ' + pw);
      }
      /* crates on the counter */
      var crates = has && f.crates ? f.crates : [];
      var SLOTS = [3.45, 4.7, 5.95];
      crates.forEach(function (c, i) { add(gCrates, crateBox(SLOTS[i], c, i)); });
      tCrates.setAttribute('aria-label', crates.length ? 'Crates on the counter: ' + crates.map(function (c) { return c.sym + ' ' + c.value; }).join(', ') : 'Crates on the counter: no holdings');
      /* desk */
      deskLabel.textContent = has ? 'P&L ' + dash(f.desk && f.desk.pnl) : '';
      tDesk.setAttribute('aria-label', 'Paper Desk' + (has ? ', total P&L ' + dash(f.desk && f.desk.pnl) : ''));
      /* signal lantern */
      var kind = has && f.signal ? f.signal.kind : 'none';
      var glow = kind === 'buy' ? '#58d68d' : kind === 'sell' ? '#ff6b5a' : '#ffd36b';
      var lamp = mk('g', { transform: 'translate(' + pp[0].toFixed(1) + ' ' + pp[1].toFixed(1) + ')' });
      add(lamp, rc(-5, -6, 10, 14, '#3a2c1e'), rc(-3.5, -4.5, 7, 11, has ? glow : '#6b6258'), rc(-6, -8, 12, 2.5, '#3a2c1e'));
      add(gPost, lamp);
      postGlow.setAttribute('fill', 'url(#sglow)');
      var sigText = has && f.signal && f.signal.sym ? f.signal.sym + (f.signal.word ? ' ' + f.signal.word : '') : '';
      postTx.textContent = sigText; fitText(postTx, sigText, 6, 38);
      postPlate.setAttribute('opacity', sigText ? '1' : '0');
      tPost.setAttribute('aria-label', 'Signal Board' + (sigText ? ', latest ' + sigText : ', no signal'));
      /* barometer */
      var fg = has && f.sentiment ? f.sentiment.fg : null;
      needle.setAttribute('transform', 'rotate(' + (fg === null ? 0 : (-75 + fg / 100 * 150).toFixed(1)) + ')');
      needle.setAttribute('opacity', fg === null ? '0.25' : '1');
      var baro = has && f.sentiment ? 'F&G ' + (fg === null ? '—' : Math.round(fg)) + ' VIX ' + dash(f.sentiment.vix) : '';
      baroTx.textContent = baro; fitText(baroTx, baro, 5.5, 50);
      tBaro.setAttribute('aria-label', 'Sentiment' + (has && f.sentiment ? ': fear and greed ' + (fg === null ? 'unknown' : Math.round(fg)) + (f.sentiment.label ? ' ' + f.sentiment.label : '') + ', VIX ' + dash(f.sentiment.vix) : ''));
      /* bell */
      var prob = has && f.bell && f.bell.problem;
      bellBody.setAttribute('fill', !has ? '#8a8f94' : prob ? '#d6453a' : '#c9a24a');
      bellSwing.setAttribute('class', prob ? 'swing' : '');
      bellTx.textContent = has && f.bell ? String(f.bell.text || '').slice(0, 12).toUpperCase() : '';
      tBell.setAttribute('aria-label', 'Bot Health' + (has && f.bell ? ': ' + (prob ? 'problem, ' : 'ok, ') + f.bell.text : ''));
      /* dusty crates */
      var n = has && f.stale ? f.stale.count : 0;
      for (var i = 0; i < Math.min(n, STALE_SLOTS.length); i++) add(gStale, dustyCrate(STALE_SLOTS[i]));
      var st2 = !has ? '' : n ? n + ' · oldest ' + (f.stale.oldest === null ? '?' : f.stale.oldest + ' d') : 'none stale';
      staleT2.textContent = st2; fitText(staleT2, st2, 6, 46);
      tStale.setAttribute('aria-label', 'Stale open trades: ' + (!has ? 'no snapshot' : n ? n + ', oldest ' + (f.stale.oldest === null ? 'unknown' : f.stale.oldest + ' days') : 'none'));
      /* crew lamps */
      SPRITES.forEach(function (s) {
        var c = has && f.crew ? f.crew.filter(function (x) { return x.key === s[0]; })[0] : null;
        lampTo(sprites[s[0]], c ? c.lamp : 'off', s[1] + ', ' + (c ? c.state : 'no data'));
      });
    }
    update(null, 'none');
    return { update: update, ids: ids };
  }

  /* The drawing helpers, for the other interiors (web/blind.js) so every room shares one projection and one pixel style. */
  function kit(doc) {
    D = doc || root.document;
    return { mk: mk, add: add, wipe: wipe, Q: Q, pts: pts, pg: pg, ln: ln, rc: rc, ci: ci, T: T, box: box, wallText: wallText, fitText: fitText, EDGE: EDGE, WH: WH };
  }

  var api = { init: init, kit: kit };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.CodyStall = api;
})(typeof window !== 'undefined' ? window : globalThis);
