import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

// Work given to somebody before they join, told in order: the invite, the rows, what the
// person finds at their first entry, and an invite withdrawn with things still assigned.
test.describe.configure({ mode: 'serial' })

const SLUG = 'invited-assignments'
const luca = {
  name: 'Luca Ferri',
  email: 'luca.ferri@example.com',
  password: 'before-the-first-day-1',
}
const nina = 'nina.sala@example.com'

let owner: BrowserContext
let person: BrowserContext
let page: Page
let theirs: Page
let workspaceId: string
let projectSlug: string
let link: string
const databases: { id: string; title: string; lead: string }[] = []
const lines: string[][] = []

async function invite(email: string): Promise<string> {
  const created = await owner.request.post(`/api/v1/workspaces/${workspaceId}/invites`, {
    data: { email, role: 'editor', clearance_rank: 10, projects: [] },
  })
  expect(created.ok()).toBe(true)
  return ((await created.json()) as { link: string }).link
}

async function database(projectId: string, title: string, rows: string[]) {
  const created = await owner.request.post(`/api/v1/projects/${projectId}/databases`, {
    data: { title, properties: [{ name: 'Lead', type: 'person' }] },
  })
  expect(created.ok()).toBe(true)
  const made = (await created.json()) as { id: string; properties: { id: string; name: string }[] }
  for (const row of rows) {
    const saved = await owner.request.post(`/api/v1/databases/${made.id}/rows`, {
      data: { title: row },
    })
    expect(saved.ok()).toBe(true)
  }
  const lead = made.properties.find((property) => property.name === 'Lead')!.id
  databases.push({ id: made.id, title, lead })
}

const open = (at: number) => page.goto(`/w/${SLUG}/p/${projectSlug}/pages/${databases[at]!.id}`)
const cellOf = (title: string) =>
  page
    .getByRole('row')
    .filter({ has: page.getByRole('checkbox', { name: `Select ${title}`, exact: true }) })
    .locator('[role=gridcell][data-col="1"]')

/** Chooses somebody invited in the person cell of a row, as one does by hand. */
async function assign(title: string, email: string) {
  await cellOf(title).click()
  const waiting = page.getByRole('group', { name: 'Invited' })
  await expect(waiting.getByRole('option', { name: new RegExp(luca.email) })).toContainText(
    'Pending',
  )
  await page.keyboard.type(email)
  const saved = page.waitForResponse(
    (response) => response.url().endsWith('/rows/spreadsheet') && response.ok(),
  )
  await page.keyboard.press('Enter')
  await page.keyboard.press('Escape')
  await saved
  await expect(cellOf(title)).toContainText(`${email}Pending`)
}

test.beforeAll(async ({ browser }) => {
  owner = await browser.newContext()
  page = await owner.newPage()
  lines.push(watchConsole(page))
  await signInAdmin(owner.request)
  workspaceId = (await createWorkspace(owner.request, 'Invited Assignments', SLUG)).id
  const [project] = (await (
    await owner.request.get(`/api/v1/workspaces/${workspaceId}/projects`)
  ).json()) as { id: string; slug: string }[]
  projectSlug = project!.slug
  await database(project!.id, 'First week', ['Read the handbook', 'Meet the team'])
  await database(project!.id, 'Clients', ['Call Rossi', 'Call Bianchi'])
  link = await invite(luca.email)
  await invite(nina)
  person = await browser.newContext()
  theirs = await person.newPage()
  lines.push(watchConsole(theirs))
})

test.afterAll(async () => {
  await owner.close()
  await person.close()
})

test('rows are given to somebody who has not joined yet', async () => {
  await open(0)
  await assign('Read the handbook', luca.email)
  await assign('Meet the team', luca.email)
  await open(1)
  await assign('Call Rossi', luca.email)
  await assign('Call Bianchi', nina)
})

test('at the first entry everything is theirs, told once', async () => {
  // The owner keeps the database open meanwhile: the name arrives by itself.
  await theirs.goto(link)
  await theirs.getByRole('textbox', { name: 'Your name' }).fill(luca.name)
  await theirs.getByLabel('Choose a password', { exact: true }).fill(luca.password)
  await theirs.getByRole('button', { name: 'Create account and join' }).click()
  await expect(theirs).toHaveURL(new RegExp(`/w/${SLUG}$`))
  await expect(cellOf('Call Rossi')).toContainText(luca.name)
  await expect(cellOf('Call Rossi')).not.toContainText('Pending')

  await theirs
    .getByRole('button', { name: /^Notifications/ })
    .first()
    .click()
  const told = theirs.getByRole('link', { name: /You have 3 things assigned/ })
  await expect(told).toHaveCount(1)
  await told.click()
  await expect(theirs).toHaveURL(new RegExp(`/w/${SLUG}/tasks$`))
  const tasks = theirs.getByRole('main')
  // The home lists the same rows, until the tasks take its place.
  await expect(tasks.getByRole('heading', { name: 'My tasks', level: 1 })).toBeVisible()
  for (const title of ['Read the handbook', 'Meet the team', 'Call Rossi']) {
    await expect(tasks.getByRole('link', { name: new RegExp(title) })).toBeVisible()
  }
  await expect(tasks.getByText('Call Bianchi')).toHaveCount(0)

  // They read that somebody is invited, not who.
  await theirs.goto(`/w/${SLUG}/p/${projectSlug}/pages/${databases[1]!.id}`)
  await expect(theirs.getByRole('grid')).toContainText('Invited person')
  await expect(theirs.getByRole('grid')).not.toContainText(nina)
})

test('withdrawing an invite asks who takes what was assigned', async () => {
  await page.goto(`/settings/w/${SLUG}/people`)
  const waiting = page.locator('[data-line^="invite:"]').filter({ hasText: nina })
  await waiting.getByRole('button', { name: new RegExp(nina) }).click()
  await waiting.getByRole('button', { name: 'Withdraw the invite' }).click()
  const dialog = page.getByRole('dialog', { name: 'Withdraw the invite?' })
  const choice = dialog.getByRole('combobox', { name: /1 thing you can see is assigned/ })
  await expect(dialog.getByRole('button', { name: 'Withdraw', exact: true })).toBeDisabled()
  await choice.selectOption({ label: luca.name })
  await dialog.getByRole('button', { name: 'Withdraw', exact: true }).click()
  await expect(waiting).toHaveCount(0)
  await theirs.goto(`/w/${SLUG}/tasks`)
  await expect(theirs.getByRole('main').getByRole('link', { name: /Call Bianchi/ })).toBeVisible()
})

test('nothing unexpected was logged', () => {
  expect(lines.flat()).toEqual([])
})
