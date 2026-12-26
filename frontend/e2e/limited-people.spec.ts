import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

// Somebody invited to one project out of two, told in order: what the owner reads before
// inviting, what the person finds, and how the owner opens the rest later.
test.describe.configure({ mode: 'serial' })

const SLUG = 'limited-people'
const marta = {
  name: 'Marta Villa',
  email: 'marta.villa@example.com',
  password: 'only-the-contracts-1',
}
/** In a page of every project, so that the search says which ones somebody reaches. */
const WORD = 'quartz'

let owner: BrowserContext
let person: BrowserContext
let page: Page
let theirs: Page
let workspaceId: string
let link: string
const lines: string[][] = []

const line = (id: string) => page.locator(`[data-line="${id}"]`)
const personLine = () => page.locator('[data-line^="person:"]').filter({ hasText: marta.name })
/** A project of this workspace in their sidebar, where their personal one has a General too. */
const inSidebar = (name: string) =>
  theirs
    .getByRole('complementary', { name: 'Workspace' })
    .locator(`a[href="/w/${SLUG}/p/${name.toLowerCase().replaceAll(' ', '-')}"]`)

async function write(projectId: string, title: string) {
  const created = await owner.request.post(`/api/v1/projects/${projectId}/pages`, {
    data: { title, markdown: `The ${WORD} report.` },
  })
  expect(created.ok()).toBe(true)
}

async function openProject(name: string) {
  const created = await owner.request.post(`/api/v1/workspaces/${workspaceId}/projects`, {
    data: { name, visibility: 'workspace', default_level_rank: 10 },
  })
  expect(created.ok()).toBe(true)
  const { id } = (await created.json()) as { id: string }
  await write(id, `${name} ${WORD}`)
}

/** The sidebar and the search of the person name `seen`, and nothing of `hidden`. */
async function expectTheyReach(seen: string[], hidden: string[]) {
  await theirs.goto(`/w/${SLUG}/search?q=${WORD}`)
  const results = theirs.getByRole('main')
  for (const name of seen) {
    await expect(results.getByText(`${name} ${WORD}`).first()).toBeVisible()
    await expect(inSidebar(name)).toBeVisible()
  }
  for (const name of hidden) {
    await expect(results.getByText(`${name} ${WORD}`)).toHaveCount(0)
    await expect(inSidebar(name)).toHaveCount(0)
  }
}

/** Whether the workspace is still among theirs, for the server. */
async function theyBelong(): Promise<boolean> {
  const me = (await (await person.request.get('/api/v1/auth/me')).json()) as {
    workspaces: { slug: string }[]
  }
  return me.workspaces.some((workspace) => workspace.slug === SLUG)
}

test.beforeAll(async ({ browser }) => {
  owner = await browser.newContext()
  page = await owner.newPage()
  lines.push(watchConsole(page))
  await signInAdmin(owner.request)
  workspaceId = (await createWorkspace(owner.request, 'Limited People', SLUG)).id
  // Every workspace starts with one project, General.
  const [general] = (await (
    await owner.request.get(`/api/v1/workspaces/${workspaceId}/projects`)
  ).json()) as { id: string; name: string }[]
  expect(general?.name).toBe('General')
  await write(general!.id, `General ${WORD}`)
  await openProject('Contracts')
  person = await browser.newContext()
  theirs = await person.newPage()
  lines.push(watchConsole(theirs))
})

test.afterAll(async () => {
  await owner?.close()
  await person?.close()
})

test('the owner invites a person to one project out of two, and reads what they will see', async () => {
  await page.goto(`/settings/w/${SLUG}/people`)
  await page.getByRole('button', { name: 'Invite someone' }).click()
  const dialog = page.getByRole('dialog', { name: 'Invite someone to Limited People' })
  const answer = dialog.getByRole('group', { name: 'What they will see' })
  await expect(answer).toContainText('The person you invite will open')
  await dialog.getByRole('textbox', { name: 'Email' }).fill(marta.email)
  await dialog.getByRole('radio', { name: 'Only the ones I choose' }).click()
  await expect(answer).toContainText("Marta won't see any project for now.")

  // Without a project there is nothing to send.
  await dialog.getByRole('button', { name: 'Send the invite' }).click()
  await expect(answer.getByRole('alert')).toContainText('Pick at least one project')

  await dialog.getByRole('checkbox', { name: 'Contracts' }).click()
  await expect(answer).toContainText('Marta will open only Contracts, and will be able to write.')
  await expect(answer).toContainText("They won't see General, not even in search")
  await dialog.getByRole('button', { name: 'Send the invite' }).click()

  const ready = page.getByRole('dialog', { name: 'Invite ready' })
  link = await ready.getByRole('textbox', { name: `Link for ${marta.email}` }).inputValue()
  await ready.getByRole('button', { name: 'Done' }).click()

  const waiting = page.locator('[data-line^="invite:"]')
  await expect(waiting).toContainText('Will be able to write, only 1 project')
  await waiting.getByRole('button', { name: new RegExp(marta.email) }).click()
  await expect(waiting).toContainText('Will open only Contracts.')
})

