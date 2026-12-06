import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { queryKeys } from '@/api/hooks'
import { deferred } from '@/test-utils'
import type { InboxRouting, InboxRoutingCounts, UnroutedItem } from './api'
import { sourceKeys, useInboxRouting } from './api'

afterEach(() => vi.unstubAllGlobals())

const held = { id: 'w1', workspace_id: 'acme', connection_id: 'mine' } as UnroutedItem
const counted = (count: number): InboxRoutingCounts => ({
  items: count ? [{ workspace_id: 'acme', connection_id: 'mine', count }] : [],
  rules: [],
})

it('drops at once what the counts no longer count, and reads the list again', async () => {
  const answers = {
    routing: { items: [held], rules: [], next_cursor: null } as InboxRouting,
    counts: counted(1),
    gate: undefined as Promise<void> | undefined,
  }
  const fetch = vi.fn<(request: Request) => Promise<Response>>(async (request) => {
    if (request.url.includes('/counts')) return Response.json(answers.counts)
    await answers.gate
    return Response.json(answers.routing)
  })
  vi.stubGlobal('fetch', fetch)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, { user: { id: 'ada', name: 'Ada' }, workspaces: [] })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  const reads = () =>
    fetch.mock.calls.filter(([call]) => new URL(call.url).pathname === '/api/v1/me/inbox/routing')
      .length
  const { result } = renderHook(() => useInboxRouting(true), { wrapper })
  await waitFor(() => expect(result.current.data?.items).toEqual([held]))
  await waitFor(() => expect(client.getQueryData(sourceKeys.inboxCounts('ada'))).toBeDefined())
  const before = reads()

  // The rule that holds it was made private: the next poll of the counts says so, while
  // the list is still being read again.
  const gate = deferred()
  answers.gate = gate.promise
  answers.counts = counted(0)
  answers.routing = { items: [], rules: [], next_cursor: null }
  await act(() => client.refetchQueries({ queryKey: sourceKeys.inboxCounts('ada') }))

  await waitFor(() => expect(result.current.data?.items).toEqual([]))
  await waitFor(() => expect(reads()).toBeGreaterThan(before))
  gate.resolve()
})

it('leaves out every item of a source counted less until the list is read again', async () => {
  const other = { ...held, id: 'w2' }
  const answers = {
    routing: { items: [held, other], rules: [], next_cursor: null } as InboxRouting,
    counts: counted(2),
    failing: false,
  }
  const fetch = vi.fn<(request: Request) => Promise<Response>>(async (request) => {
    if (request.url.includes('/counts')) return Response.json(answers.counts)
    if (answers.failing) return Response.json({ detail: 'Down' }, { status: 503 })
    return Response.json(answers.routing)
  })
  vi.stubGlobal('fetch', fetch)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, { user: { id: 'ada', name: 'Ada' }, workspaces: [] })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  const { result } = renderHook(() => useInboxRouting(true), { wrapper })
  await waitFor(() => expect(result.current.data?.items).toEqual([held, other]))
  await waitFor(() => expect(client.getQueryData(sourceKeys.inboxCounts('ada'))).toBeDefined())

  // One of the two was made private: the source is still counted, once, and the list
  // cannot be read again.
  answers.failing = true
  answers.counts = counted(1)
  await act(() => client.refetchQueries({ queryKey: sourceKeys.inboxCounts('ada') }))

  await waitFor(() => expect(result.current.data?.items).toEqual([]))
  await waitFor(() => expect(result.current.isError).toBe(true))
  expect(result.current.data?.items).toEqual([])

  // Read again, the list shows what is still there.
  answers.failing = false
  answers.routing = { items: [held], rules: [], next_cursor: null }
  await act(() => result.current.refetch())
  await waitFor(() => expect(result.current.data?.items).toEqual([held]))
})

it('keeps what is listed of a source counted as much as before', async () => {
  const fetch = vi.fn<(request: Request) => Promise<Response>>(async (request) =>
    Response.json(
      request.url.includes('/counts')
        ? counted(5)
        : { items: [held], rules: [], next_cursor: 'next' },
    ),
  )
  vi.stubGlobal('fetch', fetch)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, { user: { id: 'ada', name: 'Ada' }, workspaces: [] })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  const { result } = renderHook(() => useInboxRouting(true), { wrapper })
  await waitFor(() => expect(result.current.data?.items).toEqual([held]))
  await waitFor(() => expect(client.getQueryData(sourceKeys.inboxCounts('ada'))).toBeDefined())

  await act(() => client.refetchQueries({ queryKey: sourceKeys.inboxCounts('ada') }))

  expect(result.current.data?.items).toEqual([held])
})
