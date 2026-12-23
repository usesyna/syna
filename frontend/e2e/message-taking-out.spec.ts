import { expect, test } from '@playwright/test'
import type { APIRequestContext } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

async function create<T = { id: string }>(
  request: APIRequestContext,
  path: string,
  data: object,
): Promise<T> {
  const response = await request.post(`/api/v1/${path}`, { data })
  expect(response.ok(), await response.text()).toBe(true)
  return response.json()
}

// A message becomes a task that stays live under it, and is forwarded with its text quoted.
test('a message becomes a live row and is forwarded', async ({ page }) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Taking out', 'taking-out')
  const project = await create(request, `workspaces/${workspace.id}/projects`, {
    name: 'Work',
    visibility: 'workspace',
    default_level_rank: 10,
    fact_review_mode: 'auto',
  })
  const clients = await create(request, `projects/${project.id}/databases`, { title: 'Clients' })
  await create(request, `databases/${clients.id}/rows`, { title: 'Acme' })
  const tasks = await create(request, `projects/${project.id}/databases`, { title: 'Tasks' })
  await create(request, `databases/${tasks.id}/properties`, {
    name: 'Client',
    type: 'relation',
    config: { database_id: clients.id },
  })
  await create(request, `databases/${tasks.id}/properties`, { name: 'State', type: 'status' })
  const here = await create(request, `projects/${project.id}/channels`, { name: 'sales' })
  const there = await create(request, `projects/${project.id}/channels`, { name: 'delivery' })
  await create(request, `conversations/${here.id}/messages`, { body: 'Send the offer to Acme' })

  await page.goto(`/messages/${here.id}`)
  const message = page.getByRole('article').filter({ hasText: 'Send the offer to Acme' }).first()
  await message.hover()
  await message.getByRole('button', { name: 'More actions' }).click()
  await page.getByRole('menuitem', { name: 'Create a task or decision…' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Where').selectOption({ label: 'Tasks' })
  await expect(dialog.getByLabel('Title')).toHaveValue('Send the offer to Acme')
  await dialog.getByLabel(/^Client/).selectOption({ label: 'Acme' })
  await page.screenshot({ path: test.info().outputPath('1-dialog.png') })
  await dialog.getByRole('button', { name: 'Create' }).click()

  const status = message.getByRole('combobox', { name: 'State of Send the offer to Acme' })
  await expect(status).toBeVisible()
  const options = await status.locator('option').allTextContents()
  const saved = page.waitForResponse(
    (response) =>
      response.request().method() === 'PATCH' && response.url().includes('/database-rows/'),
  )
  await status.selectOption({ label: options.at(-1)! })
  expect((await saved).ok()).toBe(true)

  await message.hover()
  await message.getByRole('button', { name: 'More actions' }).click()
  await page.getByRole('menuitem', { name: 'Forward…' }).click()
  await dialog.getByLabel('To').selectOption({ label: '#delivery' })
  await dialog.getByLabel(/^Add a message/).fill('For you')
  await dialog.getByRole('button', { name: 'Forward' }).click()
  await expect(dialog).toHaveCount(0)
  await page.screenshot({ path: test.info().outputPath('2-live-row.png') })

  await page.goto(`/messages/${there.id}`)
  const forwarded = page.getByRole('article').filter({ hasText: 'For you' })
  await expect(forwarded.getByRole('blockquote')).toContainText('Send the offer to Acme')
  await page.screenshot({ path: test.info().outputPath('3-forwarded.png') })
  expect(problems).toEqual([])
})
