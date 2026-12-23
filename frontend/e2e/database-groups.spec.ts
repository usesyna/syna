import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

// Rows grouped by month and by checkbox, and a filter on a period.
test('a table is grouped by the months of a date and filtered on a period', async ({ page }) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Groups', 'groups')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const database = await (
    await request.post(`/api/v1/projects/${projects[0].id}/databases`, { data: { title: 'Jobs' } })
  ).json()
  const url = `/api/v1/databases/${database.id}`
  const due = await (
    await request.post(`${url}/properties`, { data: { name: 'Due', type: 'date' } })
  ).json()
  const id = due.properties
    ? due.properties.find((prop: { name: string }) => prop.name === 'Due').id
    : due.id
  const today = new Date().toISOString().slice(0, 10)
  for (const [title, start] of [
    ['Old job', '2020-03-05'],
    ['Older job', '2020-03-20'],
    ['Current job', today],
  ]) {
    const made = await request.post(`${url}/rows`, { data: { title, values: { [id]: { start } } } })
    expect(made.ok()).toBe(true)
  }
  await page.goto(`/w/groups/p/${projects[0].slug}/pages/${database.id}`)
  await page.getByRole('button', { name: 'Group', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Due' }).click()
  await expect(page.getByText('March 2020')).toBeVisible()
  await page.getByRole('button', { name: /Due/ }).first().click()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-menu.png` })
  await page.getByRole('menuitem', { name: 'Year' }).click()
  await expect(page.getByText('2020', { exact: true })).toBeVisible()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-year.png` })
  await page.getByRole('button', { name: 'Filter', exact: true }).click()
  await page.getByRole('button', { name: 'Add a condition' }).click()
  await page.getByLabel('Property', { exact: true }).selectOption({ label: 'Due' })
  await page.getByLabel('Condition', { exact: true }).selectOption({ label: 'is within' })
  await page.getByLabel('Value', { exact: true }).selectOption({ label: 'The past days' })
  await expect(page.getByLabel('Number of days, today included')).toHaveValue('7')
  await expect(page.getByRole('gridcell', { name: 'Old job', exact: true })).toHaveCount(0)
  await expect(page.getByRole('gridcell', { name: 'Current job', exact: true })).toBeVisible()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-filter.png` })
  expect(problems).toEqual([])
})
