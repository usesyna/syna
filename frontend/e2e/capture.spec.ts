import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

const WORKSPACE = 'capture-lab'

// One story, told in order, in a workspace of its own.
test.describe.configure({ mode: 'serial' })

let context: BrowserContext
let page: Page
let problems: string[]

test.beforeAll(async ({ browser }) => {
  context = await browser.newContext()
  page = await context.newPage()
  problems = watchConsole(page)
  await signInAdmin(context.request)
  const workspace = await createWorkspace(context.request, 'Capture Lab', WORKSPACE)
  const project = await context.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
    data: { name: 'Notebook', default_level_rank: 10 },
  })
  expect(project.ok()).toBe(true)
})

test.afterAll(async () => {
  await context?.close()
})

test('a note is captured from the keyboard and filed into a project', async () => {
  await page.goto(`/w/${WORKSPACE}`)
  await expect(page.getByRole('link', { name: /^Captures/ })).toBeVisible()

  await page.keyboard.press('ControlOrMeta+Shift+K')
  const dialog = page.getByRole('dialog', { name: 'Capture' })
  await expect(dialog).toBeVisible()
  // The palette stays closed: ⌘⇧K is not ⌘K.
  await expect(page.getByPlaceholder('Search or jump to…')).toHaveCount(0)
  await expect(dialog.getByRole('button', { name: 'Save to inbox' })).toBeDisabled()
  await dialog.getByLabel('Title').fill('Reading list for the offsite')
  await dialog.getByLabel('Note').fill('Share with the team before Friday')
  await page.keyboard.press('ControlOrMeta+Enter')

  // The toast offers to file it right away.
  await expect(page.getByText('Saved to your captures', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'File it now' }).click()
  await expect(page).toHaveURL(/\/capture\?file=/)
  const filing = page.getByRole('dialog', { name: 'File this capture' })
  await expect(filing.getByText('Reading list for the offsite')).toBeVisible()
  await filing.getByLabel('Workspace').selectOption({ label: 'Capture Lab' })
  await filing.getByLabel('Project').selectOption({ label: 'Notebook' })
  // The level starts at the project's, and the audience is said before anything is written.
  await expect(filing.getByLabel('Confidentiality level')).toHaveValue('10')
  await expect(filing.locator('p[aria-live=polite]')).toContainText('People in Notebook')
  await filing.getByRole('button', { name: 'File', exact: true }).click()

  await expect(page.getByText('Filed in Notebook', { exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Nothing waiting' })).toBeVisible()
  await page.getByRole('button', { name: 'Open', exact: true }).click()
  await expect(page).toHaveURL(new RegExp(`/w/${WORKSPACE}/memories/`))
  await expect(page.getByText('Reading list for the offsite').first()).toBeVisible()
})

test('the bookmarklet window saves a link, which waits in the inbox and can be deleted and brought back', async () => {
  await page.goto(
    '/capture/new?url=' +
      encodeURIComponent('https://example.invalid/post') +
      '&title=' +
      encodeURIComponent('An article worth keeping') +
      '&text=' +
      encodeURIComponent('A selected sentence'),
  )
  await expect(page.getByLabel('Link')).toHaveValue('https://example.invalid/post')
  await page.getByLabel('Note').fill('For the sidebar discussion')
  await page.getByRole('button', { name: 'Save to inbox' }).click()
  await expect(page.getByRole('heading', { name: 'Saved' })).toBeVisible()
  await page.getByRole('link', { name: 'Open your captures' }).click()

  const list = page.getByRole('list', { name: 'Captures' })
  const row = list.getByRole('listitem').filter({ hasText: 'An article worth keeping' })
  await expect(row).toBeVisible()
  await expect(row).toContainText('example.invalid')
  await expect(row).toContainText('For the sidebar discussion')
  // The count in the sidebar follows the inbox.
  await expect(page.getByRole('link', { name: /^Captures/ })).toContainText('1')

  await row.getByRole('button', { name: 'Edit' }).click()
  await page
    .getByRole('dialog', { name: 'Edit capture' })
    .getByLabel('Title')
    .fill('A better title')
  await page.getByRole('button', { name: 'Save changes' }).click()
  await expect(list.getByText('A better title')).toBeVisible()

  await list.getByRole('button', { name: 'Delete' }).click()
  await expect(page.getByText('Capture deleted', { exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Nothing waiting' })).toBeVisible()
  await page.getByRole('button', { name: 'Undo' }).click()
  await expect(list.getByText('A better title')).toBeVisible()
})

test('a capture token is shown once and can be revoked', async () => {
  await page.goto('/settings/you/capture')
  await expect(page.getByRole('link', { name: 'Capture to Syna' })).toHaveAttribute(
    'href',
    /^javascript:/,
  )
  // Capture tokens live with the other tokens, under Tokens and agents.
  await page.getByRole('link', { name: 'Your capture tokens are in Tokens and agents' }).click()
  await expect(page).toHaveURL(/\/settings\/you\/tokens$/)
  await page.getByRole('button', { name: 'New capture token' }).click()
  const dialog = page.getByRole('dialog', { name: 'New capture token' })
  await dialog.getByLabel('Name').fill('Phone shortcut')
  await dialog.getByRole('button', { name: 'Create token' }).click()
  const token = await page.getByRole('textbox', { name: 'Capture token' }).inputValue()
  expect(token).toMatch(/^syna_cap_/)
  await page.getByRole('button', { name: 'Done' }).click()
  await expect(page.getByText('Phone shortcut', { exact: true })).toBeVisible()

  // The token adds to the inbox, and nothing else.
  const added = await context.request.post('/api/v1/capture', {
    headers: { Authorization: `Bearer ${token}` },
    data: { title: 'From a shortcut' },
  })
  expect(added.status()).toBe(201)

  await page.getByRole('button', { name: 'Revoke Phone shortcut' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Revoke token' }).click()
  await expect(page.getByText('“Phone shortcut” revoked', { exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'No capture tokens' })).toBeVisible()
})

test('nothing unexpected was logged', () => {
  expect(problems).toEqual([])
})
