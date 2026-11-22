import { expect, test } from '@playwright/test'
import { ada, createWorkspace, signedIn, signInAdmin } from './support'

test('Home chips filter every section without changing sidebar mode', async ({
  browser,
  request,
}) => {
  await signInAdmin(request)
  for (const [name, slug, title] of [
    ['North Home', 'home-north', 'Northern plan'],
    ['South Home', 'home-south', 'Southern plan'],
  ] as const) {
    const ws = await createWorkspace(request, name, slug)
    const projects = await request.get(`/api/v1/workspaces/${ws.id}/projects`)
    expect(projects.ok()).toBeTruthy()
    const [project] = await projects.json()
    const saved = await request.post(`/api/v1/projects/${project.id}/pages`, { data: { title } })
    expect(saved.ok()).toBeTruthy()
    expect(
      (
        await request.post(`/api/v1/workspaces/${ws.id}/favourites`, {
          data: { kind: 'page', target_id: (await saved.json()).id },
        })
      ).ok(),
    ).toBeTruthy()
  }
  expect(
    (await request.post('/api/v1/capture', { data: { title: 'Personal clipping' } })).ok(),
  ).toBeTruthy()
  const context = await signedIn(browser, ada)
  const page = await context.newPage()
  await page.goto('/w/home-north')
  const filter = page.getByRole('group', { name: 'Filter by workspace' })
  const recent = page.getByRole('region', { name: 'Recently updated' })
  const favourites = page.getByRole('region', { name: 'Favourites', exact: true })
  const queue = page.getByRole('region', { name: 'Do now' })
  await expect(recent.getByText('Northern plan')).toBeVisible()
  await expect(recent.getByText('Southern plan')).toBeVisible()
  await expect(queue.getByText('Personal clipping')).toBeVisible()
  await queue.getByRole('button', { name: /Snooze/ }).click()
  await expect(queue.getByText('Personal clipping')).toHaveCount(0)
  await page.keyboard.press('z')
  await expect(queue.getByText('Personal clipping')).toBeVisible()
  const south = filter.getByRole('button', { name: 'South Home', exact: true })
  if (!(await south.isVisible())) {
    await filter.getByRole('button', { name: /^\+\d+$/ }).click()
  }
  await south.click()
  await expect(recent.getByText('Southern plan')).toBeVisible()
  await expect(favourites.getByText('Northern plan')).toHaveCount(0)
  await expect(page.getByRole('region', { name: 'Morning briefing' })).not.toContainText(
    'Northern plan',
  )
  await expect(queue.getByText('Personal clipping')).toHaveCount(0)
  await expect(
    page.getByRole('button', { name: /Switch workspace.*All workspaces/i }),
  ).toBeVisible()
  await page.getByRole('button', { name: /Switch workspace/ }).click()
  await page.getByRole('menuitemradio', { name: /Only North Home/ }).click()
  await expect(recent.getByText('Northern plan')).toBeVisible()
  await expect(recent.getByText('Southern plan')).toHaveCount(0)
  await filter.getByRole('button', { name: 'Show all workspaces' }).click()
  await expect(recent.getByText('Southern plan')).toBeVisible()
  await context.close()
})
