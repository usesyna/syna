// Page templates: the shared frame, the documentation layout and the landing page.
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const SRC = dirname(fileURLToPath(import.meta.url));

// Icons drawn for the product (design/glass), on a 24 px grid with a 1.6 stroke.
const ICONS = {
  search: '<circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.2-4.2"/>',
  copy: '<rect x="8.5" y="8.5" width="11" height="11" rx="2.5"/><path d="M15.5 8.5V6a1.5 1.5 0 0 0-1.5-1.5H6A1.5 1.5 0 0 0 4.5 6v8A1.5 1.5 0 0 0 6 15.5h2.5"/>',
  check: '<path d="m5.5 12.5 4 4 9-9"/>',
  sun: '<circle cx="12" cy="12" r="3.8"/><path d="M12 3v2.2M12 18.8V21M3 12h2.2M18.8 12H21M5.6 5.6l1.6 1.6M16.8 16.8l1.6 1.6M5.6 18.4l1.6-1.6M16.8 7.2l1.6-1.6"/>',
  moon: '<path d="M19.5 14.2A8 8 0 0 1 9.8 4.5a8 8 0 1 0 9.7 9.7Z"/>',
  menu: '<path d="M4.5 7h15M4.5 12h15M4.5 17h15"/>',
  'chev-r': '<path d="m10 7 5 5-5 5"/>',
  'chev-l': '<path d="m14 7-5 5 5 5"/>',
  page: '<path d="M6.5 3.5h7l4.5 4.5v11a1.5 1.5 0 0 1-1.5 1.5h-10A1.5 1.5 0 0 1 5 19V5a1.5 1.5 0 0 1 1.5-1.5Z"/><path d="M13.5 3.5V8H18M8.5 12.5h7M8.5 16h5"/>',
  github: '<circle cx="6.5" cy="6" r="2.3"/><circle cx="6.5" cy="18" r="2.3"/><circle cx="17.5" cy="18" r="2.3"/><path d="M6.5 8.3v7.4M17.5 15.7V10a3 3 0 0 0-3-3h-4"/><path d="m12.5 4.5-2.5 2.5 2.5 2.5"/>',
  jira: '<path d="M12 3.5 20.5 12 12 20.5 3.5 12Z"/><path d="M12 8.5 15.5 12 12 15.5 8.5 12Z"/>',
  webhook: '<path d="M9.5 7.5a3 3 0 1 1 4.2 2.7L16.5 15"/><path d="M5.6 16.6a3 3 0 1 0 4.4 2.4h6"/><path d="M18.5 19.2a3 3 0 1 0-1.5-5.6l-3-5"/>',
  slack: '<path d="M9.5 4 8 20M16 4l-1.5 16M4.5 9h15.5M4 15h15.5"/>',
  drive: '<path d="M9 4h6l6 10.5-3 5H6l-3-5Z"/><path d="m9 4 6 10.5M3 14.5h18M15 4 9 14.5"/>',
  mail: '<rect x="3.5" y="5.5" width="17" height="13" rx="2.5"/><path d="m4.5 7.5 7.5 6 7.5-6"/>',
  lock: '<rect x="5" y="10.5" width="14" height="9.5" rx="2.5"/><path d="M8 10.5V8a4 4 0 0 1 8 0v2.5"/>',
  'check-circle': '<circle cx="12" cy="12" r="8.5"/><path d="m8.5 12.3 2.4 2.4 4.6-5"/>',
  alert: '<path d="M12 4.5 21 19.5H3Z"/><path d="M12 10.5v4M12 17v.2"/>',
  ask: '<path d="M20 11.5a7.5 7.5 0 0 1-11 6.6L4.5 19.5l1.4-4.2A7.5 7.5 0 1 1 20 11.5Z"/>',
  db: '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><path d="M3.5 9.5h17M3.5 14.5h17M9.5 9.5v10"/>',
  memory: '<circle cx="6" cy="7" r="2.3"/><circle cx="18" cy="6" r="2.3"/><circle cx="12" cy="13" r="2.6"/><circle cx="8" cy="19.5" r="2"/><path d="m7.6 8.7 2.6 2.6M16.3 7.6l-2.6 3.4M10.8 15.3l-1.7 2.5"/>',
  plug: '<path d="M9 3.5v4M15 3.5v4M6.5 7.5h11V11a5.5 5.5 0 0 1-11 0zM12 16.5v4"/>',
  code: '<path d="m9 8-4.5 4L9 16M15 8l4.5 4-4.5 4"/>',
  link: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3A4 4 0 0 0 13 5.3l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3A4 4 0 0 0 11 18.7l1-1"/>',
  'lvl-0': '<path d="M12 3.5 19 6v5.5c0 4.3-3 7.6-7 9-4-1.4-7-4.7-7-9V6Z"/>',
  'lvl-1': '<path d="M12 3.5 19 6v5.5c0 4.3-3 7.6-7 9-4-1.4-7-4.7-7-9V6Z"/><path class="solid" d="M6.4 15.5h11.2c-1.2 2.3-3.2 4-5.6 5-2.4-1-4.4-2.7-5.6-5Z"/>',
  'lvl-2': '<path d="M12 3.5 19 6v5.5c0 4.3-3 7.6-7 9-4-1.4-7-4.7-7-9V6Z"/><path class="solid" d="M5 11.5h14c0 4.3-3 7.6-7 9-4-1.4-7-4.7-7-9Z"/>',
  'lvl-3': '<path class="solid" d="M12 3.5 19 6v5.5c0 4.3-3 7.6-7 9-4-1.4-7-4.7-7-9V6Z"/>',
};

