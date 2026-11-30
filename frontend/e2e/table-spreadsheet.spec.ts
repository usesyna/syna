import { expect, test } from '@playwright/test'
import type { APIRequestContext, Locator, Page } from '@playwright/test'
import type { Row } from '../src/features/databases/model/types'
import { addMember, createWorkspace, signInAdmin, signedIn } from './support'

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
const historyConflict = (page: Page) =>
  page
    .getByRole('region', { name: /Notifications/ })
    .getByText('This changed since; undo is no longer available')
const undo = (page: Page) => page.keyboard.press('ControlOrMeta+z')
const redo = (page: Page) => page.keyboard.press('ControlOrMeta+Shift+z')
const announcer = (page: Page) => page.locator('[data-database-announcer]')

async function getRow(page: Page, id: string): Promise<Row> {
  const response = await page.request.get(`/api/v1/database-rows/${id}`)
  expect(response.ok(), await response.text()).toBe(true)
  return response.json()
}

async function rowAt(page: Page, index: number): Promise<Row> {
  return getRow(page, (await allRows(page).nth(index).getAttribute('data-row-id'))!)
}

async function setValues(page: Page, row: Row, values: Record<string, unknown>) {
  const result = await page.request.patch(`/api/v1/database-rows/${row.id}`, {
    data: { base_version: row.version, values },
  })
  expect(result.ok(), await result.text()).toBe(true)
}

async function mouseTo(page: Page, target: Locator) {
  const rect = (await target.boundingBox())!
  await page.mouse.move(rect.x + rect.width / 2, rect.y + rect.height / 2, { steps: 8 })
}

