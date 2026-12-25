import { execFileSync } from 'node:child_process'
import { expect, test } from '@playwright/test'
import type { APIRequestContext, Browser, BrowserContext, Page } from '@playwright/test'
import { attemptSuffix, createWorkspace } from './support'

// Must match e2e/stack.py.
const SETUP_TOKEN = 'e2e-setup-token'
const ada = { name: 'Ada Lovelace', email: 'ada@example.com', password: 'analytical-engine' }
// Mae reads the workspace up to Public only.
const mae = { name: 'Mae Jemison', email: 'mae@example.com', password: 'endeavour-1992' }
let WORKSPACE = 'search-lab'
const PUBLIC = 0
const INTERNAL = 10

// One story, told in order, in a workspace of its own.
test.describe.configure({ mode: 'serial' })

let context: BrowserContext
let page: Page
let workspaceId: string
let projectId: string
let projectSlug: string
let checklistId: string
let runbookId: string
let payrollId: string

const DATABASE = { ...process.env, SYNA_E2E_DATABASE: process.env.SYNA_E2E_DATABASE ?? 'syna_e2e' }

function backend(script: string, ...args: string[]): string {
  const output = execFileSync(
    'uv',
    ['run', '--directory', '../backend', 'python', `../frontend/e2e/${script}`, ...args],
    { env: DATABASE, encoding: 'utf8' },
  )
  return output.trim().split('\n').at(-1)!
}

/** Signs in through the API: sets up the instance first when this spec runs alone. */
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
}

async function seed(browser: Browser, request: APIRequestContext) {
  const workspace = await createWorkspace(request, 'Search Lab', WORKSPACE)
  workspaceId = workspace.id
  const project = await (
    await request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: {
        name: 'Atlas',
        visibility: 'workspace',
        default_level_rank: PUBLIC,
        fact_review_mode: 'auto',
      },
    })
  ).json()
  projectSlug = project.slug
  projectId = project.id
  // Imported issues, a pull request and facts drawn from them.
  backend('seed_memory.py', project.id)
  const note = await request.post('/api/v1/memory/items', {
    data: {
      kind: 'note',
      project_id: project.id,
      title: 'Payroll export runbook',
      body: 'Payroll is exported on the 25th to the bank portal.',
      level_rank: INTERNAL,
    },
  })
  expect(note.ok()).toBe(true)
  payrollId = (await note.json()).id
  const create = (title: string) =>
    request.post(`/api/v1/projects/${project.id}/pages`, {
      data: { title, kind: 'doc', level_rank: PUBLIC },
    })
  checklistId = (await (await create('Release checklist')).json()).id
  runbookId = (await (await create('Key rotation runbook')).json()).id

  const invite = await request.post(`/api/v1/workspaces/${workspace.id}/invites`, {
    data: { email: mae.email, role: 'viewer', clearance_rank: PUBLIC, projects: [] },
  })
  expect(invite.ok()).toBe(true)
  const { token } = (await invite.json()) as { token: string }
  const other = await browser.newContext()
  const accepted = await other.request.post(`/api/v1/auth/invites/${token}/accept`, {
    data: { name: mae.name, password: mae.password },
  })
  expect(accepted.ok()).toBe(true)
  await other.close()
}

test.beforeAll(async ({ browser }, testInfo) => {
  WORKSPACE = `search-lab${attemptSuffix(testInfo)}`
  mae.email = `mae${attemptSuffix(testInfo)}@example.com`
  context = await browser.newContext()
  page = await context.newPage()
  await signIn(context.request)
  await seed(browser, context.request)
})

test.afterAll(async () => {
  await context?.close()
})

