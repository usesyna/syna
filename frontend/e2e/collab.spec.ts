import { expect, test } from '@playwright/test'
import type { APIRequestContext, Browser, BrowserContext, Locator, Page } from '@playwright/test'
import { watchConsole } from './support'

// Must match e2e/stack.py and the first account of app.spec.ts.
const SETUP_TOKEN = 'e2e-setup-token'
const ada = { name: 'Ada Lovelace', email: 'ada@example.com', password: 'analytical-engine' }
// People of this story only: the other files invite their own.
const grace = {
  name: 'Grace Collab',
  email: 'grace.collab@example.com',
  password: 'compiler-first',
}
const linus = {
  name: 'Linus Reader',
  email: 'linus.collab@example.com',
  password: 'vitamin-c-daily',
}
const marie = { name: 'Marie Outside', email: 'marie.collab@example.com', password: 'radium-glow' }

const PUBLIC = 0
const INTERNAL = 10
const CONFIDENTIAL = 30
// Wide enough for the threads to sit beside the text.
const WIDE = { width: 1440, height: 900 }
const DOT_PNG =
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=='

test.describe.configure({ mode: 'serial' })

let workspaceId: string
let workspaceSlug: string
let projectId: string
let pageId: string
let subpageId: string
let pageUrl: string
let adaContext: BrowserContext
let page: Page
let branchThreadCreated = false

async function signedIn(browser: Browser, person: { email: string; password: string }) {
  const context = await browser.newContext({ viewport: WIDE })
  const response = await context.request.post('/api/v1/auth/login', {
    data: { email: person.email, password: person.password },
  })
  expect(response.ok()).toBe(true)
  return context
}

