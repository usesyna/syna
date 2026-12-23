import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

test('a row that comes back every week is set up from the database', async ({ page }) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Recurring', 'recurring-rows')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const database = await (
    await request.post(`/api/v1/projects/${projects[0].id}/databases`, {
      data: { title: 'Meetings' },
    })
  ).json()
  await request.post(`/api/v1/databases/${database.id}/templates`, {
    data: { name: 'Weekly point', title: 'Weekly point' },
  })

  await page.goto(`/w/recurring-rows/p/${projects[0].slug}/pages/${database.id}`)
  await page.getByRole('button', { name: /automations/ }).click()
  await page.getByRole('button', { name: 'Recurring row' }).click()
  await page.getByLabel('When').selectOption('friday')
  await page.getByLabel('Time').fill('08:30')
  await expect(page.getByLabel('Template', { exact: true })).toContainText('Weekly point')
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-form.png` })
  await page.getByRole('button', { name: 'Save rule' }).click()
  await expect(page.getByText('Create “Weekly point”')).toBeVisible()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-list.png` })
  await page.getByRole('button', { name: 'Edit', exact: true }).click()
  await expect(page.getByLabel('When')).toHaveValue('friday')
  await expect(page.getByLabel('Time')).toHaveValue('08:30')
  expect(problems).toEqual([])
})
