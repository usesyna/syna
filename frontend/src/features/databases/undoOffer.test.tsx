import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, renderHook, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import { databaseKeys } from './api'
import type { Database, Property, Row, View } from './model/types'
import { clearOffer, OFFER_MS, offerTime, offerUndo, settleOffer, takeOffer } from './undoOffer'

// The API client keeps the fetch it was made with: replace it before anything is imported.
const fetchMock = vi.hoisted(() => {
  const mock = vi.fn<(input: Request) => Promise<Response>>()
  globalThis.fetch = mock as unknown as typeof fetch
  return mock
})
import { useDatabaseActions } from './useDatabaseActions'

beforeAll(async () => {
  await i18n.changeLanguage('en')
})

afterEach(() => {
  clearOffer()
  vi.useRealTimers()
  fetchMock.mockReset()
})

describe('the offer of the last undo', () => {
  it('takes the action back once and dismisses its toast', () => {
    const restore = vi.fn()
    const dismiss = vi.fn()
    offerUndo('db', restore, dismiss)
    expect(takeOffer('db')).toBe(true)
    expect(restore).toHaveBeenCalledTimes(1)
    expect(dismiss).toHaveBeenCalledTimes(1)
    expect(takeOffer('db')).toBe(false)
  })

  it('belongs to one database and to the latest action', () => {
    const first = vi.fn()
    const second = vi.fn()
    offerUndo('db', first, vi.fn())
    offerUndo('db', second, vi.fn())
    expect(takeOffer('other')).toBe(false)
    expect(offerTime('other')).toBeNull()
    takeOffer('db')
    expect(first).not.toHaveBeenCalled()
    expect(second).toHaveBeenCalledTimes(1)
  })

  it('is gone once the toast button was used or the toast is over', () => {
    vi.useFakeTimers()
    const used = vi.fn()
    offerUndo('db', used, vi.fn())
    settleOffer(used)
    expect(takeOffer('db')).toBe(false)

    offerUndo('db', vi.fn(), vi.fn())
    vi.advanceTimersByTime(OFFER_MS + 1)
    expect(offerTime('db')).toBeNull()
  })
})

const property = (id: string, name: string) =>
  ({ id, name, type: 'text', position: 1, config: {} }) as unknown as Property
const row = (id: string, title: string) => ({ id, title, values: {} }) as unknown as Row
const database = (properties: Property[]) =>
  ({ id: 'db', properties, views: [] }) as unknown as Database

function answer(body: unknown, status = 200) {
  return status === 204
    ? new Response(null, { status })
    : new Response(JSON.stringify(body), {
        status,
        headers: { 'content-type': 'application/json' },
      })
}

function setup(
  current = database([property('p1', 'Notes')]),
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } }),
) {
  client.setQueryData(databaseKeys.detail(current.id), current)
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>
      <Toaster>{children}</Toaster>
    </QueryClientProvider>
  )
  return { ...renderHook(() => useDatabaseActions(current), { wrapper }), client }
}

it('invalidates cached rows and calculations only after a filter save commits', async () => {
  vi.useFakeTimers()
  const repaired = { property: 'title', operator: 'contains', value: 'Plan' }
  const view = {
    id: 'view',
    database_id: 'db',
    layout: 'table',
    name: 'Table',
    position: 0,
    config: { filter: { ...repaired, needs_repair: true } },
    filter_revision: 1,
    has_missing_properties: false,
    created_at: '2026-11-21T12:00:00Z',
    updated_at: '2026-11-21T12:01:00Z',
  } satisfies View
  const { result, client } = setup({ ...database([]), views: [view] })
  const spec = { view_id: view.id, filter: repaired }
  const rowsKey = databaseKeys.query('db', spec, undefined, 100)
  const calculationsKey = [...databaseKeys.calculations('db'), spec, { title: 'count_all' }]
  let finishSave!: (response: Response) => void
  fetchMock.mockReturnValueOnce(new Promise((resolve) => (finishSave = resolve)))
  const save = result.current.updateView(view.id, {
    config: { filter: repaired },
    filter_revision: view.filter_revision,
  })
  client.setQueryData(rowsKey, { total: 0, rows: [] })
  client.setQueryData(calculationsKey, { total: 0, results: [] })
  await vi.advanceTimersByTimeAsync(1000)
  expect(client.getQueryState(rowsKey)?.isInvalidated).toBe(false)
  expect(client.getQueryState(calculationsKey)?.isInvalidated).toBe(false)

  const updated = { ...view, config: { filter: repaired }, filter_revision: 2 }
  await act(async () => {
    finishSave(answer(updated))
    expect(await save).toEqual(updated)
  })
  const [request] = fetchMock.mock.calls[0]!
  expect(await request.json()).toEqual({ config: { filter: repaired }, filter_revision: 1 })
  expect(client.getQueryState(rowsKey)?.isInvalidated).toBe(true)
  await vi.advanceTimersByTimeAsync(1000)
  expect(client.getQueryState(calculationsKey)?.isInvalidated).toBe(true)
})

