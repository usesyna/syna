import { expect, test } from '@playwright/test'
import type { APIRequestContext, Locator, Page } from '@playwright/test'
import { createWorkspace, signInAdmin } from './support'

async function post<T>(request: APIRequestContext, url: string, data: unknown): Promise<T> {
  const response = await request.post(url, { data })
  expect(response.ok(), await response.text()).toBe(true)
  return response.json()
}

const grid = (page: Page) => page.locator('[data-database-grid]')
const cell = (page: Page, row: number, col: number) =>
  grid(page).locator(`[data-cell][data-row="${row}"][data-col="${col}"]`)
const handle = (page: Page) => grid(page).locator('[data-fill-handle]')
const selected = (page: Page) => grid(page).locator('[data-cell][aria-selected="true"]')
const allRows = (page: Page) => grid(page).locator('[data-row-id]')
const undo = (page: Page) => page.keyboard.press('ControlOrMeta+z')
const redo = (page: Page) => page.keyboard.press('ControlOrMeta+Shift+z')

async function mouseTo(page: Page, target: Locator) {
  const rect = (await target.boundingBox())!
  await page.mouse.move(rect.x + rect.width / 2, rect.y + rect.height / 2, { steps: 8 })
}

async function spreadsheetPaste(page: Page, data: Record<string, string>) {
  await page.evaluate((formats) => {
    const clipboardData = new DataTransfer()
    for (const [type, text] of Object.entries(formats)) clipboardData.setData(type, text)
    document.activeElement!.dispatchEvent(
      new ClipboardEvent('paste', {
        clipboardData,
        bubbles: true,
        cancelable: true,
      }),
    )
  }, data)
}

async function clipboardContents(page: Page) {
  return page.evaluate(() => {
    const clipboardData = new DataTransfer()
    document.activeElement!.dispatchEvent(
      new ClipboardEvent('copy', {
        clipboardData,
        bubbles: true,
        cancelable: true,
      }),
    )
    return Object.fromEntries(
      clipboardData.types.map((type) => [type, clipboardData.getData(type)]),
    )
  })
}

test.beforeEach(async ({ page }, testInfo) => {
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(
    request,
    'Spreadsheet Lab',
    `spreadsheet-lab-${testInfo.title.split(' ')[0]}`,
  )
  const project = await post<{ id: string; slug: string }>(
    request,
    `/api/v1/workspaces/${workspace.id}/projects`,
    {
      name: 'Launch',
      visibility: 'workspace',
      default_level_rank: 10,
      fact_review_mode: 'auto',
    },
  )
  const database = await post<{ id: string; properties: { id: string; name: string }[] }>(
    request,
    `/api/v1/projects/${project.id}/databases`,
    {
      title: 'Sprint',
      properties: [
        { name: 'Points', type: 'number' },
        { name: 'Due', type: 'date', config: { date_format: 'iso' } },
        { name: 'Stage', type: 'select', config: { options: [{ name: 'In progress' }] } },
        { name: 'ID', type: 'unique_id' },
      ],
    },
  )
  const id = (name: string) => database.properties.find((prop) => prop.name === name)!.id
  for (let index = 0; index < 4; index += 1) {
    await post(request, `/api/v1/databases/${database.id}/rows`, {
      title: `Task ${index + 1}`,
      values:
        index < 2
          ? {
              [id('Points')]: index + 1,
              [id('Due')]: { start: `2026-11-2${index + 4}`, end: null },
            }
          : {},
    })
  }
  await page.goto(`/w/${workspace.slug}/p/${project.slug}/pages/${database.id}`)
  await expect(allRows(page)).toHaveCount(4)
})

test('click edits immediately and drag or Shift selects cells without selecting text', async ({
  page,
}) => {
  const title = cell(page, 0, 0)
  await title.click()
  const input = title.getByRole('textbox')
  await expect(input).toBeFocused()
  await input.fill('Discard this')
  await page.keyboard.press('Escape')
  await expect(title).toHaveAttribute('aria-selected', 'true')
  await expect(title).toHaveText(/Task 1/)
  await expect(grid(page)).toBeFocused()

  await title.click()
  await input.fill('Renamed')
  await page.keyboard.press('Tab')
  await expect(title).toHaveText(/Renamed/)
  await expect(cell(page, 0, 1)).toHaveAttribute('aria-selected', 'true')

  await cell(page, 0, 3).click()
  await expect(page.getByRole('option', { name: 'In progress' })).toBeVisible()
  await page.keyboard.press('Escape')
  await mouseTo(page, cell(page, 0, 1))
  await page.mouse.down()
  await mouseTo(page, cell(page, 2, 2))
  await page.mouse.up()
  await expect(selected(page)).toHaveCount(6)
  expect(await page.evaluate(() => window.getSelection()?.toString())).toBe('')
  await mouseTo(page, cell(page, 3, 3))
  await expect(selected(page)).toHaveCount(6)
  await cell(page, 3, 1).click({ modifiers: ['Shift'] })
  await expect(selected(page)).toHaveCount(4)
  await expect(grid(page)).toBeFocused()
})

