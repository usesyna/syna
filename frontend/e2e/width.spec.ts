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
let workspaceSlug: string
let projectSlug: string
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
  workspaceSlug = workspace.slug
  projectSlug = project.slug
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
  await adaContext?.close()
  await viewerContext?.close()
})

test('an editor overrides the width and a viewer sees the wide page', async () => {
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
  await page.getByRole('menuitem', { name: 'Width, Default · narrow' }).press('ArrowRight')
  await expect(
    page.getByRole('menuitemradio', { name: /Default, Narrow, from the workspace/ }),
  ).toHaveAttribute('aria-checked', 'true')
  await page.getByRole('menuitemradio', { name: 'Wide', exact: true }).click()
  await expect.poll(() => widthOf(column(page))).toBeGreaterThan(1000)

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
  await page.getByRole('menuitem', { name: 'Width, Wide' }).press('ArrowRight')
  await expect(page.getByRole('menuitemradio', { name: 'Wide', exact: true })).toHaveAttribute(
    'aria-checked',
    'true',
  )
  await page.getByRole('menuitem', { name: 'Return to default' }).click()
  await expect.poll(() => widthOf(column(page))).toBeLessThan(READING_MAX)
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
  await page.getByRole('menuitem', { name: /^Width/ }).press('ArrowRight')
  await page.getByRole('menuitemradio', { name: 'Wide', exact: true }).click()
  await expect.poll(() => widthOf(column(page))).toBeGreaterThan(WINDOW.width - 40)

  // A click near the edge of a full-width page reaches the page: nothing covers it.
  await page.mouse.move(400, 400)
  await page.evaluate(() => {
    document.addEventListener(
      'click',
      (event) => {
        ;(window as unknown as { clicked: boolean }).clicked = Boolean(
          (event.target as Element).closest('main'),
        )
      },
      { once: true, capture: true },
    )
  })
  await page.mouse.click(20, 400)
  expect(await page.evaluate(() => (window as unknown as { clicked: boolean }).clicked)).toBe(true)

  // Crossing the zone quickly and going back to the page never shows it.
  await page.mouse.move(400, 400)
  await page.evaluate(() => {
    const aside = document.querySelector('aside[inert]')!
    const seen = { shown: false }
    ;(window as unknown as { seen: typeof seen }).seen = seen
    new MutationObserver(() => {
      if (!aside.hasAttribute('inert')) seen.shown = true
    }).observe(aside, { attributes: true })
  })
  await page.mouse.move(12, 400)
  await page.mouse.move(400, 400)
  await page.waitForTimeout(400)
  expect(
    await page.evaluate(() => (window as unknown as { seen: { shown: boolean } }).seen.shown),
  ).toBe(false)
  await expect(sidebar(page)).toHaveAttribute('inert')

  // Near the left edge, a moment's rest brings the sidebar over the page, and away again.
  await page.mouse.move(16, 400)
  await expect(sidebar(page)).not.toHaveAttribute('inert')
  await expect(sidebar(page).getByRole('link', { name: 'Home' })).toBeVisible()
  await page.mouse.move(900, 400)
  await expect(sidebar(page)).toHaveAttribute('inert')

  // Resting on the top bar's control floats it in too.
  await page.getByRole('button', { name: 'Show sidebar' }).hover()
  await expect(sidebar(page)).not.toHaveAttribute('inert')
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
  await page.getByRole('menuitem', { name: 'Width, Wide' }).press('ArrowRight')
  await page.getByRole('menuitem', { name: 'Return to default' }).click()
})

test('width follows workspace and project settings when the page inherits', async () => {
  await page.goto(`/settings/w/${workspaceSlug}/pages`)
  const workspaceWidth = page.getByRole('radiogroup', { name: 'Width', exact: true })
  await workspaceWidth.getByText('Wide', { exact: true }).click()
  await expect(workspaceWidth.getByText('Wide', { exact: true })).toHaveAttribute(
    'data-state',
    'on',
  )

  await page.goto(pageUrl)
  await expect(page.locator('article[data-wide]')).toBeVisible()

  const projectSettings = `/settings/w/${workspaceSlug}/p/${projectSlug}`
  await page.goto(projectSettings)
  const projectWidth = page.getByRole('radiogroup', { name: 'Width', exact: true })
  await expect(projectWidth.getByText('Same as Width Lab')).toBeVisible()
  await projectWidth.getByText('Narrow', { exact: true }).click()
  await expect(projectWidth.getByText('Narrow', { exact: true })).toHaveAttribute(
    'data-state',
    'on',
  )

  await page.goto(`/settings/w/${workspaceSlug}/pages`)
  await expect(page.getByRole('link', { name: /Handbook.*Width · Narrow/ })).toBeVisible()
  await page.goto(pageUrl)
  await expect(page.locator('.bn-editor')).toContainText('Revenue grew')
  expect(await widthOf(column(page))).toBeLessThan(READING_MAX)
  await page.getByRole('button', { name: 'Page actions' }).click()
  await page.getByRole('menuitem', { name: 'Width, Default · narrow' }).press('ArrowRight')
  await expect(
    page.getByRole('menuitemradio', { name: /Default, Narrow, from the Handbook project/ }),
  ).toHaveAttribute('aria-checked', 'true')

  const reader = await viewerContext.newPage()
  await reader.goto(projectSettings)
  await expect(reader.getByText('Read only', { exact: true }).last()).toBeVisible()
  await expect(
    reader.getByRole('region', { name: 'Pages' }).getByText('Narrow', { exact: true }),
  ).toBeVisible()
  await expect(reader.getByRole('radiogroup', { name: 'Width', exact: true })).toHaveCount(0)
  await reader.close()
})
