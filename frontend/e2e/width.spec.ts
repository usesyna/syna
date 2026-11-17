import { expect, test } from '@playwright/test'
import type { Browser, BrowserContext, Locator, Page } from '@playwright/test'

// Must match e2e/stack.py and the first account of app.spec.ts.
const SETUP_TOKEN = 'e2e-setup-token'
const ada = { name: 'Ada Lovelace', email: 'ada@example.com', password: 'analytical-engine' }
const vera = { name: 'Vera Rubin', email: 'vera.width@example.com', password: 'rotation-curves' }

const WINDOW = { width: 1440, height: 900 }
// The reading column is 640px of text between two paddings; anything wider is the full width.
const READING_MAX = 800

test.describe.configure({ mode: 'serial' })

let adaContext: BrowserContext
let viewerContext: BrowserContext
let pageUrl: string
let page: Page

/** The column of the page: title, text and everything under them. */
function column(target: Page): Locator {
  return target.locator('main article')
}

async function widthOf(locator: Locator): Promise<number> {
  return (await locator.boundingBox())!.width
}

function sidebar(target: Page): Locator {
  return target.locator('aside[aria-label="Workspace"]')
}

test.beforeAll(async ({ browser }: { browser: Browser }) => {
  adaContext = await browser.newContext({ viewport: WINDOW })
  const instance = await (await adaContext.request.get('/api/v1/instance')).json()
  const signIn = instance.setup_required
    ? adaContext.request.post('/api/v1/auth/setup', {
        data: {
          setup_token: SETUP_TOKEN,
          name: ada.name,
          email: ada.email,
          password: ada.password,
        },
      })
    : adaContext.request.post('/api/v1/auth/login', {
        data: { email: ada.email, password: ada.password },
      })
  expect((await signIn).ok()).toBe(true)

  const workspace = await (
    await adaContext.request.post('/api/v1/workspaces', { data: { name: 'Width Lab' } })
  ).json()
  const project = await (
    await adaContext.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: {
        name: 'Handbook',
        visibility: 'workspace',
        default_level_rank: 10,
        fact_review_mode: 'auto',
      },
    })
  ).json()
  const created = await adaContext.request.post(`/api/v1/projects/${project.id}/pages`, {
    data: { title: 'Quarterly review' },
  })
  expect(created.ok()).toBe(true)
  const made = await created.json()
  const written = await adaContext.request.put(`/api/v1/pages/${made.id}/content`, {
    data: {
      base_version: 0,
      text: 'Revenue grew for the third quarter in a row.\nChurn stayed flat, which we count as good news.',
    },
  })
  expect(written.ok()).toBe(true)
  pageUrl = `/w/${workspace.slug}/p/${project.slug}/pages/${made.id}`

  const invite = await adaContext.request.post(`/api/v1/workspaces/${workspace.id}/invites`, {
    data: { email: vera.email, role: 'viewer', clearance_rank: 10, projects: [] },
  })
  expect(invite.ok()).toBe(true)
  const { token } = (await invite.json()) as { token: string }
  const joining = await browser.newContext()
  const accepted = await joining.request.post(`/api/v1/auth/invites/${token}/accept`, {
    data: { name: vera.name, password: vera.password },
  })
  expect(accepted.ok()).toBe(true)
  await joining.close()
  viewerContext = await browser.newContext({ viewport: WINDOW })
  const login = await viewerContext.request.post('/api/v1/auth/login', {
    data: { email: vera.email, password: vera.password },
  })
  expect(login.ok()).toBe(true)
  page = await adaContext.newPage()
})

test.afterAll(async () => {
  await adaContext.close()
  await viewerContext.close()
})

