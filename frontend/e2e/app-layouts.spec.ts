import { expect, test } from '@playwright/test'
import type { APIRequestContext, Page } from '@playwright/test'
import { addMember, createWorkspace, signInAdmin, watchConsole } from './support'

// The same page on a phone, a folding phone closed and open, a tablet and a desktop: which
// layout applies follows the room, and changing the room loses nothing that is on the screen.
test.use({
  permissions: ['microphone'],
  launchOptions: {
    args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'],
  },
})
test.describe.configure({ mode: 'serial' })

const CLOSED = { width: 466, height: 678 }
const OPEN = { width: 669, height: 951 }
const OPEN_SIDE = { width: 951, height: 669 }
const DESKTOP = { width: 1440, height: 900 }
const SIZES = [
  { width: 390, height: 844, layout: 'phone' },
  { ...CLOSED, layout: 'phone' },
  { ...OPEN, layout: 'narrow' },
  { width: 744, height: 1133, layout: 'narrow' },
  { ...OPEN_SIDE, layout: 'narrow' },
  { width: 1024, height: 1366, layout: 'full' },
  { ...DESKTOP, layout: 'full' },
]

let page: Page
let problems: string[]
let note: string
let harbour: string
let places: Record<
  'home' | 'inbox' | 'ask' | 'settings' | 'page' | 'database' | 'board' | 'chat' | 'row',
  string
>

async function create(request: APIRequestContext, path: string, data: object) {
  const response = await request.post(`/api/v1/${path}`, { data })
  expect(response.ok(), await response.text()).toBe(true)
  return (await response.json()) as { id: string; slug: string }
}

const crate = (n: number) => page.getByRole('log').getByText(`Crate number ${n}`, { exact: true })

// The buttons of a message leave when the list is drawn again under a pointer at rest.
const openThread = () =>
  expect(async () => {
    await page.mouse.move(0, 0)
    await crate(30).hover()
    await page.getByRole('button', { name: 'Reply in thread' }).last().click({ timeout: 2000 })
  }).toPass()

test.beforeAll(async ({ browser }) => {
  page = await browser.newPage()
  const { request } = page.context()
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Harbour', 'harbour')
  harbour = workspace.id
  const project = await create(request, `workspaces/${workspace.id}/projects`, {
    name: 'Waterfront',
    visibility: 'workspace',
    default_level_rank: 10,
    fact_review_mode: 'auto',
  })
  const base = `/w/harbour/p/${project.slug}`
  const guide = await create(request, `projects/${project.id}/pages`, { title: 'Harbour guide' })
  const database = await create(request, `projects/${project.id}/databases`, { title: 'Suppliers' })
  for (const name of ['City', 'Contact', 'Phone', 'Notes'])
    await create(request, `databases/${database.id}/properties`, { name, type: 'text' })
  const row = await create(request, `databases/${database.id}/rows`, { title: 'Calder Glass' })
  await create(request, `projects/${project.id}/pages`, { title: 'Tide tables' })
  const memory = await create(request, 'memory/items', {
    kind: 'note',
    project_id: project.id,
    title: 'Berths for visitors',
    body: 'Berth four',
  })
  note = memory.id
  const board = await create(request, `projects/${project.id}/whiteboards`, { title: 'Quay plan' })
  const channel = await create(request, `projects/${project.id}/channels`, { name: 'quay' })
  for (let n = 1; n <= 30; n++)
    await create(request, `conversations/${channel.id}/messages`, {
      body: `Crate number ${n}`,
    })
  places = {
    home: '/w/harbour',
    inbox: '/w/harbour/inbox',
    ask: '/w/harbour/ask',
    settings: '/settings/you/profile',
    page: `${base}/pages/${guide.id}`,
    database: `${base}/pages/${database.id}`,
    board: `${base}/whiteboards/${board.id}`,
    row: `${base}/pages/${row.id}`,
    chat: `/messages/${channel.id}`,
  }
})

