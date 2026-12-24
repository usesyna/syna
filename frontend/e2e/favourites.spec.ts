import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { ada, addMember, createWorkspace, signedIn, signInAdmin, watchConsole } from './support'

// Favourites: personal shortcuts at the top of the sidebar, in a workspace of their own.
test.describe.configure({ mode: 'serial' })

const cleo = {
  name: 'Cleo Laine',
  email: 'cleo.favourites@example.com',
  password: 'he-was-beautiful',
}

let workspace: { id: string; slug: string }
let project: { id: string; slug: string }
let roadmap: { id: string }
let channel: { id: string }
let adaContext: BrowserContext
let page: Page
let problems: string[]

const sidebarOf = (target: Page) => target.getByRole('complementary', { name: 'Workspace' })
const favouriteRows = (target: Page) =>
  sidebarOf(target).getByRole('navigation', { name: 'Favourites' }).getByRole('link')

async function favouriteNames(target: Page): Promise<string[]> {
  // The title of each row: an avatar's initials or a count are not part of it.
  return (await favouriteRows(target).locator('span.truncate').allInnerTexts()).map((text) =>
    text.trim(),
  )
}

/** Waits for a change of the favourites to reach the server. */
function favouritesSaved(target: Page, method: string) {
  return target.waitForResponse(
    (response) =>
      response.url().includes(`/workspaces/${workspace.id}/favourites`) &&
      response.request().method() === method &&
      response.ok(),
  )
}

async function star(target: Page) {
  const banner = target.getByRole('banner')
  const saved = favouritesSaved(target, 'POST')
  await banner.getByRole('button', { name: 'Add to favourites' }).click()
  await saved
  await expect(banner.getByRole('button', { name: 'Remove from favourites' })).toBeVisible()
}

test.beforeAll(async ({ browser, request }) => {
  await signInAdmin(request)
  workspace = await createWorkspace(request, 'Favourites Co', 'favourites-co')
  const created = await request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
    data: { name: 'Launch', default_level_rank: 10 },
  })
  expect(created.ok()).toBe(true)
  project = await created.json()
  const madePage = await request.post(`/api/v1/projects/${project.id}/pages`, {
    data: { title: 'Roadmap' },
  })
  expect(madePage.ok()).toBe(true)
  roadmap = await madePage.json()
  const madeChannel = await request.post(`/api/v1/projects/${project.id}/channels`, {
    data: { name: 'launch-room' },
  })
  expect(madeChannel.ok()).toBe(true)
  channel = await madeChannel.json()
  await addMember(request, browser, workspace.id, cleo)
  adaContext = await signedIn(browser, ada)
  page = await adaContext.newPage()
  problems = watchConsole(page)
})

test.afterAll(async () => {
  await adaContext?.close()
})

test('a person starts with the unified navigation, All projects and no Favourites', async () => {
  await page.goto(`/w/${workspace.slug}`)
  const main = sidebarOf(page).getByRole('navigation', { name: 'Main' }).getByRole('link')
  await expect(main.first()).toBeVisible()
  expect((await main.allInnerTexts()).map((text) => text.split('\n')[0]!.trim())).toEqual([
    'Home',
    'Inbox',
    'My tasks',
    'Ask Syna',
  ])
  const projects = sidebarOf(page).locator('#sidebar-section-projects')
  await expect(projects.getByRole('link').first()).toHaveAccessibleName(/^All projects/)
  await expect(sidebarOf(page).getByRole('heading', { name: 'Favourites' })).toHaveCount(0)
})

test('a page, a channel and a project starred from the top bar line up in that order', async () => {
  await page.goto(`/w/${workspace.slug}/p/${project.slug}/pages/${roadmap.id}`)
  await expect(page.getByRole('banner').getByText('Roadmap')).toBeVisible()
  await star(page)
  await expect(sidebarOf(page).getByRole('heading', { name: 'Favourites' })).toBeVisible()
  await expect(favouriteRows(page).first()).toHaveAttribute('title', 'Favourites Co')
  // The workspace's own favourites support ordering and row actions.
  await page.getByRole('button', { name: 'Only Favourites Co', exact: true }).click()

  await page.goto(`/w/${workspace.slug}/c/${channel.id}`)
  await star(page)

  await page.goto(`/w/${workspace.slug}/p/${project.slug}`)
  await star(page)

  await expect.poll(() => favouriteNames(page)).toEqual(['Roadmap', 'launch-room', 'Launch'])
  // The kind is said to assistive technology; the original stays where it is.
  await expect(favouriteRows(page).first()).toHaveAccessibleName('Roadmap, Page')
  await expect(favouriteRows(page).nth(1)).toHaveAccessibleName(/^launch-room, Channel/)
  await expect(
    sidebarOf(page)
      .getByRole('navigation', { name: 'Conversations' })
      .getByRole('link', { name: /^launch-room/ }),
  ).toBeVisible()

  await page.reload()
  await expect.poll(() => favouriteNames(page)).toEqual(['Roadmap', 'launch-room', 'Launch'])
  // A favourite opens its original.
  await favouriteRows(page).first().click()
  await expect(page).toHaveURL(new RegExp(`/pages/${roadmap.id}$`))
  await expect(favouriteRows(page).first()).toHaveAttribute('aria-current', 'page')
  // Never sideways, whatever the titles.
  const list = page.locator('aside').first().locator('div.overflow-y-auto').first()
  const [scroll, client] = await list.evaluate((element) => [
    element.scrollWidth,
    element.clientWidth,
  ])
  expect(scroll).toBe(client)
})

