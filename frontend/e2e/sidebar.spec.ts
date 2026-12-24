import { expect, test } from '@playwright/test'
import type { BrowserContext, Locator, Page } from '@playwright/test'
import { addMember, createWorkspace, signedIn, signInAdmin, ada, watchConsole } from './support'

// The sidebar each person arranges for themselves, in a workspace of its own.
test.describe.configure({ mode: 'serial' })

const bea = { name: 'Bea Arthur', email: 'bea.sidebar@example.com', password: 'golden-girls-85' }
const defaultTools = ['Home', 'Inbox', 'My tasks', 'Ask Syna']

let workspace: { id: string; slug: string }
let adaContext: BrowserContext
let page: Page
let problems: string[]

const tools = (target: Page) => target.getByRole('navigation', { name: 'Main' }).getByRole('link')

async function toolNames(target: Page): Promise<string[]> {
  return (await tools(target).allInnerTexts()).map((text) => text.split('\n')[0]!.trim())
}

/** Opens the "…" of a row (it shows on hover) and picks an item. */
async function rowMenu(target: Page, row: Locator, name: string, item: string) {
  await row.hover()
  await target.getByRole('button', { name: `Options for ${name}` }).click()
  await target.getByRole('menuitem', { name: item, exact: true }).click()
}

/** The same menu, from a right click on the row. */
async function rightClickMenu(target: Page, row: Locator, item: string) {
  await row.click({ button: 'right' })
  await target.getByRole('menuitem', { name: item, exact: true }).click()
}

const sidebarOf = (target: Page) => target.getByRole('complementary', { name: 'Workspace' })

async function openSolo(target: Page) {
  await target.goto(`/w/${workspace.slug}`)
  await sidebarOf(target)
    .getByRole('button', { name: /Switch workspace/ })
    .click()
  await target.getByRole('menuitemradio', { name: 'Only Sidebar Co' }).click()
}

/** The sidebar's section order, from its headers and the tools block. */
async function sectionOrder(target: Page): Promise<string[]> {
  return sidebarOf(target).locator('h2').allInnerTexts()
}

/** Waits for the debounced save to reach the server. */
function saved(target: Page) {
  return target.waitForResponse(
    (response) =>
      response.url().endsWith(`/workspaces/${workspace.id}/sidebar`) &&
      response.request().method() === 'PUT' &&
      response.ok(),
  )
}

test.beforeAll(async ({ browser, request }) => {
  await signInAdmin(request)
  workspace = await createWorkspace(request, 'Sidebar Co', 'sidebar-co')
  for (const name of ['Engineering', 'Product']) {
    const project = await request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name, default_level_rank: 10 },
    })
    expect(project.ok()).toBe(true)
  }
  const projects = (await (
    await request.get(`/api/v1/workspaces/${workspace.id}/projects`)
  ).json()) as { id: string; name: string }[]
  const engineering = projects.find((project) => project.name === 'Engineering')!
  const channel = await request.post(`/api/v1/projects/${engineering.id}/channels`, {
    data: { name: 'releases' },
  })
  expect(channel.ok()).toBe(true)
  await addMember(request, browser, workspace.id, bea)
  adaContext = await signedIn(browser, ada)
  page = await adaContext.newPage()
  problems = watchConsole(page)
})

test.afterAll(async () => {
  await adaContext?.close()
})