test.beforeEach(() => {
  problems = watchConsole(page)
})

test.afterEach(() => {
  expect(problems).toEqual([])
})

test.afterAll(async () => {
  await page.close()
})

for (const { layout, ...size } of SIZES) {
  test(`${size.width} by ${size.height} is the ${layout} layout, with no sideways scroll`, async () => {
    await page.setViewportSize(size)
    const bar = page.getByRole('navigation', { name: 'Main places' })
    for (const [name, path] of Object.entries(places)) {
      await page.goto(path)
      await expect(page.locator('main')).toBeVisible()
      await expect(page.locator('html')).toHaveAttribute('data-layout', layout)
      await expect(bar).toHaveCount(layout === 'phone' ? 1 : 0)
      const past = () =>
        page.evaluate(() =>
          Math.max(
            document.documentElement.scrollWidth - document.documentElement.clientWidth,
            ...Array.from(document.querySelectorAll('main'), (m) => m.scrollWidth - m.clientWidth),
          ),
        )
      await expect.poll(past, { message: `${name} scrolls sideways` }).toBeLessThanOrEqual(0)
    }
    // The list of conversations stays beside the open one where there is room.
    const list = page.getByRole('complementary', { name: 'All messages' })
    await expect(list).toBeVisible({ visible: layout === 'narrow' && size.width >= 900 })
  })
}

test('the strip opens the sidebar over the page', async () => {
  await page.setViewportSize(OPEN)
  await page.goto(places.home)
  await page.getByRole('button', { name: 'Open navigation' }).click()
  const drawer = page.getByRole('dialog', { name: 'Workspace' })
  await drawer.getByRole('link', { name: 'My tasks' }).click()
  await expect(drawer).toBeHidden()
  await expect(page).toHaveURL(/\/tasks/)
})

test('writing in a page goes on while the phone opens and closes', async () => {
  await page.setViewportSize(CLOSED)
  await page.goto(places.page)
  const editor = page.locator('.syna-editor [contenteditable="true"]').first()
  await editor.click()
  await page.keyboard.type('Timber arrives Friday')
  await editor.evaluate((node) => (node.dataset.same = 'yes'))
  for (let n = 0; n < ' Friday'.length; n++) await page.keyboard.press('ArrowLeft')
  for (const [size, word] of [
    [OPEN, ' early'],
    [OPEN_SIDE, ' this'],
    [DESKTOP, ' coming'],
    [CLOSED, ' on'],
  ] as const) {
    await page.setViewportSize(size)
    await expect(editor).toBeFocused()
    await page.keyboard.type(word)
  }
  await expect(editor).toHaveAttribute('data-same', 'yes')
  await expect(editor).toContainText('Timber arrives early this coming on Friday')
})

test('a half written message, its caret and the place in the list stay', async () => {
  await page.setViewportSize(CLOSED)
  await page.goto(places.chat)
  const box = page.getByRole('textbox', { name: /^Message/ })
  await box.click()
  await page.keyboard.type('Crane free')
  for (let n = 0; n < ' free'.length; n++) await page.keyboard.press('ArrowLeft')
  const caret = () => page.evaluate(() => getSelection()?.anchorOffset)
  await expect.poll(caret).toBe('Crane'.length)
  await expect(crate(30)).toBeInViewport()
  await box.evaluate((node) => (node.dataset.same = 'yes'))
  for (const size of [OPEN, OPEN_SIDE, DESKTOP, OPEN_SIDE, CLOSED]) {
    await page.setViewportSize(size)
    await expect(box).toBeFocused()
    expect(await caret()).toBe('Crane'.length)
    await expect(crate(30)).toBeInViewport()
  }
  await page.keyboard.type(' is')
  await expect(box).toHaveAttribute('data-same', 'yes')
  await expect(box).toHaveText('Crane is free')

  // Read further up, the messages on the screen stay there too.
  await crate(12).scrollIntoViewIfNeeded()
  await expect(crate(30)).not.toBeInViewport()
  for (const size of [OPEN, OPEN_SIDE, CLOSED]) {
    await page.setViewportSize(size)
    await expect(crate(12)).toBeInViewport()
  }
})

