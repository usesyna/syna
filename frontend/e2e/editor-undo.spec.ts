import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { addMember, createWorkspace, signedIn, signInAdmin, watchConsole } from './support'

// Undo and redo in the page editor: what the person did, never what others or the server wrote.
test.describe.configure({ mode: 'serial' })

const grace = {
  name: 'Grace Undo',
  email: 'grace.undo@example.com',
  password: 'compiler-first',
}
const SEED = ['Alpha line.', 'Beta line.', 'Gamma line.']
// The keys of the platform the browser runs on: Command on a Mac, Control elsewhere.
const UNDO = 'ControlOrMeta+z'
const REDO = 'ControlOrMeta+Shift+z'
const MAC = process.platform === 'darwin'

let adaContext: BrowserContext
let page: Page
let problems: string[]
let projectId: string
let pagesPath: string

const editor = (target: Page) => target.locator('.bn-editor')
const line = (target: Page, text: string) =>
  editor(target).locator('.bn-inline-content', { hasText: text }).first()
/** The text of every line, without the cursors of the other people. */
const lines = (target: Page) =>
  editor(target)
    .locator('.bn-inline-content')
    .evaluateAll((all) =>
      all.map((element) => {
        const copy = element.cloneNode(true) as HTMLElement
        copy.querySelectorAll('.bn-collaboration-cursor__base').forEach((cursor) => cursor.remove())
        return copy.textContent ?? ''
      }),
    )
/** The text of the line that starts with `start`. */
const lineText = async (target: Page, start: string) =>
  (await lines(target)).find((text) => text.startsWith(start))

/** A new page holding the three seed lines, open in `target`. */
async function openNewPage(target: Page, title = 'Undo notes'): Promise<string> {
  const created = await adaContext.request.post(`/api/v1/projects/${projectId}/pages`, {
    data: { title },
  })
  expect(created.ok()).toBe(true)
  const { id, version } = (await created.json()) as { id: string; version: number }
  const written = await adaContext.request.put(`/api/v1/pages/${id}/content`, {
    data: { base_version: version, text: SEED.join('\n') },
  })
  expect(written.ok()).toBe(true)
  const url = pagesPath + id
  await target.goto(url)
  await expect(line(target, 'Gamma line.')).toBeVisible()
  return url
}

/** Puts the caret at the end of a line of text, as a click after its last word does. */
async function caretAtEnd(target: Page, text: string) {
  const element = line(target, text)
  await element.click()
  const placed = await element.evaluate((root) => {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
    let last: Node | null = null
    for (let node = walker.nextNode(); node; node = walker.nextNode()) last = node
    if (!last) return false
    window.getSelection()!.collapse(last, last.textContent?.length ?? 0)
    return true
  })
  expect(placed).toBe(true)
}

test.beforeAll(async ({ browser }) => {
  adaContext = await browser.newContext()
  await signInAdmin(adaContext.request)
  const workspace = await createWorkspace(adaContext.request, 'Undo Lab', 'undo-lab')
  const project = await (
    await adaContext.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: {
        name: 'Drafts',
        visibility: 'workspace',
        default_level_rank: 10,
        fact_review_mode: 'auto',
      },
    })
  ).json()
  projectId = project.id
  pagesPath = `/w/${workspace.slug}/p/${project.slug}/pages/`
  await addMember(adaContext.request, browser, workspace.id, grace, 'editor')
  page = await adaContext.newPage()
  problems = watchConsole(page)
})

test.afterAll(async () => {
  await adaContext?.close()
})

test('typing is undone and redone in runs, not letter by letter nor all at once', async () => {
  await openNewPage(page)
  await caretAtEnd(page, 'Gamma line.')
  await page.keyboard.type(' First thought.')
  // A pause closes a run of typing.
  await page.waitForTimeout(1_000)
  await page.keyboard.type(' Second thought.')
  await expect(line(page, 'Gamma')).toHaveText('Gamma line. First thought. Second thought.')

  await page.keyboard.press(UNDO)
  await expect(line(page, 'Gamma')).toHaveText('Gamma line. First thought.')
  await page.keyboard.press(UNDO)
  await expect(line(page, 'Gamma')).toHaveText('Gamma line.')
  // Nothing older than this visit: the seed text stays.
  await page.keyboard.press(UNDO)
  await expect.poll(() => lines(page)).toEqual(SEED)

  await page.keyboard.press(REDO)
  await expect(line(page, 'Gamma')).toHaveText('Gamma line. First thought.')
  await page.keyboard.press(REDO)
  await expect(line(page, 'Gamma')).toHaveText('Gamma line. First thought. Second thought.')
  await expect(editor(page)).toBeFocused()

  if (MAC) {
    // On a Mac, Control+Z and Shift+Control+Z do the same in the page.
    await page.keyboard.press('Control+z')
    await expect(line(page, 'Gamma')).toHaveText('Gamma line. First thought.')
    await page.keyboard.press('Control+Shift+z')
    await expect(line(page, 'Gamma')).toHaveText('Gamma line. First thought. Second thought.')
  }

  // Undo does not cross a reload. What is not stored yet would be lost with the page.
  await expect(page.getByText('Saved', { exact: true })).toBeVisible()
  await page.reload()
  await expect(line(page, 'Gamma')).toHaveText('Gamma line. First thought. Second thought.')
  await caretAtEnd(page, 'Alpha line.')
  await page.keyboard.press(UNDO)
  await expect(line(page, 'Gamma')).toHaveText('Gamma line. First thought. Second thought.')
})

