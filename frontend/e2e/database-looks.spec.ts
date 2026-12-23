import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

// How a table looks: progress bars, frozen columns, conditional colors, one-row relations.
test('a table shows bars, colors its rows and keeps its first columns', async ({ page }) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Looks', 'looks')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const make = async (title: string) =>
    (await request.post(`/api/v1/projects/${projects[0].id}/databases`, { data: { title } })).json()
  const clients = await make('Clients')
  const jobs = await make('Jobs')
  const url = `/api/v1/databases/${jobs.id}`
  const property = async (name: string, type: string, config = {}) => {
    const made = await request.post(`${url}/properties`, { data: { name, type, config } })
    expect(made.ok()).toBe(true)
    const found = await (await request.get(url)).json()
    return found.properties.find((prop: { name: string }) => prop.name === name).id as string
  }
  const done = await property('Done', 'number', { show_as: 'bar', target: 200, format: 'number' })
  const ring = await property('Ring', 'number', { show_as: 'ring' })
  const client = await property('Client', 'relation', { database_id: clients.id, single: true })
  for (const name of ['One', 'Two', 'Three', 'Four', 'Five', 'Six']) await property(name, 'text')
  await property('Half', 'formula', {
    expression: 'prop("Done") / 2',
    show_as: 'bar',
    target: 100,
  })
  for (const title of ['Acme', 'Beta'])
    await request.post(`/api/v1/databases/${clients.id}/rows`, { data: { title, values: {} } })
  for (const [title, value] of [
    ['Big job', 180],
    ['Small job', 20],
  ])
    await request.post(`${url}/rows`, { data: { title, values: { [done]: value, [ring]: value } } })

  await page.goto(`/w/looks/p/${projects[0].slug}/pages/${jobs.id}`)
  const cell = (row: number, col: number) =>
    page.locator(`[data-cell][data-row="${row}"][data-col="${col}"]`)
  await expect(cell(0, 1)).toContainText('180')
  // A calculated number is drawn against its target too.
  await expect(cell(0, 10)).toContainText('90')
  await expect(cell(0, 10).locator('[style="width: 90%;"]')).toBeAttached()

  // A color for the jobs above 100.
  await page.getByRole('button', { name: 'View settings' }).click()
  await page.getByRole('button', { name: 'Conditional colors' }).click()
  const dialog = page.getByRole('dialog', { name: 'Conditional colors' })
  await dialog.getByRole('button', { name: 'Add a color' }).click()
  await dialog.getByLabel('Condition', { exact: true }).selectOption('greater_than')
  await dialog.getByLabel('Value', { exact: true }).fill('100')
  await dialog.getByRole('radio', { name: 'Green' }).click()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-colors.png` })
  await dialog.getByRole('button', { name: 'Save' }).click()
  const row = (title: string) => page.locator('[data-row-id]').filter({ hasText: title })
  await expect(row('Big job')).toHaveClass(/bg-success-soft/)
  await expect(row('Small job')).not.toHaveClass(/bg-success-soft/)

  // The color follows the value as it is edited.
  await cell(1, 1).dblclick()
  await page.keyboard.press('ControlOrMeta+a')
  await page.keyboard.type('150')
  await page.keyboard.press('Enter')
  await expect(row('Small job')).toHaveClass(/bg-success-soft/)

  // Frozen up to Done, the two columns stay while the rest scrolls.
  await page.getByRole('button', { name: 'Done', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Freeze up to this column' }).click()
  await expect(cell(0, 1)).toHaveCSS('position', 'sticky')
  const before = await cell(0, 1).boundingBox()
  await cell(0, 9).scrollIntoViewIfNeeded()
  const after = await cell(0, 1).boundingBox()
  expect(Math.abs(after!.x - before!.x)).toBeLessThan(2)
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-frozen.png` })

  // A relation to one row: the second choice takes the place of the first.
  await cell(0, 3).click()
  for (const name of ['Acme', 'Beta']) {
    await page.keyboard.press('Enter')
    await page.getByRole('option', { name }).click()
    await expect(cell(0, 3)).toContainText(name)
  }
  await expect(cell(0, 3)).not.toContainText('Acme')
  expect(client).toBeTruthy()
  expect(problems).toEqual([])
})
