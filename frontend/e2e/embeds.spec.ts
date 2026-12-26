import { expect, test } from '@playwright/test'
import type { BrowserContext, Locator, Page } from '@playwright/test'
import { addMember, createWorkspace, signedIn, signInAdmin, watchConsole } from './support'

// Whiteboards nested under pages, and pages that show a whiteboard or a database.
test.describe.configure({ mode: 'serial' })

const INTERNAL = 10
const CONFIDENTIAL = 30
const dorothy = {
  name: 'Dorothy Vaughan',
  email: 'dorothy.embeds@example.com',
  password: 'fortran-team',
}

let adaContext: BrowserContext
let page: Page
let problems: string[]
let projectPath: string
let plansId: string
let archiveId: string
let boardId: string

const sidebar = (target: Page) => target.getByRole('complementary', { name: 'Workspace' })
const editor = (target: Page) => target.locator('.bn-editor')

async function caretAtEnd(block: Locator) {
  // The editor opens read-only until its live session can write.
  await expect(block.locator('xpath=ancestor::*[@contenteditable][1]')).toHaveAttribute(
    'contenteditable',
    'true',
  )
  await block.click()
  await block.evaluate((element) => {
    const range = document.createRange()
    range.selectNodeContents(element)
    range.collapse(false)
    const selection = window.getSelection()!
    selection.removeAllRanges()
    selection.addRange(range)
  })
}

/** Opens the slash menu on a new line at the end of the page and picks an entry. */
async function slash(target: Page, query: string, option: string | RegExp) {
  await caretAtEnd(editor(target).locator('.bn-inline-content').last())
  await target.keyboard.press('Enter')
  await target.keyboard.type(`/${query}`)
  await target.getByRole('option', { name: option }).first().click()
}

let projectId: string

async function createPage(title: string, parentId: string | null = null): Promise<string> {
  const response = await adaContext.request.post(`/api/v1/projects/${projectId}/pages`, {
    data: { title, parent_id: parentId, kind: 'doc' },
  })
  expect(response.ok()).toBe(true)
  return ((await response.json()) as { id: string }).id
}

async function rowsOf(databaseId: string) {
  const response = await adaContext.request.post(`/api/v1/databases/${databaseId}/query`, {
    data: {},
  })
  expect(response.ok()).toBe(true)
  return ((await response.json()) as { rows: { id: string }[] }).rows
}

test.beforeAll(async ({ browser }) => {
  adaContext = await browser.newContext()
  await signInAdmin(adaContext.request)
  const workspace = await createWorkspace(adaContext.request, 'Embeds Lab', 'embeds-lab')
  const settings = await adaContext.request.patch(`/api/v1/workspaces/${workspace.id}/settings`, {
    data: { public_links: 'editors' },
  })
  expect(settings.ok()).toBe(true)
  const project = await (
    await adaContext.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: {
        name: 'Atlas',
        visibility: 'workspace',
        default_level_rank: INTERNAL,
        fact_review_mode: 'auto',
      },
    })
  ).json()
  projectId = project.id
  projectPath = `/w/${workspace.slug}/p/${project.slug}`
  plansId = await createPage('Plans')
  archiveId = await createPage('Archive')
  await addMember(adaContext.request, browser, workspace.id, dorothy, 'viewer')
  page = await adaContext.newPage()
  problems = watchConsole(page)
})

test.afterAll(async () => {
  await adaContext?.close()
})

