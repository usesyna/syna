import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

test('a date typed in a page reminds who wrote it, and can be changed', async ({ page }) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Dates', 'dates')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const doc = await (
    await request.post(`/api/v1/projects/${projects[0].id}/pages`, { data: { title: 'Launch' } })
  ).json()
  await page.goto(`/w/dates/p/${projects[0].slug}/pages/${doc.id}`)
  const editor = page.locator('.syna-editor [contenteditable="true"]').first()
  await editor.click()
  await page.keyboard.type('Send the offer @tomorrow at 9')
  const options = page.getByRole('option')
  await expect(options.first()).toContainText('Reminds you')
  await expect(options.nth(1)).toContainText('Date')
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-menu.png` })
  await page.keyboard.press('Enter')
  await page.keyboard.type('to Ada')
  const date = editor.getByRole('button', { name: /Change the date/ })
  await expect(date).toContainText(/9:00|09:00/)

  await date.click()
  await expect(page.getByLabel('Remind me')).toBeChecked()
  await page.getByLabel('Time').fill('15:30')
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-edit.png` })
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(date).toContainText(/3:30|15:30/)
  await expect(page.getByText('Saved', { exact: true })).toBeVisible()
  await page.reload()
  await expect(date).toContainText(/3:30|15:30/)
  await expect(editor).toContainText('to Ada')
  expect(problems).toEqual([])
})
