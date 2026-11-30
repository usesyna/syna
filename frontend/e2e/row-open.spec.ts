import { expect, test } from '@playwright/test'
import type { APIRequestContext, Page } from '@playwright/test'

async function create<T>(request: APIRequestContext, path: string, data: object) {
  const response = await request.post(`/api/v1/${path}`, { data })
  expect(response.ok(), await response.text()).toBe(true)
  return (await response.json()) as T
}

function tableRow(page: Page, id: string) {
  return page.locator(`[data-database-row-id="${id}"]`)
}

async function openRow(page: Page, id: string) {
  const row = tableRow(page, id)
  await row.locator('[data-col="0"]').hover()
  await row.getByRole('button', { name: 'Open', exact: true }).click()
}

async function setMode(page: Page, mode: string) {
  await page.getByRole('button', { name: 'View settings' }).click()
  const saved = page.waitForResponse(
    (response) =>
      response.request().method() === 'PATCH' && response.url().includes('/database-views/'),
  )
  await page.getByText(mode, { exact: true }).click()
  expect((await saved).ok()).toBe(true)
}

test.beforeEach(async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 900 })
  const { request } = page
  const instance = await (await request.get('/api/v1/instance')).json()
  const user = { email: 'ada@example.com', password: 'analytical-engine' }
  const response = instance.setup_required
    ? await request.post('/api/v1/auth/setup', {
        data: { ...user, setup_token: 'e2e-setup-token', name: 'Ada Lovelace' },
      })
    : await request.post('/api/v1/auth/login', { data: user })
  expect(response.ok(), await response.text()).toBe(true)
})

async function createProject(request: APIRequestContext, name: string) {
  const workspace = await create<{ id: string; slug: string }>(request, 'workspaces', { name })
  const project = await create<{ id: string; slug: string }>(
    request,
    `workspaces/${workspace.id}/projects`,
    { name: 'Launch', visibility: 'workspace', default_level_rank: 10, fact_review_mode: 'auto' },
  )
  return { project, base: `/w/${workspace.slug}/p/${project.slug}/pages` }
}

