import { QueryClient } from '@tanstack/react-query'
import type { InfiniteData } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { databaseKeys, flattenRows, writeRow } from './api'

// The API client keeps the fetch it was made with: replace it before anything is imported.
const fetchMock = vi.hoisted(() => {
  const mock = vi.fn<(input: Request) => Promise<Response>>()
  globalThis.fetch = mock as unknown as typeof fetch
  return mock
})
import type { QueryResult, Row } from './model/types'

const row = (id: string, title: string): Row => ({
  id,
  database_id: 'db',
  project_id: 'project',
  number: null,
  title,
  icon: null,
  level_rank: 10,
  version: 1,
  position: 1,
  created_at: '2026-11-17T00:00:00Z',
  created_by_id: null,
  updated_at: '2026-11-17T00:00:00Z',
  updated_by_id: null,
  updated_by_agent: null,
  created_by_agent: null,
  trashed_at: null,
  public_form_submission: false,
  cover: null,
  automation_suggestions: {},
  colors: null,
  values: {},
})

function cached(client: QueryClient) {
  const key = databaseKeys.query(
    'db',
    { filter: null, sorts: [], group_by: null, search: '' },
    undefined,
    100,
  )
  client.setQueryData<InfiniteData<QueryResult>>(key, {
    pageParams: [null],
    pages: [
      {
        rows: [row('a', 'Kept'), row('b', 'Goes')],
        users: [],
        total: 2,
        next_cursor: null,
        groups: null,
        chart: null,
        filter_revision: null,
      },
    ],
  })
  return () => client.getQueryData<InfiniteData<QueryResult>>(key)
}

function answer(status: number, body: unknown) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

describe('writing a row', () => {
  it('takes a row that went out of reach out of the view, writing nothing else', async () => {
    const client = new QueryClient()
    const read = cached(client)
    fetchMock.mockReset()
    fetchMock.mockImplementation(async () =>
      answer(404, { detail: 'Row not found', code: 'database_row.not_found', params: {} }),
    )
    await expect(writeRow(client, 'db', 'b', { title: 'Renamed' })).rejects.toMatchObject({
      status: 404,
    })
    const data = read()!
    expect(flattenRows(data).map((item) => item.title)).toEqual(['Kept'])
    expect(data.pages[0]!.total).toBe(1)
    // One request: no retry and no read of the row it can no longer open.
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('shows the change at once and keeps the server answer', async () => {
    const client = new QueryClient()
    const read = cached(client)
    let release: (() => void) | undefined
    fetchMock.mockReset()
    fetchMock.mockImplementation(
      () =>
        new Promise<Response>((resolve) => {
          release = () =>
            resolve(answer(200, { ...row('a', 'Renamed'), version: 2, role: 'editor', users: [] }))
        }),
    )
    const pending = writeRow(client, 'db', 'a', { title: 'Renamed' })
    expect(flattenRows(read())[0]!.title).toBe('Renamed')
    await vi.waitFor(() => expect(release).toBeDefined())
    release!()
    await pending
    expect(flattenRows(read())[0]!.version).toBe(2)
  })

  it('drops the creator agent the server no longer names', async () => {
    const client = new QueryClient()
    const read = cached(client)
    const named = { agent: 'mcp' as const, client_name: 'Sales agent' }
    client.setQueryData<InfiniteData<QueryResult>>(
      databaseKeys.query(
        'db',
        { filter: null, sorts: [], group_by: null, search: '' },
        undefined,
        100,
      ),
      (data) => {
        data!.pages[0]!.rows[0]!.created_by_agent = named
        return data
      },
    )
    fetchMock.mockReset()
    fetchMock.mockImplementation(async () =>
      answer(200, { ...row('a', 'Renamed'), version: 2, role: 'editor', users: [] }),
    )
    await writeRow(client, 'db', 'a', { title: 'Renamed' })
    expect(flattenRows(read())[0]!.created_by_agent).toBeNull()
  })

  it('keeps the checked version through a history write conflict', async () => {
    const client = new QueryClient()
    const read = cached(client)
    fetchMock.mockReset()
    const patches: unknown[] = []
    fetchMock.mockImplementation(async (request) => {
      if (request.method === 'PATCH') {
        patches.push(await request.json())
        return answer(409, { detail: 'The row changed', code: 'database.conflict', params: {} })
      }
      return answer(200, { ...row('a', 'Concurrent edit'), version: 4, role: 'editor', users: [] })
    })
    await expect(
      writeRow(client, 'db', 'a', { title: 'Undo' }, undefined, 3),
    ).rejects.toMatchObject({
      status: 409,
    })
    const checked = { base_version: 3, title: 'Undo' }
    // The transport can retry a database conflict with the same request.
    expect(patches).toEqual([checked, checked])
    await vi.waitFor(() => expect(flattenRows(read())[0]!.title).toBe('Concurrent edit'))
  })
})
