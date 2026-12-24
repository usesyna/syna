import { expect, test } from '@playwright/test'
import type { Locator } from '@playwright/test'
import { addMember, createWorkspace, signedIn, signInAdmin } from './support'

test('create a private page and confirm its project audience', async ({ page }) => {
  await signInAdmin(page.request)
  const workspace = await createWorkspace(page.request, 'Privacy', 'privacy')
  const response = await page.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
    data: {
      name: 'Handbook',
      visibility: 'workspace',
      default_level_rank: 10,
      fact_review_mode: 'auto',
    },
  })
  expect(response.ok()).toBeTruthy()
  const project = await response.json()
  const url = `/w/${workspace.slug}/p/${project.slug}`
  await page.goto(url)
  await page.getByRole('main').getByRole('button', { name: 'New', exact: true }).click()
  await page.getByRole('menuitem', { name: 'New private page', exact: true }).click()
  await expect(page.getByText('Only you', { exact: true })).toBeVisible()
  await expect(page.getByText('Only you can see this page')).toBeVisible()
  await page.getByRole('button', { name: 'Share', exact: true }).last().click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('combobox').selectOption('project')
  await dialog.getByRole('button', { name: 'Preview access' }).click()
  await expect(dialog.getByText(/People who gain access/)).toBeVisible()
  // An obsolete confirmation must return the owner to the preview step.
  await page.route(
    '**/api/v1/pages/*/privacy',
    async (route) => {
      const body = route.request().postDataJSON()
      expect(body.preview_token).toBeTruthy()
      await route.continue({ postData: JSON.stringify({ ...body, preview_token: 'obsolete' }) })
    },
    { times: 1 },
  )
  await dialog.getByRole('button', { name: 'Confirm' }).click()
  await expect(dialog.getByRole('alert')).toBeVisible()
  await dialog.getByRole('button', { name: 'Preview access' }).click()
  await dialog.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Only you can see this page')).toHaveCount(0)
  await page.goto(url)
  await expect(page.getByRole('button', { name: 'My private pages' })).toHaveCount(0)
})

test('the private banner leaves page header actions reachable across layouts', async ({ page }) => {
  await signInAdmin(page.request)
  const workspace = await createWorkspace(page.request, 'Private Layout', 'private-layout')
  const projectResponse = await page.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
    data: { name: 'Notes', default_level_rank: 10 },
  })
  expect(projectResponse.ok()).toBe(true)
  const project = await projectResponse.json()
  await page.goto(`/w/${workspace.slug}/p/${project.slug}`)
  await page.getByRole('main').getByRole('button', { name: 'New', exact: true }).click()
  await page.getByRole('menuitem', { name: 'New private page', exact: true }).click()

  const banner = page.getByText('Only you can see this page', { exact: true }).locator('..')
  const action = (name: string) => page.getByRole('button', { name, exact: true })
  const title = page.getByRole('textbox', { name: 'Title', exact: true })
  const assertBelowBanner = async (...items: Locator[]) => {
    await expect(banner.getByRole('button', { name: 'Share' })).toBeVisible()
    const bannerBox = (await banner.boundingBox())!
    for (const item of items) {
      await expect(item).toBeVisible()
      await expect(item).toBeInViewport({ ratio: 1 })
      const box = (await item.boundingBox())!
      expect(box.y).toBeGreaterThanOrEqual(bannerBox.y + bannerBox.height)
    }
  }
  const assertActions = async (...names: string[]) => {
    const buttons = names.map(action)
    await assertBelowBanner(title, ...buttons)
    for (const button of buttons) await button.click({ trial: true })
  }

  await assertActions('Add icon', 'Add cover')
  const id = new URL(page.url()).pathname.split('/').at(-1)
  const fullWidth = await page.request.patch(`/api/v1/pages/${id}`, { data: { full_width: true } })
  expect(fullWidth.ok()).toBe(true)
  expect((await fullWidth.json()).full_width).toBe(true)
  await page.reload()
  await assertActions('Add icon', 'Add cover')

  await page.setViewportSize({ width: 390, height: 844 })
  await assertActions('Add icon', 'Add cover')
  const iconPicker = page.getByRole('dialog', { name: 'Icon' })
  await action('Add icon').click()
  await iconPicker.getByRole('group', { name: 'Suggested' }).getByRole('option').first().click()
  await assertActions('Change icon', 'Add cover')
  await action('Change icon').click()
  await iconPicker.getByRole('button', { name: 'Remove' }).click()

  await action('Add cover').click()
  await action('Pine').click()
  await assertActions('Add icon', 'Change cover')
  await action('Change cover').click()
  await expect(page.getByRole('group', { name: 'Colours' })).toBeVisible()
  await page.keyboard.press('Escape')

  const editor = page.locator('.bn-editor[contenteditable=true]')
  await expect(editor).toBeVisible()
  await expect(action('Unverified')).toHaveCount(0)
  await expect(action('Mark as reviewed')).toHaveCount(0)
  await editor.click()
  await page.keyboard.insertText('A note ready for review')
  await expect(action('Unverified')).toBeVisible()
  await expect(action('Mark as reviewed')).toBeVisible()
})

test('an editor sees a filtered collaboration session as read only', async ({ page, browser }) => {
  const request = page.request
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Filtered handbook', 'filtered-handbook')
  const project = await (
    await request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: {
        name: 'Notes',
        visibility: 'workspace',
        default_level_rank: 10,
        fact_review_mode: 'auto',
      },
    })
  ).json()
  const pages = `/api/v1/projects/${project.id}/pages`
  const draft = await (
    await request.post(pages, { data: { title: 'Private appendix', private: true } })
  ).json()
  const host = await (await request.post(pages, { data: { title: 'Shared handbook' } })).json()
  const path = `/w/${workspace.slug}/p/${project.slug}/pages`
  await page.goto(`${path}/${draft.id}`)
  await expect(page.getByText('Only you can see this page')).toBeVisible()
  await page.goto(`${path}/${host.id}`)
  const editor = page.locator('.bn-editor')
  await expect(editor).toHaveAttribute('contenteditable', 'true')
  await editor.click()
  await page.keyboard.type('Shared paragraph. @')
  await page.getByRole('option', { name: /Private appendix/ }).click()
  await expect(editor).toContainText('Private appendix')
  await expect(page.getByRole('status').filter({ hasText: /^Saved$/ })).toBeVisible()

  const person = {
    name: 'Handbook Editor',
    email: 'handbook-editor@example.com',
    password: 'shared-handbook-editor',
  }
  await addMember(request, browser, workspace.id, person)
  const context = await signedIn(browser, person)
  try {
    const reader = await context.newPage()
    await reader.goto(`${path}/${host.id}`)
    await expect(reader.locator('.bn-editor')).toContainText('Shared paragraph.')
    await expect(reader.locator('.bn-editor')).not.toContainText('Private appendix')
    await expect(reader.locator('.bn-editor')).toHaveAttribute('contenteditable', 'false')
    await expect(reader.getByRole('status').filter({ hasText: /^Read only$/ })).toBeVisible()
  } finally {
    await context.close()
  }
})