test('dragging changes the order, and another browser of the same person sees it', async ({
  browser,
}) => {
  await page.goto(`/w/${workspace.slug}`)
  await expect.poll(() => favouriteNames(page)).toEqual(['Roadmap', 'launch-room', 'Launch'])
  // Rows can be dragged once the saved arrangement of the sidebar has arrived.
  await expect(favouriteRows(page).last()).toHaveAttribute('draggable', 'true')
  const saved = favouritesSaved(page, 'PUT')
  await favouriteRows(page)
    .filter({ hasText: 'Launch' })
    .last()
    .dragTo(favouriteRows(page).first(), { targetPosition: { x: 20, y: 2 } })
  await expect.poll(() => favouriteNames(page)).toEqual(['Launch', 'Roadmap', 'launch-room'])
  await saved

  const other = await signedIn(browser, ada)
  const second = await other.newPage()
  await second.goto(`/w/${workspace.slug}`)
  await expect.poll(() => favouriteNames(second)).toEqual(['Launch', 'Roadmap', 'launch-room'])
  await other.close()
})

test('the menu of a favourite moves it and takes it out of the favourites', async () => {
  await page.goto(`/w/${workspace.slug}`)
  const row = favouriteRows(page).filter({ hasText: 'launch-room' })
  await row.click({ button: 'right' })
  const moved = favouritesSaved(page, 'PUT')
  await page.getByRole('menuitem', { name: 'Move to top' }).click()
  await expect.poll(() => favouriteNames(page)).toEqual(['launch-room', 'Launch', 'Roadmap'])
  await moved

  await row.hover()
  await page.getByRole('button', { name: 'Options for launch-room' }).click()
  const removed = favouritesSaved(page, 'DELETE')
  await page.getByRole('menuitem', { name: 'Remove from favourites' }).click()
  await removed
  await expect.poll(() => favouriteNames(page)).toEqual(['Launch', 'Roadmap'])
  await expect(
    page.getByText('Removed from favourites: “launch-room”', { exact: true }),
  ).toBeVisible()
  // Still in Conversations, where it always was.
  await expect(
    sidebarOf(page)
      .getByRole('navigation', { name: 'Conversations' })
      .getByRole('link', { name: /^launch-room/ }),
  ).toBeVisible()
  await page.reload()
  await expect.poll(() => favouriteNames(page)).toEqual(['Launch', 'Roadmap'])
  expect(problems).toEqual([])
})

test('a row of the tree adds its page to the favourites from its menu', async () => {
  const madePage = await adaContext.request.post(`/api/v1/projects/${project.id}/pages`, {
    data: { title: 'Release notes' },
  })
  expect(madePage.ok()).toBe(true)
  // On the project's page its tree is open.
  await page.goto(`/w/${workspace.slug}/p/${project.slug}`)
  const tree = sidebarOf(page).getByRole('link', { name: 'Release notes', exact: true })
  await tree.hover()
  await page.getByRole('button', { name: 'Actions for Release notes' }).click()
  const added = favouritesSaved(page, 'POST')
  await page.getByRole('menuitem', { name: 'Add to favourites' }).click()
  await added
  await expect.poll(() => favouriteNames(page)).toEqual(['Launch', 'Roadmap', 'Release notes'])
})

test('a favourite the person can no longer open leaves without an error', async ({ browser }) => {
  const context = await signedIn(browser, cleo)
  const cleos = await context.newPage()
  const cleoProblems = watchConsole(cleos)
  await cleos.goto(`/w/${workspace.slug}/p/${project.slug}/pages/${roadmap.id}`)
  await expect(cleos.getByRole('banner').getByText('Roadmap')).toBeVisible()
  await star(cleos)
  await expect.poll(() => favouriteNames(cleos)).toEqual(['Roadmap'])

  // Raised above Cleo's clearance: gone from her favourites, and nothing says it was there.
  const raised = await adaContext.request.put(`/api/v1/pages/${roadmap.id}/level`, {
    data: { level_rank: 20 },
  })
  expect(raised.ok()).toBe(true)
  await cleos.goto(`/w/${workspace.slug}`)
  await expect(sidebarOf(cleos).getByRole('link', { name: /^All projects/ })).toBeVisible()
  await expect(sidebarOf(cleos).getByRole('heading', { name: 'Favourites' })).toHaveCount(0)
  // Ada's list is her own, and she still reads the page.
  await page.goto(`/w/${workspace.slug}`)
  await expect.poll(() => favouriteNames(page)).toEqual(['Launch', 'Roadmap', 'Release notes'])

  // Lowered again, it comes back to Cleo at its place.
  const lowered = await adaContext.request.put(`/api/v1/pages/${roadmap.id}/level`, {
    data: { level_rank: 10, confirm_lowering: true },
  })
  expect(lowered.ok()).toBe(true)
  await cleos.reload()
  await expect.poll(() => favouriteNames(cleos)).toEqual(['Roadmap'])
  expect(cleoProblems).toEqual([])
  await context.close()
})
