import { expect, test } from '@playwright/test'
import { deferred } from '../src/test-utils'
import type { Browser, BrowserContext, Locator, Page } from '@playwright/test'

// Must match e2e/stack.py and the first account of app.spec.ts.
const SETUP_TOKEN = 'e2e-setup-token'
const ada = { name: 'Ada Lovelace', email: 'ada@example.com', password: 'analytical-engine' }
// Grace edits with the highest clearance; Linus reads, up to Internal.
const grace = { name: 'Grace Hopper', email: 'grace@example.com', password: 'compiler-first' }
const linus = { name: 'Linus Pauling', email: 'linus@example.com', password: 'vitamin-c-daily' }

const INTERNAL = 10
const CONFIDENTIAL = 30

// The pages story builds on one workspace of its own, created through the API,
// so that it does not depend on what the other files left behind.
test.describe.configure({ mode: 'serial' })

let workspaceSlug: string
let projectPath: string
let pageUrl: string
let adaContext: BrowserContext
let page: Page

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

/** The text area of the page editor. */
function editor(target: Page): Locator {
  return target.locator('.bn-editor')
}

/** The text of the document, without the cursors of other people drawn into it. */
function documentText(target: Page): Promise<string> {
  return editor(target).evaluate((element) => {
    const copy = element.cloneNode(true) as HTMLElement
    copy.querySelectorAll('.bn-collaboration-cursor__base').forEach((cursor) => cursor.remove())
    return copy.textContent ?? ''
  })
}

/** Puts the caret at the very end of a block, whatever the line it wraps on. */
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

async function waitSaved(target: Page) {
  await expect(target.getByRole('status').filter({ hasText: /^Saved$/ })).toBeVisible({
    timeout: 15_000,
  })
}

/** Starts a page from the project home and waits for its title to take the typing. */
async function newPage() {
  await page.getByRole('button', { name: 'New', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Page', exact: true }).click()
  await expect(page.getByRole('textbox', { name: 'Title' })).toBeFocused()
}

async function openPage(browser: Browser, person: { email: string; password: string }) {
  const context = await signedIn(browser, person)
  const other = await context.newPage()
  await other.goto(pageUrl)
  await expect(editor(other)).toBeVisible()
  return { context, page: other }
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
    await adaContext.request.post('/api/v1/workspaces', { data: { name: 'Pages Lab' } })
  ).json()
  workspaceSlug = workspace.slug
  const project = await (
    await adaContext.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: {
        name: 'Handbook',
        visibility: 'workspace',
        default_level_rank: INTERNAL,
        fact_review_mode: 'auto',
      },
    })
  ).json()
  projectPath = `/w/${workspaceSlug}/p/${project.slug}`
  await invite(adaContext, browser, workspace.id, grace, 'editor', CONFIDENTIAL)
  await invite(adaContext, browser, workspace.id, linus, 'viewer', INTERNAL)
  page = await adaContext.newPage()
})

test.afterAll(async () => {
  await adaContext?.close()
})