async function invite(
  person: { name: string; email: string; password: string },
  role: 'editor' | 'viewer',
  clearance: number,
  browser: Browser,
) {
  const created = await adaContext.request.post(`/api/v1/workspaces/${workspaceId}/invites`, {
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

function editor(target: Page): Locator {
  return target.locator('.bn-editor')
}

async function waitSaved(target: Page) {
  await expect(target.getByRole('status').filter({ hasText: /^Saved$/ })).toBeVisible({
    timeout: 15_000,
  })
}

/** Selects a passage of the text, as a person dragging over it would. */
async function selectText(target: Page, text: string) {
  await editor(target).click()
  await editor(target).evaluate((root, wanted) => {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const index = node.textContent?.indexOf(wanted) ?? -1
      if (index < 0) continue
      const range = document.createRange()
      range.setStart(node, index)
      range.setEnd(node, index + wanted.length)
      const selection = window.getSelection()!
      selection.removeAllRanges()
      selection.addRange(range)
      return
    }
    throw new Error(`Text not found: ${wanted}`)
  }, text)
}

/** Puts the caret right before a piece of text. */
async function caretBefore(target: Page, text: string) {
  await editor(target).evaluate((root, wanted) => {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const index = node.textContent?.indexOf(wanted) ?? -1
      if (index < 0) continue
      const range = document.createRange()
      range.setStart(node, index)
      range.collapse(true)
      const selection = window.getSelection()!
      selection.removeAllRanges()
      selection.addRange(range)
      return
    }
    throw new Error(`Text not found: ${wanted}`)
  }, text)
}

/** Publishes a page the way the dialog does: the preview first, then exactly what it showed. */
async function publishLink(request: APIRequestContext, id: string, extra: { expires_at?: string }) {
  const preview = await (
    await request.post(`/api/v1/pages/${id}/public-link/preview`, {
      data: { include_subpages: false },
    })
  ).json()
  return request.post(`/api/v1/pages/${id}/public-link`, {
    data: {
      include_subpages: false,
      confirm: true,
      page_ids: preview.page_ids,
      attachment_ids: preview.attachment_ids,
      level_rank: preview.level_rank,
      project_id: preview.project_id,
      ...extra,
    },
  })
}

function rail(target: Page): Locator {
  return target.getByRole('region', { name: 'Comments beside the text' })
}

async function openPanel(target: Page) {
  await target.getByRole('button', { name: /^Comments/ }).click()
  // Docked beside the page on wide screens, a floating sheet narrower.
  return target
    .getByRole('complementary', { name: 'Comments' })
    .or(target.getByRole('dialog', { name: 'Comments' }))
}

async function startBranchThread(target: Page) {
  await target.goto(pageUrl)
  await expect(editor(target)).toContainText('Freeze the branch')
  await selectText(target, 'Freeze the branch')
  await expect(target.getByRole('button', { name: 'Comment on the selection' })).toBeVisible()
  await target.keyboard.press('ControlOrMeta+Shift+m')
  await expect(target.getByRole('textbox', { name: 'New comment' })).toBeFocused()
  await target.keyboard.type('Which branch exactly?')
  await target.keyboard.press('Enter')
}

async function replyToBranchThread(target: Page) {
  await editor(target).locator('[data-comment-thread]').click()
  await rail(target).getByRole('textbox', { name: 'Reply' }).click()
  await target.keyboard.type('The release branch, cut on Wednesday.')
  await target.keyboard.press('Enter')
}

test.beforeAll(async ({ browser }) => {
  adaContext = await browser.newContext({ viewport: WIDE })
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
    await adaContext.request.post('/api/v1/workspaces', { data: { name: 'Collab Lab' } })
  ).json()
  workspaceId = workspace.id
  workspaceSlug = workspace.slug
  const settings = await adaContext.request.patch(`/api/v1/workspaces/${workspaceId}/settings`, {
    data: { public_links: 'editors' },
  })
  expect(settings.ok()).toBe(true)
  const project = await (
    await adaContext.request.post(`/api/v1/workspaces/${workspaceId}/projects`, {
      data: {
        name: 'Playbook',
        visibility: 'workspace',
        default_level_rank: INTERNAL,
        fact_review_mode: 'auto',
      },
    })
  ).json()
  projectId = project.id
  await invite(grace, 'editor', CONFIDENTIAL, browser)
  await invite(linus, 'viewer', INTERNAL, browser)
  await invite(marie, 'viewer', PUBLIC, browser)

  const created = await (
    await adaContext.request.post(`/api/v1/projects/${projectId}/pages`, {
      data: { title: 'Release checklist' },
    })
  ).json()
  pageId = created.id
  const written = await adaContext.request.put(`/api/v1/pages/${pageId}/content`, {
    data: {
      base_version: created.version,
      text: [
        'Freeze the branch on Thursday morning and tell the support team.',
        'Run the full regression suite before tagging the release.',
        'Publish the notes once the packages are live.',
      ].join('\n'),
    },
  })
  expect(written.ok()).toBe(true)
  const sub = await (
    await adaContext.request.post(`/api/v1/projects/${projectId}/pages`, {
      data: { title: 'Rollback plan', parent_id: pageId },
    })
  ).json()
  subpageId = sub.id
  const subWritten = await adaContext.request.put(`/api/v1/pages/${subpageId}/content`, {
    data: { base_version: sub.version, text: 'Revert the tag and redeploy the previous build.' },
  })
  expect(subWritten.ok()).toBe(true)
  pageUrl = `/w/${workspaceSlug}/p/${project.slug}/pages/${pageId}`
  page = await adaContext.newPage()
})

test.afterAll(async () => {
  await adaContext?.close()
})

test('comment on selected text, and a collaborator sees the highlight live', async ({
  browser,
}) => {
  // A reply reaches the other person at the next refresh of the threads, up to 10 seconds
  // later: with two people set up first, more than the default time on a CI runner.
  test.slow()
  const graceContext = await signedIn(browser, grace)
  const gracePage = await graceContext.newPage()
  await gracePage.goto(pageUrl)
  await expect(editor(gracePage)).toContainText('Freeze the branch')

  await startBranchThread(page)

  const anchor = editor(page).locator('[data-comment-thread]')
  await expect(anchor).toHaveText('Freeze the branch')
  await expect(rail(page)).toContainText('Which branch exactly?')
  await expect(page.getByRole('button', { name: 'Comments: 1 open thread' })).toBeVisible()

  // The other person gets the highlight and the thread without reloading.
  const theirs = editor(gracePage).locator('[data-comment-thread]')
  await expect(theirs).toHaveText('Freeze the branch')
  await expect(rail(gracePage)).toContainText('Which branch exactly?', { timeout: 15_000 })
  await expect
    .poll(() => theirs.evaluate((element) => getComputedStyle(element).cursor))
    .toBe('pointer')

  // Clicking the highlight opens the thread with its reply box.
  await replyToBranchThread(gracePage)
  await expect(rail(page)).toContainText('cut on Wednesday', { timeout: 15_000 })
  branchThreadCreated = true
  await graceContext.close()
})

