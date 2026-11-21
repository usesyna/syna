import { expect, test } from '@playwright/test'
import { ada, addMember, createWorkspace, signedIn, signInAdmin } from './support'

test('keeps the mixed list when opening a project and remembers its own order', async ({
  browser,
  request,
}) => {
  await signInAdmin(request)
  const acme = await createWorkspace(request, 'North Studio', 'north-studio')
  const south = await createWorkspace(request, 'South Studio', 'south-studio')
  for (const [workspace, name] of [
    [acme, 'Atlas'],
    [south, 'Orion'],
  ] as const) {
    const result = await request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name, default_level_rank: 10 },
    })
    expect(result.ok()).toBeTruthy()
  }
  const context = await signedIn(browser, ada)
  const page = await context.newPage()
  await page.goto('/w/north-studio')
  const sidebar = page.getByRole('complementary', { name: 'Workspace' })
  const filter = sidebar.getByRole('searchbox', { name: 'Filter projects' })
  await filter.fill('south studio')
  const orion = sidebar.getByRole('link', { name: 'Orion', exact: true })
  await expect(orion).toBeVisible()
  await expect(sidebar.getByRole('link', { name: 'Atlas', exact: true })).toHaveCount(0)
  await orion.click()
  await expect(page).toHaveURL(/\/w\/south-studio\/p\/orion$/)
  await expect(
    sidebar.getByRole('button', { name: /Switch workspace.*All workspaces/i }),
  ).toBeVisible()
  await filter.fill('')
  const saved = page.waitForResponse(
    (r) => r.url().endsWith('/me/sidebar') && r.request().method() === 'PUT' && r.ok(),
  )
  await orion.click({ button: 'right' })
  await page.getByRole('menuitem', { name: 'Move to top' }).click()
  await saved
  await page.reload()
  await expect(sidebar.getByRole('link', { name: 'Orion', exact: true })).toBeVisible()
  await expect(sidebar.locator('a[href*="/p/"]').first()).toHaveAccessibleName('Orion')
  await page.getByRole('button', { name: 'Only South Studio', exact: true }).click()
  await expect(sidebar.getByRole('link', { name: 'Atlas', exact: true })).toHaveCount(0)
  await page.keyboard.press('Alt+0')
  await expect(sidebar.getByRole('link', { name: 'Atlas', exact: true })).toBeVisible()

  await sidebar.getByRole('button', { name: 'Create something' }).click()
  const picker = page.getByRole('dialog')
  await picker.getByRole('searchbox').fill('Atlas')
  await expect(picker.getByRole('radio', { name: /Atlas North Studio/ })).toBeChecked()
  await picker.getByRole('button', { name: 'Create page' }).click()
  await expect(page).toHaveURL(/\/w\/north-studio\/p\/atlas\/pages\//)
  await sidebar.getByRole('button', { name: 'Create something' }).click()
  await expect(picker.getByRole('radio', { name: /Atlas North Studio/ })).toBeChecked()
  await context.close()
})

test('counts and filters only projects the viewer can open in their own workspaces', async ({
  browser,
  request,
}) => {
  await signInAdmin(request)
  const shared = await createWorkspace(request, 'Shared Lab', 'shared-lab')
  const other = await createWorkspace(request, 'Unlisted Lab', 'unlisted-lab')
  for (const [workspace, name, visibility] of [
    [shared, 'Public guide', 'workspace'],
    [shared, 'Private ledger', 'private'],
    [other, 'Hidden archive', 'workspace'],
  ] as const) {
    const response = await request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name, visibility, default_level_rank: 10 },
    })
    expect(response.ok()).toBeTruthy()
  }
  const viewer = { name: 'Sid Reader', email: 'sid.nav@example.com', password: 'sidebar-test-60' }
  await addMember(request, browser, shared.id, viewer, 'viewer')
  const context = await signedIn(browser, viewer)
  const page = await context.newPage()
  await page.goto('/w/shared-lab')
  const sidebar = page.getByRole('complementary', { name: 'Workspace' })
  await expect(sidebar.getByRole('link', { name: 'Public guide', exact: true })).toBeVisible()
  await expect(sidebar.getByRole('link', { name: 'All projects 3' })).toBeVisible()
  await expect(sidebar.getByText(/Private ledger|Hidden archive/)).toHaveCount(0)
  await sidebar.getByRole('button', { name: /Switch workspace/ }).click()
  await expect(page.getByRole('menuitemradio', { name: /Only Shared Lab/ })).toBeVisible()
  await expect(page.getByRole('menuitemradio', { name: /Unlisted Lab/ })).toHaveCount(0)
  await context.close()
})

test('Solo keeps an unread hidden channel under More and respects saved shortcut order', async ({
  browser,
  request,
}) => {
  await signInAdmin(request)
  const ws = await createWorkspace(request, 'Solo layouts', 'solo-layouts')
  const person = { name: 'Sam Solo', email: 'sam.solo@example.com', password: 'solo-layouts-test' }
  await addMember(request, browser, ws.id, person)
  const context = await signedIn(browser, person)
  const projects = await request.get(`/api/v1/workspaces/${ws.id}/projects`)
  const [project] = await projects.json()
  const created = await request.post(`/api/v1/projects/${project.id}/channels`, {
    data: { name: 'offstage', level_rank: 0 },
  })
  const channel = await created.json()
  expect((await context.request.post(`/api/v1/conversations/${channel.id}/join`)).ok()).toBeTruthy()
  const layout = {
    hidden_conversations: [channel.id],
    conversation_views: ['saved', 'threads', 'scheduled'],
  }
  expect(
    (await context.request.put(`/api/v1/workspaces/${ws.id}/sidebar`, { data: { layout } })).ok(),
  ).toBeTruthy()
  const page = await context.newPage()
  await page.goto('/w/solo-layouts')
  const sidebar = page.getByRole('complementary', { name: 'Workspace' })
  await sidebar.getByRole('button', { name: /Switch workspace/ }).click()
  await page.getByRole('menuitemradio', { name: /Only Solo layouts/ }).click()
  expect(
    (
      await request.post(`/api/v1/conversations/${channel.id}/messages`, {
        data: { body: 'Please review' },
      })
    ).ok(),
  ).toBeTruthy()
  const conversations = sidebar.locator('#sidebar-section-conversations')
  await expect(conversations.getByRole('link', { name: 'Saved', exact: true })).toBeVisible()
  await expect(conversations.locator('a').first()).toHaveText('Saved')
  await expect(conversations.getByRole('link', { name: /offstage/ })).toHaveCount(0)
  await sidebar.getByRole('button', { name: /^More/ }).click()
  await expect(page.getByRole('button', { name: 'Show offstage again' })).toBeVisible()
  await context.close()
})
