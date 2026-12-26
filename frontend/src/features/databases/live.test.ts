import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { QueryClient } from '@tanstack/react-query'
import { meQuery } from '@/api/hooks'
import type { Me } from '@/api/hooks'
import { peopleKeys } from '@/features/people/api'
import { databaseKeys, fetchRow } from './api'
import {
  createRefresher,
  INDEXING_MS,
  isIndexing,
  markIndexing,
  refreshBatch,
  refreshPeople,
  showInPlace,
} from './live'
import type { Batch } from './live'
import type { RowDetail } from './model/types'

vi.mock('./api', async (original) => ({ ...(await original<object>()), fetchRow: vi.fn() }))

beforeEach(() => vi.useFakeTimers())
afterEach(() => vi.useRealTimers())

function setup(busy = () => false) {
  const batches: Batch[] = []
  const refresher = createRefresher({
    delay: 600,
    maxWait: 3000,
    busy: () => busy(),
    refresh: (batch) => batches.push(batch),
  })
  return { batches, refresher }
}

describe('the live refetch of rows', () => {
  it('reads once for a burst of events, after a quiet moment', () => {
    const { batches, refresher } = setup()
    refresher.row('a')
    vi.advanceTimersByTime(300)
    refresher.row('b')
    refresher.row('a')
    vi.advanceTimersByTime(599)
    expect(batches).toHaveLength(0)
    vi.advanceTimersByTime(1)
    expect(batches).toHaveLength(1)
    expect([...batches[0]!.rows].sort()).toEqual(['a', 'b'])
    expect(batches[0]!.all).toBe(false)
  })

  it('does not wait for ever while events keep coming', () => {
    const { batches, refresher } = setup()
    for (let elapsed = 0; elapsed < 6000; elapsed += 300) {
      refresher.row(String(elapsed))
      vi.advanceTimersByTime(300)
    }
    expect(batches.length).toBeGreaterThanOrEqual(1)
  })

  it('asks for the whole view after an import or a gap', () => {
    const { batches, refresher } = setup()
    refresher.all()
    vi.advanceTimersByTime(600)
    expect(batches[0]!.all).toBe(true)
  })

  it('shows each change once while someone is typing, and still reads after', () => {
    let typing = true
    const shown: string[][] = []
    const batches: Batch[] = []
    const refresher = createRefresher({
      delay: 600,
      maxWait: 3000,
      busy: () => typing,
      refresh: (batch) => batches.push(batch),
      show: (rows) => shown.push([...rows]),
    })
    refresher.row('a')
    vi.advanceTimersByTime(1800)
    expect(shown).toEqual([['a']])
    refresher.row('a')
    refresher.row('b')
    vi.advanceTimersByTime(600)
    expect(shown).toEqual([['a'], ['a', 'b']])
    typing = false
    vi.advanceTimersByTime(600)
    expect([...batches[0]!.rows].sort()).toEqual(['a', 'b'])
  })

  it('waits while someone is typing, then reads', () => {
    let typing = true
    const { batches, refresher } = setup(() => typing)
    refresher.row('a')
    vi.advanceTimersByTime(600)
    vi.advanceTimersByTime(1200)
    expect(batches).toHaveLength(0)
    typing = false
    vi.advanceTimersByTime(600)
    expect(batches).toHaveLength(1)
  })

  it('stops reading once disposed', () => {
    const { batches, refresher } = setup()
    refresher.row('a')
    refresher.dispose()
    vi.advanceTimersByTime(5000)
    expect(batches).toHaveLength(0)
  })
})

describe('what others change while someone writes', () => {
  const row = { id: 'r1', database_id: 'db', version: 1, title: 'Mine' } as unknown as RowDetail
  const account = (id: string) => ({ user: { id } }) as Me

  function open() {
    const client = new QueryClient()
    client.setQueryData(meQuery.queryKey, account('u1'))
    client.setQueryData(databaseKeys.row('r1'), row)
    document.body.innerHTML = '<div data-database-grid><input /></div>'
    document.querySelector('input')!.focus()
    let answer: (value: RowDetail) => void = () => {}
    vi.mocked(fetchRow).mockReturnValue(new Promise((resolve) => (answer = resolve)))
    const shown = () => client.getQueryData<RowDetail>(databaseKeys.row('r1'))?.title
    return { client, shown, answer: () => answer({ ...row, version: 2, title: 'Theirs' }) }
  }

  it('shows it in place', async () => {
    const { client, shown, answer } = open()
    const done = showInPlace(client, 'db', new Set(['r1']), new AbortController().signal)
    answer()
    await done
    expect(shown()).toBe('Theirs')
  })

  it('drops an answer that arrives for another account', async () => {
    const { client, shown, answer } = open()
    const done = showInPlace(client, 'db', new Set(['r1']), new AbortController().signal)
    client.removeQueries({ queryKey: databaseKeys.row('r1') })
    client.setQueryData(meQuery.queryKey, account('u2'))
    answer()
    await done
    expect(shown()).toBeUndefined()
  })

  it('stops reading when the table closes', async () => {
    const { client, shown, answer } = open()
    const closed = new AbortController()
    const done = showInPlace(client, 'db', new Set(['r1']), closed.signal)
    expect(vi.mocked(fetchRow).mock.lastCall).toEqual(['r1', closed.signal])
    closed.abort()
    answer()
    await done
    expect(shown()).toBe('Mine')
  })
})

describe('many rows changed at once', () => {
  const row = (id: string, database_id: string) => ({ id, database_id }) as unknown as RowDetail

  it('reads again the rows open one by one, of that database only', () => {
    const client = new QueryClient()
    client.setQueryData(databaseKeys.row('r1'), row('r1', 'db'))
    client.setQueryData(databaseKeys.row('r2'), row('r2', 'other'))
    refreshBatch(client, 'db', { rows: new Set(), all: true })
    expect(client.getQueryState(databaseKeys.row('r1'))?.isInvalidated).toBe(true)
    expect(client.getQueryState(databaseKeys.row('r2'))?.isInvalidated).toBe(false)
  })

  it('asks again who the members and the people invited are', () => {
    const client = new QueryClient()
    const keys = [peopleKeys.members('w1'), [...peopleKeys.invites('w1'), 'choices']]
    for (const key of keys) client.setQueryData(key, [])
    refreshPeople(client)
    for (const key of keys) expect(client.getQueryState(key)?.isInvalidated).toBe(true)
  })
})

describe('the indexing note after an import', () => {
  it('is said for a few minutes, then no more', () => {
    const now = Date.now()
    expect(isIndexing('db', now)).toBe(false)
    markIndexing('db', now)
    expect(isIndexing('db', now + INDEXING_MS - 1)).toBe(true)
    expect(isIndexing('db', now + INDEXING_MS + 1)).toBe(false)
    expect(isIndexing('other', now)).toBe(false)
  })
})