const sprite = () =>
  `<svg class="sprite" aria-hidden="true" focusable="false">${Object.entries(ICONS)
    .map(([id, body]) => `<symbol id="i-${id}" viewBox="0 0 24 24">${body}</symbol>`)
    .join('')}</svg>`;

export const icon = (name, extra = '') =>
  `<svg class="icon${extra ? ` ${extra}` : ''}" aria-hidden="true" focusable="false"><use href="#i-${name}"/></svg>`;

export const mark = () =>
  `<svg class="mark" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path class="mark__link" d="M5.5 6.5 12 12l7-5M12 12l-1.8 7.5"/><circle class="mark__node" cx="5" cy="6" r="2.6"/><circle class="mark__node" cx="19.5" cy="6.5" r="2.6"/><circle class="mark__node mark__node--pine" cx="10" cy="20" r="2.6"/><circle class="mark__core" cx="12" cy="12" r="3.8"/></svg>`;

const escape = (text) => text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

// Applies the saved theme before the first paint; without a saved choice the system decides.
const THEME_SCRIPT = `<script>(function(){var r=document.documentElement,q=new URLSearchParams(location.search).get("theme"),t=null;try{t=localStorage.getItem("syna-site-theme")}catch(e){}t=q||t;if(t==="dark"||t==="light")r.dataset.theme=t;r.classList.add("js")})();</script>`;

