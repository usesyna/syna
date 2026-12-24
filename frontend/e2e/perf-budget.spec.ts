import { expect, test } from '@playwright/test'
import type { APIRequestContext, Browser, Route } from '@playwright/test'
import { ada, attemptSuffix, createWorkspace, signedIn, signInAdmin } from './support'

// Limits allow about 15% above the measured startup assets of each production route.
const jsBudget = {
  Inbox: 1_750_000,
  Home: 1_760_000,
  Tasks: 1_720_000,
  Page: 1_920_000,
  Database: 1_920_000,
  Whiteboard: 1_750_000,
  Messages: 2_100_000,
} as const

// Leave room for local Chrome scheduling while staying below the previous FCP on every route.
const fcpBudgetMs = 300

function median(values: number[]) {
  return values.toSorted((a, b) => a - b)[Math.floor(values.length / 2)]!
}

async function createItem(
  request: APIRequestContext,
  path: string,
  data: Record<string, unknown>,
): Promise<{ id: string; slug: string }> {
  const response = await request.post(`/api/v1${path}`, { data })
  expect(response.ok(), `POST ${path}: ${response.status()}`).toBe(true)
  return response.json()
}

type ColdRoute = {
  name: keyof typeof jsBudget
  path: string
  selector?: string
  text?: string
}

async function measureColdRoute(
  browser: Browser,
  route: ColdRoute,
  workspaceId: string,
  pageId: string,
) {
  const context = await signedIn(browser, ada)
  try {
    await context.addInitScript(
      ({ workspaceId, pageId }) =>
        localStorage.setItem(`syna.recentPages.${workspaceId}`, JSON.stringify([pageId])),
      { workspaceId, pageId },
    )
    await context.addInitScript(({ selector, text }) => {
      performance.setResourceTimingBufferSize(2000)
      const ready = () => {
        const main = document.querySelector('main')
        const content = selector ? main?.querySelector(selector) : main
        if (content && (selector || content.textContent?.includes(text ?? ''))) {
          performance.mark('route-content')
        } else {
          requestAnimationFrame(ready)
        }
      }
      requestAnimationFrame(ready)
    }, route)
    const page = await context.newPage()
    await page.goto(route.path)
    const main = page.getByRole('main')
    const content = route.selector ? main.locator(route.selector) : main.getByText(route.text!)
    await expect(content.first()).toBeVisible()
    if (route.name === 'Page') await expect(content.first()).toHaveValue(route.text!)
    await page.waitForFunction(
      () =>
        performance.getEntriesByName('first-contentful-paint').length &&
        performance.getEntriesByName('route-content').length,
    )
    return await page.evaluate(() => {
      const fcp = performance.getEntriesByName('first-contentful-paint')[0]!.startTime
      const useful = performance.getEntriesByName('route-content')[0]!.startTime
      const resources = (performance.getEntriesByType('resource') as PerformanceResourceTiming[])
        .map(({ name, startTime, responseEnd, decodedBodySize }) => ({
          file: new URL(name).pathname,
          startTime,
          responseEnd,
          bytes: decodedBodySize,
        }))
        .filter(({ file }) => /\.(js|css)$/.test(file))
      const firstPaint = resources.filter(({ responseEnd }) => responseEnd <= fcp)
      const bytes = firstPaint
        .filter(({ file }) => file.endsWith('.js'))
        .reduce((sum, asset) => sum + asset.bytes, 0)
      return { fcp, useful, bytes, firstPaint, resources }
    })
  } finally {
    await context.close()
  }
}

