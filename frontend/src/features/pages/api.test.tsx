import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { databaseKeys } from '@/features/databases/api'
import { useTrashPage, useUpdatePage } from './api'

afterEach(() => vi.unstubAllGlobals())

const spec = { filter: null, sorts: [], group_by: null, search: '' }
const child = { id: 'child', parent_id: 'parent-row', title: 'Renamed' }

function setup() {
  const client = new QueryClient()
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  const rowKeys = [
    databaseKeys.query('db', spec, undefined, 100),
    databaseKeys.row('parent-row'),
    [...databaseKeys.calculations('db'), spec, { subpages: 'count_values' }],
  ]
  const databaseKey = databaseKeys.detail('db')
  for (const key of [...rowKeys, databaseKey]) client.setQueryData(key, {})

  return { client, wrapper, rowKeys, databaseKey }
}

describe('database caches after page changes', () => {
  it('marks cached row queries stale after renaming a sub-page', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json(child)))
    const { client, wrapper, rowKeys, databaseKey } = setup()
    const { result } = renderHook(() => useUpdatePage(), { wrapper })

    await act(() => result.current.mutateAsync({ pageId: child.id, title: child.title }))

    for (const key of rowKeys) expect(client.getQueryState(key)?.isInvalidated).toBe(true)
    expect(client.getQueryState(databaseKey)?.isInvalidated).toBe(false)
  })

  it('marks cached row queries stale after trashing a sub-page outside the database', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 204 })))
    const { client, wrapper, rowKeys } = setup()
    const { result } = renderHook(() => useTrashPage(), { wrapper })

    await act(() => result.current.mutateAsync(child.id))

    for (const key of rowKeys) expect(client.getQueryState(key)?.isInvalidated).toBe(true)
  })
})
