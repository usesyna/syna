import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { deferred } from '@/test-utils'
import { act, render, renderHook, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import { useActiveHistoryWorkspace } from '@/lib/historyOwner'
import { databaseKeys, flattenRows, useRows } from './api'
import type { Database, Property, Row, View } from './model/types'
import { clearOffer, offerTime, offerUndo, settleOffer, takeOffer } from './undoOffer'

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

  it('is gone when its toast closes', () => {
    const used = vi.fn()
    offerUndo('db', used, vi.fn())
    settleOffer(used)
    expect(takeOffer('db')).toBe(false)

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
    page_id: null,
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

it('finishes loading the new embedded view when a row delete overlaps its first read', async () => {
  const deleted = row('deleted', 'Deleted row')
  const kept = row('kept', 'Kept row')
  const resultPage = (rows: Row[]) => answer({ rows, total: rows.length, next_cursor: null })
  const deleteStarted = deferred()
  const commitDelete = deferred()
  const newViewStarted = deferred()
  const releaseStaleRead = deferred()
  let calls = 0
  fetchMock.mockImplementation(async (request) => {
    if (request.method === 'DELETE') {
      deleteStarted.resolve()
      await commitDelete.promise
      return new Response(null, {
        status: 204,
        headers: { 'X-Trashed-At': '2026-11-21T12:00:00Z' },
      })
    }
    if (++calls === 2) {
      newViewStarted.resolve()
      await releaseStaleRead.promise
      return resultPage([deleted, kept])
    }
    return resultPage(calls === 1 ? [deleted, kept] : [kept])
  })

  const current = database([])
  const client = new QueryClient()
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>
      <Toaster>{children}</Toaster>
    </QueryClientProvider>
  )
  const { result, rerender } = renderHook(
    ({ view }) => {
      const rows = useRows(current.id, {
        view_id: view,
        filter: null,
        sorts: [],
        group_by: null,
        search: '',
      })
      return { rows, actions: useDatabaseActions(current) }
    },
    { wrapper, initialProps: { view: 'table' } },
  )
  await waitFor(() => expect(flattenRows(result.current.rows.data)).toEqual([deleted, kept]))

  let trash!: Promise<boolean>
  act(() => {
    trash = result.current.actions.trashRows([deleted])
  })
  await deleteStarted.promise
  rerender({ view: 'board' })
  await newViewStarted.promise
  await act(async () => {
    commitDelete.resolve()
    expect(await trash).toBe(true)
  })
  await waitFor(() => {
    expect(result.current.rows.isPlaceholderData).toBe(false)
    expect(flattenRows(result.current.rows.data)).toEqual([kept])
  })

  await act(async () => {
    releaseStaleRead.resolve()
  })
  expect(flattenRows(result.current.rows.data)).toEqual([kept])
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

it('restores appended rows one by one after a refused receipt and drops the refused row', async () => {
  const { result } = setup()
  const rows = [row('stale', 'One'), row('fresh', 'Two')]
  const timestamp = '2026-11-21T10:30:00.123456+00:00'
  const individual: [string, string | null][] = []
  const refused = () => answer({ code: 'database_row.history_changed', detail: 'Changed' }, 409)
  fetchMock.mockImplementation(async (request) => {
    const url = new URL(request.url)
    if (request.method === 'DELETE') {
      const id = url.pathname.split('/').at(-1)!
      return new Response(null, {
        status: 204,
        headers: { 'X-Trashed-At': timestamp, 'X-Undo-Token': `token-${id}` },
      })
    }
    if (url.pathname.endsWith('/bulk-restore')) return refused()
    const id = url.pathname.split('/').at(-2)!
    individual.push([id, url.searchParams.get('undo_token')])
    if (id === 'stale') return refused()
    return answer({ ...rows[1], trashed_at: null })
  })

  const { trashed } = await result.current.undoAppendedRows(rows)
  const { restored, retry } = await result.current.restoreAppendedRows(trashed)
  expect(individual).toEqual([
    ['stale', 'token-stale'],
    ['fresh', 'token-fresh'],
  ])
  expect(restored).toEqual([{ ...rows[1], trashed_at: null }])
  expect(retry).toEqual([])
})

it('keeps appended rows and their receipts for a redo while their database is in the trash', async () => {
  const { result } = setup()
  const rows = [row('first', 'One'), row('second', 'Two')]
  const timestamp = '2026-11-21T10:30:00.123456+00:00'
  const requests: string[] = []
  fetchMock.mockImplementation(async (request) => {
    const url = new URL(request.url)
    if (request.method === 'DELETE') {
      const id = url.pathname.split('/').at(-1)!
      return new Response(null, {
        status: 204,
        headers: { 'X-Trashed-At': timestamp, 'X-Undo-Token': `token-${id}` },
      })
    }
    requests.push(url.pathname)
    // Not a refused receipt: the database has to come out of the trash first.
    return answer({ code: 'database.conflict', detail: 'The database is in the trash' }, 409)
  })

  const { trashed } = await result.current.undoAppendedRows(rows)
  const bulk = await result.current.restoreAppendedRows(trashed)
  expect(bulk.restored).toEqual([])
  expect(bulk.retry).toEqual(trashed)
  expect(bulk.retry.map((row) => row.restoreToken)).toEqual(['token-first', 'token-second'])
  expect(requests.every((path) => path.endsWith('/bulk-restore'))).toBe(true)

  const single = await result.current.restoreAppendedRows(trashed.slice(0, 1))
  expect(single.restored).toEqual([])
  expect(single.retry).toEqual(trashed.slice(0, 1))
  expect(single.retry[0]?.restoreToken).toBe('token-first')
})

describe('Cmd/Ctrl+Z after an action with an Undo toast', () => {
  it('restores the trashed rows through the same call as the toast button', async () => {
    const calls: string[] = []
    fetchMock.mockImplementation(async (request) => {
      calls.push(`${request.method} ${new URL(request.url).pathname}`)
      return answer({ trashed_at: { a: '2026-11-21T12:00:00Z', b: '2026-11-21T12:00:01Z' } })
    })
    const { result } = setup()
    await act(async () => {
      await result.current.trashRows([row('a', 'One'), row('b', 'Two')])
    })
    expect(calls).toEqual(['POST /api/v1/databases/db/rows/bulk-trash'])
    expect(result.current.historyAction('undo')).not.toBeNull()

    await act(async () => {
      await result.current.replayHistory('undo')
    })
    await vi.waitFor(() => expect(calls).toContain('POST /api/v1/databases/db/rows/bulk-restore'))
  })

  it('restores a deleted property', async () => {
    const calls: string[] = []
    fetchMock.mockImplementation(async (request) => {
      calls.push(`${request.method} ${new URL(request.url).pathname}`)
      if (request.method === 'DELETE')
        return Response.json(property('p1', 'Notes'), { headers: { 'X-Undo-Token': 'restore' } })
      expect(new URL(request.url).searchParams.get('undo_token')).toBe('restore')
      return answer(property('p1', 'Notes'))
    })
    const { result } = setup()
    await act(async () => {
      await result.current.deleteProperty(property('p1', 'Notes'))
    })
    await act(async () => {
      await result.current.replayHistory('undo')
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
        if (action === 'restore') await result.current.restoreProperty(prop, 'restore')
        else await result.current.addProperty({ name: prop.name, type: prop.type })
      })
      expect(client.getQueryState(key)?.isInvalidated).toBe(true)
    },
  )

  it('dismisses the toast when the keyboard uses its Undo action', async () => {
    fetchMock.mockImplementation(async (request) =>
      request.method === 'DELETE'
        ? new Response(null, { status: 204, headers: { 'X-Trashed-At': '2026-11-21T12:00:00Z' } })
        : answer({}),
    )
    function Probe() {
      const actions = useDatabaseActions(database([]))
      return (
        <>
          <button onClick={() => void actions.trashRows([row('a', 'One')])}>trash</button>
          <button onClick={() => void actions.replayHistory('undo')}>shortcut</button>
        </>
      )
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
      screen.getByText('shortcut').click()
    })
    expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull()
  })
})

it('records a property edit once and shares undo and redo with another view', async () => {
  const prop = property('p1', 'Notes')
  const db = database([prop])
  const first = setup(db)
  const second = setup(db, first.client)
  let current = {
    ...row('a', 'One'),
    database_id: db.id,
    values: { p1: 'before' },
    version: 1,
    updated_at: '2026-11-21T12:00:01Z',
    level_rank: 10,
    position: 1,
    history_revision: '1',
    trashed_at: null,
  }
  const writes: Record<string, unknown>[] = []
  fetchMock.mockImplementation(async (request) => {
    if (request.method === 'GET') return answer(current)
    const { cells } = await request.json()
    const cell = cells[0]!
    writes.push(cell)
    const previous = {
      version: current.version,
      updated_at: current.updated_at,
      level_rank: 10,
      position: 1,
    }
    const previous_values = current.values
    const previous_history_revision = current.history_revision
    current = {
      ...current,
      version: current.version + 1,
      history_revision: String(current.version + 1),
      values: { p1: cell.value },
    }
    return answer({
      updated: [{ row: current, previous, previous_history_revision, previous_values }],
      skipped: [],
      created: [],
    })
  })

  await act(async () => {
    await first.result.current.editCell(current, prop, 'after')
  })
  await act(async () => {
    await second.result.current.replayHistory('undo')
  })
  expect(current.values.p1).toBe('before')
  expect(writes[1]).toMatchObject({ expected_history_revision: '2', expected_value: 'after' })
  await act(async () => {
    await second.result.current.replayHistory('redo')
  })
  expect(current.values.p1).toBe('after')
  expect(writes[2]).toMatchObject({ expected_history_revision: '3', expected_value: 'before' })

  // Another person edits a different part of the row.
  current = { ...current, version: current.version + 1, history_revision: 'other edit' }
  await act(async () => {
    await first.result.current.replayHistory('undo')
  })
  expect(writes).toHaveLength(3)
  expect(current.values.p1).toBe('after')
})

const revision = (row: Row) => ({
  version: row.version,
  updated_at: row.updated_at,
  level_rank: row.level_rank,
  position: row.position,
})

function editableRow(values: Row['values']): Row & { history_revision: string } {
  return {
    ...row('a', 'One'),
    database_id: 'db',
    values,
    version: 1,
    updated_at: '2026-11-21T12:00:01Z',
    level_rank: 10,
    position: 1,
    history_revision: '1',
    trashed_at: null,
  }
}

it.each(['account', 'workspace'] as const)(
  'discards data from an Undo started before the %s changed',
  async (scope) => {
    const prop = property('p1', 'Notes')
    const db = { ...database([prop]), workspace_id: 'one' }
    const client = new QueryClient()
    client.setQueryData(['me'], { user: { id: 'alice' } })
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>
        <Toaster>{children}</Toaster>
      </QueryClientProvider>
    )
    const { result, rerender } = renderHook(
      ({ workspace }) => {
        useActiveHistoryWorkspace(workspace)
        return useDatabaseActions(db)
      },
      { initialProps: { workspace: 'one' }, wrapper },
    )
    const initial = editableRow({ p1: 'before' })
    const edited = { ...initial, version: 2, history_revision: '2', values: { p1: 'after' } }
    let respond!: (value: Response) => void
    const response = new Promise<Response>((resolve) => {
      respond = resolve
    })
    fetchMock
      .mockResolvedValueOnce(
        answer({
          updated: [
            {
              row: edited,
              previous: revision(initial),
              previous_history_revision: initial.history_revision,
              previous_values: initial.values,
            },
          ],
          skipped: [],
          created: [],
        }),
      )
      .mockResolvedValueOnce(answer(edited))
      .mockReturnValueOnce(response)
    await act(async () => {
      await result.current.editCell(initial, prop, 'after')
    })
    let undo!: Promise<void>
    act(() => {
      undo = result.current.replayHistory('undo')
    })
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3))
    const cached = { ...edited, values: { p1: 'visible to the new owner' } }
    const key = databaseKeys.row(edited.id)
    await act(async () => {
      if (scope === 'account') client.setQueryData(['me'], { user: { id: 'bob' } })
      else rerender({ workspace: 'two' })
      client.setQueryData(key, cached)
    })

    await act(async () => {
      respond(
        answer({
          updated: [
            {
              row: {
                ...edited,
                version: 3,
                history_revision: '3',
                values: { p1: 'before', relation: [{ title: 'Alice only' }] },
              },
              previous: revision(edited),
              previous_history_revision: edited.history_revision,
              previous_values: edited.values,
            },
          ],
          skipped: [],
          created: [],
        }),
      )
      await undo
    })
    expect(client.getQueryData(key)).toEqual(cached)
    expect(client.getQueryState(key)?.isInvalidated).toBe(false)
  },
)

