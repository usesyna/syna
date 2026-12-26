import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

// Rows inside rows in a table, and a board split into lanes.
test('rows hold sub-items and a board splits into lanes', async ({ page }) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Nesting', 'nesting')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const jobs = await (
    await request.post(`/api/v1/projects/${projects[0].id}/databases`, { data: { title: 'Jobs' } })
  ).json()
  const url = `/api/v1/databases/${jobs.id}`
  const property = async (name: string, type: string) => {
    const made = await request.post(`${url}/properties`, { data: { name, type } })
    expect(made.ok()).toBe(true)
    const found = await (await request.get(url)).json()
    return found.properties.find((prop: { name: string }) => prop.name === name).id as string
  }
  const city = await property('City', 'text')
  const done = await property('Done', 'checkbox')
  for (const [title, place, state] of [
    ['Trip', 'Rome', true],
    ['Fair', 'Turin', false],
  ])
    await request.post(`${url}/rows`, {
      data: { title, values: { [city]: place, [done]: state } },
    })
  const board = await (
    await request.post(`${url}/views`, {
      data: { name: 'Board', layout: 'board', config: { group_by: done } },
    })
  ).json()

  await page.goto(`/w/nesting/p/${projects[0].slug}/pages/${jobs.id}`)
  const row = (title: string) => page.locator('[data-row-id]').filter({ hasText: title })
  await expect(row('Trip')).toBeVisible()
  await page.getByRole('button', { name: 'View settings' }).click()
  const nesting = page.getByRole('switch', { name: 'Sub-items' })
  await nesting.click()
  await expect(nesting).toBeChecked()
  await expect(page.getByRole('columnheader', { name: /Parent item/ })).toBeVisible()
  await page.keyboard.press('Escape')

  await row('Trip').locator('[data-col="0"]').click({ button: 'right' })
  await page.getByRole('menuitem', { name: 'Add a sub-item' }).click()
  const editor = page.locator('[data-row-id] [data-col="0"]').locator('input, textarea')
  await expect(editor).toBeFocused()
  await page.keyboard.type('Hotel')
  await page.keyboard.press('Enter')
  await expect(row('Hotel').first()).toBeVisible()
  const toggle = page.getByRole('button', { name: 'Trip: 1 sub-items' })
  await expect(toggle).toHaveAttribute('aria-expanded', 'true')
  const titles = () =>
    page
      .locator('[data-row-id] [data-col="0"]')
      .evaluateAll((cells) => cells.map((cell) => cell.textContent?.replace('Open', '').trim()))
  await expect.poll(titles).toEqual(['Trip', 'Hotel', 'Fair'])
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-tree.png` })
  await toggle.click()
  await expect.poll(titles).toEqual(['Trip', 'Fair'])

  await page.goto(`/w/nesting/p/${projects[0].slug}/pages/${jobs.id}?v=${board.id}`)
  await page.getByRole('button', { name: 'View settings' }).click()
  await page.getByLabel('Lanes by').selectOption({ label: 'City' })
  await page.keyboard.press('Escape')
  const rome = page.getByRole('region', { name: 'Lane Rome' })
  await expect(rome.getByRole('button', { name: /Trip/ })).toBeVisible()
  await expect(rome.getByRole('button', { name: /Fair/ })).toHaveCount(0)
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-lanes.png` })
  await rome
    .locator('[data-board-column="false"]')
    .getByRole('button', { name: 'New', exact: true })
    .click()
  await expect(rome.getByRole('textbox')).toBeFocused()
  await page.keyboard.type('Museum')
  await page.keyboard.press('Enter')
  await expect(rome.getByRole('button', { name: /Museum/ })).toBeVisible()
  await expect(
    page.getByRole('region', { name: 'Lane Turin' }).getByRole('button', { name: /Museum/ }),
  ).toHaveCount(0)
  expect(problems).toEqual([])
})
