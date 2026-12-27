import { expect, test } from '@playwright/test'
import { deferred } from '../src/test-utils'
import type { Browser, BrowserContext, Locator, Page, WebSocketRoute } from '@playwright/test'
import { watchConsole } from './support'

// Must match e2e/stack.py and the first account of app.spec.ts.
const SETUP_TOKEN = 'e2e-setup-token'
const ada = { name: 'Ada Lovelace', email: 'ada@example.com', password: 'analytical-engine' }
// Accounts of their own, so that other stories can still invite theirs.
// Margaret writes with the highest clearance; Alan reads, up to Internal.
const grace = {
  name: 'Margaret Hamilton',
  email: 'hamilton@example.com',
  password: 'apollo-guidance',
}
const linus = { name: 'Alan Kay', email: 'kay@example.com', password: 'dynabook-1972' }

const INTERNAL = 10
const CONFIDENTIAL = 30

// The conversations story, in a workspace of its own created through the API.
test.describe.configure({ mode: 'serial' })

let workspaceId: string
let slug: string
let projectId: string
let projectSlug: string
let channelId: string
let adaContext: BrowserContext
let graceContext: BrowserContext
let ada1: Page
let grace1: Page
let adaConsole: string[]
let graceConsole: string[]

const PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==',
  'base64',
)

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
  person: { name: string; email: string; password: string },
  role: 'editor' | 'viewer',
  clearance: number,
) {
  const created = await admin.request.post(`/api/v1/workspaces/${workspaceId}/invites`, {
    data: { email: person.email, role, clearance_rank: clearance, projects: [] },
  })
  const context = await browser.newContext()
  if (created.ok()) {
    const { token } = (await created.json()) as { token: string }
    const accepted = await context.request.post(`/api/v1/auth/invites/${token}/accept`, {
      data: { name: person.name, password: person.password },
    })
    if (!accepted.ok()) {
      // An account from another story: the invitation is accepted by signing in.
      await context.request.post('/api/v1/auth/login', {
        data: { email: person.email, password: person.password },
      })
      await context.request.post(`/api/v1/auth/invites/${token}/accept`, { data: {} })
    }
  }
  await context.close()
}

/** The composer of the conversation (not the one of a thread). */
function composer(page: Page): Locator {
  return page.locator('section[aria-label] .syna-composer [contenteditable="true"]').first()
}

function sidebar(page: Page): Locator {
  return page.getByRole('complementary', { name: 'Workspace' })
}

function messages(page: Page): Locator {
  return page.getByRole('log').first()
}

async function send(page: Page, text: string) {
  await composer(page).click()
  await page.keyboard.type(text)
  await page.keyboard.press('Enter')
}

async function post(context: BrowserContext, conversation: string, body: string) {
  const response = await context.request.post(`/api/v1/conversations/${conversation}/messages`, {
    data: { body },
  })
  expect(response.ok()).toBe(true)
  return (await response.json()) as { id: string }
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
  const workspace = await (
    await adaContext.request.post('/api/v1/workspaces', { data: { name: 'Chat Lab' } })
  ).json()
  workspaceId = workspace.id
  slug = workspace.slug
  const project = await (
    await adaContext.request.post(`/api/v1/workspaces/${workspaceId}/projects`, {
      data: { name: 'Atlas', visibility: 'workspace', default_level_rank: INTERNAL },
    })
  ).json()
  projectId = project.id
  projectSlug = project.slug
  await invite(adaContext, browser, grace, 'editor', CONFIDENTIAL)
  await invite(adaContext, browser, linus, 'viewer', INTERNAL)
  graceContext = await signedIn(browser, grace)
  ada1 = await adaContext.newPage()
  grace1 = await graceContext.newPage()
  adaConsole = watchConsole(ada1)
  graceConsole = watchConsole(grace1)
})

test.afterAll(async () => {
  // Nothing the app reported in either browser, across the whole story.
  expect(adaConsole).toEqual([])
  expect(graceConsole).toEqual([])
  await adaContext?.close()
  await graceContext?.close()
})

