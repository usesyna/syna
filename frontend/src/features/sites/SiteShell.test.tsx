import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { beforeEach, afterEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { TooltipProvider } from '@/components/ui/Tooltip'

beforeEach(async () => {
  await i18n.changeLanguage('en')
})

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

function deferredResponse() {
  let resolve!: (response: Response) => void
  const promise = new Promise<Response>((complete) => {
    resolve = complete
  })
  return { promise, resolve }
}

it('navigates the published tree, renders placeholders and only searches the public endpoint', async () => {
  const nodes = [
    { id: 'guide', parent_id: null, title: 'Guide', kind: 'doc', icon: null },
    { id: 'packing', parent_id: 'guide', title: 'Packing', kind: 'doc', icon: null },
  ]
  const fetch = vi.fn(async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname.endsWith('/visits')) return new Response(null, { status: 204 })
    if (url.pathname.endsWith('/search')) {
      expect(url.searchParams.get('q')).toBe('rain')
      return Response.json([{ id: 'packing', title: 'Packing', excerpt: 'Prepare for rain' }])
    }
    const item = url.searchParams.get('item')
    return Response.json({
      title: 'Field guide',
      icon: null,
      theme: 'dark',
      root_id: null,
      nodes,
      item: item
        ? {
            id: item,
            full_width: item === 'guide' ? false : undefined,
            views: null,
            board: null,
            content: {
              type: 'doc',
              content: [
                {
                  type: 'blockGroup',
                  content: [
                    {
                      type: 'blockContainer',
                      content: [{ type: 'paragraph', content: [{ type: 'mentionPlaceholder' }] }],
                    },
                  ],
                },
              ],
            },
          }
        : null,
    })
  })
  vi.stubGlobal('fetch', fetch)
  vi.stubGlobal('scrollTo', vi.fn())
  const { SiteShell } = await import('./SiteShell')
  const user = userEvent.setup()
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={['/s/field-guide']}>
        <Routes>
          <Route path="/s/:slug/:item?" element={<SiteShell />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  expect(
    (await screen.findByRole('heading', { name: 'Field guide' })).closest('[data-theme]'),
  ).toHaveAttribute('data-theme', 'dark')
  const main = screen.getByRole('main')
  const sidebar = screen.getByRole('complementary')
  expect(sidebar.parentElement).toBe(main.parentElement)
  expect(sidebar).toHaveClass('syna-site-sidebar', 'md:sticky', 'md:self-start')
  expect(within(sidebar).getByRole('navigation', { name: 'Site navigation' })).toBeInTheDocument()
  const drawer = main.parentElement?.querySelector('details')
  expect(drawer).toHaveClass('md:hidden')
  expect(drawer).toHaveTextContent('Site navigation')
  await user.click(within(screen.getByRole('main')).getByRole('link', { name: 'Guide' }))
  const guide = await screen.findByRole('heading', { name: 'Guide' })
  expect(guide.closest('article')).toHaveClass('max-w-(--measure)')
  await user.click(within(screen.getByRole('main')).getByRole('link', { name: 'Packing' }))
  const packing = await screen.findByRole('heading', { name: 'Packing' })
  expect(packing.closest('article')).toHaveClass('w-full')
  expect(packing.closest('article')).not.toHaveClass('max-w-(--measure)')
  expect(screen.getByRole('navigation', { name: 'Breadcrumbs' })).toHaveTextContent('Guide')
  expect(screen.getByText('Private page')).toBeVisible()
  await user.type(screen.getByRole('searchbox', { name: 'Search this site' }), 'rain{Enter}')
  expect(await screen.findByText('Prepare for rain')).toBeVisible()
  expect(fetch.mock.calls.every(([request]) => request.credentials === 'omit')).toBe(true)
})

it('uses the database width for a non-wide entry while loading and after navigation', async () => {
  const site = {
    title: 'Field guide',
    theme: 'light',
    root_id: 'guide',
    nodes: [
      { id: 'guide', parent_id: null, title: 'Guide', kind: 'doc' },
      { id: 'packing', parent_id: 'guide', title: 'Packing', kind: 'database' },
    ],
  }
  const database = deferredResponse()
  vi.stubGlobal('scrollTo', vi.fn())
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname.endsWith('/visits')) return new Response(null, { status: 204 })
    if (url.searchParams.get('item') === 'packing') return database.promise
    return Response.json({ ...site, item: { id: 'guide', full_width: false } })
  })
  const { SiteShell } = await import('./SiteShell')
  const user = userEvent.setup()
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={['/s/field-guide']}>
        <Routes>
          <Route path="/s/:slug/:item?" element={<SiteShell />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  await screen.findByRole('heading', { name: 'Guide' })
  const main = within(screen.getByRole('main'))
  await user.click(main.getByRole('link', { name: 'Packing' }))
  expect((await main.findByText(i18n.t('ui.loading'))).parentElement).toHaveClass('max-w-6xl')

  database.resolve(Response.json({ ...site, item: { id: 'packing', full_width: false } }))
  const article = (await main.findByRole('heading', { name: 'Packing' })).closest('article')
  expect(article).toHaveClass('max-w-6xl')
  expect(article).not.toHaveClass('max-w-(--measure)')
})

