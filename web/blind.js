/* Deer blind: the building behind the notebook room. A small isometric interior (the stall's drawing kit, so the same
   projection and pixel style), the sun and moon card, the weather card, and the coordinates the sun and moon are computed from.

   Read-only except through the notebook card (web/notebook.js). The network calls here are GET /api/homestead for the
   coordinates (from the gitignored config/homestead.local.json, else the committed placeholder; if the API is down the
   placeholder below is used and flagged) and GET data/weather_snapshot.json, a file a host-side cron writes from the nearest
   National Weather Service station (docs/WEATHER.md). Nothing here calls a weather service. Sunrise, sunset and moon phase are
   computed in the browser by web/skycalc.js. This file never states season dates or rules; it links to the Michigan DNR instead.

     CodyBlind.init({ doc, base, lit, hit, onSelect(view), onLeave() }) -> { update(sky|null, weatherLine) }
     CodyBlind.load([{ fetch, now }]) -> Promise<{ place, sky }>      CodyBlind.skyCard(doc, sky, place) -> node
     CodyBlind.loadWeather([{ fetch, now }]) -> Promise<{ status, snap }>   CodyBlind.weatherCard(doc, wx, place, now) -> node
     CodyBlind.fillFrom(wx, now) -> { ok, message, values }   (what "Fill from current conditions" puts in the sit form) */
