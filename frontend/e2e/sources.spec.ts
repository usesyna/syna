import { createHmac } from 'node:crypto'
import { execFileSync } from 'node:child_process'
import { expect, test } from '@playwright/test'
import type { APIRequestContext, BrowserContext, Page } from '@playwright/test'

// Must match e2e/stack.py.
const SETUP_TOKEN = 'e2e-setup-token'
const ada = { name: 'Ada Lovelace', email: 'ada@example.com', password: 'analytical-engine' }
const WORKSPACE = 'source-lab'
const SECRET = 'a-long-random-secret-0123'

// One story, told in order, in a workspace of its own.
test.describe.configure({ mode: 'serial' })

let context: BrowserContext
let page: Page
let workspaceId: string
let projectId: string
let userId: string
let seeded: { github: string; jira: string }

async function signIn(request: APIRequestContext) {
  const setup = await request.post('/api/v1/auth/setup', {
    data: { setup_token: SETUP_TOKEN, name: ada.name, email: ada.email, password: ada.password },
  })
  if (!setup.ok()) {
    const login = await request.post('/api/v1/auth/login', {
      data: { email: ada.email, password: ada.password },
    })
    expect(login.ok()).toBe(true)
  }
  userId = (await (await request.get('/api/v1/auth/me')).json()).user.id
}

test.beforeAll(async ({ browser }) => {
  context = await browser.newContext()
  page = await context.newPage()
  await signIn(context.request)
  const workspace = await (
    await context.request.post('/api/v1/workspaces', {
      data: { name: 'Source Lab', slug: WORKSPACE },
    })
  ).json()
  workspaceId = workspace.id
  const projects = await (
    await context.request.get(`/api/v1/workspaces/${workspaceId}/projects`)
  ).json()
  projectId = projects.find((project: { is_default: boolean }) => project.is_default).id
})

test.afterAll(async () => {
  await context?.close()
})

test('with no source, the page explains them and offers the catalogue', async () => {
  await page.goto(`/w/${WORKSPACE}/sources`)
  await expect(
    page.getByRole('heading', { name: 'Bring in what your team already writes' }),
  ).toBeVisible()
  await expect(page.getByRole('link', { name: /GitHub/ })).toBeVisible()

  const search = page.getByRole('searchbox', { name: 'Search sources' })
  await page.keyboard.press('/')
  await expect(search).toBeFocused()
  await search.fill('json')
  await expect(page.getByRole('link', { name: /Jira/ })).toHaveCount(0)
  await search.press('Enter')
  await expect(page).toHaveURL(/\/sources\/new\/webhook$/)
})

test('the guided setup checks, previews the audience and starts the source', async () => {
  await expect(
    page.getByRole('heading', { name: 'Name it and decide where it goes' }),
  ).toBeVisible()
  await page.getByRole('textbox', { name: 'Name' }).fill('Deploys')
  await page.getByRole('button', { name: 'Continue' }).click()

  // The guidance sits next to the form.
  await expect(page.getByRole('heading', { name: 'Where do I find this?' })).toBeVisible()
  // A required secret left empty is caught before anything is sent.
  await page.getByRole('button', { name: 'Save and check' }).click()
  await expect(page.getByText('Fill this in to go on.')).toBeVisible()

  // A secret the connector refuses: the check says why, and the input stays.
  await page.getByLabel(/^Secret/).fill('short')
  await page.getByRole('button', { name: 'Save and check' }).click()
  await expect(page.getByText('The settings need a fix.')).toBeVisible()
  await expect(page).toHaveURL(/\?draft=/)

  await page.getByLabel(/^Secret/).fill(SECRET)
  await page.getByRole('button', { name: /check/ }).click()
  await expect(page.getByText('It works.')).toBeVisible()
  await page.getByRole('button', { name: 'Continue' }).click()

  await expect(page.getByRole('heading', { name: 'Review and start' })).toBeVisible()
  await expect(
    page.getByText('1 person will be able to read what this source imports.'),
  ).toBeVisible()
  await expect(page.getByText('Nothing is imported until something is sent')).toBeVisible()
  await page.getByRole('button', { name: 'Start importing' }).click()

  await expect(page.getByRole('heading', { name: 'Deploys is connected' })).toBeVisible()
  await expect(page.getByText('Waiting for the first request…')).toBeVisible()
  const url = await page.getByRole('textbox', { name: 'Address to send to' }).inputValue()

  // A signed request arrives: the helper says so on its own.
  const body = JSON.stringify({ title: 'Deploy 481 finished', body: 'Version 2.4.1 is live.' })
  const signature = createHmac('sha256', SECRET).update(body).digest('hex')
  const sent = await page.request.post(new URL(url).pathname, {
    data: body,
    headers: { 'Content-Type': 'application/json', 'X-Syna-Signature': signature },
  })
  expect(sent.status()).toBe(202)
  await expect(page.getByText('Last request received')).toBeVisible()
})

