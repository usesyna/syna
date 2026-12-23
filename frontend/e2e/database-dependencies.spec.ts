import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

// Rows that wait for others: arrows on the timeline, drawn by hand, and dates that follow.
test('a timeline shows what waits for what and moves it along', async ({ page }) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Plans', 'plans')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const plan = await (
    await request.post(`/api/v1/projects/${projects[0].id}/databases`, { data: { title: 'Plan' } })
  ).json()
  const url = `/api/v1/databases/${plan.id}`
  const property = async (name: string, type: string, config = {}) => {
    await request.post(`${url}/properties`, { data: { name, type, config } })
    const found = await (await request.get(url)).json()
    return found.properties.find((prop: { name: string }) => prop.name === name).id as string
  }
  const when = await property('When', 'date')
  const waits = await property('Waits for', 'relation', { database_id: plan.id })
  const day = (offset: number) => {
    const date = new Date()
    date.setDate(date.getDate() + offset)
    return [date.getFullYear(), date.getMonth() + 1, date.getDate()]
      .map((part) => String(part).padStart(2, '0'))
      .join('-')
  }
  const ids: string[] = []
  for (const [title, from, to] of [
    ['Design', 0, 2],
    ['Build', 3, 5],
    ['Launch', 6, 7],
  ] as const) {
    const values: Record<string, unknown> = { [when]: { start: day(from), end: day(to) } }
    if (title === 'Build') values[waits] = [ids[0]]
    const made = await request.post(`${url}/rows`, { data: { title, values } })
    expect(made.ok()).toBe(true)
    ids.push((await made.json()).id)
  }
  await page.goto(`/w/plans/p/${projects[0].slug}/pages/${plan.id}`)

  // The relation becomes a dependency from its settings.
  await page.getByRole('button', { name: 'Waits for', exact: true }).click()
  await page.getByRole('menuitem', { name: /edit/i }).first().click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Rows wait for the ones linked here').click()
  await expect(dialog.getByLabel('When a date changes')).toHaveValue('overlap')
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-settings.png` })
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(dialog).toBeHidden()

  const made = await request.post(`${url}/views`, { data: { name: 'Plan', layout: 'timeline' } })
  expect(made.ok()).toBe(true)
  await page.reload()
  await page.getByRole('tab', { name: 'Plan', exact: true }).click()
  const arrows = page.getByTestId('timeline-arrows').locator('g')
  await expect(arrows).toHaveCount(1)

  // Launch waits for Build: drawn from the end of one bar onto the other row.
  const bar = (title: string) => page.getByRole('button', { name: new RegExp(`^${title}, from`) })
  await bar('Build').hover()
  const handle = (await page.locator(`[data-link-from="${ids[1]}"]`).boundingBox())!
  const target = (await bar('Launch').boundingBox())!
  await page.mouse.move(handle.x + 6, handle.y + 6)
  await page.mouse.down()
  await page.mouse.move(target.x + 10, target.y + 10, { steps: 6 })
  await page.mouse.up()
  await expect(arrows).toHaveCount(2)

  // Design takes three days longer: Build and Launch start later.
  await bar('Design').focus()
  for (let press = 0; press < 3; press++) {
    await page.keyboard.press('Alt+Shift+ArrowRight')
    await page.waitForTimeout(400)
  }
  const start = async (id: string) =>
    (await (await request.get(`/api/v1/database-rows/${id}`)).json()).values[when].start
  await expect.poll(() => start(ids[1]!)).toBe(day(6))
  await expect.poll(() => start(ids[2]!)).toBe(day(9))
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-timeline.png` })
  expect(problems).toEqual([])
})