test('clipboard works immediately after clicking and pastes one cell into a selected range', async ({
  page,
  context,
}) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await cell(page, 0, 1).click()
  await expect(cell(page, 0, 1).getByRole('textbox')).toBeFocused()
  await page.keyboard.press('ControlOrMeta+c')
  const copied = await page.evaluate(async () => {
    const [item] = await navigator.clipboard.read()
    return Promise.all(
      [item!.getType('text/plain'), item!.getType('text/html')].map(async (data) =>
        (await data).text(),
      ),
    )
  })
  expect(copied[0]).toBe('1')
  expect(copied[1]).toContain('<table>')
  await cell(page, 2, 1).click()
  await cell(page, 3, 1).click({ modifiers: ['Shift'] })
  await expect(grid(page)).toBeFocused()
  await page.keyboard.press('ControlOrMeta+v')
  await expect(cell(page, 2, 1)).toHaveText('1')
  await expect(cell(page, 3, 1)).toHaveText('1')
  await expect(page.getByText('2 cells pasted', { exact: true })).toBeVisible()
  await undo(page)
  await expect(cell(page, 2, 1)).toBeEmpty()
  await expect(cell(page, 3, 1)).toBeEmpty()
})

test('pasting a spreadsheet block previews and confirms appended rows with conversion details', async ({
  page,
}) => {
  await cell(page, 3, 0).click()
  const contents = ['New A', 'New B', 'New C', 'New D', 'New E']
    .map(
      (title, index) =>
        `<tr><td>${title}</td><td>${index + 10}</td><td>${index === 2 ? 'end of month' : '2026-12-02'}</td></tr>`,
    )
    .join('')
  await spreadsheetPaste(page, { 'text/html': `<table>${contents}</table>` })
  const confirm = page.getByRole('dialog', { name: 'Paste 5 rows' })
  await expect(confirm).toBeVisible()
  await expect(confirm.getByText('Row 6 · Due')).toBeVisible()
  await expect(confirm.getByText('The value could not be converted to Date.')).toBeVisible()
  await expect(grid(page).locator('[data-paste-preview]')).toContainText('New E')
  await expect(allRows(page)).toHaveCount(4)
  await page.keyboard.press('Enter')
  await expect(allRows(page)).toHaveCount(8)
  await expect(cell(page, 7, 0)).toHaveText(/New E/)
  await expect(cell(page, 5, 2)).toBeEmpty()
  await expect(page.getByText('4 rows added · 1 cell skipped', { exact: true })).toBeVisible()
  await cell(page, 7, 0).click()
  const copied = await clipboardContents(page)
  expect(copied['text/plain']).toBe('New E')
  await page.keyboard.press('Escape')
  await undo(page)
  await expect(allRows(page)).toHaveCount(4)
  await expect(cell(page, 3, 0)).toHaveText(/Task 4/)
  await expect(page.getByText('Change undone', { exact: true })).toBeAttached()
  await redo(page)
  await expect(allRows(page)).toHaveCount(8)
  await expect(cell(page, 7, 0)).toHaveText(/New E/)
})

test('fill previews series and copies with Alt, with one undo step per drag', async ({ page }) => {
  await cell(page, 0, 1).click()
  await cell(page, 1, 2).click({ modifiers: ['Shift'] })
  await expect(handle(page)).toBeVisible()
  await mouseTo(page, handle(page))
  await page.mouse.down()
  await mouseTo(page, cell(page, 3, 2))
  await expect(cell(page, 2, 1)).toHaveAttribute('data-fill-preview', '')
  await expect(cell(page, 2, 1)).toHaveText('3')
  await expect(cell(page, 3, 2)).toHaveText('2026-11-27')
  await page.keyboard.down('Alt')
  await expect(cell(page, 2, 1)).toHaveText('1')
  await expect(cell(page, 3, 2)).toHaveText('2026-11-25')
  await page.keyboard.up('Alt')
  await expect(cell(page, 3, 2)).toHaveText('2026-11-27')
  await page.mouse.up()
  await expect(cell(page, 3, 2)).not.toHaveAttribute('data-fill-preview')
  await expect(cell(page, 3, 2)).toHaveText('2026-11-27')
  await undo(page)
  await expect(cell(page, 2, 1)).toBeEmpty()
  await expect(cell(page, 3, 2)).toBeEmpty()
  await redo(page)
  await expect(cell(page, 3, 2)).toHaveText('2026-11-27')

  await cell(page, 0, 1).click()
  await cell(page, 1, 2).click({ modifiers: ['Shift'] })
  await mouseTo(page, handle(page))
  await page.mouse.down()
  await page.keyboard.down('Alt')
  await mouseTo(page, cell(page, 3, 2))
  await page.mouse.up()
  await page.keyboard.up('Alt')
  await expect(cell(page, 2, 1)).toHaveText('1')
  await expect(cell(page, 3, 2)).toHaveText('2026-11-25')
})

test('phone editing keeps the grid visible and saves from the keyboard bar', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const title = cell(page, 0, 0)
  await title.click()
  const field = page.getByRole('textbox', { name: 'Name', exact: true })
  await expect(field).toBeFocused()
  await expect(title.getByRole('textbox')).toHaveCount(0)
  await expect(title).toHaveText(/Task 1/)
  await field.fill('Edited on phone')
  await page.getByRole('button', { name: 'Save cell', exact: true }).click()
  await expect(field).toHaveCount(0)
  await expect(title).toHaveText(/Edited on phone/)
})
