import { expect, test } from '@playwright/test'
import { attemptSuffix, createWorkspace, signInAdmin } from './support'

// An admin has old messages deleted: they see what goes, confirm by typing, and can stop it.
test('messages expire after a confirmation, and the people in the channel see it', async ({
  page,
}, testInfo) => {
  const { request } = page
  await signInAdmin(request)
  const slug = `keeping${attemptSuffix(testInfo)}`
  const workspace = await createWorkspace(request, 'Keeping Lab', slug)
  const projects = await request.get(`/api/v1/workspaces/${workspace.id}/projects`)
  const [project] = (await projects.json()) as { id: string }[]
  const channel = await request.post(`/api/v1/projects/${project!.id}/channels`, {
    data: { name: 'minutes' },
  })
  expect(channel.ok(), await channel.text()).toBe(true)
  const { id } = (await channel.json()) as { id: string }

  await page.goto(`/settings/w/${slug}/calls`)
  const line = page.locator('[data-line="ws.retention"]')
  await line.getByRole('button', { name: /How long messages are kept/ }).click()
  await line.getByRole('combobox').selectOption('90')
  await line.getByRole('button', { name: 'See what goes' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByText('Today no message is that old.')).toBeVisible()
  const start = dialog.getByRole('button', { name: 'Delete old messages' })
  await dialog.getByLabel('Type Keeping Lab to confirm').fill('Keeping')
  await expect(start).toBeDisabled()
  await dialog.getByLabel('Type Keeping Lab to confirm').fill('Keeping Lab')
  await start.click()
  await expect(line.getByText('90 days, then deleted')).toBeVisible()
  await expect(line.getByText(/The first ones go in the night after/)).toBeVisible()

  await page.goto(`/messages/${id}`)
  await expect(page.getByTitle('Messages are deleted after 90 days')).toBeVisible()
  await expect(page.getByText(/From .*, messages here are deleted after 90 days\./)).toBeVisible()

  // A hold stops it for everybody, and so does keeping them forever.
  await page.goto(`/settings/w/${slug}/calls`)
  await page.getByRole('switch', { name: 'Legal hold' }).click()
  await expect(line.getByText('On hold: nothing is deleted.')).toBeVisible()
  await page.getByRole('switch', { name: 'Legal hold' }).click()
  await line.getByRole('button', { name: /How long messages are kept/ }).click()
  await line.getByRole('combobox').selectOption('forever')
  await line.getByRole('button', { name: 'Save' }).click()
  await expect(line.getByText('Forever')).toBeVisible()
})
