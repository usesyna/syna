import { expect, test } from '@playwright/test'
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
  await page.getByRole('button', { name: 'New private page', exact: true }).click()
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
