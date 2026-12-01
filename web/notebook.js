/* Notebook room card: one generic card for any collection, drawn from the schema the API serves at GET /api/collections.
   List with search, add/edit form generated from the field definitions, soft delete with an inline confirm, and loading,
   empty and error states. It talks only to the same-origin HQ API (docs/API.md): GET for reading, and POST, PATCH and DELETE
   (each with the X-HQ-Client header the API requires) for the notebook records it shows. Nothing else, no other host.
   Every value reaches the page through textContent or a control's .value: this file never builds markup from data.
   If the API is down the card says so and nothing else on the page is affected.

     CodyNotebook.mount(container, { collection: 'sits', api: '/api', doc, fetch, tools }) -> { refresh(), destroy(), state }
     tools (optional, new-entry form only): [{ label, before: 'field_name', run(set) -> message }]; set(path, value) fills a field, nothing is saved. */
(function (root) {
  'use strict';

  var counter = 0;
  var CODES = { required: 'required', too_long: 'too long', too_large: 'too large', too_small: 'too small', not_a_date: 'not a valid date',
    not_an_option: 'pick one of the options', bad_format: 'wrong format', not_a_number: 'not a number', not_an_integer: 'whole numbers only',
    not_a_string: 'text expected', not_a_bool: 'yes or no expected', unknown_field: 'not a field of this notebook', too_many: 'too many rows',
    bad_characters: 'contains characters that are not allowed', not_a_list: 'a list expected', bad_item: 'bad row' };
  var DOWN = { network: 'The notebook API is not reachable. Nothing else on this page is affected; try again in a moment.',
    unavailable: 'The notebook API is running but its database is not available right now.', rate_limited: 'Too many requests: wait a few seconds.',
    forbidden: 'The API refused this request (it only accepts requests made from this page).', bad_response: 'The notebook API sent something this page cannot read.' };

  function el(doc, tag, cls, text) {
    var e = doc.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = String(text);
    return e;
  }
  function btn(doc, label, cls, fn, aria) {
    var b = el(doc, 'button', 'btn ' + (cls || ''), label);
    b.setAttribute('type', 'button');
    if (aria) b.setAttribute('aria-label', aria);
    b.addEventListener('click', fn);
    return b;
  }
  function clear(n) { n.textContent = ''; }

  /* Typed time -> 'HH:MM' (24 h), or null if it is not a time. Accepts 6, 6:00, 600, 0600, 6am, 6:30pm, 18:05. The server pattern
     stays strict (HH:MM); this only makes typing forgiving. 12am is 00:xx, 12pm is 12:xx. */
  var TIME_HINT = 'use 24-hour time, like 06:00';
  function parseTime24(s) {
    var t = String(s === undefined || s === null ? '' : s).trim().toLowerCase().replace(/\s+/g, '');
    var m, h, mi = 0, ap = null;
    if ((m = /^(\d{1,2})(?::?(\d{2}))?([ap])\.?m?\.?$/.exec(t))) { h = +m[1]; mi = m[2] ? +m[2] : 0; ap = m[3]; }
    else if ((m = /^(\d{1,2}):(\d{2})$/.exec(t))) { h = +m[1]; mi = +m[2]; }
    else if ((m = /^(\d{1,2})(\d{2})$/.exec(t)) && t.length >= 3) { h = +m[1]; mi = +m[2]; }
    else if ((m = /^(\d{1,2})$/.exec(t))) { h = +m[1]; }
    else return null;
    if (mi > 59) return null;
    if (ap) { if (h < 1 || h > 12) return null; h = (h % 12) + (ap === 'p' ? 12 : 0); }
    if (h > 23) return null;
    return (h < 10 ? '0' : '') + h + ':' + (mi < 10 ? '0' : '') + mi;
  }

  function mount(container, opts) {
    var doc = opts.doc || root.document;
    var api = String(opts.api || '/api').replace(/\/$/, '');
    var collection = opts.collection;
    var rawFetch = opts.fetch || function (u, o) { return root.fetch(u, o); };
    var uid = 'nb' + (++counter);
    var st = { schema: null, records: [], total: 0, q: '', status: 'loading', error: '', editing: null, confirming: null, saving: false, errors: {}, notice: '', dead: false };
    var timer = 0, seq = 0;

    /* ---- the one door to the network ---- */
    function request(method, path, body) {
      var init = { method: method, headers: {}, credentials: 'same-origin', cache: 'no-store' };
      if (method !== 'GET') { init.headers['X-HQ-Client'] = 'web'; }
      if (body !== undefined) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(body); }
      return Promise.resolve().then(function () { return rawFetch(api + path, init); }).then(function (r) {
        return r.json().then(function (j) { return { status: r.status, json: j }; }, function () { return { status: r.status, json: null, bad: true }; });
      }, function () { return { status: 0, json: null }; });
    }
    function failure(res) {
      if (res.status === 0) return 'network';
      if (res.bad || !res.json) return res.status >= 500 ? 'unavailable' : 'bad_response';
      var code = res.json.error && res.json.error.code;
      if (code === 'unavailable' || res.status === 503 || res.status === 502 || res.status === 504) return 'unavailable';
      if (res.status === 429) return 'rate_limited';
      if (res.status === 403 || res.status === 421) return 'forbidden';
      return 'bad_response';
    }

    /* ---- skeleton: header, search and a body that is redrawn ---- */
    clear(container);
    var rootEl = el(doc, 'section', 'nb');
    var head = el(doc, 'header', 'nb-head');
    var title = el(doc, 'h3', 'nb-title', 'Notebook');
    var desc = el(doc, 'p', 'lnote nb-desc');
    head.appendChild(title);
    head.appendChild(desc);
    var bar = el(doc, 'div', 'nb-bar');
    var search = el(doc, 'input', 'nb-search');
    search.setAttribute('type', 'search');
    search.setAttribute('placeholder', 'Search entries');
    search.setAttribute('aria-label', 'Search entries');
    search.setAttribute('maxlength', '200');
    search.disabled = true;
    var addBtn = btn(doc, 'Add entry', 'nb-add', function () { openForm(null); });
    addBtn.disabled = true;
    bar.appendChild(search);
    bar.appendChild(addBtn);
    var live = el(doc, 'p', 'lnote nb-notice');
    live.setAttribute('role', 'status');
    var body = el(doc, 'div', 'nb-body');
    body.setAttribute('aria-live', 'polite');
    rootEl.appendChild(head); rootEl.appendChild(bar); rootEl.appendChild(live); rootEl.appendChild(body);
    container.appendChild(rootEl);

    search.addEventListener('input', function () {
      root.clearTimeout(timer);
      timer = root.setTimeout(function () { st.q = search.value.trim(); loadList(true); }, 300);
    });
    search.addEventListener('keydown', function (e) { if (e.key === 'Enter') { root.clearTimeout(timer); st.q = search.value.trim(); loadList(true); } });

    function say(t) { st.notice = t; live.textContent = t; }

    /* ---- data ---- */
    function loadSchema() {
      st.status = 'loading';
      draw();
      return request('GET', '/collections').then(function (res) {
        if (st.dead) return null;
        var list = res.status === 200 && res.json && res.json.collections;
        if (!Array.isArray(list)) { st.status = 'error'; st.error = failure(res); draw(); return null; }
        var found = list.filter(function (c) { return c.collection === collection; })[0];
        if (!found) { st.status = 'error'; st.error = 'bad_response'; draw(); return null; }
        st.schema = found;
        title.textContent = found.title || found.collection;
        desc.textContent = found.description || '';
        return loadList(true);
      });
    }
    function loadList(reset) {
      var mine = ++seq, offset = reset ? 0 : st.records.length;
      st.status = reset ? 'loading' : st.status;
      if (reset) draw();
      var path = '/notebook/' + encodeURIComponent(collection) + '?limit=25&offset=' + offset + (st.q ? '&q=' + encodeURIComponent(st.q) : '');
      return request('GET', path).then(function (res) {
        if (st.dead || mine !== seq) return;
        if (res.status !== 200 || !res.json || !Array.isArray(res.json.records)) { st.status = 'error'; st.error = failure(res); draw(); return; }
        st.records = reset ? res.json.records : st.records.concat(res.json.records);
        st.total = Number(res.json.total) || 0;
        st.status = 'ready';
        draw();
      });
    }

    /* ---- drawing ---- */
    function draw() {
      clear(body);
      var off = st.status === 'error' || !st.schema;       /* while the API is out, nothing here can be used: say so, do not pretend */
      search.disabled = off; addBtn.disabled = off;
      if (st.editing) { body.appendChild(formView()); return; }
      if (st.status === 'loading') { body.appendChild(el(doc, 'p', 'led-empty nb-state', 'loading the notebook…')); return; }
      if (st.status === 'error') {
        var box = el(doc, 'div', 'nb-state nb-error');
        box.appendChild(el(doc, 'p', 'led-empty err', DOWN[st.error] || DOWN.bad_response));
        box.appendChild(btn(doc, 'Try again', '', function () { (st.schema ? loadList(true) : loadSchema()); }));
        body.appendChild(box);
        return;
      }
      if (!st.records.length) {
        body.appendChild(el(doc, 'p', 'led-empty nb-state', st.q ? 'no entries match "' + st.q + '"' : 'no entries yet: use Add entry'));
        return;
      }
      var count = el(doc, 'p', 'lnote', st.records.length + (st.total > st.records.length ? ' of ' + st.total : '') + (st.total === 1 ? ' entry' : ' entries') + (st.q ? ' matching' : ''));
      body.appendChild(count);
      var list = el(doc, 'ol', 'nb-list');
      st.records.forEach(function (r) { list.appendChild(recordView(r)); });
      body.appendChild(list);
      if (st.total > st.records.length) body.appendChild(btn(doc, 'Load more', 'nb-more', function () { loadList(false); }));
    }

    function valueText(f, v) {
      if (v === undefined || v === null) return '';
      if (f.type === 'bool') return v ? f.label : '';
      if (f.type === 'list') {
        return Array.isArray(v) ? v.map(function (item) {
          return f.item_fields.map(function (g) { return item && item[g.name] !== undefined && item[g.name] !== null ? (g.type === 'number' && g.name === 'count' ? '×' : '') + String(item[g.name]) : ''; }).filter(Boolean).join(' ');
        }).filter(Boolean).join('; ') : '';
      }
      return String(v);
    }
    function recordView(r) {
      var schema = st.schema, li = el(doc, 'li', 'nb-rec');
      var titleField = schema.fields.filter(function (f) { return f.name === schema.sort; })[0] || schema.fields[0];
      var heading = valueText(titleField, r.data[titleField.name]) || 'Entry';
      var top = el(doc, 'div', 'nb-rec-top');
      var h = el(doc, 'strong', 'nb-rec-title', heading);
      top.appendChild(h);
      schema.fields.forEach(function (f) { if (f.type === 'select' && r.data[f.name] && f !== titleField) top.appendChild(el(doc, 'span', 'chip', r.data[f.name])); });
      var actions = el(doc, 'span', 'nb-actions');
      if (st.confirming === r.id) {
        actions.appendChild(el(doc, 'span', 'lnote', 'Delete this entry? It is hidden, not erased.'));
        actions.appendChild(btn(doc, 'Delete', 'nb-danger', function () { removeRecord(r); }, 'Confirm delete of ' + heading));
        actions.appendChild(btn(doc, 'Keep', '', function () { st.confirming = null; draw(); }));
      } else {
        actions.appendChild(btn(doc, 'Edit', '', function () { openForm(r); }, 'Edit entry ' + heading));
        actions.appendChild(btn(doc, 'Delete', '', function () { st.confirming = r.id; draw(); }, 'Delete entry ' + heading));
      }
      top.appendChild(actions);
      li.appendChild(top);
      var facts = [], longs = [];
      schema.fields.forEach(function (f) {
        if (f === titleField || (f.type === 'select' && r.data[f.name])) return;
        var t = valueText(f, r.data[f.name]);
        if (!t) return;
        if (f.type === 'multiline') longs.push([f.label, t]);
        else facts.push(f.type === 'bool' ? t : f.label + ' ' + t);
      });
      if (facts.length) li.appendChild(el(doc, 'p', 'nb-facts', facts.join(' · ')));
      longs.forEach(function (p) {
        var para = el(doc, 'p', 'nb-long');
        para.appendChild(el(doc, 'small', 'key', p[0] + ' '));
        para.appendChild(el(doc, 'span', 'nb-text', p[1]));
        li.appendChild(para);
      });
      return li;
    }

    function removeRecord(r) {
      request('DELETE', '/notebook/' + encodeURIComponent(collection) + '/' + encodeURIComponent(r.id)).then(function (res) {
        if (st.dead) return;
        st.confirming = null;
        if (res.status === 200 || res.status === 404) { say('Entry deleted.'); loadList(true); return; }
        st.status = 'error'; st.error = failure(res); draw();
      });
    }

    /* ---- the generated form ---- */
    function openForm(rec) { st.editing = { id: rec ? rec.id : null, values: rec ? rec.data : {} }; st.errors = {}; say(''); draw(); var f = body.querySelector('input, select, textarea'); if (f) f.focus(); }
    function closeForm() { st.editing = null; st.errors = {}; draw(); }

    function control(f, path, value) {
      var id = uid + '-' + path.replace(/[^a-z0-9]+/gi, '-');
      var c;
      if (f.type === 'select') {
        c = el(doc, 'select', 'nb-input');
        var blank = el(doc, 'option', '', f.required ? 'Choose…' : '(none)');
        blank.setAttribute('value', '');
        c.appendChild(blank);
        (f.options || []).forEach(function (o) { var op = el(doc, 'option', '', o); op.setAttribute('value', o); c.appendChild(op); });
        c.value = value === undefined ? '' : value;
      } else if (f.type === 'multiline') {
        c = el(doc, 'textarea', 'nb-input');
        c.setAttribute('rows', '4');
        c.setAttribute('maxlength', String(f.max_length || 4000));
        c.value = value === undefined || value === null ? '' : value;
      } else if (f.type === 'bool') {
        c = el(doc, 'input', 'nb-check');
        c.setAttribute('type', 'checkbox');
        c.checked = value === true;
      } else {
        c = el(doc, 'input', 'nb-input');
        c.setAttribute('type', f.type === 'number' ? 'number' : f.type === 'date' ? 'date' : 'text');
        if (f.type === 'number') {
          c.setAttribute('step', f.integer ? '1' : 'any');
          if (f.min !== undefined) c.setAttribute('min', String(f.min));
          if (f.max !== undefined) c.setAttribute('max', String(f.max));
        }
        if (f.type === 'text') c.setAttribute('maxlength', String(f.max_length || 200));
        if (f.placeholder) c.setAttribute('placeholder', f.placeholder);
        c.value = value === undefined || value === null ? '' : String(value);
      }
      c.setAttribute('id', id);
      c.setAttribute('data-path', path);
      c.setAttribute('name', f.name);
      if (f.required) c.setAttribute('aria-required', 'true');
      return c;
    }
    function read(f, c) {
      if (f.type === 'bool') return c.checked;
      var v = c.value;
      if (f.type === 'number') return v === '' ? null : Number(v);
      v = v.trim();
      return v === '' ? null : v;
    }
    function fieldRow(f, path, value) {
      var row = el(doc, 'div', 'nb-field nb-' + f.type);
      var c = control(f, path, value);
      var label = el(doc, 'label', 'nb-label', f.label + (f.required ? ' *' : ''));
      label.setAttribute('for', c.getAttribute('id'));
      if (f.type === 'bool') { var wrap = el(doc, 'div', 'nb-boolrow'); wrap.appendChild(c); wrap.appendChild(label); row.appendChild(wrap); }
      else { row.appendChild(label); row.appendChild(c); }
      if (f.help) row.appendChild(el(doc, 'small', 'nb-help', f.help));
      var err = el(doc, 'small', 'nb-err');
      err.setAttribute('data-err', path);
      err.setAttribute('role', 'alert');
      row.appendChild(err);
      c.setAttribute('aria-describedby', uid + '-err-' + path.replace(/[^a-z0-9]+/gi, '-'));
      err.setAttribute('id', uid + '-err-' + path.replace(/[^a-z0-9]+/gi, '-'));
      /* An old complaint must not outlive the edit that fixes it (a stale aria-invalid kept a red border on a valid value). */
      function settle() { c.removeAttribute('aria-invalid'); err.textContent = ''; }
      c.addEventListener('input', settle);
      c.addEventListener('change', settle);
      if (f.format === 'time24') {
        c.setAttribute('inputmode', 'numeric');
        c.addEventListener('blur', function () {
          var raw = c.value.trim();
          if (raw === '') { settle(); return; }
          var t = parseTime24(raw);
          if (t === null) { c.setAttribute('aria-invalid', 'true'); err.textContent = TIME_HINT; }
          else { c.value = t; settle(); }
        });
      }
      return { row: row, control: c, field: f };
    }

    function formView() {
      var schema = st.schema, editing = st.editing;
      var form = el(doc, 'form', 'nb-form');
      form.setAttribute('novalidate', 'novalidate');
      form.setAttribute('aria-label', editing.id ? 'Edit entry' : 'Add entry');
      var inputs = [];
      schema.fields.forEach(function (f) {
        if (f.type !== 'list') {
          var fr = fieldRow(f, f.name, editing.values[f.name]);
          inputs.push(fr);
          form.appendChild(fr.row);
          return;
        }
        var group = el(doc, 'fieldset', 'nb-field nb-list-field');
        group.appendChild(el(doc, 'legend', 'nb-label', f.label));
        var rows = el(doc, 'div', 'nb-rows');
        var items = Array.isArray(editing.values[f.name]) ? editing.values[f.name] : [];
        var made = [];
        function addRow(item) {
          var idx = made.length, rowEl = el(doc, 'div', 'nb-item'), cells = [];
          f.item_fields.forEach(function (g) {
            var cell = fieldRow(g, f.name + '[' + idx + '].' + g.name, item ? item[g.name] : undefined);
            cells.push({ f: g, control: cell.control });
            rowEl.appendChild(cell.row);
          });
          var rm = btn(doc, 'Remove', 'nb-remove', function () { rows.removeChild(rowEl); made[idx] = null; }, 'Remove ' + f.label + ' row');
          rowEl.appendChild(rm);
          made.push({ cells: cells });
          rows.appendChild(rowEl);
        }
        items.forEach(addRow);
        group.appendChild(rows);
        var add = btn(doc, 'Add ' + f.label.toLowerCase().replace(/s$/, ''), 'nb-addrow', function () { if (made.filter(Boolean).length < (f.max_items || 20)) addRow(null); });
        group.appendChild(add);
        form.appendChild(group);
        inputs.push({ list: true, field: f, made: made });
      });
      /* optional form tools from the host page, e.g. { label, before: 'wind_dir', run(set) -> message }: they fill fields, never save */
      function setValue(path, value) {
        var c = form.querySelector('[data-path="' + String(path).replace(/"/g, '') + '"]');
        if (!c || c.type === 'checkbox') return false;
        if (c.tagName === 'SELECT' && ![].some.call(c.options, function (o) { return o.value === String(value); })) return false;
        c.value = String(value);
        try { c.dispatchEvent(new root.Event('change', { bubbles: true })); } catch (e) { /* no Event in a bare DOM: the value is set anyway */ }
        return true;
      }
      (Array.isArray(opts.tools) && !editing.id ? opts.tools : []).forEach(function (t) {         /* new entries only: never overwrite a past one */
        var bar = el(doc, 'div', 'nb-tools'), msg = el(doc, 'p', 'nb-toolmsg nb-help');
        msg.setAttribute('role', 'status');
        bar.appendChild(btn(doc, t.label, 'nb-tool', function () { msg.textContent = String(t.run(setValue) || ''); }));
        bar.appendChild(msg);
        var anchor = t.before ? form.querySelector('[data-path="' + String(t.before).replace(/"/g, '') + '"]') : null;
        var row = anchor && anchor.closest ? anchor.closest('.nb-field') : null;
        form.insertBefore(bar, row || form.firstChild);
      });
      var formErr = el(doc, 'p', 'led-empty err nb-formerr');
      formErr.setAttribute('role', 'alert');
      form.appendChild(formErr);
      var actions = el(doc, 'div', 'nb-form-actions');
      var save = el(doc, 'button', 'btn nb-save', st.saving ? 'Saving…' : 'Save');
      save.setAttribute('type', 'submit');
      actions.appendChild(save);
      actions.appendChild(btn(doc, 'Cancel', '', closeForm));
      form.appendChild(actions);

      function collect() {
        var out = {};
        inputs.forEach(function (i) {
          if (i.list) {
            var rows = i.made.filter(Boolean).map(function (m) {
              var item = {};
              m.cells.forEach(function (c) { var v = read(c.f, c.control); if (v !== null && !(c.f.type === 'bool' && v === false)) item[c.f.name] = v; });
              return item;
            }).filter(function (it) { return Object.keys(it).length > 0; });
            out[i.field.name] = rows.length ? rows : null;
          } else {
            out[i.field.name] = read(i.field, i.control);
          }
        });
        return out;
      }
      function showErrors(errors) {
        [].forEach.call(form.querySelectorAll('[data-err]'), function (n) { n.textContent = ''; });
        [].forEach.call(form.querySelectorAll('[aria-invalid]'), function (n) { n.removeAttribute('aria-invalid'); });
        var general = [];
        (errors || []).forEach(function (e) {
          var n = form.querySelector('[data-err="' + String(e.field).replace(/"/g, '') + '"]');
          var text = CODES[e.code] || 'not accepted';
          if (n) { n.textContent = text; var c = form.querySelector('[data-path="' + String(e.field).replace(/"/g, '') + '"]'); if (c) c.setAttribute('aria-invalid', 'true'); }
          else general.push((e.field === '_' ? 'the entry' : e.field) + ': ' + text);
        });
        formErr.textContent = general.join('; ');
      }
      form.addEventListener('submit', function (ev) {
        ev.preventDefault();
        if (st.saving) return;
        var badTime = null;
        [].forEach.call(form.querySelectorAll('input[inputmode="numeric"]'), function (c) {        /* time24 fields: normalise what was typed */
          var raw = c.value.trim(), t = raw === '' ? '' : parseTime24(raw);
          if (t === null) {
            c.setAttribute('aria-invalid', 'true');
            var n = form.querySelector('[data-err="' + c.getAttribute('data-path') + '"]'); if (n) n.textContent = TIME_HINT;
            badTime = badTime || c;
          } else if (raw !== '') c.value = t;
        });
        if (badTime) { formErr.textContent = 'Some fields need attention.'; badTime.focus(); return; }
        var values = collect(), payload = {};
        Object.keys(values).forEach(function (k) {
          var v = values[k];
          if (editing.id) payload[k] = v === false ? false : v;           /* PATCH: null clears a field */
          else if (v !== null && v !== false) payload[k] = v;             /* POST: only what was filled in */
        });
        st.saving = true; save.textContent = 'Saving…'; save.disabled = true;
        var req = editing.id ? request('PATCH', '/notebook/' + encodeURIComponent(collection) + '/' + encodeURIComponent(editing.id), payload)
                             : request('POST', '/notebook/' + encodeURIComponent(collection), payload);
        req.then(function (res) {
          st.saving = false;
          if (st.dead) return;
          if (res.status === 200 || res.status === 201) { st.editing = null; say(editing.id ? 'Entry saved.' : 'Entry added.'); loadList(true); return; }
          save.textContent = 'Save'; save.disabled = false;
          if (res.status === 400 && res.json && res.json.error && Array.isArray(res.json.error.fields)) { showErrors(res.json.error.fields); formErr.textContent = formErr.textContent || 'Some fields need attention.'; return; }
          if (res.status === 404 && editing.id) { formErr.textContent = 'This entry no longer exists.'; return; }
          formErr.textContent = DOWN[failure(res)] || DOWN.bad_response;
        });
      });
      return form;
    }

    loadSchema();
    return {
      state: st,
      refresh: function () { return st.schema ? loadList(true) : loadSchema(); },
      destroy: function () { st.dead = true; root.clearTimeout(timer); clear(container); }
    };
  }

  var api = { mount: mount, parseTime24: parseTime24 };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.CodyNotebook = api;
})(typeof window !== 'undefined' ? window : globalThis);
