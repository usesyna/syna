import { spawn } from 'node:child_process'
import type { ChildProcess } from 'node:child_process'
import { expect, test } from '@playwright/test'
import type { APIRequestContext, BrowserContext, Page } from '@playwright/test'
import {
  addMember,
  ada,
  createWorkspace,
  fillSignIn,
  openLine,
  settingLine,
  signInAdmin,
  watchConsole,
} from './support'

// A person adds another Syna server to theirs and works on it from the same window. The other
// server is a second stack, with a database and an address of its own: 127.0.0.1 next to
// localhost, so that the browser keeps the two sign-ins apart.
test.describe.configure({ mode: 'serial' })

const API_PORT = Number(process.env.SYNA_E2E_API_PORT ?? 8020) + 2000
const WEB_PORT = Number(process.env.SYNA_E2E_WEB_PORT ?? 5190) + 2000
const HOST = `127.0.0.1:${WEB_PORT}`
const OTHER = `http://${HOST}`
const DATABASE = `${process.env.SYNA_E2E_DATABASE ?? 'syna_e2e'}_other`

const grace = { name: 'Grace Hopper', email: 'grace@example.com', password: 'nanoseconds-matter' }

let processes: ChildProcess[] = []
let there: APIRequestContext
let row: string
let context: BrowserContext
let page: Page
let problems: string[]

async function made(response: Promise<{ ok(): boolean; json(): Promise<unknown> }>) {
  const answer = await response
  expect(answer.ok()).toBe(true)
  return (await answer.json()) as { id: string }
}

test.beforeAll(async ({ browser, playwright }) => {
  test.setTimeout(180_000)
  processes = [
    spawn('uv', ['run', '--directory', '../backend', 'python', '../frontend/e2e/stack.py'], {
      env: {
        ...process.env,
        SYNA_E2E_API_PORT: String(API_PORT),
        SYNA_E2E_WEB_URL: OTHER,
        SYNA_E2E_DATABASE: DATABASE,
      },
      stdio: 'ignore',
    }),
    spawn(
      'node_modules/.bin/vite',
      [
        // Vite lets a project have one server unless told otherwise.
        ...(process.env.SYNA_E2E_BUNDLE ? ['preview'] : []),
        '--bypass-lock',
        ...['--host', '127.0.0.1', '--port', String(WEB_PORT), '--strictPort'],
      ],
      { env: { ...process.env, SYNA_API_URL: `http://localhost:${API_PORT}` }, stdio: 'ignore' },
    ),
  ]
  there = await playwright.request.newContext({ baseURL: OTHER })
  await expect
    .poll(
      () =>
        there.get('/api/v1/health').then(
          (r) => r.ok(),
          () => false,
        ),
      { timeout: 150_000 },
    )
    .toBe(true)

  // On the other server: a page, a database and a mention for Grace, who has an account there.
  await signInAdmin(there)
  const community = await createWorkspace(there, 'Community', 'community')
  const invited = await there.post(`/api/v1/workspaces/${community.id}/invites`, {
    data: { email: grace.email, role: 'editor', clearance_rank: 10 },
  })
  const { token } = (await invited.json()) as { token: string }
  const guest = await playwright.request.newContext({ baseURL: OTHER })
  const accepted = await guest.post(`/api/v1/auth/invites/${token}/accept`, {
    data: { name: grace.name, password: grace.password },
  })
  expect(accepted.ok()).toBe(true)
  const me = ((await (await guest.get('/api/v1/auth/me')).json()) as { user: { id: string } }).user
  await guest.dispose()
  const projects = (await (
    await there.get(`/api/v1/workspaces/${community.id}/projects`)
  ).json()) as { id: string; is_default: boolean }[]
  const project = projects.find((item) => item.is_default)!.id
  const gardens = await made(
    there.post(`/api/v1/projects/${project}/pages`, { data: { title: 'Gardens' } }),
  )
  await made(
    there.put(`/api/v1/pages/${gardens.id}/content`, {
      data: { base_version: 0, text: 'Tomatoes grow along the south wall.' },
    }),
  )
  await made(
    there.post('/api/v1/comment-threads', {
      data: {
        target_type: 'page',
        target_id: gardens.id,
        body: [{ type: 'userMention', attrs: { userId: me.id } }],
      },
    }),
  )
  const plots = await made(
    there.post(`/api/v1/projects/${project}/databases`, { data: { title: 'Plots' } }),
  )
  await made(
    there.post(`/api/v1/databases/${plots.id}/properties`, {
      data: { name: 'State', type: 'status' },
    }),
  )
  const plot = await made(
    there.post(`/api/v1/databases/${plots.id}/rows`, { data: { title: 'Plot 1' } }),
  )
  row = plot.id

  // Here: Ada runs the server, and Grace has an account too.
  const admin = await playwright.request.newContext({ baseURL: test.info().project.use.baseURL })
  await signInAdmin(admin)
  const lab = await createWorkspace(admin, 'Home Lab', 'home-lab')
  await addMember(admin, browser, lab.id, grace)
  await admin.dispose()

  context = await browser.newContext()
  page = await context.newPage()
  problems = watchConsole(page)
})

test.afterAll(async () => {
  await context?.close()
  await there?.dispose()
  for (const child of processes) child.kill('SIGTERM')
  expect(problems).toEqual([])
})

