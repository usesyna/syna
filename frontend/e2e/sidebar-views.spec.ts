import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { ada, createWorkspace, signedIn, signInAdmin, watchConsole } from './support'

// Threads, Saved and Scheduled at the top of Conversations: each person orders and hides
// them like the other entries of their sidebar.
test.describe.configure({ mode: 'serial' })

const SHOTS = process.env.SYNA_E2E_SHOTS

let workspace: { id: string; slug: string }
let channelId: string
let adaContext: BrowserContext
let page: Page
let problems: string[]

async function shot(target: Page, name: string) {
  if (SHOTS) await target.screenshot({ path: `${SHOTS}/${name}.png` })
}

const sidebarOf = (target: Page) => target.getByRole('complementary', { name: 'Workspace' })

async function openSolo(target: Page) {
  await target.goto(`/w/${workspace.slug}`)
  await sidebarOf(target)
    .getByRole('button', { name: /Switch workspace/ })
    .click()
  await target.getByRole('menuitemradio', { name: 'Only Views Co' }).click()
}

/** The view rows, the first block of Conversations (channels sit inside their groups). */
const viewRows = (target: Page) => target.locator('#sidebar-section-conversations > div > a')

async function viewNames(target: Page): Promise<string[]> {
  return (await viewRows(target).allInnerTexts()).map((text) => text.split('\n')[0]!.trim())
}

function saved(target: Page) {
  return target.waitForResponse(
    (response) =>
      response.url().endsWith(`/workspaces/${workspace.id}/sidebar`) &&
      response.request().method() === 'PUT' &&
      response.ok(),
  )
}

async function schedule(): Promise<string> {
  const response = await adaContext.request.post(
    `/api/v1/conversations/${channelId}/scheduled-messages`,
    {
      data: {
        body: 'Quarterly numbers are in',
        send_at: new Date(Date.now() + 26 * 3_600_000).toISOString(),
      },
    },
  )
  expect(response.ok()).toBe(true)
  return ((await response.json()) as { id: string }).id
}

test.beforeAll(async ({ browser, request }) => {
  await signInAdmin(request)
  workspace = await createWorkspace(request, 'Views Co', 'views-co')
  const project = await request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
    data: { name: 'Finance', default_level_rank: 10 },
  })
  expect(project.ok()).toBe(true)
  const { id: projectId } = (await project.json()) as { id: string }
  const channel = await request.post(`/api/v1/projects/${projectId}/channels`, {
    data: { name: 'numbers' },
  })
  expect(channel.ok()).toBe(true)
  channelId = ((await channel.json()) as { id: string }).id
  adaContext = await signedIn(browser, ada)
  page = await adaContext.newPage()
  problems = watchConsole(page)
})

test.afterAll(async () => {
  await adaContext?.close()
})

test('Saved dragged above Threads stays there, after a reload and on another device', async ({
  browser,
}) => {
  await openSolo(page)
  // The drafts and scheduled keep their place even when there is nothing in them.
  await expect.poll(() => viewNames(page)).toEqual(['Threads', 'Saved', 'Drafts & scheduled'])
  const save = saved(page)
  await expect(viewRows(page).last()).toHaveAttribute('draggable', 'true')
  await viewRows(page)
    .filter({ hasText: 'Saved' })
    .dragTo(viewRows(page).filter({ hasText: 'Threads' }), { targetPosition: { x: 20, y: 2 } })
  await expect.poll(() => viewNames(page)).toEqual(['Saved', 'Threads', 'Drafts & scheduled'])
  await save
  await page.reload()
  await expect.poll(() => viewNames(page)).toEqual(['Saved', 'Threads', 'Drafts & scheduled'])

  const other = await signedIn(browser, ada)
  const second = await other.newPage()
  await openSolo(second)
  await expect.poll(() => viewNames(second)).toEqual(['Saved', 'Threads', 'Drafts & scheduled'])
  await other.close()
})

test('the keyboard moves a view with the row menu', async () => {
  await page.goto(`/w/${workspace.slug}`)
  await expect.poll(() => viewNames(page)).toEqual(['Saved', 'Threads', 'Drafts & scheduled'])
  await sidebarOf(page).getByRole('link', { name: 'Threads', exact: true }).focus()
  await page.keyboard.press('Shift+F10')
  const menu = page.getByRole('menu')
  await expect(menu.getByRole('menuitem', { name: 'Move down' })).toBeEnabled()
  const save = saved(page)
  await menu.getByRole('menuitem', { name: 'Move up' }).focus()
  await page.keyboard.press('Enter')
  await expect.poll(() => viewNames(page)).toEqual(['Threads', 'Saved', 'Drafts & scheduled'])
  await save
})