function frame({ title, description, body, bodyClass = '', current = '' }) {
  const link = (href, label, key) =>
    `<a href="${href}"${current === key ? ' aria-current="page"' : ''}>${label}</a>`;
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${escape(title)}</title>
<meta name="description" content="${escape(description)}">
<meta name="color-scheme" content="light dark">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="preload" href="/assets/fonts/figtree-latin-wght-normal.woff2" as="font" type="font/woff2" crossorigin>
<link rel="preload" href="/assets/fonts/bricolage-grotesque-latin-opsz-normal.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="/assets/site.css">
${THEME_SCRIPT}
</head>
<body class="${bodyClass}">
${sprite()}
<a class="skip" href="#main">Skip to content</a>
<header class="bar">
  <div class="bar__inner">
    <a class="brand" href="/" aria-label="Syna, home"><span class="mark-tile">${mark()}</span><span class="brand__name">Syna</span></a>
    <nav class="bar__nav" aria-label="Site">
      ${link('/docs/', 'Documentation', 'docs')}
      ${link('/docs/quick-start/', 'Quick start', 'quick-start')}
      ${link('/docs/operate/install/', 'Install', 'install')}
      ${link('/docs/develop/agent-server/', 'Agent server', 'agents')}
    </nav>
    <button class="theme-toggle btn btn--quiet btn--icon" type="button" data-theme-toggle hidden aria-label="Switch theme">${icon('moon', 'theme-toggle__moon')}${icon('sun', 'theme-toggle__sun')}</button>
  </div>
</header>
${body}
<footer class="foot">
  <div class="foot__inner">
    <div class="foot__brand"><span class="mark-tile">${mark()}</span><p>Syna is in early development. Its licence will be announced with the first public release.</p></div>
    <nav class="foot__nav" aria-label="Footer">
      <a href="/docs/quick-start/">Quick start</a>
      <a href="/docs/concepts/trust-rules/">Trust rules</a>
      <a href="/docs/operate/install/">Install</a>
      <a href="/docs/reference/configuration/">Configuration</a>
      <a href="/docs/editions/">Licence and editions</a>
    </nav>
    <p class="foot__fonts">Set in Bricolage Grotesque and Figtree, served from this site under the SIL Open Font License 1.1: <a href="/assets/fonts/LICENSE-bricolage-grotesque.txt">Bricolage Grotesque licence</a>, <a href="/assets/fonts/LICENSE-figtree.txt">Figtree licence</a>.</p>
  </div>
</footer>
<script src="/assets/site.js" defer></script>
</body>
</html>
`;
}

function sidebar(nav, pages, current) {
  const sections = nav
    .map((section) => {
      const items = section.pages
        .map((slug) => {
          const page = pages.get(slug);
          const here = slug === current ? ' aria-current="page"' : '';
          return `<li><a href="${page.url}"${here}>${escape(page.nav || page.title)}</a></li>`;
        })
        .join('');
      // Each section folds; the one holding the current page starts open.
      const open = section.pages.includes(current) ? ' open' : '';
      return `<li class="nav__section"><details${open}><summary>${escape(section.title)}</summary><ul>${items}</ul></details></li>`;
    })
    .join('');
  return `<ul class="nav">${sections}</ul>`;
}

function onThisPage(headings) {
  const list = headings.length > 24 ? headings.filter((h) => h.depth === 2) : headings;
  if (list.length < 2) return '';
  const items = list
    .map((h) => `<li class="toc__${h.depth}"><a href="#${h.id}">${escape(h.text)}</a></li>`)
    .join('');
  return `<nav class="toc" aria-label="On this page"><h2>On this page</h2><ul>${items}</ul></nav>`;
}

export function docsPage({ page, nav, pages, previous, next, section }) {
  const pager = [
    previous
      ? `<a class="pager__prev" href="${previous.url}" rel="prev"><span>Previous</span>${escape(previous.title)}</a>`
      : '<span></span>',
    next ? `<a class="pager__next" href="${next.url}" rel="next"><span>Next</span>${escape(next.title)}</a>` : '<span></span>',
  ].join('');
  const search = `<div class="search" data-search hidden>
      <label class="sr-only" for="search-input">Search the documentation</label>
      <div class="search__field">${icon('search')}<input id="search-input" type="search" placeholder="Search the documentation" autocomplete="off" spellcheck="false" aria-controls="search-results" aria-expanded="false"><kbd class="kbd">/</kbd></div>
      <ul class="search__results glass" id="search-results" role="listbox" hidden></ul>
    </div>`;
  const body = `<div class="docs">
  <aside class="docs__side">
    ${search}
    <nav class="docs__nav glass glass--chrome" aria-label="Documentation">${sidebar(nav, pages, page.slug)}</nav>
    <details class="docs__menu glass glass--chrome">
      <summary>${icon('menu')}<span>Contents</span><span class="docs__menu-current">${escape(page.title)}</span></summary>
      <nav aria-label="Documentation, compact">${sidebar(nav, pages, page.slug)}</nav>
    </details>
  </aside>
  <main id="main" class="docs__main">
    <article class="doc paper">
      <p class="doc__section">${escape(section)}</p>
      <h1>${escape(page.title)}</h1>
      ${page.description ? `<p class="doc__lead">${escape(page.description)}</p>` : ''}
      ${page.html}
      <nav class="pager" aria-label="Previous and next">${pager}</nav>
    </article>
  </main>
  <aside class="docs__toc">${onThisPage(page.headings)}</aside>
</div>`;
  return frame({
    title: page.slug === 'index' ? 'Syna documentation' : `${page.title} · Syna documentation`,
    description: page.description || page.title,
    body,
    bodyClass: 'is-docs',
    current: page.slug === 'quick-start' ? 'quick-start' : page.slug === 'operate/install' ? 'install' : page.slug === 'develop/agent-server' ? 'agents' : 'docs',
  });
}

/**
 * A slot for a real screenshot: {{screen:name "alt"}} vignette {{/screen}}. The HTML vignette is
 * shown until website/assets/screens/<name>.png exists, then the screenshot replaces it.
 */
function screen(screens, name, alt, vignette, first) {
  const size = screens.get(`${name}.png`);
  if (!size) return vignette;
  // Screenshots are taken at 2x: the CSS size is half the PNG's, which reserves the space.
  const dimensions = `width="${Math.round(size.width / 2)}" height="${Math.round(size.height / 2)}"`;
  // The first screenshot is the hero's, in view on arrival: load it at once.
  const loading = first ? 'fetchpriority="high"' : 'loading="lazy"';
  return `<img class="screen" src="/assets/screens/${name}.png" alt="${escape(alt)}" ${dimensions} ${loading} decoding="async">`;
}

export function landingPage({ screens }) {
  let body = readFileSync(join(SRC, 'landing.html'), 'utf8');
  let slot = 0;
  body = body
    .replace(/\{\{screen:([a-z0-9-]+) "([^"]*)"\}\}([\s\S]*?)\{\{\/screen\}\}/g, (_, name, alt, inner) =>
      screen(screens, name, alt, inner, slot++ === 0),
    )
    .replace(/\{\{icon:([a-z0-9-]+)(?: ([a-z0-9 _-]+))?\}\}/g, (_, name, extra) => icon(name, extra || ''))
    .replace(/\{\{mark\}\}/g, mark());
  return frame({
    title: 'Syna, a self-hosted second brain for your company',
    description:
      'Pages, databases and memory imported from your tools, with answers that cite their sources, permissions that hold everywhere, on your own server.',
    body,
    bodyClass: 'is-landing',
  });
}

export function notFoundPage() {
  return frame({
    title: 'Page not found · Syna',
    description: 'This address has no page.',
    bodyClass: 'is-docs',
    body: `<main id="main" class="missing"><div class="paper missing__sheet"><h1>This address has no page</h1><p>It may have moved when the documentation was reorganised.</p><p><a class="btn btn--primary" href="/docs/">Open the documentation</a></p></div></main>`,
  });
}