(function (root) {
  'use strict';

  var DNR = 'https://www.michigan.gov/dnr/things-to-do/hunting';
  var PLACEHOLDER = { configured: true, placeholder: true, name: 'PLACEHOLDER: not a real location', lat: 44.0, lon: -85.0, timeZone: 'America/Detroit' };
  var K = null;

  function sky(ms, place) {
    var S = root.CodySky;
    return S ? S.today(ms, place.lat, place.lon, place.timeZone) : null;
  }

  /* ---- the room ---- */
  function init(o) {
    var doc = o.doc || root.document;
    var k = K = root.CodyStall.kit(doc);
    var base = o.base, lit = o.lit, hit = o.hit;
    var onSelect = o.onSelect || function () {}, onLeave = o.onLeave || function () {};
    var Q = k.Q, pg = k.pg, ln = k.ln, rc = k.rc, ci = k.ci, T = k.T, box = k.box, add = k.add, mk = k.mk, EDGE = k.EDGE, WH = k.WH;
    k.wipe(base); k.wipe(lit); k.wipe(hit);
    var a, b;
    for (a = 0; a < 8; a++) for (b = 0; b < 8; b++) add(base, pg([Q(a, b), Q(a + 1, b), Q(a + 1, b + 1), Q(a, b + 1)], (a + b) % 2 ? '#8a6a44' : '#7d5e3b'));
    add(base, pg([Q(0, 8), Q(8, 8), Q(8, 8, -12), Q(0, 8, -12)], '#5e4630', EDGE), pg([Q(8, 0), Q(8, 8), Q(8, 8, -12), Q(8, 0, -12)], '#4e3a26', EDGE));
    add(base, pg([Q(0, 0), Q(0, 8), Q(0, 8, WH), Q(0, 0, WH)], '#6b7a55', EDGE), pg([Q(0, 0), Q(8, 0), Q(8, 0, WH), Q(0, 0, WH)], '#78885f', EDGE));
    for (a = 1; a < 16; a++) add(base, ln(Q(0, a / 2, 0), Q(0, a / 2, WH), '#56634a', 0.6), ln(Q(a / 2, 0, 0), Q(a / 2, 0, WH), '#66744f', 0.6));
    /* camouflage netting along the top of both walls */
    for (a = 0; a < 16; a++) {
      var c = a % 3 === 0 ? '#3f5a34' : a % 3 === 1 ? '#566b3f' : '#7a6a3f';
      add(base, pg([Q(a / 2, 0, WH - 14), Q((a + 1) / 2, 0, WH - 14), Q((a + 1) / 2, 0, WH), Q(a / 2, 0, WH)], c),
        pg([Q(0, a / 2, WH - 14), Q(0, (a + 1) / 2, WH - 14), Q(0, (a + 1) / 2, WH), Q(0, a / 2, WH)], c, null, 0.92));
    }
    add(base, ln(Q(0, 0, 0), Q(0, 0, WH), '#4a3626', 3), pg([Q(0, 0, 0), Q(8, 0, 0), Q(8, 0, 5), Q(0, 0, 5)], '#5e4630'), pg([Q(0, 0, 0), Q(0, 8, 0), Q(0, 8, 5), Q(0, 0, 5)], '#4e3a26'));
    add(base, k.wallText(Q(0, 5.6, 66), -26.57, 'DEER BLIND', 8, '#e8dfc4', { 'font-family': 'Pixelify Sans,Courier New,monospace' }));

    /* the shooting slot on the right wall, with the sky in it */
    var x0 = 2.0, x1 = 6.0, z0 = 44, z1 = 82;
    add(base, pg([Q(x0 - 0.15, 0, z0 - 4), Q(x1 + 0.15, 0, z0 - 4), Q(x1 + 0.15, 0, z1 + 4), Q(x0 - 0.15, 0, z1 + 4)], '#3a2c1e', EDGE));
    var pane = mk('g', { transform: 'translate(' + Q(x0, 0, z0)[0].toFixed(1) + ' ' + Q(x0, 0, z0)[1].toFixed(1) + ') skewY(26.57)' });
    var W = (x1 - x0) * 24, H = z1 - z0;
    var skyRect = rc(0, -H, W, H, '#6b7480');
    var star = mk('g');
    add(pane, skyRect, star, rc(0, -4, W, 4, '#44523a'), rc(0, -7, W, 3, '#566b3f'));
    add(base, pane);
    var plate = pg([Q(x0, 0, 13), Q(x1, 0, 13), Q(x1, 0, 41), Q(x0, 0, 41)], '#3a2c1e', EDGE);
    var plate1 = k.wallText(Q(4, 0, 34), 26.57, '', 6, '#f4efe3');
    var plate2 = k.wallText(Q(4, 0, 26.5), 26.57, '', 5.5, '#cfd8b8', { 'font-weight': 400 });
    var plate3 = k.wallText(Q(4, 0, 18.5), 26.57, '', 5.5, '#f4efe3');
    add(base, plate, plate1);
    add(lit, ci(Q(4, 0, 62)[0].toFixed(1), Q(4, 0, 62)[1].toFixed(1), 50, 'url(#bglow)', { opacity: 0.35 }));

    /* a ledge with the notebook on it, along the left wall */
    add(base, box(0.3, 2.6, 1.0, 2.2, 0, 26, '#b58850', '#8f6238', '#7a5231'), box(0.45, 3.2, 0.7, 0.9, 26, 29, '#f3ede2', '#d9d0c0', '#3f6f8f'),
      ln(Q(0.8, 3.2, 29), Q(0.8, 4.1, 29), '#8a7a5a', 0.8), box(0.5, 4.2, 0.12, 0.5, 26, 28, '#e0b23a', '#b8993e', '#9a7a2e'));
    /* a bench */
    add(base, box(2.8, 5.4, 3.0, 0.9, 0, 15, '#a9794a', '#8f6238', '#7a5231'));
    /* lantern */
    var lp = Q(0, 6.8, 76);
    add(base, ln([lp[0], lp[1] - 8], [lp[0], lp[1] - 3], '#3a2c1e', 1.4), rc(lp[0] - 4.5, lp[1] - 3, 9, 11, '#3a2c1e'), rc(lp[0] - 3, lp[1] - 1.5, 6, 8, '#ffd36b'));
    add(lit, ci(lp[0].toFixed(1), (lp[1] + 2).toFixed(1), 42, 'url(#bglow)'));
    /* door mat: the way out */
    var mat = pg([Q(6.4, 6.4), Q(7.6, 6.4), Q(7.6, 7.6), Q(6.4, 7.6)], '#3c4a57', { id: 'bmat', stroke: '#e0b23a', 'stroke-width': 1.4 });
    var mc = Q(7, 7);
    add(base, mat, mk('path', { d: 'M' + (mc[0] - 6) + ',' + (mc[1] + 1) + ' l6,-5 l6,5 M' + mc[0] + ',' + (mc[1] - 4) + ' v8', fill: 'none', stroke: '#e0b23a', 'stroke-width': 1.4, transform: 'rotate(180 ' + mc[0] + ' ' + mc[1] + ')' }));
    add(base, plate2, plate3);

    /* targets: the window (sun and moon), the notebook on the ledge, the mat */
    function press(e, fn) {
      e.addEventListener('click', fn);
      e.addEventListener('keydown', function (ev) { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); fn(); } });
    }
    function target(id, shape, view, label) {
      shape.setAttribute('class', 'hit'); shape.setAttribute('id', id); shape.setAttribute('tabindex', '0'); shape.setAttribute('role', 'button');
      shape.setAttribute('aria-label', label);
      if (view) shape.setAttribute('data-view', view);
      hit.appendChild(shape);
      return shape;
    }
    function poly(arr) { return mk('polygon', { points: k.pts(arr) }); }
    var tWin = target('hitWindow', poly([Q(x0 - 0.15, 0, z0 - 28), Q(x1 + 0.15, 0, z0 - 28), Q(x1 + 0.15, 0, z1 + 4), Q(x0 - 0.15, 0, z1 + 4)]), 'sky', 'Sun and moon');
    var tBook = target('hitBook', poly([Q(0.3, 4.8, 0), Q(1.3, 4.8, 0), Q(1.3, 2.6, 0), Q(1.3, 2.6, 34), Q(0.3, 2.6, 34), Q(0.3, 4.8, 34)]), 'notebook', 'Sit log notebook');
    var tMat = target('hitBMat', mk('polygon', { points: k.pts([Q(6.4, 6.4), Q(7.6, 6.4), Q(7.6, 7.6), Q(6.4, 7.6)]) }), '', 'Leave the deer blind');
    tMat.removeAttribute('data-view');
    press(tWin, function () { onSelect('sky'); });
    press(tBook, function () { onSelect('notebook'); });
    press(tMat, onLeave);

    function glyph(s) {
      k.wipe(star);
      if (!s || s.polar === 'night') return;
      var span = (s.riseMs !== null && s.setMs !== null) ? s.setMs - s.riseMs : 0;
      var daylight = s.phase === 'daylight' || s.phase === 'polar day';
      if (daylight && span > 0) {
        var f = Math.max(0, Math.min(1, (Date.now() - s.riseMs) / span));
        add(star, ci((8 + f * (W - 16)).toFixed(1), (-H + 7 + (1 - Math.sin(Math.PI * f)) * (H - 22)).toFixed(1), 6, '#ffd36b'));
      } else {
        var cx = W * 0.7, cy = -H * 0.6;
        add(star, ci(cx, cy, 6.5, '#efe9d6'));
        var ill = s.moonIllumination / 100, dir = s.moonWaxing ? -1 : 1;           /* shade the unlit side with a dark disc slid across it */
        if (ill < 0.97) add(star, ci((cx + dir * (1 - ill) * 9).toFixed(1), cy, 6.5, '#1c2a52'));
      }
    }
    function update(s, wxLine) {
      var night = !s || s.phase === 'after sunset' || s.phase === 'before sunrise' || s.polar === 'night';
      skyRect.setAttribute('fill', !s ? '#6b7480' : night ? '#1c2a52' : s.phase === 'polar day' ? '#9fd0ee' : '#8fc6e8');
      glyph(s);
      plate1.textContent = s ? (s.polar ? s.phase : 'rise ' + s.sunrise + '  set ' + s.sunset) : 'no sky data';
      plate2.textContent = s ? s.moonName + ' ' + s.moonIllumination + '%' : '';
      plate3.textContent = wxLine || '';
      tWin.setAttribute('aria-label', s ? 'Sun and moon: ' + (s.polar ? s.phase : 'sunrise ' + s.sunrise + ', sunset ' + s.sunset) + ', ' + s.moonName + ' ' + s.moonIllumination + ' percent lit' : 'Sun and moon: no data') + (wxLine ? '. Weather: ' + wxLine : '');
    }
    update(null);
    return { update: update };
  }

  /* ---- the sun and moon card ---- */
  function skyCard(doc, s, place) {
    function el(tag, cls, text) { var e = doc.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = String(text); return e; }
    var sec = el('section', 'lsec lsec-mk-sky');
    var head = el('header', 'lsec-head');
    head.appendChild(el('h3', null, 'Sun & moon'));
    sec.appendChild(head);
    if (!s) { sec.appendChild(el('p', 'led-empty', 'the sun and moon script did not load: reload the page')); return sec; }
    var k = el('div', 'kpis mk-kpis');
    [['Sunrise', s.polar ? '—' : s.sunrise], ['Sunset', s.polar ? '—' : s.sunset], ['Daylight', s.dayLength || (s.polar === 'day' ? 'all day' : s.polar === 'night' ? 'none' : '—')],
     ['Moon', s.moonName], ['Lit', s.moonIllumination + '%']].forEach(function (p) {
      var t = el('div', 'kpi');
      t.appendChild(el('small', null, p[0]));
      t.appendChild(el('strong', null, p[1]));
      k.appendChild(t);
    });
    sec.appendChild(k);
    sec.appendChild(el('p', 'lnote', 'Today, ' + s.date + ', ' + place.timeZone + '. Computed in this browser from the coordinates in config/homestead.local.json; no weather or almanac service is called.'));
    if (place.placeholder) sec.appendChild(el('p', 'lnote mk-warn', 'These are PLACEHOLDER coordinates, not your location. Copy config/homestead.example.json to config/homestead.local.json and set your own (it is gitignored).'));
    var rules = el('p', 'lnote');
    rules.appendChild(el('span', null, 'Season dates, bag limits and rules change every year and are not kept here: '));
    var link = el('a', 'nb-link', 'Michigan DNR: hunting');
    link.setAttribute('href', DNR);
    link.setAttribute('rel', 'noopener noreferrer');
    link.setAttribute('target', '_blank');
    rules.appendChild(link);
    rules.appendChild(el('span', null, '.'));
    sec.appendChild(rules);
    return sec;
  }

  /* ---- weather: the snapshot written by tools/weather_snapshot.py (docs/WEATHER.md) ---- */
  var STALE_MIN = 180;                                  /* a reading older than 3 hours is badged STALE and never used to fill the form */
  var SNAPSHOT_URL = 'data/weather_snapshot.json';
  var DIRS = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'];
  var ARROWS = ['↓', '↙', '←', '↖', '↑', '↗', '→', '↘'];     /* wind FROM N blows toward the south: down */
  var TREND = { rising: '↑ rising', falling: '↓ falling', steady: '→ steady' };
  var MSG = {
    missing: 'No weather snapshot yet. The collector (tools/weather_snapshot.py) has not written one: see docs/WEATHER.md.',
    invalid: 'The weather snapshot is unreadable or from a different version: re-run tools/weather_snapshot.py.',
    network: 'The weather snapshot could not be loaded. Nothing else on this page is affected.',
    loading: 'Loading weather…'
  };

  function fin(x) { return typeof x === 'number' && isFinite(x) ? x : null; }
  function str(x, n) { return typeof x === 'string' ? x.replace(/[\u0000-\u001f\u007f]+/g, ' ').trim().slice(0, n || 80) : null; }
  function ms(x) { var t = typeof x === 'string' ? Date.parse(x) : NaN; return isFinite(t) ? t : null; }

  /* The parsed file -> a clean object, or null if it is not a schema-1 snapshot. Every value is re-checked: the file is data. */
  function cleanSnapshot(d) {
    if (!d || typeof d !== 'object' || d.schema !== 1 || ms(d.generated_at) === null || !Array.isArray(d.next_12h)) return null;
    var hours = [];
    d.next_12h.slice(0, 24).forEach(function (h) {
      if (!h || typeof h !== 'object' || ms(h.time) === null) return;
      hours.push({ time: h.time, t: ms(h.time), temp_f: fin(h.temp_f), wind_mph: fin(h.wind_mph), wind_dir: DIRS.concat(['Calm', 'Variable']).indexOf(h.wind_dir) >= 0 ? h.wind_dir : null, short: str(h.short, 40) });
    });
    return {
      generated_at: d.generated_at, generated: ms(d.generated_at), observed: ms(d.observed_at), placeholder: d.location_is_placeholder === true,
      station_id: str(d.station_id, 8), station_name: str(d.station_name, 80),
      temp_f: fin(d.temp_f), wind_mph: fin(d.wind_mph), wind_gust_mph: fin(d.wind_gust_mph), wind_deg: fin(d.wind_deg),
      wind_dir: DIRS.concat(['Calm', 'Variable']).indexOf(d.wind_dir) >= 0 ? d.wind_dir : null,
      pressure_inhg: fin(d.pressure_inhg), pressure_trend: TREND[d.pressure_trend] ? d.pressure_trend : null,
      description: str(d.description, 60), hours: hours
    };
  }

  /* GET the snapshot. -> { status: 'ok' | 'missing' | 'invalid' | 'network', snap } */
  function loadWeather(opts) {
    opts = opts || {};
    var f = opts.fetch || function (u, o) { return root.fetch(u, o); };
    return Promise.resolve().then(function () { return f(SNAPSHOT_URL, { cache: 'no-store' }); }).then(function (r) {
      if (r.status === 404) return { status: 'missing', snap: null };
      if (!r.ok) return { status: 'network', snap: null };
      return r.json().then(function (j) { var c = cleanSnapshot(j); return c ? { status: 'ok', snap: c } : { status: 'invalid', snap: null }; }, function () { return { status: 'invalid', snap: null }; });
    }, function () { return { status: 'network', snap: null }; });
  }

  /* How old the reading is. The observation time when there is one, else when the file was made. */
  function age(snap, now) {
    var t = snap.observed !== null ? snap.observed : snap.generated;
    var min = Math.max(0, Math.round((now - t) / 60000));
    return { min: min, stale: min > STALE_MIN };
  }
  function agoText(min) {
    if (min < 1) return 'just now';
    if (min < 90) return min + ' min ago';
    if (min < 2880) return Math.floor(min / 60) + ' h ' + (min % 60) + ' min ago';
    return Math.floor(min / 1440) + ' days ago';
  }
  function arrow(dir) { var i = DIRS.indexOf(dir); return i >= 0 ? ARROWS[i] : dir === 'Variable' ? '↻' : ''; }
  function windText(dir, mph) {
    if (dir === 'Calm') return 'Calm';
    var sp = mph === null ? '' : Math.round(mph) + ' mph';
    if (dir === null) return sp || '—';
    return (arrow(dir) + ' ' + dir + ' ' + sp).trim();
  }
  function tempText(t) { return t === null ? '—' : Math.round(t) + '°F'; }

  /* The short line on the window plate. */
  function plateLine(wx, now) {
    if (!wx || wx.status !== 'ok') return 'no weather data';
    var s = wx.snap, a = age(s, now);
    var w = s.wind_dir === 'Calm' ? 'Calm' : ((s.wind_dir || '') + (s.wind_mph === null ? '' : ' ' + Math.round(s.wind_mph) + ' mph')).trim();
    return (tempText(s.temp_f) + '  ' + w).trim() + (a.stale ? '  STALE' : '');
  }

  function hourLabel(t, tz) {
    try { return new Intl.DateTimeFormat('en-US', { hour: 'numeric', hour12: true, timeZone: tz }).format(new Date(t)); }
    catch (e) { return new Date(t).getUTCHours() + ':00 UTC'; }
  }

  function weatherCard(doc, wx, place, now) {
    function el(tag, cls, text) { var e = doc.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = String(text); return e; }
    var sec = el('section', 'lsec lsec-mk-wx');
    var head = el('header', 'lsec-head');
    head.appendChild(el('h3', null, 'Weather'));
    sec.appendChild(head);
    if (!wx || wx.status !== 'ok') { sec.appendChild(el('p', 'led-empty', MSG[wx ? wx.status : 'loading'] || MSG.network)); return sec; }
    var s = wx.snap, a = age(s, now);
    if (a.stale) head.appendChild(el('span', 'chip mk-stale', 'STALE'));
    var k = el('div', 'kpis mk-kpis wx-kpis');
    [['Temp', tempText(s.temp_f)], ['Wind (from)', windText(s.wind_dir, s.wind_mph)], ['Gusts', s.wind_gust_mph === null ? '—' : Math.round(s.wind_gust_mph) + ' mph'],
     ['Pressure', s.pressure_inhg === null ? '—' : s.pressure_inhg.toFixed(2) + ' inHg' + (s.pressure_trend ? ' ' + TREND[s.pressure_trend] : '')]].forEach(function (p) {
      var t = el('div', 'kpi');
      t.appendChild(el('small', null, p[0]));
      t.appendChild(el('strong', null, p[1]));
      k.appendChild(t);
    });
    sec.appendChild(k);
    var who = s.station_name ? s.station_name + (s.station_id ? ' (' + s.station_id + ')' : '') : s.station_id || 'no station reported';
    sec.appendChild(el('p', 'lnote', (s.description ? s.description + '. ' : '') + 'Station: ' + who + (s.observed !== null ? ' · observed ' + agoText(a.min) : ' · snapshot made ' + agoText(a.min)) + '.'));
    if (a.stale) sec.appendChild(el('p', 'lnote mk-warn', 'STALE: this reading is over 3 hours old. Do not treat it as current conditions.'));
    if (s.placeholder) sec.appendChild(el('p', 'lnote mk-warn', 'This snapshot was made for the PLACEHOLDER location, not yours. Set config/homestead.local.json and re-run the collector.'));
    sec.appendChild(el('p', 'lnote', 'Values come from the nearest National Weather Service station, not from the blind itself.'));
    var strip = el('div', 'wx-strip-wrap');
    strip.appendChild(el('h4', 'wx-h', 'Next 12 hours'));
    var live = s.hours.filter(function (h) { return h.t + 3600000 > now; });
    if (!live.length) {
      strip.appendChild(el('p', 'lnote', s.hours.length ? 'The forecast hours in this snapshot have passed.' : 'No forecast hours in this snapshot.'));
    } else {
      var ul = el('ul', 'wx-strip');
      live.slice(0, 12).forEach(function (h) {
        var li = el('li', 'wx-hr');
        li.appendChild(el('span', 'wx-t', hourLabel(h.t, place.timeZone)));
        li.appendChild(el('strong', 'wx-v', tempText(h.temp_f)));
        li.appendChild(el('span', 'wx-w', windText(h.wind_dir, h.wind_mph)));
        if (h.short) li.setAttribute('title', h.short);
        ul.appendChild(li);
      });
      strip.appendChild(ul);
    }
    sec.appendChild(strip);
    return sec;
  }

  /* "Fill from current conditions": what to put in the sit form. Never fills from a missing or STALE reading, and says why. */
  function fillFrom(wx, now) {
    if (!wx || wx.status !== 'ok') return { ok: false, message: MSG[wx ? wx.status : 'loading'] || MSG.network, values: {} };
    var s = wx.snap, a = age(s, now);
    if (a.stale) return { ok: false, message: 'Not filled: the weather reading is STALE (' + agoText(a.min) + ').', values: {} };
    var v = {}, got = [];
    if (s.wind_dir !== null) { v.wind_dir = s.wind_dir; got.push('wind ' + s.wind_dir); }
    if (s.wind_mph !== null) { v.wind_mph = Math.round(s.wind_mph); got.push(v.wind_mph + ' mph'); }
    if (s.temp_f !== null) { v.temp_f = Math.round(s.temp_f); got.push(v.temp_f + '°F'); }
    if (!got.length) return { ok: false, message: 'Not filled: the snapshot has no temperature or wind.', values: {} };
    return { ok: true, values: v, message: 'Filled ' + got.join(', ') + ' from ' + (s.station_id || 'the nearest NWS station') + ', observed ' + agoText(a.min) +
      '. These are the station’s readings, not the blind’s: edit them if needed. Nothing is saved until you press Save.' };
  }

  /* GET /api/homestead, else the placeholder. -> { place, sky } */
  function load(opts) {
    opts = opts || {};
    var f = opts.fetch || function (u, o) { return root.fetch(u, o); };
    var now = opts.now === undefined ? Date.now() : opts.now;
    return Promise.resolve().then(function () { return f('/api/homestead', { credentials: 'same-origin', cache: 'no-store' }); })
      .then(function (r) { return r.ok ? r.json() : null; }, function () { return null; })
      .then(function (j) {
        var ok = j && j.configured === true && typeof j.lat === 'number' && typeof j.lon === 'number' && typeof j.timeZone === 'string';
        var place = ok ? { placeholder: j.placeholder === true, name: String(j.name || ''), lat: j.lat, lon: j.lon, timeZone: j.timeZone } : PLACEHOLDER;
        return { place: place, sky: sky(now, place), reachable: !!ok };
      });
  }

  var api = { init: init, load: load, skyCard: skyCard, loadWeather: loadWeather, weatherCard: weatherCard, fillFrom: fillFrom, plateLine: plateLine,
    cleanSnapshot: cleanSnapshot, STALE_MIN: STALE_MIN, PLACEHOLDER: PLACEHOLDER, DNR: DNR, compute: sky };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.CodyBlind = api;
})(typeof window !== 'undefined' ? window : globalThis);
