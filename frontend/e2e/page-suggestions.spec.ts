import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

// The page changes only when a suggestion is accepted; who cannot write can suggest too.
test('an edit is suggested on a block, then accepted or turned down', async ({ page }) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Edits', 'edits')
  const [project] = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const doc = await (
    await request.post(`/api/v1/projects/${project.id}/pages`, { data: { title: 'Contract' } })
  ).json()
  await page.goto(`/w/edits/p/${project.slug}/pages/${doc.id}`)
  const writing = page.locator('.syna-editor [contenteditable="true"]').first()
  await writing.click()
  await page.keyboard.type('We deliver in ten days')
  await page.keyboard.press('Enter')
  await page.keyboard.type('Payment on delivery')
  const text = page.locator('.syna-editor')

  await text.getByText('We deliver in ten days').click({ clickCount: 3 })
  await page.getByRole('button', { name: 'Suggest an edit' }).click()
  const dialog = page.getByRole('dialog', { name: 'Suggest an edit' })
  const field = dialog.getByLabel('How it should read')
  await expect(field).toHaveValue('We deliver in ten days')
  await field.fill('We deliver in fifteen working days')
  await dialog.getByLabel('Why (optional)').fill('Ten is too tight')
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-dialog.png` })
  await dialog.getByRole('button', { name: 'Send suggestion' }).click()
  await expect(dialog).toBeHidden()
  await expect(text.getByText('We deliver in ten days')).toBeVisible()
  await expect(page.getByText('Ten is too tight').first()).toBeVisible()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-card.png` })
  await page.getByRole('button', { name: 'Accept' }).first().click()
  await expect(text.getByText('We deliver in fifteen working days')).toBeVisible()
  await expect(text.getByText('We deliver in ten days')).toBeHidden()

  // Locked: nobody writes, yet a suggestion can wait for the unlock.
  const locked = await request.put(`/api/v1/pages/${doc.id}/lock`, { data: { locked: true } })
  expect(locked.ok()).toBe(true)
  await page.reload()
  await expect(page.getByText('This page is locked')).toBeVisible()
  await text.getByText('Payment on delivery').click({ clickCount: 3 })
  await page.getByRole('button', { name: 'Suggest an edit' }).click()
  await dialog.getByRole('radio', { name: 'Remove' }).click()
  await dialog.getByRole('button', { name: 'Send suggestion' }).click()
  await expect(dialog).toBeHidden()
  await page.getByRole('button', { name: 'Reject' }).first().click()
  await expect(page.getByText('the page stays as it is').first()).toBeVisible()
  await expect(text.getByText('Payment on delivery')).toBeVisible()
  expect(problems).toEqual([])
})
