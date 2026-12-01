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

  it('keeps a view of the database, or a view there is no longer', async () => {
    const client = new QueryClient()
    fetchMock.mockResolvedValueOnce(json(view('shared', null)))
    expect(await viewForCopiedBlock(client, 'db', 'shared', 'page')).toBe('shared')
    fetchMock.mockResolvedValueOnce(json({ detail: 'View not found' }, 404))
    expect(await viewForCopiedBlock(client, 'db', 'gone', 'page')).toBe('gone')
    expect(await viewForCopiedBlock(client, 'db', '', 'page')).toBe('')
    // Only reads: nothing was created.
    expect(fetchMock.mock.calls.map(([request]) => request.method)).toEqual(['GET', 'GET'])
  })

  it('fails rather than sharing the view when reading it fails otherwise', async () => {
    const client = new QueryClient()
    fetchMock.mockResolvedValueOnce(json({ detail: 'Unavailable' }, 503))
    await expect(viewForCopiedBlock(client, 'db', 'own', 'page')).rejects.toThrow()
  })
})
