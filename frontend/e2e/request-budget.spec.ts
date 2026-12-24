import { expect, test } from '@playwright/test'
import type { Page, Request } from '@playwright/test'
import { addMember, createWorkspace, signedIn, signInAdmin } from './support'

function firstRealtimeHello(page: Page) {
  return page
    .waitForEvent('websocket', (socket) => new URL(socket.url()).pathname === '/api/v1/realtime')
    .then((socket) =>
      socket.waitForEvent(
        'framereceived',
        ({ payload }) => JSON.parse(String(payload)).type === 'hello',
      ),
    )
}

test('cold Inbox, Home and page loads stay within their API request budgets', async ({
  browser,
  request,
}) => {
  test.setTimeout(90_000)
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Request Budget', 'request-budget')
  const member = {
    name: 'Budget Editor',
    email: 'request-budget@example.com',
    password: 'request-budget-passphrase',
  }
  await addMember(request, browser, workspace.id, member)

  const projects: { id: string; slug: string }[] = []
  const recentIds: string[] = []
  for (const name of ['Editorial', 'Design', 'Research', 'Operations']) {
    const projectResponse = await request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name, default_level_rank: 10 },
    })
    expect(projectResponse.ok()).toBe(true)
    const project: { id: string; slug: string } = await projectResponse.json()
    projects.push(project)
    for (const title of [`${name} brief`, `${name} notes`]) {
      const pageResponse = await request.post(`/api/v1/projects/${project.id}/pages`, {
        data: { title },
      })
      expect(pageResponse.ok()).toBe(true)
      const document: { id: string } = await pageResponse.json()
      recentIds.push(document.id)
    }
  }
  const operations = projects[3]!
  const board = await request.post(`/api/v1/projects/${operations.id}/whiteboards`, {
    data: { title: 'Operations board' },
  })
  expect(board.ok()).toBe(true)

  const setup = await signedIn(browser, member)
  try {
    const capture = await setup.request.post('/api/v1/capture', {
      data: { title: 'Budget clipping', note: 'An item to show in the Inbox' },
    })
    expect(capture.ok()).toBe(true)
    // Known already: a device in a new time zone tells it to the account once.
    const zone = await setup.request.patch('/api/v1/auth/me', {
      data: { time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone },
    })
    expect(zone.ok()).toBe(true)
  } finally {
    await setup.close()
  }

  const home = `/w/${workspace.slug}`
  const routes = [
    { name: 'Inbox', path: `${home}/inbox`, ready: /Budget clipping/, budget: 20 },
    { name: 'Home', path: home, ready: /Operations brief/, budget: 31 },
    {
      name: 'Page',
      path: `${home}/p/${projects[0]!.slug}/pages/${recentIds[0]}`,
      ready: /^Editorial brief$/,
      budget: 31,
    },
  ]
  for (const route of routes) {
    await test.step(route.name, async () => {
      const context = await signedIn(browser, member)
      try {
        await context.addInitScript(
          ({ workspaceId, ids }) =>
            localStorage.setItem(`syna.recentPages.${workspaceId}`, JSON.stringify(ids)),
          { workspaceId: workspace.id, ids: recentIds },
        )
        const page = await context.newPage()
        const requests = new Map<string, number>()
        const pending = new Set<Request>()
        let lastActivity = Date.now()
        page.on('request', (request) => {
          const url = new URL(request.url())
          if (!url.pathname.startsWith('/api/')) return
          const key = `${request.method()} ${url.pathname}${url.search}`
          requests.set(key, (requests.get(key) ?? 0) + 1)
          pending.add(request)
          lastActivity = Date.now()
        })
        const settled = (request: Request) => {
          if (pending.delete(request)) lastActivity = Date.now()
        }
        page.on('requestfinished', settled)
        page.on('requestfailed', (request) => {
          // The double mount of development drops a request and sends it again.
          const url = new URL(request.url())
          const key = `${request.method()} ${url.pathname}${url.search}`
          const times = requests.get(key) ?? 0
          if (request.failure()?.errorText.includes('ABORTED') && times > 1)
            requests.set(key, times - 1)
          settled(request)
        })
        const hello = firstRealtimeHello(page)
        await page.goto(route.path)
        await hello
        await expect(page.getByRole('main').getByText(route.ready).first()).toBeVisible()
        const sidebar = page.getByRole('complementary', { name: 'Workspace' })
        await expect(sidebar.getByRole('link', { name: 'Editorial', exact: true })).toBeVisible()
        await expect.poll(() => pending.size === 0 && Date.now() - lastActivity >= 500).toBe(true)

        const count = requests.size
        const duplicates = [...requests].filter(
          ([key, times]) => key.startsWith('GET ') && times > 1,
        )
        console.log(`${route.name}: ${count} API requests (budget < ${route.budget})`)
        expect(duplicates, `${route.name} repeated a first-load API URL`).toEqual([])
        expect(count, `${route.name} first-load API requests`).toBeLessThan(route.budget)

        if (route.name !== 'Inbox') return
        const pagesUrl = `GET /api/v1/projects/${operations.id}/pages`
        const boardsUrl = `GET /api/v1/projects/${operations.id}/whiteboards`
        expect(requests.has(pagesUrl)).toBe(false)
        expect(requests.has(boardsUrl)).toBe(false)
        for (const mode of ['all', 'solo']) {
          if (mode === 'solo') {
            await sidebar.getByRole('button', { name: /Switch workspace/ }).click()
            await page.getByRole('menuitemradio', { name: 'Only Request Budget' }).click()
          }
          await sidebar.getByRole('button', { name: 'Expand Operations' }).click()
          await expect(sidebar.getByRole('link', { name: 'Operations notes' })).toBeVisible()
          await expect(sidebar.getByRole('link', { name: 'Operations board' })).toBeVisible()
          await sidebar.getByRole('button', { name: 'Collapse Operations' }).click()
          await expect(sidebar.getByRole('link', { name: 'Operations board' })).toHaveCount(0)
        }
        await page.keyboard.press('ControlOrMeta+k')
        await expect(
          page.getByRole('dialog').getByRole('option', { name: /Operations notes/ }),
        ).toBeVisible()
      } finally {
        await context.close()
      }
    })
  }
})
