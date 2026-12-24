import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

const PICTURE =
  'data:image/webp;base64,UklGRj4AAABXRUJQVlA4IDIAAADQAgCdASoYABAAPu1iqU2ppaOiMAgBMB2JQBOgBaSAAP7lCtWk0i8/4t+DfsjFoS1AAA=='

// Blocks made from the page itself, from the web and from a formula.
test('a page lists its headings, plays a link and draws a formula', async ({ page }) => {
  const problems = watchConsole(page)
  // The sites shown in frames stay out of the test.
  await page.route(/youtube-nocookie\.com/, (route) =>
    route.fulfill({ contentType: 'text/html', body: '<p>video</p>' }),
  )
  await page.route('**/link-preview', (route) =>
    route.fulfill({
      json: {
        title: 'The plan',
        description: 'What we ship',
        site_name: 'Example',
        image: PICTURE,
      },
    }),
  )
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Blocks', 'blocks')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const create = async (title: string, parent_id?: string) =>
    (
      await request.post(`/api/v1/projects/${projects[0].id}/pages`, { data: { title, parent_id } })
    ).json()
  const above = await create('Handbook')
  const doc = await create('Launch', above.id)
  await page.goto(`/w/blocks/p/${projects[0].slug}/pages/${doc.id}`)
  const editor = page.locator('.syna-editor [contenteditable="true"]').first()
  await editor.click()
  const add = async (query: string, name: RegExp | string) => {
    await page.keyboard.type(`/${query}`)
    await page.getByRole('option', { name }).first().click()
  }
  const below = async () => {
    await page.locator('.bn-block-outer').last().click()
    await page.keyboard.press('End')
  }

  await add('breadcrumb', /Path of the page/)
  const path = editor.getByRole('navigation', { name: 'Path of the page' })
  await expect(path.getByRole('link', { name: 'Handbook' })).toBeVisible()
  await below()
  await add('toc', /Table of contents/)
  await below()
  await page.keyboard.type('# First step')
  await page.keyboard.press('Enter')
  await page.keyboard.type('## Details')
  await page.keyboard.press('Enter')
  const outline = editor.getByRole('navigation', { name: 'Table of contents' })
  await expect(outline.getByRole('button')).toHaveText(['First step', 'Details'])

  await add('latex', /Formula/)
  await expect(page.getByLabel('Formula in LaTeX')).toBeFocused()
  await page.keyboard.type('\\frac{a}{b}')
  await page.keyboard.press('Enter')
  await expect(editor.locator('math mfrac')).toBeVisible()
  await below()

  await add('youtube', /Embed a link/)
  await expect(page.getByLabel('Link', { exact: true })).toBeFocused()
  await page.keyboard.type('http://nope')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('alert')).toContainText('https://')
  await page.getByLabel('Link', { exact: true }).fill('https://youtu.be/dQw4w9WgXcQ')
  await page.keyboard.press('Enter')
  await expect(editor.locator('iframe')).toHaveAttribute('src', /youtube-nocookie\.com\/embed/)
  await below()

  await add('bookmark', /Link preview/)
  await expect(page.getByLabel('Link', { exact: true })).toBeFocused()
  await page.keyboard.type('example.org/plan')
  await page.keyboard.press('Enter')
  await expect(editor.getByRole('link', { name: /The plan/ })).toHaveAttribute(
    'href',
    'https://example.org/plan',
  )
  await below()
  await add('columns', /4 columns/)
  await expect(editor.locator('[data-node-type="column"], .bn-block-column')).toHaveCount(4)
  await expect(page.getByText('Saved', { exact: true })).toBeVisible()
  if (process.env.SHOT)
    await page.screenshot({ path: `${process.env.SHOT}-blocks.png`, fullPage: true })

  await page.reload()
  await expect(editor.locator('math mfrac')).toBeVisible()
  await expect(editor.locator('iframe')).toBeVisible()
  const card = editor.getByRole('link', { name: /The plan/ })
  await expect(card).toBeVisible()
  await expect(card.locator('img')).toHaveAttribute('src', PICTURE)
  expect(problems).toEqual([])
})

// The link alone, as an agent writes it or when its site did not answer.
test('a card without a title reads its page when it is opened again', async ({ page }) => {
  let answers = false
  await page.route('**/link-preview', (route) =>
    route.fulfill({
      json: answers
        ? { title: 'The plan', description: null, site_name: 'Example', image: PICTURE }
        : { title: null, description: null, site_name: null, image: null },
    }),
  )
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Cards', 'cards')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const doc = await (
    await request.post(`/api/v1/projects/${projects[0].id}/pages`, { data: { title: 'Links' } })
  ).json()
  await page.goto(`/w/cards/p/${projects[0].slug}/pages/${doc.id}`)
  const editor = page.locator('.syna-editor [contenteditable="true"]').first()
  await editor.click()
  await page.keyboard.type('/bookmark')
  await page.getByRole('option', { name: /Link preview/ }).click()
  await expect(page.getByLabel('Link', { exact: true })).toBeFocused()
  await page.keyboard.type('example.org/plan')
  await page.keyboard.press('Enter')
  await expect(editor.getByRole('link', { name: /example\.org\/plan/ })).toBeVisible()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible()

  answers = true
  await page.reload()
  const card = editor.getByRole('link', { name: /The plan/ })
  await expect(card.locator('img')).toBeVisible()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible()
  // It is kept in the page: the site is not needed any more.
  answers = false
  await page.reload()
  await expect(card.locator('img')).toBeVisible()
})
