import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { ada, backend, createWorkspace, signedIn, signInAdmin, watchConsole } from './support'

// A page's icon: every emoji, found on a new page, in its menu, and drawn where the page is named.
test.describe.configure({ mode: 'serial' })

let workspace: { id: string; slug: string }
let project: { id: string; slug: string }
let roadmap: { id: string }
let context: BrowserContext
let page: Page
let problems: string[]

const sidebarOf = (target: Page) => target.getByRole('complementary', { name: 'Workspace' })
const picker = (target: Page) => target.getByRole('dialog', { name: 'Icon' })
// The row of the page in the tree: its icon sits next to the link.
const treeRow = (target: Page, title: string) =>
  sidebarOf(target).getByRole('link', { name: title, exact: true }).locator('..')
const pageUrl = (id: string) => `/w/${workspace.slug}/p/${project.slug}/pages/${id}`

test.beforeAll(async ({ browser, request }) => {
  await signInAdmin(request)
  workspace = await createWorkspace(request, 'Icons Co', `icons-${Date.now().toString(36)}`)
  const created = await request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
    data: { name: 'Launch', default_level_rank: 10 },
  })
  expect(created.ok()).toBe(true)
  project = await created.json()
  const made = await request.post(`/api/v1/projects/${project.id}/pages`, {
    data: { title: 'Roadmap' },
  })
  expect(made.ok()).toBe(true)
  roadmap = await made.json()
  context = await signedIn(browser, ada)
  page = await context.newPage()
  problems = watchConsole(page)
})

test.afterAll(async () => {
  await context?.close()
})

test('a new page shows Add icon until it has a title, then only on hover', async () => {
  const made = await page.request.post(`/api/v1/projects/${project.id}/pages`, { data: {} })
  expect(made.ok()).toBe(true)
  const fresh = (await made.json()) as { id: string }
  await page.goto(pageUrl(fresh.id))
  const add = page.getByRole('button', { name: 'Add icon' })
  await expect(add).toHaveCSS('opacity', '1')

  await page.goto(pageUrl(roadmap.id))
  await expect(page.getByRole('button', { name: 'Add icon' })).toBeAttached()
  await page.mouse.move(1, 400)
  await expect(page.getByRole('button', { name: 'Add icon' })).toHaveCSS('opacity', '0')
})

test('searching, choosing, random and remove', async () => {
  await page.goto(pageUrl(roadmap.id))
  const add = page.getByRole('button', { name: 'Add icon' })
  // Reachable from the keyboard: focus shows it, Enter opens the picker, Escape gives focus back.
  await add.focus()
  await expect(add).toHaveCSS('opacity', '1')
  await page.keyboard.press('Enter')
  await expect(picker(page)).toBeVisible()
  await expect(picker(page).getByRole('searchbox', { name: 'Search emoji' })).toBeFocused()
  await expect(picker(page).getByRole('group', { name: 'Suggested' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(picker(page)).toBeHidden()
  await expect(add).toBeFocused()

  await add.click()
  await page.keyboard.type('rocket')
  await expect(picker(page).getByRole('option', { name: 'rocket' })).toBeVisible()
  await page.keyboard.press('Enter')
  await expect(picker(page)).toBeHidden()
  const icon = page.getByRole('button', { name: 'Change icon' })
  await expect(icon).toHaveText('🚀')

  // Drawn where the page is named: the tree, the breadcrumb and the browser tab.
  await page.getByRole('button', { name: 'Only Icons Co', exact: true }).click()
  await expect(treeRow(page, 'Roadmap')).toContainText('🚀')
  await expect(page.getByRole('navigation', { name: 'Breadcrumb' })).toContainText('🚀 Roadmap')
  await expect(page).toHaveTitle(/^🚀 Roadmap/)
  await page.reload()
  await expect(page.getByRole('button', { name: 'Change icon' })).toHaveText('🚀')

  // Random keeps the picker open for another try.
  await page.getByRole('button', { name: 'Change icon' }).click()
  await picker(page).getByRole('button', { name: 'Random' }).click()
  await expect(picker(page)).toBeVisible()
  await expect(icon).not.toHaveText('🚀')

  await picker(page).getByRole('button', { name: 'Remove' }).click()
  await expect(picker(page)).toBeHidden()
  await expect(page.getByRole('button', { name: 'Add icon' })).toBeAttached()
  await expect(page.getByRole('button', { name: 'Change icon' })).toHaveCount(0)
})

test('the page menu adds and changes the icon; recent icons come back', async () => {
  await page.goto(pageUrl(roadmap.id))
  await page.getByRole('button', { name: 'Page actions' }).click()
  await page.getByRole('menuitem', { name: 'Add icon' }).click()
  await expect(picker(page)).toBeVisible()
  await expect(picker(page).getByRole('group', { name: 'Recent' })).toContainText('🚀')
  await picker(page).getByRole('group', { name: 'Suggested' }).getByRole('option').first().click()
  await expect(page.getByRole('button', { name: 'Change icon' })).toHaveText('📄')

  await page.getByRole('button', { name: 'Page actions' }).click()
  await expect(page.getByRole('menuitem', { name: 'Change icon' })).toBeVisible()
  await page.keyboard.press('Escape')
  expect(problems).toEqual([])
})

test('a database gets the same picker', async () => {
  const made = await page.request.post(`/api/v1/projects/${project.id}/databases`, {
    data: { title: 'Tasks' },
  })
  expect(made.ok()).toBe(true)
  const database = (await made.json()) as { id: string }
  await page.goto(pageUrl(database.id))
  await page.getByRole('button', { name: 'Add icon' }).click()
  await page.keyboard.type('bullseye')
  await expect(picker(page).getByRole('option', { name: 'bullseye' })).toBeVisible()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('button', { name: 'Change icon' })).toHaveText('🎯')
  await page.getByRole('button', { name: 'Only Icons Co', exact: true }).click()
  await expect(treeRow(page, 'Tasks')).toContainText('🎯')

  // Its menu has the same entry as a page's.
  await page.getByRole('button', { name: 'Database actions' }).click()
  await page.getByRole('menuitem', { name: 'Change icon' }).click()
  await expect(picker(page)).toBeVisible()
  await page.keyboard.type('rocket')
  await expect(picker(page).getByRole('option', { name: 'rocket' })).toBeVisible()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('button', { name: 'Change icon' })).toHaveText('🚀')
  await page.getByRole('button', { name: 'Database actions' }).click()
  await expect(page.getByRole('menuitem', { name: 'Change icon' })).toBeVisible()
  await page.keyboard.press('Escape')
  expect(problems).toEqual([])
})

test('the palette suggests a page it has not opened with its icon', async () => {
  const made = await page.request.post(`/api/v1/projects/${project.id}/pages`, {
    data: { title: 'Quarterly budget', icon: '📊' },
  })
  expect(made.ok()).toBe(true)
  // Creating a page mirrors it into the memory the palette searches; the stack has no
  // worker, so anything still waiting is synced here too.
  backend('sync_pages.py')
  await page.goto(`/w/${workspace.slug}`)
  await expect(page.getByRole('button', { name: /Search or jump to/ })).toBeVisible()
  await page.keyboard.press('Control+k')
  const palette = page.getByRole('dialog', { name: 'Search or jump to' })
  await palette.getByRole('combobox').pressSequentially('quarterly', { delay: 30 })
  await expect(palette.getByRole('option', { name: /Quarterly budget/ })).toContainText('📊')
  await page.keyboard.press('Escape')
  expect(problems).toEqual([])
})
