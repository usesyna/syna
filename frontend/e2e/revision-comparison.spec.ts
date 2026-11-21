import { expect, test } from '@playwright/test'

test('compare saved and current versions, then restore one block', async ({ page }) => {
  const account = {
    email: 'revisions@example.com',
    password: 'chronicle-comparison',
    name: 'Grace Tester',
  }
  const setup = await page.request.post('/api/v1/auth/setup', {
    data: { ...account, setup_token: 'e2e-setup-token' },
  })
  expect(setup.ok()).toBe(true)
  const workspaceResponse = await page.request.post('/api/v1/workspaces', {
    data: { name: 'Revision history' },
  })
  expect(workspaceResponse.ok()).toBe(true)
  const workspace = await workspaceResponse.json()
  const projectResponse = await page.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
    data: {
      name: 'Handbook',
      visibility: 'workspace',
      default_level_rank: 10,
      fact_review_mode: 'auto',
    },
  })
  expect(projectResponse.ok()).toBe(true)
  const project = await projectResponse.json()
  const create = await page.request.post(`/api/v1/projects/${project.id}/pages`, {
    data: { title: 'Launch plan' },
  })
  expect(create.ok()).toBe(true)
  const doc = await create.json()
  const api = `/api/v1/pages/${doc.id}`
  const initial = await page.request.put(`${api}/content`, {
    data: { base_version: 0, text: 'Launch in April\nKeep the checklist.' },
  })
  expect(initial.ok()).toBe(true)
  const oldResponse = await page.request.post(`${api}/revisions`, {
    data: { label: 'Before the rewrite' },
  })
  expect(oldResponse.ok()).toBe(true)
  const old = await oldResponse.json()
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto(`/w/${workspace.slug}/p/${project.slug}/pages/${doc.id}`)

  const documentEditor = page.locator('.bn-editor')
  const changes: [string, string][] = [
    ['Launch in April', 'Launch in May'],
    ['Keep the checklist.', 'Keep the updated checklist.'],
  ]
  for (const [oldText, newText] of changes) {
    const block = documentEditor.locator('.bn-inline-content').filter({ hasText: oldText })
    await block.click()
    await block.evaluate((element) => {
      const range = document.createRange()
      range.selectNodeContents(element)
      const selection = window.getSelection()!
      selection.removeAllRanges()
      selection.addRange(range)
    })
    await page.keyboard.insertText(newText)
  }
  await expect
    .poll(async () => {
      const content = await (await page.request.get(`${api}/content`)).json()
      return content.text
    })
    .toBe('Launch in May\nKeep the updated checklist.')
  const newerResponse = await page.request.post(`${api}/revisions`, {
    data: { label: 'After the rewrite' },
  })
  expect(newerResponse.ok()).toBe(true)
  const newer = await newerResponse.json()

  await page.getByRole('button', { name: 'Versions', exact: true }).click()
  await page.getByRole('button', { name: 'Compare versions' }).click()
  const comparison = page.getByRole('dialog', { name: 'Compare versions' })
  await comparison.getByRole('combobox', { name: 'From', exact: true }).selectOption(old.id)
  await comparison.getByRole('combobox', { name: 'To', exact: true }).selectOption(newer.id)
  const rows = comparison.getByRole('list', { name: 'Compared blocks' })
  await expect(rows.locator('del').first()).toHaveText('April')
  await expect(rows.locator('ins').first()).toHaveText('May')
  await expect(rows.getByText(/Grace Tester/)).toHaveCount(2)
  await expect(rows.getByRole('button', { name: 'Restore this block' })).toHaveCount(0)

  await comparison.getByRole('radio', { name: 'Side by side' }).click()
  await expect(rows.getByText('Launch in April', { exact: true })).toBeVisible()
  await expect(rows.getByText('Launch in May', { exact: true })).toBeVisible()

  await page.setViewportSize({ width: 390, height: 844 })
  await expect(comparison.getByRole('radio', { name: 'Side by side' })).toBeHidden()
  await expect(rows.locator('del').first()).toHaveText('April')
  await comparison.getByRole('combobox', { name: 'To', exact: true }).selectOption('')
  const launch = rows.getByRole('listitem').filter({ hasText: 'Launch in' })
  await launch.getByRole('button', { name: 'Restore this block' }).click()
  const confirm = page.getByRole('dialog', { name: 'Restore this block' })
  await confirm.getByRole('button', { name: 'Restore', exact: true }).click()
  await expect(launch).toContainText('Launch in April')
  await expect(launch.getByRole('button', { name: 'Restore this block' })).toHaveCount(0)
  await comparison.getByRole('button', { name: 'Close versions' }).click()

  await expect(documentEditor).toContainText('Launch in April')
  await expect(documentEditor).toContainText('Keep the updated checklist.')
})
