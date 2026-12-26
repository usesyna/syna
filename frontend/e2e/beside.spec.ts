import { expect, test } from '@playwright/test'
import type { APIRequestContext, FrameLocator, Page, TestInfo } from '@playwright/test'
import { addMember, attemptSuffix, createWorkspace, signedIn, signInAdmin } from './support'

// Two halves of the window, each the whole app: a page, a row, a database or a conversation.

async function create<T>(request: APIRequestContext, path: string, data: object) {
  const response = await request.post(`/api/v1/${path}`, { data })
  expect(response.ok(), await response.text()).toBe(true)
  return (await response.json()) as T
}

const beside = (page: Page) => page.frameLocator('iframe[name="syna-beside"]')
const editor = (half: Page | FrameLocator) => half.locator('.bn-editor')
const UNDO = 'ControlOrMeta+z'

async function start(page: Page, testInfo: TestInfo) {
  await page.setViewportSize({ width: 1440, height: 900 })
  const { request } = page
  await signInAdmin(request)
  const slug = `beside${testInfo.line}${attemptSuffix(testInfo)}`
  const workspace = await createWorkspace(request, 'Beside Lab', slug)
  const project = await create<{ id: string; slug: string; workspace_id: string }>(
    request,
    `workspaces/${workspace.id}/projects`,
    { name: 'Launch', visibility: 'workspace', default_level_rank: 10, fact_review_mode: 'auto' },
  )
  const at = (id: string) => `/w/${slug}/p/${project.slug}/pages/${id}`
  const write = async (title: string) => {
    const made = await create<{ id: string; version: number }>(
      request,
      `projects/${project.id}/pages`,
      { title },
    )
    const written = await request.put(`/api/v1/pages/${made.id}/content`, {
      data: { base_version: made.version, text: `${title} starts here.` },
    })
    expect(written.ok()).toBe(true)
    return made.id
  }
  return { request, project, at, plan: await write('Plan'), notes: await write('Notes') }
}

/** Opens a page of the sidebar beside, from its menu. */
async function openFromMenu(page: Page, title: string) {
  const row = page.getByRole('complementary').getByRole('link', { name: title, exact: true })
  await row.hover()
  await page.getByRole('button', { name: `Actions for ${title}` }).click()
  await page.getByRole('menuitem', { name: 'Open beside' }).click()
  await expect(beside(page).getByText(`${title} starts here.`)).toBeVisible()
}

test('two editors side by side keep their own text and undo', async ({ page }, testInfo) => {
  const { at, plan, notes } = await start(page, testInfo)
  await page.goto(at(plan))
  await expect(editor(page).getByText('Plan starts here.')).toBeVisible()
  await openFromMenu(page, 'Notes')

  await editor(page).getByText('Plan starts here.').click()
  await page.keyboard.press('End')
  await page.keyboard.type(' Left words.')
  await editor(beside(page)).getByText('Notes starts here.').click()
  await page.keyboard.press('End')
  await page.keyboard.type(' Right words.')
  await expect(editor(page)).toContainText('Left words.')
  await expect(editor(beside(page))).toContainText('Right words.')

  // Undo beside leaves the first half alone, and the other way round.
  await page.keyboard.press(UNDO)
  await expect(editor(beside(page))).not.toContainText('Right words.')
  await expect(editor(page)).toContainText('Left words.')
  await page.keyboard.press('ControlOrMeta+Shift+z')
  await expect(editor(beside(page))).toContainText('Right words.')

  // Undo and redo move the caret: put it back at the end of the line.
  await page.keyboard.press('End')

  // F6 crosses over, to the place the keyboard was in.
  await page.keyboard.press('F6')
  await page.keyboard.type(' More.')
  await expect(editor(page)).toContainText('Left words. More.')
  await page.keyboard.press(UNDO)
  await expect(editor(page)).not.toContainText('More.')
  await expect(editor(beside(page))).toContainText('Right words.')
  await page.keyboard.press('F6')
  await page.keyboard.type(' Last words.')

  // Closing right after typing loses nothing.
  await beside(page).getByRole('button', { name: 'Close this half' }).click()
  await expect(page.locator('iframe[name="syna-beside"]')).toHaveCount(0)
  await expect(editor(page)).toContainText('Left words.')
  await page.goto(at(notes))
  await expect(editor(page)).toContainText('Notes starts here. Right words. Last words.')
})

