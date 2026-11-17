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

// The end-to-end suite points the proxy at its own API with SYNA_API_URL, and
// a second checkout can run on its own ports with SYNA_WEB_PORT.
const backend = process.env.SYNA_API_URL ?? 'http://localhost:8010'
const port = Number(process.env.SYNA_WEB_PORT ?? 5180)

export default defineConfig({
  plugins: [react(), tailwindcss(), excalidrawFonts()],
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
  server: {
    port,
    strictPort: true,
    proxy: {
      // ws: the realtime endpoint of pages is a WebSocket under /api.
      '/api': { target: backend, ws: true },
      '/mcp': backend,
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    include: ['src/**/*.test.{ts,tsx}'],
    setupFiles: ['./src/test-setup.ts'],
  },
})