test('cold routes stay within their startup budgets', async ({ browser, request }, testInfo) => {
  test.skip(
    process.env.SYNA_E2E_BUNDLE !== 'production',
    'Run vite build, then set SYNA_E2E_BUNDLE=production',
  )
  test.setTimeout(120_000)
  await signInAdmin(request)
  const workspace = await createWorkspace(
    request,
    'Performance Lab',
    `perf-lab${attemptSuffix(testInfo)}`,
  )
  const project = await createItem(request, `/workspaces/${workspace.id}/projects`, {
    name: 'Performance Project',
    default_level_rank: 10,
  })
  const brief = await createItem(request, `/projects/${project.id}/pages`, {
    title: 'Performance brief',
  })
  const database = await createItem(request, `/projects/${project.id}/databases`, {
    title: 'Performance database',
  })
  await createItem(request, `/databases/${database.id}/rows`, { title: 'Performance row' })
  const board = await createItem(request, `/projects/${project.id}/whiteboards`, {
    title: 'Performance board',
  })
  const channel = await createItem(request, `/projects/${project.id}/channels`, {
    name: 'performance-chat',
  })
  await createItem(request, `/conversations/${channel.id}/messages`, {
    body: 'Performance message',
  })
  await createItem(request, '/capture', { title: 'Performance clipping', note: 'Inbox fixture' })

  const home = `/w/${workspace.slug}`
  const projectPath = `${home}/p/${project.slug}`
  const routes = [
    { name: 'Inbox', path: `${home}/inbox`, text: 'Performance clipping' },
    { name: 'Home', path: home, text: 'Performance brief' },
    { name: 'Tasks', path: `${home}/tasks`, text: 'No assigned rows' },
    {
      name: 'Page',
      path: `${projectPath}/pages/${brief.id}`,
      selector: '[aria-label="Title"]',
      text: 'Performance brief',
    },
    { name: 'Database', path: `${projectPath}/pages/${database.id}`, text: 'Performance row' },
    {
      name: 'Whiteboard',
      path: `${projectPath}/whiteboards/${board.id}`,
      selector: '.excalidraw .interactive',
    },
    { name: 'Messages', path: `/messages/${channel.id}`, text: 'Performance message' },
  ] satisfies ColdRoute[]

  for (const route of routes) {
    await test.step(route.name, async () => {
      const samples = []
      for (let sample = 0; sample < 3; sample++) {
        samples.push(await measureColdRoute(browser, route, workspace.id, brief.id))
      }
      const fcp = median(samples.map((sample) => sample.fcp))
      const useful = median(samples.map((sample) => sample.useful))
      const bytes = median(samples.map((sample) => sample.bytes))
      console.log(
        `${route.name}: ${bytes} JS bytes, FCP ${fcp.toFixed(0)} ms, content ${useful.toFixed(0)} ms (medians)`,
      )
      await testInfo.attach(`${route.name} resources`, {
        body: JSON.stringify(samples, null, 2),
        contentType: 'application/json',
      })
      for (const timing of samples) {
        expect(timing.bytes, `${route.name} JavaScript loaded before FCP`).toBeGreaterThan(0)
        expect(timing.bytes, `${route.name} JavaScript loaded before FCP`).toBeLessThanOrEqual(
          jsBudget[route.name],
        )
      }
      expect(fcp, `${route.name} median first contentful paint`).toBeLessThanOrEqual(fcpBudgetMs)
      if (route.name === 'Database' || route.name === 'Whiteboard') {
        expect(useful, `${route.name} median useful content`).toBeLessThan(1_000)
      }
    })
  }
})

