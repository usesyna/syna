import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { databaseKeys, knownRowVersion } from './api'
import { useLiveRows } from './live'

vi.mock('@/api/RealtimeProvider', () => ({ useRealtime: () => {} }))

function setup() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData([...databaseKeys.rows('db'), 'view'], { pages: [], pageParams: [] })
  const invalidate = vi.spyOn(client, 'invalidateQueries')
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  return { invalidate, wrapper }
}

describe('rows cached while nobody listened', () => {
  it('are read again once when the first listener opens', () => {
    const { invalidate, wrapper } = setup()
    const first = renderHook(() => useLiveRows('db'), { wrapper })
    expect(invalidate).toHaveBeenCalledTimes(1)
    // A second view of the same database opening while the first listens reads nothing.
    const second = renderHook(() => useLiveRows('db'), { wrapper })
    expect(invalidate).toHaveBeenCalledTimes(1)
    second.unmount()
    first.unmount()
  })

  it('are read again after a gap without listeners, never in a loop', () => {
    const { invalidate, wrapper } = setup()
    const view = renderHook(() => useLiveRows('db'), { wrapper })
    view.unmount()
    const again = renderHook(() => useLiveRows('db'), { wrapper })
    expect(invalidate).toHaveBeenCalledTimes(2)
    again.rerender()
    again.rerender()
    expect(invalidate).toHaveBeenCalledTimes(2)
    again.unmount()
  })
})

it('distinguishes an unseen row from a cached row at version zero', () => {
  const client = new QueryClient()
  expect(knownRowVersion(client, 'db', 'new')).toBe(-1)
  client.setQueryData([...databaseKeys.rows('db'), 'view'], {
    pages: [{ rows: [{ id: 'new', version: 0 }] }],
    pageParams: [null],
  })
  expect(knownRowVersion(client, 'db', 'new')).toBe(0)
})

it('distinguishes a new row event from an already cached version-zero row', () => {
  const client = new QueryClient()
  expect(knownRowVersion(client, 'db', 'new-row')).toBe(-1)
  client.setQueryData(databaseKeys.row('new-row'), { version: 0 })
  expect(knownRowVersion(client, 'db', 'new-row')).toBe(0)
})
