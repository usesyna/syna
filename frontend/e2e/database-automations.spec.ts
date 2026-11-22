import { expect, test } from '@playwright/test'
import { signInAdmin } from './support'

test('preview, save and run a row automation from its database', async ({ page }) => {
  const api = page.request
  await signInAdmin(api)
  const workspace = await (
    await api.post('/api/v1/workspaces', {
      data: { name: 'Automation workshop' },
    })
  ).json()
  const [project] = await (await api.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const created = await api.post(`/api/v1/projects/${project.id}/databases/from-preset`, {
    data: { preset: 'issue-tracker' },
  })
  expect(created.ok()).toBeTruthy()
  const database = await created.json()
  const status = database.properties.find(
    (property: { type: string }) => property.type === 'status',
  )
  const completed = database.properties.find(
    (property: { name: string }) => property.name === 'Completed on',
  )
  const done = status.config.options.find(
    (option: { group: string }) => option.group === 'complete',
  )
  const prepared = await api.post(`/api/v1/databases/${database.id}/rows`, {
    data: { title: 'Already triaged', values: { [status.id]: done.id } },
  })
  expect(prepared.ok()).toBeTruthy()
  const existing = await prepared.json()
  await page.goto(`/w/${workspace.slug}/p/${project.slug}/pages/${database.id}`)
  await page.getByRole('button', { name: 'Database actions' }).click()
  await page.getByRole('menuitem', { name: 'Automations' }).click()
  const panel = page.getByRole('region', { name: 'Automations', exact: true })
  await panel.getByRole('button', { name: 'New', exact: true }).click()
  await panel.getByRole('button', { name: 'Record completion date' }).click()
  await expect(panel.getByRole('button', { name: 'Status becomes Done' })).toBeVisible()
  await panel.getByRole('button', { name: 'Test rule' }).click()
  await expect(panel.getByRole('heading', { name: '1 recent row would change' })).toBeVisible()
  await expect(page.locator('[data-automation-preview]')).toContainText('Already triaged')
  const unchanged = await (await api.get(`/api/v1/database-rows/${existing.id}`)).json()
  expect(unchanged.values[completed.id] ?? null).toBeNull()
  await panel.getByRole('button', { name: 'Save rule' }).click()
  await expect(page.getByRole('button', { name: '1 automation', exact: true })).toBeVisible()

  const row = await (
    await api.post(`/api/v1/databases/${database.id}/rows`, {
      data: { title: 'Ready to close' },
    })
  ).json()
  const update = await api.patch(`/api/v1/database-rows/${row.id}`, {
    data: { base_version: row.version, values: { [status.id]: done.id } },
  })
  expect(update.ok(), await update.text()).toBeTruthy()
  await expect
    .poll(async () => {
      const resolved = await (await api.get(`/api/v1/database-rows/${row.id}`)).json()
      return resolved.values[completed.id]?.start
    })
    .toMatch(/^\d{4}-\d{2}-\d{2}$/)
  const rule = panel.getByRole('listitem').filter({ hasText: 'Record completion date' })
  await rule.getByRole('button', { name: 'History' }).click()
  await expect(panel.getByText('Property changed', { exact: true })).toBeVisible()
  await panel.getByRole('button', { name: 'Open full page' }).click()
  await expect(panel.getByRole('radio', { name: 'History', exact: true })).toBeChecked()
  await panel.getByRole('radio', { name: 'Rules', exact: true }).click()
  await rule.getByRole('button', { name: 'Edit', exact: true }).click()
  await panel.getByRole('textbox', { name: 'Rule name' }).fill('Set completion date')
  await panel.getByRole('button', { name: 'Save rule' }).click()
  const renamed = panel.getByRole('listitem').filter({ hasText: 'Set completion date' })
  const toggle = renamed.getByRole('switch')
  await toggle.click()
  await expect(toggle).not.toBeChecked()
  await renamed.getByRole('button', { name: 'Delete rule' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Delete rule' }).click()
  await expect(renamed).toHaveCount(0)
})