test('search finds words as they are typed, narrows by source and opens a memory', async () => {
  await page.goto(`/w/${WORKSPACE}/search`)
  await expect(page.getByRole('heading', { name: 'Find the answer or the document' })).toBeVisible()

  const field = page.getByRole('searchbox', { name: 'Search pages and memory' })
  await expect(field).toBeFocused()
  await field.pressSequentially('signing keys', { delay: 30 })
  const results = page.getByRole('list', { name: 'Results' })
  await expect(
    results.locator('a[data-result]').filter({ hasText: /ATL-142 Rotate the signing keys/ }),
  ).toBeVisible()
  await expect(
    results.getByRole('link', { name: 'Signing keys rotate every 90 days' }),
  ).toBeVisible()
  await expect(results.locator('mark', { hasText: 'signing' }).first()).toBeVisible()
  await expect(page).toHaveURL(/q=signing\+keys/)
  await expect(page.getByRole('link', { name: 'Ask Syna about “signing keys”' })).toHaveAttribute(
    'href',
    // The question goes where the search looked: every workspace, by default.
    `/w/${WORKSPACE}/ask?q=signing%20keys&scope=all`,
  )
  await expect(page.getByText('Results depend on what you can access.')).toBeVisible()
  await expect(page.getByText(/Matching words only/)).toBeVisible()
  // Markdown of the imported text is not shown as syntax.
  await expect(results.getByText(/\*\*every 90 days\*\*/)).toHaveCount(0)

  // Typed, the source narrows the results and stays shown, removable, beside the scope.
  await field.press('End')
  await field.pressSequentially(' source:jira', { delay: 30 })
  await field.press('Enter')
  await expect(page).toHaveURL(/source=jira/)
  await expect(field).toHaveValue('signing keys')
  await expect(
    results.getByRole('link', { name: 'Signing keys rotate every 90 days' }),
  ).toHaveCount(0)
  await expect(page.getByRole('group', { name: 'Narrow the results' })).toContainText('Jira')
  await expect(results.getByRole('link').first()).toHaveAccessibleName(/ATL-142/)

  // The keyboard goes from the field to the results, and Enter opens one beside them.
  await field.focus()
  await expect(field).toBeFocused()
  await page.keyboard.press('ArrowDown')
  await expect(results.getByRole('link', { name: /ATL-142/ })).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/item=/)
  await expect(
    page
      .getByRole('complementary', { name: 'Memory' })
      .getByText(/Rotate the signing keys/)
      .first(),
  ).toBeVisible()
})

test('no results say which filters narrow them, and recent searches come back', async () => {
  await page.goto(`/w/${WORKSPACE}/search?q=okta&kind=page`)
  await expect(page.getByRole('heading', { name: /Nothing matches/ })).toBeVisible()
  await expect(
    page.getByText('One filter is narrowing the results. Remove it to see more.'),
  ).toBeVisible()
  await page.getByRole('button', { name: 'Remove all filters' }).click()
  await expect(page).not.toHaveURL(/kind=/)
  await expect(
    page
      .getByRole('list', { name: 'Results' })
      .locator('a[data-result]')
      .filter({ hasText: /Okta is the first/ }),
  ).toBeVisible()

  await page.getByRole('button', { name: 'Clear the search' }).click()
  const recent = page.getByRole('region', { name: 'Recent searches' })
  await recent.getByRole('button', { name: 'source:jira signing keys', exact: true }).click()
  await expect(page).toHaveURL(/q=signing\+keys/)
})

test('the palette finds pages and memories as you type and leads to the search screen', async () => {
  await page.goto(`/w/${WORKSPACE}`)
  await expect(page.getByRole('button', { name: /Search or jump to/ })).toBeVisible()
  await page.keyboard.press('Control+k')
  const palette = page.getByRole('dialog', { name: 'Search or jump to' })
  await palette.getByRole('combobox').pressSequentially('payroll', { delay: 30 })
  await expect(palette.getByRole('option', { name: /Payroll export runbook/ })).toBeVisible()
  // The way to the search screen, then asking Syna, close the list.
  const options = palette.getByRole('option')
  await expect(options.nth(-2)).toHaveText('Search everywhere for “payroll”')
  await expect(options.last()).toHaveText(/^Ask Syna: “payroll”/)

  await palette.getByRole('combobox').fill('key rotation')
  await expect(palette.getByRole('group', { name: 'Pages' }).getByRole('option')).toHaveText(
    /Key rotation runbook/,
  )
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(new RegExp(`/pages/${runbookId}$`))

  await page.keyboard.press('Control+k')
  await palette.getByRole('combobox').fill('rotate')
  await palette.getByRole('option', { name: 'Search everywhere for “rotate”' }).click()
  await expect(page).toHaveURL(new RegExp(`/w/${WORKSPACE}/search\\?q=rotate`))
  await expect(page.getByRole('searchbox', { name: 'Search pages and memory' })).toHaveValue(
    'rotate',
  )
})

