import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin } from './support'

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
  await dialog.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Only you can see this page')).toHaveCount(0)
  await page.goto(url)
  await expect(page.getByRole('button', { name: 'My private pages' })).toHaveCount(0)
})