test('first run explains conversations, then a channel is created and a post arrives live', async () => {
  await ada1.goto(`/w/${slug}/c`)
  await expect(ada1.getByRole('heading', { name: 'Talk next to the work' })).toBeVisible()
  await expect(ada1.getByText('What you write here becomes searchable knowledge')).toBeVisible()

  await ada1.getByRole('button', { name: 'New channel' }).click()
  const destination = ada1.getByRole('dialog', { name: 'Create something' })
  await expect(destination.getByRole('radio', { name: 'Chat Lab' })).toBeChecked()
  await destination.getByRole('button', { name: 'Continue' }).click()
  const dialog = ada1.getByRole('dialog', { name: 'New channel' })
  await dialog.getByRole('combobox', { name: 'Project' }).selectOption({ label: 'Atlas' })
  await dialog.getByRole('textbox', { name: 'Name' }).fill('launch')
  await expect(dialog.getByText('Everyone in Atlas up to Internal.')).toBeVisible()
  await dialog.getByRole('button', { name: 'Create channel' }).click()
  await expect(ada1).toHaveURL(/\/messages\/[0-9a-f-]{36}$/)
  channelId = new URL(ada1.url()).pathname.split('/').at(-1)!
  await expect(ada1.getByRole('heading', { name: '#launch' })).toBeVisible()

  // Margaret joins, then waits elsewhere in the app.
  expect((await graceContext.request.post(`/api/v1/conversations/${channelId}/join`)).ok()).toBe(
    true,
  )
  await grace1.goto(`/w/${slug}`)
  await grace1.getByRole('button', { name: 'Only Chat Lab', exact: true }).click()
  const row = sidebar(grace1).getByRole('link', { name: /^launch/ })
  await expect(row).toBeVisible()
  await expect(row).not.toHaveAccessibleName(/Unread/)

  await send(ada1, 'Hello from Ada, the launch is on Tuesday')
  await expect(messages(ada1)).toContainText('Hello from Ada, the launch is on Tuesday')
  // Live: bold and unread in Margaret's sidebar, without a reload.
  await expect(row).toHaveAccessibleName(/Unread/)
  await row.click()
  await expect(messages(grace1)).toContainText('Hello from Ada, the launch is on Tuesday')
  await expect(row).not.toHaveAccessibleName(/Unread/)
})

test('a mention shows as a count in the sidebar of the person mentioned', async () => {
  await grace1.goto(`/w/${slug}`)
  const row = sidebar(grace1).getByRole('link', { name: /^launch/ })
  await expect(row).toBeVisible()
  await composer(ada1).click()
  await ada1.keyboard.type('Can you check this @Marg')
  await ada1.getByRole('option', { name: /Margaret Hamilton/ }).click()
  await ada1.keyboard.type('please')
  await ada1.keyboard.press('Enter')
  await expect(messages(ada1).getByText('@Margaret Hamilton')).toBeVisible()
  await expect(row).toHaveAccessibleName(/1 waiting for you/)
})