test('a reply in a thread stays when its panel becomes a sheet', async () => {
  await page.setViewportSize(DESKTOP)
  await page.goto(places.chat)
  await openThread()
  const thread = page.getByRole('complementary', { name: 'Thread' })
  const reply = thread.getByRole('textbox')
  await reply.click()
  await page.keyboard.type('On its way')
  const sheet = page.getByRole('dialog', { name: 'Thread' })
  for (const size of [OPEN_SIDE, OPEN, CLOSED]) {
    await page.setViewportSize(size)
    await expect(sheet.getByRole('textbox')).toHaveText('On its way')
    await expect(sheet.getByRole('textbox')).toBeFocused()
  }
  await page.setViewportSize(DESKTOP)
  await expect(reply).toBeFocused()
  await page.keyboard.type(' now')
  await expect(reply).toHaveText('On its way now')
})

test('an open dialog keeps what is written in it', async () => {
  await page.setViewportSize(OPEN)
  await page.goto('/w/harbour/projects')
  await page.getByRole('main').getByRole('button', { name: 'New project' }).click()
  const name = page.getByRole('dialog').getByRole('searchbox')
  await name.fill('Dry dock')
  for (const size of [CLOSED, OPEN_SIDE, DESKTOP]) {
    await page.setViewportSize(size)
    await expect(name).toHaveValue('Dry dock')
    await expect(name).toBeFocused()
  }
  await page.keyboard.press('Escape')
})

test('a voice message goes on recording', async () => {
  await page.setViewportSize(CLOSED)
  await page.goto(places.chat)
  await page.getByRole('button', { name: 'Record a voice message' }).click()
  const timer = page.getByRole('timer', { name: 'Recording' })
  const seconds = async () => Number((await timer.innerText()).split(':')[1])
  await expect.poll(seconds).toBeGreaterThan(0)
  for (const size of [OPEN, DESKTOP]) {
    const before = await seconds()
    await page.setViewportSize(size)
    expect(await seconds()).toBeGreaterThanOrEqual(before)
    await expect.poll(seconds).toBeGreaterThan(before)
  }
  await page.getByRole('button', { name: 'Finish the recording' }).click()
  await expect(page.getByText(/^Voice note, /)).toBeVisible()
})

test('a row open beside the table is the same one after folding', async () => {
  await page.setViewportSize(DESKTOP)
  await page.goto(places.database)
  await page.getByRole('button', { name: 'View settings' }).click()
  await page.getByText('Side panel', { exact: true }).click()
  await page.keyboard.press('Escape')
  const row = page.getByRole('row').filter({ hasText: 'Calder Glass' })
  await row.hover()
  await row.getByRole('button', { name: 'Open', exact: true }).click()
  const side = page.getByRole('complementary', { name: 'Open row' })
  const title = side.getByRole('textbox', { name: 'Title' })
  await title.fill('Calder Glass and sons')
  for (const size of [OPEN_SIDE, OPEN, CLOSED, DESKTOP]) {
    await page.setViewportSize(size)
    await expect(title).toHaveValue('Calder Glass and sons')
    await expect(title).toBeFocused()
  }
})

test('a message opened beside the list keeps its caret, and leaves the focus where it is', async () => {
  await page.setViewportSize(OPEN_SIDE)
  await page.goto(places.chat)
  const box = page.getByRole('textbox', { name: /^Message/ })
  await box.fill('Tide high')
  await box.press('End')
  for (let n = 0; n < ' high'.length; n++) await page.keyboard.press('ArrowLeft')
  for (const size of [DESKTOP, OPEN_SIDE, OPEN, DESKTOP]) {
    await page.setViewportSize(size)
    await page.waitForTimeout(100)
  }
  await page.keyboard.type(' is')
  await expect(box).toHaveText('Tide is high')

  await page.setViewportSize(OPEN_SIDE)
  await page.goto(places.chat)
  await expect(box).toBeVisible()
  const level = page.getByRole('main').getByRole('button').first()
  await level.focus()
  await page.setViewportSize(DESKTOP)
  await page.waitForTimeout(100)
  await expect(box).not.toBeFocused()
})

