import { expect, test } from '@playwright/test'
import type { APIRequestContext } from '@playwright/test'
import { ada, createWorkspace, openLine, signedIn, signInAdmin } from './support'

async function post<T>(request: APIRequestContext, url: string, data: object): Promise<T> {
  const response = await request.post(url, { data })
  expect(response.ok(), await response.text()).toBeTruthy()
  return response.json()
}

test('the briefing shows lists without a model and follows its preferences', async ({
  browser,
  request,
}) => {
  await signInAdmin(request)
  const me = await (await request.get('/api/v1/auth/me')).json()
  const ws = await createWorkspace(request, 'Brief Home', 'brief-home')
  const [project] = await (await request.get(`/api/v1/workspaces/${ws.id}/projects`)).json()
  const table = await post<{ id: string }>(request, `/api/v1/projects/${project.id}/databases`, {
    title: 'Deadlines',
  })
  const person = await post<{ id: string }>(request, `/api/v1/databases/${table.id}/properties`, {
    name: 'Owner',
    type: 'person',
    config: {},
  })
  const due = await post<{ id: string }>(request, `/api/v1/databases/${table.id}/properties`, {
    name: 'Due',
    type: 'date',
    config: {},
  })
  const today = new Date()
  const day = [
    today.getFullYear(),
    String(today.getMonth() + 1).padStart(2, '0'),
    String(today.getDate()).padStart(2, '0'),
  ].join('-')
  await post(request, `/api/v1/databases/${table.id}/rows`, {
    title: 'Call the printer',
    values: { [person.id]: [me.user.id], [due.id]: day },
  })

  const context = await signedIn(browser, ada)
  const page = await context.newPage()
  try {
    await page.goto('/w/brief-home')
    const brief = page.getByRole('region', { name: 'Morning briefing' })
    await expect(brief.getByText('Call the printer')).toBeVisible()
    await expect(brief.getByText('Lists only. No model is set up.')).toBeVisible()
    await expect(brief.getByText('Summary', { exact: true })).toHaveCount(0)

    await brief.getByRole('link', { name: 'Briefing preferences' }).click()
    await expect(page).toHaveURL(/\/settings\/you\/notifications(\?open=you\.briefing)?$/)
    const line = await openLine(page, 'you.briefing')
    const workspace = line.getByRole('combobox', { name: 'Of which workspace' })
    if (await workspace.isVisible()) await workspace.selectOption({ label: 'Brief Home' })
    const general = line.getByRole('checkbox', { name: project.name })
    await expect(general).toBeChecked()
    const saved = page.waitForResponse((r) => r.url().endsWith('/notifications/settings'))
    await general.click()
    expect((await saved).ok()).toBeTruthy()

    await page.goto('/w/brief-home')
    await expect(brief.getByText('Nothing new for you today.')).toBeVisible()
    await expect(brief.getByText('Call the printer')).toHaveCount(0)

    await page.goto('/settings/you/notifications')
    await openLine(page, 'you.briefing')
    const off = page.waitForResponse((r) => r.url().endsWith('/notifications/settings'))
    await line.getByRole('radio', { name: 'No', exact: true }).click()
    expect((await off).ok()).toBeTruthy()
    await page.goto('/w/brief-home')
    await expect(page.getByRole('region', { name: 'Recently updated' })).toBeVisible()
    await expect(page.getByRole('region', { name: 'Morning briefing' })).toHaveCount(0)
  } finally {
    await request.patch('/api/v1/notifications/settings', {
      data: { briefing_enabled: true, briefing_hidden_projects: [] },
    })
    await context.close()
  }
})
