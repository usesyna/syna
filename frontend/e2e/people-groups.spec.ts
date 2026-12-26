import { expect, test } from '@playwright/test'
import type { BrowserContext, Locator, Page } from '@playwright/test'
import { addMember, createWorkspace, signedIn, signInAdmin, watchConsole } from './support'

// A group opens a project to the people in it, told in order: what the owner reads before
// saving, what the people find, when it ends, and somebody from outside who joins through it.
test.describe.configure({ mode: 'serial' })

const SLUG = 'people-groups'
const sara = {
  name: 'Sara Conti',
  email: 'sara.conti@example.com',
  password: 'sells-the-offers-1',
}
const luca = {
  name: 'Luca Ferri',
  email: 'luca.ferri@example.com',
  password: 'keeps-the-prices-1',
}
const outside = {
  name: 'Nora Blum',
  email: 'nora.blum@example.com',
  password: 'only-with-the-group-1',
}

let owner: BrowserContext
let member: BrowserContext
let external: BrowserContext
let page: Page
let theirs: Page
let workspaceId: string
let link: string
const lines: string[][] = []

const people = (query = '') => `/settings/w/${SLUG}/people${query}`
const groupLine = () => page.locator('[data-line^="group:"]').filter({ hasText: 'Sales' })
/** What a change does, said beside "Save". */
const changes = () =>
  groupLine()
    .getByRole('status')
    .filter({ has: page.getByRole('button', { name: 'Save', exact: true }) })
const personLine = (name: string) =>
  page.locator('[data-line^="person:"]').filter({ hasText: name })
const open = (line: Locator) => line.getByRole('button').first().click()
const offers = (target: Page) =>
  target.getByRole('complementary', { name: 'Workspace' }).locator(`a[href="/w/${SLUG}/p/offers"]`)

test.beforeAll(async ({ browser }) => {
  owner = await browser.newContext()
  page = await owner.newPage()
  lines.push(watchConsole(page))
  await signInAdmin(owner.request)
  workspaceId = (await createWorkspace(owner.request, 'People Groups', SLUG)).id
  for (const name of ['Offers', 'Prices']) {
    const made = await owner.request.post(`/api/v1/workspaces/${workspaceId}/projects`, {
      data: { name, visibility: 'private', default_level_rank: 10 },
    })
    expect(made.ok()).toBe(true)
  }
  await addMember(owner.request, browser, workspaceId, sara)
  await addMember(owner.request, browser, workspaceId, luca)
  member = await signedIn(browser, sara)
  theirs = await member.newPage()
  lines.push(watchConsole(theirs))
  external = await browser.newContext()
})

test.afterAll(async () => {
  for (const context of [owner, member, external]) await context?.close()
})

test('a new group opens nothing until a project is chosen, and says who gains it', async () => {
  await theirs.goto(`/w/${SLUG}`)
  await expect(theirs.getByRole('complementary', { name: 'Workspace' })).toBeVisible()
  await expect(offers(theirs)).toHaveCount(0)

  await page.goto(people())
  await page.getByRole('button', { name: 'New group' }).click()
  const dialog = page.getByRole('dialog', { name: 'New group' })
  await dialog.getByRole('textbox', { name: 'Name' }).fill('Sales')
  await dialog.getByRole('option', { name: /Sara Conti/ }).click()
  await dialog.getByRole('button', { name: 'Create the group' }).click()
  await expect(groupLine()).toContainText('1 person, opens no projects')

  await groupLine().getByRole('combobox', { name: 'Add a project' }).selectOption('Offers')
  await groupLine().getByRole('combobox', { name: 'What they can do in Offers' }).selectOption({
    label: 'Writes',
  })
  await expect(changes()).toContainText('Sara Conti will open Offers and be able to write.')
  await groupLine().getByRole('button', { name: 'Save', exact: true }).click()
  await expect(groupLine()).toContainText('1 person, opens Offers')
  // Without reloading: what they open follows the group at once.
  await expect(offers(theirs)).toBeVisible()
})

