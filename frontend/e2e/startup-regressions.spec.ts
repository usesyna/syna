import { expect, test } from '@playwright/test'
import type { APIRequestContext, Page } from '@playwright/test'
import { ada, addMember, createWorkspace, signedIn, signInAdmin } from './support'

async function create<T>(request: APIRequestContext, path: string, data: object): Promise<T> {
  const response = await request.post(`/api/v1${path}`, { data })
  expect(response.ok(), `POST ${path}`).toBe(true)
  return response.json()
}

async function fixture(request: APIRequestContext, slug: string) {
  await signInAdmin(request)
  const workspace = await createWorkspace(request, `Startup ${slug}`, `startup-${slug}`)
  const project = await create<{ id: string; slug: string }>(
    request,
    `/workspaces/${workspace.id}/projects`,
    { name: `Startup ${slug} project`, visibility: 'workspace', default_level_rank: 10 },
  )
  const home = `/w/${workspace.slug}`
  return { workspace, project, home, projectPath: `${home}/p/${project.slug}` }
}

const realtime = /\/api\/v1\/realtime(?:\?.*)?$/
const chunk = (name: string) => new RegExp(`/${name}(?:-[\\w-]+\\.js|\\.tsx)$`)

function defer() {
  let resolve!: () => void
  const promise = new Promise<void>((done) => (resolve = done))
  return { promise, resolve }
}

async function holdChunk(page: Page, name: string) {
  const gate = defer()
  const blocked = defer()
  await page.route(
    (url) => chunk(name).test(url.pathname),
    async (route) => {
      blocked.resolve()
      await gate.promise
      await route.continue()
    },
  )
  return { blocked: blocked.promise, release: gate.resolve }
}

async function holdRealtime(page: Page) {
  const gate = defer()
  await page.routeWebSocket(realtime, async (socket) => {
    await gate.promise
    socket.connectToServer()
  })
  return gate.resolve
}

function realtimeEvent(page: Page, type: string) {
  const received = defer()
  page.on('websocket', (socket) => {
    if (!realtime.test(socket.url())) return
    socket.on('framereceived', ({ payload }) => {
      if (JSON.parse(String(payload)).type === type) received.resolve()
    })
  })
  return received.promise
}

test('a project revoked before the first hello disappears from Home and the sidebar', async ({
  browser,
  request,
}) => {
  const { workspace, project, home } = await fixture(request, 'access')
  const member = {
    name: 'Startup member',
    email: 'startup-member@example.com',
    password: 'startup-member-passphrase',
  }
  await addMember(request, browser, workspace.id, member)
  const doc = await create<{ id: string }>(request, `/projects/${project.id}/pages`, {
    title: 'Visible before revocation',
  })
  const context = await signedIn(browser, member)
  try {
    await context.addInitScript(
      ({ workspaceId, pageId }) =>
        localStorage.setItem(`syna.recentPages.${workspaceId}`, JSON.stringify([pageId])),
      { workspaceId: workspace.id, pageId: doc.id },
    )
    const page = await context.newPage()
    const connect = await holdRealtime(page)
    await page.goto(home)
    const title = page.getByRole('main').getByText('Visible before revocation').first()
    const navigation = page
      .getByRole('complementary', { name: 'Workspace' })
      .getByRole('link', { name: 'Startup access project', exact: true })
    await expect(title).toBeVisible()
    await expect(navigation).toBeVisible()
    const changed = await request.patch(`/api/v1/projects/${project.id}`, {
      data: { visibility: 'private' },
    })
    expect(changed.ok()).toBe(true)
    connect()
    await expect(title).toHaveCount(0)
    await expect(navigation).toHaveCount(0)
  } finally {
    await context.close()
  }
})

test('the table revalidates rows after an edit delivered while its code loads', async ({
  browser,
  request,
}) => {
  const { project, projectPath } = await fixture(request, 'rows')
  const database = await create<{ id: string }>(request, `/projects/${project.id}/databases`, {
    title: 'Startup database',
  })
  const row = await create<{ id: string; version: number }>(
    request,
    `/databases/${database.id}/rows`,
    { title: 'Before live edit' },
  )
  const context = await signedIn(browser, ada)
  try {
    const page = await context.newPage()
    const screen = await holdChunk(page, 'DatabaseScreen')
    const hello = realtimeEvent(page, 'hello')
    const edited = realtimeEvent(page, 'database_row.updated')
    const metadata = defer()
    await page.route(
      `**/api/v1/pages/${database.id}`,
      async (route) => {
        await metadata.promise
        await route.continue()
      },
      { times: 1 },
    )
    const prefetched = page.waitForResponse(`**/api/v1/databases/${database.id}/query`)
    await page.goto(`${projectPath}/pages/${database.id}`, { waitUntil: 'commit' })
    await hello
    metadata.resolve()
    await screen.blocked
    expect(await (await prefetched).json()).toMatchObject({ rows: [{ title: 'Before live edit' }] })
    const changed = await request.patch(`/api/v1/database-rows/${row.id}`, {
      data: { title: 'After live edit', base_version: row.version },
    })
    expect(changed.ok()).toBe(true)
    await edited
    screen.release()
    await expect(page.getByRole('grid').getByText('After live edit', { exact: true })).toBeVisible()
  } finally {
    await context.close()
  }
})

