import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { createWorkspace, openLine, signInAdmin, watchConsole } from './support'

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
  await expect(page.getByRole('link', { name: /^Inbox/ })).toBeVisible()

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
  await expect(page.getByRole('link', { name: /^Inbox/ })).toContainText('1')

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

test('a key to save on the fly is shown once and can be turned off', async () => {
  // The page that had these moved: its address leads to the new one.
  await page.goto('/settings/you/capture')
  await expect(page).toHaveURL(/\/settings\/you\/tokens/)
  const bookmarklet = await openLine(page, 'you.bookmarklet')
  await expect(bookmarklet.getByRole('link', { name: 'Save to Syna' })).toHaveAttribute(
    'href',
    /^javascript:/,
  )
  await page.goto('/settings/you/tokens?open=you.captureKeys')
  const keys = await openLine(page, 'you.captureKeys')
  await keys.getByRole('button', { name: 'Make a key' }).click()
  await keys.getByLabel('Where you will use it').fill('Phone shortcut')
  await keys.getByRole('button', { name: 'Make a key' }).click()
  const token = await keys.getByRole('textbox', { name: 'The key' }).inputValue()
  expect(token).toMatch(/^syna_cap_/)
  await keys.getByRole('button', { name: 'Done' }).click()
  await expect(keys.getByRole('textbox', { name: 'The key' })).toHaveCount(0)
  const row = keys.getByRole('listitem').filter({ hasText: 'Phone shortcut' })
  await expect(row).toBeVisible()

  // The token adds to the inbox, and nothing else.
  const added = await context.request.post('/api/v1/capture', {
    headers: { Authorization: `Bearer ${token}` },
    data: { title: 'From a shortcut' },
  })
  expect(added.status()).toBe(201)

  await row.getByRole('button', { name: 'Turn off Phone shortcut' }).click()
  await page
    .getByRole('dialog', { name: 'Turn off “Phone shortcut”?' })
    .getByRole('button', { name: 'Turn off' })
    .click()
  await expect(page.getByText('Turned off.', { exact: true })).toBeVisible()
  await expect(row).toHaveCount(0)
  // And the server no longer takes it.
  const refused = await context.request.post('/api/v1/capture', {
    headers: { Authorization: `Bearer ${token}` },
    data: { title: 'From a key turned off' },
  })
  expect(refused.status()).toBe(401)
})

test('nothing unexpected was logged', () => {
  expect(problems).toEqual([])
})
