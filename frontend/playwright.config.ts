import { execFileSync } from 'node:child_process'
import { readdirSync } from 'node:fs'
import { defineConfig } from '@playwright/test'

// An isolated stack: its own database (syna_e2e), API and web server, on ports
// that never collide with the development ones (8010 and 5180). The environment
// can move all three, so that two checkouts run their suites at the same time.
const API_PORT = Number(process.env.SYNA_E2E_API_PORT ?? 8020)
const WEB_PORT = Number(process.env.SYNA_E2E_WEB_PORT ?? 5190)
const DATABASE = process.env.SYNA_E2E_DATABASE ?? 'syna_e2e'
// The fake identity provider of the single sign-on tests.
const OIDC_PORT = Number(process.env.SYNA_E2E_OIDC_PORT ?? API_PORT + 1000)
const WEB_URL = `http://localhost:${WEB_PORT}`
const CI = Boolean(process.env.CI)
// With SYNA_E2E_BUNDLE the app comes from the build in dist/ (`NODE_ENV=development
// vite build`, which keeps the development-only hooks the tests use), served by
// `vite preview` with the same proxy to the API: faster and lighter than the dev server.
const BUNDLE = Boolean(process.env.SYNA_E2E_BUNDLE)

// Every test worker starts on an empty instance (e2e/empty_database.py). Playwright starts
// a worker for every spec (a project each, below) and a new one after every failure, so no
// spec depends on the ones that ran before it, and the retry of a
// spec runs its `beforeAll` where the first attempt ran it, not among the workspaces, people
// and instance settings the failed attempt left behind. The config is loaded again in each
// worker; TEST_WORKER_INDEX is only set there.
if (process.env.TEST_WORKER_INDEX !== undefined) {
  execFileSync(
    'uv',
    ['run', '--directory', '../backend', 'python', '../frontend/e2e/empty_database.py'],
    { env: { ...process.env, SYNA_E2E_DATABASE: DATABASE } },
  )
}

const specs = readdirSync(new URL('./e2e', import.meta.url))
  .filter((name) => name.endsWith('.spec.ts'))
  .sort()

export default defineConfig({
  testDir: './e2e',
  // Projects never share a worker: each spec gets an empty instance of its own.
  projects: specs.map((name) => ({ name: name.replace('.spec.ts', ''), testMatch: `**/${name}` })),
  // The tests of a spec build on each other (setup first), and all share one database server.
  workers: 1,
  fullyParallel: false,
  forbidOnly: CI,
  // In CI a test that passes on a retry is reported as flaky (e2e/summary.ts), not hidden;
  // only tests that fail every attempt count towards stopping early.
  retries: CI ? 2 : 0,
  maxFailures: CI ? 5 : 0,
  // The runners take about twice the time of a laptop.
  timeout: CI ? 60_000 : 30_000,
  expect: { timeout: 10_000 },
  // The JSON report feeds .github/e2e-test-durations.json (.github/scripts/test_shards.py).
  reporter: CI
    ? [
        ['list'],
        [
          'json',
          { outputFile: process.env.PLAYWRIGHT_JSON_OUTPUT_NAME ?? 'test-results/report.json' },
        ],
        ['./e2e/summary.ts'],
      ]
    : [['list']],
  use: {
    baseURL: WEB_URL,
    // The installed Google Chrome: no browser download.
    channel: 'chrome',
    locale: 'en-US',
    colorScheme: 'light',
    trace: CI ? 'on-first-retry' : 'retain-on-failure',
    video: CI ? 'on-first-retry' : 'off',
  },
  webServer: [
    {
      // Sync the backend dependencies first: the backend changes often under this suite.
      command: 'uv sync && uv run --directory ../backend python ../frontend/e2e/stack.py',
      url: `http://localhost:${API_PORT}/api/v1/health`,
      env: {
        SYNA_E2E_API_PORT: String(API_PORT),
        SYNA_E2E_WEB_URL: WEB_URL,
        SYNA_E2E_DATABASE: DATABASE,
      },
      reuseExistingServer: false,
      timeout: 120_000,
      stdout: 'ignore',
      stderr: 'pipe',
    },
    {
      // Two stacks side by side serve the same project, which Vite refuses by default.
      command: `pnpm exec vite ${BUNDLE ? 'preview ' : ''}--port ${WEB_PORT} --strictPort --bypass-lock`,
      url: WEB_URL,
      env: { SYNA_API_URL: `http://localhost:${API_PORT}` },
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: 'node --experimental-strip-types e2e/oidc-provider.ts',
      url: `http://127.0.0.1:${OIDC_PORT}/.well-known/openid-configuration`,
      env: { SYNA_E2E_OIDC_PORT: String(OIDC_PORT) },
      reuseExistingServer: false,
      timeout: 30_000,
    },
  ],
})
