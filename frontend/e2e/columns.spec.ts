import { expect, test } from '@playwright/test'
import type { APIRequestContext, BrowserContext, Locator, Page } from '@playwright/test'
import { addMember, createWorkspace, signedIn, signInAdmin, watchConsole } from './support'

// Pages laid out in columns: made from the "/" menu and by dragging, resized, shared.
test.describe.configure({ mode: 'serial' })

const WINDOW = { width: 1440, height: 900 }
const PHONE = { width: 390, height: 844 }
const grace = {
  name: 'Grace Hopper',
  email: 'grace.columns@example.com',
  password: 'compiler-first',
}

let adaContext: BrowserContext
let page: Page
let problems: string[]
let pageId: string
let pageUrl: string
let token: string

const editor = (target: Page) => target.locator('.bn-editor')
const columnsOf = (target: Page) => editor(target).locator('.bn-block-column')
const textOf = (target: Page, text: string) =>
  editor(target).locator('.bn-inline-content', { hasText: text }).first()

/** Puts the caret at the end of a line of text, as a click right of its last word does. */
async function caretAtEnd(target: Page, line: Locator) {
  const box = (await line.boundingBox())!
  await line.click({ position: { x: box.width - 2, y: box.height / 2 } })
  await expect
    .poll(() => target.evaluate(() => window.getSelection()?.anchorOffset ?? -1))
    .toBe(((await line.textContent()) ?? '').length)
}

/** The share of the row each column takes, as the editor draws it. */
async function widths(target: Page): Promise<number[]> {
  return columnsOf(target).evaluateAll((columns) =>
    columns.map((column) => Number((column as HTMLElement).style.flexGrow || 1)),
  )
}

/** The text of each column, block by block. */
async function layout(target: Page): Promise<string[][]> {
  return columnsOf(target).evaluateAll((columns) =>
    columns.map((column) =>
      [...column.querySelectorAll(':scope > .bn-block-outer')].map((block) =>
        (block as HTMLElement).innerText.trim(),
      ),
    ),
  )
}

/** The stored page, as the server reads it. */
async function stored(request: APIRequestContext) {
  const response = await request.get(`/api/v1/pages/${pageId}/content`)
  expect(response.ok()).toBe(true)
  return (await response.json()) as { text: string; content: unknown }
}

/** The stored width of each column of the first column list. */
async function storedWidths(request: APIRequestContext): Promise<number[]> {
  const { content } = await stored(request)
  type Node = { type?: string; attrs?: { width?: number }; content?: Node[] }
  const find = (node: Node): Node | undefined =>
    node.type === 'columnList' ? node : (node.content ?? []).map(find).find(Boolean)
  return (find(content as Node)?.content ?? []).map((column) => Number(column.attrs?.width ?? 1))
}

/** Drags a block by its handle to a point of another element. */
async function dragBlock(target: Page, text: string, to: Locator, where: 'right' | 'below') {
  const block = editor(target).locator('.bn-block-outer', { hasText: text }).last()
  const from = (await block.boundingBox())!
  await target.mouse.move(from.x + 30, from.y + Math.min(12, from.height / 2))
  const handle = target.locator('.bn-side-menu [draggable="true"]').first()
  await expect(handle).toBeVisible()
  const grip = (await handle.boundingBox())!
  const box = (await to.boundingBox())!
  await handle.hover()
  await target.mouse.down()
  await target.mouse.move(grip.x + 20, grip.y + 5, { steps: 5 })
  const x = where === 'right' ? box.x + box.width - 6 : box.x + box.width / 3
  const y = where === 'right' ? box.y + box.height / 2 : box.y + box.height - 3
  await target.mouse.move(x, y, { steps: 12 })
  await target.mouse.up()
}

/** Drags the divider after the first column by `dx` pixels. */
async function resizeFirstColumn(target: Page, dx: number) {
  const first = (await columnsOf(target).first().boundingBox())!
  const y = first.y + 20
  await target.mouse.move(first.x + first.width - 30, y)
  await target.mouse.move(first.x + first.width - 2, y, { steps: 4 })
  await expect(editor(target).locator('.bn-column-resize-border')).toHaveCount(1)
  await target.mouse.down()
  await target.mouse.move(first.x + first.width + dx, y, { steps: 10 })
  await target.mouse.up()
}

