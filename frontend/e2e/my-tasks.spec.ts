import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin } from './support'

test('configures a tracker, opens its assigned row from My tasks, edits it and completes it', async ({
  page,
}) => {
  const request = page.request
  await signInAdmin(request)
  const ws = await createWorkspace(request, 'Tasks Studio', 'tasks-studio')
  const [project] = await (await request.get(`/api/v1/workspaces/${ws.id}/projects`)).json()
  const me = await (await request.get('/api/v1/auth/me')).json()
  const response = await request.post(`/api/v1/projects/${project.id}/databases`, {
    data: {
      title: 'Deliveries',
      properties: [
        { name: 'Lead', type: 'person' },
        { name: 'Shipped', type: 'checkbox' },
      ],
    },
  })
  expect(response.ok()).toBe(true)
  const db = await response.json()
  const saved = await request.post(`/api/v1/databases/${db.id}/rows`, {
    data: { title: 'Ship invitations', values: { Lead: [me.user.id] } },
  })
  expect(saved.ok()).toBe(true)
  const row = await saved.json()
  await page.goto(`/w/${ws.slug}/p/${project.slug}/pages/${db.id}`)
  await page.getByRole('button', { name: 'View settings' }).click()
  const updated = page.waitForResponse(
    (r) => r.request().method() === 'PATCH' && r.url().endsWith('/databases/' + db.id),
  )
  await page.getByLabel('Mark done with').selectOption({ label: 'Shipped checked' })
  expect((await updated).ok()).toBe(true)
  await page.keyboard.press('Escape')
  const sidebar = page.getByRole('complementary', { name: 'Workspace' })
  const tasks = sidebar.getByRole('link', { name: /My tasks/ })
  await tasks.click()
  const main = page.getByRole('main')
  await main.getByRole('link', { name: /Ship invitations/ }).click()
  await expect(page).toHaveURL(new RegExp('/pages/' + row.id + '$'))
  const title = main.getByRole('textbox', { name: 'Title', exact: true })
  await title.fill('Ship printed invitations')
  await title.press('Enter')
  await expect(main.getByRole('heading', { name: 'Ship printed invitations' })).toHaveCount(1)
  // Completing writes against the version the list holds: wait for it to be read again.
  const refreshed = page.waitForResponse((r) => r.url().includes('/api/v1/me/tasks/feed'))
  await tasks.click()
  await refreshed
  await main.getByRole('checkbox', { name: 'Mark Ship printed invitations done' }).click()
  await expect(main.getByText('No assigned rows')).toBeVisible()
  const shipped = db.properties.find((p: { name: string }) => p.name === 'Shipped')
  // The list answers before the server has saved.
  await expect
    .poll(async () => {
      const detail = await (await request.get(`/api/v1/database-rows/${row.id}`)).json()
      return detail.values[shipped.id]
    })
    .toBe(true)
})
