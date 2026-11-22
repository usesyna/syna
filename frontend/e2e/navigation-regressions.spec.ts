import { expect, test } from '@playwright/test'
import { ada, addMember, createWorkspace, signedIn, signInAdmin } from './support'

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
      await expect(page).toHaveURL(new RegExp(`/messages/${channel.id}$`))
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

test('All messages includes ordinary channels from both spaces and Solo scopes direct messages', async ({
  browser,
  request,
}) => {
  await signInAdmin(request)
  const first = await createWorkspace(request, 'First team', 'first-team')
  const second = await createWorkspace(request, 'Second team', 'second-team')
  async function channel(workspace: typeof first, name: string) {
    const project = await request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name: 'Team projects', default_level_rank: 10 },
    })
    expect(project.ok()).toBe(true)
    const created = await request.post(`/api/v1/projects/${(await project.json()).id}/channels`, {
      data: { name, show_in_all_workspaces: false },
    })
    expect(created.ok()).toBe(true)
    return created.json()
  }
  const firstChannel = await channel(first, 'first-channel')
  const secondChannel = await channel(second, 'second-channel')
  const person = {
    email: 'peer.navigation@example.com',
    name: 'Navigation Peer',
    password: 'a-navigation-passphrase',
  }
  await addMember(request, browser, first.id, person)
  const adminContext = await signedIn(browser, ada)
  const peerContext = await signedIn(browser, person)
  try {
    const me = (await (await request.get('/api/v1/auth/me')).json()).user.id
    const dm = await peerContext.request.post(
      `/api/v1/workspaces/${first.id}/direct-conversations`,
      { data: { user_ids: [me] } },
    )
    expect(dm.ok()).toBe(true)
    const direct = await dm.json()
    const message = await peerContext.request.post(`/api/v1/conversations/${direct.id}/messages`, {
      data: { body: 'Do you have time today?' },
    })
    expect(message.ok()).toBe(true)

    const page = await adminContext.newPage()
    await page.goto(`/w/${first.slug}`)
    const sidebar = page.getByRole('complementary', { name: 'Workspace' })
    await sidebar.getByRole('link', { name: /All messages/ }).click()
    const main = page.getByRole('main')
    await expect(main.getByRole('link', { name: /#first-channel/ })).toHaveAttribute(
      'href',
      `/messages/${firstChannel.id}?list=1`,
    )
    await expect(main.getByRole('link', { name: /#second-channel/ })).toHaveAttribute(
      'href',
      `/messages/${secondChannel.id}?list=1`,
    )
    await expect(main.getByRole('link', { name: /Navigation Peer/ })).toHaveCount(1)

    await sidebar.getByRole('button', { name: /All workspaces/ }).click()
    await page.getByRole('menuitemradio', { name: /Only First team/ }).click()
    await expect(
      sidebar.getByRole('link', { name: /Navigation Peer, 1 waiting for you/ }),
    ).toBeVisible()
    const conversations = sidebar.getByRole('button', { name: 'Conversations', exact: true })
    await conversations.click()
    await expect(sidebar.getByLabel('1 waiting for you', { exact: true })).toBeVisible()

    await sidebar.getByRole('button', { name: /Switch workspace.*First team/ }).click()
    await page.getByRole('menuitemradio', { name: /Only Second team/ }).click()
    await expect(sidebar.getByRole('link', { name: 'second-channel' })).toBeVisible()
    await expect(sidebar.getByRole('link', { name: /Navigation Peer/ })).toHaveCount(0)
    await conversations.click()
    await expect(conversations).toHaveAttribute('aria-expanded', 'false')
    await expect(sidebar.getByLabel('1 waiting for you', { exact: true })).toHaveCount(0)
  } finally {
    await peerContext.close()
    await adminContext.close()
  }
})