test('reply, edit, delete with undo, resolve and reopen', async ({ browser }) => {
  // A line-filtered run skips the preceding test that opens this thread.
  if (!branchThreadCreated) {
    await startBranchThread(page)
    const graceContext = await signedIn(browser, grace)
    try {
      const gracePage = await graceContext.newPage()
      await gracePage.goto(pageUrl)
      await replyToBranchThread(gracePage)
      await expect(rail(gracePage)).toContainText('cut on Wednesday')
    } finally {
      await graceContext.close()
    }
  }
  await page.goto(pageUrl)
  const panel = await openPanel(page)
  const thread = panel.locator('[data-panel-thread]').first()
  await expect(thread).toContainText('Which branch exactly?')

  // Reply.
  await thread.getByRole('textbox', { name: 'Reply' }).click()
  await page.keyboard.type('Thanks, noted.')
  await page.keyboard.press('Enter')
  const mine = thread.getByRole('article', { name: `Comment by ${ada.name}` }).last()
  await expect(mine).toContainText('Thanks, noted.')

  // Edit: shown as edited.
  await mine.hover()
  await mine.getByRole('button', { name: 'More actions' }).click()
  await page.getByRole('menuitem', { name: 'Edit' }).click()
  const box = mine.getByRole('textbox', { name: 'Edit comment' })
  await expect(box).toBeFocused()
  await page.keyboard.press('ControlOrMeta+a')
  await page.keyboard.type('Thanks, noted for Thursday.')
  await page.keyboard.press('Enter')
  await expect(mine).toContainText('Thanks, noted for Thursday.')
  await expect(mine).toContainText('edited')

  // Delete, then undo: nothing is lost.
  await mine.hover()
  await mine.getByRole('button', { name: 'More actions' }).click()
  await page.getByRole('menuitem', { name: 'Delete comment' }).click()
  await expect(thread).not.toContainText('noted for Thursday')
  await page.getByRole('button', { name: 'Undo' }).click()
  await expect(thread).toContainText('noted for Thursday')

  // Delete for good: gone after the undo window, also after a reload.
  await mine.hover()
  await mine.getByRole('button', { name: 'More actions' }).click()
  await page.getByRole('menuitem', { name: 'Delete comment' }).click()
  await expect(thread).not.toContainText('noted for Thursday')
  await page.waitForTimeout(7_000)
  await page.reload()
  await expect(editor(page).locator('[data-comment-thread]')).toHaveText('Freeze the branch')
  const again = await openPanel(page)
  await expect(again.locator('[data-panel-thread]').first()).toContainText('cut on Wednesday')
  await expect(again).not.toContainText('noted for Thursday')

  // Resolve: the highlight goes, the thread waits under Resolved; reopen brings it back.
  await again.getByRole('button', { name: 'Resolve' }).first().click()
  await expect(page.getByText('Thread resolved', { exact: true })).toBeVisible()
  await expect(again.getByText('No open comments')).toBeVisible()
  await again.getByRole('radio', { name: /Resolved/ }).click()
  await again.getByRole('button', { name: 'Reopen' }).click()
  await again.getByRole('radio', { name: /Open/ }).click()
  await expect(again.locator('[data-panel-thread]').first()).toContainText('Which branch exactly?')
})