test('both servers have it off until their admins turn it on', async () => {
  await page.goto('/login')
  await fillSignIn(page, ada)
  await expect(page).not.toHaveURL(/\/login/)
  await page.goto('/settings/server/links')
  const linking = await openLine(page, 'server.linking')
  await expect(linking.getByRole('radio', { name: 'No one' })).toBeChecked()
  await linking.getByRole('radio', { name: 'Everyone, to any server' }).click()
  await expect(settingLine(page, 'server.linking')).toContainText('Everyone, to any server')
  await expect(settingLine(page, 'server.acceptLinks').getByRole('switch')).not.toBeChecked()
  await page.context().clearCookies()
})

test('a person links the other server after signing in and agreeing there', async () => {
  await page.goto('/login')
  await fillSignIn(page, grace)
  await expect(page).not.toHaveURL(/\/login/)
  await page.goto('/settings/you/servers')
  const add = await openLine(page, 'you.addServer')
  await add.getByLabel('Address of the other server').fill(OTHER)
  await add.getByRole('button', { name: 'Continue there' }).click()
  await expect(add.getByText('does not accept links', { exact: false })).toBeVisible()

  const accepting = await there.patch('/api/v1/instance/settings', { data: { accept_links: true } })
  expect(accepting.ok()).toBe(true)
  await add.getByRole('button', { name: 'Continue there' }).click()
  await expect(page).toHaveURL(new RegExp(`^${OTHER}/login`))
  await fillSignIn(page, grace)
  await expect(page.getByRole('heading', { name: /^Let Syna at localhost/ })).toBeVisible()
  await expect(page.getByRole('switch')).toHaveCount(0)
  await page.getByRole('radio', { name: 'Read and write' }).click()
  await page.getByRole('button', { name: 'Allow' }).click()

  await expect(page).toHaveURL(/localhost:\d+\/settings\/you\/servers$/)
  await expect(page.getByText(`${HOST} is linked`).first()).toBeVisible()
})

test('the other server is in the switcher, with what waits there', async () => {
  await page.goto('/')
  await expect(
    page.getByRole('img', { name: 'Unread notifications on another server' }),
  ).toBeVisible()
  await page.getByRole('button', { name: /^Switch workspace/ }).click()
  await expect(page.getByRole('menu')).toContainText('Other servers')
  await page.getByRole('menuitem', { name: new RegExp(HOST) }).click()
  await expect(page).toHaveURL(/\/servers\/[\w-]+$/)
  await expect(page.getByText(`${HOST}, as ${grace.email}`)).toBeVisible()
  await expect(page.getByText('Community')).toBeVisible()
})

test('a page is read here, a row is changed there', async () => {
  const community = page.locator('section').filter({ hasText: 'Community' })
  await community.getByRole('link', { name: 'General' }).click()
  await page.getByRole('main').getByRole('link', { name: 'Gardens' }).click()
  await expect(page.getByText('Tomatoes grow along the south wall.')).toBeVisible()
  await expect(page.getByRole('link', { name: `Open on ${HOST}` })).toHaveAttribute(
    'href',
    new RegExp(`^${OTHER}/w/community/p/`),
  )

  await page.goBack()
  await page.getByRole('main').getByRole('link', { name: 'Plots' }).click()
  await page.getByRole('button', { name: 'Plot 1' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText(`What you save here is written on ${HOST}.`)
  await dialog.getByRole('textbox', { name: 'Name' }).fill('Plot 1, beans')
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText(`Saved on ${HOST}`).first()).toBeVisible()
  const stored = await there.get(`/api/v1/pages/${row}`)
  expect(await stored.text()).toContain('Plot 1, beans')
  await expect(page.getByRole('button', { name: 'Plot 1, beans' })).toBeVisible()
})

test('search and notifications stay on their server', async () => {
  await page.getByRole('main').getByRole('link', { name: 'Search', exact: true }).click()
  await page.getByRole('searchbox', { name: `Search on ${HOST}` }).fill('tomatoes')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('main').getByRole('link', { name: /Gardens/ })).toBeVisible()
  await page
    .getByRole('link', { name: /^Notifications/ })
    .last()
    .click()
  await expect(page.getByRole('main').getByRole('listitem')).toHaveCount(1)
  await expect(page.getByRole('main').getByRole('listitem')).toContainText('Unread')
})

test('a server that stops answering leaves the rest working', async () => {
  processes[1]?.kill('SIGTERM')
  await expect
    .poll(() =>
      there.get('/').then(
        () => true,
        () => false,
      ),
    )
    .toBe(false)
  await page.reload()
  await expect(page.getByText(`${HOST} does not answer`).first()).toBeVisible()
  await page.goto('/')
  await expect(page.getByText('Home Lab').first()).toBeVisible()
})

test('removing the server takes it away', async () => {
  await page.goto('/settings/you/servers')
  const list = page.locator('[data-line^="server:"]')
  await list.locator('button[aria-expanded]').click()
  await list.getByRole('button', { name: 'Remove', exact: true }).click()
  await page
    .getByRole('alertdialog')
    .or(page.getByRole('dialog'))
    .getByRole('button', { name: 'Remove' })
    .click()
  await expect(page.getByText(`${HOST} removed`).first()).toBeVisible()
  await expect(settingLine(page, 'you.servers')).toContainText('None yet')
})