test('the halves are resized, swapped, kept on reload and closed', async ({ page }, testInfo) => {
  const { at, plan, notes } = await start(page, testInfo)
  await page.goto(at(plan))
  await expect(editor(page).getByText('Plan starts here.')).toBeVisible()
  await page
    .getByRole('complementary')
    .getByRole('link', { name: 'Notes', exact: true })
    .click({ modifiers: ['Alt'] })
  await expect(beside(page).getByText('Notes starts here.')).toBeVisible()
  await expect(page).toHaveURL(new RegExp(plan))

  const sheet = page.locator('[data-shell-sheet]')
  const pane = page.locator('[data-beside]')
  const width = async () => (await pane.boundingBox())!.width
  const before = await width()
  const line = (await page.getByRole('separator', { name: 'Width of the halves' }).boundingBox())!
  await page.mouse.move(line.x + line.width / 2, line.y + 300)
  await page.mouse.down()
  await page.mouse.move(line.x + 150, line.y + 300, { steps: 8 })
  await page.mouse.up()
  expect(before - (await width())).toBeGreaterThan(100)
  // No half gets too narrow to read.
  await page.mouse.move((await pane.boundingBox())!.x - 4, 300)
  await page.mouse.down()
  await page.mouse.move(1435, 300, { steps: 8 })
  await page.mouse.up()
  expect(await width()).toBeGreaterThan(370)

  await beside(page).getByRole('button', { name: 'Swap the halves' }).click()
  const left = async () => (await pane.boundingBox())!.x < (await sheet.boundingBox())!.x
  await expect.poll(left).toBe(true)

  await page.reload()
  await expect(beside(page).getByText('Notes starts here.')).toBeVisible()
  await expect(editor(page).getByText('Plan starts here.')).toBeVisible()
  expect(await left()).toBe(true)

  // One half on a narrow window, both again when there is room.
  await page.setViewportSize({ width: 900, height: 900 })
  await expect(pane).toBeHidden()
  await expect(editor(page)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Swap the halves' })).toHaveCount(0)
  await page.setViewportSize({ width: 1440, height: 900 })
  await expect(beside(page).getByText('Notes starts here.')).toBeVisible()

  // Closing the first half leaves the other one as it is, in the whole window.
  await editor(page).getByText('Plan starts here.').click()
  await page.keyboard.press('End')
  await page.keyboard.type(' Left just now.')
  const right = editor(beside(page))
  await right.getByText('Notes starts here.').click()
  await page.keyboard.press('End')
  await page.keyboard.type(' To undo.')
  await sheet.getByRole('button', { name: 'Close this half' }).click()
  await expect(page).toHaveURL(new RegExp(notes))
  await expect(sheet).toBeHidden()
  await expect(beside(page).getByRole('button', { name: 'Close this half' })).toHaveCount(0)
  expect(await width()).toBeGreaterThan(1000)
  await expect(right).toContainText('To undo.')
  await page.keyboard.press(UNDO)
  await expect(right).not.toContainText('To undo.')
  await page.keyboard.type(' Kept.')

  // Going anywhere ends it: the app is one page again, and nothing is lost.
  const go = (title: string) =>
    page.getByRole('complementary').getByRole('link', { name: title, exact: true }).click()
  await go('Plan')
  await expect(editor(page)).toContainText('Left just now.')
  await expect(pane).toHaveCount(0)
  await page.goBack()
  await expect(editor(page)).toContainText('Notes starts here.')
  await expect(editor(page)).toContainText('Kept.')
  await page.reload()
  await expect(editor(page).getByText('Notes starts here.')).toBeVisible()
  await expect(pane).toHaveCount(0)
})

test('a row and a conversation open beside, and links cross over', async ({ page }, testInfo) => {
  const { request, project, at, notes } = await start(page, testInfo)
  const database = await create<{ id: string }>(request, `projects/${project.id}/databases`, {
    title: 'Tasks',
  })
  const row = await create<{ id: string }>(request, `databases/${database.id}/rows`, {
    title: 'Call the printer',
  })
  await create(request, `projects/${project.id}/channels`, { name: 'press' })
  await page.goto(at(database.id))
  const line = page.locator(`[data-database-row-id="${row.id}"]`)
  await line.locator('[data-col="0"]').hover()
  await line.getByRole('button', { name: 'Open', exact: true }).click({ modifiers: ['Alt'] })
  await expect(beside(page).locator('[data-shell-sheet]')).toContainText('Call the printer')
  await expect(page).toHaveURL(new RegExp(database.id))
  await expect(beside(page).getByRole('complementary')).toHaveCount(0)

  // A conversation takes the same half; from there, the same click opens in the first one.
  await page
    .getByRole('link', { name: /press/ })
    .first()
    .click({ modifiers: ['Alt'] })
  const sheet = beside(page).locator('[data-shell-sheet]')
  const composer = sheet.getByRole('textbox', { name: /Message #press/ })
  await composer.click()
  await page.keyboard.type(`${new URL(page.url()).origin}${at(notes)} `)
  await expect(composer).toContainText('/pages/')
  await composer.press('Enter')
  await sheet
    .getByRole('link', { name: /Notes/ })
    .first()
    .click({ modifiers: ['Alt'] })
  await expect(page).toHaveURL(new RegExp(notes))
  await expect(editor(page).getByText('Notes starts here.')).toBeVisible()
  await expect(composer).toBeVisible()
})

test('from the half that stayed, another page opens beside it again', async ({
  page,
}, testInfo) => {
  const { at, plan, notes } = await start(page, testInfo)
  await page.goto(at(plan))
  await expect(editor(page).getByText('Plan starts here.')).toBeVisible()
  await openFromMenu(page, 'Notes')
  const right = editor(beside(page))
  await right.getByText('Notes starts here.').click()
  await page.keyboard.press('End')
  await page.keyboard.type(' Still here.')
  const sheet = page.locator('[data-shell-sheet]')
  await sheet.getByRole('button', { name: 'Close this half' }).click()
  await expect(sheet).toBeHidden()
  await page
    .getByRole('complementary')
    .getByRole('link', { name: 'Plan', exact: true })
    .click({ modifiers: ['Alt'] })
  await expect(editor(page).getByText('Plan starts here.')).toBeVisible()
  await expect(page).toHaveURL(new RegExp(plan))
  await right.getByText('Notes starts here.').click()
  await page.keyboard.press(UNDO)
  await expect(right).not.toContainText('Still here.')
  await expect(page).not.toHaveURL(new RegExp(notes))
})

test('a conversation that waits for room marks nothing as read', async ({
  page,
  browser,
}, testInfo) => {
  const { request, project, at, plan } = await start(page, testInfo)
  const channel = await create<{ id: string }>(request, `projects/${project.id}/channels`, {
    name: 'news',
  })
  const bob = {
    name: 'Bob',
    email: `bob${testInfo.line}${testInfo.retry}@example.com`,
    password: 'difference-engine',
  }
  await addMember(request, browser, project.workspace_id, bob)
  const other = await signedIn(browser, bob)
  await create(other.request, `conversations/${channel.id}/join`, {})
  const say = (body: string) =>
    create(other.request, `conversations/${channel.id}/messages`, { body })
  const unread = async () => {
    const answer = await request.get(`/api/v1/conversations/${channel.id}`)
    return ((await answer.json()) as { membership: { unread_count: number } }).membership
      .unread_count
  }
  await page.goto(at(plan))
  await page
    .getByRole('link', { name: /news/ })
    .first()
    .click({ modifiers: ['Alt'] })
  await say('Seen at once')
  await expect(beside(page).getByText('Seen at once')).toBeVisible()
  await expect.poll(unread).toBe(0)

  await page.setViewportSize({ width: 900, height: 900 })
  await expect(page.locator('[data-beside]')).toBeHidden()
  await say('Nobody sees this')
  await page.waitForTimeout(3000)
  expect(await unread()).toBe(1)
  // Nor when it loads again behind the page.
  const read = page.waitForResponse((answer) => answer.url().includes(`${channel.id}/messages`))
  await page.frame({ name: 'syna-beside' })!.evaluate(() => {
    const url = new URL(window.location.href)
    url.searchParams.set('beside', '1')
    window.location.replace(url)
  })
  await read
  await page.waitForTimeout(3000)
  expect(await unread()).toBe(1)
  await page.setViewportSize({ width: 1440, height: 900 })
  await expect(beside(page).getByText('Nobody sees this')).toBeVisible()
  await expect.poll(unread).toBe(0)
  await other.close()
})

test('only the pages of the app may be framed, and only by itself', async ({ request }) => {
  const policy = async (path: string) =>
    (await request.get(path)).headers()['content-security-policy']
  expect(await policy('/w/lab/p/launch/pages/1?beside=1')).toBe("frame-ancestors 'self'")
  expect(await policy('/w/lab/p/launch/pages/1')).toBe("frame-ancestors 'none'")
  expect(await policy('/login?beside=1')).toBe("frame-ancestors 'none'")
  expect(await policy('/oauth/consent?beside=1')).toBe("frame-ancestors 'none'")
})