test('a thread follows edits around its text, and is kept when the text goes', async () => {
  await page.goto(pageUrl)
  await expect(editor(page).locator('[data-comment-thread]')).toHaveText('Freeze the branch')

  // Typing before the passage moves it, and the thread stays beside it.
  await editor(page).click()
  await caretBefore(page, 'Freeze the branch')
  await page.keyboard.type('First: ')
  await expect(editor(page)).toContainText('First: Freeze the branch')
  await expect(editor(page).locator('[data-comment-thread]')).toHaveText('Freeze the branch')
  await expect(rail(page)).toContainText('Which branch exactly?')

  // A second thread on the next line, then its text deleted: it is kept, marked as orphaned.
  await selectText(page, 'regression suite')
  // The selection toolbar shows once the editor has taken the selection.
  await expect(page.getByRole('button', { name: 'Comment on the selection' })).toBeVisible()
  await page.keyboard.press('ControlOrMeta+Shift+m')
  await expect(page.getByRole('textbox', { name: 'New comment' })).toBeFocused()
  await page.keyboard.type('Include the slow tests too.')
  await page.keyboard.press('Enter')
  await expect(rail(page)).toContainText('Include the slow tests too.')
  await selectText(page, 'regression suite')
  await expect(page.getByRole('button', { name: 'Comment on the selection' })).toBeVisible()
  await page.keyboard.press('Backspace')
  await expect(editor(page)).not.toContainText('regression suite')
  await expect(rail(page)).not.toContainText('Include the slow tests too.')
  await waitSaved(page)
  const panel = await openPanel(page)
  const orphan = panel.locator('[data-panel-thread]').filter({ hasText: 'slow tests' })
  await expect(orphan).toContainText('Its text was deleted')
  await expect(orphan).toContainText('regression suite')
})

test('a mention reaches a reader, and one who cannot read the page is flagged', async () => {
  await page.goto(pageUrl)
  const panel = await openPanel(page)
  const box = panel.getByRole('textbox', { name: 'Comment on the whole page' })
  await box.click()
  await page.keyboard.type('Please check this @Grace')
  await expect(panel.getByRole('option', { name: /Grace Collab/ })).toBeVisible()
  await page.keyboard.press('Enter')
  await page.keyboard.type('before Thursday, and @Mar')
  const outside = panel.getByRole('option', { name: /Marie Outside/ })
  await expect(outside).toContainText("Can't open this page")
  await page.keyboard.press('Enter')
  await expect(panel.getByText("can't open this page and won't be notified")).toBeVisible()
  await page.keyboard.press('Enter')

  const posted = panel.locator('[data-panel-thread]').filter({ hasText: 'Please check this' })
  await expect(posted).toContainText('@Grace Collab')
  await expect(posted).toContainText('@Marie Outside')
  await expect(page.getByText('Marie Outside was not notified', { exact: true })).toBeVisible()
  // On the whole page: listed first, above the threads in the text.
  await expect(panel.getByRole('heading', { name: 'On the whole page' })).toBeVisible()
})

test('a viewer reads and replies but cannot anchor; someone without access sees nothing', async ({
  browser,
}) => {
  const linusContext = await signedIn(browser, linus)
  const reader = await linusContext.newPage()
  await reader.goto(pageUrl)
  await expect(editor(reader)).toContainText('Freeze the branch')
  await expect(rail(reader)).toContainText('Which branch exactly?')
  await selectText(reader, 'Publish the notes')
  await expect(reader.getByRole('button', { name: 'Comment on the selection' })).toHaveCount(0)

  const panel = await openPanel(reader)
  const thread = panel.locator('[data-panel-thread]').filter({ hasText: 'Which branch' })
  await thread.getByRole('textbox', { name: 'Reply' }).click()
  await reader.keyboard.type('Reading along.')
  await reader.keyboard.press('Enter')
  await expect(thread).toContainText('Reading along.')
  await linusContext.close()

  // Marie's clearance is below the page: no page, no comments, no count.
  const marieContext = await signedIn(browser, marie)
  const outsider = await marieContext.newPage()
  await outsider.goto(pageUrl)
  await expect(outsider.getByRole('heading', { name: /isn.t available|can.t open/i })).toBeVisible()
  const threads = await marieContext.request.get(
    `/api/v1/comment-threads?target_type=page&target_id=${pageId}`,
  )
  expect(threads.status()).toBe(404)
  await marieContext.close()
})