test('a thread reply, a reaction, an edit and a deletion arrive live', async () => {
  await grace1.goto(`/w/${slug}/c/${channelId}`)
  const first = messages(grace1)
    .getByRole('article')
    .filter({ hasText: 'the launch is on Tuesday' })
  await first.hover()
  await first.getByRole('button', { name: 'Reply in thread' }).click()
  const thread = grace1.getByRole('complementary', { name: 'Thread' })
  await expect(thread).toBeVisible()
  await thread.locator('[contenteditable="true"]').click()
  await grace1.keyboard.type('I will prepare the notes')
  await grace1.keyboard.press('Enter')
  await expect(thread).toContainText('I will prepare the notes')
  await expect(messages(ada1).getByRole('button', { name: /1 reply/ })).toBeVisible()

  // A reaction from the toolbar.
  await first.hover()
  await first.getByRole('button', { name: /React with 👍/ }).click()
  const adaFirst = messages(ada1)
    .getByRole('article')
    .filter({ hasText: 'the launch is on Tuesday' })
  await expect(adaFirst.getByRole('button', { name: /👍️?, 1 reaction/ })).toBeVisible()

  // ↑ in an empty composer edits the last message.
  await composer(ada1).click()
  await ada1.keyboard.press('ArrowUp')
  const editing = messages(ada1).locator('.syna-composer [contenteditable="true"]')
  await expect(editing).toBeFocused()
  await ada1.keyboard.press('End')
  await ada1.keyboard.type(' today')
  await ada1.keyboard.press('Enter')
  await expect(messages(grace1).getByText('please today')).toBeVisible()
  await expect(messages(grace1).getByRole('button', { name: '(edited)' })).toBeVisible()

  const doomed = await post(adaContext, channelId, 'This one goes away')
  await expect(messages(grace1).getByText('This one goes away')).toBeVisible()
  const row = messages(ada1).getByRole('article').filter({ hasText: 'This one goes away' })
  await row.hover()
  await row.getByRole('button', { name: 'More actions' }).click()
  await ada1.getByRole('menuitem', { name: 'Delete' }).click()
  await ada1.getByRole('dialog').getByRole('button', { name: 'Delete' }).click()
  await expect(messages(grace1).getByText('This one goes away')).toHaveCount(0)
  expect(doomed.id).toBeTruthy()
})

test('typing shows on the other side', async () => {
  await composer(ada1).click()
  await ada1.keyboard.type('Typing something long')
  await expect(grace1.getByText('Ada Lovelace is typing')).toBeVisible()
  // The draft is kept; clear it for the next story.
  await ada1.keyboard.press('ControlOrMeta+a')
  await ada1.keyboard.press('Backspace')
})

test('a private channel is invisible to a non-member, also by its address', async ({ browser }) => {
  const created = await adaContext.request.post(`/api/v1/projects/${projectId}/channels`, {
    data: { name: 'secret-plans', is_private: true },
  })
  expect(created.ok()).toBe(true)
  const secret = (await created.json()) as { id: string }
  const linusContext = await signedIn(browser, linus)
  const page = await linusContext.newPage()
  await page.goto(`/w/${slug}/c`)
  await page.getByRole('button', { name: 'Browse channels' }).first().click()
  const dialog = page.getByRole('dialog', { name: 'Browse channels' })
  await expect(dialog.getByText('launch', { exact: true })).toBeVisible()
  await expect(dialog.getByText('secret-plans')).toHaveCount(0)
  await page.keyboard.press('Escape')
  await page.goto(`/w/${slug}/c/${secret.id}`)
  await expect(
    page.getByRole('heading', { name: 'It does not exist, or you cannot open it' }),
  ).toBeVisible()

  // A viewer previews a public channel, joins it and posts.
  await page.goto(`/w/${slug}/c/${channelId}`)
  await expect(page.getByText("You're previewing #launch")).toBeVisible()
  await page.getByRole('button', { name: 'Join', exact: true }).click()
  await send(page, 'A viewer says hello')
  await expect(messages(ada1).getByText('A viewer says hello')).toBeVisible()
  await linusContext.close()
})

test('a direct conversation between two people', async () => {
  await ada1.goto(`/w/${slug}/c/${channelId}`)
  await sidebar(ada1).getByRole('button', { name: 'New message' }).click()
  const dialog = ada1.getByRole('dialog', { name: 'New message' })
  await dialog.getByRole('searchbox', { name: 'To' }).fill('Margaret')
  await dialog.getByRole('option', { name: /Margaret Hamilton/ }).click()
  await dialog.getByRole('button', { name: 'Open conversation' }).click()
  await expect(ada1.getByRole('heading', { name: 'Margaret Hamilton', level: 1 })).toBeVisible()
  await send(ada1, 'Just between us')
  await grace1.goto(`/w/${slug}`)
  const row = sidebar(grace1).getByRole('link', { name: /^Ada Lovelace/ })
  await expect(row).toHaveAccessibleName(/1 waiting for you/)
  await row.click()
  await expect(messages(grace1).getByText('Just between us')).toBeVisible()
})