it('redos surviving appended rows after a bulk 404 and retains only retryable rows', async () => {
  const { result } = setup()
  const rows = [row('purged', 'One'), row('surviving', 'Two'), row('busy', 'Three')]
  const timestamp = '2026-11-21T10:30:00.123456+00:00'
  const individual: [string, string | null][] = []
  fetchMock.mockImplementation(async (request) => {
    const url = new URL(request.url)
    if (request.method === 'DELETE') {
      return new Response(null, { status: 204, headers: { 'X-Trashed-At': timestamp } })
    }
    if (url.pathname.endsWith('/bulk-restore')) {
      expect(await request.json()).toEqual({
        row_ids: rows.map(({ id }) => id),
        expected_trashed_at: Object.fromEntries(rows.map(({ id }) => [id, timestamp])),
      })
      return answer({}, 404)
    }
    const id = url.pathname.split('/').at(-2)!
    individual.push([id, url.searchParams.get('expected_trashed_at')])
    if (id === 'purged') return answer({}, 404)
    if (id === 'busy') return answer({}, 503)
    return answer({ ...rows[1], trashed_at: null })
  })

  const { trashed } = await result.current.undoAppendedRows(rows)
  expect(trashed).toEqual(rows.map((row) => ({ ...row, trashed_at: timestamp })))
  const { restored, retry } = await result.current.restoreAppendedRows(trashed)
  expect(restored).toEqual([{ ...rows[1], trashed_at: null }])
  expect(retry).toEqual([{ ...rows[2], trashed_at: timestamp }])
  expect(individual).toEqual(rows.map(({ id }) => [id, timestamp]))
})

describe('Cmd/Ctrl+Z after an action with an Undo toast', () => {
  it('restores the trashed rows through the same call as the toast button', async () => {
    const calls: string[] = []
    fetchMock.mockImplementation(async (request) => {
      calls.push(`${request.method} ${new URL(request.url).pathname}`)
      return answer({})
    })
    const { result } = setup()
    await act(async () => {
      await result.current.trashRows([row('a', 'One'), row('b', 'Two')])
    })
    expect(calls).toEqual(['POST /api/v1/databases/db/rows/bulk-trash'])
    expect(offerTime('db')).not.toBeNull()

    await act(async () => {
      takeOffer('db')
    })
    await vi.waitFor(() => expect(calls).toContain('POST /api/v1/databases/db/rows/bulk-restore'))
  })

  it('restores a deleted property', async () => {
    const calls: string[] = []
    fetchMock.mockImplementation(async (request) => {
      calls.push(`${request.method} ${new URL(request.url).pathname}`)
      if (request.method === 'DELETE') return answer(null, 204)
      return answer(property('p1', 'Notes'))
    })
    const { result } = setup()
    await act(async () => {
      await result.current.deleteProperty(property('p1', 'Notes'))
    })
    await act(async () => {
      takeOffer('db')
    })
    await vi.waitFor(() =>
      expect(calls).toContain('POST /api/v1/databases/db/properties/p1/restore'),
    )
  })

  it.each(['add', 'restore'] as const)(
    'refreshes cached row details on Sub-pages %s',
    async (action) => {
      const client = new QueryClient()
      const key = ['databases', 'row', 'parent']
      client.setQueryData(key, row('parent', 'Parent'))
      const prop = { ...property('children', 'Sub-pages'), type: 'sub_pages' as const }
      fetchMock.mockResolvedValue(answer(prop))
      const { result } = setup(undefined, client)
      await act(async () => {
        if (action === 'restore') await result.current.restoreProperty(prop)
        else await result.current.addProperty({ name: prop.name, type: prop.type })
      })
      expect(client.getQueryState(key)?.isInvalidated).toBe(true)
    },
  )

  it('dismisses the toast with its Undo button', async () => {
    fetchMock.mockImplementation(async () => answer({}))
    function Probe() {
      const actions = useDatabaseActions(database([]))
      return <button onClick={() => void actions.trashRows([row('a', 'One')])}>trash</button>
    }
    render(
      <QueryClientProvider client={new QueryClient()}>
        <Toaster>
          <Probe />
        </Toaster>
      </QueryClientProvider>,
    )
    await act(async () => {
      screen.getByText('trash').click()
    })
    expect(await screen.findByRole('button', { name: 'Undo' })).toBeInTheDocument()
    await act(async () => {
      takeOffer('db')
    })
    expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull()
  })
})