test('a setup left halfway is waiting when you come back', async () => {
  await page.goto(`/w/${WORKSPACE}/sources/new/github`)
  await page.getByRole('textbox', { name: 'Name' }).fill('Platform')
  await page.getByRole('button', { name: 'Continue' }).click()
  await expect(page.getByText('settings of “Platform”')).toBeVisible()

  await page.goto(`/w/${WORKSPACE}/sources`)
  await page.goto(`/w/${WORKSPACE}/sources/new/github`)
  await expect(page.getByText('settings of “Platform”')).toBeVisible()

  // A draft saved on the server is listed, with the way back into its setup.
  await context.request.post(`/api/v1/workspaces/${workspaceId}/connections`, {
    data: { connector: 'linear', name: 'Product issues', scope: 'shared' },
  })
  await page.goto(`/w/${WORKSPACE}/sources`)
  const row = page.getByRole('listitem').filter({ hasText: 'Product issues' })
  await expect(row.getByText('Setup not finished')).toBeVisible()
  await row.getByRole('button', { name: 'Continue setup' }).click()
  await expect(page.getByRole('heading', { name: 'Connect it' })).toBeVisible()
})

test('sources in trouble come first, with the problem and its fix', async () => {
  const output = execFileSync(
    'uv',
    [
      'run',
      '--directory',
      '../backend',
      'python',
      '../frontend/e2e/seed_connections.py',
      workspaceId,
      projectId,
      userId,
    ],
    {
      env: { ...process.env, SYNA_E2E_DATABASE: process.env.SYNA_E2E_DATABASE ?? 'syna_e2e' },
      encoding: 'utf8',
    },
  )
  seeded = JSON.parse(output.trim().split('\n').at(-1)!)

  await page.goto(`/w/${WORKSPACE}/sources`)
  const shared = page.getByRole('region', { name: 'Shared' })
  await expect(shared.getByRole('listitem').first()).toContainText('Support desk')
  await expect(shared.getByText('Sign-in refused.')).toBeVisible()
  await expect(shared.getByRole('button', { name: 'Retry' })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Yours' })).toContainText('My Linear issues')
  // The numbers of one workspace show once the sidebar holds only that one.
  await page
    .getByRole('button', { name: /^Only / })
    .first()
    .click()
  await expect(
    page.getByRole('region', { name: 'Overview of the workspace sources' }),
  ).toContainText('Need attention')
})

test('a source shows its imports, pauses with undo and asks about lifted restrictions', async () => {
  await page.goto(`/w/${WORKSPACE}/sources/${seeded.github}`)
  await expect(page.getByRole('heading', { name: 'Platform repositories' })).toBeVisible()
  await expect(page.getByText('Up to date.')).toBeVisible()
  await expect(page.getByText('First import')).toBeVisible()
  await page.getByText(/couldn't be stored/).click()
  await expect(page.getByText('acme/platform#311')).toBeVisible()

  // Pause from the keyboard, then take it back.
  await page.keyboard.press('p')
  await expect(
    page.getByText('Paused: nothing is imported until someone resumes it.'),
  ).toBeVisible()
  await page.getByRole('button', { name: 'Undo' }).click()
  await expect(page.getByText('Up to date.')).toBeVisible()

  await page.getByRole('tab', { name: /To review/ }).click()
  const item = page
    .getByRole('tabpanel')
    .getByRole('listitem')
    .filter({ hasText: 'Rotate the deploy keys' })
  await item.getByRole('button', { name: 'Lower to Internal' }).click()
  await expect(page.getByText('“Rotate the deploy keys” lowered', { exact: true })).toBeVisible()
  await expect(item).toHaveCount(0)
})

test('changing the level previews who gains access before saving', async () => {
  await page.getByRole('tab', { name: 'Settings' }).click()
  await page
    .getByRole('combobox', { name: 'Confidentiality level' })
    .selectOption({ label: 'Public' })
  await page.getByRole('button', { name: 'Review and save' }).click()
  const dialog = page.getByRole('dialog', { name: 'Change who can read new imports?' })
  await expect(dialog.getByText(/will be able to read what this source imports/)).toBeVisible()
  await dialog.getByRole('button', { name: 'Save the new destination' }).click()
  await expect(page.getByText('Changes saved', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Save changes' })).toBeDisabled()
})

test('a stopped source can be fixed from its page', async () => {
  await page.goto(`/w/${WORKSPACE}/sources/${seeded.jira}`)
  await expect(page.getByText('Sign-in refused.')).toBeVisible()
  await page.getByRole('button', { name: 'Open the settings' }).click()
  await expect(page.getByRole('heading', { name: 'Credentials' })).toBeVisible()
})

test('a rule shows what it would take, then where what came next went', async () => {
  const sources = await (
    await context.request.get(`/api/v1/workspaces/${workspaceId}/connections`)
  ).json()
  const deploys = sources.find((source: { name: string }) => source.name === 'Deploys')
  const send = async (title: string) => {
    const body = JSON.stringify({ title, body: 'From the deploy pipeline.' })
    const signature = createHmac('sha256', SECRET).update(body).digest('hex')
    const sent = await page.request.post(new URL(deploys.webhook_url).pathname, {
      data: body,
      headers: { 'Content-Type': 'application/json', 'X-Syna-Signature': signature },
    })
    expect(sent.status()).toBe(202)
  }
  await page.goto(`/w/${WORKSPACE}/sources/${deploys.id}?tab=routing`)
  await expect(page.getByRole('heading', { name: 'Where items went' })).toBeVisible()
  await expect(page.getByText('No item has come through the rules yet.')).toBeVisible()

  // The titles it would take show up while the condition is typed.
  await page.getByRole('combobox', { name: 'If', exact: true }).selectOption({ label: 'the text' })
  await page.getByRole('textbox', { name: 'contains', exact: true }).fill('481')
  await expect(page.getByText('Among what it would take')).toBeVisible()
  await expect(page.getByRole('listitem').filter({ hasText: 'Deploy 481 finished' })).toBeVisible()
  await page.getByRole('button', { name: 'Add rule' }).click()
  await expect(page.getByText('Rule added after the others', { exact: true })).toBeVisible()

  // What comes next goes through the rule, and the log says so.
  await send('Deploy 481 rolled back')
  const log = page.getByRole('region', { name: 'Where items went' })
  await expect(async () => {
    await page.reload()
    // A reloaded page takes a few seconds to show its log on a CI runner.
    await expect(
      log.getByRole('listitem').filter({ hasText: 'Deploy 481 rolled back' }),
    ).toContainText('Rule 1, Source Lab', { timeout: 5_000 })
  }).toPass()
})

test('removing a source asks what happens to what it imported', async () => {
  await page.goto(`/w/${WORKSPACE}/sources`)
  await page.getByRole('main').getByRole('link', { name: 'Deploys' }).click()
  await page.getByRole('tab', { name: 'Settings' }).click()
  await page.getByRole('button', { name: 'Remove source…' }).click()
  const dialog = page.getByRole('dialog', { name: 'Remove “Deploys”?' })
  await expect(dialog.getByText('Keep them')).toBeVisible()
  await dialog.getByRole('button', { name: 'Remove source' }).click()
  // Back to the Sources tab of the project it fed.
  await expect(page).toHaveURL(new RegExp(`/w/${WORKSPACE}/p/[^/]+/sources$`))
  await expect(page.getByText('“Deploys” removed', { exact: true })).toBeVisible()
})

test('the palette connects and opens sources', async () => {
  await page.keyboard.press('ControlOrMeta+k')
  await page.getByRole('combobox', { name: 'Search or jump to' }).fill('Open Support desk')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('heading', { name: 'Support desk' })).toBeVisible()

  await page.keyboard.press('ControlOrMeta+k')
  await page.getByRole('combobox', { name: 'Search or jump to' }).fill('Connect a source')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('heading', { name: 'Connect a source' })).toBeVisible()
})