it('replays a board card placement with the cell value in both directions', async () => {
  const prop = property('p1', 'Column')
  const { result } = setup(database([prop]))
  const original = editableRow({ p1: 'first column' })
  let current = original
  const placements: unknown[] = []
  fetchMock.mockImplementation(async (request) => {
    if (request.method === 'GET') return answer(current)
    const { placement, cells } = await request.json()
    placements.push(placement)
    const previous = revision(current)
    const previous_values = current.values
    const previous_history_revision = current.history_revision
    const previous_placement =
      current.position === 1 ? { before_id: 'next' } : { after_id: 'other' }
    current = {
      ...current,
      version: current.version + 1,
      values: { p1: cells[0].value },
      position: placement.before_id ? 1.5 : 7,
      history_revision: String(current.version + 1),
    }
    return answer({
      updated: [
        { row: current, previous, previous_values, previous_history_revision, previous_placement },
      ],
      skipped: [],
      created: [],
    })
  })

  await act(async () => {
    await result.current.editCell(original, prop, 'second column', {
      after_id: 'other',
      before_id: null,
    })
  })
  await act(async () => {
    await result.current.replayHistory('undo')
  })
  expect(current).toMatchObject({ position: 1.5, values: { p1: 'first column' } })
  await act(async () => {
    await result.current.replayHistory('redo')
  })
  expect(current).toMatchObject({ position: 7, values: { p1: 'second column' } })
  expect(placements).toEqual([
    { row_id: 'a', after_id: 'other', before_id: null },
    { row_id: 'a', before_id: 'next', position_hint: 1 },
    { row_id: 'a', after_id: 'other', position_hint: 7 },
  ])
})