for (const place of ['ask', 'search']) {
  test(`a source being corrected beside ${place} stays while the screen folds`, async () => {
    await page.setViewportSize(OPEN_SIDE)
    await page.goto(`/w/harbour/${place}?item=${note}`)
    const source = page.getByRole('dialog').filter({ hasText: 'Berths for visitors' })
    await source.getByRole('button', { name: 'Edit', exact: true }).click()
    const text = page.getByRole('dialog', { name: 'Edit note' }).getByRole('textbox', {
      name: 'Text',
    })
    await text.fill('Berth four, after noon')
    for (const size of [CLOSED, OPEN, DESKTOP, OPEN_SIDE]) {
      await page.setViewportSize(size)
      await expect(text, `at ${size.width}`).toHaveValue('Berth four, after noon')
      await expect(text).toBeFocused()
    }
  })
}

test('a wide window with little height opens a thread as a sheet, and the halves wait', async () => {
  await page.setViewportSize(DESKTOP)
  await page.goto(places.chat)
  await openThread()
  await expect(page.getByRole('complementary', { name: 'Thread' })).toBeVisible()
  await page.setViewportSize({ width: 1440, height: 450 })
  const sheet = page.getByRole('dialog', { name: 'Thread' })
  await expect(sheet).toBeVisible()
  await expect(page.locator('[data-shell]')).toHaveCSS('grid-template-columns', '1440px')
  await page.setViewportSize(DESKTOP)
  await expect(page.getByRole('complementary', { name: 'Thread' })).toBeVisible()
  await page.goto(places.page)
  await page.getByRole('button', { name: 'Page actions' }).click()
  await page.getByRole('menuitem', { name: /beside/i }).click()
  const half = page.locator('iframe')
  await expect(half).toBeVisible()
  await page.setViewportSize({ width: 1440, height: 450 })
  await expect(half).toBeHidden()
  await expect(page.locator('[data-shell]')).toHaveCSS('grid-template-columns', '1440px')
  await page.setViewportSize(DESKTOP)
  await expect(half).toBeVisible()
  await page.evaluate(() => sessionStorage.clear())
})

test('what the sidebar opened stays while the sidebar changes place', async () => {
  await page.setViewportSize({ width: 1024, height: 768 })
  await page.goto(places.page)
  const tree = page.getByRole('complementary', { name: 'Workspace' })
  const open = async (place = tree) => {
    await place.getByRole('link', { name: 'Harbour guide' }).focus()
    await place.getByRole('button', { name: 'Actions for Harbour guide' }).click()
  }
  await open()
  await page.getByRole('menuitem', { name: 'Move to…' }).click()
  const move = page.getByRole('dialog', { name: 'Move “Harbour guide”' })
  const target = move.getByRole('radio', { name: 'Tide tables' })
  await target.check()
  for (const size of [OPEN_SIDE, CLOSED, DESKTOP]) {
    await page.setViewportSize(size)
    await expect(target).toBeChecked()
  }
  await page.keyboard.press('Escape')
  await expect(move).toBeHidden()

  // From the drawer too, where its menus do not close it.
  await page.setViewportSize(OPEN)
  await page.getByRole('button', { name: 'Open navigation' }).click()
  await open(page.getByRole('dialog', { name: 'Workspace' }))
  await page.getByRole('menuitem', { name: 'Move to…' }).click()
  await target.check()
  await page.setViewportSize(DESKTOP)
  await expect(target).toBeChecked()
  await page.keyboard.press('Escape')
  await expect(move).toBeHidden()

  // A menu closes with the button it hangs from, and does not come back.
  await open()
  await expect(page.getByRole('menu')).toBeVisible()
  await page.setViewportSize(OPEN)
  await expect(page.getByRole('menu')).toBeHidden()
  await page.setViewportSize(DESKTOP)
  await expect(tree.getByRole('link', { name: 'Harbour guide' })).toBeVisible()
  await expect(page.getByRole('menu')).toBeHidden()
})

