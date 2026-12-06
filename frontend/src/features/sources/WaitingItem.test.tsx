import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { queryKeys } from '@/api/hooks'
import type { UnroutedItem } from './api'
import { sourceKeys, useWaitingItem } from './api'

afterEach(() => vi.unstubAllGlobals())

const waiting = (id: string, connectionId = 'github') =>
  ({ id, connection_id: connectionId, title: id }) as UnroutedItem

function setup(answer: UnroutedItem) {
  const fetch = vi.fn<(request: Request) => Promise<Response>>(async () => Response.json(answer))
  vi.stubGlobal('fetch', fetch)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, { user: { id: 'ada' }, workspaces: [] })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  return { fetch, client, wrapper }
}

it('starts a rule from a listed item without reading it again', () => {
  const { fetch, wrapper } = setup(waiting('w1'))

  const { result } = renderHook(() => useWaitingItem('github', 'w1', [waiting('w1')]), {
    wrapper,
  })

  expect(result.current?.id).toBe('w1')
  expect(fetch).not.toHaveBeenCalled()
})

it('reads alone an item older than the newest listed', async () => {
  const { fetch, wrapper } = setup(waiting('w9'))

  const { result } = renderHook(() => useWaitingItem('github', 'w9', [waiting('w1')]), {
    wrapper,
  })

  await waitFor(() => expect(result.current?.id).toBe('w9'))
  expect(new URL(fetch.mock.calls[0]![0].url).pathname).toBe('/api/v1/unrouted-items/w9')
})

it('never starts a rule of this source from an item of another one', async () => {
  const { fetch, wrapper } = setup(waiting('w9', 'slack'))

  const { result } = renderHook(() => useWaitingItem('github', 'w9', []), { wrapper })

  await waitFor(() => expect(fetch).toHaveBeenCalled())
  expect(result.current).toBeUndefined()
})

it('drops an item read alone once it is no longer theirs, and what was cached of it', async () => {
  const { fetch, client, wrapper } = setup(waiting('w9'))
  const { result } = renderHook(() => useWaitingItem('github', 'w9', []), { wrapper })
  await waitFor(() => expect(result.current?.id).toBe('w9'))

  // Made private since: read again, it is not found.
  fetch.mockImplementation(async () => Response.json({ detail: 'Not found' }, { status: 404 }))
  await act(() => client.refetchQueries({ queryKey: sourceKeys.unroutedItem('w9', 'ada') }))

  await waitFor(() => expect(result.current).toBeUndefined())
  expect(client.getQueryData(sourceKeys.unroutedItem('w9', 'ada'))).toBeNull()
})

it('never starts a rule from what was cached of an item a later read failed on', async () => {
  const { fetch, client, wrapper } = setup(waiting('w9'))
  const { result } = renderHook(() => useWaitingItem('github', 'w9', []), { wrapper })
  await waitFor(() => expect(result.current?.id).toBe('w9'))

  fetch.mockImplementation(async () => Response.json({ detail: 'Down' }, { status: 503 }))
  await act(() => client.refetchQueries({ queryKey: sourceKeys.unroutedItem('w9', 'ada') }))

  await waitFor(() => expect(result.current).toBeUndefined())
  expect(client.getQueryData(sourceKeys.unroutedItem('w9', 'ada'))).toEqual(waiting('w9'))
})

it('keeps an item read alone per person', async () => {
  const { client, wrapper } = setup(waiting('w9'))
  client.setQueryData(sourceKeys.unroutedItem('w9', 'marta'), waiting('w9'))

  const { result } = renderHook(() => useWaitingItem('github', 'w9', []), { wrapper })

  expect(result.current).toBeUndefined()
  await waitFor(() => expect(result.current?.id).toBe('w9'))
})