test('share a page with its preview, read it without signing in, then stop sharing', async ({
  browser,
}) => {
  // An image in the page and a sub-page under it.
  await page.goto(pageUrl)
  await editor(page).click()
  await caretBefore(page, 'Publish the notes')
  await page.keyboard.press('ControlOrMeta+ArrowDown')
  await page.keyboard.press('End')
  // Waiting for the picker from before the menu, so that the browser reports it in time.
  const chooser = page.waitForEvent('filechooser')
  await page.keyboard.press('Enter')
  await page.keyboard.type('/image')
  await page.keyboard.press('Enter')
  await page.getByRole('button', { name: /Upload image/i }).click()
  await (
    await chooser
  ).setFiles({ name: 'dot.png', mimeType: 'image/png', buffer: Buffer.from(DOT_PNG, 'base64') })
  await expect(editor(page).locator('img[src*="/api/v1/attachments/"]')).toBeVisible()
  await waitSaved(page)

  await page.getByRole('button', { name: 'Share', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: 'Share', exact: true })
  await dialog.getByRole('tab', { name: 'On the web' }).click()
  await expect(
    dialog.getByText('Anyone with the link can read this page without signing in.'),
  ).toBeVisible()
  await expect(dialog).toContainText('Release checklist')
  await expect(dialog).toContainText('Internal')
  await expect(dialog).toContainText('1 file or image can be opened and downloaded')
  await dialog.getByRole('switch', { name: /Include sub-pages/ }).click()
  await expect(dialog).toContainText('and 1 sub-page')
  await dialog.getByRole('button', { name: 'Publish' }).click()
  await expect(dialog.getByText('Public.')).toBeVisible()
  const url = await dialog.getByRole('textbox', { name: 'Public link' }).inputValue()
  expect(url).toMatch(/\/share\/[A-Za-z0-9_-]+$/)
  await page.keyboard.press('Escape')
  await expect(page.getByRole('button', { name: 'Public', exact: true })).toBeVisible()

  // The look of the instance reaches the visitor with the page, not from the instance.
  const look = await adaContext.request.patch('/api/v1/instance/settings', {
    data: { palette: 'indigo' },
  })
  expect(look.ok()).toBeTruthy()

  // A fresh browser, no cookies: the page reads, with its image and its sub-page.
  const anonymous = await browser.newContext({ viewport: WIDE })
  const visitor = await anonymous.newPage()
  const calls: string[] = []
  const consoleProblems = watchConsole(visitor)
  visitor.on('request', (request) => {
    const path = new URL(request.url()).pathname
    if (path.startsWith('/api/')) calls.push(path)
  })
  await visitor.goto(new URL(url).pathname)
  await expect(visitor.getByRole('heading', { level: 1, name: 'Release checklist' })).toBeVisible()
  await expect(visitor).toHaveTitle('Release checklist')
  await expect(visitor.locator('meta[name="robots"]')).toHaveAttribute('content', /noindex/)
  await expect(visitor.locator('html')).toHaveAttribute('data-palette', 'indigo')
  await expect(visitor.getByText('First: Freeze the branch')).toBeVisible()
  const image = visitor.locator('main img')
  await expect(image).toHaveAttribute('src', /\/api\/v1\/public\/shares\/.+\/attachments\//)
  await expect
    .poll(() => image.evaluate((element: HTMLImageElement) => element.naturalWidth))
    .toBe(1)
  // Comments and their highlights never reach the public.
  await expect(visitor.locator('[data-comment-thread]')).toHaveCount(0)
  await expect(visitor.getByText('Which branch exactly?')).toHaveCount(0)
  await visitor.getByRole('link', { name: 'Rollback plan' }).first().click()
  await expect(visitor.getByRole('heading', { level: 1, name: 'Rollback plan' })).toBeVisible()
  await expect(visitor.getByText('Revert the tag')).toBeVisible()
  await expect(visitor.getByText('Published with Syna')).toBeVisible()
  // Only the public endpoints were asked: nothing that needs, or tells about, a session.
  expect(calls.length).toBeGreaterThan(0)
  expect(calls.filter((path) => !path.startsWith('/api/v1/public/'))).toEqual([])
  expect(consoleProblems).toEqual([])
  await adaContext.request.patch('/api/v1/instance/settings', { data: { palette: 'pine' } })

  // A sub-page added after publishing stays private until someone reviews it.
  const later = await (
    await adaContext.request.post(`/api/v1/projects/${projectId}/pages`, {
      data: { title: 'Comms plan', parent_id: pageId },
    })
  ).json()
  await visitor.goto(new URL(url).pathname)
  await expect(visitor.getByRole('heading', { level: 1, name: 'Release checklist' })).toBeVisible()
  await expect(visitor.getByRole('link', { name: 'Comms plan' })).toHaveCount(0)
  const hidden = await anonymous.request.get(
    `/api/v1/public/shares/${url.split('/share/')[1]}/pages/${later.id}`,
  )
  expect(hidden.status()).toBe(404)
  await page.getByRole('button', { name: 'Public', exact: true }).click()
  await expect(dialog.getByText('1 new sub-page is not public yet.')).toBeVisible()
  await dialog.getByRole('button', { name: 'Review and publish them' }).click()
  await expect(dialog.getByText('Publishing them makes this public:')).toBeVisible()
  await expect(dialog).toContainText('New to the link: 1 new sub-page.')
  await dialog.getByRole('button', { name: 'Publish them' }).click()
  await expect(page.getByText('Published', { exact: true })).toBeVisible()
  await expect(dialog.getByText('1 new sub-page is not public yet.')).toHaveCount(0)
  await dialog.getByRole('button', { name: 'Close' }).last().click()
  await expect(dialog).toHaveCount(0)
  await visitor.reload()
  await expect(visitor.getByRole('link', { name: 'Comms plan' }).first()).toBeVisible()

  // Stop sharing: the link dies at once.
  await page.getByRole('button', { name: 'Public', exact: true }).click()
  await dialog.getByRole('button', { name: 'Stop sharing' }).click()
  await page
    .getByRole('dialog', { name: 'Stop sharing this page?' })
    .getByRole('button', { name: 'Stop sharing' })
    .click()
  await expect(page.getByText('Sharing stopped', { exact: true })).toBeVisible()
  await visitor.goto(new URL(url).pathname)
  await expect(visitor.getByRole('heading', { name: "This page isn't available" })).toBeVisible()
  await anonymous.close()
})

test('the level dialog warns about a public link', async () => {
  const created = await publishLink(adaContext.request, pageId, {})
  expect(created.ok()).toBe(true)
  await page.goto(pageUrl)
  await page.getByRole('button', { name: /Confidentiality level: Internal/ }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('radio', { name: /Confidential/ }).click()
  await expect(dialog).toContainText('This page is public. Raising its level takes it off')
  await dialog.getByRole('button', { name: 'Cancel' }).click()

  // The admin list shows the link, and stops it.
  await page.goto(`/settings/w/${workspaceSlug}/sharing`)
  const row = page.locator('[data-line^="page:"]').filter({ hasText: 'Release checklist' })
  await expect(row).toContainText(/\d+ visits?, no expiry/)
  await row.getByRole('button', { name: /Release checklist/ }).click()
  await expect(row).toContainText(`Published by ${ada.name}`)
  // It is live, and the level is still the one before the question.
  await expect(row.getByRole('link', { name: 'Look at the page' })).toBeVisible()
  await expect(row).toContainText('Confidentiality level: Internal')
  await row.getByRole('button', { name: 'Take it off the web' }).click()
  await page
    .getByRole('dialog', { name: 'Take “Release checklist” off the web?' })
    .getByRole('button', { name: 'Take it off the web' })
    .click()
  await expect(page.locator('[data-line="ws.publicPages"]')).toContainText('None')
})

test('with the setting off, Share explains who can turn it on', async ({ browser }) => {
  await page.goto(`/settings/w/${workspaceSlug}/sharing?open=ws.publish`)
  const publish = page.locator('[data-line="ws.publish"]')
  await publish.getByRole('radio', { name: /^Nobody/ }).click()
  const question = page.getByRole('dialog', { name: 'Stop the public pages?' })
  await expect(question).toContainText('Every page and site that is on the web stops being visible')
  await question.getByRole('button', { name: 'Stop the links' }).click()
  await expect(publish.getByRole('status').first()).toContainText('Saved')
  await expect(publish).toContainText('Nobody')

  const graceContext = await signedIn(browser, grace)
  const editorPage = await graceContext.newPage()
  await editorPage.goto(pageUrl)
  await editorPage.getByRole('button', { name: 'Share', exact: true }).click()
  const dialog = editorPage.getByRole('dialog', { name: 'Share', exact: true })
  await dialog.getByRole('tab', { name: 'On the web' }).click()
  await expect(dialog).toContainText("You can't share this page on the web")
  await expect(dialog).toContainText('A workspace admin can turn them on')
  await expect(dialog.getByRole('button', { name: 'Publish' })).toHaveCount(0)
  await graceContext.close()

  await publish.getByRole('button', { name: /^Who can publish/ }).click()
  await publish.getByRole('radio', { name: /^Whoever can edit the page/ }).click()
  await expect(publish.getByRole('button', { name: /^Who can publish/ })).toContainText(
    'Whoever can edit the page',
  )
})

test('a link whose publisher can no longer publish is taken over by someone who can', async ({
  browser,
}) => {
  // Grace publishes, then loses the editor role: her link stops being served.
  const graceContext = await signedIn(browser, grace)
  const shared = await publishLink(graceContext.request, subpageId, {})
  expect(shared.ok()).toBe(true)
  const { link } = (await shared.json()) as { link: { url: string } }
  await graceContext.close()
  const members = await (
    await adaContext.request.get(`/api/v1/workspaces/${workspaceId}/members`)
  ).json()
  const graceId = members.find((member: { email: string }) => member.email === grace.email).user_id
  const demoted = await adaContext.request.patch(
    `/api/v1/workspaces/${workspaceId}/members/${graceId}`,
    { data: { role: 'viewer' } },
  )
  expect(demoted.ok()).toBe(true)

  const anonymous = await browser.newContext()
  const visitor = await anonymous.newPage()
  await visitor.goto(new URL(link.url).pathname)
  await expect(visitor.getByRole('heading', { name: "This page isn't available" })).toBeVisible()

  // Ada sees who confirmed it and why it is off, and takes it over after the preview.
  await page.goto(`${pageUrl.replace(pageId, subpageId)}`)
  await page.getByRole('button', { name: 'Share', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: 'Share', exact: true })
  await dialog.getByRole('tab', { name: 'On the web' }).click()
  await expect(dialog).toContainText(`${grace.name} confirmed this link and can no longer publish`)
  await expect(dialog.getByText('Taking over publishes this')).toBeVisible()
  await dialog.getByRole('button', { name: 'Take over this link' }).click()
  await expect(page.getByText('You now publish this page', { exact: true })).toBeVisible()
  await expect(dialog.getByText('Public.')).toBeVisible()
  await visitor.reload()
  await expect(visitor.getByRole('heading', { level: 1, name: 'Rollback plan' })).toBeVisible()
  await anonymous.close()

  await adaContext.request.patch(`/api/v1/workspaces/${workspaceId}/members/${graceId}`, {
    data: { role: 'editor' },
  })
  await adaContext.request.delete(`/api/v1/pages/${subpageId}/public-link`)
})

test('opening a private project to the workspace shows who gains access first', async () => {
  const created = await (
    await adaContext.request.post(`/api/v1/workspaces/${workspaceId}/projects`, {
      data: {
        name: 'Board notes',
        visibility: 'private',
        default_level_rank: INTERNAL,
        fact_review_mode: 'auto',
      },
    })
  ).json()
  // Without the confirmation the server refuses, with the same preview.
  const refused = await adaContext.request.patch(`/api/v1/projects/${created.id}`, {
    data: { visibility: 'workspace' },
  })
  expect(refused.status()).toBe(409)

  await page.goto(`/settings/w/${workspaceSlug}/p/${created.slug}?open=project.visibility`)
  const line = page.locator('[data-line="project.visibility"]')
  await line.getByRole('radio', { name: /^Everyone in the workspace/ }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('3 more people will be able to get in and read')
  // By name: the two who only read are among them.
  for (const person of [grace, linus, marie]) await expect(dialog).toContainText(person.name)
  await dialog.getByRole('button', { name: 'Open to everyone' }).click()
  await expect(line.getByRole('status').first()).toContainText('Saved')
  const after = await (await adaContext.request.get(`/api/v1/projects/${created.id}`)).json()
  expect(after.visibility).toBe('workspace')
})

test('an expired link shows the same friendly page', async ({ browser }) => {
  const created = await publishLink(adaContext.request, subpageId, {
    expires_at: new Date(Date.now() + 2_000).toISOString(),
  })
  expect(created.ok()).toBe(true)
  const { link } = (await created.json()) as { link: { url: string } }
  const anonymous = await browser.newContext()
  const visitor = await anonymous.newPage()
  await visitor.goto(new URL(link.url).pathname)
  await expect(visitor.getByRole('heading', { level: 1, name: 'Rollback plan' })).toBeVisible()
  await visitor.waitForTimeout(2_500)
  await visitor.reload()
  await expect(visitor.getByRole('heading', { name: "This page isn't available" })).toBeVisible()
  await expect(visitor).toHaveTitle("This page isn't available")
  await anonymous.close()
})
