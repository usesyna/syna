import { expect, test } from '@playwright/test'
import type { APIRequestContext, Browser, BrowserContext, Locator, Page } from '@playwright/test'

// Must match e2e/stack.py and the first account of app.spec.ts.
const SETUP_TOKEN = 'e2e-setup-token'
const ada = { name: 'Ada Lovelace', email: 'ada@example.com', password: 'analytical-engine' }
// Margaret edits; Alan reads, with a clearance up to Internal.
const margaret = {
  name: 'Margaret Hamilton',
  email: 'margaret@example.com',
  password: 'apollo-guidance',
}
const alan = { name: 'Alan Turing', email: 'alan@example.com', password: 'enigma-machine' }

const INTERNAL = 10
const CONFIDENTIAL = 30
const WORKSPACE_NAME = 'Databases Lab'

test.describe.configure({ mode: 'serial' })

let workspaceId: string
let projectId: string
let projectPath: string
let databaseUrl: string
let databaseId: string
let adaContext: BrowserContext
let page: Page

async function invite(
  admin: BrowserContext,
  browser: Browser,
  person: { name: string; email: string; password: string },
  role: 'editor' | 'viewer',
  clearance: number,
) {
  const created = await admin.request.post(`/api/v1/workspaces/${workspaceId}/invites`, {
    data: { email: person.email, role, clearance_rank: clearance, projects: [] },
  })
  expect(created.ok()).toBe(true)
  const { token } = (await created.json()) as { token: string }
  const context = await browser.newContext()
  const accepted = await context.request.post(`/api/v1/auth/invites/${token}/accept`, {
    data: { name: person.name, password: person.password },
  })
  expect(accepted.ok()).toBe(true)
  await context.close()
}

async function signedIn(browser: Browser, person: { email: string; password: string }) {
  const context = await browser.newContext()
  const response = await context.request.post('/api/v1/auth/login', {
    data: { email: person.email, password: person.password },
  })
  expect(response.ok()).toBe(true)
  return context
}

function grid(target: Page): Locator {
  return target.locator('[data-database-grid]')
}

/** A cell of the table by row title and column name. */
function cell(target: Page, rowTitle: string, column: number): Locator {
  return grid(target)
    .locator('[role=row]')
    .filter({ hasText: rowTitle })
    .locator(`[role=gridcell][data-col="${column}"]`)
}

async function json<T>(
  request: APIRequestContext,
  method: 'get' | 'post' | 'patch',
  url: string,
  data?: unknown,
): Promise<T> {
  const response = await request[method](url, data === undefined ? undefined : { data })
  expect(response.ok(), `${method} ${url}: ${response.status()} ${await response.text()}`).toBe(
    true,
  )
  return (await response.json()) as T
}

/** Adds a property from the + of the table header. */
async function addProperty(name: string, type: string) {
  await page.getByRole('button', { name: 'Add a property' }).click()
  await page.getByRole('textbox', { name: 'Property name' }).fill(name)
  await page.getByRole('option', { name: type, exact: true }).click()
  await expect(page.getByRole('columnheader', { name })).toBeVisible()
}

test.beforeAll(async ({ browser }) => {
  adaContext = await browser.newContext()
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
  const workspace = await json<{ id: string; slug: string }>(
    adaContext.request,
    'post',
    '/api/v1/workspaces',
    {
      name: WORKSPACE_NAME,
    },
  )
  workspaceId = workspace.id
  const project = await json<{ id: string; slug: string }>(
    adaContext.request,
    'post',
    `/api/v1/workspaces/${workspace.id}/projects`,
    {
      name: 'Launch',
      visibility: 'workspace',
      default_level_rank: INTERNAL,
      fact_review_mode: 'auto',
    },
  )
  projectId = project.id
  projectPath = `/w/${workspace.slug}/p/${project.slug}`
  await invite(adaContext, browser, margaret, 'editor', CONFIDENTIAL)
  await invite(adaContext, browser, alan, 'viewer', INTERNAL)
  page = await adaContext.newPage()
})

test.afterAll(async () => {
  await adaContext?.close()
})

test('a wide table scrolls independently of the database page and its sub-pages', async () => {
  const database = await json<{ id: string }>(
    adaContext.request,
    'post',
    `/api/v1/projects/${projectId}/databases`,
    {
      title: 'Exam results',
      properties: Array.from({ length: 8 }, (_, index) => ({
        name: `Exam ${index + 1}`,
        type: 'text',
      })),
    },
  )
  await json(adaContext.request, 'post', `/api/v1/databases/${database.id}/rows`, {
    title: 'First result',
  })

  const pageScroller = page.locator('[data-database-scroller]')
  const tableScroller = page.locator('[data-database-table-scroller]')
  const title = pageScroller.locator('[data-field="title"]')
  const subpages = pageScroller.getByRole('region', { name: /Sub-pages/ })
  const pinned = cell(page, 'First result', 0)
  const scrolling = cell(page, 'First result', 1)
  const left = (locator: Locator) =>
    locator.evaluate((element) => element.getBoundingClientRect().left)
  const viewport = page.viewportSize()!

  try {
    for (const [fullWidth, width] of [
      [false, 1600],
      [true, 1600],
      [true, 390],
    ] as const) {
      await test.step(`full width ${fullWidth}, viewport ${width}px`, async () => {
        await page.setViewportSize({ ...viewport, width })
        await json(adaContext.request, 'patch', `/api/v1/pages/${database.id}`, {
          full_width: fullWidth,
          show_subpages: true,
        })
        await page.goto(`${projectPath}/pages/${database.id}`)
        await expect(subpages.getByRole('link', { name: 'First result' })).toBeVisible()
        await expect(pinned).toBeInViewport()
        const initial = await Promise.all([title, subpages, pinned, scrolling].map(left))

        const bounds = (await tableScroller.boundingBox())!
        await page.mouse.move(bounds.x + bounds.width / 2, bounds.y + 16)
        await page.mouse.wheel(220, 0)
        await expect
          .poll(() => tableScroller.evaluate((element) => element.scrollLeft))
          .toBeGreaterThan(0)
        await expect.poll(() => left(scrolling)).toBeLessThan(initial[3]!)

        expect(await page.evaluate(() => window.scrollX)).toBe(0)
        expect(
          await pageScroller.evaluate((element) => ({
            left: element.scrollLeft,
            overflow: element.scrollWidth - element.clientWidth,
          })),
        ).toEqual({ left: 0, overflow: 0 })
        for (const [index, locator] of [title, subpages, pinned].entries()) {
          expect(await left(locator)).toBeCloseTo(initial[index]!, 0)
        }
      })
    }
  } finally {
    await page.setViewportSize(viewport)
  }
})

