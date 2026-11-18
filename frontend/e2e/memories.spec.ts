import { execFileSync } from 'node:child_process'
import { expect, test } from '@playwright/test'
import type { APIRequestContext, BrowserContext, Page } from '@playwright/test'

// Must match e2e/stack.py.
const SETUP_TOKEN = 'e2e-setup-token'
const ada = { name: 'Ada Lovelace', email: 'ada@example.com', password: 'analytical-engine' }
const WORKSPACE = 'memory-lab'

// One story, told in order, in a workspace of its own.
test.describe.configure({ mode: 'serial' })

let context: BrowserContext
let page: Page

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

async function seed(request: APIRequestContext) {
  const workspace = await (
    await request.post('/api/v1/workspaces', { data: { name: 'Memory Lab', slug: WORKSPACE } })
  ).json()
  const project = await (
    await request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name: 'Atlas', default_level_rank: 10, fact_review_mode: 'queue' },
    })
  ).json()
  // Imported items and auto-extracted facts: the REST API has no way to write them.
  const output = execFileSync(
    'uv',
    ['run', '--directory', '../backend', 'python', '../frontend/e2e/seed_memory.py', project.id],
    {
      env: { ...process.env, SYNA_E2E_DATABASE: process.env.SYNA_E2E_DATABASE ?? 'syna_e2e' },
      encoding: 'utf8',
    },
  )
  const ids = JSON.parse(output.trim().split('\n').at(-1)!) as { sources: string[] }
  await request.post(`/api/v1/memory/items/${ids.sources[1]}/reports`, {
    data: { reason: 'outdated', note: 'Azure AD went live last week.' },
  })
}

test.beforeAll(async ({ browser }) => {
  context = await browser.newContext()
  page = await context.newPage()
  await signIn(context.request)
  await seed(context.request)
})

test.afterAll(async () => {
  await context?.close()
})

