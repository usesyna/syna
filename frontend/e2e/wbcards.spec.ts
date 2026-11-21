import { expect, test } from '@playwright/test'
import type { BrowserContext, Locator, Page } from '@playwright/test'
import { addMember, createWorkspace, signedIn, signInAdmin, watchConsole } from './support'

// Pages, databases and whiteboards hooked onto a whiteboard as cards.
test.describe.configure({ mode: 'serial' })

const INTERNAL = 10
const CONFIDENTIAL = 30
const katherine = {
  name: 'Katherine Johnson',
  email: 'katherine.cards@example.com',
  password: 'orbital-mechanics',
}

let adaContext: BrowserContext
let page: Page
let problems: string[]
let workspaceSlug: string
let projectSlug: string
let projectId: string
let boardId: string
let launchId: string
let payrollId: string
let roadmapId: string

const cards = (target: Page) => target.locator('.excalidraw__embeddable-container')
const card = (target: Page, text: string | RegExp) => cards(target).filter({ hasText: text })
const boardUrl = () => `/w/${workspaceSlug}/p/${projectSlug}/whiteboards/${boardId}`

async function post(path: string, data: object): Promise<{ id: string }> {
  const response = await adaContext.request.post(path, { data })
  expect(response.ok()).toBe(true)
  return response.json()
}

async function openBoard(target: Page) {
  await target.goto(boardUrl())
  await expect(target.locator('.excalidraw .interactive')).toBeVisible()
  await expect(target.getByText('Opening the board')).toBeHidden()
  await expect.poll(() => target.evaluate(() => Boolean(window.synaWhiteboard))).toBe(true)
}

/** Clicks a card near its top left corner: its middle is where the canvas starts embeds. */
async function select(target: Page, element: Locator) {
  const box = (await element.boundingBox())!
  await target.mouse.click(box.x + 24, box.y + 24)
}

/** Pastes text on the board the way the clipboard does. */
async function paste(target: Page, text: string) {
  const canvas = (await target.locator('.excalidraw .interactive').boundingBox())!
  await target.mouse.click(canvas.x + canvas.width * 0.75, canvas.y + canvas.height * 0.75)
  await target.evaluate((value) => {
    const data = new DataTransfer()
    data.setData('text/plain', value)
    document.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true }))
  }, text)
}

async function storedCards() {
  const response = await adaContext.request.get(`/api/v1/whiteboards/${boardId}/scene`)
  expect(response.ok()).toBe(true)
  const scene = (await response.json()) as {
    elements: {
      type: string
      link?: string
      customData?: { syna?: { kind: string; id: string } }
    }[]
  }
  return scene.elements.filter((element) => element.type === 'embeddable')
}

test.beforeAll(async ({ browser }) => {
  adaContext = await browser.newContext()
  await signInAdmin(adaContext.request)
  const workspace = await createWorkspace(adaContext.request, 'Cards Lab', 'cards-lab')
  workspaceSlug = workspace.slug
  const project = (await post(`/api/v1/workspaces/${workspace.id}/projects`, {
    name: 'Orbit',
    visibility: 'workspace',
    default_level_rank: INTERNAL,
    fact_review_mode: 'auto',
  })) as { id: string; slug: string }
  projectId = project.id
  projectSlug = project.slug
  launchId = (await post(`/api/v1/projects/${projectId}/pages`, { title: 'Launch plan' })).id
  payrollId = (
    await post(`/api/v1/projects/${projectId}/pages`, {
      title: 'Payroll',
      level_rank: CONFIDENTIAL,
    })
  ).id
  roadmapId = (await post(`/api/v1/projects/${projectId}/databases`, { title: 'Roadmap' })).id
  boardId = (await post(`/api/v1/projects/${projectId}/whiteboards`, { title: 'Planning' })).id
  await addMember(adaContext.request, browser, workspace.id, katherine, 'editor')
  page = await adaContext.newPage()
  problems = watchConsole(page)
})

test.afterAll(async () => {
  await adaContext?.close()
})

async function putLaunchPlanOnBoard() {
  await page.getByRole('button', { name: 'Page…' }).click()
  const picker = page.getByRole('dialog', { name: 'Put a page on the board' })
  await expect(picker).toBeVisible()
  // The board itself is not offered; what the reader cannot open never is.
  await expect(picker.getByRole('button', { name: /Planning/ })).toHaveCount(0)
  await picker.getByRole('searchbox').or(picker.getByRole('textbox')).fill('Launch')
  await picker.getByRole('button', { name: /Launch plan/ }).click()
  await expect(picker).toBeHidden()
}

test('a page is put on the board from the picker', async () => {
  await openBoard(page)
  await putLaunchPlanOnBoard()
  await expect(card(page, 'Launch plan')).toBeVisible()
  await expect(card(page, 'Launch plan')).toContainText('Page')
  // The scene holds the kind, the id and the app's own path: never the title.
  await expect.poll(async () => (await storedCards()).length).toBe(1)
  const [stored] = await storedCards()
  expect(stored!.link).toBe(`/pages/${launchId}`)
  expect(stored!.customData?.syna).toEqual({ kind: 'page', id: launchId })
  expect(JSON.stringify(stored)).not.toContain('Launch plan')
})

