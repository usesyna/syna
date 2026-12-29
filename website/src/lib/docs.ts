// Loads the documentation from docs/*.md: front matter, the order of docs/nav.json, the Markdown
// rendered with heading anchors, highlighted code, rewritten links between files, and the two
// generated references (configuration from the env examples, agent tools from the backend).
import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join, relative } from 'node:path';
import { Marked, type Tokens } from 'marked';
import hljs from 'highlight.js/lib/core';
import bash from 'highlight.js/lib/languages/bash';
import ini from 'highlight.js/lib/languages/ini';
import json from 'highlight.js/lib/languages/json';
import python from 'highlight.js/lib/languages/python';
import yaml from 'highlight.js/lib/languages/yaml';
import { configurationReference } from '../../scripts/env.mjs';
import { agentToolsReference } from '../../scripts/tools.mjs';

// The build runs from website/ (pnpm --dir website build).
export const SITE = process.cwd();
export const REPO = join(SITE, '..');
const DOCS = join(SITE, 'docs');

hljs.registerLanguage('bash', bash);
hljs.registerLanguage('ini', ini);
hljs.registerLanguage('json', json);
hljs.registerLanguage('python', python);
hljs.registerLanguage('yaml', yaml);
hljs.registerAliases(['sh', 'shell', 'console'], { languageName: 'bash' });
hljs.registerAliases(['toml', 'env', 'dotenv'], { languageName: 'ini' });

export interface Heading { depth: number; id: string; text: string }
export interface DocPage {
  slug: string;
  url: string;
  title: string;
  nav?: string;
  description: string;
  section: string;
  /** The source, for the plain text copy of the documentation. */
  markdown: string;
  html: string;
  headings: Heading[];
}
export interface NavSection { title: string; pages: string[] }

export function slugify(text: string): string {
  return text
    .toLowerCase()
    .replace(/<[^>]+>/g, '')
    .replace(/&[a-z]+;/g, '')
    .replace(/[`'"()[\]{}.,:;!?/\\*+=<>|@#$%^&~]/g, '')
    .trim()
    .replace(/\s+/g, '-')
    .replace(/-+/g, '-');
}

const escapeHtml = (text: string) =>
  text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

const stripTags = (html: string) =>
  html
    .replace(/<[^>]+>/g, '')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&amp;/g, '&');

function frontMatter(source: string, file: string) {
  const match = source.match(/^---\n([\s\S]*?)\n---\n/);
  if (!match) throw new Error(`${file}: missing front matter (title, description)`);
  const data: Record<string, string> = {};
  for (const line of match[1].split('\n')) {
    const at = line.indexOf(':');
    if (at > 0) data[line.slice(0, at).trim()] = line.slice(at + 1).trim();
  }
  if (!data.title) throw new Error(`${file}: front matter has no title`);
  return { data, body: source.slice(match[0].length) };
}

/** docs/a/b.md -> /docs/a/b/ ; docs/index.md -> /docs/ ; docs/a/index.md -> /docs/a/ */
export function docUrl(slug: string): string {
  return slug === 'index' ? '/docs/' : `/docs/${slug.replace(/\/index$/, '')}/`;
}

function loadNav(): { nav: NavSection[]; order: string[] } {
  const nav: NavSection[] = JSON.parse(readFileSync(join(DOCS, 'nav.json'), 'utf8'));
  const order = nav.flatMap((section) => section.pages);
  const listed = new Set(order);
  const files: string[] = [];
  const walk = (dir: string) => {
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

function renderMarkdown(slug: string, markdown: string) {
  const headings: Heading[] = [];
  const fromDir = dirname(join(DOCS, slug));
  const marked = new Marked({ gfm: true });
  marked.use({
    renderer: {
      heading(this: { parser: { parseInline(t: Tokens.Generic[]): string } }, { tokens, depth }: Tokens.Heading) {
        const html = this.parser.parseInline(tokens);
        const id = slugify(stripTags(html));
        if (depth === 2 || depth === 3) headings.push({ depth, id, text: stripTags(html) });
        if (depth === 1) return `<h1>${html}</h1>\n`;
        return `<h${depth} id="${id}"><a class="anchor" href="#${id}" aria-hidden="true" tabindex="-1" data-pagefind-ignore>#</a>${html}</h${depth}>\n`;
      },
      code({ text, lang }: Tokens.Code) {
        const language = (lang || '').split(/\s/)[0];
        const known = language && hljs.getLanguage(language);
        const body = known ? hljs.highlight(text, { language }).value : escapeHtml(text);
        const label = language ? ` data-lang="${escapeHtml(language)}"` : '';
        return `<div class="code"${label}><pre><code>${body}</code></pre></div>\n`;
      },
      link(this: { parser: { parseInline(t: Tokens.Generic[]): string } }, { href, title, tokens }: Tokens.Link) {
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
      image({ href, title, text }: Tokens.Image) {
        // Screenshots are taken at 2x; they load lazily and keep their aspect ratio.
        const titleAttr = title ? ` title="${escapeHtml(title)}"` : '';
        let size = '';
        const screen = href.match(/^\/assets\/screens\/([a-z0-9-]+\.png)$/);
        if (screen) {
          const header = readFileSync(join(SITE, 'assets', 'screens', screen[1])).subarray(16, 24);
          size = ` width="${Math.round(header.readUInt32BE(0) / 2)}" height="${Math.round(header.readUInt32BE(4) / 2)}"`;
        }
        return `<img src="${escapeHtml(href)}" alt="${escapeHtml(text)}"${titleAttr}${size} loading="lazy" decoding="async">`;
      },
    },
  });
  let html = marked.parse(markdown, { async: false }) as string;
  // Wide tables scroll inside their own box instead of the page.
  html = html.replace(/<table>/g, '<div class="table"><table>').replace(/<\/table>/g, '</table></div>');
  return { html, headings };
}

let cache: { nav: NavSection[]; order: string[]; pages: Map<string, DocPage> } | null = null;

/** Every documentation page, in the order of nav.json. Read again on every call in dev, so edits show on reload. */
export function loadDocs() {
  if (cache && !import.meta.env.DEV) return cache;
  const { nav, order } = loadNav();
  const pages = new Map<string, DocPage>();
  for (const slug of order) {
    const { data, body } = frontMatter(readFileSync(join(DOCS, `${slug}.md`), 'utf8'), `docs/${slug}.md`);
    const markdown = body
      .replace('<!-- generated: configuration -->', () => configurationReference(REPO))
      .replace('<!-- generated: agent-tools -->', () => agentToolsReference(REPO));
    const { html, headings } = renderMarkdown(slug, markdown);
    const section = nav.find((group) => group.pages.includes(slug))!.title;
    pages.set(slug, { slug, url: docUrl(slug), title: data.title, nav: data.nav, description: data.description || '', section, markdown, html, headings });
  }
  cache = { nav, order, pages };
  return cache;
}
