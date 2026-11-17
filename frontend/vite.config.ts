import { fileURLToPath } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// The end-to-end suite points the proxy at its own API with SYNA_API_URL, and
// a second checkout can run on its own ports with SYNA_WEB_PORT.
const backend = process.env.SYNA_API_URL ?? 'http://localhost:8010'
const port = Number(process.env.SYNA_WEB_PORT ?? 5180)

export default defineConfig({
  plugins: [react(), tailwindcss()],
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