it('revalidates an open reader and its search on focus', async () => {
  let searchRestricted = false
  let siteWithdrawn = false
  vi.stubGlobal('scrollTo', vi.fn())
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const { pathname } = new URL(request.url)
      if (pathname.endsWith('/visits')) return new Response(null, { status: 204 })
      if (pathname.endsWith('/search')) {
        return Response.json(
          searchRestricted
            ? []
            : [{ id: 'packing', title: 'Packing', excerpt: 'Prepare for rain' }],
        )
      }
      if (siteWithdrawn) {
        return Response.json(
          { code: 'site.not_found', detail: 'Site or page not found' },
          { status: 404 },
        )
      }
      return Response.json({
        title: 'Field guide',
        icon: null,
        theme: 'light',
        root_id: null,
        nodes: [],
        item: null,
      })
    }),
  )
  const { SiteShell } = await import('./SiteShell')
  const client = new QueryClient({ defaultOptions: { queries: { refetchOnWindowFocus: false } } })
  const user = userEvent.setup()
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/s/field-guide']}>
        <Routes>
          <Route path="/s/:slug/:item?" element={<SiteShell />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  expect(await screen.findByRole('heading', { name: 'Field guide' })).toBeVisible()
  await user.type(screen.getByRole('searchbox', { name: 'Search this site' }), 'rain{Enter}')
  expect(await screen.findByText('Prepare for rain')).toBeVisible()

  function focus() {
    act(() => window.dispatchEvent(new Event('focus')))
  }
  searchRestricted = true
  focus()
  expect(await screen.findByText('No published content matches your search.')).toBeVisible()
  expect(screen.queryByText('Prepare for rain')).not.toBeInTheDocument()
  expect(screen.getByRole('heading', { name: 'Field guide' })).toBeVisible()

  siteWithdrawn = true
  focus()
  expect(
    await screen.findByRole('heading', { name: 'This site or page is unavailable.' }),
  ).toBeVisible()
  await waitFor(() => expect(document.title).not.toBe('Field guide'))
})

it('discards a pre-revocation response from the initial page request', async () => {
  const { SiteShell } = await import('./SiteShell')
  const stale = deferredResponse()
  const fetch = vi
    .fn<(request: Request) => Promise<Response>>()
    .mockReturnValueOnce(stale.promise)
    .mockResolvedValueOnce(Response.json({ code: 'site.not_found' }, { status: 404 }))
  vi.stubGlobal('fetch', fetch)
  vi.stubGlobal('scrollTo', vi.fn())
  const client = new QueryClient()
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/s/field-guide']}>
        <Routes>
          <Route path="/s/:slug/:item?" element={<SiteShell />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1))
  const initial = fetch.mock.calls[0]?.[0]
  act(() => window.dispatchEvent(new Event('focus')))
  expect(initial?.signal.aborted).toBe(true)
  const unavailable = await screen.findByRole('heading', {
    name: 'This site or page is unavailable.',
  })
  await act(async () => {
    stale.resolve(
      Response.json({
        title: 'Revoked field guide',
        theme: 'light',
        root_id: null,
        nodes: [],
        item: null,
      }),
    )
  })
  expect(unavailable).toBeVisible()
  expect(fetch).toHaveBeenCalledTimes(2)
})

