import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { addMember, createWorkspace, signedIn, signInAdmin, watchConsole } from './support'

// One page and one database given to single people: a guest from outside, and a member who does
// not have the project. In order: who can see it, what they read, and how it ends.
test.describe.configure({ mode: 'serial' })

const SLUG = 'page-grants'
const gina = {
  name: 'Gina Rossi',
  email: 'gina@partner.example.com',
  password: 'partner-only-pages',
}
const leo = { name: 'Leo Conti', email: 'leo@example.com', password: 'one-database-please' }
const nora = { name: 'Nora Gallo', email: 'nora@example.com', password: 'the-whole-project-1' }

let owner: BrowserContext
let guest: BrowserContext
let member: BrowserContext
let page: Page
let theirs: Page
let workspaceId: string
let briefId: string
let casesId: string
let problems: string[] = []

const api = async <T>(
  method: 'post' | 'patch' | 'get',
  url: string,
  data?: unknown,
): Promise<T> => {
  const response = await owner.request[method](`/api/v1${url}`, data ? { data } : {})
  expect(response.ok(), `${url}: ${await response.text()}`).toBe(true)
  return (await response.json()) as T
}
const dialog = () => page.getByRole('dialog', { name: 'Share', exact: true })
const entry = (name: string) => dialog().getByRole('listitem').filter({ hasText: name })
const sidebarOf = (screen: Page) => screen.getByRole('complementary', { name: 'Workspace' })

async function openShare(id: string) {
  await page.goto(`/w/${SLUG}/p/general/pages/${id}`)
  await page.getByRole('button', { name: 'Share', exact: true }).click()
  await expect(dialog().getByRole('heading', { name: /can see this$/ })).toBeVisible()
}

test.beforeAll(async ({ browser }) => {
  test.setTimeout(90_000)
  owner = await browser.newContext()
  page = await owner.newPage()
  problems = watchConsole(page)
  await signInAdmin(owner.request)
  workspaceId = (await createWorkspace(owner.request, 'Page Grants', SLUG)).id
  const [general] = await api<{ id: string }[]>('get', `/workspaces/${workspaceId}/projects`)
  const project = general!.id
  const brief = await api<{ id: string }>('post', `/projects/${project}/pages`, {
    title: 'Partner brief',
    level_rank: 0,
  })
  briefId = brief.id
  await api('post', `/projects/${project}/pages`, {
    title: 'Delivery plan',
    parent_id: briefId,
    level_rank: 0,
  })
  const cases = await api<{ id: string }>('post', `/projects/${project}/databases`, {
    title: 'Support cases',
    level_rank: 0,
  })
  casesId = cases.id
  await addMember(owner.request, browser, workspaceId, leo)
  await addMember(owner.request, browser, workspaceId, nora)
  const members = await api<{ user_id: string; name: string }[]>(
    'get',
    `/workspaces/${workspaceId}/members`,
  )
  const leoId = members.find((one) => one.name === leo.name)!.user_id
  await api('patch', `/workspaces/${workspaceId}/members/${leoId}`, {
    all_projects: false,
    projects: [],
  })
  const who = await api<{ id: string }>('post', `/databases/${casesId}/properties`, {
    name: 'Who',
    type: 'person',
    config: {},
  })
  await api('post', `/databases/${casesId}/rows`, {
    title: 'Printer on fire',
    values: { [who.id]: [leoId] },
  })
  await api('post', `/databases/${casesId}/rows`, { title: 'Payroll question' })
  await api('patch', `/databases/${casesId}`, { restricted_by: [who.id] })

  const channel = await api<{ id: string }>('post', `/projects/${project}/channels`, {
    name: 'with-partner',
    level_rank: 0,
  })
  const invited = await api<{ invites: { token: string }[] }>(
    'post',
    `/workspaces/${workspaceId}/guests`,
    { emails: [gina.email], conversation_ids: [channel.id] },
  )
  guest = await browser.newContext()
  const accepted = await guest.request.post(
    `/api/v1/auth/invites/${invited.invites[0]!.token}/accept`,
    { data: { name: gina.name, password: gina.password } },
  )
  expect(accepted.ok()).toBe(true)
  theirs = await guest.newPage()
  member = await signedIn(browser, leo)
})