test('a whiteboard made under a page sits in the tree and moves by drag and drop', async () => {
  await page.goto(`${projectPath}/pages/${plansId}`)
  await page.getByRole('button', { name: 'Only Embeds Lab', exact: true }).click()
  const tree = sidebar(page)
  const plansRow = tree.getByRole('link', { name: 'Plans', exact: true })
  await plansRow.hover()
  await tree.getByRole('button', { name: 'Add inside Plans' }).click()
  await page.getByRole('menuitem', { name: 'New whiteboard inside' }).click()
  await expect(page).toHaveURL(/\/whiteboards\/[0-9a-f-]+$/)
  boardId = page.url().split('/').pop()!
  await expect(page.getByRole('textbox', { name: 'Title' })).toBeFocused()
  await page.keyboard.type('Sketch')
  await page.keyboard.press('Enter')

  // Under its page in the tree, with the page in its breadcrumbs.
  const sketch = tree.getByRole('link', { name: 'Sketch' })
  await expect(sketch).toHaveAttribute('aria-current', 'page')
  await expect(page.getByRole('navigation', { name: 'Breadcrumb' })).toContainText('Plans')
  // The top bar shows the level as its badge alone, like a page.
  await expect(page.getByRole('button', { name: /^Confidentiality level: / })).toBeVisible()
  await expect(page.getByText('Follows its page')).toHaveCount(0)

  // Dropped on another page, it goes inside it.
  const archiveRow = tree.getByRole('link', { name: 'Archive', exact: true })
  const box = (await archiveRow.boundingBox())!
  await sketch.dragTo(archiveRow, { targetPosition: { x: 20, y: box.height / 2 } })
  await expect
    .poll(async () => {
      const board = await (await adaContext.request.get(`/api/v1/whiteboards/${boardId}`)).json()
      return board.parent_page_id
    })
    .toBe(archiveId)
  await expect(tree.getByRole('link', { name: 'Sketch' })).toBeVisible()
  await expect(page.getByRole('navigation', { name: 'Breadcrumb' })).toContainText('Archive')
})

test('a whiteboard block opens over the page and closes back to it', async () => {
  await page.goto(`${projectPath}/pages/${plansId}`)
  await expect(editor(page)).toBeVisible()
  await slash(page, 'whiteboard', /^Whiteboard\b/)

  // A new board under this page, open to draw at once.
  const overlay = page.getByRole('dialog')
  await expect(overlay).toBeVisible()
  await expect(overlay.locator('.excalidraw')).toBeVisible()
  await expect(overlay.getByRole('link', { name: 'Open as page' })).toBeVisible()
  await overlay.getByRole('button', { name: 'Close the whiteboard' }).click()
  await expect(overlay).toBeHidden()

  const block = editor(page).locator('[data-content-type=whiteboard]')
  await expect(block).toBeVisible()
  await expect(block.getByText('Nothing drawn yet')).toBeVisible()

  // Escape closes it too, and the block keeps the keyboard.
  await block
    .getByRole('button', { name: /to draw/ })
    .first()
    .click()
  await expect(overlay.locator('.excalidraw')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(overlay).toBeHidden()

  // "Open as page" goes to the board's own screen.
  await block.hover()
  await block.getByRole('link', { name: /as a page/ }).click()
  await expect(page).toHaveURL(/\/whiteboards\/[0-9a-f-]+$/)
  await expect(page.getByRole('navigation', { name: 'Breadcrumb' })).toContainText('Plans')
})

test('what is drawn in the block shows in the page at once, and after a reload', async () => {
  await page.goto(`${projectPath}/pages/${plansId}`)
  const block = editor(page).locator('[data-content-type=whiteboard]')
  await block
    .getByRole('button', { name: /to draw/ })
    .first()
    .click()
  const overlay = page.getByRole('dialog')
  const canvas = overlay.locator('.excalidraw')
  await expect(canvas).toBeVisible()
  const box = (await canvas.boundingBox())!
  await page.keyboard.press('2')
  await page.mouse.move(box.x + box.width / 3, box.y + box.height / 3)
  await page.mouse.down()
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 8 })
  await page.mouse.up()
  // Closed right away: the picture waiting to be drawn is drawn on the way out.
  await overlay.getByRole('button', { name: 'Close the whiteboard' }).click()
  await expect(overlay).toBeHidden()

  // A real picture of the rectangle, not the blank one of an empty board.
  const picture = block.getByRole('img', { name: /^Preview of/ })
  const width = () => picture.evaluate((image) => (image as HTMLImageElement).naturalWidth)
  await expect.poll(width, { timeout: 15_000 }).toBeGreaterThan(4)
  await page.reload()
  await expect.poll(width, { timeout: 15_000 }).toBeGreaterThan(4)

  // The picture takes the width of the page and the height it needs, not a fixed one.
  await expect
    .poll(() =>
      picture.evaluate((image: HTMLImageElement) => {
        const [wide, high] = [image.offsetWidth, image.offsetHeight]
        const shape = image.naturalWidth / image.naturalHeight
        return Math.abs(high - Math.min(718, wide / shape)) < 12
      }),
    )
    .toBe(true)
  if (process.env.SHOT) {
    await block.scrollIntoViewIfNeeded()
    await page.screenshot({ path: `${process.env.SHOT}-board.png` })
  }
})

