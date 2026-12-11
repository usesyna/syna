// Behaviour shared by every page (from draft G): reveals, the nav colour and menu,
// magnetic buttons, tilt and light. The docs also get the theme switch.
(function () {
  'use strict';
  var d = document, root = d.documentElement;
  var RM = root.classList.contains('rm');
  var FINE = matchMedia('(pointer: fine)').matches;
  function clamp(v, a, b) { return v < a ? a : v > b ? b : v; }
  function $(s, c) { return (c || d).querySelector(s); }
  function $$(s, c) { return [].slice.call((c || d).querySelectorAll(s)); }

  /* ---------- reveals ---------- */
  $$('.mh').forEach(function (h) { $$('.l > span', h).forEach(function (s, i) { s.style.setProperty('--i', i); }); });
  var revealEls = $$('.mh:not([data-auto]):not([data-scrub]), .fade:not([data-auto])');
  if (RM || !('IntersectionObserver' in window)) revealEls.forEach(function (el) { el.classList.add('in'); });
  else {
    var rio = new IntersectionObserver(function (es) {
      es.forEach(function (e) { if (e.isIntersecting) { e.target.classList.add('in'); rio.unobserve(e.target); } });
    }, { rootMargin: '0px 0px -10% 0px' });
    revealEls.forEach(function (el) { rio.observe(el); });
  }

  // Pages without the home page's hero show their opening copy at once (the hero script does it on the home page).
  if (!d.getElementById('hero')) requestAnimationFrame(function () { $$('[data-auto]').forEach(function (el) { el.classList.add('in'); }); });

  /* ---------- nav colour follows the section under it ---------- */
  var nav = $('.ln'), zones = $$('[data-nav]');
  function navH() { return parseFloat(getComputedStyle(root).getPropertyValue('--nav-h')) || 52; }
  function navTheme() {
    if (!nav || !zones.length) return;
    var y = navH() / 2;
    // The zone under the middle of the nav, or the first zone when the nav sits above all of them (page top).
    var zone = zones[0].getBoundingClientRect().top > y ? zones[0] : null;
    for (var i = 0; !zone && i < zones.length; i++) {
      var r = zones[i].getBoundingClientRect();
      if (r.top <= y && r.bottom > y) zone = zones[i];
    }
    if (zone) nav.classList.toggle('light', zone.dataset.nav === 'light');
  }
  var queued = false;
  function onScroll() { if (queued) return; queued = true; requestAnimationFrame(function () { queued = false; navTheme(); }); }
  addEventListener('scroll', onScroll, { passive: true });
  addEventListener('resize', onScroll);
  navTheme();

  var tg = $('.ln-toggle'), links = d.getElementById('ln-links');
  if (tg && links) {
    tg.addEventListener('click', function () {
      var o = links.classList.toggle('open');
      tg.setAttribute('aria-expanded', o); tg.setAttribute('aria-label', o ? tg.dataset.hide : tg.dataset.show);
    });
    links.addEventListener('click', function (e) { if (e.target.closest('a')) { links.classList.remove('open'); tg.setAttribute('aria-expanded', 'false'); tg.setAttribute('aria-label', tg.dataset.show); } });
    d.addEventListener('keydown', function (e) { if (e.key === 'Escape' && links.classList.contains('open')) { links.classList.remove('open'); tg.setAttribute('aria-expanded', 'false'); tg.setAttribute('aria-label', tg.dataset.show); tg.focus(); } });
  }

  /* ---------- docs: theme switch, follows the system until a choice is made ---------- */
  var themeBtn = $('[data-theme-toggle]');
  if (themeBtn) {
    var KEY = 'syna-site-theme';
    var current = function () { return root.dataset.theme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'); };
    var label = function () { themeBtn.setAttribute('aria-label', current() === 'dark' ? 'Switch to the light theme' : 'Switch to the dark theme'); };
    themeBtn.hidden = false; label();
    themeBtn.addEventListener('click', function () {
      var next = current() === 'dark' ? 'light' : 'dark';
      root.dataset.theme = next;
      try { localStorage.setItem(KEY, next); } catch (e) {}
      label();
    });
  }

  /* ---------- micro-craft: magnetic buttons, tilt and light ---------- */
  if (FINE && !RM) {
    var mags = $$('.mag'), mq = false, mx = 0, my = 0;
    if (mags.length) addEventListener('pointermove', function (e) {
      mx = e.clientX; my = e.clientY;
      if (mq) return; mq = true;
      requestAnimationFrame(function () {
        mq = false;
        var vh = innerHeight;
        mags.forEach(function (m) {
          var r = m.getBoundingClientRect();
          if (r.bottom < 0 || r.top > vh) return;
          var cx = r.left + r.width / 2, cy = r.top + r.height / 2, dx = mx - cx, dy = my - cy;
          var reach = Math.max(r.width, r.height) / 2 + 70;
          if (Math.abs(dx) < reach && Math.abs(dy) < reach * .75) {
            m.classList.add('near');
            m.style.transform = 'translate3d(' + clamp(dx * .22, -12, 12) + 'px,' + clamp(dy * .32, -9, 9) + 'px,0)';
            m.firstElementChild.style.transform = 'translate3d(' + clamp(dx * .1, -5, 5) + 'px,' + clamp(dy * .12, -4, 4) + 'px,0)';
          } else if (m.classList.contains('near')) {
            m.classList.remove('near'); m.style.transform = ''; m.firstElementChild.style.transform = '';
          }
        });
      });
    }, { passive: true });

    $$('.tilt').forEach(function (el) {
      var raf = 0;
      el.addEventListener('pointerenter', function () { el.classList.add('live'); });
      el.addEventListener('pointermove', function (e) {
        if (raf) return;
        raf = requestAnimationFrame(function () {
          raf = 0;
          var r = el.getBoundingClientRect(), x = (e.clientX - r.left) / r.width, y = (e.clientY - r.top) / r.height;
          el.style.setProperty('--ry', ((x - .5) * 2.4).toFixed(3) + 'deg');
          el.style.setProperty('--rx', ((.5 - y) * 1.8).toFixed(3) + 'deg');
          el.style.setProperty('--mx', (x * 100).toFixed(1) + '%');
          el.style.setProperty('--my', (y * 100).toFixed(1) + '%');
        });
      });
      el.addEventListener('pointerleave', function () {
        el.classList.remove('live');
        el.style.setProperty('--rx', '0deg'); el.style.setProperty('--ry', '0deg');
      });
    });
  }
})();