test('the sidebar rests while it is away', async ({ browser }) => {
  // Someone to write to: the sidebar then asks who is there.
  const { request: api } = page.context()
  const ada = { name: 'Ada', email: 'ada@harbour.example', password: 'quayside-crane-lantern' }
  await addMember(api, browser, harbour, ada)
  const members = (await (await api.get(`/api/v1/workspaces/${harbour}/members`)).json()) as {
    user_id: string
    email: string
  }[]
  const direct = await create(api, `workspaces/${harbour}/direct-conversations`, {
    user_ids: [members.find((person) => person.email === ada.email)!.user_id],
  })
  await create(api, `conversations/${direct.id}/messages`, { body: 'Tide at noon' })

  let asked = 0
  page.on('request', (request) => (asked += request.url().endsWith('/presence') ? 1 : 0))
  const comeBack = async () => {
    const before = asked
    await page.evaluate(() => window.dispatchEvent(new Event('visibilitychange')))
    await page.waitForTimeout(500)
    return asked - before
  }
  await page.setViewportSize({ width: 1024, height: 768 })
  await page.goto('/w/harbour/tasks')
  await expect(page.getByRole('heading', { name: 'My tasks' }).first()).toBeVisible()
  const tree = page.getByRole('complementary', { name: 'Workspace' })
  await expect(tree.getByRole('link', { name: 'Ada' })).toBeVisible()
  await expect.poll(comeBack).toBe(1)

  await page.setViewportSize(OPEN)
  await expect(page.getByRole('button', { name: 'Open navigation' })).toBeVisible()
  expect(await comeBack()).toBe(0)
  await page.keyboard.press('c')
  await page.waitForTimeout(300)
  await expect(page.getByRole('dialog')).toHaveCount(0)

  await page.setViewportSize(DESKTOP)
  await expect.poll(comeBack).toBe(1)
  await page.keyboard.press('c')
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.keyboard.press('Escape')
})

test('the menus of the history of Ask open over it on a phone', async () => {
  await page.setViewportSize(CLOSED)
  await page.goto(places.ask)
  await page.getByRole('button', { name: 'History' }).click()
  const history = page.getByRole('dialog', { name: 'History' })
  await history.getByRole('button', { name: /^Workspace filter/ }).click()
  await page.getByRole('menuitemradio', { name: 'Harbour' }).click()
  await expect(history.getByRole('button', { name: /^Workspace filter: Harbour/ })).toBeVisible()
  await page.keyboard.press('Escape')
})

test('the account sheet stays open while the phone unfolds, and once closed is gone', async () => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto(places.home)
  await page.getByRole('button', { name: 'Open navigation' }).click()
  await page.getByRole('button', { name: /^Account menu:/ }).click()
  const sheet = page.getByRole('dialog', { name: 'Your account' })
  await expect(sheet).toBeVisible()
  await page.setViewportSize(OPEN)
  await expect(sheet).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(sheet).toBeHidden()
  await page.setViewportSize(CLOSED)
  await expect(page.getByRole('navigation', { name: 'Main places' })).toBeVisible()
  await expect(sheet).toBeHidden()
})

