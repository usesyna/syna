import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createRefresher, INDEXING_MS, isIndexing, markIndexing } from './live'
import type { Batch } from './live'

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