test('the list shows imported items, filters by source and opens one from the keyboard', async () => {
  await page.goto(`/w/${WORKSPACE}/memories`)
  await expect(page.getByRole('heading', { name: 'Memories', level: 2 })).toBeVisible()
  const list = page.getByRole('list', { name: 'Memories' })
  await expect(list.getByRole('link', { name: /ATL-142 Rotate the signing keys/ })).toBeVisible()
  await expect(list.getByRole('link', { name: /Add OIDC provider/ })).toBeVisible()

  await page.getByRole('button', { name: 'Source', exact: true }).click()
  await page.getByRole('menuitemradio', { name: 'Jira' }).click()
  await expect(page).toHaveURL(/source=jira/)
  await expect(list.getByRole('link', { name: /Add OIDC provider/ })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Source: Jira' })).toBeVisible()

  // j focuses the first row, j again the next one, Enter opens it.
  await page.keyboard.press('j')
  await page.keyboard.press('j')
  await page.keyboard.press('Enter')
  const panel = page.getByRole('complementary', { name: 'Memory' })
  await expect(panel.getByRole('heading', { level: 2 })).toBeVisible()
  await expect(panel).toContainText('Imported from Jira by a connection')
  await expect(panel).toContainText('Author in Jira: Grace Hopper')
  await expect(panel.getByRole('link', { name: 'Open in Jira' })).toHaveAttribute(
    'href',
    /atlassian\.net\/browse/,
  )

  // Imported text is data: the script in ATL-151 is shown as nothing, never run.
  await page.getByRole('link', { name: /ATL-151 Okta/ }).click()
  await expect(panel.getByRole('heading', { name: /ATL-151 Okta/ })).toBeVisible()
  await expect(panel.locator('script')).toHaveCount(0)

  await page.keyboard.press('Escape')
  await expect(panel).toHaveCount(0)

  await page.getByRole('button', { name: 'Remove the Source filter' }).click()
  await expect(page).not.toHaveURL(/source=/)
})

test('write a note with n, see where it lives, then lower its level with the preview', async () => {
  await page.keyboard.press('n')
  const dialog = page.getByRole('dialog', { name: 'Write a note' })
  await dialog.getByRole('textbox', { name: 'Title' }).fill('Release checklist')
  await dialog.getByRole('textbox', { name: 'Text' }).fill('1. Tag\n2. **Announce**')
  await dialog.getByRole('radio', { name: 'Preview' }).click()
  await expect(dialog.locator('strong')).toHaveText('Announce')
  await expect(dialog).toContainText('Readable by people in General cleared for Internal.')
  await dialog.getByRole('button', { name: 'Save note' }).click()

  const panel = page.getByRole('complementary', { name: 'Memory' })
  await expect(panel.getByRole('heading', { name: 'Release checklist' })).toBeVisible()
  await expect(panel).toContainText('Written by you')

  await page.keyboard.press('l')
  const level = page.getByRole('dialog', { name: 'Change the level' })
  await level.getByLabel('Confidentiality level').selectOption({ label: 'Public' })
  await expect(level).toContainText(/will be able to read it|same people/)
  const submit = level.getByRole('button', { name: 'Lower the level' })
  await expect(submit).toBeDisabled()
  await level.getByRole('checkbox', { name: /lower it to Public/ }).click()
  await submit.click()
  await expect(page.getByText('Level changed to Public', { exact: true })).toBeVisible()
  await expect(panel.getByText('Public', { exact: true }).first()).toBeVisible()
})

test('move a memory to the trash, undo, then restore it from the trash', async () => {
  const panel = page.getByRole('complementary', { name: 'Memory' })
  await panel.getByRole('button', { name: 'More actions' }).click()
  await page.getByRole('menuitem', { name: 'Move to trash' }).click()
  await expect(panel).toHaveCount(0)
  const list = page.getByRole('list', { name: 'Memories' })
  await expect(list.getByRole('link', { name: /Release checklist/ })).toHaveCount(0)

  await page.getByRole('status').getByRole('button', { name: /Undo/ }).click()
  await expect(list.getByRole('link', { name: /Release checklist/ })).toBeVisible()

  await list.getByRole('link', { name: /Release checklist/ }).click()
  await panel.getByRole('button', { name: 'More actions' }).click()
  await page.getByRole('menuitem', { name: 'Move to trash' }).click()

  await page.getByRole('link', { name: 'Trash' }).click()
  await expect(page.getByRole('heading', { name: 'Trash', level: 2 })).toBeVisible()
  await expect(page.getByText(/deleted for good 30 days after/)).toBeVisible()
  const trash = page.getByRole('list', { name: 'Trash' })
  await trash
    .getByRole('listitem')
    .filter({ hasText: 'Release checklist' })
    .getByRole('button', { name: 'Restore' })
    .click()
  await expect(page.getByText('“Release checklist” is back', { exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'The trash is empty' })).toBeVisible()
})

test('report a problem from the detail page', async () => {
  await page.goto(`/w/${WORKSPACE}/memories`)
  await page.getByRole('link', { name: /ATL-160 Support hours/ }).click()
  const panel = page.getByRole('complementary', { name: 'Memory' })
  await panel.getByRole('link', { name: 'Open as a page' }).click()
  await expect(page.getByRole('heading', { name: /ATL-160 Support hours/, level: 1 })).toBeVisible()
  await page.getByRole('button', { name: 'More actions' }).click()
  await page.getByRole('menuitem', { name: 'Report a problem' }).click()
  const dialog = page.getByRole('dialog', { name: 'Report a problem' })
  await dialog.getByRole('radio', { name: /It's wrong/ }).click()
  await dialog.getByRole('button', { name: 'Send report' }).click()
  await expect(page.getByText('Report sent', { exact: true })).toBeVisible()
})

test('the review inbox is a keyboard flow with undo', async () => {
  await page.goto(`/w/${WORKSPACE}/review`)
  await expect(page.getByRole('heading', { name: 'Review inbox', level: 2 })).toBeVisible()
  await expect(page.getByText('6 left')).toBeVisible()

  // The newest entries are the reports; move to the first fact.
  while (!(await page.getByText('Fact to review').isVisible())) await page.keyboard.press('j')
  const title = await page.locator('#review-title').textContent()
  await expect(page.getByRole('heading', { name: 'What it was drawn from' })).toBeVisible()
  await expect(page.locator('mark').first()).toBeVisible()

  await page.keyboard.press('a')
  await expect(page.getByRole('status').filter({ hasText: 'Approved' })).toBeVisible()
  await expect(page.getByText('5 left')).toBeVisible()
  await page.keyboard.press('z')
  await expect(page.locator('#review-title')).toHaveText(title!)
  await expect(page.getByText('6 left')).toBeVisible()

  // Edit, then approve.
  await page.keyboard.press('e')
  await page.getByRole('textbox', { name: 'Text of the fact' }).fill('Corrected by a person.')
  await page.keyboard.press('ControlOrMeta+Enter')
  await expect(page.getByText('5 left')).toBeVisible()

  // The reports: one fixed, one dismissed.
  while (!(await page.getByText('Reported', { exact: true }).isVisible())) {
    await page.keyboard.press('k')
  }
  await page.keyboard.press('a')
  await expect(page.getByRole('status').filter({ hasText: 'Marked as fixed' })).toBeVisible()

  await page.getByRole('button', { name: /Approve \d safe/ }).click()
  await page
    .getByRole('dialog')
    .getByRole('button', { name: /Approve \d/ })
    .click()
  await expect(page.getByText(/^\d+ facts? approved$/)).toBeVisible()
  while (await page.getByText('Reported', { exact: true }).isVisible()) {
    await page.keyboard.press('r')
  }
  await expect(
    page.getByRole('heading', { name: /Done: \d+ reviewed|You're all caught up/ }),
  ).toBeVisible()
})
