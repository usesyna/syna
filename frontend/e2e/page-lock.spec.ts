import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

test('a locked page stays as it is, in every window, until it is unlocked', async ({
  page,
  context,
}) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Lock', 'lock')
  const [project] = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const doc = await (
    await request.post(`/api/v1/projects/${project.id}/pages`, { data: { title: 'Contract' } })
  ).json()
  const url = `/w/lock/p/${project.slug}/pages/${doc.id}`
  await page.goto(url)
  const writing = page.locator('.syna-editor [contenteditable="true"]').first()
  await writing.click()
  await page.keyboard.type('Signed text')
  const other = await context.newPage()
  await other.goto(url)
  await expect(other.locator('.syna-editor').getByText('Signed text')).toBeVisible()

  await page.getByRole('button', { name: 'Page actions' }).click()
  await page.getByRole('menuitem', { name: 'Lock page' }).click()
  for (const window of [page, other]) {
    await expect(window.getByText('This page is locked')).toBeVisible()
    await expect(window.locator('.syna-editor [contenteditable="true"]')).toHaveCount(0)
    await expect(window.getByText('Signed text')).toBeVisible()
  }
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-locked.png` })

  await other.getByRole('button', { name: 'Unlock' }).click()
  for (const window of [page, other]) {
    await expect(window.getByText('This page is locked')).toBeHidden()
    await expect(window.locator('.syna-editor [contenteditable="true"]').first()).toBeVisible()
  }
  await page.locator('.syna-editor').getByText('Signed text').click()
  await page.keyboard.press('End')
  await page.keyboard.type(', then changed')
  await expect(other.getByText('Signed text, then changed')).toBeVisible()
  expect(problems).toEqual([])
})
