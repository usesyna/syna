import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

// One column names a person, a day and a page of another project, and filters by them.
test('a column mentions people, days and pages of any project', async ({ page }) => {
  test.setTimeout(60_000)
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Ops team', 'ops-team')
  const me = await (await request.get('/api/v1/auth/me')).json()
  const name = (me.user ?? me).name as string
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const other = await (
    await request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name: 'Legal', default_level_rank: 10 },
    })
  ).json()
  await request.post(`/api/v1/projects/${other.id}/pages`, {
    data: { title: 'Supplier contract', icon: '📜' },
  })
  const database = await (
    await request.post(`/api/v1/projects/${projects[0].id}/databases`, {
      data: { title: 'Decisions' },
    })
  ).json()
  const url = `/api/v1/databases/${database.id}`
  for (const title of ['Change supplier', 'Hire a designer'])
    await request.post(`${url}/rows`, { data: { title } })

  await page.goto(`/w/ops-team/p/${projects[0].slug}/pages/${database.id}`)
  const table = page.getByRole('grid')
  await expect(table.getByText('Change supplier')).toBeVisible()
  await table.getByRole('button', { name: /Add a property/ }).click()
  await page.getByRole('option', { name: /^Mentions/ }).click()
  await expect(table.getByRole('columnheader', { name: /Mentions/ })).toBeVisible()

  const row = table.getByRole('row').filter({ hasText: 'Change supplier' })
  await expect(page.getByRole('option')).toHaveCount(0)
  const search = page.getByPlaceholder('Name, title or date')
  await row.locator('[role=gridcell][data-col="1"]').click()
  await expect(search).toBeFocused()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-open.png` })
  await page.getByRole('option', { name: new RegExp(name) }).click()
  await search.fill('2027-03-09')
  await page.getByRole('option', { name: /Mar 9/ }).click()
  await search.fill('suppl')
  const contract = page.getByRole('option', { name: /Supplier contract/ })
  await expect(contract).toContainText('Legal', { timeout: 30_000 })
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-picker.png` })
  await contract.click()
  await page.keyboard.press('Escape')
  await expect(row).toContainText(`@${name}`)
  await expect(row.locator('time')).toContainText('Mar 9')
  const link = row.getByRole('button', { name: /Supplier contract/ })
  await expect(link).toBeVisible()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-table.png` })

  // The rows that mention whoever looks.
  await page
    .getByRole('button', { name: /^Filter/ })
    .first()
    .click()
  await page
    .getByRole('button', { name: /Add a (condition|filter)/ })
    .first()
    .click()
  await page.getByRole('combobox', { name: 'Property' }).last().selectOption({ label: 'Mentions' })
  await expect(table.getByText('Hire a designer')).toHaveCount(0)
  await expect(row).toBeVisible()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-filter.png` })
  await page.keyboard.press('Escape')

  // On the page of the row, then to the page of the other project.
  const rows = await (await request.post(`${url}/query`, { data: {} })).json()
  const first = rows.rows.find((item: { title: string }) => item.title === 'Change supplier')
  await page.goto(`/w/ops-team/p/${projects[0].slug}/pages/${first.id}`)
  const chip = page.getByRole('button', { name: /Supplier contract/ })
  await expect(chip).toBeVisible()
  if (process.env.SHOT) {
    await page.emulateMedia({ colorScheme: 'dark' })
    await page.setViewportSize({ width: 360, height: 740 })
    await page.waitForTimeout(600)
    await page.screenshot({ path: `${process.env.SHOT}-row-phone.png` })
  }
  await chip.click()
  await expect(page.getByRole('heading', { name: 'Supplier contract' })).toBeVisible()
  expect(problems).toEqual([])
})
