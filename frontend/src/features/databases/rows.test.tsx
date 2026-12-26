import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import { databaseKeys, useRows, useSubItems } from './api'
import type { QueryResult } from './model/types'

it('reuses a fresh row list across quick remounts and revalidates when it becomes stale', async () => {
  const data: QueryResult = {
    rows: [],
    users: [],
    total: 0,
    next_cursor: null,
    groups: null,
    chart: null,
    filter_revision: null,
  }
  const post = vi.spyOn(api, 'POST').mockResolvedValue({ data, response: new Response() })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const spec = { filter: null, sorts: [], group_by: null, search: '' }
  const key = databaseKeys.query('db', spec, undefined, 100)
  const mount = () =>
    renderHook(() => useRows('db', spec), {
      wrapper: function Wrapper({ children }: { children: ReactNode }) {
        return <QueryClientProvider client={client}>{children}</QueryClientProvider>
      },
    })

  try {
    const initial = mount()
    await waitFor(() => expect(initial.result.current.isSuccess).toBe(true))
    initial.unmount()

    for (let attempt = 0; attempt < 3; attempt++) {
      const view = mount()
      expect(view.result.current.isFetching).toBe(false)
      view.unmount()
    }
    expect(post).toHaveBeenCalledTimes(1)

    client.setQueryData(key, client.getQueryData(key), { updatedAt: Date.now() - 31_000 })
    const stale = mount()
    await waitFor(() => expect(stale.result.current.isFetching).toBe(false))
    expect(post).toHaveBeenCalledTimes(2)
    stale.unmount()

    await client.invalidateQueries({ queryKey: key })
    const invalidated = mount()
    await waitFor(() => expect(invalidated.result.current.isFetching).toBe(false))
    expect(post).toHaveBeenCalledTimes(3)
    invalidated.unmount()
  } finally {
    post.mockRestore()
  }
})

it('keeps the same sub-items while nothing changes', async () => {
  const data = {
    rows: [{ id: 'child' }],
    users: [],
    total: 1,
    next_cursor: null,
    groups: null,
    chart: null,
    filter_revision: null,
  } as unknown as QueryResult
  const post = vi.spyOn(api, 'POST').mockResolvedValue({ data, response: new Response() })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const spec = { filter: null, sorts: [], group_by: null, search: '' }
  const open = ['parent']
  try {
    const view = renderHook(() => useSubItems('db', spec, 'nest', open), {
      wrapper: function Wrapper({ children }: { children: ReactNode }) {
        return <QueryClientProvider client={client}>{children}</QueryClientProvider>
      },
    })
    await waitFor(() => expect(view.result.current.get('parent')).toHaveLength(1))
    // What reads them reports its rows in an effect: a new object each time would never settle.
    const before = view.result.current
    view.rerender()
    expect(view.result.current).toBe(before)
    view.unmount()
  } finally {
    post.mockRestore()
  }
})
