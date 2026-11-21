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

test('a reader without access to the whiteboard sees Restricted, and nothing of it', async ({
  browser,
}) => {
  // The board under Plans is raised above what Dorothy may read.
  // The server lists the blocks of a page shortly after the document is stored.
  let embedded: { whiteboard_id: string; title: string } | undefined
  await expect
    .poll(
      async () => {
        const references = await (
          await adaContext.request.get(`/api/v1/pages/${plansId}/references`)
        ).json()
        embedded = (references.whiteboards as { whiteboard_id: string; title: string }[])[0]
        return Boolean(embedded)
      },
      { timeout: 20_000 },
    )
    .toBe(true)
  const target = embedded!
  const raised = await adaContext.request.put(`/api/v1/whiteboards/${target.whiteboard_id}/level`, {
    data: { level_rank: CONFIDENTIAL, dry_run: false, confirm_lowering: false },
  })
  expect(raised.ok()).toBe(true)

  const context = await signedIn(browser, dorothy)
  const reader = await context.newPage()
  await reader.goto(`${projectPath}/pages/${plansId}`)
  const block = editor(reader).locator('[data-content-type=whiteboard]')
  await expect(block.getByText('Restricted')).toBeVisible()
  await expect(block).not.toContainText(target.title || 'Untitled')
  await expect(block.locator('img')).toHaveCount(0)
  await context.close()
  expect(problems).toEqual([])
})

test('the page lists what it shows, and sharing it says what is left out', async () => {
  await page.goto(`${projectPath}/pages/${plansId}`)
  const shown = page.getByRole('region', { name: 'Shown in this page' })
  await expect(shown.getByRole('link')).toHaveCount(2)

  await page.getByRole('button', { name: 'Share', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: 'Share on the web' })
  await expect(dialog).toContainText('Left out of the public page')
  await expect(dialog).toContainText('1 whiteboard shown in the page')
  await expect(dialog).toContainText('1 database view shown in the page')
  await dialog.getByRole('button', { name: 'Close' }).click()
  expect(problems).toEqual([])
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
  await settings.getByLabel('Value', { exact: true }).selectOption('sum')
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
