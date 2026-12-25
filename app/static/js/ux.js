(function () {
  'use strict';

  /* Link labels to the control in the same form group */
  document.querySelectorAll('.form-group > label:not([for])').forEach(function (label, i) {
    if (label.querySelector('input, select, textarea')) return;
    var control = label.parentElement.querySelector('input:not([type=hidden]), select, textarea');
    if (!control) return;
    if (!control.id) control.id = 'qs-field-' + i;
    label.htmlFor = control.id;
  });

  /* Keep typed values when a submit comes back with an error */
  var PREFIX = 'qs-draft:';

  function keyFor(form) { return PREFIX + location.pathname + '|' + form.getAttribute('action'); }

  function keepable(form) {
    return (form.getAttribute('method') || '').toLowerCase() === 'post' &&
      !form.querySelector('input[type=password]');
  }

  function fields(form) {
    return Array.prototype.filter.call(form.elements, function (el) {
      return el.name && el.name !== 'csrf_token' && el.type !== 'file' && el.type !== 'submit';
    });
  }

  document.addEventListener('submit', function (e) {
    var form = e.target;
    if (e.defaultPrevented || !keepable(form)) return;
    var data = fields(form).map(function (el) {
      return { name: el.name, value: el.value, checked: el.checked };
    });
    try { sessionStorage.setItem(keyFor(form), JSON.stringify(data)); } catch (err) { /* storage full or blocked */ }
  });

  function restore(form) {
    var raw = sessionStorage.getItem(keyFor(form));
    if (!raw) return;
    var used = {};
    JSON.parse(raw).forEach(function (item) {
      var matches = fields(form).filter(function (el) { return el.name === item.name; });
      var index = used[item.name] || 0;
      used[item.name] = index + 1;
      var el = matches[index] || document.getElementById(item.name);
      if (!el) return;
      if (el.type === 'checkbox' || el.type === 'radio') el.checked = item.checked;
      else el.value = item.value;
    });
    form.dispatchEvent(new CustomEvent('qs:restored'));
  }

  try {
    if (document.querySelector('.flash-error, .flash-danger')) {
      Array.prototype.filter.call(document.forms, keepable).forEach(restore);
    }
    Object.keys(sessionStorage).forEach(function (key) {
      if (key.indexOf(PREFIX) === 0) sessionStorage.removeItem(key);
    });
  } catch (err) { /* storage unavailable */ }

  /* Search and paging for list tables */
  var PAGE_SIZE = 25;
  document.querySelectorAll('table[data-list]').forEach(function (table) {
    var body = table.tBodies[0];
    if (!body) return;
    var rows = Array.prototype.filter.call(body.rows, function (row) { return row.cells.length > 1; });
    if (rows.length < 2) return;
    var page = 0;

    var tools = document.createElement('div');
    tools.className = 'list-tools';
    var search = document.createElement('input');
    search.type = 'search';
    search.className = 'form-control';
    search.placeholder = 'Search this list';
    search.setAttribute('aria-label', 'Search this list');
    var count = document.createElement('span');
    count.className = 'list-count';
    count.setAttribute('aria-live', 'polite');

    function button(text, step) {
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'btn btn-secondary btn-sm';
      b.textContent = text;
      b.addEventListener('click', function () { page += step; render(); });
      return b;
    }
    var previous = button('Previous', -1);
    var next = button('Next', 1);

    function render() {
      var term = search.value.trim().toLowerCase();
      var found = rows.filter(function (row) { return row.textContent.toLowerCase().indexOf(term) !== -1; });
      var pages = Math.max(1, Math.ceil(found.length / PAGE_SIZE));
      page = Math.min(Math.max(page, 0), pages - 1);
      rows.forEach(function (row) { row.style.display = 'none'; });
      found.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE).forEach(function (row) { row.style.display = ''; });
      count.textContent = found.length + ' found, page ' + (page + 1) + ' of ' + pages;
      previous.disabled = page === 0;
      next.disabled = page === pages - 1;
    }

    search.addEventListener('input', function () { page = 0; render(); });
    [search, count, previous, next].forEach(function (el) { tools.appendChild(el); });
    table.parentNode.insertBefore(tools, table);
    render();
  });

  /* Keyboard focus for the menu drawer */
  var drawer = document.getElementById('navDrawer');
  var toggle = document.getElementById('navDrawerToggle');
  if (drawer && toggle) {
    var wasOpen = false;
    drawer.inert = true;
    new MutationObserver(function () {
      var open = document.body.classList.contains('nav-drawer-open');
      if (open === wasOpen) return;
      wasOpen = open;
      drawer.inert = !open;
      if (open) {
        setTimeout(function () { document.getElementById('navDrawerClose').focus(); }, 50);
      } else {
        toggle.focus();
      }
    }).observe(document.body, { attributes: true, attributeFilter: ['class'] });

    drawer.addEventListener('keydown', function (e) {
      if (e.key !== 'Tab') return;
      var items = Array.prototype.filter.call(
        drawer.querySelectorAll('a[href], button, summary'),
        function (el) { return el.offsetParent !== null; });
      if (!items.length) return;
      var first = items[0];
      var last = items[items.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    });
  }
})();

/* Block repeat submits of the same form */
(function () {
  'use strict';

  function release(form) {
    delete form.dataset.submitting;
    Array.prototype.forEach.call(form.querySelectorAll('[data-locked]'), function (btn) {
      btn.disabled = false;
      btn.removeAttribute('data-locked');
    });
  }

  document.addEventListener('submit', function (e) {
    var form = e.target;
    if (e.defaultPrevented || (form.getAttribute('method') || '').toLowerCase() !== 'post' ||
        form.target === '_blank') return;
    if (form.dataset.submitting) { e.preventDefault(); return; }
    form.dataset.submitting = '1';
    var btn = e.submitter;
    setTimeout(function () {
      if (btn && !btn.disabled) { btn.disabled = true; btn.setAttribute('data-locked', '1'); }
    }, 0);
    setTimeout(function () { release(form); }, 15000);
  });

  window.addEventListener('pageshow', function () {
    Array.prototype.forEach.call(document.querySelectorAll('form[data-submitting]'), release);
  });
})();