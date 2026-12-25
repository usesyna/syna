import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

test('a message just sent is taken back, and the files of a channel are in one list', async ({
  page,
}) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Undo', 'undo-send')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const channel = await (
    await request.post(`/api/v1/projects/${projects[0].id}/channels`, { data: { name: 'plans' } })
  ).json()
  const uploaded = await (
    await request.post(`/api/v1/conversations/${channel.id}/attachments`, {
      multipart: { file: { name: 'plan.txt', mimeType: 'text/plain', buffer: Buffer.from('x') } },
    })
  ).json()
  await request.post(`/api/v1/conversations/${channel.id}/messages`, {
    data: { body: 'The plan', attachment_ids: [uploaded.id] },
  })
  await page.goto(`/messages/${channel.id}`)
  const box = page.getByRole('textbox', { name: /^Message #plans/ })
  await box.click()
  await page.keyboard.type('Meet at **nien**')
  await page.getByRole('button', { name: 'Send', exact: true }).click()
  const messages = page.getByRole('log')
  const undo = messages.getByRole('button', { name: 'Undo send' })
  await expect(undo).toHaveCount(1)
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-undo.png` })
  await undo.click()
  await expect(messages.getByText('Meet at')).toHaveCount(0)
  await expect(box).toContainText('Meet at nien')
  await expect(box).toBeFocused()
  await page.keyboard.type(' sharp')
  await page.getByRole('button', { name: 'Send', exact: true }).click()
  await expect(messages.getByText('Meet at nien sharp')).toBeVisible()
  // The offer goes away by itself.
  await expect(undo).toHaveCount(1)
  await expect(undo).toHaveCount(0, { timeout: 20_000 })

  await page.getByRole('button', { name: 'Details', exact: true }).click()
  await page.getByRole('tab', { name: 'Files' }).click()
  const files = page.getByRole('region', { name: 'Documents' })
  await expect(files.getByRole('listitem')).toHaveCount(1)
  await expect(files.getByRole('link', { name: 'plan.txt' })).toBeVisible()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-files.png` })
  await files.getByRole('button', { name: 'Go to the message with plan.txt' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page).toHaveURL(/message=/)
  expect(problems).toEqual([])
})
