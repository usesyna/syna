import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { ProjectActivity } from './ProjectActivity'

import { projectActivityEdited } from './activityEvents'

function showActivity() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <ProjectActivity projectId="handbook-id" projectSlug="handbook" workspaceSlug="studio" />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(async () => {
  cleanup()
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  await i18n.changeLanguage('en')
})

it('shows localized counts and fetches the matching items when each count opens', async () => {
  await i18n.changeLanguage('it')
  const timestamp = new Date().toISOString()
  const request = vi.fn(async (input: Request) => {
    const path = new URL(input.url).pathname
    const base = '/api/v1/projects/handbook-id/activity'
    if (path === base)
      return Response.json({ pages_updated: 1, facts_verified: 2, refresh_after_ms: null })
    if (path === `${base}/pages`)
      return Response.json({
        items: [{ id: 'guide', title: 'Guida', excerpt: null, activity_at: timestamp }],
        next_cursor: null,
      })
    if (path === `${base}/facts`)
      return Response.json({
        items: [
          { id: 'receipt', title: null, excerpt: 'Conserva le ricevute.', activity_at: timestamp },
          { id: 'limit', title: 'Limite di spesa', excerpt: null, activity_at: timestamp },
        ],
        next_cursor: null,
      })
    return Response.json({}, { status: 404 })
  })
  vi.stubGlobal('fetch', request)
  showActivity()

  const pages = await screen.findByRole('button', { name: '1 pagina aggiornata' })
  const facts = screen.getByRole('button', { name: '2 fatti verificati' })
  expect(screen.getByText('Ultimi 7 giorni')).toBeVisible()
  expect(request).toHaveBeenCalledTimes(1)

  fireEvent.click(pages)
  const updated = within(screen.getByRole('dialog', { name: 'Pagine aggiornate' }))
  expect(await updated.findByRole('link', { name: /Guida/ })).toHaveAttribute(
    'href',
    '/w/studio/p/handbook/pages/guide',
  )
  fireEvent.keyDown(updated.getByRole('heading'), { key: 'Escape' })

  fireEvent.click(facts)
  const verified = within(screen.getByRole('dialog', { name: 'Fatti verificati' }))
  expect(await verified.findByRole('link', { name: /Conserva le ricevute/ })).toHaveAttribute(
    'href',
    '/w/studio/memories/receipt',
  )
  expect(verified.getAllByRole('link')).toHaveLength(2)
})

it('expands only consecutive pages with the same revision writer', async () => {
  await i18n.changeLanguage('it')
  const writer = {
    agent: 'mcp',
    created_by_id: 'ada',
    label: 'Written by an agent through MCP (Import agent)',
  }
  const items = ['Guida', 'Indice', 'Regole', 'Archivio'].map((title, index) => ({
    id: String(index),
    title,
    activity_at: new Date().toISOString(),
    writer: index === 2 ? null : writer,
  }))
  vi.stubGlobal('fetch', async (request: Request) =>
    Response.json(
      new URL(request.url).pathname.endsWith('/pages')
        ? { items, next_cursor: null }
        : { pages_updated: 4, facts_verified: 0, refresh_after_ms: null },
    ),
  )
  showActivity()
  fireEvent.click(await screen.findByRole('button', { name: '4 pagine aggiornate' }))
  const toggle = await screen.findByRole('button', { name: 'Import agent ha aggiornato 2 pagine' })
  expect(toggle).toHaveAttribute('aria-expanded', 'false')
  expect(screen.getAllByRole('link')).toHaveLength(2)
  fireEvent.click(toggle)
  expect(toggle).toHaveAttribute('aria-expanded', 'true')
  expect(screen.getAllByRole('link').map((link) => link.getAttribute('href'))).toEqual(
    items.map((item) => `/w/studio/p/handbook/pages/${item.id}`),
  )
})

it('shows an empty week without showing any count controls', async () => {
  vi.stubGlobal('fetch', async () =>
    Response.json({ pages_updated: 0, facts_verified: 0, refresh_after_ms: null }),
  )
  showActivity()

  expect(await screen.findByText('No recent changes')).toBeVisible()
  expect(screen.getByText('Last 7 days')).toBeVisible()
  expect(screen.queryByRole('button')).toBeNull()
})

