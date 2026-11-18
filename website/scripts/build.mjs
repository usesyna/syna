// Builds the site into dist/: the landing page, the documentation from docs/*.md,
// the configuration reference from the env examples, the search index and the assets.
import { cpSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { Marked } from 'marked';
import hljs from 'highlight.js/lib/core';
import bash from 'highlight.js/lib/languages/bash';
import ini from 'highlight.js/lib/languages/ini';
import json from 'highlight.js/lib/languages/json';
import python from 'highlight.js/lib/languages/python';
import yaml from 'highlight.js/lib/languages/yaml';
import { configurationReference } from './env.mjs';
import { agentToolsReference } from './tools.mjs';
import { docsPage, landingPage, notFoundPage } from '../src/templates.mjs';

export const SITE = join(dirname(fileURLToPath(import.meta.url)), '..');
export const REPO = join(SITE, '..');
const DIST = join(SITE, 'dist');
const DOCS = join(SITE, 'docs');

hljs.registerLanguage('bash', bash);
hljs.registerLanguage('ini', ini);
hljs.registerLanguage('json', json);
hljs.registerLanguage('python', python);
hljs.registerLanguage('yaml', yaml);
hljs.registerAliases(['sh', 'shell', 'console'], { languageName: 'bash' });
hljs.registerAliases(['toml', 'env', 'dotenv'], { languageName: 'ini' });

export function slugify(text) {
  return text
    .toLowerCase()
    .replace(/<[^>]+>/g, '')
    .replace(/&[a-z]+;/g, '')
    .replace(/[`'"()[\]{}.,:;!?/\\*+=<>|@#$%^&~]/g, '')
    .trim()
    .replace(/\s+/g, '-')
    .replace(/-+/g, '-');
}

const escapeHtml = (text) =>
  text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

const stripTags = (html) =>
  html
    .replace(/<[^>]+>/g, '')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&amp;/g, '&');

// --- Documentation sources -------------------------------------------------

function frontMatter(source, file) {
  const match = source.match(/^---\n([\s\S]*?)\n---\n/);
  if (!match) throw new Error(`${file}: missing front matter (title, description)`);
  const data = {};
  for (const line of match[1].split('\n')) {
    const at = line.indexOf(':');
    if (at > 0) data[line.slice(0, at).trim()] = line.slice(at + 1).trim();
  }
  if (!data.title) throw new Error(`${file}: front matter has no title`);
  return { data, body: source.slice(match[0].length) };
}

/** docs/a/b.md -> /docs/a/b/ ; docs/index.md -> /docs/ */
export function docUrl(slug) {
  return slug === 'index' ? '/docs/' : `/docs/${slug.replace(/\/index$/, '')}/`;
}

function loadNav() {
  const nav = JSON.parse(readFileSync(join(DOCS, 'nav.json'), 'utf8'));
  const order = nav.flatMap((section) => section.pages);
  const listed = new Set(order);
  const files = [];
  const walk = (dir) => {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const path = join(dir, entry.name);
      if (entry.isDirectory()) walk(path);
      else if (entry.name.endsWith('.md')) files.push(relative(DOCS, path).replace(/\.md$/, ''));
    }
  };
  walk(DOCS);
  for (const slug of files) {
    if (!listed.has(slug)) throw new Error(`docs/${slug}.md is not listed in docs/nav.json`);
  }
  for (const slug of order) {
    if (!files.includes(slug)) throw new Error(`docs/nav.json lists ${slug}, which has no file`);
  }
  return { nav, order };
}

// --- Markdown ----------------------------------------------------------------

function renderer(slug, headings) {
  const fromDir = dirname(join(DOCS, slug));
  return {
    heading({ tokens, depth }) {
      const html = this.parser.parseInline(tokens);
      const id = slugify(stripTags(html));
      if (depth === 2 || depth === 3) headings.push({ depth, id, text: stripTags(html) });
      if (depth === 1) return `<h1>${html}</h1>\n`;
      return `<h${depth} id="${id}"><a class="anchor" href="#${id}" aria-hidden="true" tabindex="-1">#</a>${html}</h${depth}>\n`;
    },
    code({ text, lang }) {
      const language = (lang || '').split(/\s/)[0];
      const known = language && hljs.getLanguage(language);
      const body = known ? hljs.highlight(text, { language }).value : escapeHtml(text);
      const label = language ? ` data-lang="${escapeHtml(language)}"` : '';
      return `<div class="code"${label}><pre><code>${body}</code></pre></div>\n`;
    },
    link({ href, title, tokens }) {
      const text = this.parser.parseInline(tokens);
      let target = href;
      const external = /^[a-z]+:/i.test(href);
      if (!external && !href.startsWith('#') && !href.startsWith('/')) {
        // A link to another Markdown file of docs/, rewritten to its URL.
        const [path, hash] = href.split('#');
        if (path.endsWith('.md')) {
          const linked = relative(DOCS, join(fromDir, path)).replace(/\.md$/, '');
          target = docUrl(linked) + (hash ? `#${hash}` : '');
        }
      }
      const attrs = external ? ' rel="noopener"' : '';
      const titleAttr = title ? ` title="${escapeHtml(title)}"` : '';
      return `<a href="${escapeHtml(target)}"${titleAttr}${attrs}>${text}</a>`;
    },
  };
}

function renderMarkdown(slug, markdown) {
  const headings = [];
  const marked = new Marked({ gfm: true });
  marked.use({ renderer: renderer(slug, headings) });
  let html = marked.parse(markdown);
  // Wide tables scroll inside their own box instead of the page.
  html = html.replace(/<table>/g, '<div class="table"><table>').replace(/<\/table>/g, '</table></div>');
  return { html, headings };
}

// --- Search index ------------------------------------------------------------

function indexEntries(title, url, html) {
  const entries = [];
  // Split the page at its h2 headings: one entry per section.
  const parts = html.split(/(?=<h2 id=")/);
  for (const part of parts) {
    const match = part.match(/^<h2 id="([^"]+)">(.*?)<\/h2>/s);
    const heading = match ? stripTags(match[2]).replace(/^#/, '').trim() : '';
    const text = stripTags(match ? part.slice(match[0].length) : part)
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, 1200);
    if (!heading && !text) continue;
    entries.push({ t: title, h: heading, u: match ? `${url}#${match[1]}` : url, x: text });
  }
  return entries;
}

// --- Build -------------------------------------------------------------------

function write(path, content) {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, content);
}

function copyFonts() {
  const fonts = join(DIST, 'assets', 'fonts');
  mkdirSync(fonts, { recursive: true });
  const packages = {
    'bricolage-grotesque': [
      'bricolage-grotesque-latin-opsz-normal.woff2',
      'bricolage-grotesque-latin-ext-opsz-normal.woff2',
    ],
    figtree: [
      'figtree-latin-wght-normal.woff2',
      'figtree-latin-ext-wght-normal.woff2',
      'figtree-latin-wght-italic.woff2',
    ],
  };
  for (const [name, files] of Object.entries(packages)) {
    const base = join(SITE, 'node_modules', '@fontsource-variable', name);
    for (const file of files) cpSync(join(base, 'files', file), join(fonts, file));
    cpSync(join(base, 'LICENSE'), join(fonts, `LICENSE-${name}.txt`));
  }
}

function buildStyles() {
  const styles = join(SITE, 'src', 'styles');
  const dark = readFileSync(join(styles, 'tokens-dark.css'), 'utf8').trim();
  // The dark values apply when chosen, or when the system asks for dark and no light choice was made.
  const tokens = readFileSync(join(styles, 'tokens.css'), 'utf8').replace(
    '/* @dark */',
    `:root[data-theme="dark"] {\n${dark}\n}\n@media (prefers-color-scheme: dark) {\n  :root:not([data-theme="light"]) {\n${dark}\n  }\n}`,
  );
  const parts = ['fonts.css', 'base.css', 'components.css', 'landing.css', 'docs.css', 'code.css'];
  const css = [tokens, ...parts.map((part) => readFileSync(join(styles, part), 'utf8'))].join('\n');
  write(join(DIST, 'assets', 'site.css'), css);
}

export function build() {
  rmSync(DIST, { recursive: true, force: true });
  mkdirSync(DIST, { recursive: true });

  const { nav, order } = loadNav();
  const pages = new Map();
  for (const slug of order) {
    const file = join(DOCS, `${slug}.md`);
    const { data, body } = frontMatter(readFileSync(file, 'utf8'), `docs/${slug}.md`);
    const markdown = body
      .replace('<!-- generated: configuration -->', () => configurationReference(REPO))
      .replace('<!-- generated: agent-tools -->', () => agentToolsReference(REPO));
    const { html, headings } = renderMarkdown(slug, markdown);
    pages.set(slug, { slug, url: docUrl(slug), title: data.title, nav: data.nav, description: data.description || '', html, headings });
  }

  const search = [];
  order.forEach((slug, index) => {
    const page = pages.get(slug);
    const previous = index > 0 ? pages.get(order[index - 1]) : null;
    const next = index < order.length - 1 ? pages.get(order[index + 1]) : null;
    const section = nav.find((group) => group.pages.includes(slug));
    const out = join(DIST, page.url, 'index.html');
    write(out, docsPage({ page, nav, pages, previous, next, section: section.title }));
    search.push(...indexEntries(page.title, page.url, page.html));
  });

  // Screenshots by file name, with the pixel size read from the PNG header.
  const screensDir = join(SITE, 'assets', 'screens');
  const screens = new Map();
  for (const file of existsSync(screensDir) ? readdirSync(screensDir) : []) {
    if (!file.endsWith('.png')) continue;
    const header = readFileSync(join(screensDir, file)).subarray(16, 24);
    screens.set(file, { width: header.readUInt32BE(0), height: header.readUInt32BE(4) });
  }
  write(join(DIST, 'index.html'), landingPage({ screens }));
  write(join(DIST, '404.html'), notFoundPage());
  write(join(DIST, 'search-index.json'), JSON.stringify(search));

  buildStyles();
  copyFonts();
  cpSync(join(SITE, 'src', 'site.js'), join(DIST, 'assets', 'site.js'));
  cpSync(join(SITE, 'src', 'favicon.svg'), join(DIST, 'favicon.svg'));
  for (const screen of screens.keys()) cpSync(join(screensDir, screen), join(DIST, 'assets', 'screens', screen));
  return { pages: pages.size, entries: search.length };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const started = Date.now();
  const result = build();
  console.log(`Built ${result.pages} documentation pages and the landing page in ${Date.now() - started} ms.`);
}