test('create a page, write in it, and find the text after a reload', async () => {
  await page.goto(projectPath)
  await page.getByRole('button', { name: 'Only Pages Lab', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'How do you want to start?' })).toBeVisible()
  await page.getByRole('button', { name: 'New', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Page', exact: true }).click()
  await expect(page).toHaveURL(/\/pages\/[0-9a-f-]+$/)
  pageUrl = page.url()

  // The title has the focus; Enter moves on to the text.
  const title = page.getByRole('textbox', { name: 'Title' })
  await expect(title).toBeFocused()
  await page.keyboard.type('Onboarding guide')
  await page.keyboard.press('Enter')
  await expect(editor(page)).toBeFocused()
  await page.keyboard.type('Every newcomer gets a buddy for the first two weeks.')
  await waitSaved(page)

  // The tree, the breadcrumb and the level follow.
  const tree = page.getByRole('complementary', { name: 'Workspace' })
  await expect(tree.getByRole('link', { name: 'Onboarding guide' })).toHaveAttribute(
    'aria-current',
    'page',
  )
  await expect(page.getByRole('navigation', { name: 'Breadcrumb' })).toContainText('Handbook')
  await expect(page.getByRole('button', { name: /Confidentiality level: Internal/ })).toBeVisible()

  await page.reload()
  await expect(title).toHaveValue('Onboarding guide')
  await expect(editor(page)).toContainText('Every newcomer gets a buddy for the first two weeks.')

  // Home lists recent work even while there is more to set up.
  await page.goto(`/w/${workspaceSlug}`)
  const recent = page.getByRole('region', { name: 'Recently updated' })
  const checklist = page.getByRole('region', { name: 'First steps' })
  await expect(checklist).toBeVisible()
  await expect(recent.getByRole('link', { name: /Onboarding guide/ })).toBeVisible()
  await checklist.getByRole('button', { name: 'Hide' }).click()
  await expect(checklist).toHaveCount(0)
  await expect(recent.getByRole('link', { name: /Onboarding guide/ })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Three ways to begin' })).toHaveCount(0)
})

test('Enter moves from the title into a cold editor after its chunk loads', async ({ browser }) => {
  const cold = await signedIn(browser, ada)
  const tab = await cold.newPage()
  const chunk = /\/(?:CollaborativeEditor\.tsx|CollaborativeEditor-[^/]+\.js)(?:\?.*)?$/
  const requested = deferred()
  const release = deferred()
  await tab.route(chunk, async (route) => {
    requested.resolve()
    await release.promise
    await route.continue()
  })
  try {
    await tab.goto(projectPath)
    await tab.getByRole('button', { name: 'New', exact: true }).click()
    await tab.getByRole('menuitem', { name: 'Page', exact: true }).click()
    const title = tab.getByRole('textbox', { name: 'Title' })
    await expect(title).toBeFocused()
    await requested.promise
    await expect(editor(tab)).toHaveCount(0)
    await tab.keyboard.type('A cold start')
    await tab.keyboard.press('Enter')
    // Typed while the body is still loading: kept for the body, never added to the title.
    await tab.keyboard.type('Typed early.')
    await tab.keyboard.press('Enter')
    await tab.keyboard.type('Second')
    await cold.grantPermissions(['clipboard-read', 'clipboard-write'])
    await tab.evaluate(() => navigator.clipboard.writeText(' line.\nPasted. '))
    await tab.keyboard.press('ControlOrMeta+v')
    await expect(tab.locator('textarea:focus')).toHaveValue('Typed early.\nSecond line.\nPasted. ')
    release.resolve()
    await expect(editor(tab)).toBeFocused()
    await expect(editor(tab)).toHaveAttribute('contenteditable', 'true')
    await tab.keyboard.type('The caret is in the body.')
    const paragraphs = editor(tab).locator('[data-content-type="paragraph"]')
    await expect(paragraphs.nth(0)).toHaveText('Typed early.')
    await expect(paragraphs.nth(1)).toHaveText('Second line.')
    await expect(paragraphs.nth(2)).toHaveText('Pasted. The caret is in the body.')
    await expect(title).toHaveValue('A cold start')
    await waitSaved(tab)
  } finally {
    release.resolve()
    await cold.close()
  }
})

test('the title, Enter and the text typed in one go all arrive', async () => {
  const title = page.getByRole('textbox', { name: 'Title' })
  const firstParagraph = editor(page).locator('[data-content-type="paragraph"]').first()
  // The page is created only once the title, Enter and the start of the body are typed, so the
  // new title takes them all while it mounts; the rest is typed as it does.
  const creation = /\/api\/v1\/projects\/[^/]+\/pages(?:\?.*)?$/
  const requested = deferred()
  const release = deferred()
  await page.route(creation, async (route) => {
    if (route.request().method() !== 'POST') return route.fallback()
    requested.resolve()
    await release.promise
    await route.continue()
  })
  try {
    await page.goto(projectPath)
    await page.getByRole('button', { name: 'New', exact: true }).click()
    await page.getByRole('menuitem', { name: 'Page', exact: true }).click()
    await requested.promise
    await page.keyboard.type('Quick notes\nWritten straight')
    await expect(page.locator('textarea:focus')).toHaveValue('Quick notes\nWritten straight')
    await expect(title).toHaveCount(0)
    release.resolve()
    await page.keyboard.type(' after the title.')
  } finally {
    release.resolve()
    await page.unroute(creation)
  }
  await expect(editor(page)).toBeFocused()
  await expect(firstParagraph).toHaveText('Written straight after the title.')
  await expect(title).toHaveValue('Quick notes')
  await waitSaved(page)

  // Once the title has the keys, Enter comes before its own save is due.
  await page.goto(projectPath)
  await newPage()
  await page.keyboard.type('Second notes\nAnd the text at once.')
  await expect(editor(page)).toBeFocused()
  await expect(firstParagraph).toHaveText('And the text at once.')
  await expect(title).toHaveValue('Second notes')
  await waitSaved(page)
  await page.reload()
  await expect(title).toHaveValue('Second notes')
  await expect(firstParagraph).toHaveText('And the text at once.')
})

test('two people edit the same page and converge, each seeing the other', async ({ browser }) => {
  await page.goto(pageUrl)
  await expect(editor(page)).toContainText('buddy')
  const other = await openPage(browser, grace)

  // Each sees the other one in the top bar.
  await expect(page.getByRole('img', { name: grace.name })).toBeVisible()
  await expect(page.getByText('1 editing')).toBeVisible()
  await expect(other.page.getByRole('img', { name: ada.name })).toBeVisible()

  await caretAtEnd(other.page.locator('.bn-editor .bn-inline-content').first())
  await other.page.keyboard.type(' Grace pairs with them on day one.')
  await expect(editor(page)).toContainText('Grace pairs with them on day one.')

  await caretAtEnd(editor(page).locator('.bn-inline-content').first())
  await page.keyboard.press('Enter')
  await page.keyboard.type('Ada adds the checklist.')
  await expect(editor(other.page)).toContainText('Ada adds the checklist.')

  // Both documents end up the same, and the same as the one the server stores.
  await waitSaved(page)
  await waitSaved(other.page)
  await expect
    .poll(async () => (await documentText(other.page)) === (await documentText(page)))
    .toBe(true)
  const pageId = pageUrl.split('/').pop()
  const stored = await (await page.request.get(`/api/v1/pages/${pageId}/content`)).json()
  expect(stored.text).toContain('Grace pairs with them on day one.')
  expect(stored.text).toContain('Ada adds the checklist.')
  await other.context.close()
})

test('a viewer reads the page but cannot change it', async ({ browser }) => {
  const reader = await openPage(browser, linus)
  await expect(editor(reader.page)).toContainText('Ada adds the checklist.')
  await expect(reader.page.getByText('Read only')).toBeVisible()
  await expect(editor(reader.page)).toHaveAttribute('contenteditable', 'false')
  await expect(reader.page.getByRole('textbox', { name: 'Title' })).toHaveCount(0)
  await expect(reader.page.getByRole('heading', { name: 'Onboarding guide' })).toBeVisible()
  // No level change and no page actions for a reader.
  await expect(reader.page.getByRole('button', { name: /Confidentiality level/ })).toHaveCount(0)
  // Their page menu holds nothing that changes the page.
  await reader.page.getByRole('button', { name: 'Page actions' }).click()
  await expect(reader.page.getByRole('menuitem')).toHaveText([
    'Open beside',
    'Show in graph',
    'Print or save as PDF',
    'Report',
  ])
  await reader.page.keyboard.press('Escape')

  await editor(reader.page).locator('.bn-inline-content').first().click()
  await reader.page.keyboard.type('Linus was here')
  await expect(editor(reader.page)).not.toContainText('Linus was here')
  await expect(editor(page)).not.toContainText('Linus was here')
  await reader.context.close()
})

test('the level changes after a preview of who gains and who loses access', async () => {
  await page.goto(pageUrl)
  await page.getByRole('button', { name: /Confidentiality level: Internal/ }).click()
  const dialog = page.getByRole('dialog', { name: 'Confidentiality level' })

  // Raising: Linus, cleared up to Internal, would lose access.
  await dialog.getByRole('radio', { name: /Confidential/ }).check()
  await expect(dialog.getByText('1 person will no longer be able to open this page')).toBeVisible()
  await expect(dialog.getByText(linus.name)).toBeVisible()
  await dialog.getByRole('button', { name: 'Change level' }).click()
  await expect(dialog).toBeHidden()
  await expect(
    page.getByRole('button', { name: /Confidentiality level: Confidential/ }),
  ).toBeVisible()

  // Lowering again lets Linus back in, and has to be confirmed.
  await page.getByRole('button', { name: /Confidentiality level: Confidential/ }).click()
  await dialog.getByRole('radio', { name: /Internal/ }).check()
  await expect(dialog.getByText('1 person will be able to open this page')).toBeVisible()
  await expect(dialog.getByText(linus.name)).toBeVisible()
  const submit = dialog.getByRole('button', { name: 'Change level' })
  await expect(submit).toBeDisabled()
  await dialog.getByRole('checkbox', { name: /I understand that 1 more person/ }).check()
  await submit.click()
  await expect(page.getByRole('button', { name: /Confidentiality level: Internal/ })).toBeVisible()
})

test('a reader who loses access is told so at once', async ({ browser }) => {
  const reader = await openPage(browser, linus)
  await expect(editor(reader.page)).toContainText('Ada adds the checklist.')

  await page.goto(pageUrl)
  await page.getByRole('button', { name: /Confidentiality level: Internal/ }).click()
  const dialog = page.getByRole('dialog', { name: 'Confidentiality level' })
  await dialog.getByRole('radio', { name: /Restricted/ }).check()
  await expect(dialog.getByText(linus.name)).toBeVisible()
  await dialog.getByRole('button', { name: 'Change level' }).click()

  await expect(reader.page.getByText('You no longer have access to this page')).toBeVisible()
  await expect(editor(reader.page)).toHaveCount(0)
  await expect(reader.page).not.toHaveTitle(/Onboarding guide/)
  await reader.context.close()

  await page.getByRole('button', { name: /Confidentiality level: Restricted/ }).click()
  await dialog.getByRole('radio', { name: /Internal/ }).check()
  await dialog.getByRole('checkbox', { name: /I understand/ }).check()
  await dialog.getByRole('button', { name: 'Change level' }).click()
  await expect(page.getByRole('button', { name: /Confidentiality level: Internal/ })).toBeVisible()
})

test('blocks: the slash menu, the block menu and an uploaded image', async () => {
  await page.goto(pageUrl)
  await caretAtEnd(editor(page).locator('.bn-inline-content').last())
  await page.keyboard.press('Enter')
  await page.keyboard.type('/call')
  await expect(page.getByRole('option', { name: /Callout/ })).toBeVisible()
  await page.keyboard.press('Enter')
  await page.keyboard.type('Ship on Friday.')
  await expect(editor(page).locator('[data-content-type=callout]')).toContainText('Ship on Friday.')

  // Duplicate it from the block menu.
  await editor(page).locator('[data-content-type=callout]').hover()
  await page.getByRole('button', { name: 'Open block menu' }).click()
  await page.getByRole('menuitem', { name: 'Duplicate' }).click()
  await expect(editor(page).locator('[data-content-type=callout]')).toHaveCount(2)

  // An image goes to the project's attachments and shows in the page.
  await caretAtEnd(editor(page).locator('.bn-inline-content').last())
  // Waiting for the picker from before the menu, so that the browser reports it in time.
  const chooser = page.waitForEvent('filechooser')
  await page.keyboard.press('Enter')
  await page.keyboard.type('/image')
  await page.keyboard.press('Enter')
  await page.getByRole('button', { name: /Upload image/i }).click()
  await (
    await chooser
  ).setFiles({
    name: 'dot.png',
    mimeType: 'image/png',
    buffer: Buffer.from(
      'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==',
      'base64',
    ),
  })
  await expect(editor(page).locator('img[src*="/api/v1/attachments/"]')).toBeVisible()
  await waitSaved(page)
})

test('save a version, change the page, and restore the version', async () => {
  await page.goto(pageUrl)
  await page.getByRole('button', { name: 'Versions', exact: true }).click()
  const panel = page.getByRole('dialog', { name: 'Versions' })
  await panel.getByPlaceholder('Name, optional').fill('Before the rewrite')
  await panel.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(panel.getByRole('button', { name: /Before the rewrite/ })).toBeVisible()
  await panel.getByRole('button', { name: 'Close versions' }).click()
  await expect(panel).toBeHidden()

  await caretAtEnd(editor(page).locator('.bn-inline-content').last())
  await page.keyboard.press('Enter')
  await page.keyboard.type('A paragraph to take back.')
  await waitSaved(page)

  await page.getByRole('button', { name: 'Versions', exact: true }).click()
  await panel.getByRole('button', { name: /Before the rewrite/ }).click()
  const preview = page.getByRole('dialog', { name: 'Before the rewrite' })
  await expect(preview).toContainText('Ada adds the checklist.')
  await expect(preview).not.toContainText('A paragraph to take back.')
  await expect(preview).toContainText('It is saved as a new version')
  await preview.getByRole('button', { name: 'Restore this version' }).click()
  await expect(preview).toBeHidden()

  await expect(editor(page)).not.toContainText('A paragraph to take back.')
  await expect(editor(page)).toContainText('Ada adds the checklist.')
  await page.getByRole('button', { name: 'Versions', exact: true }).click()
  await expect(panel.getByText('Restored from an earlier version')).toBeVisible()
  await panel.getByRole('button', { name: 'Close versions' }).click()
})

test('move a page to the trash, undo, then restore it from the trash', async () => {
  await page.goto(pageUrl)
  await page.getByRole('button', { name: 'Page actions' }).click()
  await page.getByRole('menuitem', { name: 'Move to trash' }).click()
  await expect(page).toHaveURL(new RegExp(`${projectPath}$`))
  await page.getByRole('button', { name: 'Undo' }).click()
  await expect(page).toHaveURL(pageUrl)
  await expect(editor(page)).toContainText('Ada adds the checklist.')

  await page.getByRole('button', { name: 'Page actions' }).click()
  await page.getByRole('menuitem', { name: 'Move to trash' }).click()
  await expect(page).toHaveURL(new RegExp(`${projectPath}$`))
  const tree = page.getByRole('complementary', { name: 'Workspace' })
  await expect(tree.getByRole('link', { name: 'Onboarding guide' })).toHaveCount(0)

  await page.getByRole('link', { name: 'Trash' }).click()
  await expect(page.getByRole('heading', { name: 'Trash', level: 1 })).toBeVisible()
  await page.getByRole('button', { name: 'Restore Onboarding guide' }).click()
  await expect(page.getByRole('heading', { name: 'The trash is empty' })).toBeVisible()
  await expect(tree.getByRole('link', { name: 'Onboarding guide' })).toBeVisible()
})

test('an admin deletes a trashed page for good, after reading what it means', async () => {
  await page.goto(projectPath)
  await newPage()
  await page.keyboard.type('Scratch notes')
  await page.keyboard.press('Enter')
  await waitSaved(page)
  await page.getByRole('button', { name: 'Page actions' }).click()
  await page.getByRole('menuitem', { name: 'Move to trash' }).click()
  await expect(page).toHaveURL(new RegExp(`${projectPath}$`))

  await page.goto(`${projectPath}/trash`)
  await page.getByRole('button', { name: 'Delete Scratch notes for good' }).click()
  const dialog = page.getByRole('dialog', { name: 'Delete “Scratch notes” for good?' })
  await expect(dialog).toContainText('every page inside it')
  await expect(dialog).toContainText("It can't be undone")
  await dialog.getByRole('button', { name: 'Delete for good' }).click()
  await expect(page.getByRole('heading', { name: 'The trash is empty' })).toBeVisible()
})

test('move a page under another one, with the keyboard dialog and by dragging', async () => {
  await page.goto(projectPath)
  await newPage()
  await page.keyboard.type('Team rituals')
  await page.keyboard.press('Enter')
  await waitSaved(page)
  const tree = page.getByRole('complementary', { name: 'Workspace' })

  // The menu of the row opens the Move dialog: no pointer needed.
  await tree.getByRole('link', { name: 'Team rituals' }).focus()
  await tree.getByRole('button', { name: 'Actions for Team rituals' }).click()
  await page.getByRole('menuitem', { name: 'Move to…' }).click()
  const dialog = page.getByRole('dialog', { name: 'Move “Team rituals”' })
  await dialog.getByRole('radio', { name: 'Onboarding guide' }).check()
  await dialog.getByRole('button', { name: 'Move here' }).click()
  await expect(dialog).toBeHidden()

  // The page now sits inside Onboarding guide, in the tree and in the breadcrumb.
  const breadcrumb = page.getByRole('navigation', { name: 'Breadcrumb' })
  await expect(breadcrumb.getByRole('link', { name: 'Onboarding guide' })).toBeVisible()
  await expect(tree.getByRole('button', { name: 'Collapse Onboarding guide' })).toBeVisible()

  // Dragging it onto the project row takes it back to the top level.
  await tree
    .getByRole('link', { name: 'Team rituals' })
    .dragTo(tree.getByRole('link', { name: 'Handbook' }))
  await expect(breadcrumb.getByRole('link', { name: 'Onboarding guide' })).toHaveCount(0)
  await expect(
    tree.getByRole('button', { name: /(Expand|Collapse) Onboarding guide/ }),
  ).toHaveCount(0)
})

test('on a phone the title keeps its room in the top bar and the history moves to the menu', async () => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto(pageUrl)
  const bar = page.getByRole('banner')
  const title = bar.locator('[aria-current="page"]')
  await expect(title).toHaveText('Onboarding guide')
  // The whole title shows, with the notifications in the bar at the bottom.
  await expect
    .poll(() => title.evaluate((element) => element.scrollWidth <= element.clientWidth))
    .toBe(true)
  await expect(bar.getByRole('button', { name: /^Notifications/ })).toHaveCount(0)
  await expect(
    page
      .getByRole('navigation', { name: 'Main places' })
      .getByRole('link', { name: /^Notifications/ }),
  ).toBeVisible()
  await expect(bar.getByRole('button', { name: 'Versions' })).toHaveCount(0)
  await bar.getByRole('button', { name: 'Page actions' }).click()
  await expect(page.getByRole('menuitem', { name: 'Versions' })).toBeVisible()
  await page.keyboard.press('Escape')
  await page.setViewportSize({ width: 1280, height: 720 })
})
