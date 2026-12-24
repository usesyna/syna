import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { backend, createWorkspace, signInAdmin, watchConsole } from './support'

// A database whose rows are the items of a source.
test.describe.configure({ mode: 'serial' })

const WORKSPACE = 'synced-databases'
let context: BrowserContext
let page: Page
let problems: string[]
let project: { id: string; slug: string }

test.beforeAll(async ({ browser }) => {
  context = await browser.newContext()
  page = await context.newPage()
  problems = watchConsole(page)
  await signInAdmin(context.request)
  const userId = (await (await context.request.get('/api/v1/auth/me')).json()).user.id
  const workspace = await createWorkspace(context.request, 'Synced databases', WORKSPACE)
  const created = await context.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
    data: { name: 'Support', default_level_rank: 10, fact_review_mode: 'auto' },
  })
  expect(created.ok()).toBe(true)
  project = await created.json()
  backend('seed_connections.py', workspace.id, project.id, userId)
})

test.afterAll(async () => {
  expect(problems).toEqual([])
  await context?.close()
})

test('the issues of GitHub fill a new database', async () => {
  await page.goto(`/w/${WORKSPACE}/p/${project.slug}`)
  await page.getByRole('button', { name: 'New', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Database', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: 'New database' })
  await dialog.getByRole('button', { name: 'From a source' }).click()
  const create = dialog.getByRole('button', { name: 'Create synced database' })
  await expect(create).toBeDisabled()
  await dialog.getByRole('combobox', { name: 'Source' }).selectOption({ index: 1 })
  await expect(dialog.getByRole('checkbox', { name: /Issues/ })).toBeChecked()
  await create.click()

  await expect(page.getByText('Synced from GitHub (Platform repositories): Issues.')).toBeVisible()
  // The two restricted issues are for fewer people than the database: they stay out.
  await expect(
    page.getByRole('gridcell', { name: 'Upgrade the build image', exact: true }),
  ).toBeVisible()
  await expect(page.getByText('Rotate the deploy keys')).toHaveCount(0)
  await expect(page.getByText(/^Updated .*(now|ago)\.$/)).toBeVisible()
  await expect(page.getByRole('textbox', { name: 'Title' })).toHaveValue('GitHub: Issues')
  await expect(page.getByRole('gridcell', { name: 'Issue', exact: true })).toBeVisible()
  const author = page.getByRole('gridcell', { name: 'Grace Hopper' })
  await expect(author).toHaveAttribute('aria-readonly', 'true')
  await expect(page.getByRole('button', { name: 'New', exact: true })).toHaveCount(0)
})

test('once stopped, its rows are ordinary ones', async () => {
  await page.getByRole('button', { name: 'Stop syncing' }).click()
  const dialog = page.getByRole('alertdialog').or(page.getByRole('dialog'))
  await dialog.getByRole('button', { name: 'Stop syncing' }).click()
  await expect(page.getByText(/^Synced from/)).toHaveCount(0)
  await expect(
    page.getByRole('gridcell', { name: 'Upgrade the build image', exact: true }),
  ).toBeVisible()
  await expect(page.getByRole('gridcell', { name: 'Grace Hopper' })).not.toHaveAttribute(
    'aria-readonly',
  )
  await expect(page.getByRole('button', { name: 'New', exact: true }).first()).toBeVisible()
})
