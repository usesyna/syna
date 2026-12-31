import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { expect, test } from '@playwright/test'
import type { Browser, BrowserContext, Page } from '@playwright/test'
import {
  ada,
  addMember,
  attemptSuffix,
  backend,
  createWorkspace,
  signedIn,
  signInAdmin,
} from './support'
import type { Person } from './support'

// The addresses of e2e/atlassian_backup.py: Sara was in the group that reads the spaces, Leo not.
const sara: Person = {
  name: 'Sara Moss',
  email: 'sara@example.com',
  password: 'goggles-and-gloves',
}
const leo: Person = { name: 'Leo Park', email: 'leo@example.com', password: 'never-in-the-group' }
const CLOSED = 'It does not exist, or you cannot open it'

// One story, told in order, in a workspace of its own. An import runs in the background, so
// it has the time CI gives on a laptop too.
test.describe.configure({ mode: 'serial', timeout: 60_000 })

let context: BrowserContext
let page: Page
let slug: string
let folder: string
let backup: string
let importUrl: string
let welcomeUrl: string
let salariesUrl: string

test.beforeAll(async ({ browser }, testInfo) => {
  folder = mkdtempSync(join(tmpdir(), 'syna-backup-'))
  backup = join(folder, 'wiki.zip')
  backend('atlassian_backup.py', backup)
  context = await browser.newContext()
  page = await context.newPage()
  await signInAdmin(context.request)
  slug = `whole-wiki${attemptSuffix(testInfo)}`
  const workspace = await createWorkspace(context.request, 'Whole Wiki', slug)
  for (const person of [sara, leo]) await addMember(context.request, browser, workspace.id, person)
})

test.afterAll(async () => {
  await context?.close()
  if (folder) rmSync(folder, { recursive: true, force: true })
})

/** What `person` finds at each address: the text of the page, or the closed door. */
async function finds(browser: Browser, person: Person, there: [url: string, text: string][]) {
  const theirs = await signedIn(browser, person)
  const target = await theirs.newPage()
  for (const [url, text] of there) {
    await target.goto(url)
    await expect(target.getByRole('main').getByText(text, { exact: true }).first()).toBeVisible()
  }
  await theirs.close()
}

test('who runs the workspace gets there from where documents are imported', async () => {
  const title = page.getByRole('heading', { name: 'Import from Confluence and Jira', level: 1 })
  await page.goto(`/w/${slug}`)
  // Searched by the name of what one comes from.
  await page.getByRole('button', { name: /^Search or jump to/ }).click()
  await page.getByRole('dialog').getByRole('combobox').fill('Confluence')
  await page.getByRole('option', { name: 'Import from Confluence or Jira' }).click()
  await expect(title).toBeVisible()
  // The way back is where documents are imported, and from there it is one step.
  await page.getByRole('link', { name: 'Import', exact: true }).click()
  await expect(page.getByRole('radio', { name: /Notion/ })).toBeVisible()
  await page.getByRole('link', { name: /Confluence or Jira/ }).click()
  await expect(title).toBeVisible()
})

test('the review says what comes in and who will read it, and takes the choices', async () => {
  await page.locator('input[type=file]').setInputFiles(backup)
  await expect(page.getByRole('heading', { name: 'Choose what comes in', level: 1 })).toBeVisible({
    timeout: 30_000,
  })
  importUrl = page.url()
  const spaces = page.getByRole('region', { name: 'Spaces' })
  const lab = spaces.getByRole('listitem').filter({ hasText: 'Laboratory' })
  await expect(lab).toContainText('2 people here will read it.')
  await expect(lab).toContainText('1 kept for some people')
  const saved = () =>
    page.waitForResponse((answer) => answer.request().method() === 'PATCH' && answer.ok())
  await Promise.all([saved(), lab.getByLabel('Level of Laboratory').selectOption('0')])
  await Promise.all([saved(), spaces.getByRole('checkbox', { name: /Old plans/ }).uncheck()])
  await expect(page.getByRole('button', { name: 'Import 2 pages' })).toBeVisible()

  // The choices are kept as they are made, before anything is confirmed.
  await page.reload()
  await expect(page.getByLabel('Level of Laboratory')).toHaveValue('0')
  await expect(page.getByRole('checkbox', { name: /Old plans/ })).not.toBeChecked()
})

test('the report says what was left out, by name', async () => {
  await page.getByRole('button', { name: 'Import 2 pages' }).click()
  // One space was left out on purpose, so not everything is here.
  await expect(page.getByRole('heading', { name: 'The import is finished', level: 1 })).toBeVisible(
    { timeout: 30_000 },
  )
  const report = page.getByRole('region', { name: 'One by one' })
  await expect(report.getByRole('listitem').filter({ hasText: 'Old plans' })).toContainText(
    'Left out',
  )
  await report.getByLabel('How it ended').selectOption({ label: 'However it ended' })
  await report.getByLabel('Find by title or id').fill('Sara')
  await expect(report.getByRole('status')).toHaveText('1 found')
  await expect(report.getByRole('listitem')).toContainText(sara.name)

  await report.getByLabel('Find by title or id').fill('Salaries')
  await report.getByRole('link', { name: 'Salaries' }).first().click()
  await expect(page.getByText('Few people')).toBeVisible()
  salariesUrl = page.url()
  await page.goto(importUrl)
  await page.getByRole('region', { name: 'Spaces' }).getByRole('link').click()
  await page.getByRole('link', { name: 'Welcome to the lab' }).first().click()
  await expect(page.getByText('Wear the goggles.')).toBeVisible()
  welcomeUrl = page.url()
})

test('a page opens for who read it there, and for nobody else', async ({ browser }) => {
  await finds(browser, sara, [
    [welcomeUrl, 'Wear the goggles.'],
    [salariesUrl, CLOSED],
  ])
  await finds(browser, leo, [
    [welcomeUrl, CLOSED],
    [salariesUrl, CLOSED],
  ])
})

test('the import is only for who runs the workspace', async ({ browser }) => {
  await finds(browser, sara, [
    [importUrl, 'Only the admins of the workspace import from Confluence and Jira'],
  ])
  const theirs = await signedIn(browser, sara)
  const id = new URL(importUrl).pathname.split('/').pop()
  expect((await theirs.request.get(`/api/v1/atlassian-imports/${id}`)).ok()).toBe(false)
  await theirs.close()
})

test('the import can be taken out again, with everything it brought in', async ({ browser }) => {
  await page.goto(importUrl)
  await page.getByRole('button', { name: 'Remove the import' }).click()
  await expect(page.getByText('Nobody changed any of it since')).toBeVisible()
  await page.getByRole('button', { name: 'Remove for good' }).click()
  await expect(
    page.getByRole('heading', { name: 'This import was removed', level: 1 }),
  ).toBeVisible({ timeout: 30_000 })
  await expect(page.getByText('Everything it brought in is gone.')).toBeVisible()
  await finds(browser, ada, [[welcomeUrl, CLOSED]])
})
