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
