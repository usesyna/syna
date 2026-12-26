import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import {
  addMember,
  createWorkspace,
  openLine,
  signedIn,
  signInAdmin,
  watchConsole,
} from './support'

// The administration divided among people, and what each one can do: an owner chooses, the
// others find what they were given and read why the rest is off.
test.describe.configure({ mode: 'serial' })

const SLUG = 'who-may'
const sara = {
  name: 'Sara Conti',
  email: 'sara.conti@example.com',
  password: 'looks-after-people-1',
}
const luca = { name: 'Luca Ferri', email: 'luca.ferri@example.com', password: 'writes-only-1' }

let owner: BrowserContext
let member: BrowserContext
let page: Page
let theirs: Page
let workspaceId: string
const lines: string[][] = []

test.beforeAll(async ({ browser }) => {
  owner = await browser.newContext()
  page = await owner.newPage()
  lines.push(watchConsole(page))
  await signInAdmin(owner.request)
  workspaceId = (await createWorkspace(owner.request, 'Who May', SLUG)).id
  await addMember(owner.request, browser, workspaceId, sara)
  await addMember(owner.request, browser, workspaceId, luca)
  member = await signedIn(browser, sara)
  theirs = await member.newPage()
  lines.push(watchConsole(theirs))
})

test.afterAll(async () => {
  for (const context of [owner, member]) await context?.close()
})

const setting = (target: Page, id: string) => target.locator(`[data-line="${id}"]`)
const personLine = (target: Page, name: string) =>
  target.locator('[data-line^="person:"]').filter({ hasText: name })

test('an owner gives a duty, and the person finds it without being an admin', async () => {
  await theirs.goto(`/settings/w/${SLUG}/people`)
  await expect(personLine(theirs, luca.name)).toBeVisible()
  await expect(theirs.getByRole('button', { name: 'Invite someone' })).toHaveCount(0)

  await page.goto(`/settings/w/${SLUG}/people`)
  await personLine(page, sara.name).getByRole('button').first().click()
  await personLine(page, sara.name).getByRole('checkbox', { name: 'People', exact: true }).click()
  await expect(personLine(page, sara.name)).toContainText('Saved')

  // Without reloading: what they may do follows at once.
  await expect(theirs.getByRole('button', { name: 'Invite someone' })).toBeVisible()
  const other = personLine(theirs, luca.name)
  await other.getByRole('button').first().click()
  await expect(other.getByRole('radio', { name: 'Reads' })).toBeVisible()
  await expect(other.getByRole('radio', { name: 'Manages' })).toHaveCount(0)
  await other.getByRole('radio', { name: 'Reads' }).click()
  await expect(other.getByRole('button').first()).toContainText('Reads')
  await other.getByRole('radio', { name: 'Writes' }).click()
  await expect(other.getByRole('button').first()).toContainText('Writes')
  // Not who owns the workspace, nor themselves.
  const theOwner = personLine(theirs, 'Ada Lovelace')
  await theOwner.getByRole('button').first().click()
  await expect(theOwner.getByRole('radio')).toHaveCount(0)
})

test('what is off says who can, and opens the moment it is on', async () => {
  await theirs.goto(`/w/${SLUG}/projects`)
  await theirs.getByRole('button', { name: 'New project' }).first().click()
  const dialog = theirs.getByRole('dialog')
  const why = 'Who May: Only who manages this workspace can create projects.'
  await expect(dialog.getByText(why)).toBeVisible()
  await expect(dialog.getByRole('radio', { name: /Who May/ })).toHaveCount(0)

  await page.goto(`/settings/w/${SLUG}/allowed`)
  const projects = await openLine(page, 'ws.mayProjects')
  await projects.getByRole('radio', { name: 'Who can write' }).click()
  await expect(projects.getByRole('status').first()).toContainText('Saved')
  // The question stays open, and follows.
  await expect(dialog.getByRole('radio', { name: /Who May/ })).toBeVisible()
  await expect(dialog.getByText(why)).toHaveCount(0)

  // Members read the page, without changing it.
  await theirs.goto(`/settings/w/${SLUG}/allowed`)
  await expect(setting(theirs, 'ws.mayProjects')).toContainText('Who can write')
  await expect(setting(theirs, 'ws.mayProjects').getByRole('button')).toHaveCount(0)
})

test('taking a permission away asks about what is there', async () => {
  const made = await member.request.post('/api/v1/auth/tokens', { data: { name: 'My app' } })
  expect(made.ok()).toBe(true)

  await page.goto(`/settings/w/${SLUG}/allowed`)
  const apps = await openLine(page, 'ws.mayApps')
  await apps.getByRole('radio', { name: 'Who manages the workspace', exact: true }).click()
  const question = page.getByRole('dialog', { name: 'Disconnect the apps?' })
  await expect(question).toContainText(
    'The apps of one person stop entering this workspace at once.',
  )
  await question.getByRole('button', { name: 'Disconnect' }).click()
  await expect(apps.getByRole('button').first()).toContainText('Who manages the workspace')

  await theirs.goto('/settings/you/apps')
  const refused = await member.request.post('/api/v1/auth/tokens', {
    data: { name: 'Another', workspace_id: workspaceId },
  })
  expect(refused.status()).toBe(403)
})

test('nothing unexpected was logged', () => {
  expect(lines.flat()).toEqual([])
})
