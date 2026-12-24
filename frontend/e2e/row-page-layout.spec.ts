import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin } from './support'

// Where the page of a row shows its properties: the nearest choice wins.
test('the properties of a row move from the workspace down to its own page', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await signInAdmin(page.request)
  const api = page.request
  const workspace = await createWorkspace(api, 'Row layout', 'row-layout')
  const project = await (
    await api.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name: 'Clients', default_level_rank: 10 },
    })
  ).json()
  const database = await (
    await api.post(`/api/v1/projects/${project.id}/databases`, { data: { title: 'Companies' } })
  ).json()
  await api.post(`/api/v1/databases/${database.id}/properties`, {
    data: { name: 'Sector', type: 'text' },
  })
  const row = await (
    await api.post(`/api/v1/databases/${database.id}/rows`, { data: { title: 'Farm' } })
  ).json()
  const path = `/w/row-layout/p/${project.slug}/pages/${row.id}`
  const panel = page.getByRole('complementary', { name: 'Properties' })

  await page.goto(path)
  await expect(page.getByRole('region', { name: 'Properties' })).toBeVisible()
  await expect(panel).toHaveCount(0)

  await page.goto('/settings/w/row-layout/pages')
  const setting = page.getByRole('radiogroup', { name: 'Properties of rows' })
  await expect(setting.getByRole('radio', { name: /^Same as the server/ })).toBeChecked()
  await setting.getByRole('radio', { name: 'Side panel' }).click()
  await expect(setting.getByRole('radio', { name: 'Side panel' })).toBeChecked()

  await page.goto(path)
  await expect(panel).toBeVisible()

  await page.getByRole('button', { name: 'Page actions' }).click()
  await page.getByRole('menuitem', { name: /^Properties/ }).press('ArrowRight')
  await page.getByRole('menuitemradio', { name: 'Above the text' }).click()
  await expect(panel).toHaveCount(0)
  await expect(page.getByRole('region', { name: 'Properties' })).toBeVisible()
  await page.reload()
  await expect(page.getByRole('region', { name: 'Properties' })).toBeVisible()
  await expect(panel).toHaveCount(0)
})