test.beforeAll(async ({ browser }) => {
  adaContext = await browser.newContext({ viewport: WINDOW })
  await signInAdmin(adaContext.request)
  const workspace = await createWorkspace(adaContext.request, 'Columns Lab', 'columns-lab')
  const settings = await adaContext.request.patch(`/api/v1/workspaces/${workspace.id}/settings`, {
    data: { public_links: 'editors' },
  })
  expect(settings.ok()).toBe(true)
  const project = await (
    await adaContext.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: {
        name: 'Launch',
        visibility: 'workspace',
        default_level_rank: 10,
        fact_review_mode: 'auto',
      },
    })
  ).json()
  const created = await adaContext.request.post(`/api/v1/projects/${project.id}/pages`, {
    data: { title: 'Launch plan' },
  })
  expect(created.ok()).toBe(true)
  pageId = ((await created.json()) as { id: string }).id
  pageUrl = `/w/${workspace.slug}/p/${project.slug}/pages/${pageId}`
  await addMember(adaContext.request, browser, workspace.id, grace, 'editor')
  page = await adaContext.newPage()
  problems = watchConsole(page)
})

test.afterAll(async () => {
  await adaContext?.close()
})

test('two columns come from the "/" menu and take text side by side', async () => {
  await page.goto(pageUrl)
  await editor(page).locator('.bn-inline-content').first().click()
  await page.keyboard.type('What we launch in May.')
  await page.keyboard.press('Enter')
  await page.keyboard.type('/2 col')
  await page.getByRole('option', { name: /^2 columns/ }).click()
  await expect(columnsOf(page)).toHaveCount(2)
  await page.keyboard.type('Left: the onboarding flow')
  await columnsOf(page).nth(1).locator('.bn-inline-content').first().click()
  await page.keyboard.type('Right: the pricing page')

  await expect
    .poll(() => layout(page))
    .toEqual([['Left: the onboarding flow'], ['Right: the pricing page']])
  // Side by side, at the same height.
  const [left, right] = [
    (await columnsOf(page).nth(0).boundingBox())!,
    (await columnsOf(page).nth(1).boundingBox())!,
  ]
  expect(right.x).toBeGreaterThan(left.x + left.width - 1)
  expect(Math.abs(right.y - left.y)).toBeLessThan(2)
})

test('a block dropped at the edge of a column becomes a new column, and widths persist', async () => {
  await editor(page).locator(':scope > .bn-block-group > .bn-trailing-block').click()
  await page.keyboard.type('Beside: the support plan')
  await dragBlock(
    page,
    'Beside: the support plan',
    columnsOf(page).nth(1).locator('.bn-block-outer').first(),
    'right',
  )
  await expect
    .poll(() => layout(page))
    .toEqual([
      ['Left: the onboarding flow'],
      ['Right: the pricing page'],
      ['Beside: the support plan'],
    ])

  await resizeFirstColumn(page, 120)
  await expect.poll(async () => (await widths(page))[0]).toBeGreaterThan(1.2)
  const resized = await widths(page)
  expect(resized.reduce((sum, width) => sum + width, 0)).toBeCloseTo(3, 1)

  // Stored, in reading order, and laid out the same after a reload.
  await expect
    .poll(async () => (await stored(adaContext.request)).text)
    .toBe(
      'What we launch in May.\nLeft: the onboarding flow\nRight: the pricing page\nBeside: the support plan',
    )
  await expect
    .poll(async () => (await storedWidths(adaContext.request)).map((width) => width.toFixed(3)))
    .toEqual(resized.map((width) => width.toFixed(3)))
  await page.reload()
  await expect(columnsOf(page)).toHaveCount(3)
  await expect.poll(() => widths(page)).toEqual(resized)
})

test('another person sees the same layout, and a resize as it happens', async ({ browser }) => {
  const graceContext = await signedIn(browser, grace)
  const gracePage = await graceContext.newPage()
  await gracePage.setViewportSize(WINDOW)
  await gracePage.goto(pageUrl)
  await expect(columnsOf(gracePage)).toHaveCount(3)
  expect(await layout(gracePage)).toEqual(await layout(page))
  await expect.poll(() => widths(gracePage)).toEqual(await widths(page))

  await resizeFirstColumn(page, -80)
  const now = await widths(page)
  await expect.poll(() => widths(gracePage)).toEqual(now)
  await graceContext.close()
})