test('cite a memory and link a page with @, and each reader sees what they may', async ({
  browser,
}) => {
  await page.goto(`/w/${WORKSPACE}/p/${projectSlug}/pages/${checklistId}`)
  const editor = page.locator('.bn-editor')
  await editor.click()
  await page.keyboard.type('Ship after ')
  await page.keyboard.type('@payroll', { delay: 40 })
  const picker = page.getByRole('listbox', { name: 'Mention a person or page, or cite a memory' })
  await expect(picker.getByRole('option', { name: /Payroll export runbook/ })).toBeVisible()
  await page.keyboard.press('Enter')
  await page.keyboard.type('and read ')
  // The slash menu opens the same picker for pages only.
  await page.keyboard.type('/link a page', { delay: 40 })
  await page.keyboard.press('Enter')
  await page.keyboard.type('key rot', { delay: 40 })
  await expect(
    page.getByRole('listbox', { name: 'Link a page' }).getByRole('option', {
      name: /Key rotation runbook/,
    }),
  ).toBeVisible()
  await page.keyboard.press('Enter')
  await expect(editor.getByRole('link', { name: 'Payroll export runbook' })).toBeVisible()
  await expect(editor.getByRole('link', { name: 'Key rotation runbook' })).toBeVisible()
  await expect(page.getByRole('status').filter({ hasText: /^Saved$/ })).toBeVisible({
    timeout: 15_000,
  })

  // The worker would refresh the references a few seconds later.
  await expect.poll(() => Number(backend('sync_pages.py')), { timeout: 15_000 }).toBeGreaterThan(0)
  const citation = editor.getByRole('link', { name: 'Payroll export runbook' })
  await expect(citation).toHaveAttribute(
    'aria-description',
    /Only 1 of the 2 readers of this page can see this/,
    { timeout: 20_000 },
  )
  await citation.hover()
  const preview = page.getByRole('group', { name: 'Memory preview' })
  await expect(preview.getByText('Payroll is exported on the 25th')).toBeVisible()
  await expect(preview.getByRole('link', { name: 'Open', exact: true })).toHaveAttribute(
    'href',
    `/w/${WORKSPACE}/memories/${payrollId}`,
  )

  // Mae may read the page but not the Internal note: the citation is left out entirely.
  const maeContext = await browser.newContext()
  const login = await maeContext.request.post('/api/v1/auth/login', {
    data: { email: mae.email, password: mae.password },
  })
  expect(login.ok()).toBe(true)
  const maePage = await maeContext.newPage()
  await maePage.goto(`/w/${WORKSPACE}/p/${projectSlug}/pages/${checklistId}`)
  const maeEditor = maePage.locator('.bn-editor')
  await expect(maeEditor.getByRole('link', { name: 'Key rotation runbook' })).toBeVisible()
  await expect(maePage.getByText('Payroll export runbook')).toHaveCount(0)
  await maeContext.close()
})

test('pages and memories show where they are linked from', async () => {
  await page.goto(`/w/${WORKSPACE}/p/${projectSlug}/pages/${runbookId}`)
  const linked = page.getByRole('region', { name: 'Linked from' })
  await expect(linked.getByRole('link', { name: /Release checklist/ })).toBeVisible()

  await page.goto(`/w/${WORKSPACE}/memories/${payrollId}`)
  await expect(page.getByRole('link', { name: /Release checklist/ })).toBeVisible()
})

test('model settings show the search index and rebuild it after asking', async () => {
  await page.goto(`/settings/w/${WORKSPACE}/models?open=ws.searchIndex`)
  const line = page.locator('[data-line="ws.searchIndex"]')
  await expect(line.getByText('Search index', { exact: true })).toBeVisible()
  await expect(line.getByText('It only finds exact words')).toBeVisible()
  await line.getByRole('button', { name: 'Rebuild', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: 'Rebuild the index?' })
  await dialog.getByRole('button', { name: 'Rebuild' }).click()
  await expect(
    page.getByText('Making the index again. Search keeps working meanwhile.', { exact: true }),
  ).toBeVisible()
  await expect(dialog).toHaveCount(0)
  expect(workspaceId).toBeTruthy()
})

test('a whiteboard in the results opens the whiteboard, never a page', async () => {
  const created = await context.request.post(`/api/v1/projects/${projectId}/whiteboards`, {
    data: { title: 'Quarterly flowchart', level_rank: PUBLIC },
  })
  expect(created.ok()).toBe(true)
  const board = (await created.json()) as { id: string }

  // Its text reaches the search a moment later, in the background.
  const results = page.getByRole('list', { name: 'Results' })
  await expect(async () => {
    await page.goto(`/w/${WORKSPACE}/search?q=flowchart`)
    await expect(
      results.locator('a[data-result]').filter({ hasText: /Quarterly flowchart/ }),
    ).toBeVisible({
      timeout: 2_000,
    })
  }).toPass({ timeout: 30_000 })
  const link = results.locator('a[data-result]').filter({ hasText: /Quarterly flowchart/ })
  await expect(link).toHaveAttribute(
    'href',
    `/w/${WORKSPACE}/p/${projectSlug}/whiteboards/${board.id}`,
  )
  await link.click()
  await expect(page).toHaveURL(new RegExp(`/whiteboards/${board.id}$`))
})
