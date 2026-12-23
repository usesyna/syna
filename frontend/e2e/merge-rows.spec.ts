import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

test('two duplicate rows become one with the values of both', async ({ page }) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Merge', 'merge-rows')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const database = await (
    await request.post(`/api/v1/projects/${projects[0].id}/databases`, {
      data: { title: 'Companies' },
    })
  ).json()
  const city = await (
    await request.post(`/api/v1/databases/${database.id}/properties`, {
      data: { name: 'City', type: 'text' },
    })
  ).json()
  for (const [title, value] of [
    ['ACME', null],
    ['Acme srl', 'Turin'],
  ])
    await request.post(`/api/v1/databases/${database.id}/rows`, {
      data: { title, values: { [city.id]: value } },
    })

  await page.goto(`/w/merge-rows/p/${projects[0].slug}/pages/${database.id}`)
  await page.getByRole('checkbox', { name: 'Select ACME', exact: true }).check({ force: true })
  await page.getByRole('checkbox', { name: 'Select Acme srl', exact: true }).check({ force: true })
  await page.getByRole('button', { name: 'Merge', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: 'Merge duplicate rows' })
  await dialog.getByRole('radio', { name: 'ACME', exact: true }).check()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-dialog.png` })
  await dialog.getByRole('button', { name: 'Merge 2 rows' }).click()
  await expect(dialog).toHaveCount(0)
  await expect(page.getByText('Turin')).toBeVisible()
  await expect(page.getByText('Acme srl', { exact: true })).toHaveCount(0)
  expect(problems).toEqual([])
})
