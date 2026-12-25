import { execFileSync } from 'node:child_process'
import { expect } from '@playwright/test'
import type {
  APIRequestContext,
  Browser,
  BrowserContext,
  Locator,
  Page,
  TestInfo,
} from '@playwright/test'
import { totp } from './totp'

// Must match e2e/stack.py.
export const SETUP_TOKEN = 'e2e-setup-token'
export const ada = { name: 'Ada Lovelace', email: 'ada@example.com', password: 'analytical-engine' }

export interface Person {
  name: string
  email: string
  password: string
}

const apiPort = Number(process.env.SYNA_E2E_API_PORT ?? 8020)
/** Where e2e/oidc-provider.ts listens. */
export const OIDC_URL = `http://127.0.0.1:${process.env.SYNA_E2E_OIDC_PORT ?? apiPort + 1000}`

/**
 * Collects what the app itself reports in the browser console (errors, warnings, uncaught
 * exceptions) so that a flow can assert nothing unexpected was logged. The browser's own
 * "Failed to load resource" lines are left out: a refused sign in or an anonymous visitor
 * asking who they are produce them on purpose, and the tests assert the statuses.
 */
export function watchConsole(target: Page): string[] {
  const problems: string[] = []
  target.on('console', (message) => {
    if (message.type() !== 'error' && message.type() !== 'warning') return
    if (message.text().startsWith('Failed to load resource')) return
    // Newer browsers say this of a library that still listens to unload: nothing breaks.
    if (message.text().includes('Permissions policy violation: unload')) return
    problems.push(`${message.type()}: ${message.text()}`)
  })
  target.on('pageerror', (error) => problems.push(`pageerror: ${error.message}`))
  return problems
}

/** Signs the instance admin in through the API, setting the instance up when this spec runs alone. */
export async function signInAdmin(request: APIRequestContext) {
  const setup = await request.post('/api/v1/auth/setup', {
    data: { setup_token: SETUP_TOKEN, name: ada.name, email: ada.email, password: ada.password },
  })
  if (!setup.ok()) {
    const login = await request.post('/api/v1/auth/login', {
      data: { email: ada.email, password: ada.password },
    })
    expect(login.ok()).toBe(true)
  }
}

/**
 * What sets apart the names an attempt of a serial spec creates. A retry starts on an empty
 * database (playwright.config.ts), but each run of `--repeat-each` runs the whole story again
 * in the same worker, among the workspace and people of the run before. Empty on the first.
 */
export function attemptSuffix(testInfo: TestInfo): string {
  const { repeatEachIndex, retry } = testInfo
  return repeatEachIndex || retry ? `-${repeatEachIndex}-${retry}` : ''
}

/** A company workspace owned by whoever `request` is signed in as. */
export async function createWorkspace(
  request: APIRequestContext,
  name: string,
  slug: string,
): Promise<{ id: string; slug: string }> {
  const response = await request.post('/api/v1/workspaces', { data: { name, slug } })
  expect(response.ok()).toBe(true)
  return response.json()
}

/** Invites a person and accepts the invitation from a browser of their own. */
export async function addMember(
  admin: APIRequestContext,
  browser: Browser,
  workspaceId: string,
  person: Person,
  role: 'admin' | 'editor' | 'viewer' = 'editor',
) {
  const created = await admin.post(`/api/v1/workspaces/${workspaceId}/invites`, {
    data: { email: person.email, role, clearance_rank: 10, projects: [] },
  })
  expect(created.ok()).toBe(true)
  const { token } = (await created.json()) as { token: string }
  const context = await browser.newContext()
  const accepted = await context.request.post(`/api/v1/auth/invites/${token}/accept`, {
    data: { name: person.name, password: person.password },
  })
  expect(accepted.ok()).toBe(true)
  // Accepting opens a session; leave none behind, so a person starts with the sessions they open.
  await context.request.post('/api/v1/auth/logout')
  await context.close()
}

/** A browser context signed in as `person` through the API. */
export async function signedIn(browser: Browser, person: Person): Promise<BrowserContext> {
  const context = await browser.newContext()
  const login = await context.request.post('/api/v1/auth/login', {
    data: { email: person.email, password: person.password },
  })
  expect(login.ok()).toBe(true)
  return context
}