test('a block dragged out of a column takes the full width again', async () => {
  // Dropped under the first line of the page, above the columns.
  await dragBlock(
    page,
    'Beside: the support plan',
    editor(page).locator('.bn-block-outer', { hasText: 'What we launch in May.' }).first(),
    'below',
  )
  await expect
    .poll(() => layout(page))
    .toEqual([['Left: the onboarding flow'], ['Right: the pricing page']])
  const topLevel = editor(page).locator(':scope > .bn-block-group > .bn-block-outer')
  await expect(topLevel).toHaveText(['What we launch in May.', 'Beside: the support plan'])
})

test('a public link shows the columns and nothing of a whiteboard inside them', async ({
  browser,
}) => {
  // A whiteboard made inside the right column, from the "/" menu, on a freshly loaded page: the
  // synthetic drag of the test before can leave the editor reading a click late.
  await page.goto(pageUrl)
  await expect(columnsOf(page)).toHaveCount(2)
  await caretAtEnd(page, textOf(page, 'Right: the pricing page'))
  await page.keyboard.press('Enter')
  await expect(columnsOf(page).nth(1).locator('.bn-block-outer')).toHaveCount(2)
  await page.keyboard.type('/whiteboard')
  await page.getByRole('option', { name: /^Whiteboard\b/ }).click()
  const overlay = page.getByRole('dialog')
  await expect(overlay.locator('.excalidraw')).toBeVisible()
  await overlay.getByRole('button', { name: 'Close the whiteboard' }).click()
  await expect(overlay).toBeHidden()
  await expect(columnsOf(page).nth(1).locator('[data-content-type=whiteboard]')).toHaveCount(1)
  let boardId = ''
  await expect
    .poll(
      async () => {
        const references = await (
          await adaContext.request.get(`/api/v1/pages/${pageId}/references`)
        ).json()
        boardId = (references.whiteboards as { whiteboard_id: string }[])[0]?.whiteboard_id ?? ''
        return boardId
      },
      { timeout: 20_000 },
    )
    .not.toBe('')
  const renamed = await adaContext.request.patch(`/api/v1/whiteboards/${boardId}`, {
    data: { title: 'Secret sketch' },
  })
  expect(renamed.ok()).toBe(true)

  const preview = await (
    await adaContext.request.post(`/api/v1/pages/${pageId}/public-link/preview`, {
      data: { include_subpages: false },
    })
  ).json()
  expect(preview.embedded_whiteboards).toBe(1)
  const published = await adaContext.request.post(`/api/v1/pages/${pageId}/public-link`, {
    data: {
      include_subpages: false,
      confirm: true,
      page_ids: preview.page_ids,
      attachment_ids: preview.attachment_ids,
      level_rank: preview.level_rank,
      project_id: preview.project_id,
    },
  })
  expect(published.ok()).toBe(true)
  token = ((await published.json()) as { link: { token: string } }).link.token

  const anonymous = await browser.newContext({ viewport: WINDOW })
  const served = await anonymous.request.get(`/api/v1/public/shares/${token}`)
  expect(served.ok()).toBe(true)
  const body = await served.text()
  expect(body).toContain('columnList')
  for (const hidden of [boardId, 'whiteboard', 'Secret sketch']) expect(body).not.toContain(hidden)

  const visitor = await anonymous.newPage()
  const visitorProblems = watchConsole(visitor)
  await visitor.goto(`/share/${token}`)
  const columns = visitor.locator('.syna-public-doc .columns > .column')
  await expect(columns).toHaveCount(2)
  await expect(columns.nth(0)).toHaveText('Left: the onboarding flow')
  await expect(columns.nth(1)).toHaveText('Right: the pricing page')
  await expect(visitor.getByText('Beside: the support plan')).toBeVisible()
  await expect(visitor.getByText('Secret sketch')).toHaveCount(0)
  const [first, second] = [
    (await columns.nth(0).boundingBox())!,
    (await columns.nth(1).boundingBox())!,
  ]
  expect(second.x).toBeGreaterThan(first.x + first.width - 1)

  // On a phone the public page stacks them, in reading order.
  await visitor.setViewportSize(PHONE)
  await expect
    .poll(async () => {
      const [top, bottom] = [
        (await columns.nth(0).boundingBox())!,
        (await columns.nth(1).boundingBox())!,
      ]
      return bottom.y >= top.y + top.height - 1 && Math.abs(bottom.x - top.x) < 2
    })
    .toBe(true)
  expect(visitorProblems).toEqual([])
  await anonymous.close()
})