it('refreshes the page and its embed while visible and honours Retry-After', async () => {
  const { SiteShell } = await import('./SiteShell')
  vi.useFakeTimers()
  const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible')
  vi.stubGlobal('scrollTo', vi.fn())
  let edition = 'first'
  let pages = 0
  let embeds = 0
  let inFlightRetry: Request | undefined
  const staleRetry = deferredResponse()
  const throttled = () =>
    Response.json(
      { code: 'public_link.throttled' },
      { status: 429, headers: { 'Retry-After': '45' } },
    )
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const { pathname } = new URL(request.url)
      if (pathname.endsWith('/visits')) return new Response(null, { status: 204 })
      if (pathname.endsWith('/items/packing')) {
        embeds += 1
        if (embeds === 2) return throttled()
        return Response.json({
          id: 'packing',
          views: [
            {
              id: null,
              name: null,
              layout: 'table',
              columns: [{ id: 'title', name: 'Item', type: 'title' }],
              groups: [
                {
                  name: null,
                  rows: [{ id: 'item', cells: { title: [{ text: `${edition} jacket` }] } }],
                },
              ],
            },
          ],
        })
      }
      pages += 1
      if (pages === 2) return throttled()
      if (pages === 3) {
        inFlightRetry = request
        return staleRetry.promise
      }
      return Response.json({
        title: 'Field guide',
        theme: 'light',
        root_id: 'guide',
        nodes: [
          { id: 'guide', parent_id: null, title: 'Guide', kind: 'doc' },
          { id: 'packing', parent_id: 'guide', title: 'Packing', kind: 'database' },
        ],
        item: {
          id: 'guide',
          content: {
            type: 'doc',
            content: [
              {
                type: 'blockGroup',
                content: [
                  {
                    type: 'blockContainer',
                    content: [
                      {
                        type: 'paragraph',
                        content: [{ type: 'text', text: `${edition} instructions` }],
                      },
                    ],
                  },
                  {
                    type: 'blockContainer',
                    content: [{ type: 'siteEmbed', attrs: { pageId: 'packing' } }],
                  },
                ],
              },
            ],
          },
        },
      })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TooltipProvider>
        <MemoryRouter initialEntries={['/s/field-guide']}>
          <Routes>
            <Route path="/s/:slug/:item?" element={<SiteShell />} />
          </Routes>
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  )
  const advance = (milliseconds: number) => act(() => vi.advanceTimersByTimeAsync(milliseconds))
  await advance(100)
  expect(screen.getByText('first instructions')).toBeVisible()
  expect(screen.getByText('first jacket')).toBeVisible()
  expect([pages, embeds]).toEqual([1, 1])

  visibility.mockReturnValue('hidden')
  act(() => document.dispatchEvent(new Event('visibilitychange')))
  await advance(300_000)
  expect([pages, embeds]).toEqual([1, 1])

  visibility.mockReturnValue('visible')
  act(() => document.dispatchEvent(new Event('visibilitychange')))
  await advance(100)
  expect([pages, embeds]).toEqual([2, 2])
  act(() => window.dispatchEvent(new Event('focus')))
  await advance(44_000)
  expect([pages, embeds]).toEqual([2, 2])
  expect(screen.getByText('first instructions')).toBeVisible()
  expect(screen.getByText('first jacket')).toBeVisible()

  edition = 'second'
  await advance(1_000)
  expect([pages, embeds]).toEqual([3, 3])
  expect(screen.getByText('first instructions')).toBeVisible()
  expect(screen.getByText('second jacket')).toBeVisible()
  act(() => window.dispatchEvent(new Event('focus')))
  expect(inFlightRetry?.signal.aborted).toBe(true)
  staleRetry.resolve(Response.json({ title: 'Stale guide' }))
  await advance(100)
  expect([pages, embeds]).toEqual([4, 4])
  expect(screen.getByText('second instructions')).toBeVisible()
  expect(screen.getByText('second jacket')).toBeVisible()

  edition = 'third'
  await advance(255_000)
  expect([pages, embeds]).toEqual([5, 5])
  expect(screen.getByText('third instructions')).toBeVisible()
  expect(screen.getByText('third jacket')).toBeVisible()
})

it('uses the public document endpoint for a published HTML page and its embed', async () => {
  const { SiteShell } = await import('./SiteShell')
  const nodes = [
    { id: 'guide', parent_id: null, title: 'Guide', kind: 'doc' },
    { id: 'charts', parent_id: 'guide', title: 'Charts', kind: 'html' },
  ]
  const chart = { id: 'charts', html_revision: 4 }
  const content = {
    type: 'doc',
    content: [
      {
        type: 'blockGroup',
        content: [
          {
            type: 'blockContainer',
            content: [{ type: 'siteEmbed', attrs: { pageId: 'charts', height: 440 } }],
          },
        ],
      },
    ],
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname.endsWith('/visits')) return new Response(null, { status: 204 })
      if (url.pathname.endsWith('/items/charts')) return Response.json(chart)
      return Response.json({
        title: 'Field guide',
        theme: 'light',
        root_id: 'guide',
        nodes,
        item: url.searchParams.get('item') === 'charts' ? chart : { id: 'guide', content },
      })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TooltipProvider>
        <MemoryRouter initialEntries={['/s/field-guide']}>
          <Routes>
            <Route path="/s/:slug/:item?" element={<SiteShell />} />
          </Routes>
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  )
  const embedded = await screen.findByTitle('Charts')
  const src = '/api/v1/public/sites/field-guide/html-pages/charts/document?v=4'
  expect(embedded).toHaveAttribute('src', src)
  expect(embedded).toHaveStyle({ height: '440px' })
  expect(embedded.getAttribute('sandbox')).toContain('allow-scripts')
  expect(embedded.getAttribute('sandbox')).not.toContain('allow-same-origin')
  expect(embedded).not.toHaveAttribute('srcdoc')

  const link = within(screen.getByRole('main')).getAllByRole('link', { name: 'Charts' })[0]!
  await userEvent.click(link)
  await waitFor(() => expect(screen.getByTitle('Charts')).not.toHaveStyle({ height: '440px' }))
  expect(screen.getByTitle('Charts')).toHaveAttribute('src', src)
})
