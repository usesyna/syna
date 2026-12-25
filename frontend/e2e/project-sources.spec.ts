import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { addMember, backend, createWorkspace, signInAdmin, signedIn, watchConsole } from './support'
import type { Person } from './support'

// Sources live in the project they import into: a tab of each project and of "All projects".
test.describe.configure({ mode: 'serial' })

const WORKSPACE = 'project-sources'
const reader: Person = {
  name: 'Rosa Reader',
  email: 'rosa.sources@example.com',
  password: 'reading-every-day',
}

let context: BrowserContext
let page: Page
let problems: string[]
let workspaceId: string
let support: { id: string; slug: string }
let seeded: { github: string; jira: string }

test.beforeAll(async ({ browser }) => {
  context = await browser.newContext()
  page = await context.newPage()
  problems = watchConsole(page)
  await signInAdmin(context.request)
  const userId = (await (await context.request.get('/api/v1/auth/me')).json()).user.id
  workspaceId = (await createWorkspace(context.request, 'Project Sources', WORKSPACE)).id
  const created = await context.request.post(`/api/v1/workspaces/${workspaceId}/projects`, {
    data: { name: 'Support', default_level_rank: 10, fact_review_mode: 'auto' },
  })
  expect(created.ok()).toBe(true)
  support = await created.json()
  // A working GitHub, a stopped help desk, a handbook and a personal Linear, all into Support.
  const output = backend('seed_connections.py', workspaceId, support.id, userId)
  seeded = JSON.parse(output.trim().split('\n').at(-1)!)
  await addMember(context.request, browser, workspaceId, reader, 'viewer')
})

test.afterAll(async () => {
  expect(problems).toEqual([])
  await context?.close()
})

const sidebarOf = (target: Page) => target.getByRole('complementary', { name: 'Workspace' })
const projectTabs = (target: Page) =>
  target.getByRole('navigation', { name: 'Sections of Support' })

test('the sidebar has no Sources; a failing source marks its project, which opens its tab', async () => {
  await page.goto(`/w/${WORKSPACE}`)
  const sidebar = sidebarOf(page)
  await expect(sidebar.getByRole('heading', { name: 'Projects' })).toBeVisible()
  await expect(sidebar.getByRole('heading', { name: 'Sources' })).toHaveCount(0)

  const dot = sidebar.getByRole('link', { name: 'Support: a source needs attention' })
  await expect(dot).toBeVisible()
  await expect(sidebar.getByRole('link', { name: /a source needs attention/ })).toHaveCount(1)
  await dot.click()
  await expect(page).toHaveURL(new RegExp(`/w/${WORKSPACE}/p/${support.slug}/sources$`))
  const tab = projectTabs(page).getByRole('link', { name: /^Sources/ })
  await expect(tab).toHaveAttribute('aria-current', 'page')
  await expect(tab).toContainText('A source needs attention')
  // The source in trouble comes first, with what to do.
  const shared = page.getByRole('region', { name: 'Shared' })
  await expect(shared.getByRole('listitem').first()).toContainText('Support desk')
  await expect(shared.getByRole('button', { name: 'Retry' })).toBeVisible()
})

test('a source opens under its project, and its old address leads there', async () => {
  await page.getByRole('main').getByRole('link', { name: 'Platform repositories' }).click()
  await expect(page).toHaveURL(
    new RegExp(`/w/${WORKSPACE}/p/${support.slug}/sources/${seeded.github}$`),
  )
  await expect(page.getByRole('heading', { name: 'Platform repositories' })).toBeVisible()
  await expect(page.getByRole('tab', { name: 'Imports' })).toBeVisible()
  // The breadcrumbs lead back to the project's tab.
  await page
    .getByRole('navigation', { name: 'Breadcrumb' })
    .getByRole('link', { name: 'Sources' })
    .click()
  await expect(page).toHaveURL(new RegExp(`/w/${WORKSPACE}/p/${support.slug}/sources$`))

  await page.goto(`/w/${WORKSPACE}/sources/${seeded.jira}?tab=settings`)
  await expect(page).toHaveURL(
    new RegExp(`/w/${WORKSPACE}/p/${support.slug}/sources/${seeded.jira}\\?tab=settings$`),
  )
  await expect(page.getByRole('tab', { name: 'Settings' })).toHaveAttribute('aria-selected', 'true')
})

