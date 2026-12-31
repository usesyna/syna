// Loads the visit recorder only after a yes. A browser that asks not to be tracked is a no.
(function () {
  'use strict';
  var KEY = 'syna-site-recording', SIX_MONTHS = 182 * 864e5;
  var box = document.getElementById('ask-recording');
  if (!box) return;
  var loaded = false;

  function saved() {
    try {
      var a = JSON.parse(localStorage.getItem(KEY));
      return a && Date.now() - a.at < SIX_MONTHS ? a.answer : null;
    } catch (e) { return null; }
  }
  function record() {
    if (loaded || location.hostname !== box.dataset.host) return;
    loaded = true;
    var s = document.createElement('script');
    s.src = box.dataset.src;
    s.dataset.websiteId = box.dataset.website;
    document.body.appendChild(s);
  }
  function show() { box.hidden = false; }

  box.addEventListener('click', function (e) {
    var b = e.target.closest('[data-answer]');
    if (!b) return;
    var answer = b.dataset.answer;
    try { localStorage.setItem(KEY, JSON.stringify({ answer: answer, at: Date.now() })); } catch (e2) { /* asked again next time */ }
    box.hidden = true;
    if (answer === 'yes') record();
    // The recorder cannot be stopped once it runs: a new page starts without it.
    else if (loaded) location.reload();
  });
  document.addEventListener('click', function (e) {
    if (e.target.closest('[data-ask-recording]')) { show(); box.querySelector('button').focus(); }
  });

  var answer = saved();
  if (answer === 'yes') record();
  else if (!answer && !navigator.globalPrivacyControl && navigator.doNotTrack !== '1') addEventListener('scroll', show, { once: true, passive: true });
})();
