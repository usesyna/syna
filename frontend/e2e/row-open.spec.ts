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

test('view modes, width, keyboard navigation and returning from a row page', async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 900 })
  const request = page.request
  await create(request, 'auth/setup', {
    setup_token: 'e2e-setup-token',
    name: 'Ada Lovelace',
    email: 'ada@example.com',
    password: 'analytical-engine',
  })
  const workspace = await create<{ id: string; slug: string }>(request, 'workspaces', {
    name: 'Row opening',
  })
  const project = await create<{ id: string; slug: string }>(
    request,
    `workspaces/${workspace.id}/projects`,
    { name: 'Launch', visibility: 'workspace', default_level_rank: 10, fact_review_mode: 'auto' },
  )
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
  const base = `/w/${workspace.slug}/p/${project.slug}/pages`
  const databaseUrl = `${base}/${database.id}`
  await page.goto(databaseUrl)

  const scroller = page.locator('[data-database-scroller]')
  await expect(tableRow(page, first.id)).toBeVisible()
  const originalWidth = (await scroller.boundingBox())!.width
  await openRow(page, first.id)
  const side = page.getByRole('complementary', { name: 'Open row' })
  await expect(side.getByRole('textbox', { name: 'Title' })).toHaveValue('First task')
  await expect(tableRow(page, first.id)).toHaveAttribute('data-row-open', 'true')
  expect((await scroller.boundingBox())!.width).toBeLessThan(originalWidth)
  const handle = side.getByRole('separator', { name: 'Row panel width' })
  const start = (await handle.boundingBox())!
  await page.mouse.move(start.x + start.width / 2, start.y + start.height / 2)
  await page.mouse.down()
  await page.mouse.move(start.x - 72, start.y + start.height / 2)
  await page.mouse.up()
  const resized = (await side.boundingBox())!.width
  expect(resized).toBeGreaterThan(520)
  await page.keyboard.press('ArrowDown')
  await expect(side.getByRole('textbox', { name: 'Title' })).toHaveValue('Second task')
  await page.keyboard.press('Escape')
  await expect(side).toHaveCount(0)
  await page.reload()
  await openRow(page, first.id)
  expect((await side.boundingBox())!.width).toBeCloseTo(resized, 0)

  await setMode(page, 'Center')
  const center = page.getByRole('dialog', { name: 'Open row' })
  await expect(center).toContainText('1 of 2')
  await page.keyboard.press('ArrowDown')
  await expect(center).toContainText('2 of 2')
  await center.getByRole('button', { name: 'Open as page' }).click()
  await expect(page).toHaveURL(`${base}/${second.id}`)
  await expect(page.getByRole('button', { name: 'Previous row' })).toBeEnabled()
  await page.keyboard.press('ArrowUp')
  await expect(page).toHaveURL(`${base}/${first.id}`)
  await page.getByRole('link', { name: 'Back to table' }).click()
  await expect(tableRow(page, first.id)).toBeInViewport()
  await openRow(page, first.id)
  await expect(center).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(center).toHaveCount(0)

  await page.goto(`${databaseUrl}?v=${secondView.id}`)
  await openRow(page, first.id)
  await expect(side).toBeVisible()
  await setMode(page, 'Full page')
  await expect(page).toHaveURL(`${base}/${first.id}`)
  await page.getByRole('link', { name: 'Back to table' }).click()
  await expect(page).toHaveURL(`${databaseUrl}?v=${secondView.id}`)
  await openRow(page, second.id)
  await expect(page).toHaveURL(`${base}/${second.id}`)

  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto(databaseUrl)
  await openRow(page, first.id)
  await expect(page).toHaveURL(`${base}/${first.id}`)
  await expect(center).toHaveCount(0)
  await expect(side).toHaveCount(0)
})
