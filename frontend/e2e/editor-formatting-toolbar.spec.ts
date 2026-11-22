import { expect, test } from '@playwright/test'
import type { Locator, Page } from '@playwright/test'
import { addMember, createWorkspace, signInAdmin, signedIn } from './support'

test.use({ reducedMotion: 'reduce' })

const previousLanguages = new WeakMap<Page, string | null>()
test.afterEach(async ({ page }) => {
  if (!previousLanguages.has(page)) return
  const restored = await page.request.patch('/api/v1/auth/me', {
    data: { language: previousLanguages.get(page) },
  })
  expect(restored.ok()).toBe(true)
})

const heading = 'Previous heading'
const selection = 'Selected words'
const paragraph = `${selection} stay selected.`

const scenarios = [
  {
    theme: 'light',
    language: 'en',
    title: 'Title',
    bold: 'Bold',
    paragraph: 'Paragraph',
    list: 'Bullet list',
    comment: 'Comment on the selection',
    draft: 'New comment',
  },
  {
    theme: 'dark',
    language: 'it',
    title: 'Titolo',
    bold: 'Grassetto',
    paragraph: 'Paragrafo',
    list: 'Elenco puntato',
    comment: 'Commenta la selezione',
    draft: 'Nuovo commento',
  },
]

async function textPoint(line: Locator, offset: number) {
  return line.evaluate((element, offset) => {
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT, {
      acceptNode: (node) =>
        node.parentElement?.closest('.bn-collaboration-cursor__base')
          ? NodeFilter.FILTER_REJECT
          : NodeFilter.FILTER_ACCEPT,
    })
    const text = walker.nextNode()!
    const range = document.createRange()
    range.setStart(text, offset)
    range.collapse(true)
    const { x, y, height } = range.getBoundingClientRect()
    return { x: x + 0.25, y: y + height / 2 }
  }, offset)
}

async function dragSelection(page: Page, line: Locator) {
  // A drag starting inside an existing selection moves text instead of selecting it.
  await line.click()
  await expect.poll(() => page.evaluate(() => window.getSelection()?.isCollapsed)).toBe(true)
  const start = await textPoint(line, 0)
  const end = await textPoint(line, selection.length)
  await page.mouse.move(start.x, start.y)
  await page.mouse.down()
  await page.mouse.move(end.x, end.y, { steps: 10 })
  await expect.poll(() => page.evaluate(() => window.getSelection()?.toString())).toBe(selection)
}

for (const scenario of scenarios) {
  test(`the formatting toolbar stays usable during collaboration in ${scenario.theme} mode`, async ({
    page,
    browser,
  }) => {
    await signInAdmin(page.request)
    const me = await page.request.get('/api/v1/auth/me')
    expect(me.ok()).toBe(true)
    previousLanguages.set(page, (await me.json()).user.language)
    const profile = await page.request.patch('/api/v1/auth/me', {
      data: { language: scenario.language },
    })
    expect(profile.ok()).toBe(true)
    await page.addInitScript((theme) => {
      localStorage.setItem('syna.theme', theme)
      localStorage.setItem('syna.language', 'en')
    }, scenario.theme)

    const collaborator = {
      name: 'Grace Toolbar',
      email: `grace.toolbar.${scenario.theme}@example.com`,
      password: 'compiler-first',
    }
    const workspace = await createWorkspace(
      page.request,
      'Toolbar Lab',
      `toolbar-${scenario.theme}`,
    )
    await addMember(page.request, browser, workspace.id, collaborator)
    const project = await page.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name: 'Drafts', visibility: 'workspace', default_level_rank: 10 },
    })
    expect(project.ok()).toBe(true)
    const { id: projectId, slug: projectSlug } = await project.json()
    const created = await page.request.post(`/api/v1/projects/${projectId}/pages`, {
      data: { title: 'Toolbar notes' },
    })
    expect(created.ok()).toBe(true)
    const { id } = await created.json()
    const url = `/w/${workspace.slug}/p/${projectSlug}/pages/${id}`
    await page.goto(url)
    await expect(page.locator('html')).toHaveAttribute('data-theme', scenario.theme)
    await expect(page.locator('html')).toHaveAttribute('lang', scenario.language)
    const editor = page.locator('.bn-editor')
    await expect(editor).toHaveAttribute('contenteditable', 'true')
    await editor.locator('.bn-inline-content').first().click()
    await page.keyboard.type(`# ${heading}`)
    await page.keyboard.press('Enter')
    await page.keyboard.type(paragraph)
    await expect(editor.getByRole('heading', { name: heading })).toBeVisible()

    const line = editor.locator('.bn-inline-content', { hasText: paragraph })
    const toolbar = page.locator('.bn-formatting-toolbar')
    const bold = toolbar.getByRole('button', { name: scenario.bold, exact: true })
    await dragSelection(page, line)
    await expect(toolbar).toBeHidden()
    await page.mouse.up()
    await expect(bold).toBeVisible()
    const linePosition = (await line.boundingBox())!
    // The heading immediately above the selection makes the toolbar open below it.
    await expect.poll(async () => (await toolbar.boundingBox())!.y).toBeGreaterThan(linePosition.y)
    const position = (await toolbar.boundingBox())!

    const grace = await signedIn(browser, collaborator)
    try {
      const theirs = await grace.newPage()
      await theirs.goto(url)
      const theirHeading = theirs.locator('.bn-editor').getByRole('heading', { name: heading })
      await expect(theirHeading).toBeVisible()
      const start = await textPoint(theirHeading, 0)
      await theirs.mouse.click(start.x, start.y)
      await theirs.keyboard.press('Enter')
      await expect.poll(async () => (await line.boundingBox())!.y).toBeGreaterThan(linePosition.y)

      // The document moved on screen, but the local toolbar stayed where it opened.
      await expect(toolbar).toBeVisible()
      expect(await toolbar.boundingBox()).toEqual(position)
      const target = (await bold.boundingBox())!
      await page.mouse.move(target.x + target.width / 2, target.y + target.height / 2, {
        steps: 12,
      })
      expect(await toolbar.boundingBox()).toEqual(position)
      await page.mouse.click(target.x + target.width / 2, target.y + target.height / 2)
      await expect(line.locator('strong')).toHaveText(selection)
      await expect(bold).toHaveAttribute('aria-pressed', 'true')
      await expect(editor).toBeFocused()
    } finally {
      await grace.close()
    }

    await toolbar.getByRole('button', { name: scenario.paragraph, exact: true }).click()
    await page.getByRole('menuitem', { name: scenario.list, exact: true }).click()
    await expect(editor.locator('[data-content-type="bulletListItem"]')).toContainText(paragraph)
    await expect(toolbar.getByRole('button', { name: scenario.list, exact: true })).toBeVisible()

    await page.keyboard.press('Escape')
    await expect(toolbar).toBeHidden()
    await dragSelection(page, line)
    await page.mouse.up()
    await expect(toolbar).toBeVisible()
    await page.getByRole('textbox', { name: scenario.title, exact: true }).click()
    await expect(toolbar).toBeHidden()

    await dragSelection(page, line)
    await page.mouse.up()
    await toolbar.getByRole('button', { name: scenario.comment, exact: true }).click()
    await expect(page.getByRole('textbox', { name: scenario.draft, exact: true })).toBeFocused()
    await expect(toolbar).toBeHidden()
  })
}