test('an editor turns full width on, and a viewer sees the wide page without the switch', async () => {
  test.setTimeout(75_000)
  await page.goto(pageUrl)
  await expect(page.locator('.bn-editor')).toContainText('Revenue grew')
  expect(await widthOf(column(page))).toBeLessThan(READING_MAX)

  // A viewer has the page open already, in the reading column.
  const reader = await viewerContext.newPage()
  await reader.goto(pageUrl)
  await expect(reader.locator('.bn-editor')).toContainText('Revenue grew')
  expect(await widthOf(column(reader))).toBeLessThan(READING_MAX)

  await page.getByRole('button', { name: 'Page actions' }).click()
  const item = page.getByRole('menuitemcheckbox', { name: 'Full width' })
  await expect(item).toHaveAttribute('aria-checked', 'false')
  await item.click()
  await expect(item).toHaveAttribute('aria-checked', 'true')
  // The page answers at once, in the browser of whoever changed it.
  await expect.poll(() => widthOf(column(page))).toBeGreaterThan(1000)
  await page.keyboard.press('Escape')

  // The viewer's open page follows without a reload.
  await expect.poll(() => widthOf(column(reader)), { timeout: 40_000 }).toBeGreaterThan(1000)
  // The viewer's menu holds only the graph: no switch.
  await reader.getByRole('button', { name: 'Page actions' }).click()
  await expect(reader.getByRole('menuitem')).toHaveText(['Show in graph'])
  await reader.keyboard.press('Escape')

  // A viewer opening the page afterwards gets the wide one straight away, with no way to change it.
  await reader.reload()
  await expect(reader.locator('.bn-editor')).toContainText('Revenue grew')
  expect(await widthOf(column(reader))).toBeGreaterThan(1000)
  await reader.close()

  // It is stored on the page: the editor finds it after a reload too, and can turn it off.
  await page.reload()
  await expect(page.locator('.bn-editor')).toContainText('Revenue grew')
  expect(await widthOf(column(page))).toBeGreaterThan(1000)
  await page.getByRole('button', { name: 'Page actions' }).click()
  await page.getByRole('menuitemcheckbox', { name: 'Full width' }).click()
  await expect.poll(() => widthOf(column(page))).toBeLessThan(READING_MAX)
  await page.keyboard.press('Escape')
})

test('the sidebar collapses with the shortcut and stays collapsed after a reload', async () => {
  await page.goto(pageUrl)
  await expect(page.locator('.bn-editor')).toContainText('Revenue grew')
  await expect(sidebar(page)).not.toHaveAttribute('inert')

  await page.keyboard.press('Control+\\')
  await expect(sidebar(page)).toHaveAttribute('inert')
  await expect(page.getByRole('button', { name: 'Show sidebar' })).toBeVisible()
  // It slides out of the window, giving its column to the page.
  await expect
    .poll(async () => {
      const box = (await sidebar(page).boundingBox())!
      return box.x + box.width
    })
    .toBeLessThan(1)

  await page.reload()
  await expect(page.locator('.bn-editor')).toContainText('Revenue grew')
  await expect(sidebar(page)).toHaveAttribute('inert')
  await expect(page.getByRole('button', { name: 'Show sidebar' })).toBeVisible()

  // Full width on a collapsed sidebar: the page fills the window.
  await page.getByRole('button', { name: 'Page actions' }).click()
  await page.getByRole('menuitemcheckbox', { name: 'Full width' }).click()
  await page.keyboard.press('Escape')
  await expect.poll(() => widthOf(column(page))).toBeGreaterThan(WINDOW.width - 40)

  // The pointer at the left edge brings the sidebar over the page, and away again.
  await page.mouse.move(400, 400)
  await page.mouse.move(2, 400)
  await expect(sidebar(page)).not.toHaveAttribute('inert')
  await expect(sidebar(page).getByRole('link', { name: 'Home' })).toBeVisible()
  await page.mouse.move(900, 400)
  await expect(sidebar(page)).toHaveAttribute('inert')

  // Show it again from the top bar; the shortcut also works the other way.
  await page.getByRole('button', { name: 'Show sidebar' }).click()
  await expect(sidebar(page)).not.toHaveAttribute('inert')
  await page.keyboard.press('Control+\\')
  await expect(sidebar(page)).toHaveAttribute('inert')
  await page.keyboard.press('Control+\\')
  await expect(sidebar(page)).not.toHaveAttribute('inert')

  // Back to the reading column, for whoever opens the page next.
  await page.getByRole('button', { name: 'Page actions' }).click()
  await page.getByRole('menuitemcheckbox', { name: 'Full width' }).click()
  await page.keyboard.press('Escape')
})
