import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

test('another tab of a conversation keeps an edit and the place in the messages', async ({
  page,
}) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Tabs', 'conversation-tabs')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const channel = await (
    await request.post(`/api/v1/projects/${projects[0].id}/channels`, { data: { name: 'tabs' } })
  ).json()
  for (let index = 1; index <= 40; index++)
    await request.post(`/api/v1/conversations/${channel.id}/messages`, {
      data: { body: `Line ${index}\n\nmore\n\nand more` },
    })
  await page.goto(`/messages/${channel.id}`)
  const messages = page.getByRole('log')
  await expect(messages.getByText('Line 40')).toBeVisible()
  const tabs = page.getByRole('group', { name: 'In this conversation' })

  // ⌥↑ is for the sidebar: it never opens the last message for editing.
  await page.getByRole('textbox', { name: /^Message #tabs/ }).click()
  await page.keyboard.press('Alt+ArrowUp')
  await expect(messages.getByRole('textbox')).toHaveCount(0)
  await page.keyboard.press('ArrowUp')
  const edit = messages.getByRole('textbox')
  await expect(edit).toBeFocused()
  await page.keyboard.type(' changed')
  await tabs.getByRole('button', { name: 'Files' }).click()
  await expect(messages).toHaveCount(0)
  await tabs.getByRole('button', { name: 'Messages' }).click()
  await expect(edit).toContainText('changed')
  await edit.press('Escape')

  await messages.hover()
  await page.mouse.wheel(0, -1500)
  const scroller = page.locator('[role=log]').locator('..')
  await page.waitForTimeout(600)
  const before = await scroller.evaluate((node) => node.scrollTop)
  await tabs.getByRole('button', { name: 'Pinned' }).click()
  await expect(messages).toHaveCount(0)
  await tabs.getByRole('button', { name: 'Messages' }).click()
  await page.waitForTimeout(300)
  expect(Math.abs((await scroller.evaluate((node) => node.scrollTop)) - before)).toBeLessThan(5)
  expect(problems).toEqual([])
})