test('Drafts and scheduled counts what is scheduled, and hides like the rest', async () => {
  const scheduledId = await schedule()
  await page.goto(`/w/${workspace.slug}`)
  await expect.poll(() => viewNames(page)).toEqual(['Threads', 'Saved', 'Drafts & scheduled'])
  const row = viewRows(page).filter({ hasText: 'Drafts & scheduled' })
  await expect(row).toContainText('1')
  await shot(page, 'views-scheduled')

  const save = saved(page)
  await row.hover()
  await page.getByRole('button', { name: 'Options for Drafts & scheduled' }).click()
  await page.getByRole('menuitem', { name: 'Hide', exact: true }).click()
  await expect.poll(() => viewNames(page)).toEqual(['Threads', 'Saved'])
  await expect(page.getByText('“Drafts & scheduled” hidden', { exact: true })).toBeVisible()
  await save

  // Under More, with its count, and still a link to the scheduled messages.
  const more = page.getByRole('button', { name: /^More/ })
  await expect(more).toContainText('1 hidden')
  await more.click()
  const conversations = page.getByRole('group', { name: 'Conversations' })
  const hidden = conversations.getByRole('link', { name: /Drafts & scheduled/ })
  await expect(hidden).toContainText('1')
  await shot(page, 'views-more')
  await hidden.click()
  await expect(page).toHaveURL(new RegExp(`/w/${workspace.slug}/c/scheduled$`))
  await expect(page.getByText('Quarterly numbers are in')).toBeVisible()
  // Hidden, it does not come back on its own page.
  await expect.poll(() => viewNames(page)).toEqual(['Threads', 'Saved'])

  // The palette still goes there.
  await page.goto(`/w/${workspace.slug}`)
  await page.getByRole('button', { name: /^Search or jump to/ }).click()
  const palette = page.getByRole('dialog')
  await palette.getByRole('combobox').fill('Scheduled')
  await palette
    .getByRole('option', { name: /Drafts & scheduled/ })
    .first()
    .click()
  await expect(page).toHaveURL(new RegExp(`/c/scheduled$`))

  // Shown again, it stays when nothing waits to be sent any more.
  await page.goto(`/w/${workspace.slug}`)
  await page.getByRole('button', { name: /^More/ }).click()
  const back = saved(page)
  await page.getByRole('button', { name: 'Show Drafts & scheduled again' }).click()
  await expect.poll(() => viewNames(page)).toEqual(['Threads', 'Saved', 'Drafts & scheduled'])
  await back
  const removed = await adaContext.request.delete(`/api/v1/scheduled-messages/${scheduledId}`)
  expect(removed.ok()).toBe(true)
  await page.reload()
  await expect.poll(() => viewNames(page)).toEqual(['Threads', 'Saved', 'Drafts & scheduled'])
})

test('a view hidden from a right click comes back with the reset, in the usual order', async () => {
  await page.goto(`/w/${workspace.slug}`)
  await expect.poll(() => viewNames(page)).toEqual(['Threads', 'Saved', 'Drafts & scheduled'])
  // Saved first again, then Threads hidden. Each change is saved before the next: the move
  // is sent a moment after it is made, and its answer must not pass for the hide's.
  const moved = saved(page)
  await expect(viewRows(page).last()).toHaveAttribute('draggable', 'true')
  await viewRows(page)
    .filter({ hasText: 'Saved' })
    .dragTo(viewRows(page).filter({ hasText: 'Threads' }), { targetPosition: { x: 20, y: 2 } })
  await expect.poll(() => viewNames(page)).toEqual(['Saved', 'Threads', 'Drafts & scheduled'])
  await moved
  const save = saved(page)
  await sidebarOf(page)
    .getByRole('link', { name: 'Threads', exact: true })
    .click({ button: 'right' })
  await page.getByRole('menuitem', { name: 'Hide', exact: true }).click()
  await expect.poll(() => viewNames(page)).toEqual(['Saved', 'Drafts & scheduled'])
  await save
  // Hidden, its address still opens it.
  await page.goto(`/w/${workspace.slug}/c/threads`)
  await expect(page.getByRole('heading', { name: 'Threads' })).toBeVisible()
  await expect.poll(() => viewNames(page)).toEqual(['Saved', 'Drafts & scheduled'])

  await page.getByRole('button', { name: /^More/ }).click()
  await page.getByRole('button', { name: 'Reset sidebar' }).click()
  const reset = page.waitForResponse(
    (response) => response.url().endsWith('/sidebar') && response.request().method() === 'DELETE',
  )
  await page.getByRole('dialog').getByRole('button', { name: 'Reset' }).click()
  await reset
  await expect.poll(() => viewNames(page)).toEqual(['Threads', 'Saved', 'Drafts & scheduled'])
  await page.reload()
  await expect.poll(() => viewNames(page)).toEqual(['Threads', 'Saved', 'Drafts & scheduled'])
  expect(problems).toEqual([])
})