test('view modes, width, keyboard navigation and returning from a row page', async ({ page }) => {
  const request = page.request
  const { project, base } = await createProject(request, 'Row opening')
  const database = await create<{ id: string }>(request, `projects/${project.id}/databases`, {
    title: 'Tasks',
  })
  const secondView = await create<{ id: string }>(request, `databases/${database.id}/views`, {
    name: 'Second view',
  })
  const first = await create<{ id: string }>(request, `databases/${database.id}/rows`, {
    title: 'First task',
  })
  const second = await create<{ id: string }>(request, `databases/${database.id}/rows`, {
    title: 'Second task',
  })
  const databaseUrl = `${base}/${database.id}`
  await page.goto(databaseUrl, { waitUntil: 'domcontentloaded' })
  await setMode(page, 'Side panel')

  const scroller = page.locator('[data-database-scroller]')
  await expect(tableRow(page, first.id)).toBeVisible()
  const originalWidth = (await scroller.boundingBox())!.width
  await openRow(page, first.id)
  const side = page.getByRole('complementary', { name: 'Open row' })
  await expect(side.getByRole('textbox', { name: 'Title' })).toHaveValue('First task')
  await expect(tableRow(page, first.id)).toHaveAttribute('data-row-open', 'true')
  await expect.poll(async () => (await scroller.boundingBox())!.width).toBeLessThan(originalWidth)
  const handle = side.getByRole('separator', { name: 'Row panel width' })
  const start = (await handle.boundingBox())!
  await page.mouse.move(start.x + start.width / 2, start.y + start.height / 2)
  await page.mouse.down()
  await page.mouse.move(start.x - 72, start.y + start.height / 2)
  await page.mouse.up()
  await expect.poll(async () => (await side.boundingBox())!.width).toBeGreaterThan(520)
  const resized = (await side.boundingBox())!.width
  await page.keyboard.press('ArrowDown')
  await expect(side.getByRole('textbox', { name: 'Title' })).toHaveValue('Second task')
  await page.keyboard.press('Escape')
  await expect(side).toHaveCount(0)
  await page.reload({ waitUntil: 'domcontentloaded' })
  await openRow(page, first.id)
  await expect.poll(async () => (await side.boundingBox())?.width ?? 0).toBeCloseTo(resized, 0)

  await setMode(page, 'Center')
  const center = page.getByRole('dialog', { name: 'Open row' })
  await expect(center).toContainText('1 of 2')
  await page.keyboard.press('ArrowDown')
  await expect(center).toContainText('2 of 2')
  await center.getByRole('button', { name: 'Open as page' }).click()
  await expect(page).toHaveURL(`${base}/${second.id}`)
  const previous = page.getByRole('button', { name: 'Previous row' })
  await expect(previous).toBeEnabled()
  await previous.focus()
  await page.keyboard.press('ArrowUp')
  await expect(page).toHaveURL(`${base}/${first.id}`)
  await page.getByRole('link', { name: 'Back to table' }).click()
  await expect(tableRow(page, first.id)).toBeInViewport()
  await openRow(page, first.id)
  await expect(center).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(center).toHaveCount(0)

  const secondTab = page.getByRole('tab', { name: 'Second view', exact: true })
  await secondTab.click()
  await expect(secondTab).toHaveAttribute('aria-selected', 'true')
  await expect(page).toHaveURL(`${databaseUrl}?v=${secondView.id}`)
  await setMode(page, 'Side panel')
  await openRow(page, first.id)
  await expect(side).toBeVisible()
  await setMode(page, 'Full page')
  await expect(page).toHaveURL(`${base}/${first.id}`)
  await page.getByRole('link', { name: 'Back to table' }).click()
  await expect(page).toHaveURL(`${databaseUrl}?v=${secondView.id}`)
  await openRow(page, second.id)
  await expect(page).toHaveURL(`${base}/${second.id}`)

  await page.getByRole('link', { name: 'Back to table' }).click()
  const firstTab = page.getByRole('tab', { name: 'Table', exact: true })
  await firstTab.click()
  await expect(firstTab).toHaveAttribute('aria-selected', 'true')
  await page.setViewportSize({ width: 390, height: 844 })
  await openRow(page, first.id)
  await expect(page).toHaveURL(`${base}/${first.id}`)
  await expect(center).toHaveCount(0)
  await expect(side).toHaveCount(0)
})

test('loading a saved preview link in full-page mode keeps row navigation', async ({ page }) => {
  const { request } = page
  const { project, base } = await createProject(request, 'Saved row preview')
  const database = await create<{ id: string; properties: { id: string; name: string }[] }>(
    request,
    `projects/${project.id}/databases`,
    {
      title: 'Tasks',
      properties: [{ name: 'Stage', type: 'select', config: { options: [{ name: 'Planned' }] } }],
    },
  )
  const stage = database.properties.find((prop) => prop.name === 'Stage')!
  const view = await create<{ id: string }>(request, `databases/${database.id}/views`, {
    name: 'Stages',
    layout: 'table',
    config: { group_by: stage.id, row_open: 'side' },
  })
  const rows = []
  for (const title of ['First task', 'Second task', 'Third task']) {
    rows.push(
      await create<{ id: string }>(request, `databases/${database.id}/rows`, {
        title,
        values: { Stage: 'Planned' },
      }),
    )
  }
  const databaseUrl = `${base}/${database.id}?v=${view.id}`
  await page.goto(databaseUrl)
  const [first, second, third] = rows
  await openRow(page, second!.id)
  await expect(page.getByRole('complementary', { name: 'Open row' })).toContainText('2 of 3')
  const previewLink = page.url()
  await setMode(page, 'Full page')

  const fresh = await page.context().newPage()
  await fresh.goto(previewLink)
  await expect(fresh).toHaveURL(`${base}/${second!.id}`)
  await expect(fresh.getByRole('button', { name: 'Previous row' })).toBeEnabled()
  await fresh.getByRole('button', { name: 'Next row' }).click()
  await expect(fresh).toHaveURL(`${base}/${third!.id}`)
  await fresh.getByRole('button', { name: 'Previous row' }).click()
  await fresh.getByRole('button', { name: 'Previous row' }).click()
  await expect(fresh).toHaveURL(`${base}/${first!.id}`)
  await fresh.close()
})

