import { expect, test } from '@playwright/test'
import type { APIRequestContext, BrowserContext, Locator, Page } from '@playwright/test'
import {
  ada,
  addMember,
  createWorkspace,
  fillSignIn,
  signedIn,
  signInAdmin,
  watchConsole,
} from './support'

// The main flows with a finger on the narrowest phone in use. The contexts of the helpers
// take these options too.
const WIDTH = 360
test.use({ viewport: { width: WIDTH, height: 740 }, hasTouch: true, isMobile: true })
test.describe.configure({ mode: 'serial' })

const grace = { name: 'Grace Hopper', email: 'grace@example.com', password: 'nanosecond-wire' }

let adaContext: BrowserContext
let graceContext: BrowserContext
let page: Page
let problems: string[]
let base: string
let ids: { workspace: string; page: string; database: string; channel: string }

async function create(request: APIRequestContext, path: string, data: object) {
  const response = await request.post(`/api/v1/${path}`, { data })
  expect(response.ok(), await response.text()).toBe(true)
  return (await response.json()) as { id: string; slug: string }
}

const bar = () => page.getByRole('navigation', { name: 'Main places' })

/** Nothing reaches past the sides of the screen, unless it scrolls in a box of its own. */
async function expectNoSidewaysScroll(where: string) {
  const width = () =>
    page.evaluate(() =>
      Math.max(
        document.documentElement.scrollWidth - document.documentElement.clientWidth,
        ...Array.from(document.querySelectorAll('main'), (main) => {
          return main.scrollWidth - main.clientWidth
        }),
      ),
    )
  await expect.poll(width, { message: `${where} scrolls sideways` }).toBeLessThanOrEqual(0)
}

async function longPress(target: Locator) {
  const box = (await target.boundingBox())!
  const touch = await page.context().newCDPSession(page)
  await touch.send('Input.dispatchTouchEvent', {
    type: 'touchStart',
    touchPoints: [{ x: box.x + box.width / 2, y: box.y + box.height / 2 }],
  })
  await expect(page.getByRole('dialog', { name: 'More actions' })).toBeVisible()
  await touch.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  await touch.detach()
}

test.beforeAll(async ({ browser }) => {
  adaContext = await browser.newContext()
  const { request } = adaContext
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Harbour', 'harbour')
  await addMember(request, browser, workspace.id, grace)
  const project = await create(request, `workspaces/${workspace.id}/projects`, {
    name: 'Waterfront',
    visibility: 'workspace',
    default_level_rank: 10,
    fact_review_mode: 'auto',
  })
  base = `/w/harbour/p/${project.slug}`
  const guide = await create(request, `projects/${project.id}/pages`, { title: 'Harbour guide' })
  const database = await create(request, `projects/${project.id}/databases`, { title: 'Suppliers' })
  await create(request, `databases/${database.id}/properties`, { name: 'City', type: 'text' })
  await create(request, `databases/${database.id}/rows`, { title: 'Calder Glass' })
  const channel = await create(request, `projects/${project.id}/channels`, { name: 'quay' })
  ids = { workspace: workspace.id, page: guide.id, database: database.id, channel: channel.id }

  graceContext = await signedIn(browser, grace)
  await create(graceContext.request, `conversations/${channel.id}/join`, {})
  await create(graceContext.request, `conversations/${channel.id}/messages`, {
    body: 'The crane is free after nine.',
  })
  const me = (await (await request.get('/api/v1/auth/me')).json()) as { user: { id: string } }
  const direct = await create(
    graceContext.request,
    `workspaces/${workspace.id}/direct-conversations`,
    { user_ids: [me.user.id] },
  )
  await create(graceContext.request, `conversations/${direct.id}/messages`, {
    body: 'Do you have a minute?',
  })
  await adaContext.clearCookies()
  page = await adaContext.newPage()
  problems = watchConsole(page)
})

test.afterAll(async () => {
  await adaContext.close()
  await graceContext.close()
})

