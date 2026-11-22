import { expect, test } from '@playwright/test'
import { addMember, createWorkspace, signInAdmin, signedIn } from './support'

test('keeps a reminder unread until its exact reply opens after a retry', async ({
  browser,
  request,
}) => {
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Reminder Studio', 'reminder-studio')
  const reader = {
    name: 'Reminder Reader',
    email: 'reminder-reader@example.com',
    password: 'reminder-reader-passphrase',
  }
  await addMember(request, browser, workspace.id, reader)
  const context = await signedIn(browser, reader)
  const project = await request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
    data: { name: 'Launch', visibility: 'workspace', default_level_rank: 0 },
  })
  expect(project.ok()).toBeTruthy()
  const channel = await request.post(`/api/v1/projects/${(await project.json()).id}/channels`, {
    data: { name: 'launch', level_rank: 0 },
  })
  expect(channel.ok()).toBeTruthy()
  const conversationId: string = (await channel.json()).id
  const messages = `/api/v1/conversations/${conversationId}/messages`
  const root = await request.post(messages, { data: { body: 'Launch checklist' } })
  expect(root.ok()).toBeTruthy()
  const rootId: string = (await root.json()).id
  const reply = await request.post(messages, {
    data: { body: 'Review the accessibility notes', thread_root_id: rootId },
  })
  expect(reply.ok()).toBeTruthy()
  const replyId: string = (await reply.json()).id
  const sibling = await request.post(messages, {
    data: { body: 'A later reply', thread_root_id: rootId },
  })
  expect(sibling.ok()).toBeTruthy()

  const inbox = `/w/${workspace.slug}/inbox`
  const thread = `/w/${workspace.slug}/c/${conversationId}/t/${rootId}`
  const page = await context.newPage()
  await page.goto(inbox)
  await expect(page.getByText("You're up to date")).toBeVisible()
  await page.goto(thread)
  const row = page.locator(`[data-message-id="${replyId}"]`)
  await row.hover()
  await row.getByRole('button', { name: 'More actions' }).click()
  await page.getByRole('menuitem', { name: 'Remind me' }).click()
  const dialog = page.getByRole('dialog', { name: 'Remind me' })
  await expect(dialog.getByLabel('Remind me at')).toBeVisible()

  // Shorten the wait so the real worker can deliver within the test timeout.
  await page.route(`**/api/v1/messages/${replyId}/reminder`, async (route) => {
    const chosenTime: string = route.request().postDataJSON().due_at
    expect(new Date(chosenTime).getTime()).toBeGreaterThan(Date.now())
    await route.continue({ postData: { due_at: new Date(Date.now() + 4_000).toISOString() } })
  })
  await dialog.getByRole('button', { name: 'Set reminder' }).click()
  await expect(page.getByText(/^Reminder set for /)).toBeVisible()
  await expect(dialog).toHaveCount(0)

  const sidebar = page.getByRole('complementary', { name: 'Workspace' })
  await sidebar.getByRole('link', { name: /^Inbox/ }).click()
  const main = page.getByRole('main')
  await expect(main.getByRole('heading', { name: 'Message reminder in #launch' })).toBeVisible()
  await expect(
    main.getByText('Review the accessibility notes', { exact: true }).last(),
  ).toBeVisible()
  const authorNotices = await request.get('/api/v1/notifications', {
    params: { workspace_id: workspace.id },
  })
  expect((await authorNotices.json()).items).toEqual([])
  const unreadNotices = async () => {
    const response = await context.request.get('/api/v1/notifications', {
      params: { workspace_id: workspace.id, unread: true },
    })
    expect(response.ok()).toBeTruthy()
    return (await response.json()).items
  }

  // A fresh thread load returns only the last reply, as with a long thread.
  await page.reload()
  let failOnce = true
  await page.route(`**/api/v1/messages/${rootId}/thread?*`, async (route) => {
    const url = new URL(route.request().url())
    if (url.searchParams.get('around') === replyId && failOnce) {
      failOnce = false
      await route.fulfill({ status: 503, json: { message: 'Temporarily unavailable' } })
      return
    }
    url.searchParams.set('limit', '1')
    return route.continue({ url: url.toString() })
  })
  const openMessage = main.getByRole('link', { name: 'Open message' })
  await expect(openMessage).toHaveAttribute('href', `${thread}?message=${replyId}`)
  await openMessage.click()
  const retry = page.getByRole('button', { name: 'Try again' })
  await expect(retry).toBeVisible()
  await expect(row).toHaveCount(0)
  await expect(
    page.getByText("That message isn't here anymore, or you can't read it."),
  ).toHaveCount(0)
  expect(await unreadNotices()).toMatchObject([{ kind: 'message_reminder', read_at: null }])
  await retry.click()
  await expect(page).toHaveURL(
    (url) =>
      url.searchParams.get('message') === replyId &&
      (url.pathname === thread ||
        (url.pathname === `/messages/${conversationId}` &&
          url.searchParams.get('thread') === rootId)),
  )
  await expect(row).toHaveClass(/bg-secondary-soft/)
  await expect(row).toBeInViewport()
  await expect.poll(unreadNotices).toEqual([])
  await page.getByRole('button', { name: 'Show newer replies' }).click()
  await expect(page.getByText('A later reply', { exact: true })).toBeVisible()
  await context.close()
})