test('a person sees their daily tools, All projects first, and no Favourites', async () => {
  await page.goto(`/w/${workspace.slug}`)
  await expect(tools(page).first()).toBeVisible()
  expect(await toolNames(page)).toEqual(defaultTools)
  const sidebar = sidebarOf(page)
  await expect(sidebar.getByRole('heading', { name: 'Favourites' })).toHaveCount(0)
  const firstProject = sidebar.locator('#sidebar-section-projects').getByRole('link').first()
  // The count spans every workspace of the person, which other suites may add to.
  await expect(firstProject).toHaveAccessibleName(/^All projects \d+$/)
  await expect(firstProject).toHaveAttribute('href', /^\/w\/[^/]+\/projects$/)
  // The pages that left the top are a name away in the palette.
  for (const name of ['Review inbox', 'Knowledge graph', 'People', 'Settings']) {
    await page.keyboard.press('ControlOrMeta+k')
    const palette = page.getByRole('dialog')
    await palette.getByRole('combobox').fill(name)
    await expect(palette.getByRole('option', { name, exact: true })).toBeVisible()
    await page.keyboard.press('Escape')
  }
})

test('a hidden tool leaves the sidebar, waits under More and in the palette', async () => {
  await openSolo(page)
  await expect(tools(page).first()).toBeVisible()
  const before = await toolNames(page)

  const save = saved(page)
  const inbox = tools(page).filter({ hasText: 'Inbox' })
  await rowMenu(page, inbox, 'Inbox', 'Hide')
  await expect(inbox).toHaveCount(0)
  await expect(page.getByText('“Inbox” hidden', { exact: true })).toBeVisible()
  await save

  const more = page.getByRole('button', { name: /^More/ })
  await expect(more).toContainText('1 hidden')
  await more.click()
  await expect(page.getByRole('button', { name: 'Show Inbox again' })).toBeVisible()

  // The palette still finds it, and following it does not show it again.
  await page.keyboard.press('ControlOrMeta+k')
  const palette = page.getByRole('dialog')
  await palette.getByRole('combobox').fill('Inbox')
  await palette.getByRole('option', { name: 'Inbox', exact: true }).click()
  await expect(page).toHaveURL(/\/inbox$/)
  await expect(inbox).toHaveCount(0)

  const shown = saved(page)
  await page.getByRole('button', { name: 'Show Inbox again' }).click()
  await expect(inbox).toHaveCount(1)
  await shown
  expect(await toolNames(page)).toEqual(before)
})

test('tools reordered with the menu stay so after a reload and on another device', async ({
  browser,
}) => {
  await page.goto(`/w/${workspace.slug}`)
  const save = saved(page)
  const reordered = ['Home', 'My tasks', 'Inbox', 'Ask Syna']
  await rightClickMenu(page, tools(page).filter({ hasText: 'Inbox' }), 'Move down')
  await expect.poll(() => toolNames(page)).toEqual(reordered)
  await save

  await page.reload()
  await expect(tools(page).first()).toBeVisible()
  expect(await toolNames(page)).toEqual(reordered)

  const other = await signedIn(browser, ada)
  const second = await other.newPage()
  await openSolo(second)
  await expect(tools(second).first()).toBeVisible()
  await expect.poll(() => toolNames(second)).toEqual(reordered)
  await other.close()
})

test('a tool dragged onto another takes its place', async () => {
  await page.goto(`/w/${workspace.slug}`)
  const save = saved(page)
  const inbox = tools(page).filter({ hasText: 'Inbox' })
  const home = tools(page).filter({ hasText: 'Home' })
  await expect(inbox).toHaveAttribute('draggable', 'true')
  await inbox.dragTo(home, { targetPosition: { x: 20, y: 2 } })
  await expect.poll(async () => (await toolNames(page))[0]).toBe('Inbox')
  await save
})

test('whole sections move, and come back from the reset', async () => {
  await page.goto(`/w/${workspace.slug}`)
  await expect(page.getByRole('heading', { name: 'Projects' })).toBeVisible()
  const save = saved(page)
  await rowMenu(
    page,
    sidebarOf(page).getByRole('button', { name: 'Conversations', exact: true }),
    'the Conversations section',
    'Move up',
  )
  await expect.poll(() => sectionOrder(page)).toEqual(['Conversations', 'Projects'])
  await save
  await page.reload()
  await expect.poll(() => sectionOrder(page)).toEqual(['Conversations', 'Projects'])
})

