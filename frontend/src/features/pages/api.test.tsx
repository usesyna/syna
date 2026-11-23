import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { databaseKeys } from '@/features/databases/api'
import { pageKeys, useTrashPage, useUpdatePage } from './api'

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

it('keeps a newer rename in the page and sidebar while the first rename resolves', async () => {
  let resolveFirst!: (response: Response) => void
  let resolveSecond!: (response: Response) => void
  const fetch = vi
    .fn()
    .mockReturnValueOnce(
      new Promise<Response>((resolve) => {
        resolveFirst = resolve
      }),
    )
    .mockReturnValueOnce(
      new Promise<Response>((resolve) => {
        resolveSecond = resolve
      }),
    )
  vi.stubGlobal('fetch', fetch)
  const { client, wrapper } = setup()
  const page = { id: 'page', node: 'page', project_id: 'project', title: 'Original', icon: null }
  const detailKey = pageKeys.page(page.id)
  const sidebarKey = pageKeys.children(page.project_id, null)
  client.setQueryData(detailKey, page)
  client.setQueryData(sidebarKey, [page])
  const { result } = renderHook(() => useUpdatePage(), { wrapper })
  const expectTitle = (title: string) => {
    expect(client.getQueryData(detailKey)).toMatchObject({ title })
    expect(client.getQueryData(sidebarKey)).toEqual([expect.objectContaining({ title })])
  }

  let first!: Promise<unknown>
  let second!: Promise<unknown>
  act(() => {
    first = result.current.mutateAsync({ pageId: page.id, title: 'First' })
  })
  await waitFor(() => expectTitle('First'))
  act(() => {
    second = result.current.mutateAsync({ pageId: page.id, title: 'Second' }).catch(() => undefined)
  })
  await waitFor(() => expectTitle('Second'))
  expect(fetch).toHaveBeenCalledOnce()

  await act(async () => {
    resolveFirst(Response.json({ ...page, title: 'First' }))
    await first
  })
  expect(fetch).toHaveBeenCalledTimes(2)
  expectTitle('Second')
  await act(async () => {
    resolveSecond(new Response(null, { status: 500 }))
    await second
  })
  expectTitle('First')
})