test('a page of a person says where each access comes from, and when it ends', async () => {
  const year = new Date().getFullYear() + 1
  await groupLine().getByRole('button', { name: 'Set an end date: Sara Conti' }).click()
  await groupLine().getByLabel('Last day: Sara Conti').fill(`${year}-03-31`)
  await groupLine().getByLabel('Last day: Sara Conti').press('Enter')
  await expect(changes()).toContainText('Nobody will see more or less.')
  await groupLine().getByRole('button', { name: 'Save', exact: true }).click()
  await expect(changes()).toHaveCount(0)

  await open(personLine('Sara Conti'))
  const panel = personLine('Sara Conti')
  await expect(panel.getByRole('listitem').filter({ hasText: 'Offers' })).toContainText(
    'Writes, because they are in Sales',
  )
  await expect(panel.getByRole('listitem').filter({ hasText: 'General' })).toContainText(
    'open to everyone',
  )
  await expect(panel.getByRole('listitem').filter({ hasText: 'Sales' }).last()).toContainText(
    `until March 31, ${year}`,
  )

  // The whole stay ends too.
  await panel.getByRole('button', { name: 'Set an end date: Sara Conti' }).click()
  await panel.getByLabel('Last day: Sara Conti').fill(`${year}-06-30`)
  await panel.getByLabel('Last day: Sara Conti').press('Enter')
  await expect(panel.getByRole('button').first()).toContainText(`until June 30, ${year}`)
})

test('an external person joins with the group and learns only who is there', async () => {
  await page.goto(people('?invite=1'))
  const dialog = page.getByRole('dialog', { name: 'Invite someone to People Groups' })
  await dialog.getByRole('textbox', { name: 'Email' }).fill(outside.email)
  await dialog.getByRole('radio', { name: 'Only the ones I choose' }).click()
  await dialog.getByRole('checkbox', { name: 'This person is external' }).click()
  // Nor do they manage anything: it is not offered.
  await expect(dialog.getByRole('radio', { name: 'Write', exact: true })).toBeVisible()
  await expect(dialog.getByRole('radio', { name: 'Manage', exact: true })).toHaveCount(0)
  await dialog.getByRole('checkbox', { name: 'Sales' }).click()
  const answer = dialog.getByRole('group', { name: 'What they will see' })
  await expect(answer).toContainText('will open only Offers')
  await expect(answer).toContainText('They will see only the people of those projects')
  await dialog.getByRole('button', { name: 'Send the invite' }).click()
  const ready = page.getByRole('dialog', { name: 'Invite ready' })
  link = await ready.getByRole('textbox', { name: `Link for ${outside.email}` }).inputValue()
  await ready.getByRole('button', { name: 'Done' }).click()

  const target = await external.newPage()
  lines.push(watchConsole(target))
  await target.goto(link)
  await expect(target.getByText('You join as an external person')).toBeVisible()
  await target.getByRole('textbox', { name: 'Your name' }).fill(outside.name)
  await target.getByLabel('Choose a password', { exact: true }).fill(outside.password)
  await target.getByRole('button', { name: 'Create account and join' }).click()
  await expect(offers(target)).toBeVisible()
  await target.goto(people())
  await expect(target.getByText(sara.name)).toBeVisible()
  await expect(target.getByText(luca.name)).toHaveCount(0)

  await page.goto(people())
  await expect(personLine(outside.name)).toContainText('external')
  await open(personLine(outside.name))
  await expect(personLine(outside.name).getByRole('radio', { name: 'Writes' })).toBeVisible()
  await expect(personLine(outside.name).getByRole('radio', { name: 'Manages' })).toHaveCount(0)
})

test('who is taken out of the group stops opening the project at once', async () => {
  await open(groupLine())
  await groupLine().getByRole('button', { name: 'Remove Sara Conti from Sales' }).click()
  await expect(changes()).toContainText('Sara Conti will no longer open Offers.')
  await groupLine().getByRole('button', { name: 'Save', exact: true }).click()
  await expect(groupLine()).toContainText('1 person, opens Offers')
  await expect(offers(theirs)).toHaveCount(0)

  await groupLine().getByRole('button', { name: 'Delete the group' }).click()
  const question = page.getByRole('dialog', { name: 'Delete Sales?' })
  await expect(question).toContainText('Nora Blum will no longer open Offers.')
  await question.getByRole('button', { name: 'Delete the group' }).click()
  await expect(groupLine()).toHaveCount(0)
})

test('nothing unexpected was logged', () => {
  expect(lines.flat()).toEqual([])
})
