// @ts-check
import { execFileSync } from 'node:child_process';
import { cpSync, createReadStream, existsSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'astro/config';
import sitemap from '@astrojs/sitemap';

const SCREENS = fileURLToPath(new URL('./assets/screens', import.meta.url));

// The documentation's screenshots live in assets/screens/ and are served at /assets/screens/.
// The day a page of the documentation last changed, for the sitemap. Other pages share their
// sources, so nothing is said of them.
/** @param {string} address */
function changed(address) {
  const [, slug] = new URL(address).pathname.match(/^\/docs\/(.*?)\/?$/) ?? [];
  if (slug === undefined) return undefined;
  const file = [`docs/${slug || 'index'}.md`, `docs/${slug}/index.md`].find((path) => existsSync(path));
  const day = file && execFileSync('git', ['log', '-1', '--format=%cI', '--', file], { encoding: 'utf8' }).trim();
  return day || undefined;
}

/** @type {import('astro').AstroIntegration} */
const screens = {
  name: 'syna-doc-screens',
  hooks: {
    'astro:server:setup': ({ server }) => {
      server.middlewares.use('/assets/screens', (req, res, next) => {
        const file = join(SCREENS, decodeURIComponent((req.url || '').split('?')[0]));
        if (!file.startsWith(SCREENS) || !existsSync(file) || !statSync(file).isFile()) return next();
        res.setHeader('content-type', 'image/png');
        createReadStream(file).pipe(res);
      });
    },
    'astro:build:done': ({ dir }) => {
      if (existsSync(SCREENS)) cpSync(SCREENS, join(fileURLToPath(dir), 'assets', 'screens'), { recursive: true });
    },
  },
};

export default defineConfig({
  site: 'https://usesyna.com',
  output: 'static',
  trailingSlash: 'always',
  build: { format: 'directory' },
  i18n: {
    defaultLocale: 'en',
    locales: ['en', 'it'],
    routing: { prefixDefaultLocale: false },
  },
  integrations: [
    sitemap({
      i18n: { defaultLocale: 'en', locales: { en: 'en', it: 'it' } },
      filter: (page) => !page.includes('/404'),
      serialize: (item) => ({ ...item, lastmod: changed(item.url) }),
    }),
    screens,
  ],
  devToolbar: { enabled: false },
});
