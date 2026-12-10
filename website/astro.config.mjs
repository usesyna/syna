// @ts-check
import { cpSync, createReadStream, existsSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'astro/config';
import sitemap from '@astrojs/sitemap';

const SCREENS = fileURLToPath(new URL('./assets/screens', import.meta.url));

// The documentation's screenshots live in assets/screens/ and are served at /assets/screens/.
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
    }),
    screens,
  ],
  devToolbar: { enabled: false },
});