it.each(['focus', 'visibility'])('refreshes the count and open list on %s', async (trigger) => {
  const timestamp = new Date().toISOString()
  let expired = false
  vi.stubGlobal('fetch', async (input: Request) => {
    if (new URL(input.url).pathname.endsWith('/facts')) {
      return Response.json({
        items: [
          { id: 'current', title: 'Current fact', activity_at: timestamp },
          ...(!expired ? [{ id: 'old', title: 'Old fact', activity_at: timestamp }] : []),
        ],
        next_cursor: null,
      })
    }
    return Response.json({
      pages_updated: 0,
      facts_verified: expired ? 1 : 2,
      refresh_after_ms: null,
    })
  })
  showActivity()
  await vi.waitFor(() => fireEvent.click(screen.getByRole('button', { name: '2 facts verified' })))
  const facts = within(screen.getByRole('dialog', { name: 'Verified facts' }))
  await vi.waitFor(() => expect(facts.getByRole('link', { name: /Old fact/ })).toBeVisible())

  expired = true
  if (trigger === 'focus') {
    fireEvent.focus(window)
  } else {
    fireEvent(document, new Event('visibilitychange'))
  }
  await vi.waitFor(() => {
    expect(screen.getByRole('button', { name: '1 fact verified' })).toBeVisible()
    expect(facts.getByRole('link', { name: /Current fact/ })).toBeVisible()
    expect(facts.queryByRole('link', { name: /Old fact/ })).toBeNull()
  })
})

it('uses cursor history to go forward and back through the drill-down', async () => {
  const timestamp = new Date().toISOString()
  const cursors: (string | null)[] = []
  vi.stubGlobal('fetch', async (input: Request) => {
    const url = new URL(input.url)
    if (!url.pathname.endsWith('/pages')) {
      return Response.json({ pages_updated: 21, facts_verified: 0, refresh_after_ms: null })
    }
    const cursor = url.searchParams.get('cursor')
    cursors.push(cursor)
    return Response.json({
      items: [
        { id: 'page-id', title: cursor ? 'Older page' : 'Newer page', activity_at: timestamp },
      ],
      next_cursor: cursor ? null : 'from-first-page',
    })
  })
  showActivity()
  fireEvent.click(await screen.findByRole('button', { name: '21 pages updated' }))
  expect(await screen.findByRole('link', { name: /Newer page/ })).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Next' }))
  expect(await screen.findByRole('link', { name: /Older page/ })).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Previous' }))
  expect(await screen.findByRole('link', { name: /Newer page/ })).toBeVisible()
  expect(cursors).toEqual([null, 'from-first-page', null])
})

it('coalesces local edits in the same project and skips hidden or unmounted summaries', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible')
  const request = vi.fn(async () =>
    Response.json({ pages_updated: 0, facts_verified: 0, refresh_after_ms: null }),
  )
  vi.stubGlobal('fetch', request)
  const { unmount } = showActivity()
  await vi.waitFor(() => expect(screen.getByText('No recent changes')).toBeVisible())

  const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))
  projectActivityEdited('other-project')
  await advance(6_000)
  expect(request).toHaveBeenCalledTimes(1)

  projectActivityEdited('handbook-id')
  await advance(3_000)
  projectActivityEdited('handbook-id')
  projectActivityEdited('handbook-id')
  await advance(3_000)
  projectActivityEdited('other-project')
  expect(request).toHaveBeenCalledTimes(1)
  await advance(2_000)
  expect(request).toHaveBeenCalledTimes(2)

  projectActivityEdited('handbook-id')
  visibility.mockReturnValue('hidden')
  fireEvent(document, new Event('visibilitychange'))
  fireEvent.focus(window)
  projectActivityEdited('handbook-id')
  await advance(120_000)
  expect(request).toHaveBeenCalledTimes(2)

  visibility.mockReturnValue('visible')
  fireEvent(document, new Event('visibilitychange'))
  fireEvent.focus(window)
  await advance(6_000)
  expect(request).toHaveBeenCalledTimes(3)

  projectActivityEdited('handbook-id')
  unmount()
  fireEvent.focus(window)
  fireEvent(document, new Event('visibilitychange'))
  projectActivityEdited('handbook-id')
  await advance(120_000)
  expect(request).toHaveBeenCalledTimes(3)
})

it('polls only the summary once a minute while the tab is visible', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  const requests: string[] = []
  const base = '/api/v1/projects/handbook-id/activity'
  vi.stubGlobal('fetch', async (input: Request) => {
    const path = new URL(input.url).pathname
    requests.push(path)
    return Response.json(
      path === base
        ? { pages_updated: 1, facts_verified: 0, refresh_after_ms: null }
        : { items: [], next_cursor: null },
    )
  })
  showActivity()
  await vi.waitFor(() => fireEvent.click(screen.getByRole('button', { name: '1 page updated' })))
  await vi.waitFor(() => expect(requests).toEqual([base, `${base}/pages`]))

  await act(() => vi.advanceTimersByTimeAsync(59_000))
  expect(requests).toEqual([base, `${base}/pages`])
  await act(() => vi.advanceTimersByTimeAsync(1_000))
  expect(requests).toEqual([base, `${base}/pages`, base])
})
