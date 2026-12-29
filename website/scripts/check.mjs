// Checks the built site: internal links and anchors resolve, images and assets exist,
// nothing is loaded from another host, and every setting name and agent tool the pages mention exists.
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { envNames } from './env.mjs';
import { agentToolNames, agentToolsReference } from './tools.mjs';

const SITE = join(dirname(fileURLToPath(import.meta.url)), '..');
const REPO = join(SITE, '..');
const DIST = join(SITE, 'dist');

// Settings read by the code but absent from the env examples. Each must still appear in the code.
const CODE_ONLY = {
  SYNA_CONNECTOR_CACHE_DIR: ['connectors/git/src/syna_connector_git/git.py', 'docker/backend.Dockerfile'],
  SYNA_E2E_BUNDLE: ['frontend/playwright.config.ts'],
};
const SETTING = /\b(SYNA_[A-Z0-9_]*[A-Z0-9]|POSTGRES_[A-Z]+|OPENAI_API_KEY|ANTHROPIC_API_KEY)\b/g;

// The only outside resource a page may load: the Cloudflare Web Analytics beacon, when its token is set.
const ALLOWED_HOSTS = ['https://static.cloudflareinsights.com/', 'https://stats.claudetorino.dev/'];
// The site's own copy, checked like the docs for setting and tool names.
const COPY = join(SITE, 'src', 'i18n');

const problems = [];
const problem = (file, message) => problems.push(`${relative(SITE, file)}: ${message}`);

function files(dir, extension) {
  const out = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) out.push(...files(path, extension));
    else if (path.endsWith(extension)) out.push(path);
  }
  return out;
}

function target(path) {
  const file = join(DIST, decodeURIComponent(path));
  if (existsSync(file) && statSync(file).isDirectory()) return join(file, 'index.html');
  return file;
}

if (!existsSync(DIST) || !files(DIST, '.html').length) {
  console.error('dist/ has no pages: run the build first.');
  process.exit(1);
}

const ids = new Map();
const idsOf = (file) => {
  if (!ids.has(file)) ids.set(file, new Set([...readFileSync(file, 'utf8').matchAll(/\sid="([^"]+)"/g)].map((m) => m[1])));
  return ids.get(file);
};

const external = /^(?:[a-z][a-z0-9+.-]*:)?\/\//i;

for (const file of files(DIST, '.html')) {
  const html = readFileSync(file, 'utf8');
  const pagePath = '/' + relative(DIST, file).replace(/index\.html$/, '');

  // Resources the browser loads by itself: they must be local.
  const resources = [
    ...[...html.matchAll(/<(?:img|script|source|iframe|audio|video|embed)\b[^>]*\ssrc="([^"]*)"/g)].map((m) => m[1]),
    // Canonical and alternate links name addresses; they are not loaded.
    ...[...html.matchAll(/<link\b[^>]*\shref="([^"]*)"/g)].filter((m) => !/\srel="(?:canonical|alternate)"/.test(m[0])).map((m) => m[1]),
    ...[...html.matchAll(/url\(\s*['"]?([^'")]+)/g)].map((m) => m[1]),
  ];
  for (const url of resources) {
    if (url.startsWith('data:') || ALLOWED_HOSTS.some((host) => url.startsWith(host))) continue;
    if (external.test(url)) problem(file, `loads a resource from another host: ${url}`);
    else if (!existsSync(target(url.split(/[?#]/)[0]))) problem(file, `missing file: ${url}`);
  }
  if (/<img\b(?![^>]*\salt=)/.test(html)) problem(file, 'an image has no alt text');

  // Links: pages and anchors must exist. Links to other sites are not requests and are allowed.
  for (const [, href] of html.matchAll(/<a\b[^>]*\shref="([^"]*)"/g)) {
    if (external.test(href) || /^(mailto|tel):/.test(href)) continue;
    const [path, hash] = href.split('#');
    const resolved = path ? target(path.startsWith('/') ? path : join(pagePath, path)) : file;
    if (!existsSync(resolved)) {
      problem(file, `broken link: ${href}`);
      continue;
    }
    if (hash && resolved.endsWith('.html') && !idsOf(resolved).has(decodeURIComponent(hash))) {
      problem(file, `missing anchor: ${href}`);
    }
  }
}

// Stylesheets and scripts must not reach another host either.
for (const file of [...files(DIST, '.css'), ...files(DIST, '.js')]) {
  const text = readFileSync(file, 'utf8');
  for (const [, url] of text.matchAll(/url\(\s*['"]?([^'")]+)/g)) {
    if (url.startsWith('%23')) continue;
    if (!url.startsWith('data:') && external.test(url)) problem(file, `loads a resource from another host: ${url}`);
    else if (!url.startsWith('data:') && !url.startsWith('#') && !existsSync(target(url))) problem(file, `missing file: ${url}`);
  }
  if (/@import\b/.test(text)) problem(file, 'uses @import');
  if (/fetch\(\s*['"]https?:/.test(text)) problem(file, 'fetches from another host');
}

// Setting names in the sources of the pages.
const known = envNames(REPO);
for (const [name, paths] of Object.entries(CODE_ONLY)) {
  if (!paths.some((path) => readFileSync(join(REPO, path), 'utf8').includes(name))) {
    problems.push(`scripts/check.mjs: ${name} is listed as read by the code, but ${paths.join(', ')} no longer mention it`);
  }
}
for (const file of [...files(join(SITE, 'docs'), '.md'), ...files(COPY, '.ts')]) {
  const text = readFileSync(file, 'utf8');
  for (const [name] of text.matchAll(SETTING)) {
    if (!known.has(name) && !(name in CODE_ONLY)) problem(file, `mentions ${name}, which is in neither env example`);
  }
}

// Agent tools named in the pages, in code spans: a name shaped like a tool must be one.
// Connector pages are left out (their write-back actions have names of the same shape),
// and so are the fields below, which are arguments, not tools.
// `create_projects` and `create_agents` are permissions.
const tools = new Set([...agentToolNames(REPO), 'read_only', 'create_projects', 'create_agents']);
const TOOL = /`((?:list|get|read|search|create|update|delete|add|trash|restore|duplicate|query|calculate|import|post|edit|react|pin|save|mark|schedule|cancel|archive|join|leave|open|rename|move|find|recent)_[a-z_]+)`/g;
for (const file of [...files(join(SITE, 'docs'), '.md'), ...files(COPY, '.ts')]) {
  if (file.includes('/docs/connectors/')) continue;
  const text = readFileSync(file, 'utf8').replace(/<\/?code>/g, '`');
  for (const [, name] of text.matchAll(TOOL)) {
    if (!tools.has(name)) problem(file, `mentions the agent tool ${name}, which the agent server does not have`);
  }
}

// The feedback tool is not offered to strict read-only credentials, and the reference must say so.
const feedbackRow = agentToolsReference(REPO)
  .split('\n')
  .find((line) => line.startsWith('| `give_feedback` |'));
if (!feedbackRow?.includes('except read-only Claude Code tokens')) {
  problem(join(SITE, 'scripts', 'tools.mjs'), 'the give_feedback row must say it is withheld from read-only Claude Code tokens');
}

if (problems.length) {
  console.error(problems.join('\n'));
  console.error(`\n${problems.length} problem(s).`);
  process.exit(1);
}
console.log(`Checked ${files(DIST, '.html').length} pages: links, anchors, images, local assets, setting names and agent tools are fine.`);