test('an app link pasted on the board becomes a card', async () => {
  const origin = new URL(page.url()).origin
  await paste(page, `${origin}/w/${workspaceSlug}/p/${projectSlug}/pages/${roadmapId}`)
  await expect(card(page, 'Roadmap')).toBeVisible()
  await expect(card(page, 'Roadmap')).toContainText('Database')
  await paste(page, `${origin}/pages/${payrollId}`)
  await expect(card(page, 'Payroll')).toBeVisible()
  await expect.poll(async () => (await storedCards()).length).toBe(3)
  // Anything else pasted stays what Excalidraw makes of it: no embed of another site.
  await paste(page, 'https://www.youtube.com/watch?v=dQw4w9WgXcQ')
  await expect.poll(async () => (await storedCards()).length).toBe(3)
  await expect(page.locator('.excalidraw iframe')).toHaveCount(0)
})

test('a card opens its page beside the board, to write in it', async () => {
  if (page.url() === 'about:blank') {
    await openBoard(page)
    await putLaunchPlanOnBoard()
  }
  const launch = card(page, 'Launch plan')
  await select(page, launch)
  await launch.getByRole('button', { name: 'Open' }).click()
  const panel = page.getByRole('complementary', { name: 'Launch plan' })
  await expect(panel).toBeVisible()
  await expect(panel.getByRole('link', { name: 'Open as page' })).toBeVisible()
  await expect(panel.getByRole('status').filter({ hasText: /^Saved$/ })).toBeVisible()
  const text = panel.locator('.bn-editor .bn-inline-content').first()
  await text.click()
  await page.keyboard.type('Countdown starts at T minus ten.')
  await expect
    .poll(async () => {
      const response = await adaContext.request.get(`/api/v1/pages/${launchId}/content`)
      return ((await response.json()) as { text: string }).text
    })
    .toContain('Countdown starts at T minus ten.')
  // Escape leaves the text first, then closes the panel; the board stays as it was.
  await page.keyboard.press('Escape')
  await expect(panel).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(panel).toBeHidden()
  await expect(launch).toBeVisible()

  // A double click opens it too, with the excerpt of the text on the card.
  const box = (await launch.boundingBox())!
  await page.mouse.dblclick(box.x + 30, box.y + box.height - 30)
  await expect(page.getByRole('complementary', { name: 'Launch plan' })).toBeVisible()
  await page.getByRole('button', { name: 'Close' }).first().click()
  await expect(launch).toContainText('Countdown starts')
})

test('someone who cannot read the page does not see its card', async ({ browser }) => {
  const context = await signedIn(browser, katherine)
  const other = await context.newPage()
  await openBoard(other)
  await expect(card(other, 'Launch plan')).toBeVisible()
  await expect(card(other, 'Roadmap')).toBeVisible()
  await expect(cards(other)).toHaveCount(2)
  await expect(other.locator('body')).not.toContainText('Payroll')
  const answer = await (await context.request.get(`/api/v1/whiteboards/${boardId}/cards`)).json()
  expect(JSON.stringify(answer)).not.toContain('Payroll')
  expect(JSON.stringify(answer)).not.toContain(payrollId)
  await context.close()
})

test('a trashed page shows as removed, and comes back with Restore', async () => {
  const trashed = await adaContext.request.delete(`/api/v1/pages/${launchId}`)
  expect(trashed.ok()).toBe(true)
  await page.reload()
  await expect(page.locator('.excalidraw .interactive')).toBeVisible()
  const removed = card(page, 'It is in the trash')
  await expect(removed).toContainText('Launch plan')
  await removed.getByRole('button', { name: 'Restore' }).click()
  await expect(card(page, 'It is in the trash')).toHaveCount(0)
  await expect(card(page, 'Launch plan')).toContainText('Page')
  // A page lists the boards that show it.
  const backlinks = await (
    await adaContext.request.get(`/api/v1/pages/${launchId}/backlinks`)
  ).json()
  expect(backlinks).toEqual([expect.objectContaining({ id: boardId, kind: 'whiteboard' })])
  expect(problems).toEqual([])
})

test('a page dragged from the sidebar tree onto the board becomes a card', async () => {
  await openBoard(page)
  await page.getByRole('button', { name: 'Only Cards Lab', exact: true }).click()
  const before = (await storedCards()).length
  const row = page
    .getByRole('complementary', { name: 'Workspace' })
    .getByRole('link', { name: 'Launch plan', exact: true })
  await row.dragTo(page.locator('.excalidraw .interactive'), {
    targetPosition: { x: 200, y: 200 },
  })
  await expect.poll(async () => (await storedCards()).length).toBe(before + 1)
  await expect(card(page, 'Launch plan')).toHaveCount(2)
})