test('a block from the "/" menu, bold and a deleted block are undone', async () => {
  await openNewPage(page)

  await caretAtEnd(page, 'Gamma line.')
  await page.keyboard.press('Enter')
  await page.keyboard.type('/heading')
  await page.getByRole('option', { name: /^Heading 1/ }).click()
  const heading = editor(page).locator('[data-content-type="heading"]')
  await expect(heading).toHaveCount(1)
  await page.keyboard.press(UNDO)
  await expect(heading).toHaveCount(0)
  await expect.poll(() => lines(page)).toEqual(SEED)
  await page.keyboard.press(REDO)
  await expect(heading).toHaveCount(1)
  await page.keyboard.press(UNDO)
  await expect(heading).toHaveCount(0)

  await line(page, 'Alpha line.').dblclick()
  // The selection toolbar shows once the editor has the selection.
  await expect(page.getByRole('button', { name: 'Comment on the selection' })).toBeVisible()
  await page.keyboard.press('ControlOrMeta+b')
  await expect(line(page, 'Alpha line.').locator('strong')).toHaveCount(1)
  await page.keyboard.press(UNDO)
  await expect(line(page, 'Alpha line.').locator('strong')).toHaveCount(0)

  // Deleted from the block menu: undo brings the block back where it was.
  await line(page, 'Beta line.').hover()
  await page.getByRole('button', { name: 'Open block menu' }).click()
  await page.getByRole('menuitem', { name: 'Delete' }).click()
  await expect.poll(() => lines(page)).toEqual(['Alpha line.', 'Gamma line.'])
  await caretAtEnd(page, 'Alpha line.')
  await page.keyboard.press(UNDO)
  await expect.poll(() => lines(page)).toEqual(SEED)
  expect(problems).toEqual([])
})

test("one person's undo leaves what another person and the server wrote", async ({ browser }) => {
  const url = await openNewPage(page)
  const graceContext = await signedIn(browser, grace)
  const theirs = await graceContext.newPage()
  await theirs.goto(url)
  await expect(line(theirs, 'Gamma line.')).toBeVisible()

  await caretAtEnd(page, 'Alpha line.')
  await page.keyboard.type(' Ada was here.')
  await expect.poll(() => lineText(theirs, 'Alpha')).toBe('Alpha line. Ada was here.')
  await caretAtEnd(theirs, 'Gamma line.')
  await theirs.keyboard.type(' Grace wrote this.')
  await expect.poll(() => lineText(page, 'Gamma')).toBe('Gamma line. Grace wrote this.')

  // Ada's undo takes her words away, for both, and only hers.
  await caretAtEnd(page, 'Beta line.')
  await page.keyboard.press(UNDO)
  for (const target of [page, theirs]) {
    await expect.poll(() => lineText(target, 'Alpha')).toBe('Alpha line.')
    await expect.poll(() => lineText(target, 'Gamma')).toBe('Gamma line. Grace wrote this.')
  }
  // Grace's own undo takes hers.
  await theirs.keyboard.press(UNDO)
  await expect.poll(() => lineText(page, 'Gamma')).toBe('Gamma line.')

  // What the server writes is nobody's to undo.
  await caretAtEnd(page, 'Beta line.')
  await page.keyboard.type(' Typed by Ada.')
  await expect.poll(() => lineText(theirs, 'Beta')).toBe('Beta line. Typed by Ada.')
  const id = url.split('/').at(-1)!
  const current = (await (await adaContext.request.get(`/api/v1/pages/${id}/content`)).json()) as {
    version: number
  }
  const written = await adaContext.request.put(`/api/v1/pages/${id}/content`, {
    data: { base_version: current.version, text: 'Written by the server.' },
  })
  expect(written.ok()).toBe(true)
  await expect.poll(() => lines(page)).toEqual(['Written by the server.'])
  await page.keyboard.press(UNDO)
  await page.keyboard.press(UNDO)
  await expect.poll(() => lines(page)).toEqual(['Written by the server.'])
  await expect.poll(() => lines(theirs)).toEqual(['Written by the server.'])
  await graceContext.close()
})

test("undo in the title undoes the title and leaves the page's text", async () => {
  await openNewPage(page, 'Quarterly plan')
  await caretAtEnd(page, 'Gamma line.')
  await page.keyboard.type(' Kept.')
  const title = page.getByRole('textbox', { name: 'Title' })
  await title.click()
  await page.keyboard.press('End')
  await page.keyboard.type(' draft')
  await expect(title).toHaveValue('Quarterly plan draft')
  await page.keyboard.press(UNDO)
  await expect(title).toHaveValue('Quarterly plan')
  await expect(title).toBeFocused()
  await expect(line(page, 'Gamma')).toHaveText('Gamma line. Kept.')
  // Back in the text, undo is the text's again.
  await caretAtEnd(page, 'Alpha line.')
  await page.keyboard.press(UNDO)
  await expect(line(page, 'Gamma')).toHaveText('Gamma line.')
  await expect(title).toHaveValue('Quarterly plan')

  // Typed once all is saved: the first key turns the page to "Saving", and the word is still
  // one step (the browser's own history of the field would cut it where the page changed).
  await expect(page.getByRole('status').filter({ hasText: /^Saved$/ })).toBeVisible()
  await title.click()
  await page.keyboard.press('End')
  await page.keyboard.type(' final')
  await expect(title).toHaveValue('Quarterly plan final')
  await page.keyboard.press(UNDO)
  await expect(title).toHaveValue('Quarterly plan')
})