async function dragFill(page: Page, target: Locator) {
  await mouseTo(page, handle(page))
  await page.mouse.down()
  await mouseTo(page, target)
  await page.mouse.up()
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
    `spreadsheet-lab-${testInfo.title.split(' ').slice(0, 3).join('-')}`,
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
              ...(index === 0 ? { Stage: 'In progress' } : {}),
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
  expect(copied[1]).toMatch(/<table(?:\s|>)/)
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
  await expect(announcer(page)).toHaveText('Change undone')
  await redo(page)
  await expect(cell(page, 3, 2)).toHaveText('2026-11-27')
  await expect(announcer(page)).toHaveText('Change redone')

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

test('an untouched number editor keeps full precision and sends no patch', async ({ page }) => {
  const row = await rowAt(page, 0)
  const precise = 0.1234567890123
  const pointsId = Object.keys(row.values).find((id) => row.values[id] === 1)!
  await setValues(page, row, { Points: precise })
  await page.reload()

  const patches: string[] = []
  page.on('request', (request) => {
    if (request.url().endsWith('/rows/spreadsheet')) {
      patches.push(request.url())
    }
  })
  await cell(page, 0, 1).click()
  await expect(cell(page, 0, 1).getByRole('textbox')).toHaveValue(String(precise))
  await cell(page, 1, 1).click()
  await expect(cell(page, 1, 1).getByRole('textbox')).toBeFocused()
  expect((await getRow(page, row.id)).values[pointsId]).toBe(precise)
  expect(patches).toEqual([])
})

test('undo and redo reach filtered rows and preserve cells changed since the paste', async ({
  page,
}) => {
  const rows = await Promise.all([rowAt(page, 0), rowAt(page, 1), rowAt(page, 2)])
  const pointsId = Object.keys(rows[0]!.values).find((id) => rows[0]!.values[id] === 1)!
  await cell(page, 0, 1).click()
  await spreadsheetPaste(page, { 'text/plain': '10\n20\n30' })
  await expect(page.getByText('3 cells pasted', { exact: true })).toBeVisible()

  await page.getByRole('button', { name: 'Filter', exact: true }).click()
  await page.getByRole('button', { name: 'Add a condition' }).click()
  await page
    .getByRole('combobox', { name: 'Property', exact: true })
    .selectOption({ label: 'Stage' })
  await page
    .getByRole('combobox', { name: 'Value', exact: true })
    .selectOption({ label: 'In progress' })
  await page.keyboard.press('Escape')
  await expect(allRows(page)).toHaveCount(1)
  await setValues(page, await getRow(page, rows[2]!.id), { Points: 91 })

  const readPoints = () =>
    Promise.all(rows.map(async ({ id }) => (await getRow(page, id)).values[pointsId]))
  await grid(page).focus()
  await undo(page)
  await expect(historyConflict(page)).toBeVisible()
  expect(await readPoints()).toEqual([1, 2, 91])
  await redo(page)
  await expect(announcer(page)).toHaveText('Change redone')
  expect(await readPoints()).toEqual([10, 20, 91])
})

test('a failed row write in a fill is skipped and stays out of undo and redo', async ({ page }) => {
  const kept = await rowAt(page, 2)
  const rejected = await rowAt(page, 3)
  let fills = 0
  await page.route('**/rows/spreadsheet', async (route) => {
    if (route.request().postDataJSON().sources.length) {
      fills++
      await setValues(page, rejected, { Points: 19 })
    }
    await route.continue()
  })
  await cell(page, 1, 1).click()
  await page.keyboard.press('Escape')
  await dragFill(page, cell(page, 3, 1))
  await expect(page.getByText('1 cell filled', { exact: true })).toBeVisible()
  await expect(page.getByText('1 cell skipped', { exact: true })).toBeVisible()
  await expect(cell(page, 2, 1)).toHaveText('2')
  await expect(cell(page, 3, 1)).toHaveText('19')

  await undo(page)
  await expect(announcer(page)).toHaveText('Change undone')
  await expect(cell(page, 2, 1)).toBeEmpty()
  await redo(page)
  await expect(announcer(page)).toHaveText('Change redone')
  await expect(cell(page, 2, 1)).toHaveText('2')
  expect((await getRow(page, kept.id)).values).not.toEqual(kept.values)
  await expect(cell(page, 3, 1)).toHaveText('19')
  expect(fills).toBe(1)
})

test('one paste applies valid rows around a rejected append and undoes them together', async ({
  page,
}) => {
  const row = await rowAt(page, 3)
  await page.route(
    '**/rows/spreadsheet',
    (route) => {
      const body = route.request().postDataJSON()
      body.cells.find((cell: { value: unknown }) => cell.value === 'Rejected').value = 'x'.repeat(
        256,
      )
      return route.continue({ postData: JSON.stringify(body) })
    },
    { times: 1 },
  )
  const writes: string[] = []
  page.on('request', (req) => {
    if (req.method() === 'POST' && /\/rows(?:\/spreadsheet)?$/.test(req.url()))
      writes.push(req.url())
  })
  await cell(page, 3, 0).click()
  await spreadsheetPaste(page, {
    'text/plain': ['Existing', 'Created', 'Rejected', 'Last'].join('\n'),
  })
  await expect(page.getByText('3 cells pasted', { exact: true })).toBeVisible()
  await expect(page.getByText('2 rows added · 1 cell skipped', { exact: true })).toBeVisible()
  await expect(allRows(page)).toHaveCount(6)
  expect(writes).toEqual([expect.stringMatching(/\/rows\/spreadsheet$/)])
  expect((await rowAt(page, 5)).title).toBe('Last')
  await undo(page)
  await expect(announcer(page)).toHaveText('Change undone')
  await expect(allRows(page)).toHaveCount(4)
  expect((await getRow(page, row.id)).title).toBe('Task 4')
})

test('a stale inline edit leaves the other tab’s value out of undo history', async ({ page }) => {
  const row = await rowAt(page, 0)
  const points = cell(page, 0, 1)
  await points.click()
  await points.getByRole('textbox').fill('3')
  await page.route(
    '**/rows/spreadsheet',
    async (route) => {
      await setValues(page, row, { Points: 2 })
      await route.continue()
    },
    { times: 1 },
  )
  await page.keyboard.press('Enter')
  await expect(page.getByText('1 cell skipped', { exact: true })).toBeVisible()
  await undo(page)
  await expect(points).toHaveText('2')
})

test('a refetch arriving during inline editing cannot replace the draft precondition', async ({
  page,
}) => {
  const row = await rowAt(page, 0)
  let release!: () => void
  const held = new Promise<void>((resolve) => {
    release = resolve
  })
  const querying = page.waitForRequest('**/databases/*/query')
  await page.route(
    '**/databases/*/query',
    async (route) => {
      await setValues(page, row, { Points: 42, title: 'Refetched row' })
      const response = await route.fetch()
      await held
      await route.fulfill({ response })
    },
    { times: 1 },
  )

  // A save on a different row starts the refetch while the old values are still visible.
  await cell(page, 1, 1).click()
  await cell(page, 1, 1).getByRole('textbox').fill('20')
  await page.keyboard.press('Enter')
  await querying
  const points = cell(page, 0, 1)
  await points.click()
  await expect(points.getByRole('textbox')).toHaveValue('1')
  await points.getByRole('textbox').fill('3')
  release()
  await expect(cell(page, 0, 0)).toContainText('Refetched row')
  const saving = page.waitForResponse('**/rows/spreadsheet')
  await page.keyboard.press('Enter')
  expect(await (await saving).json()).toMatchObject({ updated: [], skipped: [0] })
  await expect(page.getByText('1 cell skipped', { exact: true })).toBeVisible()
  await expect(points).toHaveText('42')
})

test('quick multi-select picks stay visible and save in row version order', async ({ page }) => {
  const row = await rowAt(page, 0)
  await post(page.request, `/api/v1/databases/${row.database_id}/properties`, {
    name: 'Tags',
    type: 'multi_select',
    config: { options: [{ name: 'Alpha' }, { name: 'Beta' }] },
  })
  await page.reload()
  const tags = cell(page, 0, 5)
  await tags.click()
  let release!: () => void
  const held = new Promise<void>((resolve) => {
    release = resolve
  })
  const writes: {
    expected_version: number
    expected_value: unknown
    value: string[]
    property_id: string
  }[] = []
  await page.route('**/rows/spreadsheet', async (route) => {
    writes.push(route.request().postDataJSON().cells[0])
    if (writes.length === 1) await held
    await route.continue()
  })
  await page.getByRole('option', { name: 'Alpha' }).click()
  await page.getByRole('option', { name: 'Beta' }).click()
  await expect(tags).toContainText('Alpha')
  await expect(tags).toContainText('Beta')
  expect(writes).toHaveLength(1)
  release()
  await expect
    .poll(async () => (await getRow(page, row.id)).values[writes[0]!.property_id])
    .toHaveLength(2)
  const [first, second] = writes
  expect(second).toMatchObject({
    expected_version: first!.expected_version + 1,
    expected_value: first!.value,
  })
  await page.keyboard.press('Escape')
  await undo(page)
  await expect(tags).toHaveText('Alpha')
})

test('history retries failed row reads and spreadsheet writes on their original stacks', async ({
  page,
}) => {
  const row = await rowAt(page, 0)
  const points = cell(page, 0, 1)
  await points.click()
  await spreadsheetPaste(page, { 'text/plain': '19' })
  await expect(points).toHaveText('19')
  await page.route(`**/database-rows/${row.id}`, (route) => route.fulfill({ status: 503 }), {
    times: 1,
  })
  await undo(page)
  const retry = page.getByText('Some changes could not be applied. Retry Undo or Redo.', {
    exact: true,
  })
  await expect(retry).toBeVisible()
  await expect(points).toHaveText('19')
  await undo(page)
  await expect(points).toHaveText('1')
  await expect(announcer(page)).toHaveText('Change undone')
  await page.route('**/rows/spreadsheet', (route) => route.fulfill({ status: 503 }), { times: 1 })
  const failed = page.waitForResponse('**/rows/spreadsheet')
  await redo(page)
  expect((await failed).status()).toBe(503)
  await expect(retry.last()).toBeVisible()
  await expect(points).toHaveText('1')
  await redo(page)
  await expect(points).toHaveText('19')
  await expect(announcer(page)).toHaveText('Change redone')
})

test('undoing local cell edits lets an earlier append be undone and redone', async ({ page }) => {
  await cell(page, 3, 0).click()
  await spreadsheetPaste(page, { 'text/plain': 'Task 4\nAppended\t10' })
  await expect(page.getByText('1 row added', { exact: true })).toBeVisible()
  const appended = await rowAt(page, 4)
  const points = cell(page, 4, 1)
  const savedCell = () =>
    page.waitForResponse((response) => response.url().endsWith('/rows/spreadsheet'))
  async function edit(value: string) {
    await points.click()
    await points.getByRole('textbox').fill(value)
    const saved = savedCell()
    await page.keyboard.press('Enter')
    expect((await saved).ok()).toBe(true)
    await expect(points).toHaveText(value)
  }
  async function replayCell(direction: 'undo' | 'redo', value: string) {
    const saved = savedCell()
    await (direction === 'undo' ? undo(page) : redo(page))
    expect((await saved).ok()).toBe(true)
    await expect(points).toHaveText(value)
    await expect(announcer(page)).toHaveText(
      direction === 'undo' ? 'Change undone' : 'Change redone',
    )
  }
  await edit('20')
  await edit('30')
  await replayCell('undo', '20')
  await replayCell('undo', '10')
  await undo(page)
  await expect(allRows(page)).toHaveCount(4)
  expect((await getRow(page, appended.id)).trashed_at).toBeTruthy()
  await redo(page)
  await expect(points).toHaveText('10')
  await expect(announcer(page)).toHaveText('Change redone')
  await replayCell('redo', '20')
  await replayCell('redo', '30')
})

test('undo skips an appended row with a new child and still removes an unchanged sibling', async ({
  page,
}) => {
  await cell(page, 3, 0).click()
  await spreadsheetPaste(page, { 'text/plain': 'Task 4\nParent\nClean' })
  await expect(page.getByText('2 rows added', { exact: true })).toBeVisible()
  const parent = await rowAt(page, 4)
  const clean = await rowAt(page, 5)
  const anotherTab = await page.context().newPage()
  const child = await post<{ id: string }>(
    anotherTab.request,
    `/api/v1/projects/${parent.project_id}/pages`,
    {
      parent_id: parent.id,
      title: 'New child',
    },
  )
  await anotherTab.close()
  await undo(page)
  await expect(historyConflict(page)).toBeVisible()
  await expect(allRows(page)).toHaveCount(5)
  expect((await getRow(page, parent.id)).trashed_at).toBeNull()
  expect((await getRow(page, clean.id)).trashed_at).toBeTruthy()
  const childPage = await page.request.get(`/api/v1/pages/${child.id}`)
  expect(childPage.ok()).toBe(true)
  expect((await childPage.json()).trashed_at).toBeNull()
})

test('grouped fill skips conflicting series values in the preview and shows the skipped cells', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 1000 })
  const first = await rowAt(page, 0)
  const second = await rowAt(page, 1)
  const target = await rowAt(page, 2)
  await post(page.request, `/api/v1/databases/${target.database_id}/properties`, {
    name: 'Tags',
    type: 'multi_select',
    config: { options: [{ name: 'Alpha' }, { name: 'Beta' }] },
  })
  await setValues(page, first, { Tags: ['Alpha'] })
  await setValues(page, second, { Tags: ['Alpha'], Points: 3 })
  await setValues(page, target, { Tags: ['Alpha', 'Beta'] })
  const tagged = await getRow(page, target.id)
  await page.reload()
  await page.getByRole('button', { name: 'Group', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Tags', exact: true }).click()
  const appearances = grid(page).locator(`[data-row-id="${target.id}"] [data-cell][data-col="1"]`)
  await expect(appearances).toHaveCount(2)
  await expect(appearances.last()).toBeInViewport()
  const index = Number(await appearances.first().getAttribute('data-row'))
  expect(Number(await appearances.last().getAttribute('data-row'))).toBe(index + 1)
  await cell(page, index - 2, 1).click()
  await page.keyboard.press('Escape')
  await cell(page, index - 1, 1).click({ modifiers: ['Shift'] })
  await mouseTo(page, handle(page))
  await page.mouse.down()
  await mouseTo(page, appearances.last())
  await expect(appearances.first()).not.toHaveAttribute('data-fill-preview')
  await expect(appearances.last()).not.toHaveAttribute('data-fill-preview')
  await page.mouse.up()
  await expect(page.getByText('0 cells filled', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Show skipped cells' }).click()
  const report = page.getByRole('dialog', { name: '2 cells skipped' })
  await expect(
    report.getByText('Different values target the same cell in multiple groups.'),
  ).toHaveCount(2)
  expect((await getRow(page, target.id)).version).toBe(tagged.version)
})

test('grouped paste reports different inputs targeting the same underlying cell', async ({
  page,
}) => {
  const row = await rowAt(page, 0)
  await post(page.request, `/api/v1/databases/${row.database_id}/properties`, {
    name: 'Tags',
    type: 'multi_select',
    config: { options: [{ name: 'Alpha' }, { name: 'Beta' }] },
  })
  await setValues(page, row, { Tags: ['Alpha', 'Beta'] })
  const tagged = await getRow(page, row.id)
  await page.reload()
  await page.getByRole('button', { name: 'Group', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Tags', exact: true }).click()
  const appearances = grid(page).locator(`[data-row-id="${row.id}"] [data-cell][data-col="1"]`)
  await expect(appearances).toHaveCount(2)
  const first = Number(await appearances.first().getAttribute('data-row'))
  expect(Number(await appearances.last().getAttribute('data-row'))).toBe(first + 1)

  await appearances.first().click()
  await spreadsheetPaste(page, { 'text/plain': '7\n8' })
  await expect(page.getByText('0 cells pasted', { exact: true })).toBeVisible()
  await expect(appearances).toHaveText(['1', '1'])
  expect((await getRow(page, row.id)).version).toBe(tagged.version)
  await page.getByRole('button', { name: 'Show skipped cells' }).click()
  const report = page.getByRole('dialog', { name: '2 cells skipped' })
  await expect(
    report.getByText('Different values target the same cell in multiple groups.'),
  ).toHaveCount(2)
  await page.keyboard.press('Escape')

  await spreadsheetPaste(page, { 'text/plain': '7\n7' })
  await expect(page.getByText('1 cell pasted', { exact: true })).toBeVisible()
  await expect(appearances).toHaveText(['7', '7'])
})

test('a paste rejected in every row creates no rows', async ({ page }) => {
  const row = await rowAt(page, 3)
  let creates = 0
  await page.route(`**/api/v1/databases/${row.database_id}/rows/spreadsheet`, async (route) => {
    if (route.request().method() === 'POST') creates += 1
    await route.continue()
  })
  await cell(page, 3, 4).click()
  await spreadsheetPaste(page, { 'text/plain': '4\n5\n6' })
  await expect(page.getByText('0 cells pasted', { exact: true })).toBeVisible()
  await expect(page.getByText('3 cells skipped', { exact: true })).toBeVisible()
  await expect(allRows(page)).toHaveCount(4)
  expect(creates).toBe(0)
})

test('the append confirmation and preview omit lines with only rejected cells', async ({
  page,
}) => {
  await cell(page, 3, 1).click()
  await spreadsheetPaste(page, { 'text/plain': '9\nbad\n11\nbad\n12\n13\n14' })
  const confirm = page.getByRole('dialog', { name: 'Paste 7 rows' })
  await expect(confirm.getByText(/This adds 4 rows at the bottom/)).toBeVisible()
  const add = confirm.getByRole('button', { name: 'Add 4 rows and paste' })
  const preview = grid(page).locator('[data-paste-preview] > div')
  await expect(preview).toHaveText(['11', '12', '13', '14'])
  await add.click()
  await expect(page.getByText('4 rows added · 2 cells skipped', { exact: true })).toBeVisible()
  await expect(allRows(page)).toHaveCount(8)
  await expect(cell(page, 4, 1)).toHaveText('11')
  await expect(cell(page, 7, 1)).toHaveText('14')
})

test('a horizontal fill cannot expose a restricted relation title in shared text', async ({
  page,
  browser,
}) => {
  const shared = await rowAt(page, 0)
  const { request } = page
  const database = `/api/v1/databases/${shared.database_id}`
  const response = await request.get(database)
  expect(response.ok()).toBe(true)
  const { workspace_id } = (await response.json()) as { workspace_id: string }
  const related = await post<{ id: string }>(
    request,
    `/api/v1/projects/${shared.project_id}/databases`,
    { title: 'Specs' },
  )
  const secret = await post<{ id: string }>(request, `/api/v1/databases/${related.id}/rows`, {
    title: 'Restricted fixture title',
    level_rank: 30,
  })
  await post(request, `${database}/properties`, {
    name: 'Related spec',
    type: 'relation',
    config: { database_id: related.id },
  })
  await post(request, `${database}/properties`, { name: 'Notes', type: 'text' })
  await setValues(page, shared, { 'Related spec': [secret.id], Notes: 'Shared notes' })
  await page.reload()

  const notes = cell(page, 0, 6)
  await notes.click()
  await page.keyboard.press('Escape')
  await page.keyboard.press('ArrowLeft')
  await expect(cell(page, 0, 5)).toContainText('Restricted fixture title')
  await dragFill(page, notes)
  await expect(page.getByText('0 cells filled', { exact: true })).toBeVisible()
  await expect(notes).toHaveText('Shared notes')

  const person = {
    name: 'Spreadsheet Reader',
    email: 'spreadsheet-reader@example.com',
    password: 'spreadsheet-reader-password',
  }
  await addMember(request, browser, workspace_id, person, 'viewer')
  const context = await signedIn(browser, person)
  try {
    const reader = await context.newPage()
    await reader.goto(page.url())
    await expect(cell(reader, 0, 6)).toHaveText('Shared notes')
    await expect(grid(reader)).not.toContainText('Restricted fixture title')
  } finally {
    await context.close()
  }
})
