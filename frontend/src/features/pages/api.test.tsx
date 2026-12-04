import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import { deferred } from '@/test-utils'
import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { databaseKeys } from '@/features/databases/api'
import { fileLibraryKeys } from '@/features/files/library/api'
import { ApiError } from '@/api/client'
import {
  pageKeys,
  pageQueryOptions,
  useMovePage,
  usePage,
  useTrashPage,
  useUpdatePage,
  siteOfflineOf,
  wideningOf,
} from './api'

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

it('takes a trashed page out of the tree at once and puts it back when the trash fails', async () => {
  const response = deferred<Response>()
  vi.stubGlobal('fetch', () => response.promise)
  const { client, wrapper } = setup()
  const root = pageKeys.children('project', null)
  const nodes = [
    { node: 'page', id: 'kept', title: 'Kept' },
    { node: 'page', id: 'trashed', title: 'Trashed' },
  ]
  client.setQueryData(root, nodes)
  const { result } = renderHook(() => useTrashPage(), { wrapper })

  let trash: Promise<unknown> | undefined
  act(() => {
    trash = result.current.mutateAsync('trashed').catch(() => undefined)
  })
  await waitFor(() => expect(client.getQueryData(root)).toEqual([nodes[0]]))

  response.resolve(Response.json({ detail: 'Nope', code: 'page.locked' }, { status: 409 }))
  await act(() => trash!)
  expect(client.getQueryData(root)).toEqual(nodes)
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

it('opens a renamed page with the confirmed title after a stale navigation prefetch', async () => {
  const original = { ...child, title: 'Original' }
  const { client, wrapper } = setup()
  let server = original
  const writeStarted = deferred()
  const releaseWrite = deferred()
  const readStarted = deferred()
  const releaseRead = deferred()
  let readCount = 0
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      if (request.method === 'PATCH') {
        writeStarted.resolve()
        await releaseWrite.promise
        server = child
        return Response.json(server)
      }
      if (++readCount === 1) {
        readStarted.resolve()
        await releaseRead.promise
        return Response.json(original)
      }
      return Response.json(server)
    }),
  )

  const { result } = renderHook(() => useUpdatePage(), { wrapper })
  let save!: Promise<unknown>
  act(() => {
    save = result.current.mutateAsync({ pageId: child.id, title: child.title })
  })
  await writeStarted.promise
  const prefetch = client.prefetchQuery(pageQueryOptions(child.id))
  await readStarted.promise
  await act(async () => {
    releaseWrite.resolve()
    await save
    releaseRead.resolve()
    await prefetch
  })

  const opened = renderHook(() => usePage(child.id), { wrapper })
  expect(opened.result.current.data?.title).toBe(child.title)
  expect(client.getQueryData(pageKeys.page(child.id))).toEqual(child)
})

it('refreshes the files of both projects after a page moves between them', async () => {
  const change = {
    from_project_id: 'general',
    to_project_id: 'lab',
    items: 1,
    gained_total: 0,
    gained_access: [],
    widening: false,
    files_staying: [],
  }
  vi.stubGlobal(
    'fetch',
    vi
      .fn()
      .mockResolvedValue(
        Response.json({ id: 'page', project_id: 'lab', applied: true, move_change: change }),
      ),
  )
  const { client, wrapper } = setup()
  const lists = ['general', 'lab', 'other'].map((id) => fileLibraryKeys.project(id))
  for (const key of lists) client.setQueryData(key, {})
  const { result } = renderHook(() => useMovePage(), { wrapper })

  await act(() =>
    result.current.mutateAsync({
      pageId: 'page',
      target: { projectId: 'lab', parentId: null, beforeId: null },
    }),
  )

  expect(lists.map((key) => client.getQueryState(key)?.isInvalidated)).toEqual([true, true, false])
})

it('reads the site of a project again after a page moves out of it', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue(Response.json({ id: 'page', project_id: 'lab', applied: true })),
  )
  const { client, wrapper } = setup()
  const sites = ['general', 'lab'].map((id) => ['project-site', id])
  for (const key of sites) client.setQueryData(key, { published_at: '2026-11-30T10:00:00Z' })
  const { result } = renderHook(() => useMovePage(), { wrapper })

  await act(() =>
    result.current.mutateAsync({
      pageId: 'page',
      target: { projectId: 'lab', parentId: null, beforeId: null },
    }),
  )

  expect(sites.map((key) => client.getQueryState(key)?.isInvalidated)).toEqual([true, true])
})

it('shows the fresh preview again when the move is refused for a site going offline', () => {
  const change = { site_offline: 'handbook' }
  const refusal = (code: string) => new ApiError(409, { code, params: { move_change: change } })
  expect(wideningOf(refusal('page.site_offline_confirmation_required'))).toEqual(change)
  expect(wideningOf(refusal('page.widening_confirmation_required'))).toEqual(change)
  expect(wideningOf(refusal('page.other_conflict'))).toBeNull()
})

it('reads the site a refused move would have taken offline, and only from that refusal', () => {
  const refusal = (code: string) =>
    new ApiError(409, { code, params: { move_change: null, site_offline: 'handbook' } })
  expect(siteOfflineOf(refusal('page.site_offline_confirmation_required'))).toBe('handbook')
  expect(siteOfflineOf(refusal('page.widening_confirmation_required'))).toBeNull()
  expect(siteOfflineOf(new Error('offline'))).toBeNull()
})