test('an inline table scrolls independently of its document on desktop and phone', async () => {
  const doc = await json<{ id: string }>(
    adaContext.request,
    'post',
    `/api/v1/projects/${projectId}/pages`,
    { title: 'Exam notes' },
  )
  const url = `${projectPath}/pages/${doc.id}`
  await page.goto(url)
  const editor = page.locator('.bn-editor')
  await expect(editor).toHaveAttribute('contenteditable', 'true')
  await editor.locator('.bn-inline-content').first().click()
  await page.keyboard.type('/database')
  await page.getByRole('option', { name: /Database – inline/ }).click()
  const embed = editor.locator('[data-content-type="databaseView"]')
  await expect(embed.getByRole('tab', { name: 'Table' })).toBeVisible()
  const id = await embed.getAttribute('data-database-id')
  for (let column = 1; column <= 5; column++) {
    await json(adaContext.request, 'post', `/api/v1/databases/${id}/properties`, {
      name: `Exam ${column}`,
      type: 'text',
    })
  }

  const tableScroller = embed.locator('[data-database-table-scroller]')
  const viewport = page.viewportSize()!
  try {
    for (const [fullWidth, width] of [
      [false, 1600],
      [true, 1600],
      [true, 390],
    ] as const) {
      await page.setViewportSize({ ...viewport, width })
      await json(adaContext.request, 'patch', `/api/v1/pages/${doc.id}`, { full_width: fullWidth })
      await page.goto(url)
      await expect(embed.getByRole('columnheader', { name: 'Exam 5' })).toBeVisible()
      const bounds = (await tableScroller.boundingBox())!
      await page.mouse.move(bounds.x + bounds.width / 2, bounds.y + 16)
      await page.mouse.wheel(220, 0)
      await expect
        .poll(() => tableScroller.evaluate((element) => element.scrollLeft))
        .toBeGreaterThan(0)
      expect(
        await page.locator('main').evaluate((element) => ({
          left: element.scrollLeft,
          overflow: element.scrollWidth - element.clientWidth,
        })),
      ).toEqual({ left: 0, overflow: 0 })
      expect(await page.evaluate(() => window.scrollX)).toBe(0)
    }
  } finally {
    await page.setViewportSize(viewport)
  }
})

test('Sub-pages shows readable chips and creates a child at the row level', async ({ browser }) => {
  const database = await json<{ id: string }>(
    adaContext.request,
    'post',
    `/api/v1/projects/${projectId}/databases`,
    { title: 'Sub-pages test' },
  )
  const row = await json<{ id: string; level_rank: number }>(
    adaContext.request,
    'post',
    `/api/v1/databases/${database.id}/rows`,
    { title: 'Parent task' },
  )
  await json(adaContext.request, 'post', `/api/v1/projects/${projectId}/pages`, {
    parent_id: row.id,
    title: 'Existing child',
  })
  const url = `${projectPath}/pages/${database.id}`
  await page.goto(url)
  await expect(cell(page, 'Parent task', 0)).toBeVisible()
  await addProperty('Sub-pages', 'Sub-pages')
  const subpages = cell(page, 'Parent task', 1)
  await expect(subpages.getByRole('link', { name: 'Existing child' })).toBeVisible()
  await subpages.click()
  await expect(subpages).toHaveAttribute('aria-readonly', 'true')
  await subpages.getByRole('button', { name: 'New sub-page' }).click()
  await expect(page.getByRole('textbox', { name: 'Title', exact: true })).toBeFocused()
  const created = await json<{
    id: string
    parent_id: string
    project_id: string
    level_rank: number
  }>(adaContext.request, 'get', `/api/v1/pages/${page.url().split('/').pop()}`)
  expect(created).toMatchObject({
    parent_id: row.id,
    project_id: projectId,
    level_rank: row.level_rank,
  })
  await json(adaContext.request, 'patch', `/api/v1/pages/${created.id}`, { title: 'Visible notes' })
  for (const title of ['Hidden notes', 'Hidden plans']) {
    await json(adaContext.request, 'post', `/api/v1/projects/${projectId}/pages`, {
      parent_id: row.id,
      title,
      level_rank: CONFIDENTIAL,
    })
  }
  await page.goto(url)
  await expect(subpages.getByText('+2', { exact: true })).toBeVisible()

  const context = await signedIn(browser, alan)
  try {
    const reader = await context.newPage()
    await reader.goto(url)
    const readable = cell(reader, 'Parent task', 1)
    const chip = readable.getByRole('link', { name: 'Visible notes' })
    await expect(chip).toBeVisible()
    await expect(readable).not.toContainText(/Hidden|\+\d/)
    await expect(readable.getByRole('button')).toHaveCount(0)
    await chip.click()
    await expect(reader).toHaveURL(`${projectPath}/pages/${created.id}`)
  } finally {
    await context.close()
  }
})

