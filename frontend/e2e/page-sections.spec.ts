import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'
import { attemptSuffix, createWorkspace, signInAdmin } from './support'

const editor = (page: Page) => page.locator('.bn-editor')

async function slash(page: Page, query: string, option: RegExp) {
  await expect(editor(page)).toHaveAttribute('contenteditable', 'true')
  await page.keyboard.type(`/${query}`)
  await page.getByRole('option', { name: option }).click()
}

async function createPages(page: Page, slug: string) {
  await signInAdmin(page.request)
  const workspace = await createWorkspace(page.request, 'Page sections', slug)
  const response = await page.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
    data: { name: 'Handbook', default_level_rank: 10 },
  })
  expect(response.ok()).toBe(true)
  const project = (await response.json()) as { id: string; slug: string }
  return async (title: string) => {
    const made = await page.request.post(`/api/v1/projects/${project.id}/pages`, {
      data: { title },
    })
    expect(made.ok()).toBe(true)
    const { id } = (await made.json()) as { id: string }
    return { id, url: `/w/${workspace.slug}/p/${project.slug}/pages/${id}` }
  }
}

test('creates a sub-page inline and shows it in the Child pages block', async ({
  page,
}, testInfo) => {
  const create = await createPages(page, `child-pages${attemptSuffix(testInfo)}`)
  const parent = await create('Parent handbook')
  await page.goto(parent.url)
  await editor(page).locator('.bn-inline-content').first().click()
  await slash(page, 'child pages', /^Child pages/)

  const childPages = editor(page).getByRole('navigation', { name: 'Sub-pages' })
  await expect(childPages).toContainText('No sub-pages yet')
  await editor(page).locator('.bn-inline-content').last().click()
  await page.keyboard.type('See ')
  await slash(page, 'subpage', /^Sub-page\b/)

  const mention = editor(page).locator('.syna-reference').getByRole('link', { name: 'Untitled' })
  const child = childPages.getByRole('link', { name: /Untitled/ })
  await expect(mention).toBeVisible()
  await expect(child).toBeVisible()
  const childLink = await child.getAttribute('href')
  const childId = childLink?.split('/').pop()
  expect(childId).toBeTruthy()
  await expect(mention).toHaveAttribute('href', new RegExp(`/pages/${childId}$`))
  await expect(editor(page)).not.toContainText('See /')
  const listedChildren = page.getByRole('region', { name: /^Sub-pages/ })
  await expect(listedChildren.getByRole('link', { name: /Untitled/ })).toBeVisible()

  await child.click()
  await expect(page).toHaveURL(new RegExp(`/pages/${childId}$`))
  await expect(
    page.getByRole('navigation', { name: 'Breadcrumb' }).getByRole('link', {
      name: 'Parent handbook',
    }),
  ).toBeVisible()
})

test('folds backlinks across reloads and can hide or show the section from Page actions', async ({
  page,
}, testInfo) => {
  const create = await createPages(page, `linked-pages${attemptSuffix(testInfo)}`)
  const target = await create('Release handbook')
  const source = await create('Team checklist')
  await page.goto(source.url)
  await expect(editor(page)).toHaveAttribute('contenteditable', 'true')
  await editor(page).locator('.bn-inline-content').first().click()
  await page.keyboard.type('@Release handbook')
  await page.getByRole('option', { name: /Release handbook/ }).click()
  await expect
    .poll(
      async () => {
        const response = await page.request.get(`/api/v1/pages/${target.id}/backlinks`)
        return response.json()
      },
      { timeout: 15_000 },
    )
    .toEqual([expect.objectContaining({ id: source.id })])

  await page.goto(target.url)
  const toggle = page.getByRole('button', { name: /^Linked from/ })
  const section = page.getByRole('region', { name: /^Linked from/ })
  const backlink = section.getByRole('link', { name: /Team checklist/ })
  await expect(backlink).toBeVisible()
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await expect(backlink).toBeHidden()
  await page.reload()
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await toggle.click()
  await expect(backlink).toBeVisible()

  async function openBacklinksMenu() {
    await page.getByRole('button', { name: 'Page actions' }).click()
    await page.getByRole('menuitem', { name: /^Backlinks,/ }).press('ArrowRight')
  }
  const hide = page.getByRole('menuitemradio', { name: 'Hide', exact: true })
  const show = page.getByRole('menuitemradio', { name: 'Show', exact: true })
  await openBacklinksMenu()
  await hide.click()
  await expect(section).toHaveCount(0)
  await page.reload()
  await openBacklinksMenu()
  await expect(hide).toHaveAttribute('aria-checked', 'true')
  await expect(section).toHaveCount(0)
  await show.click()
  await expect(backlink).toBeVisible()
})
