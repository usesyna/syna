import { createHash } from 'node:crypto'
import { createReadStream, existsSync, readdirSync, readFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import type { Plugin } from 'vite'
import { defineConfig } from 'vitest/config'

// The fonts drawn on whiteboards, served from this origin rather than from a CDN:
// the whiteboard sets window.EXCALIDRAW_ASSET_PATH to /excalidraw-assets/.
const EXCALIDRAW_FONTS = fileURLToPath(
  new URL('./node_modules/@excalidraw/excalidraw/dist/prod/fonts', import.meta.url),
)
const FONTS_URL = '/excalidraw-assets/fonts'

function excalidrawFonts(): Plugin {
  return {
    name: 'syna-excalidraw-fonts',
    configureServer(server) {
      server.middlewares.use(FONTS_URL, (req, res, next) => {
        const file = path.join(EXCALIDRAW_FONTS, decodeURIComponent((req.url ?? '').split('?')[0]!))
        if (!file.startsWith(EXCALIDRAW_FONTS + path.sep) || !existsSync(file)) return next()
        res.setHeader('Content-Type', 'font/woff2')
        createReadStream(file).pipe(res)
      })
    },
    generateBundle() {
      for (const entry of readdirSync(EXCALIDRAW_FONTS, { recursive: true, withFileTypes: true })) {
        if (!entry.isFile()) continue
        const file = path.join(entry.parentPath, entry.name)
        this.emitFile({
          type: 'asset',
          fileName: `${FONTS_URL.slice(1)}/${path.relative(EXCALIDRAW_FONTS, file).split(path.sep).join('/')}`,
          source: readFileSync(file),
        })
      }
    },
  }
}

// PDF.js requests decoders, character maps and fallback fonts by their original names.
// Keep them on this origin and serve each only when a document needs it.
const PDF_ASSETS = fileURLToPath(new URL('./node_modules/pdfjs-dist', import.meta.url))
const PDF_ASSETS_URL = '/pdf-assets'
const PDF_ASSET_DIRS = ['cmaps', 'iccs', 'standard_fonts', 'wasm']

function pdfAssets(): Plugin {
  return {
    name: 'syna-pdf-assets',
    configureServer(server) {
      server.middlewares.use(PDF_ASSETS_URL, (req, res, next) => {
        const match = /^\/([\w-]+)\/([\w.-]+)(?:\?.*)?$/.exec(req.url ?? '')
        if (!match || !PDF_ASSET_DIRS.includes(match[1]!)) return next()
        const filename = match[2]!
        if (filename === '.' || filename === '..') return next()
        const file = path.join(PDF_ASSETS, match[1]!, filename)
        if (!existsSync(file)) return next()
        const type = filename.endsWith('.wasm')
          ? 'application/wasm'
          : filename.endsWith('.js')
            ? 'text/javascript'
            : 'application/octet-stream'
        res.setHeader('Content-Type', type)
        createReadStream(file).pipe(res)
      })
    },
    generateBundle() {
      for (const dir of PDF_ASSET_DIRS) {
        for (const entry of readdirSync(path.join(PDF_ASSETS, dir), { withFileTypes: true })) {
          if (!entry.isFile()) continue
          this.emitFile({
            type: 'asset',
            fileName: `${PDF_ASSETS_URL.slice(1)}/${dir}/${entry.name}`,
            source: readFileSync(path.join(PDF_ASSETS, dir, entry.name)),
          })
        }
      }
    },
  }
}

function publicSitePaths(target: string): Plugin {
  const guard: import('vite').Connect.NextHandleFunction = (req, res, next) => {
    if (!req.url?.startsWith('/s/') || !['GET', 'HEAD'].includes(req.method ?? '')) return next()
    const pathname = req.url.split('?')[0]
    res.setHeader('Cache-Control', 'no-store')
    void fetch(`${target}/api/v1/public/sites/check${pathname}`, {
      redirect: 'manual',
      headers: { 'Accept-Language': req.headers['accept-language'] ?? 'en' },
    })
      .then(async (response) => {
        if (response.ok) return next()
        const contentType = response.headers.get('content-type')
        if (contentType) res.setHeader('Content-Type', contentType)
        res.statusCode = response.status
        res.end(req.method === 'HEAD' ? undefined : await response.text())
      })
      .catch(next)
  }
  return {
    name: 'syna-public-site-paths',
    configureServer: (server) => {
      server.middlewares.use(guard)
    },
    configurePreviewServer: (server) => {
      server.middlewares.use(guard)
    },
  }
}

// The pages of the app, sign-in and the OAuth consent included, never show inside a frame, except
// the half beside, which is the app in a frame of its own. As in docker/Caddyfile; what is proxied to the API keeps its own headers.
function noFraming(): Plugin {
  const guard: import('vite').Connect.NextHandleFunction = (req, res, next) => {
    if (!/^\/(api|mcp|s|\.well-known)(\/|$)/.test(req.url ?? '')) {
      const beside = /^\/(w|messages|settings)(\/[^?]*)?\?(.*&)?beside=1(&|$)/.test(req.url ?? '')
      res.setHeader('Content-Security-Policy', `frame-ancestors '${beside ? 'self' : 'none'}'`)
    }
    next()
  }
  return {
    name: 'syna-no-framing',
    configureServer: (server) => {
      server.middlewares.use(guard)
    },
    configurePreviewServer: (server) => {
      server.middlewares.use(guard)
    },
  }
}

// The HTML response is shared across routes. Select the initial route in the
// browser so direct links can fetch its code while the entry is still downloading.
const workspaceRoute = '/w/[^/]+'
const startupRoutes = [
  [`${workspaceRoute}/inbox`, 'inbox/InboxPage.tsx'],
  [workspaceRoute, 'home/HomePage.tsx'],
  [`${workspaceRoute}/tasks`, 'tasks/TasksPage.tsx'],
  [`${workspaceRoute}/p/[^/]+/pages/[^/]+`, 'pages/page/PageRoute.tsx'],
  [`${workspaceRoute}/p/[^/]+/whiteboards/[^/]+`, 'whiteboards/board/WhiteboardRoute.tsx'],
  ['/s/[^/]+(?:/[^/]+)?', 'sites/SiteShell.tsx'],
  ['/messages(?:/[^/]+)?', 'conversations/global/MessagesPage.tsx'],
  [
    `${workspaceRoute}/c/(?!(?:unread|threads|scheduled|saved)$)[^/]+(?:/t/[^/]+)?`,
    'conversations/view/ConversationPage.tsx',
  ],
] as const

function startupPreloads(): Plugin {
  let base: string
  return {
    name: 'syna-startup-preloads',
    apply: 'build',
    configResolved(config) {
      base = config.base
    },
    transformIndexHtml: {
      order: 'post',
      handler(_html, { bundle }) {
        if (!bundle) return
        const routes = startupRoutes.map(([pattern, source]) => {
          const entry = Object.values(bundle).find(
            (chunk) =>
              chunk.type === 'chunk' && chunk.facadeModuleId?.endsWith(`/src/features/${source}`),
          )
          if (!entry || entry.type !== 'chunk') {
            throw new Error(`Missing startup route chunk for ${source}`)
          }
          return [`^${pattern}$`, base + entry.fileName]
        })
        return [
          {
            tag: 'script',
            injectTo: 'head',
            children: `(() => {
              const path = location.pathname.replace(/\\/+$/, '')
              const routes = ${JSON.stringify(routes)}
              const route = routes.find(([pattern]) => new RegExp(pattern, 'i').test(path))
              if (!route) return
              const module = document.createElement('link')
              module.rel = 'modulepreload'
              module.crossOrigin = 'anonymous'
              module.href = route[1]
              document.head.append(module)
              if (path.startsWith('/s/')) return
              const session = document.createElement('link')
              session.rel = 'preload'
              session.as = 'fetch'
              session.crossOrigin = 'use-credentials'
              session.href = '/api/v1/auth/me'
              document.head.append(session)
            })()`,
          },
        ]
      },
    },
  }
}

/*
 * The native app carries this frontend in its package: `vite build --mode app`. No server sends
 * headers for it, so the page itself says what it may do: run only the code of the package, and
 * talk only to servers in https. SYNA_APP_LOCAL=1 also lets a debug build reach this computer.
 */
function appPolicy(): Plugin {
  return {
    name: 'syna-app-policy',
    transformIndexHtml: {
      order: 'post',
      handler(html) {
        const inline = [...html.matchAll(/<script>([^]*?)<\/script>/g)].map(
          ([, code]) => `'sha256-${createHash('sha256').update(code!).digest('base64')}'`,
        )
        const local = process.env.SYNA_APP_LOCAL ? ' http://localhost:* ws://localhost:*' : ''
        const policy = [
          "default-src 'self'",
          `script-src 'self' 'wasm-unsafe-eval' ${inline.join(' ')}`,
          "worker-src 'self' blob:",
          "style-src 'self' 'unsafe-inline'",
          "img-src 'self' data: blob: https:",
          "media-src 'self' blob: https:",
          "font-src 'self' data:",
          `connect-src 'self' blob: data: https: wss:${local}`,
          "frame-src 'self' blob: https:",
          "object-src 'none'",
          "base-uri 'none'",
          "form-action 'none'",
        ].join('; ')
        return [
          {
            tag: 'meta',
            injectTo: 'head-prepend',
            attrs: { 'http-equiv': 'Content-Security-Policy', content: policy },
          },
        ]
      },
    },
  }
}

// The end-to-end suite points the proxy at its own API with SYNA_API_URL, and
// a second checkout can run on its own ports with SYNA_WEB_PORT.
const backend = process.env.SYNA_API_URL ?? 'http://localhost:8010'
const port = Number(process.env.SYNA_WEB_PORT ?? 5180)

export default defineConfig(({ mode }) => ({
  plugins: [
    react(),
    tailwindcss(),
    excalidrawFonts(),
    pdfAssets(),
    mode === 'app' ? appPolicy() : startupPreloads(),
    publicSitePaths(backend),
    noFraming(),
  ],
  build: {
    outDir: mode === 'app' ? 'dist-app' : 'dist',
    rolldownOptions: {
      output: {
        // These modules already load together on every entry to the app.
        codeSplitting: { groups: [{ name: 'startup', tags: ['$initial'] }] },
      },
    },
  },
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
      // The app goes through the stores, where nothing under the GPL may be.
      ...(mode === 'app'
        ? {
            '@blocknote/xl-multi-column': fileURLToPath(
              new URL('./src/features/pages/editor/appColumns.ts', import.meta.url),
            ),
          }
        : {}),
    },
  },
  server: {
    port,
    strictPort: true,
    // The API says which other origins may call it: only the native app.
    cors: false,
    proxy: {
      // ws: the realtime endpoint of pages is a WebSocket under /api.
      '/api': { target: backend, ws: true },
      '/mcp': backend,
      // How MCP clients find the OAuth endpoints of the MCP server.
      '/.well-known/oauth-': backend,
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    include: ['src/**/*.test.{ts,tsx}'],
    setupFiles: ['./src/test-setup.ts'],
  },
}))