test('a message sent after startup prefetch arrives when Messages and realtime open', async ({
  browser,
  request,
}) => {
  const { project } = await fixture(request, 'messages')
  const channel = await create<{ id: string }>(request, `/projects/${project.id}/channels`, {
    name: 'startup-messages',
  })
  const messages = `/conversations/${channel.id}/messages`
  await create(request, messages, { body: 'Read during prefetch' })
  const context = await signedIn(browser, ada)
  try {
    const page = await context.newPage()
    const screen = await holdChunk(page, 'MessagesPage')
    const connect = await holdRealtime(page)
    const prefetched = page.waitForResponse(
      (response) => new URL(response.url()).pathname === `/api/v1/global-messages${messages}`,
    )
    await page.goto(`/messages/${channel.id}`, { waitUntil: 'commit' })
    await screen.blocked
    expect(await (await prefetched).json()).toMatchObject({
      items: [{ body: 'Read during prefetch' }],
    })
    await create(request, messages, { body: 'Sent after prefetch' })
    screen.release()
    connect()
    await expect(page.getByRole('log').getByText('Sent after prefetch')).toBeVisible()
  } finally {
    await context.close()
  }
})

test('a failed Quick Capture chunk reloads once and offers recovery inside the shell', async ({
  browser,
  request,
}) => {
  const { home } = await fixture(request, 'capture')
  const context = await signedIn(browser, ada)
  try {
    const page = await context.newPage()
    await page.route(
      (url) => chunk('QuickCaptureDialog').test(url.pathname),
      (route) => route.abort(),
    )
    await page.goto(home)
    const sidebar = page.getByRole('complementary', { name: 'Workspace' })
    await expect(sidebar).toBeVisible()
    const reloaded = page.waitForEvent('framenavigated', (frame) => frame === page.mainFrame())
    await page.keyboard.press('ControlOrMeta+Shift+k')
    await reloaded
    await expect(sidebar).toBeVisible()
    await page.keyboard.press('ControlOrMeta+Shift+k')
    const dialog = page.getByRole('dialog', { name: 'Capture' })
    await expect(dialog.getByRole('button', { name: 'Reload page' })).toBeVisible()
    await dialog.getByRole('button', { name: 'Close' }).click()
    await expect(sidebar.getByRole('link', { name: 'Home', exact: true })).toBeVisible()
  } finally {
    await context.close()
  }
})

test('a failed route chunk leaves navigation available after the automatic reload', async ({
  browser,
  request,
}) => {
  const { home } = await fixture(request, 'route')
  const context = await signedIn(browser, ada)
  try {
    const page = await context.newPage()
    let loads = 0
    page.on('request', (request) => {
      if (
        request.resourceType() === 'document' &&
        new URL(request.url()).pathname === `${home}/tasks`
      )
        loads += 1
    })
    await page.route(
      (url) => chunk('TasksPage').test(url.pathname),
      (route) => route.abort(),
    )
    await page.goto(`${home}/tasks`, { waitUntil: 'commit' })
    const main = page.getByRole('main')
    await expect(main.getByRole('button', { name: 'Reload page' })).toBeVisible()
    await expect.poll(() => loads).toBe(2)
    await page
      .getByRole('complementary', { name: 'Workspace' })
      .getByRole('link', { name: 'Home', exact: true })
      .click()
    await expect(
      main.getByRole('heading', { name: /^Good (morning|afternoon|evening),/ }),
    ).toBeVisible()
  } finally {
    await context.close()
  }
})

test('a page renamed after hover prefetch shows the new title on opening', async ({
  browser,
  request,
}) => {
  const { project, home } = await fixture(request, 'rename')
  const doc = await create<{ id: string }>(request, `/projects/${project.id}/pages`, {
    title: 'Before hover rename',
  })
  const context = await signedIn(browser, ada)
  try {
    const page = await context.newPage()
    await page.goto(home)
    const sidebar = page.getByRole('complementary', { name: 'Workspace' })
    await sidebar.getByRole('button', { name: 'Expand Startup rename project' }).click()
    const link = sidebar.getByRole('link', { name: 'Before hover rename', exact: true })
    const url = `**/api/v1/pages/${doc.id}`
    const prefetched = page.waitForResponse(url)
    await link.hover()
    expect(await (await prefetched).json()).toMatchObject({ title: 'Before hover rename' })
    const changed = await request.patch(`/api/v1/pages/${doc.id}`, {
      data: { title: 'After hover rename' },
    })
    expect(changed.ok()).toBe(true)
    await link.click()
    await expect(page.getByRole('main').getByLabel('Title', { exact: true })).toHaveValue(
      'After hover rename',
      { timeout: 5_000 },
    )
  } finally {
    await context.close()
  }
})

test('files dropped on Messages while the composer loads are attached when it opens', async ({
  browser,
  request,
}) => {
  const { project } = await fixture(request, 'drop')
  const channel = await create<{ id: string }>(request, `/projects/${project.id}/channels`, {
    name: 'startup-file-drop',
  })
  await create(request, `/conversations/${channel.id}/messages`, { body: 'Drop here' })
  const context = await signedIn(browser, ada)
  try {
    const page = await context.newPage()
    const composer = await holdChunk(page, 'Composer')
    await page.goto(`/messages/${channel.id}`, { waitUntil: 'commit' })
    await composer.blocked
    const log = page.getByRole('log')
    await expect(log.getByText('Drop here')).toBeVisible()
    await expect(page.locator('.syna-composer')).toHaveCount(0)
    const files = await page.evaluateHandle(() => {
      const transfer = new DataTransfer()
      transfer.items.add(new File(['a pending file'], 'pending.txt', { type: 'text/plain' }))
      return transfer
    })
    await log.dispatchEvent('drop', { dataTransfer: files, bubbles: true, cancelable: true })
    const uploaded = page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === `/api/v1/conversations/${channel.id}/attachments` &&
        response.ok(),
    )
    composer.release()
    await uploaded
    await expect(page.locator('.syna-composer').getByText('pending.txt')).toBeVisible()
  } finally {
    await context.close()
  }
})
