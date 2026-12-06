import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import type { UnroutedItem } from './api'
import { useWaitingItem } from './api'

afterEach(() => vi.unstubAllGlobals())

const waiting = (id: string, connectionId = 'github') =>
  ({ id, connection_id: connectionId, title: id }) as UnroutedItem

function setup(answer: UnroutedItem) {
  const fetch = vi.fn<(request: Request) => Promise<Response>>(async () => Response.json(answer))
  vi.stubGlobal('fetch', fetch)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  return { fetch, wrapper }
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