test('a hidden project and channel go only from this person’s sidebar', async ({ browser }) => {
  await page.goto(`/w/${workspace.slug}`)
  const sidebar = page.getByRole('complementary', { name: 'Workspace' })
  await expect(sidebar.getByRole('link', { name: 'Product' })).toBeVisible()
  // Each hide is saved before the next, so that the answer awaited is the second one's.
  const first = saved(page)
  await rightClickMenu(page, sidebar.getByRole('link', { name: 'Product' }), 'Hide')
  await expect(sidebar.getByRole('link', { name: 'Product' })).toHaveCount(0)
  // The first time, the toast says it is only this sidebar.
  await expect(page.getByText(/Hidden from your sidebar only/).first()).toBeVisible()
  await first

  const save = saved(page)
  await rowMenu(page, sidebar.getByRole('link', { name: /^releases/ }), 'releases', 'Hide')
  await expect(sidebar.getByRole('link', { name: /^releases/ })).toHaveCount(0)
  await save

  const more = page.getByRole('button', { name: /^More/ })
  await expect(more).toContainText('2 hidden')
  await more.click()
  await expect(page.getByRole('button', { name: 'Show Product again' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Show releases again' })).toBeVisible()

  // Bea's sidebar is her own: everything is there, in the usual order.
  const beaContext = await signedIn(browser, bea)
  const beas = await beaContext.newPage()
  await openSolo(beas)
  const beaSidebar = beas.getByRole('complementary', { name: 'Workspace' })
  await expect(beaSidebar.getByRole('link', { name: 'Product' })).toBeVisible()
  await expect.poll(() => sectionOrder(beas)).toEqual(['Projects', 'Conversations'])
  expect(await toolNames(beas)).toEqual(defaultTools)
  await expect(beas.getByRole('button', { name: /^More/ })).toHaveCount(0)
  await beaContext.close()
})

test('the reset puts the usual sidebar back', async () => {
  await page.goto(`/w/${workspace.slug}`)
  const more = page.getByRole('button', { name: /^More/ })
  await more.click()
  await page.getByRole('button', { name: 'Reset sidebar' }).click()
  const reset = page.waitForResponse(
    (response) => response.url().endsWith('/sidebar') && response.request().method() === 'DELETE',
  )
  await page.getByRole('dialog').getByRole('button', { name: 'Reset' }).click()
  await reset
  const sidebar = page.getByRole('complementary', { name: 'Workspace' })
  await expect(sidebar.getByRole('link', { name: 'Product' })).toBeVisible()
  await expect.poll(() => sectionOrder(page)).toEqual(['Projects', 'Conversations'])
  expect(await toolNames(page)).toEqual(defaultTools)
  await expect(page.getByRole('button', { name: /^More/ })).toHaveCount(0)
  await page.reload()
  await expect(sidebar.getByRole('link', { name: 'Product' })).toBeVisible()
  expect(problems).toEqual([])
})

test('when the arrangement cannot load, the menus say so and Retry brings it back', async () => {
  // A page of its own: the failed requests are expected here.
  const other = await adaContext.newPage()
  let failing = true
  await other.route(`**/api/v1/workspaces/${workspace.id}/sidebar`, (route) =>
    failing && route.request().method() === 'GET'
      ? route.fulfill({ status: 503, json: { detail: 'Unavailable' } })
      : route.fallback(),
  )
  await other.goto(`/w/${workspace.slug}`)
  const home = tools(other).filter({ hasText: 'Home' })
  await expect(home).toBeVisible()
  await home.hover()
  await other.getByRole('button', { name: 'Options for Home' }).click()
  await expect(other.getByText('Could not load your sidebar arrangement.')).toBeVisible()
  await expect(other.getByRole('menuitem', { name: 'Move down' })).toHaveCount(0)
  failing = false
  await other.getByRole('menuitem', { name: 'Retry' }).click()
  await expect(other.getByRole('menuitem', { name: 'Move down' })).toBeVisible()
  await other.close()
})

test('the list scrolls only up and down, with long Italian labels too', async () => {
  const created = await adaContext.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
    data: {
      name: 'Pianificazione trimestrale del lancio internazionale',
      visibility: 'workspace',
      default_level_rank: 10,
      fact_review_mode: 'auto',
    },
  })
  expect(created.ok()).toBe(true)
  await adaContext.request.patch('/api/v1/auth/me', { data: { language: 'it' } })
  try {
    await page.goto(`/w/${workspace.slug}`)
    const aside = page.locator('aside').first()
    const list = aside.locator('div.overflow-y-auto').first()
    const widths = () => list.evaluate((element) => [element.scrollWidth, element.clientWidth])
    const allProjects = aside.getByRole('link', { name: /^Tutti i progetti/ })
    await expect(allProjects).toBeVisible()
    const long = aside.getByRole('link', { name: /^Pianificazione trimestrale/ })
    await expect(long).toBeVisible()
    let [scroll, client] = await widths()
    expect(scroll).toBe(client)
    for (const row of [long, allProjects]) {
      await row.hover()
      ;[scroll, client] = await widths()
      expect(scroll).toBe(client)
    }
  } finally {
    await adaContext.request.patch('/api/v1/auth/me', { data: { language: 'en' } })
  }
})

test('a folded section stays folded after a reload and still counts what waits', async ({
  browser,
}) => {
  // Bea writes to Ada directly: one message waiting for her.
  const me = (await (await adaContext.request.get('/api/v1/auth/me')).json()) as {
    user: { id: string }
  }
  const beaContext = await signedIn(browser, bea)
  const direct = await beaContext.request.post(
    `/api/v1/workspaces/${workspace.id}/direct-conversations`,
    { data: { user_ids: [me.user.id] } },
  )
  expect(direct.ok()).toBe(true)
  const { id } = (await direct.json()) as { id: string }
  const sent = await beaContext.request.post(`/api/v1/conversations/${id}/messages`, {
    data: { body: 'Are the release notes ready?' },
  })
  expect(sent.ok()).toBe(true)
  await beaContext.close()

  await page.goto(`/w/${workspace.slug}`)
  const sidebar = sidebarOf(page)
  // The whole title folds it, the name as much as the arrow, as for the other sections.
  const conversations = sidebar.getByRole('button', { name: 'Conversations', exact: true })
  await expect(sidebar.getByRole('link', { name: 'Threads' })).toBeVisible()
  await conversations.getByText('Conversations', { exact: true }).click()
  await expect(conversations).toHaveAttribute('aria-expanded', 'false')
  // Folding never opens a conversation.
  expect(new URL(page.url()).pathname).not.toMatch(/\/c(\/|$)/)
  await expect(sidebar.getByRole('link', { name: 'Threads' })).toBeHidden()
  await expect(sidebar.getByLabel('1 waiting for you', { exact: true })).toBeVisible()

  await page.reload()
  const unfold = sidebar.getByRole('button', { name: 'Conversations', exact: true })
  await expect(unfold).toHaveAttribute('aria-expanded', 'false')
  await expect(sidebar.getByRole('link', { name: 'Threads' })).toBeHidden()
  await expect(sidebar.getByLabel('1 waiting for you', { exact: true })).toBeVisible()

  // Projects folds from its title, and both open again.
  const projects = sidebar.getByRole('button', { name: 'Projects', exact: true })
  await projects.click()
  await expect(projects).toHaveAttribute('aria-expanded', 'false')
  await expect(sidebar.getByRole('link', { name: /^All projects/ })).toBeHidden()
  await projects.click()
  await unfold.click()
  await expect(sidebar.getByRole('link', { name: 'Threads' })).toBeVisible()
  await expect(sidebar.getByRole('link', { name: /^All projects/ })).toBeVisible()
  expect(problems).toEqual([])
})