test('files are uploaded with the message and shown in it', async () => {
  await ada1.goto(`/w/${slug}/c/${channelId}`)
  await ada1.locator('section[aria-label] .syna-composer input[type=file]').setInputFiles([
    { name: 'pixel.png', mimeType: 'image/png', buffer: PNG },
    { name: 'notes.txt', mimeType: 'text/plain', buffer: Buffer.from('Launch notes') },
  ])
  const tray = ada1.getByRole('list', { name: 'Files to send' })
  await expect(tray.getByText('pixel.png')).toBeVisible()
  await expect(ada1.getByRole('button', { name: 'Send', exact: true })).toBeEnabled()
  await composer(ada1).click()
  await ada1.keyboard.type('Two files')
  await ada1.keyboard.press('Enter')
  const message = messages(ada1).getByRole('article').filter({ hasText: 'Two files' })
  await expect(message.getByRole('img', { name: 'pixel.png' })).toBeVisible()
  await expect(message.getByRole('link', { name: 'notes.txt' })).toBeVisible()
  await grace1.goto(`/w/${slug}/c/${channelId}`)
  await expect(
    messages(grace1)
      .getByRole('article')
      .filter({ hasText: 'Two files' })
      .getByRole('img', { name: 'pixel.png' }),
  ).toBeVisible()
})

test('older history loads upwards and the messages in view stay in place', async () => {
  // Writing the 65 messages one after the other takes most of the default time on a CI runner.
  test.slow()
  const created = await adaContext.request.post(`/api/v1/projects/${projectId}/channels`, {
    data: { name: 'history' },
  })
  expect(created.ok()).toBe(true)
  const { id: history } = (await created.json()) as { id: string }
  const ids: string[] = []
  // Leave a partial older page. Alternating authors keeps each person below the posting limit.
  for (let index = 1; index <= 65; index += 1) {
    const writer = index % 2 ? adaContext : graceContext
    ids.push((await post(writer, history, `History line ${index}`)).id)
  }
  expect(
    (await adaContext.request.post(`/api/v1/conversations/${history}/read`, { data: {} })).ok(),
  ).toBe(true)

  const olderPath = (url: URL) =>
    url.pathname.endsWith(`/conversations/${history}/messages`) && url.searchParams.has('before')
  const requested = deferred()
  const release = deferred()
  await ada1.route(olderPath, async (route) => {
    requested.resolve()
    await release.promise
    await route.continue()
  })

  const log = messages(ada1)
  const scroller = log.locator('xpath=..')
  await ada1.goto(`/w/${slug}/c/${history}`)
  await expect(log.getByText('History line 65', { exact: true })).toBeInViewport()
  await scroller.evaluate((element) => element.scrollTo(0, 450))
  try {
    await requested.promise
    // Read on while the page is on its way: the rows in view when it arrives are the ones kept.
    await scroller.evaluate((element) => element.scrollBy(0, 160))
    const before = await scroller.evaluate((element) => {
      const top = element.getBoundingClientRect().top
      const first = [...element.querySelectorAll('article[data-message-id]')].find(
        (row) => row.getBoundingClientRect().bottom > top + 1,
      )!
      return {
        id: first.getAttribute('data-message-id'),
        top: first.getBoundingClientRect().top,
        height: element.scrollHeight,
      }
    })
    const anchor = log.locator(`article[data-message-id="${before.id}"]`)
    release.resolve()
    await expect
      .poll(() => scroller.evaluate((element) => element.scrollHeight))
      .toBeGreaterThan(before.height)
    await expect(anchor).toBeInViewport()
    await expect
      .poll(async () => Math.abs((await anchor.boundingBox())!.y - before.top))
      .toBeLessThan(4)
  } finally {
    release.resolve()
    await ada1.unroute(olderPath)
  }

  // A wheel scroll hands control back to the reader after the prepend.
  await scroller.hover()
  await ada1.mouse.wheel(0, -10_000)
  await expect(log.getByText('History line 1', { exact: true })).toBeInViewport()

  // A link to an old message opens the conversation there.
  await ada1.goto(`/w/${slug}/c/${history}?message=${ids[4]}`)
  await expect(log.getByText('History line 5', { exact: true })).toBeInViewport()
})