test('row navigation crosses an unloaded grouped list page in previews and full pages', async ({
  page,
}) => {
  const { request } = page
  const { project, base } = await createProject(request, 'Grouped rows')
  const database = await create<{
    id: string
    properties: { id: string; name: string; config: { options: { id: string }[] } }[]
  }>(request, `projects/${project.id}/databases`, {
    title: 'Tasks',
    properties: [{ name: 'Stage', type: 'select', config: { options: [{ name: 'Planned' }] } }],
  })
  const stage = database.properties.find((prop) => prop.name === 'Stage')!
  const view = (name: string, row_open: string) =>
    create<{ id: string }>(request, `databases/${database.id}/views`, {
      name,
      layout: 'list',
      config: { group_by: stage.id, row_open },
    })
  const preview = await view('Preview', 'center')
  const fullPage = await view('Full page', 'full')
  const rows = []
  for (let index = 1; index <= 31; index++) {
    rows.push(
      await create<{ id: string }>(request, `databases/${database.id}/rows`, {
        title: `Task ${index}`,
        values: { [stage.id]: stage.config.options[0]!.id },
      }),
    )
  }
  const beforeBoundary = rows[29]!
  const afterBoundary = rows[30]!
  const databaseUrl = `${base}/${database.id}`

  await page.goto(`${databaseUrl}?v=${preview.id}`)
  await expect(page.getByRole('button', { name: 'Load 1 more' })).toBeVisible()
  await expect(tableRow(page, afterBoundary.id)).toHaveCount(0)
  await tableRow(page, beforeBoundary.id).click()
  const dialog = page.getByRole('dialog', { name: 'Open row' })
  await expect(dialog).toContainText('30 of 31')
  await dialog.getByRole('button', { name: 'Next row' }).click()
  await expect(dialog.getByRole('textbox', { name: 'Title' })).toHaveValue('Task 31')
  await expect(dialog).toContainText('31 of 31')
  await expect(dialog.getByRole('button', { name: 'Next row' })).toBeDisabled()

  await page.goto(`${databaseUrl}?v=${fullPage.id}`)
  await expect(page.getByRole('button', { name: 'Load 1 more' })).toBeVisible()
  await expect(tableRow(page, afterBoundary.id)).toHaveCount(0)
  await tableRow(page, beforeBoundary.id).click()
  await expect(page).toHaveURL(`${base}/${beforeBoundary.id}`)
  await page.getByRole('button', { name: 'Next row' }).click()
  await expect(page).toHaveURL(`${base}/${afterBoundary.id}`)
  await page.getByRole('link', { name: 'Back to table' }).click()
  await expect(tableRow(page, afterBoundary.id)).toBeInViewport()
})

test('closing a keyboard-opened preview restores the grid and its active cell', async ({
  page,
}) => {
  const { request } = page
  const { project, base } = await createProject(request, 'Grid focus')
  const database = await create<{ id: string }>(request, `projects/${project.id}/databases`, {
    title: 'Tasks',
    properties: [{ name: 'Points', type: 'number' }],
  })
  const first = await create<{ id: string }>(request, `databases/${database.id}/rows`, {
    title: 'First task',
  })
  const second = await create<{ id: string }>(request, `databases/${database.id}/rows`, {
    title: 'Second task',
  })
  await page.goto(`${base}/${database.id}`)
  const grid = page.getByRole('grid')
  const firstCell = tableRow(page, first.id).locator('[data-col="1"]')
  const secondCell = tableRow(page, second.id).locator('[data-col="1"]')
  await expect(firstCell).toBeVisible()

  await grid.focus()
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('ArrowRight')
  await expect(firstCell).toHaveAttribute('data-cursor', 'true')
  await page.keyboard.press('Shift+Enter')
  const center = page.getByRole('dialog', { name: 'Open row' })
  await expect(center.getByRole('textbox', { name: 'Title' })).toHaveValue('First task')
  await page.keyboard.press('Escape')
  await expect(center).toHaveCount(0)
  await expect(grid).toBeFocused()
  await expect(firstCell).toHaveAttribute('data-cursor', 'true')
  await page.keyboard.press('ArrowDown')
  await expect(secondCell).toHaveAttribute('data-cursor', 'true')
})