test('on a phone the editor stacks the columns in reading order', async () => {
  await page.setViewportSize(PHONE)
  await page.goto(pageUrl)
  await expect(columnsOf(page)).toHaveCount(2)
  const [left, right] = [
    (await columnsOf(page).nth(0).boundingBox())!,
    (await columnsOf(page).nth(1).boundingBox())!,
  ]
  expect(right.y).toBeGreaterThanOrEqual(left.y + left.height - 1)
  expect(Math.abs(right.x - left.x)).toBeLessThan(2)
  // The document is unchanged: still two columns side by side for everyone else.
  expect(JSON.stringify((await stored(adaContext.request)).content)).toContain('columnList')
  await page.setViewportSize(WINDOW)
  expect(problems).toEqual([])
})

test('a database made in a new, empty column list keeps the columns', async () => {
  await page.goto(pageUrl)
  await expect(columnsOf(page)).toHaveCount(2)
  // Two empty columns at the end of the page, then a database in the first of them.
  await editor(page).locator(':scope > .bn-block-group > .bn-trailing-block').click()
  await page.keyboard.type('/2 col')
  await page.getByRole('option', { name: /^2 columns/ }).click()
  await expect(columnsOf(page)).toHaveCount(4)
  await page.keyboard.type('/database')
  await page.getByRole('option', { name: /^Database – inline/ }).click()
  const inColumn = columnsOf(page).nth(2).locator('[data-content-type=databaseView]')
  await expect(inColumn.getByRole('grid')).toBeVisible()
  await expect(columnsOf(page)).toHaveCount(4)

  // Stored inside its column, and still there after a reload.
  type Node = { type?: string; content?: Node[] }
  const inside = (node: Node, column: boolean): boolean =>
    node.type === 'databaseView'
      ? column
      : (node.content ?? []).some((child) => inside(child, column || node.type === 'column'))
  await expect
    .poll(async () => inside((await stored(adaContext.request)).content as Node, false))
    .toBe(true)
  await page.reload()
  await expect(columnsOf(page)).toHaveCount(4)
  await expect(columnsOf(page).nth(2).locator('[data-content-type=databaseView]')).toHaveCount(1)
  await expect(textOf(page, 'Right: the pricing page')).toBeVisible()
  expect(problems).toEqual([])
})

test('a living block made in a new, empty column list keeps the columns', async () => {
  await page.goto(pageUrl)
  await expect(columnsOf(page)).toHaveCount(4)
  await editor(page).locator(':scope > .bn-block-group > .bn-trailing-block').click()
  await page.keyboard.type('/2 col')
  await page.getByRole('option', { name: /^2 columns/ }).click()
  await expect(columnsOf(page)).toHaveCount(6)
  await page.keyboard.type('/living')
  await expect(page.getByRole('option', { name: 'Living block' })).toBeVisible()
  await page.keyboard.press('Enter')
  const dialog = page.getByRole('dialog', { name: 'Add a living block' })
  await dialog.getByRole('textbox', { name: 'What should it answer?' }).fill('launch risks')
  await dialog.getByRole('radio', { name: 'Only when asked' }).click()
  await dialog.getByRole('button', { name: 'Add block' }).click()
  // The empty line it was asked from gives way to it, inside its column.
  await expect(columnsOf(page).nth(4).locator('.syna-living')).toContainText('launch risks')
  await expect(columnsOf(page)).toHaveCount(6)

  type Node = { type?: string; content?: Node[] }
  const inside = (node: Node, column: boolean): boolean =>
    node.type === 'livingBlock'
      ? column
      : (node.content ?? []).some((child) => inside(child, column || node.type === 'column'))
  await expect
    .poll(async () => inside((await stored(adaContext.request)).content as Node, false))
    .toBe(true)
  await page.reload()
  await expect(columnsOf(page)).toHaveCount(6)
  await expect(columnsOf(page).nth(4).locator('.syna-living')).toHaveCount(1)
  expect(problems).toEqual([])
})
