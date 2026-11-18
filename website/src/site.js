// Small behaviours of the site. Everything reads without them.
(function () {
  var root = document.documentElement;
  var KEY = 'syna-site-theme';

  // Theme: follows the system until a choice is made, then remembers it.
  function current() {
    if (root.dataset.theme) return root.dataset.theme;
    return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }
  var toggle = document.querySelector('[data-theme-toggle]');
  if (toggle) {
    var label = function () {
      toggle.setAttribute('aria-label', current() === 'dark' ? 'Switch to the light theme' : 'Switch to the dark theme');
    };
    toggle.hidden = false;
    label();
    toggle.addEventListener('click', function () {
      var next = current() === 'dark' ? 'light' : 'dark';
      root.dataset.theme = next;
      try { localStorage.setItem(KEY, next); } catch (e) {}
      label();
    });
  }

  // Copy buttons on code blocks.
  document.querySelectorAll('.code').forEach(function (block) {
    var button = document.createElement('button');
    button.type = 'button';
    button.className = 'code__copy';
    button.textContent = 'Copy';
    button.addEventListener('click', function () {
      var text = block.querySelector('code').innerText;
      var done = function () {
        button.textContent = 'Copied';
        button.classList.add('is-done');
        setTimeout(function () { button.textContent = 'Copy'; button.classList.remove('is-done'); }, 1600);
      };
      if (navigator.clipboard) navigator.clipboard.writeText(text).then(done, function () {});
    });
    block.appendChild(button);
  });

  // The heading being read, in "On this page".
  var links = Array.prototype.slice.call(document.querySelectorAll('.toc a'));
  if (links.length && 'IntersectionObserver' in window) {
    var targets = links.map(function (a) { return document.getElementById(a.hash.slice(1)); }).filter(Boolean);
    var visible = new Set();
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) { if (e.isIntersecting) visible.add(e.target.id); else visible.delete(e.target.id); });
      var first = targets.find(function (t) { return visible.has(t.id); });
      if (!first) return;
      links.forEach(function (a) { a.classList.toggle('is-current', a.hash === '#' + first.id); });
    }, { rootMargin: '-70px 0px -60% 0px' });
    targets.forEach(function (t) { observer.observe(t); });
  }

  // Search over the index built with the site.
  var search = document.querySelector('[data-search]');
  if (!search) return;
  search.hidden = false;
  var input = search.querySelector('input');
  var list = search.querySelector('.search__results');
  var index = null;
  var selected = -1;

  function load() {
    if (index) return Promise.resolve(index);
    return fetch('/search-index.json').then(function (r) { return r.json(); }).then(function (data) {
      index = data.map(function (e) {
        return { e: e, title: (e.t + ' ' + e.h).toLowerCase(), text: e.x.toLowerCase() };
      });
      return index;
    });
  }
  function escapeHtml(s) { return s.replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }
  function excerpt(text, words) {
    var lower = text.toLowerCase(), at = -1;
    words.some(function (w) { at = lower.indexOf(w); return at >= 0; });
    var start = Math.max(0, at - 50);
    var piece = (start ? '…' : '') + text.slice(start, start + 160);
    var html = escapeHtml(piece);
    words.forEach(function (w) {
      if (w.length < 2) return;
      html = html.replace(new RegExp('(' + w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + ')', 'ig'), '<mark>$1</mark>');
    });
    return html;
  }
  function render(query) {
    var words = query.toLowerCase().split(/\s+/).filter(Boolean);
    if (!words.length) { close(); return; }
    var hits = index.map(function (item) {
      var score = 0;
      for (var i = 0; i < words.length; i++) {
        var w = words[i];
        var inTitle = item.title.indexOf(w) >= 0, inText = item.text.indexOf(w) >= 0;
        if (!inTitle && !inText) return null;
        score += inTitle ? 10 : 1;
      }
      if (!item.e.h) score += 2;
      return { item: item, score: score };
    }).filter(Boolean).sort(function (a, b) { return b.score - a.score; }).slice(0, 8);
    selected = -1;
    if (!hits.length) {
      list.innerHTML = '<li class="search__empty">Nothing in the documentation matches these words.</li>';
    } else {
      list.innerHTML = hits.map(function (hit, i) {
        var e = hit.item.e;
        return '<li role="option" id="search-hit-' + i + '" aria-selected="false"><a href="' + e.u + '"><b>' + escapeHtml(e.h || e.t) + '</b>' +
          (e.h ? '<span>' + escapeHtml(e.t) + '</span>' : '') + '<p>' + excerpt(e.x, words) + '</p></a></li>';
      }).join('');
    }
    list.hidden = false;
    input.setAttribute('aria-expanded', 'true');
  }
  function close() { list.hidden = true; input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant'); }
  function move(step) {
    var items = list.querySelectorAll('[role="option"]');
    if (!items.length) return;
    selected = (selected + step + items.length) % items.length;
    items.forEach(function (li, i) { li.setAttribute('aria-selected', String(i === selected)); });
    input.setAttribute('aria-activedescendant', items[selected].id);
    items[selected].scrollIntoView({ block: 'nearest' });
  }

  input.addEventListener('focus', load);
  input.addEventListener('input', function () { load().then(function () { render(input.value); }); });
  input.addEventListener('keydown', function (event) {
    if (event.key === 'ArrowDown') { event.preventDefault(); move(1); }
    else if (event.key === 'ArrowUp') { event.preventDefault(); move(-1); }
    else if (event.key === 'Enter') {
      var chosen = list.querySelector('[aria-selected="true"] a') || list.querySelector('a');
      if (chosen) location.href = chosen.href;
    } else if (event.key === 'Escape') { input.value = ''; close(); }
  });
  document.addEventListener('click', function (event) { if (!search.contains(event.target)) close(); });
  document.addEventListener('keydown', function (event) {
    if (event.key === '/' && document.activeElement && !/INPUT|TEXTAREA/.test(document.activeElement.tagName)) {
      event.preventDefault();
      input.focus();
    }
  });
})();