test('an inline database adds a row from the page and switches to a board view', async () => {
  await page.goto(`${projectPath}/pages/${plansId}`)
  await expect(editor(page)).toBeVisible()
  await slash(page, 'database', /Database – inline/)

  const block = editor(page).locator('[data-content-type=databaseView]')
  await expect(block.getByRole('tab', { name: 'Table' })).toBeVisible()
  const databaseId = (await block.getAttribute('data-database-id')) ?? ''
  expect(databaseId).not.toBe('')
  await block
    .getByRole('toolbar', { name: 'View options' })
    .getByRole('button', { name: 'New', exact: true })
    .click()
  // The new row opens in its peek, over the page.
  await expect.poll(async () => (await rowsOf(databaseId)).length).toBe(1)
  await page.keyboard.press('Escape')
  const [row] = await rowsOf(databaseId)
  await adaContext.request.patch(`/api/v1/pages/${row!.id}`, { data: { title: 'First row' } })

  // A board view of the same database, from its tabs.
  const created = await adaContext.request.post(`/api/v1/databases/${databaseId}/views`, {
    data: { name: 'Board', layout: 'board', config: {} },
  })
  expect(created.ok()).toBe(true)
  await page.reload()
  await block.getByRole('tab', { name: 'Board' }).click()
  await expect(block.getByRole('tab', { name: 'Board' })).toHaveAttribute('aria-selected', 'true')
  // The real board view, inside the block: it asks for a property to make its columns.
  await expect(
    block.getByRole('heading', { name: 'Choose the columns of the board' }),
  ).toBeVisible()
  await block.getByRole('tab', { name: 'Table' }).click()
  await expect(block.getByText('First row')).toBeVisible()

  // The table's calculations row, inside the block: an editor picks a function there.
  const calculations = block.getByRole('row', { name: 'Calculations' })
  await calculations
    .getByRole('button', { name: /^Calculate / })
    .first()
    .click()
  await page.getByRole('menuitemradio', { name: 'Count', exact: true }).click()
  await expect(calculations).toContainText('Count')
  await expect(calculations).toContainText('1')
  await page.reload()
  await expect(block.getByRole('row', { name: 'Calculations' })).toContainText('Count')
})

test('a reader without access to the whiteboard sees no embed or title', async ({ browser }) => {
  // The board under Plans is raised above what Dorothy may read.
  // The server lists the blocks of a page shortly after the document is stored.
  let embedded: { whiteboard_id: string } | undefined
  await expect
    .poll(
      async () => {
        const references = await (
          await adaContext.request.get(`/api/v1/pages/${plansId}/references`)
        ).json()
        embedded = (references.whiteboards as { whiteboard_id: string }[])[0]
        return Boolean(embedded)
      },
      { timeout: 20_000 },
    )
    .toBe(true)
  const target = `/api/v1/whiteboards/${embedded!.whiteboard_id}`
  const title = 'Restricted launch sketch'
  const renamed = await adaContext.request.patch(target, { data: { title } })
  expect(renamed.ok()).toBe(true)
  const raised = await adaContext.request.put(`${target}/level`, {
    data: { level_rank: CONFIDENTIAL, dry_run: false, confirm_lowering: false },
  })
  expect(raised.ok()).toBe(true)

  const context = await signedIn(browser, dorothy)
  expect((await context.request.get(target)).status()).toBe(404)
  const reader = await context.newPage()
  await reader.goto(`${projectPath}/pages/${plansId}`)
  await expect(editor(reader).locator('[data-content-type=databaseView]')).toBeVisible()
  await expect(editor(reader).locator('[data-content-type=whiteboard]')).toHaveCount(0)
  await expect(reader.getByText(title, { exact: true })).toHaveCount(0)
  await context.close()
  expect(problems).toEqual([])
})

test('the page lists what it shows, and sharing it says what is left out', async () => {
  await page.goto(`${projectPath}/pages/${plansId}`)
  const shown = page.getByRole('region', { name: 'Shown in this page' })
  await expect(shown.getByRole('link')).toHaveCount(2)

  await page.getByRole('button', { name: 'Share', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: 'Share', exact: true })
  await dialog.getByRole('tab', { name: 'On the web' }).click()
  await expect(dialog).toContainText('Left out of the public page')
  await expect(dialog).toContainText('1 whiteboard shown in the page')
  await expect(dialog).toContainText('1 database view shown in the page')
  await dialog.getByRole('button', { name: 'Close' }).click()
  expect(problems).toEqual([])
})

