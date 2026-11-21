import { expect, test } from '@playwright/test'
import { addMember, createWorkspace, signedIn, signInAdmin } from './support'

test('a public channel favourite opens without waiting for sidebar conversations', async ({
  browser,
  request,
}) => {
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Navigation Studio', 'navigation-studio')
  const projectResponse = await request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
    data: { name: 'Operations', default_level_rank: 10 },
  })
  expect(projectResponse.ok()).toBe(true)
  const project = await projectResponse.json()
  const channelResponse = await request.post(`/api/v1/projects/${project.id}/channels`, {
    data: { name: 'announcements' },
  })
  expect(channelResponse.ok()).toBe(true)
  const channel = await channelResponse.json()
  const member = {
    email: 'reader.navigation@example.com',
    name: 'Navigation Reader',
    password: 'a-navigation-passphrase',
  }
  await addMember(request, browser, workspace.id, member)
  const context = await signedIn(browser, member)
  try {
    const star = (kind: string, target_id: string) =>
      context.request.post(`/api/v1/workspaces/${workspace.id}/favourites`, {
        data: { kind, target_id },
      })
    expect((await star('project', project.id)).ok()).toBe(true)
    expect((await star('conversation', channel.id)).ok()).toBe(true)

    const page = await context.newPage()
    await page.goto(`/w/${workspace.slug}`)
    const sidebar = page.getByRole('complementary', { name: 'Workspace' })
    const favourites = sidebar.getByRole('navigation', { name: 'Favourites' })
    const shortcut = favourites.getByRole('link', { name: 'announcements, Channel' })
    await expect(shortcut).toBeVisible()
    await expect(sidebar.getByRole('link', { name: 'Operations', exact: true })).toBeVisible()

    let release!: () => void
    const pending = new Promise<void>((resolve) => {
      release = resolve
    })
    const isCurrent = (url: URL) =>
      url.pathname.endsWith('/me/sidebar/contents') &&
      url.searchParams.get('conversation_id') === channel.id
    await page.route(isCurrent, async (route) => {
      await pending
      await route.continue()
    })
    try {
      const requested = page.waitForRequest((req) => isCurrent(new URL(req.url())))
      await shortcut.click()
      await requested
      await expect(shortcut).toBeVisible()
      await expect(favourites.getByRole('link', { name: 'Operations, Project' })).toBeVisible()
      await expect(sidebar.getByRole('link', { name: 'Operations', exact: true })).toBeVisible()
    } finally {
      release()
    }
  } finally {
    await context.close()
  }
})
