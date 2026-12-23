import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

test('a form asks a field only when it is needed, and a view starts rows from a template', async ({
  page,
}) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Forms', 'forms')
  const [project] = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const post = async (path: string, data: object) =>
    await (await request.post(`/api/v1${path}`, { data })).json()
  const database = await post(`/projects/${project.id}/databases`, { title: 'Reports' })
  await post(`/databases/${database.id}/properties`, { name: 'Urgent', type: 'checkbox' })
  await post(`/databases/${database.id}/properties`, { name: 'Reason', type: 'text' })
  await post(`/databases/${database.id}/templates`, { name: 'Bug', title: 'New bug' })
  await post(`/databases/${database.id}/views`, { name: 'Report', layout: 'form' })
  const base = `/w/forms/p/${project.slug}/pages/${database.id}`

  await page.goto(base)
  await page.getByRole('tab', { name: 'Report' }).click()
  for (const name of ['Name', 'Urgent', 'Reason']) {
    const add = page.getByLabel('Add field')
    const option = add.locator('option', { hasText: name })
    await add.selectOption((await option.getAttribute('value'))!)
  }
  await page.locator('summary', { hasText: 'Reason' }).click()
  await page.getByLabel('Show this field').selectOption({ label: 'Urgent' })
  await expect(page.getByRole('checkbox', { name: 'Yes' })).toBeChecked()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-builder.png` })
  await page.getByRole('checkbox', { name: /^Let project members submit/ }).check()
  await page.getByRole('button', { name: 'Save form' }).click()
  await expect(page.getByText('Form saved')).toBeVisible()
  await page.getByRole('switch', { name: 'Accept responses' }).click()
  const address = await page.getByLabel('Internal form link').inputValue()

  await page.goto(address)
  await page.getByRole('textbox').first().fill('Broken page')
  await expect(page.getByLabel('Reason')).toHaveCount(0)
  await page.getByRole('checkbox', { name: 'Urgent' }).check()
  await expect(page.getByLabel('Reason')).toBeVisible()
  await page.getByLabel('Reason').fill('Customers wait')
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-form.png` })

  await page.goto(base)
  await page.getByRole('button', { name: 'View settings' }).click()
  await page.getByLabel('New rows start from').selectOption({ label: 'Bug' })
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-settings.png` })
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: 'New', exact: true }).first().click()
  await expect(page.getByText('New bug').first()).toBeVisible()
  expect(problems).toEqual([])
})