test('an embedded view keeps a suspended condition when another filter is saved', async () => {
  const host = await createPage('Filter repair')
  await page.goto(`${projectPath}/pages/${host}`)
  await expect(editor(page)).toBeVisible()
  await slash(page, 'database', /Database – inline/)
  const block = editor(page).locator('[data-content-type=databaseView]')
  await expect(block.getByRole('tab', { name: 'Table' })).toBeVisible()
  const databaseId = (await block.getAttribute('data-database-id'))!
  const base = `/api/v1/databases/${databaseId}`
  const request = adaContext.request

  async function selectProperty(name: string, options: string[]) {
    const response = await request.post(`${base}/properties`, {
      data: { name, type: 'select', config: { options: options.map((name) => ({ name })) } },
    })
    expect(response.ok()).toBe(true)
    return (await response.json()) as { id: string; config: { options: { id: string }[] } }
  }
  const stage = await selectProperty('Stage', ['Open', 'Closed'])
  const priority = await selectProperty('Priority', ['High', 'Urgent'])
  for (const row of [
    { title: 'High work', values: { [stage.id]: 'Open', [priority.id]: 'High' } },
    { title: 'Urgent work', values: { [stage.id]: 'Closed', [priority.id]: 'Urgent' } },
  ]) {
    expect((await request.post(`${base}/rows`, { data: row })).ok()).toBe(true)
  }

  const initial = await request.get(base)
  expect(initial.ok()).toBe(true)
  const { schema_version, views: listedViews } = (await initial.json()) as {
    schema_version: number
    views: { id: string; filter_revision: number }[]
  }
  expect(listedViews).toHaveLength(1)
  const viewId = listedViews[0]!.id
  const viewUrl = `/api/v1/database-views/${viewId}`
  const open = { property: stage.id, operator: 'equals', value: stage.config.options[0]!.id }
  const high = { property: priority.id, operator: 'equals', value: priority.config.options[0]!.id }
  expect(
    (
      await request.patch(viewUrl, {
        data: {
          config: { filter: { or: [open, high] } },
          schema_version,
          filter_revision: listedViews[0]!.filter_revision,
        },
      })
    ).ok(),
  ).toBe(true)
  await page.reload()
  const grid = block.locator('[data-database-grid]')
  await expect(grid.getByText('High work')).toBeVisible()
  const detailUrl = (url: URL) => url.pathname === base
  const detail = await request.get(base)
  expect(detail.ok()).toBe(true)
  const beforeConversion = await detail.json()
  await page.route(detailUrl, (route) => route.fulfill({ json: beforeConversion }))

  const me = await request.get('/api/v1/auth/me')
  expect(me.ok()).toBe(true)
  const { user } = (await me.json()) as { user: { id: string } }
  const converted = await request.post(`${base}/properties/${stage.id}/convert`, {
    data: { type: 'person', mapping: { Open: [user.id], Closed: [user.id] } },
  })
  expect(converted.ok(), await converted.text()).toBe(true)

  // Edit in the embed while its database detail still has the old property and filter.
  await block.getByRole('button', { name: 'Filter 2' }).click()
  const filter = page.getByRole('group', { name: 'Filter', exact: true })
  await filter.getByRole('button', { name: 'Remove this condition' }).first().click()
  const urgent = { ...high, value: priority.config.options[1]!.id }
  const trial = page.waitForResponse((response) => {
    const sent = response.request()
    return (
      response.url().endsWith(`${base}/query`) &&
      sent.method() === 'POST' &&
      JSON.stringify(sent.postDataJSON().filter ?? null).includes(urgent.value)
    )
  })
  await filter
    .getByRole('combobox', { name: 'Value', exact: true })
    .last()
    .selectOption({ label: 'Urgent' })
  const trialResponse = await trial
  expect(trialResponse.request().postDataJSON().view_id).toBe(viewId)
  expect(trialResponse.ok(), await trialResponse.text()).toBe(true)
  expect((await trialResponse.json()).rows).toEqual([])
  await expect(grid.locator('[role=row][data-row-id]')).toHaveCount(0)
  await page.unroute(detailUrl)

  await page.reload()
  const banner = block
    .getByRole('alert')
    .filter({ hasText: 'The filter uses a property that changed' })
  await expect(grid).toBeVisible()
  await expect(banner).toBeVisible()
  await expect(grid.locator('[role=row][data-row-id]')).toHaveCount(0)
  await banner.getByRole('button', { name: 'Repair filter' }).click()
  await filter
    .getByRole('combobox', { name: 'Value', exact: true })
    .selectOption({ label: 'Urgent' })
  await page.keyboard.press('Escape')

  async function saveFilter() {
    const saved = page.waitForResponse(
      (response) => response.url().endsWith(viewUrl) && response.request().method() === 'PATCH',
    )
    await block.getByRole('button', { name: 'Save for everyone' }).click()
    const response = await saved
    expect(response.ok(), await response.text()).toBe(true)
    return (await response.json()).config.filter
  }
  expect(await saveFilter()).toEqual({ or: [{ ...open, needs_repair: true }, urgent] })
  await page.reload()
  await expect(banner).toBeVisible()
  await expect(grid.locator('[role=row][data-row-id]')).toHaveCount(0)

  await banner.getByRole('button', { name: 'Repair filter' }).click()
  await filter.getByRole('combobox', { name: 'Condition' }).first().selectOption('contains')
  await expect(filter.getByRole('combobox', { name: 'Value' }).first()).toHaveValue('me')
  await page.keyboard.press('Escape')
  expect(await saveFilter()).toEqual({
    or: [{ property: stage.id, operator: 'contains', value: 'me' }, urgent],
  })
  await expect(banner).toBeHidden()
  await expect(grid.getByText('Urgent work')).toBeVisible()
  await expect(grid.getByText('High work')).toBeVisible()
})