test.afterAll(async () => {
  await owner?.close()
  await guest?.close()
  await member?.close()
})

test('sharing a page with a guest says who sees it and why', async () => {
  await page.goto(`/w/${SLUG}/p/general/pages/${briefId}`)
  await page.locator('.bn-editor').click()
  await page.keyboard.type('What we build together.')
  await expect(page.getByRole('status').filter({ hasText: /^Saved$/ })).toBeVisible()
  await openShare(briefId)
  await expect(entry('Ada Lovelace')).toContainText('Manages the workspace')
  await expect(entry(leo.name)).toHaveCount(0)
  await dialog().getByLabel('Share with one person').selectOption({ label: gina.name })
  await dialog().getByLabel('What they can do').selectOption('comment')
  await dialog()
    .getByRole('button', { name: `Share with ${gina.name}` })
    .click()
  await expect(entry(gina.name)).toContainText('External')
  await expect(entry(gina.name)).toContainText('Can read and comment')
})

test('the guest finds it in the sidebar, reads it alone and comments', async () => {
  await theirs.goto('/')
  await sidebarOf(theirs).getByRole('link', { name: 'Partner brief' }).click()
  await expect(theirs.getByRole('heading', { level: 1, name: 'Partner brief' })).toBeVisible()
  await expect(theirs.getByText('What we build together.')).toBeVisible()
  // The page inside is not even named.
  await expect(theirs.getByText('Delivery plan')).toHaveCount(0)
  await theirs.getByRole('textbox', { name: 'Write a comment' }).fill('Is March confirmed?')
  await theirs.getByRole('button', { name: 'Comment', exact: true }).click()
  await expect(theirs.getByRole('listitem').getByText('Is March confirmed?')).toBeVisible()

  // The address the team uses leads the guest to the page as well.
  await theirs.goto(`/w/${SLUG}/p/general/pages/${briefId}`)
  await expect(theirs).toHaveURL(/\/shared\//)
  await expect(theirs.getByRole('heading', { level: 1, name: 'Partner brief' })).toBeVisible()
})

test('the pages inside go along only by choice, and what is open closes at once', async () => {
  await openShare(briefId)
  await entry(gina.name)
    .getByRole('button', { name: /^Change what/ })
    .click()
  await entry(gina.name)
    .getByRole('switch', { name: /Pages inside this one too/ })
    .click()
  await entry(gina.name).getByRole('button', { name: 'Save' }).click()
  await expect(entry(gina.name)).toContainText('Pages inside too')
  await expect(theirs.getByRole('link', { name: 'Delivery plan' }).first()).toBeVisible()

  await page.goto(`/settings/w/${SLUG}/people?open=ws.guests`)
  const guests = page.locator('[data-line="ws.guests"]')
  await expect(guests).toContainText('Can open:')
  await expect(guests.getByRole('link', { name: 'Partner brief' })).toBeVisible()

  await openShare(briefId)
  await entry(gina.name)
    .getByRole('button', { name: /^Stop sharing/ })
    .click()
  await expect(entry(gina.name)).toHaveCount(0)
  await expect(
    theirs.getByRole('heading', { name: "This page isn't shared with you" }),
  ).toBeVisible()
  await expect(theirs.getByText('What we build together.')).toHaveCount(0)
  await expect(sidebarOf(theirs).getByRole('link', { name: 'Partner brief' })).toHaveCount(0)
})

test('a database goes to a member without the project, with only their rows', async () => {
  await openShare(casesId)
  await dialog().getByLabel('Share with one person').selectOption({ label: leo.name })
  await dialog()
    .getByRole('button', { name: `Share with ${leo.name}` })
    .click()
  await expect(entry(leo.name)).toContainText('Can read')
  await expect(entry(leo.name)).not.toContainText('External')

  const screen = await member.newPage()
  await screen.goto(`/w/${SLUG}`)
  await sidebarOf(screen).getByRole('link', { name: 'Support cases' }).click()
  await expect(screen.getByText('Printer on fire').first()).toBeVisible()
  await expect(screen.getByText('Payroll question')).toHaveCount(0)
})

test('what a person shared stops when they leave, until somebody confirms it', async ({
  browser,
}) => {
  const members = `/workspaces/${workspaceId}/members`
  const people = await api<{ user_id: string; name: string }[]>('get', members)
  const idOf = (name: string) => people.find((one) => one.name === name)!.user_id
  await api('patch', `${members}/${idOf(nora.name)}`, { role: 'admin' })
  const context = await signedIn(browser, nora)
  const shared = await context.request.put(`/api/v1/pages/${briefId}/grants/${idOf(gina.name)}`, {
    data: { access: 'read', include_inside: false, expires_at: null },
  })
  expect(shared.ok(), await shared.text()).toBe(true)
  await context.close()
  const listed = sidebarOf(theirs).getByRole('link', { name: 'Partner brief' })
  await expect(listed).toBeVisible()

  await api('patch', `${members}/${idOf(nora.name)}`, { status: 'suspended' })
  await expect(listed).toHaveCount(0)
  await openShare(briefId)
  await expect(entry(gina.name)).toContainText('Stopped')
  await entry(gina.name)
    .getByRole('button', { name: /^Confirm sharing/ })
    .click()
  await entry(gina.name).getByRole('button', { name: 'Save' }).click()
  await expect(entry(gina.name)).not.toContainText('Stopped')
  await expect(listed).toBeVisible()
  await api('patch', `${members}/${idOf(nora.name)}`, { status: 'active', role: 'editor' })

  // A page made private is taken back, and says so first.
  await page.goto(`/w/${SLUG}/p/general/pages/${briefId}`)
  await page.getByRole('button', { name: 'Page actions' }).click()
  await page.getByRole('menuitem', { name: 'Make private' }).click()
  await page.getByRole('button', { name: 'Preview access' }).click()
  await expect(page.getByText(`No longer shared with: ${gina.name}.`)).toBeVisible()
})

test('a database is kept for some people of its project, and closes for the rest', async ({
  browser,
}) => {
  const context = await signedIn(browser, nora)
  const screen = await context.newPage()
  await screen.goto(`/w/${SLUG}/p/general/pages/${casesId}`)
  const listed = sidebarOf(screen).getByRole('link', { name: 'Support cases' })
  await expect(listed).toBeVisible()
  await expect(screen).toHaveTitle(/Support cases/)

  await openShare(casesId)
  const save = dialog().getByRole('button', { name: 'Save' })
  await dialog().getByLabel('Who in the project can open it').selectOption('some')
  await expect(dialog().getByRole('checkbox', { name: nora.name })).not.toBeChecked()
  await save.click()
  // Leo has it without the project: that ends first, by hand.
  await expect(dialog().getByRole('alert')).toContainText('Remove them first')
  await entry(leo.name)
    .getByRole('button', { name: /^Stop sharing/ })
    .click()
  await expect(entry(leo.name)).toHaveCount(0)
  await save.click()
  await expect(dialog()).toHaveCount(0)
  await expect(listed).toHaveCount(0)
  await expect(screen).not.toHaveTitle(/Support cases/)

  await openShare(casesId)
  await expect(entry(nora.name)).toHaveCount(0)
  await dialog().getByRole('checkbox', { name: nora.name }).click()
  await save.click()
  await expect(dialog()).toHaveCount(0)
  await openShare(casesId)
  await expect(entry(nora.name)).toContainText('One of the people')
  await expect(listed).toBeVisible()
  await context.close()
  expect(problems).toEqual([])
})
