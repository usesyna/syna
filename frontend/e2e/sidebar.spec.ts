import { expect, test } from '@playwright/test'
import type { BrowserContext, Locator, Page } from '@playwright/test'
import { addMember, createWorkspace, signedIn, signInAdmin, ada, watchConsole } from './support'

// The sidebar each person arranges for themselves, in a workspace of its own.
test.describe.configure({ mode: 'serial' })

const bea = { name: 'Bea Arthur', email: 'bea.sidebar@example.com', password: 'golden-girls-85' }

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
  await adaContext.close()
})

test('a hidden tool leaves the sidebar, waits under More and in the palette', async () => {
  await page.goto(`/w/${workspace.slug}`)
  // Entries that depend on the instance and the projects are there before counting.
  await expect(tools(page).filter({ hasText: 'Automations' })).toBeVisible()
  await expect(tools(page).filter({ hasText: 'Connect an agent' })).toBeVisible()
  const before = await toolNames(page)
  expect(before.slice(0, 3)).toEqual(['Home', 'Ask Syna', 'Search'])

  const save = saved(page)
  await rowMenu(page, tools(page).filter({ hasText: 'Memories' }), 'Memories', 'Hide')
  await expect(tools(page).filter({ hasText: 'Memories' })).toHaveCount(0)
  await expect(page.getByText('“Memories” hidden', { exact: true })).toBeVisible()
  await save

  const more = page.getByRole('button', { name: /^More/ })
  await expect(more).toContainText('1 hidden')
  await more.click()
  await expect(page.getByRole('button', { name: 'Show Memories again' })).toBeVisible()

  // The palette still finds it, and following it does not show it again.
  await page.keyboard.press('ControlOrMeta+k')
  const palette = page.getByRole('dialog')
  await palette.getByRole('combobox').fill('Memories')
  await palette.getByRole('option', { name: 'Memories' }).first().click()
  await expect(page).toHaveURL(new RegExp(`/w/${workspace.slug}/memories`))
  await expect(tools(page).filter({ hasText: 'Memories' })).toHaveCount(0)

  const shown = saved(page)
  await page.getByRole('button', { name: 'Show Memories again' }).click()
  await expect(tools(page).filter({ hasText: 'Memories' })).toHaveCount(1)
  await shown
  expect(await toolNames(page)).toEqual(before)
})

test('tools reordered with the menu stay so after a reload and on another device', async ({
  browser,
}) => {
  await page.goto(`/w/${workspace.slug}`)
  const save = saved(page)
  await rightClickMenu(page, tools(page).filter({ hasText: 'Search' }), 'Move up')
  await expect.poll(() => toolNames(page)).toEqual(expect.arrayContaining(['Search']))
  expect((await toolNames(page)).slice(0, 3)).toEqual(['Home', 'Search', 'Ask Syna'])
  await save

  await page.reload()
  await expect(tools(page).first()).toBeVisible()
  expect((await toolNames(page)).slice(0, 3)).toEqual(['Home', 'Search', 'Ask Syna'])

  const other = await signedIn(browser, ada)
  const second = await other.newPage()
  await second.goto(`/w/${workspace.slug}`)
  await expect(tools(second).first()).toBeVisible()
  await expect
    .poll(async () => (await toolNames(second)).slice(0, 3))
    .toEqual(['Home', 'Search', 'Ask Syna'])
  await other.close()
})

test('a tool dragged onto another takes its place', async () => {
  await page.goto(`/w/${workspace.slug}`)
  const save = saved(page)
  const memories = tools(page).filter({ hasText: 'Memories' })
  const home = tools(page).filter({ hasText: 'Home' })
  await memories.dragTo(home, { targetPosition: { x: 20, y: 2 } })
  await expect.poll(async () => (await toolNames(page))[0]).toBe('Memories')
  await save
})

test('whole sections move, and come back from the reset', async () => {
  await page.goto(`/w/${workspace.slug}`)
  await expect(page.getByRole('heading', { name: 'Projects' })).toBeVisible()
  const save = saved(page)
  await rowMenu(
    page,
    sidebarOf(page).getByRole('link', { name: 'Conversations', exact: true }),
    'the Conversations section',
    'Move up',
  )
  await expect.poll(() => sectionOrder(page)).toEqual(['Conversations', 'Projects', 'Sources'])
  await save
  await page.reload()
  await expect.poll(() => sectionOrder(page)).toEqual(['Conversations', 'Projects', 'Sources'])
})

test('a hidden project and channel go only from this person’s sidebar', async ({ browser }) => {
  await page.goto(`/w/${workspace.slug}`)
  const sidebar = page.getByRole('complementary', { name: 'Workspace' })
  await expect(sidebar.getByRole('link', { name: 'Product' })).toBeVisible()
  await rightClickMenu(page, sidebar.getByRole('link', { name: 'Product' }), 'Hide')
  await expect(sidebar.getByRole('link', { name: 'Product' })).toHaveCount(0)
  // The first time, the toast says it is only this sidebar.
  await expect(page.getByText(/Hidden from your sidebar only/).first()).toBeVisible()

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
  await beas.goto(`/w/${workspace.slug}`)
  const beaSidebar = beas.getByRole('complementary', { name: 'Workspace' })
  await expect(beaSidebar.getByRole('link', { name: 'Product' })).toBeVisible()
  await expect.poll(() => sectionOrder(beas)).toEqual(['Projects', 'Conversations', 'Sources'])
  expect((await toolNames(beas)).slice(0, 3)).toEqual(['Home', 'Ask Syna', 'Search'])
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
  await expect.poll(() => sectionOrder(page)).toEqual(['Projects', 'Conversations', 'Sources'])
  expect((await toolNames(page)).slice(0, 3)).toEqual(['Home', 'Ask Syna', 'Search'])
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
    await expect(aside.getByRole('link', { name: 'Salute della conoscenza' })).toBeVisible()
    const long = aside.getByRole('link', { name: /^Pianificazione trimestrale/ })
    await expect(long).toBeVisible()
    let [scroll, client] = await widths()
    expect(scroll).toBe(client)
    for (const row of [long, aside.getByRole('link', { name: 'Grafo della conoscenza' })]) {
      await row.hover()
      ;[scroll, client] = await widths()
      expect(scroll).toBe(client)
    }
  } finally {
    await adaContext.request.patch('/api/v1/auth/me', { data: { language: 'en' } })
  }
})
