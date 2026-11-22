import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin } from './support'

test('an editor assigns an owner and verifies again from the page header', async ({ page }) => {
  const request = page.context().request
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Verification Lab', 'verification-lab')
  const project = await (
    await request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name: 'Handbook', default_level_rank: 10 },
    })
  ).json()
  const projectId = project.id as string
  const pageData = await (
    await request.post(`/api/v1/projects/${projectId}/pages`, {
      data: { kind: 'doc', title: 'Expense policy' },
    })
  ).json()
  const pageId = pageData.id as string
  const content = await request.put(`/api/v1/pages/${pageId}/content`, {
    data: { base_version: 0, text: 'Keep receipts for all expenses.' },
  })
  expect(content.ok()).toBe(true)

  await page.goto(`/w/${workspace.slug}/p/${project.slug}/pages/${pageId}`)
  await page.getByRole('button', { name: 'Unverified', exact: true }).click()
  const verification = page.getByRole('dialog', { name: 'Verification' })
  await verification.getByRole('button', { name: 'Assign owner' }).click()
  await verification.getByLabel('Owner', { exact: true }).selectOption({ label: 'Ada Lovelace' })
  await expect(verification.locator('dd').getByText('Ada Lovelace', { exact: true })).toBeVisible()
  await verification.getByRole('button', { name: 'Verify page' }).click()

  const status = page.getByRole('button', { name: /Verified by Ada Lovelace until/ })
  await expect(status).toBeVisible()
  await status.click()
  await expect(verification.getByText('Expires on', { exact: true })).toBeVisible()
  await verification.getByRole('button', { name: 'Verify again' }).click()
  await expect(verification).toBeHidden()

  const stored = await (await request.get(`/api/v1/pages/${pageId}`)).json()
  expect(stored.verification.state).toBe('verified')
  expect(stored.verification.owner_id).toBe(stored.verification.verified_by_id)
})