/** Turns two-step verification on through the API, as the signed-in person. */
export async function enrolThroughApi(request: APIRequestContext, password: string) {
  const started = await request.post('/api/v1/auth/two-step/setup', { data: { password } })
  expect(started.ok()).toBe(true)
  const { secret } = (await started.json()) as { secret: string }
  const enabled = await request.post('/api/v1/auth/two-step/enable', {
    data: { code: totp(secret) },
  })
  expect(enabled.ok()).toBe(true)
  const { recovery_codes: recoveryCodes } = (await enabled.json()) as { recovery_codes: string[] }
  return { secret, recoveryCodes }
}

/** Runs a Python helper of this folder against the database of the suite. */
export function backend(script: string, ...args: string[]): string {
  return execFileSync(
    'uv',
    ['run', '--directory', '../backend', 'python', `../frontend/e2e/${script}`, ...args],
    {
      env: { ...process.env, SYNA_E2E_DATABASE: process.env.SYNA_E2E_DATABASE ?? 'syna_e2e' },
      encoding: 'utf8',
    },
  )
}

/** Fills the sign-in form. */
export async function fillSignIn(page: Page, person: { email: string; password: string }) {
  await page.getByRole('textbox', { name: 'Email' }).fill(person.email)
  await page.getByLabel('Password', { exact: true }).fill(person.password)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
}

export async function signOut(page: Page) {
  // Settings has its index in place of the sidebar, and the account menu with it.
  if (new URL(page.url()).pathname.startsWith('/settings')) await page.goto('/')
  await page.getByRole('button', { name: /^Account menu:/ }).click()
  await page.getByRole('menuitem', { name: 'Sign out' }).click()
  await expect(page).toHaveURL(/\/login$/)
}

/** The code field of the second step: six digits typed or pasted into one input. */
export function codeField(scope: Page | Locator) {
  return scope.getByRole('textbox', { name: 'Verification code' })
}

/** An authenticator code newer than any used so far for this secret. */
export const nextCode = (secret: string) => totp(secret, 1)

/**
 * Turns two-step verification on through the screens, from the enrolment dialog (opened, or
 * opened here from the Security page) to the end of the recovery codes. Returns what it showed.
 */
export async function enrolThroughScreens(page: Page, password: string) {
  const first = page.getByRole('dialog', { name: 'Turn on the code from your phone' })
  if (!(await first.isVisible())) {
    const line = await openLine(page, 'you.twoStep')
    await line.getByRole('button', { name: 'Turn on the code' }).click()
  }
  await first.getByLabel('Your password').fill(password)
  await first.getByRole('button', { name: 'Continue' }).click()
  await expect(page.getByRole('img', { name: 'Code to scan' })).toBeVisible()
  const secret = ((await page.getByLabel('Key to type by hand').textContent()) ?? '').replace(
    /\s/g,
    '',
  )
  await page.getByRole('button', { name: 'Continue' }).click()
  await codeField(page).pressSequentially(totp(secret))
  const codes = page.getByRole('dialog', { name: 'Your backup codes' })
  await expect(codes).toBeVisible()
  const recoveryCodes = (await codes.getByRole('listitem').allTextContents()).map(
    (text) => /[a-z2-7]{4}(?:-[a-z2-7]{4}){3}/.exec(text)![0],
  )
  await codes.getByRole('checkbox', { name: 'I saved them' }).click()
  await codes.getByRole('button', { name: /^(Done|Continue to where I was)$/ }).click()
  return { secret, recoveryCodes }
}

/** A line of the settings, by its id: the words on it may change. */
export const settingLine = (page: Page, id: string) => page.locator(`[data-line="${id}"]`)

/** Opens a line of the settings on the page in view, unless it is open already. */
export async function openLine(page: Page, id: string) {
  const line = settingLine(page, id)
  const row = line.locator('button[aria-expanded]').first()
  if ((await row.getAttribute('aria-expanded')) === 'false') await row.click()
  await expect(row).toHaveAttribute('aria-expanded', 'true')
  return line
}

/** Opens the line of one account of the server, among the ones the page may keep folded away. */
export async function openAccount(page: Page, name: string) {
  await page.getByRole('searchbox', { name: 'Search a name or an email' }).fill(name)
  const account = page.locator('[data-line^="account:"]').filter({ hasText: name })
  await expect(account).toHaveCount(1)
  return openLine(page, (await account.getAttribute('data-line'))!)
}