it('serializes quick date edits with the revision returned by the previous write', async () => {
  const prop = { ...property('due', 'Due'), type: 'date' as const }
  const initial = editableRow({ due: { start: '2026-11-22', end: null } })
  const withEnd = { start: '2026-11-22', end: '2026-11-23' }
  const withTime = { start: '2026-11-22T09:00:00Z', end: '2026-11-23T09:00:00Z' }
  let current = initial
  const writes: unknown[] = []
  let resolveFirst!: () => void
  const waiting = new Promise<void>((resolve) => {
    resolveFirst = resolve
  })
  fetchMock.mockImplementation(async (request) => {
    const { cells } = await request.json()
    const cell = cells[0]
    writes.push(cell)
    if (writes.length === 1) await waiting
    if (cell.expected_version !== current.version)
      return answer({ updated: [], skipped: [0], created: [] })
    const previous = revision(current)
    const previous_values = current.values
    current = { ...current, version: current.version + 1, values: { due: cell.value } }
    return answer({
      updated: [{ row: current, previous, previous_values }],
      skipped: [],
      created: [],
    })
  })

  const { result } = setup(database([prop]))
  await act(async () => {
    const first = result.current.editCell(initial, prop, withEnd)
    const second = result.current.editCell(initial, prop, withTime)
    await vi.waitFor(() => expect(writes).toHaveLength(1))
    resolveFirst()
    await Promise.all([first, second])
  })
  expect(writes[1]).toMatchObject({ expected_version: 2, expected_value: withEnd })
  expect(current.values.due).toEqual(withTime)
})

