// The home page of draft G: the opening scene, the feature screens and the scripted demos.
// The words of the demos come from the page (#landing-data), in the page's language.
(function () {
  'use strict';
  var d = document, root = d.documentElement;
  var dataEl = d.getElementById('landing-data');
  if (!dataEl || !d.getElementById('hero')) return;
  var T = JSON.parse(dataEl.textContent);
  var RM = root.classList.contains('rm');
  var EASE_OUT = 'cubic-bezier(.16,1,.3,1)';
  function clamp(v, a, b) { a = a === undefined ? 0 : a; b = b === undefined ? 1 : b; return v < a ? a : v > b ? b : v; }
  function lerp(a, b, t) { return a + (b - a) * t; }
  function eIO(t) { return t < .5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2; }
  function eExpo(t) { return t >= 1 ? 1 : 1 - Math.pow(2, -10 * t); }
  function $(s, c) { return (c || d).querySelector(s); }
  function $$(s, c) { return [].slice.call((c || d).querySelectorAll(s)); }
  function wait(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }

  var vw = innerWidth, vh = innerHeight, navH = 52;

  /* ---------- scroll scene engine: one rAF loop, smoothed progress ---------- */
  var scenes = [];
  function addScene(el, update, measure) {
    var s = { el: el, update: update, measure: measure, top: 0, h: 0, len: 1, p: -1, last: -2, off: false };
    scenes.push(s); return s;
  }
  function measureAll() {
    vw = innerWidth; vh = innerHeight;
    navH = parseFloat(getComputedStyle(root).getPropertyValue('--nav-h')) || 52;
    scenes.forEach(function (s) {
      if (s.measure) s.measure(s);
      var r = s.el.getBoundingClientRect();
      s.top = r.top + scrollY; s.h = s.el.offsetHeight;
      s.len = Math.max(1, s.h - (vh - navH));
      s.p = -1; s.last = -2;
    });
  }
  function target(s) { return clamp((scrollY + navH - s.top) / s.len); }
  var running = false;
  function tick() {
    var again = false, y = scrollY;
    for (var i = 0; i < scenes.length; i++) {
      var s = scenes[i];
      if (s.off) continue;
      var near = y + vh > s.top - vh * .6 && y < s.top + s.h + vh * .6;
      var t = target(s);
      if (!near) { s.p = t; continue; }
      if (s.p < 0) s.p = t;
      else {
        var dl = t - s.p;
        if (Math.abs(dl) < .0003) s.p = t; else { s.p += dl * .15; again = true; }
      }
      if (s.p !== s.last) { s.update(s.p); s.last = s.p; }
    }
    if (again) requestAnimationFrame(tick); else running = false;
  }
  function kick() { if (!running) { running = true; requestAnimationFrame(tick); } }
  addEventListener('scroll', kick, { passive: true });
  var rt;
  addEventListener('resize', function () { clearTimeout(rt); rt = setTimeout(function () { measureAll(); kick(); }, 120); });

  /* ---------- HERO ---------- */
  var hero = d.getElementById('hero');
  var heroCopy = $('.hero-copy'), win = d.getElementById('win');
  var lySb = $('.ly-sb', win), lyC1 = $('.ly-c1', win), lyC2 = $('.ly-c2', win);
  var H = {};
  if (!RM) addScene(hero, function (p) {
    var a = eIO(p);
    var copyO = 1 - clamp(p / .5);
    heroCopy.style.opacity = copyO;
    heroCopy.style.transform = 'translate3d(0,' + (-a * 64) + 'px,0)';
    heroCopy.style.visibility = copyO < .02 ? 'hidden' : '';
    var ty = lerp(H.dy0, 0, a), rx = lerp(H.rx0, 0, a), sc = lerp(H.s0, 1, a);
    win.style.transform = 'translate3d(0,' + ty.toFixed(2) + 'px,0) rotateX(' + rx.toFixed(3) + 'deg) scale(' + sc.toFixed(4) + ')';
  }, function () {
    var stageH = vh - navH, small = vw < 700;
    var w = small ? vw - 32 : Math.min(1180, vw * .92, (stageH - 40) * 1.6);
    var h = w / 1.6;
    win.style.setProperty('--winW', w + 'px');
    var copyBottom = heroCopy.offsetTop + heroCopy.offsetHeight;
    H.rx0 = small ? 14 : 24; H.s0 = small ? .96 : .9;
    H.dy0 = copyBottom + (small ? 30 : 48) - (stageH / 2 - h * H.s0 / 2);
  });

  function startHero() {
    $$('[data-auto]').forEach(function (el) { el.classList.add('in'); });
    if (RM) { root.classList.add('ready'); return; }
    var imgs = $$('img', win);
    var decoded = Promise.all(imgs.map(function (im) { return im.decode ? im.decode().catch(function () {}) : Promise.resolve(); }));
    Promise.race([decoded, wait(1600)]).then(function () {
      root.classList.add('ready');
      var o = { easing: EASE_OUT, fill: 'backwards' };
      function fly(el, from, dur, delay) {
        el.animate([from, { opacity: 1, transform: 'translate3d(0,0,0) rotateX(0) rotateY(0)' }], Object.assign({ duration: dur, delay: delay }, o));
      }
      fly($('.ly-bg', win), { opacity: 0, transform: 'translate3d(0,4%,-120px) rotateX(0) rotateY(0)' }, 1300, 100);
      fly($('.ly-sh', win), { opacity: 0, transform: 'translate3d(0,16%,-340px) rotateX(16deg) rotateY(0)' }, 1800, 220);
      fly(lySb, { opacity: 0, transform: 'translate3d(-42%,6%,220px) rotateX(0) rotateY(26deg)' }, 1600, 560);
      fly(lyC1, { opacity: 0, transform: 'translate3d(52%,-18%,300px) rotateX(0) rotateY(-22deg)' }, 1500, 900);
      fly(lyC2, { opacity: 0, transform: 'translate3d(52%,34%,240px) rotateX(0) rotateY(-18deg)' }, 1500, 1020);
    });
  }

  /* ---------- FEATURES: one screen, six buttons ---------- */
  var film = d.getElementById('film'), curCh = 0;
  var fs = $$('.fs', film), caps = $$('.cap', film), chBtns = $$('.chapters button', film);
  function showChapter(i) {
    if (i === curCh) return;
    var from = fs[curCh], to = fs[i];
    fs.forEach(function (x) { x.classList.remove('under'); });
    chBtns[curCh].removeAttribute('aria-current'); chBtns[i].setAttribute('aria-current', 'true');
    caps[curCh].classList.remove('on'); caps[i].classList.add('on');
    from.classList.remove('on'); from.classList.add('under'); to.classList.add('on');
    curCh = i;
    if (RM || !to.animate) { from.classList.remove('under'); return; }
    to.animate([{ clipPath: 'inset(0 0 0 100%)' }, { clipPath: 'inset(0 0 0 0)' }], { duration: 700, easing: EASE_OUT })
      .finished.then(function () { from.classList.remove('under'); }, function () {});
  }
  chBtns.forEach(function (b) { b.addEventListener('click', function () { showChapter(+b.dataset.ch); }); });

  /* ---------- counters ---------- */
  function countTo(el, from, to, dur) {
    var t0 = null;
    function step(t) {
      if (!t0) t0 = t;
      var k = eExpo(clamp((t - t0) / dur));
      el.textContent = Math.round(lerp(from, to, k));
      if (k < 1) requestAnimationFrame(step);
    }
    requestAnimationFrame(step);
  }

  /* ---------- tabs (Ask / MCP) ---------- */
  var tabs = $$('[role=tab]'), thumb = $('.seg-thumb');
  function placeThumb() {
    var t = tabs.filter(function (x) { return x.getAttribute('aria-selected') === 'true'; })[0];
    thumb.style.width = t.offsetWidth + 'px'; thumb.style.transform = 'translateX(' + t.offsetLeft + 'px)';
  }
  function selectTab(t, focus) {
    tabs.forEach(function (x) {
      var on = x === t;
      x.setAttribute('aria-selected', on); x.tabIndex = on ? 0 : -1;
      d.getElementById(x.getAttribute('aria-controls')).hidden = !on;
    });
    placeThumb(); if (focus) t.focus();
    if (t.id === 'tab-mcp') { askRun++; finishAsk(); if (!mcpStarted) runMcp(); }
  }
  tabs.forEach(function (t, i) {
    t.addEventListener('click', function () { selectTab(t); });
    t.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') { e.preventDefault(); selectTab(tabs[(i + (e.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length], true); }
    });
  });

  /* ---------- Ask Syna: streamed answer with live citations ---------- */
  var answer = d.getElementById('answer'), srcMeta = d.getElementById('srcs-meta'), srcCards = $$('.ask-srcs li');
  var SRC = T.src;
  var ANSWER = T.answer;
  var askRun = 0, askStarted = false;
  function card(n) { return srcCards[n - 1]; }
  function chip(n) {
    var b = d.createElement('button');
    b.type = 'button'; b.className = 'chip'; b.textContent = n; b.dataset.src = n;
    b.setAttribute('aria-label', T.source + ' ' + n + ': ' + SRC[n - 1]);
    return b;
  }
  answer.addEventListener('pointerover', function (e) { var c = e.target.closest('.chip'); if (c) card(+c.dataset.src).classList.add('lit'); });
  answer.addEventListener('pointerout', function (e) { var c = e.target.closest('.chip'); if (c) card(+c.dataset.src).classList.remove('lit'); });
  answer.addEventListener('focusin', function (e) { var c = e.target.closest('.chip'); if (c) card(+c.dataset.src).classList.add('lit'); });
  answer.addEventListener('focusout', function (e) { var c = e.target.closest('.chip'); if (c) card(+c.dataset.src).classList.remove('lit'); });
  srcCards.forEach(function (li) {
    li.addEventListener('pointerenter', function () { $$('.chip[data-src="' + li.dataset.src + '"]', answer).forEach(function (c) { c.classList.add('on'); }); });
    li.addEventListener('pointerleave', function () { $$('.chip', answer).forEach(function (c) { c.classList.remove('on'); }); });
  });
  function finishAsk() {
    var p = d.createElement('p'), lastW = null;
    ANSWER.forEach(function (x) {
      if (typeof x === 'number') { lastW.appendChild(chip(x)); return; }
      var cut = x.lastIndexOf(' ');
      p.appendChild(d.createTextNode(x.slice(0, cut + 1)));
      lastW = d.createElement('span'); lastW.className = 'nw'; lastW.textContent = x.slice(cut + 1); p.appendChild(lastW);
    });
    answer.innerHTML = ''; answer.appendChild(p);
    srcCards.forEach(function (li) { li.classList.add('cited'); li.classList.remove('lit'); });
    srcMeta.classList.add('on');
  }
  function runAsk() {
    askStarted = true;
    var run = ++askRun;
    if (RM) { finishAsk(); return; }
    answer.innerHTML = ''; srcMeta.classList.remove('on');
    srcCards.forEach(function (li) { li.classList.remove('cited', 'lit'); });
    var p = d.createElement('p'), caret = d.createElement('span');
    caret.className = 'caret'; caret.setAttribute('aria-hidden', 'true');
    var reading = d.createElement('p');
    reading.style.color = 'var(--a-subtle)'; reading.style.fontSize = '14px';
    reading.textContent = T.reading;
    answer.appendChild(reading);
    var chain = wait(250);
    [1, 2, 3, 4].forEach(function (n) {
      chain = chain.then(function () { if (run !== askRun) throw 0; card(n).classList.add('lit'); return wait(170); })
        .then(function () { if (run !== askRun) throw 0; card(n).classList.remove('lit'); });
    });
    chain = chain.then(function () { if (run !== askRun) throw 0; answer.innerHTML = ''; answer.appendChild(p); p.appendChild(caret); return wait(200); });
    ANSWER.forEach(function (x) {
      if (typeof x === 'number') {
        chain = chain.then(function () {
          if (run !== askRun) throw 0;
          var c = chip(x); c.classList.add('pop', 'on');
          var lw = caret.previousSibling; if (lw && lw.classList) { lw.classList.add('nw'); lw.appendChild(c); } else p.insertBefore(c, caret);
          var li = card(x); li.classList.add('cited', 'lit');
          setTimeout(function () { c.classList.remove('on'); if (run === askRun) li.classList.remove('lit'); }, 1300);
          return wait(260);
        });
      } else {
        x.split(/(?=\s)/).forEach(function (word) {
          chain = chain.then(function () {
            if (run !== askRun) throw 0;
            var s = d.createElement('span'); s.className = 'w'; s.textContent = word; p.insertBefore(s, caret);
            return wait(26 + Math.random() * 46);
          });
        });
      }
    });
    chain.then(function () { if (run !== askRun) return; caret.remove(); srcMeta.classList.add('on'); }).catch(function () {});
  }
  if ('IntersectionObserver' in window) {
    var aio = new IntersectionObserver(function (es) {
      if (es[0].isIntersecting && !askStarted) { aio.disconnect(); runAsk(); }
    }, { threshold: .45 });
    aio.observe($('.ask-app'));
  } else finishAsk();
  if (!RM) { answer.innerHTML = ''; }

  /* ---------- MCP: an agent writes rows ---------- */
  var term = d.getElementById('mcp-term'), dbBody = d.getElementById('db-body'), mcpRun = 0, mcpStarted = false;
  var NEWROWS = T.newRows;
  var MCP = T.mcp;
  function span(cls, text) { var s = d.createElement('span'); if (cls) s.className = cls; s.textContent = text; return s; }
  function rowEl(r) {
    var row = d.createElement('div'); row.className = 'tr'; row.setAttribute('role', 'row'); row.dataset.new = '1';
    row.innerHTML = '<span role="cell"></span><span role="cell" class="c-own"><i aria-hidden="true" class="av"></i></span><span role="cell"><b class="st st-n"></b></span><span role="cell" class="c-due"></span>' +
      '<span role="cell"><span class="cb"><span><i aria-hidden="true" class="av" style="--c:#96690f">MR</i> Maya Rossi</span><span class="via"><svg aria-hidden="true"><use href="#i-bot"/></svg></span></span></span>';
    var c = row.children;
    c[0].textContent = r[0];
    var av = c[1].firstChild; av.textContent = r[1][0]; av.style.setProperty('--c', r[1][1]); c[1].appendChild(d.createTextNode(r[1][2]));
    c[3].textContent = r[2];
    c[2].firstChild.textContent = T.notStarted;
    $('.via', row).appendChild(d.createTextNode(T.viaAgent));
    return row;
  }
  function insertRows(animate) {
    var rows = $$('.tr', dbBody), last = rows[rows.length - 1];
    var first = rows.map(function (r) { return r.getBoundingClientRect().top; });
    var made = NEWROWS.map(rowEl);
    made.forEach(function (r) { dbBody.insertBefore(r, last); });
    if (!animate) return;
    rows.forEach(function (r, i) {
      var dy = first[i] - r.getBoundingClientRect().top;
      if (dy) r.animate([{ transform: 'translateY(' + dy + 'px)' }, { transform: 'none' }], { duration: 900, easing: EASE_OUT });
    });
    made.forEach(function (r, i) {
      r.classList.add('new');
      r.animate([{ opacity: 0, transform: 'translateX(-24px)', clipPath: 'inset(0 100% 0 0)' }, { opacity: 1, transform: 'none', clipPath: 'inset(0 0 0 0)' }],
        { duration: 900, delay: 140 + i * 170, easing: EASE_OUT, fill: 'backwards' });
      setTimeout(function () { r.classList.add('settled'); }, 60);
    });
  }
  function resetMcp() {
    $$('[data-new]', dbBody).forEach(function (r) { r.remove(); });
    term.textContent = '';
  }
  function runMcp() {
    mcpStarted = true;
    var run = ++mcpRun; resetMcp();
    if (RM) {
      MCP.forEach(function (l) {
        if (l[0] === 'call') { term.appendChild(span('pr', '• ')); term.appendChild(span('tl', 'syna.' + l[1])); term.appendChild(span('dm', l[2] + '\n')); term.appendChild(span('ok', '  ↳ ' + l[3] + '\n')); }
        else term.appendChild(span(l[1], l[2] + '\n'));
      });
      insertRows(false); return;
    }
    var cur = span('cur', ''); term.appendChild(cur);
    var chain = wait(350);
    MCP.forEach(function (l) {
      chain = chain.then(function () {
        if (run !== mcpRun) throw 0;
        if (l[0] === 'type') {
          var s = span(l[1], ''); term.insertBefore(s, cur);
          var txt = l[2], i = 0;
          return new Promise(function (res, rej) {
            (function next() {
              if (run !== mcpRun) return rej(0);
              s.textContent = txt.slice(0, ++i);
              if (i < txt.length) setTimeout(next, 16 + Math.random() * 22); else { term.insertBefore(d.createTextNode('\n'), cur); setTimeout(res, 380); }
            })();
          });
        }
        if (l[0] === 'line') { term.insertBefore(span(l[1], l[2] + '\n'), cur); return wait(160); }
        var head = d.createElement('span');
        head.appendChild(span('pr', '• ')); head.appendChild(span('tl', 'syna.' + l[1])); head.appendChild(span('dm', l[2]));
        var dots = span('dm', '  …'); head.appendChild(dots); head.appendChild(d.createTextNode('\n'));
        term.insertBefore(head, cur);
        return wait(650).then(function () {
          if (run !== mcpRun) throw 0;
          dots.remove();
          term.insertBefore(span('ok', '  ↳ ' + l[3] + '\n'), cur);
          if (l[4] === 'rows') insertRows(true);
          return wait(l[4] === 'rows' ? 900 : 300);
        });
      });
    });
    chain.catch(function () {});
  }

  /* ---------- Who sees what: same search, two clearances ---------- */
  var ROWS = T.rows;
  var WHO = {
    maya: { ids: ['m1', 'm2', 'm3', 'm4', 'm5', 'm6'], n: 36, idx: 0, av: 'MR', c: '#96690f', name: 'Maya Rossi', role: T.who.maya.role, why: T.who.maya.why, projects: 5 },
    priya: { ids: ['m1', 'm3', 'm4', 'm6', 'p1', 'p2'], n: 29, idx: 1, av: 'PN', c: '#5965c8', name: 'Priya Nair', role: T.who.priya.role, why: T.who.priya.why, projects: 4 }
  };
  var rowsEl = d.getElementById('rows'), wswN = d.getElementById('wsw-n'), who = 'maya', touched = false;
  function rowLi(id) {
    var r = ROWS[id], li = d.createElement('li');
    li.dataset.id = id;
    li.innerHTML = '<svg class="ic" aria-hidden="true"><use href="#i-file"/></svg><span class="tt">' + r[0] + '</span><span class="when">' + r[5] + '</span>' +
      '<span class="sn">' + r[1] + '</span><span class="mt">' + r[2] + ' · ' + T.page + ' · ' + r[3] +
      ' <span class="lv ' + (r[4] === 'r' ? 'lv-r' : '') + '"><svg aria-hidden="true"><use href="#i-shield"/></svg>' + (r[4] === 'r' ? T.restricted : T.internal) + '</span>' + (r[6] ? ' ' + T.unverified : '') + '</span>';
    return li;
  }
  WHO.maya.ids.forEach(function (id) { rowsEl.appendChild(rowLi(id)); });
  function tween(el, to) {
    var from = +el.textContent;
    if (RM || from === to) { el.textContent = to; return; }
    countTo(el, from, to, 750);
  }
  function setWho(w) {
    if (w === who) return; who = w;
    var W = WHO[w], anim = !RM && !!rowsEl.animate;
    $$('.people button').forEach(function (b) { var on = b.dataset.who === w; b.setAttribute('aria-checked', on); b.tabIndex = on ? 0 : -1; });
    tween(wswN, W.n);
    $$('[data-n]').forEach(function (el) { tween(el, +el.dataset.n.split(',')[W.idx]); });
    d.getElementById('wsw-why').textContent = W.why;
    d.getElementById('sb-count').textContent = W.projects;
    var lead = $('[data-only="maya"]'), shut = { height: '0px', paddingTop: '0px', paddingBottom: '0px', opacity: 0 }, open = { height: '29px', paddingTop: '6px', paddingBottom: '6px', opacity: 1 };
    if (anim) lead.animate(w === 'maya' ? [shut, open] : [open, shut], { duration: 520, easing: EASE_OUT, fill: 'forwards' });
    else lead.style.display = w === 'maya' ? '' : 'none';
    var me = d.getElementById('me-av'); me.textContent = W.av; me.style.setProperty('--c', W.c);
    d.getElementById('me-name').textContent = W.name; d.getElementById('me-role').textContent = W.role;

    var cur = $$('li:not(.leaving)', rowsEl), first = {}, tops = {};
    cur.forEach(function (li) { first[li.dataset.id] = li.getBoundingClientRect().top; tops[li.dataset.id] = li.offsetTop; });
    var leaving = cur.filter(function (li) { return W.ids.indexOf(li.dataset.id) < 0; });
    leaving.forEach(function (li) { li.classList.add('leaving'); li.style.top = tops[li.dataset.id] + 'px'; });
    var entering = [];
    W.ids.forEach(function (id) {
      var li = cur.filter(function (x) { return x.dataset.id === id && leaving.indexOf(x) < 0; })[0];
      if (!li) { li = rowLi(id); entering.push(li); }
      rowsEl.appendChild(li);
    });
    if (!anim) { leaving.forEach(function (li) { li.remove(); }); return; }
    leaving.forEach(function (li) {
      li.animate([{ opacity: 1, transform: 'none', filter: 'blur(0)' }, { opacity: 0, transform: 'translateX(-18px) scale(.985)', filter: 'blur(4px)' }],
        { duration: 420, easing: 'cubic-bezier(.4,0,1,1)', fill: 'forwards' }).onfinish = function () { li.remove(); };
    });
    W.ids.forEach(function (id) {
      var li = rowsEl.querySelector('li[data-id="' + id + '"]:not(.leaving)');
      li.style.position = 'relative'; li.style.zIndex = 1;
      if (entering.indexOf(li) >= 0) {
        li.animate([{ opacity: 0, transform: 'translateY(18px)', filter: 'blur(3px)' }, { opacity: 1, transform: 'none', filter: 'blur(0)' }], { duration: 760, delay: 420 + entering.indexOf(li) * 110, easing: EASE_OUT, fill: 'backwards' });
      } else {
        var dy = first[id] - li.getBoundingClientRect().top;
        if (dy) li.animate([{ transform: 'translateY(' + dy + 'px)' }, { transform: 'none' }], { duration: 820, delay: 140, easing: EASE_OUT, fill: 'backwards' });
      }
    });
  }
  var peopleBtns = $$('.people button');
  peopleBtns.forEach(function (b, i) {
    b.addEventListener('click', function () { touched = true; setWho(b.dataset.who); });
    b.addEventListener('keydown', function (e) {
      if (['ArrowDown', 'ArrowRight', 'ArrowUp', 'ArrowLeft'].indexOf(e.key) < 0) return;
      e.preventDefault(); touched = true;
      var nb = peopleBtns[(i + 1) % 2]; setWho(nb.dataset.who); nb.focus();
    });
  });
  if (!RM && 'IntersectionObserver' in window) {
    var wio = new IntersectionObserver(function (es) {
      if (es[0].isIntersecting) { wio.disconnect(); setTimeout(function () { if (!touched) setWho('priya'); }, 1500); }
    }, { threshold: .6 });
    wio.observe($('.search-app'));
  }

  /* ---------- Self-host: copy the commands ---------- */
  $$('[data-copy]').forEach(function (b) {
    if (!navigator.clipboard) return;
    var label = b.textContent, back;
    b.hidden = false;
    b.addEventListener('click', function () {
      // Without the comments: zsh, the shell of macOS, would run them as commands.
      var lines = d.getElementById(b.dataset.copy).textContent.split('\n').filter(function (l) { return l && l[0] !== '#'; });
      navigator.clipboard.writeText(lines.join('\n') + '\n').then(function () {
        b.textContent = b.dataset.done; clearTimeout(back);
        back = setTimeout(function () { b.textContent = label; }, 1800);
      });
    });
  });

  $$('[data-replay]').forEach(function (b) {
    b.addEventListener('click', function () {
      var k = b.dataset.replay;
      if (k === 'ask') runAsk(); else runMcp();
    });
  });

  /* ---------- start ---------- */
  function init() {
    measureAll(); placeThumb(); kick();
    startHero();
  }
  if (d.fonts && d.fonts.ready) Promise.race([d.fonts.ready, wait(900)]).then(init); else init();
  addEventListener('load', function () { measureAll(); kick(); });
})();
