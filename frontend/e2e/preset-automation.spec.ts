import { expect, test } from '@playwright/test'

test('enable the issue tracker reporter notification from Automations', async ({ page }) => {
  const api = page.request
  const setup = await api.post('/api/v1/auth/setup', {
    data: {
      setup_token: 'e2e-setup-token',
      name: 'Project editor',
      email: 'tracker@example.com',
      password: 'issue-tracker-password',
    },
  })
  expect(setup.ok()).toBe(true)
  const workspace = await (
    await api.post('/api/v1/workspaces', { data: { name: 'Issues' } })
  ).json()
  const projects = await (await api.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const tracker = await api.post(`/api/v1/projects/${projects[0].id}/databases/from-preset`, {
    data: { preset: 'issue-tracker' },
  })
  expect(tracker.ok()).toBe(true)
  await page.goto(`/w/${workspace.slug}/automations`)
  const toggle = page.getByRole('switch', { name: /when an issue is done, notify the reporter/i })
  await expect(toggle).not.toBeChecked()
  const enabled = page.waitForResponse(
    (response) =>
      response.request().method() === 'PATCH' && response.url().includes('/automation-rules/'),
  )
  await toggle.click()
  expect((await enabled).ok()).toBe(true)
  await page.reload()
  await expect(toggle).toBeChecked()
})