test('create a database and give it properties of several types', async () => {
  await page.goto(projectPath)
  await page.getByRole('button', { name: `Only ${WORKSPACE_NAME}`, exact: true }).click()
  await page.getByRole('button', { name: 'New', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Database', exact: true }).click()
  const gallery = page.getByRole('dialog', { name: 'New database' })
  await gallery.getByRole('button', { name: 'Empty database', exact: true }).click()
  await gallery.getByRole('button', { name: 'Create empty database' }).click()
  await expect(page).toHaveURL(/\/pages\/[0-9a-f-]+$/)
  databaseUrl = page.url()
  databaseId = databaseUrl.split('/').pop()!

  const title = page.getByRole('textbox', { name: 'Database title' })
  await expect(title).toBeFocused()
  await page.keyboard.type('Launch plan')
  await page.keyboard.press('Enter')
  await expect(
    page
      .getByRole('complementary', { name: 'Workspace' })
      .getByRole('link', { name: 'Launch plan' }),
  ).toBeVisible()

  await addProperty('Status', 'Status')
  await addProperty('Priority', 'Select')
  await addProperty('Due', 'Date')
  await addProperty('Estimate', 'Number')
  await addProperty('Shipped', 'Checkbox')
  await expect(page.getByRole('columnheader')).toHaveCount(8)

  await page.reload()
  await expect(page.getByRole('columnheader', { name: 'Shipped' })).toBeVisible()
})

test('drag a column by its header grip and keep deleted columns in that view on restore', async ({
  browser,
}) => {
  const database = await json<{ id: string; properties: { id: string; name: string }[] }>(
    adaContext.request,
    'post',
    `/api/v1/projects/${projectId}/databases`,
    {
      title: 'Column order',
      properties: [
        { name: 'Priority', type: 'text' },
        { name: 'Notes', type: 'text' },
        { name: 'Estimate', type: 'number' },
      ],
    },
  )
  const propertyId = (name: string) => database.properties.find((prop) => prop.name === name)!.id
  const view = await json<{ id: string }>(
    adaContext.request,
    'post',
    `/api/v1/databases/${database.id}/views`,
    {
      name: 'Planning',
      layout: 'table',
      config: { visible_properties: ['Priority', 'Notes', 'Estimate'].map(propertyId) },
    },
  )
  const url = `${projectPath}/pages/${database.id}?v=${view.id}`
  await page.goto(url)
  const headers = grid(page).locator('[role=columnheader][aria-colindex]')
  await expect(headers).toHaveText(['Name', 'Priority', 'Notes', 'Estimate'])
  const notesUrl = `/api/v1/databases/${database.id}/properties/${propertyId('Notes')}`
  expect((await adaContext.request.delete(notesUrl)).ok()).toBe(true)
  await page.reload()
  await expect(headers).toHaveText(['Name', 'Priority', 'Estimate'])
  await expect(headers.first().locator('[data-column-drag-handle]')).toHaveCount(0)

  const estimate = grid(page).getByRole('columnheader', { name: 'Estimate' })
  const grip = estimate.locator('[data-column-drag-handle]')
  await expect(grip).toHaveCSS('opacity', '0')
  await estimate.getByRole('button', { name: 'Estimate' }).click()
  await expect(page.getByRole('menu')).toBeVisible()
  await page.keyboard.press('Escape')
  await estimate.hover()
  await expect(grip).toHaveCSS('opacity', '1')
  await grip.click()
  await expect(page.getByRole('menu')).toBeVisible()
  await page.keyboard.press('Escape')

  const priority = grid(page).getByRole('columnheader', { name: 'Priority' })
  await grip.hover()
  const source = (await grip.boundingBox())!
  const target = (await priority.boundingBox())!
  await page.mouse.down()
  // Cross the browser's drag threshold while the pointer is still on the grip.
  await page.mouse.move(source.x + source.width / 2 - 8, source.y + source.height / 2, { steps: 8 })
  const x = target.x + target.width / 4
  const y = target.y + target.height / 2
  await page.mouse.move(x, y, { steps: 12 })
  await page.mouse.move(x, y)
  const indicator = grid(page).locator('[data-column-drop-indicator]')
  await expect(indicator).toBeVisible()
  await expect(page.getByRole('menu')).toBeHidden()

  const saved = page.waitForResponse(
    (response) =>
      response.url().endsWith(`/database-views/${view.id}`) &&
      response.request().method() === 'PATCH',
  )
  await page.mouse.up()
  expect((await saved).ok()).toBe(true)
  await expect(indicator).toBeHidden()
  await expect(headers).toHaveText(['Name', 'Estimate', 'Priority'])
  await page.reload()
  await expect(headers).toHaveText(['Name', 'Estimate', 'Priority'])
  await json(adaContext.request, 'post', `${notesUrl}/restore`)
  await page.reload()
  await expect(headers).toHaveText(['Name', 'Estimate', 'Priority', 'Notes'])
  await page.getByRole('tab', { name: 'Table', exact: true }).click()
  await expect(headers).toHaveText(['Name', 'Priority', 'Notes', 'Estimate'])

  const reader = await signedIn(browser, alan)
  const readerPage = await reader.newPage()
  await readerPage.goto(url)
  const readerHeader = grid(readerPage).getByRole('columnheader', { name: 'Estimate' })
  await readerHeader.hover()
  await expect(readerHeader.locator('[data-column-drag-handle]')).toHaveCount(0)
  await reader.close()
})

test('column menu and toolbar moves preserve the saved position of deleted columns', async () => {
  const database = await json<{ id: string; properties: { id: string; name: string }[] }>(
    adaContext.request,
    'post',
    `/api/v1/projects/${projectId}/databases`,
    {
      title: 'Column menu order',
      properties: ['Alpha', 'Beta', 'Gamma'].map((name) => ({ name, type: 'text' })),
    },
  )
  const ids = ['Alpha', 'Beta', 'Gamma'].map(
    (name) => database.properties.find((prop) => prop.name === name)!.id,
  )
  const view = await json<{ id: string }>(
    adaContext.request,
    'post',
    `/api/v1/databases/${database.id}/views`,
    { name: 'Planning', layout: 'table', config: { visible_properties: ids } },
  )
  const betaUrl = `/api/v1/databases/${database.id}/properties/${ids[1]}`
  const headers = grid(page).locator('[role=columnheader][aria-colindex]')
  const url = `${projectPath}/pages/${database.id}?v=${view.id}`
  await page.goto(url)
  await expect(headers).toHaveText(['Name', 'Alpha', 'Beta', 'Gamma'])
  expect((await adaContext.request.delete(betaUrl)).ok()).toBe(true)
  await page.reload()
  await expect(headers).toHaveText(['Name', 'Alpha', 'Gamma'])
  await headers.last().getByRole('button', { name: 'Gamma' }).click()
  await page.getByRole('menuitem', { name: 'Move left' }).click()
  await expect(headers).toHaveText(['Name', 'Gamma', 'Alpha'])
  await json(adaContext.request, 'post', `${betaUrl}/restore`)
  await page.reload()
  await expect(headers).toHaveText(['Name', 'Gamma', 'Alpha', 'Beta'])

  expect((await adaContext.request.delete(betaUrl)).ok()).toBe(true)
  await page.reload()
  await expect(headers).toHaveText(['Name', 'Gamma', 'Alpha'])
  await page.getByRole('button', { name: 'Properties', exact: true }).click()
  await page
    .getByRole('listitem')
    .filter({ hasText: 'Gamma' })
    .getByRole('button', { name: 'Move down' })
    .click()
  await expect(headers).toHaveText(['Name', 'Alpha', 'Gamma'])
  await json(adaContext.request, 'post', `${betaUrl}/restore`)
  await page.reload()
  await expect(headers).toHaveText(['Name', 'Alpha', 'Beta', 'Gamma'])
})

test('edit cells with the keyboard only', async () => {
  await page.goto(databaseUrl)
  const newRow = grid(page).getByRole('button', { name: 'New', exact: true })
  await newRow.focus()
  await page.keyboard.press('Enter')
  // The title of the new row is open for typing.
  const titleField = grid(page).getByRole('textbox', { name: 'Name' })
  await expect(titleField).toBeFocused()
  await page.keyboard.type('Write the press kit')
  await page.keyboard.press('Tab')

  // Status: Enter opens the picker, typing filters it, Enter picks.
  await page.keyboard.press('Enter')
  await expect(page.getByRole('combobox')).toBeFocused()
  await page.keyboard.type('In prog')
  await page.keyboard.press('Enter')
  await expect(cell(page, 'Write the press kit', 1)).toContainText('In progress')

  // Priority: typing starts the picker, and Enter creates the option on the spot.
  await page.keyboard.press('ArrowRight')
  await page.keyboard.type('H')
  // The rest once the picker has the keyboard: it opens a moment later on a slow runner.
  await expect(page.getByRole('combobox')).toHaveValue('H')
  await page.keyboard.type('igh')
  await page.keyboard.press('Enter')
  await expect(cell(page, 'Write the press kit', 2)).toContainText('High')

  // Due: the date field takes typed dates.
  await page.keyboard.press('ArrowRight')
  await page.keyboard.press('Enter')
  await page.keyboard.type('2026-12-01')
  await page.keyboard.press('Enter')
  await expect(cell(page, 'Write the press kit', 3)).toContainText('Dec 1, 2026')

  // Estimate: typing a digit starts editing.
  await page.keyboard.press('ArrowRight')
  await page.keyboard.type('12.5')
  await page.keyboard.press('Enter')
  await expect(cell(page, 'Write the press kit', 4)).toContainText('12.5')

  // Shipped: Space toggles the checkbox.
  await page.keyboard.press('ArrowUp')
  await page.keyboard.press('ArrowRight')
  await page.keyboard.press(' ')
  await expect(
    cell(page, 'Write the press kit', 5).getByRole('img', { name: 'Checked' }),
  ).toBeVisible()

  // A second row from the keyboard, then Escape leaves its title as it was.
  await page.keyboard.press('ControlOrMeta+Enter')
  await expect(grid(page).getByRole('textbox', { name: 'Name' })).toBeFocused()
  await page.keyboard.type('Brief the support team')
  await page.keyboard.press('Enter')
  await expect(grid(page).locator('[role=row][data-row-id]')).toHaveCount(2)

  // Everything was stored: a reload only once the last changes reached the server.
  await expect
    .poll(async () => {
      const stored = await adaContext.request.post(`/api/v1/databases/${databaseId}/query`, {
        data: {},
      })
      return stored.text()
    })
    .toMatch(/12\.5[\s\S]*Brief the support team|Brief the support team[\s\S]*12\.5/)
  await page.reload()
  await expect(cell(page, 'Write the press kit', 2)).toContainText('High')
  await expect(cell(page, 'Write the press kit', 4)).toContainText('12.5')
  await expect(grid(page)).toContainText('Brief the support team')
})

test('filter, sort and group, then save the view for everyone', async () => {
  const rows = await json<{ id: string }[]>(
    adaContext.request,
    'get',
    `/api/v1/databases/${databaseId}`,
  ).then(async () => {
    const created = []
    for (const [title, status, estimate] of [
      ['Book the venue', 'Done', 3],
      ['Record the demo', 'Not started', 8],
      ['Translate the site', 'In progress', 5],
    ] as const) {
      created.push(
        await json<{ id: string }>(
          adaContext.request,
          'post',
          `/api/v1/databases/${databaseId}/rows`,
          {
            title,
            values: { Status: status, Estimate: estimate },
          },
        ),
      )
    }
    return created
  })
  expect(rows).toHaveLength(3)
  await page.reload()
  await expect(grid(page).locator('[role=row][data-row-id]')).toHaveCount(5)

  // Filter: Status is In progress.
  await page.getByRole('button', { name: 'Filter', exact: true }).click()
  await page.getByRole('button', { name: 'Add a condition' }).click()
  await page
    .getByRole('combobox', { name: 'Property', exact: true })
    .selectOption({ label: 'Status' })
  await page
    .getByRole('combobox', { name: 'Value', exact: true })
    .selectOption({ label: 'In progress' })
  await page.keyboard.press('Escape')
  await expect(grid(page).locator('[role=row][data-row-id]')).toHaveCount(2)
  await expect(page).toHaveURL(/[?&]a=/)

  // Sort by Estimate, largest first.
  await page.getByRole('button', { name: 'Sort', exact: true }).click()
  await page.getByRole('button', { name: 'Add a sort' }).click()
  await page
    .getByRole('combobox', { name: 'Property', exact: true })
    .selectOption({ label: 'Estimate' })
  await page.getByRole('combobox', { name: 'Direction' }).selectOption({ label: 'Descending' })
  await page.keyboard.press('Escape')
  await expect(grid(page).locator('[role=row][data-row-id]').first()).toContainText(
    'Write the press kit',
  )

  // Group by Priority.
  await page.getByRole('button', { name: 'Group', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Priority' }).click()
  await expect(grid(page).getByRole('button', { name: /^No Priority/ })).toBeVisible()

  // Saved for everyone: the link goes back to plain, and a reload keeps it.
  await expect(page.getByText('Only you see these changes, until they are saved')).toBeVisible()
  await page.getByRole('button', { name: 'Save for everyone' }).click()
  await expect(page).not.toHaveURL(/[?&]a=/)
  await page.goto(databaseUrl)
  await expect(page.getByRole('button', { name: 'Group: Priority' })).toBeVisible()
  await expect(grid(page).locator('[role=row][data-row-id]')).toHaveCount(2)

  // Back to all the rows, saved again.
  await page.getByRole('button', { name: 'Filter 1' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Remove all filters' }).click()
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: 'Group: Priority' }).click()
  await page.getByRole('menuitem', { name: "Don't group" }).click()
  const stored = page.waitForResponse(
    (response) =>
      response.url().includes('/database-views/') && response.request().method() === 'PATCH',
  )
  await page.getByRole('button', { name: 'Save for everyone' }).click()
  expect((await stored).ok()).toBe(true)
  await expect(grid(page).locator('[role=row][data-row-id]')).toHaveCount(5)
  // Everyone sees it ungrouped, without the filter.
  await page.goto(databaseUrl)
  await expect(page.getByRole('button', { name: 'Group', exact: true })).toBeVisible()
  await expect(grid(page).locator('[role=row][data-row-id]')).toHaveCount(5)
})

test('move cards between board columns with the mouse and with the keyboard', async () => {
  await page.getByRole('button', { name: 'Add a view' }).click()
  await page.getByRole('button', { name: 'Board', exact: true }).click()
  await expect(page.getByRole('tab', { name: 'Board' })).toHaveAttribute('aria-selected', 'true')
  const column = (name: string) =>
    page.locator('[data-board-column]').filter({ has: page.getByText(name, { exact: true }) })
  const card = (title: string) => page.locator(`[data-card-id]`).filter({ hasText: title })
  await expect(column('Not started').locator('[data-card-id]')).toContainText(['Record the demo'])

  const savedDrop = () =>
    page.waitForResponse(
      (response) =>
        response.url().endsWith('/rows/spreadsheet') && response.request().method() === 'POST',
    )
  async function expectSaved(save: ReturnType<typeof savedDrop>, card: Locator) {
    const response = await save
    expect(response.ok(), await response.text()).toBe(true)
    expect(await response.json()).toMatchObject({
      updated: [{ row: { id: await card.getAttribute('data-card-id') } }],
      skipped: [],
    })
  }

  // Drag "Record the demo" onto Done.
  const from = await card('Record the demo').boundingBox()
  const to = await column('Done').boundingBox()
  await page.mouse.move(from!.x + 30, from!.y + 15)
  await page.mouse.down()
  await page.mouse.move(from!.x + 50, from!.y + 30, { steps: 3 })
  await page.mouse.move(to!.x + 80, to!.y + to!.height - 20, { steps: 10 })
  const recordSaved = savedDrop()
  await page.mouse.up()
  await expectSaved(recordSaved, card('Record the demo'))
  await expect(
    column('Done').locator('[data-card-id]').filter({ hasText: 'Record the demo' }),
  ).toHaveCount(1)

  // Space lifts a card, arrows carry it, Space drops it.
  await card('Book the venue').focus()
  await page.keyboard.press(' ')
  await expect(page.locator('[data-database-announcer]')).toContainText('Picked up')
  await page.keyboard.press('ArrowLeft')
  const venueSaved = savedDrop()
  await page.keyboard.press(' ')
  await expect(page.locator('[data-database-announcer]')).toContainText('moved to In progress')
  await expectSaved(venueSaved, card('Book the venue'))
  await expect(
    column('In progress').locator('[data-card-id]').filter({ hasText: 'Book the venue' }),
  ).toHaveCount(1)

  // Both moves were stored.
  await page.reload()
  await expect(
    column('Done').locator('[data-card-id]').filter({ hasText: 'Record the demo' }),
  ).toHaveCount(1)
  await expect(
    column('In progress').locator('[data-card-id]').filter({ hasText: 'Book the venue' }),
  ).toHaveCount(1)
  await page.getByRole('tab', { name: 'Table' }).click()
})

test('open a row in the center, write in it, and see the change in the table', async () => {
  const row = grid(page).locator('[role=row]').filter({ hasText: 'Translate the site' })
  await row.hover()
  await row.getByRole('button', { name: 'Open' }).click()
  const peek = page.getByRole('dialog', { name: 'Open row' })
  await expect(peek).toBeVisible()
  await expect(peek.getByRole('heading', { name: 'Translate the site' })).toBeVisible()

  // The level of the row is in view, and its properties sit above the text.
  await expect(peek.getByRole('button', { name: /Confidentiality level: Internal/ })).toBeVisible()
  await expect(peek.getByRole('region', { name: 'Properties' })).toContainText('In progress')

  const title = peek.getByRole('textbox', { name: 'Title' })
  await title.fill('Translate the site into Italian')
  await title.press('Enter')
  await expect(peek.locator('.bn-editor')).toBeFocused()
  await page.keyboard.type('Start with the pricing page.')
  await expect(peek.getByRole('status').filter({ hasText: /^Saved$/ })).toBeVisible({
    timeout: 15_000,
  })
  await peek.getByRole('button', { name: 'Close' }).click()
  await expect(peek).toBeHidden()
  await expect(grid(page)).toContainText('Translate the site into Italian')

  // Opened as a page, it has the same properties and text.
  const rowId = await grid(page)
    .locator('[role=row]')
    .filter({ hasText: 'Translate the site into Italian' })
    .getAttribute('data-row-id')
  await page.goto(`${projectPath}/pages/${rowId}`)
  await expect(page.getByRole('region', { name: 'Properties' })).toContainText('In progress')
  await expect(page.locator('.bn-editor')).toContainText('Start with the pricing page.')
  await page.goto(databaseUrl)
})

test('a viewer reads the database with no editing affordances', async ({ browser }) => {
  const context = await signedIn(browser, alan)
  const reader = await context.newPage()
  await reader.goto(databaseUrl)
  await expect(grid(reader)).toContainText('Write the press kit')
  await expect(reader.getByRole('button', { name: 'New', exact: true })).toHaveCount(0)
  await expect(reader.getByRole('button', { name: 'Add a property' })).toHaveCount(0)
  await expect(reader.getByRole('button', { name: 'Add a view' })).toHaveCount(0)
  await expect(reader.getByRole('textbox', { name: 'Database title' })).toHaveCount(0)
  await expect(reader.getByRole('heading', { name: 'Launch plan' })).toBeVisible()

  // Typing and double clicks change nothing.
  await cell(reader, 'Write the press kit', 0).dblclick()
  await expect(grid(reader).getByRole('textbox')).toHaveCount(0)
  await reader.keyboard.type('x')
  await reader.keyboard.press('Delete')
  await expect(cell(reader, 'Write the press kit', 0)).toContainText('Write the press kit')
  // The checkbox does not toggle, and the column menu offers no renaming.
  await cell(reader, 'Write the press kit', 5).click()
  await expect(
    cell(reader, 'Write the press kit', 5).getByRole('img', { name: 'Checked' }),
  ).toBeVisible()
  await reader.getByRole('columnheader', { name: 'Status' }).getByRole('button').click()
  await expect(reader.getByRole('menu').getByRole('textbox')).toHaveCount(0)
  await expect(reader.getByRole('menuitem', { name: 'Delete property' })).toHaveCount(0)
  await context.close()
})

test('a row above the reader’s clearance is absent from the table, the counts and a relation', async ({
  browser,
}) => {
  // A second database with a confidential row and an internal one, related from the plan.
  const specs = await json<{ id: string }>(
    adaContext.request,
    'post',
    `/api/v1/projects/${projectId}/databases`,
    {
      title: 'Specs',
    },
  )
  const secret = await json<{ id: string }>(
    adaContext.request,
    'post',
    `/api/v1/databases/${specs.id}/rows`,
    {
      title: 'Acquisition plan',
      level_rank: CONFIDENTIAL,
    },
  )
  const open = await json<{ id: string }>(
    adaContext.request,
    'post',
    `/api/v1/databases/${specs.id}/rows`,
    {
      title: 'Pricing spec',
    },
  )
  const relation = await json<{ id: string }>(
    adaContext.request,
    'post',
    `/api/v1/databases/${databaseId}/properties`,
    {
      name: 'Specs',
      type: 'relation',
      config: { database_id: specs.id },
    },
  )
  const rows = await json<{ rows: { id: string; title: string; version: number }[] }>(
    adaContext.request,
    'post',
    `/api/v1/databases/${databaseId}/query`,
    { limit: 50 },
  )
  const kit = rows.rows.find((row) => row.title === 'Write the press kit')!
  await json(adaContext.request, 'patch', `/api/v1/database-rows/${kit.id}`, {
    base_version: kit.version,
    values: { [relation.id]: [secret.id, open.id] },
  })
  await json(adaContext.request, 'post', `/api/v1/databases/${databaseId}/rows`, {
    title: 'Board meeting notes',
    level_rank: CONFIDENTIAL,
    values: { Status: 'Not started' },
  })

  // The owner sees everything.
  await page.reload()
  await expect(grid(page).locator('[role=row][data-row-id]')).toHaveCount(6)
  await expect(cell(page, 'Write the press kit', 6)).toContainText('Acquisition plan')

  const context = await signedIn(browser, alan)
  const reader = await context.newPage()
  await reader.goto(databaseUrl)
  await expect(grid(reader)).toContainText('Write the press kit')
  await expect(grid(reader).locator('[role=row][data-row-id]')).toHaveCount(5)
  await expect(grid(reader)).toHaveAttribute('aria-rowcount', '6')
  await expect(grid(reader)).not.toContainText('Board meeting notes')
  const related = cell(reader, 'Write the press kit', 6)
  await expect(related).toContainText('Pricing spec')
  await expect(related).not.toContainText('Acquisition plan')
  await expect(related.getByRole('button')).toHaveCount(1)

  // The board counts only what the reader may open.
  await reader.getByRole('tab', { name: 'Board' }).click()
  const notStarted = reader
    .locator('[data-board-column]')
    .filter({ has: reader.getByText('Not started', { exact: true }) })
  await expect(notStarted.locator('[data-card-id]')).toHaveCount(1)
  await expect(reader.getByRole('region', { name: 'Not started, 1 card' })).toHaveCount(1)
  await context.close()
})

test('a type change that would reveal confidential values asks for the options instead', async () => {
  const codename = await json<{ id: string }>(
    adaContext.request,
    'post',
    `/api/v1/databases/${databaseId}/properties`,
    {
      name: 'Codename',
      type: 'text',
    },
  )
  const listed = await json<{ rows: { id: string; title: string; version: number }[] }>(
    adaContext.request,
    'post',
    `/api/v1/databases/${databaseId}/query`,
    { limit: 50 },
  )
  for (const [title, value] of [
    ['Board meeting notes', 'Falcon'],
    ['Write the press kit', 'Eagle'],
  ]) {
    const target = listed.rows.find((item) => item.title === title)!
    await json(adaContext.request, 'patch', `/api/v1/database-rows/${target.id}`, {
      base_version: target.version,
      values: { [codename.id]: value },
    })
  }
  await page.goto(databaseUrl)
  await page.getByRole('columnheader', { name: 'Codename' }).getByRole('button').click()
  await page.getByRole('menuitem', { name: /^Change type/ }).press('ArrowRight')
  await page.getByRole('menuitem', { name: 'Select', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: 'Change the type of “Codename”' })
  await expect(
    dialog.getByText(
      'Some rows at a higher level have values that would become options. Add the options yourself to continue.',
    ),
  ).toBeVisible()
  await expect(dialog.getByRole('button', { name: 'Change type' })).toBeDisabled()

  // Naming the options in the dialog is the way through.
  for (const name of ['Falcon', 'Eagle']) {
    await dialog.getByRole('button', { name: 'Add an option' }).click()
    await dialog.getByRole('textbox', { name: 'Option name' }).last().fill(name)
  }
  await expect(dialog.getByText('2 values carry over.')).toBeVisible()
  await dialog.getByRole('button', { name: 'Change type' }).click()
  await expect(dialog).toBeHidden()
  await expect(cell(page, 'Write the press kit', 7)).toContainText('Eagle')
  await expect(cell(page, 'Board meeting notes', 7)).toContainText('Falcon')
})

test('maps a select value to two people, previews the result, and undoes it', async () => {
  const database = await json<{ id: string }>(
    adaContext.request,
    'post',
    `/api/v1/projects/${projectId}/databases`,
    { title: 'Release coverage' },
  )
  const assignees = await json<{ id: string }>(
    adaContext.request,
    'post',
    `/api/v1/databases/${database.id}/properties`,
    { name: 'Assignees', type: 'select', config: { options: [{ name: 'Pair' }] } },
  )
  await json(adaContext.request, 'post', `/api/v1/databases/${database.id}/rows`, {
    title: 'Ship the build',
    values: { [assignees.id]: 'Pair' },
  })
  await page.goto(`${projectPath}/pages/${database.id}`)
  await page.getByRole('columnheader', { name: 'Assignees' }).getByRole('button').click()
  await page.getByRole('menuitem', { name: /^Change type/ }).press('ArrowRight')
  await page.getByRole('menuitem', { name: 'Person', exact: true }).click()

  const dialog = page.getByRole('dialog', { name: 'Change the type of “Assignees”' })
  await expect(dialog.getByText("1 value can't be read")).toBeVisible()
  const picker = dialog.getByRole('button', { name: /^Map Pair to/ })
  await picker.click()
  const menu = page.getByRole('menu')
  await menu.getByRole('menuitemcheckbox', { name: /Ada Lovelace/ }).click()
  await menu.getByRole('menuitemcheckbox', { name: /Margaret Hamilton/ }).click()
  await expect(menu.getByRole('menuitemcheckbox', { name: /Ada Lovelace/ })).toBeChecked()
  await menu.press('Escape')
  await expect(dialog.getByText('1 row uses the mapping.')).toBeVisible()
  await expect(dialog.getByText('0 rows become empty.')).toBeVisible()
  await expect(cell(page, 'Ship the build', 1)).toContainText('Pair')
  await dialog.getByRole('button', { name: 'Change type' }).click()
  await expect(dialog).toBeHidden()
  await expect(cell(page, 'Ship the build', 1)).toContainText('Ada Lovelace')
  await expect(cell(page, 'Ship the build', 1)).toContainText('Margaret Hamilton')

  await page.getByRole('button', { name: 'Undo', exact: true }).click()
  await expect(cell(page, 'Ship the build', 1)).toContainText('Pair')
})

test('move rows to the trash together, then undo', async () => {
  await page.goto(databaseUrl)
  const rows = grid(page).locator('[role=row][data-row-id]')
  await expect(rows).toHaveCount(6)
  for (const title of ['Book the venue', 'Record the demo']) {
    const row = rows.filter({ hasText: title })
    await row.hover()
    await row.getByRole('checkbox').click()
  }
  const bar = page.getByRole('toolbar', { name: '2 rows selected' })
  await bar.getByRole('button', { name: 'Move to trash' }).click()
  await expect(rows).toHaveCount(4)
  await page.getByRole('button', { name: 'Undo' }).click()
  await expect(page.getByText('2 rows restored').first()).toBeVisible()
  await expect(rows).toHaveCount(6)
  await page.reload()
  await expect(rows).toHaveCount(6)
})

test('redo takes a cell edit back again, and a new edit clears it', async () => {
  await page.goto(databaseUrl)
  const estimate = cell(page, 'Book the venue', 4)
  await expect(estimate).toBeVisible()
  await estimate.click()
  await page.keyboard.type('77')
  await page.keyboard.press('Enter')
  await expect(estimate).toContainText('77')

  await page.keyboard.press('ControlOrMeta+z')
  await expect(estimate).not.toContainText('77')
  await page.keyboard.press('ControlOrMeta+Shift+z')
  await expect(estimate).toContainText('77')

  // A new edit after an undo leaves nothing to redo.
  await page.keyboard.press('ControlOrMeta+z')
  await expect(estimate).not.toContainText('77')
  await estimate.click()
  await page.keyboard.type('88')
  await page.keyboard.press('Enter')
  await expect(estimate).toContainText('88')
  await page.keyboard.press('ControlOrMeta+Shift+z')
  await expect(estimate).toContainText('88')
  await page.reload()
  await expect(cell(page, 'Book the venue', 4)).toContainText('88')
})

test('Cmd/Ctrl+Z restores trashed rows and a deleted property while their toast is up', async () => {
  await page.goto(databaseUrl)
  const rows = grid(page).locator('[role=row][data-row-id]')
  await expect(rows).toHaveCount(6)
  for (const title of ['Book the venue', 'Record the demo']) {
    const row = rows.filter({ hasText: title })
    await row.hover()
    await row.getByRole('checkbox').click()
  }
  await page
    .getByRole('toolbar', { name: '2 rows selected' })
    .getByRole('button', { name: 'Move to trash' })
    .click()
  await expect(rows).toHaveCount(4)
  await expect(page.getByRole('button', { name: 'Undo' })).toBeVisible()
  await grid(page).focus()
  await page.keyboard.press('ControlOrMeta+z')
  await expect(rows).toHaveCount(6)
  await expect(page.getByText('2 rows restored').first()).toBeVisible()
  await expect(page.getByRole('button', { name: 'Undo' })).toHaveCount(0)

  await addProperty('Scratch', 'Text')
  await page.getByRole('columnheader', { name: 'Scratch' }).getByRole('button').click()
  await page.getByRole('menuitem', { name: 'Delete property' }).click()
  await expect(page.getByRole('columnheader', { name: 'Scratch' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Undo' })).toBeVisible()
  await grid(page).focus()
  await page.keyboard.press('ControlOrMeta+z')
  await expect(page.getByRole('columnheader', { name: 'Scratch' })).toBeVisible()
})

test('a calculation under a column is saved with the view, and a reader cannot change it', async ({
  browser,
}) => {
  await page.goto(databaseUrl)
  const row = page.getByRole('row', { name: 'Calculations' })
  await row.getByRole('button', { name: 'Calculate Estimate' }).click()
  await page.getByRole('menuitemradio', { name: 'Sum' }).click()
  await expect(row).toContainText('Sum')
  await expect(row).toContainText(/\d/)

  await page.reload()
  await expect(page.getByRole('row', { name: 'Calculations' })).toContainText('Sum')

  const reader = await signedIn(browser, alan)
  const readerPage = await reader.newPage()
  await readerPage.goto(databaseUrl)
  const readerRow = readerPage.getByRole('row', { name: 'Calculations' })
  await expect(readerRow).toContainText('Sum')
  await expect(readerRow.getByRole('button')).toHaveCount(0)
  await reader.close()
})

test('a filter that is only being tried replaces the view filter and drops with Reset', async () => {
  // Request bodies cannot be read from the outside: note what the page asks for the rows.
  await page.addInitScript(() => {
    const asked: string[] = []
    ;(window as unknown as { __queries: string[] }).__queries = asked
    const original = window.fetch.bind(window)
    window.fetch = async (input, init) => {
      if (input instanceof Request && input.url.includes('/query')) {
        asked.push(await input.clone().text())
      }
      return original(input, init)
    }
  })
  await page.goto(databaseUrl)
  const rows = grid(page).locator('[role=row][data-row-id]')
  await expect(rows.first()).toBeVisible()
  const before = await rows.count()
  await page.getByRole('button', { name: 'Filter', exact: true }).click()
  await page.getByRole('button', { name: 'Add a condition' }).click()
  await page
    .getByRole('combobox', { name: 'Property', exact: true })
    .selectOption({ label: 'Status' })
  await page
    .getByRole('combobox', { name: 'Value', exact: true })
    .selectOption({ label: 'In progress' })
  await page.keyboard.press('Escape')
  await expect.poll(() => rows.count()).toBeLessThan(before)
  // The rows are asked of the server for the view, its own filter replaced by this one.
  const last = await page.evaluate(
    () => (window as unknown as { __queries: string[] }).__queries.at(-1) ?? '',
  )
  expect(last).toContain('"filter_mode":"replace"')

  await page.getByRole('button', { name: 'Reset' }).click()
  await expect(rows).toHaveCount(before)
  await page.reload()
  await expect(rows).toHaveCount(before)
  await expect(page.getByRole('button', { name: 'Filter', exact: true })).toBeVisible()
})

test('rows in the trash come back together from the trash of the project', async () => {
  await page.goto(databaseUrl)
  const rows = grid(page).locator('[role=row][data-row-id]')
  await expect(rows.first()).toBeVisible()
  const before = await rows.count()
  for (const title of ['Book the venue', 'Record the demo']) {
    const row = rows.filter({ hasText: title })
    await row.hover()
    await row.getByRole('checkbox').click()
  }
  await page
    .getByRole('toolbar', { name: '2 rows selected' })
    .getByRole('button', { name: 'Move to trash' })
    .click()
  await expect(rows).toHaveCount(before - 2)

  await page.goto(`${projectPath}/trash`)
  await page.getByRole('checkbox', { name: 'Select Book the venue' }).check()
  await page.getByRole('checkbox', { name: 'Select Record the demo' }).check()
  await page
    .getByRole('toolbar', { name: '2 rows selected' })
    .getByRole('button', { name: 'Restore' })
    .click()
  await expect(page.getByText('2 rows restored').first()).toBeVisible()

  await page.goto(databaseUrl)
  await expect(rows).toHaveCount(before)
})

test('import rows from a CSV file and export them again', async () => {
  const contacts = await json<{ id: string }>(
    adaContext.request,
    'post',
    `/api/v1/projects/${projectId}/databases`,
    {
      title: 'Press contacts',
    },
  )
  await page.goto(`${projectPath}/pages/${contacts.id}`)
  await page.getByRole('button', { name: 'Database actions' }).click()
  await page.getByRole('menuitem', { name: 'Import CSV' }).click()
  const csv =
    'Name,Email,Outlet\nGiulia Neri,giulia@example.com,Il Giornale Tech\nTom Baker,tom@example.com,"Wired, UK"\nSara Conti,sara@example.com,Radio Uno\n'
  await page
    .getByLabel('Choose a CSV file')
    .setInputFiles({ name: 'contacts.csv', mimeType: 'text/csv', buffer: Buffer.from(csv) })
  const dialog = page.getByRole('dialog', { name: 'Import rows from a CSV file' })
  await expect(dialog.getByText('3 rows to import')).toBeVisible()
  await dialog.getByRole('button', { name: 'Import 3 rows' }).click()
  await expect(dialog).toBeHidden()
  await expect(grid(page).locator('[role=row][data-row-id]')).toHaveCount(3)
  await expect(page.getByRole('columnheader', { name: 'Outlet' })).toBeVisible()

  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Database actions' }).click()
  await page.getByRole('menuitem', { name: 'Export CSV' }).click()
  const file = await download
  const text = await (
    await file.createReadStream()
  )
    .toArray()
    .then((chunks) => Buffer.concat(chunks).toString('utf8'))
  for (const value of [
    'Giulia Neri',
    'giulia@example.com',
    '"Wired, UK"',
    'Sara Conti',
    'Radio Uno',
  ]) {
    expect(text).toContain(value)
  }
})

test('several thousand rows scroll without the page growing', async () => {
  test.setTimeout(560_000)
  const big = await json<{ id: string; views: { id: string }[] }>(
    adaContext.request,
    'post',
    `/api/v1/projects/${projectId}/databases`,
    {
      title: 'Event log',
      properties: [
        {
          name: 'Kind',
          type: 'select',
          config: { options: [{ name: 'Info' }, { name: 'Warning' }] },
        },
        { name: 'Count', type: 'number' },
      ],
    },
  )
  // Without a row limit the table loads its rows as they come into view.
  await json(adaContext.request, 'patch', `/api/v1/database-views/${big.views[0]!.id}`, {
    config: { row_limit: null },
  })
  const count = 2500
  const lines = ['Name,Kind,Count']
  for (let index = 1; index <= count; index += 1)
    lines.push(`Event ${index},${index % 7 ? 'Info' : 'Warning'},${index}`)
  const imported = await adaContext.request.post(`/api/v1/databases/${big.id}/import`, {
    data: { csv: lines.join('\n'), mapping: {}, create_missing: false, dry_run: false },
    timeout: 280_000,
  })
  expect(imported.ok()).toBe(true)

  await page.goto(`${projectPath}/pages/${big.id}`)
  await expect(grid(page)).toHaveAttribute('aria-rowcount', String(count + 1))
  const rendered = grid(page).locator('[role=row][aria-rowindex]')
  await expect(rendered.first()).toBeVisible()
  const initial = await rendered.count()
  expect(initial).toBeLessThan(80)

  // Scroll through the whole table: rows come in as needed, the DOM stays small.
  const scroller = page.locator('[data-database-scroller]')
  const headerTop = () =>
    rendered.first().evaluate((element) => element.getBoundingClientRect().top)
  await scroller.evaluate((element) => element.scrollTo(0, element.clientHeight))
  await expect.poll(headerTop).toBeCloseTo((await scroller.boundingBox())!.y, 0)
  await scroller.evaluate((element) => element.scrollTo(0, 0))
  for (let step = 0; step < 12; step += 1) {
    await scroller.evaluate((element) => element.scrollBy(0, element.scrollHeight / 10))
    await page.waitForTimeout(150)
    expect(await rendered.count()).toBeLessThan(80)
  }
  // The end of the table: the short list of sub-pages comes after it.
  await grid(page).evaluate((element) => element.scrollIntoView({ block: 'end' }))
  await expect(
    grid(page)
      .locator('[role=row][data-row-id]')
      .filter({ hasText: `Event ${count}` }),
  ).toBeVisible({
    timeout: 60_000,
  })
  expect(await rendered.count()).toBeLessThan(80)

  // Thousands of rows leave the worker indexing them: let it finish, so that what runs after
  // this file (reading uploaded files) does not queue behind them.
  await expect
    .poll(
      async () => {
        const status = (await (await adaContext.request.get('/api/v1/instance/status')).json()) as {
          queue: { waiting: number; running: number }[]
        }
        return status.queue.reduce((sum, item) => sum + item.waiting + item.running, 0)
      },
      { timeout: 240_000, intervals: [2_000] },
    )
    .toBe(0)
})

test('changing column wrap keeps the top visible row and its offset deep in the table', async () => {
  // Importing 900 rows, loading them all and scrolling deep takes most of the default time
  // on a CI runner.
  test.slow()
  const database = await json<{ id: string; views: { id: string }[] }>(
    adaContext.request,
    'post',
    `/api/v1/projects/${projectId}/databases`,
    { title: 'Scroll anchor', properties: [{ name: 'Empty', type: 'text' }] },
  )
  const viewId = database.views[0]!.id
  // Nothing under the table to scroll past while its rows load.
  await json(adaContext.request, 'patch', `/api/v1/pages/${database.id}`, { show_subpages: false })
  await json(adaContext.request, 'patch', `/api/v1/database-views/${viewId}`, {
    config: {
      property_widths: { title: 150 },
      property_wrap_limits: { title: 3 },
      row_limit: null,
    },
  })
  await json(adaContext.request, 'post', `/api/v1/databases/${database.id}/import`, {
    csv: [
      'Name',
      ...Array.from(
        { length: 900 },
        (_, index) => `Task ${index + 1} with a long title spanning three lines in the table`,
      ),
    ].join('\n'),
    dry_run: false,
  })

  await page.goto(`${projectPath}/pages/${database.id}`)
  const table = grid(page)
  const scroller = page.locator('[data-database-scroller]')
  const rows = table.locator('[data-row-id]')
  await expect(rows.first()).toBeVisible()
  // Scroll in overlapping steps so earlier rows are mounted and measured.
  await expect
    .poll(
      () =>
        scroller.evaluate(async (element) => {
          for (let step = 0; step < 120; step++) {
            const header = element.querySelector('[data-database-grid] [aria-rowindex="1"]')!
            const viewportTop = header.getBoundingClientRect().bottom
            const visible = Array.from(
              element.querySelectorAll<HTMLElement>('[data-row-id]'),
            ).filter((row) => row.getBoundingClientRect().bottom > viewportTop)
            const first = visible[0]
            if (first && Number(first.getAttribute('aria-rowindex')) >= 550) return true
            if (
              first &&
              visible.at(-1)!.getBoundingClientRect().bottom >=
                element.getBoundingClientRect().bottom
            ) {
              element.scrollTop += element.clientHeight / 2
            }
            await new Promise(requestAnimationFrame)
            await new Promise(requestAnimationFrame)
          }
          return false
        }),
      { timeout: 30_000 },
    )
    .toBe(true)

  const topRow = () =>
    table.evaluate((element) => {
      const viewportTop = element
        .querySelector('[aria-rowindex="1"]')!
        .getBoundingClientRect().bottom
      const first = Array.from(element.querySelectorAll<HTMLElement>('[data-row-id]')).find(
        (row) => row.getBoundingClientRect().bottom > viewportTop,
      )
      return first
        ? { id: first.dataset.rowId, offset: first.getBoundingClientRect().top - viewportTop }
        : null
    })
  // Leave the first row partially clipped to test the pixel offset. On a slow runner the
  // table can still settle after the scroll: place it again until it stays.
  await expect(async () => {
    const { offset } = (await topRow())!
    await scroller.evaluate((element, by) => element.scrollBy(0, by), offset + 12)
    await page.waitForTimeout(500)
    expect((await topRow())?.offset).toBeCloseTo(-12, 0)
  }).toPass({ timeout: 20_000 })
  const anchor = (await topRow())!
  await table.getByRole('columnheader').getByRole('button', { name: 'Empty', exact: true }).click()
  const limit = page.getByRole('menuitemradio', { name: '2', exact: true })
  await limit.click()
  await expect(limit).toHaveAttribute('aria-checked', 'true')
  await page.keyboard.press('Escape')
  await expect.poll(async () => (await topRow())?.id).toBe(anchor.id)
  await expect.poll(async () => (await topRow())?.offset).toBeCloseTo(anchor.offset, 0)
})

test('wrap columns independently and keep variable-height rows aligned while scrolling', async () => {
  const database = await json<{ id: string; properties: { id: string; name: string }[] }>(
    adaContext.request,
    'post',
    `/api/v1/projects/${projectId}/databases`,
    {
      title: 'Column wrapping',
      properties: [
        { name: 'Notes', type: 'text' },
        {
          name: 'Labels',
          type: 'multi_select',
          config: {
            options: ['First long tag', 'Second long tag', 'Third long tag'].map((name) => ({
              name,
            })),
          },
        },
      ],
    },
  )
  const view = await json<{ id: string }>(
    adaContext.request,
    'post',
    `/api/v1/databases/${database.id}/views`,
    {
      name: 'Planning',
      layout: 'table',
      config: {
        row_limit: null,
        property_widths: {
          title: 150,
          [database.properties.find((prop) => prop.name === 'Labels')!.id]: 120,
        },
      },
    },
  )
  const long = 'A long task with context for the team to review before the next planning session'
  const title = `Task 1 ${long}`
  const notes = `${long} ${long}`
  const labels = 'First long tag, Second long tag, Third long tag'
  await json(adaContext.request, 'post', `/api/v1/databases/${database.id}/import`, {
    csv: [
      'Name,Notes,Labels',
      ...Array.from(
        { length: 90 },
        (_, i) => `Task ${i + 1}${i % 2 ? '' : ` ${long}`},${notes},"${labels}"`,
      ),
    ].join('\n'),
    mapping: {},
    create_missing: false,
    dry_run: false,
  })

  await page.goto(`${projectPath}/pages/${database.id}?v=${view.id}`)
  const titleText = cell(page, title, 0).getByTitle(title, { exact: true })
  const notesText = cell(page, title, 1).getByTitle(notes, { exact: true })
  const rows = grid(page).locator('[data-row-id]')
  const rowHeights = () =>
    rows.evaluateAll((elements) =>
      elements.slice(0, 2).map((row) => row.getBoundingClientRect().height),
    )
  async function saveSetting(action: () => Promise<void>) {
    const stored = page.waitForResponse(
      (response) =>
        response.url().endsWith(`/database-views/${view.id}`) &&
        response.request().method() === 'PATCH',
    )
    await action()
    expect((await stored).ok()).toBe(true)
  }
  async function chooseLimit(name: string, column = 'Name') {
    await grid(page)
      .getByRole('columnheader')
      .getByRole('button', { name: column, exact: true })
      .click()
    const choice = page.getByRole('menuitemradio', { name, exact: true })
    await saveSetting(() => choice.click())
    await expect(choice).toHaveAttribute('aria-checked', 'true')
    await page.keyboard.press('Escape')
    await expect(page.locator('[role="menuitemradio"]')).toHaveCount(0)
  }

  await expect(titleText).toHaveCSS('white-space', 'nowrap')
  await chooseLimit('2')
  await expect(titleText).toHaveCSS('-webkit-line-clamp', '2')
  await expect(notesText).toHaveCSS('white-space', 'nowrap')
  const [two, short] = await rowHeights()
  expect(two!).toBeGreaterThan(short!)
  await chooseLimit('3')
  await expect(titleText).toHaveCSS('-webkit-line-clamp', '3')
  await expect.poll(async () => (await rowHeights())[0]!).toBeGreaterThan(two!)
  await expect
    .poll(() =>
      rows.evaluateAll(([first, second]) =>
        Math.abs(first!.getBoundingClientRect().bottom - second!.getBoundingClientRect().top),
      ),
    )
    .toBeLessThan(1)
  await titleText.click()
  await expect(grid(page).getByRole('textbox', { name: 'Name' })).toHaveValue(title)
  await page.keyboard.press('Escape')

  const scroller = page.locator('[data-database-scroller]')
  // The page can have sub-pages below the table. Align the table's own bottom.
  await expect(async () => {
    await grid(page).evaluate((element) => element.scrollIntoView({ block: 'end' }))
    await expect(rows.filter({ hasText: 'Task 90' })).toBeInViewport({ timeout: 500 })
  }).toPass({ timeout: 10_000 })
  expect(await rows.count()).toBeLessThan(60)
  await scroller.evaluate((element) => element.scrollTo(0, 0))
  await expect(titleText).toBeInViewport()

  await chooseLimit('All')
  await expect(titleText).toHaveCSS('-webkit-line-clamp', 'none')
  await chooseLimit('1')
  const chips = cell(page, title, 2).getByTitle(labels, { exact: true })
  const chipHeight = () => chips.evaluate((element) => element.getBoundingClientRect().height)
  const oneLine = await chipHeight()
  await chooseLimit('2', 'Labels')
  await expect.poll(chipHeight).toBeGreaterThan(oneLine)
  const twoLines = await chipHeight()
  await chooseLimit('All', 'Labels')
  await expect.poll(chipHeight).toBeGreaterThan(twoLines)
  await page.getByRole('button', { name: 'View settings' }).click()
  await saveSetting(() =>
    page.getByRole('switch', { name: 'Wrap cell text in all columns' }).click(),
  )
  await page.reload()
  await expect(titleText).toHaveCSS('white-space', 'nowrap')
  await expect(notesText).toHaveCSS('white-space', 'pre-wrap')
  await expect(titleText).toHaveCSS('text-overflow', 'ellipsis')
  await page.getByRole('tab', { name: 'Table', exact: true }).click()
  await expect(notesText).toHaveCSS('white-space', 'nowrap')
})

test('create a database from a preset with example rows', async () => {
  await page.goto(projectPath)
  await page.getByRole('button', { name: 'New', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Database', exact: true }).click()
  const gallery = page.getByRole('dialog', { name: 'New database' })
  await expect(gallery.getByRole('heading', { name: 'Issue tracker' })).toBeVisible()
  await gallery.getByRole('checkbox', { name: 'Add example rows' }).check()
  await gallery.getByRole('button', { name: 'Create “Issue tracker”' }).click()
  await expect(page.getByRole('textbox', { name: 'Database title' })).toHaveValue('Issue tracker')
  await expect(
    grid(page).getByRole('gridcell', { name: 'Invoice PDF omits the discount', exact: true }),
  ).toBeVisible()
})