it.each(['property', 'view', 'row'] as const)(
  'records Redo after restoring a deleted %s',
  async (kind) => {
    const timestamp = '2026-11-21T12:00:00Z'
    const prop = property('p1', 'Notes')
    const view = { id: 'view', name: 'Table', position: 0, updated_at: timestamp } as View
    const { result } = setup()
    const calls: Request[] = []
    fetchMock.mockImplementation(async (request) => {
      calls.push(request)
      if (kind === 'property') {
        return Response.json(prop, {
          headers: { 'X-Undo-Token': request.method === 'DELETE' ? 'undo' : 'redo' },
        })
      }
      if (request.method === 'DELETE')
        return new Response(null, {
          status: 204,
          headers: { 'X-Trashed-At': timestamp, 'X-Undo-Token': 'undo' },
        })
      return new Response(JSON.stringify(kind === 'view' ? view : editableRow({})), {
        headers: { 'Content-Type': 'application/json', 'X-Undo-Token': 'redo' },
      })
    })

    await act(async () => {
      if (kind === 'property') await result.current.deleteProperty(prop)
      if (kind === 'view') await result.current.deleteView(view)
      if (kind === 'row') await result.current.trashRows([editableRow({})])
      await result.current.replayHistory('undo')
    })
    await vi.waitFor(() => expect(result.current.historyAction('redo')).not.toBeNull())
    await act(async () => {
      await result.current.replayHistory('redo')
    })
    expect(calls.map((request) => request.method)).toEqual(['DELETE', 'POST', 'DELETE'])
    const guard = new URL(calls[2]!.url).searchParams
    expect(guard.get('undo_token')).toBe('redo')
  },
)