test('after the stream drops, what was missed arrives without a reload', async () => {
  let blocked = false
  const sockets: WebSocketRoute[] = []
  await grace1.routeWebSocket(/\/api\/v1\/realtime(\?.*)?$/, (ws) => {
    if (blocked) {
      void ws.close({ code: 1011 })
      return
    }
    sockets.push(ws)
    ws.connectToServer()
  })
  await grace1.goto(`/w/${slug}/c/${channelId}`)
  await expect(messages(grace1).getByText('Two files')).toBeVisible()
  await expect.poll(() => sockets.length).toBeGreaterThan(0)

  blocked = true
  for (const socket of sockets) await socket.close({ code: 4000 })
  await post(adaContext, channelId, 'Sent while Margaret was away')
  await expect(grace1.getByText('Reconnecting')).toBeVisible()
  blocked = false
  await expect(messages(grace1).getByText('Sent while Margaret was away')).toBeVisible({
    timeout: 20_000,
  })
  await expect(grace1.getByText('Reconnecting')).toHaveCount(0)
})

test('a draft survives a reload and is marked in the sidebar', async () => {
  await ada1.goto(`/w/${slug}/c/${channelId}`)
  await composer(ada1).click()
  await ada1.keyboard.type('Half a thought')
  await ada1.waitForTimeout(600)
  await ada1.reload()
  await expect(composer(ada1)).toContainText('Half a thought')
  await ada1.goto(`/w/${slug}`)
  await ada1.getByRole('button', { name: 'Only Chat Lab', exact: true }).click()
  await expect(sidebar(ada1).getByRole('link', { name: /^launch.*Draft/ })).toBeVisible()
})

test('the name of the channel keeps its room in the top bar, next to a long topic', async () => {
  const topic = 'Dispatch 3.0, from the go/no-go to general availability, and the weeks after'
  const set = await adaContext.request.patch(`/api/v1/conversations/${channelId}`, {
    data: { topic },
  })
  expect(set.ok()).toBe(true)
  const name = ada1.getByRole('navigation', { name: 'Breadcrumb' }).locator('[aria-current=page]')
  for (const width of [1440, 1100, 1020, 900]) {
    await ada1.setViewportSize({ width, height: 800 })
    await ada1.goto(`/w/${slug}/c/${channelId}`)
    await expect(name).toHaveText('#launch')
    await expect(ada1.getByRole('button', { name: topic })).toBeAttached()
    // Not cut, not even by a fraction of a pixel (which already shows an ellipsis).
    const room = await name.evaluate((node) => {
      const range = document.createRange()
      range.selectNodeContents(node)
      const style = getComputedStyle(node)
      const inner =
        node.getBoundingClientRect().width -
        parseFloat(style.paddingLeft) -
        parseFloat(style.paddingRight)
      return inner - range.getBoundingClientRect().width
    })
    expect(room, `at ${width} px`).toBeGreaterThanOrEqual(0)
  }
  await ada1.setViewportSize({ width: 1280, height: 800 })
  await adaContext.request.patch(`/api/v1/conversations/${channelId}`, { data: { topic: null } })
})

