import { expect, test } from '@playwright/test'
import type { Browser, BrowserContext, Page } from '@playwright/test'

// Must match e2e/stack.py and the first account of app.spec.ts.
const SETUP_TOKEN = 'e2e-setup-token'
const ada = { name: 'Ada Lovelace', email: 'ada@example.com', password: 'analytical-engine' }
// Katherine draws with the highest clearance; Dorothy looks, up to Internal.
const katherine = {
  name: 'Katherine Johnson',
  email: 'katherine@example.com',
  password: 'orbital-mechanics',
}
const dorothy = { name: 'Dorothy Vaughan', email: 'dorothy@example.com', password: 'fortran-team' }

const INTERNAL = 10
const CONFIDENTIAL = 30

// The whiteboards story builds on one workspace of its own, created through the API.
test.describe.configure({ mode: 'serial' })

let projectPath: string
let projectId: string
let boardUrl: string
let boardId: string
let adaContext: BrowserContext
let page: Page

interface SceneElement {
  id: string
  type: string
  x: number
  y: number
  isDeleted: boolean
  fileId?: string | null
}

async function signedIn(browser: Browser, person: { email: string; password: string }) {
  const context = await browser.newContext()
  const response = await context.request.post('/api/v1/auth/login', {
    data: { email: person.email, password: person.password },
  })
  expect(response.ok()).toBe(true)
  return context
}

async function invite(
  admin: BrowserContext,
  browser: Browser,
  workspaceId: string,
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

/** The live elements of the board as this client shows them, back to front. */
function sceneOf(target: Page, versions = false): Promise<SceneElement[]> {
  return target.evaluate(
    (versions) =>
      (window.synaWhiteboard?.getSceneElements() ?? []).map((element) => ({
        ...(versions ? { version: element.version } : {}),
        id: element.id,
        type: element.type,
        x: element.x,
        y: element.y,
        isDeleted: element.isDeleted,
        fileId: 'fileId' in element ? (element.fileId as string | null) : null,
      })),
    versions,
  )
}

async function storedScene(target: Page) {
  const response = await target.request.get(`/api/v1/whiteboards/${boardId}/scene`)
  expect(response.ok()).toBe(true)
  return (await response.json()) as {
    version: number
    elements: SceneElement[]
    files: Record<string, { attachmentId: string; mimeType: string }>
  }
}

async function waitSaved(target: Page) {
  await expect(target.getByRole('status').filter({ hasText: /^Saved$/ })).toBeVisible({
    timeout: 15_000,
  })
}

/** Opens the board and waits until its scene has arrived. */
async function openBoard(target: Page) {
  await target.goto(boardUrl)
  await expect(target.locator('.excalidraw .interactive')).toBeVisible()
  await expect(target.getByText('Opening the board')).toBeHidden()
  await expect.poll(() => target.evaluate(() => Boolean(window.synaWhiteboard))).toBe(true)
}

async function openAs(browser: Browser, person: { email: string; password: string }) {
  const context = await signedIn(browser, person)
  const other = await context.newPage()
  await openBoard(other)
  return { context, page: other }
}

/** Draws a shape with its tool key, from one point of the canvas to another. */
async function draw(target: Page, tool: string, from: [number, number], to: [number, number]) {
  const canvas = target.locator('.excalidraw .interactive')
  const box = (await canvas.boundingBox())!
  // A click on an empty spot gives the keyboard to the canvas.
  await target.mouse.click(box.x + box.width - 40, box.y + box.height - 120)
  await target.keyboard.press(tool)
  await target.mouse.move(box.x + from[0], box.y + from[1])
  await target.mouse.down()
  await target.mouse.move(box.x + to[0], box.y + to[1], { steps: 6 })
  await target.mouse.up()
  await target.keyboard.press('Escape')
}

const live = (elements: SceneElement[]) => elements.filter((element) => !element.isDeleted)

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

  const workspace = await (
    await adaContext.request.post('/api/v1/workspaces', { data: { name: 'Boards Lab' } })
  ).json()
  const project = await (
    await adaContext.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: {
        name: 'Orbit',
        visibility: 'workspace',
        default_level_rank: INTERNAL,
        fact_review_mode: 'auto',
      },
    })
  ).json()
  projectPath = `/w/${workspace.slug}/p/${project.slug}`
  projectId = project.id
  await invite(adaContext, browser, workspace.id, katherine, 'editor', CONFIDENTIAL)
  await invite(adaContext, browser, workspace.id, dorothy, 'viewer', INTERNAL)
  page = await adaContext.newPage()
})