test('an icon being looked for stays while the phone opens', async () => {
  await page.setViewportSize(CLOSED)
  await page.goto(places.page)
  await page.getByRole('button', { name: 'Add icon' }).click()
  const search = page.getByRole('dialog', { name: 'Icon' }).getByRole('searchbox')
  await search.fill('anchor')
  for (const size of [OPEN, DESKTOP, CLOSED]) {
    await page.setViewportSize(size)
    await expect(search).toHaveValue('anchor')
  }
  await page.keyboard.press('Escape')
})

test('a comment half written stays when the margin has no more room for it', async () => {
  await page.setViewportSize(DESKTOP)
  await page.goto(places.page)
  const editor = page.locator('.syna-editor [contenteditable="true"]').first()
  await editor.click()
  await page.keyboard.type('Cranes stop at dusk')
  await page.keyboard.press('Shift+Home')
  await expect(page.getByRole('button', { name: 'Comment on the selection' })).toBeVisible()
  await page.keyboard.press('ControlOrMeta+Shift+m')
  const box = page.getByRole('textbox', { name: 'New comment' })
  await expect(box).toBeFocused()
  await page.keyboard.type('Also on')
  for (const size of [OPEN_SIDE, CLOSED, DESKTOP]) {
    await page.setViewportSize(size)
    await expect(box).toHaveText('Also on')
    await expect(box).toBeFocused()
  }
  await page.keyboard.type(' Sundays')
  await page.keyboard.press('Enter')

  const rail = page.getByRole('region', { name: 'Comments beside the text' })
  await editor.locator('[data-comment-thread]').last().click()
  const reply = rail.getByRole('textbox', { name: 'Reply' })
  await reply.click()
  await page.keyboard.type('Only in winter')
  await page.setViewportSize(OPEN_SIDE)
  await expect(reply).toBeHidden()
  // The same thread in the panel goes on with it, and so does the margin after.
  await editor.locator('[data-comment-thread]').last().click()
  const panel = page.getByRole('dialog', { name: 'Comments' })
  await expect(panel.getByRole('textbox', { name: 'Reply' })).toHaveText('Only in winter')
  await panel.getByRole('button', { name: 'Close comments' }).click()
  await page.setViewportSize(DESKTOP)
  await expect(reply).toHaveText('Only in winter')
})

test('a property being written stays when its panel goes above the text', async () => {
  await page.setViewportSize(DESKTOP)
  const id = places.database.split('/').at(-1)
  const beside = await page.request.patch(`/api/v1/databases/${id}`, {
    data: { page_layout: 'panel' },
  })
  expect(beside.ok(), await beside.text()).toBe(true)
  await page.goto(places.row)
  const panel = page.getByRole('complementary', { name: 'Properties' })
  await panel.getByRole('button', { name: 'City', exact: true }).click()
  await page.getByRole('textbox', { name: 'City' }).fill('Genoa')
  await page.setViewportSize(OPEN_SIDE)
  await expect(panel).toBeHidden()
  await expect(page.getByRole('button', { name: 'City', exact: true })).toHaveText('Genoa')
})

test('the frame keeps clear of the notch and of the home bar', async ({ browser }) => {
  const context = await browser.newContext({
    storageState: await page.context().storageState(),
    viewport: { width: 390, height: 844 },
    hasTouch: true,
    isMobile: true,
  })
  const phone = await context.newPage()
  const device = await context.newCDPSession(phone)
  await device.send('Emulation.setSafeAreaInsetsOverride', {
    insets: { top: 59, bottom: 34, left: 0, right: 0 },
  })
  await phone.goto(places.home)
  const menu = (await phone.getByRole('button', { name: 'Open navigation' }).boundingBox())!
  expect(menu.y).toBeGreaterThanOrEqual(59)
  expect(menu.height).toBeGreaterThanOrEqual(44)
  const home = (await phone
    .getByRole('navigation', { name: 'Main places' })
    .getByRole('link', { name: 'Home' })
    .boundingBox())!
  expect(home.y + home.height).toBeLessThanOrEqual(844 - 34 + 1)
  expect(home.height).toBeGreaterThanOrEqual(44)
  await context.close()
})
