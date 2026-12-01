/* Farmhouse inbox: the mailbox list and the unread count on the map button. It talks only to the same-origin HQ API (docs/API.md):
   GET /api/mailbox?limit=50 to read and POST /api/mailbox/<id>/read (with the X-HQ-Client header the API requires, the same way
   web/notebook.js sends its writes) to mark one message read. Nothing else, no other host, no storage.
   Every value reaches the page through textContent: this file never builds markup from data. A message link is used only when it
   starts with # or / (and is not // or /\), otherwise it is ignored. If the API is down the panel says so and shows no rows.

     CodyInbox.mount({ api: '/api', doc, fetch, now, list, status, count, interval }) -> { refresh(), destroy(), state }
       list: the <ul> to fill; status: an element for the empty / error line; count: the badge (data-n and text; hidden at 0). */
(function (root) {
  'use strict';

  var LIMIT = 50;
  var POLL_MS = 60000;
  var EMPTY = 'Nothing here. The farm is quiet.';
  var DOWN = {
    network: 'The mailbox is not reachable right now. Nothing is lost; try again in a moment.',
    unavailable: 'The mailbox is running but its database is not available right now.',
    rate_limited: 'Too many requests: wait a few seconds.',
    forbidden: 'The API refused this request (it only accepts requests made from this page).',
    bad_response: 'The mailbox sent something this page cannot read.'
  };

  /* "just now", "N min ago", "N h ago", "N d ago". ts is an ISO string from the API; anything unparseable says "unknown time". */
  function ago(ts, nowMs) {
    var t = Date.parse(ts);
    if (typeof ts !== 'string' || isNaN(t)) return 'unknown time';
    var m = Math.floor((nowMs - t) / 60000);
    if (m < 1) return 'just now';
    if (m < 60) return m + ' min ago';
    if (m < 60 * 48) return Math.floor(m / 60) + ' h ago';
    return Math.floor(m / 1440) + ' d ago';
  }

  /* A link is shown only when it starts with # or / (not // or /\, which a browser reads as another host). */
  function safeLink(link) {
    if (typeof link !== 'string' || link.length > 200 || /[\u0000- \u007f\\<>"']/.test(link)) return null;
    if (link.charAt(0) === '#') return link;
    return link.charAt(0) === '/' && link.charAt(1) !== '/' ? link : null;
  }

  function el(doc, tag, cls, text) {
    var e = doc.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = String(text);
    return e;
  }

  function mount(opts) {
    var doc = opts.doc || root.document;
    var api = String(opts.api || '/api').replace(/\/$/, '');
    var rawFetch = opts.fetch || function (u, o) { return root.fetch(u, o); };
    var clock = opts.now || function () { return Date.now(); };
    var st = { status: 'loading', error: '', messages: [], notice: '', dead: false };
    var seq = 0, timer = 0;

    /* ---- the one door to the network ---- */
    function request(method, path) {
      var init = { method: method, headers: {}, credentials: 'same-origin', cache: 'no-store' };
      if (method !== 'GET') init.headers['X-HQ-Client'] = 'web';
      return Promise.resolve().then(function () { return rawFetch(api + path, init); }).then(function (r) {
        return r.json().then(function (j) { return { status: r.status, json: j }; }, function () { return { status: r.status, json: null, bad: true }; });
      }, function () { return { status: 0, json: null }; });
    }
    function failure(res) {
      if (res.status === 0) return 'network';
      if (res.status === 429) return 'rate_limited';
      if (res.status === 403 || res.status === 421) return 'forbidden';
      if (res.status === 502 || res.status === 503 || res.status === 504) return 'unavailable';
      if (res.bad || !res.json) return res.status >= 500 ? 'unavailable' : 'bad_response';
      return res.json.error && res.json.error.code === 'unavailable' ? 'unavailable' : 'bad_response';
    }

    function unread() { return st.messages.filter(function (m) { return !m.read_at; }).length; }
    function drawCount() {
      if (!opts.count) return;
      var n = st.status === 'ok' ? unread() : 0;
      opts.count.dataset.n = String(n);
      opts.count.textContent = n >= LIMIT ? LIMIT + '+' : String(n);
    }

    function row(m) {
      var li = el(doc, 'li', 'msg-row' + (m.read_at ? ' read' : ' unread'));
      var sev = ['info', 'warn', 'crit'].indexOf(m.severity) >= 0 ? m.severity : 'info';
      var b = el(doc, 'button', 'msg');
      b.setAttribute('type', 'button');
      b.setAttribute('aria-label', (m.read_at ? 'Read: ' : 'Unread, mark as read: ') + String(m.title));
      var head = el(doc, 'span', 'msg-head');
      head.appendChild(el(doc, 'span', 'sevb ' + sev, sev));
      head.appendChild(el(doc, 'b', 'msg-title', m.title));
      b.appendChild(head);
      if (m.body_scrubbed) b.appendChild(el(doc, 'span', 'msg-body', m.body_scrubbed));
      b.appendChild(el(doc, 'time', 'msg-meta', ago(m.ts, clock()) + ' · ' + m.source));
      b.addEventListener('click', function () { markRead(m); });
      li.appendChild(b);
      var href = safeLink(m.link);
      if (href) {
        var a = el(doc, 'a', 'msg-link', 'Go there');
        a.setAttribute('href', href);
        a.addEventListener('click', function () { markRead(m); });
        li.appendChild(a);
      }
      return li;
    }

    function draw() {
      drawCount();
      if (opts.list) {
        opts.list.textContent = '';
        if (st.status === 'ok') st.messages.forEach(function (m) { opts.list.appendChild(row(m)); });
      }
      if (opts.status) {
        var line = st.status === 'loading' ? 'Loading…' : st.status === 'error' ? st.error : st.messages.length ? st.notice : EMPTY;
        opts.status.textContent = line;
        opts.status.hidden = !line;
        opts.status.setAttribute('data-state', st.status === 'ok' && st.messages.length && !st.notice ? 'none' : st.status);
      }
    }

    function refresh() {
      var mine = ++seq;
      return request('GET', '/mailbox?limit=' + LIMIT).then(function (res) {
        if (st.dead || mine !== seq) return;
        var list = res.status === 200 && res.json && Array.isArray(res.json.messages) ? res.json.messages : null;
        if (!list) {
          var why = failure(res);
          st.status = 'error'; st.error = DOWN[why]; st.messages = []; st.notice = '';
        } else {
          st.status = 'ok'; st.error = ''; st.notice = '';
          st.messages = list.filter(function (m) { return m && typeof m.id === 'number' && typeof m.title === 'string' && typeof m.source === 'string'; });
        }
        draw();
      });
    }

    function markRead(m) {
      if (st.dead || m.read_at || m._pending) return Promise.resolve();
      m._pending = true;
      return request('POST', '/mailbox/' + m.id + '/read').then(function (res) {
        m._pending = false;
        if (st.dead) return;
        var got = res.json && res.json.message;
        if (res.status === 200 && got && got.id === m.id) {
          m.read_at = got.read_at || new Date(clock()).toISOString();
          st.notice = '';
        } else {
          st.notice = res.status === 429 ? DOWN.rate_limited : 'Could not mark that message read. It stays unread; try again.';
        }
        draw();
      });
    }

    /* poll while the page is visible; a page that comes back to the front refreshes at once */
    function tick() { if (!doc.hidden) refresh(); }
    timer = root.setInterval(tick, opts.interval || POLL_MS);
    function onVisible() { if (!doc.hidden) refresh(); }
    doc.addEventListener('visibilitychange', onVisible);

    draw();
    refresh();
    return {
      state: st,
      refresh: refresh,
      destroy: function () {
        st.dead = true; root.clearInterval(timer); doc.removeEventListener('visibilitychange', onVisible);
        if (opts.list) opts.list.textContent = '';
      }
    };
  }

  var api = { mount: mount, ago: ago, safeLink: safeLink, EMPTY: EMPTY, DOWN: DOWN };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.CodyInbox = api;
})(typeof window !== 'undefined' ? window : globalThis);