test('the person reads it, joins and finds that project only', async () => {
  await theirs.goto(link)
  await expect(
    theirs.getByText('You will see only Contracts, and you will be able to write.'),
  ).toBeVisible()
  await theirs.getByRole('textbox', { name: 'Your name' }).fill(marta.name)
  await theirs.getByLabel('Choose a password', { exact: true }).fill(marta.password)
  await theirs.getByRole('button', { name: 'Create account and join' }).click()
  await expect(theirs).toHaveURL(new RegExp(`/w/${SLUG}$`))
  await expectTheyReach(['Contracts'], ['General'])

  // Their own line says it, and nothing there can be changed.
  await theirs.goto(`/settings/w/${SLUG}/people`)
  const own = theirs.locator('[data-line^="person:"]').filter({ hasText: marta.name })
  await expect(own).toContainText('only 1 project')
  await own.getByRole('button', { name: new RegExp(marta.name) }).click()
  await expect(own.getByText('Which projects you see')).toBeVisible()
  await expect(own.getByRole('listitem')).toHaveText([/Contracts/])
  await expect(theirs.getByRole('radio')).toHaveCount(0)
  await expect(theirs.getByRole('button', { name: 'Invite someone' })).toHaveCount(0)
})

test('a new open project does not appear for them', async () => {
  await openProject('Research')
  await expectTheyReach(['Contracts'], ['General', 'Research'])
  const projects = (await (
    await person.request.get(`/api/v1/workspaces/${workspaceId}/projects`)
  ).json()) as { name: string }[]
  expect(projects.map((project) => project.name)).toEqual(['Contracts'])

  await page.goto(`/settings/w/${SLUG}/people?view=projects`)
  await expect(
    page.locator('[data-line^="project:"]').filter({ hasText: 'Research' }),
  ).toContainText(`Everyone opens it, except ${marta.name}`)
})

test('a suspended person is out until they are reactivated, with the same project', async () => {
  await page.goto(`/settings/w/${SLUG}/people`)
  await personLine()
    .getByRole('button', { name: new RegExp(marta.name) })
    .click()
  await personLine().getByRole('button', { name: 'Suspend' }).click()
  const question = page.getByRole('dialog', { name: 'Suspend Marta?' })
  await expect(question).toContainText("They won't be able to get into this workspace")
  await question.getByRole('button', { name: 'Suspend' }).click()
  await expect(personLine()).toContainText("Suspended, can't get in")
  expect(await theyBelong()).toBe(false)

  await personLine().getByRole('button', { name: 'Reactivate' }).click()
  await expect(personLine()).toContainText('Writes, only 1 project')
  expect(await theyBelong()).toBe(true)
  await expectTheyReach(['Contracts'], ['General', 'Research'])
})

test('the owner opens everything to them from their panel', async () => {
  await page.goto(`/settings/w/${SLUG}/people`)
  await personLine()
    .getByRole('button', { name: new RegExp(marta.name) })
    .click()
  await personLine().getByRole('radio', { name: /^All$/ }).click()
  await expect(personLine()).toContainText('Marta will also see General and Research.')
  await personLine().getByRole('button', { name: 'Save', exact: true }).click()
  await expect(personLine()).toContainText('Saved: Marta sees all open projects.')
  await expect(personLine()).toContainText('Writes, all projects')
  await expectTheyReach(['Contracts', 'General', 'Research'], [])

  // And what is created from now on.
  await openProject('Archive plan')
  await expectTheyReach(['Contracts', 'General', 'Research', 'Archive plan'], [])
})

test('a level is renamed, taken back and added', async () => {
  await page.goto(`/settings/w/${SLUG}/people?open=ws.levels`)
  const levels = line('ws.levels')
  await expect(levels.getByRole('listitem').filter({ hasText: 'Internal' })).toContainText(
    'Everyone reads it',
  )
  await levels.getByRole('button', { name: 'Edit Restricted' }).click()
  await levels.getByRole('textbox', { name: 'Name of the level' }).fill('Managers')
  await levels.getByRole('button', { name: 'Save', exact: true }).click()
  const named = levels.getByRole('button', { name: /^Confidentiality levels/ })
  await expect(named).toContainText('Public, Internal, Managers, and Confidential')
  await levels.getByRole('button', { name: 'Undo' }).click()
  await expect(named).toContainText('Public, Internal, Restricted, and Confidential')

  await levels.getByRole('button', { name: 'Add a level' }).click()
  const add = page.getByRole('dialog', { name: 'Add a level' })
  await add.getByRole('textbox', { name: 'What it is called' }).fill('Board')
  await add.getByRole('button', { name: 'Add', exact: true }).click()
  await expect(levels.getByRole('listitem').last()).toContainText('Board')
  await expect(levels.getByRole('listitem').last()).toContainText('One person reads it')
  await page.reload()
  await page.getByRole('button', { name: /^Advanced/ }).click()
  await expect(named).toContainText('Board')
})

test('who can invite guests is saved, and taken back', async () => {
  await page.goto(`/settings/w/${SLUG}/allowed?open=ws.mayGuests`)
  const guests = line('ws.mayGuests')
  const value = guests.getByRole('button', { name: /^Invite guests/ })
  const stored = async () =>
    (
      (await (await owner.request.get(`/api/v1/workspaces/${workspaceId}/settings`)).json()) as {
        guests: string
      }
    ).guests
  await expect(
    guests.getByRole('radio', { name: 'Who manages the workspace', exact: true }),
  ).toBeChecked()
  await guests.getByRole('radio', { name: /^Whoever manages a channel too/ }).click()
  await expect(value).toContainText('Whoever manages a channel too')
  expect(await stored()).toBe('managers')
  await guests.getByRole('button', { name: 'Undo' }).click()
  await expect(value).toContainText('Who manages the workspace')
  expect(await stored()).toBe('admins')
})

test('nothing unexpected was logged', () => {
  expect(lines.flat()).toEqual([])
})