test('builds a chart in an embedded database and opens only readable rows', async ({ browser }) => {
  const dashboard = await createPage('Chart dashboard')
  await page.goto(`${projectPath}/pages/${dashboard}`)
  await expect(editor(page)).toBeVisible()
  await slash(page, 'database', /Database – inline/)
  const block = editor(page).locator('[data-content-type=databaseView]')
  await expect(block.getByRole('tab', { name: 'Table' })).toBeVisible()
  const databaseId = (await block.getAttribute('data-database-id'))!
  const property = await adaContext.request.post(`/api/v1/databases/${databaseId}/properties`, {
    data: { name: 'Amount', type: 'number', config: {} },
  })
  expect(property.ok()).toBe(true)
  const { id: amount } = await property.json()
  for (const row of [
    { title: 'Visible invoice', level_rank: INTERNAL, values: { [amount]: 12 } },
    { title: 'Private invoice', level_rank: CONFIDENTIAL, values: { [amount]: 90 } },
  ]) {
    const added = await adaContext.request.post(`/api/v1/databases/${databaseId}/rows`, {
      data: row,
    })
    expect(added.ok()).toBe(true)
  }
  await page.reload()
  await block.getByRole('button', { name: 'Add a view' }).click()
  await page.getByRole('button', { name: 'Chart', exact: true }).click()
  await expect(block.getByRole('tab', { name: 'Chart' })).toBeVisible()
  await block
    .getByRole('toolbar', { name: 'View options' })
    .getByRole('button', { name: 'Chart' })
    .click()
  const settings = block.getByRole('complementary', { name: 'Chart' })
  await settings.getByRole('combobox', { name: 'Value', exact: true }).selectOption('sum')
  await expect(block.getByRole('button', { name: 'All rows · 102' })).toBeVisible()
  await settings.getByRole('button', { name: 'Close chart settings' }).click()

  const readerContext = await signedIn(browser, dorothy)
  try {
    const reader = await readerContext.newPage()
    await reader.goto(`${projectPath}/pages/${dashboard}`)
    const embedded = editor(reader).locator('[data-content-type=databaseView]')
    const bar = embedded.getByRole('button', { name: 'All rows · 12' })
    await expect(bar).toBeVisible()
    await bar.focus()
    await bar.press('Enter')
    const drill = reader.getByRole('dialog', { name: 'Open rows' })
    await expect(drill.getByRole('button', { name: 'Visible invoice' })).toBeVisible()
    await expect(drill.getByText('Private invoice')).toHaveCount(0)
  } finally {
    await readerContext.close()
  }
  expect(problems).toEqual([])
})