test('Inbox and a page render cached content while their refresh is pending', async ({
  browser,
  request,
}, testInfo) => {
  await signInAdmin(request)
  const workspace = await createWorkspace(
    request,
    'Cached Navigation',
    `cached-navigation${attemptSuffix(testInfo)}`,
  )
  const project = await createItem(request, `/workspaces/${workspace.id}/projects`, {
    name: 'Cached Project',
    default_level_rank: 10,
  })
  const brief = await createItem(request, `/projects/${project.id}/pages`, {
    title: 'Cached brief',
  })
  const database = await createItem(request, `/projects/${project.id}/databases`, {
    title: 'Cached database',
  })
  await createItem(request, '/capture', { title: 'Cached clipping', note: 'Inbox fixture' })

  const context = await signedIn(browser, ada)
  try {
    const page = await context.newPage()
    const home = `/w/${workspace.slug}`
    const projectPath = `${home}/p/${project.slug}`
    const sidebar = page.getByRole('complementary', { name: 'Workspace' })
    const homeLink = sidebar.getByRole('link', { name: 'Home', exact: true })
    const inboxLink = sidebar.getByRole('link', { name: /^Inbox/ })
    const main = page.getByRole('main')
    const clipping = main.getByText('Cached clipping').first()
    const body = main.locator('.bn-editor')
    const inboxApi = /\/api\/v1\/me\/inbox\?/
    const briefApi = new RegExp(`/api/v1/pages/${brief.id}$`)
    const databaseApi = new RegExp(`/api/v1/databases/${database.id}$`)

    await page.goto(`${home}/inbox`)
    await expect(clipping).toBeVisible()
    await homeLink.click()
    await expect(
      main.getByRole('heading', { name: /^Good (morning|afternoon|evening),/ }),
    ).toBeVisible()

    async function returnWhileRefreshing(
      url: RegExp,
      pathname: string,
      navigate: () => Promise<unknown>,
      visible: () => Promise<void>,
    ) {
      await page.evaluate((target) => {
        performance.clearMarks('warm-route-skeleton')
        const observer = new MutationObserver(() => {
          if (location.pathname === target && document.querySelector('main [aria-busy="true"]')) {
            performance.mark('warm-route-skeleton')
            observer.disconnect()
          }
        })
        observer.observe(document.querySelector('main')!, {
          subtree: true,
          childList: true,
          attributes: true,
        })
        window.addEventListener('syna:test-warm-route-ready', () => observer.disconnect(), {
          once: true,
        })
      }, pathname)
      let release!: () => void
      const blocked = new Promise<void>((resolve) => (release = resolve))
      const handler = async (route: Route) => {
        const response = await route.fetch()
        await blocked
        await route.fulfill({ response })
      }
      await page.route(url, handler)
      const refreshed = page.waitForResponse(url)
      try {
        const refreshing = page.waitForRequest(url)
        await navigate()
        await refreshing
        await visible()
        await expect(main.locator('[aria-busy="true"]')).toHaveCount(0)
        expect(
          await page.evaluate(() => {
            window.dispatchEvent(new Event('syna:test-warm-route-ready'))
            return performance.getEntriesByName('warm-route-skeleton').length
          }),
        ).toBe(0)
      } finally {
        release()
        await refreshed
        await page.unroute(url, handler)
      }
    }

    // Age the queries without waiting for the freshness windows to expire.
    await page.clock.setFixedTime(Date.now() + 60_000)
    await returnWhileRefreshing(
      inboxApi,
      new URL(await inboxLink.evaluate((link: HTMLAnchorElement) => link.href)).pathname,
      () => inboxLink.click(),
      () => expect(clipping).toBeVisible(),
    )
    await homeLink.click()
    await sidebar.getByRole('button', { name: 'Expand Cached Project' }).click()
    const briefLink = sidebar.getByRole('link', { name: 'Cached brief', exact: true })
    const databaseLink = sidebar.getByRole('link', { name: 'Cached database', exact: true })

    // A stopped pointer and keyboard focus both warm scoped detail queries.
    const warmedDatabase = page.waitForResponse(databaseApi)
    await databaseLink.hover()
    expect((await warmedDatabase).ok()).toBe(true)
    const warmedBrief = page.waitForResponse(briefApi)
    await briefLink.focus()
    expect((await warmedBrief).ok()).toBe(true)
    await page.keyboard.press('Enter')
    await expect(page).toHaveURL(`${projectPath}/pages/${brief.id}`)
    await expect(body).toHaveAttribute('contenteditable', 'true')
    await body.click()
    await page.keyboard.type('Cached document text')
    await expect(body).toContainText('Cached document text')
    await expect(page.getByRole('status').filter({ hasText: /^Saved$/ })).toBeVisible()

    await homeLink.click()
    await expect(main.getByRole('link', { name: /Cached brief/ }).first()).toBeVisible()
    // Exercise the idle editor cache beyond the session's quick-remount grace period.
    await page.waitForTimeout(1100)
    await page.clock.setFixedTime(Date.now() + 120_000)
    await returnWhileRefreshing(
      briefApi,
      `${projectPath}/pages/${brief.id}`,
      () => page.goBack(),
      () => expect(body).toContainText('Cached document text'),
    )
  } finally {
    await context.close()
  }
})