test('on a phone: the list, the conversation and its thread, one after the other', async () => {
  await grace1.setViewportSize({ width: 390, height: 844 })
  await grace1.goto(`/w/${slug}/c`)
  await grace1.getByRole('link', { name: /#launch/ }).click()
  await expect(messages(grace1).getByText('Two files')).toBeVisible()
  await messages(grace1)
    .getByRole('button', { name: /1 reply/ })
    .click()
  // On a phone the thread rises as a sheet over the conversation.
  const thread = grace1.getByRole('dialog', { name: 'Thread' })
  await expect(thread).toContainText('I will prepare the notes')
  await thread.getByRole('button', { name: 'Close thread' }).click()
  await expect(thread).toBeHidden()
  await expect(messages(grace1).getByText('Two files')).toBeVisible()
  await grace1.setViewportSize({ width: 1280, height: 800 })
})

test('a conversation with many unread messages opens at the first of them', async ({ browser }) => {
  const created = await adaContext.request.post(`/api/v1/projects/${projectId}/channels`, {
    data: { name: 'backlog' },
  })
  expect(created.ok()).toBe(true)
  const backlog = ((await created.json()) as { id: string }).id
  // Two people share the writing, to stay under what each may post in a minute.
  const linusContext = await signedIn(browser, linus)
  const writers = [graceContext, linusContext]
  for (const writer of writers) {
    expect((await writer.request.post(`/api/v1/conversations/${backlog}/join`)).ok()).toBe(true)
  }
  for (let index = 1; index <= 24; index += 1) {
    await post(writers[index % 2]!, backlog, `Backlog line ${index} with a little more text`)
  }
  await linusContext.close()
  await ada1.goto(`/w/${slug}/c/${backlog}`)
  // The divider says where the news start, and the way to the latest stays in reach.
  await expect(ada1.getByRole('separator', { name: 'New messages from here' })).toBeVisible()
  await expect(messages(ada1).getByText('Backlog line 1 ', { exact: false }).first()).toBeVisible()
  const latest = ada1.getByRole('button', { name: /new messages?$|Jump to latest/ })
  await expect(latest).toBeVisible()
  await latest.click()
  await expect(messages(ada1).getByText('Backlog line 24 ', { exact: false })).toBeVisible()
  await expect(latest).toBeHidden()
})

test('whiteboards in messages are chips that open the board; unreadable ones stay restricted', async ({
  browser,
}) => {
  const board = async (title: string, level: number) =>
    (await (
      await adaContext.request.post(`/api/v1/projects/${projectId}/whiteboards`, {
        data: { title, level_rank: level },
      })
    ).json()) as { id: string }
  const open = await board('Rollout map', INTERNAL)
  const secret = await board('Layoff scenarios', CONFIDENTIAL)
  const origin = new URL(grace1.url()).origin
  await post(adaContext, channelId, `Map: [[whiteboard:${open.id}]]`)
  await post(adaContext, channelId, `Secret: [[whiteboard:${secret.id}]]`)
  await post(adaContext, channelId, `${origin}/w/${slug}/p/${projectSlug}/whiteboards/${open.id}`)

  await grace1.goto(`/w/${slug}/c/${channelId}`)
  const chips = messages(grace1).getByRole('link', { name: 'Rollout map' })
  await expect(chips).toHaveCount(2)
  await expect(chips.first()).toHaveAttribute('href', new RegExp(`/whiteboards/${open.id}$`))
  await expect(messages(grace1).getByRole('link', { name: 'Layoff scenarios' })).toBeVisible()

  const alan = await signedIn(browser, linus)
  const alanPage = await alan.newPage()
  await alanPage.goto(`/w/${slug}/c/${channelId}`)
  await expect(messages(alanPage).getByRole('link', { name: 'Rollout map' })).toHaveCount(2)
  await expect(messages(alanPage).getByText('Not available to you')).toBeVisible()
  await expect(messages(alanPage).getByText('Layoff scenarios')).toHaveCount(0)
  await alan.close()

  await chips.first().click()
  await expect(grace1).toHaveURL(new RegExp(`/p/${projectSlug}/whiteboards/${open.id}$`))
})

test('in Italian', async () => {
  await grace1.evaluate(() => localStorage.setItem('syna.language', 'it'))
  await grace1.goto(`/w/${slug}/c/${channelId}`)
  await expect(grace1.getByRole('textbox', { name: 'Scrivi in #launch' })).toBeVisible()
  await expect(grace1.getByText('per andare a capo')).toBeVisible()
  await expect(grace1.getByRole('heading', { name: 'Conversazioni' })).toBeVisible()
  await grace1.evaluate(() => localStorage.setItem('syna.language', 'en'))
})