test.afterAll(async () => {
  await adaContext?.close()
})

test('create a whiteboard from the project, name it, and find it in the tree', async () => {
  await page.goto(projectPath)
  await page.getByRole('button', { name: 'New', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Whiteboard', exact: true }).click()
  await expect(page).toHaveURL(/\/whiteboards\/[0-9a-f-]+$/)
  boardUrl = page.url()
  boardId = boardUrl.split('/').pop()!

  const title = page.getByRole('textbox', { name: 'Title' })
  await expect(title).toBeFocused()
  await page.keyboard.type('Launch plan')
  await page.keyboard.press('Enter')
  await page.getByRole('button', { name: 'Only Boards Lab', exact: true }).click()
  const tree = page.getByRole('complementary', { name: 'Workspace' })
  await expect(tree.getByRole('link', { name: 'Launch plan' })).toHaveAttribute(
    'aria-current',
    'page',
  )
  await expect(page.getByRole('navigation', { name: 'Breadcrumb' })).toContainText('Orbit')
  await expect(page.getByRole('button', { name: /Confidentiality level: Internal/ })).toBeVisible()

  // The palette offers it too.
  await page.keyboard.press('ControlOrMeta+k')
  await expect(page.getByRole('option', { name: /New whiteboard in Orbit/ })).toBeVisible()
  await page.keyboard.press('Escape')

  await page.reload()
  await expect(title).toHaveValue('Launch plan')
})

test('two people draw on the same board and converge', async ({ browser }) => {
  await openBoard(page)
  await draw(page, 'r', [300, 200], [460, 300])
  await expect.poll(async () => live(await sceneOf(page)).length).toBe(1)

  const other = await openAs(browser, katherine)
  // Each sees the other one in the top bar.
  await expect(page.getByRole('img', { name: katherine.name })).toBeVisible()
  await expect(page.getByText('1 editing')).toBeVisible()
  await expect(other.page.getByRole('img', { name: ada.name })).toBeVisible()
  await expect
    .poll(async () => live(await sceneOf(other.page)).map((e) => e.type))
    .toEqual(['rectangle'])

  // Katherine adds an ellipse: Ada sees it, in front of the rectangle.
  await draw(other.page, 'o', [520, 260], [640, 360])
  await expect
    .poll(async () => live(await sceneOf(page)).map((element) => element.type))
    .toEqual(['rectangle', 'ellipse'])
  // Ada also has the last touch of the drawing: it would win over a move made before it.
  await expect
    .poll(async () => {
      const [mine, theirs] = await Promise.all([page, other.page].map((p) => sceneOf(p, true)))
      return JSON.stringify(mine) === JSON.stringify(theirs)
    })
    .toBe(true)

  // Ada moves everything: Katherine sees the new positions.
  const before = await sceneOf(page)
  await page.keyboard.press('ControlOrMeta+a')
  for (let step = 0; step < 3; step += 1) await page.keyboard.press('Shift+ArrowRight')
  await expect.poll(async () => (await sceneOf(page))[0]!.x).toBeGreaterThan(before[0]!.x)
  const moved = (await sceneOf(page)).map((element) => Math.round(element.x))
  await expect
    .poll(async () => (await sceneOf(other.page)).map((element) => Math.round(element.x)))
    .toEqual(moved)

  // Both clients and the stored scene agree.
  await waitSaved(page)
  await waitSaved(other.page)
  const stored = await storedScene(page)
  const mine = live(await sceneOf(page))
  expect(stored.elements.map((element) => [element.id, Math.round(element.x)])).toEqual(
    mine.map((element) => [element.id, Math.round(element.x)]),
  )
  expect(live(await sceneOf(other.page))).toEqual(mine)

  // Ada deletes everything, Katherine sees it go; Ada's undo brings it back for both.
  await page.keyboard.press('Delete')
  await expect.poll(async () => live(await sceneOf(other.page)).length).toBe(0)
  await page.keyboard.press('ControlOrMeta+z')
  await expect.poll(async () => live(await sceneOf(other.page)).length).toBe(2)
  await waitSaved(page)
  await expect.poll(async () => (await storedScene(page)).elements.length).toBe(2)
  await other.context.close()
})

test('an image is uploaded to the board and shows for the others', async ({ browser }) => {
  await openBoard(page)
  const other = await openAs(browser, katherine)

  const box = (await page.locator('.excalidraw .interactive').boundingBox())!
  await page.evaluate(
    async ({ x, y }) => {
      const canvas = document.createElement('canvas')
      canvas.width = 120
      canvas.height = 90
      const context = canvas.getContext('2d')!
      context.fillStyle = '#e8590c'
      context.fillRect(0, 0, 120, 90)
      const blob = await new Promise<Blob>((resolve) => canvas.toBlob((b) => resolve(b!)))
      const transfer = new DataTransfer()
      transfer.items.add(new File([blob], 'orbit.png', { type: 'image/png' }))
      const target = document.querySelector('.excalidraw .interactive')!
      for (const type of ['dragover', 'drop']) {
        target.dispatchEvent(
          new DragEvent(type, {
            bubbles: true,
            cancelable: true,
            clientX: x,
            clientY: y,
            dataTransfer: transfer,
          }),
        )
      }
    },
    { x: box.x + 200, y: box.y + 420 },
  )

  // The document holds a reference to an uploaded attachment, never the image.
  await expect.poll(async () => Object.keys((await storedScene(page)).files).length).toBe(1)
  const stored = await storedScene(page)
  const [fileId, reference] = Object.entries(stored.files)[0]!
  expect(reference.mimeType).toBe('image/png')
  expect(stored.elements.find((element) => element.type === 'image')?.fileId).toBe(fileId)
  const image = await page.request.get(`/api/v1/attachments/${reference.attachmentId}/content`)
  expect(image.ok()).toBe(true)
  expect(image.headers()['content-type']).toContain('image/png')

  // Katherine's client loads it by its URL.
  await expect
    .poll(() =>
      other.page.evaluate((id) => Boolean(window.synaWhiteboard?.getFiles()[id]?.dataURL), fileId),
    )
    .toBe(true)
  await waitSaved(page)
  await other.context.close()
})

test('a viewer looks at the board but cannot change it', async ({ browser }) => {
  const reader = await openAs(browser, dorothy)
  await expect(reader.page.getByText('View only', { exact: true })).toBeVisible()
  await expect(reader.page.getByRole('textbox', { name: 'Title' })).toHaveCount(0)
  await expect(reader.page.getByRole('heading', { name: 'Launch plan' })).toBeVisible()
  await expect(reader.page.getByRole('button', { name: /Confidentiality level/ })).toHaveCount(0)
  await expect.poll(async () => live(await sceneOf(reader.page)).length).toBe(3)

  await draw(reader.page, 'r', [100, 100], [200, 200])
  await reader.page.keyboard.press('ControlOrMeta+a')
  await reader.page.keyboard.press('Delete')
  await reader.page.waitForTimeout(500)
  expect(live(await sceneOf(reader.page))).toHaveLength(3)
  expect((await storedScene(page)).elements).toHaveLength(3)

  await reader.page.getByRole('button', { name: 'Whiteboard actions' }).click()
  await expect(reader.page.getByRole('menuitem', { name: 'Download as PNG' })).toBeVisible()
  await expect(reader.page.getByRole('menuitem', { name: 'Move to trash' })).toHaveCount(0)
  await reader.page.keyboard.press('Escape')
  await reader.context.close()
})

test('the level changes after a preview of who gains and loses access', async () => {
  await openBoard(page)
  await page.getByRole('button', { name: /Confidentiality level: Internal/ }).click()
  const dialog = page.getByRole('dialog', { name: 'Confidentiality level' })

  await dialog.getByRole('radio', { name: /Confidential/ }).check()
  await expect(
    dialog.getByText('1 person will no longer be able to open this whiteboard'),
  ).toBeVisible()
  await expect(dialog.getByText(dorothy.name)).toBeVisible()
  await expect(dialog.getByText('Its image changes to this level too.')).toBeVisible()
  await dialog.getByRole('button', { name: 'Change level' }).click()
  await expect(dialog).toBeHidden()
  await expect(
    page.getByRole('button', { name: /Confidentiality level: Confidential/ }),
  ).toBeVisible()

  // Lowering lets Dorothy back in, and has to be confirmed.
  await page.getByRole('button', { name: /Confidentiality level: Confidential/ }).click()
  await dialog.getByRole('radio', { name: /Internal/ }).check()
  await expect(dialog.getByText('1 person will be able to open this whiteboard')).toBeVisible()
  const submit = dialog.getByRole('button', { name: 'Change level' })
  await expect(submit).toBeDisabled()
  await dialog.getByRole('checkbox', { name: /I understand that 1 more person/ }).check()
  await submit.click()
  await expect(page.getByRole('button', { name: /Confidentiality level: Internal/ })).toBeVisible()
})

test('a viewer who loses access is told so at once', async ({ browser }) => {
  const reader = await openAs(browser, dorothy)
  await expect.poll(async () => live(await sceneOf(reader.page)).length).toBe(3)

  await openBoard(page)
  await page.getByRole('button', { name: /Confidentiality level: Internal/ }).click()
  const dialog = page.getByRole('dialog', { name: 'Confidentiality level' })
  await dialog.getByRole('radio', { name: /Restricted/ }).check()
  await expect(dialog.getByText(dorothy.name)).toBeVisible()
  await dialog.getByRole('button', { name: 'Change level' }).click()

  await expect(reader.page.getByText('You no longer have access to this whiteboard')).toBeVisible()
  await expect(reader.page.getByRole('link', { name: 'Back to the project' })).toBeVisible()
  await expect(reader.page.getByText('Launch plan', { exact: true })).toHaveCount(0)
  await expect(reader.page.locator('.excalidraw .interactive')).toHaveCount(0)
  await reader.context.close()

  await page.getByRole('button', { name: /Confidentiality level: Restricted/ }).click()
  await dialog.getByRole('radio', { name: /Internal/ }).check()
  await dialog.getByRole('checkbox', { name: /I understand/ }).check()
  await dialog.getByRole('button', { name: 'Change level' }).click()
  await expect(page.getByRole('button', { name: /Confidentiality level: Internal/ })).toBeVisible()
})

test('the project shows a preview of the board', async () => {
  await page.goto(projectPath)
  const card = page.getByRole('link', { name: /Launch plan/ }).filter({ has: page.locator('img') })
  await expect(card.getByRole('img', { name: 'Preview of Launch plan' })).toBeVisible({
    timeout: 15_000,
  })
})

test('opening a board with a missing preview uploads one without an edit', async () => {
  const metadata = `**/api/v1/whiteboards/${boardId}`
  // Simulate missing metadata even if the background worker has already made a preview.
  await page.route(metadata, async (route) => {
    const response = await route.fetch()
    await route.fulfill({ response, json: { ...(await response.json()), has_preview: false } })
  })
  try {
    const uploaded = page.waitForResponse(
      (response) =>
        response.request().method() === 'PUT' &&
        new URL(response.url()).pathname === `/api/v1/whiteboards/${boardId}/preview`,
      { timeout: 15_000 },
    )
    await openBoard(page)
    expect((await uploaded).status()).toBe(204)
  } finally {
    await page.unroute(metadata)
  }
})

test('leaving the board and coming straight back shows the drawing at once', async () => {
  await openBoard(page)
  await expect.poll(async () => live(await sceneOf(page)).length).toBe(3)
  // Back within a second: the same connection serves the board again.
  await page
    .getByRole('navigation', { name: 'Breadcrumb' })
    .getByRole('link', { name: 'Orbit' })
    .click()
  await expect(page).toHaveURL(new RegExp(`${projectPath}$`))
  await page.goBack()
  await expect.poll(async () => live(await sceneOf(page)).length).toBe(3)
})

test('move a board to the trash, undo, then restore it from the trash', async () => {
  await openBoard(page)
  await page.getByRole('button', { name: 'Whiteboard actions' }).click()
  await page.getByRole('menuitem', { name: 'Move to trash' }).click()
  await expect(page).toHaveURL(new RegExp(`${projectPath}$`))
  await page.getByRole('button', { name: 'Undo' }).click()
  await expect(page).toHaveURL(boardUrl)
  await expect.poll(async () => live(await sceneOf(page)).length).toBe(3)

  await page.getByRole('button', { name: 'Whiteboard actions' }).click()
  await page.getByRole('menuitem', { name: 'Move to trash' }).click()
  await expect(page).toHaveURL(new RegExp(`${projectPath}$`))
  const tree = page.getByRole('complementary', { name: 'Workspace' })
  await expect(tree.getByRole('link', { name: 'Launch plan' })).toHaveCount(0)

  await page.goto(`${projectPath}/trash`)
  await expect(page.getByRole('listitem').filter({ hasText: 'Launch plan' })).toContainText(
    'Whiteboard',
  )
  await page.getByRole('button', { name: 'Restore Launch plan' }).click()
  await expect(page.getByRole('heading', { name: 'The trash is empty' })).toBeVisible()
  await expect(tree.getByRole('link', { name: 'Launch plan' })).toBeVisible()
})

test('an admin deletes a trashed board for good', async () => {
  await page.goto(projectPath)
  await page.getByRole('button', { name: 'New', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Whiteboard', exact: true }).click()
  await expect(page.getByRole('textbox', { name: 'Title' })).toBeFocused()
  await page.keyboard.type('Scratch board')
  await page.keyboard.press('Enter')
  const tree = page.getByRole('complementary', { name: 'Workspace' })
  await expect(tree.getByRole('link', { name: 'Scratch board' })).toBeVisible()

  // From the sidebar row this time.
  await tree.getByRole('link', { name: 'Scratch board' }).hover()
  await tree.getByRole('button', { name: 'Actions for Scratch board' }).click()
  await page.getByRole('menuitem', { name: 'Move to trash' }).click()
  await expect(tree.getByRole('link', { name: 'Scratch board' })).toHaveCount(0)

  await page.goto(`${projectPath}/trash`)
  await page.getByRole('button', { name: 'Delete Scratch board for good' }).click()
  const dialog = page.getByRole('dialog', { name: 'Delete “Scratch board” for good?' })
  await expect(dialog).toContainText('images uploaded for it')
  await dialog.getByRole('button', { name: 'Delete for good' }).click()
  await expect(page.getByRole('heading', { name: 'The trash is empty' })).toBeVisible()
})

test('a whiteboard nested under a page shows in the tree as a leaf that moves like a page', async () => {
  const parent = await (
    await adaContext.request.post(`/api/v1/projects/${projectId}/pages`, {
      data: { title: 'Mission notes', kind: 'doc', level_rank: INTERNAL },
    })
  ).json()
  const nested = await (
    await adaContext.request.post(`/api/v1/projects/${projectId}/whiteboards`, {
      data: { title: 'Orbit sketch', parent_page_id: parent.id },
    })
  ).json()

  await page.goto(`${projectPath}/pages/${parent.id}`)
  const tree = page.getByRole('complementary', { name: 'Workspace' })
  await tree.getByRole('button', { name: 'Expand Mission notes' }).click()
  const leaf = tree.getByRole('link', { name: 'Orbit sketch' })
  await expect(leaf).toHaveAttribute('href', `${projectPath}/whiteboards/${nested.id}`)
  // A leaf: nothing goes inside it, but it is dragged and has the actions of a row.
  await expect(leaf).toHaveAttribute('draggable', 'true')
  await expect(tree.getByRole('button', { name: 'Expand Orbit sketch' })).toHaveCount(0)
  await leaf.hover()
  await expect(tree.getByRole('button', { name: 'Actions for Orbit sketch' })).toBeVisible()

  await leaf.click()
  await expect(page).toHaveURL(`${projectPath}/whiteboards/${nested.id}`)
  await expect(page.getByRole('textbox', { name: 'Title' })).toHaveValue('Orbit sketch')
})
