import { QueryClient } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { databaseKeys, viewForCopiedBlock } from './api'

// The API client keeps the fetch it was made with: replace it before anything is imported.
const fetchMock = vi.hoisted(() => {
  const mock = vi.fn<(input: Request) => Promise<Response>>()
  globalThis.fetch = mock as unknown as typeof fetch
  return mock
})
import type { View } from './model/types'

const view = (id: string, page_id: string | null): View => ({
  id,
  name: 'Sprint',
  layout: 'board',
  database_id: 'db',
  position: 0,
  config: {},
  filter_revision: 0,
  has_missing_properties: false,
  page_id,
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
})

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

beforeEach(() => fetchMock.mockReset())

describe('viewForCopiedBlock', () => {
  it('gives the copy of a block its own copy of the view of the block', async () => {
    const client = new QueryClient()
    client.setQueryData(databaseKeys.blockView('own'), view('own', 'page'))
    fetchMock.mockResolvedValueOnce(json(view('copy', 'page'), 201))

    expect(await viewForCopiedBlock(client, 'db', 'own', 'page')).toBe('copy')
    const request = fetchMock.mock.calls[0]![0]
    expect(new URL(request.url).pathname).toBe('/api/v1/databases/db/views')
    expect(await request.json()).toEqual({
      name: 'Sprint',
      layout: 'board',
      page_id: 'page',
      source_view_id: 'own',
    })
    expect(client.getQueryData(databaseKeys.blockView('copy'))).toMatchObject({ page_id: 'page' })
  })

  it('keeps a view of the database', async () => {
    const client = new QueryClient()
    fetchMock.mockResolvedValueOnce(json(view('shared', null)))
    expect(await viewForCopiedBlock(client, 'db', 'shared', 'page')).toBe('shared')
    expect(await viewForCopiedBlock(client, 'db', '', 'page')).toBe('')
    // Known among the database's views: not even read.
    client.setQueryData(databaseKeys.detail('db'), { id: 'db', views: [view('listed', null)] })
    expect(await viewForCopiedBlock(client, 'db', 'listed', 'page')).toBe('listed')
    // Only reads: nothing was created.
    expect(fetchMock.mock.calls.map(([request]) => request.method)).toEqual(['GET'])
  })

  it('shares no view it cannot read with the copy', async () => {
    const client = new QueryClient()
    // Missing, or the own view of a block the person cannot read: the copy shows the first view.
    fetchMock.mockResolvedValueOnce(json({ detail: 'View not found' }, 404))
    expect(await viewForCopiedBlock(client, 'db', 'unknown', 'page')).toBe('')
    // The own view of a block, of another database than the block shows.
    client.setQueryData(databaseKeys.blockView('other'), {
      ...view('other', 'page'),
      database_id: 'x',
    })
    expect(await viewForCopiedBlock(client, 'db', 'other', 'page')).toBe('')
    expect(fetchMock.mock.calls.map(([request]) => request.method)).toEqual(['GET'])
  })

  it('keeps the view of a block moved within its page, and copies one from another page', async () => {
    const client = new QueryClient()
    client.setQueryData(databaseKeys.blockView('own'), view('own', 'page'))
    expect(await viewForCopiedBlock(client, 'db', 'own', 'page', { moved: true })).toBe('own')
    fetchMock.mockResolvedValueOnce(json({ detail: 'View not found' }, 404))
    expect(await viewForCopiedBlock(client, 'db', 'unread', 'page', { moved: true })).toBe('unread')
    client.setQueryData(databaseKeys.blockView('elsewhere'), view('elsewhere', 'other-page'))
    fetchMock.mockResolvedValueOnce(json(view('copy', 'page'), 201))
    expect(await viewForCopiedBlock(client, 'db', 'elsewhere', 'page', { moved: true })).toBe(
      'copy',
    )
    expect(await fetchMock.mock.calls[1]![0].json()).toMatchObject({
      page_id: 'page',
      source_view_id: 'elsewhere',
    })
  })

  it('fails rather than sharing the view when reading it fails otherwise', async () => {
    const client = new QueryClient()
    fetchMock.mockResolvedValueOnce(json({ detail: 'Unavailable' }, 503))
    await expect(viewForCopiedBlock(client, 'db', 'own', 'page')).rejects.toThrow()
  })
})