test('signs in and finds the main places in the bottom bar', async () => {
  await page.goto('/login')
  await expectNoSidewaysScroll('sign in')
  await fillSignIn(page, ada)
  await expect(bar().getByRole('link', { name: 'Home' })).toHaveAttribute('aria-current', 'page')
  await expect(bar().getByRole('link', { name: /^Chat/ })).toContainText('2')
  const box = (await bar().boundingBox())!
  expect(box.y + box.height).toBeCloseTo(740, 0)

  // The name at the top opens the sidebar, which has everything else.
  await page.getByRole('button', { name: 'Open navigation' }).tap()
  const drawer = page.getByRole('dialog', { name: 'Workspace' })
  await expect(drawer.getByRole('link', { name: 'My tasks' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(drawer).toBeHidden()
})

test('opens a page and writes in it', async () => {
  await page.goto(`${base}/pages/${ids.page}`)
  const editor = page.locator('.syna-editor [contenteditable="true"]').first()
  await editor.tap()
  // The keyboard takes its part of the screen, and the bar leaves the rest to the text.
  await page.setViewportSize({ width: WIDTH, height: 440 })
  await expect(bar()).toBeHidden()
  const saved = page.getByText('Saved', { exact: true })
  await page.keyboard.type('Timber arrives on Friday.')
  await expect(saved).toBeVisible()
  await page.setViewportSize({ width: WIDTH, height: 740 })
  await expect(bar()).toBeVisible()
  await page.reload()
  await expect(editor).toContainText('Timber arrives on Friday.')
})

test('finds a page from Search', async () => {
  await bar().getByRole('link', { name: 'Search' }).tap()
  await page.getByRole('main').getByRole('searchbox').fill('harbour guide')
  await page
    .getByRole('main')
    .getByRole('link', { name: /Harbour guide/ })
    .first()
    .tap()
  await expect(page).toHaveURL(new RegExp(ids.page))
})

test('sends a message, and answers and reacts to one with a long press', async () => {
  await page.goto(`/messages/${ids.channel}`)
  const composer = page.getByRole('textbox', { name: /quay/ })
  await composer.tap()
  await page.keyboard.type('Thanks, booked.')
  await page.getByRole('button', { name: 'Send', exact: true }).tap()
  await expect(page.getByRole('article').filter({ hasText: 'Thanks, booked.' })).toBeVisible()
  // The composer ends where the bar begins.
  const field = (await composer.boundingBox())!
  expect(field.y + field.height).toBeLessThanOrEqual((await bar().boundingBox())!.y)

  const crane = page.getByRole('article').filter({ hasText: 'The crane is free' })
  const sheet = page.getByRole('dialog', { name: 'More actions' })
  await longPress(crane)
  await sheet.getByRole('button', { name: 'React with 👍' }).tap()
  await expect(sheet).toBeHidden()
  await expect(crane.getByRole('button', { name: /👍/ })).toBeVisible()

  // A tap shows a button for the same actions.
  await crane.getByText('The crane is free').tap()
  await crane.getByRole('button', { name: 'More actions' }).tap()
  await sheet.getByRole('button', { name: 'Reply in thread' }).tap()
  const thread = page.getByRole('dialog', { name: /Thread/ })
  await thread.getByRole('textbox').first().tap()
  await page.keyboard.type('Nine it is.')
  await thread.getByRole('button', { name: 'Send reply' }).tap()
  await expect(thread.getByRole('article').filter({ hasText: 'Nine it is.' })).toBeVisible()
  await thread.getByRole('button', { name: /^Close/ }).tap()
  await expect(thread).toBeHidden()
})

test('reads the notifications', async () => {
  const link = bar().getByRole('link', { name: /^Notifications/ })
  await expect(link).toContainText('1')
  await link.tap()
  await page
    .getByRole('main')
    .getByText(/Do you have a minute/)
    .tap()
  await expect(page.getByRole('article').filter({ hasText: 'Do you have a minute?' })).toBeVisible()
  await expect(link).not.toContainText('1')
})

test('opens a row of a database', async () => {
  await page.goto(`${base}/pages/${ids.database}`)
  await page.getByRole('button', { name: 'Open', exact: true }).first().tap()
  await expect(page.getByRole('textbox', { name: 'Title' })).toHaveValue('Calder Glass')
  await expectNoSidewaysScroll('row')
})

test('no main page scrolls sideways', async () => {
  test.slow()
  const places = {
    home: '/w/harbour',
    search: '/w/harbour/search?q=harbour',
    messages: '/messages',
    chat: `/messages/${ids.channel}`,
    notifications: '/w/harbour/notifications',
    inbox: '/w/harbour/inbox',
    tasks: '/w/harbour/tasks',
    ask: '/w/harbour/ask',
    projects: '/w/harbour/projects',
    project: base,
    page: `${base}/pages/${ids.page}`,
    database: `${base}/pages/${ids.database}`,
    files: `${base}/files`,
    settings: '/settings',
    profile: '/settings/you/profile',
    people: '/settings/w/harbour/people',
  }
  for (const [name, path] of Object.entries(places)) {
    await page.goto(path)
    await expect(bar()).toBeVisible()
    await expect(page.getByRole('main').locator('[aria-busy="true"]')).toHaveCount(0)
    await page.waitForLoadState('networkidle')
    await expectNoSidewaysScroll(name)
  }
  expect(problems).toEqual([])
})

test('a guest finds all their conversations behind Chat, as its count says', async ({
  browser,
}) => {
  const gil = { name: 'Gil Amelio', email: 'gil@example.com', password: 'harbour-guest-1' }
  const invited = await adaContext.request.post(`/api/v1/workspaces/${ids.workspace}/guests`, {
    data: { emails: [gil.email], conversation_ids: [ids.channel] },
  })
  expect(invited.ok(), await invited.text()).toBe(true)
  const { invites } = (await invited.json()) as { invites: { token: string }[] }
  const context = await browser.newContext()
  const { token } = invites[0]!
  await create(context.request, `auth/invites/${token}/accept`, {
    name: gil.name,
    password: gil.password,
  })
  const guest = await context.newPage()
  await guest.goto(`/w/harbour/c/${ids.channel}`)
  await expect(guest.getByText('The crane is free after nine.')).toBeVisible()
  await expect(
    guest.getByRole('navigation', { name: 'Main places' }).getByRole('link', { name: /^Chat/ }),
  ).toHaveAttribute('href', '/messages')
  await context.close()
})

test('a wide screen has no bottom bar', async ({ browser }) => {
  const context = await browser.newContext({
    viewport: { width: 1280, height: 720 },
    hasTouch: false,
    isMobile: false,
    storageState: await adaContext.storageState(),
  })
  const wide = await context.newPage()
  await wide.goto('/w/harbour')
  await expect(wide.getByRole('button', { name: /^Account menu:/ })).toBeVisible()
  await expect(wide.getByRole('navigation', { name: 'Main places' })).toHaveCount(0)
  await context.close()
})
