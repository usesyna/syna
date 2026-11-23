import { describe, expect, it } from 'vitest'
import type { Property, Row } from '../model/types'
import { sameCellValue } from '../model/values'
import { HISTORY_LIMIT, planHistory, remember, replayRevisions } from './history'
import type { HistoryStep } from './history'

const prop = { id: 'p1', name: 'Notes', type: 'text' } as unknown as Property
const revision = {
  version: 2,
  updated_at: '2026-11-21T12:00:00Z',
  level_rank: 10,
  position: 1,
  history_revision: 'revision',
}
const row = (value: unknown): Row & { history_revision: string } =>
  ({ ...revision, id: 'r1', title: 'Row', values: { p1: value } }) as unknown as Row & {
    history_revision: string
  }

const step = (before: unknown, after: unknown): HistoryStep => ({
  at: 1,
  entries: [{ row: row(before), prop, before, after }],
  revisions: new Map([['r1', { before: revision, after: revision }]]),
})

describe('history plan', () => {
  it('writes again what the step wrote, where the cell still holds the undone value', () => {
    const plan = planHistory(step('a', 'b'), new Map([['r1', row('a')]]), 'redo')
    expect(plan.map((item) => item.display)).toEqual(['b'])
  })

  it('undoes by id using the current values, skipping unavailable or changed cells', () => {
    const current = row('b')
    const original = step('a', 'b')
    expect(planHistory(original, new Map([['r1', current]]), 'undo')).toEqual([
      {
        row: current,
        prop,
        display: 'a',
        minimumLevel: 10,
        expectedRevision: revision.history_revision,
      },
    ])
    expect(planHistory(original, new Map(), 'undo')).toEqual([])
    const changed = new Map([['r1', row('someone else')]])
    expect(planHistory(original, changed, 'undo')).toEqual([])
    expect(planHistory(original, changed, 'redo')).toEqual([])
  })

  it('skips the whole row on a newer revision even when the affected cell matches', () => {
    const changed = { ...row('b'), history_revision: 'new revision' }
    expect(planHistory(step('a', 'b'), new Map([['r1', changed]]), 'undo')).toEqual([])
  })

  it('treats an empty cell and a missing one as the same', () => {
    expect(sameCellValue(prop, undefined, null)).toBe(true)
    expect(sameCellValue(prop, ['x'], ['x'])).toBe(true)
    expect(sameCellValue(prop, ['x'], ['y'])).toBe(false)
  })
})

describe('history', () => {
  const stamp = (version: number, updated_at = String(version)) => ({
    version,
    updated_at,
    history_revision: updated_at,
    level_rank: 10,
    position: 1,
  })
  const edit = (version: number): HistoryStep => ({
    ...step('before', 'after'),
    revisions: new Map([['r1', { before: stamp(version - 1), after: stamp(version) }]]),
  })
  const replay = (
    remaining: HistoryStep[],
    current: HistoryStep,
    before: ReturnType<typeof stamp>,
    after: ReturnType<typeof stamp>,
    entries = current.entries,
  ) => replayRevisions(remaining, current, entries, new Map([['r1', { before, after }]]), 'undo')

  it('carries confirmed revisions back through multiple local edits to the appended row', () => {
    const created: HistoryStep = {
      entries: [],
      at: 0,
      created: [{ ...row('before'), ...stamp(0) }],
    }
    const first = edit(1)
    const last = edit(2)
    replay([created, first], last, stamp(2), stamp(3))
    expect(first.revisions?.get('r1')?.after).toEqual(stamp(3))
    replay([created], first, stamp(3), stamp(4))
    expect(created.created?.[0]).toMatchObject(stamp(4))
  })

  it('keeps the original expectation after a body edit or a partial cell replay', () => {
    const created: HistoryStep = {
      entries: [],
      at: 0,
      created: [{ ...row('before'), ...stamp(0) }],
    }
    const last = edit(1)
    expect(replay([created], last, stamp(1, 'new body'), stamp(2)).size).toBe(0)
    expect(replay([created], last, stamp(1), stamp(2), []).size).toBe(0)
    expect(created.created?.[0]).toMatchObject(stamp(0))
  })

  it('keeps the latest steps only', () => {
    const stack: HistoryStep[] = []
    for (let index = 0; index < HISTORY_LIMIT + 5; index += 1) {
      remember(stack, step(index, index + 1))
    }
    expect(stack).toHaveLength(HISTORY_LIMIT)
    expect(stack[0]!.entries[0]!.before).toBe(5)
  })
})
