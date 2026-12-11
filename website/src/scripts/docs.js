// Documentation: copy buttons on code, the heading being read in "On this page",
// and search over the Pagefind index built after the site (absent in dev: search stays hidden).
(function () {
  var d = document;

  d.querySelectorAll('.doc .code').forEach(function (block) {
    var button = d.createElement('button');
    button.type = 'button';
    button.className = 'code-copy';
    button.textContent = 'Copy';
    button.addEventListener('click', function () {
      var text = block.querySelector('code').innerText;
      if (!navigator.clipboard) return;
      navigator.clipboard.writeText(text).then(function () {
        button.textContent = 'Copied';
        button.classList.add('done');
        setTimeout(function () { button.textContent = 'Copy'; button.classList.remove('done'); }, 1600);
      }, function () {});
    });
    block.appendChild(button);
  });

  var links = [].slice.call(d.querySelectorAll('.toc a'));
  if (links.length && 'IntersectionObserver' in window) {
    var targets = links.map(function (a) { return d.getElementById(decodeURIComponent(a.hash.slice(1))); }).filter(Boolean);
    var visible = new Set();
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) { if (e.isIntersecting) visible.add(e.target.id); else visible.delete(e.target.id); });
      var first = targets.find(function (t) { return visible.has(t.id); });
      if (!first) return;
      links.forEach(function (a) { a.classList.toggle('on', a.hash === '#' + first.id); });
    }, { rootMargin: '-70px 0px -60% 0px' });
    targets.forEach(function (t) { observer.observe(t); });
  }

  var search = d.querySelector('[data-search]');
  if (!search) return;
  var input = search.querySelector('input');
  var list = search.querySelector('.dsearch-results');
  var pagefind = null, selected = -1, seq = 0;
  var path = '/pagefind/pagefind.js';

  function load() {
    if (!pagefind) pagefind = import(/* @vite-ignore */ path).then(function (pf) { return pf.init().then(function () { return pf; }); });
    return pagefind;
  }
  // Show the field only when the index exists (it is built by `pnpm build`).
  fetch(path, { method: 'HEAD' }).then(function (r) { if (r.ok) search.hidden = false; }, function () {});

  // Closing also drops any search still on its way, so it cannot reopen the list.
  function close() { seq++; list.hidden = true; input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant'); }
  function render(query) {
    if (!query.trim()) { close(); return; }
    var run = ++seq;
    load().then(function (pf) { return pf.debouncedSearch(query, {}, 120); }).then(function (res) {
      if (run !== seq || !res) return null;
      return Promise.all(res.results.slice(0, 8).map(function (r) { return r.data(); }));
    }).then(function (hits) {
      if (!hits || run !== seq) return;
      selected = -1;
      list.textContent = '';
      if (!hits.length) {
        var empty = d.createElement('li');
        empty.className = 'dsearch-empty';
        empty.textContent = 'Nothing in the documentation matches these words.';
        list.appendChild(empty);
      }
      hits.forEach(function (h, i) {
        var sub = h.sub_results && h.sub_results[0];
        var head = sub && sub.title ? sub.title.replace(/^#\s*/, '') : '';
        if (head === h.meta.title) head = '';
        var li = d.createElement('li'), a = d.createElement('a'), b = d.createElement('b'), p = d.createElement('p');
        li.setAttribute('role', 'option'); li.id = 'hit-' + i; li.setAttribute('aria-selected', 'false');
        a.href = sub && sub.url ? sub.url : h.url;
        b.textContent = head || h.meta.title;
        a.appendChild(b);
        if (head) { var page = d.createElement('span'); page.textContent = h.meta.title; a.appendChild(page); }
        p.innerHTML = sub ? sub.excerpt : h.excerpt; // Pagefind escapes the text and marks the matches
        a.appendChild(p); li.appendChild(a); list.appendChild(li);
      });
      list.hidden = false;
      input.setAttribute('aria-expanded', 'true');
    }).catch(function () {});
  }
  function move(step) {
    var items = list.querySelectorAll('[role="option"]');
    if (!items.length) return;
    selected = (selected + step + items.length) % items.length;
    items.forEach(function (li, i) { li.setAttribute('aria-selected', String(i === selected)); });
    input.setAttribute('aria-activedescendant', items[selected].id);
    items[selected].scrollIntoView({ block: 'nearest' });
  }
  input.addEventListener('focus', function () { load().catch(function () {}); });
  input.addEventListener('input', function () { render(input.value); });
  input.addEventListener('keydown', function (e) {
    if (e.key === 'ArrowDown') { e.preventDefault(); move(1); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); move(-1); }
    else if (e.key === 'Enter') {
      var chosen = list.querySelector('[aria-selected="true"] a') || list.querySelector('a');
      if (chosen) location.href = chosen.href;
    } else if (e.key === 'Escape') { input.value = ''; close(); }
  });
  d.addEventListener('click', function (e) { if (!search.contains(e.target)) close(); });
  d.addEventListener('keydown', function (e) {
    if (e.key === '/' && !search.hidden && d.activeElement && !/INPUT|TEXTAREA|SELECT/.test(d.activeElement.tagName)) { e.preventDefault(); input.focus(); }
  });
})();