test('a source added from a project goes there; from all projects the setup asks', async () => {
  await page.goto(`/w/${WORKSPACE}/p/${support.slug}/sources`)
  await page.getByRole('link', { name: 'Connect a source' }).click()
  await expect(page).toHaveURL(new RegExp(`/p/${support.slug}/sources/new$`))
  await page
    .getByRole('main')
    .getByRole('link', { name: /^Confluence/ })
    .click()
  await expect(page).toHaveURL(new RegExp(`/p/${support.slug}/sources/new/confluence$`))
  await expect(
    page.getByRole('combobox', { name: 'Project' }).locator('option:checked'),
  ).toHaveText('Support')

  await page.goto(`/w/${WORKSPACE}/sources`)
  const all = page.getByRole('navigation', { name: 'Sections of all projects' })
  await expect(all.getByRole('link', { name: /^Sources/ })).toHaveAttribute('aria-current', 'page')
  // Every source says which project it feeds.
  await expect(
    page.getByRole('listitem').filter({ hasText: 'Platform repositories' }),
  ).toContainText('Support')
  await page.getByRole('link', { name: 'Connect a source' }).click()
  await expect(page).toHaveURL(new RegExp(`/w/${WORKSPACE}/sources/new$`))
  await page.getByRole('main').getByRole('link', { name: /^Jira/ }).click()
  await expect(
    page.getByRole('combobox', { name: 'Project' }).locator('option:checked'),
  ).toHaveText('General')
})

test('a project without sources invites to connect one', async () => {
  await page.goto(`/w/${WORKSPACE}/p/general/sources`)
  await expect(page.getByRole('heading', { name: 'Nothing feeds General yet' })).toBeVisible()
  await page
    .getByRole('main')
    .getByRole('link', { name: /^Webhook/ })
    .click()
  await expect(page).toHaveURL(new RegExp(`/w/${WORKSPACE}/p/general/sources/new/webhook$`))
})

test('the palette goes to Sources and opens a source under its project', async () => {
  await page.goto(`/w/${WORKSPACE}`)
  await expect(sidebarOf(page).getByRole('heading', { name: 'Projects' })).toBeVisible()
  // The mark appears once the sources have loaded, and the palette knows them.
  await expect(
    sidebarOf(page).getByRole('link', { name: /a source needs attention/ }),
  ).toBeVisible()
  await page.keyboard.press('ControlOrMeta+k')
  await page.getByRole('combobox', { name: 'Search or jump to' }).fill('Open Support desk')
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(new RegExp(`/p/${support.slug}/sources/${seeded.jira}$`))

  await page.keyboard.press('ControlOrMeta+k')
  await page.getByRole('combobox', { name: 'Search or jump to' }).fill('Sources')
  await page.getByRole('option', { name: 'Sources', exact: true }).click()
  await expect(page).toHaveURL(new RegExp(`/w/${WORKSPACE}/sources$`))
})

test('a reader sees neither the tab nor the mark', async ({ browser }) => {
  const own = await signedIn(browser, reader)
  const readerPage = await own.newPage()
  await readerPage.goto(`/w/${WORKSPACE}/p/${support.slug}`)
  await expect(projectTabs(readerPage).getByRole('link')).toHaveText(['Overview', 'Files'])
  await expect(
    sidebarOf(readerPage).getByRole('link', { name: /a source needs attention/ }),
  ).toHaveCount(0)
  await own.close()
})
