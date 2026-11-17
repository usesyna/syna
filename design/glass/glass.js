/* Small behaviours shared by the reference pages: theme, transparency, top bar state, phone navigation. */
(function () {
  var root = document.documentElement;

  function save(key, value) { try { localStorage.setItem("syna-glass-" + key, value); } catch (e) {} }

  function sync() {
    var theme = root.dataset.theme === "dark" ? "dark" : "light";
    var glass = root.dataset.transparency === "reduced" ? "off" : "on";
    document.querySelectorAll("[data-set-theme]").forEach(function (b) { b.setAttribute("aria-pressed", String(b.dataset.setTheme === theme)); });
    document.querySelectorAll("[data-set-glass]").forEach(function (b) { b.setAttribute("aria-pressed", String(b.dataset.setGlass === glass)); });
  }

  function setTheme(theme) { root.dataset.theme = theme; save("theme", theme); sync(); }
  function setGlass(mode) {
    if (mode === "off") root.dataset.transparency = "reduced"; else delete root.dataset.transparency;
    save("glass", mode); sync();
  }

  document.addEventListener("click", function (event) {
    var el = event.target.closest("[data-set-theme], [data-set-glass], [data-action]");
    if (!el) return;
    if (el.dataset.setTheme) return setTheme(el.dataset.setTheme);
    if (el.dataset.setGlass) return setGlass(el.dataset.setGlass);
    var app = document.querySelector(".app");
    switch (el.dataset.action) {
      case "theme": setTheme(root.dataset.theme === "dark" ? "light" : "dark"); break;
      case "nav": if (app) app.classList.add("nav-open"); break;
      case "nav-close": if (app) app.classList.remove("nav-open"); break;
    }
  });

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") { var app = document.querySelector(".app"); if (app) app.classList.remove("nav-open"); }
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k" && !document.querySelector(".palette")) {
      event.preventDefault(); location.href = "palette.html";
    }
  });

  // The top bar gets its hairline only while content sits under it
  document.querySelectorAll(".sheet__scroll").forEach(function (scroller) {
    var host = scroller.parentElement;
    function update() { host.classList.toggle("is-scrolled", scroller.scrollTop > 2); }
    scroller.addEventListener("scroll", update, { passive: true });
    update();
  });

  var query = new URLSearchParams(location.search);
  if (query.has("nav")) { var shell = document.querySelector(".app"); if (shell) shell.classList.add("nav-open"); }
  if (query.has("scroll")) {
    var target = document.querySelector(".sheet__scroll");
    if (target) target.scrollTop = Number(query.get("scroll")) || 0;
  }
  sync();
})();
